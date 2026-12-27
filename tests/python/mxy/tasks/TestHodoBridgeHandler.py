"""Unit tests for mxy.tasks.HodoBridgeHandler v1.9.0 [PATCH], #Symbol [READ], reconcile, & gates."""

import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECT_ROOT.parent / "core" / "lib" / "python"
for _lib_p in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib_p.is_dir() and str(_lib_p) not in sys.path:
        sys.path.insert(0, str(_lib_p))

from mxy.tasks.AtomicFileStager import AtomicFileStager  # noqa: E402
from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceTreeScanner import WorkspaceTreeScanner  # noqa: E402


class TestHodoBridgeHandler(unittest.TestCase):
    """Verifies v1.9.0 HTTP endpoints, [PATCH] gates, #Symbol /read-files, & /reconcile-sprint."""

    _RUNNER_SRC_CACHE: str = ""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.dl_dir = self.root / "_downloads"
        self.dl_dir.mkdir(parents=True, exist_ok=True)
        for proj in ("hcip", "hays", "tasks", "mail"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        if not self._RUNNER_SRC_CACHE:
            type(self)._RUNNER_SRC_CACHE = (PROJECT_ROOT / "bin" / "run_tests.py").read_text(encoding="utf-8")
        (self.root / "tasks" / "bin" / "run_tests.py").write_text(self._RUNNER_SRC_CACHE, encoding="utf-8")
        for rel, body in (
            ("Makefile", "# Root Makefile\n"),
            ("tasks/Makefile", "# Todo Makefile\n"),
            ("AGENTS.md", "# Root MetaClaw AGENTS\n"),
            ("tasks/docs/AGENTS.md", "# Todo Project AGENTS\n"),
            ("hcip/data/hcip_llm_v11.md", "# HCIP v11 [D250]\n"),
            ("tasks/tasks_bundle.txt", "# Slim bundle\n"),
        ):
            (self.root / rel).write_text(body, encoding="utf-8")
        rfq_dir = self.root / "hays" / "data" / "mail"
        rfq_dir.mkdir(parents=True, exist_ok=True)
        (rfq_dir / "rfq_config.json").write_text('{"project_slug": "hays", "currency": "CAD"}\n', encoding="utf-8")
        (rfq_dir / "PENDING_DRAFT_PROMPT.md").write_text("# Hays75 Pending Prompt\n", encoding="utf-8")
        (rfq_dir / "VENDOR_QUOTES_VS_BOM.md").write_text("# Hays75 Quotes\n", encoding="utf-8")
        test_pkg = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        test_pkg.mkdir(parents=True, exist_ok=True)
        (test_pkg / "__init__.py").write_text("", encoding="utf-8")
        (test_pkg / "TestSample.py").write_text(
            "import unittest\nclass TestSample(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(2 * 3, 6)\n",
            encoding="utf-8",
        )
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()
        self.server = HodoBridgeHandler.create_server(
            self.paths, host="127.0.0.1", port=0, verbose=True, downloads_dir=self.dl_dir,
        )
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _request(
        self,
        method: str,
        route: str,
        body: dict | None = None,
        origin: str = "https://gemini.google.com",
        client_hdr: str = "gemx-v1",
    ) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        if client_hdr:
            headers["X-WMC-Hodo-Client"] = client_hdr
        req = urllib.request.Request(
            self.base_url + route, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_ping_duplicate_governance_indexing_pack_manifests_and_guards(self) -> None:
        pack_out = self.dl_dir / "unified_handoff_pack.txt"
        WorkspaceTreeScanner.pack_files(self.root, ["AGENTS.md", "tasks/docs/AGENTS.md", "Makefile"], pack_out)
        (self.dl_dir / "private_shopping_note.txt").write_text("Do not index non-MetaClaw files\n", encoding="utf-8")
        code, ping = self._request("GET", "/ping")
        self.assertEqual(code, 200)
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["version"], HodoBridgeHandler.BRIDGE_VERSION)
        self.assertEqual(ping["active_version"], 11)
        self.assertTrue(ping["verbose"])
        self.assertGreater(ping["started_at_ns"], 0)
        bad_code, _ = self._request("GET", "/ping", origin="https://evil.example.com")
        self.assertEqual(bad_code, 403)
        no_csrf_code, _ = self._request("POST", "/read-file", body={"rel_path": "tasks/tasks_bundle.txt"}, client_hdr="")
        self.assertEqual(no_csrf_code, 403)
        HodoBridgeHandler.ensure_fresh_project_bundles(self.paths)
        code_wf, wf = self._request("GET", "/workspace-files")
        self.assertEqual(code_wf, 200)
        by_rel = {f["rel_path"]: f for f in wf["files"] if f.get("rel_path")}
        ext_packs = [f for f in wf["files"] if f.get("external_only")]
        self.assertIn("AGENTS.md", by_rel)
        self.assertIn("WORKSPACE_INVENTORY.md", by_rel)
        self.assertIn("tasks/docs/INVENTORY.md", by_rel)
        self.assertIn("tasks/docs/AGENTS.md", by_rel)
        self.assertNotEqual(by_rel["AGENTS.md"]["sha256_12"], by_rel["tasks/docs/AGENTS.md"]["sha256_12"])
        self.assertIn("Makefile", by_rel)
        self.assertIn("tasks/Makefile", by_rel)
        self.assertNotEqual(by_rel["Makefile"]["sha256_12"], by_rel["tasks/Makefile"]["sha256_12"])
        self.assertIn("hcip/hcip_data.txt", by_rel)
        self.assertIn("hays/hays_data.txt", by_rel)
        self.assertIn("hays/data/mail/PENDING_DRAFT_PROMPT.md", by_rel)
        self.assertIn("hays/data/mail/VENDOR_QUOTES_VS_BOM.md", by_rel)
        self.assertIn("hays/data/mail/rfq_config.json", by_rel)
        self.assertTrue(by_rel["tasks/tasks_bundle_all.txt"].get("manifest_files"))
        self.assertEqual(len(ext_packs), 1)
        self.assertEqual(ext_packs[0]["name"], "unified_handoff_pack.txt")
        self.assertIsNone(ext_packs[0]["rel_path"])
        self.assertGreater(ext_packs[0]["bytes"], 200)
        ext_man_rels = [m["rel_path"] for m in ext_packs[0]["manifest_files"]]
        self.assertEqual(ext_man_rels, ["AGENTS.md", "tasks/docs/AGENTS.md", "Makefile"])
        c_ag, r_ag = self._request("POST", "/read-file", body={"rel_path": "AGENTS.md"})
        self.assertEqual(c_ag, 200)
        self.assertIn("Root MetaClaw AGENTS", r_ag["content"])
        self.assertEqual(r_ag["sha256_12"], by_rel["AGENTS.md"]["sha256_12"])
        code_esc, _ = self._request("POST", "/read-file", body={"rel_path": "../escape.txt"})
        self.assertEqual(code_esc, 400)

    def test_do_GET_started_at_ns_and_self_check(self) -> None:
        """Verifies RLIMIT_NOFILE, --self-check, started_at_ns, and 5s ingest grace."""
        import importlib.util
        from mxy.tasks.DaemonCodeWatchdog import DaemonCodeWatchdog
        from mxy.tasks.DaemonLogRotator import DaemonLogRotator
        cli_p = Path(__file__).resolve().parents[4] / "bin" / "chatx_bridge.py"
        spec = importlib.util.spec_from_file_location("gemx_bridge_selfcheck_mod", cli_p)
        assert spec is not None and spec.loader is not None
        cli_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli_mod)
        calls = []
        class _FakeRes:
            RLIMIT_NOFILE, RLIM_INFINITY, cur = 8, (1 << 63) - 1, (256, 65536)
            @classmethod
            def getrlimit(cls, _r: int) -> tuple:
                return cls.cur
            @classmethod
            def setrlimit(cls, _r: int, lim: tuple) -> None:
                calls.append(lim)
                cls.cur = lim
        self.assertEqual(cli_mod.raise_nofile_limit(24576, res_mod=_FakeRes), (24576, 65536))
        _FakeRes.cur = (256, 4096)
        self.assertEqual(cli_mod.raise_nofile_limit(24576, res_mod=_FakeRes), (4096, 4096))
        _FakeRes.cur = (32768, 65536)
        self.assertEqual(cli_mod.raise_nofile_limit(24576, res_mod=_FakeRes), (32768, 65536))
        self.assertEqual(calls, [(24576, 65536), (4096, 4096)])
        out_buf, err_buf = io.StringIO(), io.StringIO()
        t0 = time.monotonic()
        rc = cli_mod.main(["--projects-root", str(self.root), "--self-check"], stdout=out_buf, stderr=err_buf)
        self.assertLess((time.monotonic() - t0) * 1000.0, 250.0)
        self.assertEqual(rc, 0, err_buf.getvalue())
        sc_data = json.loads(out_buf.getvalue())
        self.assertTrue(sc_data["ok"] and sc_data["started_at_ns"] > 0 and sc_data["elapsed_ms"] < 250.0)
        watched_py = self.root / "tasks" / "lib" / "CanaryTarget.py"
        watched_py.parent.mkdir(parents=True, exist_ok=True)
        watched_py.write_text("X = 1\n", encoding="utf-8")
        dog = DaemonCodeWatchdog([watched_py], debounce_sec=0.0, self_check_fn=lambda: (False, "SyntaxError in CanaryTarget.py"))
        watched_py.write_text("X = 2\n", encoding="utf-8")
        os.utime(watched_py, ns=(watched_py.stat().st_atime_ns, watched_py.stat().st_mtime_ns + 20_000_000))
        self.assertFalse(dog.pollOnce())
        HodoBridgeHandler._CODE_WATCHDOG = dog
        try:
            c_st, st_body = self._request("GET", "/status")
            self.assertEqual(c_st, 200)
            self.assertEqual(st_body["started_at_ns"], HodoBridgeHandler.STARTED_AT_NS)
            self.assertEqual(st_body["watchdog"]["reload_blocked_reason"], "SyntaxError in CanaryTarget.py")
            self.assertIn("deferred_in_flight", st_body["watchdog"])
            self.assertEqual(st_body["in_flight"]["active_count"], 0)
            HodoBridgeHandler.execute_ingest(self.paths, "[TODO]\n- [ ] Grace stamp\n[/TODO]")
            t_ing = float(HodoBridgeHandler.last_ingest_mono or 0.0)
            self.assertGreater(t_ing, 0.0)
            self.assertFalse(DaemonLogRotator.isBridgeIdle(HodoBridgeHandler, 0, 5.0, lambda: t_ing + 2.0))
            self.assertTrue(DaemonLogRotator.isBridgeIdle(HodoBridgeHandler, 0, 5.0, lambda: t_ing + 5.1))
            HodoBridgeHandler.execute_apply_quarantine(self.paths)
            self.assertGreaterEqual(float(HodoBridgeHandler.last_ingest_mono or 0.0), t_ing)
        finally:
            HodoBridgeHandler._CODE_WATCHDOG = None
            HodoBridgeHandler.last_ingest_mono = None
            HodoBridgeHandler._BRIDGE_RUNTIME_BOX["last_ingest_mono"] = None

    def test_inventory_generation_and_non_looping_bundle_staleness_guard(self) -> None:
        from mxy.tasks.BridgeConcurrencyCoordinator import BridgeConcurrencyCoordinator

        todo_inv, ws_inv = self.root / "tasks" / "docs" / "INVENTORY.md", self.root / "WORKSPACE_INVENTORY.md"
        slim_bundle, all_bundle = self.root / "tasks" / "tasks_bundle.txt", self.root / "tasks" / "tasks_bundle_all.txt"
        c_wf1, _ = self._request("GET", "/workspace-files")
        self.assertEqual(c_wf1, 200)
        self.assertFalse(todo_inv.exists())
        self.assertIn("tasks", HodoBridgeHandler.ensure_fresh_project_bundles(self.paths))
        self.assertTrue(todo_inv.is_file() and ws_inv.is_file())
        future_ts = time.time() + 60.0
        os.utime(todo_inv, (future_ts, future_ts))
        os.utime(ws_inv, (future_ts, future_ts))
        slim_mtime_before, all_mtime_before = slim_bundle.stat().st_mtime_ns, all_bundle.stat().st_mtime_ns
        self.assertEqual(HodoBridgeHandler.ensure_fresh_project_bundles(self.paths), [])
        self.assertEqual(slim_bundle.stat().st_mtime_ns, slim_mtime_before)
        self.assertEqual(all_bundle.stat().st_mtime_ns, all_mtime_before)
        c_wf2, _ = self._request("GET", "/workspace-files")
        self.assertEqual(c_wf2, 200)
        BridgeConcurrencyCoordinator.wait_workspace_refresh(HodoBridgeHandler, timeout_sec=2.0)
        self.assertEqual(slim_bundle.stat().st_mtime_ns, slim_mtime_before)
        self.assertEqual(all_bundle.stat().st_mtime_ns, all_mtime_before)
        c_rf, _ = self._request("POST", "/read-file", body={"rel_path": "tasks/tasks_bundle_all.txt"})
        self.assertEqual(c_rf, 200)
        self.assertEqual(all_bundle.stat().st_mtime_ns, all_mtime_before)
        ingest_new = (
            "`````text\n[FILE:tasks/lib/python/mxy/tasks/InvSyncedMod.py]\n"
            "class InvSyncedMod:\n    def ok(self) -> bool:\n        return True\n"
            "[/FILE:tasks/lib/python/mxy/tasks/InvSyncedMod.py]\n`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_ing, r_ing = self._request("POST", "/ingest", body={"raw_text": ingest_new})
        self.assertEqual(c_ing, 200)
        self.assertTrue(r_ing["ok"] and r_ing["timings_ms"]["bundle_ms"] == 0)
        self.assertIn("InvSyncedMod.py", todo_inv.read_text(encoding="utf-8"))
        self.assertIn("InvSyncedMod.py", ws_inv.read_text(encoding="utf-8"))
        self.assertEqual(all_bundle.stat().st_mtime_ns, all_mtime_before)
        self.assertEqual(HodoBridgeHandler.ensure_fresh_project_bundles(self.paths), ["tasks"])
        bundle_mtime_after_lazy = all_bundle.stat().st_mtime_ns
        self.assertGreater(bundle_mtime_after_lazy, all_mtime_before)
        self.assertEqual(HodoBridgeHandler.ensure_fresh_project_bundles(self.paths), [])
        self.assertEqual(all_bundle.stat().st_mtime_ns, bundle_mtime_after_lazy)

    def test_read_files_endpoint_redaction_missing_files_caps_and_traversal_guards(
        self,
    ) -> None:
        raw_secret = " ".join(["abcd", "efgh", "ijkl", "mnop"])
        secret_file = self.root / "hcip" / "data" / "read_secret_env.txt"
        secret_file.write_text(
            f"GMAIL_APP_PASSWORD='{raw_secret}'\nPUBLIC_FLAG=enabled\n",
            encoding="utf-8",
        )

        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            c_ok, r_ok = self._request(
                "POST",
                "/read-files",
                body={
                    "files": [
                        "./AGENTS.md",
                        "hcip/data/read_secret_env.txt",
                        "tasks/lib/python/mxy/tasks/DoesNotExistYet.py",
                    ]
                },
            )
        self.assertEqual(c_ok, 200)
        self.assertTrue(r_ok["ok"])
        self.assertEqual(
            r_ok["requested_files"],
            [
                "AGENTS.md",
                "hcip/data/read_secret_env.txt",
                "tasks/lib/python/mxy/tasks/DoesNotExistYet.py",
            ],
        )
        self.assertEqual(
            r_ok["missing_files"], ["tasks/lib/python/mxy/tasks/DoesNotExistYet.py"]
        )
        files_by_rel = {item["rel_path"]: item for item in r_ok["files"]}
        self.assertTrue(files_by_rel["AGENTS.md"]["exists"])
        self.assertIn("Root MetaClaw AGENTS", files_by_rel["AGENTS.md"]["content"])
        self.assertTrue(files_by_rel["hcip/data/read_secret_env.txt"]["exists"])
        self.assertIn(
            "PUBLIC_FLAG=enabled",
            files_by_rel["hcip/data/read_secret_env.txt"]["content"],
        )
        self.assertNotIn(
            raw_secret,
            files_by_rel["hcip/data/read_secret_env.txt"]["content"],
        )
        self.assertFalse(
            files_by_rel["tasks/lib/python/mxy/tasks/DoesNotExistYet.py"]["exists"]
        )
        self.assertIn("MISSING (not found on disk)", r_ok["formatted_reply"])
        self.assertNotIn(raw_secret, r_ok["formatted_reply"])

        with contextlib.redirect_stdout(io.StringIO()):
            c_raw, r_raw = self._request(
                "POST",
                "/read-files",
                body={"raw_text": "`````text\n[READ]\n- Makefile\n[/READ]\n`````"},
            )
        self.assertEqual(c_raw, 200)
        self.assertEqual(r_raw["requested_files"], ["Makefile"])
        self.assertIn("# Root Makefile", r_raw["files"][0]["content"])

        too_many = [f"tasks/lib/mod_{idx}.py" for idx in range(25)]
        c_cap, r_cap = self._request("POST", "/read-files", body={"files": too_many})
        self.assertEqual(c_cap, 400)
        self.assertFalse(r_cap["ok"])
        self.assertIn("24", r_cap["error"])

        c_esc, r_esc = self._request(
            "POST", "/read-files", body={"files": ["../outside_secret.txt"]}
        )
        self.assertEqual(c_esc, 400)
        self.assertFalse(r_esc["ok"])

        bin_pdf = self.root / "hcip" / "data" / "diagram.pdf"
        bin_pdf.write_bytes(b"%PDF-1.4\n\x00\x01\x02\n")
        c_bin, r_bin = self._request(
            "POST", "/read-files", body={"files": ["hcip/data/diagram.pdf"]}
        )
        self.assertEqual(c_bin, 400)
        self.assertFalse(r_bin["ok"])

    def test_read_files_symbol_slice_py_js_redaction_missing_symbols_and_guards(
        self,
    ) -> None:
        ticks5 = "\x60" * 5
        raw_secret = " ".join(["wxyz", "mnop", "qrst", "uvwx"])
        py_rel = "tasks/lib/python/mxy/tasks/SliceDemo.py"
        py_abs = self.root / py_rel
        py_abs.parent.mkdir(parents=True, exist_ok=True)
        py_src = (
            '"""Large module header skipped when reading a single method."""\n'
            + ("# filler line\n" * 40)
            + "class SliceDemo:\n"
            + "    def untouched(self) -> int:\n"
            + "        return 0\n\n"
            + "    @staticmethod\n"
            + "    def compute_token() -> str:\n"
            + f'        cfg = "GMAIL_APP_PASSWORD=\'{raw_secret}\'"\n'
            + "        return cfg\n"
        )
        py_abs.write_text(py_src, encoding="utf-8")

        js_rel = "chatx/lib/javascript/mxy/chatx/SliceView.js"
        js_abs = self.root / js_rel
        js_abs.parent.mkdir(parents=True, exist_ok=True)
        js_src = (
            "// Leading module preamble\n"
            + ("// filler comment\n" * 30)
            + "export class SliceView {\n"
            + "  constructor() {\n"
            + "    this.ready = true;\n"
            + "  }\n\n"
            + "  /** Renders compact badge text. */\n"
            + "  render(label) {\n"
            + "    return String(label);\n"
            + "  }\n"
            + "}\n"
        )
        js_abs.write_text(js_src, encoding="utf-8")

        md_rel = "tasks/docs/SLICE_SPEC.md"
        md_abs = self.root / md_rel
        md_abs.parent.mkdir(parents=True, exist_ok=True)
        md_abs.write_text(
            "# Slice Spec\n\nSpec preamble.\n\n## 1. Architecture\n\n### 1.1 Storage\n\nCAS details.\n",
            encoding="utf-8",
        )
        txt_rel = "tasks/docs/PLAIN_NOTES.txt"
        (self.root / txt_rel).write_text("Plain text.\n", encoding="utf-8")

        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            c_sl, r_sl = self._request(
                "POST",
                "/read-files",
                body={
                    "files": [
                        f"./{py_rel}#SliceDemo.compute_token",
                        f"{js_rel}#SliceView.render",
                        f"{md_rel}#Slice Spec >> 1. Architecture >> 1.1 Storage",
                        f"{md_rel}#Slice Spec >> #preamble",
                        f"{py_rel}#SliceDemo.missing_method",
                    ]
                },
            )
        self.assertEqual(c_sl, 200)
        self.assertTrue(r_sl["ok"])
        self.assertEqual(
            r_sl["requested_files"],
            [
                f"{py_rel}#SliceDemo.compute_token",
                f"{js_rel}#SliceView.render",
                f"{md_rel}#Slice Spec >> 1. Architecture >> 1.1 Storage",
                f"{md_rel}#Slice Spec >> #preamble",
                f"{py_rel}#SliceDemo.missing_method",
            ],
        )
        self.assertEqual(r_sl["missing_files"], [])
        self.assertEqual(
            r_sl["missing_symbols"], [f"{py_rel}#SliceDemo.missing_method"]
        )

        by_spec = {item["requested_spec"]: item for item in r_sl["files"]}
        py_entry = by_spec[f"{py_rel}#SliceDemo.compute_token"]
        self.assertTrue(py_entry["exists"])
        self.assertTrue(py_entry["symbol_found"])
        self.assertEqual(py_entry["symbol"], "SliceDemo.compute_token")
        self.assertEqual(py_entry["start_line"], 46)
        self.assertEqual(py_entry["end_line"], 49)
        self.assertTrue(py_entry["content"].lstrip().startswith("@staticmethod"))
        self.assertNotIn(raw_secret, py_entry["content"])
        self.assertNotIn(raw_secret, r_sl["formatted_reply"])
        self.assertLess(py_entry["bytes"], len(py_src.encode("utf-8")) // 2)

        js_entry = by_spec[f"{js_rel}#SliceView.render"]
        self.assertTrue(js_entry["symbol_found"])
        self.assertEqual(js_entry["start_line"], 37)
        self.assertEqual(js_entry["end_line"], 40)
        self.assertIn("/** Renders compact badge text. */", js_entry["content"])

        md_entry = by_spec[f"{md_rel}#Slice Spec >> 1. Architecture >> 1.1 Storage"]
        self.assertTrue(md_entry["symbol_found"])
        self.assertEqual(md_entry["content"], "### 1.1 Storage\n\nCAS details.\n")

        md_pre = by_spec[f"{md_rel}#Slice Spec >> #preamble"]
        self.assertTrue(md_pre["symbol_found"])
        self.assertEqual(md_pre["content"], "Spec preamble.\n")

        miss_entry = by_spec[f"{py_rel}#SliceDemo.missing_method"]
        self.assertTrue(miss_entry["exists"])
        self.assertFalse(miss_entry["symbol_found"])
        self.assertIn("SYMBOL NOT FOUND", r_sl["formatted_reply"])

        with contextlib.redirect_stdout(io.StringIO()):
            c_rt, r_rt = self._request(
                "POST",
                "/read-files",
                body={
                    "raw_text": (
                        f"{ticks5}text\n[READ]\n"
                        f"- `{js_rel}#SliceView.render`\n"
                        f"[/READ]\n{ticks5}"
                    )
                },
            )
        self.assertEqual(c_rt, 200)
        self.assertEqual(r_rt["requested_files"], [f"{js_rel}#SliceView.render"])
        self.assertEqual(r_rt["files"][0]["start_line"], 37)

        for bad_spec in (
            f"{txt_rel}#SectionOne",
            f"{md_rel}##preamble",
            "hays/data/mail/rfq_config.json#currency",
            "../outside.py#leak",
            f"{py_rel}#bad..sym",
        ):
            c_bad, r_bad = self._request("POST", "/read-files", body={"files": [bad_spec]})
            self.assertEqual(c_bad, 400)
            self.assertFalse(r_bad["ok"])

    def test_status_pending_sprint_launch_atomic_concurrent_claim_and_complete_sprint(
        self,
    ) -> None:
        ticks5 = "\x60" * 5
        live_ver = HodoBridgeHandler.BRIDGE_VERSION
        c_st0, r_st0 = self._request("GET", "/status")
        self.assertEqual(c_st0, 200)
        self.assertEqual(r_st0["running_bridge_version"], live_ver)
        self.assertIn("disk_bridge_version", r_st0)
        self.assertIn("disk_gemx_version", r_st0)
        self.assertIsNone(r_st0["pending_sprint_launch"])

        disk_handler = self.root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
        disk_handler.parent.mkdir(parents=True, exist_ok=True)
        disk_handler.write_text(
            f'class HodoBridgeHandler:\n    BRIDGE_VERSION = "{live_ver}"\n',
            encoding="utf-8",
        )
        disk_gemx = self.root / "chatx/manifest.json"
        disk_gemx.parent.mkdir(parents=True, exist_ok=True)
        disk_gemx.write_text('{"manifest_version": 3, "version": "1.12.5"}\n', encoding="utf-8")

        c_st_ver, r_st_ver = self._request("GET", "/status")
        self.assertEqual(c_st_ver, 200)
        self.assertEqual(r_st_ver["running_bridge_version"], live_ver)
        self.assertEqual(r_st_ver["disk_bridge_version"], live_ver)
        self.assertEqual(r_st_ver["disk_gemx_version"], "1.12.5")

        seed_payload = {
            "sprint_id": "sprint-race-test",
            "title": "Concurrent Claim Sprint",
            "target_projects": ["tasks", "hcip"],
            "objective": "Verify atomic claim across 8 racing threads.",
            "manual_actions": ["Reload unpacked GemX extension"],
        }
        with contextlib.redirect_stdout(io.StringIO()):
            c_seed, r_seed = self._request(
                "POST",
                "/ingest",
                body={
                    "raw_text": f"{ticks5}text\n[SPRINT]\n{json.dumps(seed_payload)}\n[/SPRINT]\n{ticks5}"
                },
            )
        self.assertEqual(c_seed, 200)
        self.assertEqual(len(r_seed["sprint_seeds"]), 1)

        c_st1, r_st1 = self._request("GET", "/status")
        self.assertEqual(c_st1, 200)
        pending_meta = r_st1["pending_sprint_launch"]
        self.assertIsNotNone(pending_meta)
        self.assertEqual(pending_meta["sprint_id"], "sprint-race-test")
        self.assertEqual(pending_meta["kind"], "seed")
        launch_id = pending_meta["launch_id"]

        c_mismatch, r_mismatch = self._request(
            "POST",
            "/claim-sprint-launch",
            body={"launch_id": "launch-wrong-id"},
        )
        self.assertEqual(c_mismatch, 200)
        self.assertFalse(r_mismatch["claimed"])
        self.assertTrue(self.paths.pending_sprint_launch_path.is_file())

        num_threads = 8
        barrier = threading.Barrier(num_threads)
        results: list[tuple[int, dict]] = []
        res_lock = threading.Lock()

        def claim_worker() -> None:
            barrier.wait(timeout=10)
            code_w, resp_w = self._request(
                "POST",
                "/claim-sprint-launch",
                body={"launch_id": launch_id},
            )
            with res_lock:
                results.append((code_w, resp_w))

        with contextlib.redirect_stdout(io.StringIO()):
            workers = [threading.Thread(target=claim_worker) for _ in range(num_threads)]
            for w in workers:
                w.start()
            for w in workers:
                w.join(timeout=15)

        self.assertEqual(len(results), num_threads)
        for status_code, _resp in results:
            self.assertEqual(status_code, 200)

        winners = [resp for _code, resp in results if resp.get("claimed") is True]
        losers = [resp for _code, resp in results if resp.get("claimed") is False]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(losers), num_threads - 1)
        self.assertEqual(winners[0]["launch"]["launch_id"], launch_id)
        self.assertEqual(
            winners[0]["launch"]["payload"]["sprint_id"], "sprint-race-test"
        )

        c_st2, r_st2 = self._request("GET", "/status")
        self.assertEqual(c_st2, 200)
        self.assertIsNone(r_st2["pending_sprint_launch"])

        with contextlib.redirect_stdout(io.StringIO()):
            c_comp, r_comp = self._request(
                "POST",
                "/complete-sprint",
                body={
                    "sprint_id": "sprint-race-test",
                    "title": "Concurrent Claim Sprint",
                    "completed_batches": ["1", "2"],
                    "manual_actions": [
                        {
                            "title": "Restart hodo-serve daemon",
                            "command": "python3 tasks/bin/sync_todos.py --serve -v",
                            "note": f"Loads v{live_ver} endpoints.",
                        },
                        "Reload unpacked GemX extension in chrome://extensions",
                    ],
                },
            )
        self.assertEqual(c_comp, 200)
        self.assertTrue(r_comp["ok"])
        self.assertEqual(r_comp["rel_path"], "tasks/data/LAST_SPRINT_ACTIONS.md")
        self.assertEqual(r_comp["action_count"], 2)
        self.assertTrue(self.paths.last_sprint_actions_path.is_file())
        actions_md = self.paths.last_sprint_actions_path.read_text(encoding="utf-8")
        self.assertIn("Restart hodo-serve daemon", actions_md)
        self.assertIn("python3 tasks/bin/sync_todos.py --serve -v", actions_md)

        c_wf, r_wf = self._request("GET", "/workspace-files")
        self.assertEqual(c_wf, 200)
        wf_rels = {f["rel_path"] for f in r_wf["files"] if f.get("rel_path")}
        self.assertIn("tasks/data/LAST_SPRINT_ACTIONS.md", wf_rels)
        self.assertIn("WORKSPACE_INVENTORY.md", wf_rels)

    def test_archive_chat_turn_routes_workspace_listing_and_chat_pack_shorthand(self) -> None:
        import inspect
        import re as _re
        from mxy.tasks.RuntimeVersionInspector import RuntimeVersionInspector

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "qs" / sub).mkdir(parents=True, exist_ok=True)

        c_ac, r_ac = self._request(
            "POST",
            "/archive-chat",
            body={
                "chat_id": "bridge_chat_01",
                "title": "Bridge Harvested Session",
                "account_email": "wade@hq.example.com",
                "capture_source": "gemx_harvest",
                "turns": [
                    {
                        "turn_index": 1,
                        "prompt_markdown": "[HIGH]\nAnalyze architecture",
                        "thinking_markdown": "- Evaluate boundaries",
                        "thought_duration_sec": 6.4,
                        "response_markdown": "\x60\x60\x60js\nexport const READY = 1;\n\x60\x60\x60",
                        "attachments": [{"filename": "seed_bundle.txt", "approx_bytes": 524288}],
                    }
                ],
            },
        )
        self.assertEqual(c_ac, 200)
        self.assertEqual(r_ac["shorthand"], "@chat:bridge_chat_01")

        c_at, r_at = self._request(
            "POST",
            "/archive-turn",
            body={
                "chat_id": "bridge_chat_01",
                "account_email": "wade@hq.example.com",
                "turn_index": 2,
                "prompt_markdown": "[MED]\nFollowup turn",
                "response_markdown": "Settled turn 2 response.",
            },
        )
        self.assertEqual(c_at, 200)
        self.assertEqual(r_at["turn_count"], 2)

        c_wf, r_wf = self._request("GET", "/workspace-files")
        self.assertEqual(c_wf, 200)
        chat_files = [f for f in r_wf["files"] if f.get("category") == "chat_archive"]
        self.assertEqual(len(chat_files), 1)
        self.assertEqual(chat_files[0]["shorthand"], "@chat:bridge_chat_01")
        self.assertEqual(chat_files[0]["turn_count"], 2)

        with contextlib.redirect_stdout(io.StringIO()):
            c_pk, r_pk = self._request(
                "POST",
                "/pack",
                body={"files": ["@chat:bridge_chat_01"], "mode": "individual"},
            )
            c_lat, r_lat = self._request(
                "POST",
                "/pack",
                body={"files": ["@chat:latest"], "mode": "individual"},
            )
        self.assertEqual(c_pk, 200)
        self.assertEqual(c_lat, 200)
        self.assertEqual(r_pk["resolved_files"], ["qs/data/bundles/chat_bridge_chat_01_digest.md"])
        self.assertEqual(r_lat["resolved_files"], ["qs/data/bundles/chat_bridge_chat_01_digest.md"])
        spec_body = r_pk["file_specs"][0]["content"]
        self.assertIn("# GEMINI COLLABORATION DIGEST — \x60PROSE\x60", spec_body)
        self.assertNotIn("**Thinking (Gemini", spec_body)
        self.assertIn("- **Turn Files:** seed_bundle.txt (512.0 KB)", spec_body)
        self.assertNotIn("\x60seed_bundle.txt\x60", spec_body)
        self.assertIn("export const READY = 1;", spec_body)

        handler_src = Path(inspect.getsourcefile(HodoBridgeHandler) or "").read_text(encoding="utf-8")
        ver_defs = _re.findall(r"^\s*BRIDGE_VERSION\s*=\s*['\"]([^'\"]+)['\"]", handler_src, _re.MULTILINE)
        self.assertEqual(ver_defs, [HodoBridgeHandler.BRIDGE_VERSION])
        self.assertEqual(
            RuntimeVersionInspector.extract_bridge_version_from_source(handler_src),
            HodoBridgeHandler.BRIDGE_VERSION,
        )

    def test_count_tokens_endpoint_and_v1_13_2_version_lock(self) -> None:
        """Verifies dynamic BRIDGE_VERSION semver and live HTTP POST /count-tokens."""
        self.assertRegex(HodoBridgeHandler.BRIDGE_VERSION, r"^\d+\.\d+\.\d+$")
        st_ping, ping_pay = self._request("GET", "/ping")
        self.assertEqual(st_ping, 200)
        self.assertEqual(ping_pay["version"], HodoBridgeHandler.BRIDGE_VERSION)

        st_ct, ct_pay = self._request(
            "POST",
            "/count-tokens",
            body={
                "prompt_markdown": "Measure Harvest tokens",
                "thinking_markdown": "Step 1 check singleton",
                "response_markdown": "All counts stamped.",
            },
        )
        self.assertEqual(st_ct, 200)
        self.assertTrue(ct_pay["ok"])
        self.assertEqual(
            ct_pay["total_tokens"],
            ct_pay["prompt_tokens"] + ct_pay["thinking_tokens"] + ct_pay["response_tokens"],
        )
        self.assertIn("token_count_source", ct_pay)

    def test_BRIDGE_VERSION_lockstep_manifest(self) -> None:
        """Verify independent intra-project SemVer parity for todo and gemx."""
        from mxy.tasks.ProjectSemverBumper import ProjectSemverBumper

        bumper = ProjectSemverBumper(PROJECT_ROOT.parent)
        res = bumper.checkWorkspaceParity(projects=["tasks", "chatx"])
        self.assertTrue(res["ok"], msg=str(res))
        self.assertEqual(res["projects"]["tasks"]["version"], HodoBridgeHandler.BRIDGE_VERSION)
        self.assertRegex(str(res["projects"]["chatx"]["version"]), r"^\d+\.\d+\.\d+$")

    def test_open_in_emacs_and_append_routes(self) -> None:
        """Verifies live POST /open-in-emacs containment and POST /ingest [APPEND:...] dedup."""
        ticks5 = "\x60" * 5
        q_err = self.paths.todo_engine_data_dir / ".quarantine" / "gemx_61" / "ERRORS.txt"
        q_err.parent.mkdir(parents=True, exist_ok=True)
        q_err.write_text("Syntax error on line 12\n", encoding="utf-8")

        with contextlib.redirect_stdout(io.StringIO()):
            st_em, pay_em = self._request(
                "POST",
                "/open-in-emacs",
                body={"line": 12, "session_id": "gemx:61", "tab_id": 61},
            )
            st_esc, pay_esc = self._request(
                "POST",
                "/open-in-emacs",
                body={"rel_path": "../escape.py"},
            )
            st_ev, pay_ev = self._request(
                "POST",
                "/open-in-emacs",
                body={"rel_path": "AGENTS.md", "eval": "(kill-emacs)"},
            )
        self.assertEqual(st_em, 200)
        self.assertTrue(pay_em["ok"])
        self.assertEqual(pay_em["abs_path"], str(q_err.resolve()))
        self.assertEqual(pay_em["line"], 12)
        self.assertEqual(st_esc, 400)
        self.assertFalse(pay_esc["ok"])
        self.assertEqual(st_ev, 400)
        self.assertFalse(pay_ev["ok"])

        app_cap = (
            f"{ticks5}text\n"
            "[APPEND:tasks/docs/AGENTS.md]\n"
            "## Appended Operational Note\n\n"
            "- Verified lock-safe append for Wade Holst.\n"
            "[/APPEND:tasks/docs/AGENTS.md]\n"
            f"{ticks5}\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            st_a1, pay_a1 = self._request("POST", "/ingest", body={"raw_text": app_cap})
            st_a2, pay_a2 = self._request("POST", "/ingest", body={"raw_text": app_cap})
            st_py, pay_py = self._request(
                "POST",
                "/ingest",
                body={"raw_text": f"{ticks5}text\n[APPEND:tasks/lib/a.py]\nx = 1\n[/APPEND:tasks/lib/a.py]\n{ticks5}"},
            )
        self.assertEqual(st_a1, 200)
        self.assertEqual(pay_a1["counts"]["APPEND"], 1)
        self.assertIn("tasks/docs/AGENTS.md", pay_a1["written_files"])
        self.assertEqual(st_a2, 200)
        self.assertEqual(pay_a2["counts"]["APPEND"], 0)
        self.assertEqual(st_py, 400)
        self.assertIn("[PATCH:tasks/lib/a.py]", pay_py["error"])

    def test_batch_preflight_route(self) -> None:
        large_rel = "tasks/lib/python/mxy/tasks/PreflightLargeMod.py"
        large_abs = self.root / large_rel
        large_abs.parent.mkdir(parents=True, exist_ok=True)
        large_abs.write_text(
            ("# padding line for >= 12 KB surgical PATCH mode check\n" * 260)
            + "class PreflightLargeMod:\n"
            + "    def execute(self) -> int:\n"
            + "        return 1\n",
            encoding="utf-8",
        )
        req_ok = {
            "batch_id": "B3",
            "gear": "HIGH",
            "files": [large_rel, "tasks/lib/python/mxy/tasks/NewPreflightMod.py"],
            "target_projects": ["tasks"],
        }
        st_ok, pay_ok = 0, {"elapsed_ms": 999.0}
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(4):
                st_ok, pay_ok = self._request("POST", "/batch-preflight", body=req_ok)
                if float(pay_ok.get("elapsed_ms") or 0.0) < 40.0:
                    break
            st_bad, pay_bad = self._request(
                "POST",
                "/batch-preflight",
                body={"files": ["../escape.py"]},
            )
        self.assertEqual(st_ok, 200)
        self.assertTrue(pay_ok["ok"])
        self.assertLess(pay_ok["elapsed_ms"], 40.0)
        by_rel = {f["rel_path"]: f for f in pay_ok["files"]}
        self.assertEqual(by_rel[large_rel]["mode"], "PATCH")
        self.assertTrue(by_rel[large_rel]["mandatory_patch"])
        self.assertEqual(by_rel[large_rel]["public_methods"], 1)
        self.assertEqual(by_rel["tasks/lib/python/mxy/tasks/NewPreflightMod.py"]["mode"], "FILE")
        self.assertIn("PRE-BATCH MECHANICAL CONTRACT", pay_ok["contract_markdown"])
        self.assertNotIn("`", pay_ok["contract_markdown"])
        self.assertEqual(st_bad, 400)
        self.assertFalse(pay_bad["ok"])

    def test_composer_and_exec_routes_and_clis(self) -> None:
        import subprocess as _subprocess

        sync_src = (PROJECT_ROOT / "bin" / "sync_todos.py").read_text(encoding="utf-8")
        self.assertNotIn(chr(92), sync_src)
        self.assertNotIn(chr(96), sync_src)
        self.assertNotIn("$", sync_src)

        prompt_cli = PROJECT_ROOT / "bin" / "chatx_prompt.py"
        exec_cli = PROJECT_ROOT / "bin" / "chatx_exec.py"
        elisp_file = PROJECT_ROOT.parent / "config" / "emacs" / "mxy-chatx-prompt.el"
        self.assertTrue(elisp_file.is_file())
        elisp_txt = elisp_file.read_text(encoding="utf-8")
        for req_tok in (
            "(make-sparse-keymap)",
            "mxy-chatx-prompt-map",
            '(kbd "n")',
            '(kbd "s")',
            '(kbd "g")',
            '(kbd "p")',
            '(kbd "e")',
            '(kbd "x")',
            '(kbd "h")',
            "--focus-browser",
        ):
            self.assertIn(req_tok, elisp_txt)

        buf_file = self.root / "tasks" / "data" / "emacs_scratch.md"
        buf_file.write_text(
            "@@PROMPT [HIGH] target=current files=AGENTS.md\n"
            "Verify southbound Emacs relay for Wade Holst.\n" "@@END\n\n" "@@EXEC cwd=tasks\n"
            "echo cli_span_exec_ok\n" "@@END\n", encoding="utf-8"
        )

        res_p = _subprocess.run(
            [
                sys.executable,
                str(prompt_cli),
                "--projects-root",
                str(self.root),
                "--bridge-url",
                self.base_url,
                "--buffer-file",
                str(buf_file),
                "--line",
                "2",
                "--mode",
                "send",
                "--focus-browser",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_p.returncode, 0, msg=res_p.stderr)

        with contextlib.redirect_stdout(io.StringIO()):
            c_cl, r_cl = self._request(
                "POST", "/composer-queue", body={ "action": "claim",
                "open_tabs": [{"tab_id": 55, "chat_scope": "/app/c55"}], "last_focused_tab_id": 55,
                }
            )
            self.assertEqual(c_cl, 200)
            claimed = r_cl["item"]
            self.assertIsNotNone(claimed)
            self.assertTrue(claimed["should_send"])
            self.assertTrue(claimed["focus_browser"])
            self.assertEqual(claimed["file_count"], 1)

            c_rc, r_rc = self._request(
                "POST",
                "/composer-queue",
                body={
                    "action": "receipt",
                    "item_id": claimed["item_id"],
                    "ok": True,
                    "tab_id": 55,
                    "chat_scope": "/app/c55",
                    "sent": True,
                    "focused": True,
                },
            )
            self.assertEqual(c_rc, 200)
            self.assertEqual(r_rc["item"]["status"], "DELIVERED")

            res_ex = _subprocess.run(
                [
                    sys.executable,
                    str(exec_cli),
                    "--projects-root",
                    str(self.root),
                    "--bridge-url",
                    self.base_url,
                    "--buffer-file",
                    str(buf_file),
                    "--line",
                    "6",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_ex.returncode, 0, msg=res_ex.stderr)

            c_st, r_st = self._request("GET", "/status")
            self.assertEqual(c_st, 200)
            self.assertGreaterEqual(r_st["composer_queue"]["pending_count"], 1)
            self.assertEqual(r_st["exec_queue"]["total_count"], 1)

    def test_do_post_silences_idle_queue_polls(self) -> None:
        """Suppresses banners on empty peek/claim while logging active queue ops with a..Z| tags."""
        import importlib.util
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        exec_tok = ExecQueueStore(self.paths).ensure_auth_token()

        def host_exec_post(payload: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                self.base_url + "/exec-queue",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-WMC-Hodo-Client": "hodo-emacs-cli",
                    ExecQueueStore.EXEC_TOKEN_HEADER: exec_tok,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))

        idle_buf = io.StringIO()
        with contextlib.redirect_stdout(idle_buf):
            c_cp, r_cp = self._request("POST", "/composer-queue", body={"action": "peek"})
            c_ec, r_ec = self._request("POST", "/composer-queue", body={"action": "claim", "open_tabs": []})
            c_ep1, r_ep1 = self._request("POST", "/exec-queue", body={"action": "peek"})
            c_ep2, r_ep2 = self._request("POST", "/exec-queue", body={})
        self.assertEqual((c_cp, c_ec, c_ep1, c_ep2), (200, 200, 200, 200))
        self.assertTrue(r_cp["ok"] and r_ep1["ok"] and r_ep2["ok"])
        self.assertIsNone(r_ec["item"])
        self.assertEqual(idle_buf.getvalue(), "")

        active_buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(active_buf):
                c_cap, r_cap = self._request("GET", "/capabilities")
                self.assertEqual(c_cap, 200)
                self.assertTrue(r_cap["ok"] and "platform" in r_cap and "siblings" in r_cap)

                c_enq, _ = self._request(
                    "POST", "/composer-queue",
                    body={"action": "enqueue", "prompt": "Check queue banner", "mode": "stage"},
                )
                self.assertEqual(c_enq, 200)
                c_clm, r_clm = self._request(
                    "POST", "/composer-queue",
                    body={"action": "claim", "open_tabs": [{"tab_id": 21, "chat_scope": "/app/c21"}]},
                )
                self.assertEqual(c_clm, 200)
                self.assertIsNotNone(r_clm["item"])
                c_rcp, _ = self._request(
                    "POST", "/composer-queue",
                    body={"action": "receipt", "item_id": r_clm["item"]["item_id"], "ok": True},
                )
                self.assertEqual(c_rcp, 200)
                c_lst, _ = self._request("POST", "/composer-queue", body={"action": "list"})
                self.assertEqual(c_lst, 200)
                c_bad_c, _ = self._request("POST", "/composer-queue", body={"action": "invalid_op"})
                self.assertEqual(c_bad_c, 400)

                c_ex_enq, r_ex_enq = self._request(
                    "POST", "/exec-queue",
                    body={"action": "enqueue", "command": "echo hi", "cwd": "."},
                )
                self.assertEqual(c_ex_enq, 200)
                c_ex_get, _ = host_exec_post({"action": "get", "selector": r_ex_enq["item"]["exec_id"]})
                self.assertEqual(c_ex_get, 200)
                c_ex_skp, _ = host_exec_post({"action": "skip", "selector": r_ex_enq["item"]["exec_id"]})
                self.assertEqual(c_ex_skp, 200)
                c_bad_e, _ = self._request("POST", "/exec-queue", body={"action": "claim"})
                self.assertEqual(c_bad_e, 403)
                deadline = time.monotonic() + 1.0
                while active_buf.getvalue().count("DONE POST /exec-queue ->") < 4 and time.monotonic() < deadline:
                    time.sleep(0.005)
        finally:
            BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)

        active_out = active_buf.getvalue()
        self.assertIn("[gemclaw-req #1 a START GET /capabilities", active_out)
        self.assertIn("  b|   + [composer #", active_out)
        self.assertEqual(active_out.count("START POST /composer-queue"), 5)
        self.assertEqual(active_out.count("DONE POST /composer-queue ->"), 5)
        self.assertEqual(active_out.count("START POST /exec-queue"), 4)
        self.assertEqual(active_out.count("DONE POST /exec-queue ->"), 4)

        spec = importlib.util.spec_from_file_location("gemx_bridge_cli", PROJECT_ROOT / "bin" / "chatx_bridge.py")
        assert spec is not None and spec.loader is not None
        cli_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli_mod)
        cap_out = io.StringIO()
        self.assertEqual(cli_mod.main(["--projects-root", str(self.root), "--capabilities"], stdout=cap_out), 0)
        self.assertTrue(json.loads(cap_out.getvalue())["ok"])
        ping_out = io.StringIO()
        self.assertEqual(cli_mod.main(["--host", "127.0.0.1", "--port", str(self.port), "--ping"], stdout=ping_out), 0)
        self.assertTrue(json.loads(ping_out.getvalue())["ok"])

        mk_txt = (PROJECT_ROOT.parent / "Makefile").read_text(encoding="utf-8")
        for target_lbl in ("chatx-serve:", "chatx-bridge:"):
            self.assertIn(target_lbl, mk_txt)

    def test_do_POST_exec_gate_and_token_block(self) -> None:
        """Enforces HTTP 403 on browser /exec-queue mutations and blocks .exec_auth_token leaks."""
        import stat
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        store = ExecQueueStore(self.paths)
        tok = store.ensure_auth_token()
        tok_path = store.auth_token_path()
        self.assertEqual(stat.S_IMODE(tok_path.stat().st_mode), 0o600)

        def raw_post(route: str, body: dict, hdrs: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                self.base_url + route,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", **hdrs},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                with exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))

        with contextlib.redirect_stdout(io.StringIO()):
            c_enq, r_enq = raw_post(
                "/exec-queue",
                {"action": "enqueue", "command": "echo safe_enq", "cwd": ".", "mode": "send"},
                {
                    "Origin": "chrome-extension://gemxextid",
                    "Sec-Fetch-Site": "none",
                    "X-WMC-Hodo-Client": "gemx-v1",
                },
            )
            self.assertEqual(c_enq, 200)
            sel = r_enq["item"]["selector"]

            for act in ("run", "send", "skip", "kill"):
                c_orig, _ = raw_post(
                    "/exec-queue",
                    {"action": act, "selector": sel},
                    {
                        "Origin": "https://gemini.google.com",
                        "X-WMC-Hodo-Client": "gemx-v1",
                        "X-Wmc-Exec-Token": tok,
                    },
                )
                self.assertEqual(c_orig, 403)
                c_sfs, _ = raw_post(
                    "/exec-queue",
                    {"action": act, "selector": sel},
                    {
                        "Sec-Fetch-Site": "cross-site",
                        "X-WMC-Hodo-Client": "hodo-emacs-cli",
                        "X-Wmc-Exec-Token": tok,
                    },
                )
                self.assertEqual(c_sfs, 403)
                c_bad_tok, _ = raw_post(
                    "/exec-queue",
                    {"action": act, "selector": sel},
                    {
                        "X-WMC-Hodo-Client": "hodo-emacs-cli",
                        "X-Wmc-Exec-Token": "0" * 64,
                    },
                )
                self.assertEqual(c_bad_tok, 403)

            c_host_run, r_host_run = raw_post(
                "/exec-queue",
                {"action": "run", "selector": sel},
                {
                    "X-WMC-Hodo-Client": "hodo-emacs-cli",
                    "X-Wmc-Exec-Token": tok,
                },
            )
            self.assertEqual(c_host_run, 200)
            self.assertTrue(r_host_run["ok"])
            self.assertEqual(r_host_run["composer_item"]["mode"], "send")

            c_rf, _ = self._request(
                "POST", "/read-file", body={"rel_path": "tasks/data/.exec_auth_token"}
            )
            self.assertEqual(c_rf, 403)
            c_rfs, _ = self._request(
                "POST", "/read-files", body={"files": ["tasks/data/.exec_auth_token"]}
            )
            self.assertEqual(c_rfs, 403)
            c_rfs_raw, _ = self._request(
                "POST",
                "/read-files",
                body={"raw_text": "[READ]\ntasks/data/.exec_auth_token\n[/READ]"},
            )
            self.assertEqual(c_rfs_raw, 403)
            c_pk, _ = self._request(
                "POST", "/pack", body={"files": ["tasks/data/.exec_auth_token"]}
            )
            self.assertEqual(c_pk, 403)
            c_wf, r_wf = self._request("GET", "/workspace-files")
            self.assertEqual(c_wf, 200)
            for entry in r_wf["files"]:
                self.assertNotIn(".exec_auth_token", str(entry.get("rel_path") or ""))
                self.assertNotIn(".exec_auth_token", str(entry.get("name") or ""))

    def test_do_POST_chelaxHeader(self) -> None:
        """Accepts X-Chelax-Client, serves email routes, and boots chelax_server."""
        import importlib.util

        c_ping, ping = self._request("GET", "/ping")
        self.assertEqual((c_ping, ping["server_name"]), (200, "ChelaX Server"))

        c_acct, acct = self._request("GET", "/email-accounts")
        self.assertEqual((c_acct, acct["ok"]), (200, True))
        self.assertIsInstance(acct["accounts"], list)
        c_er, er = self._request("POST", "/email-read", {"query": ""})
        self.assertEqual((c_er, er["ok"]), (422, False))
        c_ed, ed = self._request(
            "POST", "/email-draft", {"to": ["a@example.com"], "subject": "Hi", "body_md": "Body"}
        )
        self.assertEqual((c_ed, ed["ok"]), (403, False))

        opt_req = urllib.request.Request(
            self.base_url + "/read-file", headers={"Origin": "https://gemini.google.com"}, method="OPTIONS"
        )
        with urllib.request.urlopen(opt_req, timeout=10) as opt_resp:
            self.assertEqual(opt_resp.status, 204)
            allow_hdrs = str(opt_resp.headers.get("Access-Control-Allow-Headers") or "")
            self.assertTrue("X-Chelax-Client" in allow_hdrs and "X-WMC-Hodo-Client" in allow_hdrs, allow_hdrs)

        chelax_req = urllib.request.Request(
            self.base_url + "/read-file",
            data=json.dumps({"rel_path": "AGENTS.md"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": "https://gemini.google.com", "X-Chelax-Client": "chelax-cli"},
            method="POST",
        )
        with urllib.request.urlopen(chelax_req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])

        bad_req = urllib.request.Request(
            self.base_url + "/read-file",
            data=json.dumps({"rel_path": "AGENTS.md"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Chelax-Client": "untrusted-agent"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as bad_ctx:
            urllib.request.urlopen(bad_req, timeout=10)
        self.assertEqual(bad_ctx.exception.code, 403)
        bad_ctx.exception.close()

        spec = importlib.util.spec_from_file_location("chelax_server_cli_test", PROJECT_ROOT / "bin" / "chatx_server.py")
        assert spec is not None and spec.loader is not None
        srv_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv_mod)
        sc_out = io.StringIO()
        self.assertEqual(srv_mod.main(["--projects-root", str(self.root), "--self-check"], stdout=sc_out), 0)
        self.assertTrue(json.loads(sc_out.getvalue())["ok"])
        mk_txt = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
        for target in ("chatx-serve:", "serve: chatx-serve"):
            self.assertTrue(target in mk_txt, f"Missing {target!r} in tasks/Makefile")

    def test_do_GET_tabs(self) -> None:
        """Serve GET /tabs with live heartbeats, JS heap, and cmd vs poll timing."""
        c_st, r_st = self._request(
            "GET",
            "/status?tab_id=314&chat_scope=%2Fu%2F0%2Fapp%2Ftab314&title=Telemetry+Chat&sprint_id=CHELAX-TABS&sprint_status=RUNNING&heap_mb=132.4",
        )
        self.assertEqual(c_st, 200)
        telem = r_st.get("tab_telemetry")
        self.assertIsNotNone(telem)
        self.assertEqual(telem["tab"]["tab_id"], 314)
        self.assertEqual(telem["tab"]["title"], "Telemetry Chat")
        self.assertAlmostEqual(telem["tab"]["js_heap_used_mb"], 132.4, places=1)

        c_rf, _ = self._request(
            "POST",
            "/read-file",
            body={"rel_path": "AGENTS.md", "tab_id": 314, "chat_scope": "/u/0/app/tab314"},
        )
        self.assertEqual(c_rf, 200)

        c_tb, r_tb = self._request("GET", "/tabs")
        self.assertEqual(c_tb, 200)
        self.assertTrue(r_tb["ok"])
        by_tid = {row["tab_id"]: row for row in r_tb["tabs"]}
        self.assertIn(314, by_tid)
        row = by_tid[314]
        self.assertEqual(row["sprint_id"], "CHELAX-TABS")
        self.assertEqual(row["sprint_status"], "RUNNING")
        self.assertGreaterEqual(row["windows"]["1m"]["commands"]["count"], 1)
        self.assertGreaterEqual(row["windows"]["1m"]["polls"]["count"], 1)
        self.assertGreaterEqual(row["windows"]["1m"]["commands"]["avg_wall_ms"], 0.0)
        self.assertGreaterEqual(row["windows"]["1m"]["commands"]["avg_cpu_ms"], 0.0)

    def test_send_json_suppresses_broken_pipe_and_connection_reset_and_snippets_scrub_mom(self) -> None:
        """Suppresses client pipe resets on _send_json and verifies snippet hygiene."""
        for exc_cls in (BrokenPipeError, ConnectionResetError):
            fake = object.__new__(HodoBridgeHandler)
            fake._active_req_ctx = {"seq": 99, "method": "POST", "route": "/run-tests", "t0": time.monotonic(), "done": False}
            fake.send_response = lambda *_a: None  # type: ignore[method-assign]
            fake.send_header = lambda *_a: None  # type: ignore[method-assign]
            fake.end_headers = lambda: None  # type: ignore[method-assign]

            class _BrokenWriter:
                def write(self, _raw: bytes) -> int:
                    raise exc_cls("client AbortController disconnected")

            fake.wfile = _BrokenWriter()  # type: ignore[assignment]
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                fake._send_json(200, {"ok": True, "test_result": {"ok": True, "projects": ["tasks"]}})
            self.assertEqual(err_buf.getvalue(), "")
            self.assertTrue(fake._active_req_ctx["done"])
            self.assertIn("client_disconnected", out_buf.getvalue())
        for snip_name in ("mode_b_capture_rules.md", "tier1_outbound_email_hygiene.md"):
            snip_text = (PROJECT_ROOT.parent / "config" / "prompts" / "snippets" / snip_name).read_text(encoding="utf-8")
            self.assertTrue("MOM" not in snip_text and "`" not in snip_text)
            self.assertNotIn("meta_operations_manual", snip_text.lower())
        self.assertIn("AGENTS.md", snip_text)

    def test_status_part_receipts_and_reconcile_sprint_endpoint(self) -> None:
        stale_file = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "PreSprintMod.py"
        stale_file.parent.mkdir(parents=True, exist_ok=True)
        stale_file.write_text("PRE_SPRINT = True\n", encoding="utf-8")
        old_mtime = time.time() - 180.0
        os.utime(stale_file, (old_mtime, old_mtime))

        sprint_start_sec = time.time()
        sprint_start_ms = int(sprint_start_sec * 1000)

        c_st0, r_st0 = self._request("GET", "/status")
        self.assertEqual(c_st0, 200)
        self.assertEqual(r_st0["pending_parts"], [])
        self.assertFalse(r_st0["has_incomplete_parts"])
        self.assertEqual(r_st0["assembled_part_receipts"], [])

        stager = AtomicFileStager(self.paths)
        cli_target = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "CliAssembled.py"
        unrelated_target = self.root / "hcip" / "data" / "UnrelatedOtherTab.py"
        with contextlib.redirect_stdout(io.StringIO()):
            stager.stage_or_assemble_parts(
                [
                    ("tasks/lib/python/mxy/tasks/CliAssembled.py", cli_target, 1, 2, "def cli_fn():\n"),
                    ("hcip/data/UnrelatedOtherTab.py", unrelated_target, 1, 2, "X = 1\n"),
                ],
                "cli-hodo-p1",
            )

        c_st1, r_st1 = self._request("GET", "/status")
        self.assertEqual(c_st1, 200)
        self.assertTrue(r_st1["has_incomplete_parts"])
        self.assertEqual(len(r_st1["pending_parts"]), 2)

        with contextlib.redirect_stdout(io.StringIO()):
            c_rec1, r_rec1 = self._request(
                "POST",
                "/reconcile-sprint",
                body={
                    "sprint_id": "sprint-2a1",
                    "started_at_epoch": sprint_start_ms,
                    "expected_files": [
                        "./tasks/lib/python/mxy/tasks/PreSprintMod.py",
                        "tasks/lib/python/mxy/tasks/CliAssembled.py",
                    ],
                },
            )
        self.assertEqual(c_rec1, 200)
        self.assertTrue(r_rec1["ok"])
        self.assertEqual(r_rec1["verified_files"], [])
        self.assertEqual(
            r_rec1["missing_files"],
            [
                "tasks/lib/python/mxy/tasks/PreSprintMod.py",
                "tasks/lib/python/mxy/tasks/CliAssembled.py",
            ],
        )
        self.assertTrue(r_rec1["has_incomplete_parts"])
        self.assertEqual(len(r_rec1["pending_parts"]), 1)
        self.assertEqual(
            r_rec1["pending_parts"][0]["rel_path"],
            "tasks/lib/python/mxy/tasks/CliAssembled.py",
        )

        with contextlib.redirect_stdout(io.StringIO()):
            stager.stage_or_assemble_parts(
                [("tasks/lib/python/mxy/tasks/CliAssembled.py", cli_target, 2, 2, "    return 77\n")],
                "cli-hodo-p2",
            )

        # Even while UnrelatedOtherTab.py remains pending in .partial_files/, scoped /reconcile-sprint reports 0 pending parts for sprint-2a1!
        with contextlib.redirect_stdout(io.StringIO()):
            c_rec2, r_rec2 = self._request(
                "POST",
                "/reconcile-sprint",
                body={
                    "sprint_id": "sprint-2a1",
                    "started_at_epoch": time.time() + 10.0,
                    "expected_files": [
                        "tasks/lib/python/mxy/tasks/PreSprintMod.py",
                        "tasks/lib/python/mxy/tasks/CliAssembled.py",
                    ],
                },
            )
        self.assertEqual(c_rec2, 200)
        self.assertEqual(
            r_rec2["verified_files"],
            ["tasks/lib/python/mxy/tasks/CliAssembled.py"],
        )
        self.assertEqual(
            r_rec2["missing_files"],
            ["tasks/lib/python/mxy/tasks/PreSprintMod.py"],
        )
        self.assertIn("tasks/lib/python/mxy/tasks/CliAssembled.py", r_rec2["updated_sha12"])
        self.assertFalse(r_rec2["has_incomplete_parts"])

        # Finish the unrelated other-tab part so /status is clean too
        with contextlib.redirect_stdout(io.StringIO()):
            stager.stage_or_assemble_parts(
                [("hcip/data/UnrelatedOtherTab.py", unrelated_target, 2, 2, "Y = 2\n")],
                "cli-other-p2",
            )

        c_st2, r_st2 = self._request("GET", "/status")
        self.assertEqual(c_st2, 200)
        self.assertFalse(r_st2["has_incomplete_parts"])
        self.assertEqual(r_st2["pending_parts"], [])
        self.assertGreaterEqual(len(r_st2["assembled_part_receipts"]), 1)

        stale_file.write_text("PRE_SPRINT = False\n", encoding="utf-8")
        now_ts = time.time() + 1.0
        os.utime(stale_file, (now_ts, now_ts))
        with contextlib.redirect_stdout(io.StringIO()):
            c_rec3, r_rec3 = self._request(
                "POST",
                "/reconcile-sprint",
                body={
                    "sprint_id": "sprint-2a1",
                    "started_at_epoch": sprint_start_sec,
                    "expected_files": [
                        "tasks/lib/python/mxy/tasks/PreSprintMod.py",
                        "tasks/lib/python/mxy/tasks/CliAssembled.py",
                    ],
                },
            )
        self.assertEqual(c_rec3, 200)
        self.assertEqual(r_rec3["missing_files"], [])
        self.assertEqual(
            r_rec3["verified_files"],
            [
                "tasks/lib/python/mxy/tasks/PreSprintMod.py",
                "tasks/lib/python/mxy/tasks/CliAssembled.py",
            ],
        )

        c_trav, _ = self._request(
            "POST",
            "/reconcile-sprint",
            body={"sprint_id": "bad", "expected_files": ["../escape.py"]},
        )
        self.assertEqual(c_trav, 400)

        c_bad_list, _ = self._request(
            "POST",
            "/reconcile-sprint",
            body={"sprint_id": "bad", "expected_files": "not-a-list"},
        )
        self.assertEqual(c_bad_list, 400)

        c_bad_bool, _ = self._request(
            "POST",
            "/reconcile-sprint",
            body={"sprint_id": "bad", "started_at_epoch": True, "expected_files": []},
        )
        self.assertEqual(c_bad_bool, 400)

    def test_stale_code_and_data_bundles_auto_rebuild_when_source_mtime_advances(self) -> None:
        HodoBridgeHandler.ensure_fresh_project_bundles(self.paths)
        code_init, _ = self._request("GET", "/workspace-files")
        self.assertEqual(code_init, 200)
        slim_bundle, all_bundle = self.root / "tasks" / "tasks_bundle.txt", self.root / "tasks" / "tasks_bundle_all.txt"
        hcip_data_bundle = self.root / "hcip" / "hcip_data.txt"
        old_ts = time.time() - 120.0
        os.utime(slim_bundle, (old_ts, old_ts))
        os.utime(all_bundle, (old_ts, old_ts))
        os.utime(hcip_data_bundle, (old_ts, old_ts))
        new_lib = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "FreshHelper.py"
        new_lib.parent.mkdir(parents=True, exist_ok=True)
        new_lib.write_text("FRESH_MARKER = 'rebuilt-v2'\n", encoding="utf-8")
        (self.root / "hcip" / "data" / "hcip_llm_v11.md").write_text("# HCIP v11 [D265] FRESH_DATA_MARKER\n", encoding="utf-8")
        c_read, r_read = self._request("POST", "/read-file", body={"rel_path": "tasks/tasks_bundle_all.txt"})
        self.assertEqual(c_read, 200)
        self.assertIn("FRESH_MARKER = 'rebuilt-v2'", r_read["content"])
        self.assertTrue(r_read.get("manifest_files"))
        c_data, r_data = self._request("POST", "/read-file", body={"rel_path": "hcip/hcip_data.txt"})
        self.assertEqual(c_data, 200)
        self.assertIn("FRESH_DATA_MARKER", r_data["content"])

    def test_pack_endpoint_ingest_ordering_shorthands_secret_redaction_and_disambiguation(
        self,
    ) -> None:
        ticks5 = chr(96) * 5
        raw_secret = " ".join(["abcd", "efgh", "ijkl", "mnop"])
        attach_directive = {
            "target": "new",
            "mode": "auto",
            "pack_name": "next_task_pack.txt",
            "gear": "MED",
            "auto_send": False,
            "files": [
                "WORKSPACE_INTERFACE.md",
                "@bundle_all:tasks",
                "hcip/data/secret_env_note.txt",
            ],
            "prompt": "[MED]\nExecute next task...",
        }
        files_body = (
            "[FILE:tasks/lib/python/mxy/tasks/NewPackHelper.py]\n"
            "class NewPackHelper:\n"
            "    @staticmethod\n"
            "    def ping() -> str:\n"
            "        return 'pong'\n"
            "[/FILE:tasks/lib/python/mxy/tasks/NewPackHelper.py]\n\n"
            "[FILE:hcip/data/secret_env_note.txt]\n"
            f"GMAIL_APP_PASSWORD='{raw_secret}'\n"
            "SAFE_LINE=keep_me\n"
            "[/FILE:hcip/data/secret_env_note.txt]\n"
        )
        attach_body = f"[ATTACH]\n{json.dumps(attach_directive, indent=2)}\n[/ATTACH]\n"
        mixed_payload = f"{ticks5}text\n{files_body}\n{attach_body}{ticks5}\n"
        files_payload = f"{ticks5}text\n{files_body}{ticks5}\n"
        attach_payload = f"{ticks5}text\n{attach_body}{ticks5}\n"
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            c_mix_ing, r_mix_ing = self._request("POST", "/ingest", body={"raw_text": mixed_payload})
            self.assertEqual(c_mix_ing, 400)
            self.assertIn("Single-category Mode B fence", str(r_mix_ing.get("error") or ""))

            c_ing, _ = self._request("POST", "/ingest", body={"raw_text": files_payload})
            self.assertEqual(c_ing, 200)

            c_att, r_att = self._request("POST", "/ingest", body={"raw_text": attach_payload})
            self.assertEqual(c_att, 200)
            self.assertEqual(len(r_att["attach_directives"]), 1)
            self.assertEqual(r_att["attach_directives"][0]["pack_name"], "next_80dc.txt")

            c_pk, r_pk = self._request(
                "POST", "/pack", body={ "files": attach_directive["files"], "mode": "auto",
                "pack_name": "next_task_pack.txt", }
            )
        self.assertEqual(c_pk, 200)
        self.assertTrue(r_pk["packed"])
        self.assertEqual(r_pk["pack_rel_path"], "tasks/data/.packs/next_task_pack.txt")
        packed_spec = r_pk["file_specs"][0]
        self.assertIn("NewPackHelper", packed_spec["content"])
        self.assertIn("SAFE_LINE=keep_me", packed_spec["content"])
        self.assertNotIn(raw_secret, packed_spec["content"])

        with contextlib.redirect_stdout(io.StringIO()):
            c_ind, r_ind = self._request(
                "POST",
                "/pack",
                body={
                    "files": [
                        "AGENTS.md",
                        "tasks/docs/AGENTS.md",
                        "hays/data/mail/rfq_config.json",
                    ],
                    "mode": "individual",
                },
            )
        self.assertEqual(c_ind, 200)
        self.assertEqual(
            [s["safeName"] for s in r_ind["file_specs"]],
            ["AGENTS.md", "tasks__docs__AGENTS.md", "hays__data__mail__rfq_config.json.txt"],
        )

        pdf_p = self.root / "hcip" / "data" / "sample_diagram.pdf"
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
        pdf_p.write_bytes(pdf_bytes)
        with contextlib.redirect_stdout(io.StringIO()):
            c_mix, r_mix = self._request(
                "POST",
                "/pack",
                body={
                    "files": ["AGENTS.md", "Makefile", "hcip/data/sample_diagram.pdf"],
                    "mode": "auto",
                    "pack_name": "mixed_pack.txt",
                },
            )
        self.assertEqual(c_mix, 200)
        self.assertEqual(len(r_mix["file_specs"]), 2)
        pdf_spec = r_mix["file_specs"][1]
        self.assertIs(pdf_spec["is_binary"], True)
        self.assertEqual(pdf_spec["mime_type"], "application/pdf")
        self.assertEqual(pdf_spec["size_bytes"], len(pdf_bytes))
        self.assertNotIn("content", pdf_spec)
        raw_req = urllib.request.Request(
            self.base_url + pdf_spec["raw_url"],
            headers={"Origin": "https://gemini.google.com"},
            method="GET",
        )
        with urllib.request.urlopen(raw_req, timeout=10) as raw_resp:
            self.assertEqual(raw_resp.status, 200)
            self.assertEqual(raw_resp.read(), pdf_bytes)

    def test_do_GET_raw_file_and_binary_pack(self) -> None:
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        ExecQueueStore(self.paths).ensure_auth_token()
        m4a_rel = "hcip/data/recording_part01.m4a"
        m4a_abs = self.root / m4a_rel
        m4a_bytes = (b"\x00\x00\x00\x18ftypM4A \xff\xfe\xfd\x80" * 4500) + b"ENDM4A"
        m4a_abs.write_bytes(m4a_bytes)

        c_pk, r_pk = self._request(
            "POST",
            "/pack",
            body={
                "files": ["AGENTS.md", m4a_rel],
                "mode": "pack",
                "pack_name": "audio_ctx.txt",
            },
        )
        self.assertEqual(c_pk, 200)
        self.assertTrue(r_pk["packed"])
        self.assertEqual(len(r_pk["file_specs"]), 2)
        audio_spec = r_pk["file_specs"][1]
        self.assertEqual(audio_spec["name"], "recording_part01.m4a")
        self.assertEqual(audio_spec["rel_path"], m4a_rel)
        self.assertEqual(audio_spec["mime_type"], "audio/mp4")
        self.assertEqual(audio_spec["size_bytes"], len(m4a_bytes))
        self.assertIs(audio_spec["is_binary"], True)
        self.assertEqual(audio_spec["raw_url"], f"/raw-file?rel_path={m4a_rel}")
        self.assertNotIn("content", audio_spec)

        full_req = urllib.request.Request(
            self.base_url + audio_spec["raw_url"],
            headers={"Origin": "https://gemini.google.com"},
            method="GET",
        )
        with urllib.request.urlopen(full_req, timeout=10) as full_resp:
            self.assertEqual(full_resp.status, 200)
            self.assertEqual(full_resp.headers.get("Content-Type"), "audio/mp4")
            self.assertEqual(full_resp.read(), m4a_bytes)

        range_req = urllib.request.Request(
            self.base_url + audio_spec["raw_url"],
            headers={"Origin": "https://gemini.google.com", "Range": "bytes=4-11"},
            method="GET",
        )
        with urllib.request.urlopen(range_req, timeout=10) as range_resp:
            self.assertEqual(range_resp.status, 206)
            self.assertEqual(range_resp.read(), m4a_bytes[4:12])

        evil_req = urllib.request.Request(
            self.base_url + audio_spec["raw_url"],
            headers={"Origin": "https://evil.example.com"},
            method="GET",
        )
        with self.assertRaises(urllib.error.HTTPError) as evil_ctx:
            urllib.request.urlopen(evil_req, timeout=5)
        self.assertEqual(evil_ctx.exception.code, 403)
        evil_ctx.exception.close()

        for blocked_rel in (
            "tasks/data/.exec_auth_token",
            "config/probe/allowlist.json",
            "hcip/data/.ssh/id_ed25519",
            "../outside.m4a",
        ):
            b_code, b_body = self._request(
                "GET", f"/raw-file?rel_path={urllib.parse.quote(blocked_rel)}"
            )
            self.assertEqual(b_code, 403, msg=f"Expected 403 for {blocked_rel}")
            self.assertFalse(b_body["ok"])

    def test_ingest_auto_quarantines_multiple_errors_and_apply_quarantine_promotes_with_422_gate(
        self,
    ) -> None:
        bad_multi_payload = (
            "`````text\n"
            "[FILE:Makefile]\n"
            "# Protected control-plane file included in quarantine\n"
            "all:\n"
            "[/FILE:Makefile]\n\n"
            "[FILE:hcip/data/mail/rfq_config.json]\n"
            "{\n"
            '  "project_slug": "hcip",\n'
            '  "bad": "unescaped "Ph.D." quotes"\n'
            "}\n"
            "[/FILE:hcip/data/mail/rfq_config.json]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/QuarantineBridgeMod.py]\n"
            "def broken_bridge(:\n"
            "    return 7\n"
            "[/FILE:tasks/lib/python/mxy/tasks/QuarantineBridgeMod.py]\n\n"
            "[TODO]\n"
            "- [ ] **[QB-01]** Promoted from bridge quarantine\n"
            "[/TODO]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_bad, r_bad = self._request(
                "POST", "/ingest", body={"raw_text": bad_multi_payload}
            )
        self.assertEqual(c_bad, 400)
        self.assertTrue(r_bad["quarantined"])
        self.assertEqual(r_bad["quarantine"]["file_count"], 3)
        self.assertEqual(r_bad["quarantine"]["broken_file_count"], 2)
        self.assertEqual(len(r_bad["errors"]), 2)

        c_still_bad, r_still_bad = self._request("POST", "/apply-quarantine", body={})
        self.assertEqual(c_still_bad, 400)
        self.assertEqual(len(r_still_bad["errors"]), 2)

        q_files = self.paths.quarantine_files_dir
        (q_files / "hcip" / "data" / "mail" / "rfq_config.json").write_text(
            '{\n  "project_slug": "hcip",\n  "fixed": "escaped \'Ph.D.\' quotes"\n}\n',
            encoding="utf-8",
        )
        (q_files / "tasks" / "lib" / "python" / "mxy" / "tasks" / "QuarantineBridgeMod.py").write_text(
            "def broken_bridge() -> int:\n    return 7\n",
            encoding="utf-8",
        )

        c_gate, r_gate = self._request("POST", "/apply-quarantine", body={"run_tests": True})
        self.assertEqual(c_gate, 422)
        self.assertTrue(r_gate["high_risk_blocked"])

        with contextlib.redirect_stdout(io.StringIO()):
            c_ok, r_ok = self._request(
                "POST",
                "/apply-quarantine",
                body={"allow_high_risk": True, "run_tests": True},
            )
        self.assertEqual(c_ok, 200)
        self.assertTrue(r_ok["ok"])
        self.assertTrue(r_ok["promoted_from_quarantine"])
        self.assertEqual(r_ok["counts"]["FILE"], 3)
        self.assertEqual(r_ok["counts"]["TODO"], 1)
        self.assertTrue(r_ok["test_result"]["ok"])
        self.assertIn(
            "tasks/lib/python/mxy/tasks/QuarantineBridgeMod.py",
            r_ok["updated_sha12"],
        )
        self.assertFalse(self.paths.quarantine_dir.exists())

    def test_security_gate_blocks_control_plane_allowlist_and_destructive_ast(self) -> None:
        allowlist_payload = (
            "`````text\n"
            "[FILE:config/probe/allowlist.json]\n"
            '{"schema_version": 1, "simple_binaries": ["ls"]}\n'
            "[/FILE:config/probe/allowlist.json]\n"
            "`````\n"
        )
        c_al, r_al = self._request("POST", "/ingest", body={"raw_text": allowlist_payload})
        self.assertEqual(c_al, 422)
        self.assertTrue(r_al["high_risk_blocked"])
        self.assertFalse(self.paths.probe_allowlist_path.exists())

        with contextlib.redirect_stdout(io.StringIO()):
            c_al_ok, r_al_ok = self._request(
                "POST",
                "/ingest",
                body={"raw_text": allowlist_payload, "allow_high_risk": True},
            )
        self.assertEqual(c_al_ok, 200)
        self.assertTrue(r_al_ok["ok"])
        self.assertTrue(self.paths.probe_allowlist_path.is_file())

        rogue_target = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestRogue.py"
        rogue_payload = (
            "`````text\n"
            "[FILE:tasks/tests/python/mxy/tasks/TestRogue.py]\n"
            "import shutil\n"
            "import subprocess\n"
            "def wipe(p):\n"
            "    shutil.rmtree(p)\n"
            "    subprocess.run('sudo rm -rf /tmp/x', shell=True)\n"
            "[/FILE:tasks/tests/python/mxy/tasks/TestRogue.py]\n"
            "`````\n"
        )
        c_rogue, r_rogue = self._request(
            "POST", "/ingest", body={"raw_text": rogue_payload, "run_tests": True}
        )
        self.assertEqual(c_rogue, 422)
        self.assertTrue(r_rogue["high_risk_blocked"])
        self.assertFalse(rogue_target.exists())

    def test_scoped_authorized_control_plane_files_and_hard_pinned_probe_allowlist(self) -> None:
        mk_payload = "`````text\n[FILE:Makefile]\n# Sprint authorized\nall:\n[/FILE:Makefile]\n`````\n"
        with contextlib.redirect_stdout(io.StringIO()):
            c_mk, r_mk = self._request(
                "POST",
                "/ingest",
                body={
                    "raw_text": mk_payload,
                    "authorized_control_plane_files": ["./Makefile"],
                },
            )
        self.assertEqual(c_mk, 200)
        self.assertEqual(r_mk["written_files"], ["Makefile"])

        undecl_payload = (
            "`````text\n[FILE:tasks/Makefile]\n# Undeclared\n[/FILE:tasks/Makefile]\n`````\n"
        )
        c_und, r_und = self._request(
            "POST",
            "/ingest",
            body={
                "raw_text": undecl_payload,
                "authorized_control_plane_files": ["Makefile"],
            },
        )
        self.assertEqual(c_und, 422)
        self.assertTrue(r_und["high_risk_blocked"])

        probe_cfg_payload = (
            "`````text\n[FILE:config/probe/allowlist.json]\n"
            '{"schema_version": 2}\n[/FILE:config/probe/allowlist.json]\n`````\n'
        )
        c_pin, r_pin = self._request(
            "POST",
            "/ingest",
            body={
                "raw_text": probe_cfg_payload,
                "authorized_control_plane_files": ["config/probe/allowlist.json"],
            },
        )
        self.assertEqual(c_pin, 422)
        self.assertTrue(r_pin["high_risk_blocked"])

        bad_sync_py = (
            "`````text\n[FILE:tasks/bin/sync_todos.py]\n"
            "import shutil\nshutil.rmtree('/tmp/bad')\n"
            "[/FILE:tasks/bin/sync_todos.py]\n`````\n"
        )
        c_dest, r_dest = self._request(
            "POST",
            "/ingest",
            body={
                "raw_text": bad_sync_py,
                "authorized_control_plane_files": ["tasks/bin/sync_todos.py"],
            },
        )
        self.assertEqual(c_dest, 422)
        self.assertTrue(r_dest["high_risk_blocked"])

    def test_ingest_patch_py_js_json_vendor_sync_409_422_and_quarantine_overlay(self) -> None:
        import subprocess
        from unittest.mock import patch
        from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner

        class _FastIngestRunner(SeatbeltTestRunner):
            def __init__(self, paths: WorkspacePaths) -> None:
                super().__init__(
                    paths, allow_unsandboxed_fallback=True,
                    run_cmd=lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, stdout="OK\n", stderr="")
                )

        for proj in ("core", "chatx"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps({
                "schemaVersion": 2, "sourceDir": "core/lib/javascript/mxy/core",
                "targets": [{"project": "chatx", "destDir": "chatx/lib/javascript/mxy/core", "modules": ["markdown/PipeUtil.js"]}],
            }), encoding="utf-8"
        )

        py_rel = "tasks/lib/python/mxy/tasks/BridgePatchMod.py"
        py_abs = self.root / py_rel
        py_abs.parent.mkdir(parents=True, exist_ok=True)
        py_abs.write_text("class BridgePatchMod:\n    def status(self) -> str:\n        return 'v1'\n", encoding="utf-8")
        js_rel = "core/lib/javascript/mxy/core/markdown/PipeUtil.js"
        js_abs = self.root / js_rel
        js_abs.parent.mkdir(parents=True, exist_ok=True)
        js_abs.write_text("export class PipeUtil {\n  static version() {\n    return 1;\n  }\n}\n", encoding="utf-8")
        json_rel = "hays/data/mail/rfq_config.json"
        json_abs = self.root / json_rel

        patch_batch = (
            "`````text\n"
            f"[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    return 'v2'\n[/PATCH:{py_rel}]\n\n"
            f"[PATCH:{js_rel}]\n@@ replace PipeUtil.version\nstatic version() {{\n  return 2;\n}}\n[/PATCH:{js_rel}]\n\n"
            f'[PATCH:{json_rel}]\n{{"operations": [{{"op": "upsert", "path": "region", "value": "AB"}}]}}\n[/PATCH:{json_rel}]\n'
            "`````\n"
        )
        with patch.object(HodoBridgeHandler, "SeatbeltTestRunner", _FastIngestRunner, create=True):
            with contextlib.redirect_stdout(io.StringIO()):
                c_ok, r_ok = self._request(
                    "POST", "/ingest",
                    body={"raw_text": patch_batch, "sync_common_targets": ["chatx"], "run_tests": True},
                )
        self.assertEqual(c_ok, 200, msg=json.dumps(r_ok))
        self.assertTrue(r_ok["ok"] and r_ok["counts"]["PATCH"] == 3 and r_ok["test_result"]["ok"])
        for rel in (py_rel, js_rel, json_rel, "chatx/lib/javascript/mxy/core/markdown/PipeUtil.js"):
            self.assertIn(rel, r_ok["written_files"])
        self.assertIn(py_rel, r_ok["updated_sha12"])
        self.assertIn("return 'v2'", py_abs.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(json_abs.read_text(encoding="utf-8"))["region"], "AB")
        vendored_js = self.root / "chatx" / "lib" / "javascript" / "mxy" / "core" / "markdown" / "PipeUtil.js"
        self.assertIn("return 2;", vendored_js.read_text(encoding="utf-8"))

        sha_v2 = r_ok["updated_sha12"][py_rel]
        py_abs.write_text("class BridgePatchMod:\n    def status(self) -> str:\n        return 'external-edit'\n", encoding="utf-8")
        patch_v3 = f"`````text\n[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    return 'v3'\n[/PATCH:{py_rel}]\n`````\n"
        c_conf, r_conf = self._request("POST", "/ingest", body={"raw_text": patch_v3, "base_hashes": {py_rel: sha_v2}})
        self.assertEqual(c_conf, 409)
        self.assertTrue(r_conf["conflict"] and "external-edit" in py_abs.read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(io.StringIO()):
            c_force, _ = self._request("POST", "/ingest", body={"raw_text": patch_v3, "base_hashes": {py_rel: sha_v2}, "force_overwrite": True})
        self.assertEqual(c_force, 200)
        self.assertIn("return 'v3'", py_abs.read_text(encoding="utf-8"))

        rogue_patch = f"`````text\n[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    import os\n    os.system('echo pwn')\n    return 'bad'\n[/PATCH:{py_rel}]\n`````\n"
        c_422, r_422 = self._request("POST", "/ingest", body={"raw_text": rogue_patch})
        self.assertEqual(c_422, 422)
        self.assertTrue(r_422["high_risk_blocked"] and "return 'v3'" in py_abs.read_text(encoding="utf-8"))

        ctrl_rel = "tasks/bin/sync_todos.py"
        ctrl_abs = self.root / ctrl_rel
        ctrl_abs.write_text("def cli_entry() -> int:\n    return 0\n", encoding="utf-8")
        ctrl_patch = f"`````text\n[PATCH:{ctrl_rel}]\n@@ replace cli_entry\ndef cli_entry() -> int:\n    return 1\n[/PATCH:{ctrl_rel}]\n`````\n"
        self.assertEqual(self._request("POST", "/ingest", body={"raw_text": ctrl_patch})[0], 422)
        with contextlib.redirect_stdout(io.StringIO()):
            c_cp_auth, _ = self._request("POST", "/ingest", body={"raw_text": ctrl_patch, "authorized_control_plane_files": [ctrl_rel]})
        self.assertEqual(c_cp_auth, 200)
        self.assertIn("return 1", ctrl_abs.read_text(encoding="utf-8"))

        bad_lookup = (
            "`````text\n[FILE:tasks/lib/python/mxy/tasks/KeepAlongsidePatch.py]\nKEEP_FLAG = 77\n[/FILE:tasks/lib/python/mxy/tasks/KeepAlongsidePatch.py]\n\n"
            f"[PATCH:{py_rel}]\n@@ replace BridgePatchMod.unknown_sym\ndef unknown_sym(self) -> str:\n    return 'nope'\n[/PATCH:{py_rel}]\n`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_q1, r_q1 = self._request("POST", "/ingest", body={"raw_text": bad_lookup})
        self.assertEqual(c_q1, 400)
        self.assertTrue(r_q1["quarantined"])

        good_repair = f"`````text\n[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    return 'v4-repaired'\n[/PATCH:{py_rel}]\n`````\n"
        with contextlib.redirect_stdout(io.StringIO()):
            c_ov1, r_ov1 = self._request("POST", "/ingest", body={"raw_text": good_repair, "merge_quarantine": True})
        self.assertEqual(c_ov1, 200, msg=json.dumps(r_ov1))
        self.assertTrue(r_ov1["promoted_from_quarantine"])
        self.assertIn("tasks/lib/python/mxy/tasks/KeepAlongsidePatch.py", r_ov1["written_files"])
        self.assertIn(py_rel, r_ov1["written_files"])
        self.assertIn("return 'v4-repaired'", py_abs.read_text(encoding="utf-8"))

        bad_syntax = f"`````text\n[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    return (\n[/PATCH:{py_rel}]\n`````\n"
        with contextlib.redirect_stdout(io.StringIO()):
            c_q2, r_q2 = self._request("POST", "/ingest", body={"raw_text": bad_syntax})
        self.assertEqual((c_q2, r_q2["quarantined"], r_q2["quarantine"]["broken_file_count"]), (400, True, 1))

        syntax_fix = f"`````text\n[PATCH:{py_rel}]\n@@ replace BridgePatchMod.status\ndef status(self) -> str:\n    return 'v5-clean'\n[/PATCH:{py_rel}]\n`````\n"
        with contextlib.redirect_stdout(io.StringIO()):
            c_ov2, r_ov2 = self._request("POST", "/ingest", body={"raw_text": syntax_fix, "merge_quarantine": True})
        self.assertEqual(c_ov2, 200, msg=json.dumps(r_ov2))
        self.assertIn("return 'v5-clean'", py_abs.read_text(encoding="utf-8"))

    def test_ingest_markdown_subsection_patches_and_commuting_sessions(self) -> None:
        ticks5 = "\x60" * 5
        md_rel = "tasks/docs/BRIDGE_ROADMAP.md"
        md_abs = self.root / md_rel
        md_abs.parent.mkdir(parents=True, exist_ok=True)
        md_abs.write_text(
            "# Bridge Roadmap\n\nInitial summary.\n\n## 1. Parser\n\nParser v1.\n\n## 2. Broker\n\nBroker v1.\n",
            encoding="utf-8",
        )

        with contextlib.redirect_stdout(io.StringIO()):
            c_r1, _ = self._request(
                "POST",
                "/read-files",
                body={"files": [md_rel], "session_id": "gemx:301"},
            )
            c_r2, _ = self._request(
                "POST",
                "/read-files",
                body={"files": [md_rel], "session_id": "gemx:302"},
            )
        self.assertEqual(c_r1, 200)
        self.assertEqual(c_r2, 200)

        patch_s1 = (
            f"{ticks5}text\n"
            f"[PATCH:{md_rel}]\n"
            "@@ replace Bridge Roadmap >> #preamble\n"
            "Updated summary.\n\n"
            "@@ replace Bridge Roadmap >> 1. Parser\n"
            "## 1. Parser\n\n"
            "Parser v2.\n"
            f"[/PATCH:{md_rel}]\n"
            f"{ticks5}\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_p1, r_p1 = self._request(
                "POST",
                "/ingest",
                body={"raw_text": patch_s1, "origin_session_id": "gemx:301"},
            )
        self.assertEqual(c_p1, 200, msg=json.dumps(r_p1))
        self.assertEqual(r_p1["counts"]["PATCH"], 1)

        disjoint_s2 = (
            f"{ticks5}text\n"
            f"[PATCH:{md_rel}]\n"
            "@@ replace Bridge Roadmap >> 2. Broker\n"
            "## 2. Broker\n\n"
            "Broker v2.\n"
            f"[/PATCH:{md_rel}]\n"
            f"{ticks5}\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_p2, r_p2 = self._request(
                "POST",
                "/ingest",
                body={"raw_text": disjoint_s2, "origin_session_id": "gemx:302"},
            )
        self.assertEqual(c_p2, 200, msg=json.dumps(r_p2))
        merged_md = md_abs.read_text(encoding="utf-8")
        self.assertIn("Updated summary.", merged_md)
        self.assertIn("Parser v2.", merged_md)
        self.assertIn("Broker v2.", merged_md)

    def test_sprint_channels_pending_parts_merge_quarantine_vendor_sync_and_run_tests_endpoint(
        self,
    ) -> None:
        manifest = {
            "sprint_id": "sprint-b2c",
            "title": "Bridge Sprint",
            "target_projects": ["core", "tasks", "chatx"],
            "batches": [
                {
                    "id": "1",
                    "title": "Batch 1",
                    "gear": "MED",
                    "expected_files": ["tasks/lib/python/mxy/tasks/SprintMod.py"],
                    "run_tests": True,
                    "prompt": "Build SprintMod.",
                }
            ],
        }
        with contextlib.redirect_stdout(io.StringIO()):
            c_sp, r_sp = self._request(
                "POST",
                "/ingest",
                body={"raw_text": f"`````text\n[SPRINT]\n{json.dumps(manifest)}\n[/SPRINT]\n`````"},
            )
        self.assertEqual(c_sp, 200)
        self.assertEqual(len(r_sp["sprint_manifests"]), 1)
        self.assertEqual(r_sp["sprint_manifests"][0]["sprint_id"], "sprint-b2c")

        p1_payload = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/ChunkedMod.py PART=1/2]\n"
            "def add_nums(a: int, b: int) -> int:\n"
            "[/FILE:tasks/lib/python/mxy/tasks/ChunkedMod.py]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_p1, r_p1 = self._request(
                "POST",
                "/ingest",
                body={"raw_text": p1_payload, "run_tests": True},
            )
        self.assertEqual(c_p1, 200)
        self.assertTrue(r_p1["has_incomplete_parts"])
        self.assertEqual(r_p1["pending_parts"][0]["next_part"], 2)
        self.assertIsNone(r_p1["test_result"])

        p2_payload = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/ChunkedMod.py PART=2/2]\n"
            "    return a + b\n"
            "[/FILE:tasks/lib/python/mxy/tasks/ChunkedMod.py]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_p2, r_p2 = self._request(
                "POST",
                "/ingest",
                body={"raw_text": p2_payload, "run_tests": True},
            )
        self.assertEqual(c_p2, 200)
        self.assertFalse(r_p2["has_incomplete_parts"])
        self.assertEqual(r_p2["written_files"], ["tasks/lib/python/mxy/tasks/ChunkedMod.py"])
        self.assertTrue(r_p2["test_result"]["ok"])

        upd = {
            "op": "append",
            "batches": [
                {
                    "id": "2",
                    "title": "Batch 2",
                    "gear": "MED",
                    "expected_files": ["tasks/docs/CHANGELOG.md"],
                    "run_tests": False,
                    "prompt": "Docs.",
                }
            ],
        }
        broken_batch = (
            "`````text\n"
            f"[SPRINT_UPDATE]\n{json.dumps(upd)}\n[/SPRINT_UPDATE]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/CompanionOk.py]\n"
            "OK_VAL = 123\n"
            "[/FILE:tasks/lib/python/mxy/tasks/CompanionOk.py]\n\n"
            "[FILE:tasks/lib/python/mxy/tasks/SyntaxFixMe.py]\n"
            "def broken(:\n    pass\n"
            "[/FILE:tasks/lib/python/mxy/tasks/SyntaxFixMe.py]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_qb, r_qb = self._request("POST", body={"raw_text": broken_batch}, route="/ingest")
        self.assertEqual(c_qb, 400)
        self.assertTrue(r_qb["quarantined"])

        only_fix = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/SyntaxFixMe.py]\n"
            "def broken() -> int:\n    return 5\n"
            "[/FILE:tasks/lib/python/mxy/tasks/SyntaxFixMe.py]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_mq, r_mq = self._request(
                "POST",
                "/ingest",
                body={"raw_text": only_fix, "merge_quarantine": True},
            )
        self.assertEqual(c_mq, 200)
        self.assertTrue(r_mq["promoted_from_quarantine"])
        self.assertEqual(
            sorted(r_mq["written_files"]),
            [
                "tasks/lib/python/mxy/tasks/CompanionOk.py",
                "tasks/lib/python/mxy/tasks/SyntaxFixMe.py",
            ],
        )
        self.assertEqual(len(r_mq["sprint_updates"]), 1)

        for proj in ("core", "chatx"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "core" / "data" / "vendor_targets.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "sourceDir": "core/lib/javascript/mxy/core",
                    "targets": [
                        {
                            "project": "chatx",
                            "destDir": "chatx/lib/javascript/mxy/core",
                            "modules": ["sprint/MiniReducer.js"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        common_mod_payload = (
            "`````text\n"
            "[FILE:core/lib/javascript/mxy/core/sprint/MiniReducer.js]\n"
            "export class MiniReducer {}\n"
            "[/FILE:core/lib/javascript/mxy/core/sprint/MiniReducer.js]\n"
            "`````\n"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            c_vs, r_vs = self._request(
                "POST",
                "/ingest",
                body={
                    "raw_text": common_mod_payload,
                    "sync_common_targets": ["chatx"],
                },
            )
        self.assertEqual(c_vs, 200)
        self.assertIn(
            "chatx/lib/javascript/mxy/core/sprint/MiniReducer.js",
            r_vs["written_files"],
        )
        self.assertTrue(
            (
                self.root
                / "chatx"
                / "lib"
                / "javascript"
                / "mxy"
/ "core"
                / "sprint"
                / "MiniReducer.js"
            ).is_file()
        )

        with contextlib.redirect_stdout(io.StringIO()):
            c_rt, r_rt = self._request(
                "POST",
                "/run-tests",
                body={"all_projects": True, "run_static_checks": False, "include_output": True},
            )
        self.assertEqual(c_rt, 200)
        self.assertTrue(r_rt["ok"])
        self.assertTrue(r_rt["test_result"]["ok"])
        self.assertIn("tasks", r_rt["test_result"]["projects"])
        self.assertIn("TestSample", r_rt["test_result"]["output"])

    def test_prompts_and_probe_endpoints_plus_verbose_subshell_logging(self) -> None:
        snip_dir = self.paths.prompts_dir / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "inner_snip.md").write_text("inner-ok", encoding="utf-8")
        (snip_dir / "mode_b_rules.md").write_text(
            "Emit complete [FILE:...] ({{SNIPPET:inner_snip}}) in one 5-backtick fence.",
            encoding="utf-8",
        )
        (self.paths.prompts_dir / "triage_track_b.md").write_text(
            "# Track B Gate\n{{SNIPPET:mode_b_rules}}\n", encoding="utf-8"
        )
        os.symlink("dangling_emacs_lock", self.paths.prompts_dir / ".#triage_track_b.md")

        c_pr, r_pr = self._request("GET", "/prompts")
        self.assertEqual(c_pr, 200)
        self.assertIn("triage_track_b", r_pr["prompts"])
        self.assertIn("inner-ok", r_pr["prompts"]["triage_track_b"]["content"])

        (self.root / "tasks" / "data" / "probe_note.txt").write_text(
            "probe-ok-line\n", encoding="utf-8"
        )
        use_sb = ProbeRunner.can_apply_seatbelt() or ProbeRunner.is_inherited_seatbelt_jail()
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            if use_sb:
                c_pb, r_pb = self._request(
                    "POST",
                    "/probe",
                    body={
                        "raw_text": "`````text\n[PROBE]\ncwd: tasks/data\ncmd: head -n 1 probe_note.txt\n[/PROBE]\n`````",
                        "use_sandbox": True,
                        "probe_round": 1,
                        "max_rounds": 3,
                    },
                )
            else:
                c_pb, r_pb = HodoBridgeHandler.execute_probe_request(
                    self.paths,
                    raw_text="[PROBE]\ncwd: tasks/data\ncmd: head -n 1 probe_note.txt\n[/PROBE]",
                    allow_unsandboxed_fallback=True,
                    probe_round=1,
                    verbose=True,
                )

        self.assertEqual(c_pb, 200)
        self.assertTrue(r_pb["ok"])
        self.assertIn("probe-ok-line", r_pb["formatted_reply"])

    def test_ingest_base_hash_conflict_guard_and_verbose_auto_run_tests(self) -> None:
        payload_1 = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/DemoMod.py]\n"
            "VALUE = 1\n"
            "[/FILE:tasks/lib/python/mxy/tasks/DemoMod.py]\n\n"
            "[TODO]\n"
            "- [ ] **[GEMX-01]** Verify bridge ingest\n"
            "[/TODO]\n"
            "`````\n"
        )
        test_stdout = io.StringIO()
        with contextlib.redirect_stdout(test_stdout):
            c1, r1 = self._request(
                "POST",
                "/ingest",
                body={"raw_text": payload_1, "run_tests": True},
            )
        self.assertEqual(c1, 200)
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["test_result"]["ok"])

        sha_v1 = r1["updated_sha12"]["tasks/lib/python/mxy/tasks/DemoMod.py"]
        demo_file = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "DemoMod.py"
        demo_file.write_text("VALUE = 999  # edited in agy\n", encoding="utf-8")

        payload_2 = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/DemoMod.py]\n"
            "VALUE = 2\n"
            "[/FILE:tasks/lib/python/mxy/tasks/DemoMod.py]\n"
            "`````\n"
        )
        c_conf, r_conf = self._request(
            "POST",
            "/ingest",
            body={
                "raw_text": payload_2,
                "base_hashes": {"tasks/lib/python/mxy/tasks/DemoMod.py": sha_v1},
            },
        )
        self.assertEqual(c_conf, 409)
        self.assertTrue(r_conf["conflict"])

        c_force, r_force = self._request(
            "POST",
            "/ingest",
            body={
                "raw_text": payload_2,
                "base_hashes": {"tasks/lib/python/mxy/tasks/DemoMod.py": sha_v1},
                "force_overwrite": True,
            },
        )
        self.assertEqual(c_force, 200)
        self.assertTrue(r_force["ok"])

    def test_fifo_mutex_lock_free_status_phase_timings_ack_issue_and_sprint_ledger_routes(
        self,
    ) -> None:
        import threading
        import time as _time
        from unittest import mock

        payload = (
            "`````text\n"
            "[FILE:tasks/lib/python/mxy/tasks/TimedMod.py]\n"
            "TIMED = 123\n"
            "[/FILE:tasks/lib/python/mxy/tasks/TimedMod.py]\n"
            "`````\n"
        )
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code_i, res_i = self._request(
                "POST",
                "/ingest",
                body={
                    "raw_text": payload,
                    "run_tests": True,
                    "session_id": "gemx:501",
                    "tab_id": 501,
                    "chat_scope": "/app/chat-501",
                },
            )
            self.assertEqual(code_i, 200)
            self.assertTrue(res_i["ok"])
            timings = res_i["timings_ms"]
            for key in (
                "queued_ms",
                "validate_ms",
                "write_ms",
                "interface_inventory_ms",
                "bundle_ms",
                "test_ms",
                "total_ms",
            ):
                self.assertIn(key, timings)
                self.assertGreaterEqual(timings[key], 0)

            st_code, st_data = self._request("GET", "/status")
            self.assertEqual(st_code, 200)
            self.assertIsNone(st_data["active_operation"])
            last_meta = st_data["last_test_run"]
            self.assertEqual(last_meta["origin_session_id"], "gemx:501")
            self.assertEqual(last_meta["origin_tab_id"], 501)
            self.assertEqual(last_meta["origin_chat_scope"], "/app/chat-501")
            self.assertFalse(last_meta["acknowledged"])

            ack_code, ack_res = self._request(
                "POST",
                "/ack-test-run",
                body={"mtime": last_meta["mtime"], "session_id": "gemx:501", "tab_id": 501},
            )
            self.assertEqual(ack_code, 200)
            self.assertTrue(ack_res["updated"])
            self.assertTrue(ack_res["meta"]["acknowledged"])

            snap_code, snap_res = self._request(
                "POST",
                "/ui-snapshot",
                body={
                    "reason": "picker_check",
                    "session_id": "gemx:501",
                    "tab_id": 501,
                    "snapshot": {"nodes": [{"tag": "button", "label": "Mode"}]},
                },
            )
            self.assertEqual(snap_code, 200)
            self.assertTrue(snap_res["ok"])

            iss_code, iss_res = self._request(
                "POST",
                "/report-issue",
                body={
                    "note": "Bridge test issue bundle",
                    "session_id": "gemx:501",
                    "tab_id": 501,
                    "chat_scope": "/app/chat-501",
                    "page_state": "IDLE",
                    "flight_events": [
                        {"seq": 1, "kind": "state_transition", "from": "IDLE", "to": "THINKING"}
                    ],
                },
            )
            self.assertEqual(iss_code, 200)
            self.assertEqual(iss_res["shorthand"], "@issue:latest")

            png_path = self.root / "hcip" / "data" / "tiny_check.png"
            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            png_path.write_bytes(png_bytes)

            pack_code, pack_res = self._request(
                "POST",
                "/pack",
                body={
                    "files": ["@issue:latest", "tasks/docs/AGENTS.md", "hcip/data/tiny_check.png"],
                    "mode": "individual",
                },
            )
            self.assertEqual(pack_code, 200)
            self.assertEqual(
                pack_res["resolved_files"],
                [
                    "tasks/data/issues/LATEST_ISSUE.txt",
                    "tasks/docs/AGENTS.md",
                    "hcip/data/tiny_check.png",
                ],
            )
            self.assertEqual(len(pack_res["file_specs"]), 3)
            self.assertEqual(pack_res["file_specs"][0]["encoding"], "utf-8")
            self.assertTrue(pack_res["file_specs"][0]["isActualUpload"])
            self.assertEqual(pack_res["file_specs"][1]["safeName"], "tasks__docs__AGENTS.md")
            self.assertEqual(pack_res["file_specs"][2]["encoding"], "base64")
            self.assertEqual(
                base64.b64decode(pack_res["file_specs"][2]["content"]), png_bytes
            )

            reg_code, reg_res = self._request(
                "POST",
                "/sprint-ledger",
                body={
                    "op": "register",
                    "session_id": "openclaw:agent-9",
                    "chat_scope": "/app/chat-501",
                    "manifest": {
                        "sprint_id": "sprint-bridge-sync",
                        "title": "Bridge Sync Sprint",
                        "batches": [
                            {
                                "id": "1",
                                "title": "Batch 1",
                                "expected_files": ["tasks/lib/python/mxy/tasks/BridgeB1.py"],
                                "run_tests": True,
                            },
                            {
                                "id": "2",
                                "title": "Batch 2",
                                "expected_files": ["tasks/lib/python/mxy/tasks/BridgeB2.py"],
                                "run_tests": True,
                            },
                        ],
                    },
                },
            )
            self.assertEqual(reg_code, 200)
            self.assertTrue(reg_res["has_ledger"])

            (self.root / "tasks/lib/python/mxy/tasks/BridgeB1.py").write_text(
                "B1 = True\n", encoding="utf-8"
            )
            rec_code, rec_res = self._request(
                "POST",
                "/reconcile-sprint",
                body={"sprint_id": "sprint-bridge-sync", "session_id": "openclaw:agent-9"},
            )
            self.assertEqual(rec_code, 200)
            self.assertTrue(rec_res["has_ledger"])
            self.assertTrue(rec_res["all_expected_verified"])
            self.assertTrue(rec_res["skip_reprompt_run_tests"])

            mut_code, mut_res = self._request(
                "POST",
                "/sprint-ledger",
                body={"op": "skip_batch", "sprint_id": "sprint-bridge-sync", "batch_id": "1"},
            )
            self.assertEqual(mut_code, 200)
            self.assertEqual(mut_res["ledger"]["current_batch_index"], 1)

            entered_test = threading.Event()
            release_test = threading.Event()
            orig_run_tests = HodoBridgeHandler.run_tests_for_projects

            def slow_run_tests(*args: object, **kwargs: object) -> dict:
                entered_test.set()
                release_test.wait(timeout=5.0)
                return orig_run_tests(*args, **kwargs)

            results_box: dict = {}

            def worker_first() -> None:
                results_box["first"] = self._request(
                    "POST",
                    "/run-tests",
                    body={"projects": ["tasks"], "session_id": "gemx:700", "tab_id": 700},
                )

            def worker_queued() -> None:
                entered_test.wait(timeout=5.0)
                _time.sleep(0.03)
                results_box["queued"] = self._request(
                    "POST",
                    "/ingest",
                    body={
                        "raw_text": (
                            "`````text\n"
                            "[FILE:tasks/lib/python/mxy/tasks/QueuedMod.py]\n"
                            "Q = 1\n"
                            "[/FILE:tasks/lib/python/mxy/tasks/QueuedMod.py]\n"
                            "`````\n"
                        ),
                        "run_tests": False,
                        "session_id": "gemx:701",
                        "tab_id": 701,
                    },
                )

            with mock.patch.object(
                HodoBridgeHandler, "run_tests_for_projects", side_effect=slow_run_tests
            ):
                t1 = threading.Thread(target=worker_first)
                t2 = threading.Thread(target=worker_queued)
                t1.start()
                t2.start()
                self.assertTrue(entered_test.wait(timeout=5.0))

                t_poll_0 = _time.monotonic()
                p_code, p_data = self._request("GET", "/ping")
                s_code, s_data = self._request("GET", "/status")
                poll_ms = (_time.monotonic() - t_poll_0) * 1000.0
                self.assertEqual(p_code, 200)
                self.assertTrue(p_data["ok"])
                self.assertEqual(s_code, 200)
                self.assertLess(poll_ms, 500.0)
                self.assertIsNotNone(s_data["active_operation"])
                self.assertEqual(s_data["active_operation"]["route"], "/run-tests")
                self.assertEqual(s_data["active_operation"]["phase"], "testing")
                self.assertEqual(s_data["active_operation"]["tab_id"], 700)

                _time.sleep(0.05)
                release_test.set()
                t1.join(timeout=10.0)
                t2.join(timeout=10.0)

        self.assertEqual(results_box["first"][0], 200)
        self.assertEqual(results_box["queued"][0], 200)
        self.assertGreaterEqual(results_box["queued"][1]["timings_ms"]["queued_ms"], 15)

    def test_session_broker_leases_commuting_patches_compaction_gate_and_traceback_slices(
        self,
    ) -> None:
        svc_rel = "tasks/lib/python/mxy/tasks/CommuteTarget.py"
        svc_path = self.root / svc_rel
        svc_path.parent.mkdir(parents=True, exist_ok=True)
        init_src = (
            "class CommuteTarget:\n"
            "    def first(self) -> int:\n"
            "        return 1\n\n"
            "    def second(self) -> int:\n"
            "        return 2\n"
        )
        svc_path.write_text(init_src, encoding="utf-8")
        init_sha12 = HodoBridgeHandler.compute_sha12_text(init_src)

        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            ro_code, ro_data = self._request(
                "POST",
                "/ingest",
                body={
                    "raw_text": f"`````text\n[READ]\n{svc_rel}#CommuteTarget.first\n[/READ]\n`````\n"
                },
            )
            self.assertEqual(ro_code, 200)
            self.assertTrue(ro_data["read_only_noop"])
            self.assertEqual(ro_data["read_paths"], [f"{svc_rel}#CommuteTarget.first"])

            s1_code, s1_sync = self._request(
                "POST",
                "/session-sync",
                body={
                    "session_id": "gemx:101",
                    "sprint_id": "sprint-one",
                    "batch_id": "1",
                    "status": "RUNNING",
                    "expected_files": [svc_rel],
                },
            )
            self.assertEqual(s1_code, 200)
            self.assertTrue(s1_sync["lease"]["ok"])

            s2_code, s2_sync = self._request(
                "POST",
                "/session-sync",
                body={
                    "session_id": "openclaw:agent-2",
                    "sprint_id": "sprint-two",
                    "batch_id": "1",
                    "status": "RUNNING",
                    "expected_files": [svc_rel],
                },
            )
            self.assertEqual(s2_code, 200)
            self.assertFalse(s2_sync["lease"]["ok"])
            self.assertEqual(len(s2_sync["lease_conflicts"]), 1)

            rf_code, _ = self._request(
                "POST", "/read-file", body={"rel_path": svc_rel, "session_id": "gemx:101"}
            )
            self.assertEqual(rf_code, 200)
            rfs_code, _ = self._request(
                "POST",
                "/read-files",
                body={
                    "files": [f"{svc_rel}#CommuteTarget.second"],
                    "session_id": "openclaw:agent-2",
                },
            )
            self.assertEqual(rfs_code, 200)

            p1_code, p1_res = self._request(
                "POST",
                "/ingest",
                body={
                    "session_id": "gemx:101",
                    "base_hashes": {svc_rel: init_sha12},
                    "raw_text": (
                        "`````text\n"
                        f"[PATCH:{svc_rel}]\n"
                        "@@ replace CommuteTarget.first\n"
                        "def first(self) -> int:\n"
                        "    return 111\n"
                        f"[/PATCH:{svc_rel}]\n"
                        "`````\n"
                    ),
                },
            )
            self.assertEqual(p1_code, 200, msg=str(p1_res))

            p2_code, p2_res = self._request(
                "POST",
                "/ingest",
                body={
                    "session_id": "openclaw:agent-2",
                    "base_hashes": {svc_rel: init_sha12},
                    "raw_text": (
                        "`````text\n"
                        f"[PATCH:{svc_rel}]\n"
                        "@@ replace CommuteTarget.second\n"
                        "def second(self) -> int:\n"
                        "    return 222\n"
                        f"[/PATCH:{svc_rel}]\n"
                        "`````\n"
                    ),
                },
            )
            self.assertEqual(p2_code, 200, msg=str(p2_res))
            updated_disk = svc_path.read_text(encoding="utf-8")
            self.assertIn("return 111", updated_disk)
            self.assertIn("return 222", updated_disk)

            self._request(
                "POST",
                "/session-sync",
                body={
                    "session_id": "gemx:101",
                    "turn_count": 12,
                    "compacted": True,
                    "compacted_at_turn": 12,
                },
            )
            cg_code, cg_res = self._request(
                "POST",
                "/ingest",
                body={
                    "session_id": "gemx:101",
                    "raw_text": (
                        "`````text\n"
                        f"[PATCH:{svc_rel}]\n"
                        "@@ replace CommuteTarget.first\n"
                        "def first(self) -> int:\n"
                        "    return 333\n"
                        f"[/PATCH:{svc_rel}]\n"
                        "`````\n"
                    ),
                },
            )
            self.assertEqual(cg_code, 409)
            self.assertEqual(cg_res["error_code"], "COMPACTION_STALE_CONTEXT")
            self.assertEqual(cg_res["missing_slices"], [f"{svc_rel}#CommuteTarget.first"])
            self.assertIn("AGENTS.md", cg_res["recovery_pack"]["anchor_files"])
            self.assertEqual(len(cg_res["staged_slices"]), 1)

            self._request(
                "POST",
                "/read-files",
                body={"files": [f"{svc_rel}#CommuteTarget.first"], "session_id": "gemx:101"},
            )
            ok_after_read, _ = self._request(
                "POST",
                "/ingest",
                body={
                    "session_id": "gemx:101",
                    "raw_text": (
                        "`````text\n"
                        f"[PATCH:{svc_rel}]\n"
                        "@@ replace CommuteTarget.first\n"
                        "def first(self) -> int:\n"
                        "    return 333\n"
                        f"[/PATCH:{svc_rel}]\n"
                        "`````\n"
                    ),
                },
            )
            self.assertEqual(ok_after_read, 200)

        ns_init = "import pkgutil\n__path__ = pkgutil.extend_path(__path__, __name__)\n"
        wmc_init = self.root / "tasks" / "lib" / "python" / "mxy" / "__init__.py"
        todo_init = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "__init__.py"
        wmc_init.write_text(ns_init, encoding="utf-8")
        todo_init.write_text(ns_init, encoding="utf-8")
        fail_test = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks" / "TestFailSlice.py"
        fail_test.write_text(
            "import unittest\n"
            "from mxy.tasks.CommuteTarget import CommuteTarget\n"
            "class TestFailSlice(unittest.TestCase):\n"
            "    def test_boom(self):\n"
            "        self.assertEqual(CommuteTarget().first(), 999)\n",
            encoding="utf-8",
        )
        try:
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                rt_code, rt_res = self._request(
                    "POST", "/run-tests", body={"projects": ["tasks"], "run_static_checks": False}
                )
                self.assertEqual(rt_code, 200)
                self.assertTrue(rt_res["ok"])
                self.assertFalse(rt_res["test_result"]["ok"])
                self.assertTrue(len(rt_res["traceback_slices"]) >= 1)
                self.assertTrue(len(rt_res["test_result"]["traceback_slices"]) >= 1)
                slice_specs = [s["spec"] for s in rt_res["traceback_slices"]]
                self.assertIn(
                    "tasks/tests/python/mxy/tasks/TestFailSlice.py#TestFailSlice.test_boom",
                    slice_specs,
                )
                to_code, to_res = self._request("GET", "/test-output")
                self.assertEqual(to_code, 200)
                self.assertTrue(len(to_res["traceback_slices"]) >= 1)
        finally:
            fail_test.unlink(missing_ok=True)
            todo_init.unlink(missing_ok=True)
            wmc_init.unlink(missing_ok=True)

        rel_code, rel_res = self._request(
            "POST",
            "/release-leases",
            body={"session_id": "gemx:101", "reason": "tab_closed"},
        )
        self.assertEqual(rel_code, 200)
        self.assertTrue(rel_res["removed_session"])
        st_code, st_res = self._request("GET", "/status")
        self.assertEqual(st_code, 200)
        self.assertIn("broker_version", st_res)
        self.assertIn("lease_version", st_res)

