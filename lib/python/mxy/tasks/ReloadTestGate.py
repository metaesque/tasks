"""Green-test hot-reload gate inspecting latest todo and common test runs."""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


class ReloadTestGate:
    """Checks latest todo and common unit-test ledgers before daemon reload."""

    DEFAULT_WATCHED_PROJECTS: Tuple[str, ...] = ("tasks", "core")

    def __init__(
        self,
        projects_root: Path | str,
        watched_projects: Sequence[str] = DEFAULT_WATCHED_PROJECTS,
    ) -> None:
        """Bind workspace root and watched project slugs for reload gating."""
        self._projects_root = Path(projects_root).expanduser().resolve()
        cleaned = [str(p).strip() for p in watched_projects if str(p).strip()]
        self._watched: Tuple[str, ...] = (
            tuple(dict.fromkeys(cleaned))
            if cleaned
            else self.DEFAULT_WATCHED_PROJECTS
        )

    def discoverRunFiles(self) -> List[Path]:
        """Return existing root and sharded last_test_run.json ledger paths."""
        todo_data = self._projects_root / "tasks" / "data"
        found: List[Path] = []
        root_run = todo_data / "last_test_run.json"
        if root_run.is_file():
            found.append(root_run)
        shards_dir = todo_data / ".test_runs"
        if shards_dir.is_dir():
            for child in sorted(shards_dir.iterdir()):
                if not child.is_dir():
                    continue
                cand = child / "last_test_run.json"
                if cand.is_file():
                    found.append(cand)
        return found

    def stateSignature(self) -> Tuple[Tuple[str, int, int], ...]:
        """Return deterministic (path, mtime_ns, size) signature of run files."""
        sig: List[Tuple[str, int, int]] = []
        for path in self.discoverRunFiles():
            try:
                st = path.stat()
            except OSError:
                continue
            sig.append((path.as_posix(), int(st.st_mtime_ns), int(st.st_size)))
        return tuple(sig)

    @staticmethod
    def _loadRecord(path: Path) -> Optional[Dict[str, Any]]:
        """Parse one last_test_run.json file with stat-based ordering metadata."""
        try:
            st = path.stat()
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        mtime_ns = int(st.st_mtime_ns)
        raw_mtime = parsed.get("mtime")
        try:
            eff_epoch = float(raw_mtime) if raw_mtime else (mtime_ns / 1e9)
        except (TypeError, ValueError):
            eff_epoch = mtime_ns / 1e9
        raw_run_id = parsed.get("test_run_id")
        try:
            run_id = int(raw_run_id) if raw_run_id is not None else 0
        except (TypeError, ValueError):
            run_id = 0
        return {
            "path": path.as_posix(),
            "mtime_ns": mtime_ns,
            "sort_key": (eff_epoch, mtime_ns, run_id),
            "meta": parsed,
        }

    @staticmethod
    def _extractProjectVerdict(
        meta: Dict[str, Any], project: str
    ) -> Optional[Tuple[bool, str]]:
        """Return (passed, detail) when meta covers project, else None."""
        projects = {
            str(p).strip()
            for p in (meta.get("projects") or meta.get("ran_projects") or [])
            if str(p).strip()
        }
        failed = {
            str(p).strip()
            for p in (meta.get("failed_projects") or [])
            if str(p).strip()
        }
        passed = {
            str(p).strip()
            for p in (meta.get("passed_projects") or [])
            if str(p).strip()
        }
        proj_results = meta.get("project_results")
        proj_entry = (
            proj_results.get(project)
            if isinstance(proj_results, dict)
            else None
        )
        covered = (
            project in projects
            or project in failed
            or project in passed
            or isinstance(proj_entry, dict)
        )
        if not covered:
            return None

        exit_code = int(meta.get("exit_code") or 0)
        summary = str(meta.get("summary") or "").strip()[:160]
        if project in failed:
            return False, summary or f"exit {exit_code}"
        if isinstance(proj_entry, dict) and "ok" in proj_entry:
            proj_ok = bool(proj_entry.get("ok"))
            return proj_ok, ("" if proj_ok else (summary or f"exit {exit_code}"))
        if project in passed and failed:
            return True, ""
        overall_ok = bool(meta.get("ok", True)) and exit_code == 0
        return overall_ok, ("" if overall_ok else (summary or f"exit {exit_code}"))

    def evaluate(self) -> Dict[str, Any]:
        """Inspect latest runs per watched project and return gate verdict."""
        sig = self.stateSignature()
        latest_by_proj: Dict[str, Dict[str, Any]] = {}
        for path in self.discoverRunFiles():
            rec = self._loadRecord(path)
            if rec is None:
                continue
            meta = rec["meta"]
            for proj in self._watched:
                verdict = self._extractProjectVerdict(meta, proj)
                if verdict is None:
                    continue
                prev = latest_by_proj.get(proj)
                if prev is not None and rec["sort_key"] < prev["sort_key"]:
                    continue
                proj_ok, detail = verdict
                latest_by_proj[proj] = {
                    "ok": proj_ok,
                    "detail": detail,
                    "path": rec["path"],
                    "timestamp": str(meta.get("timestamp") or ""),
                    "exit_code": int(meta.get("exit_code") or 0),
                    "sort_key": rec["sort_key"],
                }

        failed_projects = [
            p for p in self._watched if p in latest_by_proj and not latest_by_proj[p]["ok"]
        ]
        summary_runs = {
            p: {k: v for k, v in info.items() if k != "sort_key"}
            for p, info in latest_by_proj.items()
        }
        if not failed_projects:
            return {
                "ok": True,
                "reason": "",
                "signature": sig,
                "failed_projects": [],
                "latest_runs": summary_runs,
            }

        parts = []
        for proj in failed_projects:
            detail = latest_by_proj[proj]["detail"]
            parts.append(f"{proj} ({detail})" if detail else proj)
        reason = (
            "Green-test gate blocked reload: latest unit tests failed for "
            + ", ".join(parts)
        )
        return {
            "ok": False,
            "reason": reason[:240],
            "signature": sig,
            "failed_projects": failed_projects,
            "latest_runs": summary_runs,
        }

    def check(self) -> Tuple[bool, str]:
        """Return (ok, reason) tuple suitable for DaemonCodeWatchdog gating."""
        verdict = self.evaluate()
        return bool(verdict["ok"]), str(verdict["reason"])
