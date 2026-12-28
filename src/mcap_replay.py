"""Bounded offline replay of Wuji Hand 2 TopicRecorder streams.

MCAP log_time and ControlModeTimelineV1.timestamp_ns are host UNIX ns.
publish_time can be device uptime and must never be used for unit alignment.
https://docs.wuji.tech/zh/wuji-sdk/latest/api/recording
"""
from bisect import bisect_left, bisect_right
from hashlib import sha256
from io import BytesIO
import json
import math
import re
import struct
from zlib import crc32

import lz4.frame
import zstandard
from mcap.data_stream import ReadDataStream
from mcap.opcode import Opcode
from mcap.records import Channel, Chunk, Footer, Header, Message, Schema


MAX_INPUT_BYTES = 128 << 20
MAX_CHUNK_BYTES = 16 << 20
MAX_DECODED_BYTES = 256 << 20
MAX_FRAMES = 100_000
# Snapshots normally arrive every 200 ms. Do not extrapolate across outages.
MAX_INTERVAL_NS = 500_000_000
_MAGIC = b'\x89MCAP0\r\n'
_PREFIX = struct.Struct('<BQ')
_SERIAL = r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}'
_TOPIC = re.compile(rf'/({_SERIAL})/joint_states(/control_mode)?')
_NIDS = tuple(i for i in range(1,25) if i%5)
_INDEX = {nid: i for i, nid in enumerate(_NIDS)}
_MODES = {'MIT':1, 'MIT_V2':2, 'Position':3}
_UNITS = (None, 'A', 'N*m', 'N*m')


class MultipleDevices(ValueError):
    def __init__(self, serials):
        self.serials = sorted(serials)
        super().__init__('请选择要回放的设备 / Choose a device to replay')


class _Invalid(ValueError):
    pass


def _require(condition):
    if not condition:
        raise _Invalid('MCAP 记录损坏或不完整 / Invalid or incomplete MCAP')


def _limit(condition):
    if not condition:
        raise _Invalid('MCAP 超出离线回放限制 / MCAP exceeds replay limits')


class _RecordStream(ReadDataStream):
    """Keep the public MCAP record decoders inside one exact record boundary."""
    def read(self, length):
        _require(0 <= length <= MAX_CHUNK_BYTES + 65536)
        data = super().read(length)
        _require(len(data) == length)
        return data


def _parse(cls, body):
    stream = _RecordStream(BytesIO(body))
    item = cls.read(stream, len(body)) if cls is Message else cls.read(stream)
    _require(stream.count == len(body))
    return item


def _unpack(chunk, available):
    # Check the declared size AND bound actual codec output. A normal MCAP
    # reader may allocate all of a compressed frame before checking its size.
    size = chunk.uncompressed_size
    _limit(0 < size <= min(MAX_CHUNK_BYTES, available))
    data = chunk.data
    if chunk.compression == 'lz4':
        decoder = lz4.frame.LZ4FrameDecompressor()
        raw = decoder.decompress(data, max_length=size+1)
        _require(decoder.eof and not decoder.unused_data)
    elif chunk.compression == 'zstd':
        params = zstandard.get_frame_parameters(data)
        _limit(params.window_size <= MAX_CHUNK_BYTES)
        _require(params.content_size in (size, zstandard.CONTENTSIZE_UNKNOWN))
        raw = zstandard.ZstdDecompressor().decompress(data, max_output_size=size,
                                                     allow_extra_data=False)
    elif chunk.compression == '':
        raw = data
    else:
        raise _Invalid('不支持该 MCAP 压缩方式 / Unsupported MCAP compression')
    _require(len(raw)==size and (not chunk.uncompressed_crc or crc32(raw)==chunk.uncompressed_crc))
    return raw


def _read(stream, length):
    data = stream.read(length)
    _require(isinstance(data, bytes) and len(data)==length)
    return data