class TestHodoBridgeHandlerLazyBundleIngest(unittest.TestCase):
    """Verify /ingest lazy bundle deferral, per-chat .test_runs shards, and hodo-req banners."""

    def test_ingest_defers_bundle_rebuild_until_pack_and_keeps_slim_workspace_interface(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("alpha", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "WORKSPACE_INTERFACE.md").write_text("# Seed\n", encoding="utf-8")

            paths = WorkspacePaths(projects_root=root, domain_project="alpha")
            paths.ensure_dirs()

            capture = (
                "[FILE:alpha/lib/python/mxy/alpha/Greeter.py]\n"
                '"""Greeter module."""\n\n'
                "class Greeter:\n"
                '    """Simple greeter."""\n'
                "    def greet(self, name: str = 'world') -> str:\n"
                "        return f'hello {name}'\n"
                "[/FILE:alpha/lib/python/mxy/alpha/Greeter.py]\n"
            )
            with contextlib.redirect_stdout(io.StringIO()):
                status, body = HodoBridgeHandler.execute_ingest(
                    paths,
                    capture,
                    source_label="test-lazy-ingest",
                    run_tests=False,
                )
            self.assertEqual(status, 200, msg=str(body))
            self.assertTrue(body["ok"])
            self.assertEqual(body["timings_ms"]["bundle_ms"], 0)

            slim_bundle = root / "alpha" / "alpha_bundle.txt"
            all_bundle = root / "alpha" / "alpha_bundle_all.txt"
            self.assertFalse(slim_bundle.exists())
            self.assertFalse(all_bundle.exists())

            ws_iface = (root / "WORKSPACE_INTERFACE.md").read_text(encoding="utf-8")
            self.assertIn("- greet(name='world')", ws_iface)
            self.assertNotIn("name: str = 'world'", ws_iface)

            p_status, p_body = HodoBridgeHandler.execute_pack_request(
                paths,
                ["@bundle:alpha"],
                mode="individual",
            )
            self.assertEqual(p_status, 200, msg=str(p_body))
            self.assertTrue(slim_bundle.is_file())
            self.assertTrue(all_bundle.is_file())
            self.assertIn("class Greeter:", slim_bundle.read_text(encoding="utf-8"))

    def test_per_chat_sharded_logs_cli_isolation_project_results_and_req_banners(self) -> None:
        import subprocess
        from typing import Any, Dict
        from unittest.mock import patch
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
        from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "hcip"):
                for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            test_pkg = root / "tasks" / "tests" / "python" / "mxy" / "tasks"
            test_pkg.mkdir(parents=True, exist_ok=True)
            mini_p = test_pkg / "TestMini.py"
            mini_p.write_text("import unittest\nclass TestMini(unittest.TestCase):\n    def test_pass(self) -> None:\n        self.assertEqual(7 + 5, 12)\n", encoding="utf-8")

            class _FastMiniRunner(SeatbeltTestRunner):
                def __init__(self, paths_obj: WorkspacePaths) -> None:
                    def _exec(argv: list, **_kw: Any) -> subprocess.CompletedProcess:
                        src = mini_p.read_text(encoding="utf-8")
                        if "bridge_expected_v128" in src:
                            return subprocess.CompletedProcess(
                                argv, 1,
                                stdout="FAIL: Mini.fail_non_verbose\nAssertionError: 'bridge_expected_v128' != 'bridge_actual_v128'\n",
                                stderr="",
                            )
                        return subprocess.CompletedProcess(argv, 0, stdout="Mini\n  pass 100 us .\nOK\n", stderr="")

                    super().__init__(paths_obj, allow_unsandboxed_fallback=True, run_cmd=_exec)

            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            srv = HodoBridgeHandler.create_server(paths, host="127.0.0.1", port=0, verbose=False)
            base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            th.start()

            def http_get(route: str) -> Dict[str, Any]:
                req = urllib.request.Request(f"{base_url}{route}", headers={"Origin": "https://gemini.google.com"}, method="GET")
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            def http_post(route: str, payload: Dict[str, Any]) -> Dict[str, Any]:
                req = urllib.request.Request(
                    f"{base_url}{route}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": "https://gemini.google.com", HodoBridgeHandler.CLIENT_HEADER: "gemx-test"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
            buf = io.StringIO()
            try:
                with patch.object(HodoBridgeHandler, "SeatbeltTestRunner", _FastMiniRunner, create=True), contextlib.redirect_stdout(buf):
                    self.assertEqual(http_get("/ping")["version"], HodoBridgeHandler.BRIDGE_VERSION)
                    _FastMiniRunner(paths).run_suite(target_projects=["tasks"], run_static_checks=False, persist_logs=True)
                    self.assertTrue(paths.last_test_run_path.is_file())

                    self.assertIsNone(http_get("/status?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha")["last_test_run"])
                    out_a_init = http_get("/test-output?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha")
                    self.assertIsNone(out_a_init["meta"])
                    self.assertFalse(out_a_init["exists"])

                    rt_a = http_post("/run-tests", {"projects": ["tasks"], "run_static_checks": False, "include_output": True, "session_id": "gemx:101", "tab_id": 101, "chat_scope": "/app/chat_alpha"})
                    self.assertTrue(rt_a["ok"] and rt_a["test_result"]["project_results"]["tasks"]["ok"])

                    self.assertIsNone(http_get("/status?session_id=gemx%3A202&tab_id=202&chat_scope=%2Fapp%2Fchat_beta")["last_test_run"])
                    out_b = http_get("/test-output?session_id=gemx%3A202&tab_id=202&chat_scope=%2Fapp%2Fchat_beta")
                    self.assertIsNone(out_b["meta"])
                    self.assertFalse(out_b["exists"])
                    self.assertIsNone(http_get("/status?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_gamma")["last_test_run"])
                    self.assertIsNotNone(http_get("/status?session_id=cli%3Alocal")["last_test_run"])

                    st_a_after = http_get("/status?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha")
                    self.assertIsNotNone(st_a_after["last_test_run"])
                    self.assertFalse(st_a_after["last_test_run"]["acknowledged"])
                    ack_res = http_post("/ack-test-run", {"mtime": st_a_after["last_test_run"]["mtime"], "session_id": "gemx:101", "tab_id": 101, "chat_scope": "/app/chat_alpha"})
                    self.assertTrue(ack_res["updated"] and ack_res["meta"]["acknowledged"])

                    mini_p.write_text("import unittest\nclass TestMini(unittest.TestCase):\n    def test_fail_non_verbose(self) -> None:\n        self.assertEqual('bridge_expected_v128', 'bridge_actual_v128')\n", encoding="utf-8")
                    rt_fail = http_post("/run-tests", {"projects": ["tasks"], "run_static_checks": False})
                    self.assertTrue(rt_fail["ok"] and not rt_fail["test_result"]["ok"])
            finally:
                BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
                srv.shutdown()
                srv.server_close()

            captured = buf.getvalue()
            self.assertNotIn("GET /ping", captured)
            self.assertNotIn("GET /status", captured)
            for token in (
                "START GET /test-output (scope=app_chat_alpha)]",
                "DONE GET /test-output -> 200",
                "START POST /run-tests (scope=app_chat_alpha)]",
                "DONE POST /run-tests -> 200 (PASS 1p,",
                "| === FAILING HARNESS: tasks ===",
                "bridge_expected_v128",
            ):
                self.assertIn(token, captured)

class TestHodoBridgeHandlerSprint2crShardsAndBanners(unittest.TestCase):
    """Verify Sprint 2C-R per-chat test log sharding, project_results, v1.12.6, and hodo-req banners."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)

        runner_src = (PROJECT_ROOT / "bin" / "run_tests.py").read_text(encoding="utf-8")
        (self.root / "tasks" / "bin" / "run_tests.py").write_text(runner_src, encoding="utf-8")
        test_pkg = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        test_pkg.mkdir(parents=True, exist_ok=True)
        (test_pkg / "__init__.py").write_text("", encoding="utf-8")
        (test_pkg / "TestMini.py").write_text(
            "import unittest\n"
            "class TestMini(unittest.TestCase):\n"
            "    def test_pass(self) -> None:\n"
            "        self.assertEqual(7 + 5, 12)\n",
            encoding="utf-8",
        )
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.paths.ensure_dirs()
        self.server = HodoBridgeHandler.create_server(
            self.paths, host="127.0.0.1", port=0, verbose=False
        )
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _http_get(self, route: str) -> Dict[str, Any]:
        import urllib.request

        req = urllib.request.Request(
            f"{self.base_url}{route}",
            headers={"Origin": "https://gemini.google.com"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _http_post(self, route: str, body: Dict[str, Any]) -> Dict[str, Any]:
        import urllib.request

        raw = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{route}",
            data=raw,
            headers={
                "Content-Type": "application/json",
                "Origin": "https://gemini.google.com",
                HodoBridgeHandler.CLIENT_HEADER: "gemx-test",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_per_chat_sharded_logs_cli_isolation_project_results_and_req_banners(self) -> None:
        from mxy.tasks.BridgeRequestLogFormatter import BridgeRequestLogFormatter
        from mxy.tasks.SeatbeltTestRunner import SeatbeltTestRunner

        BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                ping = self._http_get("/ping")
                self.assertEqual(ping["version"], HodoBridgeHandler.BRIDGE_VERSION)

                SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True).run_suite(
                    target_projects=["tasks"], run_static_checks=False, persist_logs=True
                )
                self.assertTrue(self.paths.last_test_run_path.is_file())

                st_a_init = self._http_get(
                    "/status?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha"
                )
                self.assertIsNone(st_a_init["last_test_run"])
                out_a_init = self._http_get(
                    "/test-output?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha"
                )
                self.assertIsNone(out_a_init["meta"])
                self.assertFalse(out_a_init["exists"])

                rt_a = self._http_post(
                    "/run-tests",
                    {
                        "projects": ["tasks"],
                        "run_static_checks": False,
                        "include_output": True,
                        "session_id": "gemx:101",
                        "tab_id": 101,
                        "chat_scope": "/app/chat_alpha",
                    },
                )
                self.assertTrue(rt_a["ok"])
                self.assertTrue(rt_a["test_result"]["project_results"]["tasks"]["ok"])

                st_b = self._http_get(
                    "/status?session_id=gemx%3A202&tab_id=202&chat_scope=%2Fapp%2Fchat_beta"
                )
                self.assertIsNone(st_b["last_test_run"])
                out_b = self._http_get(
                    "/test-output?session_id=gemx%3A202&tab_id=202&chat_scope=%2Fapp%2Fchat_beta"
                )
                self.assertIsNone(out_b["meta"])
                self.assertFalse(out_b["exists"])

                st_a_after = self._http_get(
                    "/status?session_id=gemx%3A101&tab_id=101&chat_scope=%2Fapp%2Fchat_alpha"
                )
                self.assertIsNotNone(st_a_after["last_test_run"])
                self.assertFalse(st_a_after["last_test_run"]["acknowledged"])
                ack_res = self._http_post(
                    "/ack-test-run",
                    {
                        "mtime": st_a_after["last_test_run"]["mtime"],
                        "session_id": "gemx:101",
                        "tab_id": 101,
                        "chat_scope": "/app/chat_alpha",
                    },
                )
                self.assertTrue(ack_res["updated"])
                self.assertTrue(ack_res["meta"]["acknowledged"])
        finally:
            BridgeRequestLogFormatter.reset_state(start_seq=0, restore_stdout=True)

        captured = buf.getvalue()
        self.assertNotIn("GET /ping", captured)
        self.assertNotIn("GET /status", captured)
        self.assertIn("[gemclaw-req #1 a START GET /test-output (scope=app_chat_alpha)]", captured)
        self.assertIn("[gemclaw-req #1 a DONE GET /test-output -> 200", captured)
        self.assertIn("[gemclaw-req #2 b START POST /run-tests (scope=app_chat_alpha)]", captured)
        self.assertIn("  b| ", captured)
        self.assertIn("[gemclaw-req #2 b DONE POST /run-tests -> 200 (PASS 1p,", captured)

class TestHodoBridgeHandlerPromptRegistryRoute(unittest.TestCase):
    """Verify GET /prompt-registry serves AGENTS.md, runtime profiles, and error guards."""

    def test_get_prompt_registry_returns_profiles_projects_and_400_on_bad_params(self) -> None:
        import json
        import threading
        import urllib.error
        import urllib.request

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(
                    f"# {proj} Agent Directives\n\n- Keep one class per file.\n",
                    encoding="utf-8",
                )
            (root / "AGENTS.md").write_text("# Root Workspace Directives\n", encoding="utf-8")
            prof_dir = root / "config" / "prompts" / "profiles"
            prof_dir.mkdir(parents=True, exist_ok=True)
            for pid in ("gemini_web", "openclaw_api", "local_farm"):
                (prof_dir / f"{pid}.md").write_text(f"# Profile {pid}\n", encoding="utf-8")

            paths = WorkspacePaths(projects_root=root, domain_project="tasks")
            paths.ensure_dirs()
            srv = HodoBridgeHandler.create_server(paths, host="127.0.0.1", port=0)
            port = srv.server_address[1]

            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                url = f"http://127.0.0.1:{port}/prompt-registry?profile=gemini_web&projects=tasks"
                with urllib.request.urlopen(url, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertTrue(data["hygiene"]["ok"])
                self.assertEqual(data["active_profile"]["profile_id"], "gemini_web")
                self.assertEqual(list(data["projects"].keys()), ["tasks"])
                self.assertIn("tasks/docs/AGENTS.md", data["composed_briefing"]["included_files"])

                bad_url = f"http://127.0.0.1:{port}/prompt-registry?profile=unknown_prof"
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_url, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()

class TestHodoBridgeHandlerPresetRoutes(unittest.TestCase):
    """Verify GET /presets and POST /seed-preset HTTP routes and optional-file safety."""

    def test_get_presets_and_post_seed_preset_pack_cleanly_without_400_on_absent_optionals(
        self,
    ) -> None:
        import json as _json
        import threading
        import urllib.error
        import urllib.request

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(
                    f"# {proj} directives\n", encoding="utf-8"
                )
                (root / proj / "lib" / "python" / "mxy" / proj).mkdir(parents=True, exist_ok=True)
                (root / proj / "lib" / "python" / "mxy" / proj / "Unit.py").write_text(
                    "class Unit:\n    def run(self) -> int:\n        return 1\n",
                    encoding="utf-8",
                )
            (root / "AGENTS.md").write_text("# Root directives\n", encoding="utf-8")

            paths = WorkspacePaths(projects_root=root, domain_project="tasks")
            paths.ensure_dirs()
            srv = HodoBridgeHandler.create_server(paths, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/presets?project=tasks", timeout=5
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    listed = _json.loads(resp.read().decode("utf-8"))
                    resp.close()
                self.assertTrue(listed["ok"])
                self.assertEqual([p["tier"] for p in listed["presets"]], ["baseline", "dev", "comprehensive"])

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/seed-preset",
                    data=_json.dumps(
                        {
                            "project": "qs",
                            "tier": "comprehensive",
                            "steering_note": "Verify union merges.",
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        HodoBridgeHandler.CLIENT_HEADER: "gemx-v1",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as s_resp:
                    self.assertEqual(s_resp.status, 200)
                    seeded = _json.loads(s_resp.read().decode("utf-8"))
                    s_resp.close()
                self.assertTrue(seeded["ok"])
                self.assertEqual(seeded["preset"]["id"], "qs:comprehensive")
                self.assertIn("@data:qs", seeded["skipped_optional"])
                self.assertEqual(len(seeded["file_specs"]), 1)
                self.assertIn("Verify union merges.", seeded["prompt"])

                bad_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/seed-preset",
                    data=_json.dumps({"preset_id": "missing_preset"}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        HodoBridgeHandler.CLIENT_HEADER: "gemx-v1",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as err_ctx:
                    urllib.request.urlopen(bad_req, timeout=5)
                self.assertEqual(err_ctx.exception.code, 404)
                err_ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
