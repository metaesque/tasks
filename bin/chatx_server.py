#!/usr/bin/env python3
"""Thin deprecation forwarder delegating ChelaX Server to chatx/bin/chatx_server.py."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DEFAULT_PROJECTS_ROOT = PROJECT_ROOT.parent
GEMX_SERVER_CLI_PATH = DEFAULT_PROJECTS_ROOT / "chatx" / "bin" / "chatx_server.py"
LEGACY_BRIDGE_CLI_PATH = SCRIPT_DIR / "chatx_bridge.py"
SERVER_NAME = "ChelaX Server"


def _loadModule(name: str, script_path: Path) -> Any:
    """Load a Python CLI module by absolute __file__-anchored path."""
    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load CLI module: {script_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_parser() -> argparse.ArgumentParser:
    """Delegate CLI parser construction to chatx/bin/chatx_server.py."""
    return _loadModule("wmc_gemx_chelax_server_cli", GEMX_SERVER_CLI_PATH).build_parser()


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    **kwargs: Any,
) -> int:
    """Forward ChelaX Server invocations to chatx/bin/chatx_server.py."""
    eff_argv = list(sys.argv[1:] if argv is None else argv)
    err = stderr if stderr is not None else sys.stderr
    if kwargs and LEGACY_BRIDGE_CLI_PATH.is_file():
        return int(
            _loadModule("wmc_legacy_gemx_bridge_cli", LEGACY_BRIDGE_CLI_PATH).main(
                argv=eff_argv, stdout=stdout, stderr=err, **kwargs
            )
        )
    if "--self-check" not in eff_argv and "--json" not in eff_argv and not (
        eff_argv and eff_argv[0] == "logs"
    ):
        err.write(
            "[DEPRECATED] tasks/bin/chatx_server.py forwards to chatx/bin/chatx_server.py.\n"
        )
    gemx_cli = _loadModule("wmc_gemx_chelax_server_cli", GEMX_SERVER_CLI_PATH)
    return int(gemx_cli.main(argv=eff_argv, stdout=stdout, stderr=err, **kwargs))


if __name__ == "__main__":
    raise SystemExit(main())
