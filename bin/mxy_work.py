#!/usr/bin/env python3
"""Zero-CWD CLI for work backlog splitting, WORK_INDEX.md, and wave solving."""

from pathlib import Path
import sys
from typing import Optional, Sequence

_PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _rel in ("tasks/lib/python", "core/lib/python"):
    _lib_dir = _PROJECTS_ROOT / _rel
    if _lib_dir.is_dir() and str(_lib_dir) not in sys.path:
        sys.path.insert(0, str(_lib_dir))

from mxy import tasks  # WorkPortfolioCli  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Execute mxy work CLI and return POSIX exit status."""
    return tasks.WorkPortfolioCli.runCli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
