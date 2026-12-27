"""Unit tests for mxy.tasks.BatchEntropyCalibrator entropy sizing & K-leaf splits."""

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

from mxy import tasks  # noqa: E402  # BatchEntropyCalibrator


class TestBatchEntropyCalibrator(unittest.TestCase):
    """Verifies 80-90% entropy batch calibration, stream-drop step-down, & K-leaf splits."""

    def setUp(self) -> None:
        """Create temporary workspace root with sample code and config files."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root, domain_project="tasks")
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up temporary workspace directory."""
        self.tmp.cleanup()

    def test_compute_validator_file_cap(self) -> None:
        """Matches common SprintManifestValidator 6-file and 8-file config caps."""
        cal = tasks.BatchEntropyCalibrator
        self.assertEqual(
            cal.compute_validator_file_cap(["tasks/lib/A.py", "tasks/tests/TestA.py"]),
            6,
        )
        self.assertEqual(
            cal.compute_validator_file_cap(
                ["tasks/lib/A.py", "chatx/manifest.json", "chatx/docs/AGENTS.md"]
            ),
            6,
        )
        self.assertEqual(
            cal.compute_validator_file_cap(
                [
                    "tasks/lib/A.py",
                    "chatx/manifest.json",
                    "chatx/docs/AGENTS.md",
                    "chatx/docs/CHANGELOG.markdown",
                ]
            ),
            8,
        )

    def test_calibrate_batch_patch_vs_complex(self) -> None:
        """Separates mechanical PATCH (18-28 KB, 5-6/8f) from complex FILE (20-30 KB, 2-4f)."""
        cal = tasks.BatchEntropyCalibrator
        patch_entries = [
            {
                "rel_path": f"tasks/lib/python/mxy/tasks/Mod{i}.py",
                "exists": True,
                "lines": 320,
                "bytes": 16_000,
                "mode": "PATCH",
                "mandatory_patch": True,
            }
            for i in range(6)
        ]
        mech = cal.calibrate_batch(patch_entries, gear="MED", consecutive_stream_drops=1)
        self.assertEqual(mech["entropy_tier"], "mechanical_patch")
        self.assertEqual(mech["turn_capacity_target"], "80-90%")
        self.assertFalse(mech["stepped_down"])
        self.assertEqual((mech["target_min_kb"], mech["target_max_kb"]), (18, 28))
        self.assertEqual(
            (mech["recommended_min_files"], mech["recommended_max_files"]), (5, 6)
        )

        cfg_patch_entries = [
            *patch_entries[:5],
            {"rel_path": "chatx/manifest.json", "exists": True, "lines": 40, "bytes": 1200, "mode": "FILE"},
            {"rel_path": "chatx/package.json", "exists": True, "lines": 35, "bytes": 900, "mode": "FILE"},
            {"rel_path": "chatx/docs/CHANGELOG.md", "exists": True, "lines": 80, "bytes": 3200, "mode": "FILE"},
        ]
        mech_cfg = cal.calibrate_batch(cfg_patch_entries, gear="MED")
        self.assertEqual(mech_cfg["entropy_tier"], "mechanical_patch")
        self.assertEqual(mech_cfg["validator_file_cap"], 8)
        self.assertEqual(mech_cfg["recommended_max_files"], 8)

        complex_entries = [
            {"rel_path": "tasks/lib/python/mxy/tasks/NewEngine.py", "exists": False, "lines": 0, "bytes": 0, "mode": "FILE"},
            {"rel_path": "tasks/tests/python/mxy/tasks/TestNewEngine.py", "exists": False, "lines": 0, "bytes": 0, "mode": "FILE"},
            patch_entries[0],
        ]
        comp = cal.calibrate_batch(complex_entries, gear="MED", consecutive_stream_drops=1)
        self.assertEqual(comp["entropy_tier"], "complex_file")
        self.assertFalse(comp["stepped_down"])
        self.assertEqual((comp["target_min_kb"], comp["target_max_kb"]), (20, 30))
        self.assertEqual(
            (comp["recommended_min_files"], comp["recommended_max_files"]), (2, 4)
        )

        dropped = cal.calibrate_batch(complex_entries, gear="MED", consecutive_stream_drops=2)
        self.assertTrue(dropped["stepped_down"])
        self.assertEqual((dropped["target_min_kb"], dropped["target_max_kb"]), (12, 15))
        self.assertEqual(dropped["recommended_max_files"], 3)

    def test_partition_k_leaf_batches_pairs(self) -> None:
        """Partitions oversized complex batch into K paired lib+test leaves in 1 shot."""
        cal = tasks.BatchEntropyCalibrator
        entries = []
        for name in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon"):
            entries.append({
                "rel_path": f"tasks/lib/python/mxy/tasks/{name}.py",
                "exists": False, "lines": 0, "bytes": 0, "mode": "FILE",
            })
            entries.append({
                "rel_path": f"tasks/tests/python/mxy/tasks/Test{name}.py",
                "exists": False, "lines": 0, "bytes": 0, "mode": "FILE",
            })
        plan = cal.partition_k_leaf_batches(entries, batch_id="b2-big-architecture", gear="MED")
        self.assertTrue(plan["needs_split"])
        self.assertGreaterEqual(plan["leaf_count"], 3)
        covered = []
        for leaf in plan["leaves"]:
            self.assertLessEqual(len(leaf["id"]), 24)
            self.assertLessEqual(len(leaf["expected_files"]), 4)
            covered.extend(leaf["expected_files"])
        self.assertEqual(covered, [e["rel_path"] for e in entries])
        adv = str(plan["advisory"] or "")
        self.assertTrue("ONE split_current shot" in adv and "`" not in adv)

    def test_pair_expected_file_paths_mirrors(self) -> None:
        """Pairs interleaved and test-first 1:1 mirrors while preserving dotfiles."""
        cal = tasks.BatchEntropyCalibrator
        scattered = [
            ".gitignore",
            "tasks/tests/python/mxy/tasks/TestGamma.py",
            "tasks/lib/python/mxy/tasks/Alpha.py",
            "tasks/lib/python/mxy/tasks/Beta.py",
            "tasks/tests/python/mxy/tasks/TestAlpha.py",
            "tasks/lib/python/mxy/tasks/Gamma.py",
            "tasks/tests/python/mxy/tasks/TestBeta.py",
        ]
        units = cal.pair_expected_file_paths(scattered)
        self.assertEqual(
            units,
            [
                [".gitignore"],
                [
                    "tasks/lib/python/mxy/tasks/Gamma.py",
                    "tasks/tests/python/mxy/tasks/TestGamma.py",
                ],
                [
                    "tasks/lib/python/mxy/tasks/Alpha.py",
                    "tasks/tests/python/mxy/tasks/TestAlpha.py",
                ],
                [
                    "tasks/lib/python/mxy/tasks/Beta.py",
                    "tasks/tests/python/mxy/tasks/TestBeta.py",
                ],
            ],
        )

    def test_auto_split_batches_7_to_12_and_cap(self) -> None:
        """Auto-splits 7..12-file batches into <=6-file paired sub-batches and blocks >12."""
        cal = tasks.BatchEntropyCalibrator
        ten_files = [
            *[f"tasks/lib/python/mxy/tasks/M{i}.py" for i in range(1, 6)],
            *[f"tasks/tests/python/mxy/tasks/TestM{i}.py" for i in range(1, 6)],
        ]
        split_res, did_split, err = cal.auto_split_batches(
            [
                {
                    "id": "b1",
                    "title": "Five Pairs",
                    "gear": "HIGH",
                    "expected_files": ten_files,
                    "run_tests": True,
                    "prompt": "Implement M1..M5.",
                },
                {
                    "id": "b1a",
                    "title": "Existing Collision",
                    "gear": "MED",
                    "expected_files": ["tasks/Makefile"],
                    "run_tests": False,
                    "prompt": "Keep unique IDs.",
                },
            ]
        )
        self.assertIsNone(err)
        self.assertTrue(did_split)
        assert split_res is not None
        self.assertEqual([b["id"] for b in split_res], ["b1_a2", "b1b", "b1a"])
        self.assertEqual([len(b["expected_files"]) for b in split_res], [6, 4, 1])
        for i in range(1, 6):
            lib_p = f"tasks/lib/python/mxy/tasks/M{i}.py"
            tst_p = f"tasks/tests/python/mxy/tasks/TestM{i}.py"
            owner = next(b for b in split_res if lib_p in b["expected_files"])
            self.assertIn(tst_p, owner["expected_files"])

        over_res, over_did, over_err = cal.auto_split_batches(
            [
                {
                    "id": "b-over",
                    "title": "Thirteen Files",
                    "gear": "MED",
                    "expected_files": [f"tasks/lib/F{i}.py" for i in range(1, 14)],
                    "run_tests": True,
                    "prompt": "Too large.",
                }
            ]
        )
        self.assertIsNone(over_res)
        self.assertFalse(over_did)
        self.assertIn("exceeding max 12", over_err or "")

    def test_auto_split_batches_complex(self) -> None:
        """Splits complex_file batches creating >=2 new lib classes into paired sub-batches."""
        cal = tasks.BatchEntropyCalibrator
        batches = [
            {
                "id": "B1",
                "title": "Two New Classes",
                "gear": "MED",
                "tier": "mechanical",
                "model": "4 Neon",
                "expected_files": [
                    "tasks/lib/python/mxy/tasks/NewAlpha.py",
                    "tasks/lib/python/mxy/tasks/NewBeta.py",
                    "tasks/tests/python/mxy/tasks/TestNewAlpha.py",
                    "tasks/tests/python/mxy/tasks/TestNewBeta.py",
                ],
                "run_tests": True,
                "prompt": "Create NewAlpha and NewBeta with 1:1 tests.",
            }
        ]
        split_res, did_split, err = cal.auto_split_batches(batches, paths=self.paths)
        self.assertIsNone(err)
        self.assertTrue(did_split)
        assert split_res is not None
        self.assertEqual([b["id"] for b in split_res], ["B1a", "B1b"])
        self.assertEqual(
            split_res[0]["expected_files"],
            [
                "tasks/lib/python/mxy/tasks/NewAlpha.py",
                "tasks/tests/python/mxy/tasks/TestNewAlpha.py",
            ],
        )
        self.assertEqual(
            split_res[1]["expected_files"],
            [
                "tasks/lib/python/mxy/tasks/NewBeta.py",
                "tasks/tests/python/mxy/tasks/TestNewBeta.py",
            ],
        )
        self.assertEqual(split_res[0]["model"], "4 Neon")

    def test_auto_split_batches_bytes(self) -> None:
        """Splits batches exceeding 25 KB HIGH or 30 KB MED estimated output upfront."""
        cal = tasks.BatchEntropyCalibrator
        big_src = "x = '" + ("a" * 30) + "'\n" * 1
        big_body = ("x = '" + ("a" * 30) + "'\n") * 700
        rels = []
        for idx in range(1, 7):
            rel = f"tasks/lib/python/mxy/tasks/BigMod{idx}.py"
            abs_p = self.root / rel
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            abs_p.write_text(big_body, encoding="utf-8")
            rels.append(rel)

        high_res, high_did, high_err = cal.auto_split_batches(
            [{"id": "B2", "title": "Heavy HIGH", "gear": "HIGH", "expected_files": rels[:5], "prompt": "Patch."}],
            paths=self.paths,
        )
        self.assertIsNone(high_err)
        self.assertTrue(high_did)
        assert high_res is not None
        self.assertEqual([b["id"] for b in high_res], ["B2a", "B2b"])

        med_res, med_did, med_err = cal.auto_split_batches(
            [{"id": "B3", "title": "Heavy MED", "gear": "MED", "expected_files": rels, "prompt": "Patch."}],
            paths=self.paths,
        )
        self.assertIsNone(med_err)
        self.assertTrue(med_did)
        assert med_res is not None
        self.assertEqual([b["id"] for b in med_res], ["B3a", "B3b"])

        small_rel = "tasks/lib/python/mxy/tasks/SmallMod.py"
        (self.root / small_rel).write_text(big_src, encoding="utf-8")
        keep_res, keep_did, keep_err = cal.auto_split_batches(
            [{"id": "B4", "title": "Single Class", "gear": "HIGH", "expected_files": [small_rel], "prompt": "Edit."}],
            paths=self.paths,
        )
        self.assertIsNone(keep_err)
        self.assertFalse(keep_did)
        assert keep_res is not None
        self.assertEqual([b["id"] for b in keep_res], ["B4"])

    def test_auto_split_batches_coalesce(self) -> None:
        """Fold trivial < 8 KB changelog/version tail micro-batches into prior batch."""
        cal = tasks.BatchEntropyCalibrator
        mod_rel = "tasks/lib/python/mxy/tasks/CoalesceTarget.py"
        tst_rel = "tasks/tests/python/mxy/tasks/TestCoalesceTarget.py"
        for rel, body in (
            (mod_rel, "X = 1\n"),
            (tst_rel, "import unittest\n"),
            ("tasks/docs/CHANGELOG.md", "# Changelog\n"),
            ("tasks/project.json", '{"version": "1.13.44"}\n'),
        ):
            abs_p = self.root / rel
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            abs_p.write_text(body, encoding="utf-8")
        batches = [
            {
                "id": "B1",
                "title": "Feature batch",
                "gear": "MED",
                "expected_files": [mod_rel, tst_rel],
                "run_tests": True,
                "prompt": "Implement CoalesceTarget.",
            },
            {
                "id": "B2-changelog",
                "title": "Update changelog and version",
                "gear": "MED",
                "expected_files": ["tasks/docs/CHANGELOG.md", "tasks/project.json"],
                "run_tests": False,
                "prompt": "Record changelog and version bump.",
            },
        ]
        res, did_mod, err = cal.auto_split_batches(batches, paths=self.paths)
        self.assertIsNone(err)
        self.assertTrue(did_mod)
        assert res is not None
        self.assertEqual([b["id"] for b in res], ["B1"])
        self.assertEqual(
            res[0]["expected_files"],
            [mod_rel, tst_rel, "tasks/docs/CHANGELOG.md", "tasks/project.json"],
        )

    def test_auto_split_split_current_and_dot_test(self) -> None:
        """Auto-splits 7..12-file current_batch in split_current and pairs .test.js."""
        cal = tasks.BatchEntropyCalibrator
        dot_units = cal.pair_expected_file_paths(
            [
                "./chatx/tests/javascript/mxy/chatx/Widget.test.js",
                "./chatx/lib/javascript/mxy/chatx/Widget.js",
            ]
        )
        self.assertEqual(
            dot_units,
            [
                [
                    "chatx/lib/javascript/mxy/chatx/Widget.js",
                    "chatx/tests/javascript/mxy/chatx/Widget.test.js",
                ]
            ],
        )

        split_pair, did_split, err = cal.auto_split_split_current(
            {
                "id": "B1",
                "title": "Oversized Rescope",
                "gear": "HIGH",
                "expected_files": [
                    *[f"tasks/lib/python/mxy/tasks/S{i}.py" for i in range(1, 5)],
                    *[f"tasks/tests/python/mxy/tasks/TestS{i}.py" for i in range(1, 5)],
                ],
            },
            [
                {
                    "id": "B1-tail",
                    "title": "Tail Batch",
                    "gear": "MED",
                    "expected_files": ["tasks/Makefile"],
                    "run_tests": False,
                    "prompt": "Keep tail.",
                }
            ],
        )
        self.assertIsNone(err)
        self.assertTrue(did_split)
        assert split_pair is not None
        cur_out, ins_out = split_pair
        self.assertEqual(cur_out["id"], "B1a")
        self.assertEqual(len(cur_out["expected_files"]), 4)
        self.assertEqual([b["id"] for b in ins_out], ["B1b", "B1-tail"])
        self.assertEqual(len(ins_out[0]["expected_files"]), 4)

    def test_evaluate_split_current_degenerate(self) -> None:
        """Rejects degenerate 2-way splits leaving oversized tail while allowing balanced 2-way."""
        cal = tasks.BatchEntropyCalibrator
        lib_dir = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks"
        tst_dir = self.root / "tasks" / "tests" / "python" / "mxy" / "tasks"
        lib_dir.mkdir(parents=True, exist_ok=True)
        tst_dir.mkdir(parents=True, exist_ok=True)
        (lib_dir / "ExistingBig.py").write_text("x = 1\n" * 650, encoding="utf-8")

        ok_bal, meta_bal = cal.evaluate_split_current(
            self.paths,
            current_files=["tasks/lib/python/mxy/tasks/NewA.py", "tasks/tests/python/mxy/tasks/TestNewA.py"],
            insert_batches=[{
                "id": "B1B",
                "gear": "MED",
                "expected_files": [
                    "tasks/lib/python/mxy/tasks/NewB.py",
                    "tasks/tests/python/mxy/tasks/TestNewB.py",
                ],
            }],
        )
        self.assertTrue(ok_bal)
        self.assertFalse(meta_bal["degenerate_two_way"])

        ok_deg, meta_deg = cal.evaluate_split_current(
            self.paths,
            current_files=["tasks/lib/python/mxy/tasks/NewA.py", "tasks/tests/python/mxy/tasks/TestNewA.py"],
            insert_batches=[{
                "id": "B1B",
                "gear": "MED",
                "expected_files": [
                    "tasks/lib/python/mxy/tasks/NewB.py",
                    "tasks/tests/python/mxy/tasks/TestNewB.py",
                    "tasks/lib/python/mxy/tasks/NewC.py",
                    "tasks/tests/python/mxy/tasks/TestNewC.py",
                    "tasks/lib/python/mxy/tasks/ExistingBig.py",
                    "tasks/tests/python/mxy/tasks/TestExistingBig.py",
                ],
            }],
            current_id="B1",
        )
        self.assertFalse(ok_deg)
        self.assertTrue(meta_deg["degenerate_two_way"])
        err_msg = str(meta_deg["error"] or "")
        self.assertTrue("degenerate 2-way split" in err_msg and "ONE split_current shot" in err_msg)

    def test_build_stream_drop_advisory(self) -> None:
        """Hydrates Stream-Drop Step-Down Advisory from sprint_prebatch_contract.md."""
        cal = tasks.BatchEntropyCalibrator
        for low_val in (0, 1, True, False, None, "invalid"):
            self.assertIsNone(cal.build_stream_drop_advisory(low_val))

        adv = cal.build_stream_drop_advisory(
            2, chat_scope="/u/1/app/c42", batch_id="b13-prompts"
        )
        self.assertIsNotNone(adv)
        assert adv is not None
        self.assertEqual(adv["code"], cal.STREAM_DROP_ADVISORY_CODE)
        self.assertEqual(adv["consecutive_stream_drops"], 2)
        self.assertEqual(adv["min_output_kb"], 12)
        self.assertEqual(adv["max_output_kb"], 15)
        self.assertEqual(adv["max_output_bytes"], 15_360)
        self.assertEqual(adv["recommended_op"], "split_current")
        msg = str(adv["message"])
        for needle in (
            cal.STREAM_DROP_ADVISORY_CODE,
            "2 consecutive ERROR_STREAM cutoffs",
            "/u/1/app/c42",
            "b13-prompts",
            "<= 12-15 KB",
            "<= 15 KB",
            "split_current",
        ):
            self.assertTrue(
                needle in msg,
                f"Missing {needle!r} in {len(msg)}B (head={msg[:120]!r})",
            )
        self.assertTrue("`" not in msg, msg[:120])

        snip_dir = self.root / "config" / "prompts" / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "drop_note.md").write_text(
            "Emit surgical PATCH blocks only.", encoding="utf-8"
        )
        (self.root / "config" / "prompts" / "sprint_prebatch_contract.md").write_text(
            "# Contract\n\n"
            "## Stream-Drop Step-Down Advisory\n\n"
            "- **Custom Drop Gate ({{CONSECUTIVE_DROPS}} on {{BATCH_ID}}):** "
            "{{SNIPPET:drop_note}}\n\n"
            "## Consecutive-Read Convergence Nudge\n"
            "Ignored section.\n",
            encoding="utf-8",
        )
        ov_adv = cal.build_stream_drop_advisory(
            3, batch_id="B9", projects_root=self.root
        )
        assert ov_adv is not None
        ov_msg = str(ov_adv["message"])
        self.assertTrue(
            "Custom Drop Gate (3 on B9)" in ov_msg
            and "Emit surgical PATCH blocks only." in ov_msg
            and "Ignored section" not in ov_msg
            and "`" not in ov_msg,
            ov_msg[:140],
        )

    def test_flow_oo_granularity_verifier(self) -> None:
        """Verifies BatchEntropyCalibrator satisfies OoGranularityVerifier bounds."""
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BatchEntropyCalibrator.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/BatchEntropyCalibrator.py",
            src_p.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
