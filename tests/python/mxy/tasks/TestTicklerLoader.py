"""Unit tests for mxy.tasks.TicklerLoader."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.TicklerLoader import TicklerLoader  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


SAMPLE_MD = """# HCIP Chronological Statutory and Project Gate Ticklers

## 1. Chronological Calendar Obligations

* **Due 2026-12-08 (tickler.dell-symposium):** Meet Rejean Carrier in Calgary.
  * **Project Gate and Topic:** Dell AI Symposium tour (Calgary Dec 8) (compute_pod_and_gpus)
  * **Consequence If Missed:** Delays hardware ROM baseline.
  * **Provenance:** 20261202-1301-Dell-DSX @ 42:07; email-thread-01
* **Due 2027-01-15 (tickler.dmarc-grad):** Stale markdown action text.
  * **Project Gate and Topic:** Markdown Gate (mid-Jan 2027) (legacy_topic)
  * **Consequence If Missed:** Markdown consequence.
  * **Provenance:** hcip/data/todo/curated_ticklers.json; 20261209-dns-audit @ 11:02

## 2. Gate-Triggered Milestone Obligations

* **Gate Trigger (Unscheduled Gate - tickler.undated-gate):** Wait for board sign-off.
  * **Nominal Window and Topic:** tbd (corporate_and_governance)
  * **Consequence If Missed:** Stalls incorporation.
  * **Provenance:** board-minutes-2026
"""


class TestTicklerLoader(unittest.TestCase):
    """Verify JSON/Markdown tickler parsing, deduplication, and event shaping."""

    def test_load_missing(self) -> None:
        """Return an empty list when neither tickler ledger exists."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            paths.ensure_dirs()
            loader = TicklerLoader(paths)
            self.assertEqual(loader.load(), [])

    def test_load_markdown(self) -> None:
        """Parse dated Markdown ticklers, nested parens, and skip undated gates."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            paths.ensure_dirs()
            (paths.domain_todo_dir / "FUTURE_TICKLERS.md").write_text(
                SAMPLE_MD, encoding="utf-8"
            )
            items = TicklerLoader(paths).load_markdown()
            self.assertEqual(len(items), 2)
            first = items[0]
            self.assertEqual(first["tickler_id"], "tickler.dell-symposium")
            self.assertEqual(first["due"], "2026-12-08")
            self.assertEqual(first["trigger_gate"], "Dell AI Symposium tour (Calgary Dec 8)")
            self.assertEqual(first["topic"], "compute_pod_and_gpus")
            self.assertEqual(
                first["sources"],
                ["20261202-1301-Dell-DSX @ 42:07", "email-thread-01"],
            )
            second = items[1]
            self.assertEqual(second["consequence_if_missed"], "Markdown consequence.")
            self.assertNotIn("board-minutes-2026", second["sources"])

    def test_deduplicate_overlap(self) -> None:
        """Prefer structured JSON fields while merging Markdown provenance."""
        with tempfile.TemporaryDirectory() as td:
            paths = WorkspacePaths(projects_root=Path(td))
            paths.ensure_dirs()
            curated = {
                "schema_version": "1.0",
                "ticklers": [
                    {
                        "tickler_id": "tickler.dmarc-grad",
                        "topic": "corporate_and_governance",
                        "due": "2027-01-16",
                        "trigger_gate": "Gate 5 Post-RUA Email Auth Graduation",
                        "action": "Graduate DMARC to p=reject after clean RUA.",
                        "consequence_if_missed": "Domain spoofing exposure.",
                        "source": "hcip/data/todo/curated_ticklers.json",
                        "layer": "B",
                    },
                    {
                        "tickler_id": "tickler.undated-json",
                        "topic": "corporate_and_governance",
                        "due": "tbd",
                        "trigger_gate": "TBD Gate",
                        "action": "Undated json tickler skipped from all-day events.",
                    },
                ],
            }
            (paths.domain_todo_dir / "curated_ticklers.json").write_text(
                json.dumps(curated, indent=2), encoding="utf-8"
            )
            (paths.domain_todo_dir / "FUTURE_TICKLERS.md").write_text(
                SAMPLE_MD, encoding="utf-8"
            )
            events = TicklerLoader(paths).load()
            self.assertEqual(
                [ev["tickler_id"] for ev in events],
                ["tickler.dell-symposium", "tickler.dmarc-grad"],
            )
            merged = events[1]
            self.assertEqual(merged["due"], "2027-01-16")
            self.assertEqual(merged["start"], {"date": "2027-01-16"})
            self.assertEqual(merged["end"], {"date": "2027-01-17"})
            self.assertEqual(merged["topic"], "corporate_and_governance")
            self.assertEqual(merged["action"], "Graduate DMARC to p=reject after clean RUA.")
            self.assertEqual(merged["consequence_if_missed"], "Domain spoofing exposure.")
            self.assertEqual(merged["layer"], "B")
            self.assertEqual(
                merged["sources"],
                [
                    "hcip/data/todo/curated_ticklers.json",
                    "20261209-dns-audit @ 11:02",
                ],
            )
            self.assertTrue("20261209-dns-audit @ 11:02" in merged["description"])

    def test_to_event_dict_allday(self) -> None:
        """Compute exclusive next-day end date and truncate long summaries cleanly."""
        long_action = "Review " + ("detailed statutory compliance milestone " * 4)
        ev = TicklerLoader.to_event_dict(
            {
                "tickler_id": "tickler.leap-day",
                "due": "2028-02-28",
                "action": long_action,
                "topic": "legal",
                "trigger_gate": "Gate 2",
                "consequence_if_missed": "Filing penalty.",
                "sources": ["src-a", "src-b"],
                "layer": "B",
            }
        )
        self.assertIsNotNone(ev)
        assert ev is not None
        self.assertEqual(ev["start"], {"date": "2028-02-28"})
        self.assertEqual(ev["end"], {"date": "2028-02-29"})
        self.assertTrue(ev["summary"].startswith("[TICKLER] [tickler.leap-day] "))
        self.assertTrue(ev["summary"].endswith("..."))
        self.assertEqual(ev["provenance"], "src-a; src-b")


if __name__ == "__main__":
    unittest.main()
