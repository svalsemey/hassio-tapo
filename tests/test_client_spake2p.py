"""Tests for the SPAKE2+ primitives of the Tapo / Kasa client.

The curve arithmetic is checked against the cryptography package wherever
that package can compute the same value, the exchange against the test vector
of RFC 9383, and the derivations of the devices against complete logins
computed beforehand.
"""

from dataclasses import dataclass
from typing import Any, Final

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from custom_components.tapo_kasa.client import spake2p
from custom_components.tapo_kasa.client.spake2p import (
    GENERATOR,
    ORDER,
    POINT_M,
    POINT_N,
    Point,
    channel_keys,
    decode_point,
    derive_verifiers,
    encode_point,
    login_context,
    point_add,
    point_multiply,
    point_negate,
    scalar_from_seed,
    sha256_crypt,
    shadow_credential,
    spake2p_prove,
)
import pytest

# Parameters of P-256 and the fixed points of SPAKE2+, as published.
PRIME: Final = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
COEFFICIENT_B: Final = (
    0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
)
GROUP_ORDER: Final = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G_HEX: Final = (
    "046b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
    "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5"
)
M_HEX: Final = (
    "04886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f"
    "5ff355163e43ce224e0b0e65ff02ac8e5c7be09419c785e0ca547d55a12e2d20"
)
N_HEX: Final = (
    "04d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49"
    "07d60aa6bfade45008a636337f5168c64d9bd36034808cd564490b1e656edbe7"
)

# Test vector of RFC 9383 for P-256 with SHA-256, appendix C.
RFC_CONTEXT: Final = b"SPAKE2+-P256-SHA256-HKDF-SHA256-HMAC-SHA256 Test Vectors"
RFC_W0: Final = 0xBB8E1BBCF3C48F62C08DB243652AE55D3E5586053FCA77102994F23AD95491B3
RFC_W1: Final = 0x7E945F34D78785B8A3EF44D0DF5A1A97D6B3B460409A345CA7830387A74B1DBA
RFC_X: Final = 0xD1232C8E8693D02368976C174E2088851B8365D0D79A9EEE709C6A05A2FAD539
RFC_Y: Final = 0x717A72348A182085109C8D3917D6C43D59B224DC6A7FC4F0483232FA6516D8B3
RFC_L: Final = (
    "04eb7c9db3d9a9eb1f8adab81b5794c1f13ae3e225efbe91ea487425854c7fc00f"
    "00bfedcbd09b2400142d40a14f2064ef31dfaa903b91d1faea7093d835966efd"
)
RFC_SHARE_P: Final = (
    "04ef3bd051bf78a2234ec0df197f7828060fe9856503579bb1733009042c15c0c1"
    "de127727f418b5966afadfdd95a6e4591d171056b333dab97a79c7193e341727"
)
RFC_SHARE_V: Final = (
    "04c0f65da0d11927bdf5d560c69e1d7d939a05b0e88291887d679fcadea75810fb"
    "5cc1ca7494db39e82ff2f50665255d76173e09986ab46742c798a9a68437b048"
)
RFC_Z: Final = (
    "04bbfce7dd7f277819c8da21544afb7964705569bdf12fb92aa388059408d50091"
    "a0c5f1d3127f56813b5337f9e4e67e2ca633117a4fbd559946ab474356c41839"
)
RFC_V: Final = (
    "0458bf27c6bca011c9ce1930e8984a797a3419797b936629a5a937cf2f11c8b951"
    "4b82b993da8a46e664f23db7c01edc87faa530db01c2ee405230b18997f16b68"
)
RFC_CONFIRM_P: Final = (
    "926cc713504b9b4d76c9162ded04b5493e89109f6d89462cd33adc46fda27527"
)
RFC_CONFIRM_V: Final = (
    "9747bcc4f8fe9f63defee53ac9b07876d907d55047e6ff2def2e7529089d3e68"
)
RFC_SHARED_KEY: Final = (
    "0c5f8ccd1413423a54f6c1fb26ff01534a87f893779c6e68666d772bfd91f3e7"
)

# Two forms of the synthetic password "secret pw" that a device may hold.
PASSCODE_MD5: Final = "7124c008ca67e047512f8120c47bb854"
PASSCODE_SHA256: Final = (
    "7320FF2D9FBC4EDA5FF8AE496978B392AED3F0B8508D3BBD9C060EC6C98389AE"
)

