"""Offline unit tests for mxy.tasks.web.HealthPortalServer."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[5]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # ContinuousTestScheduler, OoGranularityVerifier, TestHealthLedger  # noqa: E402
from mxy.tasks import web  # HealthPortalServer  # noqa: E402


class TestHealthPortalServer(unittest.TestCase):
    """Verifies port-7707 dashboard, API, Borg endpoints, and /actionz."""

    @staticmethod
    def _seedWorkspace(root: Path) -> None:
        """Create isolated todo and metamedia trees with sites.json fixture."""
        for proj in ("core", "tasks", "media"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "media" / "data" / "sites.json").write_text(
            json.dumps(
                {
                    "vimeo": {"domain": "vimeo.com", "canaries": []},
                    "dailymotion": {"domain": "dailymotion.com", "canaries": []},
                }
            ),
            encoding="utf-8",
        )

    def test_resolvePort(self) -> None:
        """Honors PORT environment override, falls back to 7707, and exports classes."""
        import importlib

        importlib.import_module("mxy.tasks.TestHealthLedger")
        self.assertIsInstance(tasks.TestHealthLedger, type)
        self.assertIsInstance(web.HealthPortalServer, type)
        self.assertEqual(web.HealthPortalServer.resolvePort({}), 7707)
        self.assertEqual(web.HealthPortalServer.resolvePort({"PORT": "8080"}), 8080)
        self.assertEqual(web.HealthPortalServer.resolvePort({"PORT": "bad"}), 7707)

    def test_dispatchRequest_htmlAndApi(self) -> None:
        """Serves /, /api/health/summary, /api/health/history, and /healthz."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            ledger = tasks.TestHealthLedger(
                projects_root=root,
                clock_fn=lambda: 1_766_000_000.0,
                git_sha_fn=lambda _r: "abc123456789",
            )
            ledger.recordRun(
                projects=[{"project": "tasks", "ok": True, "test_count": 40}],
                canaries=[{"domain": "vimeo", "passed": 3, "failed": 0, "total": 3}],
                recorded_epoch=1_766_000_000.0,
            )
            portal = web.HealthPortalServer(projects_root=root, ledger=ledger)

            st_html, hdrs_html, ch_html = portal.dispatchRequest("GET", "/")
            body_html = b"".join(ch_html).decode("utf-8")
            self.assertEqual(st_html, 200)
            self.assertTrue("text/html" in hdrs_html["Content-Type"])
            self.assertTrue("MetaClaw Workspace Health Matrix" in body_html)
            self.assertTrue("vimeo" in body_html and "dailymotion" in body_html)

            st_sum, _hdrs_sum, ch_sum = portal.dispatchRequest("GET", "/api/health/summary")
            sum_doc = json.loads(b"".join(ch_sum).decode("utf-8"))
            self.assertEqual(st_sum, 200)
            self.assertEqual(sum_doc["kpis"]["domain_count"], 2)

            st_hist, _hdrs_hist, ch_hist = portal.dispatchRequest("GET", "/api/health/history?limit=5")
            hist_doc = json.loads(b"".join(ch_hist).decode("utf-8"))
            self.assertEqual(st_hist, 200)
            self.assertEqual(hist_doc["count"], 1)

            st_hz, _hdrs_hz, ch_hz = portal.dispatchRequest("GET", "/healthz")
            self.assertEqual(st_hz, 200)
            self.assertTrue(json.loads(b"".join(ch_hz).decode("utf-8"))["ok"])

            st_sz, _hdrs_sz, ch_sz = portal.dispatchRequest("GET", "/statusz")
            self.assertEqual(st_sz, 200)
            self.assertTrue("version" in json.loads(b"".join(ch_sz).decode("utf-8")))

    def test_executeAction_stageAndSweep(self) -> None:
        """Executes run_health_sweep and stages repair prompts on port 8766."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            bridge_calls: List[Tuple[str, Dict[str, Any]]] = []

            def fake_bridge(url: str, payload: Dict[str, Any], _t: float) -> Tuple[int, Dict[str, Any]]:
                bridge_calls.append((url, payload))
                return 200, {"ok": True, "item_id": "cmp-1"}

            sched = tasks.ContinuousTestScheduler(
                projects_root=root,
                run_cmd_fn=lambda _c, _e: (0, "mxy.tasks : 10 tests in 0.100 seconds: OK\n", ""),
                quiet=True,
            )
            portal = web.HealthPortalServer(
                projects_root=root,
                scheduler=sched,
                bridge_caller=fake_bridge,
            )

            st_list, _h, ch_list = portal.dispatchRequest("GET", "/actionz")
            self.assertEqual(st_list, 200)
            act_ids = {a["id"] for a in json.loads(b"".join(ch_list))["actions"]}
            self.assertEqual(act_ids, {"run_health_sweep", "stage_repair_prompt"})

            stage_body = json.dumps(
                {
                    "action_id": "stage_repair_prompt",
                    "payload": {"prompt": "Repair vimeo extractor", "target": "vimeo"},
                }
            ).encode("utf-8")
            st_stage, _h2, ch_stage = portal.dispatchRequest("POST", "/actionz", body=stage_body)
            stage_doc = json.loads(b"".join(ch_stage))
            self.assertEqual(st_stage, 200)
            self.assertTrue(stage_doc["ok"])
            self.assertEqual(bridge_calls[0][0], "http://127.0.0.1:8766/composer-queue")

            sweep_body = json.dumps(
                {
                    "action_id": "run_health_sweep",
                    "payload": {"projects": ["tasks"], "include_canaries": False},
                }
            ).encode("utf-8")
            st_sw, _h3, ch_sw = portal.dispatchRequest("POST", "/actionz", body=sweep_body)
            self.assertEqual(st_sw, 200)
            self.assertTrue(json.loads(b"".join(ch_sw))["ok"])

    def test_createHttpServer(self) -> None:
        """Instantiates ThreadingHTTPServer without binding a live port."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            portal = web.HealthPortalServer(projects_root=root)
            srv = portal.createHttpServer(port=7707, bind_and_activate=False)
            self.assertEqual(srv.server_address, ("127.0.0.1", 7707))
            srv.server_close()

    def test_flow_oo_granularity(self) -> None:
        """Verifies HealthPortalServer satisfies OoGranularityVerifier."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "web" / "HealthPortalServer.py"
        )
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
