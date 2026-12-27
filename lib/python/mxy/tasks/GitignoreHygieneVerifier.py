#!/usr/bin/env python3
"""Static verifier ensuring secrets/transients are gitignored and source trees stay unmasked."""

import argparse
import fnmatch
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

_TODO_LIB = Path(__file__).resolve().parents[2]
_COMMON_LIB = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
for _p in (_TODO_LIB, _COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class GitignoreHygieneVerifier:
    """Verifies workspace .gitignore coverage for secrets/transients and source trees."""

    REQUIRED_GITIGNORE_RELS: Tuple[str, ...] = (
        ".gitignore",
        "tasks/.gitignore",
        "chatx/.gitignore",
    )
    MANDATORY_IGNORED_PROBES: Tuple[str, ...] = (
        ".env",
        ".env.local",
        ".DS_Store",
        "scratch.bak",
        "scratch.tmp",
        "tasks/bin/__pycache__/mod.cpython-312.pyc",
        "tasks/tasks_bundle.txt",
        "chatx/chatx_bundle.txt",
        "tasks/data/.exec_auth_token",
        "tasks/data/.gcloud_probe_ro/sa_key.json",
        "tasks/data/.composer_queue/composer_queue.json",
        "tasks/data/.exec_queue/exec_queue.json",
        "tasks/data/.exec_logs/exec_0001.log",
        "tasks/data/.packs/attach_pack.txt",
        "tasks/data/.partial_files/part.json",
        "tasks/data/.quarantine/ERRORS.txt",
        "tasks/data/.quarantine.prev/ERRORS.txt",
        "tasks/data/.test_runs/scope/last_test_run.json",
        "tasks/data/.tokenizers/tokenizer.json",
        "tasks/data/.sync_todos_state.json",
        "tasks/data/last_test_output.txt",
        "tasks/data/last_test_run.json",
        "tasks/data/pending_sprint_launch.json",
        "tasks/data/symbol_index.json",
        "qs/data/account/sample/index.json",
        "qs/data/intermediary/sample/turn.json",
        "qs/data/gemini/chat.md",
        "qs/data/local_cas_archive/ab/blob.bin",
    )
    SOURCE_SUBTREES: Tuple[Tuple[str, str], ...] = (
        ("bin", "_gitignore_probe_cli.py"),
        ("lib", "python/wmc/_gitignore_probe_mod.py"),
        ("tests", "python/wmc/TestGitignoreProbe.py"),
    )

    def __init__(
        self,
        projects_root: Path,
        git_bin: Optional[str] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess]] = None,
    ) -> None:
        """Bind workspace root and injectable git binary and subprocess seams."""
        self.projects_root = Path(projects_root).expanduser().resolve()
        self.git_bin = git_bin or shutil.which("git") or "git"
        self._run_cmd = run_cmd or subprocess.run

    def collect_unmasked_probes(
        self, project_names: Optional[Sequence[str]] = None
    ) -> List[str]:
        """Build canonical source/test/config probe paths that stay unmasked."""
        projs = (
            list(
                dict.fromkeys(
                    str(p).strip().strip("/").split("/", 1)[0]
                    for p in project_names
                    if str(p).strip().strip("/")
                )
            )
            if project_names is not None
            else WorkspacePaths.discover_formal_projects(self.projects_root)
        )
        probes: List[str] = ["AGENTS.md", "Makefile"]
        check_prompts = project_names is None or bool(
            set(projs) & {"config", "core"}
        )
        if check_prompts and (self.projects_root / "config" / "prompts").is_dir():
            probes.append("config/prompts/sprint_plan.md")
        for proj in projs:
            proj_dir = self.projects_root / proj
            if not proj_dir.is_dir() or proj_dir.is_symlink():
                continue
            for subdir, leaf in self.SOURCE_SUBTREES:
                if (proj_dir / subdir).is_dir():
                    probes.append(f"{proj}/{subdir}/{leaf}")
        return list(dict.fromkeys(probes))

    @staticmethod
    def _strip_dot_slash(raw_path: str) -> str:
        """Strip leading './' path prefixes without stripping dotfile leading dots."""
        clean = str(raw_path or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        return clean

    def _has_git_worktree(self, worktree_dir: Optional[Path] = None) -> bool:
        """Return True if worktree_dir lies inside a git worktree reachable by git."""
        target_dir = (
            Path(worktree_dir).resolve()
            if worktree_dir is not None
            else self.projects_root
        )
        try:
            res = self._run_cmd(
                [
                    self.git_bin,
                    "-C",
                    str(target_dir),
                    "rev-parse",
                    "--is-inside-work-tree",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return (
                int(res.returncode) == 0
                and "true" in (res.stdout or "").lower()
            )
        except (OSError, subprocess.SubprocessError):
            return False

    def _nested_git_projects(self) -> Set[str]:
        """Return immediate non-symlink project names owning a nested .git entry."""
        if not self.projects_root.is_dir():
            return set()
        found: Set[str] = set()
        for child in self.projects_root.iterdir():
            if (
                child.is_dir()
                and not child.is_symlink()
                and not child.name.startswith(".")
                and (child / ".git").exists()
            ):
                found.add(child.name)
        return found

    def check_ignored_paths(self, rel_paths: Sequence[str]) -> Set[str]:
        """Return subset of workspace-relative rel_paths ignored by .gitignore rules."""
        norm_paths = [
            self._strip_dot_slash(p)
            for p in rel_paths
            if self._strip_dot_slash(p)
        ]
        if not norm_paths:
            return set()
        nested = self._nested_git_projects()
        root_rels: List[str] = []
        by_nested: Dict[str, List[str]] = {}
        for rel in norm_paths:
            if "/" in rel:
                first, sub_rel = rel.split("/", 1)
                if first in nested and sub_rel:
                    by_nested.setdefault(first, []).append(sub_rel)
                    continue
            root_rels.append(rel)

        ignored: Set[str] = set()
        if root_rels:
            if self._has_git_worktree(self.projects_root):
                ignored.update(
                    self._check_via_git_cli(root_rels, self.projects_root)
                )
            else:
                ignored.update(
                    self._check_via_pattern_fallback(
                        root_rels,
                        worktree_dir=self.projects_root,
                        include_children=True,
                        skip_children=nested,
                    )
                )
        for proj, sub_rels in by_nested.items():
            proj_dir = self.projects_root / proj
            if self._has_git_worktree(proj_dir):
                sub_ignored = self._check_via_git_cli(sub_rels, proj_dir)
            else:
                sub_ignored = self._check_via_pattern_fallback(
                    sub_rels,
                    worktree_dir=proj_dir,
                    include_children=False,
                )
            for sub in sub_ignored:
                ignored.add(f"{proj}/{sub}")
        return ignored

    def _check_via_git_cli(
        self,
        norm_paths: Sequence[str],
        worktree_dir: Optional[Path] = None,
    ) -> Set[str]:
        """Run git check-ignore --no-index --stdin from worktree_dir."""
        target_dir = (
            Path(worktree_dir).resolve()
            if worktree_dir is not None
            else self.projects_root
        )
        prefix_res = self._run_cmd(
            [
                self.git_bin,
                "-C",
                str(target_dir),
                "rev-parse",
                "--show-prefix",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        repo_prefix = (
            (prefix_res.stdout or "").strip().replace("\\", "/")
            if int(prefix_res.returncode) == 0
            else ""
        )
        payload = "\n".join(norm_paths) + "\n"
        res = self._run_cmd(
            [
                self.git_bin,
                "-C",
                str(target_dir),
                "check-ignore",
                "--no-index",
                "--stdin",
            ],
            input=payload,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if int(res.returncode) not in (0, 1):
            return self._check_via_pattern_fallback(
                norm_paths,
                worktree_dir=target_dir,
                include_children=(target_dir == self.projects_root),
            )
        ignored: Set[str] = set()
        for raw_ln in (res.stdout or "").splitlines():
            clean = self._strip_dot_slash(raw_ln)
            if repo_prefix and clean.startswith(repo_prefix):
                clean = clean[len(repo_prefix) :]
            if clean:
                ignored.add(clean)
        return ignored

    def _collect_gitignore_rules(
        self,
        worktree_dir: Optional[Path] = None,
        include_children: bool = True,
        skip_children: Optional[Set[str]] = None,
    ) -> List[Tuple[str, str, bool, bool]]:
        """Parse worktree and optional child .gitignore files into rule tuples."""
        base_dir = (
            Path(worktree_dir).resolve()
            if worktree_dir is not None
            else self.projects_root
        )
        skipped = skip_children or set()
        files: List[Tuple[str, Path]] = [("", base_dir / ".gitignore")]
        child_scopes: Set[str] = set()
        if include_children and base_dir.is_dir():
            for child in sorted(base_dir.iterdir()):
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and not child.name.startswith(".")
                    and child.name not in skipped
                ):
                    gi = child / ".gitignore"
                    if gi.is_file():
                        files.append((child.name, gi))
                    is_formal = all(
                        (child / req).is_dir()
                        for req in WorkspacePaths.FORMAL_PROJECT_DIRS
                    )
                    if gi.is_file() or is_formal:
                        child_scopes.add(child.name)
        rules: List[Tuple[str, str, bool, bool]] = []
        for scope_prefix, gi_path in files:
            if not gi_path.is_file():
                continue
            raw_text = gi_path.read_text(encoding="utf-8", errors="replace")
            for raw_line in raw_text.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                neg = line.startswith("!")
                if neg:
                    line = line[1 :].strip()
                if line.startswith("\\#") or line.startswith("\\!"):
                    line = line[1 :]
                dir_only = line.endswith("/")
                pat = line.rstrip("/")
                if (
                    not scope_prefix
                    and not neg
                    and dir_only
                    and pat.startswith("/")
                    and pat[1 :] in child_scopes
                ):
                    continue
                if pat:
                    rules.append((scope_prefix, pat, neg, dir_only))
        return rules

    @staticmethod
    def _rule_matches_rel(
        sub_rel: str, pat: str, dir_only: bool
    ) -> bool:
        """Evaluate one gitignore pattern against scope-relative POSIX path sub_rel."""
        anchored = pat.startswith("/")
        clean_pat = pat.lstrip("/")
        parts = sub_rel.split("/")
        ancestors = ["/".join(parts[:i]) for i in range(1, len(parts))]
        targets = ancestors if dir_only else [*ancestors, sub_rel]
        for cand in targets:
            if "/" in clean_pat or anchored:
                if fnmatch.fnmatchcase(cand, clean_pat):
                    return True
            else:
                leaf = cand.rsplit("/", 1)[-1]
                if fnmatch.fnmatchcase(leaf, clean_pat):
                    return True
        return False

    def _check_via_pattern_fallback(
        self,
        norm_paths: Sequence[str],
        worktree_dir: Optional[Path] = None,
        include_children: bool = True,
        skip_children: Optional[Set[str]] = None,
    ) -> Set[str]:
        """Pure-Python .gitignore evaluator for non-git synthetic workspaces."""
        rules = self._collect_gitignore_rules(
            worktree_dir=worktree_dir,
            include_children=include_children,
            skip_children=skip_children,
        )
        ignored: Set[str] = set()
        for rel in norm_paths:
            state = False
            for scope, pat, neg, dir_only in rules:
                if scope:
                    if not rel.startswith(f"{scope}/"):
                        continue
                    sub_rel = rel[len(scope) + 1 :]
                else:
                    sub_rel = rel
                if self._rule_matches_rel(sub_rel, pat, dir_only):
                    state = not neg
            if state:
                ignored.add(rel)
        return ignored

    def _pending_sprint_manual_commands(self) -> List[str]:
        """Collect manual_actions commands from active non-terminal sprints."""
        cand_files: List[Path] = []
        active_p = self.projects_root / "tasks" / "data" / "active_sprint.json"
        if active_p.is_file():
            cand_files.append(active_p)
        sprints_dir = self.projects_root / "tasks" / "data" / "sprints"
        if sprints_dir.is_dir():
            cand_files.extend(sorted(sprints_dir.glob("*.json")))
        inactive = {"COMPLETED", "ABORTED", "CANCELLED", "SUPERSEDED"}
        commands: List[str] = []
        for path in cand_files:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            records: List[Dict[str, Any]] = [doc]
            for val in doc.values():
                if isinstance(val, dict):
                    records.extend(
                        r for r in val.values() if isinstance(r, dict)
                    )
            for rec in records:
                if str(rec.get("status") or "").upper() in inactive:
                    continue
                actions = list(rec.get("manual_actions") or ())
                manifest = rec.get("manifest")
                if isinstance(manifest, dict):
                    actions.extend(manifest.get("manual_actions") or ())
                for act in actions:
                    if isinstance(act, dict) and act.get("command"):
                        commands.append(str(act["command"]))
        return commands

    def _find_stray_project_prompts(
        self,
        project_names: Optional[Sequence[str]],
        pending_cmds: Sequence[str],
    ) -> List[Dict[str, Any]]:
        """Flag stray project config/prompts directories and files."""
        if project_names is not None:
            child_dirs = [
                self.projects_root / str(p).strip()
                for p in project_names
                if str(p).strip()
                and str(p).strip() != "config"
                and not (self.projects_root / str(p).strip()).is_symlink()
            ]
        else:
            child_dirs = [
                c
                for c in sorted(
                    self.projects_root.iterdir(), key=lambda p: p.name
                )
                if c.is_dir()
                and not c.is_symlink()
                and not c.name.startswith(".")
                and c.name != "config"
            ]
        violations: List[Dict[str, Any]] = []
        for child_dir in child_dirs:
            stray_dir = child_dir / "config" / "prompts"
            if not stray_dir.exists() and not stray_dir.is_symlink():
                continue
            rel_dir = f"{child_dir.name}/config/prompts"
            if stray_dir.is_symlink() or not stray_dir.is_dir():
                if not any(rel_dir in cmd for cmd in pending_cmds):
                    violations.append({
                        "code": "STRAY_PROJECT_PROMPTS",
                        "rel_path": rel_dir,
                        "message": (
                            f"Stray project prompts path '{rel_dir}' is "
                            "forbidden; use root config/prompts/."
                        ),
                    })
                continue
            raw_files = [
                p for p in sorted(stray_dir.rglob("*"))
                if p.is_file() or p.is_symlink()
            ]
            if not raw_files:
                if not any(rel_dir in cmd for cmd in pending_cmds):
                    violations.append({
                        "code": "STRAY_PROJECT_PROMPTS",
                        "rel_path": rel_dir,
                        "message": (
                            f"Stray project prompts directory '{rel_dir}' is "
                            "forbidden; use root config/prompts/."
                        ),
                    })
                continue
            for f_path in raw_files:
                rel_f = f"{rel_dir}/{f_path.relative_to(stray_dir).as_posix()}"
                if any(rel_f in cmd or rel_dir in cmd for cmd in pending_cmds):
                    continue
                violations.append({
                    "code": "STRAY_PROJECT_PROMPTS",
                    "rel_path": rel_f,
                    "message": (
                        f"Stray project prompt '{rel_f}' is forbidden; "
                        "centralize prompts under root config/prompts/."
                    ),
                })
        return violations

    def _find_prompt_backup_clutter(
        self, pending_cmds: Sequence[str]
    ) -> List[Dict[str, Any]]:
        """Flag stale .bak/.tmp/.orig/~ backup files inside config/prompts/."""
        prompts_root = self.projects_root / "config" / "prompts"
        pending_prune = any(
            ("sync_prompts.py" in cmd and ("--prune" in cmd or "--apply" in cmd))
            or ("make" in cmd.lower() and "sync-prompts" in cmd.lower())
            for cmd in pending_cmds
        )
        if not prompts_root.is_dir() or pending_prune:
            return []
        violations: List[Dict[str, Any]] = []
        for cand in sorted(prompts_root.rglob("*")):
            if not cand.is_file():
                continue
            low = cand.name.lower()
            if low.endswith((".bak", ".tmp", ".orig")) or cand.name.endswith("~"):
                rel_b = (
                    f"config/prompts/{cand.relative_to(prompts_root).as_posix()}"
                )
                violations.append({
                    "code": "PROMPT_BACKUP_CLUTTER",
                    "rel_path": rel_b,
                    "message": (
                        f"Stale prompt backup '{rel_b}' must be pruned via "
                        "core/bin/sync_prompts.py --apply --prune."
                    ),
                })
        return violations

    def _resolveScopeFilter(
        self,
        project_names: Optional[Sequence[str]],
        require_project_gitignores: bool,
        present_only: bool = False,
    ) -> Tuple[Optional[List[str]], Tuple[str, ...], Tuple[str, ...], bool]:
        """Resolve scoped project slugs, gitignores, probes, and backup check."""
        eff_names: Optional[Sequence[str]] = project_names
        if eff_names is None and present_only:
            eff_names = WorkspacePaths.discover_formal_projects(
                self.projects_root
            )
        if eff_names is None:
            req_rels = (
                self.REQUIRED_GITIGNORE_RELS
                if require_project_gitignores
                else (".gitignore",)
            )
            return None, req_rels, self.MANDATORY_IGNORED_PROBES, True
        scoped_list = list(
            dict.fromkeys(
                str(p).strip().strip("/").split("/", 1)[0]
                for p in eff_names
                if str(p).strip().strip("/")
            )
        )
        scope_set = set(scoped_list)
        if not require_project_gitignores:
            req_rels = (".gitignore",)
        else:
            req_rels = tuple(
                gi_rel
                for gi_rel in self.REQUIRED_GITIGNORE_RELS
                if "/" not in gi_rel or gi_rel.split("/", 1)[0] in scope_set
            )
        mandatory = tuple(
            probe
            for probe in self.MANDATORY_IGNORED_PROBES
            if "/" not in probe or probe.split("/", 1)[0] in scope_set
        )
        check_backups = present_only or bool(scope_set & {"config", "core"})
        return scoped_list, req_rels, mandatory, check_backups

    def verify_workspace(
        self,
        project_names: Optional[Sequence[str]] = None,
        require_project_gitignores: bool = True,
        present_only: bool = False,
    ) -> Dict[str, Any]:
        """Verify .gitignore coverage, unmasked sources, and stray prompts."""
        violations: List[Dict[str, Any]] = []
        scoped_projs, req_rels, mandatory_probes, check_backups = (
            self._resolveScopeFilter(
                project_names,
                require_project_gitignores,
                present_only=present_only,
            )
        )
        for gi_rel in req_rels:
            if not (self.projects_root / gi_rel).is_file():
                violations.append(
                    {
                        "code": "MISSING_GITIGNORE_FILE",
                        "rel_path": gi_rel,
                        "message": f"Required {gi_rel} file is missing.",
                    }
                )

        unmasked_probes = self.collect_unmasked_probes(
            project_names=scoped_projs
        )
        all_probes = list(
            dict.fromkeys([*mandatory_probes, *unmasked_probes])
        )
        ignored_set = self.check_ignored_paths(all_probes)

        for secret_or_transient in mandatory_probes:
            if secret_or_transient not in ignored_set:
                violations.append(
                    {
                        "code": "UNIGNORED_TRANSIENT_OR_SECRET",
                        "rel_path": secret_or_transient,
                        "message": (
                            f"Mandatory secret or transient path "
                            f"'{secret_or_transient}' is NOT ignored by .gitignore."
                        ),
                    }
                )

        for src_probe in unmasked_probes:
            if src_probe in ignored_set:
                violations.append(
                    {
                        "code": "MASKED_SOURCE_TREE",
                        "rel_path": src_probe,
                        "message": (
                            f"Canonical source/test/config path '{src_probe}' "
                            "is accidentally masked by .gitignore."
                        ),
                    }
                )

        pending_cmds = self._pending_sprint_manual_commands()
        violations.extend(
            self._find_stray_project_prompts(scoped_projs, pending_cmds)
        )
        if check_backups:
            violations.extend(self._find_prompt_backup_clutter(pending_cmds))

        return {
            "ok": len(violations) == 0,
            "checked_ignored_count": len(mandatory_probes),
            "checked_unmasked_count": len(unmasked_probes),
            "violations": violations,
        }

    @classmethod
    def format_report(cls, result: Dict[str, Any]) -> str:
        """Render a concise human- and CI-readable verification summary."""
        if result.get("ok"):
            return (
                "[OK] GitignoreHygieneVerifier passed "
                f"({result.get('checked_ignored_count', 0)} ignored probes, "
                f"{result.get('checked_unmasked_count', 0)} source probes unmasked)."
            )
        violations = result.get("violations") or []
        lines = [f"[FAIL] GitignoreHygieneVerifier found {len(violations)} violation(s):"]
        for v in violations:
            lines.append(f"- [{v['code']}] {v['rel_path']} - {v['message']}")
        return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI argument parser for GitignoreHygieneVerifier."""
    ap = argparse.ArgumentParser(
        description=(
            "Verify workspace .gitignore coverage for secrets, transients, "
            "and source trees."
        )
    )
    ap.add_argument(
        "--projects-root",
        default=None,
        help="Explicit PROJECTS_ROOT directory (defaults to __file__ anchor).",
    )
    ap.add_argument(
        "--present-only",
        action="store_true",
        help="Check only formal sibling projects currently cloned on disk.",
    )
    ap.add_argument(
        "projects",
        nargs="*",
        default=None,
        help="Optional project slugs to scope source-tree masking checks.",
    )
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run GitignoreHygieneVerifier CLI and return POSIX exit status."""
    args = build_parser().parse_args(argv)
    default_root = Path(__file__).resolve().parents[5]
    root = (
        Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else default_root
    )
    verifier = GitignoreHygieneVerifier(root)
    scope = args.projects if args.projects else None
    result = verifier.verify_workspace(
        project_names=scope, present_only=bool(args.present_only)
    )
    report = verifier.format_report(result)
    stream = sys.stdout if result["ok"] else sys.stderr
    print(report, file=stream)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
