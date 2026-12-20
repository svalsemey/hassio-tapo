"""Tests for the MPEG transport stream helpers of the Tapo / Kasa client.

Known answers computed apart from the client pin the speaker stream byte for
byte, and synthetic streams whose digests are known pin what the extractor
finds in the layouts the cameras use: one program, audio in a program of its
own, several programs, garbage before the first packet.
"""

import hashlib
from typing import Final

from custom_components.tapo_kasa.client.mpegts import (
    PACKET_SIZE,
    TapoKasaAudioChunk,
    TapoKasaAudioCodec,
    TapoKasaAudioExtractor,
    crc32_mpeg,
    decode_pts,
    encode_pts,
    talk_header,
    talk_packets,
)
import pytest

# Audio carried by the synthetic streams: the byte values 0 to 174.
SAMPLES: Final = bytes(range(175))


def ts_packet(
    pid: int, payload: bytes, *, start: bool = True, counter: int = 0
) -> bytes:
    """Return a packet without adaptation field, its payload padded with 0xff."""
    return bytes(
        (0x47, (0x40 if start else 0) | pid >> 8, pid & 0xFF, 0x10 | counter)
    ) + payload.ljust(184, b"\xff")


def section(table_id: int, body: bytes) -> bytes:
    """Return a table section behind its pointer field, with a zero CRC."""
    return (
        b"\x00"
        + bytes((table_id,))
        + (0xB000 | len(body) + 9).to_bytes(2)
        + b"\x00\x01\xc1\x00\x00"
        + body
        + bytes(4)
    )


def pat(programs: list[tuple[int, int]]) -> bytes:
    """Return the association table of programs given as (number, table PID)."""
    return ts_packet(
        0,
        section(
            0,
            b"".join(
                number.to_bytes(2) + (0xE000 | pid).to_bytes(2)
                for number, pid in programs
            ),
        ),
    )


def pmt(pid: int, streams: list[tuple[int, int]]) -> bytes:
    """Return a program map table of streams given as (type, PID)."""
    return ts_packet(
        pid,
        section(
            2,
            (0xE000 | streams[0][1]).to_bytes(2)
            + b"\xf0\x00"
            + b"".join(
                bytes((kind,)) + (0xE000 | stream).to_bytes(2) + b"\xf0\x00"
                for kind, stream in streams
            ),
        ),
    )


def g711_pes(pid: int, samples: bytes = SAMPLES) -> bytes:
    """Return the packet of an audio PES without time stamp that fills it exactly."""
    return ts_packet(pid, b"\x00\x00\x01\xc0\x00\xb2\x80\x00\x00" + samples)


# Synthetic streams of the known answers and their SHA-256.
SINGLE_PROGRAM: Final = (
    pat([(1, 0x12)]) + pmt(0x12, [(0x1B, 0x44), (0x91, 0x45)]) + g711_pes(0x45)
)
THREE_PROGRAMS: Final = (
    pat([(1, 0x12), (2, 0x13), (3, 0x14)])
    + pmt(0x12, [(0x24, 0x44)])
    + pmt(0x13, [(0x91, 0x54)])
    + pmt(0x14, [(0x24, 0x64)])
)
OWN_PROGRAM: Final = THREE_PROGRAMS + g711_pes(0x54)
RESYNC: Final = (
    b"\x00\x13junk"
    + pat([(1, 0x1000)])
    + pmt(0x1000, [(0x90, 0x101)])
    + ts_packet(0x1FFF, b"")
    + g711_pes(0x101)
)
SESSION_SAMPLE: Final = (
    pat([(1, 0x1000)]) + pmt(0x1000, [(0x90, 0x101)]) + g711_pes(0x101)
)

# Audio found in the streams that carry some.
MULAW_SAMPLES: Final = TapoKasaAudioChunk(
    codec=TapoKasaAudioCodec.MULAW, pts=None, data=SAMPLES
)
ALAW_SAMPLES: Final = TapoKasaAudioChunk(
    codec=TapoKasaAudioCodec.ALAW, pts=None, data=SAMPLES
)

