"""Tests for the hash and cipher primitives of the Tapo / Kasa client."""

from base64 import b64decode, b64encode
from collections.abc import Callable
from typing import Final
from unittest.mock import patch

from custom_components.tapo_kasa.client import crypto
from custom_components.tapo_kasa.client.crypto import (
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    digest,
    md5_hex,
    sha1_hex,
    sha256_digest,
    sha256_hex,
)
import pytest

# Session key and initialisation vector of a camera session, with a request
# and an answer encrypted under them.
KEY: Final = bytes.fromhex("65c0401253c2753c6e1092ccd70c4e2c")
IV: Final = bytes.fromhex("d7cf15f0780b79244768c9a223070fd8")
REQUEST: Final = (
    b'{"method":"multipleRequest","params":{"requests":[{"method":"getDeviceInfo",'
    b'"params":{"device_info":{"name":["basic_info"]}}}]}}'
)
REQUEST_B64: Final = (
    "bvA+EecTc0f9dV93lt0eHxp4Yug4iBiKS5Cc04URGu4Xek3vVAkHUH/LoQ6scjSALlgUKB8Y7JAY"
    "T+JNmBGI0G2SipTrXln12AU87ACrNSm7D/acWoGPDsXzSti1ANSIl60xcO+Q2Aac+G/MxyvUvb+P"
    "hNnGXk1LTa99MNPSY0vRms9aNFau+Qyx333UhtlT"
)
ANSWER: Final = (
    b'{"result":{"responses":[{"method":"getDeviceInfo","result":{"device_info":'
    b'{"basic_info":{"device_model":"C200"}}},"error_code":0}]},"error_code":0}'
)
ANSWER_B64: Final = (
    "pCdwoIGniNnI/vubz5Nm+A3yTly93txfKunx6xM+hjdoVVXcShV4KdPbkRg6A4as9jF8803g4pDs"
    "/mz2nK3c62nTAQ+BllLMbLU9KYYsnJeGq95N6MwwmGwyi1VxCDP/U3m2d0JjTdBOXSAxytKYReOH"
    "RUWQrADjhQgbyMQTec5VxAwTV25sOB/J1yGS43je26PftOp8JGho7V5x/XJULA=="
)


@pytest.mark.parametrize(
    ("digest", "data", "expected"),
    [
        (md5_hex, "admin", "21232f297a57a5a743894a0e4a801fc3"),
        (md5_hex, "", "d41d8cd98f00b204e9800998ecf8427e"),
        (md5_hex, "test", "098f6bcd4621d373cade4e832627b4f6"),
        (md5_hex, "Sample-Passw0rd!", "cc88e84cdec09b0ec8c52c958077c7ac"),
        (sha1_hex, "admin", "d033e22ae348aeb5660fc2140aec35850c4da997"),
        (sha1_hex, "", "da39a3ee5e6b4b0d3255bfef95601890afd80709"),
        (
            sha256_hex,
            "admin",
            "8c6976e5b5410415bde908bd4dee15dfb167a9c873fc4bb8a81f6f2ab448a918",
        ),
        (
            sha256_hex,
            "Sample-Passw0rd!",
            "c23e32f763e76dd77039f5addc6a95a4a0eaeee124e6681d1e5253a7008255ca",
        ),
    ],
)
def test_hex_digests(digest: Callable[..., str], data: str, expected: str) -> None:
    """Test the digests in both letter cases, for a text and for its bytes."""
    assert digest(data) == expected
    assert digest(data, upper=False) == expected
    assert digest(data, upper=True) == expected.upper()
    assert digest(data.encode()) == expected


def test_hex_digest_of_text_is_utf8() -> None:
    """Test that a text outside ASCII is hashed as UTF-8."""
    assert md5_hex("clé") == md5_hex(b"cl\xc3\xa9")


@pytest.mark.parametrize(
    ("algorithm", "expected"),
    [
        ("md5", "21232f297a57a5a743894a0e4a801fc3"),
        ("sha1", "d033e22ae348aeb5660fc2140aec35850c4da997"),
        ("sha256", "8c6976e5b5410415bde908bd4dee15dfb167a9c873fc4bb8a81f6f2ab448a918"),
    ],
)
def test_binary_digest_joins_its_parts(algorithm: str, expected: str) -> None:
    """Test that a digest covers its parts joined, whatever their number."""
    assert digest(algorithm, b"admin").hex() == expected
    assert digest(algorithm, b"ad", b"", b"min") == bytes.fromhex(expected)
    assert digest(algorithm) == digest(algorithm, b"")


def test_sha256_digest() -> None:
    """Test the binary SHA-256 digest against the hexadecimal one."""
    assert sha256_digest(b"lsk", b"", b"seed").hex() == sha256_hex(b"lskseed")
    assert len(sha256_digest()) == 32


@pytest.mark.parametrize(
    ("algorithm", "for_security"), [("md5", False), ("sha1", False), ("sha256", True)]
)
def test_only_legacy_digests_are_declared_insecure(
    algorithm: str, for_security: bool
) -> None:
    """Test that the legacy algorithms stay usable on a restricted platform."""
    with patch.object(crypto.hashlib, "new", wraps=crypto.hashlib.new) as new:
        digest(algorithm, b"data")

    new.assert_called_once_with(algorithm, b"data", usedforsecurity=for_security)


def test_encrypt_known_answer() -> None:
    """Test the encryption of a request against its known ciphertext."""
    assert b64encode(aes_cbc_encrypt(KEY, IV, REQUEST)).decode() == REQUEST_B64


def test_decrypt_known_answer() -> None:
    """Test the decryption of a known device answer."""
    assert aes_cbc_decrypt(KEY, IV, b64decode(ANSWER_B64)) == ANSWER


@pytest.mark.parametrize("length", [0, 1, 15, 16, 17, 32, 1000])
def test_round_trip(length: int) -> None:
    """Test that padding always adds between one byte and one block."""
    data = bytes(range(256)) * 4
    encrypted = aes_cbc_encrypt(KEY, IV, data[:length])

    assert len(encrypted) == (length // 16 + 1) * 16
    assert aes_cbc_decrypt(KEY, IV, encrypted) == data[:length]


@pytest.mark.parametrize(
    "data",
    [bytes(16), b64decode(ANSWER_B64)[:-16], b"", b"short", bytes(17)],
    ids=["wrong_padding", "truncated", "empty", "partial_block", "block_and_a_byte"],
)
def test_decrypt_rejects(data: bytes) -> None:
    """Test that wrong padding and incomplete blocks raise ValueError."""
    with pytest.raises(ValueError):
        aes_cbc_decrypt(KEY, IV, data)


def test_decrypt_with_wrong_key() -> None:
    """Test that the key of another session is reported as wrong padding."""
    with pytest.raises(ValueError, match="padding"):
        aes_cbc_decrypt(bytes(16), IV, b64decode(ANSWER_B64))


@pytest.mark.parametrize(
    ("key", "iv"),
    [(bytes(32), IV), (bytes(15), IV), (KEY, bytes(15)), (KEY, bytes(32))],
    ids=["long_key", "short_key", "short_iv", "long_iv"],
)
def test_cipher_rejects_sizes(key: bytes, iv: bytes) -> None:
    """Test that only 16-byte keys and vectors are accepted."""
    with pytest.raises(ValueError):
        aes_cbc_encrypt(key, iv, b"data")
    with pytest.raises(ValueError):
        aes_cbc_decrypt(key, iv, bytes(16))
