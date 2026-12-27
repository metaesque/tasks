"""Unit tests for mxy.tasks.TodoDagScheduler."""

import datetime
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.TodoDagScheduler import TodoDagScheduler  # noqa: E402


class TestTodoDagScheduler(unittest.TestCase):
    """Verify topological [AFTER:...] date propagation and inline Due: slip calculation."""

    def test_dag_dates_and_inline_due_slip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "todo.md"
            md.write_text(
                "## Ops\n"
                "- [ ] **[A-01]** `[START:2026-11-13]` `[DUR:3d]` Step A\n"
                "- [ ] **[B-01]** `[AFTER:A-01]` `[DUE:2026-11-15]` `[DUR:2d]` Step B\n"
                "- [ ] **[C-01]** `[AFTER:B-01]` (P0 | Due: 2026-11-16 | Owner: Wade) — Inline due\n",
                encoding="utf-8",
            )
            sched = TodoDagScheduler()
            tasks = sched.parse_todos_file(md)
            sched.compute_schedule(tasks, today=datetime.date(2026, 11, 13))
            by_id = {t.task_id: t for t in tasks}
            self.assertEqual(by_id["A-01"].calc_end, datetime.date(2026, 11, 16))
            self.assertEqual(by_id["B-01"].calc_start, datetime.date(2026, 11, 16))
            self.assertEqual(by_id["B-01"].open_blockers, ["A-01"])
            self.assertEqual(by_id["B-01"].slip_days, 2)
            self.assertEqual(by_id["C-01"].explicit_due, datetime.date(2026, 11, 16))
            self.assertEqual(by_id["C-01"].slip_days, 2)


if __name__ == "__main__":
    unittest.main()
