"""Buffered class-grouped unittest.TestResult with Column-69 microsecond rows."""

import json
import sys
import time
import unittest
from typing import Any, Callable, Dict, List, Optional, Tuple

from mxy.tasks.TestLineFormatter import TestLineFormatter


class StreamTestResult(unittest.TestResult):
    """Collects completed tests per class and flushes sorted Column-69 blocks."""

    def __init__(
        self,
        stream: Optional[Any] = None,
        descriptions: bool = False,
        verbosity: int = 1,
        buffer: bool = True,
        clock_ns: Callable[[], int] = time.perf_counter_ns,
        verbose: Optional[bool] = None,
        concise: Optional[bool] = None,
    ) -> None:
        """Initialize class-buffered TestResult with stream, clock, & mode."""
        self._explicit_run = False
        self._suite_entered = False
        super().__init__(stream, descriptions, verbosity)
        self.stream = stream if stream is not None else sys.stdout
        self.buffer = bool(buffer)
        self._clock_ns = clock_ns
        self.verbose = (
            (int(verbosity) > 1 or TestLineFormatter.is_verbose_enabled())
            if verbose is None
            else bool(verbose)
        )
        self.concise = (not self.verbose) if concise is None else bool(concise)
        self.timings: List[Tuple[str, int]] = []
        self._class_records: Dict[str, List[Dict[str, Any]]] = {}
        self._class_durations_us: Dict[str, int] = {}
        self._in_test = False
        self._current_start_ns = 0
        self._current_outcome: Tuple[str, str, List[Tuple[str, str, str]]] = (
            ".",
            "",
            [],
        )
        self._captured_chunks: List[str] = []

    @property
    def _testRunEntered(self) -> bool:
        return self._suite_entered

    @_testRunEntered.setter
    def _testRunEntered(self, value: bool) -> None:
        was_entered = getattr(self, "_suite_entered", False)
        now_entered = bool(value)
        self._suite_entered = now_entered
        if was_entered and not now_entered and not getattr(self, "_explicit_run", False):
            self.flush()

    @staticmethod
    def _split_test_target(test: Any) -> Tuple[str, str]:
        raw_id = test.id() if hasattr(test, "id") and callable(test.id) else str(test)
        return TestLineFormatter.split_test_id(raw_id)

    @staticmethod
    def _extract_exc_val(err: Any) -> Optional[BaseException]:
        if isinstance(err, tuple) and len(err) > 1 and isinstance(err[1], BaseException):
            return err[1]
        return err if isinstance(err, BaseException) else None

    def _should_buffer_classes(self) -> bool:
        return self._explicit_run or self._suite_entered

    def _drain_stdio_buffers(self) -> None:
        if not self.buffer:
            return
        for buf_attr in ("_stdout_buffer", "_stderr_buffer"):
            buf = getattr(self, buf_attr, None)
            if buf is not None:
                val = buf.getvalue()
                if val:
                    self._captured_chunks.append(val)
                buf.seek(0)
                buf.truncate(0)
        self._mirrorOutput = False

    def _write_and_flush(self, text: str) -> None:
        if not text:
            return
        self.stream.write(text)
        if hasattr(self.stream, "flush"):
            self.stream.flush()

    def _append_class_entry(
        self,
        cls_name: str,
        meth_name: str,
        duration_us: int,
        status: str,
        note: str,
        details: str,
    ) -> None:
        bucket = self._class_records.setdefault(cls_name, [])
        prev_us = self._class_durations_us.get(cls_name, 0)
        self._class_durations_us[cls_name] = prev_us + max(0, int(duration_us))
        bucket.append(
            {
                "method": meth_name,
                "duration_us": duration_us,
                "status": status,
                "note": note,
                "details": details,
            }
        )
        if not self._should_buffer_classes():
            self.flush()

    def startTestRun(self) -> None:
        """Mark explicit suite execution active so classes flush sorted at completion."""
        super().startTestRun()
        self._explicit_run = True

    def stopTestRun(self) -> None:
        """Flush all buffered class blocks in alphabetical ClassName and method order."""
        self._explicit_run = False
        self.flush()
        super().stopTestRun()

    def flush(self) -> None:
        """Emit buffered class blocks sorted by ClassName and method."""
        if not self._class_records:
            return
        chunks = [
            TestLineFormatter.format_class_block(
                cls_name, self._class_records[cls_name], concise=self.concise
            )
            for cls_name in sorted(self._class_records)
        ]
        self._class_records.clear()
        self._write_and_flush("".join(chunks))

    def startTest(self, test: unittest.case.TestCase) -> None:
        """Record start timestamp and activate per-test stdio buffering."""
        self._in_test = True
        self._current_start_ns = self._clock_ns()
        self._current_outcome = (".", "", [])
        self._captured_chunks = []
        super().startTest(test)

    def addSuccess(self, test: unittest.case.TestCase) -> None:
        """Mark the active test as passed without printing docstrings."""
        super().addSuccess(test)
        if self._current_outcome[0] == ".":
            self._current_outcome = (".", "", [])

    def addSkip(self, test: unittest.case.TestCase, reason: str) -> None:
        """Record a skipped test row with compact 's' status."""
        super().addSkip(test, reason)
        self._current_outcome = ("s", "", [])

    def addExpectedFailure(self, test: unittest.case.TestCase, err: Any) -> None:
        """Record an expected failure under 's xfail' status."""
        self._drain_stdio_buffers()
        super().addExpectedFailure(test, err)
        self._mirrorOutput = False
        self._current_outcome = ("s", "xfail", [])

    def addUnexpectedSuccess(self, test: unittest.case.TestCase) -> None:
        """Record an unexpected success under 'F uok' failing outcome."""
        self._drain_stdio_buffers()
        super().addUnexpectedSuccess(test)
        self._mirrorOutput = False
        cls_name, meth_name = self._split_test_target(test)
        label = f"{cls_name}.{meth_name}"
        self._current_outcome = ("F", "uok", [("FAIL", label, "Unexpected success.")])

    def addFailure(self, test: unittest.case.TestCase, err: Any) -> None:
        """Drain buffered stdio and record an enriched FAIL traceback block."""
        self._drain_stdio_buffers()
        super().addFailure(test, err)
        self._mirrorOutput = False
        raw_tb = self.failures[-1][1] if self.failures else self._exc_info_to_string(err, test)
        tb_text = TestLineFormatter.enrich_traceback(raw_tb, self._extract_exc_val(err))
        if self.failures:
            self.failures[-1] = (self.failures[-1][0], tb_text)
        cls_name, meth_name = self._split_test_target(test)
        label = f"{cls_name}.{meth_name}"
        if not self._in_test:
            self.timings.append((label, 0))
            err_blk = TestLineFormatter.format_error_block("FAIL", label, tb_text)
            self._append_class_entry(cls_name, meth_name, 0, "F", "", err_blk)
            return
        blocks = list(self._current_outcome[2])
        blocks.append(("FAIL", label, tb_text))
        self._current_outcome = ("F", self._current_outcome[1], blocks)

    def addError(self, test: unittest.case.TestCase, err: Any) -> None:
        """Drain buffered stdio and record an enriched ERROR traceback block."""
        self._drain_stdio_buffers()
        super().addError(test, err)
        self._mirrorOutput = False
        raw_tb = self.errors[-1][1] if self.errors else self._exc_info_to_string(err, test)
        tb_text = TestLineFormatter.enrich_traceback(raw_tb, self._extract_exc_val(err))
        if self.errors:
            self.errors[-1] = (self.errors[-1][0], tb_text)
        cls_name, meth_name = self._split_test_target(test)
        label = f"{cls_name}.{meth_name}"
        if not self._in_test:
            self.timings.append((label, 0))
            err_blk = TestLineFormatter.format_error_block("ERROR", label, tb_text)
            self._append_class_entry(cls_name, meth_name, 0, "E", "", err_blk)
            return
        blocks = list(self._current_outcome[2])
        blocks.append(("ERROR", label, tb_text))
        self._current_outcome = ("E", self._current_outcome[1], blocks)

    def addSubTest(
        self,
        test: unittest.case.TestCase,
        subtest: unittest.case.TestCase,
        err: Any,
    ) -> None:
        """Capture failing subTest tracebacks into 80-col divider error blocks."""
        if err is not None:
            self._drain_stdio_buffers()
        super().addSubTest(test, subtest, err)
        self._mirrorOutput = False
        if err is None:
            return
        is_fail = issubclass(err[0], test.failureException) if err and err[0] else False
        kind = "FAIL" if is_fail else "ERROR"
        pool = self.failures if is_fail else self.errors
        raw_tb = pool[-1][1] if pool else self._exc_info_to_string(err, subtest)
        tb_text = TestLineFormatter.enrich_traceback(raw_tb, self._extract_exc_val(err))
        if pool:
            pool[-1] = (pool[-1][0], tb_text)
        sub_cls, sub_meth = self._split_test_target(subtest)
        sub_label = f"{sub_cls}.{sub_meth}"
        blocks = list(self._current_outcome[2])
        blocks.append((kind, sub_label, tb_text))
        status = "E" if self._current_outcome[0] == "E" or kind == "ERROR" else "F"
        self._current_outcome = (status, self._current_outcome[1], blocks)

    def stopTest(self, test: unittest.case.TestCase) -> None:
        """Restore stdio, compute microseconds, and buffer the completed method entry."""
        elapsed_ns = max(0, self._clock_ns() - self._current_start_ns)
        duration_us = (elapsed_ns + 500) // 1000
        self._drain_stdio_buffers()
        super().stopTest(test)
        self._in_test = False

        cls_name, meth_name = self._split_test_target(test)
        label = f"{cls_name}.{meth_name}"
        status, note, err_blocks = self._current_outcome
        self.timings.append((label, duration_us))

        is_failing = status in ("F", "E")
        raw_cap = "".join(self._captured_chunks)
        cap_fmt = (
            TestLineFormatter.format_captured_output(raw_cap)
            if raw_cap and (is_failing or self.verbose)
            else ""
        )
        detail_sections: List[str] = []
        if cap_fmt:
            detail_sections.append(cap_fmt.rstrip("\n"))
        for kind, blk_label, tb_text in err_blocks:
            tb_body = tb_text if tb_text else "Test failed without traceback."
            detail_sections.append(f"{kind}: {blk_label}\n{tb_body}")
        details = (
            TestLineFormatter._frame_divider_block("\n".join(detail_sections))
            if detail_sections
            else ""
        )
        self._append_class_entry(cls_name, meth_name, duration_us, status, note, details)

    def to_summary_meta(self, max_timings: int = 10) -> Dict[str, Any]:
        """Build JSON count, slowest-timing, and per-class timing metadata."""
        failed_count = (
            len(self.failures) + len(self.errors) + len(self.unexpectedSuccesses)
        )
        top_timings = sorted(self.timings, key=lambda item: (-item[1], item[0]))[
            : max(1, int(max_timings))
        ]
        return {
            "tests": int(self.testsRun),
            "failed": int(failed_count),
            "skipped": len(self.skipped),
            "timings": [[lbl, int(us)] for lbl, us in top_timings],
            "class_timings": {
                k: int(v) for k, v in sorted(self._class_durations_us.items())
            },
        }

    @classmethod
    def run_suite(
        cls,
        suite: unittest.TestSuite,
        stream: Optional[Any] = None,
        buffer: bool = True,
        meta_prefix: Optional[str] = None,
        verbose: Optional[bool] = None,
        concise: Optional[bool] = None,
    ) -> "StreamTestResult":
        """Execute suite with StreamTestResult and optional JSON summary."""
        out_stream = stream if stream is not None else sys.stdout
        result = cls(
            stream=out_stream, buffer=buffer, verbose=verbose, concise=concise
        )
        result.startTestRun()
        try:
            suite(result)
        finally:
            result.stopTestRun()
        if meta_prefix:
            meta_json = json.dumps(result.to_summary_meta())
            out_stream.write(f"{meta_prefix}{meta_json}\n")
            if hasattr(out_stream, "flush"):
                out_stream.flush()
        return result
