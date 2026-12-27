#!/usr/bin/env python3
"""Zero-CWD CLI to inspect, pause, complete, and sync GemX SprintStateLedger state."""

from __future__ import annotations

import argparse
from datetime import date
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ANCHOR_PROJECTS_ROOT = Path(__file__).resolve().parents[2]
for _lib_rel in ("tasks/lib/python", "core/lib/python"):
    _lib_dir = str(ANCHOR_PROJECTS_ROOT / _lib_rel)
    if _lib_dir not in sys.path:
        sys.path.insert(0, _lib_dir)

from mxy.core import log  # ProgressColumn, TextTable  # noqa: E402
from mxy.tasks.ModelCatalogDriftVerifier import ModelCatalogDriftVerifier  # noqa: E402
from mxy.tasks.OperatorRunbookStore import OperatorRunbookStore  # noqa: E402
from mxy.tasks.SprintQueueScheduler import SprintQueueScheduler  # noqa: E402
from mxy.tasks.SprintStateLedger import SprintStateLedger  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402

_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_HEX8_TAIL_RE = re.compile(r"([0-9a-fA-F]{8})$")


def resolve_store(projects_root: Optional[Path | str] = None) -> SprintStateLedger:
    """Build a SprintStateLedger anchored via __file__ or explicit projects_root."""
    root = Path(projects_root).expanduser().resolve() if projects_root else ANCHOR_PROJECTS_ROOT
    return SprintStateLedger(WorkspacePaths(projects_root=root, domain_project="tasks"))


def iter_all_ledgers(store: SprintStateLedger) -> List[Dict[str, Any]]:
    """Load all sprint ledgers in tasks/data/sprints/ sorted oldest-to-newest."""
    sprints_dir = store.paths.sprints_dir
    if not sprints_dir.is_dir():
        return []
    ledgers: List[Dict[str, Any]] = []
    for path in sorted(sprints_dir.glob("*.json")):
        if not path.is_file() or path.name.endswith((".tmp", ".bak")):
            continue
        led = store.load_ledger(path.stem)
        if isinstance(led, dict) and led.get("sprint_id"):
            ledgers.append(led)
    ledgers.sort(
        key=lambda item: ( float(item.get("updated_epoch") or 0.0),
        str(item.get("updated_at") or ""), str(item.get("sprint_id") or ""), )
    )
    return ledgers


def sync_active_scopes(store: SprintStateLedger) -> Dict[str, Any]:
    """Reconcile active_sprint.json sessions and chat_scopes against all sprint ledgers."""
    active_idx = store.load_active_index()
    sessions_map = active_idx.setdefault("sessions", {})
    scopes_map = active_idx.setdefault("chat_scopes", {})
    ledgers = iter_all_ledgers(store)
    epoch_by_sid = {
        str(item["sprint_id"]): float(item.get("updated_epoch") or 0.0) for item in ledgers
    }

    backfilled = 0
    for led in ledgers:
        sid = str(led["sprint_id"])
        sess = str(led.get("session_id") or "").strip()
        scope = str(led.get("chat_scope") or "").strip()
        led_epoch = epoch_by_sid.get(sid, 0.0)
        ptr = {
            "sprint_id": sid,
            "session_id": sess,
            "tab_id": led.get("tab_id"),
            "chat_scope": scope,
            "status": str(led.get("status") or "RUNNING").upper(),
            "updated_at": str(led.get("updated_at") or store.utc_now_iso()),
        }
        for holder, key in ((sessions_map, sess), (scopes_map, scope)):
            if not key or not isinstance(holder, dict):
                continue
            cur = holder.get(key)
            cur_sid = cur.get("sprint_id") if isinstance(cur, dict) else None
            cur_epoch = epoch_by_sid.get(str(cur_sid or ""), -1.0)
            if cur is None or cur_sid == sid or led_epoch >= cur_epoch:
                if cur != ptr:
                    holder[key] = dict(ptr)
                    backfilled += 1

    if ledgers and not active_idx.get("latest_sprint_id"):
        active_idx["latest_sprint_id"] = str(ledgers[-1]["sprint_id"])
    store.save_active_index(active_idx)
    refreshed = store.load_active_index()
    return {
        "ok": True,
        "synced_entries": backfilled,
        "ledger_count": len(ledgers),
        "session_count": len(refreshed.get("sessions") or {}),
        "scope_count": len(refreshed.get("chat_scopes") or {}),
        "latest_sprint_id": refreshed.get("latest_sprint_id"),
    }