def _records(source):
    """Walk data in file order without seeking through untrusted indexes."""
    _require(_read(source,8)==_MAGIC)
    total, decoded, count = 8, 0, 0
    checksum = crc32(_MAGIC)
    summary = None
    while True:
        prefix = _read(source,9)
        code, length = _PREFIX.unpack(prefix)
        total += 9 + length
        count += 1
        _limit(total+8 <= MAX_INPUT_BYTES and count <= 1_000_000 and length <= MAX_CHUNK_BYTES+65536)
        body = _read(source,length)
        _require((count==1) == (code==Opcode.HEADER))
        if summary is not None:
            if code==Opcode.FOOTER:
                footer = _parse(Footer,body)
                _require(footer.summary_start in (0,summary))
                actual = crc32(body[:16],crc32(prefix,checksum))
                _require(not footer.summary_crc or footer.summary_crc==actual)
                _require(_read(source,8)==_MAGIC and source.read(1)==b'')
                return
            _require(code not in (Opcode.DATA_END,Opcode.MESSAGE,Opcode.CHUNK))
            checksum = crc32(body,crc32(prefix,checksum))
            continue
        if code==Opcode.DATA_END:
            expected, = struct.unpack('<I',body)
            _require(not expected or expected==checksum)
            summary, checksum = total, 0
            continue
        _require(code!=Opcode.FOOTER)
        checksum = crc32(body,crc32(prefix,checksum))
        if code==Opcode.CHUNK:
            raw = _unpack(_parse(Chunk,body),MAX_DECODED_BYTES-decoded)
            decoded += len(raw)
            offset = 0
            while offset < len(raw):
                inner, size = _PREFIX.unpack_from(raw,offset)
                offset += 9
                count += 1
                _limit(count <= 1_000_000)
                _require(size <= len(raw)-offset and inner in (Opcode.SCHEMA,Opcode.CHANNEL,Opcode.MESSAGE))
                yield inner, raw[offset:offset+size]
                offset += size
            del raw
        else:
            decoded += length
            _limit(decoded <= MAX_DECODED_BYTES)
            if code==Opcode.HEADER:
                _limit(length <= 65536)
                _parse(Header,body)
            elif code in (Opcode.SCHEMA,Opcode.CHANNEL,Opcode.MESSAGE):
                yield code,body


def _object(pairs):
    obj = dict(pairs)
    _require(len(obj)==len(pairs))
    return obj


def _json(message):
    _limit(len(message.data) <= 65536)
    obj = json.loads(message.data.decode('utf-8'),object_pairs_hook=_object,parse_constant=lambda _:None)
    _require(isinstance(obj,dict))
    return obj


def _number(value):
    if type(value) not in (float,int):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _state(obj,stamp,observed):
    joints = obj.get('joints')
    _require(isinstance(joints,list) and len(joints)<=20)
    if 'num_joints' in obj:
        _require(type(obj['num_joints']) is int and obj['num_joints']==len(joints))
    positions, efforts = [None]*20, [None]*20
    seen = set()
    for j in joints:
        _require(isinstance(j,dict))
        nid = j.get('nid')
        _require(type(nid) is int and nid in _INDEX and nid not in seen)
        seen.add(nid)
        i = _INDEX[nid]
        positions[i], efforts[i] = _number(j.get('position')), _number(j.get('effort'))
    observed.update(seen)
    return [stamp, positions, efforts]


def _event(obj):
    ns = obj.get('timestamp_ns')
    _require(type(ns) is int and 0 <= ns < 2**64)
    modes, units = obj.get('modes'),obj.get('effort_units')
    if (obj.get('kind')!='snapshot' or obj.get('status') not in ('ok','partial')
            or not isinstance(modes,list) or not isinstance(units,list)
            or len(modes)!=20 or len(units)!=20):
        # Includes all writes (even aborted ones), gaps, epoch changes,
        # failed reads and unrecognized events. Never skip a barrier.
        return ns, None
    # Retain short codes, not twenty new mode strings for every snapshot.
    codes = (_MODES.get(m,0) if isinstance(m,str) else 0 for m in modes)
    valid = tuple(code if _UNITS[code]==unit else 0 for code,unit in zip(codes,units))
    return ns, valid


def _timeline(events):
    times, evidence = [], []
    for stamp, modes in sorted(events,key=lambda e:e[0]):
        if times and times[-1]==stamp:
            # No ordering proof when multiple events share an instant.
            evidence[-1] = None
        else:
            times.append(stamp)
            evidence.append(modes)
    return times,evidence


