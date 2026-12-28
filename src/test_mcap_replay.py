"""Synthetic SDK-shaped JSON in real MCAP containers. No device imports."""
import io
import json
import struct
import unittest
from unittest.mock import patch

from mcap.writer import Writer, CompressionType
from mcap.opcode import Opcode
from mcap.data_stream import RecordBuilder
from mcap.records import Channel, DataEnd, Footer, Header, Message, Schema, Chunk
import zstandard
import mcap_replay as replay

BASE = 1_798_000_000_000_000_000
MS = 1_000_000


def snapshot(ms, mode='MIT', **overrides):
    item = dict(kind='snapshot', timestamp_ns=BASE + ms * MS, status='ok',
                modes=[mode]*20, effort_units=['A' if mode=='MIT' else 'N*m']*20)
    return dict(item, **overrides)


def joint(nid=1, position=.1, effort=.02):
    return dict(nid=nid, position=position, velocity=0., effort=effort)


def state(*joints):
    return dict(header=dict(seq=8, timestamp_us=999, frame_id='left'),
                num_joints=len(joints), joints=list(joints))


def recording(rows, compression=CompressionType.LZ4, *, chunked=True, mode_schema='ControlModeTimelineV1'):
    """Rows use a serial, host log time in ms, and a state or mode event."""
    buffer = io.BytesIO()
    writer = Writer(buffer, compression=compression, use_chunking=chunked,
                    chunk_size=1024, enable_data_crcs=True)
    writer.start()
    schemas = [writer.register_schema(name, 'jsonschema', b'{"type":"object"}')
               for name in ('JointStateFrame',mode_schema)]
    channels = {}
    for serial, ms, obj in rows:
        timeline = isinstance(obj,dict) and 'kind' in obj
        topic = '/' + serial + '/joint_states' + ('/control_mode' if timeline else '')
        if topic not in channels:
            channels[topic] = writer.register_channel(topic, 'json', schemas[timeline])
        data = obj if isinstance(obj,bytes) else json.dumps(obj).encode()
        writer.add_message(channels[topic], BASE+ms*MS, data, 999000)
    writer.finish()
    buffer.seek(0)
    return buffer


def one(*rows, **kwargs):
    return recording([('HAND-A',t,r) for t,r in rows],**kwargs)


