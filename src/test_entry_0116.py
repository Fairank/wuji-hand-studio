"""Windows connection transfers, isolated fake CLI and SDK only."""
from unittest.mock import patch
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

import test_direct_handoff_0115 as live
import test_fast_entry_0115 as entry
from test_viewer_entry_latency_0115 import SN, ROW, LOCAL


class SdkReturnTests(unittest.TestCase):
    def test_explicit_readonly_hand_connection_overlaps_only_software_wakeup(self):
        import test_connection_switch as switches
        case=switches.SwitchTests()
        with case.environment() as e:
            warm=e.c._warm_teleoperation_runtime=Mock()
            e.service.start(case.command(e,'hand',switches.HAND))
            warm.assert_called_once_with({'mode':'wsl'})
            self.assertEqual([c['name'] for c in e.calls],['connect'])

    def test_only_a_verified_stream_over_the_live_native_socket_supplies_an_endpoint(self):
        from glove_bridge import GloveBridge
        source=dict(mode='teleoperation',serial=SN,profile='hand2_right',session=5,user_id='one')
        addr=ROW['address'].split('//')[1]
        for case in ('ok','closed','stale','serial','active','route','link','pending','other_user',
                     'preparing','unpairing','unknown'):
            with self.subTest(case=case):
                g=GloveBridge(Mock());g.session=5;g.thread=NS(is_alive=lambda:True);g.last_update=time.monotonic()
                g.state.update(connection='receiving',glove_serial=SN,profile='hand2_right',user=dict(user_id='one'),
                               stream=dict(fresh=True,age_ms=0,timeout_ms=250),hardware=dict(active=False))
                sock=Mock()
                sock.getsockname.return_value=(LOCAL,61001)
                sock.getpeername.return_value=('192.168.2.101',50001)
                link=NS(_socket=sock,setting=SN+'|'+addr+'|token')
                g.client=NS(_glove_link=link)
                g._continuation=dict(glove_route=dict(source='official_discovery',serial=SN,address=addr))
                if case=='closed':sock.getsockname.side_effect=OSError('closed')
                if case=='stale':g.last_update-=2
                if case=='serial':g.state['glove_serial']='WG1_OTHER'
                if case=='active':g.state['hardware']['active']=True
                if case=='unknown':g.state['hardware']['active']=None
                if case=='preparing':g._hand_prepare=(5,'WH2_TEST','hand2_right')
                if case=='unpairing':g._unpair_pending=True
                if case=='route':g._continuation=None
                if case=='link':sock.getpeername.return_value=('192.168.2.102',50001)
                if case=='pending':g.stopping=True
                if case=='other_user':g.state['user']['user_id']='other'
                result=g.viewer_endpoint(source)
                if case=='ok':self.assertEqual(result,(addr,LOCAL))
                else:self.assertIsNone(result)

    def test_aged_directory_needs_same_live_route_and_confirmed_release(self):
        source=dict(mode='teleoperation',kind='glove',serial=SN,profile='hand2_right',session=5,user_id='one')
        for case in ('ok','dock','old','changed','address','user','active','network','absent'):
            with self.subTest(case=case),entry.PreviewEntryTests().discovered([ROW]) as (v,read), \
                    patch('native_cli.current_info',return_value=dict(version='2026.12.21')), \
                    patch('glove_windows_link._sources',return_value={LOCAL}) as sources:
                stamp=v.state['scanned_at']-75
                v.state['scanned_at']=stamp
                v._viewer_observation=(stamp,time.monotonic()-75)
                values=[ROW['address'].split('//')[1],LOCAL]
                if case=='address':values[0]='192.168.2.99:50001'
                if case=='absent':v.state['devices']=[]
                bridge=NS(viewer_endpoint=Mock(return_value=tuple(values)))
                proof=v.capture_sdk_return(source,bridge)
                if case=='dock':sources.return_value=set()
                if case=='changed':v.state['devices'][0]['handedness']='left'
                if case=='user':source2={**source,'user_id':'two'}
                if case=='active':v.state['busy']=True
                if case=='network':v.observation_network=123
                if case=='old' and proof:proof['route']['tick']-=10
                with v.sdk_return(proof,source2 if case=='user' else source) as valid:
                    self.assertEqual(valid,case=='ok')
                self.assertEqual(v.state['scanned_at'],stamp)
                self.assertIsNone(getattr(v._return_scope,'route',None))
                read.assert_called_once()