# Salt specification a device supplies for the SHA-256-crypt shadow form.
PREFIX: Final = "$5$x1hYMevsEYq2APg+$"

# Shadow form of the SHA-256 passcode under that specification.
SHADOW_SHA256: Final = "$5$x1hYMevsEYq2APg+$v.G13h2HfzM.IDWh6ZlyvXaZZ8b.8zW0OWnYh9w2aU1"


@dataclass(frozen=True, slots=True, kw_only=True)
class Login:
    """One complete login computed beforehand, values in hexadecimal."""

    passcode: str
    extra_crypt: dict[str, Any] | None
    credential: str
    salt: str
    user_random: str
    device_random: str
    seed: str
    w0: str
    w1: str
    scalar: str
    context: str
    verifier_share: str
    share: str
    confirmation: str
    expected: str
    shared_key: str
    key: str
    nonce: str


# Logins of a device that holds, in turn, the SHA-256-crypt shadow of the
# SHA-256 passcode, the MD5 passcode as it is, and the SHA-1 shadow of the
# SHA-256 passcode. All of them use 5000 iterations.
LOGINS: Final = {
    "sha256_crypt_shadow": Login(
        passcode=PASSCODE_SHA256,
        extra_crypt={
            "type": "password_shadow",
            "params": {"passwd_id": 5, "passwd_prefix": PREFIX, "passwd_rounds": 5000},
        },
        credential=SHADOW_SHA256,
        salt="000102030405060708090a0b0c0d0e0f",
        user_random="202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f",
        device_random="404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f",
        seed="606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f",
        w0="3d96e5862ca9d49254dd4e52e57f565758015e0a886d0abe67b8c30ef78626cc",
        w1="3298d109ad8dec3156566f84872906ad0bfcd79e766472c9add02b7bb9b7ad2d",
        scalar="606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e80",
        context="541dbe166eda1ea04745df1a70a11d5a173e947a7dfbe98379d6c349085f1e99",
        verifier_share=(
            "04be06dd492fd69c12caa6259a80070646350216a97409240acb5ef7e5d4916fb4"
            "957e0a7692f94395911c0d215d157b118892c5db9bfa5b6fd386630522caf506"
        ),
        share=(
            "04f24ca547b41fb98f6ca997efa45596e9ccf641e29e012ba05bbdd0441284b152"
            "9319727dd6cd32f8b28acd38708c5c2d4e9d7eb9c2c67162d7ce4a540853c41e"
        ),
        confirmation="d8c5db7eba5bd6c76efe54efa2efedfbb7069592be993dc98aae60537cd99c43",
        expected="3f1f41b52dee8d2622b459c23d534b1fe633dcd32185c378ad4d1c2ad0f7ac82",
        shared_key="5061275fe6211dffa4e86f22178edaf25e4fdb25906980e92224e083c2973d1a",
        key="1e787fce9fcbe40857d1d3ff10f4397a",
        nonce="89dbebb7e41a1e7a20ba0ee7",
    ),
    "md5_plain": Login(
        passcode=PASSCODE_MD5,
        extra_crypt=None,
        credential=PASSCODE_MD5,
        salt="f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff",
        user_random="a5" * 32,
        device_random="5a" * 32,
        seed="ff" * 32,
        w0="06effa793351a19ef0e257a74a01a0c5764e4a0dc4abb87fc92857aaf27b022c",
        w1="acfb4ffba11a43ea9882fc622e886b5435d238267d47aab809d921ce09256e23",
        scalar="00000000ffffffff00000000000000004319055258e8617b0c46353d039cdab0",
        context="b538002ec3ce6ca00314d82713e524d977932bef0b0192eaf34b0ed87ed62f57",
        verifier_share=(
            "04cde987ff30f7bda16283177032b840b12c11898debc42c549f887489e0224a3d"
            "7d7be1adb78c7555d814ff44a70dd5040d119deced63eaae7465a6d09292f6d6"
        ),
        share=(
            "0474a63ba7d1337b2fc31048538b7cae90e6f48b6c447beb35731f043ac568b654"
            "9c9d0498512ddb3601a8b4c81e419990984bfcec398209148396e8f1e24b9b45"
        ),
        confirmation="ae11b236cdc052b86ec7c568bfb1d143c1b1b19ed81eec04386f71b6e038e62a",
        expected="fbb1362dbf4a69fb47bb6aa1d9690ca73c8c505df930f74a0b3ad00c43fecf7a",
        shared_key="535c8f604755b563583bf19d734f414565121251ee8b4dba170078e29fc782de",
        key="34aa17279c81eab3f935d6ad5b2a77f1",
        nonce="198edcf4c3383215ff5eb5c3",
    ),
    "sha1_shadow": Login(
        passcode=PASSCODE_SHA256,
        extra_crypt={"type": "password_shadow", "params": {"passwd_id": 2}},
        credential="375a87012c3087dcb9c96f687dc353e18f567aad",
        salt="000102030405060708090a0b0c0d0e0f",
        user_random="202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f",
        device_random="404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f",
        seed="606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e7f",
        w0="d530eccd441e497d91feb84c94535ecad44cb734ac07f7758df1cd440f619878",
        w1="7e3f6d664bba7a57ff9a75c65207dbcd95c1e5c7753ac0d97fd37ceef642f5e2",
        scalar="606162636465666768696a6b6c6d6e6f707172737475767778797a7b7c7d7e80",
        context="541dbe166eda1ea04745df1a70a11d5a173e947a7dfbe98379d6c349085f1e99",
        verifier_share=(
            "047ffc3c3d1c57302bf44602718115ae410c2d96b48880535282337e6585478ddd"
            "8f7c5230ab9cd571d94fd64ca24146600115386e09a3fdbfac585861da1fc4ae"
        ),
        share=(
            "0433b5ff08e548670e663153c7b9f67ce3ab48d18db95b414562c782b073c17389"
            "f899f0181a6def4627d8e49be3aaebead251d08e3da94099d1a09081d3da6889"
        ),
        confirmation="2a7f9592c17a62f2a81e09c46ca4cac458f942981885ee8881ba04e65ab3ae9f",
        expected="aa431b7f17e377b12d7720c4321adf04253dc9ef94e0f4985531c22b33a3cd8c",
        shared_key="2161d3b743728653b2c72d9ec26b6b9db6a36feb52d36d152592d441307e21b2",
        key="0c5e37f46f7e0a78cfe460865571b2f6",
        nonce="26fe341b71eee8253e50ca9f",
    ),
}

