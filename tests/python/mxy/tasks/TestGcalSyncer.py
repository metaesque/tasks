"""Unit tests for mxy.tasks.GcalSyncer."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.GcalSyncer import GcalSyncer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestGcalSyncer(unittest.TestCase):
    """Verify GcalSyncer initialization and calendar summary configuration."""

    def test_init_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            syncer = GcalSyncer(paths)
            self.assertEqual(syncer.calendar_summary, "HCIP Execution")


if __name__ == "__main__":
    unittest.main()
