"""Non-blocking subprocess pipe multiplexer with atomic class framing and sorting."""

import codecs
import json
import os
import re
import selectors
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .TestClassScheduler import TestClassScheduler
from .TestLineFormatter import TestLineFormatter


class TestOutputStreamMux:
    """Multiplexes test worker pipes with atomic concise/verbose class framing."""

    FALLBACK_ROW_RE = re.compile(r"^.+ \.\.\. \d+ \u00b5s (?:\.|s|x|u|FAIL|ERROR)\s*$")

    @classmethod
    def emitChunk(
        cls,
        text: str,
        out_stream: Any,
        log_parts: Optional[List[str]] = None,
        emit_live: bool = True,
    ) -> None:
        """Write and flush non-empty text to out_stream when live and record in log_parts."""
        if not text:
            return
        if emit_live and out_stream is not None:
            out_stream.write(text)
            if hasattr(out_stream, "flush"):
                out_stream.flush()
        if log_parts is not None:
            log_parts.append(text)

    @staticmethod
    def _closeDividerIdx(
        lines: Sequence[str], open_i: int, div: str, cls_re: Any, row_re: Any
    ) -> int:
        """Find closing divider line index for a framed failure or verbose block."""
        last_div, total = -1, len(lines)
        for idx in range(open_i + 1, total):
            if lines[idx] == div:
                last_div, nxt = idx, idx + 1
                if (
                    nxt == total
                    or row_re.match(lines[nxt])
                    or TestClassScheduler.parseConciseClassLine(lines[nxt]) is not None
                    or (
                        nxt + 1 < total
                        and cls_re.match(lines[nxt])
                        and row_re.match(lines[nxt + 1])
                    )
                ):
                    return idx
        return last_div if last_div != -1 else total - 1

    @staticmethod
    def _flushConciseBuf(
        st: Dict[str, Any], write_fn: Callable[[str], None]
    ) -> None:
        """Flush any pending atomic concise failure summary plus traceback blocks."""
        buf = st.get("concise_buf")
        if buf:
            write_fn("".join(buf))
            buf.clear()

    @classmethod
    def renderSortedGroup(
        cls, states: Sequence[Dict[str, Any]], fmt_cls: Any = None
    ) -> str:
        """Render buffered worker lines sorted alphabetically by class and method."""
        eff_fmt = fmt_cls if fmt_cls is not None else TestLineFormatter
        div, cls_re, row_re = eff_fmt.DIVIDER_RULE, eff_fmt._CLASS_HEADER_RE, eff_fmt._COL69_ROW_RE
        buckets: Dict[str, List[Tuple[str, int, int, str]]] = {}
        concise_rows: List[Tuple[str, int, int, str]] = []
        extras: List[str] = []
        for w_idx, st in enumerate(states):
            lines, raw_extra, cur_cls, seq, idx = st.get("lines") or [], [], None, 0, 0
            while idx < len(lines):
                parsed_c = TestClassScheduler.parseConciseClassLine(lines[idx])
                if parsed_c is not None:
                    cur_cls, blk = None, [lines[idx]]
                    idx += 1
                    while idx < len(lines) and lines[idx] == div:
                        end_j = cls._closeDividerIdx(lines, idx, div, cls_re, row_re)
                        blk.extend(lines[idx : end_j + 1])
                        idx = end_j + 1
                    concise_rows.append((parsed_c["class_name"], w_idx, seq, "\n".join(blk) + "\n"))
                    seq += 1
                elif idx + 1 < len(lines) and cls_re.match(lines[idx]) and row_re.match(lines[idx + 1]):
                    cur_cls, idx = lines[idx], idx + 1
                elif row_re.match(lines[idx]):
                    cls_key, meth_key, blk = cur_cls or "TestSuite", lines[idx][2:57].rstrip(), [lines[idx]]
                    idx += 1
                    if idx < len(lines) and lines[idx] == div:
                        end_j = cls._closeDividerIdx(lines, idx, div, cls_re, row_re)
                        blk.extend(lines[idx : end_j + 1])
                        idx = end_j + 1
                    buckets.setdefault(cls_key, []).append((meth_key, w_idx, seq, "\n".join(blk) + "\n"))
                    seq += 1
                else:
                    cur_cls = None
                    raw_extra.append(lines[idx])
                    idx += 1
            if raw_extra:
                joined = "\n".join(raw_extra)
                if int(st.get("rc") or 0) != 0:
                    extras.append(eff_fmt._frame_divider_block(joined))
                elif joined.strip():
                    extras.append(joined + "\n")
        concise_out = [it[3] for it in sorted(concise_rows, key=lambda x: (x[0], x[1], x[2]))]
        verbose_out = [
            f"{cn}\n" + "".join(it[3] for it in sorted(buckets[cn], key=lambda x: (x[0], x[1], x[2])))
            for cn in sorted(buckets)
        ]
        return "".join(concise_out + verbose_out + extras)

    @classmethod
    def _emitLiveLine(
        cls,
        st: Dict[str, Any],
        raw_line: str,
        fmt_cls: Any,
        write_fn: Callable[[str], None],
        mux_state: Optional[Dict[str, Any]],
        parsed_concise: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Stream one live line keeping error blocks and class records atomic."""
        rules = (fmt_cls.ERROR_RULE, fmt_cls.DIVIDER_RULE)
        if raw_line in rules:
            st["saw_divider"] = True
            if st.get("pending_cls"):
                write_fn(st["pending_cls"] + "\n")
                st["pending_cls"] = None
            st["err_buf"].append(raw_line + "\n")
            if st["in_err_block"]:
                st["in_err_block"] = False
                block_txt = "".join(st["err_buf"])
                st["err_buf"].clear()
                if st.get("concise_buf"):
                    st["concise_buf"].append(block_txt)
                else:
                    write_fn(block_txt)
            else:
                st["in_err_block"] = True
            return
        if st["in_err_block"]:
            st["err_buf"].append(raw_line + "\n")
            return
        cls._flushConciseBuf(st, write_fn)
        if parsed_concise is not None:
            if st.get("pending_cls"):
                write_fn(st["pending_cls"] + "\n")
                st["pending_cls"] = None
            st["cur_cls"] = None
            if mux_state is not None:
                mux_state["last_cls"] = None
            if parsed_concise["status"] in ("F", "E"):
                st.setdefault("concise_buf", []).append(raw_line + "\n")
            else:
                write_fn(raw_line + "\n")
            return
        if fmt_cls._CLASS_HEADER_RE.match(raw_line):
            if st.get("pending_cls"):
                write_fn(st["pending_cls"] + "\n")
            st["pending_cls"] = raw_line
            st["cur_cls"] = raw_line
            return
        if fmt_cls._COL69_ROW_RE.match(raw_line):
            cls_hdr = st.get("pending_cls") or st.get("cur_cls")
            st["pending_cls"] = None
            last_cls = mux_state.get("last_cls") if mux_state is not None else None
            if cls_hdr and cls_hdr != last_cls:
                write_fn(f"{cls_hdr}\n{raw_line}\n")
                if mux_state is not None:
                    mux_state["last_cls"] = cls_hdr
            else:
                write_fn(raw_line + "\n")
            return
        if st.get("pending_cls"):
            write_fn(st["pending_cls"] + "\n")
            st["pending_cls"] = None
        st["cur_cls"] = None
        if mux_state is not None:
            mux_state["last_cls"] = None
        write_fn(raw_line + "\n")

    @classmethod
    def emitLine(
        cls,
        st: Dict[str, Any],
        raw_line: str,
        fmt_cls: Any,
        meta_prefix: Optional[str],
        write_fn: Callable[[str], None],
        sort_classes: bool = False,
        mux_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Parse worker metadata/row counts and buffer or stream one completed line."""
        if meta_prefix and raw_line.startswith(meta_prefix):
            if not sort_classes:
                cls._flushConciseBuf(st, write_fn)
            try:
                parsed = json.loads(raw_line[len(meta_prefix) :])
                if isinstance(parsed, dict):
                    st["meta"] = parsed
            except ValueError:
                pass
            return
        parsed_concise = TestClassScheduler.parseConciseClassLine(raw_line)
        if parsed_concise is not None:
            st["row_count"] += int(parsed_concise["total"])
            st["row_failures"] += int(parsed_concise["failed"])
        else:
            m_col69 = fmt_cls._COL69_ROW_RE.match(raw_line)
            if m_col69:
                st["row_count"] += 1
                st["row_failures"] += 1 if m_col69.group(1) in ("F", "E") else 0
            elif cls.FALLBACK_ROW_RE.match(raw_line):
                st["row_count"] += 1
                st["row_failures"] += 1 if raw_line.endswith((" FAIL", " ERROR", " u")) else 0
        if sort_classes:
            st["lines"].append(raw_line)
            return
        cls._emitLiveLine(st, raw_line, fmt_cls, write_fn, mux_state, parsed_concise)

    @classmethod
    def drainSelector(
        cls,
        sel: selectors.BaseSelector,
        states: List[Dict[str, Any]],
        fmt_cls: Any,
        meta_prefix: Optional[str],
        write_fn: Callable[[str], None],
        sort_classes: bool = False,
    ) -> None:
        """Drain non-blocking worker pipes until EOF using incremental UTF-8 decoding."""
        mux_state: Dict[str, Any] = {"last_cls": None}
        while sel.get_map():
            for key, _ in sel.select(timeout=0.1):
                pipe, st = key.fileobj, states[int(key.data)]
                try:
                    chunk = os.read(pipe.fileno(), 16384)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    sel.unregister(pipe)
                    st["partial"] += st["decoder"].decode(b"", final=True)
                    if st["partial"]:
                        cls.emitLine(
                            st, st["partial"].rstrip("\r"), fmt_cls,
                            meta_prefix, write_fn, sort_classes, mux_state,
                        )
                        st["partial"] = ""
                    if not sort_classes:
                        if st.get("pending_cls"):
                            write_fn(st["pending_cls"] + "\n")
                            st["pending_cls"] = None
                        if st["err_buf"]:
                            if st.get("concise_buf"):
                                st["concise_buf"].append("".join(st["err_buf"]))
                            else:
                                write_fn("".join(st["err_buf"]))
                            st["err_buf"].clear()
                            st["in_err_block"] = False
                        cls._flushConciseBuf(st, write_fn)
                    continue
                st["partial"] += st["decoder"].decode(chunk, final=False)
                while "\n" in st["partial"]:
                    ln, st["partial"] = st["partial"].split("\n", 1)
                    cls.emitLine(
                        st, ln.rstrip("\r"), fmt_cls,
                        meta_prefix, write_fn, sort_classes, mux_state,
                    )

    @classmethod
    def multiplexSpecs(
        cls,
        specs: Sequence[Tuple[List[str], Path, Optional[Dict[str, str]]]],
        log_parts: Optional[List[str]] = None,
        emit_live: bool = True,
        meta_prefix: Optional[str] = None,
        live_stream: Optional[Any] = None,
        sort_classes: bool = False,
        section_groups: Optional[Sequence[Tuple[str, int]]] = None,
    ) -> Tuple[List[int], List[Dict[str, Any]]]:
        """Spawn worker specs, stream or sort output, and return exit codes and metadata."""
        if not specs:
            return [], []
        out_stream = live_stream if live_stream is not None else sys.stdout
        sink = log_parts if log_parts is not None else []
        write_chunk = lambda text: cls.emitChunk(text, out_stream, sink, emit_live)

        procs: List[subprocess.Popen[bytes]] = []
        states: List[Dict[str, Any]] = []
        sel = selectors.DefaultSelector()
        try:
            for idx, (cmd, cwd, env) in enumerate(specs):
                proc = subprocess.Popen(
                    cmd, cwd=str(cwd), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
                )
                procs.append(proc)
                states.append({
                    "decoder": codecs.getincrementaldecoder("utf-8")("replace"),
                    "partial": "", "in_err_block": False, "err_buf": [], "concise_buf": [],
                    "lines": [], "meta": None, "row_count": 0, "row_failures": 0, "rc": 0,
                    "cur_cls": None, "pending_cls": None, "saw_divider": False,
                })
                if proc.stdout is not None:
                    os.set_blocking(proc.stdout.fileno(), False)
                    sel.register(proc.stdout, selectors.EVENT_READ, data=idx)
            cls.drainSelector(sel, states, TestLineFormatter, meta_prefix, write_chunk, sort_classes)
        finally:
            sel.close()
            for proc in procs:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass

        rcs = [int(proc.wait()) for proc in procs]
        for st, rc in zip(states, rcs):
            st["rc"] = rc
            if not sort_classes and rc != 0 and not st.get("saw_divider"):
                write_chunk(TestLineFormatter.DIVIDER_RULE + "\n")
        if sort_classes:
            offset = 0
            for hdr, count in (list(section_groups) if section_groups is not None else [("", len(states))]):
                write_chunk(hdr)
                write_chunk(cls.renderSortedGroup(states[offset : offset + count], TestLineFormatter))
                offset += count
        metas = [
            st["meta"] if isinstance(st["meta"], dict)
            else {"tests": st["row_count"], "failed": st["row_failures"], "skipped": 0, "timings": []}
            for st in states
        ]
        return rcs, metas
