"""SPAKE2+ on the P-256 curve, as the login of recent Tapo firmware uses it.

SPAKE2+ lets a client prove that it knows a password to a device that only
stores two values derived from it, without either side revealing anything an
eavesdropper or an impostor could use to test password guesses offline. The
exchange ends with two confirmations, one in each direction, and a shared key
from which the keys of the session are derived.

The module is made of pure functions, without any state or traffic, in three
layers. The arithmetic of the curve comes first: points are decoded from their
SEC 1 form and checked to lie on the curve, then added and multiplied by
scalars. The library used for every other primitive does not combine
arbitrary points, which the exchange needs for the two fixed points M and N
of the protocol. The exchange itself follows RFC 9383 for the role of the
prover: share, transcript, key schedule and confirmations. Around it stand
the derivations specific to the devices: the form of the password a device
keeps, the two verifier scalars, the context of the transcript and the keys
of the encrypted channel.

HMAC, HKDF and PBKDF2 come from the cryptography package, which is only
called during an exchange: the parameters of the curve are written out as
constants, so that importing the module depends on nothing but itself. The
integer arithmetic on points is not constant time: it runs on values of a
single login whose transcript is bound to fresh random numbers of both sides.
"""

from collections.abc import Iterator
from dataclasses import dataclass
import re
from typing import Final

from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .crypto import sha1_hex, sha256_digest

# Point of the curve in affine coordinates. The point at infinity, neutral
# element of the addition, has no coordinates and is represented by None.
type Point = tuple[int, int]

# Prime of the field over which P-256 is defined.
_PRIME: Final = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF

# Constant term of the curve equation y^2 = x^3 - 3x + b.
_B: Final = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B

# Number of points of the curve, which is prime: every point other than the
# point at infinity generates the whole group.
ORDER: Final = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

# Length in bytes of one coordinate, and of a scalar, in their encoded form.
_COORDINATE_BYTES: Final = 32

# Bytes of key material each verifier scalar is reduced from. Eight bytes more
# than the order needs make the reduction modulo the order practically uniform.
_SCALAR_MATERIAL_BYTES: Final = 40

# Labels of the key schedule of RFC 9383.
_CONFIRMATION_INFO: Final = b"ConfirmationKeys"
_SHARED_KEY_INFO: Final = b"SharedKey"

# Tag the devices hash with the random numbers of both sides to obtain the
# context of the transcript.
_CONTEXT_TAG: Final = b"PAKE V1"

# Salt and label from which the devices derive the AES-128 key of the
# encrypted channel, then those of its base nonce.
_CHANNEL_KEY_LABELS: Final = (b"tp-kdf-salt-aes128-key", b"tp-kdf-info-aes128-key")
_CHANNEL_NONCE_LABELS: Final = (b"tp-kdf-salt-aes128-iv", b"tp-kdf-info-aes128-iv")

# Lengths in bytes of the key and of the base nonce of the encrypted channel.
_CHANNEL_KEY_BYTES: Final = 16
_CHANNEL_NONCE_BYTES: Final = 12

# Alphabet of the text form of a SHA-256-crypt digest, lowest value first.
_CRYPT_ALPHABET: Final = (
    "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
)

# Marker of a SHA-256-crypt text, in front of its salt and of its result.
_CRYPT_MARKER: Final = "$5$"

# Parts of the salt specification of SHA-256-crypt: an optional marker, an
# optional number of rounds closed by a dollar sign, then the salt itself, of
# which at most 16 characters count.
_CRYPT_SALT: Final = re.compile(r"(?:\$5\$)?(?:rounds=([0-9]+)\$)?([^$]{0,16})")

# Rounds of SHA-256-crypt when the salt specification names none, and the
# least it applies whatever the specification asks.
_CRYPT_DEFAULT_ROUNDS: Final = 5000
_CRYPT_MIN_ROUNDS: Final = 1000

# Most rounds computed. The algorithm allows far more, but each round costs
# time here and the number comes from the device before it has proved anything.
_CRYPT_MAX_ROUNDS: Final = 100_000

