"""Tests for the media session of the Tapo / Kasa client.

The session always runs for real, against MediaWire, the device side of the
media port, in memory and once over loopback sockets. Known answers computed
apart from both sides pin the digest, the key derivation and the cipher,
first on the helpers of the session, then byte for byte on what travels.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from contextlib import aclosing
import hashlib
import json
import re
import time
from typing import Any, Final

from custom_components.tapo_kasa.client import media
from custom_components.tapo_kasa.client.crypto import aes_cbc_encrypt
from custom_components.tapo_kasa.client.errors import (
    TapoKasaAuthError,
    TapoKasaConnectionError,
    TapoKasaDeviceError,
    TapoKasaResponseError,
    TapoKasaTimeoutError,
)
from custom_components.tapo_kasa.client.media import TapoKasaMediaSession
from custom_components.tapo_kasa.client.models import JsonObject
from custom_components.tapo_kasa.client.mpegts import (
    TapoKasaAudioChunk,
    TapoKasaAudioCodec,
    TapoKasaAudioExtractor,
    talk_header,
)
import pytest

from .wire_media import (
    CHILD_ID,
    HOST,
    JPEG,
    PASSWORD,
    TS_PAYLOADS,
    MediaAction,
    MediaConnection,
    MediaWire,
)

# Inputs of the digest known answers: password, challenge and client nonce.
DIGEST_PASSWORD: Final = "secret pw"
DIGEST_CHALLENGE: Final = {
    "realm": "TP-LINK IP-Camera",
    "nonce": "f1e2d3c4b5a69788f1e2d3c4b5a69788",
    "opaque": "64943214654649846565646421",
}
DIGEST_CNONCE: Final = "000102030405060708090a0b0c0d0e0f1011121314151617"

# Expected Authorization headers of the digest known answers, by form.
AUTHORIZATIONS: Final = {
    "md5": (
        'Digest username="admin",realm="TP-LINK IP-Camera",uri="/stream",'
        'algorithm=MD5,nonce="f1e2d3c4b5a69788f1e2d3c4b5a69788",nc=00000001,'
        'cnonce="000102030405060708090a0b0c0d0e0f1011121314151617",qop=auth,'
        'response="863f40c1eff815c8f6e54d8271f151dd",'
        'opaque="64943214654649846565646421"'
    ),
    "sha256": (
        'Digest username="admin",realm="TP-LINK IP-Camera",uri="/stream",'
        'algorithm=MD5,nonce="f1e2d3c4b5a69788f1e2d3c4b5a69788",nc=00000001,'
        'cnonce="000102030405060708090a0b0c0d0e0f1011121314151617",qop=auth,'
        'response="607d1cb057748e7c22aa395e235b7f9c",'
        'opaque="64943214654649846565646421"'
    ),
}

# Key of the cipher known answers: account admin, nonce "nonce", password
# "cloud" in its MD5 form.
CIPHER_KEY: Final = (
    bytes.fromhex("7f25c3485e47023a0d9e4db663ab515d"),
    bytes.fromhex("d4450458f96f08ec17f996d9844db796"),
)

# Known ciphertexts of messages made of 100 + n bytes of value n.
CIPHERTEXTS: Final = {
    0: (
        "26bf81b87c3c00c21cfebcadded87f9e45e702509bf06dd6f5bc29c084960d5bc827c785"
        "bd6e3120ca8b3f81fe2ba7b2616e60f3f5e7ec614f8e9ffc0dca6701fbb7099ff808f7d6"
        "9833575b07d9778750f9276c5bef74d5206006653834e233e61bdb2d12400acc9581f3d9"
        "40ba64ad"
    ),
    1: (
        "4b4ac04fe80d8bd6df753ca893d6eb8be0f708579e985a87b920f2a5633c878670f949ca"
        "4ebbfb46253b95ea81efcc1ef654092270570cc0833db1de44243a8ebf21ba01c4c0fcb9"
        "9c2985aa89a55b75ba6d2f37d86ab2d13d136e777a89c842d1d7167667800cc8f7995fdc"
        "b34bf14b"
    ),
    12: (
        "f9c1b0034e3537ab75bd562a21f07eea44c026a2c143333d8cbcd96993214e2e9bbbdf6f"
        "11656007b16df4996593efb20a4894581577b505ed8b9ea679f8f1f98310e1ea7bd7c62b"
        "95026022f1684f4f2aadcf3ff71d770bde0b7adfc771784d4a03e8d47e6aea0a1e8d3ac5"
        "3fbba51955b79b115825521c7b10384975dcc37d"
    ),
    19: (
        "762c7f5f810e3c375a85c7075427e75fcfccee679f5ab70f16f1f904736a50ee95d613bc"
        "df376ca906b9c25afc58d7f3baa9bc16cdd61babfbbfe216b32e127dd9d92cc3d9fd0064"
        "3cf420c8d37ea1ee0491283fe12bd9d9a16d42617e4531925498773594d774ced21232eb"
        "683f5fe36d20f1c1be816b78818deb22214e9769"
    ),
}

# Ciphertext of the 564-byte transport stream sample under the key above, and
# the same sample encrypted with the key of a wrong password.
TS_CIPHERTEXT: Final = bytes.fromhex(
    "f4c7cb8ebb125a11321a7837e1fed39e93e8d59a4323e78b7115425d5000cf60284a8b8b"
    "c7f3ebc5a031c0ddcef55d486d9f908e10b46680dc79299ae6246ffdaedf091c6e3abae0"
    "70d37fa9e5cb9c1b41df654a29b04555460386e6db80a88e1016f75ae23bcfb19926c67c"
    "dd6bd3fa469b0c9496b11d73fcda835dd02e462bd4573ef796cd93ca953ca9ce1910b36b"
    "682a545a3550b62f6e37a1be29a09d8ba3b327e2b65e3aa4bd7bb28d64379876780b79b3"
    "5d8df64c38de476447c145516063ad911f0010ee1179a277b1a848d0daf12dfb24b3b43d"
    "10ed5c2de53d4720d2e49b1994e55c305bdee841c642dfdefb661f1e8cf8505a6c4eeb32"
    "015e5393bf2c95b7e7d6f3d958196c837e2bf2496af75c356005c3f55e4246d3b9160b58"
    "daa64eca5ef6aa0e97ffb9525bd16c5518556bafd8039d747c3518fed9247f7350c54f17"
    "b96aec68a3f7f589f85ed5e044895edb64bdd22cc7125863a96a4f9f5bb03904a7cc2f43"
    "e4db0628bd656e7c07a800a8df9cf83042bfa23976ecfd4707fae3913707782afadabc71"
    "7e62c5d5dde18d84534c502726619e94e1acd0876c9f1d3673230ed93fbbfa459da9f2da"
    "7fe2b333b102cd4255ecd294eb5681e68fa078f9c5bba81e6aacfb8d813f28170c825d10"
    "cf2532e44a100c1b1d2f06be47488ef94c3ef3f35f7fabcb5bcdaa22482f50cfe8a257be"
    "a1ea19ad3cded0ef37a1c4a9740b8642b3a11020dc2820d42320c69b0739faee56d57030"
    "213edf3bd52de6c7f393a52e62796005b27be9ec5c4a6652a6b2310df8f8cee94dd2b340"
)
WRONG_CIPHERTEXT: Final = bytes.fromhex(
    "898f1d3bb51cf54f577f3ed8262b40b6a53334a38b19b4794695605a595a34d388fdd4a2"
    "8324e01907fbeef1fe310905649a17feb5123f6376db4c368771b1cec30607e09e692dae"
    "18cbfa516c433f5a5923001646fe564b72cc15e1ef4f6ec4682541aff150653526fb11ad"
    "6c8623d98c1d0f433bfeae1f7ea5be7427ccb7831ef8885112eba0198b7d341a85984a2a"
    "e4e71f3598270c6d882fb014d7896453967bc26bd3c93807b40ba555725bf9db5651bff4"
    "cc598ccbbc1c35ffcc13ed1ad440e3fea9a37bbe51a5acbd1a439f5e07864bcab5c672ae"
    "1326efa2553d98b6a54f66d58301433fa16785e4a83786a6523fd71b875485964daa6018"
    "df0b3c6f2cb4e81bd7f5bea88041cc24ad1ab50cc6d97b31d973188ff9684c7f701e0273"
    "0b710aef7c411591f7ac1d4443c9d5fbfd509c40f81d6b4ed6ba6322390ca4bb9529d2d8"
    "2a2157e75d35ec83bab96efd2f340008abe9c3d210c87204fb58940082725cf983b8fa10"
    "292d343006fa99b8a7c66bd9d1d0a05ded9123ca72c89eae2aeaaca496499e069aaffbde"
    "cd6820df5b37c63cd019396c2225d795bcfdf5b77f09c2b57f167946590fc6ea8f0cd0d2"
    "80baf8cb2a38690da045b416648a7cdc7e541db24ec4916c2ce80083ac856dbf1803435c"
    "61cf23c590cbeca9a6826605f612a2ec3d5c9f35a20d8b65bf948026906adaf7c63ab364"
    "7445170c49473f2a8848f612f507b612cb1bda94439c75505b547daada5d233f14309149"
    "5eb712f98a9b61f79358851d036a3d5a9f5394a035cbaebc67253dbb694652554db5bb72"
)

# SHA-256 of the transport stream sample: tables and one A-law PES of the
# byte values 0 to 174 on PID 0x101.
TS_SHA256: Final = "1bd1edc68f19d482c0ec0d3ff51da2dbd7c0b1cb63dbc1bf0a711962d81291f2"

# Head of the known part that carries the encrypted sample on stream 7.
PART_HEAD: Final = bytes.fromhex(
    "2d2d6465766963652d73747265616d2d626f756e646172792d2d0d0a436f6e74656e742d"
    "547970653a20766964656f2f6d7032740d0a436f6e74656e742d4c656e6774683a203537"
    "360d0a582d49662d456e63727970743a20310d0a582d53657373696f6e2d49643a20370d"
    "0a0d0a"
)

# Encrypted image part of the second stream of a connection.
ENCRYPTED_IMAGE: Final = (
    b"--device-stream-boundary--\r\nContent-Type: image/jpeg\r\n"
    b"Content-Length: 16\r\nX-If-Encrypt: 1\r\nX-Session-Id: 2\r\n\r\n" + bytes(16)
)

# Start of a recording in seconds since the epoch, and its end.
START: Final = 1700000000
END: Final = 1700000060

# User id the control channel reports for the account.
USER_ID: Final = 4242


@pytest.fixture
async def wire() -> AsyncGenerator[MediaWire]:
    """Return the device side of the media port, answering in memory."""
    async with MediaWire() as media_wire:
        yield media_wire


@pytest.fixture
def no_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the wait for the device to play the end of the speaker audio."""
    monkeypatch.setattr(media, "_TALK_DRAIN", 0)


