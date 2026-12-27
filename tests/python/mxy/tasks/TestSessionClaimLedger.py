"""Unit tests for mxy.tasks.SessionClaimLedger line claims and DONE commutation."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402  # OoGranularityVerifier, OrwStyleVerifier, PatchFormatRegistry, SessionClaimLedger, WorkspacePaths


class TestSessionClaimLedger(unittest.TestCase):
    """Verify per-file line-range claims, foreign 409 detection, and DONE clearing."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.ledger = tasks.SessionClaimLedger(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_syncClaims_and_clearClaims(self) -> None:
        """Verify claim registration, foreign overlap detection, and DONE clearing."""
        rel_p = "tasks/lib/python/mxy/tasks/Demo.py"
        abs_p = self.root / rel_p
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        abs_p.write_text(
            "class Demo:\n    def top(self) -> int:\n        return 1\n\n"
            "    def bottom(self) -> int:\n        return 2\n",
            encoding="utf-8",
        )
        sess_a = {
            "session_id": "gemx:10",
            "sprint_id": "SPR-1",
            "chat_scope": "/app/c1",
            "batch_id": "b1",
            "read_set": {rel_p: {"file_sha256": "abc", "updated_at": 5.0}},
            "in_flight_writes": {rel_p},
            "stale_files": set(),
        }
        sess_b = {
            "session_id": "gemx:11",
            "sprint_id": "SPR-1",
            "chat_scope": "/app/c1",
            "batch_id": "b2",
            "read_set": {},
            "in_flight_writes": set(),
            "stale_files": {rel_p},
        }
        sessions = {"gemx:10": sess_a, "gemx:11": sess_b}
        self.assertTrue(
            self.ledger.syncClaims(
                sess_a, {rel_p: [(1, 3)]}, batch_id="b1", sessions=sessions
            )
        )
        self.assertTrue(self.ledger.hasClaims(rel_p))

        reg = tasks.PatchFormatRegistry()
        hit = self.ledger.checkPatchConflicts(
            "gemx:99",
            "OTHER",
            "/app/other",
            set(),
            rel_p,
            abs_p,
            ["@@ replace Demo.top\ndef top(self) -> int:\n    return 9\n"],
            reg,
        )
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0]["kind"], "line_range_conflict")

        miss = self.ledger.checkPatchConflicts(
            "gemx:99",
            "OTHER",
            "/app/other",
            set(),
            rel_p,
            abs_p,
            ["@@ replace Demo.bottom\ndef bottom(self) -> int:\n    return 9\n"],
            reg,
        )
        self.assertEqual(miss, [])

        self.assertTrue(
            self.ledger.syncClaims(
                sess_a, batch_id="b1", batch_status="DONE", sessions=sessions
            )
        )
        self.assertFalse(self.ledger.hasClaims(rel_p))
        self.assertEqual(sess_b["read_set"][rel_p]["file_sha256"], "abc")
        self.assertEqual(sess_b["stale_files"], set())

    def test_commuteDoneScope_oo_and_style(self) -> None:
        """Verify commuteDoneScope, OrwStyleVerifier, and OoGranularityVerifier."""
        lock = threading.RLock()
        sid, scope, done, reads = self.ledger.commuteDoneScope(
            "gemx:none", {}, {}, lock
        )
        self.assertIsNone(sid)
        self.assertIsNone(scope)
        self.assertEqual(done, set())
        self.assertEqual(reads, {})

        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        src_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "SessionClaimLedger.py"
        self.assertEqual(oo.verify_file(src_file), [])
        self.assertEqual(orw.verify_file(src_file), [])
        self.assertEqual(orw.verify_file(Path(__file__).resolve()), [])


if __name__ == "__main__":
    unittest.main()
