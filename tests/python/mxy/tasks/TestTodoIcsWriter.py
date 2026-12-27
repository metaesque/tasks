"""Unit tests for mxy.tasks.TodoIcsWriter."""

import datetime
import tempfile
import unittest
from pathlib import Path

from mxy.tasks.TaskItem import TaskItem
from mxy.tasks.TodoIcsWriter import TodoIcsWriter


class TestTodoIcsWriter(unittest.TestCase):
    """Verify RFC 5545 CRLF output, escaping, and completed-task exclusion."""

    def test_writes_valid_ics_events(self) -> None:
        open_task = TaskItem(
            task_id="TAX-01",
            section="Tax, GST",
            done=False,
            raw_text="Register GST",
            short_title="Register GST, BN",
            clean_desc="Register CRA BN; confirm date",
            is_gate=True,
            scheduled=True,
            calc_start=datetime.date(2026, 11, 14),
            calc_end=datetime.date(2026, 11, 15),
        )
        done_task = TaskItem(
            task_id="DONE-01",
            section="Ops",
            done=True,
            raw_text="Done",
            short_title="Done",
            clean_desc="Done",
            scheduled=True,
            calc_start=datetime.date(2026, 11, 13),
            calc_end=datetime.date(2026, 11, 14),
        )

        writer = TodoIcsWriter()
        with tempfile.TemporaryDirectory() as td:
            out_ics = Path(td) / "todos.ics"
            writer.write_ics_calendar([open_task, done_task], out_ics)
            raw = out_ics.read_bytes().decode("utf-8")
            self.assertIn("\r\n", raw)
            self.assertIn("UID:hcip-todo-tax-01@example.com", raw)
            self.assertIn("SUMMARY:[GATE] [TAX-01] Register GST\\, BN", raw)
            self.assertNotIn("done-01", raw)


if __name__ == "__main__":
    unittest.main()