def media_session(**kwargs: Any) -> TapoKasaMediaSession:
    """Return a session with the simulated device and a short time limit."""
    return TapoKasaMediaSession(HOST, PASSWORD, **{"timeout": 1.0, **kwargs})


async def collect(stream: AsyncIterator[bytes]) -> list[bytes]:
    """Return every payload of a stream."""
    return [payload async for payload in stream]


async def feed(*chunks: bytes, pause: float = 0.0) -> AsyncIterator[bytes]:
    """Yield speaker audio chunks, pausing after each."""
    for chunk in chunks:
        yield chunk
        await asyncio.sleep(pause)


def scripted(*actions: MediaAction, respond: bool = True) -> Any:
    """Return a script that opens a stream, unless told not, then acts."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Open the stream unless told not to, then play the actions."""
        if respond:
            yield connection.response(request)
        yield from actions

    return script


def test_digest_known_answers() -> None:
    """Test the Authorization header of both password forms."""
    for form, password in (
        ("md5", "7124C008CA67E047512F8120C47BB854"),
        ("sha256", "7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE"),
    ):
        assert hashlib.new(form, DIGEST_PASSWORD.encode()).hexdigest().upper() == (
            password
        )
        assert (
            media._authorization(DIGEST_CHALLENGE, password, DIGEST_CNONCE)
            == AUTHORIZATIONS[form]
        )


def test_digest_without_opaque() -> None:
    """Test that a challenge without opaque value gets none back."""
    authorization = media._authorization(
        {"realm": "TP-LINK IP-Camera", "nonce": "abc"}, "HASH", DIGEST_CNONCE
    )

    assert re.fullmatch(r'Digest .*,qop=auth,response="[0-9a-f]{32}"', authorization)
    assert "opaque" not in authorization


@pytest.mark.parametrize(
    ("username", "nonce", "hashed", "key", "iv", "hello"),
    [
        (
            "admin",
            "nonce",
            "A1234B3161B4FBFDFB96DD576B65BBEA",
            "7f25c3485e47023a0d9e4db663ab515d",
            "d4450458f96f08ec17f996d9844db796",
            "da9b3e40cdbbbfe39cfb37e4aa7ace22",
        ),
        (
            "admin",
            "nonce",
            "56681010B753E1ABE52C449D0AAB291B28F1808A3A91B6BAEAA726883BAAD4B0",
            "db00092159754fc8a37b657b964b7f56",
            "d4450458f96f08ec17f996d9844db796",
            "1f521164ce7a8759eae06d3018c43e22",
        ),
        (
            "admin",
            "nonce",
            "2BDA2998D9B0EE197DA142A0447F6725",
            "e4b86ba438aae25e5383647cd55d0504",
            "d4450458f96f08ec17f996d9844db796",
            "bd53c4e1996c9d4dfb2d10be281f9f8f",
        ),
        (
            "admin",
            "0123456789abcdef0123456789abcdef",
            "7124C008CA67E047512F8120C47BB854",
            "2314ba2452e0f1d4971f24c40353dd74",
            "7dd2ae34d7265dafa853acf7c531aa67",
            "dc9194b3712b84ff064d3f713bc1daa4",
        ),
        (
            "admin",
            "0123456789abcdef0123456789abcdef",
            "7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE",
            "db163415195bc13f1fe205293ed7a6c8",
            "7dd2ae34d7265dafa853acf7c531aa67",
            "79a9c09deeebb64901adf4d1d0a029cb",
        ),
    ],
    ids=["md5", "sha256", "wrong_password", "realistic_md5", "realistic_sha256"],
)
def test_key_known_answers(
    username: str, nonce: str, hashed: str, key: str, iv: str, hello: str
) -> None:
    """Test the key, the vector and a ciphertext of the known key exchanges."""
    cipher = media._media_cipher(username, nonce, hashed)

    assert (cipher[0].hex(), cipher[1].hex()) == (key, iv)
    assert aes_cbc_encrypt(*cipher, b"hello").hex() == hello
    assert media._decrypt(cipher, bytes.fromhex(hello)) == b"hello"


