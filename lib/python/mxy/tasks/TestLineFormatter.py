"""Formats class-grouped Column-69 microsecond test rows, 80-col dividers, and banners."""

import os
import re
import subprocess
from typing import Any, List, Mapping, Optional, Sequence, Set, Tuple

from .TestClassScheduler import TestClassScheduler


class TestLineFormatter:
    """Renders alphabetical class blocks, Column-69 rows, 80-col dividers, and banners."""

    MAX_ROW_COLS = 80
    INDENT_COLS = 2
    METHOD_COL_WIDTH = 55
    MAX_PASSING_LABEL_CHARS = 55
    US_COL_WIDTH = 7
    MAX_DISPLAY_US = 9_999_999
    STATUS_COL_WIDTH = 10
    SLOW_TEST_THRESHOLD_US = 250_000
    MAX_HOTSPOTS = 5
    RULE_DASH_COUNT = 80
    DIVIDER_RULE = "-" * RULE_DASH_COUNT
    ERROR_RULE = DIVIDER_RULE
    ENV_TEST_VERBOSE = "WMC_TEST_VERBOSE"

    _TRUTHY_VERBOSE = frozenset({"1", "true", "yes", "on"})
    _WMC_PKG_PREFIX_RE = re.compile(
        r"^(?:tests\.(?:python|javascript)\.)?mxy\.[A-Za-z0-9_.-]+\."
    )
    _HOLDER_ID_RE = re.compile(r"^([A-Za-z0-9_]+)\s+\(([^)]+)\)$")
    _TEST_CLASS_PREFIX_RE = re.compile(r"^Test(?=[A-Z0-9_])")
    _TEST_METHOD_PREFIX_RE = re.compile(r"^test_(?=[A-Za-z0-9_])")
    _CLASS_HEADER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
    _COL69_ROW_RE = re.compile(r"^  .{55} \.\.\. [\d ]{7} ([\.FEs])(?: .*)?\s*$")
    _LEGACY_PASS_ROW_RE = re.compile(r"^.+ \.\.\. \d+ \u00b5s (?:\.|s|x)\s*$")

    MAX_DIAGNOSTIC_LINE_CHARS = 600
    TRUNCATE_HEAD_CHARS = 360
    TRUNCATE_TAIL_CHARS = 160
    MAX_ERROR_BLOCK_BYTES = 6000
    _MAX_BLOCK_CANDIDATES = 180
    _TB_FRAME_RE = re.compile(
        r'^\s*(?:[A-Za-z]\|\s*)?(?:File "[^"]+", line \d+|at\s+\S)'
        r"|(?:^|[\s(])(?:file://)?[A-Za-z0-9_./%-]+"
        r"\.(?:py|m?js|cjs|ts|tsx|jsx):\d+"
    )
    _EXC_ANCHOR_RE = re.compile(
        r"^\s*(?:Traceback \(most recent call last\):|"
        r"\[CalledProcessError (?:stderr|stdout)\]|"
        r"[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Exit|Failure)\b)"
    )

    @classmethod
    def _truncate_line(cls, raw_line: str) -> str:
        """Middle-truncate any diagnostic line exceeding 600 characters."""
        text = str(raw_line or "")
        if len(text) <= cls.MAX_DIAGNOSTIC_LINE_CHARS:
            return text
        keep = cls.TRUNCATE_HEAD_CHARS + cls.TRUNCATE_TAIL_CHARS
        omitted = len(text) - keep
        head = text[ : cls.TRUNCATE_HEAD_CHARS]
        tail = text[len(text) - cls.TRUNCATE_TAIL_CHARS : ]
        return f"{head} ... [TRUNCATED {omitted} CHARS] ... {tail}"

    @classmethod
    def _prioritize_block_indices(cls, lines: Sequence[str]) -> List[int]:
        """Order line indices so headers and workspace frames survive byte caps."""
        total = len(lines)
        if total == 0:
            return []
        fail_idx = 0
        for idx, ln in enumerate(lines):
            if ln.startswith(("FAIL: ", "ERROR: ")):
                fail_idx = idx
                break

        frame_idxs: List[int] = []
        exc_idxs: List[int] = []
        for idx in range(fail_idx, total):
            ln = lines[idx]
            if cls._TB_FRAME_RE.search(ln):
                frame_idxs.append(idx)
            elif cls._EXC_ANCHOR_RE.search(ln):
                exc_idxs.append(idx)

        last_nonempty = total - 1
        for idx in range(total - 1, -1, -1):
            if lines[idx].strip():
                last_nonempty = idx
                break

        ordered: List[int] = []
        seen: Set[int] = set()

        def _push(cand: int) -> None:
            if 0 <= cand < total and cand not in seen:
                seen.add(cand)
                ordered.append(cand)

        _push(fail_idx)
        if fail_idx + 1 < total:
            _push(fail_idx + 1)
        if frame_idxs and frame_idxs[0] - 1 > fail_idx:
            _push(frame_idxs[0] - 1)
        if len(frame_idxs) <= 24:
            for idx in reversed(frame_idxs):
                _push(idx)
        else:
            for idx in reversed(frame_idxs[-16 : ]):
                _push(idx)
            for idx in frame_idxs[ : 8]:
                _push(idx)
        _push(last_nonempty)
        for idx in reversed(exc_idxs):
            _push(idx)
        for f_idx in reversed(frame_idxs[-8 : ]):
            if lines[f_idx].lstrip().startswith('File "'):
                _push(f_idx + 1)
        for idx in range(total - 1, max(fail_idx, total - 61), -1):
            _push(idx)
        for idx in range(fail_idx + 1, min(total, fail_idx + 31)):
            _push(idx)
        for idx in range(fail_idx - 1, max(-1, fail_idx - 31), -1):
            _push(idx)
        for idx in range(0, min(fail_idx, 10)):
            _push(idx)
        return ordered[ : cls._MAX_BLOCK_CANDIDATES]

    @staticmethod
    def _render_selected_lines(
        lines: Sequence[str], selected: Set[int]
    ) -> str:
        """Render selected line indices in order with gap truncation markers."""
        if not selected:
            return ""
        out: List[str] = []
        prev = -1
        for idx in sorted(selected):
            gap = idx - prev - 1
            if gap > 0:
                noun = "LINE" if gap == 1 else "LINES"
                out.append(f"... [TRUNCATED {gap} {noun}] ...")
            out.append(lines[idx])
            prev = idx
        tail_gap = len(lines) - 1 - prev
        if tail_gap > 0:
            noun = "LINE" if tail_gap == 1 else "LINES"
            out.append(f"... [TRUNCATED {tail_gap} {noun}] ...")
        return "\n".join(out)

    @classmethod
    def _bound_divider_body(
        cls, raw_body: str, max_block_bytes: int = MAX_ERROR_BLOCK_BYTES
    ) -> str:
        """Truncate lines > 600 chars and bound body bytes for 80-col framing."""
        frame_overhead = (len(cls.DIVIDER_RULE) * 2) + 3
        max_body_bytes = max(256, int(max_block_bytes) - frame_overhead)
        trunc_lines = [cls._truncate_line(ln) for ln in raw_body.split("\n")]
        joined = "\n".join(trunc_lines)
        if len(joined.encode("utf-8")) <= max_body_bytes:
            return joined

        selected: Set[int] = set()
        for idx in cls._prioritize_block_indices(trunc_lines):
            selected.add(idx)
            rendered = cls._render_selected_lines(trunc_lines, selected)
            if len(rendered.encode("utf-8")) > max_body_bytes:
                selected.remove(idx)
        if not selected:
            raw_first = (trunc_lines[0] if trunc_lines else "").encode("utf-8")
            return raw_first[ : max_body_bytes].decode("utf-8", errors="ignore")
        return cls._render_selected_lines(trunc_lines, selected)

    @classmethod
    def is_verbose_enabled(cls, environ: Optional[Mapping[str, str]] = None) -> bool:
        """Return True when WMC_TEST_VERBOSE enables passing stdout capture."""
        env = environ if environ is not None else os.environ
        raw = str(env.get(cls.ENV_TEST_VERBOSE) or "").strip().lower()
        return raw in cls._TRUTHY_VERBOSE

    @classmethod
    def middle_elide(cls, label: str, max_chars: int = METHOD_COL_WIDTH) -> str:
        """Middle-elide label to at most max_chars characters using three dots."""
        text = str(label or "")
        cap = max(8, int(max_chars))
        if len(text) <= cap:
            return text
        keep = cap - 3
        head_len = (keep + 1) // 2
        tail_len = keep // 2
        return f"{text[ : head_len]}...{text[len(text) - tail_len : ]}"

    @classmethod
    def normalize_class_name(cls, raw_class: str) -> str:
        """Strip mxy.{proj}. package prefixes and leading Test* class prefixes."""
        clean = cls._WMC_PKG_PREFIX_RE.sub("", str(raw_class or "").strip()).lstrip("_")
        if not clean:
            return "TestSuite"
        stripped = cls._TEST_CLASS_PREFIX_RE.sub("", clean)
        return stripped or clean

    @classmethod
    def normalize_method_name(cls, raw_method: str, class_name: str = "") -> str:
        """Strip redundant class prefixes and leading test_* method prefixes."""
        text = cls._WMC_PKG_PREFIX_RE.sub("", str(raw_method or "").strip())
        if not text:
            return "case"
        if class_name:
            prefixes = (
                f"Test{class_name}.",
                f"{class_name}.",
                f"Test{class_name} ",
                f"{class_name} ",
            )
            for pref in prefixes:
                if text.startswith(pref) and len(text) > len(pref):
                    text = text[len(pref) : ].strip()
                    break
        stripped = cls._TEST_METHOD_PREFIX_RE.sub("", text)
        return stripped or text

    @classmethod
    def split_test_id(cls, raw_id: str) -> Tuple[str, str]:
        """Split a dotted unittest test.id() or holder label into (ClassName, method)."""
        text = str(raw_id or "").strip()
        if not text:
            return ("TestSuite", "case")

        m_holder = cls._HOLDER_ID_RE.match(text)
        if m_holder:
            hook_name = m_holder.group(1).strip()
            target_parts = m_holder.group(2).strip().split(".")
            cls_tok = target_parts[-1] if target_parts else "TestSuite"
            return (cls.normalize_class_name(cls_tok), hook_name)

        subtest_suffix = ""
        paren_idx = text.find(" (")
        if paren_idx != -1 and text.endswith(")"):
            subtest_suffix = text[paren_idx : ]
            text = text[ : paren_idx].strip()

        parts = [p for p in text.split(".") if p]
        if len(parts) >= 2:
            raw_cls, raw_meth = parts[-2], parts[-1]
            if raw_cls == "_FailedTest":
                cls_name = cls.normalize_class_name(raw_meth)
                return (cls_name, f"import_error{subtest_suffix}")
            cls_name = cls.normalize_class_name(raw_cls)
            meth_name = cls.normalize_method_name(raw_meth, cls_name)
            return (cls_name, f"{meth_name}{subtest_suffix}")

        return ("TestSuite", f"{cls.normalize_method_name(parts[0])}{subtest_suffix}")

    @classmethod
    def format_test_id(cls, raw_id: str) -> str:
        """Convert a dotted unittest test.id() or holder label to Class.method."""
        text = str(raw_id or "").strip()
        if not text:
            return "TestSuite.case"
        if "." not in text and not cls._HOLDER_ID_RE.match(text):
            subtest_suffix = ""
            paren_idx = text.find(" (")
            if paren_idx != -1 and text.endswith(")"):
                subtest_suffix = text[paren_idx : ]
                text = text[ : paren_idx].strip()
            return f"{cls.normalize_method_name(text)}{subtest_suffix}"
        cls_name, meth_name = cls.split_test_id(raw_id)
        return f"{cls_name}.{meth_name}"

    @classmethod
    def _normalize_status_field(cls, status: str = ".", note: str = "") -> str:
        """Normalize outcome token into <= 10-char status/notes starting with ./F/E/s."""
        raw = str(status or ".").strip() or "."
        extra = str(note or "").strip()
        upper = raw.upper()
        if upper in ("FAIL", "F"):
            lead = "F"
        elif upper in ("ERROR", "E"):
            lead = "E"
        elif upper in ("SKIP", "S"):
            lead = "s"
        elif raw == "u":
            lead = "F"
            extra = extra or "uok"
        elif raw == "x":
            lead = "s"
            extra = extra or "xfail"
        elif upper == "PASS" or raw == ".":
            lead = "."
        elif raw[0] in (".", "F", "E", "s"):
            lead = raw[0]
            tail = raw[1 : ].strip()
            extra = f"{tail} {extra}".strip() if tail else extra
        else:
            lead = "E"
        combined = f"{lead} {extra}" if extra else lead
        return combined[ : cls.STATUS_COL_WIDTH].rstrip()

    @classmethod
    def format_test_row(
        cls,
        label: str,
        duration_us: int,
        status: str = ".",
        elide: Optional[bool] = None,
        note: str = "",
    ) -> str:
        """Render one Column-69 method row with 55-char method and 7-digit microseconds."""
        _ = elide
        raw_name = str(label or "case").strip() or "case"
        clean_meth = cls._TEST_METHOD_PREFIX_RE.sub("", raw_name) or raw_name
        meth_col = f"{cls.middle_elide(clean_meth, cls.METHOD_COL_WIDTH):<{cls.METHOD_COL_WIDTH}}"
        us_clamped = min(cls.MAX_DISPLAY_US, max(0, int(duration_us)))
        us_col = f"{us_clamped:>{cls.US_COL_WIDTH}d}"
        status_col = cls._normalize_status_field(status, note=note)
        return f"  {meth_col} ... {us_col} {status_col}"

    @classmethod
    def format_captured_output(cls, raw_output: str) -> str:
        """Prefix captured test stdout/stderr lines with ' |' for note/failure blocks."""
        norm = str(raw_output or "").replace("\r\n", "\n").replace("\r", "\n")
        if not norm:
            return ""
        lines = norm.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        if not lines:
            return ""
        return "".join(
            f"{cls._truncate_line(' | ' + ln)}\n" if ln else " |\n"
            for ln in lines
        )

    @classmethod
    def _frame_divider_block(cls, body_text: str) -> str:
        """Wrap bounded diagnostic lines inside 80-column '-' dividers."""
        clean = (
            str(body_text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        )
        if not clean:
            return ""
        lead = f"{cls.DIVIDER_RULE}\n"
        tail = f"\n{cls.DIVIDER_RULE}"
        if clean.startswith(lead) and clean.endswith(tail):
            clean = clean[len(lead) : len(clean) - len(tail)].strip("\n")
            if not clean:
                return ""
        bounded = cls._bound_divider_body(clean, cls.MAX_ERROR_BLOCK_BYTES)
        return f"{cls.DIVIDER_RULE}\n{bounded}\n{cls.DIVIDER_RULE}\n"

    @staticmethod
    def _coerce_stream_text(raw_stream: Any) -> str:
        """Decode bytes or str subprocess stream output into clean LF text."""
        if raw_stream is None:
            return ""
        if isinstance(raw_stream, (bytes, bytearray)):
            decoded = bytes(raw_stream).decode("utf-8", errors="replace")
        else:
            decoded = str(raw_stream)
        return decoded.replace("\r\n", "\n").replace("\r", "\n").strip()

    @classmethod
    def extract_subprocess_output(cls, exc: Optional[BaseException]) -> str:
        """Extract non-empty CalledProcessError stderr and stdout from exc chain."""
        cur: Optional[BaseException] = exc
        seen: Set[int] = set()
        sections: List[str] = []
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            if isinstance(cur, subprocess.CalledProcessError):
                err_txt = cls._coerce_stream_text(getattr(cur, "stderr", None))
                out_txt = cls._coerce_stream_text(getattr(cur, "stdout", None))
                if err_txt:
                    sections.append(f"[CalledProcessError stderr]\n{err_txt}")
                if out_txt:
                    sections.append(f"[CalledProcessError stdout]\n{out_txt}")
            nxt = getattr(cur, "__cause__", None)
            if nxt is None:
                nxt = getattr(cur, "__context__", None)
            cur = nxt
        return "\n".join(sections)

    @classmethod
    def enrich_traceback(
        cls, traceback_text: str, exc: Optional[BaseException] = None
    ) -> str:
        """Append non-empty CalledProcessError stderr/stdout onto traceback_text."""
        norm_tb = (
            str(traceback_text or "").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
        )
        if exc is None:
            return norm_tb
        extra = cls.extract_subprocess_output(exc)
        if not extra or extra in norm_tb:
            return norm_tb
        return f"{norm_tb}\n{extra}" if norm_tb else extra

    @classmethod
    def format_error_block(
        cls,
        kind: str,
        label: str,
        traceback_text: str,
        exc: Optional[BaseException] = None,
        captured_output: str = "",
    ) -> str:
        """Frame a FAIL or ERROR traceback (plus optional captured stdio) in 80-col dividers."""
        enriched = cls.enrich_traceback(traceback_text, exc)
        tb_body = enriched if enriched else "Test failed without traceback."
        parts: List[str] = []
        cap_clean = str(captured_output or "").rstrip("\n")
        if cap_clean:
            parts.append(cap_clean)
        parts.append(f"{kind}: {label}\n{tb_body}")
        return cls._frame_divider_block("\n".join(parts))

    @classmethod
    def format_class_block(
        cls,
        class_name: str,
        entries: Sequence[Any],
        concise: bool = False,
    ) -> str:
        """Render concise class summary or verbose Column-69 method block."""
        if not entries:
            return ""
        norm_cls = cls.normalize_class_name(class_name)
        unpacked: List[Tuple[str, int, int, str, str, str]] = []
        for idx, item in enumerate(entries):
            if isinstance(item, Mapping):
                raw_m = str(item.get("method") or "case")
                us_val = int(item.get("duration_us") or 0)
                st_tok = str(item.get("status") or ".")
                note_tok = str(item.get("note") or "")
                details = str(item.get("details") or "")
            else:
                seq = tuple(item)
                raw_m = str(seq[0]) if len(seq) > 0 else "case"
                us_val = int(seq[1]) if len(seq) > 1 else 0
                st_tok = str(seq[2]) if len(seq) > 2 else "."
                note_tok = str(seq[3]) if len(seq) > 4 else ""
                details = (
                    str(seq[4])
                    if len(seq) > 4
                    else (str(seq[3]) if len(seq) > 3 else "")
                )
            norm_m = cls.normalize_method_name(raw_m, norm_cls)
            unpacked.append((norm_m, idx, us_val, st_tok, note_tok, details))

        unpacked.sort(key=lambda rec: (rec[0], rec[1]))
        if concise:
            passed, failed, skipped, total_us = 0, 0, 0, 0
            fail_blocks: List[str] = []
            for norm_m, _, us_val, st_tok, note_tok, details in unpacked:
                total_us += max(0, int(us_val))
                lead = cls._normalize_status_field(st_tok, note=note_tok)[:1]
                if lead in ("F", "E"):
                    failed += 1
                    if details.strip():
                        fail_blocks.append(cls._frame_divider_block(details))
                    else:
                        kind = "ERROR" if lead == "E" else "FAIL"
                        fail_blocks.append(
                            cls.format_error_block(kind, f"{norm_cls}.{norm_m}", "")
                        )
                elif lead == "s":
                    skipped += 1
                else:
                    passed += 1
            summary = TestClassScheduler.formatConciseClassLine(
                norm_cls,
                passed=passed,
                total=len(unpacked),
                failed=failed,
                skipped=skipped,
                duration_us=total_us,
            )
            return summary + "\n" + "".join(fail_blocks)

        out: List[str] = [f"{norm_cls}\n"]
        for norm_m, _, us_val, st_tok, note_tok, details in unpacked:
            row = cls.format_test_row(norm_m, us_val, status=st_tok, note=note_tok)
            out.append(row + "\n")
            if details.strip():
                out.append(cls._frame_divider_block(details))
        return "".join(out)

    @classmethod
    def format_slowest_hotspots(
        cls,
        timings: Sequence[Tuple[str, int]],
        threshold_us: int = SLOW_TEST_THRESHOLD_US,
        limit: int = MAX_HOTSPOTS,
    ) -> str:
        """Format <= 80-col top-N slowest test warnings exceeding threshold_us."""
        cutoff = max(0, int(threshold_us))
        slow = [(str(lbl), int(us)) for lbl, us in timings if int(us) > cutoff]
        if not slow:
            return ""
        slow.sort(key=lambda item: (-item[1], item[0]))
        top = slow[ : max(1, int(limit))]
        lines = [f"[SLOW] Top {len(top)} slowest test(s) (> {cutoff:,} \u00b5s):"]
        for rank, (lbl, us) in enumerate(top, start=1):
            prefix = f"  {rank}. "
            suffix = f" ... {us} \u00b5s"
            budget = min(
                cls.METHOD_COL_WIDTH,
                max(8, cls.MAX_ROW_COLS - len(prefix) - len(suffix)),
            )
            lines.append(f"{prefix}{cls.middle_elide(lbl, budget)}{suffix}")
        return "\n".join(lines) + "\n"

    @classmethod
    def format_project_summary(
        cls,
        proj: str,
        test_count: int,
        duration_sec: float,
        ok: bool,
    ) -> str:
        """Render per-project summary line mxy.{proj} : N tests in X.XXX seconds."""
        verdict = "OK" if ok else "FAILED"
        secs = max(0.0, float(duration_sec))
        return f"mxy.{proj} : {max(0, int(test_count))} tests in {secs:.3f} seconds: {verdict}\n"

    @classmethod
    def format_summary_banner(cls, ok: bool, detail: str) -> str:
        """Render an exact 80-column '=== PASS/FAIL: ... ===' summary banner."""
        verdict = "PASS" if ok else "FAIL"
        head = f"=== {verdict}: "
        min_tail_len = 4
        max_detail = cls.MAX_ROW_COLS - len(head) - min_tail_len
        clean_detail = " ".join(str(detail or "").split()) or "0 tests"
        shown_detail = cls.middle_elide(clean_detail, max_detail)
        eq_count = max(3, cls.MAX_ROW_COLS - len(head) - len(shown_detail) - 1)
        return f"{head}{shown_detail} {'=' * eq_count}\n"

    @classmethod
    def compact_failure_log(cls, raw_log: str) -> str:
        """Omit passing classes and rows while retaining failure context."""
        norm = str(raw_log or "").replace("\r\n", "\n").replace("\r", "\n")
        if not norm.strip():
            return ""
        lines = norm.split("\n")
        kept: List[str] = []
        pending_cls: Optional[str] = None
        drop_captured = False
        in_dropped_divider = False
        blank_run = 0

        for idx, line in enumerate(lines):
            if in_dropped_divider:
                if line == cls.DIVIDER_RULE:
                    in_dropped_divider = False
                continue

            parsed_concise = TestClassScheduler.parseConciseClassLine(line)
            if parsed_concise is not None:
                pending_cls = None
                if parsed_concise["status"] in (".", "s"):
                    drop_captured = True
                    continue
                drop_captured = False
                blank_run = 0
                kept.append(line)
                continue

            if (
                cls._CLASS_HEADER_RE.match(line)
                and idx + 1 < len(lines)
                and cls._COL69_ROW_RE.match(lines[idx + 1])
            ):
                pending_cls = line
                drop_captured = False
                continue

            m_col69 = cls._COL69_ROW_RE.match(line)
            if m_col69:
                if m_col69.group(1) in (".", "s"):
                    drop_captured = True
                    continue
                if pending_cls is not None:
                    kept.append(pending_cls)
                    pending_cls = None
                drop_captured = False
                blank_run = 0
                kept.append(line)
                continue

            if cls._LEGACY_PASS_ROW_RE.match(line):
                drop_captured = True
                continue

            if line == cls.DIVIDER_RULE and drop_captured:
                in_dropped_divider = True
                drop_captured = False
                continue

            if line == " |" or line.startswith(" | "):
                if drop_captured:
                    continue
                kept.append(cls._truncate_line(line))
                blank_run = 0
                continue

            drop_captured = False
            pending_cls = None
            if not line.strip():
                blank_run += 1
                if blank_run <= 1 and kept:
                    kept.append("")
                continue
            blank_run = 0
            kept.append(cls._truncate_line(line))

        return "\n".join(kept).rstrip() + "\n" if kept else ""
