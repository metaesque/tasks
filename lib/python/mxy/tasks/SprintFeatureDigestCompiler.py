"""Compiles <=80-col zero-backtick operator feature digests from completed sprints."""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import os
import re
import tempfile
import textwrap
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core import workspace  # AtomicFileWriter
from .SprintStateLedger import SprintStateLedger
from .WorkspaceCliIndex import WorkspaceCliIndex
from .WorkspacePaths import WorkspacePaths

_BACKTICK = chr(96)
_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_BOLD_BULLET_RE = re.compile(r"^\*\*([^*]+?)\*\*:?\s*(.*)$")
_SPRINT_ID_REF_RE = re.compile(r"\bSprint\s+([A-Za-z0-9_.-]+)\b", re.IGNORECASE)
_DEFAULT_DAYS = 7
_MAX_COLS = 80


def _parseIsoDate(raw_val: str) -> str:
    """Validate a YYYY-MM-DD CLI filter argument and return normalized ISO date."""
    clean = str(raw_val or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", clean):
        raise argparse.ArgumentTypeError(
            f"Invalid date {raw_val!r}; expected YYYY-MM-DD."
        )
    try:
        date.fromisoformat(clean)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid calendar date {raw_val!r}: {exc}"
        ) from exc
    return clean


def _parsePosInt(raw_val: str) -> int:
    """Validate a positive integer (>= 1) CLI argument."""
    try:
        val = int(str(raw_val or "").strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid integer {raw_val!r}; expected >= 1."
        ) from exc
    if val < 1:
        raise argparse.ArgumentTypeError(
            f"Invalid value {raw_val!r}; expected >= 1."
        )
    return val


