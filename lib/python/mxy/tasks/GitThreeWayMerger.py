"""Fenced index-free git merge-file 3-way auto-merger, SHA-256 BASE cache, & shadow checkpoints."""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.WorkspacePaths import WorkspacePaths

_REF_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class GitThreeWayMerger:
    """Caches served BASE texts by SHA-256, runs index-free 3-way merges, and writes checkpoint refs."""

    MAX_CACHED_BLOBS = 512
    MAX_CACHED_BYTES = 32 * 1024 * 1024
    MAX_HISTORY_PER_FILE = 8
    CHECKPOINT_REF_PREFIX = "refs/metaclaw/checkpoints"

    _CACHE_LOCK = threading.RLock()
    _BLOB_CACHE: "OrderedDict[Tuple[str, str], str]" = OrderedDict()
    _BLOB_BYTES: int = 0
    _FILE_SHA_HISTORY: Dict[Tuple[str, str], List[str]] = {}
    _STAGED_MERGES: Dict[Tuple[str, str, str], str] = {}

    def __init__(
        self,
        paths: WorkspacePaths,
        validator: Optional[CodeValidator] = None,
        patch_registry: Optional[Any] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None,
        git_bin: str = "git",
    ) -> None:
        """Bind WorkspacePaths, validator, PatchFormatRegistry, and injectable subprocess seam."""
        from mxy.tasks.PatchFormatRegistry import PatchFormatRegistry

        self.paths = paths
        self.validator = validator or CodeValidator()
        self.patch_registry = patch_registry or PatchFormatRegistry(validator=self.validator)
        self.run_cmd = run_cmd or self._default_run_cmd
        self.git_bin = git_bin
        self._root_key = str(self.paths.projects_root.resolve())

    @staticmethod
    def _default_run_cmd(
        argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float = 10.0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv),
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    @staticmethod
    def compute_sha256(text: str) -> str:
        """Compute lowercase 64-hex SHA-256 of LF-normalized UTF-8 text."""
        norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def _run_git(
        self, args: Sequence[str], cwd: Optional[Path] = None, extra_env: Optional[Mapping[str, str]] = None
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        if extra_env:
            env.update(extra_env)
        return self.run_cmd([self.git_bin, *args], cwd or self.paths.projects_root, env)

    def has_cached_sha(self, sha_prefix: str) -> bool:
        """Return True when sha_prefix (12..64 hex chars) is present in the in-memory BASE cache."""
        clean = str(sha_prefix or "").strip().lower()
        if len(clean) < 12:
            return False
        with self._CACHE_LOCK:
            if len(clean) == 64 and (self._root_key, clean) in self._BLOB_CACHE:
                return True
            return any(
                rk == self._root_key and full_sha.startswith(clean)
                for rk, full_sha in self._BLOB_CACHE.keys()
            )

    def cache_base_text(
        self,
        rel_path: str,
        content: str,
        sha256_hex: Optional[str] = None,
        source_route: str = "",
    ) -> str:
        """Cache LF-normalized BASE file text keyed by SHA-256 and per-path history."""
        _ = source_route
        norm_text = str(content or "").replace("\r\n", "\n").replace("\r", "\n")
        full_sha = (sha256_hex or self.compute_sha256(norm_text)).strip().lower()
        norm_rel = str(rel_path or "").strip().lstrip("./")
        entry_bytes = len(norm_text.encode("utf-8", errors="replace"))
        if entry_bytes > self.MAX_CACHED_BYTES // 2:
            return full_sha

        key = (self._root_key, full_sha)
        with self._CACHE_LOCK:
            if key in self._BLOB_CACHE:
                prev = self._BLOB_CACHE.pop(key)
                type(self)._BLOB_BYTES -= len(prev.encode("utf-8", errors="replace"))
            self._BLOB_CACHE[key] = norm_text
            type(self)._BLOB_BYTES += entry_bytes
            while (
                len(self._BLOB_CACHE) > self.MAX_CACHED_BLOBS
                or type(self)._BLOB_BYTES > self.MAX_CACHED_BYTES
            ) and self._BLOB_CACHE:
                _, evicted = self._BLOB_CACHE.popitem(last=False)
                type(self)._BLOB_BYTES = max(
                    0, type(self)._BLOB_BYTES - len(evicted.encode("utf-8", errors="replace"))
                )
            if norm_rel:
                hist_key = (self._root_key, norm_rel)
                hist = [s for s in self._FILE_SHA_HISTORY.get(hist_key, []) if s != full_sha]
                hist.append(full_sha)
                self._FILE_SHA_HISTORY[hist_key] = hist[-self.MAX_HISTORY_PER_FILE :]
        return full_sha

    def cache_files(
        self,
        rel_paths: Sequence[str],
        content_by_rel: Optional[Mapping[str, str]] = None,
        source_route: str = "",
    ) -> Dict[str, str]:
        """Cache multiple served workspace files by SHA-256 for /pack, /read-files, & /workspace-files."""
        cached: Dict[str, str] = {}
        provided = dict(content_by_rel or {})
        for raw_rel in rel_paths or ():
            clean = str(raw_rel or "").split("#", 1)[0].strip().lstrip("./")
            if not clean:
                continue
            target_p, err = self.paths.resolve_safe_file_target(clean)
            if err is not None or target_p is None:
                continue
            norm_rel = self.paths.format_rel(target_p)
            text = provided.get(norm_rel) if norm_rel in provided else provided.get(clean)
            if text is None:
                if not target_p.is_file():
                    continue
                try:
                    text = target_p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            cached[norm_rel] = self.cache_base_text(norm_rel, text, source_route=source_route)
        return cached

    def _read_head_blob(self, norm_rel: str, clean_sha: str) -> Optional[Tuple[str, str]]:
        if not norm_rel or not (self.paths.projects_root / ".git").exists():
            return None
        try:
            proc = self._run_git(["show", f"HEAD:{norm_rel}"])
        except OSError:
            return None
        if proc.returncode != 0 or not proc.stdout:
            return None
        head_sha = self.compute_sha256(proc.stdout)
        if clean_sha and not head_sha.startswith(clean_sha):
            return None
        self.cache_base_text(norm_rel, proc.stdout, sha256_hex=head_sha, source_route="git-head")
        return head_sha, proc.stdout.replace("\r\n", "\n").replace("\r", "\n")

    def lookup_base_text(
        self, expected_sha: str, rel_path: Optional[str] = None
    ) -> Optional[Tuple[str, str]]:
        """Resolve (full_sha256, base_text) from SHA-256 or >=12-hex prefix (or latest path history)."""
        clean_sha = str(expected_sha or "").strip().lower()
        norm_rel = str(rel_path or "").strip().lstrip("./")
        with self._CACHE_LOCK:
            if clean_sha and len(clean_sha) == 64:
                exact = self._BLOB_CACHE.get((self._root_key, clean_sha))
                if exact is not None:
                    return clean_sha, exact
            if norm_rel:
                for cand_sha in reversed(self._FILE_SHA_HISTORY.get((self._root_key, norm_rel), ())):
                    if not clean_sha or cand_sha.startswith(clean_sha):
                        txt = self._BLOB_CACHE.get((self._root_key, cand_sha))
                        if txt is not None:
                            return cand_sha, txt
            if len(clean_sha) >= 12:
                matches = [
                    (full_sha, txt)
                    for (rk, full_sha), txt in self._BLOB_CACHE.items()
                    if rk == self._root_key and full_sha.startswith(clean_sha)
                ]
                if len(matches) == 1:
                    return matches[0]
        return self._read_head_blob(norm_rel, clean_sha) if len(clean_sha) >= 12 else None

    def merge_texts(
        self, rel_path: str, target_path: Path, ours_text: str, base_text: str, theirs_text: str
    ) -> Dict[str, Any]:
        """Run 3-way merge across OURS, BASE, and THEIRS in a temp dir without touching .git/index."""
        norm_ours = ours_text.replace("\r\n", "\n").replace("\r", "\n")
        norm_base = base_text.replace("\r\n", "\n").replace("\r", "\n")
        norm_theirs = theirs_text.replace("\r\n", "\n").replace("\r", "\n")
        ours_sha = self.compute_sha256(norm_ours)
        base_sha = self.compute_sha256(norm_base)
        theirs_sha = self.compute_sha256(norm_theirs)

        if ours_sha == theirs_sha:
            return {
                "ok": True, "status": "idempotent", "auto_merged": False, "idempotent": True,
                "content": norm_ours, "conflict_count": 0, "ours_sha": ours_sha, "theirs_sha": theirs_sha,
            }
        if ours_sha == base_sha:
            valid, v_err = self.validator.validate_file_content(rel_path, target_path, norm_theirs)
            if v_err is not None:
                return {"ok": False, "status": "validation_failed", "status_code": 400, "error": v_err, "candidate_content": norm_theirs}
            return {
                "ok": True, "status": "fast_forward", "auto_merged": False, "idempotent": False,
                "content": valid, "conflict_count": 0, "ours_sha": ours_sha, "theirs_sha": theirs_sha,
            }
        if theirs_sha == base_sha:
            return {
                "ok": True, "status": "keep_ours", "auto_merged": False, "idempotent": True,
                "content": norm_ours, "conflict_count": 0, "ours_sha": ours_sha, "theirs_sha": theirs_sha,
            }

        with tempfile.TemporaryDirectory(prefix="wmc_git3way_") as td:
            tmp_dir = Path(td)
            ours_p, base_p, theirs_p = tmp_dir / "ours", tmp_dir / "base", tmp_dir / "theirs"
            ours_p.write_text(norm_ours, encoding="utf-8")
            base_p.write_text(norm_base, encoding="utf-8")
            theirs_p.write_text(norm_theirs, encoding="utf-8")
            try:
                proc = self._run_git(
                    ["merge-file", "-p", "-L", "OURS", "-L", "BASE", "-L", "THEIRS", str(ours_p), str(base_p), str(theirs_p)],
                    cwd=tmp_dir,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "ok": False, "status": "exec_error", "status_code": 409, "conflict_count": 1,
                    "error": f"git merge-file failed for {rel_path}: {exc}",
                }

        if proc.returncode == 0:
            valid, v_err = self.validator.validate_file_content(rel_path, target_path, proc.stdout)
            if v_err is not None:
                return {
                    "ok": False, "status": "validation_failed", "status_code": 409,
                    "conflict_count": 1, "error": v_err, "candidate_content": proc.stdout,
                }
            return {
                "ok": True, "status": "merged", "auto_merged": True, "idempotent": False,
                "content": valid, "conflict_count": 0, "ours_sha": ours_sha, "theirs_sha": theirs_sha,
            }
        if 1 <= proc.returncode <= 127:
            return {
                "ok": False, "status": "conflict", "status_code": 409,
                "conflict_count": proc.returncode, "ours_sha": ours_sha, "theirs_sha": theirs_sha,
                "error": f"HTTP 409 overlapping line collision in {rel_path} ({proc.returncode} hunk(s)).",
            }
        return {
            "ok": False, "status": "exec_error", "status_code": 409, "conflict_count": 1,
            "error": (proc.stderr or f"git merge-file exited {proc.returncode}").strip(),
        }

    def _stage_merged_result(self, norm_rel: str, ours_sha: str, content: str) -> None:
        with self._CACHE_LOCK:
            if len(self._STAGED_MERGES) >= 128:
                self._STAGED_MERGES.clear()
            self._STAGED_MERGES[(self._root_key, norm_rel, ours_sha)] = content

    def consume_staged_merge(self, rel_path: str, live_disk_text: str) -> Optional[str]:
        """Pop and return staged 3-way merged text matching (rel_path, live_disk_sha256)."""
        norm_rel = str(rel_path or "").strip().lstrip("./")
        ours_sha = self.compute_sha256(live_disk_text)
        with self._CACHE_LOCK:
            return self._STAGED_MERGES.pop((self._root_key, norm_rel, ours_sha), None)

    def merge_file_write(
        self, rel_path: str, target_path: Path, incoming_body: str, expected_sha: str, stage_result: bool = True
    ) -> Dict[str, Any]:
        """Resolve a [FILE] write when live disk OURS drifted from served BASE expected_sha."""
        norm_rel = self.paths.format_rel(target_path) if target_path else rel_path.strip().lstrip("./")
        ours_text = target_path.read_text(encoding="utf-8", errors="replace")
        ours_sha = self.compute_sha256(ours_text)
        if ours_sha == self.compute_sha256(incoming_body):
            return {"ok": True, "status": "idempotent", "auto_merged": False, "idempotent": True, "content": ours_text, "conflict_count": 0}
        base_hit = self.lookup_base_text(expected_sha, norm_rel)
        if base_hit is None:
            return {
                "ok": False, "status": "missing_base", "status_code": 409, "conflict_count": 1,
                "expected_sha12": str(expected_sha)[:12], "disk_sha12": ours_sha[:12],
                "error": f"Uncached BASE {str(expected_sha)[:12]} for {norm_rel} (live {ours_sha[:12]}).",
            }
        res = self.merge_texts(norm_rel, target_path, ours_text, base_hit[1], incoming_body)
        if res.get("ok") and stage_result:
            self._stage_merged_result(norm_rel, ours_sha, res["content"])
        return res

    def merge_patch_write(
        self,
        rel_path: str,
        target_path: Path,
        patch_bodies: Sequence[str],
        expected_sha: str = "",
        stage_result: bool = True,
    ) -> Dict[str, Any]:
        """Construct THEIRS from cached BASE + patch_bodies and 3-way merge against live OURS."""
        norm_rel = self.paths.format_rel(target_path) if target_path else rel_path.strip().lstrip("./")
        ours_text = target_path.read_text(encoding="utf-8", errors="replace")
        ours_sha = self.compute_sha256(ours_text)
        base_hit = self.lookup_base_text(expected_sha, norm_rel)
        if base_hit is None or (not expected_sha and base_hit[0] == ours_sha):
            return {
                "ok": False, "status": "missing_base", "status_code": 409, "conflict_count": 1,
                "expected_sha12": str(expected_sha)[:12], "disk_sha12": ours_sha[:12],
                "error": f"Uncached BASE for [PATCH:{norm_rel}] (live {ours_sha[:12]}).",
            }
        working_theirs = base_hit[1]
        for p_body in patch_bodies:
            spliced, sp_err = self.patch_registry.apply_patch(working_theirs, p_body, target_path)
            if sp_err is not None or spliced is None:
                return {"ok": False, "status": "invalid_patch", "status_code": 400, "error": sp_err or "Patch failed on BASE."}
            working_theirs = spliced
        norm_cand = self.validator.normalize_chunk(target_path, working_theirs)
        valid_theirs, v_err = self.validator.validate_file_content(norm_rel, target_path, working_theirs)
        if v_err is not None:
            return {"ok": False, "status": "validation_failed", "status_code": 400, "error": v_err, "candidate_content": norm_cand}
        res = self.merge_texts(norm_rel, target_path, ours_text, base_hit[1], valid_theirs)
        if res.get("ok") and stage_result:
            self._stage_merged_result(norm_rel, ours_sha, res["content"])
        return res

    @staticmethod
    def _sanitize_ref_token(raw: str, fallback: str) -> str:
        cleaned = _REF_TOKEN_RE.sub("_", str(raw or "").strip()).strip("./_-")
        return cleaned[:80] if cleaned else fallback

    def record_checkpoint(
        self, sprint_id: str, batch_id: str, written_files: Sequence[str] = (), message: str = ""
    ) -> Dict[str, Any]:
        """Record an optional green-batch git plumbing checkpoint under refs/metaclaw/checkpoints/."""
        try:
            gd_proc = self._run_git(["rev-parse", "--git-dir"])
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "skipped": True, "reason": str(exc), "ref": None, "commit": None}
        if gd_proc.returncode != 0 or not gd_proc.stdout.strip():
            return {"ok": False, "skipped": True, "reason": "not_a_git_repo", "ref": None, "commit": None}

        raw_gd = Path(gd_proc.stdout.strip())
        git_dir = raw_gd.resolve() if raw_gd.is_absolute() else (self.paths.projects_root / raw_gd).resolve()
        s_tok = self._sanitize_ref_token(sprint_id, "sprint")
        b_tok = self._sanitize_ref_token(batch_id, "batch")
        batch_ref = f"{self.CHECKPOINT_REF_PREFIX}/{s_tok}/{b_tok}"
        latest_ref = f"{self.CHECKPOINT_REF_PREFIX}/{s_tok}/latest"

        existing_rels: List[str] = []
        deleted_rels: List[str] = []
        for raw_p in written_files or ():
            tp, err = self.paths.resolve_safe_file_target(str(raw_p).strip())
            if err is None and tp is not None:
                (existing_rels if tp.is_file() else deleted_rels).append(self.paths.format_rel(tp))

        with tempfile.TemporaryDirectory(prefix="wmc_chkpt_") as td:
            shadow_idx = Path(td) / "shadow.index"
            live_idx = git_dir / "index"
            if live_idx.is_file():
                shutil.copy2(live_idx, shadow_idx)
            idx_env = {
                "GIT_INDEX_FILE": str(shadow_idx),
                "GIT_AUTHOR_NAME": "MetaClaw Checkpoint",
                "GIT_AUTHOR_EMAIL": "metaclaw@localhost",
                "GIT_COMMITTER_NAME": "MetaClaw Checkpoint",
                "GIT_COMMITTER_EMAIL": "metaclaw@localhost",
            }
            if not shadow_idx.is_file() and not existing_rels:
                self._run_git(["read-tree", "HEAD"], extra_env=idx_env)
            if existing_rels:
                add_p = self._run_git(["add", "--", *existing_rels], extra_env=idx_env)
                if add_p.returncode != 0:
                    return {"ok": False, "skipped": False, "error": add_p.stderr.strip(), "ref": batch_ref, "commit": None}
            if deleted_rels:
                self._run_git(["rm", "--cached", "--ignore-unmatch", "--", *deleted_rels], extra_env=idx_env)
            wt_p = self._run_git(["write-tree"], extra_env=idx_env)
            if wt_p.returncode != 0 or not wt_p.stdout.strip():
                return {"ok": False, "skipped": False, "error": wt_p.stderr.strip(), "ref": batch_ref, "commit": None}
            tree_oid = wt_p.stdout.strip()

            parent_oid = ""
            for cand_ref in (latest_ref, "HEAD"):
                rev_p = self._run_git(["rev-parse", "--verify", "--quiet", cand_ref])
                if rev_p.returncode == 0 and rev_p.stdout.strip():
                    parent_oid = rev_p.stdout.strip()
                    break
            p_args = ["-p", parent_oid] if parent_oid else []
            msg = (message or f"checkpoint {s_tok}/{b_tok}").strip()
            ct_p = self._run_git(["commit-tree", tree_oid, *p_args, "-m", msg], extra_env=idx_env)
            if ct_p.returncode != 0 or not ct_p.stdout.strip():
                return {"ok": False, "skipped": False, "error": ct_p.stderr.strip(), "ref": batch_ref, "commit": None}
            commit_oid = ct_p.stdout.strip()

        for ref_name in (batch_ref, latest_ref):
            up_p = self._run_git(["update-ref", ref_name, commit_oid])
            if up_p.returncode != 0:
                return {"ok": False, "skipped": False, "error": up_p.stderr.strip(), "ref": ref_name, "commit": None}
        return {"ok": True, "skipped": False, "ref": batch_ref, "latest_ref": latest_ref, "commit": commit_oid, "tree": tree_oid}
