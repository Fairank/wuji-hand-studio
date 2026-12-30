"""Validate the optional camera component before Windows builds and launches."""
import hashlib
import json
from pathlib import Path


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def verify(root,source=None):
    manifest=root/'vision-manifest.json'
    if not manifest.is_file() or root.is_symlink() or root.resolve()!=root:
        raise ValueError('未安装本地相机组件 / Local camera component missing')
    data=json.loads(manifest.read_bytes())
    if (data.get('version')!=1 or not isinstance(data.get('files'),dict)
            or not {'VisionCamera.exe','_internal/hand_landmarker.task'}<=data['files'].keys()):
        raise ValueError('Invalid camera component manifest')
    if source and (digest(source/'src/vision_camera.py')!=data['source_sha256']
                   or digest(source/'scripts/requirements-vision.txt')!=data['requirements_sha256']):
        raise ValueError('Rebuild camera component from current sources')
    found={}
    for member in root.rglob('*'):
        if member.is_symlink() or member.is_junction():
            raise ValueError('Invalid camera component member')
        if member.is_file() and member!=manifest:
            found[member.relative_to(root).as_posix()]=digest(member)
    if found!=data['files']:
        raise ValueError('相机组件校验失败 / Camera component verification failed')
    return root/'VisionCamera.exe'