@pytest.mark.parametrize("hashed", ["", "A1234B3161B4FBFDFB96DD576B65BBEA"])
def test_key_known_answer_without_account(hashed: str) -> None:
    """Test the key of media announced without an account, whatever the password.

    Such media is keyed with the secret every firmware shares, in place of
    the hashed password.
    """
    cipher = media._key_exchange(
        {"key-exchange": 'username="none" nonce="nonce"'}, hashed
    )

    assert (cipher[0].hex(), cipher[1].hex()) == (
        "5d3ea6721fb789544c86a0e91a574e45",
        "71cda8ecaf172f909cfe0a57cc07e56c",
    )
    assert cipher == (
        hashlib.md5(b"nonce:TPL075526460603").digest(),
        hashlib.md5(b"none:nonce").digest(),
    )
    assert aes_cbc_encrypt(*cipher, b"hello").hex() == (
        "8458b0f5a5d013c8df14a8d0b2b0e00b"
    )
    assert media._decrypt(
        cipher, bytes.fromhex("8458b0f5a5d013c8df14a8d0b2b0e00b")
    ) == (b"hello")


def test_key_exchange_of_an_account() -> None:
    """Test that the key of an account named in the key exchange takes the password."""
    assert (
        media._key_exchange(
            {"key-exchange": 'username="admin" nonce="nonce"'},
            "A1234B3161B4FBFDFB96DD576B65BBEA",
        )
        == CIPHER_KEY
    )


@pytest.mark.parametrize("index", sorted(CIPHERTEXTS))
def test_cipher_known_answers(index: int) -> None:
    """Test the known ciphertexts of messages, both ways."""
    message = bytes([index]) * (100 + index)

    assert aes_cbc_encrypt(*CIPHER_KEY, message).hex() == CIPHERTEXTS[index]
    assert media._decrypt(CIPHER_KEY, bytes.fromhex(CIPHERTEXTS[index])) == message


def test_cipher_known_stream() -> None:
    """Test the known ciphertext of a transport stream, and of a wrong password."""
    stream = media._decrypt(CIPHER_KEY, TS_CIPHERTEXT)

    assert (len(stream), hashlib.sha256(stream).hexdigest()) == (564, TS_SHA256)
    assert TapoKasaAudioExtractor().feed(stream) == [
        TapoKasaAudioChunk(
            codec=TapoKasaAudioCodec.ALAW, pts=None, data=bytes(range(175))
        )
    ]
    with pytest.raises(TapoKasaAuthError):
        media._decrypt(CIPHER_KEY, WRONG_CIPHERTEXT)


@pytest.mark.parametrize("body", [b"", bytes(15)], ids=["empty", "not_whole_blocks"])
def test_cipher_refuses_malformed_bodies(body: bytes) -> None:
    """Test bodies that cannot be AES ciphertexts."""
    with pytest.raises(TapoKasaResponseError):
        media._decrypt(CIPHER_KEY, body)


async def test_known_part_on_the_wire(wire: MediaWire) -> None:
    """Test that the known part, sent as it is, gives the known sample."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Open a session by a raw message, then send the known part."""
        yield connection.message(
            {
                "type": "response",
                "seq": request["seq"],
                "params": {"error_code": 0, "session_id": 7},
            }
        )
        yield PART_HEAD + TS_CIPHERTEXT
        yield connection.finished(session="7")

    wire.password, wire.forms, wire.offer, wire.key_nonce = (
        "cloud",
        ("md5",),
        None,
        "nonce",
    )
    wire.scripts["download"] = script
    async with TapoKasaMediaSession(HOST, "cloud", timeout=1) as session:
        payloads = await collect(session.async_download(START, END, user_id=USER_ID))

    assert [hashlib.sha256(payload).hexdigest() for payload in payloads] == [TS_SHA256]
    assert hashlib.sha256(PART_HEAD + TS_CIPHERTEXT).hexdigest() == (
        "0ed915593af77bc864eca9496bd6f8e5c84967d4e6de9e6703247d3753416c78"
    )


@pytest.mark.parametrize("operation", ["download", "thumbnail"])
async def test_wrong_password_detected_by_the_cipher(
    wire: MediaWire, operation: str
) -> None:
    """Test a part encrypted with the key of another password.

    The refusal reaches the caller even for a thumbnail, which is otherwise
    allowed to be missing.
    """
    wire.password, wire.forms, wire.offer, wire.key_nonce = (
        "cloud",
        ("md5",),
        None,
        "nonce",
    )
    wire.scripts["download"] = scripted(PART_HEAD + WRONG_CIPHERTEXT)

    async with TapoKasaMediaSession(HOST, "cloud", timeout=1) as session:
        with pytest.raises(TapoKasaAuthError):
            await (
                collect(session.async_download(START, END, user_id=USER_ID))
                if operation == "download"
                else session.async_thumbnail(START, user_id=USER_ID)
            )


@pytest.mark.parametrize(
    ("form", "offer"), [("md5", None), ("sha256", "3")], ids=["md5", "sha256"]
)
async def test_digest_on_the_wire(
    wire: MediaWire, monkeypatch: pytest.MonkeyPatch, form: str, offer: str | None
) -> None:
    """Test that the known Authorization header travels as computed."""
    monkeypatch.setattr(media, "token_hex", lambda size: DIGEST_CNONCE)
    wire.password, wire.forms, wire.offer = DIGEST_PASSWORD, (form,), offer
    wire.nonce = DIGEST_CHALLENGE["nonce"]

    async with TapoKasaMediaSession(HOST, DIGEST_PASSWORD, timeout=1) as session:
        await session.async_snapshot(user_id=USER_ID)

    assert wire.last.heads[1]["authorization"] == AUTHORIZATIONS[form]
    assert wire.last.form == form


async def test_login_request(wire: MediaWire) -> None:
    """Test the heads of the login of a camera and the connection it opens."""
    async with media_session(port=8801) as session:
        assert await session.async_snapshot(user_id=USER_ID) == JPEG

    assert wire.dials == [(HOST, 8801, 64 * 1024)]
    assert len(wire.connections) == 1
    assert wire.last.lines == ["POST /stream HTTP/1.1"] * 2
    first, second = wire.last.heads
    assert first == {
        "content-type": "multipart/mixed;boundary=--client-stream-boundary--",
        "connection": "keep-alive",
        "content-length": "-1",
    }
    assert second.keys() == {*first, "authorization"}
    assert wire.last.form == "sha256"
    assert wire.last.closed


