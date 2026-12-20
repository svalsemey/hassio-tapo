"""Identification of a device and choice of its connection parameters.

Before anything can be asked of a device, the client must know which
protection scheme guards its control channel, which request dialect it
understands and on which port it listens. async_probe finds that out for one
host without any credential, and returns the parameters to keep with the
configuration so that the device is never identified twice.

The device is first asked over UDP, with the discovery datagram of the vendor
application sent to the host alone, never broadcast. Its answer announces its
family, its model, its MAC address and how its management channel is
protected; the parameters follow from those announcements. The datagram must
carry an RSA public key although nothing of what the device encrypts with it
is needed here. The key is generated once, outside the event loop, and its
private half is not kept.

A device that stays silent over UDP, which happens across routed networks,
is asked over HTTP instead, with the fewest requests that tell the schemes
apart. The first request of a camera login, sent without any password, shows
whether the HTTPS port speaks the challenge and digest login or only the
SPAKE2+ login. When that port gives nothing, the first exchange of a KLAP
handshake is tried on the plain HTTP port. Neither answer reveals the family,
the model or the MAC address, which are then left unknown.

A host that answers nothing is reported as unreachable. A device that is
recognised but belongs to a family, or announces a scheme, that the client
does not drive is reported as unsupported, with the scheme it announced:
the first generation of Kasa devices and robot vacuums are in that case.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import cache, partial
from http import HTTPStatus
import logging
from secrets import randbits, token_bytes, token_hex
from socket import AF_INET
from struct import Struct
from typing import Any, Final, override
from zlib import crc32

from aiohttp import ClientSession
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .const import (
    APP_HEADERS,
    CAMERA_PORT,
    CODE_INVALID_NONCE,
    CODE_MISSING_PARAMS,
    CODE_SESSION_EXPIRED,
    DEFAULT_TIMEOUT,
    KEY_ERROR_CODE,
    KLAP_HTTPS_PORT,
    KLAP_PORT,
    METHOD_LOGIN,
)
from .errors import (
    TapoKasaConnectionError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from .http import async_post, decode_json, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_object,
)

_LOGGER = logging.getLogger(__name__)

# UDP ports on which devices listen for the discovery datagram. Most answer
# on the first one; the second one is probed alike.
_DISCOVERY_PORTS: Final = (20002, 20004)

# Seconds a device is given to answer over UDP, and seconds between two
# sendings of the datagram within that time. A datagram gets lost easily on
# a busy wireless network, so it is sent three times.
_DISCOVERY_WINDOW: Final = 2.0
_DISCOVERY_INTERVAL: Final = 0.7

# Layout of the header of a discovery datagram, in network byte order:
# framing version, message type, operation, payload length, flags, a
# reserved byte, serial number and checksum.
_HEADER: Final = Struct(">BBHHBBII")

# Values of the header fields of the datagram that asks a device to
# describe itself.
_FRAMING_VERSION: Final = 2
_MESSAGE_TYPE: Final = 0
_OPERATION_PROBE: Final = 1
_PROBE_FLAGS: Final = 0x11

# Value the checksum field holds while the checksum of the datagram is
# computed, and offset of that field in the header.
_CHECKSUM_SEED: Final = 0x5A6B7C8D
_CHECKSUM_OFFSET: Final = 12

# Size in bits and public exponent of the RSA key a discovery datagram
# carries, which are the ones of the vendor application.
_RSA_BITS: Final = 2048
_RSA_EXPONENT: Final = 65537

# Schemes a device announces for its management channel: AES for the camera
# login over HTTPS and for an RSA key exchange over plain HTTP, KLAP, and
# TPAP for the SPAKE2+ login.
_SCHEME_AES: Final = "AES"
_SCHEME_KLAP: Final = "KLAP"
_SCHEME_TPAP: Final = "TPAP"

# Schemes spoken on the HTTPS port in the camera dialect, by cameras and by
# the hubs they pair with.
_CAMERA_SCHEMES: Final = frozenset({_SCHEME_AES, _SCHEME_TPAP})

# First part of the family of the devices that speak the current dialects.
# The other one, IOT, names the first generation of Kasa devices.
_FAMILY_PREFIX: Final = "SMART"

# Families that only speak the camera dialect, whatever scheme they announce.
_CAMERA_FAMILIES: Final = frozenset({"SMART.IPCAMERA", "SMART.TAPODOORBELL"})

# Family of the current dialects whose devices the client does not drive:
# robot vacuums.
_UNDRIVEN_FAMILIES: Final = frozenset({"SMART.TAPOROBOVAC"})

# Login generation a camera announces for the challenge and digest login,
# sent as text in the first request of that login.
_SECURE_GENERATION: Final = 3

# Longest text read as a login generation, far above the single digit
# devices announce and far below what an integer conversion refuses.
_GENERATION_DIGITS: Final = 4

# Key exchange suite a device lists when it offers the SPAKE2+ login.
_SPAKE_SUITE: Final = 2

# Account named in the first request of a camera login. It is the fixed name
# of the administrator, not a credential.
_CAMERA_ACCOUNT: Final = "admin"

# Size in bytes of the nonce of that request, sent as hexadecimal text.
_NONCE_BYTES: Final = 8

# Codes by which the HTTPS port of a camera answers the first request of a
# login: a challenge to the digest login, or the refusal that older firmware
# and a suspended login share. They are compared one by one, since the code
# of a reply may be of any type.
_CAMERA_CODES: Final = (CODE_INVALID_NONCE, CODE_SESSION_EXPIRED)

# Path and content type of the first exchange of a KLAP handshake, and the
# sizes in bytes of the seed sent and of the seed and proof answered.
_KLAP_PATH: Final = "/app/handshake1"
_KLAP_HEADERS: Final = {"Content-Type": "application/octet-stream"}
_KLAP_SEED_BYTES: Final = 16
_KLAP_ANSWER_BYTES: Final = 48


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaProbe:
    """What a host revealed without credentials.

    The MAC address is lower case and colon separated, the model comes
    without its region and the family is the type the device announces, such
    as SMART.IPCAMERA. All three are None when the device was identified over
    HTTP, which reveals none of them.
    """

    connection: TapoKasaConnection
    mac: str | None
    model: str | None
    device_type: str | None


def _frame(payload: bytes, serial: int) -> bytes:
    """Return the discovery datagram that carries a payload.

    The checksum is the CRC-32 of the whole datagram, computed while its own
    field holds a fixed value.
    """
    draft = (
        _HEADER.pack(
            _FRAMING_VERSION,
            _MESSAGE_TYPE,
            _OPERATION_PROBE,
            len(payload),
            _PROBE_FLAGS,
            0,
            serial,
            _CHECKSUM_SEED,
        )
        + payload
    )
    return draft[:_CHECKSUM_OFFSET] + crc32(draft).to_bytes(4) + draft[_HEADER.size :]


@cache
def _payload() -> bytes:
    """Return the payload of the discovery datagram, an RSA public key.

    Generating the key takes a noticeable time, so this runs outside the
    event loop and only once. The private key is dropped at once: a device
    encrypts details with the public one that the identification does not use.
    """
    return encode_json(
        {
            "params": {
                "rsa_key": generate_private_key(_RSA_EXPONENT, _RSA_BITS)
                .public_key()
                .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
                .decode()
            }
        }
    )


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    """Receiver of the answers to the discovery datagram."""

    def __init__(self, answer: asyncio.Future[JsonObject]) -> None:
        """Keep the future that takes the description of the device."""
        self._answer = answer

    @override
    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        """Hand over the description a datagram carries behind its header.

        The header of an answer is not examined. A datagram that holds no
        description is ignored, since a later one may, and so is every
        datagram after the first description.
        """
        with suppress(TapoKasaResponseError):
            if not self._answer.done() and isinstance(
                result := decode_json(data[_HEADER.size :]).get("result"), dict
            ):
                self._answer.set_result(result)


async def _async_discover(host: str) -> JsonObject | None:
    """Ask a host to describe itself over UDP; return None when it stays silent.

    The datagram goes to the host alone, through sockets connected to it, so
    that only its answers are received. It is sent again at intervals until
    an answer arrives or the time is over, and the sockets are closed in
    every case. A host name that does not resolve to an IPv4 address and a
    network that refuses the sockets count as silence.
    """
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[JsonObject] = loop.create_future()
    frame = _frame(await loop.run_in_executor(None, _payload), randbits(32))
    transports = list[asyncio.DatagramTransport]()
    try:
        async with asyncio.timeout(_DISCOVERY_WINDOW):
            for port in _DISCOVERY_PORTS:
                transports.append(
                    (
                        await loop.create_datagram_endpoint(
                            partial(_DiscoveryProtocol, answer),
                            remote_addr=(host, port),
                            family=AF_INET,
                        )
                    )[0]
                )
            while True:
                for transport in transports:
                    transport.sendto(frame)
                if (await asyncio.wait((answer,), timeout=_DISCOVERY_INTERVAL))[0]:
                    return answer.result()
    except OSError:
        # The end of the time allowed is an OSError as well.
        return None
    finally:
        for transport in transports:
            transport.close()


def _positive(value: object) -> int | None:
    """Return a positive integer as it is, None for anything else."""
    return value if type(value) is int and value > 0 else None


def _text(value: object) -> str | None:
    """Return a text that is not empty as it is, None for anything else."""
    return value if isinstance(value, str) and value else None


def _items(value: object) -> list[Any]:
    """Return a list as it is, and an empty one for anything else."""
    return value if isinstance(value, list) else []


def _generation(schemes: object) -> int | None:
    """Return the highest login generation of a list of them, None without one.

    Cameras list the generations as decimal text, and a number is read
    alike. Anything else in the list is left out.
    """
    return max(
        (
            int(text)
            for item in _items(schemes)
            if len(text := str(item)) <= _GENERATION_DIGITS and text.isdecimal()
        ),
        default=None,
    )


def _mac(value: object) -> str | None:
    """Return a MAC address in lower case with colons, None if it is not one."""
    with suppress(ValueError):
        if (
            isinstance(value, str)
            and len(raw := bytes.fromhex(value.replace("-", "").replace(":", ""))) == 6
        ):
            return raw.hex(":")
    return None


def _model(value: object) -> str | None:
    """Return a model without the region it may carry between brackets."""
    return value.partition("(")[0].strip() or None if isinstance(value, str) else None


def _identify(host: str, port: int | None, result: JsonObject) -> TapoKasaProbe:
    """Derive the connection parameters from the description of a device.

    The scheme is the one of the management block, else the one of the
    encrypted block cameras add, else the one implied by what a camera
    announces besides: the digest login by its generation, the SPAKE2+ login
    by its key exchange suite. Cameras and doorbells speak the camera dialect
    whatever they announce, and so does any device that announces a camera
    scheme over HTTPS, which is how a camera hub differs from a sensor hub
    of the same family. The SPAKE2+ login is preferred as soon as it is
    offered. The port is the one given by the caller, else the one announced,
    else the usual one of the channel.

    A description without a family or a management block, a family the
    client does not drive and a scheme it does not speak for that family
    raise TapoKasaUnsupportedError.
    """
    block = result.get("mgt_encrypt_schm")
    if not (
        isinstance(family := result.get("device_type"), str) and isinstance(block, dict)
    ):
        raise TapoKasaUnsupportedError
    https = block.get("is_support_https") is True
    login_version = _positive(block.get("lv")) or _generation(
        result.get("encrypt_type")
    )
    spake = _SPAKE_SUITE in _items((tpap := as_object(result.get("tpap"))).get("pake"))
    scheme = (
        _text(block.get("encrypt_type"))
        or _text(as_object(result.get("encrypt_info")).get("sym_schm"))
        or (
            _SCHEME_AES
            if https and login_version == _SECURE_GENERATION
            else _SCHEME_TPAP
            if spake
            else None
        )
    )
    camera = family in _CAMERA_FAMILIES or (https and scheme in _CAMERA_SCHEMES)
    if (
        family.partition(".")[0] != _FAMILY_PREFIX
        or family in _UNDRIVEN_FAMILIES
        or not (camera or scheme == _SCHEME_KLAP)
    ):
        _LOGGER.debug("Discovery answered by a device that is not supported")
        raise TapoKasaUnsupportedError(scheme=scheme and scheme.lower())
    encryption = (
        TapoKasaEncryption.KLAP
        if not camera
        else TapoKasaEncryption.TPAP
        if spake or scheme == _SCHEME_TPAP
        else TapoKasaEncryption.PASSTHROUGH
    )
    # What the device announced is never logged as it is: only the choice
    # made from it, in the words of the client.
    _LOGGER.debug("Discovery answered by a device of the %s scheme", encryption)
    # The digest login only exists over HTTPS, and a device may tell that its
    # SPAKE2+ login runs over TLS apart from the management block.
    https = https or (
        camera
        and (
            encryption is TapoKasaEncryption.PASSTHROUGH
            or _positive(tpap.get("tls")) is not None
        )
    )
    return TapoKasaProbe(
        connection=TapoKasaConnection(
            host=host,
            port=port
            or (
                _positive(tpap.get("port"))
                if encryption is TapoKasaEncryption.TPAP
                else None
            )
            or _positive(block.get("http_port"))
            or (KLAP_PORT if not https else CAMERA_PORT if camera else KLAP_HTTPS_PORT),
            encryption=encryption,
            dialect=TapoKasaDialect.CAMERA if camera else TapoKasaDialect.SMART,
            https=https,
            # Every device of the current dialects speaks the second version
            # of KLAP, even one that would announce a lower login version.
            login_version=login_version
            if camera
            else login_version and max(login_version, 2),
        ),
        mac=_mac(result.get("mac")),
        model=_model(result.get("device_model")),
        device_type=family,
    )


def _origin(https: bool, host: str, port: int) -> str:
    """Return the base address of a port of a host.

    An IPv6 address only makes a URL between brackets, and the port is
    always written out, as the vendor application does.
    """
    return (
        f"{'https' if https else 'http'}://"
        f"{f'[{host}]' if ':' in host else host}:{port}"
    )


async def _async_probe_camera(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Send the first request of a camera login and read the scheme from its reply.

    The request names the administrator and carries a nonce, nothing else. A
    camera with the challenge and digest login answers with its challenge,
    older firmware with a refusal that lists its login generations, and
    firmware that only speaks the SPAKE2+ login with a complaint about missing
    parameters or with the key exchange suites it offers. Any other reply
    is not the one of a camera and gives None.
    """
    reply = (
        await async_post(
            session,
            origin := _origin(True, host, port := port or CAMERA_PORT),
            json={
                "method": METHOD_LOGIN,
                "params": {
                    "cnonce": token_hex(_NONCE_BYTES).upper(),
                    "encrypt_type": str(_SECURE_GENERATION),
                    "username": _CAMERA_ACCOUNT,
                },
            },
            headers=APP_HEADERS | {"Accept": "application/json", "Referer": origin},
            timeout=timeout,
        )
    ).json()
    result = as_object(reply.get("result"))
    if (code := reply.get(KEY_ERROR_CODE)) == CODE_MISSING_PARAMS or (
        _SPAKE_SUITE in _items(as_object(result.get("tpap")).get("pake"))
    ):
        encryption, login_version = TapoKasaEncryption.TPAP, None
    elif code in _CAMERA_CODES:
        encryption, login_version = (
            TapoKasaEncryption.PASSTHROUGH,
            _generation(as_object(result.get("data")).get("encrypt_type")),
        )
    else:
        return None
    return TapoKasaConnection(
        host=host,
        port=port,
        encryption=encryption,
        dialect=TapoKasaDialect.CAMERA,
        https=True,
        login_version=login_version,
    )


