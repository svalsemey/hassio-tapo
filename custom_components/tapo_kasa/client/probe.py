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
private half is not kept. The first generation of Kasa devices answers
another datagram, sent alongside to a port of its own: such a device is told
apart from a silent one at once, and reported as unsupported.

Cameras, doorbells and camera hubs speak the camera dialect. Every other
device of the current families speaks the SMART dialect, under one of three
schemes: KLAP, the RSA key exchange of older firmware, or the SPAKE2+ login
of recent firmware, whose offer tells whether it runs over TLS and on which
port. Such a device is driven with the scheme it announces, so that one
whose firmware moved to another scheme is followed the next time it is
identified; a camera takes the SPAKE2+ login as soon as it offers it.

A device that stays silent over UDP, which happens across routed networks,
is asked over HTTP instead, with requests that need no credential, in this
order. The discover request of the SPAKE2+ login comes first: it does not
count towards a lockout, and it settles the firmware that expects that login,
whose answers to the other requests would mislead. The first exchange of a
KLAP handshake and the key exchange of older firmware follow, on the same
port; firmware that moved to the SPAKE2+ login while it keeps announcing the
older scheme refuses that key exchange in a way of its own. The first request
of a camera login comes last, on the HTTPS port: it shows whether the camera
speaks the challenge and digest login or only the SPAKE2+ one, and some
cameras count it towards their lockout. A camera that refuses it as missing
parameters only takes the SPAKE2+ login from local applications: it is asked
the discover request as well, for the settings it offers, and takes the
usual ones of the cameras when it offers none, as cameras that refuse that
request do. These answers do not show whether its third-party compatibility
setting turns the client away: a camera also refuses the older login as
missing parameters while that setting is not applied to it. None of these
answers reveals the family, the model or the MAC address, which are then
left unknown. Every request of the camera dialect goes out on a connection
of its own, closed once its answer is read, as camera hubs close theirs
after each answer.

A device already identified that turns its login down for the SPAKE2+
login, or that turns local applications away, may keep announcing its
older scheme over UDP. async_probe_spake asks such a device the discover
request alone, on the channel of its dialect, before anything else.