# Point of the curve whose abscissa is small enough for the prime to be added
# to it within 32 bytes.
SMALL_POINT: Final = decode_point(b"\x02" + (5).to_bytes(32))

# Scalars the point arithmetic is compared on with the cryptography package:
# the smallest ones, the largest one and arbitrary values of full length.
SCALARS: Final = (
    1,
    2,
    3,
    0xFFFF,
    RFC_X,
    RFC_Y,
    RFC_W0,
    RFC_W1,
    GROUP_ORDER - 1,
)


def _library_point(scalar: int) -> Point:
    """Return the product of the generator by a scalar, computed by the library."""
    numbers = (
        ec.derive_private_key(scalar % GROUP_ORDER, ec.SECP256R1())
        .public_key()
        .public_numbers()
    )
    return numbers.x, numbers.y


def _library_abscissa(scalar: int, point: Point) -> int:
    """Return the abscissa of the product of a point by a scalar, by the library."""
    return int.from_bytes(
        ec.derive_private_key(scalar, ec.SECP256R1()).exchange(
            ec.ECDH(),
            ec.EllipticCurvePublicNumbers(*point, ec.SECP256R1()).public_key(),
        )
    )


def _compressed(point: Point) -> bytes:
    """Return the compressed SEC 1 form of a point."""
    return bytes([2 + (point[1] & 1)]) + point[0].to_bytes(32)


def test_curve_parameters() -> None:
    """Test the parameters of the curve and the fixed points of the protocol."""
    assert spake2p._PRIME == PRIME
    assert spake2p._B == COEFFICIENT_B
    assert ORDER == GROUP_ORDER
    assert encode_point(GENERATOR).hex() == G_HEX
    assert encode_point(POINT_M).hex() == M_HEX
    assert encode_point(POINT_N).hex() == N_HEX


@pytest.mark.parametrize("point", [GENERATOR, POINT_M, POINT_N], ids=["G", "M", "N"])
def test_points_agree_with_the_library(point: Point) -> None:
    """Test that the library accepts the points and encodes them the same way."""
    key = ec.EllipticCurvePublicNumbers(*point, ec.SECP256R1()).public_key()

    assert key.public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    ) == encode_point(point)
    assert key.public_bytes(Encoding.X962, PublicFormat.CompressedPoint) == (
        _compressed(point)
    )


