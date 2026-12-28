"""Version-specific Windows and controller probes, with no hardware or network."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from calibration_backups import supports_copy_restore
from cli_release_store import ReleaseStoreError
from native_cli_update import ManagedNativeCLIStore
from official_cli import OfficialCLI, compatible_previous
from official_device_discovery import native_devices
from test_native_cli import zip_bytes
from test_native_cli_update import metadata


VERSION = '2026.12.21'
HELP = {
    ('--version',): 'commit: 312ee835\nversion: ' + VERSION,
    ('--help',): '--jsonl',
    ('viz', '--help'): '--no-zero --no-open --sn --json',
    ('calib', 'hand-model', '--help'): '--sn --handedness --timeout-s --jsonl',
    ('firmware', 'check', '--help'): '--json --sn',
    ('firmware', 'update', '--help'): '--json --sn --yes --dry-run',
    ('device', 'list', '--help'): '--json --no-probe',
    ('device', 'check', '--help'): '--json --sn',
    ('system', 'check', '--help'): '--json',
    ('user', 'import', '--help'): '--json --as --preview',
    ('user', 'export', '--help'): '--json',
}


class CLIDecember21(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.owner = OfficialCLI(self.root)
        self.addCleanup(self.owner.cancel_and_wait)

    def test_verified_versions_and_copy_restore_only(self):
        for version in ('2026.11.23', '2026.12.7', VERSION):
            self.assertFalse(self.owner.require_workbench_for(version))
            self.assertTrue(supports_copy_restore(version))
            previous = dict(version=version)
            self.assertEqual(compatible_previous(dict(previous=previous)), previous)
        for version in ('2026.12.8', '2026.12.22'):
            self.assertTrue(self.owner.require_workbench_for(version))
            self.assertFalse(supports_copy_restore(version))
            self.assertIsNone(compatible_previous(dict(previous=dict(version=version))))

    def test_windows_rejects_missing_flags_then_prepares_without_switching(self):
        archive = self.root / 'release.zip'
        archive.write_bytes(zip_bytes())
        release = metadata(archive.read_bytes(), VERSION, 'gnullvm')
        calls = []
        def run(cmd, **options):
            arguments = tuple(cmd[1:])
            calls.append(arguments)
            text = HELP[arguments]
            if missing:
                text = text.replace(missing, missing + '-other')
            return SimpleNamespace(returncode=0, stdout=text)
        store = ManagedNativeCLIStore(self.root, runner=run)
        for missing in ('--dry-run', '--no-probe', '--preview', '--as', '--timeout-s', '--handedness'):
            with self.subTest(missing=missing):
                with self.assertRaises(ReleaseStoreError):
                    store.prepare(VERSION, release=release, archive=archive, strict=True)
                self.assertFalse((store.root / VERSION).exists())
        missing = None
        calls.clear()
        info = store.prepare(VERSION, release=release, archive=archive, strict=True)
        self.assertEqual(info['version'], VERSION)
        self.assertCountEqual(calls, HELP.keys())
        self.assertFalse((self.root / 'selection.json').exists())
        # A cache prepared before support for this CLI had fewer software checks.
        path = Path(info['directory']) / 'manifest.json'
        manifest = json.loads(path.read_bytes())
        manifest['software_checks'].pop('firmware_update')
        path.write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaises(ReleaseStoreError):
            store.prepare(VERSION, strict=True)
        self.assertTrue(path.is_file())
        self.assertFalse((self.root / 'selection.json').exists())

    def test_controller_cannot_accept_partial_help_or_mutate_selection(self):
        binary = self.root / 'wuji'
        binary.write_bytes(b'synthetic-cli')
        prepared = dict(directory=str(self.root), paths=dict(binary='wuji'), version=VERSION,
                        archive_sha256='a'*64, commit='b'*40, release_url='test')
        calls = []
        def read(cmd, **options):
            arguments = tuple(cmd[1:])
            calls.append(arguments)
            text = HELP[arguments]
            if missing:
                text = text.replace(missing, missing + '-other')
            return 0, text, ''
        with patch('doctor.local_run', side_effect=read), \
                patch('calibration_cli.controller_args', side_effect=lambda config, args: args), \
                patch('official_cli.os.chmod'):
            for missing in ('--as', '--timeout-s', '--sn', '--handedness'):
                with self.subTest(missing=missing), self.assertRaises(ValueError):
                    self.owner._deploy(prepared, dict(mode='local'))
            missing = None
            calls.clear()
            candidate = self.owner._deploy(prepared, dict(mode='local'))
        self.assertTrue(candidate['validated'])
        self.assertCountEqual(calls, HELP.keys())
        self.assertFalse((self.root / 'selection.json').exists())

    def test_native_scan_requests_no_probe_and_preserves_old_cli_alias(self):
        for version, expected in ((VERSION, ['device', 'list', '--no-probe']),
                                  ('2026.10.12', ['devices'])):
            component = dict(binary='synthetic.exe', version=version)
            result = SimpleNamespace(returncode=0, stdout='{"devices":[{"sn":"G1"}]}', stderr='')
            with patch('native_cli.prepare', return_value=component), \
                    patch('official_device_discovery._cancellable_read', return_value=result) as read:
                self.assertEqual(native_devices(cancelled=lambda: False)['devices'], [{'sn':'G1'}])
                self.assertEqual(read.call_args.args[0], ['synthetic.exe', '--json', *expected])
