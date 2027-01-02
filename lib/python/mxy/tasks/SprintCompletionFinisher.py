"""Stage-4 sprint finisher for .bak cleanup, direct main seal, and work cards."""

from __future__ import annotations

import datetime
import os
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .FileAttributionLedger import FileAttributionLedger
from .OperatorRunbookStore import OperatorRunbookStore
from .SprintGitSealer import SprintGitSealer
from .SprintStateLedger import SprintStateLedger
from .VcsConfigStore import VcsConfigStore
from .WorkCardReconciler import WorkCardReconciler
from .WorkIndexCompiler import WorkIndexCompiler
from .WorkspacePaths import WorkspacePaths


class SprintCompletionFinisher:
    """Prunes .bak files, seals clean main commits, and reconciles work cards."""

    DERIVED_PROJECT_DOCS: Tuple[str, ...] = (
        "project.json",
        "docs/INTERFACE.md",
        "docs/INVENTORY.md",
        "docs/CLI.md",
    )
    DERIVED_ROOT_DOCS: Tuple[str, ...] = (
        "WORKSPACE_INTERFACE.md",
        "WORKSPACE_INVENTORY.md",
        "WORKSPACE_CLI.md",
    )

    def __init__(
        self,
        paths: WorkspacePaths,
        config_store: Optional[VcsConfigStore] = None,
        attr_ledger: Optional[FileAttributionLedger] = None,
        sprint_ledger: Optional[SprintStateLedger] = None,
        sealer: Optional[SprintGitSealer] = None,
        reconciler: Optional[WorkCardReconciler] = None,
        index_compiler: Optional[WorkIndexCompiler] = None,
        runbook_store: Optional[OperatorRunbookStore] = None,
        git_bin: Optional[str] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess[Any]]] = None,
        clock_fn: Optional[Callable[[], str]] = None,
        work_dir: Optional[Path | str] = None,
        sprints_dir: Optional[Path | str] = None,
    ) -> None:
        """Bind workspace paths, VCS/work collaborators, and injectable seams."""
        self.paths: WorkspacePaths = paths.with_scope(None)
        self.config_store = config_store or VcsConfigStore(self.paths)
        self.attr_ledger = attr_ledger or FileAttributionLedger(self.paths)
        self.sprint_ledger = sprint_ledger or SprintStateLedger(self.paths)
        self._clock_fn = clock_fn or self._utcNowIso
        self.sealer = sealer or SprintGitSealer(
            self.paths,
            config_store=self.config_store,
            attr_ledger=self.attr_ledger,
            sprint_ledger=self.sprint_ledger,
            git_bin=git_bin,
            run_cmd=run_cmd,
            clock_fn=self._clock_fn,
        )
        self.reconciler = reconciler or WorkCardReconciler(
            projects_root=self.paths.projects_root,
            work_dir=work_dir,
            sprints_dir=sprints_dir,
        )
        self.index_compiler = index_compiler or WorkIndexCompiler(
            projects_root=self.paths.projects_root,
            work_dir=work_dir,
        )
        self.runbook_store = runbook_store or OperatorRunbookStore(self.paths)

    @staticmethod
    def _utcNowIso() -> str:
        """Return UTC ISO-8601 timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    @staticmethod
    def _normalizeRel(raw_rel: Any) -> str:
        """Normalize a workspace-relative POSIX path without leading slashes."""
        clean = str(raw_rel or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        return clean.lstrip("/")

    def _resolveTargetProjects(
        self,
        ledger: Optional[Mapping[str, Any]],
        extra_paths: Sequence[str],
        explicit_projects: Sequence[str],
        sprint_paths: Sequence[str],
    ) -> List[str]:
        """Collect sorted target project slugs from ledger and touched paths."""
        found: Set[str] = set()
        for raw in explicit_projects or ():
            tok = str(raw or "").strip().strip("/")
            if tok:
                found.add(tok)
        if isinstance(ledger, Mapping):
            for raw in ledger.get("target_projects") or ():
                tok = str(raw or "").strip().strip("/")
                if tok:
                    found.add(tok)
        for rel in [*sprint_paths, *extra_paths]:
            norm = self._normalizeRel(rel)
            if "/" in norm:
                top = norm.split("/", 1)[0]
                if top and top != "config" and (self.paths.projects_root / top).is_dir():
                    found.add(top)
        return sorted(found)

    def pruneProjectBackups(
        self, projects: Sequence[str] = ()
    ) -> Dict[str, Any]:
        """Remove .bak backup files under target project trees outside prompts."""
        root = self.paths.projects_root
        clean_projs = sorted({str(p or "").strip().strip("/") for p in projects if str(p or "").strip()})
        removed: List[str] = []
        for proj in clean_projs:
            proj_dir = root / proj
            if not proj_dir.is_dir() or proj == "config":
                continue
            for dirpath, dirnames, filenames in os.walk(proj_dir):
                dirnames[:] = sorted(d for d in dirnames if d != ".git")
                for fname in sorted(filenames):
                    if not fname.endswith(".bak"):
                        continue
                    cand = Path(dirpath) / fname
                    try:
                        rel = cand.relative_to(root).as_posix()
                    except ValueError:
                        continue
                    if rel.startswith("config/prompts/"):
                        continue
                    try:
                        cand.unlink(missing_ok=True)
                        removed.append(rel)
                    except OSError:
                        continue
        return {
            "ok": True,
            "projects": clean_projs,
            "removed_count": len(removed),
            "removed": removed,
        }

    @staticmethod
    def _isDerivedRootDoc(ws_rel: str) -> bool:
        """Return True when ws_rel is a root-level WORKSPACE_*.md doc."""
        return (
            "/" not in ws_rel
            and ws_rel.startswith("WORKSPACE_")
            and ws_rel.endswith(".md")
        )

    def collectOwnedPaths(
        self,
        sprint_id: str,
        ledger: Optional[Mapping[str, Any]] = None,
        extra_paths: Sequence[str] = (),
        target_projects: Sequence[str] = (),
    ) -> Tuple[Set[str], List[str]]:
        """Collect sprint-owned paths including SemVer, project docs, and root docs."""
        staged, deleted, _ = self.sealer.collectSprintPaths(sprint_id, extra_paths)
        owned: Set[str] = set(staged) | set(deleted)
        for rel in extra_paths or ():
            norm = self._normalizeRel(rel)
            if norm:
                owned.add(norm)
        projects = self._resolveTargetProjects(
            ledger, extra_paths, target_projects, [*staged, *deleted]
        )
        for proj in projects:
            for doc_rel in self.DERIVED_PROJECT_DOCS:
                owned.add(f"{proj}/{doc_rel}")
        for root_doc in self.DERIVED_ROOT_DOCS:
            owned.add(root_doc)
        for cand in self.paths.projects_root.glob("WORKSPACE_*.md"):
            if cand.is_file():
                owned.add(cand.name)
        return owned, projects

    def _parsePorcelainPaths(self, raw_line: str) -> Tuple[str, List[str]]:
        """Extract status code and normalized subpaths from one porcelain line."""
        status = raw_line[:2]
        body = raw_line[3:].strip()
        parts = body.split(" -> ", 1) if (" -> " in body and status[0] in ("R", "C")) else [body]
        cleaned: List[str] = []
        for item in parts:
            tok = item.strip()
            if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
                tok = tok[1:-1]
            norm = self._normalizeRel(tok)
            if norm:
                cleaned.append(norm)
        return status, cleaned

    def partitionDirtyWorktree(
        self,
        wt_dir: Path,
        wt_prefix: str,
        owned_paths: Set[str],
        nested_projects: Set[str],
    ) -> Dict[str, Any]:
        """Split worktree porcelain paths into sprint-owned vs foreign dirty sets."""
        st = self.sealer._runGit(
            ["status", "--porcelain", "--untracked-files=all"], worktree=wt_dir
        )
        if st.returncode != 0:
            return {
                "ok": False,
                "error": (st.stderr or st.stdout or "git status failed").strip(),
                "owned_staged": [],
                "owned_deleted": [],
                "foreign": [],
            }
        owned_staged: List[str] = []
        owned_deleted: List[str] = []
        foreign: List[str] = []
        for raw_ln in (st.stdout or "").splitlines():
            if len(raw_ln) < 4:
                continue
            status, sub_paths = self._parsePorcelainPaths(raw_ln)
            for sub_rel in sub_paths:
                if not wt_prefix and nested_projects:
                    top = sub_rel.split("/", 1)[0]
                    if top in nested_projects and status == "??":
                        continue
                ws_rel = f"{wt_prefix}{sub_rel}"
                is_owned = ws_rel in owned_paths or (
                    not wt_prefix and self._isDerivedRootDoc(ws_rel)
                )
                if not is_owned:
                    if ws_rel not in foreign:
                        foreign.append(ws_rel)
                    continue
                if (wt_dir / sub_rel).is_file():
                    if sub_rel not in owned_staged:
                        owned_staged.append(sub_rel)
                elif sub_rel not in owned_deleted:
                    owned_deleted.append(sub_rel)
        return {
            "ok": True,
            "owned_staged": sorted(owned_staged),
            "owned_deleted": sorted(owned_deleted),
            "foreign": sorted(foreign),
        }

    def _resolveWorktreesForScope(
        self, owned_paths: Set[str], projects: Sequence[str]
    ) -> List[Tuple[Path, str, str]]:
        """Return ordered (wt_dir, wt_prefix, wt_key) worktrees owning scope."""
        nested = self.sealer._nestedGitProjects()
        selected: Dict[str, Tuple[Path, str, str]] = {}
        for proj in projects:
            if proj in nested:
                selected[proj] = (self.paths.projects_root / proj, f"{proj}/", proj)
            elif (self.paths.projects_root / ".git").exists():
                selected["."] = (self.paths.projects_root, "", ".")
        for rel in owned_paths:
            top = rel.split("/", 1)[0] if "/" in rel else ""
            if top in nested:
                selected[top] = (self.paths.projects_root / top, f"{top}/", top)
            elif (self.paths.projects_root / ".git").exists():
                selected["."] = (self.paths.projects_root, "", ".")
        keys = (["."] if "." in selected else []) + sorted(k for k in selected if k != ".")
        return [selected[k] for k in keys]

    def _commitSingleWorktree(
        self,
        wt_dir: Path,
        wt_staged: Sequence[str],
        wt_deleted: Sequence[str],
        commit_msg: str,
        cfg: Mapping[str, Any],
    ) -> Tuple[Optional[str], Optional[str]]:
        """Stage owned paths and commit strictly those pathspecs onto main."""
        author_name, author_email = self.sealer._resolveAuthor(cfg, worktree=wt_dir)
        env = {
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
        }
        if wt_staged:
            add_r = self.sealer._runGit(
                ["add", "--", *wt_staged], extra_env=env, worktree=wt_dir
            )
            if add_r.returncode != 0:
                return None, f"git add failed: {(add_r.stderr or add_r.stdout or '').strip()}"
        if wt_deleted:
            rm_r = self.sealer._runGit(
                ["rm", "--cached", "--ignore-unmatch", "--", *wt_deleted],
                extra_env=env,
                worktree=wt_dir,
            )
            if rm_r.returncode != 0:
                return None, f"git rm failed: {(rm_r.stderr or rm_r.stdout or '').strip()}"
        owned_all = list(dict.fromkeys([*wt_staged, *wt_deleted]))
        if not owned_all:
            return None, None
        diff_r = self.sealer._runGit(
            ["-c", "core.quotepath=false", "diff", "--cached", "--name-only", "--", *owned_all],
            extra_env=env,
            worktree=wt_dir,
        )
        if diff_r.returncode != 0:
            return None, f"git diff failed: {(diff_r.stderr or diff_r.stdout or '').strip()}"
        changed_owned = [
            ln.strip() for ln in (diff_r.stdout or "").splitlines() if ln.strip()
        ]
        if not changed_owned:
            return None, None
        cm_r = self.sealer._runGit(
            ["commit", "--only", "-m", commit_msg, "--", *changed_owned],
            extra_env=env,
            worktree=wt_dir,
        )
        if cm_r.returncode != 0:
            return None, f"git commit failed: {(cm_r.stderr or cm_r.stdout or '').strip()}"
        hd_r = self.sealer._runGit(["rev-parse", "HEAD"], worktree=wt_dir)
        if hd_r.returncode != 0 or not (hd_r.stdout or "").strip():
            return None, "git rev-parse HEAD failed after commit."
        return hd_r.stdout.strip(), None

    def commitWorktreesOnMain(
        self,
        sprint_id: str,
        ledger: Optional[Mapping[str, Any]] = None,
        extra_paths: Sequence[str] = (),
        target_projects: Sequence[str] = (),
        auto_push: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Path-scoped commit of sprint-owned files on main, optionally pushing."""
        clean_sid = str(sprint_id or "").strip()
        cfg = self.config_store.loadConfig()
        prov = self.config_store.resolveProvider()
        base_branch = str(prov.get("base_branch") or "main")
        remote = str(prov.get("remote") or "origin")
        want_push = self.config_store.isAutoPushEnabled() if auto_push is None else bool(auto_push)
        owned, projects = self.collectOwnedPaths(clean_sid, ledger, extra_paths, target_projects)
        worktrees = self._resolveWorktreesForScope(owned, projects)
        if not worktrees:
            return {"ok": False, "skipped": True, "reason": "not_a_git_repo", "sprint_id": clean_sid}
        nested = self.sealer._nestedGitProjects()
        plans: List[Tuple[Path, str, str, List[str], List[str]]] = []
        foreign_all: List[str] = []
        for wt_dir, wt_pref, wt_key in worktrees:
            br = self.sealer._runGit(["rev-parse", "--abbrev-ref", "HEAD"], worktree=wt_dir)
            if br.returncode != 0 or (br.stdout or "").strip() != base_branch:
                return {"ok": False, "deferred": True, "reason": "head_not_on_base_branch", "sprint_id": clean_sid, "branch": base_branch}
            part = self.partitionDirtyWorktree(wt_dir, wt_pref, owned, nested if wt_key == "." else set())
            if not part["ok"]:
                return {"ok": False, "sprint_id": clean_sid, "error": part["error"]}
            foreign_all.extend(part["foreign"])
            if part["owned_staged"] or part["owned_deleted"]:
                plans.append((wt_dir, wt_pref, wt_key, part["owned_staged"], part["owned_deleted"]))
        foreign_sorted = sorted(set(foreign_all))
        if not plans:
            return {
                "ok": True,
                "skipped": True,
                "reason": "clean_worktree",
                "sprint_id": clean_sid,
                "branch": base_branch,
                "staged_paths": [],
                "deleted_paths": [],
                "foreign_files": foreign_sorted,
            }
        ws_staged = sorted(f"{pref}{p}" for _, pref, _, stg, _ in plans for p in stg)
        ws_deleted = sorted(f"{pref}{p}" for _, pref, _, _, dlt in plans for p in dlt)
        opsec = self.config_store.verifyStagedPaths(ws_staged, ws_deleted)
        if not opsec["ok"]:
            return {"ok": False, "opsec_ok": False, "reason": "opsec_blocked", "sprint_id": clean_sid, "violations": opsec["violations"], "error": f"OPSEC preflight blocked commit ({len(opsec['violations'])} violation(s))."}
        msg = self.config_store.buildCommitMessage(clean_sid, ledger=ledger, staged_paths=ws_staged, deleted_paths=ws_deleted, test_receipt=self.sealer._readTestReceipt())
        return self._executeMainCommits(
            clean_sid, plans, msg, cfg, prov, base_branch, remote, want_push, ws_staged, ws_deleted, foreign_sorted
        )

    def _executeMainCommits(
        self,
        sprint_id: str,
        plans: Sequence[Tuple[Path, str, str, List[str], List[str]]],
        commit_msg: str,
        cfg: Mapping[str, Any],
        prov: Mapping[str, Any],
        base_branch: str,
        remote: str,
        want_push: bool,
        ws_staged: List[str],
        ws_deleted: List[str],
        foreign_files: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """Commit planned worktrees under sealer lock, push if enabled, record."""
        wt_commits: Dict[str, str] = {}
        committed_dirs: List[Path] = []
        first_commit = ""
        pushed = False
        pushed_at: Optional[str] = None
        push_error: Optional[str] = None
        with self.sealer._acquireLock():
            for wt_dir, _, wt_key, wt_staged, wt_deleted in plans:
                c_oid, c_err = self._commitSingleWorktree(wt_dir, wt_staged, wt_deleted, commit_msg, cfg)
                if c_err is not None:
                    return {"ok": False, "sprint_id": sprint_id, "branch": base_branch, "error": c_err}
                if not c_oid:
                    continue
                wt_commits[wt_key] = c_oid
                committed_dirs.append(wt_dir)
                if not first_commit:
                    first_commit = c_oid
            if not wt_commits:
                return {
                    "ok": True, "skipped": True, "reason": "clean_worktree",
                    "sprint_id": sprint_id, "branch": base_branch,
                    "staged_paths": [], "deleted_paths": [],
                    "foreign_files": list(foreign_files),
                }
            if want_push:
                refspec = f"refs/heads/{base_branch}:refs/heads/{base_branch}"
                for wt_dir in committed_dirs:
                    pr = self.sealer._runGit(["push", remote, refspec], worktree=wt_dir)
                    if pr.returncode != 0:
                        push_error = (pr.stderr or pr.stdout or "git push failed").strip()
                        break
                if push_error is None:
                    pushed = True
                    pushed_at = self._clock_fn()
            receipt: Dict[str, Any] = {
                "ok": True, "sprint_id": sprint_id, "branch": base_branch,
                "commit_sha": first_commit, "commit_sha12": first_commit[:12],
                "worktree_commits": wt_commits, "provider": prov["name"],
                "remote": remote, "staged_count": len(ws_staged),
                "deleted_count": len(ws_deleted), "staged_paths": ws_staged,
                "deleted_paths": ws_deleted, "foreign_files": list(foreign_files),
                "ff_main_applied": True, "pushed": pushed, "pushed_at": pushed_at,
                "sealed_at": self._clock_fn(),
            }
            if push_error is not None:
                receipt["push_error"] = push_error
            self.sealer._recordSealReceipt(receipt)
        return receipt

    def reconcileWorkCards(self, sprint_id: str) -> Dict[str, Any]:
        """Archive active work card for sprint_id and recompile WORK_INDEX.md."""
        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return {"ok": True, "skipped": True, "moved_count": 0, "moved": []}
        try:
            rec = self.reconciler.reconcile(mode="commit", complete_ids=[clean_sid])
            idx = self.index_compiler.compileIndex(write=True)
            return {
                "ok": True,
                "moved_count": rec.get("moved_count", 0),
                "moved": list(rec.get("moved") or []),
                "unmatched_explicit": list(rec.get("unmatched_explicit") or []),
                "index_changed": bool(idx.get("changed")),
                "index_path": str(idx.get("output_path") or ""),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc), "moved_count": 0, "moved": []}

    @classmethod
    def buildManualCommitAction(
        cls,
        sprint_id: str,
        reason: str,
        foreign_files: Sequence[str] = (),
        target_projects: Sequence[str] = (),
    ) -> Dict[str, str]:
        """Build a concrete fallback manual git commit action without backticks."""
        proj_hint = ", ".join(target_projects) if target_projects else "workspace"
        sample = ", ".join(list(foreign_files)[:4])
        extra = f" (foreign dirty: {sample})" if sample else ""
        return {
            "title": f"Review and commit {sprint_id} on main ({reason})",
            "command": f"git status -s && git commit -m 'sprint({proj_hint}): {sprint_id}'",
            "note": f"Auto-commit deferred due to {reason}{extra}; stage intended sprint files only.",
        }

    def _persistFallbackActions(
        self,
        sprint_id: str,
        title: str,
        actions: List[Dict[str, str]],
        completed_batches: Optional[Sequence[str]],
    ) -> None:
        """Persist appended fallback actions into runbook and LAST_SPRINT_ACTIONS.md."""
        entry = self.runbook_store.upsert_sprint_actions(
            sprint_id=sprint_id,
            title=title or sprint_id,
            manual_actions=actions,
            completed_batches=completed_batches,
        )
        last_md = OperatorRunbookStore.render_last_sprint_markdown(entry)
        out_path = self.paths.last_sprint_actions_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_p = out_path.with_suffix(".md.tmp")
        tmp_p.write_text(last_md, encoding="utf-8")
        tmp_p.replace(out_path)

    @staticmethod
    def _mergeManualActions(
        *sources: Optional[Sequence[Any]],
    ) -> List[Dict[str, str]]:
        """Normalize and deduplicate manual_actions across sprint sources."""
        merged: List[Dict[str, str]] = []
        seen: Set[Tuple[str, str]] = set()
        for seq in sources:
            if not seq:
                continue
            for item in seq:
                if isinstance(item, str):
                    title = item.strip()
                    norm = {"title": title, "command": "", "note": ""} if title else None
                elif isinstance(item, Mapping):
                    title = str(item.get("title") or "").strip()
                    cmd = str(item.get("command") or "").strip()
                    note = str(item.get("note") or "").strip()
                    norm = {"title": title, "command": cmd, "note": note} if title else None
                else:
                    norm = None
                if not norm:
                    continue
                key = (norm["title"].lower(), norm["command"].lower())
                if key not in seen:
                    seen.add(key)
                    merged.append(norm)
        return merged

    def finishSprint(
        self,
        sprint_id: str,
        title: str = "",
        manual_actions: Optional[Sequence[Mapping[str, Any]]] = None,
        completed_batches: Optional[Sequence[str]] = None,
        version_bumps: Optional[Mapping[str, Any]] = None,
        auto_seal: Optional[bool] = None,
        auto_push: Optional[bool] = None,
        autonomy_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run Stage-4 .bak cleanup, card reconcile, main seal, and actions."""
        clean_sid = str(sprint_id or "").strip()
        ledger = self.sprint_ledger.load_ledger(clean_sid) if clean_sid else None
        extra_paths = list((version_bumps or {}).get("updated_files") or ())
        _, projects = self.collectOwnedPaths(clean_sid, ledger, extra_paths, ())
        bak_cleanup = self.pruneProjectBackups(projects)
        work_reconcile = self.reconcileWorkCards(clean_sid)
        eff_mode = str(
            autonomy_mode or (ledger or {}).get("autonomy_mode") or "yolo"
        ).strip().lower()
        want_seal = self.config_store.isAutoSealEnabled() if auto_seal is None else bool(auto_seal)
        if not clean_sid or not want_seal:
            vcs_seal: Dict[str, Any] = {"ok": True, "skipped": True, "reason": "auto_seal_disabled", "sprint_id": clean_sid}
        elif eff_mode == "manual":
            vcs_seal = {"ok": False, "deferred": True, "reason": "manual_autonomy_mode", "sprint_id": clean_sid}
        else:
            vcs_seal = self.commitWorktreesOnMain(
                clean_sid, ledger=ledger, extra_paths=extra_paths,
                target_projects=projects, auto_push=auto_push,
            )
        ledger_actions = (
            ledger.get("manual_actions") if isinstance(ledger, Mapping) else None
        )
        final_actions = self._mergeManualActions(manual_actions, ledger_actions)
        appended: List[Dict[str, str]] = []
        reason = str(vcs_seal.get("reason") or "")
        if not vcs_seal.get("ok") and reason != "not_a_git_repo":
            fallback = self.buildManualCommitAction(
                clean_sid or "sprint",
                reason or "vcs_seal_error",
                foreign_files=vcs_seal.get("foreign_files") or (),
                target_projects=projects,
            )
            appended.append(fallback)
            final_actions = self._mergeManualActions(final_actions, [fallback])
        actions_persisted = False
        last_actions_rel: Optional[str] = None
        if final_actions:
            eff_title = title or str((ledger or {}).get("title") or clean_sid)
            self._persistFallbackActions(
                clean_sid or "sprint", eff_title, final_actions, completed_batches
            )
            actions_persisted = True
            last_actions_rel = self.paths.format_rel(
                self.paths.last_sprint_actions_path
            )
        return {
            "ok": True,
            "sprint_id": clean_sid,
            "bak_cleanup": bak_cleanup,
            "work_reconcile": work_reconcile,
            "vcs_seal": vcs_seal,
            "appended_actions": appended,
            "manual_actions": final_actions,
            "actions_persisted": actions_persisted,
            "last_sprint_actions_path": last_actions_rel,
        }