@pytest.mark.parametrize(
    ("forms", "offer", "glue", "accepted"),
    [
        (("sha256",), "3", False, ["sha256"]),
        (("md5",), "3", True, [None, "md5"]),
        (("md5",), None, True, ["md5"]),
        (("md5",), "2", True, ["md5"]),
    ],
    ids=["sha256", "md5_after_sha256", "md5_only", "other_offer"],
)
async def test_login_password_forms(
    wire: MediaWire,
    forms: tuple[str, ...],
    offer: str | None,
    glue: bool,
    accepted: list[str | None],
) -> None:
    """Test the forms tried, one connection each, until the device accepts one."""
    wire.forms, wire.offer, wire.glue = forms, offer, glue

    async with media_session() as session:
        assert await session.async_snapshot(user_id=USER_ID) == JPEG

    assert [connection.form for connection in wire.connections] == accepted
    assert wire.connections[0].closed


@pytest.mark.parametrize(
    ("forms", "offer", "attempts"),
    [((), "3", 2), (("sha256",), None, 1), ((), None, 1)],
    ids=["wrong_password", "sha256_not_offered", "wrong_password_md5_only"],
)
async def test_login_refused(
    wire: MediaWire, forms: tuple[str, ...], offer: str | None, attempts: int
) -> None:
    """Test that the last refused form raises an authentication error."""
    wire.forms, wire.offer = forms, offer

    async with media_session() as session:
        with pytest.raises(TapoKasaAuthError) as raised:
            await session.async_snapshot(user_id=USER_ID)
    await wire.settle()

    assert str(raised.value) == "Credentials refused by the device"
    assert len(wire.connections) == attempts
    assert all(connection.closed for connection in wire.connections)


@pytest.mark.parametrize(
    "head",
    [
        b"HTTP/1.1 200 OK\r\n\r\n",
        b"HTTP/1.1 401 Unauthorized\r\n\r\n",
        b'HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Digest realm="x"\r\n\r\n',
        b'HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Digest realm="\x01", '
        b'nonce="n"\r\n\r\n',
        b"garbage\r\n\r\n",
        b"HTTP/1.1 four-o-one\r\n\r\n",
        b"HTTP/1.1 " + b"4" * 5000 + b"\r\n\r\n",
        b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Digest "
        + b"a" * 60000
        + b"\r\n\r\n",
    ],
    ids=[
        "no_challenge",
        "no_header",
        "no_nonce",
        "unprintable",
        "not_http",
        "status_not_a_number",
        "status_too_long",
        "challenge_too_long",
    ],
)
async def test_login_bad_challenge(wire: MediaWire, head: bytes) -> None:
    """Test a first answer that is not a usable digest challenge."""
    wire.heads[0] = head

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await session.async_snapshot(user_id=USER_ID)
    await wire.settle()

    assert wire.last.closed


@pytest.mark.parametrize(
    "head",
    [
        b"HTTP/1.1 403 Forbidden\r\n\r\n",
        b"HTTP/1.1 200 OK\r\n\r\n",
        b'HTTP/1.1 200 OK\r\nKey-Exchange: username="admin"\r\n\r\n',
        b'HTTP/1.1 200 OK\r\nKey-Exchange: nonce="abc"\r\n\r\n',
        b'HTTP/1.1 200 OK\r\nKey-Exchange: username="admin" nonce="'
        + b"a" * 3000
        + b'"\r\n\r\n',
    ],
    ids=[
        "forbidden",
        "no_key_exchange",
        "no_nonce",
        "no_username",
        "key_exchange_too_long",
    ],
)
async def test_login_bad_acceptance(wire: MediaWire, head: bytes) -> None:
    """Test a second answer that neither refuses nor accepts properly."""
    wire.heads[1] = head

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await session.async_snapshot(user_id=USER_ID)
    await wire.settle()

    assert wire.last.closed


def test_header_pairs_in_linear_time() -> None:
    """Test that a long run of key characters is scanned once.

    A pattern tried again from each character of the run would take minutes
    here, far beyond the time limit of a session.
    """
    start = time.monotonic()
    assert media._PAIR.findall("a" * 200_000 + "=b") == [("a" * 200_000, "", "b")]
    assert time.monotonic() - start < 1


async def test_login_connection_closed(wire: MediaWire) -> None:
    """Test a device that closes the connection instead of answering."""
    wire.heads[0] = b""

    async with media_session() as session:
        with pytest.raises(TapoKasaConnectionError):
            await session.async_snapshot(user_id=USER_ID)


async def test_login_head_too_long(wire: MediaWire) -> None:
    """Test a head that never ends within the reading limit."""
    wire.heads[0] = b"HTTP/1.1 401 Unauthorized\r\nX-Filler: " + b"x" * 70000

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await session.async_snapshot(user_id=USER_ID)


async def test_connection_refused(wire: MediaWire) -> None:
    """Test a port on which nothing listens."""
    wire.refuse = ConnectionRefusedError()

    async with media_session() as session:
        with pytest.raises(TapoKasaConnectionError) as raised:
            await session.async_snapshot(user_id=USER_ID)

    assert isinstance(raised.value.__cause__, ConnectionRefusedError)


async def test_connection_time_limit(wire: MediaWire) -> None:
    """Test a connection that never completes."""
    wire.hang = True

    async with media_session(timeout=0.05) as session:
        with pytest.raises(TapoKasaTimeoutError):
            await session.async_snapshot(user_id=USER_ID)


async def test_child_of_a_hub(wire: MediaWire) -> None:
    """Test that a child is addressed by its device id and the player id."""
    async with media_session(child_id=CHILD_ID) as session:
        await session.async_snapshot(user_id=USER_ID)
        await collect(aiter_head(session.async_live(), 1))
    await wire.settle()

    snapshot, live = wire.connections
    player = snapshot.heads[0]["x-client-uuid"]
    assert player == str(session.player)
    assert snapshot.lines[0] == (
        f"POST /stream?deviceId={CHILD_ID}&playerId={player}&type=sdvod&start_time="
        " HTTP/1.1"
    )
    assert snapshot.heads[1]["x-client-uuid"] == player
    assert snapshot.requests[0]["params"]["download"]["player_id"] == player
    assert live.lines[0] == (
        f"POST /stream?deviceId={CHILD_ID}&playerId={player}&type=video HTTP/1.1"
    )


async def aiter_head(stream: AsyncGenerator[bytes], count: int) -> AsyncIterator[bytes]:
    """Yield the first payloads of a stream, then close it."""
    async with aclosing(stream):
        async for payload in stream:
            yield payload
            count -= 1
            if not count:
                return


async def test_snapshot(wire: MediaWire) -> None:
    """Test the request of a snapshot and the parts around it."""
    async with media_session() as session:
        assert await session.async_snapshot(user_id=USER_ID) == JPEG
        assert await session.async_snapshot(user_id=7) == JPEG
    await wire.settle()

    assert len(wire.connections) == 1
    first, second = wire.last.requests
    request = wire.last.parts[0]
    assert request.headers == {
        "content-type": "application/json",
        "content-length": str(len(request.body)),
        "x-data-window-size": "50",
    }
    assert json.loads(request.body) == first
    assert request.body == json.dumps(first, separators=(",", ":")).encode()
    assert first == {
        "type": "request",
        "seq": first["seq"],
        "params": {
            "download": {
                "client_id": USER_ID,
                "channels": [0],
                "media_type": 3,
                "start_time": first["params"]["download"]["start_time"],
                "player_id": first["params"]["download"]["player_id"],
            },
            "method": "get",
        },
    }
    assert 1000 <= first["seq"] < 0x8000
    assert second["seq"] == (first["seq"] - 999) % (0x8000 - 1000) + 1000
    assert second["params"]["download"]["client_id"] == 7
    assert first["params"]["download"]["start_time"].isdecimal()
    assert not wire.last.acks


