"""Fail-closed quote- and continuation-aware lexer for Mode B [PROBE] envelopes."""

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple


class ProbeBlockLexer:
    """Lexes [PROBE] blocks while tracking quotes, backslash continuations, and heredocs."""

    HYPOTHESIS_PREFIX_RE = re.compile(r"^(?:hypothes[ie]s|h\d+)\s*:", re.IGNORECASE)
    CWD_PREFIX_RE = re.compile(r"^cwd:", re.IGNORECASE)
    CMD_PREFIX_RE = re.compile(r"^cmd:", re.IGNORECASE)
    ASK_PREFIX_RE = re.compile(r"^(?:ask|human|ui|manual):", re.IGNORECASE)
    INLINE_READ_SPACE_RE = re.compile(r"^\[READ\]\s+\S", re.IGNORECASE)
    INLINE_READ_COLON_RE = re.compile(
        r"^\[READ:[^\]]+\](?:\s*\[/READ(?::[^\]]*)?\])?$", re.IGNORECASE
    )
    READ_CLOSE_RE = re.compile(r"^\[/READ(?::[^\]]*)?\]$", re.IGNORECASE)
    DOLLAR_PREFIX = "$ "
    LABEL_PREFIX_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*:$")
    ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
    MUTATING_BARE_BINS = frozenset(
        {
            "touch", "rm", "rmdir", "srm", "shred", "unlink",
            "mv", "cp", "install", "mkdir", "mktemp", "ln",
            "chmod", "chown", "chgrp", "chflags", "xattr",
            "truncate", "tee", "dd", "mkfs", "diskutil", "mount", "umount",
            "sudo", "su", "doas", "kill", "pkill", "killall",
            "launchctl", "crontab", "reboot", "shutdown", "halt",
        }
    )
    BARE_CMD_RE = re.compile(
        r"^(?:[a-z0-9_./~][A-Za-z0-9_./+:-]*|[A-Za-z_][A-Za-z0-9_]*=\S*)(?:\s|$)"
    )

    @classmethod
    def _is_bare_command_start(
        cls, stripped: str, raw_line: str, prev_kind: Optional[str] = None
    ) -> bool:
        """Return True when stripped is a read-only bare command rather than prose or write."""
        if not stripped or stripped.startswith(("[", ">")) or stripped.endswith("?"):
            return False
        if prev_kind == "ASK" and raw_line[:1] in (" ", "\t"):
            return False
        tokens = stripped.split()
        if not tokens:
            return False
        tok0 = tokens[0]
        if tok0.endswith(":") or cls.LABEL_PREFIX_RE.match(tok0):
            return False
        if not cls.BARE_CMD_RE.match(stripped):
            return False
        cmd_tok = ""
        for tok in tokens:
            if not cls.ENV_ASSIGN_RE.match(tok):
                cmd_tok = tok
                break
        if not cmd_tok:
            return False
        exe_leaf = cmd_tok.rsplit("/", 1)[-1].lower()
        return exe_leaf not in cls.MUTATING_BARE_BINS

    @staticmethod
    def has_unescaped_trailing_backslash(line: str) -> bool:
        """Return True when line ends with an odd count of trailing backslashes."""
        trimmed = str(line or "").rstrip(" \t")
        if not trimmed.endswith("\\"):
            return False
        count = 0
        idx = len(trimmed) - 1
        while idx >= 0 and trimmed[idx] == "\\":
            count += 1
            idx -= 1
        return (count % 2) == 1

    @classmethod
    def collapse_command_continuations(cls, raw_cmd: str) -> str:
        """Collapse unquoted and double-quoted trailing backslash continuations in raw_cmd."""
        norm = str(raw_cmd or "").replace("\r\n", "\n").replace("\r", "\n")
        if "\\" not in norm or "\n" not in norm:
            return norm

        phys_lines = norm.split("\n")
        out_parts: List[str] = []
        in_single = False
        in_double = False
        prev_unquoted_bs = False

        for idx, raw_line in enumerate(phys_lines):
            is_last = idx == len(phys_lines) - 1
            seg = raw_line.lstrip(" \t") if prev_unquoted_bs else raw_line
            scan = cls._scan_segment(seg, in_single, in_double, check_heredoc=False)
            in_single = scan["in_single"]
            in_double = scan["in_double"]

            if not is_last and scan["trailing_backslash"]:
                if scan["backslash_in_double"]:
                    out_parts.append(scan["clean_segment"])
                    prev_unquoted_bs = False
                else:
                    stem = scan["clean_segment"].rstrip(" \t")
                    if stem:
                        out_parts.append(f"{stem} ")
                    prev_unquoted_bs = True
            else:
                piece = seg.rstrip(" \t") if prev_unquoted_bs else seg
                out_parts.append(f"{piece}\n" if idx < len(phys_lines) - 1 else piece)
                prev_unquoted_bs = False

        return "".join(out_parts)

    @classmethod
    def _has_read_closer_ahead(cls, phys_lines: Sequence[str], start_idx: int) -> bool:
        """Return True if a [/READ] line appears after start_idx before any [PROBE] tag."""
        for raw_ln in phys_lines[start_idx + 1 :]:
            s = raw_ln.strip()
            if s.upper() == "[PROBE]":
                return False
            if cls.READ_CLOSE_RE.match(s):
                return True
        return False

    @classmethod
    def _strip_read_segments(
        cls, phys_lines: Sequence[str], base_offset: int
    ) -> List[Tuple[int, str]]:
        """Remove [READ]...[/READ] blocks and single-line [READ] specs without eating [PROBE]."""
        without_read: List[Tuple[int, str]] = []
        in_read = False
        for idx, raw_ln in enumerate(phys_lines):
            line_no = base_offset + idx + 1
            s = raw_ln.strip()
            up = s.upper()
            if in_read and up == "[PROBE]":
                in_read = False
            if not in_read:
                if cls.INLINE_READ_SPACE_RE.match(s):
                    continue
                if cls.INLINE_READ_COLON_RE.match(s) and not cls._has_read_closer_ahead(
                    phys_lines, idx
                ):
                    continue
                if up == "[READ]" or up.startswith("[READ:"):
                    in_read = True
                    continue
            if in_read and cls.READ_CLOSE_RE.match(s):
                in_read = False
                continue
            if not in_read:
                without_read.append((line_no, raw_ln))
        return without_read

    @classmethod
    def extract_envelope_lines(
        cls, raw_block: str
    ) -> Tuple[Optional[List[Tuple[int, str]]], Optional[str]]:
        """Isolate (1-based line, text) pairs inside [PROBE]...[/PROBE] and strip [READ]."""
        norm = str(raw_block or "").replace("\r\n", "\n").replace("\r", "\n")
        phys_lines = norm.split("\n")
        base_offset = 0

        if len(phys_lines) >= 2:
            first_s = phys_lines[0].strip()
            last_s = phys_lines[-1].strip()
            if first_s.startswith("```") and last_s.startswith("```"):
                open_ticks = len(first_s) - len(first_s.lstrip("`"))
                close_ticks = len(last_s) - len(last_s.lstrip("`"))
                if open_ticks >= 3 and close_ticks >= open_ticks and not last_s.strip("`").strip():
                    phys_lines = phys_lines[1:-1]
                    base_offset = 1

        without_read = cls._strip_read_segments(phys_lines, base_offset)
        has_probe_open = any(ln.strip().upper() == "[PROBE]" for _, ln in without_read)
        if not has_probe_open:
            return [
                (ln_no, ln)
                for ln_no, ln in without_read
                if ln.strip().upper() not in ("[PROBE]", "[/PROBE]")
            ], None

        extracted: List[Tuple[int, str]] = []
        in_probe = False
        open_line = 1
        for line_no, raw_ln in without_read:
            up = raw_ln.strip().upper()
            if not in_probe and up == "[PROBE]":
                in_probe = True
                open_line = line_no
                continue
            if in_probe and up == "[/PROBE]":
                in_probe = False
                continue
            if in_probe:
                extracted.append((line_no, raw_ln))

        if in_probe:
            return None, f"Unclosed [PROBE] tag opened at line {open_line} (missing [/PROBE])."
        return extracted, None

    @classmethod
    def _classify_entry_header(
        cls,
        stripped: str,
        raw_line: str = "",
        prev_kind: Optional[str] = None,
    ) -> Optional[Tuple[str, str, str]]:
        """Match allowed [PROBE] entry prefixes or bare commands into (kind, prefix, body)."""
        if stripped.startswith("#"):
            return "HYPOTHESIS", "#", stripped[1:].lstrip("#").strip()

        candidate = stripped[2:].lstrip() if stripped.startswith(("- ", "* ")) else stripped
        m_hyp = cls.HYPOTHESIS_PREFIX_RE.match(candidate)
        if m_hyp:
            return "HYPOTHESIS", "hypothesis:", candidate[m_hyp.end() :]
        if cls.CWD_PREFIX_RE.match(candidate):
            return "CWD", "cwd:", candidate[4:]
        if cls.CMD_PREFIX_RE.match(candidate):
            return "CMD", "cmd:", candidate[4:]
        if candidate.startswith(cls.DOLLAR_PREFIX):
            return "CMD", "$ ", candidate[2:]
        m_ask = cls.ASK_PREFIX_RE.match(candidate)
        if m_ask:
            return "ASK", "ask:", candidate[m_ask.end() :]
        if cls._is_bare_command_start(stripped, raw_line or stripped, prev_kind):
            return "CMD", "cmd:", stripped
        return None

    @classmethod
    def _scan_segment(
        cls,
        segment: str,
        in_single: bool,
        in_double: bool,
        check_heredoc: bool = True,
    ) -> Dict[str, Any]:
        """Advance quote/escape state across one physical line segment."""
        s_q = in_single
        d_q = in_double
        n = len(segment)
        rtrimmed_len = len(segment.rstrip(" \t"))
        idx = 0

        while idx < n:
            ch = segment[idx]
            if s_q:
                if ch == "'":
                    s_q = False
                idx += 1
                continue
            if d_q:
                if ch == "\\":
                    if idx == n - 1:
                        return {
                            "in_single": s_q,
                            "in_double": d_q,
                            "heredoc": False,
                            "trailing_backslash": True,
                            "backslash_in_double": True,
                            "clean_segment": segment[:-1],
                        }
                    idx += 2
                    continue
                if ch == '"':
                    d_q = False
                idx += 1
                continue
            if check_heredoc and ch == "<" and idx + 1 < n and segment[idx + 1] == "<":
                return {
                    "in_single": s_q,
                    "in_double": d_q,
                    "heredoc": True,
                    "trailing_backslash": False,
                    "backslash_in_double": False,
                    "clean_segment": segment,
                }
            if ch == "\\":
                if idx == rtrimmed_len - 1:
                    return {
                        "in_single": s_q,
                        "in_double": d_q,
                        "heredoc": False,
                        "trailing_backslash": True,
                        "backslash_in_double": False,
                        "clean_segment": segment[: rtrimmed_len - 1],
                    }
                idx += 2
                continue
            if ch == "'":
                s_q = True
            elif ch == '"':
                d_q = True
            idx += 1

        return {
            "in_single": s_q,
            "in_double": d_q,
            "heredoc": False,
            "trailing_backslash": False,
            "backslash_in_double": False,
            "clean_segment": segment,
        }

    @classmethod
    def _append_scanned_line(
        cls, state: Dict[str, Any], raw_seg: str, line_no: int
    ) -> Optional[str]:
        """Append one physical line segment into the active multi-line entry state."""
        was_unquoted_bs = bool(state["prev_unquoted_bs"])
        seg = raw_seg.lstrip(" \t") if (was_unquoted_bs or state["first_line"]) else raw_seg
        state["first_line"] = False
        state["last_line"] = line_no

        scan = cls._scan_segment(
            seg,
            state["in_single"],
            state["in_double"],
            check_heredoc=(state["kind"] in ("CMD", "CWD")),
        )
        if scan["heredoc"]:
            return (
                f"Heredoc ('<<') syntax is forbidden inside [PROBE] at line {line_no}; "
                "use single-command pipe-free 'cmd:' entries."
            )

        state["in_single"] = scan["in_single"]
        state["in_double"] = scan["in_double"]
        if scan["trailing_backslash"]:
            if scan["backslash_in_double"]:
                state["parts"].append(scan["clean_segment"])
                state["prev_unquoted_bs"] = False
            else:
                stem = scan["clean_segment"].rstrip(" \t")
                if stem:
                    state["parts"].append(f"{stem} ")
                state["prev_unquoted_bs"] = True
            state["complete"] = False
            return None

        state["prev_unquoted_bs"] = False
        if state["in_single"] or state["in_double"]:
            state["parts"].append(f"{seg}\n")
            state["complete"] = False
            return None

        state["parts"].append(seg.rstrip(" \t") if was_unquoted_bs else seg)
        state["complete"] = True
        return None

    @staticmethod
    def _fail_lex(message: str) -> Dict[str, Any]:
        """Build a fail-closed lexer error result with zero parsed entries."""
        return {"ok": False, "error": message, "entries": [], "logical_lines": []}

    @classmethod
    def _finalize_unclosed_entry(cls, active: Dict[str, Any]) -> Dict[str, Any]:
        """Format a clear fail-closed error for an unclosed quote or trailing continuation."""
        if active["in_single"] or active["in_double"]:
            q_lbl = "single" if active["in_single"] else "double"
            return cls._fail_lex(
                f"Unclosed {q_lbl} quote in [PROBE] block "
                f"(entry started at line {active['start_line']})."
            )
        return cls._fail_lex(
            "Unfinished trailing backslash continuation at end of [PROBE] "
            f"block (line {active['last_line']})."
        )

    @classmethod
    def lex_block(cls, raw_block: str) -> Dict[str, Any]:
        """Lex raw_block into validated entries or fail closed with zero executable steps."""
        env_lines, env_err = cls.extract_envelope_lines(raw_block)
        if env_err is not None or env_lines is None:
            return cls._fail_lex(env_err or "Invalid [PROBE] envelope.")

        entries: List[Dict[str, Any]] = []
        logical_lines: List[str] = []
        active: Optional[Dict[str, Any]] = None
        prev_kind: Optional[str] = None

        for line_no, raw_line in env_lines:
            if active is None:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                hdr = cls._classify_entry_header(
                    stripped, raw_line=raw_line, prev_kind=prev_kind
                )
                if hdr is None:
                    return cls._fail_lex(
                        f"Unprefixed or invalid line {line_no} in [PROBE]: {stripped[:80]!r}. "
                        "Every entry outside open quotes or continuations must start with "
                        "'#', 'cwd:', 'cmd:', '$ ', 'ask:', or a bare command."
                    )
                kind, canon_prefix, rest = hdr
                if canon_prefix == "#":
                    if rest:
                        entries.append({"kind": "HYPOTHESIS", "text": rest, "line": line_no})
                    logical_lines.append(stripped)
                    prev_kind = "HYPOTHESIS"
                    continue
                active = {
                    "kind": kind,
                    "prefix": canon_prefix,
                    "start_line": line_no,
                    "last_line": line_no,
                    "first_line": True,
                    "in_single": False,
                    "in_double": False,
                    "prev_unquoted_bs": False,
                    "complete": False,
                    "parts": [],
                }
                step_err = cls._append_scanned_line(active, rest, line_no)
            else:
                step_err = cls._append_scanned_line(active, raw_line, line_no)

            if step_err is not None:
                return cls._fail_lex(step_err)
            if active is not None and active["complete"]:
                body_txt = "".join(active["parts"]).strip()
                entries.append({"kind": active["kind"], "text": body_txt, "line": active["start_line"]})
                sep = "" if active["prefix"].endswith(" ") else " "
                logical_lines.append(f"{active['prefix']}{sep}{body_txt}".rstrip())
                prev_kind = str(active["kind"])
                active = None

        if active is not None:
            return cls._finalize_unclosed_entry(active)
        return {"ok": True, "error": None, "entries": entries, "logical_lines": logical_lines}

    @classmethod
    def join_probe_block_lines(cls, raw_block: str) -> List[str]:
        """Return canonical logical lines when raw_block lexes cleanly, else empty list."""
        lexed = cls.lex_block(raw_block)
        return list(lexed["logical_lines"]) if lexed["ok"] else []