def _units(timeline, stamp, indices, efforts):
    times, evidence = timeline
    lo = bisect_left(times,stamp)-1
    hi = bisect_right(times,stamp)
    if lo<0 or hi==len(times) or any(evidence[j] is None for j in range(lo,hi+1)):
        return [None]*len(indices)
    if any(times[j+1]-times[j] > MAX_INTERVAL_NS for j in range(lo,hi)):
        return [None]*len(indices)
    # Compare modes too. Position and MIT_V2 have the same unit but a
    # transition between them is not evidence of a stable measurement.
    a,b = evidence[lo],evidence[hi]
    middle = evidence[lo+1]
    return [_UNITS[a[i]] if effort is not None and a[i]==middle[i]==b[i] else None
            for i,effort in zip(indices,efforts)]


def _decode(source, serial):
    schemas, channels, topics = {}, {}, set()
    definitions = {}
    devices, observed, events, frames = set(), set(), [], []
    selected = serial
    for code,body in _records(source):
        if code in (Opcode.SCHEMA,Opcode.CHANNEL):
            # MCAP permits identical definitions in successive chunks.
            # Retain fingerprints, never accumulate arbitrary schema bodies.
            _limit(len(body) <= (1<<20 if code==Opcode.SCHEMA else 65536))
            key = code, struct.unpack_from('<H',body)[0]
            fingerprint = sha256(body).digest()
            if key in definitions:
                _require(definitions[key]==fingerprint)
                continue
            definitions[key] = fingerprint
        if code==Opcode.SCHEMA:
            _limit(len(schemas)<1024)
            schema = _parse(Schema,body)
            _require(schema.id)
            _limit(len(schema.name)<=512 and len(schema.encoding)<=64)
            schemas[schema.id] = schema.name,schema.encoding
        elif code==Opcode.CHANNEL:
            _limit(len(channels)<1024)
            ch = _parse(Channel,body)
            channels[ch.id] = None
            match = _TOPIC.fullmatch(ch.topic)
            if not match:
                continue
            sn, mode = match.groups()
            _require(ch.topic not in topics)
            topics.add(ch.topic)
            schema = schemas.get(ch.schema_id)
            _require(ch.message_encoding=='json' and schema and schema[1]=='jsonschema')
            if mode:
                _require(schema[0]=='ControlModeTimelineV1')
            else:
                devices.add(sn)
                _limit(len(devices)<=64)
            channels[ch.id] = sn, bool(mode)
        else:
            _require(len(body)>=22)
            channel, = struct.unpack_from('<H',body)
            _require(channel in channels)
            info = channels[channel]
            if not info or selected is not None and info[0]!=selected:
                continue
            sn, mode = info
            message = _parse(Message,body)
            obj = _json(message)
            if mode:
                _limit(len(events)<MAX_FRAMES)
                events.append((sn,_event(obj)))
            else:
                if selected is None:
                    selected = sn
                _limit(len(frames)<MAX_FRAMES)
                frames.append(_state(obj,message.log_time,observed))
    if serial is None and len(devices)>1:
        raise MultipleDevices(devices)
    if not frames or not observed or selected not in devices:
        raise _Invalid('未找到目标设备的关节反馈 / No matching joint states')
    timeline = _timeline(event for sn,event in events if sn==selected)
    nids = sorted(observed)
    indices = [_INDEX[nid] for nid in nids]
    frames.sort(key=lambda r:r[0])
    first = frames[0][0]
    for row in frames:
        stamp, positions, efforts = row
        if len(nids)<20:
            positions = [positions[i] for i in indices]
            efforts = [efforts[i] for i in indices]
        row[:] = [(stamp-first)/1e9,positions,efforts,_units(timeline,stamp,indices,efforts)]
    return dict(serial=selected,nids=nids,frames=frames)


def read_mcap(source, *, serial=None):
    """Read an open binary stream, returning [seconds, positions, efforts, units].

    The caller owns the stream. No SDK, transport, or filesystem operations.
    """
    if serial is not None and (not isinstance(serial,str) or not re.fullmatch(_SERIAL,serial)):
        raise ValueError('设备序列号无效 / Invalid device serial')
    try:
        return _decode(source,serial)
    except (_Invalid,MultipleDevices):
        raise
    except Exception as error:
        raise ValueError('无法读取 MCAP 录制 / Cannot read MCAP recording') from error
