#!/usr/bin/env python3
"""Zero-CWD CLI entrypoint for 'chelax tabs' per-tab server telemetry."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

_PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _rel in ("core/lib/python", "tasks/lib/python"):
    _lib = _PROJECTS_ROOT / _rel
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BridgeTabsReporter  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    """Return zero-CWD argument parser for chatx_tabs.py."""
    return tasks.BridgeTabsReporter.buildParser()


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    **kwargs: Any,
) -> int:
    """Dispatch chelax_tabs CLI via BridgeTabsReporter.runCli."""
    return tasks.BridgeTabsReporter.runCli(
        argv=argv, stdout=stdout, stderr=stderr, **kwargs
    )


if __name__ == "__main__":
    raise SystemExit(main())
