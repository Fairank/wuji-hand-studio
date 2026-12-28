"""Check the bundled native programs and shared resources without starting a guest or device."""
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import sys
import tempfile

if __package__:
    from .prepare_macos_payload import ROOT, VERSION, digest, validate_payload
else:
    from prepare_macos_payload import ROOT, VERSION, digest, validate_payload

APP = ROOT / 'dist/HandWorkbench.app'


def verify_resources(resources):
    def check(name, expected):
        path = resources / name
        if not path.resolve().is_relative_to(resources.resolve()) or digest(path) != expected:
            raise ValueError('Missing or changed resource: ' + name)

    for name in ('edition.json', 'macos_provision.sh', 'web/index.html', 'web/task_window.html',
                 'official_terminal_manifest.json', 'official_viewer_manifest.json'):
        check(name, digest(ROOT / 'src' / name))
    for name in ('agent_bootstrap.py', 'console_agent.py', 'sdk_runtime.py', 'sdk_environment_update.py',
                 'glove_agent.py', 'glove_health.py'):
        check('controller-source/' + name, digest(ROOT / 'src' / name))
    for folder in ('assets', 'official_data'):
        for source in (ROOT / 'src' / folder).rglob('*'):
            if source.is_file() and '__pycache__' not in source.parts:
                check(source.relative_to(ROOT / 'src').as_posix(), digest(source))
    for manifest, base in [('official_terminal_manifest.json', 'web/vendor/terminal/'),
                           ('official_viewer_manifest.json', 'official-viewer/')]:
        for name, record in json.loads((resources / manifest).read_text(encoding='utf-8'))['files'].items():
            check(base + name, record if isinstance(record, str) else record['sha256'])


def verify_programs(root):
    sys.path.insert(0, str(ROOT / 'src'))
    from cli_release_store import cli_software_probes, verify_cli_help
    cli = root / 'native/wuji'
    lima = root / 'lima/bin/limactl'
    for binary in (APP / 'Contents/MacOS/HandWorkbench', cli, lima):
        arch = subprocess.check_output(['lipo', '-archs', str(binary)], text=True).strip()
        if 'arm64' not in arch.split():
            raise ValueError('Missing native Apple Silicon executable: ' + binary.name)
        subprocess.run(['codesign', '--verify', '--strict', str(binary)], check=True)
    rights = subprocess.check_output(['codesign', '-d', '--entitlements', ':-', str(lima)])
    if plistlib.loads(rights).get('com.apple.security.virtualization') is not True:
        raise ValueError('Lima lacks the virtualization entitlement')
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, LIMA_HOME=home + '/lima', XDG_CACHE_HOME=home + '/cache',
                   XDG_DATA_HOME=home + '/data', XDG_CONFIG_HOME=home + '/config',
                   WUJI_NO_UPDATE_CHECK='1', WUJI_TELEMETRY_DISABLE='1')
        def output(command):
            return subprocess.check_output(command, cwd=home, env=env, timeout=20,
                                           stdin=subprocess.DEVNULL, text=True)
        if not re.search(r'\bv?2\.2\.0\b', output([str(lima), '--version'])):
            raise ValueError('Unexpected Lima version')
        capabilities = json.loads(output([str(lima), 'info']))
        if 'vz' not in capabilities['vmTypes'] or not any(t['name'] == 'default' for t in capabilities['templates']):
            raise ValueError('Relocated Lima does not provide its VZ driver or templates')
        evidence = {}
        for name, argv in cli_software_probes(VERSION):
            if argv != ['--version'] and argv[-1] != '--help':
                raise ValueError('Only version and help checks allowed')
            evidence[name] = output([str(cli), *argv])
        if not re.search(r'(?<![0-9.])' + re.escape(VERSION) + r'(?![0-9.])', evidence['version']):
            raise ValueError('Unexpected macOS CLI version')
        verify_cli_help(VERSION, evidence)
        if '--jsonl' not in evidence['viz'].split():
            raise ValueError('The bundled Viewer must support JSON Lines')
    return sorted(evidence)


def main():
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        raise RuntimeError('Validate the bundle on an Apple Silicon Mac')
    subprocess.run(['codesign', '--verify', '--deep', '--strict', str(APP)], check=True)
    info = plistlib.loads((APP / 'Contents/Info.plist').read_bytes())
    resources = APP / 'Contents/Resources'
    verify_resources(resources)
    version = json.loads((resources / 'edition.json').read_text(encoding='utf-8'))['version']
    if (info.get('CFBundleIdentifier') != 'io.github.fairank.handworkbench'
            or info.get('CFBundleShortVersionString') != version or info.get('CFBundleVersion') != version
            or info.get('LSMinimumSystemVersion') != '14.0' or not info.get('NSLocalNetworkUsageDescription')):
        raise ValueError('Missing or incorrect Mac bundle metadata')
    subprocess.run(['/bin/sh', '-n', str(resources / 'macos_provision.sh')], check=True)
    root = resources / 'mac-runtime'
    manifest = validate_payload(root)
    checks = verify_programs(root)
    result = dict(architecture='arm64', bundle_verified=True, bundled_linux=True,
                  payload=manifest['payload_id'], native_cli_version=VERSION, software_checks=checks,
                  ad_hoc_signed=True, notarized=False, native_ui_opened=False,
                  vm_boot_verified=False, real_hand_verified=False, liquid_glass_visually_verified=False)
    (ROOT / 'dist/macos-validation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