class FreshCalibrationTests(unittest.TestCase):
    def test_windows_sdk_uses_bare_host_port_for_the_same_cli_udp_endpoint(self):
        for address,valid in [('192.168.2.101:50001',True),('udp/192.168.2.101:50001',True),
                              ('192.168.2.101:7447',False),('192.168.2.102:50001',False)]:
            with self.subTest(address=address),entry.PreviewEntryTests().discovered([ROW]) as (v,_), \
                    patch('glove_windows_link._sources',return_value={LOCAL}):
                v.state['sdk_devices']=[dict(serial=SN,address=address,device_type='wuji_glove',source='sdk_scan')]
                self.assertEqual(bool(v.take_calibration_device(SN,'right')),valid)

    def test_explicit_target_consumes_unique_discovery_once_without_rescan(self):
        for phase in (None,'click'):
            with entry.PreviewEntryTests().discovered([ROW],interruption=phase) as (v,read), \
                    patch('glove_windows_link._sources',return_value={LOCAL}):
                stamp=v.state['scanned_at']
                answer=v.take_calibration_device(SN,'right')
                self.assertEqual(answer['sn'],SN)
                self.assertEqual(answer['calibration_route']['address'],ROW['address'])
                self.assertEqual(answer['calibration_route']['seen'],stamp)
                self.assertIsNone(v.take_calibration_device(SN,'right'))
                self.assertIsNone(v.take_entry_device(SN))
                read.assert_called_once()

    def test_missing_stale_conflicting_or_changing_evidence_requires_new_discovery(self):
        for case in ('side','serial','ambiguous','foreign','time','tick','link','conflict','inline','busy','offline','owner','error'):
            with self.subTest(case=case),entry.PreviewEntryTests().discovered([ROW],supplement=case!='inline') as (v,read), \
                    patch('glove_windows_link._sources',return_value={LOCAL}) as sources:
                if case=='link':v.observation_network=12
                if case=='time':v.state['scanned_at']-=9
                if case=='tick':v._entry_observation=(v.state['scanned_at'],time.monotonic()-10)
                if case=='ambiguous':sources.return_value.add('192.168.2.45')
                if case=='foreign':sources.return_value=set()
                if case=='busy':v.state['scanning']=True
                if case=='owner':v.token='c'*32
                if case=='offline':v.state['devices'][0]['status']='offline'
                if case=='error':v.state['sdk_error']='unconfirmed'
                if case=='conflict':v.state['sdk_devices']=[dict(ROW,sn='WG1_OTHER')]
                self.assertIsNone(v.take_calibration_device('WG1_OTHER' if case=='serial' else SN,
                                                          'left' if case=='side' else 'right'))
                read.assert_called_once()

    def test_only_exact_confirmed_viewer_can_transfer_into_calibration(self):
        for case in ('direct','serial','side','owner','stale','dock','wrong_purpose','missing','error'):
            with self.subTest(case=case),live.DirectHandoffTests().released(
                    direct=case!='missing',calibration=case!='wrong_purpose') as (v,source,cfg,sources), \
                    patch('bridge_config.load_config',return_value=cfg):
                token=source['session']
                if case=='dock':v._network_revision.return_value=16
                if case=='error':v.state['error']='bad'
                if case=='stale':v._released_glove=(*v._released_glove[:3],time.monotonic()-5)
                answer=v.take_calibration_release('WG1_OTHER' if case=='serial' else SN,
                    'left' if case=='side' else 'right','f'*32 if case=='owner' else token)
                if case=='direct':
                    self.assertEqual(answer['serial'],SN)
                    self.assertEqual(answer['address'],ROW['address'])
                else:self.assertIsNone(answer)
                self.assertIsNone(v.take_calibration_release(SN,'right',token))
