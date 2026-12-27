"""Append-only workspace test and MetaMedia canary health JSONL ledger."""

import datetime
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # BaseWorkspacePaths  # noqa: E402


class TestHealthLedger:
    """Persists timestamped test/canary runs with onset and sparkline rollups."""

    STATUS_PASS = "PASS"
    STATUS_FAIL = "FAIL"
    STATUS_HEALTHY = "HEALTHY"
    STATUS_UPSTREAM_REMOVED = "UPSTREAM_REMOVED"
    STATUS_PARSER_BROKEN = "PARSER_BROKEN"
    STATUS_UNRUN = "UNRUN"
    DEFAULT_DAYS = 7
    DEFAULT_SPARKLINE_POINTS = 14

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        history_path: Optional[Path | str] = None,
        clock_fn: Callable[[], float] = time.time,
        git_sha_fn: Optional[Callable[[Path], str]] = None,
    ) -> None:
        """Bind workspace root, gitignored JSONL path, clock, and git SHA seam."""
        self._root = workspace.BaseWorkspacePaths.resolveWorkspaceRoot(
            anchor_file=Path(__file__),
            projects_root=projects_root,
        )
        if history_path is not None:
            self._history_path = Path(history_path).expanduser().resolve()
        else:
            self._history_path = (
                self._root / "tasks" / "data" / "health" / "test_history.jsonl"
            ).resolve()
        self._clock_fn = clock_fn
        self._git_sha_fn = git_sha_fn if git_sha_fn is not None else self._defaultGitSha

    @staticmethod
    def _defaultGitSha(root: Path) -> str:
        """Read short HEAD commit SHA from git or return 'unknown'."""
        try:
            proc = subprocess.run(
                ["git", "-C", root.as_posix(), "rev-parse", "--short=12", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            sha = (proc.stdout or "").strip()
            return sha if proc.returncode == 0 and sha else "unknown"
        except (OSError, subprocess.SubprocessError):
            return "unknown"

    def historyPath(self) -> Path:
        """Return resolved gitignored test_history.jsonl path."""
        return self._history_path

    def resolveGitSha(self) -> str:
        """Resolve current short git commit SHA via injected git_sha_fn."""
        sha = str(self._git_sha_fn(self._root) or "").strip()
        return sha or "unknown"

    @classmethod
    def statusTone(cls, raw_status: Any) -> str:
        """Map PASS/HEALTHY to green, UPSTREAM_REMOVED to amber, FAIL/BROKEN red."""
        norm = str(raw_status or cls.STATUS_UNRUN).strip().upper()
        if norm in (cls.STATUS_PASS, cls.STATUS_HEALTHY):
            return "green"
        if norm == cls.STATUS_UPSTREAM_REMOVED:
            return "amber"
        if norm in (cls.STATUS_FAIL, cls.STATUS_PARSER_BROKEN, "ERROR"):
            return "red"
        return "muted"

    @classmethod
    def _normalizeProjectRow(cls, raw: Mapping[str, Any]) -> Dict[str, Any]:
        """Normalize one per-project unit-test entry."""
        ok = bool(raw.get("ok", False))
        status = str(raw.get("status") or (cls.STATUS_PASS if ok else cls.STATUS_FAIL)).upper()
        return {
            "project": str(raw.get("project") or "").strip(),
            "status": status,
            "ok": status == cls.STATUS_PASS,
            "test_count": int(raw.get("test_count") or 0),
            "duration_sec": round(float(raw.get("duration_sec") or 0.0), 3),
            "summary": str(raw.get("summary") or "")[:180],
        }

    @classmethod
    def _normalizeCanaryRow(cls, raw: Mapping[str, Any]) -> Dict[str, Any]:
        """Normalize one per-domain MetaMedia canary entry."""
        passed = int(raw.get("passed") or 0)
        failed = int(raw.get("failed") or 0)
        total = int(raw.get("total") or (passed + failed))
        verdict = str(raw.get("verdict") or raw.get("classification") or "").strip().upper()
        if not verdict:
            if total <= 0:
                verdict = cls.STATUS_UNRUN
            elif failed <= 0:
                verdict = cls.STATUS_HEALTHY
            elif failed == 1 and total >= 3:
                verdict = cls.STATUS_UPSTREAM_REMOVED
            else:
                verdict = cls.STATUS_PARSER_BROKEN
        return {
            "domain": str(raw.get("domain") or "").strip().lower(),
            "hostname": str(raw.get("hostname") or "").strip(),
            "extractor": str(raw.get("extractor") or "").strip(),
            "extractor_class": str(raw.get("extractor_class") or "-").strip(),
            "verdict": verdict,
            "passed": passed,
            "failed": failed,
            "total": total,
            "failed_urls": [str(u) for u in (raw.get("failed_urls") or ()) if str(u).strip()],
        }

    def recordRun(
        self,
        projects: Sequence[Mapping[str, Any]] = (),
        canaries: Sequence[Mapping[str, Any]] = (),
        kind: str = "sweep",
        duration_sec: float = 0.0,
        commit_sha: Optional[str] = None,
        recorded_epoch: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Append one timestamped health snapshot line to test_history.jsonl."""
        epoch = float(self._clock_fn() if recorded_epoch is None else recorded_epoch)
        dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
        rec_at = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        sha = str(commit_sha).strip() if commit_sha else self.resolveGitSha()
        proj_rows = [
            row for row in (self._normalizeProjectRow(p) for p in projects) if row["project"]
        ]
        can_rows = [
            row for row in (self._normalizeCanaryRow(c) for c in canaries) if row["domain"]
        ]
        proj_ok = all(r["ok"] for r in proj_rows)
        can_ok = all(r["verdict"] != self.STATUS_PARSER_BROKEN for r in can_rows)
        record: Dict[str, Any] = {
            "recorded_at": rec_at,
            "recorded_epoch": round(epoch, 3),
            "commit_sha": sha,
            "kind": str(kind or "sweep"),
            "ok": bool(proj_ok and can_ok),
            "duration_sec": round(max(0.0, float(duration_sec)), 3),
            "projects": proj_rows,
            "canaries": can_rows,
        }
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._history_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        return record

    def loadRecords(
        self,
        days: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Stream JSONL history records filtered by optional trailing days/limit."""
        if not self._history_path.is_file():
            return []
        cutoff_epoch: Optional[float] = None
        if days is not None and int(days) > 0:
            cutoff_epoch = float(self._clock_fn()) - (int(days) * 86400.0)
        rows: List[Dict[str, Any]] = []
        for raw_line in self._history_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            rec_epoch = rec.get("recorded_epoch")
            if cutoff_epoch is not None and isinstance(rec_epoch, (int, float)):
                if float(rec_epoch) < cutoff_epoch:
                    continue
            rows.append(rec)
        if limit is not None and int(limit) > 0:
            return rows[-int(limit) :]
        return rows

    @classmethod
    def computeOnset(
        cls,
        history_rows: Sequence[Mapping[str, Any]],
        status_key: str = "status",
    ) -> Dict[str, Any]:
        """Find first failing timestamp and commit SHA of current failure streak."""
        if not history_rows:
            return {
                "first_failing_at": None,
                "first_failing_sha": None,
                "failing_streak": 0,
            }
        latest_tone = cls.statusTone(history_rows[-1].get(status_key))
        if latest_tone in ("green", "muted"):
            return {
                "first_failing_at": None,
                "first_failing_sha": None,
                "failing_streak": 0,
            }
        first_at = history_rows[-1].get("recorded_at")
        first_sha = history_rows[-1].get("commit_sha")
        streak = 0
        for row in reversed(history_rows):
            tone = cls.statusTone(row.get(status_key))
            if tone in ("amber", "red"):
                streak += 1
                first_at = row.get("recorded_at")
                first_sha = row.get("commit_sha")
            else:
                break
        return {
            "first_failing_at": first_at,
            "first_failing_sha": first_sha,
            "failing_streak": streak,
        }

    @classmethod
    def buildSparklineSeries(
        cls,
        history_rows: Sequence[Mapping[str, Any]],
        status_key: str = "status",
        max_points: int = DEFAULT_SPARKLINE_POINTS,
    ) -> List[Dict[str, Any]]:
        """Project bounded chronological sparkline points with color tones."""
        cap = max(1, int(max_points))
        tail = list(history_rows[-cap:])
        return [
            {
                "recorded_at": row.get("recorded_at"),
                "status": str(row.get(status_key) or cls.STATUS_UNRUN).upper(),
                "tone": cls.statusTone(row.get(status_key)),
            }
            for row in tail
        ]

    @classmethod
    def buildRepairPrompt(
        cls,
        kind: str,
        target: str,
        latest_entry: Mapping[str, Any],
        onset: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Synthesize a concise backtick-free repair prompt with onset context."""
        onset_at = (onset or {}).get("first_failing_at") or "unknown"
        onset_sha = (onset or {}).get("first_failing_sha") or "unknown"
        if kind == "canary":
            verdict = str(latest_entry.get("verdict") or cls.STATUS_UNRUN)
            ext_cls = str(latest_entry.get("extractor_class") or "-")
            failed = int(latest_entry.get("failed") or 0)
            total = int(latest_entry.get("total") or 0)
            urls = list(latest_entry.get("failed_urls") or ())
            url_note = f" Failed URLs: {', '.join(urls[:3])}." if urls else ""
            action = (
                "Refresh or replace removed upstream canary URLs in media/data/sites.json."
                if verdict == cls.STATUS_UPSTREAM_REMOVED
                else f"Diagnose and repair {ext_cls} extractor parsing for {target}."
            )
            return (
                f"Repair MetaMedia canary {target} ({verdict}, {failed}/{total} failed; "
                f"onset {onset_at} at commit {onset_sha}). {action}{url_note} "
                f"Reproduce with: python3 media/lib/python/mxy/media/sites/"
                f"CanaryHealthAdapter.py --mode live --domain {target}"
            )
        summary = str(latest_entry.get("summary") or "unit test failure").strip()
        return (
            f"Repair failing unit test suite for project {target} "
            f"(onset {onset_at} at commit {onset_sha}; latest: {summary}). "
            f"Reproduce with: python3 tasks/bin/run_tests.py {target}"
        )

    def summarizeHealth(
        self,
        days: int = DEFAULT_DAYS,
        expected_projects: Optional[Iterable[str]] = None,
        expected_domains: Optional[Iterable[str]] = None,
    ) -> Dict[str, Any]:
        """Build 7-day workspace test and MetaMedia canary health summary."""
        records = self.loadRecords(days=days)
        proj_hist: Dict[str, List[Dict[str, Any]]] = {}
        can_hist: Dict[str, List[Dict[str, Any]]] = {}
        for rec in records:
            rec_at = rec.get("recorded_at")
            sha = rec.get("commit_sha")
            for p_row in rec.get("projects") or ():
                name = str(p_row.get("project") or "").strip()
                if name:
                    proj_hist.setdefault(name, []).append(
                        {**p_row, "recorded_at": rec_at, "commit_sha": sha}
                    )
            for c_row in rec.get("canaries") or ():
                dom = str(c_row.get("domain") or "").strip().lower()
                if dom:
                    can_hist.setdefault(dom, []).append(
                        {**c_row, "recorded_at": rec_at, "commit_sha": sha}
                    )

        proj_names = sorted(
            set(proj_hist.keys())
            | {str(p).strip() for p in (expected_projects or ()) if str(p).strip()}
        )
        dom_names = sorted(
            set(can_hist.keys())
            | {str(d).strip().lower() for d in (expected_domains or ()) if str(d).strip()}
        )

        proj_tiles = [self._buildProjectTile(name, proj_hist.get(name, [])) for name in proj_names]
        can_tiles = [self._buildCanaryTile(dom, can_hist.get(dom, [])) for dom in dom_names]
        latest_rec = records[-1] if records else None
        kpis = {
            "project_count": len(proj_tiles),
            "projects_passing": sum(1 for t in proj_tiles if t["tone"] == "green"),
            "projects_failing": sum(1 for t in proj_tiles if t["tone"] == "red"),
            "domain_count": len(can_tiles),
            "domains_healthy": sum(1 for t in can_tiles if t["verdict"] == self.STATUS_HEALTHY),
            "domains_upstream_removed": sum(
                1 for t in can_tiles if t["verdict"] == self.STATUS_UPSTREAM_REMOVED
            ),
            "domains_parser_broken": sum(
                1 for t in can_tiles if t["verdict"] == self.STATUS_PARSER_BROKEN
            ),
            "history_records": len(records),
        }
        return {
            "ok": kpis["projects_failing"] == 0 and kpis["domains_parser_broken"] == 0,
            "days": int(days),
            "history_path": self._history_path.as_posix(),
            "last_recorded_at": latest_rec.get("recorded_at") if latest_rec else None,
            "last_commit_sha": latest_rec.get("commit_sha") if latest_rec else None,
            "kpis": kpis,
            "projects": proj_tiles,
            "canaries": can_tiles,
        }

    def _buildProjectTile(
        self, name: str, hist: Sequence[Mapping[str, Any]]
    ) -> Dict[str, Any]:
        """Assemble one project tile with onset, sparkline, and repair prompt."""
        latest = dict(hist[-1]) if hist else {
            "project": name,
            "status": self.STATUS_UNRUN,
            "ok": False,
            "test_count": 0,
            "duration_sec": 0.0,
            "summary": "not yet run",
            "recorded_at": None,
            "commit_sha": None,
        }
        onset = self.computeOnset(hist, status_key="status")
        tone = self.statusTone(latest.get("status"))
        return {
            "project": name,
            "status": str(latest.get("status") or self.STATUS_UNRUN).upper(),
            "tone": tone,
            "test_count": int(latest.get("test_count") or 0),
            "duration_sec": float(latest.get("duration_sec") or 0.0),
            "summary": str(latest.get("summary") or ""),
            "recorded_at": latest.get("recorded_at"),
            "commit_sha": latest.get("commit_sha"),
            "onset": onset,
            "sparkline": self.buildSparklineSeries(hist, status_key="status"),
            "repair_prompt": self.buildRepairPrompt("project", name, latest, onset),
        }

    def _buildCanaryTile(
        self, domain: str, hist: Sequence[Mapping[str, Any]]
    ) -> Dict[str, Any]:
        """Assemble one MetaMedia canary row with onset, sparkline, and prompt."""
        latest = dict(hist[-1]) if hist else {
            "domain": domain,
            "hostname": "",
            "extractor": "",
            "extractor_class": "-",
            "verdict": self.STATUS_UNRUN,
            "passed": 0,
            "failed": 0,
            "total": 0,
            "failed_urls": [],
            "recorded_at": None,
            "commit_sha": None,
        }
        onset = self.computeOnset(hist, status_key="verdict")
        verdict = str(latest.get("verdict") or self.STATUS_UNRUN).upper()
        return {
            "domain": domain,
            "hostname": str(latest.get("hostname") or ""),
            "extractor": str(latest.get("extractor") or ""),
            "extractor_class": str(latest.get("extractor_class") or "-"),
            "verdict": verdict,
            "tone": self.statusTone(verdict),
            "passed": int(latest.get("passed") or 0),
            "failed": int(latest.get("failed") or 0),
            "total": int(latest.get("total") or 0),
            "failed_urls": list(latest.get("failed_urls") or ()),
            "recorded_at": latest.get("recorded_at"),
            "commit_sha": latest.get("commit_sha"),
            "onset": onset,
            "sparkline": self.buildSparklineSeries(hist, status_key="verdict"),
            "repair_prompt": self.buildRepairPrompt("canary", domain, latest, onset),
        }
