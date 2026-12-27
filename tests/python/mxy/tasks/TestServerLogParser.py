"""Unit tests for mxy.tasks.ServerLogParser."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402  # ServerLogParser, OoGranularityVerifier, OrwStyleVerifier


class TestServerLogParser(unittest.TestCase):
    """Verify transaction grouping, regex search, condensation, and <=80-col output."""

    def test_parseBlocks_interleaved(self) -> None:
        """Groups interleaved a| and b| transactions, cycled slots, and daemon blocks."""
        sample = "\n".join(
            [
                "[ChelaX Server v1.13.48] Listening on http://127.0.0.1:8766",
                "Watchdog armed for 2 roots",
                "[gemclaw-req #1 a START POST /run-tests projects=todo]",
                "[gemclaw-req #2 b START POST /ingest source=gemx-hud]",
                " a| running TestAlpha",
                " b| validated 2 files",
                " a| TestAlpha passed",
                "[gemclaw-req #1 a DONE 200 ok (1.42s)]",
                " b| wrote 2 files",
                "[gemclaw-req #2 b DONE 200 ok (0.18s)]",
                "[gemclaw-req #53 a START POST /ping]",
                " a| pong",
                "[gemclaw-req #53 a DONE 200 ok (0.01s)]",
            ]
        )
        blocks = tasks.ServerLogParser.parseBlocks(sample)
        self.assertEqual(len(blocks), 4)
        self.assertEqual(blocks[0]["kind"], "daemon")
        self.assertEqual(blocks[0]["inner_lines"], ["Watchdog armed for 2 roots"])
        self.assertEqual(blocks[1]["kind"], "transaction")
        self.assertEqual(blocks[1]["slot"], "a")
        self.assertEqual(blocks[1]["seq"], 1)
        self.assertEqual(blocks[1]["inner_lines"], [" a| running TestAlpha", " a| TestAlpha passed"])
        self.assertTrue("DONE 200 ok (1.42s)" in blocks[1]["done_line"])
        self.assertEqual(blocks[2]["slot"], "b")
        self.assertEqual(blocks[2]["inner_lines"], [" b| validated 2 files", " b| wrote 2 files"])
        self.assertEqual(blocks[3]["slot"], "a")
        self.assertEqual(blocks[3]["seq"], 53)

    def test_searchBlocks_limits(self) -> None:
        """Matches regex across start, inner, or done lines and enforces -n limit."""
        sample = "\n".join(
            [
                "[gemclaw-req #1 a START POST /ingest]",
                " a| alpha ok",
                "[gemclaw-req #1 a DONE 200 ok (0.10s)]",
                "[gemclaw-req #2 b START POST /run-tests]",
                " b| needle_hit in inner",
                "[gemclaw-req #2 b DONE 500 err (2.30s)]",
                "[gemclaw-req #3 c START POST /probe]",
                " c| probe ok",
                "[gemclaw-req #3 c DONE 200 NEEDLE_DONE (0.40s)]",
            ]
        )
        hits = tasks.ServerLogParser.searchBlocks(sample, "needle", ignore_case=True)
        self.assertEqual([b["seq"] for b in hits], [2, 3])
        capped = tasks.ServerLogParser.searchBlocks(sample, "needle", ignore_case=True, limit=1)
        self.assertEqual([b["seq"] for b in capped], [3])
        by_start = tasks.ServerLogParser.searchBlocks(sample, "/ingest")
        self.assertEqual([b["seq"] for b in by_start], [1])
        with self.assertRaises(ValueError):
            tasks.ServerLogParser.searchBlocks(sample, "[unclosed")

    def test_condenseBlock_context(self) -> None:
        """Condenses passing middle lines while preserving headers, +/-3 context, errors, and done."""
        inner = [f" a| passing step {i:02d}" for i in range(1, 21)]
        inner[9] = " a| target_token matched here"
        inner[18] = " a| ERROR trailing failure"
        sample = "\n".join(
            [
                "[gemclaw-req #10 a START POST /run-tests]",
                *inner,
                "[gemclaw-req #10 a DONE 200 fail (4.12s)]",
            ]
        )
        matched = tasks.ServerLogParser.searchBlocks(sample, "target_token")
        rendered = tasks.ServerLogParser.formatMatches(matched, "target_token", full=False)
        self.assertTrue("[gemclaw-req #10 a START POST /run-tests]" in rendered)
        self.assertTrue("[... 6 lines condensed ...]" in rendered)
        self.assertTrue(" a| passing step 07" in rendered)
        self.assertTrue(" a| target_token matched here" in rendered)
        self.assertTrue(" a| passing step 13" in rendered)
        self.assertTrue(" a| ERROR trailing failure" in rendered)
        self.assertTrue("[gemclaw-req #10 a DONE 200 fail (4.12s)]" in rendered)
        self.assertFalse(" a| passing step 02" in rendered)

        full_out = tasks.ServerLogParser.formatMatches(matched, "target_token", full=True)
        self.assertFalse("lines condensed" in full_out)
        self.assertTrue(" a| passing step 02" in full_out)

    def test_clampLine_width(self) -> None:
        """Clamps formatted output lines strictly to <= 80 columns."""
        long_line = " a| " + ("X" * 120)
        sample = "\n".join(
            [
                "[gemclaw-req #7 a START POST /ingest]",
                long_line,
                "[gemclaw-req #7 a DONE 200 ok (0.11s)]",
            ]
        )
        matched = tasks.ServerLogParser.searchBlocks(sample, "XXXX")
        rendered = tasks.ServerLogParser.formatMatches(matched, "XXXX")
        for ln in rendered.splitlines():
            self.assertLessEqual(len(ln), 80)
        self.assertTrue(rendered.splitlines()[1].endswith("..."))

    def test_searchFile_disk(self) -> None:
        """Searches log file on disk and handles missing files without raising."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            missing = tasks.ServerLogParser.searchFile(root / "missing.log", "foo")
            self.assertEqual(missing["matched_count"], 0)

            log_p = root / "chatx-bridge.log"
            log_p.write_text(
                "[gemclaw-req #4 d START POST /pack]\n"
                " d| packed 3 files\n"
                "[gemclaw-req #4 d DONE 200 ok (0.05s)]\n",
                encoding="utf-8",
            )
            res = tasks.ServerLogParser.searchFile(log_p, "packed 3")
            self.assertEqual(res["matched_count"], 1)
            self.assertTrue("packed 3 files" in res["rendered"])

    def test_flow_verifiers_clean(self) -> None:
        """Verifies ServerLogParser passes OoGranularityVerifier and OrwStyleVerifier."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ServerLogParser.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
