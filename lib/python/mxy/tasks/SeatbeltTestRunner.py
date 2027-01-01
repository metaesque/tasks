"""Kernel-jailed macOS Seatbelt unit-test & static-verifier runner for HodoBridgeHandler."""

import datetime
import shutil
"""Kernel-jailed macOS Seatbelt unit-test & static-verifier runner for HodoBridgeHandler."""

from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_ENGINE_TODO_ROOT = Path(__file__).resolve().parents[4]
_ENGINE_TODO_LIB = _ENGINE_TODO_ROOT / "lib" / "python"
_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # AtomicFileWriter  # noqa: E402
from .BridgeRequestLogFormatter import BridgeRequestLogFormatter  # noqa: E402
from .FileAttributionLedger import FileAttributionLedger  # noqa: E402
from .OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from .ProbeRunner import ProbeRunner  # noqa: E402
from .StaticCheckSpecBuilder import StaticCheckSpecBuilder  # noqa: E402
from .WorkspacePaths import WorkspacePaths  # noqa: E402


class SeatbeltTestRunner:
    """Runs tasks/bin/run_tests.py and fast static verifiers inside a read-only Seatbelt jail."""

    ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
    DEFAULT_SUITE_TIMEOUT_SEC = 180.0
    DEFAULT_STATIC_TIMEOUT_SEC = 45.0
    VENDOR_SYNC_TRIGGER_PROJECTS = frozenset({"core", "chatx", "audio"})

    def __init__(
        self, paths: WorkspacePaths, sandbox_bin: Optional[Path] = None,
        allow_unsandboxed_fallback: Optional[bool] = None,
        run_cmd: Optional[Callable[..., subprocess.CompletedProcess]] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
        venv_sync: Optional[Any] = None,
    ) -> None:
        """Bind WorkspacePaths, sandbox binary, subprocess seam, and OsPlatformAdapter."""
        self.paths: WorkspacePaths = paths
        self.sandbox_bin: Path = sandbox_bin if sandbox_bin is not None else ProbeRunner.DEFAULT_SANDBOX_BIN
        self.os_adapter: OsPlatformAdapter = os_adapter or OsPlatformAdapter()
        default_fb = self.os_adapter.os_family != OsPlatformAdapter.OS_MACOS
        self.allow_unsandboxed_fallback: bool = default_fb if allow_unsandboxed_fallback is None else bool(allow_unsandboxed_fallback)
        self._run_cmd = run_cmd
        self._venv_sync = venv_sync

    def resolve_target_projects(
        self, target_projects: Optional[Sequence[str]] = None, all_projects: bool = False,
    ) -> List[str]:
        """Resolve ordered formal testable project names under projects_root."""
        cands = WorkspacePaths.discover_formal_projects(self.paths.projects_root) if all_projects else list(target_projects or ())
        resolved: List[str] = []
        for raw_proj in cands:
            proj = str(raw_proj or "").strip()
            if proj and proj not in resolved and (self.paths.projects_root / proj / "tests").is_dir():
                resolved.append(proj)
        return resolved

    def _compute_fallback_pythonpaths(self) -> List[str]:
        """Return fallback engine PYTHONPATH entries when running in synthetic temp workspaces."""
        fallbacks: List[str] = []
        todo_pkg = self.paths.todo_project_root / "lib" / "python" / "mxy" / "tasks"
        if not ((todo_pkg / "WorkspacePaths.py").is_file() and (todo_pkg / "ProjectTestShardRunner.py").is_file()) and _ENGINE_TODO_LIB.is_dir():
            fallbacks.append(str(_ENGINE_TODO_LIB))
        if not (self.paths.projects_root / "core" / "lib" / "python" / "mxy" / "core").is_dir() and _COMMON_LIB_PYTHON.is_dir():
            fallbacks.append(str(_COMMON_LIB_PYTHON))
        return fallbacks

    @staticmethod
    def build_test_env(
        tmp_dir: Path, seatbelt_active: bool = True, extra_pythonpaths: Optional[Sequence[str]] = None,
        os_adapter: Optional[OsPlatformAdapter] = None,
    ) -> Dict[str, str]:
        """Construct clean test environment isolated to tmp_dir for TMPDIR and caches."""
        adp = os_adapter or OsPlatformAdapter()
        resolved_tmp = tmp_dir.resolve()
        mpl_dir, xdg_dir = resolved_tmp / "mpl", resolved_tmp / "xdg"
        mpl_dir.mkdir(parents=True, exist_ok=True)
        xdg_dir.mkdir(parents=True, exist_ok=True)
        py_bin_dir = str(Path(sys.executable).resolve().parent)
        existing = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
        posix_sys = [] if adp.os_family == OsPlatformAdapter.OS_WINDOWS else [
            "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin",
        ]
        env: Dict[str, str] = {
            "PATH": os.pathsep.join(dict.fromkeys([py_bin_dir, *posix_sys, *existing])),
            "HOME": str(Path.home()), "LANG": os.environ.get("LANG", "en_US.UTF-8"), "TERM": "dumb",
            "TMPDIR": str(resolved_tmp), "MPLCONFIGDIR": str(mpl_dir), "XDG_CACHE_HOME": str(xdg_dir),
            "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1", "GIT_TERMINAL_PROMPT": "0",
        }
        clean_py = list(dict.fromkeys(str(p) for p in (extra_pythonpaths or ()) if str(p).strip()))
        if clean_py:
            env["PYTHONPATH"] = os.pathsep.join(clean_py)
        if seatbelt_active:
            env[ProbeRunner.SEATBELT_ACTIVE_ENV] = "1"
        return adp.augment_sanitized_env(env, resolved_tmp)

    def build_static_check_specs(
        self, projects_scope: Sequence[str], all_projects: bool = False,
        env_path: Optional[str] = None, changed_files: Optional[Sequence[str]] = None,
        skip_oo_granularity: bool = False,
    ) -> List[Dict[str, Any]]:
        """Build ordered static-verifier specs for touched projects."""
        return StaticCheckSpecBuilder.buildSpecs(
            self.paths.projects_root, projects_scope, all_projects=all_projects,
            env_path=env_path, changed_files=changed_files, skip_oo_granularity=skip_oo_granularity,
        )

    @staticmethod
    def _max_parallel_workers(task_count: int) -> int:
        """Return bounded ThreadPoolExecutor worker count in [1, 8]."""
        cpu_cap = min(8, max(1, os.cpu_count() or 4))
        return max(1, min(cpu_cap, max(1, int(task_count))))

    @staticmethod
    def _make_isolated_job_env(base_env: Dict[str, str], tmp_dir: Path, slug: str) -> Tuple[Path, Dict[str, str]]:
        """Create an isolated sub-tempdir and environment for one concurrent jailed job."""
        job_tmp = (tmp_dir / (re.sub(r"[^A-Za-z0-9_.-]+", "_", slug)[:48] or "job")).resolve()
        mpl_dir, xdg_dir = job_tmp / "mpl", job_tmp / "xdg"
        mpl_dir.mkdir(parents=True, exist_ok=True)
        xdg_dir.mkdir(parents=True, exist_ok=True)
        return job_tmp, {**base_env, "TMPDIR": str(job_tmp), "MPLCONFIGDIR": str(mpl_dir), "XDG_CACHE_HOME": str(xdg_dir)}

    @classmethod
    def _compact_for_failure(cls, raw_text: str) -> str:
        """Compact passing '.' test rows out of raw_text while preserving failure blocks."""
        from mxy.tasks.TestLineFormatter import TestLineFormatter

        compacted = TestLineFormatter.compact_failure_log(raw_text)
        return compacted if compacted.strip() else raw_text

    @classmethod
    def _print_failing_harness(cls, harness_label: str, raw_out: str, exit_code: int) -> None:
        """Print compact failing harness output framed with 80-col dividers."""
        from mxy.tasks.TestLineFormatter import TestLineFormatter

        clean_body = cls._compact_for_failure(cls.ANSI_ESCAPE_RE.sub("", raw_out or "")).rstrip()
        body = clean_body or f"[exit code {exit_code}] (no stdout/stderr output captured)"
        framed = TestLineFormatter._frame_divider_block(body)
        sys.stdout.write(f"=== FAILING HARNESS: {harness_label} ===\n{framed}=== END FAILING HARNESS: {harness_label} (exit {exit_code}) ===\n")
        sys.stdout.flush()

    def _stream_popen_with_timeout(
        self, full_argv: List[str], env: Dict[str, str], timeout_sec: float, live_lock: Optional[Any],
    ) -> Tuple[int, str]:
        """Stream full_argv stdout/stderr live on newline boundaries while enforcing timeout_sec."""
        import codecs
        import contextlib
        import selectors
        import threading

        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        chunks: List[str] = []

        def _emit(line_txt: str) -> None:
            chunks.append(line_txt)
            with live_lock if live_lock is not None else contextlib.nullcontext():
                sys.stdout.write(line_txt)
                sys.stdout.flush()

        proc = subprocess.Popen(
            full_argv, cwd=str(self.paths.projects_root), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0,
        )
        if not self.os_adapter.supports_pipe_select():
            def _win_reader() -> None:
                for raw_ln in iter(proc.stdout.readline, b"") if proc.stdout else ():
                    txt = raw_ln.decode("utf-8", errors="replace")
                    _emit(txt if txt.endswith("\n") else f"{txt}\n")

            rd_t = threading.Thread(target=BridgeRequestLogFormatter.wrap_callable(_win_reader), daemon=True)
            rd_t.start()
            try:
                rc = int(proc.wait(timeout=max(1.0, float(timeout_sec))))
            except subprocess.TimeoutExpired:
                proc.kill()
                rd_t.join(timeout=1.0)
                return 124, f"{''.join(chunks)}\n[TIMEOUT] Test command exceeded {timeout_sec:.1f}s limit.\n"
            rd_t.join(timeout=1.0)
            return rc, "".join(chunks)

        dec, partial, timed_out = codecs.getincrementaldecoder("utf-8")("replace"), "", False
        try:
            with selectors.DefaultSelector() as sel:
                if proc.stdout is not None:
                    os.set_blocking(proc.stdout.fileno(), False)
                    sel.register(proc.stdout, selectors.EVENT_READ)
                while sel.get_map():
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        timed_out = True
                        proc.kill()
                        break
                    for key, _ in sel.select(timeout=min(0.1, rem)):
                        try:
                            raw = os.read(key.fileobj.fileno(), 16384)
                        except BlockingIOError:
                            continue
                        except OSError:
                            raw = b""
                        if not raw:
                            sel.unregister(key.fileobj)
                            partial += dec.decode(b"", final=True)
                            if partial:
                                _emit(partial if partial.endswith("\n") else f"{partial}\n")
                                partial = ""
                            break
                        partial += dec.decode(raw, final=False)
                        while "\n" in partial:
                            ln, partial = partial.split("\n", 1)
                            _emit(f"{ln}\n")
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
        rc = int(proc.wait())
        if timed_out:
            return 124, f"{''.join(chunks)}\n[TIMEOUT] Test command exceeded {timeout_sec:.1f}s limit.\n"
        return rc, "".join(chunks)

    def _exec_jailed_command(
        self, inner_argv: List[str], tmp_dir: Path, env: Dict[str, str], sandbox_active: bool,
        extra_deny_reads: Tuple[str, ...], timeout_sec: float, stream_live: bool = False,
        live_lock: Optional[Any] = None, sandbox_mode: str = OsPlatformAdapter.MODE_MACOS_SEATBELT,
    ) -> Tuple[int, str]:
        """Execute inner_argv inside active OS sandbox and return (rc, combined_out)."""
        if sandbox_active and sandbox_mode == OsPlatformAdapter.MODE_LINUX_BWRAP:
            full_argv = self.os_adapter.build_bwrap_argv(
                inner_argv, tmp_dir=tmp_dir, cwd=self.paths.projects_root,
                unshare_net=False, extra_deny_dirs=extra_deny_reads,
            )
        elif sandbox_active and sandbox_mode != OsPlatformAdapter.MODE_WINDOWS_AST:
            profile = ProbeRunner.build_seatbelt_profile(
                tmp_dir, include_net_deny=ProbeRunner._supports_seatbelt_net_clause(self.sandbox_bin),
                allow_localhost_net=True, allow_docker_socket=False, extra_deny_read_paths=extra_deny_reads,
                include_signal_deny=ProbeRunner._supports_seatbelt_signal_clause(self.sandbox_bin),
            )
            full_argv = [str(self.sandbox_bin), "-p", profile, *inner_argv]
        else:
            full_argv = list(inner_argv)
        try:
            if self._run_cmd is not None:
                proc = self._run_cmd(full_argv, cwd=str(self.paths.projects_root), env=env, timeout=timeout_sec)
                return int(proc.returncode), (proc.stdout or "") + (proc.stderr or "")
            if stream_live:
                return self._stream_popen_with_timeout(full_argv, env, timeout_sec, live_lock)
            proc = subprocess.run(
                full_argv, cwd=str(self.paths.projects_root), env=env,
                capture_output=True, text=True, timeout=max(1.0, float(timeout_sec)), check=False,
            )
            return int(proc.returncode), (proc.stdout or "") + (proc.stderr or "")
        except subprocess.TimeoutExpired as exc:
            out_s = exc.stdout if isinstance(exc.stdout, str) else ""
            err_s = exc.stderr if isinstance(exc.stderr, str) else ""
            return 124, f"{out_s}{err_s}\n[TIMEOUT] Test command exceeded {timeout_sec:.1f}s limit.\n"
        except OSError as exc:
            return 127, f"[EXEC ERROR] {exc}\n"

    def _resolve_sandbox_state(self, use_sandbox: bool) -> Tuple[bool, bool, str]:
        """Determine (sandbox_active, inherited_seatbelt, mode_label) across OS families."""
        if not use_sandbox:
            return False, False, OsPlatformAdapter.MODE_UNSANDBOXED
        if self._run_cmd is not None and self.sandbox_bin.is_file():
            return True, False, OsPlatformAdapter.MODE_MACOS_SEATBELT
        return self.os_adapter.resolve_sandbox_backend(
            use_sandbox=True, allow_unsandboxed_fallback=self.allow_unsandboxed_fallback,
            seatbelt_can_apply_fn=lambda: ProbeRunner.can_apply_seatbelt(self.sandbox_bin),
            seatbelt_inherited_fn=lambda: ProbeRunner.is_inherited_seatbelt_jail(self.sandbox_bin),
        )

    def _run_single_unit_job(
        self, idx: int, proj: str, runner_script: Path, tmp_dir: Path,
        base_env: Dict[str, str], sandbox_active: bool, extra_deny: Tuple[str, ...],
        timeout_sec: float, verbose: bool, live_lock: Optional[Any] = None,
        sandbox_mode: str = OsPlatformAdapter.MODE_MACOS_SEATBELT,
    ) -> Dict[str, Any]:
        """Run one project unit suite inside an isolated jailed tempdir and stream rows live."""
        job_tmp, job_env = self._make_isolated_job_env(base_env, tmp_dir, f"u_{idx:02d}_{proj}")
        if verbose:
            job_env["WMC_TEST_VERBOSE"] = "1"
        mode_flag = "-v" if verbose else "-q"
        cmd = [
            sys.executable, str(runner_script), "--projects-root", str(self.paths.projects_root),
            "--no-log", "--no-banner", mode_flag, proj,
        ]
        stream_live = self._run_cmd is None
        p_t0 = time.monotonic()
        rc, out_chunk = self._exec_jailed_command(
            cmd, job_tmp, job_env, sandbox_active, extra_deny, timeout_sec,
            stream_live=stream_live, live_lock=live_lock, sandbox_mode=sandbox_mode,
        )
        return {"proj": proj, "rc": rc, "out": out_chunk, "duration_sec": round(time.monotonic() - p_t0, 3), "streamed": stream_live}

    def _run_single_static_job(
        self, idx: int, spec: Dict[str, Any], tmp_dir: Path, base_env: Dict[str, str],
        sandbox_active: bool, extra_deny: Tuple[str, ...],
        sandbox_mode: str = OsPlatformAdapter.MODE_MACOS_SEATBELT,
    ) -> Dict[str, Any]:
        """Run one static verifier inside an isolated jailed tempdir and buffer its output."""
        job_tmp, job_env = self._make_isolated_job_env(base_env, tmp_dir, f"s_{idx:02d}_{spec['id']}")
        s_t0 = time.monotonic()
        s_rc, s_out = self._exec_jailed_command(
            spec["argv"], job_tmp, job_env, sandbox_active, extra_deny,
            self.DEFAULT_STATIC_TIMEOUT_SEC, sandbox_mode=sandbox_mode,
        )
        return {"spec": spec, "rc": s_rc, "out": s_out, "elapsed": time.monotonic() - s_t0}

    def _fold_static_outcome(
        self, outcome: Dict[str, Any], projs: List[str], verbose: bool,
        failed_projects: List[str], project_results: Dict[str, Dict[str, Any]],
        static_results: List[Dict[str, Any]], failing_harnesses: List[Dict[str, Any]], log_parts: List[str],
    ) -> Tuple[bool, int]:
        """Fold one ordered static verifier outcome into suite logs, metadata, and stdout."""
        return StaticCheckSpecBuilder.foldOutcome(
            outcome, projs, verbose, failed_projects, project_results,
            static_results, failing_harnesses, log_parts, self._print_failing_harness,
        )

    def _run_jailed_batches(
        self, projs: List[str], static_specs: List[Dict[str, Any]],
        runner_script: Path, tmp_dir: Path, env: Dict[str, str],
        sandbox_active: bool, extra_deny: Tuple[str, ...], timeout_sec: float, verbose: bool,
        sandbox_mode: str = OsPlatformAdapter.MODE_MACOS_SEATBELT,
    ) -> Tuple[
        bool, int, List[str], List[Dict[str, Any]],
        Dict[str, Dict[str, Any]], List[str], List[Dict[str, Any]],
    ]:
        """Execute project unit suites and static checks concurrently in canonical log order."""
        import threading
        from mxy.tasks.ProjectTestShardRunner import ProjectTestShardRunner

        if sandbox_active and sandbox_mode == OsPlatformAdapter.MODE_MACOS_SEATBELT:
            ProbeRunner._supports_seatbelt_net_clause(self.sandbox_bin)
            ProbeRunner._supports_seatbelt_signal_clause(self.sandbox_bin)

        live_lock = threading.Lock()
        unit_env = ProjectTestShardRunner.configure_suite_env(env, len(projs))
        workers = self._max_parallel_workers(len(projs) + len(static_specs))
        unit_fn = BridgeRequestLogFormatter.wrap_callable(self._run_single_unit_job)
        static_fn = BridgeRequestLogFormatter.wrap_callable(self._run_single_static_job)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            unit_futs = [
                pool.submit(unit_fn, idx, proj, runner_script, tmp_dir, unit_env, sandbox_active, extra_deny, timeout_sec, verbose, live_lock, sandbox_mode)
                for idx, proj in enumerate(projs)
            ]
            static_futs = [
                pool.submit(static_fn, idx, spec, tmp_dir, env, sandbox_active, extra_deny, sandbox_mode)
                for idx, spec in enumerate(static_specs)
            ]
            unit_outcomes = [f.result() for f in unit_futs]
            static_outcomes = [f.result() for f in static_futs]

        failed_projects, static_results, failing_harnesses, log_parts = [], [], [], []
        project_results: Dict[str, Dict[str, Any]] = {}
        overall_ok, first_fail_rc = True, 0

        for u_out in unit_outcomes:
            proj, rc, out_chunk = u_out["proj"], int(u_out["rc"]), str(u_out["out"] or "")
            if out_chunk:
                log_parts.append(out_chunk)
            p_ok = rc == 0
            eff_rc = 0 if p_ok else (rc or 1)
            if not p_ok:
                overall_ok, first_fail_rc = False, (first_fail_rc or eff_rc)
                if proj not in failed_projects:
                    failed_projects.append(proj)
                self._print_failing_harness(proj, out_chunk, eff_rc)
                failing_harnesses.append({"label": proj, "exit_code": eff_rc, "output": out_chunk})
            elif verbose and not u_out.get("streamed") and out_chunk.strip():
                sys.stdout.write(out_chunk.rstrip() + "\n")
                sys.stdout.flush()
            project_results[proj] = {"ok": p_ok, "exit_code": eff_rc, "duration_sec": u_out["duration_sec"]}

        for s_out_item in static_outcomes:
            s_ok, s_eff_rc = self._fold_static_outcome(
                s_out_item, projs, verbose, failed_projects, project_results,
                static_results, failing_harnesses, log_parts,
            )
            if not s_ok:
                overall_ok, first_fail_rc = False, (first_fail_rc or s_eff_rc)
        return overall_ok, first_fail_rc, failed_projects, static_results, project_results, log_parts, failing_harnesses

    def _allocate_run_ids(
        self, test_run_id: Optional[int] = None, ingest_seq: Optional[int] = None
    ) -> Tuple[int, int]:
        """Resolve explicit or newly allocated monotonic (test_run_id, ingest_seq)."""
        if test_run_id is not None and ingest_seq is not None:
            return int(test_run_id), int(ingest_seq)
        alloc_tid, alloc_iseq = FileAttributionLedger(self.paths.with_scope(None)).next_test_run_id()
        eff_tid = int(test_run_id) if test_run_id is not None else alloc_tid
        eff_iseq = int(ingest_seq) if ingest_seq is not None else alloc_iseq
        return eff_tid, eff_iseq

    def persist_test_artifacts(
        self, overall_ok: bool, exit_code: int, ran_projects: Sequence[str],
        failed_projects: Sequence[str], static_checks: Sequence[Dict[str, Any]],
        sandbox_mode: str, duration_sec: float, raw_output: str,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, acknowledged: bool = False,
        project_results: Optional[Dict[str, Dict[str, Any]]] = None, test_scope_mode: str = "full",
        test_run_id: Optional[int] = None, ingest_seq: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Persist ANSI-stripped last_test_output.txt and last_test_run.json."""
        eff_tid, eff_iseq = self._allocate_run_ids(test_run_id, ingest_seq)
        norm_sess, norm_tab, norm_scope = StaticCheckSpecBuilder.normalizeOriginProvenance(
            origin_session_id, origin_tab_id, origin_chat_scope
        )
        test_scope = WorkspacePaths.resolve_test_scope_id(norm_scope, norm_sess, norm_tab) or self.paths.scope_id
        target_paths = self.paths.with_scope(test_scope)
        clean_log = self.ANSI_ESCAPE_RE.sub("", raw_output or "").rstrip() + "\n"
        if not overall_ok:
            clean_log = self._compact_for_failure(clean_log)
        out_dir = target_paths.scoped_test_runs_dir() if test_scope else target_paths.todo_engine_data_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        out_txt = target_paths.last_test_output_path
        workspace.AtomicFileWriter.write_text_atomic(out_txt, clean_log)
        meta = StaticCheckSpecBuilder.buildTestRunMeta(
            self.paths, out_txt, overall_ok, exit_code, ran_projects, failed_projects, static_checks,
            sandbox_mode, duration_sec, norm_sess, norm_tab, norm_scope, acknowledged,
            project_results, test_scope_mode=test_scope_mode,
            test_run_id=eff_tid, ingest_seq=eff_iseq,
        )
        workspace.AtomicFileWriter.write_json_atomic(target_paths.last_test_run_path, meta, indent=2)
        return meta

    def _build_unavailable_or_empty_result(
        self, projs: List[str], sandbox_unavailable: bool, test_run_id: int = 0, ingest_seq: int = 0,
    ) -> Dict[str, Any]:
        """Build early-return suite payload for skipped or missing sandbox."""
        if not sandbox_unavailable:
            return {
                "ran": False, "ok": True, "exit_code": 0, "projects": [], "failed_projects": [],
                "project_results": {}, "static_checks": [], "sandbox_mode": "skipped",
                "summary": "No testable code projects touched.", "test_run_id": int(test_run_id), "ingest_seq": int(ingest_seq),
            }
        err_msg = f"Seatbelt sandbox binary unavailable at {self.sandbox_bin}."
        return {
            "ran": False, "ok": False, "exit_code": 127, "projects": projs, "failed_projects": list(projs),
            "project_results": {p: {"ok": False, "exit_code": 127, "duration_sec": 0.0} for p in projs},
            "static_checks": [], "sandbox_mode": "unavailable", "error": err_msg, "output_tail": err_msg,
            "test_run_id": int(test_run_id), "ingest_seq": int(ingest_seq),
        }

    def _ensure_pretest_env_sync(
        self, inherited_seatbelt: bool, projs: List[str],
        eff_tid: int, eff_iseq: int,
    ) -> Optional[Dict[str, Any]]:
        """Run stamp-gated VenvSyncEngine.ensureSynced() before jailed workers."""
        if (
            inherited_seatbelt
            or os.environ.get(ProbeRunner.SEATBELT_ACTIVE_ENV) == "1"
            or (self._run_cmd is not None and self._venv_sync is None)
        ):
            return None
        eng = self._venv_sync or workspace.VenvSyncEngine(
            projects_root=self.paths.projects_root
        )
        res = eng.ensureSynced(create_if_missing=False)
        if res.get("ok"):
            return None
        err_msg = str(res.get("error") or "Pre-test .venv requirements sync failed.")
        return {
            "ran": False, "ok": False, "exit_code": 1, "projects": projs,
            "failed_projects": list(projs),
            "project_results": {
                p: {"ok": False, "exit_code": 1, "duration_sec": 0.0} for p in projs
            },
            "static_checks": [], "sandbox_mode": "env-sync-failed",
            "error": err_msg, "output": err_msg, "output_tail": err_msg,
            "test_run_id": int(eff_tid), "ingest_seq": int(eff_iseq),
        }

    def run_suite(
        self, target_projects: Optional[Sequence[str]] = None, all_projects: bool = False,
        run_static_checks: bool = True, use_sandbox: bool = True, verbose: bool = False,
        persist_logs: bool = True, timeout_sec: float = DEFAULT_SUITE_TIMEOUT_SEC,
        origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None,
        origin_chat_scope: Optional[str] = None, changed_files: Optional[Sequence[str]] = None,
        skip_oo_granularity: bool = False, test_run_id: Optional[int] = None,
        ingest_seq: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Run unit tests + optional static checks in active sandbox and emit 80-col banner."""
        from .TestLineFormatter import TestLineFormatter

        eff_tid, eff_iseq = self._allocate_run_ids(test_run_id, ingest_seq)
        raw_projs = self.resolve_target_projects(target_projects, all_projects=all_projects)
        raw_scope = raw_projs if all_projects else list(dict.fromkeys([*raw_projs, *(target_projects or ())]))
        sprint_projs = (
            [] if all_projects
            else StaticCheckSpecBuilder.resolveSprintTargetProjects(self.paths, origin_session_id, origin_tab_id, origin_chat_scope)
        )
        if sprint_projs and not all_projects:
            projs = [p for p in raw_projs if p in sprint_projs] or (self.resolve_target_projects(sprint_projs) if raw_projs else [])
            static_scope = ([p for p in raw_scope if p in sprint_projs] or list(sprint_projs)) if raw_scope else []
            req_clean = [str(p).strip().strip("/") for p in (target_projects or ()) if str(p).strip().strip("/") not in ("", "config")]
            skipped_projs = [p for p in dict.fromkeys([*raw_projs, *req_clean]) if p not in projs]
        else:
            projs, static_scope, skipped_projs = raw_projs, raw_scope, []
        static_specs = self.build_static_check_specs(static_scope, all_projects=all_projects, changed_files=changed_files, skip_oo_granularity=skip_oo_granularity) if run_static_checks else []
        if not projs and not static_specs:
            return self._build_unavailable_or_empty_result(projs, False, eff_tid, eff_iseq)
        sandbox_active, inherited_seatbelt, sandbox_mode = self._resolve_sandbox_state(use_sandbox)
        if sandbox_mode == OsPlatformAdapter.MODE_UNAVAILABLE:
            return self._build_unavailable_or_empty_result(projs, True, eff_tid, eff_iseq)
        if sync_fail := self._ensure_pretest_env_sync(inherited_seatbelt, projs, eff_tid, eff_iseq):
            return sync_fail

        ws_runner = self.paths.todo_project_root / "bin" / "run_tests.py"
        runner_script = ws_runner if ws_runner.is_file() else (_ENGINE_TODO_ROOT / "bin" / "run_tests.py")
        extra_deny = (str((self.paths.projects_root / "tasks" / "data" / ".gcloud_probe_ro").resolve()),)
        t0, test_scope_mode = time.monotonic(), "full"
        with tempfile.TemporaryDirectory(prefix="wmc_test_sb_") as tmp_s:
            tmp_dir = Path(tmp_s).resolve()
            env = self.build_test_env(tmp_dir, seatbelt_active=(sandbox_active or inherited_seatbelt), extra_pythonpaths=self._compute_fallback_pythonpaths(), os_adapter=self.os_adapter)
            if verbose:
                env["WMC_TEST_VERBOSE"] = "1"
            if changed_files and not all_projects and projs:
                from .IncrementalTestImpactResolver import IncrementalTestImpactResolver

                test_scope_mode = IncrementalTestImpactResolver(self.paths.projects_root).stage_env_filter(changed_files, projs, tmp_dir, env)
            if run_static_checks:
                static_specs = self.build_static_check_specs(static_scope, all_projects=all_projects, env_path=env.get("PATH"), changed_files=changed_files, skip_oo_granularity=skip_oo_granularity)
            overall_ok, first_fail_rc, failed_projects, static_results, project_results, log_parts, failing_harnesses = self._run_jailed_batches(
                projs, static_specs, runner_script, tmp_dir, env, sandbox_active, extra_deny, timeout_sec, verbose, sandbox_mode=sandbox_mode,
            )
        for sp in skipped_projs:
            project_results.setdefault(sp, {"ok": True, "exit_code": 0, "duration_sec": 0.0, "skipped_out_of_scope": True})

        elapsed = time.monotonic() - t0
        passed_projs = [p for p in projs if p not in failed_projects]
        proj_lbl = ", ".join(failed_projects if not overall_ok else projs) or "none"
        banner_detail = f"{len(passed_projs)}/{len(projs)} project(s) passed in {elapsed:.2f}s ({proj_lbl})"
        if failed_static := [s["id"] for s in static_results if not s.get("ok")]:
            banner_detail += f" [static failed: {', '.join(failed_static)}]"
        summary_banner = TestLineFormatter.format_summary_banner(overall_ok, banner_detail)
        if self._run_cmd is None or verbose or not overall_ok:
            sys.stdout.write(summary_banner)
            sys.stdout.flush()
        log_parts.append(summary_banner)

        clean_out = self.ANSI_ESCAPE_RE.sub("", "".join(log_parts)).rstrip() + "\n"
        if not overall_ok:
            clean_out = self._compact_for_failure(clean_out)
        eff_rc = 0 if overall_ok else (first_fail_rc or 1)
        meta = self.persist_test_artifacts(
            overall_ok=overall_ok, exit_code=eff_rc, ran_projects=projs, failed_projects=failed_projects,
            static_checks=static_results, sandbox_mode=sandbox_mode, duration_sec=elapsed, raw_output=clean_out,
            origin_session_id=origin_session_id, origin_tab_id=origin_tab_id, origin_chat_scope=origin_chat_scope,
            acknowledged=False, project_results=project_results, test_scope_mode=test_scope_mode,
            test_run_id=eff_tid, ingest_seq=eff_iseq,
        ) if persist_logs else None
        test_scope = WorkspacePaths.resolve_test_scope_id(origin_chat_scope, origin_session_id, origin_tab_id) or self.paths.scope_id
        rel_log = meta["log_rel_path"] if isinstance(meta, dict) and meta.get("log_rel_path") else self.paths.format_rel(self.paths.with_scope(test_scope).last_test_output_path)
        return {
            "ran": True, "ok": overall_ok, "exit_code": eff_rc, "projects": projs,
            "failed_projects": failed_projects, "project_results": project_results,
            "static_checks": static_results, "failing_harnesses": failing_harnesses,
            "sandbox_mode": sandbox_mode, "test_scope_mode": test_scope_mode,
            "duration_sec": round(elapsed, 3), "test_run_id": eff_tid, "ingest_seq": eff_iseq,
            "meta": meta, "rel_log_path": rel_log,
            "output": clean_out, "output_tail": "\n".join(clean_out.strip().splitlines()[-30 : ]),
        }
