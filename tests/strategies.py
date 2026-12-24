"""Hypothesis strategies shared by the property tests of the Tapo / Kasa integration.

The properties check that the helpers reading what devices answer are total:
whatever a device writes, they return a value of the expected shape or raise
the error the client documents. The strategies below generate those answers
once for every test module, so that two properties never disagree on what a
device may send.

The JSON values differ by their numbers. JSON_VALUES covers any value a
device writes, its integers within 32 bits and its texts a little longer;
FINITE_VALUES lets integers grow without bound, for the codecs that must
carry them, and JSON_OBJECTS holds them in an object. COMPARABLE_VALUES adds
the infinities Python decodes, and DECODED_VALUES not-a-number as well,
which equals nothing, for the readers that must refuse whatever stands in
place of a value. ANSWERS are the nested objects of the camera dialect,
whose members take the names answers use: plain members, the meta members
that start with a dot, and the members named after a lens. COMPONENT_ENTRIES
are entries of a component list in both shapes the families write, and in
neither. LIST_ITEMS are the elements of a list of devices, whose entries
name a few devices of LISTED_IDS so that a device is often listed twice.
BASE64_TEXTS are the names of devices, written in clear or in Base64, and
MAC_OCTETS with MAC_SEPARATORS the parts of a MAC address in every writing
the families use.
"""

from base64 import b64encode
from typing import Any, Final

from hypothesis import strategies as st

# Floats a device writes: finite, since no device writes NaN or infinity.
_FINITE_FLOATS: Final = st.floats(allow_nan=False, allow_infinity=False)

# Longest text and longest member name of a generated JSON value, most
# elements of one of its containers and most values at its leaves: small
# enough for many examples.
_TEXT_SIZE: Final = 8
_CONTAINER_SIZE: Final = 4
_LEAVES: Final = 12


def _json_values(
    numbers: st.SearchStrategy[int | float], text_size: int = _TEXT_SIZE
) -> st.SearchStrategy[Any]:
    """Return a strategy of JSON values whose numbers come from a strategy."""
    return st.recursive(
        st.none() | st.booleans() | numbers | st.text(max_size=text_size),
        lambda inner: (
            st.lists(inner, max_size=_CONTAINER_SIZE)
            | st.dictionaries(
                st.text(max_size=_TEXT_SIZE), inner, max_size=_CONTAINER_SIZE
            )
        ),
        max_leaves=_LEAVES,
    )


# Any JSON value a device writes, its integers within 32 bits.
JSON_VALUES: Final = _json_values(
    st.integers(-(2**31), 2**31) | _FINITE_FLOATS, text_size=12
)

# Any JSON value a device writes, its integers of any size.
FINITE_VALUES: Final = _json_values(st.integers() | _FINITE_FLOATS)

# JSON objects as a device writes them, with values of FINITE_VALUES.
JSON_OBJECTS: Final = st.dictionaries(
    st.text(max_size=_TEXT_SIZE), FINITE_VALUES, max_size=_CONTAINER_SIZE
)

# Any JSON value Python decodes that equals itself: the infinities, which
# Python decodes as well, but no NaN.
COMPARABLE_VALUES: Final = _json_values(st.integers() | st.floats(allow_nan=False))

# Any JSON value Python decodes, NaN and the infinities among them.
DECODED_VALUES: Final = _json_values(st.integers() | st.floats())

# Identifiers of the few synthetic devices the entries of a generated list of
# devices name, so that a list often names a device twice.
LISTED_IDS: Final = ("0F", "1F", "2F", "3F")

# Elements of a list of devices: entries naming one of LISTED_IDS by a text,
# entries naming no device by a text, and any other value an array holds.
LIST_ITEMS: Final = st.one_of(
    st.fixed_dictionaries(
        {"device_id": st.sampled_from(LISTED_IDS)},
        optional={"alias": st.text(max_size=8)},
    ),
    st.fixed_dictionaries(
        {},
        optional={
            "device_id": st.none() | st.booleans() | st.integers() | st.just([]),
            "alias": st.text(max_size=8),
        },
    ),
    JSON_VALUES,
)

# Entries of a component list, of both shapes and of neither.
COMPONENT_ENTRIES: Final = st.fixed_dictionaries(
    {},
    optional={
        "name": st.text(max_size=6) | st.integers(),
        "version": st.integers(0, 9) | st.booleans() | st.text(max_size=2),
        "id": st.text(max_size=6) | st.none(),
        "ver_code": st.integers(0, 9) | st.floats(0, 9),
    },
)

# Names a member of an answer can have: plain, meta, per lens or anything.
MEMBER_NAMES: Final = st.sampled_from(
    [".name", ".type", "switch", "switch_chn", "image", "1", "2", "chn_id"]
) | st.text(max_size=6)

# JSON values whose members take the names answers use.
ANSWERS: Final = st.recursive(
    st.none() | st.booleans() | st.integers(-5, 5) | st.text(max_size=4),
    lambda inner: (
        st.lists(inner, max_size=3) | st.dictionaries(MEMBER_NAMES, inner, max_size=4)
    ),
    max_leaves=16,
)

# Texts as devices write names: in clear, or in Base64 of any bytes, which are
# not always UTF-8.
BASE64_TEXTS: Final = st.one_of(
    st.text(max_size=40), st.binary(max_size=30).map(b64encode).map(bytes.decode)
)

# The six octets of a MAC address.
MAC_OCTETS: Final = st.lists(st.integers(0, 255), min_size=6, max_size=6)

# Separators the families write between the octets of a MAC address: dashes,
# colons, or none, as the devices paired with a hub write it.
MAC_SEPARATORS: Final = st.sampled_from(["-", ":", ""])
