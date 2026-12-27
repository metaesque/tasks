"""Unit tests for mxy.tasks.ArchiveTurnStatusLookup O(1) archived-turn lookups."""

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # noqa: E402  # ArchiveTurnStatusLookup, OoGranularityVerifier, WorkspacePaths


class _FakeMirrorStore:
    """Minimal ChatMirrorStore double returning O(1) archived turn numbers."""

    def __init__(self, paths: Any, account: str = "") -> None:
        self.paths = paths
        self.account = account

    def archivedTurnNums(self, chat_id: str) -> List[int]:
        if chat_id.lower() == "chat18":
            return [1, 2, 18]
        return []

    def hudTurnStatus(self, chat_id: str, expected_total: int = 0) -> Dict[str, Any]:
        archived = self.archivedTurnNums(chat_id)
        missing = [i for i in range(1, expected_total + 1) if i not in archived]
        return {
            "badge": f"T{len(archived)}/{expected_total}",
            "missing_turns": missing,
        }


class _FakeQsPaths:
    """Minimal QsWorkspacePaths double anchored to projects_root."""

    def __init__(self, projects_root: Path) -> None:
        self.projects_root = projects_root


class _FakeArchiveCls:
    """Minimal GeminiChatArchiveService double holding pending turns."""

    _TURN_QUEUE_COND = threading.Condition(threading.Lock())
    _PENDING_TURNS: Dict[Any, Dict[str, Any]] = {}


class TestArchiveTurnStatusLookup(unittest.TestCase):
    """Single-SUT tests for ArchiveTurnStatusLookup."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        _FakeArchiveCls._PENDING_TURNS.clear()

    def tearDown(self) -> None:
        _FakeArchiveCls._PENDING_TURNS.clear()
        self.tmp.cleanup()

    def test_extractChatId_scopes(self) -> None:
        """Extracts chat_id from /app/, /u/N/app/, URLs, and rejects root or escapes."""
        fn = tasks.ArchiveTurnStatusLookup.extractChatId
        self.assertEqual(fn("/app/abc123"), "abc123")
        self.assertEqual(fn("/u/2/app/chat_99"), "chat_99")
        self.assertEqual(fn("https://gemini.google.com/u/0/app/deadbeef?foo=1#t2"), "deadbeef")
        self.assertEqual(fn("bare_id_1"), "bare_id_1")
        self.assertIsNone(fn("/app"))
        self.assertIsNone(fn("/u/0/app/"))
        self.assertIsNone(fn("../escape"))
        self.assertIsNone(fn(""))

    def test_pendingSavingTurns_queue(self) -> None:
        """Extracts sorted positive saving turns for the matching workspace and chat."""
        rk = str(self.root.resolve())
        _FakeArchiveCls._PENDING_TURNS[(rk, "wade", "chat18", "turn:19")] = {
            "ord_kind": 0, "ord_idx": 19,
        }
        _FakeArchiveCls._PENDING_TURNS[(rk, "wade", "chat18", "turn:5")] = {
            "ord_kind": 0, "ord_idx": 5,
        }
        _FakeArchiveCls._PENDING_TURNS[(rk, "wade", "other", "turn:2")] = {
            "ord_kind": 0, "ord_idx": 2,
        }
        saving = tasks.ArchiveTurnStatusLookup.pendingSavingTurns(
            self.paths, "CHAT18", archive_cls=_FakeArchiveCls
        )
        self.assertEqual(saving, [5, 19])

    def test_lookupStatus_mirrors(self) -> None:
        """Returns archived_turns, saving_turns, and graceful empty fallback without qs."""
        rk = str(self.root.resolve())
        _FakeArchiveCls._PENDING_TURNS[(rk, "wade", "chat18", "turn:19")] = {
            "ord_kind": 0, "ord_idx": 19,
        }
        fake_loader = lambda _r: {
            "GeminiChatMirrorStore": _FakeMirrorStore,
            "QsWorkspacePaths": _FakeQsPaths,
        }
        res = tasks.ArchiveTurnStatusLookup.lookupStatus(
            self.paths,
            chat_scope="/u/0/app/chat18",
            qs_loader=fake_loader,
            archive_cls=_FakeArchiveCls,
        )
        self.assertEqual(res["chat_id"], "chat18")
        self.assertEqual(res["archived_turns"], [1, 2, 18])
        self.assertEqual(res["saving_turns"], [19])
        self.assertEqual(res["archived_count"], 3)

        no_qs = tasks.ArchiveTurnStatusLookup.lookupStatus(
            self.paths,
            chat_scope="/app/chat18",
            qs_loader=lambda _r: None,
            archive_cls=_FakeArchiveCls,
        )
        self.assertEqual(no_qs["archived_turns"], [])
        self.assertEqual(no_qs["saving_turns"], [19])

        root_res = tasks.ArchiveTurnStatusLookup.lookupStatus(
            self.paths, chat_scope="/u/0/app", qs_loader=fake_loader, archive_cls=_FakeArchiveCls
        )
        self.assertIsNone(root_res["chat_id"])
        self.assertEqual(root_res["archived_turns"], [])

    def test_lookupStatus_expected(self) -> None:
        """Forwards expected_total to hudTurnStatus when requested."""
        fake_loader = lambda _r: {
            "GeminiChatMirrorStore": _FakeMirrorStore,
            "QsWorkspacePaths": _FakeQsPaths,
        }
        res = tasks.ArchiveTurnStatusLookup.lookupStatus(
            self.paths,
            chat_id="chat18",
            expected_total=4,
            qs_loader=fake_loader,
            archive_cls=_FakeArchiveCls,
        )
        self.assertEqual(res["badge"], "T3/4")
        self.assertEqual(res["missing_turns"], [3, 4])

    def test_enrichResponse_merges(self) -> None:
        """Attaches sorted archived_turns and saving_turns onto an archive response."""
        class _FakeSvc(_FakeArchiveCls):
            def __init__(self, paths: Any) -> None:
                self.paths = paths
                self._qs = {"GeminiChatMirrorStore": _FakeMirrorStore}
                self.qs_paths = _FakeQsPaths(paths.projects_root)

        svc = _FakeSvc(self.paths)
        out = tasks.ArchiveTurnStatusLookup.enrichResponse(
            svc, {"ok": True}, "chat18", account="wade", pending_turn=20
        )
        self.assertEqual(out["archived_turns"], [1, 2, 18])
        self.assertEqual(out["saving_turns"], [20])
        self.assertEqual(out["archived_count"], 3)

    def test_oo_bounds(self) -> None:
        """Verifies ArchiveTurnStatusLookup satisfies OoGranularityVerifier bounds."""
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ArchiveTurnStatusLookup.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/ArchiveTurnStatusLookup.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
