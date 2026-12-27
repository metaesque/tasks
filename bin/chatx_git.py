#!/usr/bin/env python3
"""Zero-CWD ChelaX CLI entrypoint delegating git seal/status/log/push to wmc_git."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
from typing import Any, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
TARGET_CLI_PATH = SCRIPT_DIR / "mxy_git.py"


def _load_target_module() -> Any:
    """Load sibling mxy_git.py via __file__ anchor without Path.cwd()."""
    spec = importlib.util.spec_from_file_location("wmc_chelax_git_cli", TARGET_CLI_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load git CLI module: {TARGET_CLI_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI parser for ChelaX path-scoped sprint git operations."""
    ap = _load_target_module().build_parser()
    ap.prog = "chatx_git.py"
    ap.description = (
        "Zero-CWD ChelaX CLI for path-scoped per-sprint git sealing, "
        "status, log, and OPSEC-gated remote pushes."
    )
    return ap


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
) -> int:
    """Delegate ChelaX git CLI execution to wmc_git.main."""
    return int(_load_target_module().main(argv=argv, stdout=stdout, stderr=stderr))


if __name__ == "__main__":
    raise SystemExit(main())