async def test_sequence_numbers_wrap(wire: MediaWire) -> None:
    """Test that the request sequence wraps within its range."""
    session = media_session()
    session._seq = 0x7FFF

    async with session:
        await session.async_snapshot(user_id=USER_ID)
    await wire.settle()

    assert wire.last.requests[0]["seq"] == 1000


@pytest.mark.parametrize("code", [-52405, -40106])
async def test_snapshot_refused(wire: MediaWire, code: int) -> None:
    """Test a refused snapshot, which reports the code and drops the connection."""
    wire.scripts["download"] = lambda connection, request: [
        connection.response(request, code=code)
    ]

    async with media_session() as session:
        with pytest.raises(TapoKasaDeviceError) as raised:
            await session.async_snapshot(user_id=USER_ID)
        await wire.settle()
        assert wire.last.closed

    assert (raised.value.code, raised.value.method) == (code, "download")
    assert str(raised.value) == f"download failed with code {code}"


@pytest.mark.parametrize(
    ("params", "code"),
    [({"error_code": "busy"}, -100000), ({"error_code": [1]}, -100000), ({}, -7)],
    ids=["code_not_an_integer", "code_unhashable", "code_at_the_top"],
)
async def test_refusal_codes(wire: MediaWire, params: JsonObject, code: int) -> None:
    """Test codes read at the top of a response, or that are no integers."""
    wire.scripts["download"] = lambda connection, request: [
        connection.message(
            {
                "type": "response",
                "seq": request["seq"],
                "params": params,
                "error_code": -7,
            }
        )
    ]

    async with media_session() as session:
        with pytest.raises(TapoKasaDeviceError) as raised:
            await session.async_snapshot(user_id=USER_ID)

    assert raised.value.code == code


async def test_snapshot_without_image(wire: MediaWire) -> None:
    """Test a snapshot stream that ends without an image."""
    wire.scripts["download"] = lambda connection, request: [
        connection.response(request),
        connection.part(TS_PAYLOADS[0]),
        connection.finished(),
    ]

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await session.async_snapshot(user_id=USER_ID)


async def test_snapshot_silence(wire: MediaWire) -> None:
    """Test a device that accepts a snapshot and sends nothing more."""
    wire.scripts["download"] = scripted()

    async with media_session(timeout=0.05) as session:
        with pytest.raises(TapoKasaTimeoutError):
            await session.async_snapshot(user_id=USER_ID)
        await wire.settle()
        assert wire.last.closed


async def test_no_response(wire: MediaWire) -> None:
    """Test a device that never answers the request."""
    wire.scripts["download"] = scripted(respond=False)

    async with media_session(timeout=0.05) as session:
        with pytest.raises(TapoKasaTimeoutError):
            await session.async_snapshot(user_id=USER_ID)


async def test_response_without_stream(wire: MediaWire) -> None:
    """Test a response that opens no stream."""
    wire.scripts["download"] = lambda connection, request: [
        connection.message({"type": "response", "seq": request["seq"]}, session="")
    ]

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await session.async_snapshot(user_id=USER_ID)


async def test_thumbnails(wire: MediaWire) -> None:
    """Test thumbnails of several recordings on one connection."""
    async with media_session() as session:
        assert await session.async_thumbnail(START, user_id=7) == JPEG
        assert await session.async_thumbnail(END, user_id=USER_ID) == JPEG
    await wire.settle()

    assert len(wire.connections) == 1
    assert [request["params"]["download"] for request in wire.last.requests] == [
        {
            "client_id": client,
            "channels": [0],
            "media_type": 2,
            "start_time": str(start),
            "player_id": wire.last.requests[0]["params"]["download"]["player_id"],
        }
        for client, start in ((7, START), (USER_ID, END))
    ]


async def test_thumbnail_missing(wire: MediaWire) -> None:
    """Test a recording without thumbnail, which keeps the connection."""
    images = iter((False, True))

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Open the download, with its thumbnail only on the second request."""
        yield connection.response(request)
        if next(images):
            yield connection.part(JPEG, kind="image/jpeg")
            yield connection.finished()

    wire.scripts["download"] = script

    async with media_session(timeout=0.05) as session:
        assert await session.async_thumbnail(START, user_id=USER_ID) is None
        assert await session.async_thumbnail(START, user_id=USER_ID) == JPEG

    assert len(wire.connections) == 1


@pytest.mark.parametrize(
    ("code", "error"),
    [(-40106, None), (-52417, TapoKasaDeviceError)],
    ids=["refused", "busy"],
)
async def test_thumbnail_refused(
    wire: MediaWire, code: int, error: type[Exception] | None
) -> None:
    """Test that only a busy device raises for a thumbnail."""
    wire.scripts["download"] = lambda connection, request: [
        connection.response(request, code=code)
    ]

    async with media_session() as session:
        if error is None:
            assert await session.async_thumbnail(START, user_id=USER_ID) is None
            assert await session.async_thumbnail(START, user_id=USER_ID) is None
            assert len(wire.connections) == 1
        else:
            with pytest.raises(error):
                await session.async_thumbnail(START, user_id=USER_ID)


async def test_thumbnail_connection_lost(wire: MediaWire) -> None:
    """Test that a broken connection is reported even for a thumbnail."""
    wire.scripts["download"] = scripted(None)

    async with media_session() as session:
        with pytest.raises(TapoKasaConnectionError):
            await session.async_thumbnail(START, user_id=USER_ID)


async def test_download(wire: MediaWire) -> None:
    """Test a recording downloaded to its end, twice on one connection."""
    async with media_session() as session:
        assert await collect(
            session.async_download(START, END, user_id=USER_ID)
        ) == list(TS_PAYLOADS)
        assert await collect(
            session.async_download(START, END, user_id=USER_ID)
        ) == list(TS_PAYLOADS)
    await wire.settle()

    assert len(wire.connections) == 1
    request = wire.last.requests[0]
    assert request["params"] == {
        "download": {
            "client_id": USER_ID,
            "channels": [0],
            "media_type": 0,
            "start_time": str(START),
            "end_time": str(END),
            "player_id": request["params"]["download"]["player_id"],
        },
        "method": "get",
    }
    assert wire.last.parts[0].headers["x-data-window-size"] == "200"


async def test_download_acknowledgements(wire: MediaWire) -> None:
    """Test that the end of each window of data parts is acknowledged."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Open the download and send more parts than one window holds."""
        yield connection.response(request)
        for sequence in range(199, 402):
            yield connection.part(TS_PAYLOADS[0], sequence=sequence)
        yield connection.finished()

    wire.scripts["download"] = script
    async with media_session() as session:
        assert len(await collect(session.async_download(START, END, user_id=0))) == 203
        await wire.settle()

    acks = wire.last.acks
    assert [ack.headers for ack in acks] == [
        {"x-session-id": "1", "x-data-received": str(received), "content-length": "65"}
        for received in (200, 400)
    ]
    assert {ack.body for ack in acks} == {
        b'{"type":"notification","params":{"event_type":"stream_sequence"}}'
    }