def resolve_target_sprint_id(
    store: SprintStateLedger, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None,
    session_id: Optional[str] = None
) -> Optional[str]:
    """Resolve an explicit sprint_id or active sprint from scope, session, or latest pointer."""
    raw = str(sprint_id or "").strip()
    if raw and raw.lower() not in {"latest", "active"}:
        return store.sanitize_sprint_id(raw)
    if chat_scope or session_id:
        resolved = store.resolve_active_ledger(session_id=session_id, chat_scope=chat_scope)
        if isinstance(resolved, dict) and resolved.get("sprint_id"):
            return str(resolved["sprint_id"])
    active_idx = store.load_active_index()
    latest = store.sanitize_sprint_id(active_idx.get("latest_sprint_id"))
    if latest and store.load_ledger(latest) is not None:
        return latest
    ledgers = iter_all_ledgers(store)
    return str(ledgers[-1]["sprint_id"]) if ledgers else None


def parse_iso_date_arg(raw_val: str) -> str:
    """Validate a YYYY-MM-DD CLI filter argument and return normalized ISO date."""
    clean = str(raw_val or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", clean):
        raise argparse.ArgumentTypeError(f"Invalid date {raw_val!r}; expected YYYY-MM-DD.")
    try:
        date.fromisoformat(clean)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid calendar date {raw_val!r}: {exc}") from exc
    return clean

def parse_positive_int_arg(raw_val: str) -> int:
    """Validate a positive integer (>= 1) CLI argument for -n / --limit."""
    try:
        parsed = int(str(raw_val or "").strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid integer {raw_val!r}; expected >= 1.") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError(f"Invalid limit {raw_val!r}; expected >= 1.")
    return parsed


def extract_completed_date(ledger: Dict[str, Any]) -> Optional[str]:
    """Extract YYYY-MM-DD completion date for COMPLETED sprint ledgers."""
    if str(ledger.get("status") or "").strip().upper() != "COMPLETED":
        return None
    candidates: List[str] = []
    for key in ("completed_at", "finished_at"):
        if ledger.get(key):
            candidates.append(str(ledger[key]).strip())
    batches = ledger.get("batches")
    if isinstance(batches, list):
        batch_dates = [
            str(b["completed_at"]).strip()
            for b in batches
            if isinstance(b, dict) and b.get("completed_at")
        ]
        if batch_dates:
            candidates.append(max(batch_dates))
    if ledger.get("updated_at"):
        candidates.append(str(ledger["updated_at"]).strip())
    for raw_ts in candidates:
        m = _ISO_DATE_RE.match(raw_ts)
        if m:
            return m.group(1)
    return None


def extract_chat_suffix(chat_scope: str) -> str:
    """Extract an <= 8-char chat identifier suffix (preferring 8-hex tail) from chat_scope."""
    clean = str(chat_scope or "").split("?")[0].split("#")[0].strip().rstrip("/")
    if not clean or re.match(r"^(?:/u/\d+)?/app$", clean, re.IGNORECASE):
        return "-"
    seg = clean.rsplit("/", 1)[-1].strip()
    if not seg or seg.lower() == "app":
        return "-"
    m_hex = _HEX8_TAIL_RE.search(seg)
    if m_hex:
        return m_hex.group(1).lower()
    return seg[-8:] if len(seg) > 8 else seg


def _truncate_cell(text: str, max_width: int) -> str:
    """Collapse internal whitespace and dollar-truncate text to max_width chars."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if max_width <= 0:
        return ""
    if len(clean) <= max_width:
        return clean
    if max_width <= 1:
        return clean[:max_width]
    return clean[: max_width - 1] + "$"


def list_sprints_payload(
    store: SprintStateLedger, status_filter: Optional[str] = None, active_only: bool = False,
    completed_on: Optional[str] = None, since: Optional[str] = None, until: Optional[str] = None,
    start: Optional[str] = None, end: Optional[str] = None, limit: Optional[int] = None
) -> Dict[str, Any]:
    """Collect newest-first sprint summaries with status, date, and row-limit filters."""
    if limit is not None and int(limit) < 1:
        raise ValueError(f"limit must be >= 1; got {limit!r}")
    eff_since = since or start
    eff_until = until or end
    want_status = str(status_filter or "").strip().upper()
    has_date_filter = any(bool(x) for x in (completed_on, eff_since, eff_until))
    terminal = {"COMPLETED", "SUPERSEDED"}
    rows: List[Dict[str, Any]] = []
    for led in reversed(iter_all_ledgers(store)):
        st = str(led.get("status") or "UNKNOWN").upper()
        if want_status and st != want_status:
            continue
        if active_only and st in terminal:
            continue
        done_date = extract_completed_date(led)
        if has_date_filter:
            if not done_date:
                continue
            if completed_on and done_date != completed_on:
                continue
            if eff_since and done_date < eff_since:
                continue
            if eff_until and done_date > eff_until:
                continue
        batches = led.get("batches") if isinstance(led.get("batches"), list) else []
        done_count = sum(
            1
            for b in batches
            if isinstance(b, dict)
            and str(b.get("status") or "").upper() in {"DONE", "SKIPPED"}
        )
        scope = str(led.get("chat_scope") or "")
        rows.append(
            {
                "sprint_id": str(led.get("sprint_id") or ""),
                "status": st,
                "completed_date": done_date,
                "done_batches": done_count,
                "total_batches": len(batches),
                "current_batch_index": int(led.get("current_batch_index") or 0),
                "chat_scope": scope,
                "chat_suffix": extract_chat_suffix(scope),
                "updated_at": str(led.get("updated_at") or ""),
                "title": str(led.get("title") or ""),
            }
        )
        if limit is not None and len(rows) >= int(limit):
            break
    idx = store.load_active_index()
    return {
        "ok": True,
        "latest_sprint_id": idx.get("latest_sprint_id"),
        "sprints": rows,
        "chat_scopes": idx.get("chat_scopes") or {},
    }


def format_sprint_list_table(
    rows: Sequence[Dict[str, Any]],
    wide: bool = False,
    full_id: bool = False,
) -> str:
    """Render aligned <=80-col sprint rows via mxy.core.log.TextTable."""
    if not rows:
        return "No sprint ledgers found.\n"

    class _BatColumn(log.ProgressColumn):
        """Keep BAT header left-aligned while right-aligning %2d/%2d cells."""

        def formatHeader(self) -> str:
            return self.label.ljust(self.width)

    table_rows: List[Dict[str, str]] = []
    for row in rows:
        st = str(row.get("status") or "UNKNOWN").upper()
        done_dt = row.get("completed_date") or (
            extract_completed_date(row) if st == "COMPLETED" else None
        )
        if st == "COMPLETED" and done_dt:
            dt_str = str(done_dt)
            state_val = dt_str[5:10] if len(dt_str) >= 10 and dt_str[4] == "-" else dt_str
        else:
            state_val = st
        table_rows.append({
            "id": str(row.get("sprint_id") or "-"),
            "state": state_val,
            "bat": "%2d/%2d" % (
                int(row.get("done_batches") or 0),
                int(row.get("total_batches") or 0),
            ),
            "chat": str(
                row.get("chat_suffix") or extract_chat_suffix(str(row.get("chat_scope") or ""))
            ),
            "title": re.sub(r"\s+", " ", str(row.get("title") or "-")).strip() or "-",
        })
    id_w = max([16] + [len(r["id"]) for r in table_rows]) if (full_id or wide) else 16
    title_w = (
        max([5] + [len(r["title"]) for r in table_rows])
        if wide
        else max(8, 80 - (id_w + 8 + 5 + 8 + 8))
    )
    cols = [
        log.ProgressColumn("id", label="ID", width=id_w, align="left"),
        log.ProgressColumn("state", label="STATE", width=8, align="left"),
        _BatColumn("bat", label="BAT", width=5, align="right"),
        log.ProgressColumn("chat", label="CHAT", width=8, align="left"),
        log.ProgressColumn("title", label="TITLE", width=title_w, align="left"),
    ]
    tbl = log.TextTable(cols, sep="  ", show_header=True, show_divider=False, truncate_marker="$")
    return "\n".join(ln.rstrip() for ln in tbl.renderLines(table_rows)) + "\n"


def pause_sprint(
    store: SprintStateLedger,
    sprint_id: str,
    reason: str = "Paused via gemx_sprint CLI.",
) -> Optional[Dict[str, Any]]:
    """Mark sprint_id PAUSED on disk and synchronize active_sprint.json pointers."""
    ledger = store.load_ledger(sprint_id)
    if ledger is None:
        return None
    now_iso = store.utc_now_iso()
    ledger["status"] = "PAUSED"
    ledger["paused_reason"] = str(reason or "Paused via gemx_sprint CLI.").strip()
    ledger["updated_at"] = now_iso
    ledger["updated_epoch"] = round(time.time(), 3)
    store.save_ledger(ledger)
    store.save_active_index(store.load_active_index())
    return ledger


def complete_sprint(
    store: SprintStateLedger,
    sprint_id: str,
    mark_batches_done: bool = False,
) -> Optional[Dict[str, Any]]:
    """Mark sprint_id COMPLETED (optionally closing batches) and sync active_sprint.json."""
    ledger = store.load_ledger(sprint_id)
    if ledger is None:
        return None
    if mark_batches_done and isinstance(ledger.get("batches"), list):
        now_iso = store.utc_now_iso()
        for batch in ledger["batches"]:
            if isinstance(batch, dict) and str(batch.get("status") or "").upper() not in {"DONE", "SKIPPED"}:
                batch["status"] = "DONE"
                batch["completed_at"] = now_iso
        store.save_ledger(ledger)
    return store.mark_completed(sprint_id)


def supersede_sprint(
    store: SprintStateLedger,
    sprint_id: str,
    by_sprint_id: str,
    reason: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Mark sprint_id SUPERSEDED by by_sprint_id and sync active_sprint.json."""
    return store.supersede_sprint(sprint_id, by_sprint_id, reason=reason)


def check_models_catalog(
    projects_root: Optional[Path | str] = None,
    snapshot_file: Optional[Path | str] = None,
    slot: Optional[str] = None,
) -> Dict[str, Any]:
    """Audit cached or file-supplied Gemini model snapshots against model_tiers.json."""
    root = Path(projects_root).expanduser().resolve() if projects_root else ANCHOR_PROJECTS_ROOT
    verifier = ModelCatalogDriftVerifier(projects_root=root)

    def _single_slot_payload(slot_key: str, rep: Dict[str, Any], count: int, rev: List[Any]) -> Dict[str, Any]:
        return {
            "ok": True, "command": "models", "has_drift": bool(rep["has_drift"]),
            "severity": rep["severity"], "drift_count": int(rep["drift_count"]),
            "slot_count": count, "slots": {slot_key: rep},
            "review_files": list(rev), "cache_path": str(verifier.cache_path),
        }

    if snapshot_file:
        snap_path = Path(snapshot_file).expanduser().resolve()
        raw = json.loads(snap_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {snap_path}")
        s_key = ModelCatalogDriftVerifier.normalize_slot_key(
            slot if slot is not None else raw.get("accountSlot", raw.get("account_slot", 0))
        )
        rep = verifier.verify_snapshot(raw, account_slot=s_key)
        return _single_slot_payload(s_key, rep, 1, list(rep.get("review_files") or []))
    summary = verifier.verify_all_cached_slots()
    if slot is not None:
        s_key = ModelCatalogDriftVerifier.normalize_slot_key(slot)
        rep = summary["slots"].get(s_key) or verifier.verify_snapshot(None, account_slot=s_key)
        return _single_slot_payload(s_key, rep, 1 if s_key in summary["slots"] else 0, list(summary.get("review_files") or []))
    return {"ok": True, "command": "models", **summary, "cache_path": str(verifier.cache_path)}


def _render_human_output(
    command: str,
    payload: Dict[str, Any],
    out: Any,
    wide: bool = False,
    full_id: bool = False,
) -> None:
    """Format human-readable CLI output for list, status, pause, complete, sync, and models."""
    if command == "models":
        badge = "WARN (DRIFT)" if payload.get("has_drift") else "OK (IN SYNC)"
        out.write(
            f"[MODELS {badge}] slots={payload.get('slot_count', 0)} "
            f"drift_count={payload.get('drift_count', 0)}\n"
        )
        for s_key, rep in sorted((payload.get("slots") or {}).items()):
            out.write(
                f"  slot /u/{s_key}: status={rep.get('status')} "
                f"drift={rep.get('drift_count', 0)}\n"
            )
            for item in rep.get("items") or []:
                out.write(f"    - [{item.get('kind')}] {item.get('detail')}\n")
        rev = payload.get("review_files") or []
        if rev:
            out.write("Review files: " + ", ".join(str(p) for p in rev) + "\n")
        return
    if command == "sync-scopes":
        out.write(
            f"[SYNC OK] ledgers={payload['ledger_count']} "
            f"scopes={payload['scope_count']} sessions={payload['session_count']} "
            f"latest={payload.get('latest_sprint_id') or '-'}\n"
        )
        return
    if command == "list":
        out.write(
            format_sprint_list_table(
                payload.get("sprints") or [],
                wide=wide,
                full_id=full_id,
            )
        )
        return
    led = payload.get("ledger") or {}
    batches = led.get("batches") if isinstance(led.get("batches"), list) else []
    out.write(
        f"Sprint : {led.get('sprint_id')} [{led.get('status')}]\n"
        f"Title  : {led.get('title')}\n"
        f"Scope  : {led.get('chat_scope') or '-'} (session={led.get('session_id') or '-'})\n"
        f"Batch  : {led.get('current_batch_index', 0)}/{len(batches)}\n"
    )
    if led.get("superseded_by"):
        out.write(
            f"By     : {led.get('superseded_by')} ({led.get('superseded_at') or '-'})\n"
        )
    for idx, batch in enumerate(batches):
        if isinstance(batch, dict):
            out.write(f"  [{idx}] {batch.get('id')} ({batch.get('status')}) - {batch.get('title')}\n")


def _add_list_filter_args(
    target: argparse.ArgumentParser, suppress_default: bool = False
) -> None:
    """Attach tabular width, row limit, and YYYY-MM-DD date filters to parser."""
    d_none = argparse.SUPPRESS if suppress_default else None
    d_false = argparse.SUPPRESS if suppress_default else False
    target.add_argument("-n", "--limit", dest="limit", type=parse_positive_int_arg, default=d_none, metavar="N", help="Limit output to newest N matching sprint ledgers.")
    target.add_argument("--status", dest="status_filter", default=d_none, metavar="STATUS", help="Filter sprints by status.")
    target.add_argument("--active-only", action="store_true", default=d_false, help="Exclude COMPLETED and SUPERSEDED sprints.")
    target.add_argument("--completed-on", dest="completed_on", type=parse_iso_date_arg, default=d_none, metavar="YYYY-MM-DD", help="Show sprints completed on exact YYYY-MM-DD date.")
    target.add_argument("--since", "--start", dest="since", type=parse_iso_date_arg, default=d_none, metavar="YYYY-MM-DD", help="Show completed sprints finished on or after YYYY-MM-DD (alias: --start).")
    target.add_argument("--until", "--end", dest="until", type=parse_iso_date_arg, default=d_none, metavar="YYYY-MM-DD", help="Show completed sprints finished on or before YYYY-MM-DD (alias: --end).")
    target.add_argument("--wide", action="store_true", default=d_false, help="Render full untruncated sprint IDs and titles beyond 80 columns.")
    target.add_argument("--full-id", action="store_true", default=d_false, help="Render full untruncated sprint IDs without 16-char elision.")

def _render_queue_output(payload: Dict[str, Any], out: Any) -> None:
    """Render <= 80-column human-readable output for chatx_sprint.py queue ops."""
    op = payload.get("queue_op")
    if op == "enqueue":
        it = payload["item"]
        out.write(f"[QUEUE ENQUEUED] {it['sprint_id']} ({it['kind']}, est={it['estimated_5h_pct']}%/{it['estimated_batches']}b)\n")
    elif op == "admit":
        if payload.get("admitted") and isinstance(payload.get("item"), dict):
            out.write(f"[QUEUE ADMITTED] {payload['item']['sprint_id']} (proj_5h={payload.get('projected_5h_pct')}% <= 80%)\n")
        else:
            out.write(f"[QUEUE HOLD] reason={payload.get('reason')} proj_5h={payload.get('projected_5h_pct')}\n")
    elif op == "remove":
        out.write(f"[QUEUE REMOVED] {payload['item']['sprint_id']}\n")
    elif op == "clear":
        out.write(f"[QUEUE CLEARED] count={payload.get('cleared_count', 0)}\n")
    else:
        out.write(f"[SPRINT QUEUE] queued={payload.get('queued_count', 0)} inflight={payload.get('inflight_remaining_pct', 0.0)}% 5h={payload.get('current_5h_pct')}\n")
        for it in payload.get("items") or []:
            adm = it.get("admission") or {}
            tag = "READY" if adm.get("eligible") else str(adm.get("reason") or "HOLD")
            out.write(f"  - {it['sprint_id']} [{','.join(it.get('target_projects') or [])}] est={it['estimated_5h_pct']}% ({tag})\n")


def _run_queue_command(
    ns: argparse.Namespace, store: SprintStateLedger, json_output: bool, out: Any, err: Any
) -> int:
    """Execute chatx_sprint.py queue list, enqueue/add, admit, remove, and clear."""
    sched = SprintQueueScheduler(store.paths, ledger_store=store)
    q_op = str(getattr(ns, "queue_op", "list") or "list").strip().lower()
    target = getattr(ns, "queue_file", None) or getattr(ns, "queue_target", None)
    cur_pct = getattr(ns, "current_5h_pct", None)
    try:
        if q_op in ("enqueue", "add"):
            if not target:
                return _write_cli_error("queue enqueue requires a seed or manifest file path.", json_output, out, err)
            src_p = Path(str(target)).expanduser().resolve()
            item = sched.enqueue(
                raw_text=src_p.read_text(encoding="utf-8"),
                estimated_batches=getattr(ns, "estimated_batches", None),
                estimated_5h_pct=getattr(ns, "estimated_5h_pct", None),
                source_label=src_p.name,
            )
            payload: Dict[str, Any] = {"ok": True, "command": "queue", "queue_op": "enqueue", "item": item}
        elif q_op == "admit":
            res = sched.admitNext(
                current_5h_pct=cur_pct,
                dry_run=bool(getattr(ns, "dry_run", False)),
                stage_pending_launch=bool(getattr(ns, "stage_launch", False)),
            )
            payload = {"command": "queue", "queue_op": "admit", **res}
        elif q_op == "remove":
            if not target:
                return _write_cli_error("queue remove requires SPRINT_ID or QUEUE_ID.", json_output, out, err)
            removed = sched.remove(str(target))
            if removed is None:
                return _write_cli_error(f"Queued sprint not found: {target}", json_output, out, err)
            payload = {"ok": True, "command": "queue", "queue_op": "remove", "removed": True, "item": removed}
        elif q_op == "clear":
            payload = {"ok": True, "command": "queue", "queue_op": "clear", "cleared_count": sched.clear()}
        else:
            payload = {"command": "queue", "queue_op": "list", **sched.listQueue(current_5h_pct=cur_pct)}
    except (OSError, ValueError) as exc:
        return _write_cli_error(str(exc), json_output, out, err)
    if json_output:
        out.write(json.dumps(payload, indent=2) + "\n")
    else:
        _render_queue_output(payload, out)
    return 0

def build_parser() -> argparse.ArgumentParser:
    """Build argparse parser for list, status, pause, complete, supersede, models, actions, queue, steer, & digest."""
    from mxy.tasks.SprintFeatureDigestCompiler import SprintFeatureDigestCompiler
    from mxy.tasks.SprintSteerQueue import SprintSteerQueue

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--projects-root", dest="projects_root", default=argparse.SUPPRESS, metavar="PATH", help="Explicit workspace root override.")
    shared.add_argument("--json", dest="json_output", action="store_true", default=argparse.SUPPRESS, help="Emit structured JSON output.")
    shared.add_argument("--sync-scopes", dest="sync_scopes", action="store_true", default=argparse.SUPPRESS, help="Reconcile active_sprint.json chat_scopes and sessions statuses.")
    parser = argparse.ArgumentParser(
        prog="chatx_sprint.py",
        description="Zero-CWD CLI to inspect, pause, complete, supersede, steer, queue, digest, and sync SprintStateLedger files.",
        parents=[shared],
    )
    _add_list_filter_args(parser, suppress_default=True)
    sub = parser.add_subparsers(dest="command")
    p_list = sub.add_parser("list", parents=[shared], help="List recorded sprint ledgers newest-first in aligned <= 80-column table.")
    _add_list_filter_args(p_list, suppress_default=False)

    def _add_scope_args(p: argparse.ArgumentParser, id_help: str) -> None:
        p.add_argument("sprint_id", nargs="?", default=None, help=id_help)
        p.add_argument("--chat-scope", default=None, metavar="SCOPE", help="Resolve sprint by chat scope.")
        p.add_argument("--session-id", default=None, metavar="SESSION", help="Resolve sprint by session identifier.")

    _add_scope_args(sub.add_parser("status", parents=[shared], help="Show detailed status for a sprint."), "Target sprint_id (defaults to active/latest).")
    p_pause = sub.add_parser("pause", parents=[shared], help="Mark a sprint PAUSED and sync active_sprint.json.")
    _add_scope_args(p_pause, "Target sprint_id (defaults to active/latest).")
    p_pause.add_argument("--reason", default="Paused via gemx_sprint CLI.", metavar="REASON", help="Pause reason recorded in ledger.")
    p_done = sub.add_parser("complete", parents=[shared], help="Mark a sprint COMPLETED and sync active_sprint.json.")
    _add_scope_args(p_done, "Target sprint_id (defaults to active/latest).")
    p_done.add_argument("--mark-batches-done", action="store_true", help="Mark remaining non-skipped batches DONE.")
    p_sup = sub.add_parser("supersede", parents=[shared], help="Mark OLD_ID SUPERSEDED by NEW_ID and sync active_sprint.json.")
    _add_scope_args(p_sup, "Target OLD_ID sprint to mark SUPERSEDED.")
    p_sup.add_argument("--by", dest="by_sprint_id", required=True, metavar="NEW_ID", help="Replacement sprint_id that supersedes OLD_ID.")
    p_sup.add_argument("--reason", default=None, metavar="REASON", help="Optional supersede reason recorded in ledger.")

    p_models = sub.add_parser("models", parents=[shared], help="Audit discovered Gemini model catalog against config/model_tiers.json.")
    p_models.add_argument("--check", action="store_true", default=True, help="Check cached or supplied model catalog for non-blocking drift.")
    p_models.add_argument("--snapshot", default=None, metavar="FILE", help="Optional JSON snapshot file to audit instead of disk cache.")
    p_models.add_argument("--slot", default=None, metavar="SLOT", help="Optional /u/{N} account slot filter.")

    p_act = sub.add_parser("actions", parents=[shared], help="List or acknowledge post-sprint operator runbook actions.")
    p_act.add_argument("action_op", nargs="?", default="list", choices=("list", "done"), help="Runbook operation: list or done.")
    p_act.add_argument("sprint_id", nargs="?", default=None, help="Target sprint_id (required for done; optional filter for list).")
    p_act.add_argument("--pending", dest="pending_only", action="store_true", default=False, help="List only sprints with pending unverified actions.")
    p_act.add_argument("--ack", dest="ack_target", nargs="?", const="__FLAG__", default=None, metavar="SPRINT_ID", help="Acknowledge actions for SPRINT_ID (or pair with --all).")
    p_act.add_argument("--all", dest="ack_all", action="store_true", default=False, help="Acknowledge all pending sprints when paired with --ack.")

    p_queue = sub.add_parser("queue", parents=[shared], help="Manage 80-percent-cap drain-to-completion queued sprint seeds and manifests.")
    p_queue.add_argument("queue_op", nargs="?", default="list", choices=("list", "enqueue", "add", "admit", "remove", "clear"), help="Queue operation: list, enqueue/add, admit, remove, or clear.")
    p_queue.add_argument("queue_target", nargs="?", default=None, help="Seed/manifest file path for enqueue/add, or sprint_id/queue_id for remove.")
    p_queue.add_argument("-f", "--file", dest="queue_file", default=None, metavar="FILE", help="Seed or manifest file path to enqueue.")
    p_queue.add_argument("--current-5h-pct", dest="current_5h_pct", type=float, default=None, metavar="PCT", help="Live 5-hour quota percentage (<75 current, <=80 projected).")
    p_queue.add_argument("--estimated-batches", dest="estimated_batches", type=parse_positive_int_arg, default=None, metavar="N", help="Optional estimated batch count override on enqueue.")
    p_queue.add_argument("--estimated-5h-pct", dest="estimated_5h_pct", type=float, default=None, metavar="PCT", help="Optional estimated 5-hour quota percentage override on enqueue.")
    p_queue.add_argument("--dry-run", dest="dry_run", action="store_true", default=False, help="Evaluate admission without removing from sprint_queue.json.")
    p_queue.add_argument("--stage-launch", dest="stage_launch", action="store_true", default=False, help="Write pending_sprint_launch.json when an item is admitted.")

    SprintSteerQueue.registerCliParser(sub, shared)
    SprintFeatureDigestCompiler.registerSubcommand(sub, shared)
    sub.add_parser("sync-scopes", parents=[shared], help="Reconcile active_sprint.json chat_scopes statuses.")
    return parser


def _write_cli_error(msg: str, json_output: bool, out: Any, err: Any) -> int:
    """Write a structured JSON or plaintext stderr CLI error and return exit 1."""
    clean = msg.strip()
    if json_output:
        out.write(json.dumps({"ok": False, "error": clean}, indent=2) + "\n")
    else:
        err.write(clean + "\n")
    return 1


def _run_list_command(
    parser: argparse.ArgumentParser, ns: argparse.Namespace, store: SprintStateLedger,
    sync_res: Optional[Dict[str, Any]], json_output: bool, out: Any,
) -> int:
    """Execute the sprint list command with date-range and -n / --limit guards."""
    since_val, until_val = getattr(ns, "since", None), getattr(ns, "until", None)
    if since_val and until_val and since_val > until_val:
        parser.error(f"Start date {since_val} cannot be after end date {until_val}.")
    payload = list_sprints_payload(
        store, status_filter=getattr(ns, "status_filter", None),
        active_only=bool(getattr(ns, "active_only", False)),
        completed_on=getattr(ns, "completed_on", None),
        since=since_val, until=until_val, limit=getattr(ns, "limit", None),
    )
    if sync_res is not None:
        payload["sync_scopes"] = sync_res
    if json_output:
        out.write(json.dumps(payload, indent=2) + "\n")
    else:
        _render_human_output("list", payload, out, wide=bool(getattr(ns, "wide", False)), full_id=bool(getattr(ns, "full_id", False)))
    return 0

def main(
    argv: Optional[Sequence[str]] = None,
    stdout: Optional[Any] = None,
    stderr: Optional[Any] = None,
) -> int:
    """Execute the zero-CWD gemx_sprint CLI and return POSIX exit code."""
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    parser = build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)
    projects_root = getattr(ns, "projects_root", None)
    json_output = bool(getattr(ns, "json_output", False))
    do_sync = bool(getattr(ns, "sync_scopes", False)) or ns.command == "sync-scopes"

    store = resolve_store(projects_root)
    sync_res = sync_active_scopes(store) if do_sync else None
    cmd = ns.command or ("sync-scopes" if do_sync else "list")
    if cmd == "digest":
        from mxy.tasks.SprintFeatureDigestCompiler import SprintFeatureDigestCompiler
        return SprintFeatureDigestCompiler.runCliCommand(ns, store, json_output, out, err)
    if cmd == "steer":
        from mxy.tasks.SprintSteerQueue import SprintSteerQueue

        return SprintSteerQueue.executeCliSteer(ns, store, resolve_target_sprint_id, json_output, out, err)
    if cmd == "queue":
        return _run_queue_command(ns, store, json_output, out, err)
    if cmd == "actions":
        return OperatorRunbookStore.execute_cli_actions(
            store.paths, action_op=getattr(ns, "action_op", "list"),
            sprint_id=getattr(ns, "sprint_id", None), pending_only=bool(getattr(ns, "pending_only", False)),
            ack=getattr(ns, "ack_target", None), ack_all=bool(getattr(ns, "ack_all", False)),
            json_output=json_output, out=out, err=err,
        )
    if cmd == "models":
        try:
            payload = check_models_catalog(
                projects_root=projects_root, snapshot_file=getattr(ns, "snapshot", None),
                slot=getattr(ns, "slot", None),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return _write_cli_error(str(exc), json_output, out, err)
        out.write(json.dumps(payload, indent=2) + "\n") if json_output else _render_human_output("models", payload, out)
        return 0
    if cmd == "sync-scopes":
        payload = sync_res or sync_active_scopes(store)
        out.write(json.dumps(payload, indent=2) + "\n") if json_output else _render_human_output("sync-scopes", payload, out)
        return 0
    if cmd == "list":
        return _run_list_command(parser, ns, store, sync_res, json_output, out)

    raw_sid = getattr(ns, "sprint_id", None)
    c_scope, s_id = getattr(ns, "chat_scope", None), getattr(ns, "session_id", None)
    if cmd == "supersede" and not (raw_sid or c_scope or s_id):
        return _write_cli_error("supersede requires OLD_ID or --chat-scope/--session-id.", json_output, out, err)
    target_id = resolve_target_sprint_id(store, sprint_id=raw_sid, chat_scope=c_scope, session_id=s_id)
    try:
        if cmd == "pause" and target_id:
            ledger = pause_sprint(store, target_id, reason=getattr(ns, "reason", "Paused via gemx_sprint CLI."))
        elif cmd == "complete" and target_id:
            ledger = complete_sprint(store, target_id, mark_batches_done=bool(getattr(ns, "mark_batches_done", False)))
        elif cmd == "supersede" and target_id:
            ledger = supersede_sprint(store, target_id, getattr(ns, "by_sprint_id", ""), reason=getattr(ns, "reason", None))
        else:
            ledger = store.load_ledger(target_id) if target_id else None
    except ValueError as exc:
        return _write_cli_error(str(exc), json_output, out, err)
    if ledger is None:
        return _write_cli_error(f"Sprint not found: {raw_sid or 'active'}", json_output, out, err)

    active_idx = store.load_active_index()
    matching_scopes = {
        k: v for k, v in (active_idx.get("chat_scopes") or {}).items()
        if isinstance(v, dict) and v.get("sprint_id") == ledger.get("sprint_id")
    }
    payload = {"ok": True, "command": cmd, "ledger": ledger, "matching_scopes": matching_scopes}
    if sync_res is not None:
        payload["sync_scopes"] = sync_res
    out.write(json.dumps(payload, indent=2) + "\n") if json_output else _render_human_output(cmd, payload, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
