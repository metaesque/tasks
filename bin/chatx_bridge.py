#!/usr/bin/env python3
"""Zero-CWD CLI entrypoint for gemclaw-serve / gemx-bridge on 127.0.0.1:8766."""

import argparse
import http.server
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import resource as _resource_mod
except ImportError:  # pragma: no cover
    _resource_mod = None  # type: ignore[assignment]

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
LIB_PYTHON_DIR = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON_DIR = PROJECT_ROOT.parent / "core" / "lib" / "python"
TARGET_NOFILE_LIMIT = 24576

for _sys_dir in (COMMON_LIB_PYTHON_DIR, LIB_PYTHON_DIR):
    if _sys_dir.is_dir() and str(_sys_dir) not in sys.path:
        sys.path.insert(0, str(_sys_dir))

from mxy.tasks.CapabilityDiscoveryService import CapabilityDiscoveryService  # noqa: E402
from mxy.tasks.DaemonCodeWatchdog import DaemonCodeWatchdog  # noqa: E402
from mxy.tasks.DaemonLogRotator import DaemonLogRotator  # noqa: E402
from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def raise_nofile_limit(
    target_limit: int = TARGET_NOFILE_LIMIT, res_mod: Any = None
) -> Tuple[int, int]:
    """Raise soft RLIMIT_NOFILE toward min(hard, target_limit) safely."""
    eff_res = _resource_mod if res_mod is None else res_mod
    if eff_res is None or not hasattr(eff_res, "RLIMIT_NOFILE"):
        return (0, 0)
    try:
        soft, hard = eff_res.getrlimit(eff_res.RLIMIT_NOFILE)
    except (OSError, ValueError):
        return (0, 0)
    rlim_inf = getattr(eff_res, "RLIM_INFINITY", -1)
    is_inf = hard < 0 or hard == rlim_inf
    desired = int(target_limit) if is_inf else min(int(hard), int(target_limit))
    if int(soft) >= desired:
        return (int(soft), int(hard))
    for cand in (desired, 10240, 8192, 4096):
        if cand <= int(soft) or (not is_inf and cand > int(hard)):
            continue
        try:
            eff_res.setrlimit(eff_res.RLIMIT_NOFILE, (cand, hard))
            return (int(cand), int(hard))
        except (OSError, ValueError):
            continue
    return (int(soft), int(hard))


