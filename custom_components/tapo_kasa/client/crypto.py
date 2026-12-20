"""Hash and cipher primitives shared by the modules of the Tapo / Kasa client.

The devices identify a password by a hexadecimal digest whose algorithm and
letter case depend on the firmware and on the service addressed, their
handshakes chain binary digests of several values, and several of their
channels encrypt messages with AES-128 in CBC mode under PKCS#7 padding.
These needs are covered here once, as pure functions without any state, so
the modules that speak those protocols agree on them.

The algorithms are imposed by the devices. MD5 and SHA-1 only serve as
identifiers the firmware expects, never as a protection chosen by the client.
"""

import hashlib
from typing import Final

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

# Block size of AES in bits, which is also the unit of the PKCS#7 padding.
_BLOCK_BITS: Final = 128

# Digest algorithms a platform may restrict although the devices impose them.
_LEGACY_DIGESTS: Final = frozenset({"md5", "sha1"})


def digest(algorithm: str, *parts: bytes) -> bytes:
    """Return the binary digest of byte strings joined together.

    The legacy algorithms are declared as not used for security, so that they
    stay available where the platform restricts them.
    """
    return hashlib.new(
        algorithm, b"".join(parts), usedforsecurity=algorithm not in _LEGACY_DIGESTS
    ).digest()


def sha256_digest(*parts: bytes) -> bytes:
    """Return the binary SHA-256 digest of byte strings joined together."""
    return digest("sha256", *parts)


def _hex_digest(algorithm: str, data: str | bytes, upper: bool) -> str:
    """Return the hexadecimal digest of a text or of bytes in one letter case.

    A text is hashed as UTF-8.
    """
    text = digest(algorithm, data.encode() if isinstance(data, str) else data).hex()
    return text.upper() if upper else text


def md5_hex(data: str | bytes, *, upper: bool = False) -> str:
    """Return the MD5 digest as hexadecimal text, lower case unless asked upper."""
    return _hex_digest("md5", data, upper)


def sha1_hex(data: str | bytes, *, upper: bool = False) -> str:
    """Return the SHA-1 digest as hexadecimal text, lower case unless asked upper."""
    return _hex_digest("sha1", data, upper)


def sha256_hex(data: str | bytes, *, upper: bool = False) -> str:
    """Return the SHA-256 digest as hexadecimal text, lower case unless asked upper."""
    return _hex_digest("sha256", data, upper)


def _cipher(key: bytes, iv: bytes) -> Cipher[modes.CBC]:
    """Return the AES-128-CBC cipher of a key and an initialisation vector.

    A key or a vector that is not 16 bytes long raises ValueError.
    """
    return Cipher(algorithms.AES128(key), modes.CBC(iv))


def aes_cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """Encrypt data with AES-128-CBC after padding it to whole blocks."""
    padder = PKCS7(_BLOCK_BITS).padder()
    encryptor = _cipher(key, iv).encryptor()
    return (
        encryptor.update(padder.update(data) + padder.finalize()) + encryptor.finalize()
    )


def aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """Decrypt AES-128-CBC data and remove its padding.

    Data that is empty or not made of whole blocks, and data whose padding is
    wrong once decrypted, which is what a wrong key produces, raise ValueError.
    """
    unpadder = PKCS7(_BLOCK_BITS).unpadder()
    decryptor = _cipher(key, iv).decryptor()
    return (
        unpadder.update(decryptor.update(data) + decryptor.finalize())
        + unpadder.finalize()
    )
