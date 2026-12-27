"""Unit tests for mxy.tasks.BridgeTabsReporter and tasks/bin/chatx_tabs.py."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

_PROJECTS_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("core/lib/python", "tasks/lib/python"):
    _lib = _PROJECTS_ROOT / _rel
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # BridgeTabsReporter  # noqa: E402


def _sample_payload() -> Dict[str, Any]:
    """Return a deterministic GET /tabs JSON payload fixture."""
    return {
        "ok": True,
        "generated_at": "2026-12-24T10:15:00Z",
        "server_pid": 4321,
        "uptime_sec": 340.5,
        "stale_threshold_sec": 120.0,
        "tab_count": 2,
        "stale_tab_count": 0,
        "tabs": [
            {
                "key": "tab:10",
                "tab_id": 10,
                "chat_scope": "/u/0/app/chat10",
                "title": "todo: Sprint CHELAX-TABS",
                "active": True,
                "focused": True,
                "stale": False,
                "age_sec": 2.0,
                "sprint_id": "CHELAX-TABS",
                "js_heap_used_mb": 148.4,
                "windows": {
                    "1m": {
                        "commands": {"count": 2, "avg_wall_ms": 80.0, "avg_cpu_ms": 12.0, "total_wall_ms": 160.0, "total_cpu_ms": 24.0},
                        "polls": {"count": 15, "avg_wall_ms": 1.5, "avg_cpu_ms": 0.3, "total_wall_ms": 22.5, "total_cpu_ms": 4.5},
                    },
                    "10m": {
                        "commands": {"count": 5, "avg_wall_ms": 120.0, "avg_cpu_ms": 18.0, "total_wall_ms": 600.0, "total_cpu_ms": 90.0},
                        "polls": {"count": 80, "avg_wall_ms": 1.6, "avg_cpu_ms": 0.3, "total_wall_ms": 128.0, "total_cpu_ms": 24.0},
                    },
                    "60m": {
                        "commands": {"count": 12, "avg_wall_ms": 110.0, "avg_cpu_ms": 16.0, "total_wall_ms": 1320.0, "total_cpu_ms": 192.0},
                        "polls": {"count": 300, "avg_wall_ms": 1.5, "avg_cpu_ms": 0.2, "total_wall_ms": 450.0, "total_cpu_ms": 60.0},
                    },
                },
            },
            {
                "key": "tab:20",
                "tab_id": 20,
                "chat_scope": "/u/0/app/chat20",
                "title": "Background Research Chat",
                "active": False,
                "focused": False,
                "stale": False,
                "age_sec": 18.5,
                "sprint_id": "",
                "js_heap_used_mb": 265.0,
                "windows": {
                    "1m": {
                        "commands": {"count": 1, "avg_wall_ms": 420.0, "avg_cpu_ms": 55.0, "total_wall_ms": 420.0, "total_cpu_ms": 55.0},
                        "polls": {"count": 4, "avg_wall_ms": 1.2, "avg_cpu_ms": 0.2, "total_wall_ms": 4.8, "total_cpu_ms": 0.8},
                    },
                    "10m": {
                        "commands": {"count": 1, "avg_wall_ms": 420.0, "avg_cpu_ms": 55.0, "total_wall_ms": 420.0, "total_cpu_ms": 55.0},
                        "polls": {"count": 10, "avg_wall_ms": 1.2, "avg_cpu_ms": 0.2, "total_wall_ms": 12.0, "total_cpu_ms": 2.0},
                    },
                    "60m": {
                        "commands": {"count": 3, "avg_wall_ms": 300.0, "avg_cpu_ms": 40.0, "total_wall_ms": 900.0, "total_cpu_ms": 120.0},
                        "polls": {"count": 40, "avg_wall_ms": 1.2, "avg_cpu_ms": 0.2, "total_wall_ms": 48.0, "total_cpu_ms": 8.0},
                    },
                },
            },
        ],
        "totals": {
            "10m": {
                "commands": {"count": 6, "avg_wall_ms": 170.0, "avg_cpu_ms": 24.2, "total_wall_ms": 1020.0, "total_cpu_ms": 145.0},
                "polls": {"count": 90, "avg_wall_ms": 1.56, "avg_cpu_ms": 0.29, "total_wall_ms": 140.0, "total_cpu_ms": 26.0},
            }
        },
    }


class TestBridgeTabsReporter(unittest.TestCase):
    """Tests for BridgeTabsReporter HTTP client, sorting, TextTable output, and CLI."""

    def test_buildUrl(self) -> None:
        """Build /tabs URL with optional include_stale and include_unscoped flags."""
        rep = tasks.BridgeTabsReporter(host="127.0.0.1", port=8766)
        self.assertEqual(rep.buildUrl(), "http://127.0.0.1:8766/tabs")
        self.assertEqual(
            rep.buildUrl(include_stale=True, include_unscoped=True),
            "http://127.0.0.1:8766/tabs?include_stale=1&include_unscoped=1",
        )

    def test_fetchTabs(self) -> None:
        """Fetch JSON payload via injected HTTP seam and handle connection errors."""
        seen: List[Tuple[str, Dict[str, str], float]] = []

        def _ok_get(url: str, hdrs: Dict[str, str], to: float) -> Tuple[int, str]:
            seen.append((url, hdrs, to))
            return 200, json.dumps(_sample_payload())

        rep = tasks.BridgeTabsReporter(http_get_fn=_ok_get)
        pay = rep.fetchTabs(include_stale=True)
        self.assertTrue(pay["ok"])
        self.assertEqual(pay["tab_count"], 2)
        self.assertIn("include_stale=1", seen[0][0])
        self.assertEqual(seen[0][1]["X-Chelax-Client"], "chelax-tabs-cli")

        def _err_get(_u: str, _h: Dict[str, str], _t: float) -> Tuple[int, str]:
            raise ConnectionRefusedError("refused")

        err_pay = tasks.BridgeTabsReporter(http_get_fn=_err_get).fetchTabs()
        self.assertFalse(err_pay["ok"])
        self.assertIn("Unable to reach", err_pay["error"])

    def test_sortTabs(self) -> None:
        """Sort tab rows by cmds, wall, cpu, heap, id, and age."""
        tabs = _sample_payload()["tabs"]
        cls = tasks.BridgeTabsReporter
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "cmds", "10m")], [10, 20])
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "wall", "10m")], [20, 10])
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "cpu", "10m")], [20, 10])
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "heap", "10m")], [20, 10])
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "id", "10m")], [10, 20])
        self.assertEqual([t["tab_id"] for t in cls.sortTabs(tabs, "age", "10m")], [10, 20])

    def test_formatTable(self) -> None:
        """Render aligned single-window and multi-window TextTable outputs."""
        pay = _sample_payload()
        single = tasks.BridgeTabsReporter.formatTable(pay, window="10m", sort_by="cmds")
        self.assertIn("ChelaX Tabs (live=2, stale=0", single)
        self.assertIn("CHELAX-TABS", single)
        self.assertIn("148M", single)
        self.assertIn("Totals (10m): cmds=6", single)

        multi = tasks.BridgeTabsReporter.formatTable(pay, window="all", sort_by="heap")
        self.assertIn("1m", multi)
        self.assertIn("10m", multi)
        self.assertIn("60m", multi)
        self.assertIn("265M", multi)

        empty = tasks.BridgeTabsReporter.formatTable({"ok": True, "tab_count": 0, "tabs": []})
        self.assertIn("No live Gemini tabs tracked.", empty)

    def test_runCli_watch(self) -> None:
        """Execute --watch loop, --json output, and offline error exit code."""
        sleeps: List[float] = []
        calls = [0]

        def _fake_get(_u: str, _h: Dict[str, str], _t: float) -> Tuple[int, str]:
            calls[0] += 1
            return 200, json.dumps(_sample_payload())

        out = io.StringIO()
        err = io.StringIO()
        rc = tasks.BridgeTabsReporter.runCli(
            ["--window", "all", "--watch", "1.5"],
            http_get_fn=_fake_get,
            sleep_fn=sleeps.append,
            stdout=out,
            stderr=err,
            max_cycles=2,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0], 2)
        self.assertEqual(sleeps, [1.5])
        self.assertEqual(err.getvalue(), "")

        j_out = io.StringIO()
        rc_j = tasks.BridgeTabsReporter.runCli(
            ["--json"], http_get_fn=_fake_get, stdout=j_out, stderr=err
        )
        self.assertEqual(rc_j, 0)
        self.assertEqual(json.loads(j_out.getvalue())["tab_count"], 2)

        bad_err = io.StringIO()
        rc_bad = tasks.BridgeTabsReporter.runCli(
            [],
            http_get_fn=lambda _u, _h, _t: (_ for _ in ()).throw(OSError("down")),
            stdout=io.StringIO(),
            stderr=bad_err,
        )
        self.assertEqual(rc_bad, 1)
        self.assertIn("[ERROR]", bad_err.getvalue())

    def test_flow_cli_entrypoint(self) -> None:
        """Verify tasks/bin/chatx_tabs.py delegates parser and main cleanly."""
        cli_path = _PROJECTS_ROOT / "tasks" / "bin" / "chatx_tabs.py"
        spec = importlib.util.spec_from_file_location("wmc_chelax_tabs_cli_test", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        ns = mod.build_parser().parse_args(["--window", "60m", "--sort", "cpu", "--stale"])
        self.assertEqual((ns.window, ns.sort, ns.stale), ("60m", "cpu", True))

        out = io.StringIO()
        rc = mod.main(
            ["--window", "10m"],
            stdout=out,
            stderr=io.StringIO(),
            http_get_fn=lambda _u, _h, _t: (200, json.dumps(_sample_payload())),
        )
        self.assertEqual(rc, 0)
        self.assertIn("CHELAX-TABS", out.getvalue())
