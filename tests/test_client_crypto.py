"""Tests for the hash and cipher primitives of the Tapo / Kasa client.

Known answers come from a camera session, from the CBC example of NIST SP
800-38A and from hashlib; properties drawn by Hypothesis cover the rest of
the input space. The RSA helpers are checked against the cryptography
package, which reads the PEM text and encrypts as a device would.
"""

from base64 import b64decode, b64encode
from collections.abc import Callable
from contextlib import suppress
from functools import cache
import hashlib
from typing import Final
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from custom_components.tapo_kasa.client import crypto
from custom_components.tapo_kasa.client.crypto import (
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    digest,
    md5_hex,
    rsa_decrypt,
    rsa_private_key,
    rsa_public_pem,
    sha1_hex,
    sha256_digest,
    sha256_hex,
)
from hypothesis import given, strategies as st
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

# Example F.2.1 of NIST SP 800-38A, CBC-AES128: key, vector, four blocks of
# plain text and their encryption.
NIST_KEY: Final = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
NIST_IV: Final = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
NIST_PLAIN: Final = bytes.fromhex(
    "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51"
    "30c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710"
)
NIST_CIPHER: Final = bytes.fromhex(
    "7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2"
    "73bed6b8e3c1743b7116e69e222295163ff1caa1681fac09120eca307586e1a7"
)

# Size in bits of the RSA keys the devices take, and the length of the
# base64 of the public half of such a key.
RSA_BITS: Final = 1024
RSA_PEM_BASE64: Final = 216

# Algorithms of the hexadecimal digests, with the helper of each.
HEX_DIGESTS: Final = (("md5", md5_hex), ("sha1", sha1_hex), ("sha256", sha256_hex))


@cache
def rsa_key() -> RSAPrivateKey:
    """Return an RSA key of the size the devices take, made once for the tests."""
    return rsa_private_key(RSA_BITS)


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


def test_nist_known_answer() -> None:
    """Test the cipher against the CBC example of NIST SP 800-38A.

    The padding adds a whole block to data made of whole blocks, after the
    blocks of the example.
    """
    encrypted = aes_cbc_encrypt(NIST_KEY, NIST_IV, NIST_PLAIN)

    assert encrypted[:64] == NIST_CIPHER
    assert len(encrypted) == 80
    assert aes_cbc_decrypt(NIST_KEY, NIST_IV, encrypted) == NIST_PLAIN


@given(
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=16, max_size=16),
    st.binary(max_size=200),
)
def test_cipher_round_trip_property(key: bytes, iv: bytes, data: bytes) -> None:
    """Test that any data comes back from its encryption, padded to whole blocks."""
    encrypted = aes_cbc_encrypt(key, iv, data)

    assert len(encrypted) == (len(data) // 16 + 1) * 16
    assert aes_cbc_decrypt(key, iv, encrypted) == data


@given(
    st.binary(min_size=16, max_size=16),
    st.binary(min_size=16, max_size=16),
    st.binary(max_size=80),
)
def test_decrypt_is_total(key: bytes, iv: bytes, data: bytes) -> None:
    """Test that decrypting any bytes gives bytes or ValueError, nothing else."""
    with suppress(ValueError):
        assert isinstance(aes_cbc_decrypt(key, iv, data), bytes)


@given(st.binary(max_size=200), st.booleans())
def test_hex_digests_agree_with_hashlib(data: bytes, upper: bool) -> None:
    """Test that every hexadecimal digest is the one of hashlib, in its case."""
    for algorithm, helper in HEX_DIGESTS:
        expected = hashlib.new(algorithm, data).hexdigest()
        assert helper(data, upper=upper) == (expected.upper() if upper else expected)


@given(st.lists(st.binary(max_size=40), max_size=5))
def test_sha256_digest_joins_any_parts(parts: list[bytes]) -> None:
    """Test that the binary digest of parts is the one of their concatenation."""
    assert sha256_digest(*parts) == hashlib.sha256(b"".join(parts)).digest()


def test_rsa_key_the_devices_take() -> None:
    """Test the size and the public exponent of a generated key."""
    key = rsa_key()

    assert (key.key_size, key.public_key().public_numbers().e) == (RSA_BITS, 65537)


def test_rsa_public_pem() -> None:
    """Test the PEM text of a public key: three lines, the base64 unwrapped."""
    pem = rsa_public_pem(rsa_key())
    begin, body, end, last = pem.split("\n")

    assert (begin, end, last) == (
        "-----BEGIN PUBLIC KEY-----",
        "-----END PUBLIC KEY-----",
        "",
    )
    assert len(body) == RSA_PEM_BASE64
    assert b64encode(b64decode(body, validate=True)).decode() == body
    assert isinstance(public := load_pem_public_key(pem.encode()), RSAPublicKey)
    assert public.public_numbers() == rsa_key().public_key().public_numbers()


@given(st.binary(max_size=117))
def test_rsa_round_trip(data: bytes) -> None:
    """Test that data a device encrypts under the public key decrypts back."""
    assert (
        rsa_decrypt(rsa_key(), rsa_key().public_key().encrypt(data, PKCS1v15())) == data
    )


@pytest.mark.parametrize("length", [0, 1, 127, 129, 256])
def test_rsa_decrypt_rejects_lengths(length: int) -> None:
    """Test that data not exactly as long as the key raises ValueError."""
    with pytest.raises(ValueError):
        rsa_decrypt(rsa_key(), bytes(length))


@pytest.mark.parametrize("filler", [0, 1, 255])
def test_rsa_decrypt_wrong_padding(filler: int) -> None:
    """Test that wrong padding raises ValueError or gives other bytes, never data.

    The library may hide a wrong padding behind random bytes, which is why
    the caller checks what it expects of the plain text.
    """
    try:
        plain = rsa_decrypt(rsa_key(), bytes([filler]) * (RSA_BITS // 8))
    except ValueError:
        return
    assert isinstance(plain, bytes)
    assert len(plain) != 32 or plain != bytes(32)
