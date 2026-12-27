"""Lazy PEP 549/562 exports for mxy.tasks.web health portal modules."""

import importlib

from mxy.core import workspace  # PackageExports

_PKG_EXPORTS = getattr(workspace, "PackageExports", None)
if _PKG_EXPORTS is None:
    _PKG_EXPORTS = importlib.import_module(
        "mxy.core.workspace.PackageExports"
    ).PackageExports

__all__, __getattr__, __dir__ = _PKG_EXPORTS.bindPackage(
    __name__, __path__, globals()
)