@pytest.mark.parametrize(
    "point",
    [
        GENERATOR,
        POINT_M,
        POINT_N,
        decode_point(bytes.fromhex(RFC_SHARE_P)),
        decode_point(bytes.fromhex(RFC_SHARE_V)),
        decode_point(bytes.fromhex(LOGINS["sha256_crypt_shadow"].verifier_share)),
        decode_point(bytes.fromhex(LOGINS["sha256_crypt_shadow"].share)),
    ],
)
def test_decode_point_reads_both_forms(point: Point) -> None:
    """Test that the uncompressed and the compressed forms give the same point."""
    assert decode_point(encode_point(point)) == point
    assert decode_point(_compressed(point)) == point
    assert decode_point(_compressed(point_negate(point))) == point_negate(point)


def test_decode_point_known_compressed_forms() -> None:
    """Test the decoding of compressed forms computed beforehand."""
    login = LOGINS["sha256_crypt_shadow"]

    assert encode_point(
        decode_point(
            bytes.fromhex(
                "02be06dd492fd69c12caa6259a80070646350216a97409240acb5ef7e5d4916fb4"
            )
        )
    ) == bytes.fromhex(login.verifier_share)
    assert encode_point(
        decode_point(
            bytes.fromhex(
                "02f24ca547b41fb98f6ca997efa45596e9ccf641e29e012ba05bbdd0441284b152"
            )
        )
    ) == bytes.fromhex(login.share)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x00",
        b"\x04",
        bytes.fromhex(G_HEX)[:-1],
        bytes.fromhex(G_HEX) + b"\x00",
        b"\x05" + bytes.fromhex(G_HEX)[1:],
        b"\x06" + bytes.fromhex(G_HEX)[1:],
        b"\x00" * 65,
        b"\x04" + bytes(64),
        # Ordinate off by one: the coordinates no longer satisfy the equation.
        bytes.fromhex(G_HEX)[:-1] + b"\xf4",
        # Abscissa outside the field, although congruent to that of a point.
        b"\x04" + (SMALL_POINT[0] + PRIME).to_bytes(32) + SMALL_POINT[1].to_bytes(32),
        bytes([2 + (SMALL_POINT[1] & 1)]) + (SMALL_POINT[0] + PRIME).to_bytes(32),
        b"\x04" + PRIME.to_bytes(32) + GENERATOR[1].to_bytes(32),
        b"\x04" + GENERATOR[0].to_bytes(32) + b"\xff" * 32,
        _compressed(GENERATOR)[:-1],
        _compressed(GENERATOR) + b"\x00",
        b"\x04" + _compressed(GENERATOR)[1:],
        # Abscissa for which the curve equation has no solution.
        b"\x02" + (1).to_bytes(32),
        b"\x03" + (1).to_bytes(32),
        b"\x02" + PRIME.to_bytes(32),
        b"\x02" + b"\xff" * 32,
    ],
)
def test_decode_point_rejects(data: bytes) -> None:
    """Test that anything else than a point of the curve is refused."""
    with pytest.raises(ValueError, match="^(Unknown point encoding|Point not on)"):
        decode_point(data)


def test_refused_abscissas_agree_with_the_library() -> None:
    """Test the abscissas used for the refusals against the library.

    The library finds no point for the first one, and accepts the second one
    as long as the prime is not added to it.
    """
    with pytest.raises(ValueError):
        ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), b"\x02" + (1).to_bytes(32)
        )

    numbers = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), b"\x02" + (5).to_bytes(32)
    ).public_numbers()
    assert (numbers.x, numbers.y) == SMALL_POINT
    assert SMALL_POINT[0] + PRIME < 2**256


def test_encode_point_rejects_infinity() -> None:
    """Test that the point at infinity has no encoded form."""
    with pytest.raises(ValueError, match="^Point at infinity$"):
        encode_point(None)


def test_point_addition_rules() -> None:
    """Test the neutral element, opposite points and the doubling."""
    assert point_add(None, None) is None
    assert point_add(None, GENERATOR) == GENERATOR
    assert point_add(GENERATOR, None) == GENERATOR
    assert point_add(GENERATOR, point_negate(GENERATOR)) is None
    assert point_negate(None) is None
    assert point_negate(point_negate(POINT_M)) == POINT_M
    assert point_add(GENERATOR, GENERATOR) == _library_point(2)
    assert point_add(point_add(GENERATOR, GENERATOR), GENERATOR) == _library_point(3)
    assert point_add(POINT_M, POINT_N) == point_add(POINT_N, POINT_M)
    assert point_add(point_add(POINT_M, POINT_N), GENERATOR) == point_add(
        POINT_M, point_add(POINT_N, GENERATOR)
    )


