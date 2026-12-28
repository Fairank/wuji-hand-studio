"""Host route contracts exercised with isolated synthetic Mac resources."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import calibration_cli
import doctor
import macos_runtime
import official_device_discovery as discovery
from official_cli import OfficialCLI
from official_visualization import OfficialVisualization


class MacHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Workbench 设备.app'
        self.binary = self.root / 'native' / 'wuji'
        self.binary.parent.mkdir(parents=True)
        self.binary.write_bytes(b'official-test')
        self.binary.chmod(0o755)
        self.manifest = dict(native_cli_version='2026.12.21',
                             files={'native/wuji': hashlib.sha256(self.binary.read_bytes()).hexdigest()})
        (self.root / 'manifest.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        self.config = dict(mode='macvm', cli='wuji', python='python3')
        self.enterContext(patch('sys.platform', 'darwin'))
        self.enterContext(patch.object(macos_runtime, 'supported', return_value=True))
        self.enterContext(patch.object(macos_runtime, 'payload', return_value=self.root))
        self.enterContext(patch('native_cli_macos.process_identity',return_value='100.123456'))
        self.enterContext(patch('bridge_config.load_config', return_value=self.config))
        self.enterContext(patch('macos_runtime.ensure_running', side_effect=AssertionError('must not boot VM')))
        self.enterContext(patch('native_cli.prepare', side_effect=AssertionError('Windows CLI')))

    def test_preinstall_and_installed_host_discovery_no_session(self):
        with patch('subprocess.run',return_value=subprocess.CompletedProcess([],0,'{"devices":[{"sn":"WG1"}]}','')) as run:
            for name in ('wuji','/usr/local/bin/wuji'):
                self.config['cli']=name
                data=calibration_cli.cli_json(self.config,'devices')
                self.assertEqual(data['devices'],[{'sn':'WG1'}])
                self.assertEqual(run.call_args.args[0],[str(self.binary),'--json','device','list','--no-probe'])
                self.assertEqual(run.call_args.kwargs['env']['WUJI_NO_UPDATE_CHECK'],'1')

    def test_custom_and_remote_routes_stay_custom(self):
        for cfg in [dict(mode='ssh',cli='wuji'),dict(mode='local',cli='wuji'),dict(self.config,cli='/custom/bin/wuji')]:
            self.assertFalse(discovery.use_host_cli(cfg))
        with patch('calibration_cli.controller_args',side_effect=lambda cfg,args: args),patch('calibration_cli.local_run',return_value=(0,'{}','')) as run:
            calibration_cli.cli_json(self.config,'user','list')
            self.assertEqual(run.call_args.args[0],['wuji','--json','user','list'])

    def test_tampered_or_missing_bundle_never_falls_back(self):
        with patch('subprocess.run', side_effect=AssertionError('no process')):
            self.binary.write_bytes(b'changed')
            with self.assertRaises(ValueError):calibration_cli.cli_json(self.config,'devices')
            self.binary.unlink()
            with self.assertRaises(ValueError):calibration_cli.cli_json(self.config,'devices')

    def test_version_management_is_separate_from_linux(self):
        service=OfficialCLI(folder=self.root/'selection')
        with patch.object(service.store,'fetch_release',side_effect=AssertionError('not Linux')):
            state=service.snapshot()
            self.assertEqual(state['current']['version'],'2026.12.21')
            self.assertTrue(state['current']['validated'])
            self.assertEqual(state['update']['update_method'],'bundled_macos')
            self.assertFalse(state['update']['auto_update'])
            with self.assertRaises(ValueError):service.rollback()
            with self.assertRaises(ValueError):service.set_auto_update(True)
            with self.assertRaises(ValueError):service.start()

    def test_real_diagnostic_target_recorded_without_vm(self):
        with patch('doctor.DATA',self.root),patch('doctor.local_run',return_value=(0,'{}','')) as run:
            tool=doctor.Doctor()
            tool.work(self.config,doctor.doctor_args(self.config,'diagnose','WG1'),'diagnose')
            self.assertEqual(run.call_args.args[0],[str(self.binary),'doctor','--json','--sn','WG1'])
            self.assertEqual(tool.snapshot()['report']['controller'],'macos_native')

    def test_inline_scan_available_without_linux(self):
        with patch('subprocess.run',return_value=subprocess.CompletedProcess([],0,'{"devices":[{"sn":"WG1"}]}','')):
            viz=OfficialVisualization(folder=self.root/'lease')
            self.assertTrue(viz.snapshot()['supported'])
            self.assertEqual(viz.discover_inline(),[{'sn':'WG1'}])
            self.assertEqual(viz.snapshot()['backend'],'macos_native')

    def test_host_overview_runs_system_check_only(self):
        data = dict(item='host', checks=[dict(label='Network',status='warn')],
                    device='all', verdict='warn')
        with patch('doctor.load_config',return_value=self.config), \
             patch('doctor.local_run',return_value=(0,json.dumps(data),'')) as run:
            self.assertEqual(doctor.native_host_check(),dict(platform='macos',version='2026.12.21',verdict='warn'))
            run.assert_called_once_with([str(self.binary),'system','check','--json'],timeout=10)

    def test_software_check_uses_only_version_and_help(self):
        from test_cli_1221 import HELP
        from native_cli_macos import check_software
        def run(command, **options):
            self.assertEqual(command[0], str(self.binary))
            self.assertIn(command[-1], ('--version','--help'))
            return subprocess.CompletedProcess([],0,HELP[tuple(command[1:])],'')
        with patch('subprocess.run',side_effect=run) as probe:
            self.assertTrue(check_software()['validated'])
            self.assertEqual(probe.call_count,len(HELP))

    def test_cancelled_discovery_retains_exact_child_when_exit_is_unconfirmed(self):
        from unittest.mock import Mock
        child=Mock()
        child.process.communicate.return_value=('{"devices":[]}','')
        child.process.returncode=0
        child.close.return_value=False
        with patch('native_cli_macos.OwnedProcess',return_value=child) as launch:
            with self.assertRaises(discovery.DiscoveryCleanupUnconfirmed) as failed:
                calibration_cli.cli_json(self.config,'devices',cancelled=lambda:False)
            self.assertIs(failed.exception.owned,child)
            self.assertEqual(launch.call_args.args[0], [str(self.binary),'--json','device','list','--no-probe'])
            child.close.assert_called_once_with(timeout=2)
            launch.reset_mock()
            with self.assertRaises(discovery.DiscoveryDeferred):
                calibration_cli.cli_json(self.config,'devices',cancelled=lambda:True)
            launch.assert_not_called()

    def test_explicit_viewer_cache_is_offline_and_non_overwriting(self):
        import native_cli_macos as mac
        body=b'original Rerun ZIP'
        (self.binary.parent/mac.VIEWER).write_bytes(body)
        home=self.root/'isolated'
        home.mkdir()
        target=home/'.wuji'/'cli'/'viz'/mac.VIEWER
        with patch('native_cli_macos.Path.home',return_value=home), \
             patch.object(mac,'VIEWER_SHA',hashlib.sha256(body).hexdigest()):
            mac.prepare_viewer()
            self.assertEqual(target.read_bytes(),body)
            target.write_bytes(b'existing cache')
            with self.assertRaises(ValueError):mac.prepare_viewer()
            self.assertEqual(target.read_bytes(),b'existing cache')

    def test_native_viewer_handover_checks_live_child_and_accepts_requested_sigint(self):
        from unittest.mock import Mock
        from test_official_native_viz import FakeJob, FakeProcess, DeferredThread, SERIAL, VIEWER
        from cli_coordination import reservation
        import time
        viz=OfficialVisualization(folder=self.root/'lease')
        row=dict(sn=SERIAL,model='Wuji Glove',handedness='left')
        viz.observation_config=self.config.copy()
        viz.state.update(scanned_at=time.time(),devices=[row],backend='macos_native')
        reports=[]
        def events():
            yield json.dumps(dict(status='running',device=row,viewer=dict(url=VIEWER)))+'\n'
            reports.append(viz.connection_record(SERIAL,viz.token))
            viz.state['phase']='stopping'
            viz._cancel_native(child,viz.token)
        child=FakeProcess(events(),exit_code=130)
        child.pid=9194
        job=FakeJob(child)
        job.interrupt=Mock()
        with patch('native_cli_macos.prepare_viewer') as cache, \
             patch('native_cli_macos.OwnedProcess',return_value=job) as launch, \
             patch('official_visualization.threading.Thread',DeferredThread), \
             patch('official_visualization.socket.create_connection'), \
             patch.object(viz,'_browser_url',return_value=VIEWER):
            viz.start(SERIAL)
            viz.thread.target(*viz.thread.args)
            cache.assert_called_once()
            self.assertEqual(launch.call_args.args[0],[str(self.binary),'viz','--sn',SERIAL,'--no-zero','--no-open','--jsonl'])
            self.assertEqual(viz.snapshot()['phase'],'idle',viz.snapshot().get('error'))
            self.assertEqual(reports[0]['serial'],SERIAL)
            job.interrupt.assert_called_once()
            self.assertEqual(reservation(viz.folder),{})

    def test_unknown_owner_keeps_reservation(self):
        from cli_coordination import reserve,reservation
        folder=self.root/'lease'
        token=reserve('scan',folder)
        with patch('native_cli_macos.process_identity',return_value=None):
            self.assertEqual(reservation(folder)['token'],token)
            with self.assertRaises(ValueError):reserve('viz',folder)

    def test_explicit_mac_vm_startup_uses_remaining_switch_budget(self):
        import test_connection_switch as fixtures
        with patch.object(fixtures,'ROOT',self.root),fixtures.SwitchTests.environment(self,'official') as e, \
             patch('bridge_config.load_config',return_value=self.config), \
             patch('official_device_discovery.use_native',return_value=False):
            e.vs['backend']='macos_native'
            e.service.catalog_config=e.service._config()
            e.gs['controller_config']=e.service._config()
            now=[0.]
            e.service.clock=lambda:now[0]
            original=e.c.action.side_effect
            def action(cmd):
                original(cmd)
                if cmd['name']=='glove_scan':e.gs['connection']='connecting'
            def wait(seconds):
                now[0]+=seconds
                if now[0]>=14 and e.gs['connection']=='connecting':e.gs['connection']='ready'
            e.service.sleep=wait
            e.c.action.side_effect=action
            command=fixtures.SwitchTests.command(self,e,'teleoperation',user_id=fixtures.USER)
            self.assertEqual(e.service.start(command)['connection_switch']['phase'],'connected')
            self.assertGreaterEqual(now[0],14)
            self.assertLess(now[0],45)
