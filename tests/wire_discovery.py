"""Device side of the UDP discovery for the Tapo / Kasa tests.

DiscoveryWire stands in for the datagram endpoints of the event loop: used
as a context manager, it replaces loop.create_datagram_endpoint, so that the
client under test opens its sockets on the fake and no datagram leaves the
machine. Each endpoint the client opens is logged with the options it asked
for, and whatever it sends reaches the simulated device.

The device listens on one UDP port of one host. A probe sent there is checked
the way a device depends on it: header fields, payload length, checksum and
an RSA public key the device can load. A probe that fails a check fails the
test at once, since a real device would only stay silent and hide the
mistake. The device then answers from that port with its description, framed
like a real answer. When the device has a secret document, it encrypts it
for the key of the probe as cameras do, which proves the key usable.

The attributes describe the device and can be changed at any time:

- result: the description announced, None for a device that stays silent;
- host, port: where the device listens; probes sent elsewhere are lost;
- secret: the document cameras encrypt next to their description;
- lost: number of probes that never reach the device, counted down;
- noise: datagrams the device sends before each answer, as they are;
- errors: by port, the error raised instead of opening an endpoint there.

probes holds every datagram sent, with its destination, and endpoints every
endpoint opened; closed tells whether the client closed all of them, and
sealed counts the answers that carried an encrypted document. The
framing helpers and the descriptions of a few typical devices are exported
for the tests that need them apart from the fake.
"""

import asyncio
from base64 import b64encode
from binascii import crc32
from collections.abc import Callable
from json import dumps, loads
from secrets import token_bytes
from types import TracebackType
from typing import Any, Final, NamedTuple, Self, override
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.padding import MGF1, OAEP
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from custom_components.tapo_kasa.client.crypto import aes_cbc_encrypt
from custom_components.tapo_kasa.client.models import JsonObject

# Synthetic address of the simulated device, its MAC address as devices
# announce it, and the UDP port it listens on.
HOST: Final = "192.0.2.30"
MAC: Final = "02-00-00-AB-CD-30"
PORT: Final = 20002

# Size of the header of a datagram, and value the checksum field holds while
# the checksum is computed.
HEADER_BYTES: Final = 16
CHECKSUM_SEED: Final = bytes.fromhex("5a6b7c8d")

# Flags of a probe that carries a key.
PROBE_FLAGS: Final = 0x11


def description(family: str, model: str, **members: object) -> JsonObject:
    """Return the description a device of a family and a model announces."""
    return {
        "device_id": "00112233445566778899aabbccddeeff",
        "device_type": family,
        "device_model": model,
        "ip": HOST,
        "mac": MAC,
        "factory_default": False,
        **members,
    }


# Camera with the challenge and digest login.
CAMERA: Final = description(
    "SMART.IPCAMERA",
    "C210",
    device_name="Synthetic camera",
    firmware_version="1.4.7 Build 250625 Rel.58841n",
    hardware_version="1.0",
    encrypt_type=["3"],
    mgt_encrypt_schm={"is_support_https": True},
)

# Camera whose firmware offers the SPAKE2+ login.
CAMERA_SPAKE: Final = CAMERA | {
    "encrypt_type": ["4"],
    "sv": 1,
    "tpap": {"noc": 1, "pake": [2], "port": 443, "tls": 1},
}

# Camera hub, announced under the family of the sensor hubs.
CAMERA_HUB: Final = description(
    "SMART.TAPOHUB",
    "H200",
    device_name="Synthetic hub",
    encrypt_type=["3"],
    mgt_encrypt_schm={"is_support_https": True},
)

# Doorbell chime, a KLAP device.
CHIME: Final = description(
    "SMART.TAPOCHIME",
    "D100C(US)",
    owner="ffeeddccbbaa99887766554433221100",
    mgt_encrypt_schm={
        "is_support_https": False,
        "encrypt_type": "KLAP",
        "http_port": 80,
        "lv": 2,
    },
)

# Document cameras encrypt next to their description.
SECRET: Final[JsonObject] = {
    "device_id": "00112233445566778899aabbccddeeff00112233",
    "http_port": 443,
    "connect_type": "wireless",
    "connect_ssid": "Synthetic network",
}


def frame(payload: bytes, *, flags: int = 0, serial: int = 0) -> bytes:
    """Return a discovery datagram of the device side around a payload."""
    draft = (
        bytes((2, 0, 0, 1))
        + len(payload).to_bytes(2)
        + bytes((flags, 0))
        + serial.to_bytes(4)
        + CHECKSUM_SEED
        + payload
    )
    return draft[:12] + crc32(draft).to_bytes(4) + draft[HEADER_BYTES:]


def answer(document: JsonObject) -> bytes:
    """Return the datagram that carries a JSON document as a device frames it."""
    return frame(dumps(document, separators=(",", ":")).encode())