def test_point_multiplication_rules() -> None:
    """Test the scalars that give the point at infinity or the point itself."""
    assert point_multiply(0, GENERATOR) is None
    assert point_multiply(ORDER, GENERATOR) is None
    assert point_multiply(ORDER, POINT_M) is None
    assert point_multiply(5, None) is None
    assert point_multiply(1, POINT_N) == POINT_N
    assert point_multiply(ORDER + 1, POINT_N) == POINT_N
    assert point_multiply(-1, POINT_N) == point_negate(POINT_N)
    assert point_multiply(ORDER - 1, GENERATOR) == point_negate(GENERATOR)


@pytest.mark.parametrize("scalar", SCALARS)
def test_generator_multiples_agree_with_the_library(scalar: int) -> None:
    """Test the multiples of the generator against the keys the library derives."""
    assert point_multiply(scalar, GENERATOR) == _library_point(scalar)


@pytest.mark.parametrize("scalar", SCALARS)
@pytest.mark.parametrize("point", [POINT_M, POINT_N], ids=["M", "N"])
def test_arbitrary_multiples_agree_with_the_library(scalar: int, point: Point) -> None:
    """Test the multiples of M and N against the key agreement of the library.

    The key agreement only gives the abscissa of the product. The ordinate is
    covered by the curve equation, which leaves its sign, and the sign by the
    product of the opposite point.
    """
    product = point_multiply(scalar, point)

    assert product is not None
    assert spake2p._on_curve(*product)
    assert product[0] == _library_abscissa(scalar, point)
    assert point_multiply(scalar, point_negate(point)) == point_negate(product)


@pytest.mark.parametrize(
    ("first", "second"),
    [(1, 1), (1, 2), (RFC_X, RFC_Y), (RFC_W0, RFC_W1), (GROUP_ORDER - 2, 1)],
)
def test_sums_agree_with_the_library(first: int, second: int) -> None:
    """Test that the sum of two multiples is the multiple of the sum."""
    assert point_add(_library_point(first), _library_point(second)) == _library_point(
        first + second
    )
    assert point_add(
        point_multiply(first, POINT_M), point_multiply(second, POINT_M)
    ) == point_multiply(first + second, POINT_M)


def test_rfc_9383_points() -> None:
    """Test every point of the RFC 9383 vector, on both sides of the exchange."""
    share_p = decode_point(bytes.fromhex(RFC_SHARE_P))
    share_v = decode_point(bytes.fromhex(RFC_SHARE_V))
    registration = point_multiply(RFC_W1, GENERATOR)
    prover_base = point_add(share_v, point_negate(point_multiply(RFC_W0, POINT_N)))
    verifier_base = point_add(share_p, point_negate(point_multiply(RFC_W0, POINT_M)))

    assert encode_point(registration).hex() == RFC_L
    assert (
        point_add(point_multiply(RFC_X, GENERATOR), point_multiply(RFC_W0, POINT_M))
        == share_p
    )
    assert (
        point_add(point_multiply(RFC_Y, GENERATOR), point_multiply(RFC_W0, POINT_N))
        == share_v
    )
    assert encode_point(point_multiply(RFC_X, prover_base)).hex() == RFC_Z
    assert encode_point(point_multiply(RFC_W1, prover_base)).hex() == RFC_V
    assert encode_point(point_multiply(RFC_Y, verifier_base)).hex() == RFC_Z
    assert encode_point(point_multiply(RFC_Y, registration)).hex() == RFC_V


def test_rfc_9383_exchange() -> None:
    """Test the share, the confirmations and the shared key of the RFC vector."""
    keys = spake2p_prove(
        w0=RFC_W0,
        w1=RFC_W1,
        scalar=RFC_X,
        verifier_share=bytes.fromhex(RFC_SHARE_V),
        context=RFC_CONTEXT,
        prover_id=b"client",
        verifier_id=b"server",
    )

    assert keys.share.hex() == RFC_SHARE_P
    assert keys.confirmation.hex() == RFC_CONFIRM_P
    assert keys.expected.hex() == RFC_CONFIRM_V
    assert keys.shared_key.hex() == RFC_SHARED_KEY


