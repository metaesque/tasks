"""Unit tests for mxy.tasks.IngestRepairMerger quarantine hunk merge & >12 KB repair."""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # noqa: E402


class TestIngestRepairMerger(unittest.TestCase):
    """Verify non-overlapping quarantine PATCH overlays, >12 KB new files, & claims."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("alpha", "tasks"):
            for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_prepareOverlay_preserves_patch_hunks(self) -> None:
        """Preserve __imports__ and non-overlapping methods across syntax overlays."""
        rel = "alpha/lib/python/mxy/alpha/OverlaySvc.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        pad = "".join(
            f"    CONST_ENTRY_{i:03d} = 'segment_payload_{i:03d}'\n"
            for i in range(300)
        )
        abs_p.write_text(
            '"""Overlay target."""\n\nimport sys\n\n\nclass OverlaySvc:\n'
            '    """Overlay target."""\n\n'
            + pad
            + "\n    def alpha(self) -> int:\n"
            '        """Alpha."""\n        return 1\n\n'
            "    def beta(self) -> int:\n"
            '        """Beta."""\n        return 2\n',
            encoding="utf-8",
        )
        self.assertGreaterEqual(abs_p.stat().st_size, 12288)

        turn1 = (
            "[FILE:alpha/lib/python/mxy/alpha/CleanPeer.py]\n"
            '"""Clean peer."""\n\nclass CleanPeer:\n    """Peer."""\n'
            "    def ok(self) -> int:\n"
            '        """Ok."""\n        return 5\n'
            "[/FILE:alpha/lib/python/mxy/alpha/CleanPeer.py]\n"
            f"[PATCH:{rel}]\n"
            "@@ replace __imports__\nimport os\nimport sys\n\n"
            "@@ replace OverlaySvc.alpha\ndef alpha(self) -> int:\n"
            '    """Alpha."""\n    return 10\n\n'
            "@@ replace OverlaySvc.missing_sym\ndef missing_sym(self) -> int:\n    return 0\n"
            f"[/PATCH:{rel}]"
        )
        c1, r1 = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=turn1, origin_session_id="gemx:71", origin_tab_id=71
        )
        self.assertEqual(c1, 400)
        self.assertTrue(r1["quarantined"])
        self.assertEqual(
            r1["staged_quarantine_files"],
            ["alpha/lib/python/mxy/alpha/CleanPeer.py"],
        )

        turn2 = (
            f"[PATCH:{rel}]\n"
            "@@ replace OverlaySvc.beta\ndef beta(self) -> int:\n"
            '    """Beta."""\n    return 20 + self._helper()\n\n'
            "@@ insert_after OverlaySvc.beta\ndef _helper(self) -> int:\n    return 5\n"
            f"[/PATCH:{rel}]"
        )
        c2, r2 = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=turn2,
            merge_quarantine=True,
            origin_session_id="gemx:71",
            origin_tab_id=71,
        )
        self.assertEqual(c2, 200, msg=str(r2))
        self.assertTrue(r2["promoted_from_quarantine"])
        disk_after = abs_p.read_text(encoding="utf-8")
        self.assertTrue("import os\n" in disk_after)
        self.assertTrue("return 10\n" in disk_after)
        self.assertTrue("return 20 + self._helper()\n" in disk_after)
        self.assertTrue((self.root / "alpha/lib/python/mxy/alpha/CleanPeer.py").is_file())

    def test_prepareIngest_converts_12kb_new_file(self) -> None:
        """Accept/convert [FILE:...] repairs on >12 KB intra-batch newly created files."""
        rel = "alpha/lib/python/mxy/alpha/BigCreated.py"
        methods_v1 = "".join(
            f"    def step_{i:02d}(self, x: int) -> int:\n"
            f'        """Step {i}."""\n        return x + {i}\n\n'
            for i in range(12)
        )
        pad_consts = "".join(
            f"    PAD_ENTRY_{i:03d} = 'segment_payload_{i:03d}'\n"
            for i in range(300)
        )
        body_v1 = (
            '"""Created in active batch."""\n\nimport sys\n\n\nclass BigCreated:\n'
            '    """Big new class."""\n\n'
            + pad_consts
            + "\n"
            + methods_v1
        )
        self.assertGreaterEqual(len(body_v1.encode("utf-8")), 12288)
        base_hashes: dict[str, str] = {}
        c1, r1 = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f"[FILE:{rel}]\n{body_v1}[/FILE:{rel}]",
            base_hashes=base_hashes,
            origin_session_id="gemx:82",
            origin_tab_id=82,
            sprint_id="SPR-NEW12K",
            batch_id="b1",
        )
        self.assertEqual(c1, 200)
        sha_v1 = r1["refreshed_base_hashes"][rel]
        self.assertEqual(base_hashes[rel], sha_v1)

        body_v2 = body_v1.replace("return x + 0", "return x + 900")
        c2, r2 = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f"[FILE:{rel}]\n{body_v2}[/FILE:{rel}]",
            base_hashes=base_hashes,
            origin_session_id="gemx:82",
            origin_tab_id=82,
            sprint_id="SPR-NEW12K",
            batch_id="b1",
        )
        self.assertEqual(c2, 200, msg=str(r2))
        self.assertNotEqual(r2["refreshed_base_hashes"][rel], sha_v1)
        self.assertEqual(base_hashes[rel], r2["refreshed_base_hashes"][rel])
        self.assertTrue("return x + 900" in (self.root / rel).read_text(encoding="utf-8"))

        body_v3 = body_v2.replace('"""Created in active batch."""', '"""Updated header."""')
        c3, r3 = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f"[FILE:{rel}]\n{body_v3}[/FILE:{rel}]",
            base_hashes={rel: sha_v1},
            origin_session_id="gemx:82",
            origin_tab_id=82,
            sprint_id="SPR-NEW12K",
            batch_id="b1",
        )
        self.assertEqual(c3, 200, msg=str(r3))
        self.assertTrue('"""Updated header."""' in (self.root / rel).read_text(encoding="utf-8"))

    def test_partitionOoViolations_soft_commit(self) -> None:
        """Soft-commit <1,100L OO debt with oo_debt_items and skip batch OO check."""
        rel_soft = "alpha/lib/python/mxy/alpha/SoftOverweight.py"
        lines_770 = "".join(f"    ATTR_{i:03d} = {i}\n" for i in range(760))
        soft_src = (
            '"""Soft overweight."""\n\nclass SoftOverweight:\n'
            '    """Over 750L but under 1100L."""\n\n'
            + lines_770
            + "\n    def run(self) -> int:\n"
            '        """Run."""\n        return 1\n'
        )
        c_soft, r_soft = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=f"[FILE:{rel_soft}]\n{soft_src}[/FILE:{rel_soft}]"
        )
        self.assertEqual(c_soft, 200, msg=str(r_soft))
        self.assertTrue((self.root / rel_soft).is_file())
        self.assertTrue(r_soft["has_oo_debt"])
        self.assertEqual(len(r_soft["oo_debt_items"]), 1)
        item = r_soft["oo_debt_items"][0]
        self.assertEqual(item["rel_path"], rel_soft)
        self.assertEqual(item["test_mirror_rel"], "alpha/tests/python/mxy/alpha/TestSoftOverweight.py")
        self.assertGreater(item["file_lines"], 750)
        self.assertGreater(item["excess_lines"], 0)

        rel_hard = "alpha/lib/python/mxy/alpha/HardBackstop.py"
        hard_src = (
            '"""Hard backstop."""\n\nclass HardBackstop:\n    """Over 1100L."""\n\n'
            + "".join(f"    ATTR_{i:04d} = {i}\n" for i in range(1105))
        )
        c_hard, r_hard = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths, raw_text=f"[FILE:{rel_hard}]\n{hard_src}[/FILE:{rel_hard}]"
        )
        self.assertEqual(c_hard, 422)
        self.assertTrue(r_hard["quarantined"])
        self.assertTrue(r_hard["oo_backstop_exceeded"])
        self.assertFalse((self.root / rel_hard).is_file())

        oo_dst = self.root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "OoGranularityVerifier.py"
        oo_dst.parent.mkdir(parents=True, exist_ok=True)
        oo_dst.write_text("# stub\n", encoding="utf-8")
        runner = tasks.SeatbeltTestRunner(self.paths, allow_unsandboxed_fallback=True)
        skipped = runner.build_static_check_specs(["alpha"], skip_oo_granularity=True)
        strict = runner.build_static_check_specs(["alpha"], skip_oo_granularity=False)
        stage4_all = runner.build_static_check_specs(["alpha"], all_projects=True, skip_oo_granularity=True)
        self.assertEqual([s["id"] for s in skipped if s["id"] == "oo_granularity"], [])
        self.assertEqual([s["id"] for s in strict if s["id"] == "oo_granularity"], ["oo_granularity"])
        self.assertEqual([s["id"] for s in stage4_all if s["id"] == "oo_granularity"], ["oo_granularity"])

    def test_partitionOoViolations_local(self) -> None:
        """Align soft-debt OO-Trim ceilings to stricter 650L/65L project-local caps."""
        import json as _json

        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "mail" / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "mail" / "project.json").write_text(
            _json.dumps({"name": "rfq", "oo": {"max_class_lines": 650, "max_method_lines": 65}}),
            encoding="utf-8",
        )
        tasks.ProjectLocalCapResolver.clearCache()
        rel = "mail/lib/python/mxy/mail/MidOverweight.py"
        abs_p = self.root / rel
        body_695 = (
            '"""Over 650L local cap."""\n\nclass MidOverweight:\n'
            '    """Over 650L."""\n\n'
            + "".join(f"    ATTR_{i:03d} = {i}\n" for i in range(685))
            + "\n    def run(self) -> int:\n"
            '        """Run."""\n        return 1\n'
        )
        soft_debt, hard_errs, _ = tasks.IngestRepairMerger.partitionOoViolations(
            self.paths, [(rel, abs_p, body_695)], []
        )
        self.assertEqual(hard_errs, [])
        self.assertEqual(len(soft_debt), 1)
        self.assertEqual(soft_debt[0]["line_ceiling"], 650)
        self.assertEqual(soft_debt[0]["method_line_ceiling"], 65)
        self.assertGreaterEqual(soft_debt[0]["excess_lines"], 40)

        errs, _ = tasks.IngestRepairMerger.verifyOoBounds(
            self.paths, [(rel, abs_p, body_695)], []
        )
        self.assertTrue(any("650" in e["message"] for e in errs))

    def test_prepareIngest_strips_docs_and_ff_hashes(self) -> None:
        """Strip mixed generated docs, reject solo doc writes, and commute same-sprint hashes."""
        rel_mod = "alpha/lib/python/mxy/alpha/ModA.py"
        abs_mod = self.root / rel_mod
        abs_mod.parent.mkdir(parents=True, exist_ok=True)
        abs_mod.write_text('"""ModA."""\n\nX = 1\n', encoding="utf-8")
        sha_v1 = tasks.BridgeWorkspaceCatalog.compute_sha12_text('"""ModA."""\n\nX = 1\n')

        solo_code, solo_resp = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text="[FILE:WORKSPACE_INTERFACE.md]\n# Manual edit\n[/FILE:WORKSPACE_INTERFACE.md]",
            sprint_id="SP-ING-ATTR",
            batch_id="b1",
        )
        self.assertEqual(solo_code, 422)
        self.assertEqual(solo_resp.get("error_code"), "GENERATED_DOC_WRITE_FORBIDDEN")

        mixed_raw = (
            f"[FILE:{rel_mod}]\n"
            '"""ModA."""\n\nX = 2\n'
            f"[/FILE:{rel_mod}]\n"
            "[PATCH:alpha/docs/INVENTORY.md]\n"
            "@@ replace NonExistentHeading\n- manual\n"
            "[/PATCH:alpha/docs/INVENTORY.md]"
        )
        c_mix, r_mix = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=mixed_raw,
            base_hashes={rel_mod: sha_v1},
            origin_session_id="gemx:33",
            origin_tab_id=33,
            origin_chat_scope="/app/ing33",
            sprint_id="SP-ING-ATTR",
            batch_id="b1",
        )
        self.assertEqual(c_mix, 200, msg=str(r_mix))
        self.assertIn("alpha/docs/INVENTORY.md", r_mix.get("stripped_generated_docs", []))

        # Second write in same sprint_id with stale Turn-1 base_hashes auto-fast-forwards
        c_ff, r_ff = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=f'[FILE:{rel_mod}]\n"""ModA."""\n\nX = 3\n[/FILE:{rel_mod}]',
            base_hashes={rel_mod: sha_v1},
            origin_session_id="gemx:33",
            origin_tab_id=33,
            origin_chat_scope="/app/ing33",
            sprint_id="SP-ING-ATTR",
            batch_id="b2",
        )
        self.assertEqual(c_ff, 200, msg=str(r_ff))
        self.assertTrue("X = 3\n" in abs_mod.read_text(encoding="utf-8"))

    def test_prepareIngest_bootstraps(self) -> None:
        """Auto-create formal project dirs only for active target_projects."""
        new_rel = "newproj/lib/python/mxy/newproj/BootSvc.py"
        unlisted_rel = "rogueproj/lib/python/mxy/rogueproj/RogueSvc.py"
        mgr = tasks.SprintStateLedger(self.paths)
        mgr.register_or_update_sprint(
            {
                "sprint_id": "SPR-BOOT-1",
                "title": "Bootstrap New Project",
                "target_projects": ["alpha", "newproj"],
                "batches": [
                    {
                        "id": "b1",
                        "title": "Create BootSvc",
                        "expected_files": [new_rel],
                        "run_tests": True,
                    }
                ],
            },
            session_id="gemx:55",
            tab_id=55,
            chat_scope="/app/boot-55",
        )
        self.assertFalse((self.root / "newproj").exists())
        raw_new = (
            f"[FILE:{new_rel}]\n"
            '"""BootSvc."""\n\n\nclass BootSvc:\n    """Boot."""\n\n'
            "    def ping(self) -> int:\n"
            '        """Ping."""\n        return 7\n'
            f"[/FILE:{new_rel}]"
        )
        code, resp = tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=raw_new,
            origin_session_id="gemx:55",
            origin_tab_id=55,
            origin_chat_scope="/app/boot-55",
            sprint_id="SPR-BOOT-1",
            batch_id="b1",
        )
        self.assertEqual(code, 200, msg=str(resp))
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            self.assertTrue((self.root / "newproj" / sub).is_dir(), sub)
        self.assertTrue((self.root / new_rel).is_file())
        self.assertIn(
            "newproj",
            tasks.WorkspacePaths.discover_formal_projects(self.root),
        )

        raw_unlisted = (
            f"[FILE:{unlisted_rel}]\n"
            '"""Rogue."""\n\nX = 1\n'
            f"[/FILE:{unlisted_rel}]"
        )
        tasks.BridgeIngestAndQuarantineRoutes.execute_ingest(
            self.paths,
            raw_text=raw_unlisted,
            origin_session_id="gemx:55",
            origin_tab_id=55,
            origin_chat_scope="/app/boot-55",
            sprint_id="SPR-BOOT-1",
            batch_id="b1",
        )
        self.assertFalse((self.root / "rogueproj" / "tests").is_dir())
        self.assertFalse((self.root / "rogueproj" / "bin").is_dir())

    def test_syncDoneClaims_and_oo_style_bounds(self) -> None:
        """Verify DONE ledger transitions clear broker claims and pass OO/ORW checks."""
        rel = "alpha/lib/python/mxy/alpha/Claimed.py"
        abs_p = self.root / rel
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        abs_p.write_text(
            '"""Claimed."""\n\nclass Claimed:\n    """Claimed."""\n'
            '    def run(self) -> int:\n        """Run."""\n        return 1\n',
            encoding="utf-8",
        )
        mgr = tasks.SprintStateLedger(self.paths)
        mgr.register_or_update_sprint(
            {
                "sprint_id": "SPR-DONE-CL",
                "title": "Done Claim Clear",
                "target_projects": ["alpha"],
                "batches": [
                    {"id": "b1", "title": "B1", "expected_files": [rel], "run_tests": True},
                    {"id": "b2", "title": "B2", "expected_files": [rel], "run_tests": True},
                ],
            },
            session_id="gemx:91",
            tab_id=91,
            chat_scope="/app/c-done",
        )
        broker = tasks.BridgeSessionAndLeaseRoutes.get_session_broker(self.paths)
        broker.sync_session(
            session_id="gemx:91",
            sprint_id="SPR-DONE-CL",
            chat_scope="/app/c-done",
            batch_id="b1",
            line_claims={rel: [(1, 6)]},
        )
        mgr.record_batch_test_result("SPR-DONE-CL", passed=True)
        cleared = tasks.IngestRepairMerger.syncDoneClaims(
            self.paths,
            {"sprint_id": "SPR-DONE-CL", "eff_sess": "gemx:91", "origin_chat_scope": "/app/c-done"},
        )
        self.assertEqual(cleared, 1)

        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "IngestRepairMerger.py"
        self.assertEqual(oo.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(src_p), [])
        self.assertEqual(orw.verify_file(Path(__file__).resolve()), [])


if __name__ == "__main__":
    unittest.main()