class McapReplayTests(unittest.TestCase):
    def test_real_containers_unsorted_messages_and_mode_changes(self):
        for compression, chunked in [(c, True) for c in CompressionType] + [(CompressionType.NONE,False)]:
            with self.subTest(codec=compression, chunked=chunked):
                source = one((10,snapshot(0)), (312,snapshot(300,'MIT_V2')),
                    (500,state(joint(7,.3,.05))), (1,snapshot(600,'MIT_V2')),
                    (100,state(joint(7))), (190,snapshot(200)), (250,state(joint(7,.2,-.01))),
                    compression=compression, chunked=chunked)
                result = replay.read_mcap(source)
                self.assertFalse(source.closed)
                self.assertEqual(result['serial'], 'HAND-A')
                self.assertEqual(result['nids'], [7])
                self.assertEqual(result['frames'], [[0.,[.1],[.02],['A']],
                    [.15,[.2],[-.01],[None]], [.4,[.3],[.05],['N*m']]])

    def test_sparse_partial_snapshots_use_nid_not_array_order(self):
        left,right = snapshot(0,status='partial'),snapshot(200,status='partial')
        for event in (left,right):
            event['modes'][4]='Position'; event['effort_units'][4]='N*m'
            event['modes'][19]=event['effort_units'][19]=None
        result = replay.read_mcap(one((0,left),(200,right),
            (1,state(joint(24),joint(6,.9,-.2))),(2,state(joint(1,None,None),joint(6)))))
        self.assertEqual(result['nids'],[1,6,24])
        self.assertEqual(result['frames'][0],[0.,[None,.9,.1],[None,-.2,.02],[None,'N*m',None]])
        self.assertEqual(result['frames'][1][1:3],[[None,.1,None],[None,.02,None]])

    def test_unbracketed_timelines_and_conflicting_slots_do_not_guess(self):
        for events in ([],[snapshot(0)],[snapshot(200)],[snapshot(0),snapshot(800)],
                       [snapshot(0),snapshot(200,status='unavailable')],
                       [snapshot(0),snapshot(200,status='uncertain')],
                       [snapshot(0),snapshot(200,modes=['MIT']*19)],
                       [snapshot(0,'Position'),snapshot(200,'MIT_V2')],
                       [snapshot(0),snapshot(200,effort_units=['N*m']*20)],
                       [snapshot(0,'Off'),snapshot(200,'Off')]):
            with self.subTest(events=events):
                data = one((100,state(joint())),*((0,e) for e in events))
                self.assertEqual(replay.read_mcap(data)['frames'][0][-1],[None])
        a,b = snapshot(0),snapshot(200)
        b['modes'][0]='MIT_V2';b['effort_units'][0]='N*m'
        data = one((0,a),(200,b),(100,state(joint(1),joint(24))))
        self.assertEqual(replay.read_mcap(data)['frames'][0][-1],[None,'A'])

    def test_every_write_gap_or_epoch_barrier_blocks_the_whole_interval(self):
        for kind in ('write_started','write_failed','write_aborted','write_succeeded',
                     'gap','epoch_changed','future_event'):
            with self.subTest(kind=kind):
                data = one((0,snapshot(0)),(200,snapshot(200)),(400,snapshot(400)),
                    (0,dict(kind=kind,timestamp_ns=BASE+100*MS)),(99,state(joint())),
                    (101,state(joint())),(300,state(joint())))
                self.assertEqual([row[-1] for row in replay.read_mcap(data)['frames']],[[None],[None],['A']])

    def test_nanosecond_boundary_duplicate_event_and_edge_frames(self):
        for extra in (dict(kind='gap',timestamp_ns=BASE+1),snapshot(0,'MIT_V2')):
            data = one((0,snapshot(0)),(200,snapshot(200)),(0,extra),
                       (0,state(joint())),(100,state(joint())),(200,state(joint())))
            self.assertEqual([r[-1] for r in replay.read_mcap(data)['frames']],[[None]]*3)

    def test_multiple_hands_do_not_share_a_timeline(self):
        def source():
            return recording([('B',100,state(joint(2))),('A',100,state(joint(1))),
                              ('A',0,snapshot(0)),('A',200,snapshot(200))])
        with self.assertRaises(replay.MultipleDevices) as caught:
            replay.read_mcap(source())
        self.assertEqual(caught.exception.serials,['A','B'])
        self.assertEqual(replay.read_mcap(source(),serial='B')['frames'][0][-1],[None])
        self.assertEqual(replay.read_mcap(source(),serial='A')['frames'][0][-1],['A'])
        for serial in ('other','',False,'A '):
            with self.assertRaises(ValueError):
                replay.read_mcap(source(),serial=serial)

    def test_missing_or_invalid_values_stay_null(self):
        data=one((0,state(joint(1,'0.1',False),joint(2,None,1e309))))
        self.assertEqual(replay.read_mcap(data)['frames'][0][1:3],[[None,None],[None,None]])

    def test_unrepresentable_numbers_do_not_erase_valid_measurements(self):
        data=one((0,state(joint(1,10**500,.2),joint(2,.4,10**500))))
        self.assertEqual(replay.read_mcap(data)['frames'][0][1:3],[[None,.4],[.2,None]])

    def test_streaming_zstd_repeated_definitions_and_conflicting_ids(self):
        # The MCAP specification allows repeated identical definitions.
        # Streaming encoders can omit the frame content size from Zstandard.
        for replace in ('neither','schema','channel'):
            with self.subTest(replace=replace):
                contents=RecordBuilder()
                for second in (False,True):
                    schema='Different' if second and replace=='schema' else 'JointStateFrame'
                    topic='/OTHER' if second and replace=='channel' else '/A'
                    Schema(1,b'{}','jsonschema',schema).write(contents)
                    Channel(1,topic+'/joint_states','json',{},1).write(contents)
                    Message(1,BASE,json.dumps(state(joint())).encode(),0,1).write(contents)
                raw=contents.end()
                encoded=zstandard.ZstdCompressor(write_content_size=False).compress(raw)
                records=RecordBuilder()
                Header('', 'Synthetic').write(records)
                Chunk('zstd',encoded,BASE,BASE,0,len(raw)).write(records)
                DataEnd(0).write(records)
                Footer(0,0,0).write(records)
                magic=b'\x89MCAP0\r\n'
                stream=io.BytesIO(magic+records.end()+magic)
                if replace=='neither':
                    frames=replay.read_mcap(stream)['frames']
                    self.assertEqual([row[0] for row in frames],[0.,0.])
                else:
                    with self.assertRaises(ValueError):
                        replay.read_mcap(stream)

    def test_invalid_message_or_ambiguous_identity_is_not_accepted(self):
        for obj in (state(joint(5)),state(joint(1),joint(1)),state(joint(True)),
                    dict(state(joint()),num_joints=2),{},b'[]',b'{"joints":[],"joints":[]}',
                    b'{',dict(kind='write_failed',timestamp_ns=False)):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                replay.read_mcap(one((0,obj),(1,state(joint()))))

    def test_corruption_and_resource_limits(self):
        data=one((1,state(joint())),(2,state(joint()))).getvalue()
        changed=bytearray(data)
        changed[-14]^=1
        for raw in (b'',data[:-1],data[:-50],data+b'junk',bytes(changed),
                    data[:8]+struct.pack('<BQ',Opcode.CHUNK,2**63)):
            with self.subTest(size=len(raw)),self.assertRaises(ValueError):
                replay.read_mcap(io.BytesIO(raw))
        for key in ('MAX_INPUT_BYTES','MAX_CHUNK_BYTES','MAX_DECODED_BYTES','MAX_FRAMES'):
            with self.subTest(key=key),patch.object(replay,key,1),self.assertRaises(ValueError):
                replay.read_mcap(io.BytesIO(data))

    def test_false_chunk_size_refused_before_bulk_decompression(self):
        for codec in (CompressionType.LZ4,CompressionType.ZSTD,CompressionType.NONE):
            data=bytearray(one((1,state(joint())),compression=codec).getvalue())
            offset=8
            while data[offset]!=Opcode.CHUNK:
                offset+=9+struct.unpack_from('<Q',data,offset+1)[0]
            struct.pack_into('<Q',data,offset+9+16,8)
            with self.subTest(codec=codec),self.assertRaises(ValueError):
                replay.read_mcap(io.BytesIO(data))