def run_self_check(paths: WorkspacePaths) -> Tuple[int, Dict[str, Any]]:
    """Import full HodoBridgeHandler route graph and dry-run /status snapshot."""
    t0 = time.monotonic()
    try:
        from mxy.tasks.BridgeBatchPreflightInspector import BridgeBatchPreflightInspector
        from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService
        from mxy.tasks.BridgeDiagnosticsAndProbeRoutes import BridgeDiagnosticsAndProbeRoutes
        from mxy.tasks.BridgeIngestAndQuarantineRoutes import BridgeIngestAndQuarantineRoutes
        from mxy.tasks.BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes
        from mxy.tasks.BridgePromptsCatalogRoute import BridgePromptsCatalogRoute
        from mxy.tasks.BridgeRawFileService import BridgeRawFileService
        from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService
        from mxy.tasks.BridgeRequestRouter import BridgeRequestRouter
        from mxy.tasks.BridgeRuntimeCoordinator import BridgeRuntimeCoordinator
        from mxy.tasks.BridgeSecurityGateInspector import BridgeSecurityGateInspector
        from mxy.tasks.BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
        from mxy.tasks.BridgeSprintAndSessionRoutes import BridgeSprintAndSessionRoutes
        from mxy.tasks.BridgeStatusSnapshotBuilder import BridgeStatusSnapshotBuilder
        from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService
        from mxy.tasks.ReloadTestGate import ReloadTestGate

        route_classes = (
            BridgeBatchPreflightInspector,
            BridgeComposerQueueService,
            BridgeDiagnosticsAndProbeRoutes,
            BridgeIngestAndQuarantineRoutes,
            BridgePackAndWorkspaceRoutes,
            BridgePromptsCatalogRoute,
            BridgeRawFileService,
            BridgeReadFilesService,
            BridgeRequestRouter,
            BridgeRuntimeCoordinator,
            BridgeSecurityGateInspector,
            BridgeSessionAndLeaseRoutes,
            BridgeSprintAndSessionRoutes,
            BridgeStatusSnapshotBuilder,
            CapabilityDiscoveryService,
            GeminiChatArchiveService,
            ReloadTestGate,
        )
        if any(cls is None for cls in route_classes):
            raise RuntimeError("Missing bridge route collaborator")

        probe_handler = HodoBridgeHandler.__new__(HodoBridgeHandler)
        probe_handler.paths = paths
        probe_handler.verbose = False
        probe_handler.downloads_dir = None
        active_ver = paths.detect_active_version()
        payload = probe_handler._build_status_payload({}, active_ver)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            return 1, {"ok": False, "error": "build_status_payload returned non-ok payload."}
        started_ns = int(payload.get("started_at_ns") or 0)
        if started_ns <= 0:
            return 1, {"ok": False, "error": "Missing started_at_ns in status payload."}
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return 0, {
            "ok": True,
            "version": str(payload.get("version") or HodoBridgeHandler.BRIDGE_VERSION),
            "started_at_ns": started_ns,
            "routes_checked": len(route_classes),
            "elapsed_ms": elapsed_ms,
        }
    except Exception as exc:
        return 1, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def build_parser() -> argparse.ArgumentParser:
    """Build zero-CWD CLI parser for gemx-bridge / gemclaw-serve."""
    ap = argparse.ArgumentParser(
        description="Run or inspect the localhost:8766 GemClaw / GemX companion HTTP bridge."
    )
    ap.add_argument(
        "--projects-root",
        default=None,
        help="Explicit path to workspace PROJECTS_ROOT (defaults to __file__ anchor).",
    )
    ap.add_argument(
        "--project",
        default="hcip",
        help="Default domain project slug (default: hcip).",
    )
    ap.add_argument(
        "--downloads-dir",
        default=None,
        help="Optional Downloads folder override for external METACLAW pack scanning.",
    )
    ap.add_argument(
        "--host",
        default=HodoBridgeHandler.DEFAULT_HOST,
        help="Bind host for HTTP companion bridge (default: 127.0.0.1).",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=HodoBridgeHandler.DEFAULT_PORT,
        help="Bind port for HTTP companion bridge (default: 8766).",
    )
    ap.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Stream verbose unit-test and probe output on the bridge console.",
    )
    ap.add_argument(
        "--serve",
        action="store_true",
        help="Serve the HTTP companion bridge (default action when no check flag is set).",
    )
    ap.add_argument(
        "--watch-code",
        dest="watch_code",
        action="store_true",
        default=None,
        help="Auto-restart bridge when watched Python files change and server is idle.",
    )
    ap.add_argument(
        "--no-watch-code",
        dest="watch_code",
        action="store_false",
        help="Disable automatic Python mtime code watchdog even under launchd.",
    )
    ap.add_argument(
        "--log-file",
        default=None,
        help="Optional bounded log file path under tasks/data/logs for rotation.",
    )
    ap.add_argument(
        "--capabilities",
        action="store_true",
        help="Print JSON host OS and sibling repository capabilities and exit.",
    )
    ap.add_argument(
        "--ping",
        action="store_true",
        help="Ping a running bridge at http://host:port/ping and return exit status.",
    )
    ap.add_argument(
        "--self-check",
        action="store_true",
        help="Verify HodoBridgeHandler route graph and dry-run status payload.",
    )
    return ap


def _resolveLogRotator(
    paths: WorkspacePaths,
    explicit_log_file: Optional[str],
    is_launchd: bool,
) -> Optional[DaemonLogRotator]:
    """Build DaemonLogRotator when --log-file is set or launchd is active."""
    env_log = os.environ.get("WMC_DAEMON_LOG_FILE", "").strip()
    chosen: Optional[Path] = None
    if explicit_log_file:
        chosen = Path(explicit_log_file).expanduser().resolve()
    elif env_log:
        chosen = Path(env_log).expanduser().resolve()
    elif is_launchd:
        chosen = DaemonLogRotator.defaultLogsDir(paths.projects_root) / "chatx-bridge.log"
    if chosen is None:
        return None
    chosen.parent.mkdir(parents=True, exist_ok=True)
    rotator = DaemonLogRotator(chosen)
    rotator.rotateIfNeeded()
    return rotator


