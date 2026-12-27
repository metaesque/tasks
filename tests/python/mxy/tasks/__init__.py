"""Test package bridge allowing unittest discover (-t tests/python) alongside mxy.tasks."""

import importlib
import pkgutil
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_LIB_PYTHON = _PROJECT_ROOT / "lib" / "python"
_COMMON_LIB_PYTHON = _PROJECT_ROOT.parent / "core" / "lib" / "python"

for _cand_lib in (_LIB_PYTHON, _COMMON_LIB_PYTHON):
    if _cand_lib.is_dir() and str(_cand_lib) not in sys.path:
        sys.path.append(str(_cand_lib))

__path__ = pkgutil.extend_path(__path__, __name__)
_LIB_PKG = _LIB_PYTHON / "mxy" / "tasks"
if _LIB_PKG.is_dir() and str(_LIB_PKG) not in __path__:
    __path__.append(str(_LIB_PKG))

__all__ = []
for _finder, _mod_name, _ispkg in pkgutil.iter_modules(__path__):
    if _mod_name.startswith("_") or _mod_name.startswith("Test"):
        continue
    _mod = importlib.import_module(f"{__name__}.{_mod_name}")
    if hasattr(_mod, _mod_name):
        globals()[_mod_name] = getattr(_mod, _mod_name)
        if _mod_name not in __all__:
            __all__.append(_mod_name)
