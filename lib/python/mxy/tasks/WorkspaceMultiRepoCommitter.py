"""Topological, hygiene-gated multi-repo committer for mxy work commit."""

from __future__ import annotations

import datetime
import fnmatch
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .GitignoreHygieneVerifier import GitignoreHygieneVerifier
from .VcsConfigStore import VcsConfigStore
from .WorkspacePaths import WorkspacePaths

RunGitFn = Callable[..., subprocess.CompletedProcess[str]]

RunGitFn = Callable[..., subprocess.CompletedProcess[str]]


class WorkspaceMultiRepoCommitter:
    """Commits root first and dirty sibling repos second after hygiene checks."""

    STRAY_SUFFIXES: Tuple[str, ...] = (".bak", ".tmp", ".orig", ".rej", ".swp")
    PRIVATE_PATH_MARKERS: Tuple[str, ...] = ("config/local/", ".local/")
    ROOT_ALIASES: Tuple[str, ...] = (".", "root", "metaxy")

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        config_store: Optional[VcsConfigStore] = None,
        hygiene_verifier: Optional[GitignoreHygieneVerifier] = None,
        git_bin: Optional[str] = None,
        run_cmd: Optional[RunGitFn] = None,
        clock_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        """Bind workspace paths, OPSEC/hygiene verifiers, and git seams."""
        self.paths = WorkspacePaths(projects_root=projects_root).with_scope(None)
        self.config_store = config_store or VcsConfigStore(self.paths)
        self.hygiene = hygiene_verifier or GitignoreHygieneVerifier(
            self.paths.projects_root
        )
        self._git_bin = git_bin or shutil.which("git") or "git"
        self._run_cmd = run_cmd or subprocess.run
        self._clock_fn = clock_fn or self._utcNowIso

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

    @classmethod
    def _stripRootPrefix(cls, sub_rel: str) -> str:
        """Strip accidental leading metaxy/ self-alias prefix on root paths."""
        norm = cls._normalizeRel(sub_rel)
        while norm.startswith("metaxy/"):
            norm = norm[len("metaxy/") :]
        return "" if norm == "metaxy" else norm

    @classmethod
    def registerParser(cls, sub: Any) -> Any:
        """Register the commit subcommand on a work CLI subparser."""
        p_cm = sub.add_parser(
            "commit",
            help="Hygiene-gated topological commit across root and dirty siblings.",
        )
        p_cm.add_argument(
            "-m",
            "--message",
            default="chore(workspace): multi-repo sync",
            help="Commit subject line applied across committed repositories.",
        )
        p_cm.add_argument(
            "--project",
            "--projects",
            dest="projects",
            action="append",
            default=[],
            help="Limit commits to specific repo key(s) ('.' or project slug).",
        )
        p_cm.add_argument(
            "--dry-run",
            action="store_true",
            help="Run discovery and hygiene gates without committing.",
        )
        p_cm.add_argument(
            "--push",
            action="store_true",
            help="Push committed branches to configured remote after commit.",
        )
        p_cm.add_argument(
            "--json",
            action="store_true",
            help="Emit machine-readable JSON output.",
        )
        return p_cm

    def _runGit(
        self,
        args: Sequence[str],
        worktree: Path,
        extra_env: Optional[Mapping[str, str]] = None,
        input_text: Optional[str] = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run one git command inside worktree with merged environment."""
        env = dict(os.environ)
        if extra_env:
            env.update(dict(extra_env))
        kwargs: Dict[str, Any] = {
            "env": env,
            "capture_output": True,
            "text": True,
            "check": False,
        }
        if input_text is not None:
            kwargs["input"] = input_text
        return self._run_cmd(
            [self._git_bin, "-C", str(worktree), *args],
            **kwargs,
        )

    @staticmethod
    def _isRootAliasDir(
        child: Path, root_real: Path, root_git: Optional[Path]
    ) -> bool:
        """Return True when child is a symlink, metaxy alias, or root clone."""
        if child.name == "metaxy" or child.is_symlink() or not child.is_dir():
            return True
        git_entry = child / ".git"
        if not git_entry.exists():
            return True
        try:
            if child.resolve() == root_real:
                return True
            if root_git is not None and git_entry.resolve() == root_git:
                return True
        except OSError:
            return True
        return False

    def discoverRepos(
        self, filter_projects: Sequence[str] = ()
    ) -> List[Tuple[str, Path, str]]:
        """Discover root '.' first followed by sorted nested sibling git repos."""
        root = self.paths.projects_root
        root_real = root.resolve()
        has_root_git = (root / ".git").exists()
        root_git = (root / ".git").resolve() if has_root_git else None
        wanted: Set[str] = set()
        for raw in filter_projects or ():
            for tok in str(raw or "").split(","):
                clean = tok.strip().strip("/")
                if clean:
                    wanted.add("." if clean in self.ROOT_ALIASES else clean)
        seen_wt: Set[Path] = set()
        seen_git: Set[Path] = set()
        repos: List[Tuple[str, Path, str]] = []
        if has_root_git:
            seen_wt.add(root_real)
            if root_git is not None:
                seen_git.add(root_git)
            if not wanted or "." in wanted:
                repos.append((".", root, ""))
        if root.is_dir():
            for child in sorted(root.iterdir(), key=lambda p: p.name):
                name = child.name
                if name.startswith(".") or name == "config":
                    continue
                if self._isRootAliasDir(child, root_real, root_git):
                    continue
                wt_real = child.resolve()
                git_real = (child / ".git").resolve()
                if wt_real in seen_wt or git_real in seen_git:
                    continue
                seen_wt.add(wt_real)
                seen_git.add(git_real)
                if wanted and name not in wanted:
                    continue
                repos.append((name, child, f"{name}/"))
        return repos

    def _nestedRepoNames(self) -> Set[str]:
        """Return directory names of nested sibling git repositories."""
        root = self.paths.projects_root
        out: Set[str] = set()
        if not root.is_dir():
            return out
        root_real = root.resolve()
        root_git = (
            (root / ".git").resolve() if (root / ".git").exists() else None
        )
        for child in root.iterdir():
            if child.name.startswith(".") or child.name == "config":
                continue
            if self._isRootAliasDir(child, root_real, root_git):
                continue
            out.add(child.name)
        return out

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

    @staticmethod
    def _matchDirRule(wt_dir: Path, probe: str) -> bool:
        """Match trailing-slash .gitignore directory rules for symlink dirs."""
        parts = [p for p in probe.split("/") if p]
        bases = [""]
        for idx in range(1, len(parts)):
            bases.append("/".join(parts[:idx]))
        matched = False
        for base_rel in bases:
            gi_dir = wt_dir / base_rel if base_rel else wt_dir
            if base_rel and gi_dir.is_symlink():
                break
            gi_file = gi_dir / ".gitignore"
            if not gi_file.is_file():
                continue
            try:
                raw_lines = gi_file.read_text(
                    encoding="utf-8", errors="ignore"
                ).splitlines()
            except OSError:
                continue
            rel_probe = (
                probe[len(base_rel) + 1 :] if base_rel else probe
            )
            for raw_ln in raw_lines:
                line = raw_ln.rstrip("\r").strip()
                if not line or line.startswith("#"):
                    continue
                neg = line.startswith("!")
                pat = (line[1:] if neg else line).strip()
                if not pat.endswith("/"):
                    continue
                clean = pat.rstrip("/")
                if not clean:
                    continue
                if "/" in clean:
                    anch = clean.lstrip("/")
                    hit = fnmatch.fnmatchcase(
                        rel_probe, anch
                    ) or rel_probe.startswith(f"{anch}/")
                else:
                    hit = any(
                        fnmatch.fnmatchcase(seg, clean)
                        for seg in rel_probe.split("/")
                    )
                if hit:
                    matched = not neg
        return matched

    def inspectRepoDirty(
        self, repo_key: str, wt_dir: Path, wt_prefix: str
    ) -> Dict[str, Any]:
        """Collect branch and non-gitignored dirty paths for one repository."""
        br = self._runGit(["rev-parse", "--abbrev-ref", "HEAD"], wt_dir)
        branch = (br.stdout or "").strip() if br.returncode == 0 else "main"
        st = self._runGit(
            ["status", "--porcelain", "--untracked-files=all"], wt_dir
        )
        if st.returncode != 0:
            return {
                "ok": False,
                "repo": repo_key,
                "error": (st.stderr or st.stdout or "git status failed").strip(),
            }
        is_root = repo_key == "."
        eff_prefix = "" if is_root else wt_prefix
        nested = self._nestedRepoNames() if is_root else set()
        raw_staged: List[str] = []
        raw_deleted: List[str] = []
        for raw_ln in (st.stdout or "").splitlines():
            if len(raw_ln) < 4:
                continue
            code, sub_paths = self._parsePorcelainPaths(raw_ln)
            if code == "!!":
                continue
            for sub_rel in sub_paths:
                if is_root:
                    sub_rel = self._stripRootPrefix(sub_rel)
                    if not sub_rel:
                        continue
                    if nested and sub_rel.split("/", 1)[0] in nested:
                        continue
                target = wt_dir / sub_rel
                if target.is_symlink() or target.is_file():
                    if sub_rel not in raw_staged:
                        raw_staged.append(sub_rel)
                elif target.is_dir():
                    continue
                elif code != "??" and sub_rel not in raw_deleted:
                    raw_deleted.append(sub_rel)
        ignored = self._ignoredPaths(wt_dir, [*raw_staged, *raw_deleted])
        staged = sorted(p for p in raw_staged if p not in ignored)
        deleted = sorted(p for p in raw_deleted if p not in ignored)
        return {
            "ok": True,
            "repo": repo_key,
            "wt_dir": wt_dir,
            "wt_prefix": eff_prefix,
            "branch": branch or "main",
            "staged": staged,
            "deleted": deleted,
            "ws_staged": sorted(f"{eff_prefix}{p}" for p in staged),
            "ws_deleted": sorted(f"{eff_prefix}{p}" for p in deleted),
        }

    def _ignoredPaths(
        self, wt_dir: Path, rel_paths: Sequence[str]
    ) -> Set[str]:
        """Return worktree-relative paths matched by gitignore (--no-index)."""
        if not rel_paths:
            return set()
        probe_to_rels: Dict[str, List[str]] = {}
        dir_symlinks: Dict[str, List[str]] = {}
        for rel in rel_paths:
            parts = [p for p in rel.split("/") if p]
            probe = rel
            has_sym = False
            for idx in range(1, len(parts)):
                anc = "/".join(parts[:idx])
                if (wt_dir / anc).is_symlink():
                    probe = anc
                    has_sym = True
                    break
            probe_to_rels.setdefault(probe, []).append(rel)
            probe_p = wt_dir / probe
            if probe_p.is_symlink() and probe_p.is_dir():
                dir_symlinks.setdefault(probe, []).append(rel)
            elif not has_sym and not probe_p.exists():
                for idx in range(1, len(parts)):
                    anc_dir = "/".join(parts[:idx]) + "/"
                    probe_to_rels.setdefault(anc_dir, []).append(rel)
        probes = sorted(probe_to_rels.keys())
        ignored: Set[str] = set()
        for start in range(0, len(probes), 200):
            chunk = probes[start : start + 200]
            res = self._runGit(
                ["check-ignore", "--no-index", "--stdin", "-z"],
                wt_dir,
                input_text="\0".join(chunk) + "\0",
            )
            if res.returncode in (0, 1):
                for raw_hit in (res.stdout or "").split("\0"):
                    hit = self._normalizeRel(raw_hit)
                    ignored.update(probe_to_rels.get(hit, ()))
            else:
                for single in chunk:
                    sr = self._runGit(
                        ["check-ignore", "--no-index", "--stdin", "-z"],
                        wt_dir,
                        input_text=f"{single}\0",
                    )
                    if sr.returncode == 0 and (sr.stdout or "").strip("\0"):
                        ignored.update(probe_to_rels.get(single, ()))
        for probe, origs in dir_symlinks.items():
            if self._matchDirRule(wt_dir, probe):
                ignored.update(origs)
        return ignored

    def checkRepoHygiene(self, plan: Mapping[str, Any]) -> List[Dict[str, str]]:
        """Run stray-artifact, private-leak, gitignore, and OPSEC gates."""
        repo = str(plan["repo"])
        ws_staged: List[str] = list(plan["ws_staged"])
        ws_deleted: List[str] = list(plan["ws_deleted"])
        violations: List[Dict[str, str]] = []
        for rel in ws_staged:
            low = rel.lower()
            for suf in self.STRAY_SUFFIXES:
                if low.endswith(suf):
                    violations.append({
                        "repo": repo,
                        "code": "STRAY_ARTIFACT",
                        "rel_path": rel,
                        "message": f"Blocked stray artifact {rel} ({suf}).",
                    })
                    break
            for marker in self.PRIVATE_PATH_MARKERS:
                if low.startswith(marker) or f"/{marker}" in low:
                    violations.append({
                        "repo": repo,
                        "code": "PRIVATE_OVERLAY_LEAK",
                        "rel_path": rel,
                        "message": f"Blocked private overlay path {rel}.",
                    })
                    break
        opsec = self.config_store.verifyStagedPaths(
            ws_staged, ws_deleted, verifier=self.hygiene
        )
        for item in opsec.get("violations") or ():
            row = dict(item)
            row["repo"] = repo
            violations.append(row)
        return violations

    @staticmethod
    def buildChangeId(
        message: str, plans: Sequence[Mapping[str, Any]], stamp: str
    ) -> str:
        """Mint a deterministic 40-hex Change-Id trailer for a commit wave."""
        parts = [message.strip(), stamp]
        for pl in plans:
            parts.append(str(pl["repo"]))
            parts.extend(pl["ws_staged"])
            parts.extend(pl["ws_deleted"])
        digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:40]
        return f"I{digest}"

    @staticmethod
    def buildCommitMessage(
        subject: str,
        change_id: str,
        core_commit: Optional[str] = None,
    ) -> str:
        """Append Change-Id and optional Core-Commit trailers to subject."""
        clean_subj = str(subject or "chore(workspace): multi-repo sync").strip()
        lines = [clean_subj, "", f"Change-Id: {change_id}"]
        if core_commit:
            lines.append(f"Core-Commit: {core_commit}")
        return "\n".join(lines) + "\n"

    def _resolveGitEnv(self, wt_dir: Path) -> Dict[str, str]:
        """Resolve git author/committer identity from repo or VCS config."""
        cfg = self.config_store.loadConfig()
        name_r = self._runGit(["config", "user.name"], wt_dir)
        mail_r = self._runGit(["config", "user.email"], wt_dir)
        name = (name_r.stdout or "").strip() if name_r.returncode == 0 else ""
        email = (mail_r.stdout or "").strip() if mail_r.returncode == 0 else ""
        author_name = name or str(cfg.get("author_name") or "MetaClaw Sprint Sealer")
        author_email = email or str(cfg.get("author_email") or "metaclaw@localhost")
        return {
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
        }

    def _commitRepo(
        self,
        plan: Mapping[str, Any],
        commit_msg: str,
        push: bool,
        remote: str,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Stage dirty paths and commit one repository, optionally pushing."""
        wt_dir: Path = plan["wt_dir"]
        env = self._resolveGitEnv(wt_dir)
        if plan["staged"]:
            add_r = self._runGit(["add", "--", *plan["staged"]], wt_dir, env)
            if add_r.returncode != 0:
                return None, f"git add failed in {plan['repo']}: {(add_r.stderr or add_r.stdout).strip()}"
        if plan["deleted"]:
            rm_r = self._runGit(
                ["rm", "--cached", "--ignore-unmatch", "--", *plan["deleted"]],
                wt_dir,
                env,
            )
            if rm_r.returncode != 0:
                return None, f"git rm failed in {plan['repo']}: {(rm_r.stderr or rm_r.stdout).strip()}"
        cm_r = self._runGit(["commit", "-m", commit_msg], wt_dir, env)
        if cm_r.returncode != 0:
            return None, f"git commit failed in {plan['repo']}: {(cm_r.stderr or cm_r.stdout).strip()}"
        hd_r = self._runGit(["rev-parse", "HEAD"], wt_dir)
        sha = (hd_r.stdout or "").strip()
        if hd_r.returncode != 0 or not sha:
            return None, f"git rev-parse HEAD failed in {plan['repo']}."
        pushed = False
        push_err: Optional[str] = None
        if push:
            branch = str(plan["branch"])
            pr = self._runGit(["push", remote, f"refs/heads/{branch}:refs/heads/{branch}"], wt_dir)
            if pr.returncode == 0:
                pushed = True
            else:
                push_err = (pr.stderr or pr.stdout or "git push failed").strip()
        rec: Dict[str, Any] = {
            "repo": plan["repo"],
            "branch": plan["branch"],
            "commit_sha": sha,
            "commit_sha12": sha[:12],
            "staged_count": len(plan["ws_staged"]),
            "deleted_count": len(plan["ws_deleted"]),
            "pushed": pushed,
        }
        if push_err:
            rec["push_error"] = push_err
        return rec, None

    def commitAll(
        self,
        message: str = "chore(workspace): multi-repo sync",
        projects: Sequence[str] = (),
        dry_run: bool = False,
        push: bool = False,
    ) -> Dict[str, Any]:
        """Pre-gate all dirty repos fail-closed, then commit topologically."""
        repos = self.discoverRepos(projects)
        if not repos:
            return {"ok": False, "error": "No git repositories discovered.", "repos": []}
        dirty_plans: List[Dict[str, Any]] = []
        for repo_key, wt_dir, wt_prefix in repos:
            info = self.inspectRepoDirty(repo_key, wt_dir, wt_prefix)
            if not info.get("ok"):
                return {"ok": False, "error": info.get("error"), "repos": []}
            if info["staged"] or info["deleted"]:
                dirty_plans.append(info)
        if not dirty_plans:
            return {"ok": True, "skipped": True, "dry_run": bool(dry_run), "repos": [], "commits": []}
        violations: List[Dict[str, str]] = []
        for pl in dirty_plans:
            violations.extend(self.checkRepoHygiene(pl))
        if violations:
            return {
                "ok": False,
                "reason": "hygiene_blocked",
                "dry_run": bool(dry_run),
                "violations": violations,
                "error": f"Hygiene pre-gate aborted before commit ({len(violations)} violation(s)).",
                "commits": [],
            }
        change_id = self.buildChangeId(message, dirty_plans, self._clock_fn())
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "change_id": change_id,
                "repos": [
                    {
                        "repo": pl["repo"],
                        "branch": pl["branch"],
                        "staged_paths": pl["ws_staged"],
                        "deleted_paths": pl["ws_deleted"],
                    }
                    for pl in dirty_plans
                ],
                "commits": [],
            }
        prov = self.config_store.resolveProvider()
        remote = str(prov.get("remote") or "origin")
        core_sha: Optional[str] = None
        if (self.paths.projects_root / ".git").exists():
            hd = self._runGit(["rev-parse", "HEAD"], self.paths.projects_root)
            if hd.returncode == 0 and (hd.stdout or "").strip():
                core_sha = hd.stdout.strip()
        commits: List[Dict[str, Any]] = []
        for pl in dirty_plans:
            trailer_core = None if pl["repo"] == "." else core_sha
            msg = self.buildCommitMessage(message, change_id, core_commit=trailer_core)
            rec, err = self._commitRepo(pl, msg, push=push, remote=remote)
            if err is not None or rec is None:
                return {"ok": False, "change_id": change_id, "commits": commits, "error": err}
            if pl["repo"] == ".":
                core_sha = rec["commit_sha"]
            commits.append(rec)
        return {
            "ok": True,
            "dry_run": False,
            "change_id": change_id,
            "core_commit": core_sha,
            "commits": commits,
        }

    @classmethod
    def formatCommitReport(cls, result: Mapping[str, Any]) -> str:
        """Render zero-backtick ASCII summary for multi-repo commit results."""
        tag = "[OK]" if result.get("ok") else "[ERROR]"
        mode = "dry-run" if result.get("dry_run") else "commit"
        lines: List[str] = [f"{tag} Multi-repo {mode}"]
        if result.get("change_id"):
            lines.append(f"  change_id : {result.get('change_id')}")
        if result.get("skipped"):
            lines.append("  status    : clean (0 dirty repositories)")
        for repo in result.get("repos") or ():
            lines.append(
                f"  - [plan] {repo.get('repo')} ({repo.get('branch')}): "
                f"{len(repo.get('staged_paths') or ())} staged, "
                f"{len(repo.get('deleted_paths') or ())} deleted"
            )
        for cm in result.get("commits") or ():
            push_tag = " pushed" if cm.get("pushed") else ""
            lines.append(
                f"  - [{cm.get('commit_sha12')}] {cm.get('repo')} "
                f"({cm.get('branch')}){push_tag}: "
                f"{cm.get('staged_count', 0)} staged, {cm.get('deleted_count', 0)} deleted"
            )
        for v in (result.get("violations") or ())[:10]:
            lines.append(
                f"  ! [{v.get('code')}] {v.get('repo')}: {v.get('rel_path')} - {v.get('message')}"
            )
        if result.get("error"):
            lines.append(f"  error     : {result.get('error')}")
        return "\n".join(lines)
