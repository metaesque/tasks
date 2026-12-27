"""Unit tests for mxy.tasks.BridgePackAndWorkspaceRoutes /pack, /read-files, & HTTP dispatch."""

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes  # noqa: E402
from mxy.tasks.KvPadBuilder import KvPadBuilder  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402
from mxy.tasks.WorkspaceSessionBroker import WorkspaceSessionBroker  # noqa: E402


class _FakeBridgeHandler:
    """Minimal HTTP handler double capturing JSON responses and session broker reads."""

    def __init__(self, paths: WorkspacePaths) -> None:
        self.paths = paths
        self.verbose = False
        self.downloads_dir: Optional[Path] = None
        self.broker = WorkspaceSessionBroker(paths)
        self.responses: List[Tuple[int, Dict[str, Any], str]] = []

    def _get_session_broker(self, _paths: WorkspacePaths) -> WorkspaceSessionBroker:
        return self.broker

    def _send_json(self, status_code: int, payload: Dict[str, Any], origin: str = "") -> None:
        self.responses.append((status_code, payload, origin))


class TestBridgePackAndWorkspaceRoutes(unittest.TestCase):
    """Verifies multi-file packing, EOF KV pads, disambiguation, #Symbol slicing, and dispatch."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "beta", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
            (self.root / proj / "docs" / "AGENTS.md").write_text(
                f"# {proj} Agents\n", encoding="utf-8"
            )
        (self.root / "AGENTS.md").write_text("# Workspace Agents\n", encoding="utf-8")
        (self.root / "config" / "prompts").mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "prompts" / "hello.md").write_text("Hi\n", encoding="utf-8")

        calc_py = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Calc.py"
        calc_py.parent.mkdir(parents=True, exist_ok=True)
        calc_py.write_text(
            '"""Calculator."""\n\n'
            "class Calc:\n"
            '    """Math helper."""\n\n'
            "    def add(self, a: int, b: int) -> int:\n"
            '        """Add two ints."""\n'
            "        return a + b\n",
            encoding="utf-8",
        )
        (self.root / "alpha" / "data" / "pixel.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_pack_auto_appends_file_eof_pad_and_individual_preserves_raw_files(self) -> None:
        code_auto, res_auto = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=[
                "alpha/docs/AGENTS.md",
                "beta/docs/AGENTS.md",
                "alpha/data/pixel.png",
            ],
            mode="auto",
            pack_name="pair_pack.txt",
        )
        self.assertEqual(code_auto, 200)
        self.assertTrue(res_auto["packed"])
        self.assertEqual(len(res_auto["file_specs"]), 2)
        pack_spec = res_auto["file_specs"][0]
        self.assertEqual(pack_spec["name"], "pair_pack.txt")
        self.assertTrue(str(pack_spec.get("localPath") or "").startswith("/"))
        self.assertEqual(Path(pack_spec["localPath"]), (self.root / res_auto["pack_rel_path"]).resolve())
        self.assertIsNotNone(res_auto["file_pad"])
        self.assertEqual(len(res_auto["file_pads"]), 1)
        self.assertEqual(pack_spec["file_pad"], res_auto["file_pad"])
        self.assertEqual(pack_spec["file_pad"]["file_id"], "F1")
        self.assertEqual(len(pack_spec["file_pad"]["slots"]), 8)
        self.assertTrue(pack_spec["content"].endswith(pack_spec["file_pad"]["pad_line"] + "\n"))

        written_disk_pack = (self.root / res_auto["pack_rel_path"]).read_text(encoding="utf-8")
        self.assertEqual(written_disk_pack, pack_spec["content"])
        parsed_pads = KvPadBuilder.parse_file_eof_pads(written_disk_pack)
        self.assertEqual(len(parsed_pads), 1)
        self.assertEqual(parsed_pads[0]["slots"], pack_spec["file_pad"]["slots"])

        self.assertEqual(res_auto["file_specs"][1]["encoding"], "base64")
        self.assertEqual(res_auto["file_specs"][1]["mimeType"], "image/png")
        self.assertEqual(res_auto["file_specs"][1].get("localPath"), str((self.root / "alpha/data/pixel.png").resolve()))

        code_ind, res_ind = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=["alpha/docs/AGENTS.md", "beta/docs/AGENTS.md"],
            mode="individual",
        )
        self.assertEqual(code_ind, 200)
        self.assertFalse(res_ind["packed"])
        self.assertIsNone(res_ind["file_pad"])
        self.assertEqual(res_ind["file_pads"], [])
        names = [s["name"] for s in res_ind["file_specs"]]
        self.assertEqual(names, ["alpha__docs__AGENTS.md", "beta__docs__AGENTS.md"])

        many_files: List[str] = []
        for idx in range(10):
            rel = f"alpha/data/f_{idx}.txt"
            (self.root / rel).write_text(f"item {idx}\n", encoding="utf-8")
            many_files.append(rel)
        code_cap, res_cap = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths, raw_files=many_files, mode="individual"
        )
        self.assertEqual(code_cap, 400)
        self.assertIn("tray limit", res_cap["error"])

    def test_execute_pack_request_binary_media(self) -> None:
        m4a_a = self.root / "alpha" / "data" / "chunk_01.m4a"
        m4a_b = self.root / "beta" / "data" / "chunk_01.m4a"
        mp3_p = self.root / "alpha" / "data" / "call.mp3"
        wav_p = self.root / "alpha" / "data" / "voice.wav"
        pdf_p = self.root / "beta" / "data" / "quote.pdf"
        m4a_a.write_bytes(b"\x00\x00\x00\x18ftypM4A \xff\xfealpha")
        m4a_b.write_bytes(b"\x00\x00\x00\x18ftypM4A \xff\xfebeta")
        mp3_p.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb")
        wav_p.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        pdf_p.write_bytes(b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n")

        code_mix, res_mix = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=[
                "alpha/docs/AGENTS.md",
                "beta/docs/AGENTS.md",
                "alpha/data/chunk_01.m4a",
                "beta/data/chunk_01.m4a",
                "alpha/data/call.mp3",
                "alpha/data/voice.wav",
                "beta/data/quote.pdf",
                "alpha/data/pixel.png",
            ],
            mode="pack",
            pack_name="corpus_mix.txt",
        )
        self.assertEqual(code_mix, 200)
        self.assertTrue(res_mix["packed"])
        specs = res_mix["file_specs"]
        self.assertEqual(len(specs), 7)

        text_pack = specs[0]
        self.assertEqual(text_pack["name"], "corpus_mix.txt")
        self.assertEqual(text_pack["packed_constituent_count"], 2)

        by_rel = {s["rel_path"]: s for s in specs[1:]}
        expected_media = {
            "alpha/data/chunk_01.m4a": ("alpha__data__chunk_01.m4a", "audio/mp4"),
            "beta/data/chunk_01.m4a": ("beta__data__chunk_01.m4a", "audio/mp4"),
            "alpha/data/call.mp3": ("call.mp3", "audio/mpeg"),
            "alpha/data/voice.wav": ("voice.wav", "audio/wav"),
            "beta/data/quote.pdf": ("quote.pdf", "application/pdf"),
        }
        for rel_key, (exp_name, exp_mime) in expected_media.items():
            sp = by_rel[rel_key]
            self.assertEqual(sp["name"], exp_name)
            self.assertEqual(sp["mime_type"], exp_mime)
            self.assertEqual(sp["mimeType"], exp_mime)
            self.assertIs(sp["is_binary"], True)
            self.assertEqual(sp["raw_url"], f"/raw-file?rel_path={rel_key}")
            self.assertGreater(sp["size_bytes"], 0)
            self.assertNotIn("content", sp)

        png_spec = by_rel["alpha/data/pixel.png"]
        self.assertEqual(png_spec["encoding"], "base64")
        self.assertIn("content", png_spec)

        code_only_bin, res_only_bin = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=["alpha/data/call.mp3"],
            mode="auto",
        )
        self.assertEqual(code_only_bin, 200)
        self.assertFalse(res_only_bin["packed"])
        self.assertEqual(len(res_only_bin["file_specs"]), 1)
        self.assertIs(res_only_bin["file_specs"][0]["is_binary"], True)

    def test_read_files_symbol_slices_missing_entries_and_http_session_recording(self) -> None:
        code_rf, res_rf = BridgePackAndWorkspaceRoutes.execute_read_files_request(
            self.paths,
            raw_files=[
                "alpha/lib/python/mxy/alpha/Calc.py#Calc.add",
                "alpha/lib/python/mxy/alpha/Calc.py#Calc.missing",
                "alpha/docs/NONEXISTENT.md",
            ],
        )
        self.assertEqual(code_rf, 200)
        self.assertEqual(res_rf["missing_files"], ["alpha/docs/NONEXISTENT.md"])
        self.assertEqual(
            res_rf["missing_symbols"],
            ["alpha/lib/python/mxy/alpha/Calc.py#Calc.missing"],
        )
        found_slice = res_rf["files"][0]
        self.assertTrue(found_slice["symbol_found"])
        self.assertIn("return a + b", found_slice["content"])

        code_bin, _ = BridgePackAndWorkspaceRoutes.execute_read_files_request(
            self.paths, raw_files=["alpha/data/pixel.png"]
        )
        self.assertEqual(code_bin, 400)

        handler = _FakeBridgeHandler(self.paths)
        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_get_route(
                handler, "/prompts", {}, "https://gemini.google.com", 11
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)

        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/pack",
                {"files": ["AGENTS.md"], "mode": "pack", "pack_name": "single_pack.txt"},
                "https://gemini.google.com",
                req_session_id="gemx:42",
                req_tab_id=42,
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertIsNotNone(handler.responses[-1][1]["file_pad"])

        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/read-file",
                {"rel_path": "AGENTS.md"},
                "https://gemini.google.com",
                req_session_id="gemx:42",
                req_tab_id=42,
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        snap = handler.broker.get_session_snapshot("gemx:42")
        self.assertIn("AGENTS.md", snap["read_files"])

    def test_count_tokens_single_batch_turn_parts_and_validation_errors(self) -> None:
        """Verifies POST /count-tokens across single text, batch list, turn parts, and 400s."""
        handler = _FakeBridgeHandler(self.paths)
        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/count-tokens",
                {"text": "hello clean room world"},
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertGreater(handler.responses[-1][1]["tokens"], 0)
        self.assertIn("token_count_source", handler.responses[-1][1])

        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/count-tokens",
                {"texts": ["alpha beta", "", "gamma delta"]},
                "https://gemini.google.com",
            )
        )
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertEqual(len(handler.responses[-1][1]["counts"]), 3)
        self.assertEqual(handler.responses[-1][1]["counts"][1], 0)

        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/count-tokens",
                {
                    "prompt_markdown": "prompt text",
                    "thinking_markdown": "thought outline",
                    "response_markdown": "response body",
                },
                "https://gemini.google.com",
            )
        )
        turn_pay = handler.responses[-1][1]
        self.assertEqual(handler.responses[-1][0], 200)
        self.assertEqual(
            turn_pay["total_tokens"],
            turn_pay["prompt_tokens"] + turn_pay["thinking_tokens"] + turn_pay["response_tokens"],
        )

        code_bad, _ = BridgePackAndWorkspaceRoutes.execute_count_tokens_request(
            self.paths, {}
        )
        self.assertEqual(code_bad, 400)
        code_bad_list, _ = BridgePackAndWorkspaceRoutes.execute_count_tokens_request(
            self.paths, {"texts": "not-a-list"}
        )
        self.assertEqual(code_bad_list, 400)

    def test_seed_preset_version_disambiguation_and_reads(self) -> None:
        """Verifies project.json disambiguation and /seed-preset session Read Set."""
        (self.root / "alpha" / "project.json").write_text(
            '{"name": "alpha", "version": "0.1.0"}\n', encoding="utf-8"
        )
        (self.root / "alpha" / "docs" / "CHANGELOG.md").write_text(
            "# Alpha Changelog\n", encoding="utf-8"
        )
        code_ind, res_ind = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=["alpha/project.json"],
            mode="individual",
        )
        self.assertEqual(code_ind, 200)
        self.assertEqual(res_ind["file_specs"][0]["name"], "alpha__project.json")
        self.assertEqual(res_ind["file_specs"][0]["safeName"], "alpha__project.json.txt")

        handler = _FakeBridgeHandler(self.paths)
        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/seed-preset",
                {"project": "alpha", "tier": "version"},
                "https://gemini.google.com",
                req_session_id="gemx:99",
                req_tab_id=99,
            )
        )
        st_code, payload, _origin = handler.responses[-1]
        self.assertEqual(st_code, 200, msg=str(payload))
        self.assertEqual(payload["preset"]["id"], "alpha:version")
        self.assertIn("alpha/docs/CHANGELOG.md", payload["resolved_files"])
        self.assertIn("tasks/data/.packs/version_preflight_alpha.md", payload["resolved_files"])
        snap = handler.broker.get_session_snapshot("gemx:99")
        self.assertIn("alpha/project.json", snap["read_files"])
        self.assertIn("alpha/docs/CHANGELOG.md", snap["read_files"])
        self.assertIn("tasks/data/.packs/version_preflight_alpha.md", snap["read_files"])

    def test_execute_pack_request_headroom_and_guard(self) -> None:
        """Stamps [OO-HEADROOM] on packed code banners and returns 300 KB guard metadata."""
        monolith_js = self.root / "alpha" / "lib" / "javascript" / "mxy" / "alpha" / "BigView.js"
        monolith_js.parent.mkdir(parents=True, exist_ok=True)
        monolith_js.write_text(
            "".join(f"// big view row {idx}\n" for idx in range(755)),
            encoding="utf-8",
        )
        calc_rel = "alpha/lib/python/mxy/alpha/Calc.py"
        js_rel = "alpha/lib/javascript/mxy/alpha/BigView.js"

        code_pk, res_pk = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=[calc_rel, js_rel, "alpha/docs/AGENTS.md"],
            mode="pack",
            pack_name="code_hdr.txt",
        )
        self.assertEqual(code_pk, 200)
        self.assertEqual(res_pk["continuation_cap_bytes"], 245_760)
        self.assertEqual(res_pk["turn1_rollback_guard_bytes"], 307_200)
        self.assertFalse(res_pk["over_turn1_rollback_guard"])
        self.assertIsNone(res_pk["rollback_warning"])
        self.assertGreater(res_pk["constituent_bytes"][calc_rel], 0)
        self.assertGreater(res_pk["constituent_bytes"][js_rel], 0)
        pack_buf = res_pk["file_specs"][0]["content"]
        py_tag = "[OO-HEADROOM: 8 / 750L (+742 max net lines)]"
        js_tag = "[OO-HEADROOM: 755 / 750L (+0 max net lines -- FROZEN MONOLITH)]"
        self.assertTrue(
            py_tag in pack_buf,
            f"Missing {py_tag!r} in {len(pack_buf)}B (head={pack_buf[:120]!r})",
        )
        self.assertTrue(
            js_tag in pack_buf,
            f"Missing {js_tag!r} in {len(pack_buf)}B (head={pack_buf[:120]!r})",
        )

        bulk_rel = "alpha/data/bulk_notes.txt"
        (self.root / bulk_rel).write_text("x" * 310_000 + "\n", encoding="utf-8")
        code_big, res_big = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=[calc_rel, bulk_rel],
            mode="pack",
            pack_name="over_300k.txt",
        )
        self.assertEqual(code_big, 200)
        self.assertTrue(res_big["over_continuation_cap"])
        self.assertTrue(res_big["over_turn1_rollback_guard"])
        self.assertGreater(res_big["total_pack_bytes"], 307_200)
        warn_txt = str(res_big["rollback_warning"] or "")
        self.assertTrue("300 KB" in warn_txt and "240 KB" in warn_txt)

    def test_execute_pack_request_prune_routers(self) -> None:
        """Deduplicates root/inventory routers on opt-in while preserving defaults."""
        fixtures = {
            "WORKSPACE_INTERFACE.md": 165_000,
            "WORKSPACE_INVENTORY.md": 95_000,
            "alpha/docs/INTERFACE.md": 135_000,
            "alpha/docs/INVENTORY.md": 55_000,
            "alpha/data/extra_notes.md": 115_000,
            "alpha/lib/python/mxy/alpha/Target.py": 8_000,
        }
        for rel, sz in fixtures.items():
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("# " + ("z" * sz) + "\n", encoding="utf-8")

        req_files = [
            "AGENTS.md",
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_INVENTORY.md",
            "alpha/docs/AGENTS.md",
            "alpha/docs/INTERFACE.md",
            "alpha/docs/INVENTORY.md",
            "alpha/data/extra_notes.md",
            "alpha/lib/python/mxy/alpha/Target.py",
        ]

        code_def, res_def = BridgePackAndWorkspaceRoutes.execute_pack_request(
            self.paths,
            raw_files=req_files,
            mode="pack",
            pack_name="unpruned_seed.txt",
        )
        self.assertEqual(code_def, 200)
        self.assertEqual(res_def["pruned_files"], [])
        self.assertTrue(res_def["over_turn1_rollback_guard"])

        handler = _FakeBridgeHandler(self.paths)
        self.assertTrue(
            BridgePackAndWorkspaceRoutes.handle_post_route(
                handler,
                "/pack",
                {
                    "files": req_files,
                    "mode": "pack",
                    "pack_name": "pruned_seed.txt",
                    "dedupe_routers": True,
                    "active_files": ["alpha/lib/python/mxy/alpha/Target.py"],
                },
                "https://gemini.google.com",
            )
        )
        st_pr, res_pr, _ = handler.responses[-1]
        self.assertEqual(st_pr, 200)
        self.assertFalse(res_pr["over_continuation_cap"])
        self.assertFalse(res_pr["over_turn1_rollback_guard"])
        self.assertLessEqual(res_pr["total_pack_bytes"], 245_760)
        self.assertIn("alpha/docs/INTERFACE.md", res_pr["resolved_files"])
        self.assertIn(
            "alpha/lib/python/mxy/alpha/Target.py", res_pr["resolved_files"]
        )
        self.assertNotIn("WORKSPACE_INTERFACE.md", res_pr["resolved_files"])
        self.assertNotIn("WORKSPACE_INVENTORY.md", res_pr["resolved_files"])
        self.assertNotIn("alpha/docs/INVENTORY.md", res_pr["resolved_files"])
        self.assertIn("WORKSPACE_INTERFACE.md", res_pr["pruned_files"])
        self.assertIn("alpha/data/extra_notes.md", res_pr["pruned_files"])

    def test_batch_1a_collaborators_satisfy_oo_granularity_bounds(self) -> None:
        """Verifies pack, catalog, and read collaborators satisfy OO bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for leaf in (
            "BridgeWorkspaceCatalog.py",
            "BridgePackAndWorkspaceRoutes.py",
            "BridgePackSpecBuilder.py",
            "BridgeRawFileService.py",
            "BridgeSecurityGateInspector.py",
            "BridgeReadFilesService.py",
            "KvPadBuilder.py",
            "PackHeadroomGuard.py",
        ):
            src_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / leaf
            violations = verifier.inspect_python_file(
                f"tasks/lib/python/mxy/tasks/{leaf}",
                src_file.read_text(encoding="utf-8"),
            )
            self.assertEqual(violations, [], msg=f"Violations in {leaf}: {violations}")


if __name__ == "__main__":
    unittest.main()