async def test_download_skips_other_streams(wire: MediaWire) -> None:
    """Test that parts of other requests and streams are skipped."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Mix parts and messages of other requests and streams with the download."""
        yield connection.part(b"early", session="5", encrypt=False)
        yield connection.message({"type": "response", "seq": request["seq"] + 1})
        yield connection.message({"type": "notification"})
        yield connection.response(request)
        yield connection.part(b"other", session="5", encrypt=False)
        yield connection.finished(session="5")
        yield connection.message({"type": "notification", "params": {}})
        yield connection.part(b"note", kind="text/plain", encrypt=False)
        yield connection.part(TS_PAYLOADS[2], session="5", encrypt=False).replace(
            b"X-If-Encrypt: 0", b"X-Data-Sequence: " + b"2" * 5000
        )
        yield connection.part(TS_PAYLOADS[1])
        yield connection.message(
            {
                "type": "notification",
                "params": {"event_type": "stream_status", "status": "finished"},
            },
            session="",
        )

    wire.scripts["download"] = script
    async with media_session() as session:
        assert await collect(session.async_download(START, END, user_id=0)) == [
            TS_PAYLOADS[1]
        ]


async def test_download_error_during_stream(wire: MediaWire) -> None:
    """Test a stream the device interrupts with an error response."""
    wire.scripts["download"] = lambda connection, request: [
        connection.response(request),
        connection.part(TS_PAYLOADS[0]),
        connection.message(
            {"type": "response", "params": {"error_code": -52435, "session_id": "1"}}
        ),
    ]

    async with media_session() as session:
        stream = session.async_download(START, END, user_id=0)
        assert await anext(stream) == TS_PAYLOADS[0]
        with pytest.raises(TapoKasaDeviceError) as raised:
            await anext(stream)

    assert raised.value.code == -52435


async def test_download_connection_lost(wire: MediaWire) -> None:
    """Test a device that closes the connection, then a new one for the next."""
    wire.scripts["download"] = scripted(None)

    async with media_session() as session:
        with pytest.raises(TapoKasaConnectionError):
            await collect(session.async_download(START, END, user_id=0))
        wire.scripts["download"] = lambda connection, request: [
            connection.response(request),
            connection.finished(),
        ]
        assert await collect(session.async_download(START, END, user_id=0)) == []

    assert len(wire.connections) == 2


async def test_reconnect_after_device_closed(wire: MediaWire) -> None:
    """Test that a connection the device closed after a stream is not reused."""
    wire.scripts["download"] = lambda connection, request: [
        *download_actions(connection, request),
        None,
    ]

    async with media_session() as session:
        await collect(session.async_download(START, END, user_id=0))
        await wire.settle()
        await collect(session.async_download(START, END, user_id=0))

    assert len(wire.connections) == 2


def download_actions(connection: MediaConnection, request: JsonObject) -> list[bytes]:
    """Return the parts of a short recording."""
    return [
        connection.response(request),
        connection.part(TS_PAYLOADS[0]),
        connection.finished(),
    ]


async def test_download_silence(wire: MediaWire) -> None:
    """Test a device that stops sending in the middle of a recording."""
    wire.scripts["download"] = scripted()

    async with media_session(timeout=0.05) as session:
        with pytest.raises(TapoKasaTimeoutError):
            await collect(session.async_download(START, END, user_id=0))


@pytest.mark.parametrize(
    "part",
    [
        b"--device-stream-boundary--\r\nContent-Type: video/mp2t\r\n\r\n",
        b"--device-stream-boundary--\r\nContent-Length: 9000000\r\n\r\n",
        b"--device-stream-boundary--\r\nContent-Length: \xb2\r\n\r\n",
        b"--device-stream-boundary--\r\nContent-Length: " + b"1" * 5000 + b"\r\n\r\n",
        b"--device-stream-boundary--\r\nContent-Length: 5\r\nX-If-Encrypt: 1"
        b"\r\nX-Session-Id: 1\r\n\r\nshort",
        b"--device-stream-boundary--\r\nContent-Type: application/json\r\n"
        b"Content-Length: 8\r\n\r\nnot json",
        b"--device-stream-boundary--\r\nContent-Type: application/json\r\n"
        b"Content-Length: 2\r\n\r\n[]",
        b"--device-stream-boundary--\r\nContent-Type: application/json\r\n"
        b"Content-Length: 60000\r\n\r\n" + b"[" * 60000,
        b"--device-stream-boundary--\r\nContent-Type: application/json\r\n"
        b"Content-Length: 421\r\n\r\n" + b'{"a":' * 70 + b"0" + b"}" * 70,
        b"--device-stream-boundary--\r\nContent-Type: application/json\r\n"
        b"Content-Length: 70000\r\n\r\n" + b" " * 70000,
        b"x" * 70000,
    ],
    ids=[
        "no_length",
        "too_long",
        "length_not_a_number",
        "length_too_many_digits",
        "not_whole_blocks",
        "not_json",
        "json_not_an_object",
        "json_too_deep",
        "json_nested_beyond_any_answer",
        "json_too_long",
        "no_boundary",
    ],
)
async def test_download_malformed_part(wire: MediaWire, part: bytes) -> None:
    """Test parts the session refuses to read."""
    wire.scripts["download"] = scripted(part)

    async with media_session() as session:
        with pytest.raises(TapoKasaResponseError):
            await collect(session.async_download(START, END, user_id=0))
        await wire.settle()
        assert wire.last.closed


async def test_encrypted_messages(wire: MediaWire) -> None:
    """Test JSON messages that come encrypted."""
    wire.scripts["download"] = lambda connection, request: [
        connection.message(
            {
                "type": "response",
                "seq": request["seq"],
                "params": {"error_code": 0, "session_id": "3"},
            },
            encrypt=True,
        ),
        connection.part(TS_PAYLOADS[2], session="3"),
        connection.message(
            {
                "type": "notification",
                "params": {"event_type": "stream_status", "status": "finished"},
            },
            session="3",
            encrypt=True,
        ),
    ]

    async with media_session() as session:
        assert await collect(session.async_download(START, END, user_id=0)) == [
            TS_PAYLOADS[2]
        ]


@pytest.mark.parametrize(
    ("boundary", "announce"),
    [(b"--other-boundary--", True), (b"--device-stream-boundary--", False)],
    ids=["announced", "default"],
)
async def test_device_boundary(
    wire: MediaWire, boundary: bytes, announce: bool
) -> None:
    """Test the boundary the device announces, and the default one."""
    wire.boundary, wire.announce_boundary = boundary, announce

    async with media_session() as session:
        assert await collect(session.async_download(START, END, user_id=0)) == list(
            TS_PAYLOADS
        )


async def test_media_without_account(wire: MediaWire) -> None:
    """Test a device that announces media without an account in its key exchange.

    The parts it marks encrypted are keyed with the secret the firmware
    shares in place of the password: a still and a recording are decrypted,
    a part in clear is taken as it is, and a padding that does not check out
    reports a key that is not the one of the device.
    """
    wire.key_user = "none"

    async with media_session() as session:
        assert await session.async_snapshot(user_id=USER_ID) == JPEG
        assert await collect(session.async_download(START, END, user_id=0)) == list(
            TS_PAYLOADS
        )
        wire.scripts["download"] = lambda connection, request: [
            connection.response(request),
            connection.part(JPEG, kind="image/jpeg", encrypt=False),
            connection.finished(),
        ]
        assert await session.async_snapshot(user_id=USER_ID) == JPEG
        wire.scripts["download"] = scripted(ENCRYPTED_IMAGE)
        with pytest.raises(TapoKasaAuthError):
            await session.async_snapshot(user_id=USER_ID)