# Type of the extra derivation through which a device announces that it keeps
# a shadow form of the password.
_SHADOW_TYPE: Final = "password_shadow"


def _on_curve(x: int, y: int) -> bool:
    """Tell whether two integers are the coordinates of a point of the curve."""
    return (
        0 <= x < _PRIME
        and 0 <= y < _PRIME
        and (y * y - (x * x - 3) * x - _B) % _PRIME == 0
    )


def decode_point(data: bytes) -> Point:
    """Decode a point from its SEC 1 form, uncompressed or compressed.

    Any other length or leading byte, a coordinate outside the field and
    coordinates that do not satisfy the curve equation raise ValueError. The
    point at infinity has no such form and is refused with the rest.
    """
    match len(data), data[:1]:
        case 65, b"\x04":
            x, y = (
                int.from_bytes(data[1 : 1 + _COORDINATE_BYTES]),
                int.from_bytes(data[1 + _COORDINATE_BYTES :]),
            )
        case 33, b"\x02" | b"\x03":
            # The prime is congruent to 3 modulo 4, so this power is a square
            # root whenever one exists. The leading byte tells which of the
            # two roots is meant by its parity.
            x = int.from_bytes(data[1:])
            y = pow((x * x - 3) * x + _B, (_PRIME + 1) // 4, _PRIME)
            if (y ^ data[0]) & 1:
                y = _PRIME - y
        case _:
            raise ValueError("Unknown point encoding")
    if not _on_curve(x, y):
        raise ValueError("Point not on the curve")
    return x, y


def encode_point(point: Point | None) -> bytes:
    """Encode a point in the uncompressed SEC 1 form.

    The point at infinity, which has no such form, raises ValueError.
    """
    if point is None:
        raise ValueError("Point at infinity")
    return b"\x04" + b"".join(
        coordinate.to_bytes(_COORDINATE_BYTES) for coordinate in point
    )


def point_negate(point: Point | None) -> Point | None:
    """Return the opposite of a point."""
    return None if point is None else (point[0], -point[1] % _PRIME)


def point_add(first: Point | None, second: Point | None) -> Point | None:
    """Add two points of the curve.

    Two points on the same vertical line are either opposite, and add up to
    the point at infinity, or equal, and the chord becomes the tangent.
    """
    if first is None or second is None:
        return second if first is None else first
    (x1, y1), (x2, y2) = first, second
    if x1 != x2:
        slope = (y2 - y1) * pow(x2 - x1, -1, _PRIME)
    elif (y1 + y2) % _PRIME:
        slope = (3 * x1 * x1 - 3) * pow(2 * y1, -1, _PRIME)
    else:
        return None
    x3 = (slope * slope - x1 - x2) % _PRIME
    return x3, (slope * (x1 - x3) - y1) % _PRIME


def point_multiply(scalar: int, point: Point | None) -> Point | None:
    """Multiply a point by a scalar, taken modulo the order of the curve."""
    result: Point | None = None
    for bit in f"{scalar % ORDER:b}":
        result = point_add(result, result)
        if bit == "1":
            result = point_add(result, point)
    return result


# Generator of the curve, as the standard that defines P-256 gives it.
GENERATOR: Final = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)

# Fixed points M and N of SPAKE2+ on P-256, in the compressed form RFC 9383
# gives them. Nobody knows their discrete logarithms, which is what keeps a
# share from revealing anything about the password.
POINT_M: Final = decode_point(
    bytes.fromhex("02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f")
)
POINT_N: Final = decode_point(
    bytes.fromhex("03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49")
)


def _hmac_sha256(key: bytes, data: bytes) -> bytes:
    """Return the HMAC-SHA-256 authentication code of bytes under a key."""
    mac = hmac.HMAC(key, hashes.SHA256())
    mac.update(data)
    return mac.finalize()


