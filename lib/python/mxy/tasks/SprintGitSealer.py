"""Concurrency-safe path-isolated GIT_INDEX_FILE sprint sealer and pusher."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from mxy.core import workspace  # AtomicFileWriter
from .FileAttributionLedger import FileAttributionLedger
from .SprintStateLedger import SprintStateLedger
from .VcsConfigStore import VcsConfigStore
from .WorkspacePaths import WorkspacePaths

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]


class SprintGitSealer:
    """Seals and pushes path-scoped per-sprint branches safely under concurrency."""

    SCHEMA_VERSION = 1
    LOCK_FILENAME = ".vcs_sealer.lock"
    SEALS_FILENAME = "vcs_seals.json"
    _PROCESS_LOCK = threading.RLock()

    def __init__(
        self, paths: WorkspacePaths, config_store: Optional[VcsConfigStore] = None,
        attr_ledger: Optional[FileAttributionLedger] = None,
        sprint_ledger: Optional[SprintStateLedger] = None, git_bin: Optional[str] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess[Any]]] = None,
        clock_fn: Optional[Callable[[], str]] = None
    ) -> None:
        """Bind workspace paths, ledgers, VCS config, and injectable seams."""
        self.paths: WorkspacePaths = paths
        self.config_store = config_store or VcsConfigStore(paths)
        self.attr_ledger = attr_ledger or FileAttributionLedger(paths)
        self.sprint_ledger = sprint_ledger or SprintStateLedger(paths)
        self.git_bin: str = git_bin or shutil.which("git") or "git"
        self._run_cmd = run_cmd or subprocess.run
        self._clock_fn = clock_fn or self._utcNowIso
        self.lock_path: Path = self.paths.projects_root / "tasks" / "data" / self.LOCK_FILENAME
        self.seals_path: Path = self.paths.projects_root / "tasks" / "data" / self.SEALS_FILENAME

    @staticmethod
    def _utcNowIso() -> str:
        """Return UTC ISO-8601 timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _normalizeRel(raw_rel: Any) -> str:
        """Normalize workspace-relative POSIX path without leading slashes."""
        clean = str(raw_rel or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        return clean.lstrip("/")

    @contextlib.contextmanager
    def _acquireLock(self) -> Iterator[None]:
        """Serialize git ref and seal store updates across threads and processes."""
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self._PROCESS_LOCK:
            handle = self.lock_path.open("a+", encoding="utf-8")
            try:
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                handle.close()

    def _runGit(
        self, args: Sequence[str], extra_env: Optional[Mapping[str, str]] = None, text: bool = True,
        timeout: int = 20, worktree: Optional[Path] = None
    ) -> subprocess.CompletedProcess[Any]:
        """Run one git command anchored to worktree without Path.cwd()."""
        target_wt = (Path(worktree).resolve() if worktree is not None else self.paths.projects_root)
        env = dict(os.environ)
        if extra_env:
            env.update(extra_env)
        return self._run_cmd(
            [self.git_bin, "-C", str(target_wt), *list(args)], stdin=subprocess.DEVNULL,
            capture_output=True, text=text, env=env, timeout=timeout, check=False
        )

    def _nestedGitProjects(self) -> Set[str]:
        """Return immediate non-symlink project names owning a nested .git."""
        if not self.paths.projects_root.is_dir():
            return set()
        found: Set[str] = set()
        for child in self.paths.projects_root.iterdir():
            if (
                child.is_dir()
                and not child.is_symlink()
                and not child.name.startswith(".")
                and (child / ".git").exists()
            ):
                found.add(child.name)
        return found

    def _partitionByWorktree(
        self, staged_paths: Sequence[str], deleted_paths: Sequence[str]
    ) -> List[Tuple[Path, str, List[str], List[str]]]:
        """Group workspace-relative staged and deleted paths by owning worktree."""
        nested = self._nestedGitProjects()
        buckets: Dict[str, Tuple[Path, str, List[str], List[str]]] = {}

        def _slot(ws_rel: str) -> Tuple[Tuple[Path, str, List[str], List[str]], str]:
            if "/" in ws_rel:
                proj, sub = ws_rel.split("/", 1)
                if proj in nested and sub:
                    if proj not in buckets:
                        buckets[proj] = (self.paths.projects_root / proj, f"{proj}/", [], [])
                    return buckets[proj], sub
            if "." not in buckets:
                buckets["."] = (self.paths.projects_root, "", [], [])
            return buckets["."], ws_rel

        for rel in staged_paths:
            entry, sub_rel = _slot(rel)
            entry[2].append(sub_rel)
        for rel in deleted_paths:
            entry, sub_rel = _slot(rel)
            entry[3].append(sub_rel)
        keys = (["."] if "." in buckets else []) + sorted(
            k for k in buckets if k != "."
        )
        return [buckets[k] for k in keys]

    def _loadSealsStore(self) -> Dict[str, Any]:
        """Load persisted seal receipts from gitignored tasks/data/vcs_seals.json."""
        base: Dict[str, Any] = {"schema_version": self.SCHEMA_VERSION, "seals": []}
        if not self.seals_path.is_file():
            return base
        try:
            loaded = json.loads(self.seals_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return base
        if not isinstance(loaded, dict) or not isinstance(loaded.get("seals"), list):
            return base
        return {"schema_version": self.SCHEMA_VERSION, "seals": list(loaded["seals"])}

    def _recordSealReceipt(self, receipt: Dict[str, Any]) -> None:
        """Persist seal receipt into vcs_seals.json and sprint ledger JSON."""
        store = self._loadSealsStore()
        seals = [
            s for s in store["seals"]
            if isinstance(s, dict) and s.get("sprint_id") != receipt.get("sprint_id")
        ]
        seals.insert(0, dict(receipt))
        store["seals"] = seals[:200]
        self.seals_path.parent.mkdir(parents=True, exist_ok=True)
        workspace.AtomicFileWriter.writeJsonAtomic(self.seals_path, store, indent=2)
        ledger = self.sprint_ledger.load_ledger(str(receipt.get("sprint_id") or ""))
        if isinstance(ledger, dict):
            ledger["vcs_seal"] = dict(receipt)
            self.sprint_ledger.save_ledger(ledger)

    def _headTrackedPaths(self) -> Set[str]:
        """Return workspace-relative POSIX paths tracked in root or nested HEADs."""
        nested = self._nestedGitProjects()
        tracked: Set[str] = set()
        res = self._runGit(["ls-tree", "-r", "--name-only", "HEAD"])
        if res.returncode == 0:
            for ln in (res.stdout or "").splitlines():
                norm = self._normalizeRel(ln)
                if not norm:
                    continue
                if "/" in norm and norm.split("/", 1)[0] in nested:
                    continue
                tracked.add(norm)
        for proj in sorted(nested):
            n_res = self._runGit(
                ["ls-tree", "-r", "--name-only", "HEAD"],
                worktree=self.paths.projects_root / proj,
            )
            if n_res.returncode == 0:
                for ln in (n_res.stdout or "").splitlines():
                    norm = self._normalizeRel(ln)
                    if norm:
                        tracked.add(f"{proj}/{norm}")
        return tracked

    def collectSprintPaths(
        self,
        sprint_id: str,
        extra_paths: Sequence[str] = (),
    ) -> Tuple[List[str], List[str], List[str]]:
        """Collect sprint-attributed (staged, deleted, skipped_foreign) paths."""
        clean_sid = str(sprint_id or "").strip()
        candidates: Set[str] = set(self.attr_ledger.list_sprint_paths(clean_sid))
        ledger = self.sprint_ledger.load_ledger(clean_sid)
        if isinstance(ledger, dict):
            for batch in ledger.get("batches") or ():
                if not isinstance(batch, Mapping):
                    continue
                for rel in batch.get("expected_files") or ():
                    norm = self._normalizeRel(rel)
                    if norm:
                        candidates.add(norm)
                for rel in (batch.get("baseline_digests") or {}).keys():
                    norm = self._normalizeRel(rel)
                    if norm:
                        candidates.add(norm)
                for ew in batch.get("external_writes") or ():
                    if isinstance(ew, Mapping):
                        norm = self._normalizeRel(ew.get("rel_path"))
                        if norm:
                            candidates.add(norm)
        for rel in extra_paths or ():
            norm = self._normalizeRel(rel)
            if norm:
                candidates.add(norm)
        tracked_head = self._headTrackedPaths()
        staged: List[str] = []
        deleted: List[str] = []
        skipped_foreign: List[str] = []
        for rel in sorted(candidates):
            attr = self.attr_ledger.get_attribution(rel)
            owner_sid = str((attr or {}).get("sprint_id") or "").strip()
            if owner_sid and owner_sid != clean_sid:
                skipped_foreign.append(rel)
                continue
            target_p, err = self.paths.resolve_safe_file_target(rel)
            if err is not None or target_p is None:
                continue
            if target_p.is_file():
                staged.append(rel)
            elif rel in tracked_head:
                deleted.append(rel)
        return staged, deleted, skipped_foreign

    def _readTestReceipt(self) -> Optional[Dict[str, Any]]:
        """Read latest workspace last_test_run.json receipt if present."""
        test_p = self.paths.last_test_run_path
        if not test_p.is_file():
            return None
        try:
            raw = json.loads(test_p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return raw if isinstance(raw, dict) else None

    def _resolveAuthor(
        self, cfg: Mapping[str, Any], worktree: Optional[Path] = None
    ) -> Tuple[str, str]:
        """Prefer repo-local git user.name and user.email over config/vcs.json."""
        nm_r = self._runGit(
            ["config", "--local", "--get", "user.name"], worktree=worktree
        )
        em_r = self._runGit(
            ["config", "--local", "--get", "user.email"], worktree=worktree
        )
        loc_name = (nm_r.stdout or "").strip() if nm_r.returncode == 0 else ""
        loc_email = (em_r.stdout or "").strip() if em_r.returncode == 0 else ""
        if loc_name and loc_email:
            return loc_name, loc_email
        return (
            str(cfg.get("author_name") or "MetaClaw Sprint Sealer"),
            str(cfg.get("author_email") or "metaclaw@localhost"),
        )

    def _commitInScratchIndex(
        self,
        branch_ref: str,
        head_oid: str,
        staged_paths: Sequence[str],
        deleted_paths: Sequence[str],
        commit_msg: str,
        cfg: Mapping[str, Any],
        worktree: Optional[Path] = None,
    ) -> Tuple[Optional[Tuple[str, str]], Optional[str]]:
        """Build tree and commit inside an isolated TemporaryDirectory index."""
        author_name, author_email = self._resolveAuthor(cfg, worktree=worktree)
        with tempfile.TemporaryDirectory(prefix="wmc_seal_") as td:
            idx_env = {
                "GIT_INDEX_FILE": str(Path(td) / "scratch.index"),
                "GIT_AUTHOR_NAME": author_name,
                "GIT_AUTHOR_EMAIL": author_email,
                "GIT_COMMITTER_NAME": author_name,
                "GIT_COMMITTER_EMAIL": author_email,
            }
            rt = self._runGit(["read-tree", head_oid], extra_env=idx_env, worktree=worktree)
            if rt.returncode != 0:
                return None, f"git read-tree failed: {(rt.stderr or '').strip()}"
            if staged_paths:
                add_r = self._runGit(["add", "--", *staged_paths], extra_env=idx_env, worktree=worktree)
                if add_r.returncode != 0:
                    return None, f"git add failed: {(add_r.stderr or '').strip()}"
            if deleted_paths:
                rm_args = ["rm", "--cached", "--ignore-unmatch", "--", *deleted_paths]
                rm_r = self._runGit(rm_args, extra_env=idx_env, worktree=worktree)
                if rm_r.returncode != 0:
                    return None, f"git rm --cached failed: {(rm_r.stderr or '').strip()}"
            wt = self._runGit(["write-tree"], extra_env=idx_env, worktree=worktree)
            if wt.returncode != 0 or not (wt.stdout or "").strip():
                return None, f"git write-tree failed: {(wt.stderr or '').strip()}"
            tree_oid = wt.stdout.strip()
            ex = self._runGit(["rev-parse", "--verify", "--quiet", branch_ref], worktree=worktree)
            parent_oid = ex.stdout.strip() if (ex.returncode == 0 and (ex.stdout or "").strip()) else head_oid
            ct_args = ["commit-tree", tree_oid, "-p", parent_oid, "-m", commit_msg]
            ct = self._runGit(ct_args, extra_env=idx_env, worktree=worktree)
            if ct.returncode != 0 or not (ct.stdout or "").strip():
                return None, f"git commit-tree failed: {(ct.stderr or '').strip()}"
            commit_oid = ct.stdout.strip()
        up = self._runGit(["update-ref", branch_ref, commit_oid], worktree=worktree)
        if up.returncode != 0:
            return None, f"git update-ref failed: {(up.stderr or '').strip()}"
        return (commit_oid, tree_oid), None

    def _tryFastForwardMain(
        self,
        base_branch: str,
        commit_oid: str,
        worktree: Optional[Path] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Fast-forward active base_branch strictly when worktree is clean."""
        cur_br = self._runGit(
            ["rev-parse", "--abbrev-ref", "HEAD"], worktree=worktree
        )
        if cur_br.returncode != 0 or (cur_br.stdout or "").strip() != base_branch:
            return False, "head_not_on_base_branch"
        st = self._runGit(["status", "--porcelain"], worktree=worktree)
        if st.returncode != 0 or (st.stdout or "").strip():
            return False, "dirty_worktree"
        anc = self._runGit(
            ["merge-base", "--is-ancestor", f"refs/heads/{base_branch}", commit_oid],
            worktree=worktree,
        )
        if anc.returncode != 0:
            return False, "non_fast_forward"
        ff = self._runGit(["merge", "--ff-only", commit_oid], worktree=worktree)
        if ff.returncode != 0:
            return False, f"ff_failed:{(ff.stderr or '').strip()}"
        return True, None

    def _sealWorktrees(
        self,
        groups: Sequence[Tuple[Path, str, List[str], List[str]]],
        branch_ref: str,
        msg: str,
        cfg: Mapping[str, Any],
        base_branch: str,
        want_ff: bool,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Verify HEADs and commit scratch-index trees across target worktrees."""
        heads: List[Tuple[Path, str, str, List[str], List[str]]] = []
        for wt_dir, wt_pref, wt_staged, wt_deleted in groups:
            hd = self._runGit(["rev-parse", "--verify", "HEAD"], worktree=wt_dir)
            if hd.returncode != 0 or not (hd.stdout or "").strip():
                return None, "Not a git repository with HEAD."
            heads.append((wt_dir, wt_pref, hd.stdout.strip(), wt_staged, wt_deleted))

        wt_commits: Dict[str, str] = {}
        first_commit = ""
        first_tree = ""
        ff_ok = True
        ff_reason: Optional[str] = None
        for wt_dir, wt_pref, head_oid, wt_staged, wt_deleted in heads:
            committed, err = self._commitInScratchIndex(
                branch_ref,
                head_oid,
                wt_staged,
                wt_deleted,
                msg,
                cfg,
                worktree=wt_dir,
            )
            if err is not None or committed is None:
                return None, err
            c_oid, t_oid = committed
            wt_key = wt_pref.rstrip("/") or "."
            wt_commits[wt_key] = c_oid
            if not first_commit:
                first_commit, first_tree = c_oid, t_oid
            if want_ff:
                cur_ok, cur_reason = self._tryFastForwardMain(
                    base_branch, c_oid, worktree=wt_dir
                )
                if not cur_ok:
                    ff_ok = False
                    ff_reason = ff_reason or cur_reason
        if not want_ff:
            ff_ok = False
        return {
            "commit_oid": first_commit,
            "tree_oid": first_tree,
            "worktree_commits": wt_commits,
            "ff_ok": ff_ok,
            "ff_reason": ff_reason,
        }, None

    def sealSprint(
        self, sprint_id: str, dry_run: bool = False, ff_main: Optional[bool] = None,
        provider: Optional[str] = None, remote: Optional[str] = None,
        extra_paths: Sequence[str] = ()
    ) -> Dict[str, Any]:
        """Seal sprint-attributed paths onto sprint/<id> via scratch index."""
        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return {"ok": False, "error": "sprint_id is required."}
        with self._acquireLock():
            cfg = self.config_store.loadConfig()
            prov = self.config_store.resolveProvider(provider, remote_override=remote)
            branch = self.config_store.formatBranchName(clean_sid)
            staged, deleted, skipped_foreign = self.collectSprintPaths(clean_sid, extra_paths)
            if not staged and not deleted:
                hd = self._runGit(["rev-parse", "--verify", "HEAD"])
                if hd.returncode != 0 and not self._nestedGitProjects():
                    return {
                        "ok": False, "skipped": True, "error": "Not a git repository with HEAD."
                    }
                return {
                    "ok": False, "sprint_id": clean_sid, "branch": branch,
                    "skipped_foreign": skipped_foreign,
                    "error": f"No attributed files found for sprint {clean_sid}."
                }
            groups = self._partitionByWorktree(staged, deleted)
            for wt_dir, _, _, _ in groups:
                hd = self._runGit(["rev-parse", "--verify", "HEAD"], worktree=wt_dir)
                if hd.returncode != 0 or not (hd.stdout or "").strip():
                    return {
                        "ok": False, "skipped": True, "error": "Not a git repository with HEAD."
                    }
            opsec = self.config_store.verifyStagedPaths(staged, deleted)
            if not opsec["ok"]:
                return {
                    "ok": False,
                    "sprint_id": clean_sid,
                    "branch": branch,
                    "opsec_ok": False,
                    "violations": opsec["violations"],
                    "error": (
                        f"OPSEC preflight failed ({len(opsec['violations'])} "
                        "violation(s))."
                    ),
                }
            ledger = self.sprint_ledger.load_ledger(clean_sid)
            msg = self.config_store.buildCommitMessage(
                clean_sid,
                ledger=ledger,
                staged_paths=staged,
                deleted_paths=deleted,
                test_receipt=self._readTestReceipt(),
            )
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "sprint_id": clean_sid,
                    "branch": branch,
                    "provider": prov["name"],
                    "remote": prov["remote"],
                    "staged_paths": staged,
                    "deleted_paths": deleted,
                    "skipped_foreign": skipped_foreign,
                    "commit_message": msg,
                }
            want_ff = (
                self.config_store.isAutoFfMainEnabled()
                if ff_main is None
                else bool(ff_main)
            )
            sealed, err = self._sealWorktrees(
                groups,
                f"refs/heads/{branch}",
                msg,
                cfg,
                str(prov.get("base_branch") or "main"),
                want_ff,
            )
            if err is not None or sealed is None:
                return {
                    "ok": False,
                    "sprint_id": clean_sid,
                    "branch": branch,
                    "error": err,
                }
            commit_oid = sealed["commit_oid"]
            receipt: Dict[str, Any] = {
                "ok": True,
                "sprint_id": clean_sid,
                "branch": branch,
                "commit_sha": commit_oid,
                "commit_sha12": commit_oid[: 12],
                "tree_sha": sealed["tree_oid"],
                "worktree_commits": sealed["worktree_commits"],
                "provider": prov["name"],
                "remote": prov["remote"],
                "staged_count": len(staged),
                "deleted_count": len(deleted),
                "staged_paths": staged,
                "deleted_paths": deleted,
                "skipped_foreign": skipped_foreign,
                "ff_main_applied": sealed["ff_ok"],
                "ff_main_reason": sealed["ff_reason"],
                "sealed_at": self._clock_fn(),
                "pushed_at": None,
            }
            self._recordSealReceipt(receipt)
            return receipt

    def getStatus(self, sprint_id: Optional[str] = None) -> Dict[str, Any]:
        """Return git branch, HEAD, nested worktrees, and sprint seal status."""
        cfg = self.config_store.loadConfig()
        prov = self.config_store.resolveProvider()
        nested = self._nestedGitProjects()
        wt_specs = [
            (self.paths.projects_root, "."),
            *((self.paths.projects_root / p, p) for p in sorted(nested)),
        ]
        worktrees = [
            self._inspectWorktree(wt_dir, wt_id, nested if wt_id == "." else set())
            for wt_dir, wt_id in wt_specs
        ]
        root_wt = worktrees[0]
        git_wts = [w for w in worktrees if w["is_git"]]
        dirty_wts = [w["id"] for w in git_wts if w["dirty_count"] > 0]
        seals = self.listSeals(limit=50)
        target_seal = None
        pending_staged: List[str] = []
        pending_deleted: List[str] = []
        if sprint_id:
            target_seal = next((s for s in seals if s.get("sprint_id") == sprint_id), None)
            pending_staged, pending_deleted, _ = self.collectSprintPaths(sprint_id)
        elif seals:
            target_seal = seals[0]
        return {
            "ok": bool(root_wt["is_git"] or git_wts),
            "is_git_repo": root_wt["is_git"],
            "active_branch": root_wt["branch"],
            "head_sha12": root_wt["head_sha12"],
            "dirty_count": root_wt["dirty_count"],
            "worktree_count": len(git_wts),
            "total_dirty_count": sum(w["dirty_count"] for w in git_wts),
            "dirty_worktrees": dirty_wts,
            "worktrees": worktrees,
            "provider": prov["name"],
            "remote": prov["remote"],
            "auto_seal_on_complete": bool(cfg.get("auto_seal_on_complete", True)),
            "auto_ff_main": bool(cfg.get("auto_ff_main", True)),
            "auto_push_on_complete": bool(cfg.get("auto_push_on_complete", False)),
            "sprint_id": sprint_id or (target_seal.get("sprint_id") if target_seal else None),
            "seal": target_seal,
            "pending_staged_count": len(pending_staged),
            "pending_deleted_count": len(pending_deleted),
            "total_seals": len(seals),
        }

    def listSeals(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Return newest-first persisted sprint seal receipts."""
        seals = [s for s in self._loadSealsStore().get("seals", []) if isinstance(s, dict)]
        return seals[: max(1, int(limit))]

    def _inspectWorktree(
        self, wt_dir: Path, wt_id: str, nested: Optional[Set[str]] = None
    ) -> Dict[str, Any]:
        """Inspect branch, HEAD, dirty count, and local email for one worktree."""
        br_r = self._runGit(["rev-parse", "--abbrev-ref", "HEAD"], worktree=wt_dir)
        hd_r = self._runGit(["rev-parse", "--verify", "HEAD"], worktree=wt_dir)
        st_r = self._runGit(["status", "--porcelain"], worktree=wt_dir)
        em_r = self._runGit(["config", "--local", "--get", "user.email"], worktree=wt_dir)
        is_git = br_r.returncode == 0 and hd_r.returncode == 0
        head_sha = (hd_r.stdout or "").strip() if is_git else ""
        skip_nested = nested or set()
        dirty = 0
        if is_git:
            for raw_ln in (st_r.stdout or "").splitlines():
                if not raw_ln.strip():
                    continue
                if skip_nested and raw_ln.startswith("?? "):
                    top = raw_ln[3 :].strip().strip('"').rstrip("/").split("/", 1)[0]
                    if top in skip_nested:
                        continue
                dirty += 1
        email = (em_r.stdout or "").strip() if (is_git and em_r.returncode == 0) else None
        return {
            "id": wt_id,
            "is_git": is_git,
            "branch": (br_r.stdout or "").strip() if is_git else None,
            "head_sha12": head_sha[: 12] if head_sha else None,
            "dirty_count": dirty,
            "author_email": email or None,
        }

    def _resolveBranchWorktrees(
        self, branch_ref: str
    ) -> List[Tuple[Path, str, str]]:
        """Return (worktree, ws_prefix, commit_oid) tuples matching branch_ref."""
        candidates: List[Tuple[Path, str]] = [(self.paths.projects_root, "")]
        for proj in sorted(self._nestedGitProjects()):
            candidates.append((self.paths.projects_root / proj, f"{proj}/"))
        found: List[Tuple[Path, str, str]] = []
        for wt_dir, wt_pref in candidates:
            rev = self._runGit(
                ["rev-parse", "--verify", "--quiet", branch_ref],
                worktree=wt_dir,
            )
            if rev.returncode == 0 and (rev.stdout or "").strip():
                found.append((wt_dir, wt_pref, rev.stdout.strip()))
        return found

    def _verifyCommitTreeOpsec(
        self,
        commit_oid: str,
        worktree: Optional[Path] = None,
        ws_prefix: str = "",
    ) -> Dict[str, Any]:
        """Re-verify OPSEC and gitignore rules against blobs in commit_oid."""
        dt = self._runGit(
            ["diff-tree", "--root", "--no-commit-id", "--name-status", "-r", commit_oid],
            worktree=worktree,
        )
        if dt.returncode != 0:
            msg = (dt.stderr or "").strip()
            return {"ok": False, "violations": [{"code": "DIFF_TREE_ERROR", "rel_path": "", "message": msg}]}
        staged: List[str] = []
        deleted: List[str] = []
        blobs: Dict[str, bytes] = {}
        for ln in (dt.stdout or "").splitlines():
            parts = ln.split("\t", 1)
            if len(parts) != 2:
                continue
            status, sub_rel = parts[0].strip(), self._normalizeRel(parts[1])
            if not sub_rel:
                continue
            ws_rel = f"{ws_prefix}{sub_rel}"
            if status.startswith("D"):
                deleted.append(ws_rel)
                continue
            staged.append(ws_rel)
            show_r = self._runGit(["show", f"{commit_oid}:{sub_rel}"], text=False, worktree=worktree)
            if show_r.returncode == 0 and isinstance(show_r.stdout, (bytes, bytearray)):
                blobs[ws_rel] = bytes(show_r.stdout)
        return self.config_store.verifyStagedPaths(staged, deleted, content_by_rel=blobs)

    def pushSprint(
        self,
        sprint_id: str,
        confirm: bool = False,
        provider: Optional[str] = None,
        remote: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Run OPSEC verification on sprint/<id> and push matching worktrees."""
        clean_sid = str(sprint_id or "").strip()
        if not clean_sid:
            return {"ok": False, "error": "sprint_id is required."}
        prov = self.config_store.resolveProvider(provider, remote_override=remote)
        if not prov.get("enabled", True) and not remote:
            return {"ok": False, "error": f"VCS provider {prov['name']!r} is disabled in config/vcs.json."}
        branch = self.config_store.formatBranchName(clean_sid)
        branch_ref = f"refs/heads/{branch}"
        targets = self._resolveBranchWorktrees(branch_ref)
        if not targets:
            return {"ok": False, "sprint_id": clean_sid, "branch": branch, "error": f"Sealed branch {branch} does not exist."}
        commit_oid = targets[0][2]
        for wt_dir, wt_pref, c_oid in targets:
            opsec = self._verifyCommitTreeOpsec(c_oid, worktree=wt_dir, ws_prefix=wt_pref)
            if not opsec["ok"]:
                return {
                    "ok": False, "sprint_id": clean_sid, "branch": branch,
                    "opsec_ok": False, "violations": opsec["violations"],
                    "error": "OPSEC preflight blocked push.",
                }
        if dry_run:
            return {
                "ok": True, "dry_run": True, "sprint_id": clean_sid, "branch": branch,
                "commit_sha12": commit_oid[: 12], "provider": prov["name"], "remote": prov["remote"],
            }
        if prov.get("push_requires_confirm", True) and not confirm:
            return {
                "ok": False, "gated": True, "sprint_id": clean_sid, "branch": branch,
                "remote": prov["remote"], "error": "Push requires explicit --confirm gate.",
            }
        for wt_dir, _, _ in targets:
            push_r = self._runGit(["push", str(prov["remote"]), f"{branch_ref}:{branch_ref}"], worktree=wt_dir)
            if push_r.returncode != 0:
                err_txt = (push_r.stderr or push_r.stdout or "").strip()
                return {
                    "ok": False, "sprint_id": clean_sid, "branch": branch,
                    "remote": prov["remote"], "error": f"git push failed: {err_txt}",
                }
        pushed_at = self._clock_fn()
        with self._acquireLock():
            existing = next((s for s in self.listSeals(limit=200) if s.get("sprint_id") == clean_sid), None)
            receipt = dict(existing) if existing else {
                "ok": True, "sprint_id": clean_sid, "branch": branch,
                "commit_sha": commit_oid, "commit_sha12": commit_oid[: 12],
            }
            receipt["provider"] = prov["name"]
            receipt["remote"] = prov["remote"]
            receipt["pushed_at"] = pushed_at
            self._recordSealReceipt(receipt)
        return {
            "ok": True, "sprint_id": clean_sid, "branch": branch,
            "commit_sha": commit_oid, "commit_sha12": commit_oid[: 12],
            "provider": prov["name"], "remote": prov["remote"], "pushed_at": pushed_at,
        }
