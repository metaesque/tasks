"""Unit tests for mxy.tasks.ArchiveRefreshQueue coalescing background worker."""

import importlib
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402  # OoGranularityVerifier, OrwStyleVerifier

_QUEUE = importlib.import_module("mxy.tasks.ArchiveRefreshQueue").ArchiveRefreshQueue


class TestArchiveRefreshQueue(unittest.TestCase):
    """Verify single-flight coalescing, flush timeouts, error recovery, and defaults."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.prev_fn = _QUEUE.setRefreshFn(None)
        _QUEUE.flush(timeout_sec=5.0)
        _QUEUE.resetState()

    def tearDown(self) -> None:
        _QUEUE.flush(timeout_sec=5.0)
        _QUEUE.setRefreshFn(self.prev_fn)
        self.tmp.cleanup()

    def _stub_service(self) -> Any:
        """Build minimal service stub carrying paths.projects_root and a chat lock."""
        lock = threading.RLock()
        return SimpleNamespace(
            paths=SimpleNamespace(projects_root=self.root),
            get_chat_lock=lambda _cid: lock,
        )

    def test_enqueue_coalesce(self) -> None:
        """Coalesces repeated refreshes for the same chat_id latest-wins off caller."""
        gate = threading.Event()
        first_started = threading.Event()
        seen_runs: List[Dict[str, Any]] = []

        def fake_refresh(item: Dict[str, Any]) -> None:
            if item["chat_id"] == "seed_blocker":
                first_started.set()
                gate.wait(timeout=5.0)
            seen_runs.append(item)

        _QUEUE.setRefreshFn(fake_refresh)
        svc = self._stub_service()
        self.assertTrue(_QUEUE.enqueue(svc, "seed_blocker", "wade", {"rev": 0}))
        self.assertTrue(first_started.wait(timeout=3.0))

        t0 = time.monotonic()
        for rev in range(1, 16):
            self.assertTrue(_QUEUE.enqueue(svc, "dup_chat", "wade", {"rev": rev}))
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertTrue(_QUEUE.hasPending(chat_id="dup_chat", projects_root=self.root))
        self.assertEqual(_QUEUE.pendingCount(projects_root=self.root), 2)

        gate.set()
        self.assertTrue(_QUEUE.flush(chat_id="dup_chat", projects_root=self.root, timeout_sec=5.0))
        self.assertFalse(_QUEUE.hasPending(projects_root=self.root))

        dup_runs = [r for r in seen_runs if r["chat_id"] == "dup_chat"]
        self.assertEqual(len(dup_runs), 1)
        self.assertEqual(dup_runs[0]["norm_body"]["rev"], 15)

    def test_flush_timeout(self) -> None:
        """Returns False when a blocked refresh exceeds timeout_sec, then settles cleanly."""
        gate = threading.Event()
        entered = threading.Event()

        def slow_refresh(_item: Dict[str, Any]) -> None:
            entered.set()
            gate.wait(timeout=5.0)

        _QUEUE.setRefreshFn(slow_refresh)
        svc = self._stub_service()
        _QUEUE.enqueue(svc, "slow_chat", "wade", {"rev": 1})
        self.assertTrue(entered.wait(timeout=3.0))
        self.assertFalse(_QUEUE.flush(chat_id="slow_chat", projects_root=self.root, timeout_sec=0.06))
        gate.set()
        self.assertTrue(_QUEUE.flush(chat_id="slow_chat", projects_root=self.root, timeout_sec=5.0))

    def test_setRefreshFn_error(self) -> None:
        """Continues draining subsequent chats when one refresh raises an exception."""
        ran: List[str] = []

        def flaky_refresh(item: Dict[str, Any]) -> None:
            ran.append(item["chat_id"])
            if item["chat_id"] == "bad_chat":
                raise RuntimeError("boom")

        _QUEUE.setRefreshFn(flaky_refresh)
        svc = self._stub_service()
        _QUEUE.enqueue(svc, "bad_chat", "wade", {})
        _QUEUE.enqueue(svc, "good_chat", "wade", {})
        self.assertTrue(_QUEUE.flush(projects_root=self.root, timeout_sec=5.0))
        self.assertEqual(sorted(ran), ["bad_chat", "good_chat"])

    def test_flow_default_refresh(self) -> None:
        """Runs Tier-2 archive_chat, HeaderCache load, and bundle_chat_digest under lock."""
        calls: List[str] = []
        lock = threading.RLock()

        class _FakeStore:
            def __init__(self, paths: Any, account: str) -> None:
                self.paths, self.account = paths, account

            def archive_chat(self, body: Dict[str, Any], sync_intermediary: bool = True) -> Dict[str, Any]:
                calls.append(f"store:{self.account}:{sync_intermediary}:{body.get('chat_id')}")
                return {"chat_id": body.get("chat_id")}

        class _FakeHeaders:
            @classmethod
            def load_headers(cls, _paths: Any, accounts: List[str], dedup_cross_account: bool = True) -> List[Any]:
                calls.append(f"headers:{','.join(accounts)}:{dedup_cross_account}")
                return []

        svc = SimpleNamespace(
            paths=SimpleNamespace(projects_root=self.root),
            qs_paths=object(),
            _qs={"GeminiChatMirrorStore": _FakeStore, "ChatCatalogHeaderCache": _FakeHeaders},
            get_chat_lock=lambda _cid: lock,
            bundle_chat_digest=lambda cid, account="", _skip_flush=False: calls.append(
                f"bundle:{cid}:{account}:{_skip_flush}"
            ),
        )
        self.assertFalse(_QUEUE.enqueue(svc, "", "wade", {}))
        self.assertTrue(_QUEUE.enqueue(svc, "c_42", "wade", {"chat_id": "c_42"}))
        self.assertTrue(_QUEUE.flush(chat_id="c_42", projects_root=self.root, timeout_sec=5.0))
        self.assertEqual(
            calls,
            ["store:wade:True:c_42", "headers:wade:True", "bundle:c_42:wade:True"],
        )

    def test_flow_verifiers_clean(self) -> None:
        """Verifies ArchiveRefreshQueue passes OoGranularityVerifier and OrwStyleVerifier."""
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ArchiveRefreshQueue.py"
        tst_p = Path(__file__).resolve()
        self.assertEqual(tasks.OoGranularityVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(mod_p), [])
        self.assertEqual(tasks.OrwStyleVerifier(PROJECTS_ROOT).verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