async def test_download_left_early(wire: MediaWire) -> None:
    """Test a consumer that leaves a recording, which aborts the connection."""
    async with media_session() as session:
        assert await collect(
            aiter_head(session.async_download(START, END, user_id=0), 2)
        ) == list(TS_PAYLOADS[:2])
        await wire.settle()
        assert wire.last.closed
        assert await session.async_snapshot(user_id=USER_ID) == JPEG

    assert len(wire.connections) == 2


async def test_live(wire: MediaWire) -> None:
    """Test the live preview until the consumer leaves."""
    async with media_session() as session:
        payloads = await collect(aiter_head(session.async_live(), 7))
        await wire.settle()
        assert wire.last.closed
        await collect(aiter_head(session.async_live(hd=False), 1))
    await wire.settle()

    assert payloads == [TS_PAYLOADS[index % 5] for index in range(7)]
    assert [connection.requests[0]["params"] for connection in wire.connections] == [
        {
            "preview": {
                "audio": ["default"],
                "channels": [0],
                "resolutions": [resolution],
            },
            "method": "get",
        }
        for resolution in ("HD", "VGA")
    ]
    assert wire.last.parts[0].headers["x-data-window-size"] == "50"


async def test_live_ended_by_the_device(wire: MediaWire) -> None:
    """Test a preview the device ends, which keeps the connection."""
    wire.scripts["preview"] = download_actions

    async with media_session() as session:
        assert await collect(session.async_live()) == [TS_PAYLOADS[0]]
        assert await collect(session.async_live()) == [TS_PAYLOADS[0]]

    assert len(wire.connections) == 1


async def test_live_cancelled(wire: MediaWire) -> None:
    """Test that cancelling the consumer of a preview aborts the connection."""
    received = asyncio.Event()

    async def consume(session: TapoKasaMediaSession) -> None:
        """Read the preview and signal the first segment received."""
        async for _ in session.async_live():
            received.set()

    async with media_session() as session:
        task = asyncio.create_task(consume(session))
        await received.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await wire.settle()
        assert wire.last.closed
        assert await session.async_snapshot(user_id=USER_ID) == JPEG


async def test_kind_switch(wire: MediaWire) -> None:
    """Test that a stream of another kind gets a connection of its own."""
    async with media_session() as session:
        await session.async_snapshot(user_id=USER_ID)
        await session.async_thumbnail(START, user_id=USER_ID)
        await session.async_snapshot(user_id=USER_ID)
    await wire.settle()

    assert [connection.closed for connection in wire.connections] == [True] * 3
    assert [len(connection.requests) for connection in wire.connections] == [1, 1, 1]


async def test_operations_wait_for_each_other(wire: MediaWire) -> None:
    """Test that concurrent operations run one after the other."""
    async with media_session() as session:
        assert list(
            await asyncio.gather(
                session.async_snapshot(user_id=USER_ID),
                session.async_snapshot(user_id=USER_ID),
            )
        ) == [JPEG, JPEG]

    assert len(wire.connections) == 1
    assert len(wire.last.requests) == 2


async def test_session_must_be_entered(wire: MediaWire) -> None:
    """Test that operations need the context, and none runs after it."""
    session = media_session()

    with pytest.raises(TapoKasaConnectionError):
        await session.async_snapshot(user_id=USER_ID)
    async with session:
        await session.async_snapshot(user_id=USER_ID)
    await wire.settle()
    assert wire.last.closed
    with pytest.raises(TapoKasaConnectionError):
        await session.async_snapshot(user_id=USER_ID)
    async with session:
        pass

    assert len(wire.connections) == 1


async def test_exit_while_connecting(wire: MediaWire) -> None:
    """Test that a connection opened after the session was left is not kept."""
    session = media_session()
    async with session:
        snapshot = asyncio.create_task(session.async_snapshot(user_id=USER_ID))
        while not wire.connections:
            await asyncio.sleep(0)
    with pytest.raises(TapoKasaConnectionError):
        await snapshot
    await wire.settle()

    assert session._link is None
    assert wire.last.closed
    assert wire.last.requests == []


async def test_exit_closes_an_open_stream(wire: MediaWire) -> None:
    """Test that leaving the session ends a stream still being read."""
    async with media_session() as session:
        stream = session.async_live()
        await anext(stream)
    await wire.settle()

    assert wire.last.closed
    with pytest.raises(TapoKasaConnectionError):
        await collect(stream)


