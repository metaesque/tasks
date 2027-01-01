"""Unit tests for mxy.tasks.BridgeReadFilesService #Symbol slices, caps, & OO bounds."""

import re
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

from mxy.tasks.BridgeReadFilesService import BridgeReadFilesService  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _TinyCapBridge:
    """Bridge configuration stub exercising 413 single-file and batch size caps."""

    MAX_READ_SINGLE_FILE_BYTES = 128
    MAX_READ_BATCH_BYTES = 96
    verbose = False


class TestBridgeReadFilesService(unittest.TestCase):
    """Verifies [READ] directive parsing, #Symbol extraction, unique packs, and OO bounds."""

    def setUp(self) -> None:
        """Create temporary project workspace fixture with sample Python module."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
        py_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Greeter.py"
        py_mod.parent.mkdir(parents=True, exist_ok=True)
        py_mod.write_text(
            '"""Greeter."""\n\n'
            "class Greeter:\n"
            '    """Friendly greeter."""\n\n'
            "    def greet(self, name: str) -> str:\n"
            '        """Return greeting."""\n'
            '        return f"Hello {name}"\n',
            encoding="utf-8",
        )
        self.paths = WorkspacePaths(projects_root=self.root)

    def tearDown(self) -> None:
        """Clean up temporary workspace directory."""
        self.tmp.cleanup()

    def test_collect_read_specs_and_traversal(self) -> None:
        """Reads #Symbol slices from raw [READ] blocks and rejects path traversal."""
        raw_block = (
            "[READ]\n"
            "alpha/lib/python/mxy/alpha/Greeter.py#Greeter.greet\n"
            "alpha/docs/MISSING.md\n"
            "[/READ]\n"
        )
        code, resp = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_text=raw_block
        )
        self.assertEqual(code, 200)
        self.assertEqual(resp["missing_files"], ["alpha/docs/MISSING.md"])
        self.assertTrue(resp["files"][0]["symbol_found"])
        self.assertIn("Hello {name}", resp["files"][0]["content"])

        bad_code, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=["../outside.txt"]
        )
        self.assertEqual(bad_code, 400)

    def test_execute_read_files_overlay(self) -> None:
        """Reads config/local and data/local overlay symlinks; blocks escapes."""
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            ov_root = base / "vault" / "local"
            outside = base / "outside"
            (ov_root / "config").mkdir(parents=True)
            (ov_root / "alpha" / "data").mkdir(parents=True)
            outside.mkdir(parents=True)
            (ov_root / "config" / "vault.md").write_text("# Config Vault\n", encoding="utf-8")
            (ov_root / "alpha" / "data" / "notes.md").write_text("Private note.\n", encoding="utf-8")
            (outside / "secret.txt").write_text("nope\n", encoding="utf-8")
            (ov_root / "config" / "escape.txt").symlink_to(outside / "secret.txt")
            (self.root / "config").mkdir(parents=True, exist_ok=True)
            (self.root / "config" / "local").symlink_to(
                ov_root / "config", target_is_directory=True
            )
            (self.root / "alpha" / "data" / "local").symlink_to(
                ov_root / "alpha" / "data", target_is_directory=True
            )

            with patch.dict("os.environ", {"METAXY_ROOT": str(base / "vault")}, clear=False):
                code, res = BridgeReadFilesService.execute_read_files_request(
                    self.paths,
                    raw_files=["config/local/vault.md", "alpha/data/local/notes.md"],
                    pack_result=False,
                )
                self.assertEqual(code, 200)
                by_rel = {f["rel_path"]: f["content"] for f in res["files"]}
                self.assertEqual(by_rel["config/local/vault.md"], "# Config Vault\n")
                self.assertEqual(by_rel["alpha/data/local/notes.md"], "Private note.\n")

                bad_code, _ = BridgeReadFilesService.execute_read_files_request(
                    self.paths, raw_files=["config/local/escape.txt"]
                )
                self.assertEqual(bad_code, 400)

    def test_execute_read_files_md_sections(self) -> None:
        """Extracts Markdown section and #preamble slices and flags missing sections."""
        md_rel = "alpha/docs/GUIDE.md"
        md_abs = self.root / md_rel
        md_abs.parent.mkdir(parents=True, exist_ok=True)
        md_abs.write_text(
            "# Guide\n\nGuide preamble text.\n\n## 1. Setup\n\n### 1.1 Local\n\nRun make test.\n",
            encoding="utf-8",
        )
        txt_rel = "alpha/docs/PLAIN.txt"
        (self.root / txt_rel).write_text("Plain text.\n", encoding="utf-8")

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=[
                f"{md_rel}#Guide >> #preamble",
                f"{md_rel}#Guide >> 1. Setup >> 1.1 Local",
                f"{md_rel}#Guide >> 1. Setup >> Missing",
            ],
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["missing_symbols"], [f"{md_rel}#Guide >> 1. Setup >> Missing"])
        by_spec = {f["requested_spec"]: f for f in res["files"]}
        pre = by_spec[f"{md_rel}#Guide >> #preamble"]
        self.assertTrue(pre["symbol_found"])
        self.assertEqual(pre["content"], "Guide preamble text.\n")
        sub = by_spec[f"{md_rel}#Guide >> 1. Setup >> 1.1 Local"]
        self.assertTrue(sub["symbol_found"])
        self.assertEqual(sub["content"], "### 1.1 Local\n\nRun make test.\n")

        bad_code, bad_res = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=[f"{txt_rel}#Guide"]
        )
        self.assertEqual(bad_code, 400)
        self.assertFalse(bad_res["ok"])

    def test_execute_read_files_caps_and_binary(self) -> None:
        """Enforces binary rejection plus 413 single-file and batch byte caps."""
        bin_file = self.root / "alpha" / "data" / "blob.bin"
        bin_file.write_bytes(b"\x00\x01\x02")
        code_bin, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/data/blob.bin"],
            is_text_file_fn=lambda p: p.suffix != ".bin",
        )
        self.assertEqual(code_bin, 400)

        big_file = self.root / "alpha" / "docs" / "big.md"
        big_file.write_text("x" * 200 + "\n", encoding="utf-8")
        code_single, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/docs/big.md"],
            bridge_cls=_TinyCapBridge,
        )
        self.assertEqual(code_single, 413)

        part_a = self.root / "alpha" / "docs" / "a.md"
        part_b = self.root / "alpha" / "docs" / "b.md"
        part_a.write_text("a" * 60 + "\n", encoding="utf-8")
        part_b.write_text("b" * 60 + "\n", encoding="utf-8")
        code_batch, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/docs/a.md", "alpha/docs/b.md"],
            bridge_cls=_TinyCapBridge,
        )
        self.assertEqual(code_batch, 413)

    def test_oo_granularity_bounds(self) -> None:
        """Verifies BridgeReadFilesService and ReadSliceExtractor satisfy OO bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for mod_name in ("BridgeReadFilesService.py", "ReadSliceExtractor.py"):
            src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / mod_name
            violations = verifier.inspect_python_file(
                f"tasks/lib/python/mxy/tasks/{mod_name}",
                src_path.read_text(encoding="utf-8"),
            )
            self.assertEqual(violations, [], msg=f"Violations in {mod_name}: {violations}")

    def test_execute_read_files_scoped_pack(self) -> None:
        """Emits read_t{turn}_{scope6}.txt packs with turn clamped >= 1."""
        from mxy.tasks.KvPadBuilder import KvPadBuilder

        large_a = self.root / "alpha" / "docs" / "slice_a.md"
        large_b = self.root / "alpha" / "docs" / "slice_b.md"
        large_a.parent.mkdir(parents=True, exist_ok=True)
        large_a.write_text("# Section A\n\n" + ("alpha line content\n" * 400), encoding="utf-8")
        large_b.write_text("# Section B\n\n" + ("bravo line content\n" * 400), encoding="utf-8")

        self.assertEqual(
            BridgeReadFilesService.format_scoped_pack_filename("read", "k", turn_number=0, scope_hint="/app/c1"),
            BridgeReadFilesService.format_scoped_pack_filename("read", "k", turn_number=-2, scope_hint="app_c1"),
        )
        self.assertRegex(
            BridgeReadFilesService.format_scoped_pack_filename("read", "k", turn_number=0, scope_hint="/app/c1"),
            r"^read_t1_[0-9a-f]{6}\.txt$",
        )

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/docs/slice_a.md", "alpha/docs/slice_b.md"],
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["packed"])
        spec0 = res["file_specs"][0]
        self.assertRegex(spec0["name"], r"^read_t1_[0-9a-f]{6}\.txt$")
        self.assertEqual(res["pack_rel_path"], f"tasks/data/.packs/{spec0['name']}")
        pads = KvPadBuilder.parse_file_eof_pads(spec0["content"])
        self.assertEqual(len(pads), 1)
        self.assertEqual(pads[0]["slots"], res["file_pad"]["slots"])
        disk_pack = self.paths.packs_dir / spec0["name"]
        self.assertTrue(disk_pack.is_file())
        self.assertIn(spec0["name"], res["formatted_reply"])

        _, res_repeat = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/docs/slice_a.md", "alpha/docs/slice_b.md"],
        )
        self.assertEqual(res_repeat["file_specs"][0]["name"], spec0["name"])

        _, res_t4 = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/docs/slice_a.md", "alpha/docs/slice_b.md"],
            turn_number=4,
            chat_scope="/app/chat_p2_alpha",
        )
        name_t4 = res_t4["file_specs"][0]["name"]
        self.assertTrue(re.match(r"^read_t4_[0-9a-f]{6}\.txt$", name_t4))
        self.assertNotEqual(name_t4, spec0["name"])
        self.assertTrue((self.paths.packs_dir / name_t4).is_file())
        self.assertTrue(disk_pack.is_file())

    def test_coalesce_discovery_probe_response(self) -> None:
        """Coalesces sibling READ + PROBE into one discovery_t>=1 pack."""
        raw_disc = (
            "[READ]\n"
            "alpha/lib/python/mxy/alpha/Greeter.py#Greeter.greet\n"
            "[/READ]\n"
            "[PROBE]\n"
            "cmd: pwd\n"
            "[/PROBE]\n"
        )
        probe_body, read_specs, err = BridgeReadFilesService.extract_probe_and_read_blocks(
            self.paths, raw_disc
        )
        self.assertIsNone(err)
        self.assertEqual(probe_body, "cmd: pwd")
        self.assertEqual(read_specs, ["alpha/lib/python/mxy/alpha/Greeter.py#Greeter.greet"])

        small_probe = {
            "ok": True,
            "results": [{"index": 1, "kind": "CMD", "raw": "pwd", "returncode": 0, "output": "/tmp\n"}],
            "formatted_reply": "[HIGH]\n### Probe Results\n````text\n/tmp\n````\n\nEmit Blueprint next.",
        }
        inline_err = BridgeReadFilesService.coalesce_discovery_probe_response(
            self.paths, small_probe, read_specs, gear_tag="[HIGH]", turn_number=0, scope_hint="/app/c9"
        )
        self.assertIsNone(inline_err)
        self.assertTrue(small_probe["coalesced_read"])
        self.assertFalse(small_probe["packed"])
        self.assertEqual(small_probe["file_specs"], [])
        self.assertTrue(small_probe["formatted_reply"].startswith("[HIGH]\n"))
        self.assertIn("Hello {name}", small_probe["formatted_reply"])

        big_doc = self.root / "alpha" / "docs" / "recon_target.md"
        big_doc.parent.mkdir(parents=True, exist_ok=True)
        big_doc.write_text("# Spec\n\n" + ("recon slice payload line\n" * 600), encoding="utf-8")
        big_probe = {
            "ok": True,
            "results": [{"index": 1, "kind": "CMD", "raw": "ls -la", "returncode": 0, "output": "total 8\n"}],
            "formatted_reply": "[HIGH]\n### Probe Output\n````text\ntotal 8\n````\n\nProceed to Turn 2.",
        }
        pack_err = BridgeReadFilesService.coalesce_discovery_probe_response(
            self.paths, big_probe, ["alpha/docs/recon_target.md#L1-L580"],
            gear_tag="[HIGH]", turn_number=0, scope_hint="/app/chat_recon",
        )
        self.assertIsNone(pack_err)
        self.assertTrue(big_probe["packed"])
        self.assertEqual(len(big_probe["file_specs"]), 1)
        d_spec = big_probe["file_specs"][0]
        self.assertRegex(d_spec["name"], r"^discovery_t1_[0-9a-f]{6}\.txt$")
        self.assertIn("# METACLAW DISCOVERY PACK", d_spec["content"])
        self.assertIn("recon slice payload line", d_spec["content"])
        self.assertIn("total 8", d_spec["content"])
        self.assertEqual(len(d_spec["manifest_files"]), 1)
        self.assertTrue(big_probe["formatted_reply"].startswith("[HIGH]\n"))
        self.assertIn("Proceed to Turn 2.", big_probe["formatted_reply"])

    def test_execute_read_files_request_inline(self) -> None:
        """Returns small <12 KB slices inline without materializing a pack file."""
        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["alpha/lib/python/mxy/alpha/Greeter.py#Greeter.greet"],
        )
        self.assertEqual(code, 200)
        self.assertFalse(res["packed"])
        self.assertEqual(res["file_specs"], [])
        self.assertIsNone(res["file_pad"])
        self.assertIn("Hello {name}", res["formatted_reply"])

    def test_read_24_slices_and_manifest(self) -> None:
        """Allows up to 24 #Symbol slice specs and emits structured slice manifest_files."""
        big_mod = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "ManyMethods.py"
        methods_src = "\n\n".join(
            f"    def step_{i}(self, val: int) -> int:\n"
            f'        """Compute step {i}."""\n'
            f"        pad = '{'z' * 650}'\n"
            f"        return val + {i} + len(pad)"
            for i in range(1, 26)
        )
        big_mod.write_text(f"class ManyMethods:\n{methods_src}\n", encoding="utf-8")
        rel = "alpha/lib/python/mxy/alpha/ManyMethods.py"

        specs_24 = [f"{rel}#ManyMethods.step_{i}" for i in range(1, 25)]
        code_ok, res_ok = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=specs_24
        )
        self.assertEqual(code_ok, 200)
        self.assertTrue(res_ok["packed"])
        mf = res_ok["file_specs"][0]["manifest_files"]
        self.assertEqual(len(mf), 24)
        self.assertEqual(mf[0]["rel_path"], rel)
        self.assertEqual(mf[0]["requested_spec"], f"{rel}#ManyMethods.step_1")
        self.assertTrue(mf[0]["is_slice"])
        self.assertEqual(mf[0]["sha256_12"], res_ok["files"][0]["sha256_12"])

        specs_25 = [f"{rel}#ManyMethods.step_{i}" for i in range(1, 26)]
        code_over, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=specs_25
        )
        self.assertEqual(code_over, 400)

    def test_auto_include_test_and_trailer(self) -> None:
        """Verify <=20 KB 1:1 TestClass auto-include, 3-line trailer, and 24-file cap."""
        lib_dir = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        tst_dir = self.root / "alpha" / "tests" / "python" / "mxy" / "alpha"
        tst_dir.mkdir(parents=True, exist_ok=True)

        helper_p = lib_dir / "Helper.py"
        helper_p.write_text("class Helper:\n    TAG = 'hi'\n", encoding="utf-8")
        (lib_dir / "Greeter.py").write_text(
            "from mxy.alpha.Helper import Helper\n\n"
            "class Greeter:\n"
            "    def greet(self, name: str) -> str:\n"
            '        return f"{Helper.TAG} {name}"\n',
            encoding="utf-8",
        )
        test_greeter = tst_dir / "TestGreeter.py"
        test_greeter.write_text(
            "class TestGreeter:\n"
            "    def test_greet(self) -> None:\n"
            "        assert 'hi' == 'hi'\n",
            encoding="utf-8",
        )
        (lib_dir / "BigLib.py").write_text("class BigLib:\n    pass\n", encoding="utf-8")
        (tst_dir / "TestBigLib.py").write_text("x = 1\n" * 4000, encoding="utf-8")

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=[
                "alpha/lib/python/mxy/alpha/Greeter.py#Greeter.greet",
                "alpha/lib/python/mxy/alpha/BigLib.py",
            ],
        )
        self.assertEqual(code, 200)
        self.assertEqual(
            res["auto_included_tests"], ["alpha/tests/python/mxy/alpha/TestGreeter.py"]
        )
        rels_read = [f["rel_path"] for f in res["files"]]
        self.assertIn("alpha/tests/python/mxy/alpha/TestGreeter.py", rels_read)
        self.assertNotIn("alpha/tests/python/mxy/alpha/TestBigLib.py", rels_read)

        trailer = res["collaborator_trailer"]
        self.assertEqual(len(trailer.splitlines()), 3)
        self.assertIn("alpha/lib/python/mxy/alpha/Helper.py (2L)", trailer)
        self.assertIn("alpha/tests/python/mxy/alpha/TestGreeter.py (3L, auto-included)", trailer)
        self.assertIn("alpha/tests/python/mxy/alpha/TestBigLib.py (4000L)", trailer)
        self.assertIn(trailer, res["formatted_reply"])

        docs_24 = []
        for idx in range(25):
            dp = self.root / "alpha" / "docs" / f"doc_{idx}.md"
            dp.parent.mkdir(parents=True, exist_ok=True)
            dp.write_text(f"# Doc {idx}\n", encoding="utf-8")
            docs_24.append(f"alpha/docs/doc_{idx}.md")
        code_24, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=docs_24[:24]
        )
        self.assertEqual(code_24, 200)
        code_25, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=docs_24
        )
        self.assertEqual(code_25, 400)

    def test_line_range_slices_and_is_slice_meta(self) -> None:
        """Supports #L{start}-L{end} and #L{start}-{end} across text files with is_slice=True."""
        txt_rel = "alpha/docs/NOTES.txt"
        json_rel = "alpha/data/cfg.json"
        mk_rel = "Makefile"
        (self.root / txt_rel).write_text(
            "\n".join(f"note line {i}" for i in range(1, 11)) + "\n",
            encoding="utf-8",
        )
        (self.root / json_rel).write_text(
            '{\n  "a": 1,\n  "b": 2,\n  "c": 3,\n  "d": 4\n}\n',
            encoding="utf-8",
        )
        (self.root / mk_rel).write_text(
            "all:\n\t@echo one\n\t@echo two\nclean:\n\t@true\n",
            encoding="utf-8",
        )

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=[
                f"{txt_rel}#L2-4",
                f"{txt_rel}#L2-L4",
                f"{json_rel}#L2-L3",
                f"{mk_rel}#L4-4",
                "alpha/lib/python/mxy/alpha/Greeter.py#L1-L3",
                f"{txt_rel}#L9-L25",
                f"{txt_rel}#L50-L60",
                mk_rel,
            ],
        )
        self.assertEqual(code, 200)
        self.assertEqual(
            res["requested_files"],
            [
                f"{txt_rel}#L2-L4",
                f"{json_rel}#L2-L3",
                f"{mk_rel}#L4-L4",
                "alpha/lib/python/mxy/alpha/Greeter.py#L1-L3",
                f"{txt_rel}#L9-L25",
                f"{txt_rel}#L50-L60",
                mk_rel,
            ],
        )
        self.assertEqual(res["missing_symbols"], [f"{txt_rel}#L50-L60"])
        by_spec = {f["requested_spec"]: f for f in res["files"]}

        txt_slice = by_spec[f"{txt_rel}#L2-L4"]
        self.assertTrue(txt_slice["is_slice"])
        self.assertTrue(txt_slice["symbol_found"])
        self.assertEqual(txt_slice["symbol"], "L2-L4")
        self.assertEqual(txt_slice["start_line"], 2)
        self.assertEqual(txt_slice["end_line"], 4)
        self.assertEqual(txt_slice["lines"], 3)
        self.assertEqual(txt_slice["content"], "note line 2\nnote line 3\nnote line 4\n")

        json_slice = by_spec[f"{json_rel}#L2-L3"]
        self.assertTrue(json_slice["is_slice"])
        self.assertEqual(json_slice["content"], '  "a": 1,\n  "b": 2,\n')

        mk_single = by_spec[f"{mk_rel}#L4-L4"]
        self.assertTrue(mk_single["is_slice"])
        self.assertEqual(mk_single["lines"], 1)
        self.assertEqual(mk_single["content"], "clean:\n")

        clamped = by_spec[f"{txt_rel}#L9-L25"]
        self.assertTrue(clamped["is_slice"])
        self.assertEqual((clamped["start_line"], clamped["end_line"]), (9, 10))
        self.assertEqual(clamped["content"], "note line 9\nnote line 10\n")

        oob = by_spec[f"{txt_rel}#L50-L60"]
        self.assertTrue(oob["is_slice"])
        self.assertFalse(oob["symbol_found"])

        full_mk = by_spec[mk_rel]
        self.assertFalse(full_mk["is_slice"])

        _, _, mf = BridgeReadFilesService._summarize_pack_entries(res["files"])
        mf_by_spec = {m["requested_spec"]: m for m in mf}
        self.assertTrue(mf_by_spec[f"{txt_rel}#L2-L4"]["is_slice"])
        self.assertFalse(mf_by_spec[mk_rel]["is_slice"])

        for bad_spec in (
            f"{txt_rel}#L0-L5",
            f"{txt_rel}#L6-L3",
            f"{txt_rel}#L3-abc",
            "alpha/data/img.png#L1-L5",
        ):
            bad_c, _ = BridgeReadFilesService.execute_read_files_request(
                self.paths, raw_files=[bad_spec]
            )
            self.assertEqual(bad_c, 400, msg=f"Expected 400 for {bad_spec}")

        nul_rel = "alpha/data/raw.dat"
        (self.root / nul_rel).write_bytes(b"head\x00binary\n")
        nul_code, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=[f"{nul_rel}#L1-L2"]
        )
        self.assertEqual(nul_code, 400)

    def test_execute_read_files_oo_headroom_headers(self) -> None:
        """Stamps [OO-HEADROOM] and 1-line [OO-TRAILER] onto .py and .js reads."""
        frozen_js = self.root / "alpha" / "lib" / "javascript" / "mxy" / "alpha" / "Monolith.js"
        frozen_js.parent.mkdir(parents=True, exist_ok=True)
        js_lines = ["export class Monolith {", "  run() { return 1; }"]
        js_lines.extend(f"  // pad {idx}" for idx in range(752))
        js_lines.append("}")
        frozen_js.write_text("\n".join(js_lines) + "\n", encoding="utf-8")

        py_rel = "alpha/lib/python/mxy/alpha/Greeter.py"
        js_rel = "alpha/lib/javascript/mxy/alpha/Monolith.js"
        md_rel = "alpha/docs/README.md"
        (self.root / md_rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / md_rel).write_text("# Readme\n\nBody.\n", encoding="utf-8")

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=[
                f"{py_rel}#Greeter.greet",
                f"{js_rel}#Monolith.run",
                f"{js_rel}#L1-L3",
                py_rel,
                md_rel,
            ],
            pack_result=False,
        )
        self.assertEqual(code, 200)
        by_spec = {f["requested_spec"]: f for f in res["files"]}
        exp_py = "[OO-HEADROOM: 8 / 750L (+742 max net lines)]"
        exp_js = "[OO-HEADROOM: 755 / 750L (+0 max net lines -- FROZEN MONOLITH)]"
        self.assertEqual(by_spec[f"{py_rel}#Greeter.greet"]["oo_headroom"], exp_py)
        self.assertEqual(by_spec[py_rel]["oo_headroom"], exp_py)
        self.assertEqual(by_spec[f"{js_rel}#Monolith.run"]["oo_headroom"], exp_js)
        self.assertEqual(by_spec[f"{js_rel}#L1-L3"]["oo_headroom"], exp_js)
        self.assertNotIn("oo_headroom", by_spec[md_rel])
        self.assertNotIn("oo_headroom_trailer", by_spec[md_rel])

        py_tr = by_spec[py_rel]["oo_headroom_trailer"]
        js_tr = by_spec[f"{js_rel}#Monolith.run"]["oo_headroom_trailer"]
        self.assertEqual(len(py_tr.splitlines()), 1)
        self.assertIn("8/750L (+742L headroom) | pub 1/16m | max fn 3/110L (Greeter.greet)", py_tr)
        self.assertIn("FROZEN MONOLITH 755L (0 net growth; ratchet <= 750L)", js_tr)

        reply = res["formatted_reply"]
        for needle in (exp_py, exp_js, py_tr, js_tr):
            self.assertTrue(
                needle in reply,
                f"Missing {needle!r} in {len(reply)}B (head={reply[:120]!r})",
            )

    def test_execute_read_files_danger_banners(self) -> None:
        """Appends >=680L per-method danger-zone banners on code reads only."""
        near_py = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "NearDanger.py"
        near_py.parent.mkdir(parents=True, exist_ok=True)
        near_py.write_text(
            "class NearDanger:\n"
            "    def big_step(self) -> int:\n"
            + ("        val = 1\n" * 28)
            + "        return val\n"
            + ("# filler\n" * 670),
            encoding="utf-8",
        )
        near_rel = "alpha/lib/python/mxy/alpha/NearDanger.py"
        small_rel = "alpha/lib/python/mxy/alpha/Greeter.py"

        code, res = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=[f"{near_rel}#NearDanger.big_step", near_rel, small_rel],
            pack_result=False,
        )
        self.assertEqual(code, 200)
        by_spec = {f["requested_spec"]: f for f in res["files"]}
        self.assertTrue("NearDanger.big_step (30L)" in by_spec[near_rel]["oo_danger_banner"])
        self.assertTrue(
            "NearDanger.big_step (30L)"
            in by_spec[f"{near_rel}#NearDanger.big_step"]["oo_danger_banner"]
        )
        self.assertNotIn("oo_danger_banner", by_spec[small_rel])
        reply = res["formatted_reply"]
        self.assertTrue(
            "[OO-DANGER-ZONE: alpha/lib/python/mxy/alpha/NearDanger.py" in reply,
            f"Missing danger banner in {len(reply)}B (head={reply[:120]!r})",
        )
        self.assertFalse("[OO-DANGER-ZONE: alpha/lib/python/mxy/alpha/Greeter.py" in reply)

    def test_collect_read_specs_shorthands(self) -> None:
        """Expands @transcript and @sprint shorthands with #Lx-Ly slices in [READ]."""
        import json

        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        aliases_p = self.root / "tasks" / "data" / "chat_aliases.json"
        aliases_p.write_text(
            json.dumps({"aliases": {"sprint_chat": {"chat_id": "chat_77"}}}),
            encoding="utf-8",
        )
        arch_p = self.root / "tasks" / "data" / "chat_archives" / "chat_77.md"
        arch_p.parent.mkdir(parents=True, exist_ok=True)
        arch_p.write_text("# Turn 1\nalpha\nbeta\ngamma\n", encoding="utf-8")

        sprint_p = self.root / "tasks" / "data" / "sprints" / "2C-2C.json"
        sprint_p.parent.mkdir(parents=True, exist_ok=True)
        sprint_p.write_text('{\n  "sprint_id": "2C-2C",\n  "status": "active"\n}\n', encoding="utf-8")

        code_list, res_list = BridgeReadFilesService.execute_read_files_request(
            self.paths,
            raw_files=["@transcript:sprint_chat#L1-L2", "@sprint:2C-2C#L2-L3"],
            pack_result=False,
        )
        self.assertEqual(code_list, 200)
        by_spec = {f["requested_spec"]: f for f in res_list["files"]}
        self.assertEqual(
            by_spec["tasks/data/chat_archives/chat_77.md#L1-L2"]["content"],
            "# Turn 1\nalpha\n",
        )
        self.assertEqual(
            by_spec["tasks/data/sprints/2C-2C.json#L2-L3"]["content"],
            '  "sprint_id": "2C-2C",\n  "status": "active"\n',
        )

        raw_block = "[READ]\n@transcript:latest#L1-L1\n@sprint:2C-2C#L1-L2\n[/READ]\n"
        code_raw, res_raw = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_text=raw_block, pack_result=False
        )
        self.assertEqual(code_raw, 200)
        self.assertEqual(
            res_raw["requested_files"],
            [
                "tasks/data/chat_archives/chat_77.md#L1-L1",
                "tasks/data/sprints/2C-2C.json#L1-L2",
            ],
        )

        bad_code, _ = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=["@sprint:../escape"]
        )
        self.assertEqual(bad_code, 400)

    def test_execute_read_files_fpad(self) -> None:
        """Stamps requested monotonic file_pad_id on read/discovery packs and defaults invalid to F1."""
        big_a = self.root / "alpha" / "docs" / "fpad_big.md"
        big_a.parent.mkdir(parents=True, exist_ok=True)
        big_a.write_text("# Fpad\n\n" + ("monotonic pad line\n" * 750), encoding="utf-8")

        self.assertEqual(BridgeReadFilesService.normalize_file_pad_id("F3"), "F3")
        self.assertEqual(BridgeReadFilesService.normalize_file_pad_id("f12"), "F12")
        for bad in (None, "", "F0", "F-1", "G2", "123", "F1;rm"):
            self.assertEqual(BridgeReadFilesService.normalize_file_pad_id(bad), "F1")

        code_f4, res_f4 = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=["alpha/docs/fpad_big.md"], file_pad_id="F4"
        )
        self.assertEqual(code_f4, 200)
        self.assertTrue(res_f4["packed"])
        spec_f4 = res_f4["file_specs"][0]
        self.assertEqual(res_f4["file_pad"]["file_id"], "F4")
        needle_f4 = f"[WMC-FILE-PAD id=F4 file={spec_f4['name']}:"
        self.assertTrue(needle_f4 in spec_f4["content"], f"Missing {needle_f4!r}")
        self.assertTrue("WMC-FILE-PAD F4)" in res_f4["formatted_reply"])

        code_bad, res_bad = BridgeReadFilesService.execute_read_files_request(
            self.paths, raw_files=["alpha/docs/fpad_big.md"], file_pad_id="F0"
        )
        self.assertEqual(code_bad, 200)
        self.assertEqual(res_bad["file_pad"]["file_id"], "F1")

        probe_res = {
            "ok": True,
            "results": [{"index": 1, "kind": "CMD", "raw": "pwd", "returncode": 0, "output": "/tmp\n"}],
            "formatted_reply": "[HIGH]\n### Probe\n````text\n/tmp\n````\n",
        }
        err = BridgeReadFilesService.coalesce_discovery_probe_response(
            self.paths, probe_res, ["alpha/docs/fpad_big.md"],
            gear_tag="[HIGH]", turn_number=2, file_pad_id="F5",
        )
        self.assertIsNone(err)
        self.assertTrue(probe_res["packed"])
        self.assertEqual(probe_res["file_pad"]["file_id"], "F5")
        d_spec = probe_res["file_specs"][0]
        needle_f5 = f"[WMC-FILE-PAD id=F5 file={d_spec['name']}:"
        self.assertTrue(needle_f5 in d_spec["content"], f"Missing {needle_f5!r}")
        self.assertTrue("WMC-FILE-PAD F5)" in probe_res["formatted_reply"])


if __name__ == "__main__":
    unittest.main()