def _buildTrackedServerClass(
    base_cls: Any,
    servers: List[Any],
    in_flight_box: List[int],
    guard: threading.Lock,
) -> Any:
    """Wrap ThreadingHTTPServer to track live sockets and active requests."""

    class _TrackedHTTPServer(base_cls):  # type: ignore[valid-type,misc]
        allow_reuse_address = True

        def __init__(self, *s_args: Any, **s_kwargs: Any) -> None:
            super().__init__(*s_args, **s_kwargs)
            servers.append(self)

        def process_request_thread(self, request: Any, client_address: Any) -> None:
            with guard:
                in_flight_box[0] += 1
            try:
                super().process_request_thread(request, client_address)
            finally:
                with guard:
                    in_flight_box[0] = max(0, in_flight_box[0] - 1)

    return _TrackedHTTPServer


def _patchThreadingServerModules(
    servers: List[Any],
    in_flight_box: List[int],
    guard: threading.Lock,
) -> List[Tuple[Any, Any]]:
    """Patch ThreadingHTTPServer across http.server and loaded mxy.tasks modules."""
    patched: List[Tuple[Any, Any]] = []
    targets: List[Any] = [http.server]
    for mod_name, mod_obj in list(sys.modules.items()):
        if mod_obj is None or not mod_name.startswith("mxy.tasks."):
            continue
        if isinstance(mod_obj, type):
            continue
        if hasattr(mod_obj, "ThreadingHTTPServer"):
            targets.append(mod_obj)

    for target_mod in targets:
        orig_cls = getattr(target_mod, "ThreadingHTTPServer", None)
        if not isinstance(orig_cls, type):
            continue
        wrapped_cls = _buildTrackedServerClass(
            orig_cls, servers, in_flight_box, guard
        )
        setattr(target_mod, "ThreadingHTTPServer", wrapped_cls)
        patched.append((target_mod, orig_cls))
    return patched


def _buildWatchdog(
    paths: WorkspacePaths,
    effective_argv: Sequence[str],
    is_idle_fn: Callable[[], bool],
    on_shutdown_fn: Callable[[], None],
    reexec_fn: Optional[Callable[[str, List[str]], None]] = None,
    self_check_fn: Optional[Callable[[], Any]] = None,
    test_gate_fn: Optional[Callable[[], Any]] = None,
) -> DaemonCodeWatchdog:
    """Create default DaemonCodeWatchdog with pre-exec canary and test gate."""
    watch_targets = [
        paths.projects_root / "tasks" / "lib",
        paths.projects_root / "core" / "lib",
        Path(__file__).resolve(),
    ]
    return DaemonCodeWatchdog(
        watch_paths=watch_targets,
        roots_fn=lambda: DaemonLogRotator.resolveDynamicWatchRoots(
            paths.projects_root
        ),
        is_idle_fn=is_idle_fn,
        on_shutdown_fn=on_shutdown_fn,
        reexec_fn=reexec_fn,
        argv=[str(Path(__file__).resolve()), *list(effective_argv)],
        self_check_fn=self_check_fn,
        enable_self_check=(self_check_fn is None),
        test_gate_fn=test_gate_fn,
        projects_root=paths.projects_root,
        enable_test_gate=(test_gate_fn is None),
    )

