"""Hash and cipher primitives shared by the modules of the Tapo / Kasa client.

The devices identify a password by a hexadecimal digest whose algorithm and
letter case depend on the firmware and on the service addressed, their
handshakes chain binary digests of several values, and several of their
channels encrypt messages with AES-128 in CBC mode under PKCS#7 padding.
Older firmware of the SMART dialect hands out the key of such a channel
encrypted under an RSA key of the client, sent beforehand as PEM text.
These needs are covered here once, as pure functions without any state, so
the modules that speak those protocols agree on them.

The algorithms are imposed by the devices. MD5 and SHA-1 only serve as
identifiers the firmware expects, and the RSA key size and padding are the
ones of the vendor application, never a protection chosen by the client.
Generating an RSA key takes a noticeable time: the caller runs it outside
the event loop.
"""

from base64 import b64encode
import hashlib
from typing import Final

from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15
from cryptography.hazmat.primitives.asymmetric.rsa import (
    RSAPrivateKey,
    generate_private_key,
)
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# Block size of AES in bits, which is also the unit of the PKCS#7 padding.
_BLOCK_BITS: Final = 128

# Public exponent of the RSA keys of the client, the one devices expect.
_RSA_EXPONENT: Final = 65537

# Lines that open and close the PEM text of a public key, around the base64
# of its SubjectPublicKeyInfo structure.
_PEM_BEGIN: Final = "-----BEGIN PUBLIC KEY-----\n"
_PEM_END: Final = "\n-----END PUBLIC KEY-----\n"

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


def rsa_private_key(bits: int) -> RSAPrivateKey:
    """Generate an RSA private key of a size in bits, with the usual exponent.

    The generation takes milliseconds to seconds depending on the size, so
    it is meant to run outside the event loop.
    """
    return generate_private_key(_RSA_EXPONENT, bits)


def rsa_public_pem(key: RSAPrivateKey) -> str:
    """Return the public half of an RSA key as PEM text, its base64 on one line.

    The usual PEM form wraps the base64 every 64 characters. Devices read
    the key either way, but the vendor application sends it unwrapped and
    the length of the request that carries it depends on the form.
    """
    return (
        _PEM_BEGIN
        + b64encode(
            key.public_key().public_bytes(
                Encoding.DER, PublicFormat.SubjectPublicKeyInfo
            )
        ).decode()
        + _PEM_END
    )


def rsa_decrypt(key: RSAPrivateKey, data: bytes) -> bytes:
    """Decrypt data encrypted under the public half of an RSA key, PKCS#1 v1.5.

    Data that is not exactly as long as the key raises ValueError. Data of
    that length whose padding is wrong does not always raise: the library
    then returns random bytes, so as not to reveal the padding to an
    attacker, and the caller checks what it expects of the plain text.
    """
    return key.decrypt(data, PKCS1v15())
