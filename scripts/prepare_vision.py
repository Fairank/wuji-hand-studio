"""Freeze the optional Windows camera subprocess in a separate build venv.

See THIRD_PARTY_NOTICES.md for the model and reproducible Windows build commands.
This tool never opens a camera, builds the control environment, or starts a hand.
"""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / 'scripts/requirements-vision.txt'
WORKER = ROOT / 'src/vision_camera.py'
MODEL_URL = ('https://storage.googleapis.com/mediapipe-models/hand_landmarker/'
             'hand_landmarker/float16/1/hand_landmarker.task')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def dependencies():
    rows = []
    for raw in LOCK.read_text(encoding='utf-8').splitlines():
        if not raw.strip() or raw.startswith('#'):
            continue
        name, version = raw.split()[0].split('==')
        package = metadata.distribution(name)
        if package.version != version:
            raise RuntimeError(f'Expected {name} {version}, found {package.version}')
        rows.append(package)
    return rows


def notices(folder, packages):
    folder.mkdir()
    for package in packages:
        for entry in package.files:
            if not entry.name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE')):
                continue
            if '.dist-info/' not in str(entry) and entry.parts[0] != 'cv2':
                continue
            if '..' in entry.parts or entry.is_absolute():
                raise ValueError('Invalid license path')
            dest = folder / entry
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(package.locate_file(entry), dest)
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', folder / 'Python-LICENSE.txt')
    shutil.copyfile(LOCK, folder / LOCK.name)


def publish_tree(tree, output):
    # Windows may briefly hold the just-executed fixture binary open. Retry
    # only the atomic rename of this same tree into a still-absent destination.
    identity = tree.stat()
    for attempt in range(9):
        try:
            tree.rename(output)
            return
        except PermissionError as error:
            if (getattr(error, 'winerror', None) not in (5, 32) or attempt == 8
                    or output.exists() or not os.path.samestat(identity, tree.stat())):
                raise
            time.sleep(.25)
            if output.exists() or not os.path.samestat(identity, tree.stat()):
                raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=ROOT / 'runtime_payload/vision',
                        help='New directory for VisionCamera.exe and its runtime')
    parser.add_argument('--model', type=Path, help='Previously downloaded hand_landmarker.task')
    parser.add_argument('--fixture', type=Path, help='Run a single photo in the frozen worker')
    args = parser.parse_args()
    if (sys.version_info[:2] != (3, 12) or sys.platform != 'win32'
            or struct.calcsize('P') != 8 or sys.prefix == sys.base_prefix):
        parser.error('Use a separate Windows x64 Python 3.12 virtual environment')
    output = args.output.resolve()
    if output.exists():
        parser.error('Output must be a new directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    packages = dependencies()
    sys.path.insert(0, str(WORKER.parent))
    from vision_camera import MODEL_SHA256
    native = metadata.distribution('mediapipe').locate_file('mediapipe/tasks/c/libmediapipe.dll')
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='freeze-vision-') as work:
        tmp = Path(work)
        model = tmp / 'hand_landmarker.task'
        if args.model:
            shutil.copyfile(args.model, model)
        else:
            with urlopen(MODEL_URL, timeout=45) as response:
                model.write_bytes(response.read(8_000_000))
        if digest(model) != MODEL_SHA256:
            raise ValueError('Unexpected Hand Landmarker model digest')
        cmd = [sys.executable, '-IB', '-m', 'PyInstaller', '--onedir', '--name', 'VisionCamera',
               '--noupx', '--console', '--hidden-import', 'mediapipe.tasks.c',
               '--exclude-module', 'sounddevice', '--exclude-module', 'tkinter',
               '--exclude-module', 'IPython', '--exclude-module', 'pytest',
               '--add-binary', f'{native};mediapipe/tasks/c', '--add-data', f'{model};.',
               str(WORKER)]
        subprocess.run(cmd, cwd=tmp, env=dict(os.environ, MPLBACKEND='Agg',
                       MPLCONFIGDIR=str(tmp / 'mpl'), PYINSTALLER_CONFIG_DIR=str(tmp / 'cache')),
                       check=True)
        tree = tmp / 'dist/VisionCamera'
        # OpenCV uses DirectShow only. Leave video-file codecs out of the bundle.
        for dll in tree.rglob('opencv_videoio_ffmpeg*.dll'):
            dll.unlink()
        notices(tree / 'third-party-licenses', packages)
        if digest(tree / '_internal/hand_landmarker.task') != MODEL_SHA256:
            raise ValueError('Packaged hand model digest mismatch')
        if args.fixture:
            result = subprocess.run([tree / 'VisionCamera.exe', '--fixture', args.fixture.resolve()],
                                    cwd=tmp, stdout=subprocess.PIPE, timeout=40, check=True)
            frame = json.loads(result.stdout)
            if frame.get('fixture') is not True or frame.get('type') != 'frame' or not frame['hands']:
                raise ValueError('Camera-free hand detection smoke test failed')
            print('Offline fixture:', [h['side'] for h in frame['hands']])
        files = {p.relative_to(tree).as_posix(): digest(p)
                 for p in sorted(tree.rglob('*')) if p.is_file()}
        manifest = dict(version=1, source_sha256=digest(WORKER), model_url=MODEL_URL,
                        requirements_sha256=digest(LOCK), files=files)
        (tree / 'vision-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        publish_tree(tree, output)
        print(f'Frozen {len(files)} files in {output}')


if __name__ == '__main__':
    main()
