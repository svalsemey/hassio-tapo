"""MPEG transport stream helpers of the media session.

The media service of a camera carries its video, its microphone and the
audio sent to its speaker in MPEG transport streams: a sequence of 188-byte
packets, each tagged with a packet identifier. The program association table
on identifier 0 names the program map tables, and each program map table
names the elementary streams of one program with their stream types. A
dual-lens camera describes each lens and its audio as programs of their own.

The microphone is G.711, which the devices declare under two stream types of
the private range (A-law and mu-law) that no standard demultiplexer decodes.
TapoKasaAudioExtractor follows the tables and reassembles the packetised
elementary stream of those types, so that a remuxer can take the raw audio
as an input of its own next to the video. It keeps the packet left
incomplete at the end of a chunk for the next one, since the media service
cuts its stream without regard for packet boundaries, and it bounds
everything it holds whatever the device sends.

The speaker takes 8 kHz A-law in a stream of its own: talk_header() returns
the two tables that open it and talk_packets() wraps audio into packets,
with the continuity counter and the presentation time the device expects.

Everything here is pure computation on bytes, without input or output.
"""

from dataclasses import dataclass
from enum import StrEnum
from functools import reduce
from typing import Final

# Size of a transport stream packet, and of its payload after the header.
PACKET_SIZE: Final = 188
_PAYLOAD_SIZE: Final = 184

# First byte of every packet.
_SYNC_BYTE: Final = 0x47

# Sampling rate of the audio the speaker plays, in samples per second.
TALK_SAMPLE_RATE: Final = 8000

# Clock of the presentation time stamps, in ticks per second.
PTS_CLOCK: Final = 90000

# Presentation time stamps count 33 bits and wrap around.
_PTS_MASK: Final = (1 << 33) - 1

# Packet identifiers of the speaker stream: program map table and audio.
_TALK_PMT_PID: Final = 0x1000
_TALK_PID: Final = 0x100

# Packet identifier that tells a program has no clock reference.
_NO_PCR_PID: Final = 0x1FFF

# Stream type of A-law audio in the private range, used by the devices.
_STREAM_TYPE_ALAW: Final = 0x90

# Table identifiers of the program association and program map tables.
_TABLE_PAT: Final = 0x00
_TABLE_PMT: Final = 0x02

# Start of every packetised elementary stream header, and the stream
# identifier of the first audio stream that follows it.
_PES_START: Final = b"\x00\x00\x01"
_AUDIO_STREAM_ID: Final = 0xC0

# Bytes that follow the length of a speaker PES before the audio: the flags
# that announce a presentation time stamp, the header length and the stamp.
_TALK_PES_HEADER: Final = 8

# Largest amount of audio one PES carries, as its 16-bit length counts the
# header bytes that follow it as well.
_MAX_PES_AUDIO: Final = 0xFFFF - _TALK_PES_HEADER

# Polynomial of the CRC-32 that closes every table section.
_CRC_POLYNOMIAL: Final = 0x04C11DB7

# Most streams the extractor registers, far above the few a camera declares,
# so that a stream full of tables cannot grow its state without end.
_MAX_STREAMS: Final = 64


def _crc_shift(crc: int, _bit: int) -> int:
    """Return the CRC register after one bit of the leading byte."""
    return ((crc << 1) ^ (_CRC_POLYNOMIAL if crc & 0x80000000 else 0)) & 0xFFFFFFFF


# Lookup table of the section CRC, one entry per value of the leading byte.
_CRC_TABLE: Final = tuple(
    reduce(_crc_shift, range(8), byte << 24) for byte in range(256)
)


class TapoKasaAudioCodec(StrEnum):
    """G.711 variant of an audio stream, valued by its raw format name in ffmpeg."""

    ALAW = "alaw"
    MULAW = "mulaw"


# Codecs of the stream types under which the devices declare G.711 audio.
_AUDIO_TYPES: Final = {
    _STREAM_TYPE_ALAW: TapoKasaAudioCodec.ALAW,
    0x91: TapoKasaAudioCodec.MULAW,
}


@dataclass(frozen=True, slots=True, kw_only=True)
class TapoKasaAudioChunk:
    """Audio of one packetised elementary stream packet.

    The presentation time is in ticks of PTS_CLOCK, None when the packet
    carries none.
    """

    codec: TapoKasaAudioCodec
    pts: int | None
    data: bytes


def crc32_mpeg(data: bytes) -> int:
    """Return the CRC-32 that closes a table section of a transport stream.

    It is the CRC-32 of the MPEG-2 systems standard: not reflected, initial
    value all ones, no final inversion, which no checksum of the standard
    library computes.
    """
    return reduce(_crc_step, data, 0xFFFFFFFF)


