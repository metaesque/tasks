"""Unit tests for mxy.tasks.ChatPresetCatalog Quick-Seed tiers, rfq, and Recon launchers."""

import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(LIB_PYTHON if _p == LIB_PYTHON else COMMON_LIB_PYTHON))

from mxy.tasks.ChatPresetCatalog import ChatPresetCatalog  # noqa: E402
from mxy.tasks.HodoBridgeHandler import HodoBridgeHandler  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestChatPresetCatalog(unittest.TestCase):
    """Verify baseline/dev/comprehensive/rfq presets, Recon ATTACH rule, and optional guards."""

    @classmethod
    def setUpClass(cls) -> None:
        """Build and memoize read-only live workspace preset listing once per class."""
        cls._LIVE_PATHS = WorkspacePaths(projects_root=PROJECTS_ROOT)
        cls._LIVE_CATALOG = ChatPresetCatalog(cls._LIVE_PATHS)
        orig_resolve = cls._LIVE_CATALOG._resolve_single_token
        tok_cache: Dict[
            Tuple[str, Optional[str], int], Tuple[Optional[str], int, Optional[int]]
        ] = {}

        def _cached_resolve(
            raw_tok: str, profile_id: Optional[str], min_ver: int = 1
        ) -> Tuple[Optional[str], int, Optional[int]]:
            key = (str(raw_tok or ""), profile_id, int(min_ver))
            if key not in tok_cache:
                tok_cache[key] = orig_resolve(raw_tok, profile_id, min_ver)
            return tok_cache[key]

        cls._LIVE_RESOLVE = staticmethod(_cached_resolve)
        cls._LIVE_CATALOG._resolve_single_token = _cached_resolve  # type: ignore[method-assign]
        cls._LIVE_LISTING = cls._LIVE_CATALOG.list_presets()
        cls._LIVE_BY_ID = {p["id"]: p for p in cls._LIVE_LISTING["presets"]}

    @staticmethod
    def _fast_pack_stub(
        _paths: WorkspacePaths,
        resolved: Sequence[str],
        mode: str = "auto",
        pack_name: str = "p.txt",
    ) -> Tuple[int, Dict[str, Any]]:
        """Return deterministic packed spec without rebuilding bundles."""
        return 200, {
            "ok": True,
            "mode": mode,
            "packed": True,
            "pack_rel_path": f"tasks/data/.packs/{pack_name}",
            "resolved_files": list(resolved),
            "file_specs": [
                {
                    "name": pack_name,
                    "rel_path": f"tasks/data/.packs/{pack_name}",
                    "content": "# ok\n",
                }
            ],
        }

    def test_import_without_common_pythonpath(self) -> None:
        """Verify lazy mxy.tasks import and run_tests isolation on broken sibling routes."""
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        with tempfile.TemporaryDirectory() as td:
            overlay = Path(td).resolve()
            broken_pkg = overlay / "mxy" / "tasks"
            broken_pkg.mkdir(parents=True, exist_ok=True)
            (broken_pkg / "BridgeBrokenInFlightRoutes.py").write_text(
                "def broken_in_flight(:\n    pass\n", encoding="utf-8"
            )
            code = (
                "import sys\n"
                f"sys.path.insert(0, {str(overlay)!r})\n"
                f"sys.path.insert(0, {str(LIB_PYTHON)!r})\n"
                "import mxy.tasks\n"
                "assert 'mxy.tasks.BridgeIngestAndQuarantineRoutes' not in sys.modules\n"
                "assert 'mxy.tasks.BridgeBrokenInFlightRoutes' not in sys.modules\n"
                "assert 'mxy.tasks.GeminiChatArchiveService' not in sys.modules\n"
                "assert 'BridgeBrokenInFlightRoutes' in mxy.tasks.__all__\n"
                "from mxy.qs.takeout.gemini.ChatDigestBundler import ChatDigestBundler\n"
                "assert ChatDigestBundler is not None\n"
                "from mxy.tasks.ChatPresetCatalog import ChatPresetCatalog\n"
                "assert mxy.tasks.ChatPresetCatalog is ChatPresetCatalog\n"
                "assert 'rfq' in ChatPresetCatalog.VALID_TIERS\n"
                "assert 'version' in ChatPresetCatalog.VALID_TIERS\n"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{proc.stdout}\n{proc.stderr}")

            runner_env = {**env, "PYTHONPATH": str(overlay)}
            help_proc = subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "bin" / "run_tests.py"), "--help"],
                env=runner_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                help_proc.returncode, 0, msg=f"{help_proc.stdout}\n{help_proc.stderr}"
            )

    def test_list_presets_tiers_rfq_and_recon(self) -> None:
        """Verifies formal projects, rfq/version tiers, and MED Recon ATTACH rule."""
        paths, catalog = self._LIVE_PATHS, self._LIVE_CATALOG
        listing, by_id = self._LIVE_LISTING, self._LIVE_BY_ID
        self.assertTrue(listing["ok"])
        self.assertEqual(
            listing["tiers"],
            ["baseline", "dev", "comprehensive", "rfq", "version"],
        )
        expected_projects = {
            "audio", "core", "chatx", "hays",
            "hcip", "media", "qs", "mail", "tasks",
        }
        self.assertTrue(expected_projects.issubset(set(listing["projects"])))
        scoped = self._resolve_live_target_projects()
        scoped_set = set(scoped) if scoped is not None else None
        live_projects = (
            expected_projects & scoped_set if scoped_set is not None else expected_projects
        )

        for proj in live_projects:
            for tier in ("baseline", "dev", "comprehensive", "version"):
                pid = f"{proj}:{tier}"
                self.assertIn(pid, by_id, msg=f"Missing preset {pid}")
                self.assertTrue(by_id[pid]["ready"], msg=f"Preset not ready: {by_id[pid]}")

        for rfq_proj in ("hcip", "hays"):
            rfq_pid = f"{rfq_proj}:rfq"
            self.assertIn(rfq_pid, by_id)
            self.assertEqual((by_id[rfq_pid]["tier"], by_id[rfq_pid]["category"]), ("rfq", "project"))
            if scoped_set is None or rfq_proj in scoped_set:
                self.assertTrue(by_id[rfq_pid]["ready"])

        for non_rfq_proj in ("core", "chatx", "tasks"):
            self.assertNotIn(f"{non_rfq_proj}:rfq", by_id)

        for wf_id in (
            "audiox_cross_meeting_rollup", "qs_synthesis",
            "hcip_rfq_drafter", "hays_rfq_drafter", "hcip_carbon_redteam",
        ):
            self.assertIn(wf_id, by_id)
            if scoped_set is None or by_id[wf_id]["project"] in scoped_set:
                self.assertTrue(by_id[wf_id]["ready"], msg=f"Workflow not ready: {by_id[wf_id]}")
        self.assertEqual((by_id["hcip_rfq_drafter"]["tier"], by_id["hays_rfq_drafter"]["tier"]), ("rfq", "rfq"))

        with patch.object(
            ChatPresetCatalog,
            "_resolve_single_token",
            new=lambda _self, tok, prof, min_ver=1: self._LIVE_RESOLVE(tok, prof, min_ver),
        ):
            st_rfq_get, body_rfq_get = ChatPresetCatalog.handle_get_presets(paths, {"tier": ["rfq"]})
        self.assertEqual(st_rfq_get, 200)
        rfq_ids = {p["id"] for p in body_rfq_get["presets"]}
        self.assertTrue({"hcip:rfq", "hays:rfq", "hcip_rfq_drafter", "hays_rfq_drafter"}.issubset(rfq_ids))

        tick = chr(96)
        todo_base = catalog.get_preset(project="tasks", tier="baseline")
        self.assertEqual((todo_base or {}).get("gear"), "MED")
        todo_dev = catalog.get_preset(project="tasks", tier="dev")
        self.assertIsNotNone(todo_dev)
        dev_prompt = catalog.compose_preset_prompt(
            todo_dev or {}, gear="MED", include_audit_suffix=True, steering_note="Focus on lazy packs."
        )
        self.assertTrue(dev_prompt.startswith("[MED]") and "Focus on lazy packs." in dev_prompt and tick not in dev_prompt)

        todo_comp = catalog.get_preset(project="tasks", tier="comprehensive")
        self.assertIsNotNone(todo_comp)
        comp_prompt = catalog.compose_preset_prompt(todo_comp or {}, gear="HIGH")
        self.assertTrue("[ATTACH]" in comp_prompt and "start_sprint_discovery" in comp_prompt)
        self.assertTrue("gear 'MED'" in comp_prompt and "max_discovery_turns 1" in comp_prompt)
        self.assertTrue("tasks/docs/AGENTS.md" in comp_prompt and "NEVER emit a raw in-place [SPRINT]" in comp_prompt)
        self.assertTrue(tick not in comp_prompt)
        mc_prompt = catalog.compose_preset_prompt(catalog.get_preset(preset_id="mission_control") or {}, gear="HIGH")
        self.assertTrue("gear 'MED'" in mc_prompt and "max_discovery_turns 1" in mc_prompt)

        for rfq_proj in ("hcip", "hays"):
            if scoped_set is None or rfq_proj in scoped_set:
                st_rfq, body_rfq = catalog.seed_preset(self._fast_pack_stub, project=rfq_proj, tier="rfq")
                self.assertEqual(st_rfq, 200)
                self.assertEqual(body_rfq["preset"]["id"], f"{rfq_proj}:rfq")
                self.assertIn(f"{rfq_proj}/data/mail/rfq_config.json", body_rfq["resolved_files"])
                if rfq_proj == "hcip":
                    self.assertTrue(tick not in body_rfq["prompt"])

    @staticmethod
    def _resolve_live_target_projects(
        env_val: Optional[str] = None,
    ) -> Optional[List[str]]:
        """Parse WMC_SPRINT_TARGET_PROJECTS into formal project slugs, or None."""
        raw = (
            os.environ.get("WMC_SPRINT_TARGET_PROJECTS", "")
            if env_val is None
            else env_val
        ).strip()
        if not raw:
            return None
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                tokens = (
                    [str(x).strip() for x in parsed if str(x).strip()]
                    if isinstance(parsed, list)
                    else []
                )
            except ValueError:
                tokens = []
        else:
            tokens = [
                tok.strip()
                for part in raw.split(",")
                for tok in part.split()
                if tok.strip()
            ]
        formal = set(WorkspacePaths.discover_formal_projects(PROJECTS_ROOT))
        scoped: List[str] = []
        for tok in tokens:
            mapped = "tasks" if tok == "config" else tok
            if mapped in formal and mapped not in scoped:
                scoped.append(mapped)
        return scoped or None

    def test_seed_preset_optional_file_guards(self) -> None:
        """Verifies absent optional files never 400 /seed-preset in minimal workspaces."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("core", "hcip", "audio", "qs", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(f"# {proj} directives\n", encoding="utf-8")
                (root / proj / "lib" / "python" / "mxy" / proj).mkdir(parents=True, exist_ok=True)
                (root / proj / "lib" / "python" / "mxy" / proj / "Sample.py").write_text(
                    "class Sample:\n    def ok(self) -> int:\n        return 1\n", encoding="utf-8"
                )
            (root / "AGENTS.md").write_text("# Root AGENTS\n", encoding="utf-8")
            (root / "config" / "presets").mkdir(parents=True, exist_ok=True)
            (root / "config" / "prompts" / "profiles").mkdir(parents=True, exist_ok=True)
            (root / "config" / "prompts" / "snippets").mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECTS_ROOT / "config" / "presets" / "chat_presets.json", root / "config" / "presets" / "chat_presets.json")
            shutil.copy2(PROJECTS_ROOT / "config" / "prompts" / "profiles" / "gemini_web.md", root / "config" / "prompts" / "profiles" / "gemini_web.md")
            (root / "hcip" / "data" / "spec" / "compiled").mkdir(parents=True, exist_ok=True)
            (root / "hcip" / "data" / "spec" / "compiled" / "llm.md").write_text("# Compiled Spec\n", encoding="utf-8")
            (root / "hcip" / "data" / "corpus").mkdir(parents=True, exist_ok=True)
            (root / "hcip" / "data" / "corpus" / "NEXT_STEPS.md").write_text("# Next Steps\n", encoding="utf-8")
            (root / "hcip" / "data" / "hcip_master_v10_addendum.md").write_text("# Stale v10 addendum\n", encoding="utf-8")
            (root / "hcip" / "data" / "audio").mkdir(parents=True, exist_ok=True)
            (root / "hcip" / "data" / "audio" / "rollup_context_summaries_meetings_20261103_to_20261116.md").write_text("# Rollup\n", encoding="utf-8")

            paths = WorkspacePaths(projects_root=root, domain_project="hcip")
            paths.ensure_dirs()
            catalog = ChatPresetCatalog(paths)

            st_c, body_c = catalog.seed_preset(
                HodoBridgeHandler.execute_pack_request, project="core", tier="comprehensive",
                include_audit_suffix=False, steering_note="Audit BaseWorkspacePaths.",
            )
            self.assertEqual(st_c, 200, msg=str(body_c))
            self.assertIn("@data:core", body_c["skipped_optional"])
            self.assertIn("Audit BaseWorkspacePaths.", body_c["prompt"])
            self.assertNotIn("INITIAL TURN-1 TASK", body_c["prompt"])

            st_rfq_fb, body_rfq_fb = catalog.seed_preset(self._fast_pack_stub, project="hcip", tier="rfq")
            self.assertEqual((st_rfq_fb, body_rfq_fb["preset"]["id"]), (200, "hcip:rfq"))

            st_a, body_a = catalog.seed_preset(self._fast_pack_stub, preset_id="audiox_cross_meeting_rollup", mode="pack")
            self.assertEqual(st_a, 200, msg=str(body_a))
            self.assertIn("hcip/data/spec/compiled/llm.md", body_a["resolved_files"])
            self.assertIn("hcip/data/audio/rollup_context_summaries_meetings_20261103_to_20261116.md", body_a["resolved_files"])
            self.assertNotIn("hcip/data/hcip_master_v10_addendum.md", body_a["resolved_files"])

            self.assertEqual(catalog.seed_preset(self._fast_pack_stub, preset_id="qs_synthesis")[0], 200)
            self.assertEqual(catalog.seed_preset(self._fast_pack_stub, project="core", tier="rfq")[0], 404)
            self.assertEqual(catalog.seed_preset(self._fast_pack_stub, preset_id="does_not_exist")[0], 404)
            self.assertEqual(catalog.seed_preset(self._fast_pack_stub, project="core", tier="invalid_tier")[0], 400)

    def test_resolve_preset_files_caps_120kb_seed(self) -> None:
        """Verifies baseline/Recon presets exceeding 120 KB substitute WORKSPACE_INTERFACE.md + INVENTORY.md."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("bigproj", "smallproj", "denseproj"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(f"# {proj}\n", encoding="utf-8")
                (root / proj / "docs" / "INVENTORY.md").write_text(
                    f"# {proj} inventory\n" + ("- mod.py\n" * 80), encoding="utf-8"
                )

            (root / "AGENTS.md").write_text("# Root directives\n" * 60, encoding="utf-8")
            (root / "WORKSPACE_INTERFACE.md").write_text(
                "# Compact global interface\n" + ("- Class A\n" * 4000), encoding="utf-8"
            )
            (root / "bigproj" / "docs" / "INTERFACE.md").write_text(
                "# Huge interface\n" + ("- method_sig()\n" * 10000), encoding="utf-8"
            )
            (root / "smallproj" / "docs" / "INTERFACE.md").write_text(
                "# Small interface\n" + ("- method_sig()\n" * 400), encoding="utf-8"
            )
            (root / "denseproj" / "docs" / "INVENTORY.md").write_text(
                "# Dense inventory\n" + ("- entry_line_item\n" * 5400), encoding="utf-8"
            )
            (root / "denseproj" / "docs" / "DESIGN.md").write_text(
                "# Design\n" + ("design rationale line\n" * 500), encoding="utf-8"
            )
            (root / "denseproj" / "docs" / "DECISIONS.md").write_text(
                "# Decisions\n" + ("decision record line\n" * 900), encoding="utf-8"
            )
            (root / "denseproj" / "docs" / "INTERFACE.md").write_text(
                "# Dense interface\n" + ("- method_sig()\n" * 9000), encoding="utf-8"
            )

            paths = WorkspacePaths(projects_root=root)
            catalog = ChatPresetCatalog(paths)

            big_def = catalog.get_preset(project="bigproj", tier="baseline")
            assert big_def is not None
            big_res = catalog.resolve_preset_files(big_def)
            self.assertTrue(big_res["ok"])
            self.assertLessEqual(big_res["estimated_bytes"], ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES)
            self.assertNotIn("bigproj/docs/INTERFACE.md", big_res["resolved_files"])
            self.assertIn("WORKSPACE_INTERFACE.md", big_res["resolved_files"])
            self.assertIn("bigproj/docs/INVENTORY.md", big_res["resolved_files"])
            self.assertIn("bigproj/docs/INTERFACE.md", big_res["skipped_optional"])

            small_def = catalog.get_preset(project="smallproj", tier="baseline")
            assert small_def is not None
            small_res = catalog.resolve_preset_files(small_def)
            self.assertTrue(small_res["ok"])
            self.assertLessEqual(small_res["estimated_bytes"], ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES)
            self.assertIn("smallproj/docs/INTERFACE.md", small_res["resolved_files"])
            self.assertNotIn("WORKSPACE_INTERFACE.md", small_res["resolved_files"])

            dense_res = catalog.cap_recon_seed_files(
                [
                    "AGENTS.md",
                    "denseproj/docs/AGENTS.md",
                    "denseproj/docs/DESIGN.md",
                    "denseproj/docs/DECISIONS.md",
                    "denseproj/docs/INTERFACE.md",
                    "denseproj/docs/INVENTORY.md",
                ]
            )
            self.assertLessEqual(dense_res["estimated_bytes"], ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES)
            self.assertIn("denseproj/docs/INVENTORY.md", dense_res["resolved_files"])
            self.assertIn("denseproj/docs/DESIGN.md", dense_res["resolved_files"])
            self.assertNotIn("denseproj/docs/DECISIONS.md", dense_res["resolved_files"])
            self.assertIn("denseproj/docs/DECISIONS.md", dense_res["substituted_interfaces"])

    def test_cap_recon_seed_files_preserves_small(self) -> None:
        """Verifies code baseline presets and multi-project Recon seed packs stay <= 120 KB."""
        catalog = self._LIVE_CATALOG
        baseline_by_id = {
            p["id"]: p for p in self._LIVE_LISTING["presets"] if p["tier"] == "baseline"
        }
        scoped = self._resolve_live_target_projects()
        scoped_set = set(scoped) if scoped is not None else None
        all_code_projs = ("audio", "core", "chatx", "qs", "mail", "tasks")
        target_code_projs = [
            p for p in all_code_projs if scoped_set is None or p in scoped_set
        ]
        for code_proj in target_code_projs:
            pid = f"{code_proj}:baseline"
            self.assertIn(pid, baseline_by_id)
            self.assertLessEqual(
                baseline_by_id[pid]["estimated_bytes"],
                ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES,
                msg=f"Code baseline preset {pid} exceeded 120 KB: {baseline_by_id[pid]['estimated_bytes']} B",
            )
        if scoped_set is None or "tasks" in scoped_set:
            self.assertNotIn(
                "tasks/docs/INTERFACE.md", baseline_by_id["tasks:baseline"]["resolved_files"]
            )
            self.assertIn(
                "tasks/docs/INVENTORY.md", baseline_by_id["tasks:baseline"]["resolved_files"]
            )

        if scoped_set is None or {"core", "tasks", "chatx"}.issubset(scoped_set):
            capped_recon = catalog.cap_recon_seed_files(
                [
                    "AGENTS.md",
                    "core/docs/INTERFACE.md",
                    "tasks/docs/INTERFACE.md",
                    "chatx/docs/INTERFACE.md",
                ]
            )
            self.assertLessEqual(
                capped_recon["estimated_bytes"], ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES
            )
            self.assertNotIn("tasks/docs/INTERFACE.md", capped_recon["resolved_files"])
            self.assertIn("tasks/docs/INVENTORY.md", capped_recon["resolved_files"])
            self.assertIn("chatx/docs/INVENTORY.md", capped_recon["resolved_files"])

    def test_cap_recon_seed_files_oversized_inv(self) -> None:
        """Demotes oversized docs/INVENTORY.md when docs/AGENTS.md keeps baseline <= 120 KB."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "hugeproj" / sub).mkdir(parents=True, exist_ok=True)
            (root / "AGENTS.md").write_text("a" * 23_000, encoding="utf-8")
            (root / "hugeproj" / "docs" / "AGENTS.md").write_text("b" * 3_200, encoding="utf-8")
            (root / "hugeproj" / "docs" / "INTERFACE.md").write_text("c" * 135_000, encoding="utf-8")
            (root / "hugeproj" / "docs" / "INVENTORY.md").write_text("d" * 102_000, encoding="utf-8")

            cat = ChatPresetCatalog(WorkspacePaths(projects_root=root))
            p_def = cat.get_preset(project="hugeproj", tier="baseline")
            self.assertIsNotNone(p_def)
            assert p_def is not None
            res = cat.resolve_preset_files(p_def)
            self.assertTrue(res["ok"])
            self.assertLessEqual(res["estimated_bytes"], ChatPresetCatalog.RECON_SEED_PACK_MAX_BYTES)
            self.assertIn("hugeproj/docs/AGENTS.md", res["resolved_files"])
            self.assertNotIn("hugeproj/docs/INVENTORY.md", res["resolved_files"])
            self.assertIn("hugeproj/docs/INVENTORY.md", res["skipped_optional"])

    def test_seed_preset_version_tier_and_preflight(self) -> None:
        """Verifies Update Version tier packs manifest, docs/CHANGELOG.md, and delta."""
        prompt_path = PROJECTS_ROOT / "config" / "prompts" / "seed_update_version.md"
        self.assertTrue(prompt_path.is_file())
        raw_prompt = prompt_path.read_text(encoding="utf-8")
        self.assertNotIn(chr(96), raw_prompt)
        self.assertTrue(all(len(ln) <= 80 for ln in raw_prompt.splitlines()))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("alpha", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(f"# {proj} agents\n", encoding="utf-8")
                (root / proj / "docs" / "DESIGN.md").write_text(f"# {proj} design\n", encoding="utf-8")
                (root / proj / "docs" / "DECISIONS.md").write_text(f"# {proj} decisions\n", encoding="utf-8")
            (root / "AGENTS.md").write_text("# Root Directives\n", encoding="utf-8")
            (root / "alpha" / "project.json").write_text(
                '{"name": "alpha", "version": "0.4.2"}\n', encoding="utf-8"
            )
            (root / "alpha" / "docs" / "CHANGELOG.md").write_text(
                "# Alpha Changelog\n", encoding="utf-8"
            )
            (root / "config" / "prompts" / "profiles").mkdir(parents=True, exist_ok=True)
            shutil.copy2(prompt_path, root / "config" / "prompts" / "seed_update_version.md")
            shutil.copy2(
                PROJECTS_ROOT / "config" / "prompts" / "profiles" / "gemini_web.md",
                root / "config" / "prompts" / "profiles" / "gemini_web.md",
            )

            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            catalog = ChatPresetCatalog(paths)

            st_get, body_get = ChatPresetCatalog.handle_get_presets(
                paths, {"project": ["alpha"], "tier": ["version"]}
            )
            self.assertEqual(st_get, 200)
            self.assertEqual(len(body_get["presets"]), 1)
            self.assertIn("Update Version", body_get["presets"][0]["label"])

            st_seed, body_seed = catalog.seed_preset(
                HodoBridgeHandler.execute_pack_request,
                project="alpha",
                tier="version",
                steering_note="Prepare v0.4.3 patch release.",
            )
            self.assertEqual(st_seed, 200, msg=str(body_seed))
            self.assertEqual(body_seed["preset"]["id"], "alpha:version")
            self.assertNotIn(chr(96), body_seed["prompt"])
            self.assertIn("ALPHA UPDATE VERSION", body_seed["prompt"])
            self.assertIn("Prepare v0.4.3 patch release.", body_seed["prompt"])
            for expected_rel in (
                "AGENTS.md",
                "config/prompts/profiles/gemini_web.md",
                "alpha/project.json",
                "alpha/docs/CHANGELOG.md",
                "alpha/docs/AGENTS.md",
                "alpha/docs/DESIGN.md",
                "alpha/docs/DECISIONS.md",
                "tasks/data/.packs/version_preflight_alpha.md",
            ):
                self.assertIn(expected_rel, body_seed["resolved_files"])

    def test_get_preset_version_docs_changelog(self) -> None:
        """Detects version tier from proj/docs/CHANGELOG.md and ignores root CHANGELOG.md."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("alpha", "beta", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
            (root / "alpha" / "docs" / "CHANGELOG.md").write_text("# Docs\n", encoding="utf-8")
            (root / "beta" / "CHANGELOG.md").write_text("# Legacy Root\n", encoding="utf-8")

            catalog = ChatPresetCatalog(WorkspacePaths(projects_root=root))
            alpha_ver = catalog.get_preset(project="alpha", tier="version")
            self.assertIsNotNone(alpha_ver)
            assert alpha_ver is not None
            self.assertIn("alpha/docs/CHANGELOG.md", alpha_ver["optional_files"])
            self.assertNotIn("alpha/CHANGELOG.md", alpha_ver["optional_files"])
            self.assertIn("{PROJECT}/docs/CHANGELOG.md", alpha_ver["base_prompt"])
            self.assertIsNone(catalog.get_preset(project="beta", tier="version"))

    def test_seed_preset_corpus_workflows(self) -> None:
        """Verify ChelaX Quick-Seed corpus workflows in live and fallback configs."""
        catalog, by_id = self._LIVE_CATALOG, self._LIVE_BY_ID
        scoped = self._resolve_live_target_projects()
        scoped_set = set(scoped) if scoped is not None else None
        tick = chr(96)
        corpus_ids = (
            "audiox_corpus_transcribe",
            "audiox_corpus_synthesize",
            "qs_corpus_synthesize",
        )

        for wf_id in corpus_ids:
            self.assertTrue(wf_id in by_id, f"Missing corpus preset {wf_id}")
            if scoped_set is None or by_id[wf_id]["project"] in scoped_set:
                self.assertTrue(by_id[wf_id]["ready"], str(by_id[wf_id]))
                st, body = catalog.seed_preset(self._fast_pack_stub, preset_id=wf_id)
                self.assertEqual(st, 200)
                self.assertTrue(tick not in body["prompt"], body["prompt"][:120])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("audio", "qs", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "AGENTS.md").write_text("# Root AGENTS\n", encoding="utf-8")
            fb_cat = ChatPresetCatalog(WorkspacePaths(projects_root=root))
            for wf_id in corpus_ids:
                st_fb, body_fb = fb_cat.seed_preset(self._fast_pack_stub, preset_id=wf_id)
                self.assertEqual(st_fb, 200)
                self.assertTrue(tick not in body_fb["prompt"], body_fb["prompt"][:120])

    def test_seed_preset_sprint_audit_workflow(self) -> None:
        """Verify qs_sprint_audit listing and <=120 KB delta bundle hydration."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("qs", "tasks"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
                (root / proj / "docs" / "AGENTS.md").write_text(
                    f"# {proj} directives\n", encoding="utf-8"
                )
            (root / "AGENTS.md").write_text("# Root AGENTS\n", encoding="utf-8")
            (root / "config" / "prompts" / "profiles").mkdir(parents=True, exist_ok=True)
            shutil.copy2(
                PROJECTS_ROOT / "config" / "prompts" / "profiles" / "gemini_web.md",
                root / "config" / "prompts" / "profiles" / "gemini_web.md",
            )
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            catalog = ChatPresetCatalog(paths)

            listing = catalog.list_presets()
            by_id = {p["id"]: p for p in listing["presets"]}
            self.assertIn("qs_sprint_audit", by_id)
            self.assertTrue(by_id["qs_sprint_audit"]["ready"])
            self.assertEqual(by_id["qs_sprint_audit"]["category"], "workflow")

            st, body = catalog.seed_preset(
                HodoBridgeHandler.execute_pack_request,
                preset_id="qs_sprint_audit",
                steering_note="Focus on 422 quarantine loops.",
            )
            self.assertEqual(st, 200, msg=str(body))
            self.assertEqual(body["preset"]["id"], "qs_sprint_audit")
            self.assertIn(
                "qs/data/bundles/sprint_audit_delta_pack.txt",
                body["resolved_files"],
            )
            delta_abs = root / "qs" / "data" / "bundles" / "sprint_audit_delta_pack.txt"
            self.assertTrue(delta_abs.is_file())
            self.assertLessEqual(delta_abs.stat().st_size, 122_880)
            prompt = str(body["prompt"])
            self.assertTrue(chr(96) not in prompt, prompt[:120])
            self.assertTrue("Focus on 422 quarantine loops." in prompt, prompt[:120])

    def test_oo_granularity_verifier_bounds(self) -> None:
        """Verifies ChatPresetCatalog satisfies OoGranularityVerifier bounds."""
        src_path = Path(inspect.getsourcefile(ChatPresetCatalog) or "").resolve()
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])

    def test_list_presets_target_projects_env(self) -> None:
        """Verify WMC_SPRINT_TARGET_PROJECTS restricts live preset readiness checks."""
        self.assertIsNone(self._resolve_live_target_projects(""))
        self.assertEqual(
            self._resolve_live_target_projects("tasks,chatx"), ["tasks", "chatx"]
        )
        self.assertEqual(
            self._resolve_live_target_projects('["chatx", "config", "invalid"]'),
            ["chatx", "tasks"],
        )
        with patch.dict(os.environ, {"WMC_SPRINT_TARGET_PROJECTS": "tasks"}, clear=False):
            scoped = self._resolve_live_target_projects()
            self.assertEqual(scoped, ["tasks"])
            todo_listing = self._LIVE_CATALOG.list_presets(project="tasks")
            self.assertTrue(todo_listing["ok"])
            self.assertTrue(all(p["ready"] for p in todo_listing["presets"]))

    def test_hcip_rfq_preset_finance_next_steps(self) -> None:
        """Verify hcip:rfq and hcip_rfq_drafter include bom, compute_options, and NEXT_STEPS."""
        catalog = self._LIVE_CATALOG
        required_extras = (
            "hcip/data/finance/bom.json",
            "hcip/data/finance/compute_options.json",
            "hcip/data/mail/NEXT_STEPS.md",
        )
        for pid in ("hcip:rfq", "hcip_rfq_drafter"):
            preset = catalog.get_preset(preset_id=pid)
            self.assertIsNotNone(preset, msg=f"Missing preset {pid}")
            assert preset is not None
            opt_files = preset.get("optional_files") or []
            for rel in required_extras:
                self.assertIn(rel, opt_files, msg=f"{rel} missing from {pid} optional_files")
            res = catalog.resolve_preset_files(preset)
            for rel in required_extras:
                if (PROJECTS_ROOT / rel).is_file():
                    self.assertIn(rel, res["resolved_files"], msg=f"{rel} not resolved for {pid}")

    def test_resolve_preset_files_hcip(self) -> None:
        """Verify HCIP presets require llm.md + NEXT_STEPS.md and omit root routers."""
        catalog = self._LIVE_CATALOG
        req_hcip = (
            "hcip/data/spec/compiled/llm.md",
            "hcip/data/corpus/NEXT_STEPS.md",
        )
        banned_routers = ("WORKSPACE_INTERFACE.md", "WORKSPACE_INVENTORY.md")
        hcip_ids = (
            "hcip:baseline",
            "hcip:dev",
            "hcip:comprehensive",
            "hcip:rfq",
            "hcip_rfq_drafter",
            "hcip_carbon_redteam",
        )
        for pid in hcip_ids:
            preset = catalog.get_preset(preset_id=pid)
            self.assertIsNotNone(preset, msg=f"Missing preset {pid}")
            assert preset is not None
            for rel in req_hcip:
                self.assertIn(rel, preset["files"], msg=f"{rel} not required on {pid}")
                self.assertNotIn(rel, preset["optional_files"], msg=f"{rel} duplicated in {pid}")
            res = catalog.resolve_preset_files(preset)
            for router in banned_routers:
                self.assertNotIn(router, preset["files"], msg=f"{router} in {pid} files")
                self.assertNotIn(router, res["resolved_files"], msg=f"{router} resolved on {pid}")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "hcip" / sub).mkdir(parents=True, exist_ok=True)
            (root / "AGENTS.md").write_text("# Root\n" * 60, encoding="utf-8")
            (root / "WORKSPACE_INTERFACE.md").write_text("# Global\n" * 400, encoding="utf-8")
            (root / "hcip" / "docs" / "AGENTS.md").write_text("# HCIP\n", encoding="utf-8")
            (root / "hcip" / "docs" / "INTERFACE.md").write_text("# Big\n" * 25000, encoding="utf-8")
            (root / "hcip" / "docs" / "INVENTORY.md").write_text("# Inv\n" * 80, encoding="utf-8")
            tmp_cat = ChatPresetCatalog(WorkspacePaths(projects_root=root))
            capped = tmp_cat.cap_recon_seed_files(
                ["AGENTS.md", "hcip/docs/AGENTS.md", "hcip/docs/INTERFACE.md"],
                exclude_files=list(banned_routers),
            )
            self.assertNotIn("WORKSPACE_INTERFACE.md", capped["resolved_files"])
            self.assertIn("hcip/docs/INVENTORY.md", capped["resolved_files"])

        mk_txt = (PROJECTS_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertTrue(
            "sync_prompts.py\" --apply --prune --projects-root" in mk_txt,
            "Root Makefile sync-prompts target must pass --prune",
        )

    def test_resolve_preset_files_cli(self) -> None:
        """Verify slim tier templates, <=250 KB dev cap, and media_mission_control."""
        catalog, tick = self._LIVE_CATALOG, chr(96)
        for pid in ("tasks:dev", "mission_control"):
            preset = catalog.get_preset(preset_id=pid)
            assert preset is not None
            self.assertIn("WORKSPACE_CLI.md", preset["files"])
            res = catalog.resolve_preset_files(preset)
            self.assertTrue(res["ok"], msg=f"Preset {pid} failed: {res['missing_required']}")
            self.assertIn("WORKSPACE_CLI.md", res["resolved_files"])
            prompt = catalog.compose_preset_prompt(preset, gear="HIGH")
            self.assertTrue("WORKSPACE_CLI.md" in prompt and tick not in prompt)

        for pid in ("tasks:dev", "tasks:comprehensive"):
            preset = catalog.get_preset(preset_id=pid)
            assert preset is not None
            self.assertNotIn("WORKSPACE_INTERFACE.md", preset["files"])
            self.assertNotIn("WORKSPACE_INVENTORY.md", preset["files"])

        t_dev_res = catalog.resolve_preset_files(catalog.get_preset(preset_id="tasks:dev") or {})
        self.assertLessEqual(t_dev_res["estimated_bytes"], ChatPresetCatalog.DEFAULT_SEED_PACK_MAX_BYTES)
        self.assertNotIn("@bundle:tasks", t_dev_res["resolved_files"])
        self.assertIn("tasks/docs/AGENTS.md", t_dev_res["resolved_files"])

        mmc = catalog.get_preset(preset_id="media_mission_control")
        self.assertIsNotNone(mmc)
        assert mmc is not None
        self.assertEqual((mmc["label"], mmc["project"], mmc["tier"]), ("[X] media_mission_control", "media", "dev"))
        scoped = self._resolve_live_target_projects()
        if scoped is None or "media" in set(scoped):
            mmc_res = catalog.resolve_preset_files(mmc)
            self.assertTrue(mmc_res["ok"])
            self.assertLessEqual(mmc_res["estimated_bytes"], ChatPresetCatalog.DEFAULT_SEED_PACK_MAX_BYTES)
            for doc_leaf in ("AGENTS.md", "DESIGN.md", "DECISIONS.md", "CLI.md", "INVENTORY.md"):
                self.assertIn(f"media/docs/{doc_leaf}", mmc_res["resolved_files"])
            self.assertNotIn("media/docs/INTERFACE.md", mmc_res["resolved_files"])

        for pid in ("mission_control", "media_mission_control", "tasks:dev", "tasks:comprehensive", "chatx:comprehensive"):
            opt = (catalog.get_preset(preset_id=pid) or {}).get("optional_files") or []
            self.assertIn("config/local/work/WORK_INDEX.md", opt)
            self.assertIn("config/docs/WORK_AUTHORING.md", opt)


if __name__ == "__main__":
    unittest.main()
