"""Optional, build-local display assets. Never used by an SDK or controller."""
from hashlib import sha256
from pathlib import Path
import sys

MODELS, STILLS, VERSION = {}, {}, None
if getattr(sys, 'frozen', False):
    try:
        from _preview_index import MODELS, STILLS, VERSION
    except ImportError:
        pass

_DIRECTORY = Path(__file__).resolve().parent / 'preview-models'


def virtual_model(name):
    """Read only the exact bytes generated for this build and profile."""
    from device_profiles import load_native_model, profile
    name = profile(name)['id']
    if name in MODELS:
        import mujoco as mj
        if mj.__version__ == VERSION:
            path = _DIRECTORY / (name + '.mjb')
            size, digest = MODELS[name]
            try:
                if path.stat().st_size == size:
                    data = path.read_bytes()
                    if len(data) == size and sha256(data).hexdigest() == digest:
                        model = mj.MjModel.from_binary_path('preview.mjb', {'preview.mjb': data})
                        if model.nq == model.nu == 20:
                            return model
            except (OSError, ValueError, RuntimeError, TypeError):
                pass
    return load_native_model(name)
