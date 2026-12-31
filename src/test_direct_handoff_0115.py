"""Glove viewer to SDK preview only. No physical devices or network reads."""
from contextlib import contextmanager
import json
from threading import Event,Thread
import time
import unittest
from unittest.mock import Mock,patch

import official_visualization as viz
import test_saved_profile_controller_0264 as saved
import test_viewer_timeout_0115 as events
from test_viewer_entry_latency_0115 import SN,ROW,LOCAL,VERSION


class DirectHandoffTests(unittest.TestCase):
    @contextmanager
    def released(self,*,direct=True,late=False,calibration=False):
        with patch.object(events,'SN',SN),patch.object(events.fixtures,'SERIAL',SN), \
                events.ViewerTimeoutTests().session() as (v,job), \
                patch.object(v,'_browser_url',side_effect=lambda url:url), \
                patch.object(v,'_network_revision',return_value=15), \
                patch('glove_windows_link._sources',return_value={LOCAL}) as sources:
            session=v.token
            cfg=v.observation_config=v.config
            v.observation_network=15
            v.state.update(devices=[ROW],backend='windows_native',scanned_at=time.time())
            v._viewer_observation=(v.state['scanned_at'],time.monotonic())
            self.assertTrue(v._viewer_route(SN,VERSION,cfg))
            running=Event()
            cancelled=Event()
            job.process.stdin.flush=cancelled.set
            report=json.loads(events.RUNNING['text'])
            report['device']['sn']=SN
            def stream():
                notice=dict(type='direct',address=ROW['address'].removeprefix('udp://'))
                if direct and not late:yield from events.lines(notice)
                yield from events.lines(dict(type='output',text=json.dumps(report)+'\n'))
                if late:yield from events.lines(notice)
                running.set()
                if cancelled.wait(4):
                    yield from events.lines(events.INTERRUPT,events.CTRL_C)
            job.process.stdout=stream()
            v.thread=Thread(target=v._run_native,args=(SN,'light'),daemon=True)
            v.thread.start()
            try:
                self.assertTrue(running.wait(4))
                v.stop_owned(SN,session,require_glove=calibration)
                self.assertEqual('graceful',v.state['native_release'])
                yield v,dict(kind='glove',mode='official',serial=SN,session=session),cfg,sources
            finally:
                cancelled.set()
                v.thread.join(5)

    def test_exact_direct_receipt_is_single_use(self):
        with self.released() as (v,source,cfg,sources):
            route,guard=v.take_released_glove(source,SN,'right',cfg)
            self.assertEqual(route,dict(source='official_discovery',serial=SN,address='192.168.2.101:50001'))
            self.assertIsNone(v.take_released_glove(source,SN,'right',cfg))
            guard()
            sources.return_value=set()
            with self.assertRaisesRegex(ValueError,'Glove link changed'):guard()
            sources.return_value={LOCAL}
            v._network_revision.return_value=16
            with self.assertRaisesRegex(ValueError,'Glove link changed'):guard()

    def test_all_other_cases_require_fresh_broadcast(self):
        for case in ('serial','side','session','sn_fallback','mode','dock','network','changed_cfg','expired',
                     'old_observation','unknown_exit','busy','unconfirmed_identity','replaced','scan','different_address','sdk_error'):
            with self.subTest(case=case),self.released(direct=case!='sn_fallback') as (v,source,cfg,sources):
                if case=='serial':source['serial']='WG_OTHER'
                if case=='session':source['session']='b'*32
                if case=='mode':source['mode']='teleoperation'
                if case=='network':v._network_revision.return_value=16
                if case=='dock':sources.return_value={LOCAL,'192.168.2.50'}
                if case=='changed_cfg':cfg={'mode':'local'}
                if case=='expired':v._released_glove=(*v._released_glove[:3],time.monotonic()-4.5)
                if case=='old_observation':v._released_glove[1]['tick']-=40
                if case=='unknown_exit':v.state['native_release']='unconfirmed'
                if case=='busy':v.state['busy']=True
                if case=='unconfirmed_identity':v.state['reported_device']={}
                if case=='different_address':v.state['reported_device']['address']='udp://192.168.2.105:50001'
                if case=='sdk_error':v.state['sdk_error']='discovery incomplete'
                if case=='replaced':v.token='c'*32
                if case=='scan':v.scan_token='a'*32
                self.assertIsNone(v.take_released_glove(source,SN,'left' if case=='side' else 'right',cfg))
                self.assertIsNone(v.take_released_glove(source,SN,'right',cfg))

    def test_long_viewer_revalidates_endpoint_without_renewing_scan_or_reusing_receipt(self):
        for case in ('ok','wrong','unreachable','new_owner','dock','clock','late','new_report'):
            with self.subTest(case=case),self.released() as (v,source,cfg,sources):
                route=v._released_glove[1]
                route['seen']-=90;route['tick']-=90
                stamp=v.state['scanned_at']=route['seen']
                if case=='clock':route['tick']-=30
                def reply(*args):
                    if case=='unreachable':raise ValueError('cannot reach device')
                    if case=='new_owner':v.token='c'*32
                    if case=='new_report':v.state['reported_device']['sn']='WG1_OTHER'
                    if case=='dock':sources.return_value=set()
                    return dict(path='serial_number',value='WG1_OTHER' if case=='wrong' else SN)
                clock=time.monotonic()
                with patch('native_cli.json_command',side_effect=reply,create=True) as read, \
                        patch('official_visualization.monotonic',side_effect=[clock,clock,clock+(6 if case=='late' else 0)]):
                    result=v.take_released_glove(source,SN,'right',cfg)
                if case=='clock':read.assert_not_called()
                else:read.assert_called_once_with('get','serial_number','--address','192.168.2.101:50001')
                if case=='ok':
                    self.assertEqual(result[0]['address'],'192.168.2.101:50001')
                    result[1]()
                else:self.assertIsNone(result)
                self.assertIsNone(v.take_released_glove(source,SN,'right',cfg))
                self.assertEqual(v.state['scanned_at'],stamp)

    def test_only_same_glove_authorized_switch_can_consume(self):
        case=saved.SavedControllerTests()
        for allowed in (True,False):
            with case.environment() as e,patch('official_device_discovery.use_native',return_value=True), \
                    patch('bridge_config.load_config',return_value={'mode':'wsl'}):
                sn=e.proof['serial']
                source=dict(kind='glove',mode='official',serial=sn,session='b'*32)
                e.switch.state.update(source=source,source_released=allowed)
                e.c.official_viz=Mock()
                guard=Mock(side_effect=ValueError('dock changed'))
                e.c.official_viz.take_released_glove.return_value=(dict(source='official_discovery',serial=sn,address='192.168.2.101:50001'),guard)
                e.c.calibration_devices.return_value=[dict(ROW,sn=sn,address='udp://192.168.2.105:50001')]
                with patch('saved_calibration.verify_saved_snapshot',return_value=True):
                    case.start(e)
                self.assertEqual(e.c.calibration_devices.call_count,int(not allowed))
                self.assertEqual(e.c.official_viz.take_released_glove.call_count,int(allowed))
                self.assertEqual(e.bridge._continuation['glove_route']['address'],
                    '192.168.2.101:50001' if allowed else '192.168.2.105:50001')
                if allowed:
                    with self.assertRaisesRegex(ValueError,'dock changed'):
                        e.callbacks[0](case.receipt(e))
                    self.assertEqual(e.c.state['view_source'],'feedback')
                    guard.assert_called_once_with()