def read_probe(datagram: bytes) -> RSAPublicKey:
    """Check a probe as a device does and return the public key it carries."""
    assert datagram[:4] == bytes((2, 0, 0, 1))
    assert int.from_bytes(datagram[4:6]) == len(datagram) - HEADER_BYTES
    assert datagram[6:8] == bytes((PROBE_FLAGS, 0))
    assert (
        crc32(datagram[:12] + CHECKSUM_SEED + datagram[HEADER_BYTES:]).to_bytes(4)
        == datagram[12:HEADER_BYTES]
    )
    assert list(payload := loads(datagram[HEADER_BYTES:])) == ["params"]
    assert list(payload["params"]) == ["rsa_key"]
    key = load_pem_public_key(payload["params"]["rsa_key"].encode())
    assert isinstance(key, RSAPublicKey)
    assert key.key_size == 2048
    assert key.public_numbers().e == 65537
    return key


class DiscoveryProbe(NamedTuple):
    """One datagram the client sent, with the address it was sent to."""

    host: str
    port: int
    datagram: bytes


class DiscoveryEndpoint(asyncio.DatagramTransport):
    """Datagram endpoint the client opened towards one port of one host."""

    def __init__(
        self,
        wire: DiscoveryWire,
        protocol: asyncio.DatagramProtocol,
        remote: tuple[str, int],
        options: dict[str, Any],
    ) -> None:
        """Keep the protocol to answer to and the options the client asked for."""
        super().__init__()
        self.remote = remote
        self.options = options
        self.closed = False
        self._wire = wire
        self._protocol = protocol

    @override
    def sendto(self, data: Any, addr: Any = None) -> None:
        """Send a datagram to the address the endpoint is connected to."""
        assert not self.closed
        assert addr is None
        self._wire.receive(self, bytes(data))

    @override
    def close(self) -> None:
        """Close the endpoint, which then delivers nothing any more."""
        self.closed = True

    @override
    def is_closing(self) -> bool:
        """Tell whether the endpoint was closed."""
        return self.closed

    def deliver(self, datagram: bytes) -> None:
        """Hand a datagram of the device to the client, unless it left."""
        if not self.closed:
            self._protocol.datagram_received(datagram, self.remote)


class DiscoveryWire:
    """Device that answers discovery, in place of the UDP sockets of the loop."""

    def __init__(
        self,
        result: JsonObject | None = None,
        *,
        host: str = HOST,
        port: int = PORT,
        secret: JsonObject | None = None,
    ) -> None:
        """Describe the device; without a description it stays silent."""
        self.result = result
        self.host = host
        self.port = port
        self.secret = secret
        self.lost = 0
        self.noise: list[bytes] = []
        self.errors: dict[int, OSError] = {}
        self.probes: list[DiscoveryProbe] = []
        self.sealed = 0
        self.endpoints: list[DiscoveryEndpoint] = []
        self._patch = patch.object(
            asyncio.BaseEventLoop, "create_datagram_endpoint", self._create
        )

    def __enter__(self) -> Self:
        """Take the place of the datagram endpoints of the event loop."""
        self._patch.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Give the datagram endpoints of the event loop back."""
        self._patch.stop()

    @property
    def closed(self) -> bool:
        """Tell whether every endpoint the client opened is closed again."""
        return all(endpoint.closed for endpoint in self.endpoints)

    def receive(self, endpoint: DiscoveryEndpoint, datagram: bytes) -> None:
        """Log a datagram of the client and let the device answer it.

        The answers are delivered by the event loop, after the sender gave
        the control back, as those of a real socket are.
        """
        self.probes.append(DiscoveryProbe(*endpoint.remote, datagram))
        if endpoint.remote != (self.host, self.port) or self.result is None:
            return
        key = read_probe(datagram)
        if self.lost:
            self.lost -= 1
            return
        loop = asyncio.get_running_loop()
        for reply in (*self.noise, answer(self._document(key))):
            loop.call_soon(endpoint.deliver, reply)

    def _document(self, key: RSAPublicKey) -> JsonObject:
        """Return the answer of the device, with its secret encrypted for a key."""
        assert self.result is not None
        result = dict(self.result)
        if self.secret is not None:
            self.sealed += 1
            aes_key, vector = token_bytes(16), token_bytes(16)
            result["encrypt_info"] = {
                "sym_schm": "AES",
                "key": b64encode(
                    key.encrypt(
                        aes_key + vector,
                        # The algorithm is the one devices use for this block.
                        OAEP(mgf=MGF1(SHA1()), algorithm=SHA1(), label=None),
                    )
                ).decode(),
                "data": b64encode(
                    aes_cbc_encrypt(
                        aes_key,
                        vector,
                        dumps(self.secret, separators=(",", ":")).encode(),
                    )
                ).decode(),
            }
        return {"error_code": 0, "result": result}

    async def _create(
        self,
        protocol_factory: Callable[[], asyncio.DatagramProtocol],
        local_addr: tuple[str, int] | None = None,
        remote_addr: tuple[str, int] | None = None,
        **options: Any,
    ) -> tuple[DiscoveryEndpoint, asyncio.DatagramProtocol]:
        """Open an endpoint connected to a remote address, as the loop does."""
        assert local_addr is None
        assert remote_addr is not None
        await asyncio.sleep(0)
        if (error := self.errors.get(remote_addr[1])) is not None:
            raise error
        self.endpoints.append(
            endpoint := DiscoveryEndpoint(
                self, protocol := protocol_factory(), remote_addr, options
            )
        )
        return endpoint, protocol
