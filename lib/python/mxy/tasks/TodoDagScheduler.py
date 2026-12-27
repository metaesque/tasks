"""Markdown checklist parser and topological DAG critical-path scheduler."""

import datetime
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.TaskItem import TaskItem


class TodoDagScheduler:
    """Parses TODO markdown checklists and computes start/end dates and deadline slips."""

    ISO_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
    INLINE_DUE_RE = re.compile(r"\bDue:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\b", re.IGNORECASE)
    INLINE_START_RE = re.compile(r"\bStart:\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\b", re.IGNORECASE)
    MONTH_MAP = {
        "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
        "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
        "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
        "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    }
    PROSE_DATE_RE = re.compile(
        r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?[ ]+([0-9]{1,2})(?:st|nd|rd|th)?,[ ]*(202[6-9])",
        re.IGNORECASE,
    )

    def __init__(self, validator: Optional[CodeValidator] = None) -> None:
        """Bind text cleaner helper."""
        self.validator = validator or CodeValidator()

    def is_valid_id_token(self, tok: str) -> bool:
        """Return True if tok is a valid explicit task identifier (e.g., CORP-01)."""
        if not (2 <= len(tok) <= 26):
            return False
        if tok.upper() == "GATE" or ":" in tok or not tok[0].isalnum():
            return False
        return all(ch.isalnum() or ch in ("-", "_") for ch in tok)

    def parse_task_bullet(self, raw_line: str) -> Optional[Tuple[bool, str]]:
        """Parse '- [ ] ...' or '- [x] ...'; return (is_done, body) or None."""
        s = self.validator.unescape_brackets(self.validator.clean_zero_width(raw_line)).lstrip()
        if not (s.startswith("- ") or s.startswith("* ")):
            return None
        rest = s[2:].lstrip()
        if len(rest) < 4 or rest[0] != "[" or rest[2] != "]" or rest[1] not in (" ", "x", "X"):
            return None
        body = rest[3:].strip()
        return (rest[1] in ("x", "X"), body) if body else None

    def extract_explicit_task_id(self, body: str) -> Optional[str]:
        """Extract leading **[TASK-ID]**, `[TASK-ID]`, or [TASK-ID] token if present."""
        s = self.validator.unescape_brackets(body).strip()
        for w_open, w_close in (("**[", "]**"), ("`[", "]`"), ("[", "]")):
            if s.startswith(w_open):
                end_idx = s.find(w_close, len(w_open))
                if end_idx != -1:
                    cand = s[len(w_open):end_idx].strip()
                    if self.is_valid_id_token(cand):
                        return cand.upper()
        b_idx = s.find("**[")
        if 0 <= b_idx <= 20:
            end_idx = s.find("]**", b_idx + 3)
            if end_idx != -1:
                cand = s[b_idx + 3:end_idx].strip()
                if self.is_valid_id_token(cand):
                    return cand.upper()
        return None

    def get_existing_task_ids(self, todo_path: Path) -> Set[str]:
        """Return set of all explicit task IDs currently in todo_path."""
        if not todo_path.exists():
            return set()
        ids: Set[str] = set()
        for line in todo_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            parsed = self.parse_task_bullet(line)
            if parsed:
                tid = self.extract_explicit_task_id(parsed[1])
                if tid:
                    ids.add(tid)
        return ids

    def _parse_iso_date(self, raw: Optional[str]) -> Optional[datetime.date]:
        if not raw:
            return None
        try:
            return datetime.date.fromisoformat(raw.strip())
        except ValueError:
            return None

    def _extract_prose_date(self, text: str) -> Optional[datetime.date]:
        m_iso = self.ISO_DATE_RE.search(text)
        if m_iso:
            d = self._parse_iso_date(m_iso.group(0))
            if d and 2026 <= d.year <= 2030:
                return d
        m_pr = self.PROSE_DATE_RE.search(text)
        if m_pr:
            mon = self.MONTH_MAP.get(m_pr.group(1).lower().rstrip("."))
            if mon:
                try:
                    return datetime.date(int(m_pr.group(3)), mon, int(m_pr.group(2)))
                except ValueError:
                    return None
        return None

    def _extract_meta_tokens(self, text: str) -> Tuple[str, List[str]]:
        tokens: List[str] = []
        out_chars: List[str] = []
        i, n = 0, len(text)
        while i < n:
            has_bt = text[i] == "`" and i + 1 < n and text[i + 1] == "["
            if has_bt or text[i] == "[":
                open_pos = i + 1 if has_bt else i
                close_pos = text.find("]", open_pos + 1)
                if close_pos != -1 and (close_pos - open_pos) <= 80:
                    inner = text[open_pos + 1:close_pos].strip()
                    up = inner.upper()
                    if (
                        up == "GATE"
                        or up.startswith("AFTER:")
                        or up.startswith("START:")
                        or up.startswith("DUE:")
                        or up.startswith("DUR:")
                    ):
                        tokens.append(inner)
                        end_i = close_pos + 1
                        if has_bt and end_i < n and text[end_i] == "`":
                            end_i += 1
                        i = end_i
                        continue
            out_chars.append(text[i])
            i += 1
        return "".join(out_chars), tokens

    def parse_todos_file(self, todo_path: Path) -> List[TaskItem]:
        """Parse all checklist items from todo_path into TaskItem objects."""
        if not todo_path.exists():
            return []

        raw = todo_path.read_text(encoding="utf-8-sig", errors="replace")
        lines = self.validator.unescape_brackets(self.validator.clean_zero_width(raw)).splitlines()
        section = "General Tasks"
        tasks: List[TaskItem] = []
        used_ids: Set[str] = set()
        auto_idx = 1

        for raw_line in lines:
            s = raw_line.strip()
            if s.startswith("## ") or s.startswith("### "):
                section = s.lstrip("#").strip()
                continue
            parsed = self.parse_task_bullet(raw_line)
            if not parsed:
                continue

            done, body = parsed
            exp_id = self.extract_explicit_task_id(body)
            if exp_id and exp_id not in used_ids:
                task_id, has_exp = exp_id, True
            else:
                while f"ITEM-{auto_idx:02d}" in used_ids:
                    auto_idx += 1
                task_id, has_exp = f"ITEM-{auto_idx:02d}", False
                auto_idx += 1
            used_ids.add(task_id)

            clean_body = body
            for form in (f"**[{task_id}]**", f"`[{task_id}]`", f"[{task_id}]"):
                pos = clean_body.upper().find(form.upper())
                if 0 <= pos <= 4:
                    clean_body = (clean_body[:pos] + clean_body[pos + len(form):]).strip()
                    break

            clean_body, meta_tokens = self._extract_meta_tokens(clean_body)
            after_ids: List[str] = []
            exp_start: Optional[datetime.date] = None
            exp_due: Optional[datetime.date] = None
            dur_days = 1
            is_gate = ("GATE" in task_id) or ("HARD" in clean_body.upper() and "GATE" in clean_body.upper())

            for mtok in meta_tokens:
                up = mtok.upper()
                if up == "GATE":
                    is_gate = True
                elif up.startswith("AFTER:"):
                    for cand in mtok[6:].replace(",", " ").split():
                        c_up = cand.strip().upper()
                        if c_up and c_up != task_id:
                            after_ids.append(c_up)
                elif up.startswith("START:"):
                    exp_start = self._parse_iso_date(mtok[6:])
                elif up.startswith("DUE:"):
                    exp_due = self._parse_iso_date(mtok[4:])
                elif up.startswith("DUR:"):
                    val_s = mtok[4:].strip().lower()
                    unit = val_s[-1] if (val_s and val_s[-1] in ("d", "h", "w")) else "d"
                    if val_s and val_s[-1] in ("d", "h", "w"):
                        val_s = val_s[:-1].strip()
                    if val_s.isdigit():
                        v = max(1, int(val_s))
                        dur_days = max(1, (v + 7) // 8) if unit == "h" else (v * 7 if unit == "w" else v)

            if exp_start is None:
                m_inl_start = self.INLINE_START_RE.search(clean_body)
                if m_inl_start:
                    exp_start = self._parse_iso_date(m_inl_start.group(1))
            if exp_due is None:
                m_inl_due = self.INLINE_DUE_RE.search(clean_body)
                if m_inl_due:
                    exp_due = self._parse_iso_date(m_inl_due.group(1))

            clean_body = " ".join(clean_body.split()).strip(" -:")
            inferred = self._extract_prose_date(clean_body) if not (exp_start or exp_due) else None

            if clean_body.startswith("**") and "**" in clean_body[2:]:
                end_b = clean_body.find("**", 2)
                lead = clean_body[2:end_b].strip().rstrip(":")
                rest = clean_body[end_b + 2:].replace("**", "").replace("`", "").strip().lstrip(" -:")
                short_title = lead[:58]
                clean_desc = f"{lead}: {rest}" if rest else lead
            else:
                plain = clean_body.replace("**", "").replace("`", "").strip()
                short_title = (plain[:55] + "...") if len(plain) > 58 else plain
                clean_desc = plain

            tasks.append(
                TaskItem(
                    task_id=task_id,
                    section=section,
                    done=done,
                    raw_text=body,
                    short_title=short_title,
                    clean_desc=clean_desc,
                    after_ids=after_ids,
                    explicit_start=exp_start,
                    explicit_due=exp_due,
                    inferred_date=inferred,
                    dur_days=dur_days,
                    is_gate=is_gate,
                    has_explicit_id=has_exp,
                )
            )

        return tasks

    def compute_schedule(
        self, tasks: List[TaskItem], today: Optional[datetime.date] = None
    ) -> None:
        """Mutate tasks in place with topological start/end dates, blockers, and slips."""
        today = today or datetime.date.today()
        by_id: Dict[str, TaskItem] = {t.task_id: t for t in tasks}

        for t in tasks:
            t.after_ids = [pid for pid in t.after_ids if pid in by_id]
            t.open_blockers = [pid for pid in t.after_ids if not by_id[pid].done]
            for pid in t.after_ids:
                if t.task_id not in by_id[pid].dependents:
                    by_id[pid].dependents.append(t.task_id)

        in_dag = {t.task_id for t in tasks if t.after_ids or t.dependents}
        visiting: Set[str] = set()
        visited: Set[str] = set()

        def resolve(tid: str) -> None:
            if tid in visited or tid in visiting:
                return
            visiting.add(tid)
            t = by_id[tid]
            dep_end: Optional[datetime.date] = None
            for pid in t.after_ids:
                resolve(pid)
                p_end = by_id[pid].calc_end
                if p_end and (dep_end is None or p_end > dep_end):
                    dep_end = p_end

            anchor_due = t.explicit_due or t.inferred_date
            if t.explicit_start or anchor_due or dep_end or (tid in in_dag):
                t.scheduled = True
                if t.explicit_start:
                    start_d = max(t.explicit_start, dep_end) if dep_end else t.explicit_start
                elif dep_end:
                    start_d = dep_end
                elif anchor_due:
                    start_d = anchor_due - datetime.timedelta(days=max(0, t.dur_days - 1))
                else:
                    start_d = today

                t.calc_start = start_d
                t.calc_end = start_d + datetime.timedelta(days=max(1, t.dur_days))
                if t.explicit_due:
                    inc_finish = t.calc_end - datetime.timedelta(days=1)
                    if inc_finish > t.explicit_due:
                        t.slip_days = (inc_finish - t.explicit_due).days

            visiting.remove(tid)
            visited.add(tid)

        for t in tasks:
            resolve(t.task_id)
