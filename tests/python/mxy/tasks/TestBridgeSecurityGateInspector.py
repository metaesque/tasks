"""Unit tests for mxy.tasks.BridgeSecurityGateInspector control-plane, token, & gates."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeSecurityGateInspector import BridgeSecurityGateInspector  # noqa: E402
from mxy.tasks.BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes  # noqa: E402
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog  # noqa: E402
from mxy.tasks.ExecQueueStore import ExecQueueStore  # noqa: E402
from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestBridgeSecurityGateInspector(unittest.TestCase):
    """Verifies protected control-plane gates, .exec_auth_token isolation, and HTTP gates."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inspect_high_risk_operations_auth(self) -> None:
        mk_path = self.root / "Makefile"
        allowlist_path = self.root / "config" / "probe" / "allowlist.json"
        blocks = {
            "FILE": [
                ("Makefile", mk_path, "all:\n\t@true\n"),
                ("config/probe/allowlist.json", allowlist_path, "{}\n"),
            ]
        }
        unauth = BridgeSecurityGateInspector.inspect_high_risk_operations(self.paths, blocks)
        rels_unauth = {f["rel_path"] for f in unauth}
        self.assertIn("Makefile", rels_unauth)
        self.assertIn("config/probe/allowlist.json", rels_unauth)

        scoped_auth = BridgeSecurityGateInspector.inspect_high_risk_operations(
            self.paths,
            blocks,
            authorized_control_plane_files=["Makefile", "config/probe/allowlist.json"],
        )
        rels_scoped = {f["rel_path"] for f in scoped_auth}
        self.assertNotIn("Makefile", rels_scoped)
        self.assertIn("config/probe/allowlist.json", rels_scoped)

    def test_is_protected_control_plane_path_tok(self) -> None:
        self.assertTrue(
            BridgeSecurityGateInspector.is_exec_auth_token_path(
                "tasks/data/.exec_auth_token"
            )
        )
        self.assertTrue(
            BridgeSecurityGateInspector.is_exec_auth_token_path(
                self.root / "tasks" / "data" / ".exec_auth_token"
            )
        )
        self.assertTrue(
            BridgeSecurityGateInspector.is_protected_control_plane_path(
                "tasks/data/.exec_auth_token"
            )
        )
        self.assertFalse(
            BridgeSecurityGateInspector.is_exec_auth_token_path(
                "tasks/data/.exec_queue/exec_queue.json"
            )
        )

    def test_evaluate_exec_queue_http_gate(self) -> None:
        tok = ExecQueueStore(self.paths).ensure_auth_token()
        self.assertIsNone(
            BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths, "run", None
            )
        )
        for ok_act in ("enqueue", "list", "peek"):
            self.assertIsNone(
                BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                    self.paths,
                    ok_act,
                    {
                        "Origin": "https://gemini.google.com",
                        "Sec-Fetch-Site": "cross-site",
                    },
                )
            )
        for bad_act in ("run", "send", "skip", "kill", "get", "show"):
            res_orig = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths,
                bad_act,
                {"Origin": "chrome-extension://abc", "X-Wmc-Exec-Token": tok},
            )
            self.assertIsNotNone(res_orig)
            self.assertEqual((res_orig or (0, {}))[0], 403)

            res_sfs = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths,
                bad_act,
                {"Sec-Fetch-Site": "none", "X-Wmc-Exec-Token": tok},
            )
            self.assertIsNotNone(res_sfs)
            self.assertEqual((res_sfs or (0, {}))[0], 403)

        for priv_act in ("run", "send", "skip", "kill"):
            no_tok = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths, priv_act, {}
            )
            self.assertEqual((no_tok or (0, {}))[0], 403)
            bad_tok = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths, priv_act, {"X-Wmc-Exec-Token": "deadbeef"}
            )
            self.assertEqual((bad_tok or (0, {}))[0], 403)
            ok_tok = BridgeSecurityGateInspector.evaluate_exec_queue_http_gate(
                self.paths, priv_act, {"X-Wmc-Exec-Token": tok}
            )
            self.assertIsNone(ok_tok)

    def test_extract_client_header_chelax(self) -> None:
        """Prefer X-Chatx-Client over legacy X-Chelax-Client and X-WMC-Hodo-Client."""
        self.assertEqual(
            BridgeSecurityGateInspector.extract_client_header({"x-chatx-client": "chatx-cli"}),
            ("X-Chatx-Client", "chatx-cli"),
        )
        self.assertEqual(
            BridgeSecurityGateInspector.extract_client_header(
                {"X-Chelax-Client": "chelax-v1", "X-Chatx-Client": "mxy-work-launch"}
            ),
            ("X-Chatx-Client", "mxy-work-launch"),
        )
        self.assertEqual(
            BridgeSecurityGateInspector.extract_client_header({"x-chelax-client": "chelax-cli"}),
            ("X-Chelax-Client", "chelax-cli"),
        )
        self.assertEqual(
            BridgeSecurityGateInspector.extract_client_header({"X-WMC-Hodo-Client": "gemx-v1"}),
            ("X-WMC-Hodo-Client", "gemx-v1"),
        )
        self.assertEqual(BridgeSecurityGateInspector.extract_client_header({}), (None, ""))

    def test_validate_client_header_accepts(self) -> None:
        """Accept X-Chatx-Client (chatx/mxy) and legacy headers while rejecting others."""
        for hdrs in (
            {"X-Chatx-Client": "chatx-v1"},
            {"X-Chatx-Client": "mxy-work-launch"},
            {"X-Chelax-Client": "chelax-cli"},
            {"X-Chelax-Client": "gemx-v1"},
            {"X-WMC-Hodo-Client": "hodo-emacs-cli"},
        ):
            ok, detail = BridgeSecurityGateInspector.validate_client_header(hdrs)
            self.assertTrue(ok, detail)
        ok_bad, err_bad = BridgeSecurityGateInspector.validate_client_header({"X-Chatx-Client": "evil-bot"})
        self.assertFalse(ok_bad)
        self.assertTrue("X-Chatx-Client" in err_bad and "X-Chelax-Client" in err_bad)

    def test_scan_python_high_risk_and_js_sh(self) -> None:
        py_risky = (
            "import shutil as sh\n"
            "import subprocess\n"
            "sh.rmtree('/tmp/x')\n"
            "subprocess.run(['sudo', 'ls'], shell=True)\n"
        )
        py_reasons = BridgeSecurityGateInspector.scan_python_high_risk(py_risky)
        self.assertIn("calls shutil.rmtree()", py_reasons)
        self.assertIn("calls subprocess.run() with shell!=False", py_reasons)
        self.assertIn("invokes 'sudo' via subprocess.run()", py_reasons)

        part_reasons = BridgeSecurityGateInspector.scan_python_high_risk(
            "def broken_chunk(\n    os.system('id')\n", allow_part_fallback=True
        )
        self.assertEqual(len(part_reasons), 1)

        js_comment_only = "// child_process.execSync('rm -rf /')\n/* eval('1') */\nconst ok = 1;\n"
        self.assertEqual(BridgeSecurityGateInspector.scan_js_high_risk(js_comment_only), [])

        js_risky = "import { execSync } from 'node:child_process';\nexecSync('ls');\n"
        self.assertIn(
            "invokes child_process exec/execSync",
            BridgeSecurityGateInspector.scan_js_high_risk(js_risky),
        )

        self.assertEqual(
            BridgeSecurityGateInspector.scan_shell_high_risk("# sudo rm -rf /\necho ok\n"), []
        )
        self.assertEqual(
            len(BridgeSecurityGateInspector.scan_shell_high_risk("rm -rf build\n")), 1
        )

    def test_evaluate_ingest_write_gates_rmtree_hint(self) -> None:
        """Verify 422 high-risk response includes tempfile.TemporaryDirectory hint on rmtree."""
        test_target = self.root / "alpha" / "tests" / "TestSample.py"
        rmtree_code = "import shutil\nshutil.rmtree('/tmp/demo')\n"
        gate_422 = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/tests/TestSample.py", test_target, rmtree_code)]},
            [],
            eff_sess=None,
            base_hashes=None,
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        self.assertIsNotNone(gate_422)
        assert gate_422 is not None
        self.assertEqual(gate_422[0], 422)
        self.assertTrue(gate_422[1]["high_risk_blocked"])
        self.assertIn("tempfile.TemporaryDirectory", gate_422[1]["error"])
        self.assertIn("tempfile.TemporaryDirectory", gate_422[1]["hint"])

        mk_target = self.root / "Makefile"
        mk_422 = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("Makefile", mk_target, "all:\n\t@true\n")]},
            [],
            eff_sess=None,
            base_hashes=None,
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        assert mk_422 is not None
        self.assertEqual(mk_422[0], 422)
        self.assertNotIn("tempfile.TemporaryDirectory", mk_422[1]["error"])
        self.assertNotIn("hint", mk_422[1])

    def test_check_base_hash_conflicts_and_gates(self) -> None:
        target = self.root / "alpha" / "lib" / "mod.py"
        target.write_text("x = 1\n", encoding="utf-8")
        orig_sha = BridgeWorkspaceCatalog.compute_sha12_text("x = 1\n")

        clean = BridgeSecurityGateInspector.check_base_hash_conflicts(
            [("alpha/lib/mod.py", target, "x = 2\n")],
            {"alpha/lib/mod.py": orig_sha},
        )
        self.assertEqual(clean, [])

        target.write_text("x = 99\n", encoding="utf-8")
        gate_409 = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/lib/mod.py", target, "x = 2\n")]},
            [],
            eff_sess="gemx:55",
            base_hashes={"alpha/lib/mod.py": orig_sha},
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        self.assertIsNotNone(gate_409)
        self.assertEqual(gate_409[0], 409)

        broker = BridgeSessionAndLeaseRoutes.get_session_broker(self.paths)
        broker.sync_session(session_id="gemx:99", turn_count=3, compacted=True, compacted_at_turn=3)
        comp_409 = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/lib/mod.py", target, "x = 3\n")]},
            [],
            eff_sess="gemx:99",
            base_hashes=None,
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        self.assertIsNotNone(comp_409)
        self.assertEqual(comp_409[0], 409)
        self.assertEqual(comp_409[1]["error_code"], "COMPACTION_STALE_CONTEXT")

    def test_guard_generated_doc_writes_strip_reject(self) -> None:
        """Reject standalone generated-doc writes and strip mixed blocks cleanly."""
        iface_p = self.root / "alpha" / "docs" / "INTERFACE.md"
        mod_p = self.root / "alpha" / "lib" / "ok.py"
        solo_gate = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/docs/INTERFACE.md", iface_p, "# hacked\n")]},
            [],
            eff_sess=None,
            base_hashes=None,
            symbol_base_hashes=None,
            force_overwrite=True,
            allow_high_risk=True,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        self.assertIsNotNone(solo_gate)
        assert solo_gate is not None
        self.assertEqual(solo_gate[0], 422)
        self.assertEqual(solo_gate[1]["error_code"], "GENERATED_DOC_WRITE_FORBIDDEN")

        mixed_blocks = {
            "FILE": [
                ("alpha/docs/INTERFACE.md", iface_p, "# hacked\n"),
                ("alpha/lib/ok.py", mod_p, "X = 1\n"),
            ],
            "PATCH": [("WORKSPACE_CLI.md", self.root / "WORKSPACE_CLI.md", "@@ replace H\nx")],
        }
        resolved = [("WORKSPACE_CLI.md", self.root / "WORKSPACE_CLI.md", "# x\n")]
        mixed_gate = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            mixed_blocks,
            resolved,
            eff_sess=None,
            base_hashes=None,
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
        )
        self.assertIsNone(mixed_gate)
        self.assertEqual([e[0] for e in mixed_blocks["FILE"]], ["alpha/lib/ok.py"])
        self.assertEqual(resolved, [])
        self.assertIn("WORKSPACE_CLI.md", mixed_blocks["STRIPPED_GENERATED_DOCS"])

    def test_evaluate_ingest_write_gates_provenance(self) -> None:
        """Fast-forward safe writers and report exact writer provenance on 409."""
        target = self.root / "alpha" / "lib" / "shared.py"
        target.write_text("v = 1\n", encoding="utf-8")
        orig_sha12 = BridgeWorkspaceCatalog.compute_sha12_text("v = 1\n")
        attr_ledger = FileAttributionLedger(self.paths)

        target.write_text("v = 2\n", encoding="utf-8")
        attr_ledger.record_writes(
            ["alpha/lib/shared.py"],
            writer_kind=FileAttributionLedger.WRITER_SYNC_VENDOR,
        )
        base_map = {"alpha/lib/shared.py": orig_sha12}
        ff_ok = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/lib/shared.py", target, "v = 3\n")]},
            [],
            eff_sess="gemx:12",
            base_hashes=base_map,
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
            sprint_id="SP-ACTIVE",
        )
        self.assertIsNone(ff_ok)
        self.assertNotEqual(base_map["alpha/lib/shared.py"], orig_sha12)

        target.write_text("v = 99\n", encoding="utf-8")
        attr_ledger.record_writes(
            ["alpha/lib/shared.py"],
            writer_kind=FileAttributionLedger.WRITER_SPRINT_INGEST,
            sprint_id="SP-FOREIGN",
            chat_scope="/app/foreign88",
            batch_id="b4",
            turn=6,
        )
        conflict_409 = BridgeSecurityGateInspector.evaluate_ingest_write_gates(
            self.paths,
            {"FILE": [("alpha/lib/shared.py", target, "v = 100\n")]},
            [],
            eff_sess="gemx:12",
            base_hashes={"alpha/lib/shared.py": orig_sha12},
            symbol_base_hashes=None,
            force_overwrite=False,
            allow_high_risk=False,
            authorized_control_plane_files=None,
            is_verbose=False,
            sprint_id="SP-ACTIVE",
        )
        self.assertIsNotNone(conflict_409)
        assert conflict_409 is not None
        self.assertEqual(conflict_409[0], 409)
        prov = conflict_409[1]["conflicts"][0]["writer_provenance"]
        self.assertTrue("writer=sprint_ingest" in prov, prov)
        self.assertTrue("sprint=SP-FOREIGN" in prov, prov)
        self.assertTrue("batch=b4" in prov, prov)
        self.assertTrue("turn=6" in prov, prov)
        self.assertTrue("SP-FOREIGN" in conflict_409[1]["error"])

    def test_inspect_python_file_oo_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeSecurityGateInspector.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BridgeSecurityGateInspector.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
