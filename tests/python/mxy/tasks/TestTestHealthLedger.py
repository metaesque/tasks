"""Unit tests for mxy.tasks.TestHealthLedger."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.TestHealthLedger import TestHealthLedger  # noqa: E402


class TestTestHealthLedger(unittest.TestCase):
    """Verifies JSONL health persistence, onset detection, sparklines, & prompts."""

    def test_historyPath(self) -> None:
        """Defaults to gitignored tasks/data/health/test_history.jsonl."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ledger = TestHealthLedger(projects_root=root)
            self.assertEqual(
                ledger.historyPath(),
                (root / "tasks" / "data" / "health" / "test_history.jsonl").resolve(),
            )

    def test_statusTone(self) -> None:
        """Maps PASS/HEALTHY green, UPSTREAM_REMOVED amber, FAIL/BROKEN red."""
        self.assertEqual(TestHealthLedger.statusTone("PASS"), "green")
        self.assertEqual(TestHealthLedger.statusTone("HEALTHY"), "green")
        self.assertEqual(TestHealthLedger.statusTone("UPSTREAM_REMOVED"), "amber")
        self.assertEqual(TestHealthLedger.statusTone("PARSER_BROKEN"), "red")
        self.assertEqual(TestHealthLedger.statusTone("FAIL"), "red")
        self.assertEqual(TestHealthLedger.statusTone("UNRUN"), "muted")

    def test_recordRun_and_loadRecords(self) -> None:
        """Appends JSONL snapshots, skips corrupt lines, and filters by days."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            hist = root / "tasks" / "data" / "health" / "test_history.jsonl"
            now_epoch = 1_766_000_000.0
            ledger = TestHealthLedger(
                projects_root=root,
                history_path=hist,
                clock_fn=lambda: now_epoch,
                git_sha_fn=lambda _r: "abc123def456",
            )
            ledger.recordRun(
                projects=[{"project": "tasks", "ok": True, "test_count": 40, "duration_sec": 1.2}],
                recorded_epoch=now_epoch - (10 * 86400.0),
                commit_sha="oldsha000001",
            )
            with hist.open("a", encoding="utf-8") as fh:
                fh.write("{corrupt-json\n")
            rec = ledger.recordRun(
                projects=[{"project": "tasks", "ok": True, "test_count": 42, "duration_sec": 1.4}],
                canaries=[
                    {"domain": "vimeo", "passed": 3, "failed": 0, "total": 3},
                    {"domain": "dailymotion", "passed": 2, "failed": 1, "total": 3},
                ],
                recorded_epoch=now_epoch - 60.0,
            )
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["commit_sha"], "abc123def456")
            all_rows = ledger.loadRecords()
            self.assertEqual(len(all_rows), 2)
            recent_rows = ledger.loadRecords(days=7)
            self.assertEqual(len(recent_rows), 1)
            self.assertEqual(recent_rows[0]["canaries"][1]["verdict"], "UPSTREAM_REMOVED")

    def test_computeOnset(self) -> None:
        """Tracks first failing timestamp and commit SHA across contiguous streaks."""
        rows = [
            {"status": "PASS", "recorded_at": "2026-12-14T00:00:00Z", "commit_sha": "aaa111"},
            {"status": "FAIL", "recorded_at": "2026-12-15T00:00:00Z", "commit_sha": "bbb222"},
            {"status": "FAIL", "recorded_at": "2026-12-16T00:00:00Z", "commit_sha": "ccc333"},
        ]
        onset = TestHealthLedger.computeOnset(rows, status_key="status")
        self.assertEqual(onset["first_failing_at"], "2026-12-15T00:00:00Z")
        self.assertEqual(onset["first_failing_sha"], "bbb222")
        self.assertEqual(onset["failing_streak"], 2)

        recovered = rows + [
            {"status": "PASS", "recorded_at": "2026-12-17T00:00:00Z", "commit_sha": "ddd444"}
        ]
        cleared = TestHealthLedger.computeOnset(recovered, status_key="status")
        self.assertIsNone(cleared["first_failing_at"])
        self.assertEqual(cleared["failing_streak"], 0)

    def test_buildSparklineSeries(self) -> None:
        """Returns bounded chronological sparkline points with color tones."""
        rows = [
            {"verdict": "HEALTHY", "recorded_at": "2026-12-15T00:00:00Z"},
            {"verdict": "UPSTREAM_REMOVED", "recorded_at": "2026-12-16T00:00:00Z"},
            {"verdict": "PARSER_BROKEN", "recorded_at": "2026-12-17T00:00:00Z"},
        ]
        series = TestHealthLedger.buildSparklineSeries(rows, status_key="verdict", max_points=2)
        self.assertEqual(len(series), 2)
        self.assertEqual(series[0]["tone"], "amber")
        self.assertEqual(series[1]["tone"], "red")

    def test_buildRepairPrompt(self) -> None:
        """Synthesizes backtick-free repair prompts carrying onset metadata."""
        onset = {
            "first_failing_at": "2026-12-16T08:00:00Z",
            "first_failing_sha": "deadbeef1234",
            "failing_streak": 3,
        }
        p_prompt = TestHealthLedger.buildRepairPrompt(
            "project", "todo", {"summary": "2 failed"}, onset
        )
        self.assertFalse("`" in p_prompt)
        self.assertTrue("deadbeef1234" in p_prompt)
        self.assertTrue("run_tests.py todo" in p_prompt)

        c_prompt = TestHealthLedger.buildRepairPrompt(
            "canary",
            "vimeo",
            {
                "verdict": "PARSER_BROKEN",
                "extractor_class": "VimeoExtractor",
                "failed": 2,
                "total": 3,
                "failed_urls": ["https://www.vimeo.com/v/1/"],
            },
            onset,
        )
        self.assertFalse("`" in c_prompt)
        self.assertTrue("VimeoExtractor" in c_prompt)
        self.assertTrue("--domain vimeo" in c_prompt)

    def test_summarizeHealth(self) -> None:
        """Aggregates project tiles, canary rows, onset, and KPI tallies."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            now_epoch = 1_766_000_000.0
            ledger = TestHealthLedger(
                projects_root=root,
                clock_fn=lambda: now_epoch,
                git_sha_fn=lambda _r: "sha001",
            )
            ledger.recordRun(
                projects=[
                    {"project": "tasks", "ok": True, "test_count": 50},
                    {"project": "media", "ok": False, "test_count": 20, "summary": "1 fail"},
                ],
                canaries=[
                    {"domain": "vimeo", "passed": 3, "failed": 0, "total": 3},
                    {"domain": "dailymotion", "passed": 2, "failed": 1, "total": 3},
                    {"domain": "bunkr", "passed": 1, "failed": 2, "total": 3},
                ],
                recorded_epoch=now_epoch - 3600.0,
                commit_sha="sha001",
            )
            ledger.recordRun(
                projects=[
                    {"project": "tasks", "ok": True, "test_count": 50},
                    {"project": "media", "ok": False, "test_count": 20, "summary": "1 fail"},
                ],
                canaries=[
                    {"domain": "vimeo", "passed": 3, "failed": 0, "total": 3},
                    {"domain": "dailymotion", "passed": 2, "failed": 1, "total": 3},
                    {"domain": "bunkr", "passed": 0, "failed": 3, "total": 3},
                ],
                recorded_epoch=now_epoch - 60.0,
                commit_sha="sha002",
            )
            summary = ledger.summarizeHealth(
                days=7,
                expected_projects=["tasks", "media", "core"],
                expected_domains=["vimeo", "dailymotion", "bunkr"],
            )
            self.assertFalse(summary["ok"])
            self.assertEqual(summary["kpis"]["project_count"], 3)
            self.assertEqual(summary["kpis"]["projects_passing"], 1)
            self.assertEqual(summary["kpis"]["projects_failing"], 1)
            self.assertEqual(summary["kpis"]["domains_healthy"], 1)
            self.assertEqual(summary["kpis"]["domains_upstream_removed"], 1)
            self.assertEqual(summary["kpis"]["domains_parser_broken"], 1)
            by_proj = {t["project"]: t for t in summary["projects"]}
            self.assertEqual(by_proj["media"]["onset"]["first_failing_sha"], "sha001")
            self.assertEqual(by_proj["core"]["status"], "UNRUN")

    def test_flow_oo_granularity(self) -> None:
        """Verifies TestHealthLedger satisfies OoGranularityVerifier."""
        mod_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "TestHealthLedger.py"
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