# Audio of the speaker frames of the known answers: 320 bytes, 0 to 255 then
# 0 to 63.
FRAME: Final = bytes(range(256)) + bytes(range(64))


def test_known_packets() -> None:
    """Test the builders of this module against the known packets."""
    known = {
        "474000100000b00d0001c100000001e01200000000": pat([(1, 0x12)]),
        "474000100000b0150001c100000001e0120002e0130003e01400000000": pat(
            [(1, 0x12), (2, 0x13), (3, 0x14)]
        ),
        "474000100000b00d0001c100000001f00000000000": pat([(1, 0x1000)]),
        "474012100002b0170001c10000e044f0001be044f00091e045f00000000000": pmt(
            0x12, [(0x1B, 0x44), (0x91, 0x45)]
        ),
        "474012100002b0120001c10000e044f00024e044f00000000000": pmt(
            0x12, [(0x24, 0x44)]
        ),
        "474013100002b0120001c10000e054f00091e054f00000000000": pmt(
            0x13, [(0x91, 0x54)]
        ),
        "474014100002b0120001c10000e064f00024e064f00000000000": pmt(
            0x14, [(0x24, 0x64)]
        ),
        "475000100002b0120001c10000e101f00090e101f00000000000": pmt(
            0x1000, [(0x90, 0x101)]
        ),
        "475fff10": ts_packet(0x1FFF, b""),
        "47404510000001c000b2800000" + SAMPLES.hex(): g711_pes(0x45),
        "47405410000001c000b2800000" + SAMPLES.hex(): g711_pes(0x54),
        "47410110000001c000b2800000" + SAMPLES.hex(): g711_pes(0x101),
    }

    for start, packet in known.items():
        assert packet.hex() == start.ljust(2 * PACKET_SIZE, "f")


@pytest.mark.parametrize(
    ("stream", "length", "sha256", "streams", "audio"),
    [
        (
            SINGLE_PROGRAM,
            564,
            "1f2097bd709618ba30b23baea040c51821dea85d7e5dbd9afc940a470ae0ac54",
            {0x44: 0x1B, 0x45: 0x91},
            [MULAW_SAMPLES],
        ),
        (
            OWN_PROGRAM,
            940,
            "3fa64d8ab1730f7e6811f2be0fd0b2b3733679deaea27bab93cb2237a30a364e",
            {0x44: 0x24, 0x54: 0x91, 0x64: 0x24},
            [MULAW_SAMPLES],
        ),
        (
            THREE_PROGRAMS,
            752,
            "c5c6df7e29d87565d6398882442d976b48b0eab8149d445e3e295b22f43620c2",
            {0x44: 0x24, 0x54: 0x91, 0x64: 0x24},
            [],
        ),
        (
            RESYNC,
            758,
            "ecc878f6d036b627b8ae272d67976b35718e19739cab80d09799e5cb063ffded",
            {0x101: 0x90},
            [ALAW_SAMPLES],
        ),
        (
            SESSION_SAMPLE,
            564,
            "1bd1edc68f19d482c0ec0d3ff51da2dbd7c0b1cb63dbc1bf0a711962d81291f2",
            {0x101: 0x90},
            [ALAW_SAMPLES],
        ),
    ],
    ids=[
        "single_program",
        "audio_in_its_own_program",
        "every_program_registered",
        "resync",
        "media_session",
    ],
)
@pytest.mark.parametrize("piece", [None, 1, 100, 187, 189])
def test_extractor_known_streams(
    stream: bytes,
    length: int,
    sha256: str,
    streams: dict[int, int],
    audio: list[TapoKasaAudioChunk],
    piece: int | None,
) -> None:
    """Test the audio and the streams found in the known streams.

    The result is the same whether the stream comes whole or in pieces cut
    anywhere, packets included.
    """
    extractor = TapoKasaAudioExtractor()
    size = piece or len(stream)

    found = [
        chunk
        for offset in range(0, len(stream), size)
        for chunk in extractor.feed(stream[offset : offset + size])
    ]

    assert (len(stream), hashlib.sha256(stream).hexdigest()) == (length, sha256)
    assert found == audio
    assert extractor.streams == streams


