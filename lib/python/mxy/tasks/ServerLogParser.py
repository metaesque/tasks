"""Transaction-grouped regex search and condensation for ChelaX server logs."""

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Pattern, Sequence, Set, Tuple


class ServerLogParser:
    """Groups a|..Z| request transactions and daemon blocks for regex search."""

    MAX_COLS: int = 80
    DEFAULT_CONTEXT_LINES: int = 3
    DEFAULT_MATCH_LIMIT: int = 10
    DEFAULT_MAX_SCAN_BYTES: int = 2 * 1024 * 1024

    _BANNER_RE = re.compile(
        r"^(?P<prefix>.*?)\[(?:gemclaw|chelax|hodo)-req\s+#(?P<seq>\d+)\s+"
        r"(?P<slot>[A-Za-z])\s+(?P<phase>START|DONE)\b(?P<rest>.*)$"
    )
    _SLOT_LINE_RE = re.compile(r"^\s?(?P<slot>[A-Za-z])\|(?P<body_rest>.*)$")
    _DAEMON_BOUNDARY_RE = re.compile(
        r"^\[(?:ChelaX Server|gemclaw|hodo|wmc-services|watchdog)\b"
    )
    _ERROR_LINE_RE = re.compile(
        r"\b(?:ERROR|CRITICAL|FATAL|FAIL|FAILED|Traceback|Exception|"
        r"AssertionError|TimeoutError|Errno)\b|code=STALE",
        re.IGNORECASE,
    )

    @classmethod
    def _compileRegex(cls, pattern: str, ignore_case: bool = False) -> Pattern[str]:
        """Compile a search regex string or raise ValueError on invalid syntax."""
        raw = str(pattern or "")
        if not raw:
            raise ValueError("Search regex pattern must be non-empty.")
        flags = re.IGNORECASE if ignore_case else 0
        try:
            return re.compile(raw, flags)
        except re.error as exc:
            raise ValueError(f"Invalid regex {raw!r}: {exc}") from exc

    @classmethod
    def _newTransaction(
        cls,
        block_id: int,
        slot: str,
        seq: Optional[int],
        start_line: str,
        line_no: int,
    ) -> Dict[str, Any]:
        """Initialize a structured request transaction block dictionary."""
        return {
            "id": block_id,
            "kind": "transaction",
            "slot": slot,
            "seq": seq,
            "start_line": start_line,
            "inner_lines": [],
            "done_line": "",
            "start_lineno": line_no,
            "end_lineno": line_no,
        }

    @classmethod
    def _flushDaemonBlock(
        cls,
        daemon_lines: List[Tuple[int, str]],
        blocks: List[Dict[str, Any]],
        next_id: int,
    ) -> int:
        """Append buffered unprefixed daemon lines as a daemon block."""
        if not daemon_lines:
            return next_id
        start_no = daemon_lines[0][0]
        end_no = daemon_lines[-1][0]
        body = [txt for _, txt in daemon_lines]
        blocks.append(
            {
                "id": next_id,
                "kind": "daemon",
                "slot": "",
                "seq": None,
                "start_line": body[0],
                "inner_lines": body[1:],
                "done_line": "",
                "start_lineno": start_no,
                "end_lineno": end_no,
            }
        )
        daemon_lines.clear()
        return next_id + 1

    @classmethod
    def parseBlocks(cls, raw_text: str) -> List[Dict[str, Any]]:
        """Parse cycling a|..Z| request transactions and unprefixed daemon blocks."""
        blocks: List[Dict[str, Any]] = []
        active_by_slot: Dict[str, Dict[str, Any]] = {}
        daemon_buf: List[Tuple[int, str]] = []
        next_id = 1

        norm = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        for lineno, line in enumerate(norm.split("\n"), start=1):
            m_ban = cls._BANNER_RE.match(line)
            if m_ban:
                next_id = cls._flushDaemonBlock(daemon_buf, blocks, next_id)
                slot = m_ban.group("slot")
                seq = int(m_ban.group("seq"))
                phase = m_ban.group("phase")
                if phase == "START":
                    tx = cls._newTransaction(next_id, slot, seq, line, lineno)
                    next_id += 1
                    blocks.append(tx)
                    active_by_slot[slot] = tx
                else:
                    tx = active_by_slot.pop(slot, None)
                    if tx is None or (tx["seq"] is not None and tx["seq"] != seq):
                        tx = cls._newTransaction(next_id, slot, seq, "", lineno)
                        next_id += 1
                        blocks.append(tx)
                    tx["done_line"] = line
                    tx["end_lineno"] = lineno
                continue

            m_slot = cls._SLOT_LINE_RE.match(line)
            if m_slot:
                next_id = cls._flushDaemonBlock(daemon_buf, blocks, next_id)
                slot = m_slot.group("slot")
                tx = active_by_slot.get(slot)
                if tx is None:
                    tx = cls._newTransaction(next_id, slot, None, "", lineno)
                    next_id += 1
                    blocks.append(tx)
                    active_by_slot[slot] = tx
                tx["inner_lines"].append(line)
                tx["end_lineno"] = lineno
                continue

            if not line.strip():
                next_id = cls._flushDaemonBlock(daemon_buf, blocks, next_id)
                continue
            if daemon_buf and cls._DAEMON_BOUNDARY_RE.match(line):
                next_id = cls._flushDaemonBlock(daemon_buf, blocks, next_id)
            daemon_buf.append((lineno, line))

        cls._flushDaemonBlock(daemon_buf, blocks, next_id)
        return blocks

    @classmethod
    def searchBlocks(
        cls,
        raw_text: str,
        pattern: str,
        ignore_case: bool = False,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Return transaction or daemon blocks whose start, inner, or done lines match."""
        compiled = cls._compileRegex(pattern, ignore_case=ignore_case)
        matched: List[Dict[str, Any]] = []
        for blk in cls.parseBlocks(raw_text):
            all_lines = []
            if blk.get("start_line"):
                all_lines.append(str(blk["start_line"]))
            all_lines.extend(str(ln) for ln in (blk.get("inner_lines") or ()))
            if blk.get("done_line"):
                all_lines.append(str(blk["done_line"]))
            if any(compiled.search(ln) for ln in all_lines):
                matched.append(blk)
        if limit is not None and int(limit) > 0:
            return matched[-int(limit) :]
        return matched

    @classmethod
    def clampLine(cls, line: str, max_cols: int = MAX_COLS) -> str:
        """Clamp a single rendered log line to at most max_cols characters."""
        text = str(line or "").rstrip("\r\n")
        cap = max(16, int(max_cols))
        if len(text) <= cap:
            return text
        return text[: cap - 3] + "..."

    @classmethod
    def condenseBlock(
        cls,
        block: Mapping[str, Any],
        compiled_re: Pattern[str],
        full: bool = False,
        context_lines: int = DEFAULT_CONTEXT_LINES,
    ) -> List[str]:
        """Condense passing middle lines while preserving headers, context, errors, and done."""
        out: List[str] = []
        start_line = str(block.get("start_line") or "")
        inner = [str(ln) for ln in (block.get("inner_lines") or ())]
        done_line = str(block.get("done_line") or "")
        if start_line:
            out.append(start_line)

        if full or not inner:
            out.extend(inner)
        else:
            keep: Set[int] = set()
            ctx = max(0, int(context_lines))
            total = len(inner)
            for idx, ln in enumerate(inner):
                if compiled_re.search(ln) or cls._ERROR_LINE_RE.search(ln):
                    lo = max(0, idx - ctx)
                    hi = min(total - 1, idx + ctx)
                    for j in range(lo, hi + 1):
                        keep.add(j)

            idx = 0
            while idx < total:
                if idx in keep:
                    out.append(inner[idx])
                    idx += 1
                    continue
                run_start = idx
                while idx < total and idx not in keep:
                    idx += 1
                gap = idx - run_start
                if gap == 1:
                    out.append(inner[run_start])
                else:
                    out.append(f"[... {gap} lines condensed ...]")

        if done_line:
            out.append(done_line)
        return out

    @classmethod
    def formatMatches(
        cls,
        blocks: Sequence[Mapping[str, Any]],
        pattern: str,
        ignore_case: bool = False,
        full: bool = False,
        max_cols: int = MAX_COLS,
    ) -> str:
        """Render matched transaction and daemon blocks within max_cols columns."""
        compiled = cls._compileRegex(pattern, ignore_case=ignore_case)
        if not blocks:
            return f"(no log blocks matched /{pattern}/)\n"
        rule = "-" * min(cls.MAX_COLS, max(20, int(max_cols)))
        rendered: List[str] = []
        for idx, blk in enumerate(blocks):
            if idx > 0:
                rendered.append(rule)
            lines = cls.condenseBlock(blk, compiled, full=full)
            for ln in lines:
                rendered.append(cls.clampLine(ln, max_cols=max_cols))
        return "\n".join(rendered) + "\n"

    @classmethod
    def searchFile(
        cls,
        log_path: Path | str,
        pattern: str,
        ignore_case: bool = False,
        full: bool = False,
        limit: Optional[int] = DEFAULT_MATCH_LIMIT,
        max_bytes: int = DEFAULT_MAX_SCAN_BYTES,
    ) -> Dict[str, Any]:
        """Search a bounded trailing window of log_path for matching blocks."""
        compiled = cls._compileRegex(pattern, ignore_case=ignore_case)
        lp = Path(log_path).expanduser().resolve()
        if not lp.is_file():
            return {
                "log_path": lp.as_posix(),
                "size_bytes": 0,
                "matched_count": 0,
                "blocks": [],
                "rendered": cls.formatMatches([], pattern, ignore_case=ignore_case, full=full),
            }
        size_bytes = lp.stat().st_size
        read_cap = max(4096, int(max_bytes))
        with lp.open("rb") as fh:
            if size_bytes > read_cap:
                fh.seek(size_bytes - read_cap)
                raw_bytes = fh.read()
                nl = raw_bytes.find(b"\n")
                if nl != -1:
                    raw_bytes = raw_bytes[nl + 1 :]
            else:
                raw_bytes = fh.read()
        text = raw_bytes.decode("utf-8", errors="replace")
        matched = cls.searchBlocks(
            text, pattern, ignore_case=ignore_case, limit=limit
        )
        rendered = cls.formatMatches(
            matched, compiled.pattern, ignore_case=ignore_case, full=full
        )
        return {
            "log_path": lp.as_posix(),
            "size_bytes": size_bytes,
            "matched_count": len(matched),
            "blocks": matched,
            "rendered": rendered,
        }