class SprintFeatureDigestCompiler:
    """Scans completed sprint ledgers, changelogs, and CLI indexes into a digest."""

    def __init__(
        self,
        paths: WorkspacePaths,
        ledger_store: Optional[SprintStateLedger] = None,
        cli_index: Optional[WorkspaceCliIndex] = None,
        today_fn: Optional[Callable[[], date]] = None,
    ) -> None:
        """Bind WorkspacePaths, SprintStateLedger, WorkspaceCliIndex, and clock."""
        self.paths = paths
        self.store = ledger_store or SprintStateLedger(paths)
        self.projects_root = Path(
            getattr(paths, "projects_root", paths.sprints_dir.parents[2])
        ).resolve()
        self.cli_index = cli_index or WorkspaceCliIndex.fromRoot(self.projects_root)
        self.today_fn: Callable[[], date] = today_fn or date.today

    @classmethod
    def sanitizeText(cls, raw: str) -> str:
        """Collapse whitespace and strip all backticks from prose text."""
        text = str(raw or "").replace(_BACKTICK, "")
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def parseChangelog(cls, text: str, project: str = "") -> List[Dict[str, Any]]:
        """Parse H2 sections and bold feature bullets from a CHANGELOG.md file."""
        sections: List[Dict[str, Any]] = []
        cur_heading = ""
        cur_lines: List[str] = []

        def _flush() -> None:
            if not cur_heading:
                return
            sections.append(cls._buildSection(cur_heading, cur_lines, project))

        for line in str(text or "").splitlines():
            m = _H2_RE.match(line.strip())
            if m:
                _flush()
                cur_heading = cls.sanitizeText(m.group(1))
                cur_lines = []
            elif cur_heading:
                cur_lines.append(line)
        _flush()
        return sections

    def compileDigest(
        self,
        days: Optional[int] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: Optional[int] = None,
        projects: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """Compile structured feature digest payload for matching completed sprints."""
        eff_days, eff_since, eff_until = self._resolveWindow(days, since, until, limit)
        proj_filter = {
            str(p).strip().lower() for p in (projects or ()) if str(p).strip()
        }
        changelogs = self._loadAllChangelogs()
        entries: List[Dict[str, Any]] = []

        for ledger, done_date in self._iterCompletedLedgers():
            if eff_since and done_date < eff_since:
                continue
            if eff_until and done_date > eff_until:
                continue
            t_projs = self._resolveLedgerProjects(ledger)
            if proj_filter and not (proj_filter & {p.lower() for p in t_projs}):
                continue
            entries.append(self._compileSprintEntry(ledger, done_date, t_projs, changelogs))
            if limit is not None and len(entries) >= int(limit):
                break

        covered_projs = sorted({p for e in entries for p in e.get("projects") or []})
        return {
            "ok": True,
            "generated_on": self.today_fn().isoformat(),
            "window": {
                "days": eff_days,
                "since": eff_since,
                "until": eff_until,
                "limit": limit,
                "projects": sorted(proj_filter),
            },
            "sprint_count": len(entries),
            "projects": covered_projs,
            "sprints": entries,
        }

    def renderMarkdown(
        self,
        digest: Mapping[str, Any],
        max_cols: int = _MAX_COLS,
        output_rel: Optional[str] = None,
    ) -> str:
        """Render digest payload as an <=80-col zero-backtick operator guide."""
        width = max(40, int(max_cols))
        win = digest.get("window") or {}
        lines: List[str] = []
        lines.extend(self._wrapLine("# Recent Workspace Features", width))
        lines.extend(self._wrapLine(self._formatWindowLine(win, digest), width))
        projs_str = ", ".join(digest.get("projects") or []) or "none"
        count = int(digest.get("sprint_count") or 0)
        lines.extend(
            self._wrapLine(f"Sprints : {count} completed | Projects: {projs_str}", width)
        )
        if output_rel:
            lines.extend(self._wrapLine(f"Output  : {self.sanitizeText(output_rel)}", width))

        sprints = digest.get("sprints") or []
        if not sprints:
            lines.append("")
            lines.extend(
                self._wrapLine("No completed sprints matched the requested window.", width)
            )
            return "\n".join(lines) + "\n"

        for entry in sprints:
            lines.append("")
            lines.extend(self._renderSprintBlock(entry, width))
        return "\n".join(lines) + "\n"

    def writeDigest(
        self,
        rendered: str,
        output_path: Optional[Path | str] = None,
    ) -> Path:
        """Atomically write rendered digest to output_path or RECENT_FEATURES.md."""
        target = (
            Path(output_path).expanduser().resolve()
            if output_path
            else (self.paths.sprints_dir.parent / "RECENT_FEATURES.md").resolve()
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        writer = workspace.AtomicFileWriter
        fn = getattr(writer, "write_text", None) or getattr(writer, "writeText", None)
        if callable(fn):
            fn(target, rendered)
        else:
            fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(rendered)
                os.replace(tmp_name, target)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise
        return target

    @classmethod
    def registerSubcommand(
        cls, subparsers: Any, shared_parent: argparse.ArgumentParser
    ) -> argparse.ArgumentParser:
        """Register the digest subcommand on chatx_sprint.py argparse subparsers."""
        p = subparsers.add_parser(
            "digest",
            parents=[shared_parent],
            help="Compile <=80-col operator feature guide from completed sprints.",
        )
        p.add_argument(
            "--days",
            type=_parsePosInt,
            default=None,
            metavar="N",
            help="Rolling inclusive calendar-day window (default 7 when --since/-n absent).",
        )
        p.add_argument(
            "--since",
            "--start",
            dest="since",
            type=_parseIsoDate,
            default=None,
            metavar="YYYY-MM-DD",
            help="Include sprints completed on or after YYYY-MM-DD.",
        )
        p.add_argument(
            "--until",
            "--end",
            dest="until",
            type=_parseIsoDate,
            default=None,
            metavar="YYYY-MM-DD",
            help="Include sprints completed on or before YYYY-MM-DD.",
        )
        p.add_argument(
            "-n",
            "--limit",
            dest="limit",
            type=_parsePosInt,
            default=None,
            metavar="N",
            help="Limit digest to newest N matching completed sprints.",
        )
        p.add_argument(
            "-p",
            "--project",
            dest="projects",
            action="append",
            default=None,
            metavar="SLUG",
            help="Filter completed sprints to project slug (repeatable).",
        )
        p.add_argument(
            "--write",
            action="store_true",
            default=False,
            help="Write digest atomically to tasks/data/RECENT_FEATURES.md.",
        )
        p.add_argument(
            "-o",
            "--output",
            dest="output_path",
            default=None,
            metavar="PATH",
            help="Write digest atomically to explicit output file path.",
        )
        p.add_argument(
            "-q",
            "--quiet",
            action="store_true",
            default=False,
            help="Suppress stdout guide when --write or --output is set.",
        )
        return p

    @classmethod
    def runCliCommand(
        cls,
        ns: argparse.Namespace,
        store: SprintStateLedger,
        json_output: bool,
        out: Any,
        err: Any,
        today_fn: Optional[Callable[[], date]] = None,
    ) -> int:
        """Execute chatx_sprint.py digest subcommand and return POSIX exit code."""
        since_val = getattr(ns, "since", None)
        until_val = getattr(ns, "until", None)
        if since_val and until_val and since_val > until_val:
            msg = f"Start date {since_val} cannot be after end date {until_val}."
            if json_output:
                out.write(json.dumps({"ok": False, "error": msg}, indent=2) + "\n")
            else:
                err.write(msg + "\n")
            return 1

        compiler = cls(store.paths, ledger_store=store, today_fn=today_fn)
        digest = compiler.compileDigest(
            days=getattr(ns, "days", None),
            since=since_val,
            until=until_val,
            limit=getattr(ns, "limit", None),
            projects=getattr(ns, "projects", None) or (),
        )
        out_arg = getattr(ns, "output_path", None)
        do_write = bool(getattr(ns, "write", False)) or bool(out_arg)
        written_path: Optional[Path] = None
        output_rel: Optional[str] = None
        if do_write:
            target_p = (
                Path(out_arg).expanduser().resolve()
                if out_arg
                else (store.paths.sprints_dir.parent / "RECENT_FEATURES.md").resolve()
            )
            try:
                output_rel = target_p.relative_to(compiler.projects_root).as_posix()
            except ValueError:
                output_rel = str(target_p)

        rendered = compiler.renderMarkdown(digest, output_rel=output_rel)
        if do_write:
            written_path = compiler.writeDigest(rendered, output_path=out_arg)
            digest["output_path"] = str(written_path)

        if json_output:
            out.write(json.dumps(digest, indent=2) + "\n")
        elif not (bool(getattr(ns, "quiet", False)) and do_write):
            out.write(rendered)
        return 0

    def _resolveWindow(
        self,
        days: Optional[int],
        since: Optional[str],
        until: Optional[str],
        limit: Optional[int],
    ) -> Tuple[Optional[int], Optional[str], Optional[str]]:
        """Compute effective (days, since, until) filter bounds."""
        eff_days = days
        if eff_days is None and since is None and until is None and limit is None:
            eff_days = _DEFAULT_DAYS
        eff_since = since
        if eff_days is not None:
            cutoff = (self.today_fn() - timedelta(days=int(eff_days) - 1)).isoformat()
            eff_since = max(eff_since, cutoff) if eff_since else cutoff
        return eff_days, eff_since, until

    def _iterCompletedLedgers(self) -> List[Tuple[Dict[str, Any], str]]:
        """Load COMPLETED sprint ledgers sorted newest-first by completion date."""
        sprints_dir = self.paths.sprints_dir
        if not sprints_dir.is_dir():
            return []
        found: List[Tuple[str, float, str, Dict[str, Any]]] = []
        for path in sorted(sprints_dir.glob("*.json")):
            if not path.is_file() or path.name.endswith((".tmp", ".bak")):
                continue
            led = self.store.load_ledger(path.stem)
            if not isinstance(led, dict) or not led.get("sprint_id"):
                continue
            done_date = self._extractCompletedDate(led)
            if not done_date:
                continue
            found.append((
                done_date,
                float(led.get("updated_epoch") or 0.0),
                str(led.get("sprint_id") or ""),
                led,
            ))
        found.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [(item[3], item[0]) for item in found]

    @staticmethod
    def _extractCompletedDate(ledger: Mapping[str, Any]) -> Optional[str]:
        """Extract YYYY-MM-DD completion date for COMPLETED sprint ledgers."""
        if str(ledger.get("status") or "").strip().upper() != "COMPLETED":
            return None
        candidates: List[str] = []
        for key in ("completed_at", "finished_at"):
            if ledger.get(key):
                candidates.append(str(ledger[key]).strip())
        batches = ledger.get("batches")
        if isinstance(batches, list):
            b_dates = [
                str(b["completed_at"]).strip()
                for b in batches
                if isinstance(b, dict) and b.get("completed_at")
            ]
            if b_dates:
                candidates.append(max(b_dates))
        if ledger.get("updated_at"):
            candidates.append(str(ledger["updated_at"]).strip())
        for raw_ts in candidates:
            m = _ISO_DATE_RE.match(raw_ts)
            if m:
                return m.group(1)
        return None

    def _loadAllChangelogs(self) -> Dict[str, List[Dict[str, Any]]]:
        """Parse docs/CHANGELOG.md across all immediate sibling project dirs."""
        parsed: Dict[str, List[Dict[str, Any]]] = {}
        if not self.projects_root.is_dir():
            return parsed
        for child in sorted(self.projects_root.iterdir()):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            cl_path = child / "docs" / "CHANGELOG.md"
            if not cl_path.is_file():
                continue
            try:
                text = cl_path.read_text("utf-8")
            except OSError:
                continue
            parsed[child.name] = self.parseChangelog(text, project=child.name)
        return parsed

    @classmethod
    def _buildSection(
        cls, heading: str, body_lines: Sequence[str], project: str
    ) -> Dict[str, Any]:
        """Extract sprint IDs, date, and bullets from one CHANGELOG H2 section."""
        raw_body = "\n".join(body_lines)
        clean_body = cls.sanitizeText(raw_body)
        sprint_ids = [m.group(1) for m in _SPRINT_ID_REF_RE.finditer(heading)]
        for m in _SPRINT_ID_REF_RE.finditer(clean_body):
            if m.group(1) not in sprint_ids:
                sprint_ids.append(m.group(1))
        m_dt = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", heading)
        bullets = cls._extractBullets(body_lines)
        return {
            "project": project,
            "heading": heading,
            "date": m_dt.group(1) if m_dt else None,
            "sprint_ids": sprint_ids,
            "bullets": bullets,
            "raw_text": clean_body,
        }

    @classmethod
    def _extractBullets(cls, body_lines: Sequence[str]) -> List[Dict[str, str]]:
        """Collect top-level Markdown bullet items with bold lead-ins stripped."""
        items: List[str] = []
        cur: List[str] = []
        for raw in body_lines:
            if raw.startswith("- "):
                if cur:
                    items.append(" ".join(cur))
                cur = [raw[2:].strip()]
            elif cur and (raw.startswith("  ") or raw.startswith("\t")):
                cur.append(raw.strip())
            elif cur and not raw.strip():
                items.append(" ".join(cur))
                cur = []
        if cur:
            items.append(" ".join(cur))

        bullets: List[Dict[str, str]] = []
        for raw_item in items:
            m = _BOLD_BULLET_RE.match(raw_item)
            if m:
                lead = cls.sanitizeText(m.group(1)).rstrip(":")
                detail = cls.sanitizeText(m.group(2))
                bullets.append({"lead": lead, "detail": detail})
            else:
                bullets.append({"lead": "", "detail": cls.sanitizeText(raw_item)})
        return bullets

    def _compileSprintEntry(
        self,
        ledger: Mapping[str, Any],
        done_date: str,
        projects: Sequence[str],
        changelogs: Mapping[str, List[Dict[str, Any]]],
    ) -> Dict[str, Any]:
        """Combine ledger fields, matching changelog bullets, and CLI commands."""
        sid = str(ledger.get("sprint_id") or "")
        title = self.sanitizeText(str(ledger.get("title") or sid))
        batches = ledger.get("batches") if isinstance(ledger.get("batches"), list) else []
        expected_files: List[str] = []
        batch_titles: List[str] = []
        for b in batches:
            if not isinstance(b, Mapping):
                continue
            bt = self.sanitizeText(str(b.get("title") or ""))
            if bt:
                batch_titles.append(bt)
            for fp in b.get("expected_files") or []:
                s_fp = str(fp).strip()
                if s_fp and s_fp not in expected_files:
                    expected_files.append(s_fp)

        matched_sections = self._matchChangelogSections(sid, projects, changelogs)
        features = self._collectFeatures(matched_sections, batch_titles)
        cl_text = " ".join(s.get("raw_text") or "" for s in matched_sections)
        manual_actions = ledger.get("manual_actions") or []
        commands = self.cli_index.matchCommands(
            target_projects=projects,
            expected_files=expected_files,
            changelog_text=f"{title} {cl_text}",
            manual_actions=manual_actions,
            max_commands=6,
        )
        return {
            "sprint_id": sid,
            "completed_date": done_date,
            "title": title,
            "projects": list(projects),
            "features": features,
            "commands": commands,
            "changelog_matched": bool(matched_sections),
        }

    @staticmethod
    def _resolveLedgerProjects(ledger: Mapping[str, Any]) -> List[str]:
        """Return deduplicated project slugs from target_projects or batch files."""
        projs: List[str] = []
        for p in ledger.get("target_projects") or []:
            s = str(p).strip()
            if s and s not in projs:
                projs.append(s)
        if projs:
            return projs
        for b in ledger.get("batches") or []:
            if not isinstance(b, Mapping):
                continue
            for fp in b.get("expected_files") or []:
                parts = str(fp).strip().split("/")
                if len(parts) > 1 and parts[0] and parts[0] not in projs:
                    projs.append(parts[0])
        return projs

    @staticmethod
    def _matchChangelogSections(
        sprint_id: str,
        projects: Sequence[str],
        changelogs: Mapping[str, List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        """Match sprint_id against sibling project CHANGELOG.md sections."""
        want = sprint_id.strip().lower()
        if not want:
            return []
        scan_order = list(projects) + [p for p in sorted(changelogs) if p not in projects]
        matched: List[Dict[str, Any]] = []
        for proj in scan_order:
            for sec in changelogs.get(proj, []):
                ids_lower = [x.lower() for x in sec.get("sprint_ids") or []]
                if want in ids_lower or re.search(
                    rf"(?<![A-Za-z0-9_-]){re.escape(want)}(?![A-Za-z0-9_-])",
                    str(sec.get("heading") or "").lower(),
                ):
                    matched.append(sec)
        return matched

    @classmethod
    def _collectFeatures(
        cls,
        sections: Sequence[Mapping[str, Any]],
        batch_titles: Sequence[str],
    ) -> List[str]:
        """Collect concise feature highlights from changelogs or batch titles."""
        features: List[str] = []
        for sec in sections:
            for b in sec.get("bullets") or []:
                lead = str(b.get("lead") or "").strip()
                detail = str(b.get("detail") or "").strip()
                if detail:
                    first_sent = detail.split(". ")[0].rstrip(".")
                    text = f"{lead}: {first_sent}." if lead else f"{first_sent}."
                else:
                    text = lead
                text = cls.sanitizeText(text)
                if text and text not in features:
                    features.append(text)
        if not features:
            for bt in batch_titles:
                if bt and bt not in features:
                    features.append(bt)
        return features[:6]

    @classmethod
    def _formatWindowLine(
        cls, win: Mapping[str, Any], digest: Mapping[str, Any]
    ) -> str:
        """Format the summary Window metadata header line."""
        parts: List[str] = []
        since_v = win.get("since")
        until_v = win.get("until") or digest.get("generated_on")
        if since_v:
            parts.append(f"{since_v} .. {until_v}")
        elif win.get("until"):
            parts.append(f"up to {win['until']}")
        else:
            parts.append(f"through {digest.get('generated_on')}")
        meta: List[str] = []
        if win.get("days") is not None:
            meta.append(f"days={win['days']}")
        if win.get("limit") is not None:
            meta.append(f"limit={win['limit']}")
        if meta:
            parts.append("(" + ", ".join(meta) + ")")
        return "Window  : " + " ".join(parts)

    @classmethod
    def _renderSprintBlock(
        cls, entry: Mapping[str, Any], width: int
    ) -> List[str]:
        """Render one sprint section strictly within width columns."""
        projs = ", ".join(entry.get("projects") or []) or "workspace"
        hdr = f"## {entry.get('completed_date')} | {entry.get('sprint_id')} [{projs}]"
        lines = cls._wrapLine(hdr, width)
        lines.extend(cls._wrapLine(f"Title: {entry.get('title')}", width, sub="  "))

        feats = entry.get("features") or []
        if feats:
            lines.append("Features:")
            for feat in feats:
                lines.extend(cls._wrapLine(f"- {feat}", width, sub="  "))

        cmds = entry.get("commands") or []
        if cmds:
            lines.append("Commands:")
            for cmd in cmds:
                lines.extend(cls._wrapLine(f"- {cmd}", width, sub="  "))
        return lines

    @classmethod
    def _wrapLine(cls, text: str, width: int, sub: str = "") -> List[str]:
        """Wrap one backtick-free line to <= width columns."""
        clean = cls.sanitizeText(text)
        if not clean:
            return [""]
        wrapped = textwrap.wrap(
            clean,
            width=width,
            subsequent_indent=sub,
            break_long_words=True,
            break_on_hyphens=False,
        )
        return wrapped or [clean[:width]]