def test_exchange_accepts_a_compressed_share() -> None:
    """Test that the form in which the share arrives does not change the keys."""
    arguments: dict[str, Any] = {
        "w0": RFC_W0,
        "w1": RFC_W1,
        "scalar": RFC_X,
        "context": RFC_CONTEXT,
        "prover_id": b"client",
        "verifier_id": b"server",
    }

    assert spake2p_prove(
        verifier_share=_compressed(decode_point(bytes.fromhex(RFC_SHARE_V))),
        **arguments,
    ) == spake2p_prove(verifier_share=bytes.fromhex(RFC_SHARE_V), **arguments)


def test_exchange_depends_on_every_input() -> None:
    """Test that the identities and the context are part of the transcript."""
    arguments: dict[str, Any] = {
        "w0": RFC_W0,
        "w1": RFC_W1,
        "scalar": RFC_X,
        "verifier_share": bytes.fromhex(RFC_SHARE_V),
    }
    reference = spake2p_prove(context=RFC_CONTEXT, **arguments)

    assert reference.share.hex() == RFC_SHARE_P
    assert reference.shared_key.hex() != RFC_SHARED_KEY
    assert (
        spake2p_prove(context=RFC_CONTEXT, prover_id=b"client", **arguments)
        != reference
    )
    assert spake2p_prove(
        context=RFC_CONTEXT, verifier_id=b"client", **arguments
    ) != spake2p_prove(context=RFC_CONTEXT, prover_id=b"client", **arguments)
    assert spake2p_prove(context=b"other", **arguments) != reference


@pytest.mark.parametrize(
    ("w1", "verifier_share"),
    [
        # Share that is not a point of the curve.
        (RFC_W1, bytes.fromhex(RFC_SHARE_V)[:-1] + b"\x00"),
        (RFC_W1, b""),
        # Share equal to the password point alone, which cancels out.
        (RFC_W1, encode_point(point_multiply(RFC_W0, POINT_N))),
        # Second verifier that sends the proof to the point at infinity.
        (0, bytes.fromhex(RFC_SHARE_V)),
    ],
    ids=["off_curve", "empty", "cancelled_password", "null_verifier"],
)
def test_exchange_rejects(w1: int, verifier_share: bytes) -> None:
    """Test that an exchange which cannot protect the password is refused."""
    with pytest.raises(ValueError):
        spake2p_prove(
            w0=RFC_W0,
            w1=w1,
            scalar=RFC_X,
            verifier_share=verifier_share,
            context=RFC_CONTEXT,
        )


@pytest.mark.parametrize("login", LOGINS.values(), ids=LOGINS)
def test_device_login(login: Login) -> None:
    """Test every derivation of a login, from the passcode to the channel keys."""
    credential = shadow_credential(login.passcode, login.extra_crypt)
    assert credential == login.credential

    w0, w1 = derive_verifiers(credential, bytes.fromhex(login.salt), 5000)
    assert f"{w0:064x}" == login.w0
    assert f"{w1:064x}" == login.w1

    scalar = scalar_from_seed(bytes.fromhex(login.seed))
    assert f"{scalar:064x}" == login.scalar

    context = login_context(
        bytes.fromhex(login.user_random), bytes.fromhex(login.device_random)
    )
    assert context.hex() == login.context

    keys = spake2p_prove(
        w0=w0,
        w1=w1,
        scalar=scalar,
        verifier_share=bytes.fromhex(login.verifier_share),
        context=context,
    )
    assert keys.share.hex() == login.share
    assert keys.confirmation.hex() == login.confirmation
    assert keys.expected.hex() == login.expected
    assert keys.shared_key.hex() == login.shared_key

    key, nonce = channel_keys(keys.shared_key)
    assert key.hex() == login.key
    assert nonce.hex() == login.nonce


@pytest.mark.parametrize(
    ("seed", "scalar"),
    [
        (bytes(32), 1),
        (bytes(40), 1),
        (b"\x01", 2),
        ((GROUP_ORDER - 2).to_bytes(32), GROUP_ORDER - 1),
        ((GROUP_ORDER - 1).to_bytes(32), 1),
        (GROUP_ORDER.to_bytes(40), 2),
        (b"\xff" * 40, int.from_bytes(b"\xff" * 40) % (GROUP_ORDER - 1) + 1),
    ],
)
def test_scalar_from_seed(seed: bytes, scalar: int) -> None:
    """Test that a seed of any length gives a scalar that is never zero."""
    assert scalar_from_seed(seed) == scalar
    assert 0 < scalar < ORDER