def _serveWithLifecycle(
    paths: WorkspacePaths,
    args: argparse.Namespace,
    dl_dir: Optional[Path],
    watch_enabled: bool,
    rotator: Optional[DaemonLogRotator],
    effective_argv: Sequence[str],
    out: Any,
    reexec_fn: Optional[Callable[[str, List[str]], None]] = None,
    server_hook_fn: Optional[Callable[[Callable[[Any], None]], None]] = None,
    force_reload_for_test: bool = False,
    self_check_fn: Optional[Callable[[], Any]] = None,
    test_gate_fn: Optional[Callable[[], Any]] = None,
) -> int:
    """Run HodoBridgeHandler with optional canary watchdog and socket close."""
    if not watch_enabled and rotator is None:
        HodoBridgeHandler.serve_forever(
            paths,
            host=args.host,
            port=args.port,
            verbose=args.verbose,
            downloads_dir=dl_dir,
        )
        return 0

    servers: List[Any] = []
    in_flight_box = [0]
    guard = threading.Lock()
    if server_hook_fn is not None:
        server_hook_fn(servers.append)

    def check_idle() -> bool:
        if rotator is not None:
            rotator.rotateIfNeeded()
        with guard:
            active_reqs = in_flight_box[0]
        return DaemonLogRotator.isBridgeIdle(
            HodoBridgeHandler, in_flight_requests=active_reqs
        )

    def trigger_shutdown() -> None:
        for srv in list(servers):
            try:
                srv.shutdown()
            except Exception:
                continue

    watchdog: Optional[DaemonCodeWatchdog] = None
    if watch_enabled:
        watchdog = _buildWatchdog(
            paths=paths,
            effective_argv=effective_argv,
            is_idle_fn=check_idle,
            on_shutdown_fn=trigger_shutdown,
            reexec_fn=reexec_fn,
            self_check_fn=self_check_fn,
            test_gate_fn=test_gate_fn,
        )
        HodoBridgeHandler._CODE_WATCHDOG = watchdog
        watchdog.start()

    patched_mods = _patchThreadingServerModules(servers, in_flight_box, guard)
    try:
        try:
            HodoBridgeHandler.serve_forever(
                paths,
                host=args.host,
                port=args.port,
                verbose=args.verbose,
                downloads_dir=dl_dir,
            )
        finally:
            for target_mod, orig_cls in patched_mods:
                setattr(target_mod, "ThreadingHTTPServer", orig_cls)
            if watchdog is not None:
                watchdog.stop()
            for srv in list(servers):
                try:
                    srv.server_close()
                except Exception:
                    continue

        if watchdog is not None and (watchdog.isReloadRequested() or force_reload_for_test):
            if rotator is not None:
                rotator.rotateIfNeeded()
            out.write("[gemx-bridge] Settled Python change detected; reloading...\n")
            out.flush()
            if force_reload_for_test and not watchdog.isReloadRequested():
                watchdog.reexec()
            else:
                watchdog.reexecIfRequested()
        return 0
    finally:
        if watchdog is not None and HodoBridgeHandler._CODE_WATCHDOG is watchdog:
            HodoBridgeHandler._CODE_WATCHDOG = None


def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
    reexec_fn: Optional[Callable[[str, List[str]], None]] = None,
    server_hook_fn: Optional[Callable[[Callable[[Any], None]], None]] = None,
    force_reload_for_test: bool = False,
    self_check_fn: Optional[Callable[[], Any]] = None,
    test_gate_fn: Optional[Callable[[], Any]] = None,
) -> int:
    """Execute gemx_bridge CLI and return POSIX exit code."""
    raise_nofile_limit()
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    args = build_parser().parse_args(raw_argv)

    paths = WorkspacePaths(
        projects_root=Path(args.projects_root).expanduser().resolve()
        if args.projects_root
        else None,
        domain_project=args.project,
    )

    if args.self_check:
        rc, check_payload = run_self_check(paths)
        target_stream = out if rc == 0 else err
        target_stream.write(json.dumps(check_payload, ensure_ascii=False) + "\n")
        return rc

    if args.capabilities:
        _code, payload = CapabilityDiscoveryService.execute_request(
            paths, bridge_version=HodoBridgeHandler.BRIDGE_VERSION
        )
        out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        return 0

    if args.ping:
        url = f"http://{args.host}:{args.port}/ping"
        try:
            with urllib.request.urlopen(url, timeout=3.0) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                out.write(raw if raw.endswith("\n") else f"{raw}\n")
                return 0 if resp.status == 200 else 1
        except (OSError, urllib.error.URLError) as exc:
            err.write(f"[OFFLINE] {url}: {exc}\n")
            return 1

    paths.ensure_dirs()
    dl_dir = Path(args.downloads_dir).expanduser().resolve() if args.downloads_dir else None
    is_launchd = DaemonLogRotator.isLaunchdEnv()
    watch_enabled = is_launchd if args.watch_code is None else bool(args.watch_code)
    rotator = _resolveLogRotator(paths, args.log_file, is_launchd)
    return _serveWithLifecycle(
        paths=paths,
        args=args,
        dl_dir=dl_dir,
        watch_enabled=watch_enabled,
        rotator=rotator,
        effective_argv=raw_argv,
        out=out,
        reexec_fn=reexec_fn,
        server_hook_fn=server_hook_fn,
        force_reload_for_test=force_reload_for_test,
        self_check_fn=self_check_fn,
        test_gate_fn=test_gate_fn,
    )


if __name__ == "__main__":
    raise SystemExit(main())
