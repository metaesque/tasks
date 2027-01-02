"""Unit tests for mxy.tasks.CaptureDirectiveValidator schemas, batch caps, and OO bounds."""

import json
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

from mxy.tasks.CaptureDirectiveValidator import CaptureDirectiveValidator  # noqa: E402
from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.CodeValidator import CodeValidator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCaptureDirectiveValidator(unittest.TestCase):
    """Verifies [ATTACH], [SPRINT], [SPRINT_UPDATE], 6/8-file batch caps, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (self.root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()
        self.validator = CodeValidator()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_validate_attach_directive_and_launch(self) -> None:
        """Verify [ATTACH] target (including alias:<slug>), seed, and launch helpers."""
        att, att_err = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator,
            json.dumps({"target": "new", "mode": "auto", "gear": "HIGH", "files": ["@bundle:alpha"]})
        )
        self.assertIsNone(att_err)
        assert att is not None
        self.assertEqual(att["gear"], "HIGH")
        att_al, al_err = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator,
            json.dumps({"target": "alias:Mods", "files": ["@bundle:alpha"], "prompt": "Ping."})
        )
        self.assertIsNone(al_err)
        assert att_al is not None
        self.assertEqual(att_al["target"], "alias:mods")
        bad_al, bad_err = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({"target": "alias:current", "prompt": "Bad."})
        )
        self.assertIsNone(bad_al)
        self.assertTrue("Reserved target" in (bad_err or ""))
        seed, seed_err = CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, json.dumps({"sprint_id": "s-1", "title": "Seed 1", "target_projects": ["alpha"], "prompt": "Discover files."})
        )
        self.assertIsNone(seed_err)
        assert seed is not None
        self.assertEqual(seed["autonomy_mode"], "yolo")
        kind, payload, l_err = CaptureDirectiveValidator.parse_sprint_launch_text(CaptureParser(self.paths, self.validator), json.dumps(seed))
        self.assertEqual((l_err, kind), (None, "seed"))
        assert payload is not None
        self.assertTrue(CaptureDirectiveValidator.write_pending_sprint_launch(self.paths, "seed", payload)["launch_id"].startswith("launch-s-1-"))
        self.assertTrue(CaptureDirectiveValidator.is_candidate_download("gemini-code (2).txt") and not CaptureDirectiveValidator.is_candidate_download("gemini-code.txt.done"))

    def test_validate_sprint_manifest_and_seed(self) -> None:
        man, man_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({ "sprint_id": "s-1", "title": "Plan 1",
            "target_projects": ["alpha"],
            "context_files": [f"alpha/docs/d{i}.md" for i in range(8)], "batches": [{ "id": "1A",
            "title": "Batch 1A", "gear": "HIGH", "expected_files": ["alpha/lib/mod.py"],
            "run_tests": True, "prompt": "Write mod.py", }], })
        )
        self.assertIsNone(man_err)
        assert man is not None
        self.assertEqual(len(man["batches"]), 1)
        self.assertEqual(len(man["context_files"]), 8)

    def test_validate_sprint_manifest_file_caps(self) -> None:
        patch_src = ("x = '" + ("a" * 100) + "'\n") * 120
        six_code = [f"alpha/lib/mod{i}.py" for i in range(1, 7)]
        ten_paired = [
            *[f"alpha/lib/python/mxy/alpha/M{i}.py" for i in range(1, 6)],
            *[f"alpha/tests/python/mxy/alpha/TestM{i}.py" for i in range(1, 6)],
        ]
        for rel in [*six_code, *ten_paired]:
            abs_p = self.root / rel
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            abs_p.write_text(patch_src, encoding="utf-8")

        ok6, err6 = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "cap-6", "title": "Six files allowed", "target_projects": ["alpha"],
            "batches": [{"id": "B1", "title": "Six", "expected_files": six_code, "prompt": "Go"}],
            })
        )
        self.assertIsNone(err6)
        assert ok6 is not None
        self.assertEqual(len(ok6["batches"][0]["expected_files"]), 6)

        split10, err10 = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "auto-10", "title": "Ten paired files auto-split", "target_projects": ["alpha"],
            "batches": [{"id": "B1", "title": "Five Pairs", "gear": "HIGH", "expected_files": ten_paired, "prompt": "Go"}],
            })
        )
        self.assertIsNone(err10)
        assert split10 is not None
        self.assertEqual([b["id"] for b in split10["batches"]], ["B1a", "B1b"])
        self.assertEqual([len(b["expected_files"]) for b in split10["batches"]], [6, 4])
        for i in range(1, 6):
            lib_rel = f"alpha/lib/python/mxy/alpha/M{i}.py"
            tst_rel = f"alpha/tests/python/mxy/alpha/TestM{i}.py"
            owner = next(b for b in split10["batches"] if lib_rel in b["expected_files"])
            self.assertIn(tst_rel, owner["expected_files"])

        ok8_cfg, err8_cfg = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "cap-8-cfg", "title": "Eight with three config/doc files", "target_projects": ["alpha"],
            "batches": [{ "id": "B8", "title": "Config lockstep",
            "expected_files": [*six_code[:5], "alpha/data/cfg.json", "alpha/docs/CHANGELOG.md", "alpha/docs/NOTES.markdown"],
            "prompt": "Lockstep bump.", }], })
        )
        self.assertIsNone(err8_cfg)
        assert ok8_cfg is not None
        self.assertEqual(len(ok8_cfg["batches"][0]["expected_files"]), 8)

        split9_cfg, err9_cfg = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "auto-9-cfg", "title": "Nine docs auto-split", "target_projects": ["alpha"],
            "batches": [{"id": "B9", "title": "Nine Docs", "expected_files": [f"alpha/docs/f{i}.md" for i in range(1, 10)], "prompt": "Split."}],
            })
        )
        self.assertIsNone(err9_cfg)
        assert split9_cfg is not None
        self.assertEqual([b["id"] for b in split9_cfg["batches"]], ["B9a", "B9b"])
        self.assertEqual([len(b["expected_files"]) for b in split9_cfg["batches"]], [5, 4])

        bad13, err13 = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "cap-13", "title": "Thirteen rejected fail-closed", "target_projects": ["alpha"],
            "batches": [{"id": "B13", "title": "Too many", "expected_files": [f"alpha/lib/f{i}.py" for i in range(1, 14)], "prompt": "Fail."}],
            })
        )
        self.assertIsNone(bad13)
        self.assertIn("exceeding max 12", err13 or "")

    def test_validate_sprint_manifest_autosplit(self) -> None:
        """Auto-splits Blueprint complex_file batches (>=2 new classes) into paired sub-batches."""
        man, err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths,
            self.validator,
            json.dumps({
                "sprint_id": "bp-split",
                "title": "Blueprint Complex Auto Split",
                "target_projects": ["alpha"],
                "batches": [{
                    "id": "B1",
                    "title": "Two New Classes",
                    "gear": "HIGH",
                    "expected_files": [
                        "alpha/lib/python/mxy/alpha/AlphaSvc.py",
                        "alpha/tests/python/mxy/alpha/TestAlphaSvc.py",
                        "alpha/lib/python/mxy/alpha/BetaSvc.py",
                        "alpha/tests/python/mxy/alpha/TestBetaSvc.py",
                    ],
                    "prompt": "Create AlphaSvc and BetaSvc.",
                }],
            }),
        )
        self.assertIsNone(err)
        assert man is not None
        self.assertEqual([b["id"] for b in man["batches"]], ["B1a", "B1b"])
        self.assertEqual(
            man["batches"][0]["expected_files"],
            ["alpha/lib/python/mxy/alpha/AlphaSvc.py", "alpha/tests/python/mxy/alpha/TestAlphaSvc.py"],
        )
        self.assertEqual(
            man["batches"][1]["expected_files"],
            ["alpha/lib/python/mxy/alpha/BetaSvc.py", "alpha/tests/python/mxy/alpha/TestBetaSvc.py"],
        )

    def test_validate_sprint_update_split_current(self) -> None:
        self.assertEqual(
            CaptureDirectiveValidator.derive_test_mirror_path("alpha/lib/python/mxy/alpha/Widget.py"),
            "alpha/tests/python/mxy/alpha/TestWidget.py",
        )
        self.assertEqual(
            CaptureDirectiveValidator.derive_test_mirror_path("./tasks/lib/javascript/mxy/tasks/Helper.js"),
            "tasks/tests/javascript/mxy/tasks/TestHelper.js",
        )
        self.assertIsNone(
            CaptureDirectiveValidator.derive_test_mirror_path("alpha/tests/python/mxy/alpha/TestWidget.py")
        )
        upd, err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator,
            json.dumps({
                "op": "split_current",
                "reason": "Idempotent split with repeated current_batch.id",
                "current_batch": {"id": "B1-sync", "expected_files": ["alpha/lib/python/mxy/alpha/Widget.py"]},
                "insert_batches": [
                    {
                    "id": "b1-sync", "title": "Batch 1A merged", "gear": "HIGH", "run_tests": True,
                    "expected_files": ["alpha/lib/python/mxy/alpha/Widget.py", "alpha/tests/python/mxy/alpha/TestWidget.py"],
                    "prompt": "Write Widget and TestWidget.", }, {
                    "id": "B1-syncB", "title": "Batch 1B", "gear": "MED", "run_tests": True,
                    "expected_files": ["alpha/lib/python/mxy/alpha/NextMod.py", "alpha/tests/python/mxy/alpha/TestNextMod.py"],
                    "prompt": "Write NextMod and TestNextMod.", }, {
                    "id": "b1-syncb", "title": "Duplicate case-variant", "gear": "MED", "run_tests": True,
                    "expected_files": ["alpha/tests/python/mxy/alpha/TestExtra.py"], "prompt": "Extra test.",
                    }
                ],
            }),
        )
        self.assertIsNone(err)
        assert upd is not None
        self.assertEqual(
            upd["current_batch"]["expected_files"],
            ["alpha/lib/python/mxy/alpha/Widget.py", "alpha/tests/python/mxy/alpha/TestWidget.py"],
        )
        self.assertEqual([b["id"] for b in upd["insert_batches"]], ["B1-syncB"])
        self.assertIn("alpha/tests/python/mxy/alpha/TestExtra.py", upd["insert_batches"][0]["expected_files"])

        auto_upd, auto_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator, json.dumps({ "op": "split_current",
            "current_batch": {"id": "B1", "expected_files": [f"alpha/lib/a{i}.py" for i in range(1, 5)]},
            "insert_batches": [{
            "id": "b1", "title": "Self-merge 7 files auto-splits", "gear": "MED",
            "expected_files": [f"alpha/lib/b{i}.py" for i in range(1, 4)], "prompt": "Auto-split.",
            }], })
        )
        self.assertIsNone(auto_err)
        assert auto_upd is not None
        self.assertEqual(auto_upd["current_batch"]["id"], "B1a")
        self.assertEqual(len(auto_upd["current_batch"]["expected_files"]), 4)
        self.assertEqual([b["id"] for b in auto_upd["insert_batches"]], ["B1b"])
        self.assertEqual(len(auto_upd["insert_batches"][0]["expected_files"]), 3)
        self.assertNotIn("authorized_control_plane_files", auto_upd)

        ins_upd, ins_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator, json.dumps({ "op": "insert_next", "batches": [{
            "id": "B2", "title": "Eight paired files", "gear": "MED", "expected_files": [
            "Makefile", "tasks/bin/run_tests.py", "alpha/lib/C1.py", "alpha/tests/TestC1.py",
            "alpha/lib/C2.py", "alpha/tests/TestC2.py", "alpha/lib/C3.py", "alpha/tests/TestC3.py",
            ], "prompt": "Auto-split update.", }], })
        )
        self.assertIsNone(ins_err)
        assert ins_upd is not None
        self.assertEqual([b["id"] for b in ins_upd["batches"]], ["B2a", "B2b"])
        self.assertNotIn("authorized_control_plane_files", ins_upd)

        over12_upd, over12_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator, json.dumps({ "op": "split_current",
            "current_batch": {"id": "B1", "expected_files": [f"alpha/lib/a{i}.py" for i in range(1, 7)]},
            "insert_batches": [{ "id": "b1", "title": "Thirteen files fail-closed", "gear": "MED",
            "expected_files": [f"alpha/lib/b{i}.py" for i in range(1, 8)], "prompt": "Overflow.",
            }], })
        )
        self.assertIsNone(over12_upd)
        self.assertIn("exceeding max 12", over12_err or "")

    def test_validate_sprint_update_k_leaf_guard(self) -> None:
        """Rejects degenerate 2-way split_current leaving oversized tail while allowing K-leaf."""
        big_rel = "alpha/lib/python/mxy/alpha/BigCore.py"
        big_abs = self.root / big_rel
        big_abs.parent.mkdir(parents=True, exist_ok=True)
        big_abs.write_text("x = 1\n" * 620, encoding="utf-8")

        deg_upd, deg_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths,
            self.validator,
            json.dumps({
                "op": "split_current",
                "reason": "Peel only 2 files and leave 6 complex files in B1B",
                "current_batch": {
                    "id": "B1A", "gear": "MED", "expected_files": [
                    "alpha/lib/python/mxy/alpha/First.py",
                    "alpha/tests/python/mxy/alpha/TestFirst.py", ]
                },
                "insert_batches": [{
                    "id": "B1B",
                    "title": "Oversized unsplit tail",
                    "gear": "MED",
                    "expected_files": [
                        "alpha/lib/python/mxy/alpha/Second.py",
                        "alpha/tests/python/mxy/alpha/TestSecond.py",
                        "alpha/lib/python/mxy/alpha/Third.py",
                        "alpha/tests/python/mxy/alpha/TestThird.py", big_rel,
                        "alpha/tests/python/mxy/alpha/TestBigCore.py"
                    ],
                    "prompt": "Oversized tail.",
                }],
            }),
        )
        self.assertIsNone(deg_upd)
        err_str = str(deg_err or "")
        self.assertTrue(
            "degenerate 2-way split" in err_str and "ONE split_current shot" in err_str,
            f"Unexpected error: {err_str!r}",
        )

        k_upd, k_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths,
            self.validator,
            json.dumps({
                "op": "split_current",
                "reason": "Single-shot 3-leaf partition",
                "current_batch": {
                    "id": "B1A", "gear": "MED", "expected_files": [
                    "alpha/lib/python/mxy/alpha/First.py",
                    "alpha/tests/python/mxy/alpha/TestFirst.py", ]
                },
                "insert_batches": [
                    {
                        "id": "B1B",
                        "title": "Leaf B",
                        "gear": "MED",
                        "expected_files": [
                            "alpha/lib/python/mxy/alpha/Second.py",
                            "alpha/tests/python/mxy/alpha/TestSecond.py",
                            "alpha/lib/python/mxy/alpha/Third.py",
                            "alpha/tests/python/mxy/alpha/TestThird.py",
                        ],
                        "prompt": "Leaf B.",
                    },
                    {
                        "id": "B1C",
                        "title": "Leaf C",
                        "gear": "MED",
                        "expected_files": [big_rel, "alpha/tests/python/mxy/alpha/TestBigCore.py"],
                        "prompt": "Leaf C.",
                    },
                ],
            }),
        )
        self.assertIsNone(k_err)
        assert k_upd is not None
        self.assertEqual(k_upd["k_leaf_count"], 3)
        self.assertEqual([b["id"] for b in k_upd["insert_batches"]], ["B1B", "B1C"])

    def test_validate_append_directive(self) -> None:
        ok_res, ok_err = CaptureDirectiveValidator.validate_append_directive(
            self.paths, self.validator, "alpha/docs/NOTES.md",
            "## Summary\n\nAppended note for Wade Holst and Paige Holst."
        )
        self.assertIsNone(ok_err)
        assert ok_res is not None
        self.assertEqual(ok_res[0], "alpha/docs/NOTES.md")

        bad_py, py_err = CaptureDirectiveValidator.validate_append_directive(
            self.paths, self.validator, "alpha/lib/mod.py", "X = 1\n"
        )
        self.assertIsNone(bad_py)
        self.assertIn("[PATCH:alpha/lib/mod.py]", py_err or "")

    def test_validate_sprint_manifest_id_cap(self) -> None:
        """Enforce <=16-char sprint_id on new Blueprints while keeping legacy read support."""
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        self.assertEqual(CaptureDirectiveValidator.MAX_SPRINT_ID_LEN, 16)
        self.assertEqual(CaptureDirectiveValidator.LEGACY_MAX_SPRINT_ID_LEN, 80)
        self.assertTrue(CaptureDirectiveValidator.is_valid_sprint_id("P1B"))
        self.assertTrue(CaptureDirectiveValidator.is_valid_sprint_id("sprint-16-chars0"))
        self.assertFalse(CaptureDirectiveValidator.is_valid_sprint_id("sprint-17-chars00"))
        self.assertTrue(
            CaptureDirectiveValidator.is_valid_sprint_id(
            "sprint-legacy-2c-r4-long-id", allow_legacy=True )
        )

        bad_seed, seed_err = CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, json.dumps({ "sprint_id": "sprint-17-chars00",
            "title": "Over 16 chars", "target_projects": ["alpha"], "prompt": "Discover.", })
        )
        self.assertIsNone(bad_seed)
        self.assertIn("{1,16}", seed_err or "")

        legacy_raw = json.dumps({
            "sprint_id": "sprint-legacy-2c-r4-long-id",
            "title": "Historical Sprint",
            "target_projects": ["alpha"],
            "batches": [{
                "id": "B1",
                "title": "One",
                "expected_files": ["alpha/lib/mod.py"],
                "prompt": "Build mod.py",
            }],
        })
        rejected_new, new_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, legacy_raw
        )
        self.assertIsNone(rejected_new)
        self.assertIn("{1,16}", new_err or "")

        accepted_legacy, leg_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, legacy_raw, allow_legacy_sprint_id=True
        )
        self.assertIsNone(leg_err)
        assert accepted_legacy is not None
        self.assertEqual(accepted_legacy["sprint_id"], "sprint-legacy-2c-r4-long-id")

        store = SprintStateLedger(self.paths)
        store.register_or_update_sprint(accepted_legacy, status="COMPLETED")
        reloaded = store.load_ledger("sprint-legacy-2c-r4-long-id")
        self.assertIsNotNone(reloaded)
        assert reloaded is not None
        self.assertEqual(reloaded["sprint_id"], "sprint-legacy-2c-r4-long-id")

    def test_validate_name_data_only_and_pack(self) -> None:
        seed, s_err = CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, json.dumps({
                "sprint_id": "P2.8", "name": "Corpus Wave Seed Without Legacy Title",
                "data_only": True, "target_projects": ["alpha"], "objective": "Summarize transcripts.",
            }),
        )
        self.assertIsNone(s_err)
        assert seed is not None
        self.assertEqual((seed["name"], seed["title"], seed["data_only"]), ("Corpus Wave Seed Without Legacy Title", "Corpus Wave Seed Without Legacy Title", True))

        bad_do, do_err = CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, json.dumps({
            "sprint_id": "P2.8", "name": "Bad Data Only", "data_only": "yes",
            "target_projects": ["alpha"], "objective": "Reject non-bool.", })
        )
        self.assertIsNone(bad_do)
        self.assertIn("data_only", do_err or "")

        man, m_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({
                "sprint_id": "W-04", "name": "QS Summary Wave 04", "data_only": True,
                "target_projects": ["alpha"],
                "batches": [{"id": "B1", "name": "First Corpus Pair", "expected_files": ["alpha/data/c1/summary.md"], "run_tests": False, "prompt": "Write summary."}],
            }),
        )
        self.assertIsNone(m_err)
        assert man is not None
        self.assertEqual((man["name"], man["title"], man["data_only"]), ("QS Summary Wave 04", "QS Summary Wave 04", True))
        self.assertEqual((man["batches"][0]["name"], man["batches"][0]["title"]), ("First Corpus Pair", "First Corpus Pair"))

        att_sid, a_err1 = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({"sprint_id": "P2.8", "files": ["@bundle:alpha"]}),
        )
        self.assertIsNone(a_err1)
        assert att_sid is not None
        self.assertEqual(att_sid["pack_name"], "sp_P2.8.txt")
        self.assertLessEqual(len(att_sid["pack_name"]), 14)

        att_long, a_err2 = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({"pack_name": "sprint_extremely_long_custom_pack_slug_v12.txt", "files": ["@bundle:alpha"]}),
        )
        self.assertIsNone(a_err2)
        assert att_long is not None
        self.assertTrue(att_long["pack_name"].endswith(".txt") and len(att_long["pack_name"]) <= 14)

        bad_att, a_err3 = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({"pack_name": "../escape.txt", "files": ["@bundle:alpha"]}),
        )
        self.assertIsNone(bad_att)
        self.assertIsNotNone(a_err3)

    def test_validate_sprint_kinds_and_hooks(self) -> None:
        omitted, err0 = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator, json.dumps({ "sprint_id": "K-OMIT",
            "title": "Legacy Default Kind", "target_projects": ["alpha"],
            "batches": [{"id": "B1", "title": "One", "expected_files": ["alpha/lib/a.py"], "prompt": "Go"}],
            })
        )
        self.assertIsNone(err0)
        assert omitted is not None
        self.assertEqual(omitted["kind"], "impl")
        self.assertEqual(omitted["autonomy_mode"], "yolo")
        self.assertFalse(omitted["data_only"])
        self.assertEqual(omitted["max_discovery_turns"], 1)
        self.assertTrue(omitted["batches"][0]["run_tests"])

        design_seed, err_d = CaptureDirectiveValidator.validate_sprint_seed_manifest(
            self.paths, self.validator, json.dumps({ "sprint_id": "K-DES", "title": "Design Seed",
            "kind": "DESIGN", "autonomy_mode": "yolo", "target_projects": ["alpha"],
            "objective": "Co-design ADR.", })
        )
        self.assertIsNone(err_d)
        assert design_seed is not None
        self.assertEqual(design_seed["kind"], "design")
        self.assertEqual(design_seed["autonomy_mode"], "manual")

        corpus_man, err_c = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths,
            self.validator,
            json.dumps({
                "sprint_id": "K-CORP",
                "title": "Corpus Wave",
                "kind": "corpus",
                "post_batch_hook": "wave_index",
                "target_projects": ["alpha"],
                "batches": [
                    {"id": "B1", "title": "W1", "expected_files": ["alpha/data/w1.md"], "prompt": "W1"},
                    {
                        "id": "B2",
                        "title": "W2",
                        "expected_files": ["alpha/data/w2.md"],
                        "post_batch_hook": "wave_done",
                        "run_tests": True,
                        "prompt": "W2",
                    },
                ],
            }),
        )
        self.assertIsNone(err_c)
        assert corpus_man is not None
        self.assertEqual(corpus_man["kind"], "corpus")
        self.assertTrue(corpus_man["data_only"])
        self.assertEqual(corpus_man["max_discovery_turns"], 0)
        self.assertEqual(corpus_man["post_batch_hook"], "wave_index")
        self.assertFalse(corpus_man["batches"][0]["run_tests"])
        self.assertEqual(corpus_man["batches"][0]["post_batch_hook"], "wave_index")
        self.assertTrue(corpus_man["batches"][1]["run_tests"])
        self.assertEqual(corpus_man["batches"][1]["post_batch_hook"], "wave_done")

    def test_validate_attach_kinds_and_hooks(self) -> None:
        att_des, err_ad = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator,
            json.dumps({
                "target": "new", "kind": "design", "auto_send": True,
                "autonomy_mode": "yolo", "post_batch_hook": "adr_sync",
                "files": ["@bundle:alpha"], "prompt": "Design review.",
            }),
        )
        self.assertIsNone(err_ad)
        assert att_des is not None
        self.assertEqual(
            (att_des["kind"], att_des["auto_send"], att_des["autonomy_mode"], att_des["post_batch_hook"]),
            ("design", False, "manual", "adr_sync"),
        )
        bad_kind, err_bk = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({"kind": "unknown", "files": ["@bundle:alpha"]}),
        )
        self.assertIsNone(bad_kind)
        self.assertTrue("kind" in (err_bk or ""), f"Unexpected error: {err_bk!r}")

        (self.paths.projects_root / "alpha" / "docs" / "AGENTS.md").write_text("# alpha\n", encoding="utf-8")
        ok_disc, err_okd = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({
                "target": "new", "gear": "MED", "start_sprint_discovery": True,
                "target_projects": ["alpha"], "files": ["AGENTS.md", "alpha/docs/AGENTS.md"],
                "prompt": "Localize alpha target slices.",
            }),
        )
        self.assertIsNone(err_okd)
        assert ok_disc is not None
        self.assertEqual((ok_disc["start_sprint_discovery"], ok_disc["max_discovery_turns"]), (True, 1))

        long_disc, err_long = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({
                "target": "new", "gear": "MED", "start_sprint_discovery": True,
                "target_projects": ["alpha"], "files": ["AGENTS.md", "alpha/docs/AGENTS.md"],
                "prompt": "x" * 701,
            }),
        )
        self.assertIsNone(long_disc)
        self.assertTrue("700" in (err_long or ""), f"Unexpected error: {err_long!r}")

        miss_ag, err_mag = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator, json.dumps({
                "target": "new", "gear": "MED", "start_sprint_discovery": True,
                "target_projects": ["alpha"], "files": ["AGENTS.md"],
                "prompt": "Localize alpha slices.",
            }),
        )
        self.assertIsNone(miss_ag)
        self.assertTrue("alpha/docs/AGENTS.md" in (err_mag or ""), f"Unexpected error: {err_mag!r}")

        bad_hook, err_bh = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator,
            json.dumps({
                "op": "append",
                "batches": [{"id": "B9", "title": "Bad Hook", "expected_files": ["alpha/lib/x.py"], "post_batch_hook": "Bad-Hook", "prompt": "Fail."}],
            }),
        )
        self.assertIsNone(bad_hook)
        self.assertTrue("post_batch_hook" in (err_bh or ""), f"Unexpected error: {err_bh!r}")

    def test_validate_xhigh_tier_and_model_routing(self) -> None:
        att, a_err = CaptureDirectiveValidator.validate_attach_directive(
            self.paths, self.validator,
            json.dumps({"target": "new", "gear": "XHIGH", "tier": "FRONTIER", "model": "4 Neon", "files": ["@bundle:alpha"]}),
        )
        self.assertIsNone(a_err)
        assert att is not None
        self.assertEqual((att["gear"], att["tier"], att["model"]), ("XHIGH", "frontier", "4 Neon"))

        man, m_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator,
            json.dumps({
                "sprint_id": "T-XHIGH", "title": "Tier and XHIGH routing",
                "tier": "standard", "model": "4 Carbon", "target_projects": ["alpha"],
                "batches": [{
                    "id": "B1", "title": "Frontier batch", "gear": "XHIGH", "tier": "frontier",
                    "model": "4 Neon", "expected_files": ["alpha/lib/a.py"], "prompt": "Execute frontier task.",
                }],
            }),
        )
        self.assertIsNone(m_err)
        assert man is not None
        self.assertEqual((man["tier"], man["model"]), ("standard", "4 Carbon"))
        self.assertEqual(
            (man["batches"][0]["gear"], man["batches"][0]["tier"], man["batches"][0]["model"]),
            ("XHIGH", "frontier", "4 Neon"),
        )

        upd, u_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator,
            json.dumps({
                "op": "split_current",
                "current_batch": {"id": "B1", "gear": "XHIGH", "tier": "frontier", "expected_files": ["alpha/lib/a.py"]},
                "insert_batches": [{
                    "id": "B1B", "title": "Fast follow-up", "gear": "LOW", "tier": "fast",
                    "model": "4 Hydrogen Thinking", "expected_files": ["alpha/lib/b.py"], "prompt": "Run fast check.",
                }],
            }),
        )
        self.assertIsNone(u_err)
        assert upd is not None
        self.assertEqual(upd["current_batch"]["gear"], "XHIGH")
        self.assertEqual(upd["insert_batches"][0]["tier"], "fast")

        bad_tier, bt_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator,
            json.dumps({
                "sprint_id": "T-BAD", "title": "Invalid tier", "target_projects": ["alpha"],
                "batches": [{"id": "B1", "title": "Bad", "tier": "omega", "expected_files": ["alpha/lib/a.py"], "prompt": "Fail."}],
            }),
        )
        self.assertIsNone(bad_tier)
        self.assertTrue("tier" in (bt_err or ""), f"Unexpected error: {bt_err!r}")

    def test_validate_batch_input_files_and_updates(self) -> None:
        man, m_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator,
            json.dumps({
                "sprint_id": "WAVE-M4A", "title": "Per-Batch Audio Wave", "kind": "corpus",
                "target_projects": ["alpha"],
                "context_files": ["alpha/docs/brief.md"],
                "batches": [
                    {
                        "id": "b1", "title": "Chunk 1",
                        "expected_files": [f"alpha/data/c1_{i}.md" for i in range(1, 7)],
                        "input_files": ["./alpha/data/chunks/part01.m4a"],
                        "prompt": "Transcribe part01.",
                    },
                    {
                        "id": "b2", "title": "Chunk 2",
                        "expected_files": ["alpha/data/c2.md"],
                        "context_files": ["./alpha/data/chunks/part02.m4a"],
                        "prompt": "Transcribe part02.",
                    },
                ],
            }),
        )
        self.assertIsNone(m_err)
        assert man is not None
        self.assertEqual(man["batches"][0]["input_files"], ["alpha/data/chunks/part01.m4a"])
        self.assertEqual(man["batches"][1]["input_files"], ["alpha/data/chunks/part02.m4a"])
        self.assertNotIn("context_files", man["batches"][1])

        upd, u_err = CaptureDirectiveValidator.validate_sprint_update(
            self.paths, self.validator,
            json.dumps({
                "op": "split_current",
                "current_batch": {
                    "id": "b1", "expected_files": ["alpha/data/c1_1.md"],
                    "input_files": ["./alpha/data/chunks/part01.m4a"],
                },
                "insert_batches": [{
                    "id": "b1b", "title": "Chunk 1B", "expected_files": ["alpha/data/c1_2.md"],
                    "context_files": ["./alpha/data/chunks/part01b.m4a"], "prompt": "Part 1B.",
                }],
            }),
        )
        self.assertIsNone(u_err)
        assert upd is not None
        self.assertEqual(upd["current_batch"]["input_files"], ["alpha/data/chunks/part01.m4a"])
        self.assertEqual(upd["insert_batches"][0]["input_files"], ["alpha/data/chunks/part01b.m4a"])

        bad_man, bad_err = CaptureDirectiveValidator.validate_sprint_manifest(
            self.paths, self.validator,
            json.dumps({
                "sprint_id": "WAVE-BAD", "title": "Escape Input", "target_projects": ["alpha"],
                "batches": [{"id": "b1", "title": "Bad", "expected_files": ["alpha/data/out.md"], "input_files": ["../escape.m4a"], "prompt": "Fail."}],
            }),
        )
        self.assertIsNone(bad_man)
        self.assertIsNotNone(bad_err)

    def test_validate_fence_categories(self) -> None:
        """Enforce single-category Mode B fences and new-file '_and_' rejection."""
        cat_d, err_d = CaptureDirectiveValidator.validate_fence_categories(
            "[READ]\nAGENTS.md\n[/READ]\n[PROBE]\ncmd: ls\n[/PROBE]"
        )
        self.assertEqual((cat_d, err_d), ("discovery", None))

        mixed = "[FILE:alpha/lib/a.py]\nx = 1\n[/FILE:alpha/lib/a.py]\n[ATTACH]\n{}\n[/ATTACH]"
        cat_live, err_live = CaptureDirectiveValidator.validate_fence_categories(mixed)
        self.assertIsNone(cat_live)
        self.assertTrue("Single-category Mode B fence" in (err_live or ""))

        cat_hist, err_hist = CaptureDirectiveValidator.validate_fence_categories(
            mixed, allow_historical_replay=True
        )
        self.assertEqual((cat_hist, err_hist), ("write", None))

        new_and = self.root / "alpha" / "lib" / "bad_and_name.py"
        cat_bad, err_bad = CaptureDirectiveValidator.validate_fence_categories(
            {"FILE": [("alpha/lib/bad_and_name.py", new_and, "X = 1\n")]}
        )
        self.assertIsNone(cat_bad)
        self.assertTrue("basename stem contains '_and_'" in (err_bad or ""))

        new_and.parent.mkdir(parents=True, exist_ok=True)
        new_and.write_text("X = 0\n", encoding="utf-8")
        cat_ok, err_ok = CaptureDirectiveValidator.validate_fence_categories(
            {"FILE": [("alpha/lib/bad_and_name.py", new_and, "X = 1\n")]}
        )
        self.assertEqual((cat_ok, err_ok), ("write", None))

    def test_flow_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CaptureDirectiveValidator.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/CaptureDirectiveValidator.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