async def test_exit_with_unresponsive_close(
    wire: MediaWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that a close the socket never confirms is cut by the time limit."""
    async with media_session(timeout=0.05) as session:
        await session.async_snapshot(user_id=USER_ID)
        link = session._link
        assert link is not None
        monkeypatch.setattr(link.writer, "wait_closed", asyncio.Event().wait)

    assert link.writer.transport.is_closing()


async def test_exit_with_reset_close(
    wire: MediaWire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test that a connection the device resets while it closes ends the session."""

    async def reset() -> None:
        """Fail the close as a reset by the device does."""
        raise ConnectionResetError

    async with media_session() as session:
        await session.async_snapshot(user_id=USER_ID)
        link = session._link
        assert link is not None
        monkeypatch.setattr(link.writer, "wait_closed", reset)

    assert link.writer.transport.is_closing()
    assert session._link is None


async def test_talk(wire: MediaWire, no_drain: None) -> None:
    """Test the speaker stream: request, header, packets, pacing and close.

    Chunks that do not end on a frame are gathered, so that every frame but
    the last one carries 40 ms of audio.
    """
    loop = asyncio.get_running_loop()
    start = loop.time()

    async with media_session() as session:
        await session.async_talk(feed(bytes(range(200)) * 5, b"", bytes(1000)))
        await wire.settle()
        assert wire.last.closed

    elapsed = loop.time() - start
    assert wire.last.requests == [
        {
            "type": "request",
            "seq": wire.last.requests[0]["seq"],
            "params": {"talk": {"mode": "aec"}, "method": "get"},
        }
    ]
    assert wire.last.parts[0].headers["x-data-window-size"] == "500"
    speaker = wire.last.speaker
    assert {tuple(part.headers.items()) for part in speaker} == {
        (
            ("content-type", "audio/mp2t"),
            ("x-if-encrypt", "0"),
            ("x-session-id", "1"),
            ("content-length", str(len(part.body))),
        )
        for part in speaker
    }
    assert speaker[0].body == talk_header()
    chunks = TapoKasaAudioExtractor().feed(b"".join(part.body for part in speaker))
    assert [(chunk.pts, len(chunk.data)) for chunk in chunks] == [
        (samples * 90000 // 8000, size)
        for samples, size in (
            (0, 320),
            (320, 320),
            (640, 320),
            (960, 320),
            (1280, 320),
            (1600, 320),
            (1920, 80),
        )
    ]
    assert b"".join(chunk.data for chunk in chunks) == bytes(range(200)) * 5 + bytes(
        1000
    )
    assert elapsed >= 2000 / 8000 - 0.2 - 0.01
    assert all(
        part.time - speaker[1].time >= samples / 8000 - 0.2 - 0.01
        for part, samples in zip(
            speaker[1:], (0, 320, 640, 960, 1280, 1600, 1920), strict=True
        )
    )


async def test_talk_without_audio(wire: MediaWire) -> None:
    """Test a speaker stream without audio, which only sends the header."""
    async with media_session() as session:
        await session.async_talk(feed())
        await wire.settle()

    assert [part.body for part in wire.last.speaker] == [talk_header()]


async def test_talk_waits_for_the_end_of_playback(wire: MediaWire) -> None:
    """Test that the call returns once the audio sent has played."""
    loop = asyncio.get_running_loop()

    async with media_session() as session:
        start = loop.time()
        await session.async_talk(feed(bytes(800)))
        elapsed = loop.time() - start

    assert elapsed >= 800 / 8000 + 1.0 - 0.01


async def test_talk_after_a_stall(wire: MediaWire, no_drain: None) -> None:
    """Test that audio resuming after a stall starts again from that time."""
    async with media_session() as session:
        await session.async_talk(feed(bytes(320), bytes(320), pause=0.3))
        await wire.settle()

    first, second = wire.last.speaker[1:]
    assert second.time - first.time >= 0.29


async def test_talk_refused(wire: MediaWire) -> None:
    """Test a speaker the device refuses to open."""
    wire.scripts["talk"] = lambda connection, request: [
        connection.response(request, code=-52407)
    ]

    async with media_session() as session:
        with pytest.raises(TapoKasaDeviceError) as raised:
            await session.async_talk(feed(bytes(320)))
        await wire.settle()
        assert wire.last.closed

    assert (raised.value.code, raised.value.method) == (-52407, "talk")


@pytest.mark.parametrize(
    ("action", "error"),
    [
        (None, TapoKasaConnectionError),
        ("finished", TapoKasaConnectionError),
        ("refused", TapoKasaDeviceError),
    ],
    ids=["closed", "finished", "refused"],
)
async def test_talk_interrupted_by_the_device(
    wire: MediaWire, action: str | None, error: type[Exception]
) -> None:
    """Test a device that ends the speaker stream while audio is still coming."""

    def script(
        connection: MediaConnection, request: JsonObject
    ) -> Iterator[MediaAction]:
        """Open the speaker stream, then end it in the way under test."""
        yield connection.response(request)
        yield 0.05
        if action == "finished":
            yield connection.part(TS_PAYLOADS[0], sequence=500)
            yield connection.finished()
        elif action == "refused":
            yield connection.message(
                {
                    "type": "response",
                    "seq": request["seq"],
                    "params": {"error_code": -52405},
                }
            )
        else:
            yield None

    wire.scripts["talk"] = script
    async with media_session() as session:
        with pytest.raises(error):
            await session.async_talk(feed(bytes(320), bytes(320), pause=5))
        await wire.settle()
        assert wire.last.closed


async def test_talk_source_fails(wire: MediaWire) -> None:
    """Test that a failure of the audio source reaches the caller as it is."""

    async def broken() -> AsyncIterator[bytes]:
        """Yield one audio frame, then fail."""
        yield bytes(320)
        raise RuntimeError("source failed")

    async with media_session() as session:
        with pytest.raises(RuntimeError, match="source failed"):
            await session.async_talk(broken())
        await wire.settle()
        assert wire.last.closed


async def test_talk_cancelled(wire: MediaWire) -> None:
    """Test that cancelling a playback closes the speaker stream at once."""
    async with media_session() as session:
        task = asyncio.create_task(session.async_talk(feed(bytes(320), pause=5)))
        while not wire.connections or len(wire.last.speaker) < 2:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await wire.settle()
        assert wire.last.closed
        assert session._link is session._talk is None


async def held_download(wire: MediaWire) -> asyncio.Event:
    """Make recordings stop after their first part until the event is set."""
    release = asyncio.Event()
    wire.scripts["download"] = lambda connection, request: [
        connection.response(request),
        connection.part(TS_PAYLOADS[0], sequence=1),
        release,
        connection.finished(),
    ]
    return release


async def test_talk_next_to_a_download(wire: MediaWire, no_drain: None) -> None:
    """Test a playback on its own connection while a recording holds the shared one.

    The playback neither waits for the recording nor disturbs it: both end
    with everything they carry.
    """
    release = await held_download(wire)

    async with media_session() as session:
        async with aclosing(session.async_download(START, END, user_id=0)) as stream:
            assert await anext(stream) == TS_PAYLOADS[0]
            async with asyncio.timeout(0.5):
                await session.async_talk(feed(bytes(320)))
            assert not wire.connections[0].closed
            release.set()
            assert [payload async for payload in stream] == []
        await wire.settle()

    download, talk = wire.connections
    assert [next(iter(request["params"])) for request in download.requests] == [
        "download"
    ]
    assert [next(iter(request["params"])) for request in talk.requests] == ["talk"]
    assert [part.body for part in talk.speaker][0] == talk_header()
    assert talk.closed


async def test_talk_busy_next_to_a_download(wire: MediaWire) -> None:
    """Test that the device busy with a recording refuses a playback at once."""
    release = await held_download(wire)
    wire.scripts["talk"] = lambda connection, request: [
        connection.response(request, code=-52405)
    ]

    async with media_session() as session:
        async with aclosing(session.async_download(START, END, user_id=0)) as stream:
            assert await anext(stream) == TS_PAYLOADS[0]
            async with asyncio.timeout(0.5):
                with pytest.raises(TapoKasaDeviceError) as raised:
                    await session.async_talk(feed(bytes(320)))
            release.set()
            assert [payload async for payload in stream] == []
        await wire.settle()
        assert session._talk is None

    assert (raised.value.code, raised.value.method) == (-52405, "talk")
    assert wire.last.closed
    assert wire.last.speaker == []


async def test_exit_during_a_talk(wire: MediaWire) -> None:
    """Test that leaving the session closes the speaker connection of a playback."""
    async with media_session() as session:
        task = asyncio.create_task(session.async_talk(feed(bytes(320), pause=5)))
        while not wire.connections or len(wire.last.speaker) < 2:
            await asyncio.sleep(0.01)
    with pytest.raises(TapoKasaConnectionError):
        await task
    await wire.settle()

    assert wire.last.closed
    assert session._link is session._talk is None


async def test_real_sockets(socket_enabled: None) -> None:
    """Test a snapshot, a recording and a refused password over loopback sockets."""
    device = MediaWire()

    async with device.serve() as port:
        async with TapoKasaMediaSession("127.0.0.1", PASSWORD, port=port) as session:
            assert await session.async_snapshot(user_id=USER_ID) == JPEG
            assert await collect(
                session.async_download(START, END, user_id=USER_ID)
            ) == list(TS_PAYLOADS)
            assert await collect(aiter_head(session.async_live(), 3)) == list(
                TS_PAYLOADS[:3]
            )
        async with TapoKasaMediaSession("127.0.0.1", "wrong", port=port) as session:
            with pytest.raises(TapoKasaAuthError):
                await session.async_snapshot(user_id=USER_ID)

    assert not device.errors
    assert [connection.form for connection in device.connections] == [
        "sha256",
        "sha256",
        "sha256",
        None,
        None,
    ]