def test_talk_header() -> None:
    """Test the two packets that open the speaker stream."""
    header = talk_header()

    assert hashlib.sha256(header).hexdigest() == (
        "a73e13d7d24724fe7162be000c6d624fc542f079920350d85c90b1f0776ccb5b"
    )
    assert header.hex() == (
        "474000100000b00d0001c100000001f0002ab104b2".ljust(376, "f")
        + "475000100002b0120001c10000fffff00090e100f0005631e8cd".ljust(376, "f")
    )
    assert crc32_mpeg(bytes.fromhex("00b00d0001c100000001f000")) == 0x2AB104B2
    assert crc32_mpeg(bytes.fromhex("02b0120001c10000fffff00090e100f000")) == (
        0x5631E8CD
    )
    assert crc32_mpeg(b"") == 0xFFFFFFFF


@pytest.mark.parametrize(
    ("pts", "encoded"),
    [
        (0, "2100010001"),
        (1, "2100010003"),
        (3600, "2100011c21"),
        (90000, "210005bf21"),
        (4886718345, "298d15cf13"),
        (8589934591, "2fffffffff"),
    ],
)
def test_presentation_time_stamps(pts: int, encoded: str) -> None:
    """Test the five bytes of the known time stamps, both ways."""
    assert encode_pts(pts).hex() == encoded
    assert decode_pts(bytes.fromhex(encoded)) == pts


def test_presentation_time_stamps_wrap() -> None:
    """Test that a stamp beyond 33 bits wraps around."""
    assert encode_pts(1 << 33) == encode_pts(0)


def test_talk_packets_single_packet() -> None:
    """Test a frame that fits one packet completed by stuffing."""
    packets, counter = talk_packets(bytes(range(160)), samples=0, counter=5)

    assert packets.hex() == (
        "474100350900ffffffffffffffff000001c000a88080052100010001"
        + bytes(range(160)).hex()
    )
    assert counter == 6


def test_talk_packets_two_frames() -> None:
    """Test two frames of 320 bytes, their time stamps and continuity counters."""
    first, counter = talk_packets(FRAME, samples=0, counter=0)
    second, counter = talk_packets(FRAME, samples=320, counter=counter)

    assert len(first) == len(second) == 2 * PACKET_SIZE
    assert first[:24].hex() == "47410010000001c001488080052100010001000102030405"
    assert first[188:236].hex() == ("470100312100" + "ff" * 32 + "aaabacadaeafb0b1b2b3")
    assert hashlib.sha256(first).hexdigest() == (
        "2d54cd2145785edab3de2b659b932678c5bb1944a41811f776434a01b75a8901"
    )
    assert second[:24].hex() == "47410012000001c001488080052100011c21000102030405"
    assert second[188:196].hex() == "470100332100ffff"
    assert hashlib.sha256(second).hexdigest() == (
        "80f6a934df94151b5f213521a9c721e241272679f90a36b22a3007ca908adfc6"
    )
    assert counter == 4


@pytest.mark.parametrize(
    ("size", "start"),
    [
        (170, "47410010000001c000b280800521000100010000"),
        (169, "4741003000000001c000b1808005210001000100"),
    ],
    ids=["exact_fit", "one_byte_short"],
)
def test_talk_packets_last_packet_edges(size: int, start: str) -> None:
    """Test a PES that fills its packet, and one that leaves a single byte."""
    packets, counter = talk_packets(bytes(size), samples=0, counter=0)

    assert len(packets) == PACKET_SIZE
    assert packets[:20].hex() == start
    assert counter == 1


def test_talk_packets_empty() -> None:
    """Test that empty audio gives no packet and keeps the counter."""
    assert talk_packets(b"", samples=0, counter=7) == (b"", 7)