def _crc_step(crc: int, byte: int) -> int:
    """Return the CRC register after one byte of data."""
    return ((crc << 8) & 0xFFFFFFFF) ^ _CRC_TABLE[(crc >> 24) ^ byte]


def encode_pts(pts: int) -> bytes:
    """Return the five bytes of a presentation time stamp without decoding time.

    The value is taken modulo 2 to the power of 33, the range of the field.
    """
    pts &= _PTS_MASK
    return (
        bytes((0x21 | (pts >> 29 & 0x0E),))
        + (pts >> 14 & 0xFFFE | 1).to_bytes(2)
        + (pts << 1 & 0xFFFE | 1).to_bytes(2)
    )


def decode_pts(data: bytes) -> int:
    """Return the presentation time stamp held by the five bytes of the field."""
    return (
        (data[0] & 0x0E) << 29
        | data[1] << 22
        | (data[2] & 0xFE) << 14
        | data[3] << 7
        | data[4] >> 1
    )


def _section_packet(pid: int, table_id: int, body: bytes) -> bytes:
    """Return the packet that carries one table section, CRC and stuffing included.

    The section is the only one of its table, version 0, current, and
    identifies program or transport stream 1.
    """
    section = (
        bytes((table_id,))
        + (0xB000 | len(body) + 9).to_bytes(2)
        + b"\x00\x01\xc1\x00\x00"
        + body
    )
    return (
        bytes((_SYNC_BYTE, 0x40 | pid >> 8, pid & 0xFF, 0x10, 0))
        + section
        + crc32_mpeg(section).to_bytes(4)
    ).ljust(PACKET_SIZE, b"\xff")


def talk_header() -> bytes:
    """Return the two packets that open the speaker stream.

    The program association table declares program 1 on the program map
    table, which declares one A-law stream and no clock reference.
    """
    return _section_packet(
        0, _TABLE_PAT, (1).to_bytes(2) + (0xE000 | _TALK_PMT_PID).to_bytes(2)
    ) + _section_packet(
        _TALK_PMT_PID,
        _TABLE_PMT,
        (0xE000 | _NO_PCR_PID).to_bytes(2)
        + b"\xf0\x00"
        + bytes((_STREAM_TYPE_ALAW,))
        + (0xE000 | _TALK_PID).to_bytes(2)
        + b"\xf0\x00",
    )


def _talk_pes_packets(audio: bytes, pts: int, counter: int) -> tuple[bytes, int]:
    """Return the packets of one speaker PES and the next continuity counter.

    The last packet is completed by an adaptation field made of stuffing,
    whose length byte alone fills a single missing byte.
    """
    pes = (
        _PES_START
        + bytes((_AUDIO_STREAM_ID,))
        + (len(audio) + _TALK_PES_HEADER).to_bytes(2)
        + b"\x80\x80\x05"
        + encode_pts(pts)
        + audio
    )
    packets = bytearray()
    for offset in range(0, len(pes), _PAYLOAD_SIZE):
        chunk = pes[offset : offset + _PAYLOAD_SIZE]
        stuffing = _PAYLOAD_SIZE - len(chunk)
        packets += bytes(
            (
                _SYNC_BYTE,
                (0x40 if offset == 0 else 0) | _TALK_PID >> 8,
                _TALK_PID & 0xFF,
                (0x30 if stuffing else 0x10) | counter,
            )
        )
        if stuffing:
            packets += bytes((stuffing - 1,)) + (
                b"\x00".ljust(stuffing - 1, b"\xff") if stuffing > 1 else b""
            )
        packets += chunk
        counter = (counter + 1) & 0x0F
    return bytes(packets), counter


def talk_packets(audio: bytes, *, samples: int, counter: int) -> tuple[bytes, int]:
    """Return the speaker packets of A-law audio and the next continuity counter.

    The audio goes into one PES, or into several when it exceeds what one
    PES holds. The samples are the number of samples sent before this audio
    in the stream, which gives its presentation time; the counter is the
    continuity counter of the first packet, kept by the caller from one call
    to the next. Empty audio gives no packet.
    """
    packets = b""
    for offset in range(0, len(audio), _MAX_PES_AUDIO):
        pes, counter = _talk_pes_packets(
            audio[offset : offset + _MAX_PES_AUDIO],
            (samples + offset) * PTS_CLOCK // TALK_SAMPLE_RATE,
            counter,
        )
        packets += pes
    return packets, counter


def _section_body(payload: bytes) -> bytes | None:
    """Return the body of the table section a packet payload starts, or None.

    The body lies between the five bytes that follow the section length and
    the CRC, which is not checked: the devices are not consistent about it.
    A section that does not fit in the packet is ignored, as no table of a
    camera needs more than one.
    """
    section = payload[1 + payload[0] :]
    if len(section) < 3:
        return None
    length = (section[1] << 8 | section[2]) & 0x0FFF
    return section[8 : 3 + length - 4] if 9 <= length <= len(section) - 3 else None


