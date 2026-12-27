"""Unit tests for mxy.tasks.TodoDashboardRenderer."""

import datetime
import tempfile
import unittest
from pathlib import Path

from mxy.tasks.TaskItem import TaskItem
from mxy.tasks.TodoDashboardRenderer import TodoDashboardRenderer


class TestTodoDashboardRenderer(unittest.TestCase):
    """Verify offline SVG DAG, Gantt, and HTML dashboard rendering."""

    def test_renders_dag_gantt_and_html(self) -> None:
        t1 = TaskItem(
            task_id="A-01",
            section="Sec",
            done=False,
            raw_text="Task A",
            short_title="Task A",
            clean_desc="Task A description",
            has_explicit_id=True,
            scheduled=True,
            calc_start=datetime.date(2026, 11, 13),
            calc_end=datetime.date(2026, 11, 15),
            dur_days=2,
            dependents=["B-01"],
        )
        t2 = TaskItem(
            task_id="B-01",
            section="Sec",
            done=False,
            raw_text="Task B",
            short_title="Task B",
            clean_desc="Task B description",
            after_ids=["A-01"],
            open_blockers=["A-01"],
            is_gate=True,
            has_explicit_id=True,
            scheduled=True,
            calc_start=datetime.date(2026, 11, 15),
            calc_end=datetime.date(2026, 11, 17),
            explicit_due=datetime.date(2026, 11, 15),
            slip_days=1,
            dur_days=2,
        )

        renderer = TodoDashboardRenderer()
        with tempfile.TemporaryDirectory() as td:
            out_html = Path(td) / "dash.html"
            renderer.write_html_dashboard(
                [t1, t2], out_html, Path("hcip_todo_v10.md"), today=datetime.date(2026, 11, 13)
            )
            txt = out_html.read_text(encoding="utf-8")
            self.assertIn("data-id=\"A-01\"", txt)
            self.assertIn("HARD GATE", txt)
            self.assertIn("TODAY", txt)
            self.assertIn("+1d PAST DUE", txt)


if __name__ == "__main__":
    unittest.main()
