"""Unit tests for mxy.tasks.TestOutputStreamMux live streaming and sorted rendering."""

import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # noqa: E402  # TestOutputStreamMux, TestLineFormatter

_SCHED = importlib.import_module("mxy.tasks.TestClassScheduler").TestClassScheduler


def _make_state() -> Dict[str, Any]:
    return {
        "in_err_block": False,
        "err_buf": [],
        "concise_buf": [],
        "lines": [],
        "meta": None,
        "row_count": 0,
        "row_failures": 0,
        "rc": 0,
        "cur_cls": None,
        "pending_cls": None,
        "saw_divider": False,
    }


class TestTestOutputStreamMux(unittest.TestCase):
    """Verifies live chunk flushing, atomic error/class framing, and sorted rendering."""

    def test_emitChunk_flushes(self) -> None:
        """Writes non-empty chunks with flush=True when live and skips empty strings."""
        events: List[str] = []

        class _Sink:
            def write(self, txt: str) -> int:
                events.append(f"W:{txt}")
                return len(txt)

            def flush(self) -> None:
                events.append("F")

        logs: List[str] = []
        tasks.TestOutputStreamMux.emitChunk("", _Sink(), logs, emit_live=True)
        self.assertEqual(events, [])
        tasks.TestOutputStreamMux.emitChunk("row\n", _Sink(), logs, emit_live=True)
        self.assertEqual(events, ["W:row\n", "F"])
        self.assertEqual(logs, ["row\n"])

    def test_emitLine_meta(self) -> None:
        """Strips metadata prefix lines from output and stores parsed JSON stats."""
        st = _make_state()
        emitted: List[str] = []
        tasks.TestOutputStreamMux.emitLine(
            st, '__M__:{"tests":3,"failed":1}', tasks.TestLineFormatter, "__M__:", emitted.append
        )
        self.assertEqual(emitted, [])
        self.assertEqual(st["meta"], {"tests": 3, "failed": 1})

    def test_emitLine_errorBlock(self) -> None:
        """Buffers divider-framed error lines and flushes them as one atomic chunk."""
        st = _make_state()
        emitted: List[str] = []
        rule = tasks.TestLineFormatter.ERROR_RULE
        for ln in (rule, "FAIL: Alpha.broken", "AssertionError: boom", rule):
            tasks.TestOutputStreamMux.emitLine(
                st, ln, tasks.TestLineFormatter, None, emitted.append, sort_classes=False
            )
        self.assertEqual(len(emitted), 1)
        self.assertTrue(emitted[0].startswith(rule + "\nFAIL: Alpha.broken\n"))
        self.assertTrue(emitted[0].endswith(rule + "\n"))

    def test_emitLine_classHeader(self) -> None:
        """Keeps class headers paired atomically with method rows across workers."""
        s0, s1 = _make_state(), _make_state()
        mux_state: Dict[str, Any] = {"last_cls": None}
        emitted: List[str] = []
        r0 = tasks.TestLineFormatter.format_test_row("first", 10, ".").rstrip("\n")
        r1 = tasks.TestLineFormatter.format_test_row("other", 12, ".").rstrip("\n")
        r2 = tasks.TestLineFormatter.format_test_row("second", 14, ".").rstrip("\n")

        for st, ln in ((s0, "Alpha"), (s1, "Beta"), (s0, r0), (s1, r1), (s0, r2)):
            tasks.TestOutputStreamMux.emitLine(
                st, ln, tasks.TestLineFormatter, None, emitted.append,
                sort_classes=False, mux_state=mux_state,
            )
        self.assertEqual(emitted, [f"Alpha\n{r0}\n", f"Beta\n{r1}\n", f"Alpha\n{r2}\n"])

    def test_emitLine_concise(self) -> None:
        """Counts concise methods and keeps failing concise summaries atomic."""
        s_fail, s_pass = _make_state(), _make_state()
        emitted: List[str] = []
        rule = tasks.TestLineFormatter.DIVIDER_RULE
        fail_row = _SCHED.formatConciseClassLine("TestBroken", 2, 3, 1, 0, 12_000)
        pass_row = _SCHED.formatConciseClassLine("TestFast", 4, 4, 0, 0, 800)

        tasks.TestOutputStreamMux.emitLine(
            s_fail, fail_row, tasks.TestLineFormatter, "__M__:", emitted.append
        )
        tasks.TestOutputStreamMux.emitLine(
            s_pass, pass_row, tasks.TestLineFormatter, "__M__:", emitted.append
        )
        for ln in (rule, "FAIL: Broken.case", "AssertionError: bad", rule):
            tasks.TestOutputStreamMux.emitLine(
                s_fail, ln, tasks.TestLineFormatter, "__M__:", emitted.append
            )
        tasks.TestOutputStreamMux.emitLine(
            s_fail, '__M__:{"tests":3,"failed":1}', tasks.TestLineFormatter, "__M__:", emitted.append
        )
        self.assertEqual(s_fail["row_count"], 3)
        self.assertEqual(s_fail["row_failures"], 1)
        self.assertEqual(s_pass["row_count"], 4)
        self.assertEqual(len(emitted), 2)
        self.assertEqual(emitted[0], pass_row + "\n")
        self.assertTrue(emitted[1].startswith(fail_row + "\n" + rule + "\n"))
        self.assertTrue("FAIL: Broken.case" in emitted[1])

    def test_renderSortedGroup_alpha(self) -> None:
        """Sorts buffered verbose and concise worker classes alphabetically."""
        rz = tasks.TestLineFormatter.format_test_row("zeta", 20, ".").rstrip("\n")
        ra = tasks.TestLineFormatter.format_test_row("alpha", 10, ".").rstrip("\n")
        states = [
            {"lines": ["ZetaCls", rz], "rc": 0},
            {"lines": ["AlphaCls", rz, ra], "rc": 0},
        ]
        rendered = tasks.TestOutputStreamMux.renderSortedGroup(states)
        self.assertLess(rendered.index("AlphaCls\n"), rendered.index("ZetaCls\n"))
        alpha_block = rendered.split("AlphaCls\n", 1)[1].split("ZetaCls\n", 1)[0]
        self.assertLess(alpha_block.index("alpha "), alpha_block.index("zeta "))

        rule = tasks.TestLineFormatter.DIVIDER_RULE
        cz = _SCHED.formatConciseClassLine("TestZetaC", 2, 2, 0, 0, 900)
        ca = _SCHED.formatConciseClassLine("TestAlphaC", 1, 2, 1, 0, 1_400)
        c_states = [
            {"lines": [cz], "rc": 0},
            {"lines": [ca, rule, "FAIL: AlphaC.bad", rule], "rc": 1},
        ]
        c_rendered = tasks.TestOutputStreamMux.renderSortedGroup(c_states)
        self.assertLess(c_rendered.index("AlphaC"), c_rendered.index("ZetaC"))
        self.assertTrue("FAIL: AlphaC.bad" in c_rendered)

    def test_multiplexSpecs_live(self) -> None:
        """Streams fast worker rows live before slow workers finish exiting."""
        emitted: List[str] = []

        class _Sink:
            def write(self, txt: str) -> int:
                emitted.append(txt)
                return len(txt)

            def flush(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp).resolve()
            slow_py = "import sys, time\ntime.sleep(0.18)\nsys.stdout.write('Slow.row ... 10 \\u00b5s .\\n')\n"
            fast_py = "import sys\nsys.stdout.write('Fast.row ... 5 \\u00b5s .\\n')\n"
            rcs, _ = tasks.TestOutputStreamMux.multiplexSpecs(
                [
                    ([sys.executable, "-u", "-c", slow_py], cwd, dict(os.environ)),
                    ([sys.executable, "-u", "-c", fast_py], cwd, dict(os.environ)),
                ],
                emit_live=True,
                live_stream=_Sink(),
                sort_classes=False,
            )
            self.assertEqual(rcs, [0, 0])
            self.assertEqual(emitted[0], "Fast.row ... 5 \u00b5s .\n")
            self.assertTrue("Slow.row ... 10 \u00b5s .\n" in emitted)

    def test_multiplexSpecs_sorted(self) -> None:
        """Emits section headers and alphabetically sorted classes when sort_classes=True."""
        r_z = tasks.TestLineFormatter.format_test_row("step_z", 15, ".").rstrip("\n")
        r_a = tasks.TestLineFormatter.format_test_row("step_a", 11, ".").rstrip("\n")
        payload_z = f"Zeta\n{r_z}\n"
        payload_a = f"Alpha\n{r_a}\n"
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp).resolve()
            c_z = f"import sys\nsys.stdout.write({payload_z!r})\n"
            c_a = f"import sys\nsys.stdout.write({payload_a!r})\n"
            logs: List[str] = []
            rcs, _ = tasks.TestOutputStreamMux.multiplexSpecs(
                [
                    ([sys.executable, "-u", "-c", c_z], cwd, dict(os.environ)),
                    ([sys.executable, "-u", "-c", c_a], cwd, dict(os.environ)),
                ],
                log_parts=logs,
                emit_live=False,
                sort_classes=True,
                section_groups=[("=== HDR ===\n", 2)],
            )
            self.assertEqual(rcs, [0, 0])
            joined = "".join(logs)
            self.assertTrue(joined.startswith("=== HDR ===\n"))
            self.assertLess(joined.index("Alpha\n"), joined.index("Zeta\n"))


if __name__ == "__main__":
    unittest.main()