A host that answers nothing is reported as unreachable. A device that is
recognised but belongs to a family, or announces a scheme, that the client
does not drive is reported as unsupported, with the scheme it announced:
the first generation of Kasa devices and robot vacuums are in that case. A
device that suspended its logins is reported as such. The login requests
among these requests go through the memory of suspended logins the
transports share: while a device suspends them, none is sent to it, and a
suspension one of them meets is remembered.
"""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cache, partial
from http import HTTPStatus
from itertools import accumulate
import logging
from operator import xor
from secrets import randbits, token_bytes, token_hex
from socket import AF_INET
from struct import Struct
from typing import Any, Final, override
from zlib import crc32

from aiohttp import ClientSession
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .aes import TapoKasaAesTransport
from .catalog import MAC_ADDRESS
from .const import (
    APP_HEADERS,
    CAMERA_PORT,
    CODE_INVALID_NONCE,
    CODE_MISSING_PARAMS,
    CODE_SESSION_EXPIRED,
    DEFAULT_TIMEOUT,
    HIGHEST_PORT,
    KEY_ERROR_CODE,
    KLAP_HTTPS_PORT,
    KLAP_PORT,
    SECURE_GENERATION,
)
from .errors import (
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaLockoutError,
    TapoKasaResponseError,
    TapoKasaUnsupportedError,
)
from .http import async_post, decode_json, encode_json
from .models import (
    JsonObject,
    TapoKasaConnection,
    TapoKasaCredentials,
    TapoKasaDialect,
    TapoKasaEncryption,
    as_integer,
    as_object,
    as_text,
)
from .tpap import offered_channel
from .transport import (
    DISCOVER_PARAMS,
    async_login_request,
    login_codes,
    login_result,
    spake_offer,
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

# UDP port on which the first generation of Kasa devices listens for its own
# discovery datagram, the request of their system information that datagram
# carries, and the first key of the autokey XOR that obfuscates it and the
# answer alike.
_LEGACY_PORT: Final = 9999
_LEGACY_QUERY: Final = encode_json({"system": {"get_sysinfo": {}}})
_LEGACY_KEY: Final = 0xAB

# Members of the system information of that generation that name the family
# of the device: most firmware uses the first one, cameras and some older
# plugs the second one.
_LEGACY_FAMILY_MEMBERS: Final = ("mic_type", "type")

# Scheme reported for a device of that generation, the XOR obfuscation of its
# protocol.
_LEGACY_SCHEME: Final = "xor"

# Schemes a device announces for its management channel: AES for the camera
# login over HTTPS and for an RSA key exchange over plain HTTP, KLAP, and
# TPAP for the SPAKE2+ login.
_SCHEME_AES: Final = "AES"
_SCHEME_KLAP: Final = "KLAP"
_SCHEME_TPAP: Final = "TPAP"

# Schemes spoken on the HTTPS port in the camera dialect, by cameras and by
# the hubs they pair with.
_CAMERA_SCHEMES: Final = frozenset({_SCHEME_AES, _SCHEME_TPAP})

# Transport of each scheme a device of the SMART dialect may announce.
_SMART_SCHEMES: Final = {
    _SCHEME_AES: TapoKasaEncryption.AES,
    _SCHEME_KLAP: TapoKasaEncryption.KLAP,
    _SCHEME_TPAP: TapoKasaEncryption.TPAP,
}

# First part of the family of the devices that speak the current dialects.
# The other one, IOT, names the first generation of Kasa devices.
_FAMILY_PREFIX: Final = "SMART"

# Families that only speak the camera dialect, whatever scheme they announce.
_CAMERA_FAMILIES: Final = frozenset({"SMART.IPCAMERA", "SMART.TAPODOORBELL"})

# Family of the current dialects whose devices the client does not drive:
# robot vacuums.
_UNDRIVEN_FAMILIES: Final = frozenset({"SMART.TAPOROBOVAC"})

# Longest text read as a login generation, far above the single digit
# devices announce and far below what an integer conversion refuses.
_GENERATION_DIGITS: Final = 4

# Key exchange suite a device lists when it offers the SPAKE2+ login.
_SPAKE_SUITE: Final = 2

# Member of the answer to the discover request by which a device of the
# SMART dialect tells whether it expects the SPAKE2+ login: true when it
# does, false when its third-party compatibility setting keeps the older
# scheme it announces.
_SPAKE_PREFERENCE: Final = "tpap_preferred"

# TLS setting by which a camera offers the SPAKE2+ login over plain HTTP.
_PLAIN_TLS: Final = 0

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

# Account given to the transport of the RSA key exchange, which sends
# nothing of it before the login the identification never reaches.
_NO_ACCOUNT: Final = TapoKasaCredentials(username="", password="")

# Login version taken for a device identified by its key exchange, which
# does not tell it: the one of the firmware of that scheme still in use,
# whose login carries the digest of the password.
_AES_LOGIN_VERSION: Final = 2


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


def _obfuscate(data: bytes) -> bytes:
    """Return data obfuscated as the first generation of Kasa devices expects.

    Each byte is combined with the previous obfuscated byte, the first one
    with a fixed key.
    """
    return bytes(accumulate(data, xor, initial=_LEGACY_KEY))[1:]


def _clarify(data: bytes) -> bytes:
    """Return the plain text of data obfuscated as _obfuscate does.

    Each byte is combined with the obfuscated byte before it, the first one
    with the fixed key, so the keys run one byte past the data.
    """
    return bytes(map(xor, data, (_LEGACY_KEY, *data), strict=False))


def _description(datagram: bytes) -> JsonObject | None:
    """Return the description an answer to the discovery datagram carries.

    The header of the answer is not examined. An answer without a
    description gives None, and one that is not JSON raises
    TapoKasaResponseError.
    """
    return (
        result
        if isinstance(
            result := decode_json(datagram[_HEADER.size :]).get("result"), dict
        )
        else None
    )


def _legacy_family(datagram: bytes) -> str | None:
    """Return the family an answer to the legacy datagram names.

    Cameras nest their system information one level deeper than the other
    devices. An answer that names no family gives None, and one that is not
    JSON raises TapoKasaResponseError.
    """
    info = as_object(
        as_object(decode_json(_clarify(datagram)).get("system")).get("get_sysinfo")
    )
    return next(
        filter(
            None,
            (
                as_text(source.get(member))
                for source in (info, as_object(info.get("system")))
                for member in _LEGACY_FAMILY_MEMBERS
            ),
        ),
        None,
    )


class _DiscoveryProtocol[T](asyncio.DatagramProtocol):
    """Receiver of the answers to one discovery datagram."""

    def __init__(
        self, read: Callable[[bytes], T | None], answer: asyncio.Future[T]
    ) -> None:
        """Keep the reader of the answers and the future that takes the first one."""
        self._read = read
        self._answer = answer

    @override
    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        """Hand over what the reader finds in a datagram.

        A datagram in which the reader finds nothing is ignored, since a later
        one may hold something, and so is every datagram after the first one
        read.
        """
        with suppress(TapoKasaResponseError):
            if not self._answer.done() and (value := self._read(data)) is not None:
                self._answer.set_result(value)


async def _async_endpoint(
    host: str, port: int, receiver: Callable[[], asyncio.DatagramProtocol]
) -> asyncio.DatagramTransport:
    """Open a datagram socket connected to a port of a host."""
    return (
        await asyncio.get_running_loop().create_datagram_endpoint(
            receiver, remote_addr=(host, port), family=AF_INET
        )
    )[0]


async def _async_discover(host: str) -> JsonObject | None:
    """Ask a host to describe itself over UDP; return None when it stays silent.

    The datagrams go to the host alone, through sockets connected to it, so
    that only its answers are received: the current datagram to both of its
    ports, and the legacy one to the port of the first Kasa generation. They
    are sent again at intervals until a description arrives or the time is
    over, and the sockets are closed in every case. A host name that does not
    resolve to an IPv4 address and a network that refuses the sockets count
    as silence.

    A host that answered the legacy datagram and still gave no description
    at the end of an interval is a device of the first generation, which
    raises TapoKasaUnsupportedError. A device that answers both is taken from
    its description, which names its scheme.
    """
    loop = asyncio.get_running_loop()
    current: asyncio.Future[JsonObject] = loop.create_future()
    legacy: asyncio.Future[str] = loop.create_future()
    probe = _frame(await loop.run_in_executor(None, _payload), randbits(32))
    sendings = list[tuple[asyncio.DatagramTransport, bytes]]()
    try:
        async with asyncio.timeout(_DISCOVERY_WINDOW):
            for port in _DISCOVERY_PORTS:
                sendings.append(
                    (
                        await _async_endpoint(
                            host,
                            port,
                            partial(_DiscoveryProtocol, _description, current),
                        ),
                        probe,
                    )
                )
            sendings.append(
                (
                    await _async_endpoint(
                        host,
                        _LEGACY_PORT,
                        partial(_DiscoveryProtocol, _legacy_family, legacy),
                    ),
                    _obfuscate(_LEGACY_QUERY),
                )
            )
            while True:
                for transport, datagram in sendings:
                    transport.sendto(datagram)
                if (await asyncio.wait((current,), timeout=_DISCOVERY_INTERVAL))[0]:
                    return current.result()
                if legacy.done():
                    _LOGGER.debug(
                        "Discovery answered by a device of the first Kasa generation"
                    )
                    raise TapoKasaUnsupportedError(scheme=_LEGACY_SCHEME)
    except OSError:
        # The end of the time allowed is an OSError as well.
        return None
    finally:
        for transport, _ in sendings:
            transport.close()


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
    of the same family. A camera takes the SPAKE2+ login as soon as it is
    offered, and any other device the scheme it announces, which follows its
    firmware. The port is the one given by the caller, else the one
    announced, else the usual one of the channel. A device of the SMART
    dialect on the SPAKE2+ login runs it where its offer says.

    A description without a family or a management block, a family the
    client does not drive, a scheme it does not speak for that family and a
    SPAKE2+ offer it cannot take raise TapoKasaUnsupportedError.
    """
    block = result.get("mgt_encrypt_schm")
    if not (
        isinstance(family := result.get("device_type"), str) and isinstance(block, dict)
    ):
        raise TapoKasaUnsupportedError
    https = block.get("is_support_https") is True
    login_version = as_integer(block.get("lv"), 1) or _generation(
        result.get("encrypt_type")
    )
    spake = _SPAKE_SUITE in _items((tpap := as_object(result.get("tpap"))).get("pake"))
    scheme = (
        as_text(block.get("encrypt_type"))
        or as_text(as_object(result.get("encrypt_info")).get("sym_schm"))
        or (
            _SCHEME_AES
            if https and login_version == SECURE_GENERATION
            else _SCHEME_TPAP
            if spake
            else None
        )
    )
    camera = family in _CAMERA_FAMILIES or (https and scheme in _CAMERA_SCHEMES)
    encryption = (
        (
            TapoKasaEncryption.TPAP
            if spake or scheme == _SCHEME_TPAP
            else TapoKasaEncryption.PASSTHROUGH
        )
        if camera
        else _SMART_SCHEMES.get(scheme or "")
    )
    # Whether the channel runs over TLS, and the port announced for it: a port
    # above the highest TCP port cannot be reached, so it counts as none
    # announced.
    channel: tuple[bool, int | None] | None
    if camera:
        # The digest login only exists over HTTPS, and a device may tell that
        # its SPAKE2+ login runs over TLS apart from the management block.
        channel = (
            https
            or encryption is TapoKasaEncryption.PASSTHROUGH
            or as_integer(tpap.get("tls"), 1) is not None,
            (
                as_integer(tpap.get("port"), 1, HIGHEST_PORT)
                if encryption is TapoKasaEncryption.TPAP
                else None
            )
            or as_integer(block.get("http_port"), 1, HIGHEST_PORT),
        )
    elif encryption is TapoKasaEncryption.TPAP:
        channel = offered_channel(result.get("tpap"))
    else:
        channel = https, as_integer(block.get("http_port"), 1, HIGHEST_PORT)
    if (
        family.partition(".")[0] != _FAMILY_PREFIX
        or family in _UNDRIVEN_FAMILIES
        or encryption is None
        or channel is None
    ):
        _LOGGER.debug("Discovery answered by a device that is not supported")
        raise TapoKasaUnsupportedError(scheme=scheme and scheme.lower())
    # What the device announced is never logged as it is: only the choice
    # made from it, in the words of the client.
    _LOGGER.debug("Discovery answered by a device of the %s scheme", encryption)
    https, announced = channel
    return TapoKasaProbe(
        connection=TapoKasaConnection(
            host=host,
            port=port
            or announced
            or (KLAP_PORT if not https else CAMERA_PORT if camera else KLAP_HTTPS_PORT),
            encryption=encryption,
            dialect=TapoKasaDialect.CAMERA if camera else TapoKasaDialect.SMART,
            https=https,
            # Every device of the current dialects speaks the second version
            # of KLAP, even one that would announce a lower login version.
            login_version=login_version and max(login_version, 2)
            if encryption is TapoKasaEncryption.KLAP
            else login_version,
        ),
        mac=_mac(result.get(MAC_ADDRESS)),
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


def _headers(origin: str) -> dict[str, str]:
    """Return the headers of a JSON request of the vendor application to an origin."""
    return APP_HEADERS | {"Accept": "application/json", "Referer": origin}


async def _async_smart_discover(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> JsonObject:
    """Send the discover request of the SPAKE2+ login to a SMART device.

    The request goes to the plain HTTP port of the dialect, unless the
    caller gives another. A device whose logins are suspended raises
    TapoKasaLockoutError; any other reply is returned as it is.
    """
    return await async_login_request(
        session,
        origin := _origin(False, host, port or KLAP_PORT),
        DISCOVER_PARAMS,
        headers=_headers(origin),
        timeout=timeout,
    )


def _smart_spake(
    host: str, port: int | None, offer: JsonObject | None
) -> TapoKasaConnection:
    """Return the parameters of the SPAKE2+ login of a SMART device.

    The settings the offer leaves out, all of them for a device that offers
    none, are the usual ones of the dialect: plain HTTP on port 80 with the
    account password. A port given by the caller replaces the offered one.
    An offer the client cannot take raises TapoKasaUnsupportedError.
    """
    if (channel := offered_channel(offer)) is None:
        raise TapoKasaUnsupportedError(scheme=TapoKasaEncryption.TPAP)
    return TapoKasaConnection(
        host=host,
        port=port or channel[1],
        encryption=TapoKasaEncryption.TPAP,
        dialect=TapoKasaDialect.SMART,
        https=channel[0],
    )


async def _async_probe_tpap(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Send the discover request of the SPAKE2+ login and read the offer answered.

    A device of the SMART dialect that expects the login offers its
    settings, or only tells that it expects it, in which case the usual
    settings apply. Firmware that keeps an older scheme next to the login,
    firmware without it and anything else that answers give None, so that
    the scheme the device keeps is tried next. A device whose logins are
    suspended raises TapoKasaLockoutError, and an offer the client cannot
    take TapoKasaUnsupportedError.
    """
    reply = await _async_smart_discover(session, host, port, timeout)
    if (offer := spake_offer(reply)) is None and (
        as_object(login_result(reply)).get(_SPAKE_PREFERENCE) is not True
    ):
        return None
    return _smart_spake(host, port, offer)


async def _async_probe_klap(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Send the first exchange of a KLAP handshake and tell whether it is answered.

    A KLAP device answers a seed with a seed of its own and a proof, whoever
    asks. Both versions of the handshake start alike, so the version is left
    open: it is found when the proof is checked against an account. Any other
    answer gives None, the short page many servers answer with included.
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


async def _async_probe_aes(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Exchange keys as older SMART firmware does, without logging in.

    A device of the RSA key exchange hands a session key to whoever asks.
    Firmware that moved to the SPAKE2+ login while it still announces the
    older scheme refuses the exchange as coming from unknown credentials,
    and takes that login with the usual settings. A device whose logins are
    suspended raises TapoKasaLockoutError, and any other refusal gives None.
    """
    connection = TapoKasaConnection(
        host=host,
        port=port or KLAP_PORT,
        encryption=TapoKasaEncryption.AES,
        dialect=TapoKasaDialect.SMART,
        https=False,
        login_version=_AES_LOGIN_VERSION,
    )
    try:
        await TapoKasaAesTransport(
            session, connection, _NO_ACCOUNT, timeout=timeout
        ).async_handshake()
    except TapoKasaUnsupportedError:
        return replace(
            connection, encryption=TapoKasaEncryption.TPAP, login_version=None
        )
    except TapoKasaLockoutError:
        raise
    except TapoKasaDeviceError:
        return None
    return connection


async def _async_camera_login(
    session: ClientSession, origin: str, params: JsonObject, timeout: float
) -> JsonObject:
    """Send one login request to the HTTPS port of a camera and return its reply.

    The request goes out on a connection of its own, as every request of the
    camera dialect does.
    """
    return await async_login_request(
        session,
        origin,
        params,
        headers=_headers(origin),
        timeout=timeout,
        pooled=False,
    )


def _camera_spake(host: str, port: int | None, offer: JsonObject) -> TapoKasaConnection:
    """Return the parameters of the SPAKE2+ login a camera offers.

    The login runs over the HTTPS channel the camera was reached on, unless
    the offer names plain HTTP, and on the port given by the caller, else
    the one offered when it is a TCP port, else the usual one of the channel.
    """
    https = offer.get("tls") != _PLAIN_TLS
    return TapoKasaConnection(
        host=host,
        port=port
        or as_integer(offer.get("port"), 1, HIGHEST_PORT)
        or (CAMERA_PORT if https else KLAP_PORT),
        encryption=TapoKasaEncryption.TPAP,
        dialect=TapoKasaDialect.CAMERA,
        https=https,
    )


async def _async_probe_camera(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection | None:
    """Send the first request of a camera login and read the scheme from its reply.

    The request names the administrator and carries a nonce, nothing else. A
    camera with the challenge and digest login answers with its challenge,
    older firmware with a refusal that lists its login generations, and
    firmware that only speaks the SPAKE2+ login with the key exchange suites
    it offers or with a complaint about missing parameters. Such a camera is
    asked the discover request then, and takes the SPAKE2+ login with the
    settings it offers, or with the usual ones when it offers none or
    refuses the request. A camera whose logins are suspended raises
    TapoKasaLockoutError without any request while the suspension is known,
    and with the reply that announces it otherwise. Any other reply is not
    the one of a camera and gives None.
    """
    reply = await _async_camera_login(
        session,
        origin := _origin(True, host, port or CAMERA_PORT),
        {
            "cnonce": token_hex(_NONCE_BYTES).upper(),
            "encrypt_type": str(SECURE_GENERATION),
            "username": _CAMERA_ACCOUNT,
        },
        timeout,
    )
    result = as_object(reply.get("result"))
    if (code := reply.get(KEY_ERROR_CODE)) == CODE_MISSING_PARAMS:
        return _camera_spake(
            host,
            port,
            spake_offer(
                await _async_camera_login(session, origin, DISCOVER_PARAMS, timeout)
            )
            or {},
        )
    if _SPAKE_SUITE in _items((offer := as_object(result.get("tpap"))).get("pake")):
        return _camera_spake(host, port, offer)
    if code in _CAMERA_CODES:
        return TapoKasaConnection(
            host=host,
            port=port or CAMERA_PORT,
            encryption=TapoKasaEncryption.PASSTHROUGH,
            dialect=TapoKasaDialect.CAMERA,
            https=True,
            login_version=_generation(
                as_object(result.get("data")).get("encrypt_type")
            ),
        )
    return None


# Requests that identify a device over HTTP, in the order they are tried.
# The discover request comes first: it costs no login attempt and settles the
# firmware whose answers to the other requests would mislead. The camera
# login comes last, since some cameras count it towards their lockout.
_HTTP_PROBES: Final = (
    _async_probe_tpap,
    _async_probe_klap,
    _async_probe_aes,
    _async_probe_camera,
)


async def _async_probe_http(
    session: ClientSession, host: str, port: int | None, timeout: float
) -> TapoKasaConnection:
    """Identify a device from the answers of its HTTP ports.

    The requests are tried in turn until one is answered by a device of its
    scheme. A host none of them reaches raises TapoKasaConnectionError. A
    host that answers without being recognised raises
    TapoKasaUnsupportedError: something is there, but nothing the client
    speaks to. A device whose logins are suspended and an offer the client
    cannot take end the identification with their own error.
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
    it announced when it announced one. A device that suspended its logins
    raises TapoKasaLockoutError. The identification never tells whether the
    third-party compatibility setting of a device turns the client away:
    only its login may tell it.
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


async def async_probe_spake(
    session: ClientSession,
    known: TapoKasaConnection,
    *,
    port: int | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> TapoKasaConnection | None:
    """Ask a known device for the SPAKE2+ login alone, and return how to take it.

    A device that turns down its known login scheme for the SPAKE2+ login,
    or that turns local applications away as firmware expecting that login
    does, may keep announcing the older scheme over UDP. It is therefore
    asked the discover request directly, on the channel of its dialect: the
    HTTPS port of a camera, the plain HTTP port of a device of the SMART
    dialect. A port given by the caller replaces the usual one. The SPAKE2+
    login is returned when a camera offers it. A device of the SMART dialect
    that grants the request takes it with the settings it offers, or with
    the usual ones when it offers none: one whose third-party compatibility
    setting keeps the older scheme answers that it does not expect the
    login, yet takes it, and only gets here once it refused the older
    scheme for it. A camera that refuses the request with an error code
    takes the usual settings of the cameras, as firmware that only takes
    the SPAKE2+ login may refuse it. A camera that grants the request
    without an offer, a SMART device that refuses it and an answer that is
    not the one of a device give None.

    A host that answers nothing raises TapoKasaConnectionError, a device
    whose logins are suspended TapoKasaLockoutError, and an offer the client
    cannot take TapoKasaUnsupportedError.
    """
    host = known.host
    try:
        if known.dialect is TapoKasaDialect.SMART:
            reply = await _async_smart_discover(session, host, port, timeout)
            return (
                None
                if login_result(reply) is None
                else _smart_spake(host, port, spake_offer(reply))
            )
        reply = await _async_camera_login(
            session, _origin(True, host, port or CAMERA_PORT), DISCOVER_PARAMS, timeout
        )
    except TapoKasaResponseError:
        _LOGGER.debug("Answer of the host is not the one of a device")
        return None
    if (offer := spake_offer(reply)) is None and not any(login_codes(reply)):
        return None
    return _camera_spake(host, port, offer or {})