def _hkdf_sha256(
    key: bytes, info: bytes, length: int, salt: bytes | None = None
) -> bytes:
    """Derive key material with HKDF-SHA-256, without salt unless one is given."""
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(
        key
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaSpake2pKeys:
    """What the prover holds once it has received the share of the verifier."""

    # Share of the prover, to send to the verifier, in uncompressed form.
    share: bytes
    # Confirmation of the prover, to send to the verifier.
    confirmation: bytes
    # Confirmation the verifier must present to prove that it knows the
    # verifier values of the password.
    expected: bytes
    # Key both sides share once the confirmations are exchanged.
    shared_key: bytes


def spake2p_prove(
    *,
    w0: int,
    w1: int,
    scalar: int,
    verifier_share: bytes,
    context: bytes,
    prover_id: bytes = b"",
    verifier_id: bytes = b"",
) -> TapoKasaSpake2pKeys:
    """Run the prover side of one SPAKE2+ exchange.

    The scalar is the secret of the exchange, drawn at random between 1 and
    the order of the curve. A share of the verifier that is not a point of
    the curve raises ValueError, and so does one chosen to cancel the
    password out of the exchange, which would leave a key anyone can compute.

    In the transcript every element is preceded by its length on eight bytes,
    least significant first, and points appear in uncompressed form whatever
    form they were received in.
    """
    point = decode_point(verifier_share)
    base = point_add(point, point_negate(point_multiply(w0, POINT_N)))
    share = encode_point(
        point_add(point_multiply(scalar, GENERATOR), point_multiply(w0, POINT_M))
    )
    received = encode_point(point)
    main_key = sha256_digest(
        b"".join(
            len(element).to_bytes(8, "little") + element
            for element in (
                context,
                prover_id,
                verifier_id,
                encode_point(POINT_M),
                encode_point(POINT_N),
                share,
                received,
                encode_point(point_multiply(scalar, base)),
                encode_point(point_multiply(w1, base)),
                w0.to_bytes(_COORDINATE_BYTES),
            )
        )
    )
    confirmation_keys = _hkdf_sha256(
        main_key, _CONFIRMATION_INFO, 2 * hashes.SHA256.digest_size
    )
    return TapoKasaSpake2pKeys(
        share=share,
        confirmation=_hmac_sha256(
            confirmation_keys[: hashes.SHA256.digest_size], received
        ),
        expected=_hmac_sha256(confirmation_keys[hashes.SHA256.digest_size :], share),
        shared_key=_hkdf_sha256(main_key, _SHARED_KEY_INFO, hashes.SHA256.digest_size),
    )


def scalar_from_seed(seed: bytes) -> int:
    """Return the secret scalar of an exchange from random bytes.

    The result is at least 1 and below the order of the curve. A scalar of 0
    would make the share the bare product of the password and M.
    """
    return int.from_bytes(seed) % (ORDER - 1) + 1


def derive_verifiers(credential: str, salt: bytes, iterations: int) -> tuple[int, int]:
    """Return the two verifier scalars w0 and w1 of a credential.

    PBKDF2 with HMAC-SHA-256 stretches the credential into two halves, each
    reduced modulo the order of the curve.
    """
    material = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=2 * _SCALAR_MATERIAL_BYTES,
        salt=salt,
        iterations=iterations,
    ).derive(credential.encode())
    return (
        int.from_bytes(material[:_SCALAR_MATERIAL_BYTES]) % ORDER,
        int.from_bytes(material[_SCALAR_MATERIAL_BYTES:]) % ORDER,
    )


def login_context(user_random: bytes, device_random: bytes) -> bytes:
    """Return the transcript context of a login from both random numbers."""
    return sha256_digest(_CONTEXT_TAG + user_random + device_random)


def channel_keys(shared_key: bytes) -> tuple[bytes, bytes]:
    """Return the AES-128 key and the base nonce of the channel a login opens."""
    return (
        _hkdf_sha256(
            shared_key,
            _CHANNEL_KEY_LABELS[1],
            _CHANNEL_KEY_BYTES,
            _CHANNEL_KEY_LABELS[0],
        ),
        _hkdf_sha256(
            shared_key,
            _CHANNEL_NONCE_LABELS[1],
            _CHANNEL_NONCE_BYTES,
            _CHANNEL_NONCE_LABELS[0],
        ),
    )


