"""Unit tests for mxy.tasks.BridgeSessionAndLeaseRoutes working-set sync, leases, & OO bounds."""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.ArchiveTurnStatusLookup import ArchiveTurnStatusLookup  # noqa: E402
from mxy.tasks.BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeLeaseHandler:
    """Minimal HTTP handler stub recording JSON responses for session/lease route tests."""

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.responses.append((status_code, payload, origin))


class TestBridgeSessionAndLeaseRoutes(unittest.TestCase):
    """Verifies /session-sync, PAUSED downgrade, progressive release, and OO granularity bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_session_sync_paused_downgrade_progressive_release_and_post_dispatch(self) -> None:
        handler = _FakeLeaseHandler(self.paths)
        self.assertTrue(
            BridgeSessionAndLeaseRoutes.handle_post_route(
                handler,
                "/session-sync",
                {
                    "session_id": "gemx:10",
                    "expected_files": ["alpha/lib/a.py", "alpha/lib/b.py"],
                    "status": "RUNNING",
                },
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertEqual(handler.responses[-1][1]["lease_conflicts"], [])

        _, conflict_res = BridgeSessionAndLeaseRoutes.execute_session_sync_request(
            self.paths,
            {"session_id": "gemx:20", "expected_files": ["alpha/lib/a.py"], "status": "RUNNING"},
        )
        self.assertEqual(len(conflict_res["lease_conflicts"]), 1)

        _, paused_res = BridgeSessionAndLeaseRoutes.execute_session_sync_request(
            self.paths,
            {"session_id": "gemx:10", "status": "PAUSED"},
        )
        self.assertEqual(paused_res["lease"]["mode"], "ADVISORY")

        self.assertTrue(
            BridgeSessionAndLeaseRoutes.handle_post_route(
                handler,
                "/release-leases",
                {"session_id": "gemx:10", "files": ["alpha/lib/a.py"]},
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertFalse(handler.responses[-1][1]["removed_session"])

        self.assertTrue(
            BridgeSessionAndLeaseRoutes.handle_post_route(
                handler,
                "/release-leases",
                {"session_id": "gemx:10", "reason": "tab_closed"},
                "https://gemini.google.com",
            )
        )
        self.assertTrue(handler.responses[-1][1]["removed_session"])

    def test_execute_session_sync_archive(self) -> None:
        """Returns O(1) archived_turns and saving_turns on /session-sync scope sync."""
        code_root, root_res = BridgeSessionAndLeaseRoutes.execute_session_sync_request(
            self.paths, {"session_id": "gemx:30", "chat_scope": "/u/0/app"}
        )
        self.assertEqual(code_root, 200)
        self.assertEqual(root_res["archived_turns"], [])
        self.assertEqual(root_res["saving_turns"], [])
        self.assertIsNone(root_res["archive_status"]["chat_id"])

        code_no_qs, no_qs_res = BridgeSessionAndLeaseRoutes.execute_session_sync_request(
            self.paths, {"session_id": "gemx:30", "chat_scope": "/u/0/app/chat18"}
        )
        self.assertEqual(code_no_qs, 200)
        self.assertEqual(no_qs_res["archive_status"]["chat_id"], "chat18")
        self.assertEqual(no_qs_res["archived_turns"], [])

        fake_status = {
            "chat_id": "chat18",
            "archived_turns": [1, 2, 18],
            "saving_turns": [19],
            "archived_count": 3,
        }
        with mock.patch.object(
            ArchiveTurnStatusLookup, "lookupStatus", return_value=fake_status
        ) as patched:
            code_ok, ok_res = BridgeSessionAndLeaseRoutes.execute_session_sync_request(
                self.paths, {"session_id": "gemx:30", "chat_scope": "/u/0/app/chat18"}
            )
        self.assertEqual(code_ok, 200)
        self.assertEqual(ok_res["archived_turns"], [1, 2, 18])
        self.assertEqual(ok_res["saving_turns"], [19])
        self.assertEqual(ok_res["archive_status"], fake_status)
        self.assertEqual(patched.call_count, 1)

    def test_satisfies_oo_granularity_verifier_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeSessionAndLeaseRoutes.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeSessionAndLeaseRoutes.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
