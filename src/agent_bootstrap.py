"""Start a controller with a validated, process-local parameter snapshot."""
import json
import os
import runpy
import sys
import types
from pathlib import Path


def install_parameters(source):
    from parameter_file import validate_parameters, MIT_V2_DEFAULTS
    def unique(pairs):
        result=dict(pairs)
        if len(result)!=len(pairs):raise ValueError('Duplicate parameter')
        return result
    checked=validate_parameters(json.loads(source,object_pairs_hook=unique))
    module = types.ModuleType('motion_parameters')
    module.__dict__.update(MIT_V2_DEFAULTS)
    module.__dict__.update(checked)
    sys.modules['motion_parameters'] = module


if __name__ == '__main__':
    install_parameters(os.environ['WUJI_PARAMETERS_JSON'])
    runpy.run_path(str(Path(__file__).with_name('console_agent.py')), run_name='__main__')