def _stretch(digest: bytes, length: int) -> bytes:
    """Repeat a digest until it fills a given length, cutting the last copy."""
    return (digest * (length // len(digest) + 1))[:length]


def _crypt_text(value: int, length: int) -> Iterator[str]:
    """Iterate over the characters of an integer, six bits each, lowest first."""
    return (_CRYPT_ALPHABET[value >> 6 * index & 0x3F] for index in range(length))


def sha256_crypt(key: str, salt_spec: str) -> str:
    """Hash a key with SHA-256-crypt and return the complete text of the result.

    The salt specification is the leading part of such a text: the marker,
    an optional number of rounds and the salt, of which anything from the
    next dollar sign on is ignored. The number of rounds is brought back into
    the range the algorithm allows and appears in the result only when the
    specification names it. More rounds than this module agrees to compute
    raise ValueError.
    """
    # The pattern has no mandatory part: its first match starts at the first
    # character whatever the text, with an empty group for a part left out.
    rounds_text, salt_text = _CRYPT_SALT.findall(salt_spec)[0]
    if (
        rounds := max(int(rounds_text), _CRYPT_MIN_ROUNDS)
        if rounds_text
        else _CRYPT_DEFAULT_ROUNDS
    ) > _CRYPT_MAX_ROUNDS:
        raise ValueError("Too many rounds")
    secret, salt = key.encode(), salt_text.encode()

    # First digest: the key and the salt, an alternate digest of both cut to
    # the length of the key, then one of the two for each bit of that length.
    alternate = sha256_digest(secret + salt + secret)
    digest = sha256_digest(
        secret
        + salt
        + _stretch(alternate, len(secret))
        + b"".join(
            alternate if bit == "1" else secret for bit in reversed(f"{len(secret):b}")
        )
    )

    # Sequences of the length of the key and of the salt, made from digests
    # of their repetitions.
    key_bytes = _stretch(sha256_digest(secret * len(secret)), len(secret))
    salt_bytes = _stretch(sha256_digest(salt * (16 + digest[0])), len(salt))

    # The rounds mix the running digest with both sequences in an order that
    # depends on the round number.
    for number in range(rounds):
        digest = sha256_digest(
            (key_bytes if number % 2 else digest)
            + (salt_bytes if number % 3 else b"")
            + (key_bytes if number % 7 else b"")
            + (digest if number % 2 else key_bytes)
        )

    # The text takes the bytes of the digest three at a time, in an order
    # that walks the digest in steps of 21 positions, and ends with the two
    # bytes that are left.
    return "".join(
        (
            _CRYPT_MARKER,
            f"rounds={rounds}$" if rounds_text else "",
            salt_text,
            "$",
            *(
                character
                for start in range(0, 210, 21)
                for character in _crypt_text(
                    int.from_bytes(
                        digest[(start + offset) % 30] for offset in (0, 10, 20)
                    ),
                    4,
                )
            ),
            *_crypt_text(digest[31] << 8 | digest[30], 3),
        )
    )


def shadow_credential(passcode: str, extra_crypt: object) -> str | None:
    """Return the credential a device derived its verifiers from.

    A device that keeps the passcode as it is asks for no extra derivation.
    One that keeps a shadow form names it by a number: 2 for the SHA-1 digest
    of the passcode in lower-case hexadecimal, 5 for its SHA-256-crypt text
    under the salt specification the device supplies. Any other derivation
    returns None, and a salt specification that cannot be honoured raises
    ValueError.
    """
    if not extra_crypt:
        return passcode
    if (
        not isinstance(extra_crypt, dict)
        or str(extra_crypt.get("type")).lower() != _SHADOW_TYPE
        or not isinstance(params := extra_crypt.get("params"), dict)
    ):
        return None
    match params.get("passwd_id"):
        case 2 | "2":
            return sha1_hex(passcode)
        case 5 | "5":
            return sha256_crypt(passcode, str(params.get("passwd_prefix", "")))
    return None
