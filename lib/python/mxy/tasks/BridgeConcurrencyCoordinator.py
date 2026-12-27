"""Per-project reader/writer concurrency, multi-op telemetry, and <=50ms catalog cache."""

import datetime
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from mxy.tasks.WorkspacePaths import WorkspacePaths


class BridgeConcurrencyCoordinator:
    """Coordinates FIFO per-project RW locks, multi-op status, and workspace file caching."""

    MODE_TEST = "TEST"
    MODE_WRITE = "WRITE"
    ROOT_SCOPE = "__root__"
    WILDCARD_SCOPE = "*"
    COLD_CACHE_LOCK_TIMEOUT_SEC = 15.0
    COMMON_VENDOR_TARGETS: Tuple[str, ...] = ("audio", "chatx")
    SKIP_SCAN_DIRS: Set[str] = {
        ".git",
        "node_modules",
        "__pycache__",
        "_legacy_archive",
        ".quarantine",
        ".quarantine.prev",
        ".partial_files",
        ".test_runs",
        "archive",
        "local_cas_archive",
        "stream_cas",
    }
    CAPTURE_PATH_TAG_RE = re.compile(
        r"^\s*\[(?:FILE|PATCH):([^\s\]\r\n]+)(?:\s+PART=\d+/\d+)?\]\s*$",
        re.MULTILINE,
    )
    DOMAIN_CHANNEL_TAG_RE = re.compile(
        r"^\s*\[(TODO|REM|ADD|JSON|RFQ(?::([A-Za-z0-9_.-]+))?)\]\s*$",
        re.MULTILINE,
    )
    READ_ONLY_TAG_RE = re.compile(r"^\s*\[READ(?::[^\]]+)?\]", re.MULTILINE)

    _GUARD = threading.Lock()
    _DEFAULT_BOX: Dict[str, Any] = {}

    @classmethod
    def _state_box(cls, bridge_cls: Any = None) -> Dict[str, Any]:
        """Resolve per-bridge concurrency state container and initialize missing slots."""
        raw_box = getattr(bridge_cls, "_BRIDGE_RUNTIME_BOX", None)
        box = raw_box if isinstance(raw_box, dict) else cls._DEFAULT_BOX
        with cls._GUARD:
            box.setdefault("_rw_lock", threading.Lock())
            box.setdefault("_index_lock", threading.Lock())
            box.setdefault("_rw_active", {})
            box.setdefault("_rw_waiters", [])
            box.setdefault("_rw_thread_tokens", {})
            box.setdefault("_rw_seq", 0)
            box.setdefault("_active_ops", {})
            box.setdefault("_op_seq", 0)
            box.setdefault("_ws_gen", 0)
            box.setdefault("_ws_epoch", 0)
            box.setdefault("_ws_cache", {})
            box.setdefault("_ws_inflight", {})
            box.setdefault("_ws_checking", set())
        return box

    @classmethod
    def reset_state(cls, bridge_cls: Any = None) -> None:
        """Reset lock queues, active operations, and catalog caches for isolated tests."""
        box = cls._state_box(bridge_cls)
        with box["_rw_lock"]:
            box["_rw_active"].clear()
            for waiter in box["_rw_waiters"]:
                waiter["event"].set()
            box["_rw_waiters"].clear()
            box["_rw_thread_tokens"].clear()
            box["_active_ops"].clear()
            box["_ws_cache"].clear()
            for ev in box["_ws_inflight"].values():
                ev.set()
            box["_ws_inflight"].clear()
            box["_ws_checking"].clear()
            box["_ws_gen"] = int(box.get("_ws_gen", 0)) + 1
            box["_ws_epoch"] = int(box.get("_ws_epoch", 0)) + 1

    @classmethod
    def index_lock(cls, bridge_cls: Any = None) -> threading.Lock:
        """Return dedicated lock serializing cross-project workspace index stitching."""
        return cls._state_box(bridge_cls)["_index_lock"]

    @classmethod
    def expand_write_scopes(
        cls,
        paths: WorkspacePaths,
        rel_paths: Iterable[str],
        extra_projects: Iterable[str] = (),
    ) -> List[str]:
        """Map workspace-relative write paths to project lock scopes and vendor targets."""
        scopes: Set[str] = {str(p).strip() for p in extra_projects if str(p).strip()}
        for raw_rel in rel_paths:
            clean = str(raw_rel or "").strip().lstrip("./")
            if not clean:
                continue
            if "/" not in clean or clean.startswith("."):
                scopes.add(cls.ROOT_SCOPE)
                continue
            head = clean.split("/", 1)[0].strip()
            if head == "config":
                scopes.add(cls.ROOT_SCOPE)
            elif head == "core":
                scopes.add("core")
                for target in cls.COMMON_VENDOR_TARGETS:
                    if (paths.projects_root / target).is_dir():
                        scopes.add(target)
            else:
                scopes.add(head)
        return sorted(scopes) if scopes else [cls.ROOT_SCOPE]

    @classmethod
    def infer_quarantine_write_scopes(
        cls, paths: WorkspacePaths, eff_scope: Optional[str] = None
    ) -> List[str]:
        """Infer project write scopes from unpacked quarantine shard files on disk."""
        q_paths = paths.with_scope(eff_scope)
        if not paths.has_active_quarantine(eff_scope):
            lat = paths.resolve_latest_quarantine_scope()
            q_paths = paths.with_scope(lat)
        files_dir = q_paths.quarantine_files_dir
        rel_files: List[str] = []
        if files_dir.is_dir():
            for child in files_dir.rglob("*"):
                if child.is_file():
                    rel_files.append(child.relative_to(files_dir).as_posix())
        return cls.expand_write_scopes(paths, rel_files)

    @classmethod
    def infer_ingest_write_scopes(
        cls,
        paths: WorkspacePaths,
        raw_text: str,
        merge_quarantine: bool = False,
        eff_scope: Optional[str] = None,
    ) -> List[str]:
        """Infer touched project write scopes from FILE, PATCH, APPEND, and domain channels."""
        text = str(raw_text or "")
        path_re = re.compile(
            r"^\s*\[(?:FILE|PATCH|APPEND):([^\s\]\r\n]+)(?:\s+PART=\d+/\d+)?\]\s*$",
            re.MULTILINE | re.IGNORECASE,
        )
        rels = [m.group(1).strip() for m in path_re.finditer(text)]
        extra: List[str] = []
        for m_ch in cls.DOMAIN_CHANNEL_TAG_RE.finditer(text):
            explicit_proj = m_ch.group(2)
            extra.append(explicit_proj.strip() if explicit_proj else paths.domain_project)
        if merge_quarantine and paths.has_active_quarantine(eff_scope):
            extra.extend(cls.infer_quarantine_write_scopes(paths, eff_scope))
        if not rels and not extra and cls.READ_ONLY_TAG_RE.search(text):
            return [f"__read__:{eff_scope or 'local'}"]
        return cls.expand_write_scopes(paths, rels, extra_projects=extra)

    @classmethod
    def _scopes_conflict(
        cls, mode_a: str, scopes_a: Set[str], mode_b: str, scopes_b: Set[str]
    ) -> bool:
        """Return True when two lock requests overlap on scope and at least one writes."""
        if not scopes_a or not scopes_b:
            return False
        overlaps = (
            cls.WILDCARD_SCOPE in scopes_a
            or cls.WILDCARD_SCOPE in scopes_b
            or bool(scopes_a & scopes_b)
        )
        if not overlaps:
            return False
        return mode_a == cls.MODE_WRITE or mode_b == cls.MODE_WRITE

    @classmethod
    def _can_grant_locked(
        cls,
        box: Dict[str, Any],
        mode: str,
        scope_set: Set[str],
        prior_waiters: Sequence[Dict[str, Any]],
    ) -> bool:
        """Check whether (mode, scope_set) is conflict-free against active and earlier waiters."""
        for holder in box["_rw_active"].values():
            if cls._scopes_conflict(mode, scope_set, holder["mode"], holder["scopes"]):
                return False
        for earlier in prior_waiters:
            if not earlier["granted"] and cls._scopes_conflict(
                mode, scope_set, earlier["mode"], earlier["scopes"]
            ):
                return False
        return True

    @classmethod
    def acquire_locks(
        cls,
        route: str,
        mode: str = MODE_WRITE,
        scopes: Optional[Sequence[str]] = None,
        session_id: Optional[str] = None,
        bridge_cls: Any = None,
    ) -> Tuple[str, int]:
        """Acquire FIFO-fair shared TEST or exclusive WRITE project locks; return (token, ms)."""
        box = cls._state_box(bridge_cls)
        eff_mode = cls.MODE_TEST if str(mode).upper() == cls.MODE_TEST else cls.MODE_WRITE
        norm_scopes = {str(s).strip() for s in (scopes or ()) if str(s).strip()}
        if not norm_scopes:
            norm_scopes = {cls.WILDCARD_SCOPE}

        t0 = time.monotonic()
        tid = threading.get_ident()
        waiter_ev: Optional[threading.Event] = None
        with box["_rw_lock"]:
            box["_rw_seq"] = int(box["_rw_seq"]) + 1
            tok = f"lk-{box['_rw_seq']}"
            if cls._can_grant_locked(box, eff_mode, norm_scopes, box["_rw_waiters"]):
                box["_rw_active"][tok] = {"mode": eff_mode, "scopes": norm_scopes}
            else:
                waiter_ev = threading.Event()
                box["_rw_waiters"].append(
                    {
                        "token": tok,
                        "mode": eff_mode,
                        "scopes": norm_scopes,
                        "event": waiter_ev,
                        "granted": False,
                    }
                )
            box["_rw_thread_tokens"].setdefault(tid, []).append(tok)

        queued_ms = 0
        if waiter_ev is not None:
            waiter_ev.wait()
            queued_ms = int(round((time.monotonic() - t0) * 1000.0))

        if queued_ms >= 5:
            lbl = ",".join(sorted(norm_scopes))
            print(
                f"  i [locks] {route} {eff_mode}[{lbl}] ({session_id or 'local'}) "
                f"waited queued_ms={queued_ms}ms",
                flush=True,
            )
        return tok, queued_ms

    @classmethod
    def release_locks(
        cls, token_id: Optional[str] = None, bridge_cls: Any = None
    ) -> None:
        """Release held lock token (or calling thread's latest token) and wake eligible waiters."""
        box = cls._state_box(bridge_cls)
        tid = threading.get_ident()
        with box["_rw_lock"]:
            eff_tok = token_id
            stack = box["_rw_thread_tokens"].get(tid) or []
            if eff_tok is None and stack:
                eff_tok = stack.pop()
            elif eff_tok in stack:
                stack.remove(eff_tok)
            if not stack and tid in box["_rw_thread_tokens"]:
                box["_rw_thread_tokens"].pop(tid, None)

            if eff_tok is not None:
                box["_rw_active"].pop(eff_tok, None)
            elif box["_rw_active"]:
                oldest_key = next(iter(box["_rw_active"]))
                box["_rw_active"].pop(oldest_key, None)

            remaining: List[Dict[str, Any]] = []
            for idx, waiter in enumerate(box["_rw_waiters"]):
                if cls._can_grant_locked(
                    box, waiter["mode"], waiter["scopes"], remaining
                ):
                    waiter["granted"] = True
                    box["_rw_active"][waiter["token"]] = {
                        "mode": waiter["mode"],
                        "scopes": waiter["scopes"],
                    }
                    waiter["event"].set()
                else:
                    remaining.append(waiter)
            box["_rw_waiters"] = remaining

    @classmethod
    def set_operation(
        cls,
        route: str,
        phase: str,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
        started_at_iso: Optional[str] = None,
        started_at_epoch: Optional[float] = None,
        mono_start: Optional[float] = None,
        scopes: Optional[Sequence[str]] = None,
        op_id: Optional[str] = None,
        bridge_cls: Any = None,
    ) -> Dict[str, Any]:
        """Register or update a thread-scoped active operation snapshot for GET /status."""
        box = cls._state_box(bridge_cls)
        eff_key = op_id or f"thr:{threading.get_ident()}"
        with box["_rw_lock"]:
            prev = box["_active_ops"].get(eff_key)
            same_route = bool(prev and prev.get("route") == route)
            seq = prev["_seq"] if prev else int(box["_op_seq"]) + 1
            box["_op_seq"] = max(int(box["_op_seq"]), seq)
            now_ep = round(time.time(), 3)
            norm_tab = (
                tab_id
                if (tab_id is not None and not isinstance(tab_id, bool))
                else (prev.get("tab_id") if same_route else None)
            )
            norm_sess = (
                str(session_id).strip()
                if session_id
                else (
                    prev.get("session_id")
                    if same_route
                    else (f"gemx:{norm_tab}" if norm_tab is not None else None)
                )
            )
            snap = {
                "_seq": seq,
                "op_id": eff_key,
                "route": route,
                "phase": phase,
                "started_at": (
                    started_at_iso
                    or (prev.get("started_at") if same_route else None)
                    or datetime.datetime.now(datetime.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    )
                ),
                "started_at_epoch": (
                    started_at_epoch
                    if started_at_epoch is not None
                    else (prev.get("started_at_epoch") if same_route else now_ep)
                ),
                "_mono_start": (
                    mono_start
                    if mono_start is not None
                    else (prev.get("_mono_start") if same_route else time.monotonic())
                ),
                "session_id": norm_sess,
                "tab_id": norm_tab,
                "scopes": (
                    list(scopes)
                    if scopes is not None
                    else list(prev.get("scopes") or []) if same_route else []
                ),
            }
            box["_active_ops"][eff_key] = snap
            box["active_op"] = snap
            return snap

    @classmethod
    def clear_operation(
        cls, op_id: Optional[str] = None, bridge_cls: Any = None
    ) -> None:
        """Clear the calling thread's (or specified) active operation entry."""
        box = cls._state_box(bridge_cls)
        eff_key = op_id or f"thr:{threading.get_ident()}"
        with box["_rw_lock"]:
            box["_active_ops"].pop(eff_key, None)
            ordered = sorted(box["_active_ops"].values(), key=lambda s: s["_seq"])
            box["active_op"] = ordered[0] if ordered else None

    @staticmethod
    def _format_op_snapshot(snap: Dict[str, Any], now_mono: float) -> Dict[str, Any]:
        """Format an internal operation entry into a public GET /status payload dict."""
        mono_s = float(snap.get("_mono_start") or now_mono)
        out = {
            "route": snap["route"],
            "phase": snap["phase"],
            "started_at": snap["started_at"],
            "started_at_epoch": snap["started_at_epoch"],
            "elapsed_ms": max(0, int(round((now_mono - mono_s) * 1000.0))),
            "session_id": snap["session_id"],
            "tab_id": snap["tab_id"],
        }
        if snap.get("scopes"):
            out["scopes"] = list(snap["scopes"])
        return out

    @classmethod
    def get_active_operations(cls, bridge_cls: Any = None) -> List[Dict[str, Any]]:
        """Return ordered list of all currently active bridge operations for GET /status."""
        box = cls._state_box(bridge_cls)
        now_mono = time.monotonic()
        with box["_rw_lock"]:
            ordered = sorted(box["_active_ops"].values(), key=lambda s: s["_seq"])
        return [cls._format_op_snapshot(s, now_mono) for s in ordered]

    @classmethod
    def get_active_operation(
        cls,
        bridge_cls: Any = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return caller-matched active_operation (or oldest active fallback) for GET /status."""
        ops = cls.get_active_operations(bridge_cls=bridge_cls)
        if not ops:
            return None
        clean_sess = str(session_id).strip() if session_id else ""
        if clean_sess:
            for item in ops:
                if item.get("session_id") == clean_sess:
                    return item
        if tab_id is not None and not isinstance(tab_id, bool) and str(tab_id).strip():
            tab_str = str(tab_id).strip()
            for item in ops:
                if item.get("tab_id") is not None and str(item["tab_id"]) == tab_str:
                    return item
        return ops[0]

    @classmethod
    def bump_workspace_generation(cls, bridge_cls: Any = None) -> int:
        """Increment monotonic workspace write generation while keeping stale entries for SWR."""
        box = cls._state_box(bridge_cls)
        with box["_rw_lock"]:
            box["_ws_gen"] = int(box.get("_ws_gen", 0)) + 1
            return int(box["_ws_gen"])

    @classmethod
    def _scan_tree_watermark(cls, root_dir: Path, max_depth: int = 6) -> Tuple[int, int, int]:
        """Compute fast os.scandir (count, max_mtime_ns, xor_digest) watermark under root_dir."""
        count, max_mtime, digest = 0, 0, 0
        stack: List[Tuple[Path, int]] = [(root_dir, 0)]
        while stack:
            cur, depth = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        name = entry.name
                        if name in cls.SKIP_SCAN_DIRS or name.endswith((".bak", ".tmp", ".pyc")):
                            continue
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth and not name.startswith("."):
                                stack.append((Path(entry.path), depth + 1))
                            continue
                        st = entry.stat(follow_symlinks=False)
                        count += 1
                        if st.st_mtime_ns > max_mtime:
                            max_mtime = st.st_mtime_ns
                        digest ^= hash((name, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        return count, max_mtime, digest

    @classmethod
    def _compute_workspace_stamp(
        cls,
        paths: WorkspacePaths,
        downloads_dir: Optional[Path],
        cached_entries: Optional[Sequence[Dict[str, Any]]] = None,
        bridge_cls: Any = None,
        observed_gen: Optional[int] = None,
    ) -> Tuple[Any, ...]:
        """Build fast mtime, size, and generation stamp detecting workspace drift."""
        box = cls._state_box(bridge_cls)
        gen = int(box.get("_ws_gen", 0)) if observed_gen is None else int(observed_gen)
        entry_acc = 0
        for item in cached_entries or ():
            rel = item.get("rel_path")
            cand = Path(item["abs_path"]) if item.get("abs_path") else (
                (paths.projects_root / str(rel)) if rel else None
            )
            if cand is None:
                continue
            try:
                st = cand.stat()
                entry_acc ^= hash((str(cand), st.st_mtime_ns, st.st_size))
            except OSError:
                entry_acc ^= hash((str(cand), -1))

        watch_roots: List[Tuple[Path, int]] = [
            (paths.projects_root, 0),
            (paths.prompts_dir, 3),
            (paths.issues_dir, 1),
            (paths.projects_root / "qs" / "data" / "intermediary" / "gemini_apps", 4),
            (paths.projects_root / "qs" / "data" / "bundles", 1),
        ]
        if downloads_dir is not None and downloads_dir.is_dir():
            watch_roots.append((downloads_dir, 0))
        for proj in WorkspacePaths.discover_formal_projects(paths.projects_root):
            p_root = paths.projects_root / proj
            watch_roots.append((p_root, 0))
            for sub in ("bin", "docs", "ext", "lib", "tests"):
                sub_p = p_root / sub
                if sub_p.is_dir():
                    watch_roots.append((sub_p, 6))
            data_p = p_root / "data"
            if data_p.is_dir():
                watch_roots.append((data_p, 0))
                rfq_p = data_p / "mail"
                if rfq_p.is_dir():
                    watch_roots.append((rfq_p, 2))

        tot_c, max_m, tot_d = 0, 0, entry_acc
        for w_dir, depth in watch_roots:
            if w_dir.is_dir():
                c_i, m_i, d_i = cls._scan_tree_watermark(w_dir, max_depth=depth)
                tot_c += c_i
                max_m = max(max_m, m_i)
                tot_d ^= d_i
        ensure_id = id(getattr(bridge_cls, "ensure_fresh_project_bundles", None))
        return (gen, ensure_id, tot_c, max_m, tot_d)

    @classmethod
    def _spawn_workspace_refresh(
        cls,
        box: Dict[str, Any],
        cache_key: str,
        refresh_ev: threading.Event,
        epoch: int,
        paths: WorkspacePaths,
        downloads_dir: Optional[Path],
        compute_fn: Callable[[], List[Dict[str, Any]]],
        bridge_cls: Any,
    ) -> None:
        """Spawn a single daemon thread to refresh cache_key in the background."""

        def _worker() -> None:
            try:
                with box["_rw_lock"]:
                    start_gen = int(box.get("_ws_gen", 0))
                fresh = [dict(item) for item in compute_fn()]
                stamp = cls._compute_workspace_stamp(
                    paths, downloads_dir, fresh,
                    bridge_cls=bridge_cls, observed_gen=start_gen,
                )
                with box["_rw_lock"]:
                    if int(box.get("_ws_epoch", 0)) == epoch:
                        box["_ws_cache"][cache_key] = {
                            "stamp": stamp, "gen": start_gen, "entries": fresh,
                        }
            except Exception:
                pass
            finally:
                with box["_rw_lock"]:
                    if box["_ws_inflight"].get(cache_key) is refresh_ev:
                        box["_ws_inflight"].pop(cache_key, None)
                refresh_ev.set()

        threading.Thread(
            target=_worker, name="wmc-ws-swr", daemon=True
        ).start()

    @classmethod
    def _revalidate_warm_workspace_cache(
        cls,
        box: Dict[str, Any],
        cache_key: str,
        hit: Dict[str, Any],
        paths: WorkspacePaths,
        downloads_dir: Optional[Path],
        compute_fn: Callable[[], List[Dict[str, Any]]],
        bridge_cls: Any,
    ) -> None:
        """Check warm stamp single-flight and spawn background worker on drift."""
        spawn_ev: Optional[threading.Event] = None
        need_stamp_check = False
        epoch = 0
        with box["_rw_lock"]:
            if cache_key in box["_ws_inflight"] or cache_key in box["_ws_checking"]:
                return
            epoch = int(box.get("_ws_epoch", 0))
            if int(box.get("_ws_gen", 0)) != int(hit.get("gen", -1)):
                spawn_ev = threading.Event()
                box["_ws_inflight"][cache_key] = spawn_ev
            else:
                box["_ws_checking"].add(cache_key)
                need_stamp_check = True

        if need_stamp_check:
            try:
                cur_stamp = cls._compute_workspace_stamp(
                    paths, downloads_dir, hit["entries"], bridge_cls=bridge_cls
                )
            finally:
                with box["_rw_lock"]:
                    box["_ws_checking"].discard(cache_key)
            if cur_stamp != hit["stamp"]:
                with box["_rw_lock"]:
                    if (
                        int(box.get("_ws_epoch", 0)) == epoch
                        and cache_key not in box["_ws_inflight"]
                    ):
                        spawn_ev = threading.Event()
                        box["_ws_inflight"][cache_key] = spawn_ev

        if spawn_ev is not None:
            cls._spawn_workspace_refresh(
                box, cache_key, spawn_ev, epoch,
                paths, downloads_dir, compute_fn, bridge_cls,
            )

    @classmethod
    def wait_workspace_refresh(
        cls, bridge_cls: Any = None, timeout_sec: float = 5.0
    ) -> bool:
        """Wait for any in-flight workspace catalog refresh workers to settle."""
        box = cls._state_box(bridge_cls)
        deadline = time.monotonic() + max(0.01, float(timeout_sec))
        while True:
            with box["_rw_lock"]:
                events = list(box["_ws_inflight"].values())
            if not events:
                return True
            rem = deadline - time.monotonic()
            if rem <= 0:
                return False
            for ev in events:
                if not ev.wait(timeout=max(0.001, rem)):
                    return False

    @classmethod
    def cached_list_workspace_files(
        cls,
        paths: WorkspacePaths,
        downloads_dir: Optional[Path],
        compute_fn: Callable[[], List[Dict[str, Any]]],
        bridge_cls: Any = None,
    ) -> List[Dict[str, Any]]:
        """Serve atomic SWR RAM snapshot in <5ms or single-flight cold scan."""
        box = cls._state_box(bridge_cls)
        dl_key = str(downloads_dir.resolve()) if downloads_dir is not None else ""
        cache_key = f"{paths.projects_root.resolve()}::{dl_key}"

        leader_ev: Optional[threading.Event] = None
        wait_ev: Optional[threading.Event] = None
        epoch = 0
        start_gen = 0
        with box["_rw_lock"]:
            hit = box["_ws_cache"].get(cache_key)
            if isinstance(hit, dict):
                stale_snapshot = [dict(item) for item in hit["entries"]]
            else:
                stale_snapshot = None
                existing_ev = box["_ws_inflight"].get(cache_key)
                if existing_ev is None:
                    leader_ev = threading.Event()
                    box["_ws_inflight"][cache_key] = leader_ev
                    epoch = int(box.get("_ws_epoch", 0))
                    start_gen = int(box.get("_ws_gen", 0))
                else:
                    wait_ev = existing_ev

        if stale_snapshot is not None and isinstance(hit, dict):
            cls._revalidate_warm_workspace_cache(
                box, cache_key, hit, paths, downloads_dir, compute_fn, bridge_cls
            )
            return stale_snapshot

        if leader_ev is not None:
            try:
                stored = [dict(item) for item in compute_fn()]
                stamp = cls._compute_workspace_stamp(
                    paths, downloads_dir, stored,
                    bridge_cls=bridge_cls, observed_gen=start_gen,
                )
                with box["_rw_lock"]:
                    if int(box.get("_ws_epoch", 0)) == epoch:
                        box["_ws_cache"][cache_key] = {
                            "stamp": stamp, "gen": start_gen, "entries": stored,
                        }
                return [dict(item) for item in stored]
            finally:
                with box["_rw_lock"]:
                    if box["_ws_inflight"].get(cache_key) is leader_ev:
                        box["_ws_inflight"].pop(cache_key, None)
                leader_ev.set()

        timeout_sec = float(
            getattr(bridge_cls, "COLD_CACHE_LOCK_TIMEOUT_SEC", cls.COLD_CACHE_LOCK_TIMEOUT_SEC)
        )
        if wait_ev is not None:
            wait_ev.wait(timeout=max(0.001, timeout_sec))
        with box["_rw_lock"]:
            hit_after = box["_ws_cache"].get(cache_key)
        if isinstance(hit_after, dict):
            return [dict(item) for item in hit_after["entries"]]
        return []