async def _async_probe_klap(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Send the first exchange of a KLAP handshake and tell whether it is answered.

    A KLAP device answers a seed with a seed of its own and a proof, whoever
    asks. Both versions of the handshake start alike, so the version is left
    open: it is found when the proof is checked against an account. Any other
    answer gives None.
    """
    answer = await async_post(
        session,
        f"{_origin(False, host, port := port or KLAP_PORT)}{_KLAP_PATH}",
        data=token_bytes(_KLAP_SEED_BYTES),
        headers=_KLAP_HEADERS,
        timeout=timeout,
    )
    return (
        TapoKasaConnection(
            host=host,
            port=port,
            encryption=TapoKasaEncryption.KLAP,
            dialect=TapoKasaDialect.SMART,
            https=False,
        )
        if answer.status == HTTPStatus.OK and len(answer.body) == _KLAP_ANSWER_BYTES
        else None
    )


# Requests that identify a device over HTTP, in the order they are tried. The
# camera login comes first: it settles the greater number of devices.
_HTTP_PROBES: Final[
    tuple[
        Callable[
            [ClientSession, str, int | None, float],
            Awaitable[TapoKasaConnection | None],
        ],
        ...,
    ]
] = (_async_probe_camera, _async_probe_klap)


async def _async_probe_http(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection:
    """Identify a device from the answers of its HTTP ports.

    The requests are tried in turn until one is answered by a device of its
    scheme. A host none of them reaches raises TapoKasaConnectionError. A
    host that answers without being recognised raises
    TapoKasaUnsupportedError: something is there, but nothing the client
    speaks to.
    """
    unreachable = list[TapoKasaConnectionError]()
    for probe in _HTTP_PROBES:
        try:
            if (connection := await probe(session, host, port, timeout)) is not None:
                return connection
        except TapoKasaConnectionError as err:
            unreachable.append(err)
        except TapoKasaResponseError:
            _LOGGER.debug("Answer of the host is not the one of a device")
    if len(unreachable) == len(_HTTP_PROBES):
        raise TapoKasaConnectionError from unreachable[-1]
    raise TapoKasaUnsupportedError


async def async_probe(
    session: ClientSession,
    host: str,
    *,
    port: int | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> TapoKasaProbe:
    """Identify the device at a host and return how to connect to it.

    Nothing sent carries a credential. A port given by the caller replaces
    the one the device announces and the usual one of its channel; the time
    limit is the one of each HTTP exchange.

    A host that answers nothing raises TapoKasaConnectionError, and a device
    the client cannot drive raises TapoKasaUnsupportedError, with the scheme
    it announced when it announced one.
    """
    if (result := await _async_discover(host)) is not None:
        return _identify(host, port, result)
    _LOGGER.debug("No answer to discovery, identifying the device over HTTP")
    return TapoKasaProbe(
        connection=await _async_probe_http(session, host, port, timeout),
        mac=None,
        model=None,
        device_type=None,
    )
