"""A small, dependency-free MCAP writer and reader (https://mcap.dev/spec), enough for the pod's recorders.

The writer emits an *unchunked* file with no summary section: magic, Header, Schema/Channel records, Message records,
then DataEnd, Footer and magic on close. That is a valid MCAP that the official tools and Foxglove open, and it is the
shape that suits a power cut best: every record is complete on disk once written, so a file cut off mid-flight loses at
most the record being written. `read()` stops cleanly at a torn tail instead of failing, and reports that it did.

Only what the pod needs is here: no compression, no chunks, no index, no attachments. Everything is little-endian.
"""
import struct

MAGIC = b"\x89MCAP0\r\n"

OP_HEADER = 0x01
OP_FOOTER = 0x02
OP_SCHEMA = 0x03
OP_CHANNEL = 0x04
OP_MESSAGE = 0x05
OP_DATA_END = 0x0F


def _str(s):
    b = s.encode()
    return struct.pack("<I", len(b)) + b


def _bytes(b):
    return struct.pack("<I", len(b)) + b


def _map(d):
    body = b"".join(_str(k) + _str(v) for k, v in sorted(d.items()))
    return struct.pack("<I", len(body)) + body


def _record(op, body):
    return struct.pack("<BQ", op, len(body)) + body


class Writer:
    """Append-only writer over a binary file object. Call close() to finish the file properly; if it is never called
    the file is still readable by read() up to the last whole record."""

    def __init__(self, f, profile="", library="thermal-pod mcaplite"):
        self.f = f
        self.seq = {}
        self.f.write(MAGIC + _record(OP_HEADER, _str(profile) + _str(library)))

    def add_schema(self, schema_id, name, encoding, data=b""):
        self.f.write(_record(OP_SCHEMA, struct.pack("<H", schema_id) + _str(name) + _str(encoding) + _bytes(data)))

    def add_channel(self, channel_id, topic, message_encoding, schema_id=0, metadata=None):
        self.seq[channel_id] = 0
        body = struct.pack("<HH", channel_id, schema_id) + _str(topic) + _str(message_encoding) + _map(metadata or {})
        self.f.write(_record(OP_CHANNEL, body))

    def message(self, channel_id, log_time_ns, data, publish_time_ns=None):
        self.seq[channel_id] = (self.seq[channel_id] + 1) & 0xFFFFFFFF
        pub = log_time_ns if publish_time_ns is None else publish_time_ns
        self.f.write(_record(OP_MESSAGE, struct.pack("<HIQQ", channel_id, self.seq[channel_id], log_time_ns, pub) + data))

    def close(self):
        self.f.write(_record(OP_DATA_END, struct.pack("<I", 0)) + _record(OP_FOOTER, struct.pack("<QQI", 0, 0, 0)) + MAGIC)


class _Cursor:
    def __init__(self, b):
        self.b, self.i = b, 0

    def take(self, n):
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u16(self):
        return struct.unpack("<H", self.take(2))[0]

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def str(self):
        return self.take(self.u32()).decode()

    def bytes(self):
        return self.take(self.u32())

    def map(self):
        end = self.u32() + self.i
        out = {}
        while self.i < end:
            k = self.str()
            out[k] = self.str()
        return out


class Contents:
    """What read() returns: channels {id: {topic, message_encoding, schema_id, metadata}}, schemas {id: {...}},
    messages [(channel_id, sequence, log_time_ns, publish_time_ns, data)], complete (False = torn tail or no footer)."""

    def __init__(self):
        self.channels, self.schemas, self.messages = {}, {}, []
        self.complete = False
        self.header = None

    def by_topic(self, topic):
        ids = {cid for cid, c in self.channels.items() if c["topic"] == topic}
        return [m for m in self.messages if m[0] in ids]


def read(path):
    """Read a whole file written by Writer (or any unchunked MCAP). Never raises on a truncated file."""
    with open(path, "rb") as f:
        b = f.read()
    out = Contents()
    if b[:8] != MAGIC:
        raise ValueError(f"{path}: not an MCAP file")
    i = 8
    while i + 9 <= len(b):
        op, n = struct.unpack_from("<BQ", b, i)
        if i + 9 + n > len(b):
            break                                       # torn record: the power went while it was being written
        c = _Cursor(b[i + 9:i + 9 + n])
        i += 9 + n
        if op == OP_HEADER:
            out.header = {"profile": c.str(), "library": c.str()}
        elif op == OP_SCHEMA:
            sid = c.u16()
            out.schemas[sid] = {"name": c.str(), "encoding": c.str(), "data": c.bytes()}
        elif op == OP_CHANNEL:
            cid, sid = c.u16(), c.u16()
            out.channels[cid] = {"schema_id": sid, "topic": c.str(), "message_encoding": c.str(), "metadata": c.map()}
        elif op == OP_MESSAGE:
            cid, seq, log_t, pub_t = struct.unpack_from("<HIQQ", c.b, 0)
            out.messages.append((cid, seq, log_t, pub_t, c.b[22:]))
        elif op == OP_FOOTER:
            out.complete = b[i:i + 8] == MAGIC
            break
    return out
