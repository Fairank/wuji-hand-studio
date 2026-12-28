"""Local packaging tests. No network, macOS tools, VM or physical device required."""
import ast
from datetime import date
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('mac_payload_builder', ROOT / 'scripts/prepare_macos_payload.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class MacPackagingTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)

    def test_cli_archive_requires_single_ordinary_arm64_binary(self):
        archive = self.root / 'example.tgz'
        for name, kind in [('wuji', tarfile.SYMTYPE), ('../wuji', tarfile.REGTYPE), ('wuji', tarfile.REGTYPE)]:
            with tarfile.open(archive, 'w:gz') as output:
                row = tarfile.TarInfo(name)
                row.type = kind
                row.size = 0 if kind == tarfile.SYMTYPE else 3
                output.addfile(row, io.BytesIO(b'bad'))
            with self.assertRaises(ValueError):
                builder.cli_binary(archive, mac=True)

    def test_bad_download_does_not_replace_cache(self):
        cache = self.root / 'archive'
        cache.write_bytes(b'previous')
        with patch.object(builder.urllib.request, 'urlopen', return_value=io.BytesIO(b'bad')):
            with self.assertRaises(ValueError):
                builder.download('https://example.invalid/archive', cache, '0' * 64)
        self.assertEqual(cache.read_bytes(), b'previous')

    def test_inventory_detects_missing_native_changed_sdk_and_stale_guest(self):
        for name in ('native/wuji', 'native/' + builder.VIEWER, 'wuji-cli.tar.gz', builder.WHEEL,
                     'ubuntu.raw', 'lima/bin/limactl', 'lima/share/lima/lima-guestagent.Linux-aarch64.gz',
                     'lima/share/lima/templates/default.yaml', 'lima/LICENSE', 'lima/NOTICE'):
            dest = self.root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b'fixture')
        data = dict(payload_id=builder.PAYLOAD_ID, arch='aarch64', image='ubuntu.raw', sdk_wheel=builder.WHEEL,
                    lima_min_macos='14.0', lima_version='2.2.0',
                    sdk_version=builder.VERSION, cli_version=builder.VERSION, native_cli_version=builder.VERSION,
                    files=builder.inventory(self.root))
        file = self.root / 'manifest.json'
        file.write_text(json.dumps(data))
        sources = {Path(name).name: ('', sha) for name, sha in data['files'].items()}
        with patch.dict(builder.SOURCES, sources):
            self.assertEqual(builder.validate_payload(self.root), data)
            file.write_text(json.dumps(dict(data, lima_min_macos='26.0')))
            with self.assertRaises(ValueError):
                builder.validate_payload(self.root)
            file.write_text(json.dumps(dict(data, sdk_version='2026.10.12')))
            with self.assertRaises(ValueError):
                builder.validate_payload(self.root)
            file.write_text(json.dumps(data))
            (self.root / 'native/wuji').unlink()
            with self.assertRaises(ValueError):
                builder.validate_payload(self.root)
            (self.root / 'native/wuji').write_bytes(b'fixture')
            (self.root / builder.WHEEL).write_bytes(b'changed')
            file.write_text(json.dumps(dict(data, files=builder.inventory(self.root))))
            with self.assertRaises(ValueError):
                builder.validate_payload(self.root)

    def guest_helpers(self):
        # Parse the real provisioner. Run only self-contained selection/rename helpers.
        script = (ROOT / 'src/macos_provision.sh').read_text(encoding='utf-8')
        tree = ast.parse(script.split("<<'PY'\n")[1].rsplit('\nPY', 1)[0])
        values = {node.targets[0].id: node.value.value for node in tree.body
                  if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)}
        self.assertEqual(values['version'], '2026.12.21')
        self.assertEqual(values['wheel'], builder.WHEEL)
        self.assertEqual(values['archive_hash'], builder.SOURCES['wuji-cli.tar.gz'][1])
        self.assertEqual(values['wheel_hash'], builder.SOURCES[builder.WHEEL][1])
        self.assertEqual(values['binary_hash'], builder.LINUX_CLI_SHA)
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in ('retain_sdk', 'release_date', 'activate')]
        values['date'] = date
        exec(compile(tree, '<macos_provision>', 'exec'), values)
        return values

    def test_sdk_advance_is_not_undone_by_reinstall(self):
        keep = self.guest_helpers()['retain_sdk']
        self.assertFalse(keep(None))
        self.assertFalse(keep('2026.12.7'))
        self.assertTrue(keep('2026.12.21'))
        self.assertTrue(keep('2027.1.1'))
        with self.assertRaises(ValueError):
            keep('2027.2.31')

    def test_failed_activation_restores_both_old_components(self):
        activate = self.guest_helpers()['activate']
        backup = self.root / 'backup'
        backup.mkdir()
        old, new = self.root / 'wuji', self.root / 'staged'
        dirs = [self.root / 'venv', self.root / 'pending']
        old.write_bytes(b'old')
        new.write_bytes(b'new')
        for index, path in enumerate(dirs):
            path.mkdir()
            (path / 'version').write_text(str(index))

        def failure():
            self.assertEqual(old.read_bytes(), b'new')
            self.assertEqual((dirs[0] / 'version').read_text(), '1')
            raise RuntimeError('simulated import failure')

        changes = [(new, old), (dirs[1], dirs[0])]
        with self.assertRaisesRegex(RuntimeError, 'simulated'):
            activate(changes, backup, failure)
        self.assertEqual(old.read_bytes(), b'old')
        self.assertEqual((dirs[0] / 'version').read_text(), '0')
        activate(changes, backup, lambda: None)
        self.assertEqual(old.read_bytes(), b'new')
        self.assertEqual((backup / 'wuji').read_bytes(), b'old')
        self.assertEqual((backup / 'venv/version').read_text(), '0')
