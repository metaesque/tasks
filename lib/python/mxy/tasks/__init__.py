"""Lazy one-class-per-file package exports for mxy.tasks (AGENTS.md Section 2)."""

import importlib
import pkgutil
import sys
import types
from pathlib import Path
from typing import Any

__path__ = pkgutil.extend_path(__path__, __name__)

_PROJECTS_ROOT = Path(__file__).resolve().parents[5]
_COMMON_LIB = _PROJECTS_ROOT / "core" / "lib" / "python"
if _COMMON_LIB.is_dir() and str(_COMMON_LIB) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB))

_QS_LIB = _PROJECTS_ROOT / "qs" / "lib" / "python"
if _QS_LIB.is_dir() and str(_QS_LIB) not in sys.path:
    sys.path.append(str(_QS_LIB))

from mxy.core import workspace  # PackageExports  # noqa: E402

_PKG_EXPORTS = getattr(workspace, "PackageExports", None)
if _PKG_EXPORTS is None:
    _PKG_EXPORTS = importlib.import_module(
        "mxy.core.workspace.PackageExports"
    ).PackageExports

_PROD_TEST_PREFIX_CLASSES = frozenset(
    {
        "TestHealthLedger",
        "TestLineFormatter",
        "TestMethodAnchorVerifier",
        "TestOutputStreamMux",
    }
)

__all__, _BASE_GETATTR, __dir__ = _PKG_EXPORTS.bindPackage(
    __name__, __path__, globals(), eager=False
)
for _extra_name in sorted(_PROD_TEST_PREFIX_CLASSES):
    if _extra_name not in __all__:
        __all__.append(_extra_name)


def __getattr__(name: str) -> Any:
    """Resolve lazy class exports including Test*-prefixed production classes."""
    if name in _PROD_TEST_PREFIX_CLASSES:
        mod = importlib.import_module(f"{__name__}.{name}")
        cls_obj = getattr(mod, name)
        globals()[name] = cls_obj
        return cls_obj
    return _BASE_GETATTR(name)


_CUR_MOD = sys.modules.get(__name__)
_BASE_MOD_CLS = (
    type(_CUR_MOD) if isinstance(_CUR_MOD, types.ModuleType) else types.ModuleType
)


class _TodoPackageModule(_BASE_MOD_CLS):
    """Preserves class exports on mxy.tasks including Test*-prefixed classes."""

    def __setattr__(self, name: str, value: object) -> None:
        """Unwrap Test*-prefixed leaf submodules to their class objects."""
        if (
            name in _PROD_TEST_PREFIX_CLASSES
            and isinstance(value, types.ModuleType)
            and getattr(value, "__name__", "") == f"{__name__}.{name}"
            and hasattr(value, name)
        ):
            value = getattr(value, name)
        super().__setattr__(name, value)

    def __getattribute__(self, name: str) -> Any:
        """Return class object if a Test*-prefixed leaf submodule was bound."""
        val = super().__getattribute__(name)
        if (
            name in _PROD_TEST_PREFIX_CLASSES
            and isinstance(val, types.ModuleType)
            and getattr(val, "__name__", "") == f"{__name__}.{name}"
            and hasattr(val, name)
        ):
            cls_obj = getattr(val, name)
            super().__setattr__(name, cls_obj)
            return cls_obj
        return val


if isinstance(_CUR_MOD, types.ModuleType):
    _CUR_MOD.__class__ = _TodoPackageModule