@pytest.mark.parametrize(
    ("key", "salt_spec", "expected"),
    [
        # Vectors published with the specification of the algorithm.
        (
            "Hello world!",
            "$5$saltstring",
            "$5$saltstring$5B8vYYiY.CVt1RlTTf8KbXBH3hsxY/GNooZaBBGWEc5",
        ),
        (
            "Hello world!",
            "$5$rounds=10000$saltstringsaltstring",
            "$5$rounds=10000$saltstringsaltst$3xv.VbSHBb41AL9AvLeujZkZRBAwqFMz2.opqey6IcA",
        ),
        (
            "This is just a test",
            "$5$rounds=5000$toolongsaltstring",
            "$5$rounds=5000$toolongsaltstrin$Un/5jzAHMgOGZ5.mWJpuVolil07guHPvOW8mGRcvxa5",
        ),
        (
            "a very much longer text to encrypt.  This one even stretches over more"
            "than one line.",
            "$5$rounds=1400$anotherlongsaltstring",
            "$5$rounds=1400$anotherlongsalts$Rx.j8H.h8HjEDGomFU8bDkXm3XIUnzyxf12oP84Bnq1",
        ),
        (
            "we have a short salt string but not a short password",
            "$5$rounds=77777$short",
            "$5$rounds=77777$short$JiO1O3ZpDAxGJeaDIuqCoEFysAe1mZNJRs3pw0KQRd/",
        ),
        (
            "the minimum number is still observed",
            "$5$rounds=10$roundstoolow",
            "$5$rounds=1000$roundstoolow$yfvwcWrQ8l/K0DAWyuPMDNHpIVlTQebY9l/gL972bIC",
        ),
        # Empty key and salt, with and without the marker.
        ("", "$5$", "$5$$3c2QQ0KjIU1OLtB29cl8Fplc2WN7X89bnoEjaR7tWu."),
        ("", "", "$5$$3c2QQ0KjIU1OLtB29cl8Fplc2WN7X89bnoEjaR7tWu."),
        # Salt specifications as a device supplies them: closed by a dollar
        # sign or not, with the rounds named or not, with a salt too long.
        (
            "x",
            PREFIX,
            "$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3",
        ),
        (
            "x",
            "$5$x1hYMevsEYq2APg+",
            "$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3",
        ),
        (
            "x",
            "x1hYMevsEYq2APg+",
            "$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3",
        ),
        (
            "x",
            "$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3",
            "$5$x1hYMevsEYq2APg+$WuWU9OpY6mEesHZD5oBFDJexbnXc2FDd.SjdPWiaKF3",
        ),
        (PASSCODE_SHA256, PREFIX, SHADOW_SHA256),
        (
            PASSCODE_MD5,
            PREFIX,
            "$5$x1hYMevsEYq2APg+$tMV7KRN.oYqPVx01B2UVSyx2hE1FmBFgE54lk4JlXqC",
        ),
        (
            PASSCODE_SHA256,
            "$5$rounds=5000$x1hYMevsEYq2APg+$",
            "$5$rounds=5000$x1hYMevsEYq2APg+$v.G13h2HfzM.IDWh6ZlyvXaZZ8b.8zW0OWnYh9w2aU1",
        ),
        (
            PASSCODE_SHA256,
            "$5$rounds=10$x1hYMevsEYq2APg+$",
            "$5$rounds=1000$x1hYMevsEYq2APg+$rnAqJ7BTWf6O8LVZ32mKHWj2zvmzNkjZVUH9de.aph3",
        ),
        (
            PASSCODE_SHA256,
            "$5$AbCdEfGhIjKlMnOpQrStUv$",
            "$5$AbCdEfGhIjKlMnOp$h11csMvOdDXdD5q7KDmS5.1FPFB3BJdn6qba9cwu5f9",
        ),
    ],
)
def test_sha256_crypt(key: str, salt_spec: str, expected: str) -> None:
    """Test SHA-256-crypt on published vectors and on device specifications."""
    assert sha256_crypt(key, salt_spec) == expected


