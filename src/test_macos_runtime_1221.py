"""Guest lifecycle tests with a temporary mount and no VM, SDK or device access."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import macos_runtime as runtime


VERSION = '2026.12.21'
WHEEL = 'wuji_sdk-' + VERSION + '-cp312-cp312-manylinux_2_17_aarch64.manylinux2014_aarch64.whl'


def proof(version=VERSION):
    return dict(proof_version=1, version=version, executable=runtime.PYTHON,
                platform='linux', implementation='cpython', machine='aarch64', python_tag='cp312', libc=['glibc', '2.39'],
                available=True, api_compatible=True, import_path='/opt/hand-workbench-venv/lib/wuji_sdk/__init__.py',
                module_sha256='0' * 64, native_sha256={'wuji_sdk/native.so':'a' * 64})


class MacRuntimeLifecycle(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = folder / 'private'
        self.resources = folder / 'resources'
        self.payload = self.resources / 'mac-runtime'
        self.source = self.resources / 'controller-source'
        for target in (self.root / 'controller', self.payload / 'lima/bin', self.source,
                       self.resources / 'assets', self.resources / 'official_data'):
            target.mkdir(parents=True)
        self.files = ('ubuntu.raw', 'wuji-cli.tar.gz', WHEEL, 'lima/bin/limactl')
        for name in self.files:
            (self.payload / name).write_bytes(name.encode())
        self.manifest = dict(payload_id='mac-linux-' + VERSION, sdk_version=VERSION, sdk_wheel=WHEEL,
                             cli_version=VERSION, image='ubuntu.raw', arch='aarch64',
                             files={name:hashlib.sha256(name.encode()).hexdigest() for name in self.files})
        (self.payload / 'manifest.json').write_text(json.dumps(self.manifest))
        (self.source / 'agent_bootstrap.py').write_text('first')
        (self.source / 'console_agent.py').write_text('first')
        (self.source / 'sdk_runtime.py').write_text('first')
        (self.resources / 'assets/test.xml').write_text('model')
        (self.resources / 'official_data/test.json').write_text('{}')
        (self.resources / 'macos_provision.sh').write_text('#!/bin/sh\nexit 0\n')
        self.marker = self.root / 'runtime-info.json'
        self.yaml = self.root / 'lima' / runtime.NAME / 'lima.yaml'
        self.yaml.parent.mkdir(parents=True)
        self.yaml.touch()
        (self.root / 'owner.json').write_text(json.dumps(dict(product='hand-workbench')))
        self.marker.write_text(json.dumps(dict(payload_id='mac-linux-1.1.0',sdk_version='2026.10.12')))
        self.status = dict(busy=False, stage='idle', error=None)
        for name, value in [('ROOT', self.root), ('RESOURCE', self.resources), ('DATA', folder / 'data'),
                            ('_state', self.status)]:
            stack.enter_context(patch.object(runtime, name, value))
        stack.enter_context(patch.object(runtime, 'supported', return_value=True))
        stack.enter_context(patch('controller_launch.parameter_environment', return_value='WUJI_PARAMETERS_JSON={}'))
        self.save = stack.enter_context(patch('bridge_config.save_config'))
        self.calls = []
        self.guest = proof()
        self.cli = VERSION
        self.running = True
        stack.enter_context(patch.object(runtime.subprocess, 'run', side_effect=self._run))
        def synchronous(**kwargs):
            return SimpleNamespace(start=kwargs['target'])
        stack.enter_context(patch.object(runtime.threading, 'Thread', side_effect=synchronous))

    def _run(self, argv, **kwargs):
        self.calls.append(argv)
        self.assertEqual(kwargs['env']['LIMA_HOME'], str(self.root / 'lima'))
        out = ''
        if 'list' in argv:
            out = json.dumps(dict(name=runtime.NAME, status='Running' if self.running else 'Stopped'))
        if 'start' in argv:
            self.yaml.touch()
            self.running = True
        if runtime.PYTHON in argv:
            out = json.dumps(self.guest)
        if runtime.CLI in argv:
            out = 'wuji ' + self.cli
        return SimpleNamespace(returncode=0, stdout=out, stderr='')

    def test_status_does_not_claim_a_new_sdk_from_the_payload(self):
        status = runtime.status()
        self.assertFalse(status['ready'])
        self.assertEqual(status['sdk_version'], '2026.10.12')
        self.assertFalse(self.calls)

    def test_existing_guest_reprovisioned_after_start_and_verified(self):
        old = self.root / 'controller/motion_parameters.py'
        old.write_text('preserved')
        result = runtime.start_install()
        self.assertTrue(result['ready'], result)
        self.assertEqual(result['sdk_version'], VERSION)
        self.assertEqual(old.read_text(), 'preserved')
        self.assertEqual((self.root / 'controller' / WHEEL).read_bytes(), WHEEL.encode())
        self.assertTrue(any('sudo' in command and runtime.AGENT+'/macos_provision.sh' in command for command in self.calls))
        self.assertTrue(any(runtime.PYTHON in command and 'probe_runtime' in command[-1] for command in self.calls))
        self.assertTrue(any(command[-2:] == [runtime.CLI, '--version'] for command in self.calls))
        self.save.assert_called_once()

    def test_newer_guest_keeps_the_observed_sdk(self):
        self.guest = proof('2026.12.22')
        self.assertEqual(runtime.start_install()['sdk_version'], '2026.12.22')

    def test_first_install_then_reboot_never_replays_the_installer(self):
        self.yaml.unlink()
        self.assertTrue(runtime.start_install()['ready'])
        config = json.loads((self.root / 'controller.yaml').read_text())
        self.assertFalse(config.get('provision'))
        self.assertEqual(sum('sudo' in args for args in self.calls), 1)
        self.calls.clear()
        self.running = False
        self.assertTrue(runtime.status()['ready'])
        self.assertFalse(self.calls)
        runtime.MacController({}, 'hand2_left')
        self.assertEqual([argv[1] for argv in self.calls], ['list', 'start'])

    def test_unowned_controller_refused_before_any_launch(self):
        (self.root / 'owner.json').unlink()
        self.assertFalse(runtime.start_install()['ready'])
        self.assertFalse(self.calls)
        self.save.assert_not_called()

    def test_changed_lima_is_rejected_before_boot_even_with_a_ready_marker(self):
        self.assertTrue(runtime.start_install()['ready'])
        self.calls.clear()
        (self.payload / 'lima/bin/limactl').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'limactl'):
            runtime.ensure_running()
        self.assertFalse(self.calls)

    def test_failed_repair_retires_an_earlier_ready_marker(self):
        self.assertTrue(runtime.start_install()['ready'])
        self.guest = proof('2026.10.12')
        self.assertFalse(runtime.start_install()['ready'])
        with self.assertRaises(ValueError):
            runtime.MacController({}, 'hand2_left')

    def test_apple_silicon_defaults_preserve_legacy_ssh_files(self):
        import bridge_config
        with patch.object(bridge_config.sys, 'platform', 'darwin'), patch.object(bridge_config, 'DATA', self.root):
            with patch.object(bridge_config.platform, 'machine', return_value='arm64'):
                self.assertEqual(bridge_config._default_mode(), 'macvm')
                (self.root / 'connection.json').write_text(json.dumps(dict(host='controller.local')))
                self.assertEqual(bridge_config.load_config()['mode'], 'ssh')
            with patch.object(bridge_config.platform, 'machine', return_value='x86_64'):
                self.assertEqual(bridge_config._default_mode(), 'ssh')

    def test_stale_sdk_or_wrong_cli_cannot_be_certified(self):
        for guest, cli in [(proof('2026.10.12'), VERSION), (dict(proof(), api_compatible=False), VERSION),
                           (dict(proof(), machine='x86_64'), VERSION), (proof(), VERSION + '0')]:
            with self.subTest(guest=guest, cli=cli):
                self.guest, self.cli = guest, cli
                self.assertFalse(runtime.start_install()['ready'])
                self.save.assert_not_called()

    def test_source_changes_are_deployed_without_overwriting_running_code(self):
        runtime.start_install()
        first = runtime.MacController({}, 'hand2_left')
        (self.source / 'agent_bootstrap.py').write_text('second')
        second = runtime.MacController({}, 'hand2_left')
        self.assertNotEqual(first.agent_directory, second.agent_directory)
        for client, expected in [(first, 'first'), (second, 'second')]:
            directory = runtime.Files().path(client.agent_directory)
            self.assertEqual((directory / 'agent_bootstrap.py').read_text(), expected)
            self.assertEqual((directory / 'assets/test.xml').read_text(), 'model')
            self.assertEqual((directory / 'official_data/test.json').read_text(), '{}')
            self.assertEqual(client.agent_command[-1], client.agent_directory + '/agent_bootstrap.py')
            self.assertIn('WUJI_MANAGED_RUNTIME=macvm', client.agent_command)
        (directory / 'agent_bootstrap.py').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'bundle'):
            runtime.MacController({}, 'hand2_left')

    def test_unhashed_sdk_never_reaches_guest(self):
        del self.manifest['files'][WHEEL]
        (self.payload / 'manifest.json').write_text(json.dumps(self.manifest))
        self.assertFalse(runtime.start_install()['ready'])
        self.assertFalse(self.calls)

    def test_managed_route_uses_explicit_hand_and_glove_addresses(self):
        from zenoh_route import managed_wsl, configuration
        from glove_discovery import connect_glove
        from calibration_transport import route_from_discovery
        from unittest.mock import Mock
        runtime.start_install()
        worker = runtime.MacController({}, 'hand2_left')
        env = dict(arg.split('=', 1) for arg in worker.agent_command if arg.startswith('WUJI_'))
        with patch.dict(os.environ, env, clear=True):
            self.assertTrue(managed_wsl())
            self.assertEqual(configuration('192.168.1.110:7447')['connect']['endpoints'], ['udp/192.168.1.110:7447'])
            route = route_from_discovery([dict(sn='WG-DEMO',model='Glove',address='udp://192.168.1.100:50001')], 'WG-DEMO')
            manager = Mock()
            manager.connect.return_value.serial_number = 'WG-DEMO'
            connect_glove(manager, dict(route, source='official_address'))
            manager.connect.assert_called_once_with(address='192.168.1.100:50001',device_name='studio_glove')
            manager.scan.assert_not_called()

    def test_sdk_update_and_recovery_share_the_mac_guest_and_verified_version(self):
        from sdk_release import INDEX
        import sdk_environment_update as updates
        self.assertTrue(runtime.start_install()['ready'])
        config = self.save.call_args.args[0]
        newer = '2026.12.22'
        token = 'a' * 32
        name = WHEEL.replace(VERSION, newer)
        wheel = self.root / name
        wheel.write_bytes(b'synthetic')
        release = dict(source=INDEX,version=newer,checked_at=time.time(),catalog_sha256='f'*64,
                       files=[dict(filename=name,url='https://files.pythonhosted.org/package/'+name,
                                   size=9,sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),yanked=False)])
        steps = []
        def run(argv, **kwargs):
            self.assertEqual(kwargs['env']['LIMA_HOME'], str(self.root / 'lima'))
            if 'sudo' not in argv:
                self.assertIn(runtime.PYTHON, argv)
                return SimpleNamespace(stdout=json.dumps(proof()))
            self.assertIn('WUJI_MANAGED_RUNTIME=macvm', argv)
            self.assertEqual(argv[-2:], ['macvm', token])
            recovery = '--recover' in argv
            if not recovery:
                self.assertTrue(argv[-4].endswith('/'+name))
                self.assertEqual(runtime.Files().path(argv[-4]).read_bytes(), b'synthetic')
            steps.append('recover' if recovery else 'apply')
            result = dict(ok=True,operation_token=token,rollback_confirmed=True,
                          sdk_proof=proof(VERSION if recovery else newer))
            return SimpleNamespace(stdout=json.dumps(result))
        with patch.object(runtime.sys, 'platform', 'darwin'):
            updates.update_owned(config, release, idle=lambda:steps.append('idle'),
                                 run=run, folder=self.root, operation_token=token)
            self.assertEqual(runtime.status()['sdk_version'], newer)
            updates.recover_owned(config, release, operation_token=token, run=run)
            self.assertEqual(runtime.status()['sdk_version'], VERSION)
        self.assertEqual(steps, ['idle', 'idle', 'apply', 'recover'])


if __name__ == '__main__':
    unittest.main()
