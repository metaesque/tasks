"""Unit tests for mxy.tasks.LedgerApplier including [JSON] upserts and [PATCH] resolution."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.LedgerApplier import LedgerApplier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestLedgerApplier(unittest.TestCase):
    """Verify task deduplication, addendum numbering, contact upserts, and [PATCH] splicing."""

    def test_deduplicates_task_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            targets = paths.resolve_targets()
            applier = LedgerApplier(paths)
            state = applier.load_state()

            blocks1 = {
                "FILE": [],
                "FILE_PART": [],
                "JSON": [],
                "REM": [],
                "ADD": [],
                "TODO": ["- [ ] **[DUP-01]** First entry"],
                "ATTACH": [],
            }
            with contextlib.redirect_stdout(io.StringIO()):
                c1, _, err1 = applier.apply_blocks(blocks1, targets, state, "s1")
            self.assertIsNone(err1)
            self.assertEqual(c1["TODO"], 1)

            blocks2 = {
                "FILE": [],
                "FILE_PART": [],
                "JSON": [],
                "REM": [],
                "ADD": [],
                "TODO": ["- [ ] **[DUP-01]** Duplicate entry with new text"],
                "ATTACH": [],
            }
            with contextlib.redirect_stdout(io.StringIO()):
                c2, _, err2 = applier.apply_blocks(blocks2, targets, state, "s2")
            self.assertIsNone(err2)
            self.assertEqual(c2["TODO"], 0)

    def test_fresh_v11_addendum_uses_global_d_watermark_and_stamps_json_project_slug(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()

            v10_add = root / "hcip" / "data" / "hcip_master_v10_addendum.md"
            v10_add.write_text("## ADDENDUM SEGMENT 8\n* [D248] Old delta\n", encoding="utf-8")
            (root / "hcip" / "data" / "hcip_llm_v11.md").write_text(
                "# HCIP v11\nCovers [D1]-[D250].\n", encoding="utf-8"
            )
            (root / "hcip" / "data" / "tasks" / "hcip_playbook_v10.md").write_text(
                "# Playbook\n* Keep two-domain OPSEC.\n", encoding="utf-8"
            )

            targets = paths.resolve_targets()
            applier = LedgerApplier(paths)
            state = applier.load_state()

            blocks = {
                "FILE": [],
                "FILE_PART": [],
                "JSON": ['{"replies_to_stage": [], "quotes_extracted": []}'],
                "TODO": [],
                "REM": ["* Never type secrets on CLI."],
                "ADD": ["## [SEG_NEXT] - GATE DELTAS\n* [D_NEXT_1] First v11 delta"],
                "ATTACH": [],
            }
            with contextlib.redirect_stdout(io.StringIO()):
                counts, _, err = applier.apply_blocks(blocks, targets, state, "v11_turn")
            self.assertIsNone(err)
            self.assertEqual(counts["ADD"], 1)
            self.assertEqual(counts["REM"], 1)
            self.assertEqual(counts["JSON"], 1)

            saved_json = json.loads(targets["JSON"].read_text(encoding="utf-8"))
            self.assertEqual(saved_json["project_slug"], "hcip")

            hays_target = root / "hays" / "data" / "mail" / "draft_output.json"
            argv = applier.build_rfq_draft_argv(
                root / "mail" / "bin" / "dispatch_rfqs.py",
                hays_target,
                overwrite_drafts=True,
            )
            self.assertEqual(
                argv[-4 :],
                ["hays", "draft", str(hays_target), "--overwrite"],
            )

    def test_forwards_contacts_to_upsert_and_facts_extracted_from_json_channel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            (root / "hcip" / "data" / "mail" / "rfq_config.json").write_text(
                json.dumps(
                    {
                        "project_slug": "hcip",
                        "report_title": "HCIP",
                        "contact_categories": {
                            "community": {
                                "mode": "outreach",
                                "opsec_tier": 1,
                                "forbidden_outbound_substrings": ["Vera Rubin"],
                            },
                            "advisor": {"mode": "outreach", "opsec_tier": 3},
                        },
                    }
                ),
                encoding="utf-8",
            )

            targets = paths.resolve_targets()
            applier = LedgerApplier(paths)
            state = applier.load_state()

            bad_json = json.dumps(
                {
                    "replies_to_stage": [],
                    "quotes_extracted": [],
                    "contacts_to_upsert": [
                        {
                            "category": "community",
                            "name": "Local Farmer",
                            "emails": ["farmer@example.ca"],
                            "initial_subject": "Hays Update",
                            "initial_markdown": "Sharing Vera Rubin specs.",
                        }
                    ],
                }
            )
            with contextlib.redirect_stdout(io.StringIO()):
                _, _, bad_err = applier.apply_blocks(
                    {"JSON": [bad_json]}, targets, state, "bad_opsec"
                )
            self.assertIsNotNone(bad_err)
            self.assertFalse(
                (root / "hcip" / "data" / "mail" / "contacts" / "community.json").exists()
            )

            good_json = json.dumps(
                {
                    "replies_to_stage": [],
                    "quotes_extracted": [],
                    "contacts_to_upsert": [
                        {
                            "category": "advisor",
                            "name": "Dr. Paul Parks",
                            "org": "Medicine Hat Regional Hospital",
                            "emails": ["pparks@example.org"],
                            "roles": ["expert"],
                            "person_id": "P-004",
                            "note": "Discussed rural ER sandbox scope.",
                            "initial_subject": "ER AI Sandbox Follow-Up",
                            "initial_markdown": "Hi Paul,\n\nThanks for meeting.\n\nBest,\n\nWade Holst",
                        }
                    ],
                    "facts_extracted": [
                        {
                            "rfq_key": "person__dr_paul_parks",
                            "person_id": "P-004",
                            "facts": ["Confirmed clinical advisory interest."],
                            "next_steps": "Share sandbox one-pager.",
                        }
                    ],
                }
            )
            with contextlib.redirect_stdout(io.StringIO()):
                counts, written_rels, good_err = applier.apply_blocks(
                    {"JSON": [good_json], "ATTACH": [{"target": "new"}]},
                    targets,
                    state,
                    "good_upsert",
                )
            self.assertIsNone(good_err)
            self.assertEqual(counts["JSON"], 1)
            self.assertEqual(counts["ATTACH"], 1)
            self.assertIn("hcip/data/mail/contacts/advisor.json", written_rels)
            self.assertIn("hcip/data/mail/CONTACTS_SUMMARY.md", written_rels)

            saved_draft = json.loads(targets["JSON"].read_text(encoding="utf-8"))
            self.assertEqual(len(saved_draft["contacts_to_upsert"]), 1)
            self.assertNotIn("note", saved_draft["contacts_to_upsert"][0])
            self.assertEqual(
                saved_draft["contacts_to_upsert"][0]["logged_note"],
                "Discussed rural ER sandbox scope.",
            )
            summary_txt = (
                root / "hcip" / "data" / "mail" / "CONTACTS_SUMMARY.md"
            ).read_text(encoding="utf-8")
            self.assertIn("person__dr_paul_parks", summary_txt)
            self.assertIn("Share sandbox one-pager.", summary_txt)

    def test_resolve_patches_and_apply_blocks_py_js_json_bak_and_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx", "hcip"):
                for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            targets = paths.resolve_targets()
            applier = LedgerApplier(paths)
            state = applier.load_state()

            py_rel = "tasks/lib/python/mxy/tasks/PatchTarget.py"
            py_abs = root / py_rel
            py_abs.parent.mkdir(parents=True, exist_ok=True)
            py_abs.write_text(
                "class Calc:\n"
                "    def value(self) -> int:\n"
                "        return 1\n",
                encoding="utf-8",
            )

            js_rel = "chatx/lib/javascript/mxy/chatx/PatchWidget.js"
            js_abs = root / js_rel
            js_abs.parent.mkdir(parents=True, exist_ok=True)
            js_abs.write_text(
                "export class PatchWidget {\n"
                "  label() {\n"
                "    return 'old';\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )

            json_rel = "hcip/data/patch_cfg.json"
            json_abs = root / json_rel
            json_abs.parent.mkdir(parents=True, exist_ok=True)
            json_abs.write_text(
                json.dumps({"items": [{"name": "alpha", "enabled": False}]}, indent=2) + "\n",
                encoding="utf-8",
            )

            patch_entries = [
                (
                    py_rel,
                    py_abs,
                    "@@ replace Calc.value\ndef value(self) -> int:\n    return 2\n",
                ),
                (
                    py_rel,
                    py_abs,
                    "@@ insert_after Calc.value\ndef extra(self) -> int:\n    return 3\n",
                ),
                (
                    js_rel,
                    js_abs,
                    "@@ replace PatchWidget.label\nlabel() {\n  return 'new';\n}\n",
                ),
                (
                    json_rel,
                    json_abs,
                    json.dumps(
                        {
                            "operations": [
                                {"op": "set", "path": "items[name=alpha].enabled", "value": True}
                            ]
                        }
                    ),
                ),
            ]
            resolved, p_errs = applier.resolve_patches(patch_entries)
            self.assertEqual(p_errs, [])
            self.assertEqual(len(resolved), 3)

            with contextlib.redirect_stdout(io.StringIO()):
                counts, written_rels, app_err = applier.apply_blocks(
                    {"PATCH": patch_entries}, targets, state, "patch-test"
                )
            self.assertIsNone(app_err)
            self.assertEqual(counts["PATCH"], 4)
            self.assertEqual(counts["FILE"], 3)
            self.assertEqual(written_rels, [py_rel, js_rel, json_rel])
            self.assertTrue(Path(str(py_abs) + ".bak").is_file())
            self.assertTrue(Path(str(js_abs) + ".bak").is_file())
            self.assertTrue(Path(str(json_abs) + ".bak").is_file())
            self.assertIn(
                "    def extra(self) -> int:\n        return 3",
                py_abs.read_text(encoding="utf-8"),
            )
            self.assertIn("return 'new';", js_abs.read_text(encoding="utf-8"))
            self.assertTrue(
                json.loads(json_abs.read_text(encoding="utf-8"))["items"][0]["enabled"]
            )

            # Verify base_overrides takes precedence over live disk content
            ov_resolved, ov_errs = applier.resolve_patches(
                [
                    (
                        py_rel,
                        py_abs,
                        "@@ replace Calc.override_fn\ndef override_fn(self) -> int:\n    return 99\n",
                    )
                ],
                base_overrides={
                    py_rel: "class Calc:\n    def override_fn(self) -> int:\n        return 10\n"
                },
            )
            self.assertEqual(ov_errs, [])
            self.assertIn("return 99", ov_resolved[0][2])

            # Missing target fails closed without mutating companion files
            py_before_fail = py_abs.read_text(encoding="utf-8")
            _, _, fail_app_err = applier.apply_blocks(
                {
                    "PATCH": [
                        (
                            py_rel,
                            py_abs,
                            "@@ replace Calc.value\ndef value(self) -> int:\n    return 500\n",
                        ),
                        (
                            "tasks/lib/python/mxy/tasks/MissingFile.py",
                            root / "tasks/lib/python/mxy/tasks/MissingFile.py",
                            "@@ replace fn\ndef fn():\n    pass\n",
                        ),
                    ]
                },
                targets,
                state,
                "atomic-abort",
            )
            self.assertIsNotNone(fail_app_err)
            self.assertIn("does not exist", fail_app_err or "")
            self.assertEqual(py_abs.read_text(encoding="utf-8"), py_before_fail)

            # Post-splice syntax failure records candidate_content for quarantine unpacking
            _, bad_splice_errs = applier.resolve_patches(
                [
                    (
                        py_rel,
                        py_abs,
                        "@@ replace Calc.value\ndef value(self) -> int:\n    return 1 +\n",
                    )
                ]
            )
            self.assertEqual(len(bad_splice_errs), 1)
            self.assertEqual(bad_splice_errs[0]["channel"], "PATCH")
            self.assertIn("SyntaxError", bad_splice_errs[0]["message"])
            self.assertIsNotNone(bad_splice_errs[0]["candidate_content"])
            self.assertIn("return 1 +", bad_splice_errs[0]["candidate_content"] or "")

    def test_resolve_patches_markdown_subsections_preamble_and_errors(self) -> None:
        import tempfile
        from pathlib import Path
        from mxy.tasks.WorkspacePaths import WorkspacePaths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()

            md_rel = "tasks/docs/ROADMAP.md"
            md_abs = root / md_rel
            md_abs.parent.mkdir(parents=True, exist_ok=True)
            md_abs.write_text(
                "# Roadmap\n\nInitial intro.\n\n## Phase 1\n\nAlpha.\n\n## Phase 2\n\nBeta.\n",
                encoding="utf-8",
            )
            applier = LedgerApplier(paths)
            patch_body = (
                "@@ replace Roadmap >> #preamble\n"
                "Updated intro.\n\n"
                "@@ replace Roadmap >> Phase 1\n"
                "## Phase 1\n\n"
                "Alpha v2.\n"
            )
            resolved, errs = applier.resolve_patches([(md_rel, md_abs, patch_body)])
            self.assertEqual(errs, [])
            self.assertEqual(len(resolved), 1)
            self.assertIn(
                "# Roadmap\n\nUpdated intro.\n\n## Phase 1\n\nAlpha v2.\n",
                resolved[0][2],
            )

            targets = paths.resolve_targets()
            state = applier.load_state()
            blocks = {
                "TODO": [],
                "REM": [],
                "ADD": [],
                "JSON": [],
                "RFQ": [],
                "FILE": [],
                "FILE_PART": [],
                "PATCH": [(md_rel, md_abs, patch_body)],
            }
            counts, written, apply_err = applier.apply_blocks(
                blocks, targets, state, "md-patch-test"
            )
            self.assertIsNone(apply_err)
            self.assertEqual(counts["PATCH"], 1)
            self.assertIn(md_rel, written)
            self.assertTrue(md_abs.with_name("ROADMAP.md.bak").is_file())

            bad_res, bad_errs = applier.resolve_patches(
                [(md_rel, md_abs, "@@ replace Roadmap >> Missing\n## Missing\n\nBody.\n")]
            )
            self.assertEqual(bad_res, [])
            self.assertEqual(len(bad_errs), 1)
            self.assertIn("not found", bad_errs[0]["message"])

    def test_apply_blocks_records_external_writes_on_active_sprint_ledger(self) -> None:
        from mxy.tasks.SprintStateLedger import SprintStateLedger

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "hcip"):
                for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            targets = paths.resolve_targets()
            ledger_mgr = SprintStateLedger(paths)
            ledger_mgr.register_or_update_sprint(
                {
                    "sprint_id": "sprint-cli-hook",
                    "title": "CLI Hook Test",
                    "batches": [
                        {
                            "id": "1",
                            "title": "Write HookTarget",
                            "expected_files": ["tasks/lib/python/mxy/tasks/HookTarget.py"],
                            "run_tests": True,
                        }
                    ],
                },
                session_id="gemx:5",
            )

            target_rel = "tasks/lib/python/mxy/tasks/HookTarget.py"
            target_abs = root / target_rel
            applier = LedgerApplier(paths)
            state = applier.load_state()
            with contextlib.redirect_stdout(io.StringIO()):
                counts, written, err = applier.apply_blocks(
                    {"FILE": [(target_rel, target_abs, "HOOKED = 1\n")]},
                    targets,
                    state,
                    "cli-hodo",
                )
            self.assertIsNone(err)
            self.assertEqual(counts["FILE"], 1)
            self.assertEqual(written, [target_rel])

            rec = ledger_mgr.reconcile(sprint_id="sprint-cli-hook")
            self.assertTrue(rec["all_expected_verified"])
            self.assertTrue(rec["skip_reprompt_run_tests"])
            ext_writes = rec["ledger"]["batches"][0]["external_writes"]
            self.assertEqual(len(ext_writes), 1)
            self.assertEqual(ext_writes[0]["source"], "cli-hodo")

    def test_apply_blocks_enqueues_exec_only(self) -> None:
        from mxy.tasks.CaptureParser import CaptureParser
        from mxy.tasks.ExecQueueStore import ExecQueueStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "hcip"):
                for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            targets = paths.resolve_targets()
            parser = CaptureParser(paths)
            applier = LedgerApplier(paths)
            state = applier.load_state()
            marker = root / "tasks" / "data" / "must_not_run.txt"

            ticks5 = "\x60" * 5
            blocks, err = parser.parse_strict(
                f"{ticks5}text\n[EXEC]\n"
                f"cwd: tasks\n"
                f"touch {marker.name}\n"
                f"[/EXEC]\n{ticks5}\n"
            )
            self.assertIsNone(err)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                counts, _, app_err = applier.apply_blocks(blocks, targets, state, "exec-turn")
            self.assertIsNone(app_err)
            self.assertEqual(counts["EXEC"], 1)
            self.assertFalse(marker.exists())

            store = ExecQueueStore(paths)
            pending = store.list_items(status_filter="PENDING")
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["cwd"], "tasks")

            with contextlib.redirect_stdout(io.StringIO()):
                counts_dup, _, _ = applier.apply_blocks(blocks, targets, state, "exec-turn-dup")
            self.assertEqual(counts_dup["EXEC"], 0)
            self.assertEqual(len(store.list_items(status_filter="PENDING")), 1)

    def test_apply_blocks_append_and_tail_dedup(self) -> None:
        from mxy.tasks.CaptureParser import CaptureParser
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "hcip"):
                for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            md_rel = "tasks/docs/CHANGELOG.md"
            md_abs = root / md_rel
            md_abs.write_text("# Changelog\n\n## v1.13.10\n\n- Base.\n", encoding="utf-8")

            parser = CaptureParser(paths)
            applier = LedgerApplier(paths)
            state = applier.load_state()
            ticks5 = "\x60" * 5
            raw_cap = (
                f"{ticks5}text\n"
                f"[APPEND:{md_rel}]\n"
                "## v1.13.11\n\n- Lock-safe append for Wade Holst.\n"
                f"[/APPEND:{md_rel}]\n\n"
                "[APPEND:hcip/data/events.jsonl]\n"
                '{"seq": 1, "event": "append_ok"}\n'
                "[/APPEND:hcip/data/events.jsonl]\n"
                f"{ticks5}\n"
            )
            blocks, err = parser.parse_strict(raw_cap)
            self.assertIsNone(err)

            with contextlib.redirect_stdout(io.StringIO()):
                c1, written1, app_err1 = applier.apply_blocks(
                    blocks, paths.resolve_targets(), state, "b6-append"
                )
            self.assertIsNone(app_err1)
            self.assertEqual(c1["APPEND"], 2)
            self.assertEqual(written1, [md_rel, "hcip/data/events.jsonl"])
            self.assertTrue(Path(str(md_abs) + ".bak").is_file())
            self.assertGreaterEqual(len(state["ingested_block_hashes"]), 2)

            with contextlib.redirect_stdout(io.StringIO()):
                c2, written2, app_err2 = applier.apply_blocks(
                    blocks, paths.resolve_targets(), state, "b6-append-dup"
                )
            self.assertIsNone(app_err2)
            self.assertEqual(c2["APPEND"], 0)
            self.assertEqual(written2, [])

        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "LedgerApplier.py"
        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        self.assertEqual(verifier.verify_file(src_path), [])

    def test_resolve_patches_three_way_and_noop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            applier = LedgerApplier(paths)

            rel = "tasks/lib/python/mxy/tasks/ThreeWayTarget.py"
            abs_p = root / rel
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            base_src = (
                "class ThreeWayTarget:\n"
                "    def calc(self) -> int:\n"
                "        head = 1\n"
                "        mid = 2\n"
                "        stay = 3\n"
                "        tail = 4\n"
                "        return head + tail\n\n"
                "    def doomed(self) -> int:\n"
                "        return 0\n"
            )
            base_sha = applier.merger.cache_base_text(rel, base_src, source_route="/pack")
            ours_src = base_src.replace("head = 1", "head = 50")
            abs_p.write_text(ours_src, encoding="utf-8")

            patch_tail = (
                "@@ replace ThreeWayTarget.calc\n"
                "def calc(self) -> int:\n"
                "    head = 1\n"
                "    mid = 2\n"
                "    stay = 3\n"
                "    tail = 75\n"
                "    return head + tail\n"
            )
            resolved, errs = applier.resolve_patches(
                [(rel, abs_p, patch_tail)], base_hashes={rel: base_sha[:12]}
            )
            self.assertEqual(errs, [])
            self.assertIn("head = 50", resolved[0][2])
            self.assertIn("tail = 75", resolved[0][2])

            without_doomed = base_src.split("\n\n    def doomed")[0] + "\n"
            abs_p.write_text(without_doomed, encoding="utf-8")
            del_res, del_errs = applier.resolve_patches(
                [(rel, abs_p, "@@ delete ThreeWayTarget.doomed\n")]
            )
            self.assertEqual(del_errs, [])
            self.assertEqual(del_res[0][2], without_doomed)

    def test_apply_blocks_staged_merge_and_ref(self) -> None:
        import shutil as _shutil
        import subprocess as _sp

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / req).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            applier = LedgerApplier(paths)
            state = applier.load_state()

            rel = "tasks/lib/python/mxy/tasks/FileMerge.py"
            abs_p = root / rel
            abs_p.parent.mkdir(parents=True, exist_ok=True)
            base_src = "A = 1\nB = 2\nC = 3\nD = 4\n"
            base_sha = applier.merger.cache_base_text(rel, base_src, source_route="/workspace-files")
            abs_p.write_text("A = 10\nB = 2\nC = 3\nD = 4\n", encoding="utf-8")

            if _shutil.which("git"):
                env = {
                    "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
                    "HOME": str(root),
                    "GIT_AUTHOR_NAME": "Wade Holst",
                    "GIT_AUTHOR_EMAIL": "wade@hq.example.com",
                    "GIT_COMMITTER_NAME": "Wade Holst",
                    "GIT_COMMITTER_EMAIL": "wade@hq.example.com",
                }
                _sp.run(["git", "init"], cwd=root, env=env, check=True, capture_output=True)

            blocks = {
                "FILE": [(rel, abs_p, "A = 1\nB = 2\nC = 3\nD = 40\n")],
                "BASE_HASHES": {rel: base_sha[:12]},
                "CHECKPOINT": {"sprint_id": "s_p1", "batch_id": "B2"},
            }
            with contextlib.redirect_stdout(io.StringIO()):
                counts, written, err = applier.apply_blocks(
                    blocks, paths.resolve_targets(), state, "b2-merge"
                )
            self.assertIsNone(err)
            self.assertEqual(counts["FILE"], 1)
            self.assertEqual(written, [rel])
            self.assertEqual(abs_p.read_text(encoding="utf-8"), "A = 10\nB = 2\nC = 3\nD = 40\n")
            if _shutil.which("git"):
                self.assertEqual(
                    state.get("last_checkpoint_ref"), "refs/metaclaw/checkpoints/s_p1/B2"
                )

class TestLedgerApplierRfqRouting(unittest.TestCase):
    """Verify [RFQ:<project>] routes draft_output.json to the named campaign directory."""

    def test_applies_rfq_project_block_to_target_campaign_draft_output(self) -> None:
        import json as _json
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from mxy.tasks.CaptureParser import CaptureParser

        with _tempfile.TemporaryDirectory() as td:
            root = _Path(td).resolve()
            for proj in ("hcip", "hays", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "data" / "mail").mkdir(parents=True, exist_ok=True)

            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            parser = CaptureParser(paths)
            applier = LedgerApplier(paths)

            blocks, err = parser.parse_strict(
                "`````text\n[RFQ:hays]\n"
                '{"replies_to_stage": [{"rfq_key": "01__tent", "reply_markdown": "Thanks."}]}\n'
                "[/RFQ:hays]\n`````\n"
            )
            self.assertIsNone(err)
            with contextlib.redirect_stdout(io.StringIO()):
                counts, written, apply_err = applier.apply_blocks(
                    blocks, paths.resolve_targets(), {}, "test-rfq"
                )
            self.assertIsNone(apply_err)
            self.assertEqual(counts["RFQ"], 1)
            self.assertEqual(counts["JSON"], 1)
            self.assertIn("hays/data/mail/draft_output.json", written)
            written_obj = _json.loads(
                (root / "hays" / "data" / "mail" / "draft_output.json").read_text(encoding="utf-8")
            )
            self.assertEqual(written_obj["project_slug"], "hays")


if __name__ == "__main__":
    unittest.main()