def test_sha256_crypt_rounds_without_end_are_a_salt() -> None:
    """Test that a number of rounds only counts when a dollar sign closes it."""
    assert sha256_crypt("x", "$5$rounds=2000").startswith("$5$rounds=2000$")
    assert sha256_crypt("x", "$5$rounds=2000") == sha256_crypt("x", "rounds=2000")
    assert sha256_crypt("x", "$5$rounds=2000") != sha256_crypt("x", "$5$rounds=2000$")
    assert sha256_crypt("x", "$5$rounds=abc$salt") == sha256_crypt("x", "rounds=abc")


@pytest.mark.parametrize(
    "salt_spec",
    ["$5$rounds=100001$salt", "$5$rounds=999999999$salt", f"rounds={'9' * 40}$salt"],
)
def test_sha256_crypt_rejects_too_many_rounds(salt_spec: str) -> None:
    """Test that a number of rounds beyond the limit is refused, not computed."""
    with pytest.raises(ValueError, match="^Too many rounds$"):
        sha256_crypt("x", salt_spec)


def test_sha256_crypt_computes_the_largest_number_of_rounds() -> None:
    """Test that the limit itself is still computed."""
    assert sha256_crypt("x", "$5$rounds=100000$salt").startswith(
        "$5$rounds=100000$salt$"
    )


@pytest.mark.parametrize("extra_crypt", [None, {}, "", 0, []])
def test_shadow_credential_without_derivation(extra_crypt: object) -> None:
    """Test that a device asking for nothing keeps the passcode as it is."""
    assert shadow_credential(PASSCODE_MD5, extra_crypt) == PASSCODE_MD5


@pytest.mark.parametrize(
    ("extra_crypt", "expected"),
    [
        (
            {"type": "password_shadow", "params": {"passwd_id": 2}},
            "a9993e364706816aba3e25717850c26c9cd0d89d",
        ),
        (
            {"type": "PASSWORD_SHADOW", "params": {"passwd_id": "2"}},
            "a9993e364706816aba3e25717850c26c9cd0d89d",
        ),
        (
            {"type": "password_shadow", "params": {"passwd_id": 5}},
            sha256_crypt("abc", ""),
        ),
        (
            {
                "type": "Password_Shadow",
                "params": {"passwd_id": "5", "passwd_prefix": "$5$saltstring$"},
            },
            sha256_crypt("abc", "$5$saltstring"),
        ),
    ],
)
def test_shadow_credential_forms(extra_crypt: object, expected: str) -> None:
    """Test the shadow forms, whatever the case of the type and the form of the id."""
    assert shadow_credential("abc", extra_crypt) == expected


def test_shadow_credential_of_both_passcodes() -> None:
    """Test the SHA-1 shadow of the two passcode forms computed beforehand."""
    extra_crypt = {"type": "password_shadow", "params": {"passwd_id": 2}}

    assert (
        shadow_credential(PASSCODE_SHA256, extra_crypt)
        == "375a87012c3087dcb9c96f687dc353e18f567aad"
    )
    assert (
        shadow_credential(PASSCODE_MD5, extra_crypt)
        == "79445b79b29fa946cb8790783f44d46ce715a479"
    )


@pytest.mark.parametrize(
    "extra_crypt",
    [
        {"type": "password_shadow", "params": {"passwd_id": 9}},
        {"type": "password_shadow", "params": {"passwd_id": 1}},
        {"type": "password_shadow", "params": {"passwd_id": True}},
        {"type": "password_shadow", "params": {"passwd_id": None}},
        {"type": "password_shadow", "params": {}},
        {"type": "password_shadow", "params": None},
        {"type": "password_shadow", "params": [5]},
        {"type": "password_shadow"},
        {"type": "password_authkey", "params": {"passwd_id": 5}},
        {"type": None, "params": {"passwd_id": 5}},
        {"params": {"passwd_id": 5}},
        "password_shadow",
        ["password_shadow"],
        5,
    ],
)
def test_shadow_credential_unknown(extra_crypt: object) -> None:
    """Test that a derivation the client does not know gives no credential."""
    assert shadow_credential("abc", extra_crypt) is None


def test_shadow_credential_rejects_too_many_rounds() -> None:
    """Test that the limit on the rounds also applies to a device specification."""
    with pytest.raises(ValueError, match="^Too many rounds$"):
        shadow_credential(
            "abc",
            {
                "type": "password_shadow",
                "params": {"passwd_id": 5, "passwd_prefix": "$5$rounds=5000000$salt$"},
            },
        )
