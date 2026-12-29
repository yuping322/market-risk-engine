"""Content based identity of loaded code, independent of the checkout location."""

import hashlib
import json
import platform
from pathlib import Path

import numpy
import pandas
import pyarrow
import quant_core


def tree(root):
    items = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.py"))
    }
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


def runtime():
    return dict(
        python=platform.python_version(),
        system=platform.system(),
        machine=platform.machine(),
        numpy=numpy.__version__,
        pandas=pandas.__version__,
        pyarrow=pyarrow.__version__,
        quant_core=getattr(quant_core, "__version__", None),
        quant_core_sha256=tree(Path(quant_core.__file__).parent),
        engine_sha256=tree(Path(__file__).parent),
    )
