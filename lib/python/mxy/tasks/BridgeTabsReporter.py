"""HTTP client and TextTable CLI reporter for ChelaX GET /tabs telemetry."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, TextIO, Tuple

from mxy.core import log  # ProgressColumn, TextTable

HttpGetFn = Callable[[str, Dict[str, str], float], Tuple[int, str]]


class BridgeTabsReporter:
    """Queries GET /tabs on localhost:8766 and formats rolling telemetry tables."""

    DEFAULT_HOST: str = "127.0.0.1"
    DEFAULT_PORT: int = 8766
    DEFAULT_TIMEOUT_SEC: float = 5.0
    DEFAULT_WINDOW: str = "10m"
    DEFAULT_SORT: str = "cmds"
    CLIENT_ID: str = "chelax-tabs-cli"
    VALID_WINDOWS: Tuple[str, ...] = ("1m", "10m", "60m", "all")
    VALID_SORTS: Tuple[str, ...] = ("cmds", "wall", "cpu", "heap", "id", "age")

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        http_get_fn: Optional[HttpGetFn] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        stdout: Optional[TextIO] = None,
        stderr: Optional[TextIO] = None,
    ) -> None:
        """Bind bridge host, port, timeout, and injectable HTTP/sleep/IO seams."""
        self.host = str(host or self.DEFAULT_HOST).strip() or self.DEFAULT_HOST
        self.port = int(port)
        self.timeout_sec = max(0.5, float(timeout_sec))
        self._http_get_fn = http_get_fn or self._default_http_get
        self._sleep_fn = sleep_fn
        self._stdout = stdout
        self._stderr = stderr

    @staticmethod
    def _default_http_get(
        url: str, headers: Dict[str, str], timeout_sec: float
    ) -> Tuple[int, str]:
        """Execute a stdlib urllib GET request and return (status_code, body_text)."""
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                return int(resp.status), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            with exc:
                return int(exc.code), exc.read().decode("utf-8", errors="replace")

    def buildUrl(
        self, include_stale: bool = False, include_unscoped: bool = False
    ) -> str:
        """Build the GET /tabs URL with optional stale and unscoped query flags."""
        params: List[Tuple[str, str]] = []
        if include_stale:
            params.append(("include_stale", "1"))
        if include_unscoped:
            params.append(("include_unscoped", "1"))
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        return f"http://{self.host}:{self.port}/tabs{query}"

    def fetchTabs(
        self, include_stale: bool = False, include_unscoped: bool = False
    ) -> Dict[str, Any]:
        """Fetch and decode GET /tabs telemetry from the ChelaX bridge."""
        url = self.buildUrl(
            include_stale=include_stale, include_unscoped=include_unscoped
        )
        headers = {
            "Accept": "application/json",
            "X-Chelax-Client": self.CLIENT_ID,
        }
        try:
            status, body_text = self._http_get_fn(url, headers, self.timeout_sec)
        except OSError as exc:
            return {
                "ok": False,
                "url": url,
                "error": f"Unable to reach ChelaX server at {url}: {exc}",
            }
        try:
            parsed = json.loads(body_text)
        except ValueError as exc:
            return {
                "ok": False,
                "url": url,
                "status": status,
                "error": f"Invalid JSON from {url} (HTTP {status}): {exc}",
            }
        if not isinstance(parsed, dict):
            return {
                "ok": False,
                "url": url,
                "status": status,
                "error": f"Unexpected payload type from {url} (HTTP {status}).",
            }
        if status >= 400 or not parsed.get("ok", False):
            parsed.setdefault("ok", False)
            parsed.setdefault("error", f"HTTP {status} from {url}")
            parsed["status"] = status
        return parsed

    @classmethod
    def _window_bucket(
        cls, row: Mapping[str, Any], window: str, kind: str = "commands"
    ) -> Mapping[str, Any]:
        """Extract one rolling window command or poll metric dict from a tab row."""
        eff_win = "10m" if window == "all" else window
        windows = row.get("windows")
        if not isinstance(windows, Mapping):
            return {}
        win_obj = windows.get(eff_win)
        if not isinstance(win_obj, Mapping):
            return {}
        bucket = win_obj.get(kind)
        return bucket if isinstance(bucket, Mapping) else {}

    @classmethod
    def sortTabs(
        cls,
        tabs: Sequence[Mapping[str, Any]],
        sort_by: str = DEFAULT_SORT,
        window: str = DEFAULT_WINDOW,
    ) -> List[Dict[str, Any]]:
        """Sort tab telemetry rows deterministically by the selected metric key."""
        key_name = sort_by if sort_by in cls.VALID_SORTS else cls.DEFAULT_SORT
        eff_win = window if window in cls.VALID_WINDOWS else cls.DEFAULT_WINDOW
        rows = [dict(t) for t in tabs if isinstance(t, Mapping)]

        def _sort_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
            cmd = cls._window_bucket(row, eff_win, "commands")
            tid = row.get("tab_id")
            tid_num = int(tid) if isinstance(tid, int) else 10**9
            cmds = int(cmd.get("count") or 0)
            wall = float(cmd.get("avg_wall_ms") or 0.0)
            cpu = float(cmd.get("avg_cpu_ms") or 0.0)
            heap = row.get("js_heap_used_mb")
            heap_num = float(heap) if isinstance(heap, (int, float)) else -1.0
            age = float(row.get("age_sec") or 0.0)
            if key_name == "wall":
                return (-wall, -cmds, tid_num)
            if key_name == "cpu":
                return (-cpu, -cmds, tid_num)
            if key_name == "heap":
                return (-heap_num, -cmds, tid_num)
            if key_name == "id":
                return (tid_num, str(row.get("key") or ""))
            if key_name == "age":
                return (age, tid_num)
            return (-cmds, -wall, -cpu, tid_num)

        rows.sort(key=_sort_key)
        return rows

    @staticmethod
    def _format_ms(val: Any) -> str:
        """Format a millisecond metric compactly without trailing noise."""
        if not isinstance(val, (int, float)) or val <= 0:
            return "-"
        if val >= 1000.0:
            return f"{val / 1000.0:.1f}s"
        if val >= 100.0:
            return f"{val:.0f}m"
        return f"{val:.1f}m"

    @staticmethod
    def _format_heap(val: Any) -> str:
        """Format JS heap usage in MB or a dash when unsampled."""
        if not isinstance(val, (int, float)):
            return "-"
        return f"{val:.0f}M"

    @staticmethod
    def _format_state(row: Mapping[str, Any]) -> str:
        """Format compact tab focus, activity, and staleness state token."""
        if row.get("stale"):
            return "STL"
        if row.get("focused"):
            return "FOC"
        if row.get("active"):
            return "ACT"
        return "BG"

    @classmethod
    def _build_columns(cls, window: str) -> List[Any]:
        """Construct TextTable ProgressColumn specs for single or all windows."""
        col = log.ProgressColumn
        if window == "all":
            return [
                col("tab", "TAB", width=5, align="right"),
                col("st", "ST", width=3, align="left"),
                col("sprint", "SPRINT", width=12, align="left"),
                col("heap", "HEAP", width=5, align="right"),
                col("c1m", "1m", width=4, align="right"),
                col("c10m", "10m", width=4, align="right"),
                col("c60m", "60m", width=4, align="right"),
                col("wall", "WALL", width=6, align="right"),
                col("cpu", "CPU", width=6, align="right"),
                col("polls", "POLL", width=4, align="right"),
                col("title", "TITLE", width=20, align="left"),
            ]
        return [
            col("tab", "TAB", width=5, align="right"),
            col("st", "ST", width=3, align="left"),
            col("sprint", "SPRINT", width=13, align="left"),
            col("heap", "HEAP", width=5, align="right"),
            col("cmds", "CMDS", width=5, align="right"),
            col("wall", "WALL", width=6, align="right"),
            col("cpu", "CPU", width=6, align="right"),
            col("polls", "POLL", width=5, align="right"),
            col("title", "TITLE", width=24, align="left"),
        ]

    @classmethod
    def _format_row(cls, row: Mapping[str, Any], window: str) -> Dict[str, Any]:
        """Project one GET /tabs entry into formatted TextTable row cells."""
        tid = row.get("tab_id")
        tab_lbl = str(tid) if tid is not None else "n/a"
        sprint_lbl = str(row.get("sprint_id") or "-")
        title_lbl = str(row.get("title") or row.get("chat_scope") or "-")
        cmd = cls._window_bucket(row, window, "commands")
        poll = cls._window_bucket(row, window, "polls")
        base = {
            "tab": tab_lbl,
            "st": cls._format_state(row),
            "sprint": sprint_lbl,
            "heap": cls._format_heap(row.get("js_heap_used_mb")),
            "wall": cls._format_ms(cmd.get("avg_wall_ms")),
            "cpu": cls._format_ms(cmd.get("avg_cpu_ms")),
            "polls": str(int(poll.get("count") or 0)),
            "title": title_lbl,
        }
        if window == "all":
            base["c1m"] = str(int(cls._window_bucket(row, "1m", "commands").get("count") or 0))
            base["c10m"] = str(int(cls._window_bucket(row, "10m", "commands").get("count") or 0))
            base["c60m"] = str(int(cls._window_bucket(row, "60m", "commands").get("count") or 0))
        else:
            base["cmds"] = str(int(cmd.get("count") or 0))
        return base

    @classmethod
    def formatTable(
        cls,
        payload: Mapping[str, Any],
        window: str = DEFAULT_WINDOW,
        sort_by: str = DEFAULT_SORT,
        max_width: Optional[int] = None,
    ) -> str:
        """Render GET /tabs payload as an aligned TextTable report string."""
        eff_win = window if window in cls.VALID_WINDOWS else cls.DEFAULT_WINDOW
        eff_sort = sort_by if sort_by in cls.VALID_SORTS else cls.DEFAULT_SORT
        live_cnt = int(payload.get("tab_count") or 0)
        stale_cnt = int(payload.get("stale_tab_count") or 0)
        uptime = float(payload.get("uptime_sec") or 0.0)
        title = (
            f"ChelaX Tabs (live={live_cnt}, stale={stale_cnt}, "
            f"up={uptime:.0f}s, win={eff_win}, sort={eff_sort})"
        )
        sorted_tabs = cls.sortTabs(payload.get("tabs") or (), eff_sort, eff_win)
        if not sorted_tabs:
            return f"{title}\nNo live Gemini tabs tracked.\n"
        table = log.TextTable(
            cls._build_columns(eff_win),
            title=title,
            sep=" ",
            max_width=max_width,
        )
        formatted = [cls._format_row(row, eff_win) for row in sorted_tabs]
        rendered = table.render(formatted)
        tot_win = "10m" if eff_win == "all" else eff_win
        totals = (payload.get("totals") or {}).get(tot_win) or {}
        t_cmd = totals.get("commands") or {}
        t_poll = totals.get("polls") or {}
        footer = (
            f"Totals ({tot_win}): "
            f"cmds={int(t_cmd.get('count') or 0)} "
            f"avg_wall={float(t_cmd.get('avg_wall_ms') or 0.0):.1f}ms "
            f"avg_cpu={float(t_cmd.get('avg_cpu_ms') or 0.0):.1f}ms | "
            f"polls={int(t_poll.get('count') or 0)} "
            f"avg_wall={float(t_poll.get('avg_wall_ms') or 0.0):.1f}ms "
            f"avg_cpu={float(t_poll.get('avg_cpu_ms') or 0.0):.1f}ms"
        )
        return f"{rendered}\n{footer}\n"

    @classmethod
    def buildParser(cls) -> argparse.ArgumentParser:
        """Build zero-CWD argument parser for chatx_tabs.py."""
        ap = argparse.ArgumentParser(
            prog="chatx_tabs.py",
            description="Inspect live Gemini tab telemetry and rolling server load.",
        )
        ap.add_argument(
            "-w",
            "--window",
            choices=cls.VALID_WINDOWS,
            default=cls.DEFAULT_WINDOW,
            help="Rolling window to display (1m, 10m, 60m, or all; default: 10m).",
        )
        ap.add_argument(
            "-s",
            "--sort",
            choices=cls.VALID_SORTS,
            default=cls.DEFAULT_SORT,
            help="Sort tabs by cmds, wall, cpu, heap, id, or age (default: cmds).",
        )
        ap.add_argument(
            "--stale",
            action="store_true",
            help="Include stale tabs whose heartbeat exceeded the stale threshold.",
        )
        ap.add_argument(
            "--include-unscoped",
            action="store_true",
            help="Include unscoped CLI or anonymous requests in the table.",
        )
        ap.add_argument(
            "--watch",
            type=float,
            default=None,
            metavar="SEC",
            help="Refresh telemetry every SEC seconds until interrupted.",
        )
        ap.add_argument(
            "--host",
            default=cls.DEFAULT_HOST,
            help="ChelaX server bind host (default: 127.0.0.1).",
        )
        ap.add_argument(
            "--port",
            type=int,
            default=cls.DEFAULT_PORT,
            help="ChelaX server bind port (default: 8766).",
        )
        ap.add_argument(
            "--timeout",
            type=float,
            default=cls.DEFAULT_TIMEOUT_SEC,
            help="HTTP request timeout in seconds (default: 5.0).",
        )
        ap.add_argument(
            "--json",
            action="store_true",
            help="Emit raw GET /tabs JSON payload instead of a formatted table.",
        )
        return ap

    @classmethod
    def runCli(
        cls,
        argv: Optional[Sequence[str]] = None,
        http_get_fn: Optional[HttpGetFn] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        stdout: Optional[TextIO] = None,
        stderr: Optional[TextIO] = None,
        max_cycles: Optional[int] = None,
    ) -> int:
        """Execute chelax_tabs CLI once or in --watch mode and return exit code."""
        out = stdout if stdout is not None else sys.stdout
        err = stderr if stderr is not None else sys.stderr
        ns = cls.buildParser().parse_args(list(argv) if argv is not None else None)
        reporter = cls(
            host=ns.host,
            port=ns.port,
            timeout_sec=ns.timeout,
            http_get_fn=http_get_fn,
            sleep_fn=sleep_fn,
            stdout=out,
            stderr=err,
        )
        cycles = 0
        try:
            while True:
                payload = reporter.fetchTabs(
                    include_stale=bool(ns.stale),
                    include_unscoped=bool(ns.include_unscoped),
                )
                if not payload.get("ok"):
                    if ns.json:
                        out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
                    else:
                        err.write(f"[ERROR] {payload.get('error', 'GET /tabs failed')}\n")
                    return 1
                if ns.json:
                    out.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
                else:
                    out.write(
                        cls.formatTable(
                            payload, window=ns.window, sort_by=ns.sort
                        )
                    )
                out.flush()
                cycles += 1
                if ns.watch is None or (max_cycles is not None and cycles >= max_cycles):
                    return 0
                sleep_fn(max(0.2, float(ns.watch)))
        except KeyboardInterrupt:
            return 0