def test_talk_packets_counter_wraps() -> None:
    """Test that the continuity counter wraps from 15 to 0."""
    packets, counter = talk_packets(FRAME, samples=0, counter=15)

    assert (packets[3] & 0x0F, packets[191] & 0x0F, counter) == (15, 0, 1)


def test_talk_packets_split_oversized_audio() -> None:
    """Test that audio beyond one PES goes into a second one, stamped after it."""
    audio = bytes(65527 + 100)
    extractor = TapoKasaAudioExtractor()

    packets, _ = talk_packets(audio, samples=8000, counter=0)
    chunks = extractor.feed(talk_header() + packets)

    assert [(chunk.pts, len(chunk.data)) for chunk in chunks] == [
        (90000, 65527),
        ((8000 + 65527) * 90000 // 8000, 100),
    ]


def test_extractor_reads_the_speaker_stream() -> None:
    """Test that the extractor reads back what the speaker packetiser writes."""
    extractor = TapoKasaAudioExtractor()
    first, counter = talk_packets(FRAME, samples=0, counter=0)
    second, _ = talk_packets(FRAME[:100], samples=320, counter=counter)

    chunks = extractor.feed(talk_header() + first + second)

    assert chunks == [
        TapoKasaAudioChunk(codec=TapoKasaAudioCodec.ALAW, pts=0, data=FRAME),
        TapoKasaAudioChunk(codec=TapoKasaAudioCodec.ALAW, pts=3600, data=FRAME[:100]),
    ]
    assert extractor.streams == {0x100: 0x90}


@pytest.mark.parametrize(
    "packet",
    [
        bytes((0x47, 0xC1, 0x01, 0x10)) + bytes(184),
        bytes((0x47, 0x41, 0x01, 0x20, 183)) + bytes(183),
        bytes((0x47, 0x41, 0x01, 0x30, 184)) + bytes(183),
    ],
    ids=["transport_error", "adaptation_only", "adaptation_too_long"],
)
def test_extractor_skips_unusable_packets(packet: bytes) -> None:
    """Test that packets in error or without payload interrupt nothing."""
    extractor = TapoKasaAudioExtractor()

    assert extractor.feed(SESSION_SAMPLE[:376] + packet + SESSION_SAMPLE[376:]) == [
        ALAW_SAMPLES
    ]


def test_extractor_adaptation_field() -> None:
    """Test a PES packet whose payload follows an adaptation field."""
    extractor = TapoKasaAudioExtractor()
    pes = b"\x00\x00\x01\xc0\x00\x0b\x80\x00\x00" + SAMPLES[:8]
    packet = (
        bytes((0x47, 0x41, 0x01, 0x30, 183 - len(pes), 0))
        + b"\xff" * (182 - len(pes))
        + pes
    )

    assert extractor.feed(SESSION_SAMPLE[:376] + packet) == [
        TapoKasaAudioChunk(codec=TapoKasaAudioCodec.ALAW, pts=None, data=SAMPLES[:8])
    ]


def test_extractor_reassembles_across_packets() -> None:
    """Test a PES spread over packets, continued only after its start."""
    extractor = TapoKasaAudioExtractor()
    pes = b"\x00\x00\x01\xc0\x01\x03\x80\x00\x00" + bytes(range(256))
    stream = (
        SESSION_SAMPLE[:376]
        + ts_packet(0x101, SAMPLES[:50], start=False)
        + ts_packet(0x101, pes[:184])
        + ts_packet(0x101, pes[184:], start=False, counter=1)
    )

    chunks = extractor.feed(stream)

    assert [len(chunk.data) for chunk in chunks] == [256]
    assert chunks[0].data == bytes(range(256))


@pytest.mark.parametrize(
    "payload",
    [
        b"\x00\x00\x02\xc0\x00\xb2\x80\x00\x00",
        b"\x00\x00\x01\xc0\x00\x00\x80\x00\x00",
        b"\x00\x00\x01\xc0\x00\x02\x80",
        b"\x00\x00\x01\xc0\x00\x05\x80\x00\x09\x00\x00",
    ],
    ids=["no_start_code", "unbounded", "header_cut", "header_beyond_pes"],
)
def test_extractor_ignores_unusable_pes(payload: bytes) -> None:
    """Test PES the extractor cannot use, followed by a usable one."""
    extractor = TapoKasaAudioExtractor()

    chunks = extractor.feed(
        SESSION_SAMPLE[:376]
        + ts_packet(0x101, payload)
        + ts_packet(0x101, SAMPLES, start=False)
        + g711_pes(0x101)
    )

    assert chunks == [ALAW_SAMPLES]


def test_extractor_ignores_audio_before_its_tables() -> None:
    """Test that audio is only read once the tables declared its stream."""
    extractor = TapoKasaAudioExtractor()

    assert extractor.feed(g711_pes(0x101) + SESSION_SAMPLE) == [ALAW_SAMPLES]


def test_extractor_reads_tables_again() -> None:
    """Test that a new program map table changes the type of a stream."""
    extractor = TapoKasaAudioExtractor()

    chunks = extractor.feed(
        SESSION_SAMPLE + pmt(0x1000, [(0x91, 0x101)]) + g711_pes(0x101)
    )

    assert chunks == [ALAW_SAMPLES, MULAW_SAMPLES]
    assert extractor.streams == {0x101: 0x91}


@pytest.mark.parametrize(
    "table",
    [
        ts_packet(0, b"\xb5"),
        ts_packet(0, b"\x00\x00\xb0\x08" + bytes(8)),
        ts_packet(0, b"\x00\x00\xbf\xff" + bytes(16)),
        ts_packet(0x1000, b"\x00\x02\xb0\x0b\x00\x01\xc1\x00\x00\xe1\x01"),
        pat([(1, 0x1000)])[:4] + b"\x00" * 184,
    ],
    ids=[
        "section_cut",
        "section_too_short",
        "section_beyond_packet",
        "pmt_without_streams",
        "pat_without_tables",
    ],
)
def test_extractor_tolerates_broken_tables(table: bytes) -> None:
    """Test tables that cannot be read, which leave the known streams alone."""
    extractor = TapoKasaAudioExtractor()

    chunks = extractor.feed(SESSION_SAMPLE + table + g711_pes(0x101))

    assert chunks == [ALAW_SAMPLES, ALAW_SAMPLES]
    assert extractor.streams == {0x101: 0x90}


def test_extractor_ignores_continuation_of_tables() -> None:
    """Test that packets of a table which do not start a section are skipped."""
    extractor = TapoKasaAudioExtractor()
    continued = bytes((0x47, 0x00, 0x00, 0x11)) + section(0, bytes(8)).ljust(184)
    program = bytes((0x47, 0x10, 0x00, 0x11)) + bytes(184)

    assert extractor.feed(SESSION_SAMPLE + continued + program + g711_pes(0x101)) == [
        ALAW_SAMPLES,
        ALAW_SAMPLES,
    ]


def test_extractor_bounds_the_streams() -> None:
    """Test that a table declaring endless streams cannot grow the state."""
    extractor = TapoKasaAudioExtractor()
    tables = pat([(1, 0x1000)]) + b"".join(
        pmt(0x1000, [(0x90, pid) for pid in range(first, first + 30)])
        for first in range(0x200, 0x300, 30)
    )

    extractor.feed(tables + pmt(0x1000, [(0x91, 0x200)]))

    assert len(streams := extractor.streams) == 64
    assert streams[0x200] == 0x91


def test_extractor_drops_garbage_without_sync() -> None:
    """Test that bytes without a sync byte are not kept for the next chunk."""
    extractor = TapoKasaAudioExtractor()

    assert extractor.feed(b"\x00" * 1000) == []
    assert extractor.feed(SESSION_SAMPLE) == [ALAW_SAMPLES]
