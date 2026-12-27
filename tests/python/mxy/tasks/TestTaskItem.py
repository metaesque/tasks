"""Unit tests for mxy.tasks.TaskItem."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.TaskItem import TaskItem  # noqa: E402


class TestTaskItem(unittest.TestCase):
    """Verify TaskItem dataclass defaults."""

    def test_defaults(self) -> None:
        item = TaskItem(
            task_id="T-01",
            section="Sec",
            done=False,
            raw_text="Body",
            short_title="Title",
            clean_desc="Desc",
        )
        self.assertEqual(item.dur_days, 1)
        self.assertFalse(item.scheduled)
        self.assertEqual(item.after_ids, [])


if __name__ == "__main__":
    unittest.main()
