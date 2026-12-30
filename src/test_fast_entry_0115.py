"""Only synthetic discovery and switch fixtures; no ports, hardware or Viewer process."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import official_visualization as viz
from calibration_transport import route_from_discovery
import test_connection_switch as switches

SN='WG_TEST_PREVIEW'
ROW=dict(sn=SN,device_type='wuji_glove',handedness='right',address='udp://192.168.2.101:50001')


class PreviewEntryTests(unittest.TestCase):
    @contextmanager
    def discovered(self,rows=None,*,supplement=True,interruption=None):
        with tempfile.TemporaryDirectory() as tmp, \
                patch('bridge_config.load_config',return_value=dict(mode='wsl')), \
                patch.object(viz,'native_network',return_value=True), \
                patch.object(viz,'use_mac_native',return_value=False), \
                patch('windows_ethernet.TOPOLOGY.read',return_value=11), \
                patch('windows_ethernet.TOPOLOGY.links',return_value=((1,'wired',1),)), \
                patch('calibration_cli.cli_json',return_value={'devices':[ROW] if rows is None else rows}) as read:
            v=viz.OfficialVisualization(folder=Path(tmp))
            if interruption:
                from official_device_discovery import DiscoveryDeferred,DiscoveryCleanupUnconfirmed
                def ongoing(config,cancelled,token):
                    from windows_ethernet import TOPOLOGY
                    v.scan_pauses=1
                    v.scan_cancel.set()
                    if interruption!='owner':self.assertTrue(cancelled())
                    if interruption=='network':TOPOLOGY.read.return_value=12
                    if interruption=='error':v.state['sdk_error']='previous failure'
                    if interruption=='conflict':v.state['sdk_devices']=[dict(ROW,sn='WG_OTHER')]
                    if interruption=='second_address':
                        v.state['host_devices']=[dict(ROW,address='udp://192.168.2.111:50001')]
                    if interruption=='returned':return dict(devices=[],observed_at=viz.time.time())
                    if interruption=='cleanup':raise DiscoveryCleanupUnconfirmed('unconfirmed')
                    raise DiscoveryDeferred('supplement yielded')
                v.supplement_scan=ongoing
                v.host_supplement_scan=Mock(side_effect=ongoing)
            token=v._begin_scan()
            if interruption=='deep':v._controller_due=0
            v._collect_scan(token,supplement=supplement)
            if interruption:v.scan_pauses=0
            if interruption!='cleanup':self.assertIsNone(v.snapshot().get('error'))
            yield v,read

    def test_completed_native_read_survives_only_clean_supplement_yield(self):
        with self.discovered(interruption='click') as (v,read):
            stamp=v.state['scanned_at']
            self.assertEqual(v.take_entry_device(SN,glove_side='right')['sn'],SN)
            self.assertIsNone(v.take_entry_device(SN))
            self.assertEqual(v.state['scanned_at'],stamp)
            self.assertIsNone(v.state['sdk_scanned_at'])
            read.assert_called_once()
        for case in ('owner','network','error','conflict','second_address','deep','returned','cleanup'):
            with self.subTest(case=case),self.discovered(interruption=case) as (v,_):
                self.assertIsNone(v.take_entry_device(SN))
                self.assertIsNone(v._viewer_observation)

    def test_yielded_read_keeps_both_original_expiration_clocks(self):
        for clock in ('wall','tick'):
            with self.subTest(clock=clock),self.discovered(interruption='click') as (v,_):
                wall,tick=v._entry_observation
                with patch('official_visualization.monotonic',return_value=tick+(8 if clock=='tick' else 0)), \
                        patch('official_visualization.time.time',return_value=wall+(8 if clock=='wall' else 0)):
                    self.assertIsNone(v.take_entry_device(SN))

    def test_single_use_same_target_without_renewing_directory(self):
        with self.discovered() as (v,read):
            stamp=v.snapshot()['scanned_at']
            row=v.take_entry_device(SN,glove_side='right')
            self.assertEqual(route_from_discovery([row],SN)['address'],'192.168.2.101:50001')
            self.assertIsNone(v.take_entry_device(SN))
            self.assertEqual(stamp,v.snapshot()['scanned_at'])
            read.assert_called_once()

    def test_change_of_network_age_or_identity_requires_a_new_scan(self):
        for case in ('time','clock','docked','no_links','config','paused','failure','other','side','started','inline'):
            with self.subTest(case=case),self.discovered(supplement=case!='inline') as (v,read):
                if case=='time':v._entry_observation=(v.state['scanned_at'],viz.monotonic()-10)
                if case=='clock':v.state['scanned_at']+=10
                if case=='docked':v.observation_network=10
                if case=='no_links':
                    from windows_ethernet import TOPOLOGY
                    TOPOLOGY.links.return_value=None
                if case=='config':v.observation_config={'mode':'local'}
                if case=='paused':v.state['busy']=True
                if case=='failure':v.state['error']='stale'
                if case=='started':v.token='a'*32
                self.assertIsNone(v.take_entry_device('WG_OTHER' if case=='other' else SN,
                    glove_side='left' if case=='side' else 'right'))

    def test_conflicting_or_ambiguous_directory_falls_back(self):
        for rows in ([ROW,ROW],[ROW,dict(ROW,sn='WG_OTHER')],[dict(ROW,status='conflict')],
                     [dict(ROW,address=None)],[dict(ROW,handedness=None)],[dict(ROW,device_type=None)]):
            with self.subTest(rows=rows),self.discovered(rows) as (v,read):
                self.assertIsNone(v.take_entry_device(SN))

    def test_only_a_new_viewer_can_skip_the_extra_broadcast(self):
        case=switches.SwitchTests()
        for source,observed,expected in ((None,dict(ROW),0),(None,None,1),('teleoperation',dict(ROW),1)):
            with self.subTest(source=source,expected=expected),case.environment(mode=source) as e:
                recent=e.c.official_viz.take_entry_device=Mock(return_value=observed)
                e.service.start(case.command(e))
                self.assertEqual(e.c.official_viz.discover_inline.call_count,expected)
                if source is not None:recent.assert_not_called()

    def test_saved_preview_uses_verified_row_once_but_takeover_always_scans(self):
        import test_saved_profile_controller_0264 as saved
        case=saved.SavedControllerTests()
        for source in (None,dict(mode='official')):
            with self.subTest(source=source),case.environment() as e, \
                    patch('official_device_discovery.use_native',return_value=True), \
                    patch('bridge_config.load_config',return_value=dict(mode='wsl')):
                e.switch.state.update(source=source)
                row=dict(ROW,sn=e.proof['serial'])
                e.c.official_viz=Mock()
                e.c.official_viz.take_entry_device.return_value=row
                e.c.calibration_devices.return_value=[dict(row,address='udp://192.168.2.105:50001')]
                case.start(e)
                if source is None:
                    e.c.official_viz.take_entry_device.assert_called_once_with(e.proof['serial'],glove_side='right')
                    e.c.calibration_devices.assert_not_called()
                    self.assertEqual(e.bridge._continuation['glove_route']['address'],'192.168.2.101:50001')
                else:
                    e.c.official_viz.take_entry_device.assert_not_called()
                    e.c.calibration_devices.assert_called_once_with(fresh=True)
                    self.assertEqual(e.bridge._continuation['glove_route']['address'],'192.168.2.105:50001')
