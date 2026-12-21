"""12.7 CLI compatibility with synthetic replies, no CLI, network, or devices."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from calibration_backups import supports_copy_restore
from cli_release_store import ReleaseStoreError
from device_versions import parse_official_check_json
from firmware_host import FirmwareHost
from native_cli_update import ManagedNativeCLIStore
from official_cli import OfficialCLI
from test_firmware_service import FakeHost, SN
from test_native_cli_update import Runner, metadata
from test_native_cli import zip_bytes

MODERN = '2026.12.7'
LEGACY = '2026.11.23'


def report(current='3.1.2', latest='3.2.0', status='update_available', **fields):
    row = dict(sn=SN, device_type='wuji_hand_2', current_version=current,
               latest_version=latest, status=status, error=None)
    row.update(fields)
    return dict(returncode=0, stdout=json.dumps(dict(devices=[row])), stderr='', exited=True)


class DecemberCLI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.fake = FakeHost()
        self.fake.cli.update(version=MODERN)
        self.service = self.fake.service()

    def join(self):
        self.service.thread.join(timeout=3)
        self.assertFalse(self.service.thread.is_alive())
        return self.service.snapshot()

    def check(self, response):
        self.fake.results = [response]
        self.service.start_check(SN)
        return self.join()

    def test_version_gate_and_restore_copy(self):
        cli = OfficialCLI(self.folder)
        self.addCleanup(cli.cancel_and_wait)
        self.assertFalse(cli.require_workbench_for(MODERN))
        self.assertTrue(cli.require_workbench_for('2026.12.8'))
        for version in (MODERN, LEGACY):
            self.assertTrue(supports_copy_restore(version))
        self.assertFalse(supports_copy_restore('2026.10.12'))

    def test_firmware_check_readback_and_stale_identity(self):
        state = self.check(report())
        self.assertTrue(state['can_upgrade'])
        self.fake.cli['sha256'] = 'replacement'
        with self.assertRaises(ValueError):
            self.service.start_upgrade(state['preview']['token'], confirmed=True)
        self.assertFalse(any(kw['mutating'] for _, kw in self.fake.calls))
        state = self.check(report())
        self.fake.results = [dict(returncode=0, exited=True, stdout='', stderr=''),
                             report(current='3.2.0', status='up_to_date')]
        self.service.start_upgrade(state['preview']['token'], confirmed=True)
        result = self.join()
        self.assertTrue(result['result']['version_verified'])
        self.assertEqual(result['result']['firmware_version'], '3.2.0')

    def test_catalog_status_requires_consistent_versions_and_exact_identity(self):
        for current, status in (('3.2.0','unchanged'),('3.2.1','ahead'),('3.2.0','up_to_date')):
            raw = report(current, status=status)['stdout']
            self.assertFalse(parse_official_check_json(raw, SN, 'wuji_hand_2')['update_available'])
        for response in (report(status='ahead'),report(status='up_to_date'),report(status='unchanged'),
                         report('3.2.0'),report('3.2.1'),report(sn='OTHER'),report(error='offline'),
                         report(device_type='wuji_glove'),report(status='unexpected')):
            self.assertIsNone(parse_official_check_json(response['stdout'], SN, 'wuji_hand_2'))

    def test_unsupported_hand_or_unknown_report_never_opens_a_writer(self):
        for current in ('2.5.9','2.6.0'):
            state = self.check(report(current))
            self.assertFalse(state['can_upgrade'])
            self.assertEqual(state['compatibility_issue'], 'hand2_legacy_firmware')
            self.assertEqual(state['current_version'], current)
            self.assertIn(LEGACY, state['error'])
        self.assertFalse(self.check(dict(report(),stdout='opaque'))['can_upgrade'])
        state = self.check(report('2.6.1'))
        self.assertTrue(state['can_upgrade'])
        self.assertIsNone(state['compatibility_issue'])
        self.assertEqual(len(self.fake.acquired),len(self.fake.released))
        self.fake.cli.update(version=LEGACY)
        self.assertTrue(self.check(report('2.5.9',status='update available'))['can_upgrade'])

    def test_hand1_and_failed_check_have_no_write_authority(self):
        self.fake.row.update(generation='hand1')
        with self.assertRaisesRegex(ValueError, 'Hand 1'):
            self.service.start_check(SN)
        self.assertFalse(self.fake.acquired)
        self.assertEqual(self.service.snapshot()['compatibility_issue'], 'hand1_legacy_firmware')
        self.fake.row.update(generation='hand2')
        state = self.check(dict(report('2.6.0', None, 'failed', error='unavailable'),returncode=1))
        self.assertEqual(state['compatibility_issue'], 'hand2_legacy_firmware')
        self.assertFalse(state['can_upgrade'])
        self.assertTrue(self.check(report())['can_upgrade'])

    def test_local_package_is_not_reinterpreted_as_online_update(self):
        self.fake.row.update(kind='glove',generation='glove1')
        claim = Mock()
        self.service = self.fake.service(claim_package=claim,validate_package=Mock(),file_readback=Mock())
        with self.assertRaisesRegex(ValueError, LEGACY):
            self.service.start_file_upgrade(SN, 'synthetic', confirmed=True)
        self.assertEqual(self.service.snapshot()['compatibility_issue'], 'legacy_file_required')
        claim.assert_not_called()
        self.assertFalse(self.fake.acquired)
        self.assertFalse(self.fake.calls)

    def test_native_command_is_exact_and_requires_interactive_confirmation(self):
        for v, check, writer in (
                (MODERN,['firmware','check','--sn',SN,'--json'],['firmware','update','--sn',SN]),
                (LEGACY,['upgrade','--sn',SN,'--check','--json'],['upgrade','--sn',SN])):
            with self.subTest(version=v):
                runner = Mock(return_value=SimpleNamespace(returncode=0, stdout='', stderr=''))
                host = FirmwareHost(Mock(),folder=self.folder,runner=runner)
                host._component = Mock(return_value=dict(binary='fake',version=v))
                host._interactive = Mock()
                host(['upgrade','--sn',SN,'--check','--json'])
                self.assertEqual(runner.call_args.args[0],['fake',*check])
                host(['upgrade','--sn',SN],interactive=True,mutating=True)
                self.assertEqual(host._interactive.call_args.args[0],['fake',*writer])
                for extra in ('--yes','--force','--all'):
                    with self.assertRaises(ValueError):
                        host(['upgrade','--sn',SN,extra],interactive=True,mutating=True)
                host._interactive.assert_called_once()

    def test_prepare_requires_verified_12_7_help_and_allows_retry(self):
        data = zip_bytes()
        doc = metadata(data,MODERN,'gnullvm')
        archive = self.folder / 'source.zip'
        archive.write_bytes(data)
        runner = Runner()
        runner.outputs['version'] = 'version: '+MODERN
        missing = True
        calls = []
        def run(cmd, **options):
            if cmd[1:3] in (['firmware','check'],['firmware','update']):
                self.assertEqual(cmd[-1],'--help')
                calls.append(cmd[2])
                return SimpleNamespace(returncode=0,stdout='--json' if missing else '--sn --json --yes')
            return runner(cmd, **options)
        store = ManagedNativeCLIStore(self.folder,runner=run)
        with self.assertRaises(ReleaseStoreError):
            store.prepare(MODERN,release=doc,archive=archive,strict=True)
        self.assertFalse((store.root/MODERN).exists())
        missing = False
        prepared = store.prepare(MODERN,release=doc,archive=archive,strict=True)
        self.assertEqual(prepared['version'], MODERN)
        self.assertEqual(calls[-2:],['check','update'])
        self.assertFalse((self.folder/'selection.json').exists())
