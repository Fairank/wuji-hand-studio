"""Produce optional Windows preview assets in an empty build directory."""
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace


def build_models(folder):
    import mujoco as mj
    import numpy as np
    from device_profiles import PROFILES, load_native_model
    models = {}
    target = folder / 'preview-models'
    target.mkdir()
    for name in PROFILES:
        model = load_native_model(name)
        buf = np.empty(mj.mj_sizeModel(model), dtype=np.uint8)
        mj.mj_saveModel(model, None, buf)
        (target / (name + '.mjb')).write_bytes(buf)
        models[name] = (len(buf), sha256(buf).hexdigest())
    (folder / '_preview_index.py').write_text(
        f'VERSION = {mj.__version__!r}\nMODELS = {models!r}\nSTILLS = {{}}\n', encoding='utf-8')


def build_stills(folder):
    from device_profiles import PROFILES
    from pose_view import PoseView, VirtualPoseSource
    from view_camera import DEFAULT
    stills = {}
    for name in PROFILES:
        state = dict(camera=DEFAULT, device_profile=PROFILES[name], metrics={}, glove={})
        view = PoseView(VirtualPoseSource(SimpleNamespace(snapshot=state.copy)), render_once=True)
        if (not view.jpeg or view.meta.get('mode') != 'virtual_idle'
                or view.meta['device_profile'] != name or len(view.meta['joints']) != 20):
            raise RuntimeError('Cannot render ' + name + ': ' + str(view.meta.get('message')))
        stills[name] = (view.jpeg, view.meta['joints'])
    index = folder / '_preview_index.py'
    pending = index.with_suffix('.tmp')
    pending.write_text(index.read_text(encoding='utf-8') + f'STILLS = {stills!r}\n', encoding='utf-8')
    pending.replace(index)


if __name__ == '__main__':
    {'models': build_models, 'stills': build_stills}[sys.argv[1]](Path(sys.argv[2]))
