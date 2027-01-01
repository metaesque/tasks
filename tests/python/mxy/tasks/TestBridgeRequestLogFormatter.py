#!/usr/bin/env python3
"""Unit tests for BridgeRequestLogFormatter request-tagged multiplexing."""

from concurrent.futures import ThreadPoolExecutor
import io
import pkgutil
import sys
import threading
import unittest
from pathlib import Path

_TODO_LIB = Path(__file__).resolve().parents[4] / "lib" / "python"
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import mxy.tasks  # noqa: E402

mxy.tasks.__path__ = pkgutil.extend_path(mxy.tasks.__path__, mxy.tasks.__name__)

from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter  # noqa: E402


class TestBridgeRequestLogFormatter(unittest.TestCase):
    """Verifies 52-slot cycling, banners, nesting, and thread multiplexing."""

    def setUp(self) -> None:
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)

    def tearDown(self) -> None:
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)

    def test_slot_for_seq_cycles_52_letters(self) -> None:
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(1), "a")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(26), "z")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(27), "A")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(52), "Z")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(53), "a")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(104), "Z")
        self.assertEqual(BridgeRequestLogFormatter.slot_for_seq(105), "a")
        with self.assertRaises(ValueError):
            BridgeRequestLogFormatter.slot_for_seq(0)

    def test_allocate_slot_monotonic_thread_safe(self) -> None:
        results = []
        lock = threading.Lock()

        def _alloc() -> None:
            pair = BridgeRequestLogFormatter.allocate_slot()
            with lock:
                results.append(pair)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_alloc) for _ in range(60)]
            for fut in futs:
                fut.result()

        seqs = sorted(seq for seq, _ in results)
        self.assertEqual(seqs, list(range(1, 61)))
        by_seq = dict(results)
        self.assertEqual(by_seq[1], "a")
        self.assertEqual(by_seq[52], "Z")
        self.assertEqual(by_seq[53], "a")

    def test_format_banner_start_and_done(self) -> None:
        start_b = BridgeRequestLogFormatter.format_banner(
            "START", 3, "c", "POST /ingest", detail="scope=tab_7"
        )
        self.assertEqual(
            start_b, "[gemclaw-req #3 c START POST /ingest (scope=tab_7)]"
        )
        done_b = BridgeRequestLogFormatter.format_banner(
            "DONE",
            3,
            "c",
            "POST /ingest -> 200",
            detail="written=2",
            duration_sec=0.125,
        )
        self.assertEqual(
            done_b,
            "[gemclaw-req #3 c DONE POST /ingest -> 200 (written=2, 0.12s)]",
        )

    def test_request_scope_prefixes_every_line(self) -> None:
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)
        stream.write("outside-before\n")

        with BridgeRequestLogFormatter.request_scope(
            "POST /probe", detail="cwd=.", stream=stream
        ) as ctx:
            self.assertEqual(ctx["seq"], 1)
            self.assertEqual(ctx["letter"], "a")
            stream.write("chunk1 ")
            stream.write("chunk2\nsecond\r\n\n")
            stream.writelines(["list-a\n", "unterminated-tail"])
            ctx["status"] = "200"
            ctx["done_detail"] = "steps=2"

        stream.write("outside-after\n")
        lines = buf.getvalue().splitlines()
        self.assertEqual(lines[0], "outside-before")
        self.assertEqual(lines[1], "[gemclaw-req #1 a START POST /probe (cwd=.)]")
        self.assertEqual(lines[2], "  a| chunk1 chunk2")
        self.assertEqual(lines[3], "  a| second")
        self.assertEqual(lines[4], "  a| ")
        self.assertEqual(lines[5], "  a| list-a")
        self.assertEqual(lines[6], "  a| unterminated-tail")
        self.assertTrue(
            lines[7].startswith("[gemclaw-req #1 a DONE POST /probe -> 200 (steps=2, ")
        )
        self.assertTrue(lines[7].endswith("s)]"))
        self.assertEqual(lines[8], "outside-after")

    def test_request_scope_nested_inherits_slot(self) -> None:
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)

        with BridgeRequestLogFormatter.request_scope("POST /ingest", stream=stream):
            stream.write("outer-1\n")
            with BridgeRequestLogFormatter.request_scope("run_suite", stream=stream) as sub:
                self.assertTrue(sub["inherited"])
                self.assertEqual(sub["letter"], "a")
                stream.write("inner-test-row\n")
            with BridgeRequestLogFormatter.request_scope(
                "independent_sub", stream=stream, inherit_existing=False
            ) as sub2:
                self.assertFalse(sub2["inherited"])
                self.assertEqual(sub2["letter"], "b")
                stream.write("sub2-row\n")
            stream.write("outer-2\n")

        lines = buf.getvalue().splitlines()
        self.assertEqual(lines[0], "[gemclaw-req #1 a START POST /ingest]")
        self.assertEqual(lines[1], "  a| outer-1")
        self.assertEqual(lines[2], "  a| inner-test-row")
        self.assertEqual(lines[3], "[gemclaw-req #2 b START independent_sub]")
        self.assertEqual(lines[4], "  b| sub2-row")
        self.assertTrue(lines[5].startswith("[gemclaw-req #2 b DONE independent_sub ("))
        self.assertEqual(lines[6], "  a| outer-2")
        self.assertTrue(lines[7].startswith("[gemclaw-req #1 a DONE POST /ingest ("))

    def test_wrap_callable_propagates_to_threads(self) -> None:
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)

        with BridgeRequestLogFormatter.request_scope("POST /run-tests", stream=stream):
            def _shard_worker(idx: int) -> int:
                stream.write(f"shard-{idx}-partA ")
                stream.write(f"partB\nshard-{idx}-tail")
                return idx

            wrapped_fn = BridgeRequestLogFormatter.wrap_callable(_shard_worker)
            with ThreadPoolExecutor(max_workers=3) as pool:
                outs = list(pool.map(wrapped_fn, [1, 2, 3]))
            self.assertEqual(outs, [1, 2, 3])

        lines = buf.getvalue().splitlines()
        self.assertEqual(lines[0], "[gemclaw-req #1 a START POST /run-tests]")
        self.assertTrue(lines[-1].startswith("[gemclaw-req #1 a DONE POST /run-tests ("))
        body = lines[1 : -1]
        self.assertEqual(len(body), 6)
        for ln in body:
            self.assertTrue(ln.startswith("  a| "), msg=f"Missing a| prefix: {ln!r}")
            self.assertFalse(ln.startswith("  a|   a| "))

    def test_flow_concurrent_tabs_no_interleave(self) -> None:
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)
        barrier = threading.Barrier(4)

        def _tab_worker(tab_idx: int) -> str:
            with BridgeRequestLogFormatter.request_scope(
                f"POST /tab-{tab_idx}", stream=stream, inherit_existing=False
            ) as ctx:
                barrier.wait(timeout=5.0)
                for n in range(15):
                    stream.write(f"tab={tab_idx} ")
                    stream.write(f"item={n} ")
                    stream.write("complete\n")
                return str(ctx["letter"])

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_tab_worker, i) for i in range(4)]
            letters = sorted(f.result() for f in futs)

        self.assertEqual(letters, ["a", "b", "c", "d"])
        lines = buf.getvalue().splitlines()
        prefixed = [ln for ln in lines if not ln.startswith("[gemclaw-req #")]
        self.assertEqual(len(prefixed), 60)
        for ln in prefixed:
            self.assertRegex(ln, r"^  [abcd]\| tab=[0-3] item=\d+ complete$")

    def test_begin_scope_cross_thread_end_scope(self) -> None:
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)
        ctx = BridgeRequestLogFormatter.begin_scope(
            "REPL :run #1", stream=stream, bind_context=False
        )
        self.assertIsNone(BridgeRequestLogFormatter.get_active_context())

        def _bg_exec() -> None:
            try:
                stream.write("exec line 1\nexec line 2")
            finally:
                BridgeRequestLogFormatter.end_scope(ctx, status="exit=0")

        t = threading.Thread(
            target=BridgeRequestLogFormatter.wrap_callable(_bg_exec, ctx=ctx)
        )
        t.start()
        t.join(timeout=5.0)

        lines = buf.getvalue().splitlines()
        self.assertEqual(lines[0], "[gemclaw-req #1 a START REPL :run #1]")
        self.assertEqual(lines[1], "  a| exec line 1")
        self.assertEqual(lines[2], "  a| exec line 2")
        self.assertTrue(
            lines[3].startswith("[gemclaw-req #1 a DONE REPL :run #1 -> exit=0 (")
        )
        self.assertIsNone(BridgeRequestLogFormatter.end_scope(ctx, status="dup"))

    def test_install_stdout_idempotent_restore(self) -> None:
        orig = sys.stdout
        w1 = BridgeRequestLogFormatter.install_stdout()
        w2 = BridgeRequestLogFormatter.install_stdout()
        self.assertIs(w1, w2)
        self.assertIs(w1.raw_stream, orig)
        self.assertEqual(w1.encoding, getattr(orig, "encoding", None))
        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        self.assertIs(sys.stdout, orig)

    def test_begin_scope_silent(self) -> None:
        """Suppresses START and DONE banners when emit_banners=False while keeping a..Z| tags."""
        buf = io.StringIO()
        stream = BridgeRequestLogFormatter.install_stdout(buf)
        with BridgeRequestLogFormatter.request_scope(
            "POST /composer-queue", detail="scope=local", stream=stream, emit_banners=False
        ) as ctx:
            self.assertFalse(ctx["emit_banners"])
            stream.write("active line\npartial-tail")

        lines = buf.getvalue().splitlines()
        self.assertEqual(lines, ["  a| active line", "  a| partial-tail"])
        self.assertFalse(any(ln.startswith("[gemclaw-req #") for ln in lines))

    def test_is_idle_queue_request(self) -> None:
        """Classifies idle peek and empty-claim polls vs active or error queue requests."""
        fn = BridgeRequestLogFormatter.is_idle_queue_request
        self.assertFalse(fn("/ingest", {"action": "peek"}))
        self.assertTrue(fn("/composer-queue", {"action": "peek"}))
        self.assertTrue(fn("/composer-queue", {"action": "claim"}))
        self.assertTrue(fn("/exec-queue", {}))
        self.assertTrue(fn("/exec-queue", {"action": "peek"}))
        self.assertFalse(fn("/composer-queue", {"action": "enqueue"}))
        self.assertFalse(fn("/exec-queue", {"action": "run"}))
        self.assertTrue(fn("/composer-queue", {"action": "claim"}, 200, {"ok": True, "item": None}))
        self.assertFalse(fn("/composer-queue", {"action": "claim"}, 200, {"ok": True, "item": {"id": 1}}))
        self.assertFalse(fn("/exec-queue", {"action": "claim"}, 403, {"ok": False}))
        self.assertFalse(fn("/composer-queue", {"action": "peek"}, 500, {"ok": False}))


if __name__ == "__main__":
    unittest.main()
