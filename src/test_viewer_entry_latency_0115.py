"""Synthetic Windows CLI Viewer address selection. No sockets or real devices."""
from contextlib import nullcontext
import json
import os
import time
import unittest
from unittest.mock import patch

import official_visualization as viz
import test_fast_entry_0115 as entry
import test_official_native_viz as fixtures
import test_viewer_timeout_0115 as timeout


SN='WG1_SYNTHETIC'
ROW=dict(entry.ROW,sn=SN,transport='udp')
VERSION='2026.12.21'
LOCAL='192.168.2.42'


class DirectViewerTests(unittest.TestCase):
    def test_discovery_can_be_consumed_before_launch(self):
        for supplemental in (True,False):
            with entry.PreviewEntryTests().discovered([ROW],supplement=supplemental) as (value,read), \
                    patch('glove_windows_link._sources',return_value={LOCAL}):
                if supplemental:self.assertTrue(value.take_entry_device(SN))
                route=value._viewer_route(SN,VERSION,dict(mode='wsl'))
                self.assertEqual(route['side'],'right')
                self.assertEqual(viz._viewer_selector(SN,VERSION,route),['--address','192.168.2.101:50001'])
                read.assert_called_once()

    def test_never_guess_or_reuse_an_old_address(self):
        for rows in ([ROW,ROW],[ROW,dict(ROW,sn='WG1_OTHER')],[dict(ROW,status='offline')],
                     [dict(ROW,handedness=None)],[dict(ROW,address='udp://192.168.2.101:50000')],
                     [dict(ROW,device_type='wuji_hand_2')],[dict(ROW,transport='usb')]):
            with self.subTest(rows=rows),entry.PreviewEntryTests().discovered(rows) as (value,_), \
                    patch('glove_windows_link._sources',return_value={LOCAL}):
                self.assertIsNone(value._viewer_route(SN,VERSION,dict(mode='wsl')))
        with entry.PreviewEntryTests().discovered([ROW]) as (value,_), \
                patch('glove_windows_link._sources',return_value={LOCAL}) as sources:
            config=dict(mode='wsl')
            route=value._viewer_route(SN,VERSION,config)
            self.assertIsNone(value._viewer_route(SN,VERSION,dict(mode='local')))
            self.assertIsNone(value._viewer_route(SN,'other',config))
            self.assertIsNone(value._viewer_route('WG1_OTHER',VERSION,config))
            for invalid in (dict(route,tick=time.monotonic()-9),dict(route,seen=time.time()+10),
                            dict(route,serial='WG1_OTHER'),dict(route,address='--lan')):
                self.assertEqual(viz._viewer_selector(SN,VERSION,invalid),['--sn',SN])
            for local in (set(),{LOCAL,'192.168.2.41'},{'192.168.2.41'}):
                sources.return_value=local
                self.assertEqual(viz._viewer_selector(SN,VERSION,route),['--sn',SN])
            sources.return_value={LOCAL}
            value.observation_network=20
            self.assertIsNone(value._viewer_route(SN,VERSION,config))

    def test_worker_keeps_private_owner_and_no_zero(self):
        token='a'*32
        marker=dict(kind='viz',token=token,backend='windows_native',job_name='Local\\HandWorkbench-OfficialViz-'+token,
                    serial=SN,pid=os.getpid(),start='test',cli_version=VERSION)
        with entry.PreviewEntryTests().discovered([ROW]) as (value,_), \
                patch('glove_windows_link._sources',return_value={LOCAL}):
            marker['viewer_route']=value._viewer_route(SN,VERSION,dict(mode='wsl'))
            component=dict(fixtures.COMPONENT,version=VERSION)
            with (patch('native_calibration._attach_pipes'),patch('windows_process_job.current_in_named_job',return_value=True),
                  patch.object(viz,'gate',return_value=nullcontext()),patch.object(viz,'reservation',return_value=marker),
                  patch.object(viz,'identity',return_value='test'),patch('native_cli.prepare',return_value=component),
                  patch('native_jsonl_worker.run',return_value=0) as run):
                with patch('builtins.print') as signal:
                    self.assertEqual(viz.native_worker_main([token,SN]),0)
                    self.assertEqual(json.loads(signal.call_args.args[0]),dict(type='direct',address='192.168.2.101:50001'))
                run.assert_called_once_with([component['binary'],'viz','--address','192.168.2.101:50001','--no-zero','--no-open','--jsonl'])

    def test_wrong_or_missing_side_never_exposes_viewer(self):
        for side in ('left',None,'right'):
            with self.subTest(side=side),timeout.ViewerTimeoutTests().session() as (value,job), \
                    patch.object(value,'_viewer_route',return_value={'side':'right'}), \
                    patch.object(value,'_browser_url',side_effect=lambda url:url) as expose:
                row=json.loads(timeout.RUNNING['text'])
                row['device']['handedness']=side
                job.process.stdout=timeout.lines(dict(type='output',text=json.dumps(row)+'\n'),dict(type='exit',exitstatus=0))
                value._run_native(timeout.SN,'light')
                self.assertEqual(expose.call_count,int(side=='right'))
                if side!='right':
                    self.assertIsNone(value.state['viewer_url'])
                    self.assertEqual(value.state['phase'],'error')