class TapoKasaAudioExtractor:
    """Collect the G.711 audio of an MPEG transport stream fed in chunks.

    The chunks are fed in the order of the stream. Bytes that do not start a
    packet are skipped until the next sync byte, the tables are read again
    each time they come by, and the PES of an audio stream are reassembled
    across packets and chunks. A PES whose length is not given, which the
    standard only allows for video, is ignored.
    """

    def __init__(self) -> None:
        """Start without any table nor pending data."""
        # Start of a packet whose end has not been fed yet.
        self._pending = b""
        # Identifiers of the program map tables the association table names.
        self._tables: frozenset[int] = frozenset()
        # Stream type of every elementary stream, by packet identifier.
        self._streams: dict[int, int] = {}
        # Audio PES being reassembled: announced length and bytes so far.
        self._assembly: dict[int, tuple[int, bytearray]] = {}

    @property
    def streams(self) -> dict[int, int]:
        """Return the stream type of every elementary stream declared so far."""
        return dict(self._streams)

    def feed(self, data: bytes) -> list[TapoKasaAudioChunk]:
        """Read a chunk of the stream and return the audio PES it completes."""
        buffer = self._pending + data
        chunks: list[TapoKasaAudioChunk] = []
        position = buffer.find(_SYNC_BYTE)
        while position != -1 and len(buffer) - position >= PACKET_SIZE:
            if (
                chunk := self._packet(buffer[position : position + PACKET_SIZE])
            ) is not None:
                chunks.append(chunk)
            position = buffer.find(_SYNC_BYTE, position + PACKET_SIZE)
        self._pending = b"" if position == -1 else buffer[position:]
        return chunks

    def _packet(self, packet: bytes) -> TapoKasaAudioChunk | None:
        """Read one packet and return the audio PES it completes, if any.

        Packets flagged in error, without payload or with an adaptation field
        longer than the packet are skipped.
        """
        pid = (packet[1] << 8 | packet[2]) & 0x1FFF
        start = bool(packet[1] & 0x40)
        offset = 5 + packet[4] if packet[3] & 0x20 else 4
        if packet[1] & 0x80 or not packet[3] & 0x10 or offset >= PACKET_SIZE:
            return None
        payload = packet[offset:]
        if pid == 0:
            if start and (body := _section_body(payload)) is not None:
                self._tables = frozenset(
                    (body[index + 2] << 8 | body[index + 3]) & 0x1FFF
                    for index in range(0, len(body) - 3, 4)
                    if body[index] << 8 | body[index + 1]
                )
        elif pid in self._tables:
            if start and (body := _section_body(payload)) is not None:
                self._program(body)
        elif self._streams.get(pid) in _AUDIO_TYPES:
            return self._audio(pid, start, payload)
        return None

    def _program(self, body: bytes) -> None:
        """Register the elementary streams a program map table declares."""
        if len(body) < 4:
            return
        index = 4 + ((body[2] << 8 | body[3]) & 0x0FFF)
        while index + 5 <= len(body):
            pid = (body[index + 1] << 8 | body[index + 2]) & 0x1FFF
            if pid in self._streams or len(self._streams) < _MAX_STREAMS:
                self._streams[pid] = body[index]
            index += 5 + ((body[index + 3] << 8 | body[index + 4]) & 0x0FFF)

    def _audio(
        self, pid: int, start: bool, payload: bytes
    ) -> TapoKasaAudioChunk | None:
        """Add a payload to the PES of an audio stream, and return it once complete.

        Bytes beyond the announced length are dropped, and so is a PES whose
        header claims more bytes than the PES holds.
        """
        if start:
            self._assembly.pop(pid, None)
            if (
                payload[:3] == _PES_START
                and len(payload) >= 6
                and (size := payload[4] << 8 | payload[5])
            ):
                self._assembly[pid] = (size, bytearray(payload[6:]))
        elif (entry := self._assembly.get(pid)) is not None:
            entry[1].extend(payload)
        if (entry := self._assembly.get(pid)) is None or len(entry[1]) < entry[0]:
            return None
        del self._assembly[pid]
        if len(pes := bytes(entry[1][: entry[0]])) < 3 or len(pes) < 3 + pes[2]:
            return None
        return TapoKasaAudioChunk(
            codec=_AUDIO_TYPES[self._streams[pid]],
            pts=decode_pts(pes[3:8]) if pes[1] & 0x80 and pes[2] >= 5 else None,
            data=pes[3 + pes[2] :],
        )
