#!/usr/bin/env python3
"""Unit tests for mxy.tasks.SprintAuditSeedBuilder <=120 KB Audit Sprints preset."""

import inspect
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _p in (
    PROJECT_ROOT / "lib" / "python",
    PROJECTS_ROOT / "core" / "lib" / "python",
    PROJECTS_ROOT / "qs" / "lib" / "python",
):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import qs  # noqa: E402
from mxy.qs.takeout.gemini import model, store  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SprintAuditSeedBuilder import SprintAuditSeedBuilder  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintAuditSeedBuilder(unittest.TestCase):
    """Verify Audit Sprints preset metadata, <=120 KB delta staging, and OO caps."""

    @staticmethod
    def _diag(buf: str, needle: str, want: bool = True) -> str:
        """Format a bounded 120-char head diagnostic message for assertTrue."""
        verb = "Missing" if want else "Unexpected"
        return f"{verb} {needle!r} in {len(buf)}B (head={buf[:120]!r})"

    def test_build_audit_preset_and_ensure_list(self) -> None:
        """Verify preset definition hygiene and idempotent workflow injection."""
        p_def = SprintAuditSeedBuilder.build_audit_preset_def()
        self.assertEqual(p_def["id"], "qs_sprint_audit")
        self.assertEqual(p_def["project"], "qs")
        self.assertEqual(p_def["category"], "workflow")
        self.assertNotIn("prompt_file", p_def)
        self.assertTrue("Audit Sprints" in p_def["label"], p_def["label"])
        self.assertTrue(
            p_def["base_prompt"].startswith("[{GEAR}]"),
            self._diag(p_def["base_prompt"], "[{GEAR}]"),
        )
        self.assertTrue(
            "SPRINT_ENGINE_AUDIT.md" in p_def["audit_suffix"],
            self._diag(p_def["audit_suffix"], "SPRINT_ENGINE_AUDIT.md"),
        )
        for field in ("label", "base_prompt", "audit_suffix"):
            txt = str(p_def[field])
            self.assertTrue("\x60" not in txt and "\u2014" not in txt, txt[:120])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            cfg: dict = {"workflow_presets": []}
            SprintAuditSeedBuilder.ensure_workflow_list(cfg, root)
            self.assertEqual(cfg["workflow_presets"], [])

            (root / "qs").mkdir(parents=True, exist_ok=True)
            SprintAuditSeedBuilder.ensure_workflow_list(cfg, root)
            SprintAuditSeedBuilder.ensure_workflow_list(cfg, root)
            self.assertEqual(len(cfg["workflow_presets"]), 1)
            self.assertEqual(cfg["workflow_presets"][0]["id"], "qs_sprint_audit")

    def test_version_tier_template_prompt_loader(self) -> None:
        """Verify seed_sprint_audit and seed_update_version load via PromptLoader."""
        ver_rel = "seed_update_version.md"
        ver_def = SprintAuditSeedBuilder.version_tier_template(ver_rel)
        self.assertEqual(ver_def["prompt_file"], ver_rel)
        base_txt = str(ver_def["base_prompt"])
        sfx_txt = str(ver_def["audit_suffix"])
        for needle in ("[{GEAR}]", "{PROJECT_UPPER}", "{PROJECT}/docs/CHANGELOG.md"):
            self.assertTrue(needle in base_txt, self._diag(base_txt, needle))
        self.assertTrue("VERSION PREFLIGHT" in sfx_txt, self._diag(sfx_txt, "VERSION PREFLIGHT"))
        self.assertTrue("\x60" not in base_txt and "\u2014" not in base_txt, base_txt[:120])
        self.assertTrue("\x60" not in sfx_txt and "\u2014" not in sfx_txt, sfx_txt[:120])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            snip_dir = root / "config" / "prompts" / "snippets"
            snip_dir.mkdir(parents=True, exist_ok=True)
            (snip_dir / "custom_seed_rule.md").write_text(
                "Verify lockstep versions cleanly.", encoding="utf-8"
            )
            (root / "config" / "prompts" / "seed_sprint_audit.md").write_text(
                "[{{GEAR}}]\nCustom Audit Body\n<!-- === AUDIT_SUFFIX === -->\nCustom Audit Suffix",
                encoding="utf-8",
            )
            (root / "config" / "prompts" / "seed_update_version.md").write_text(
                "[{{GEAR}}]\nUpdate {{PROJECT_UPPER}} CHANGELOG.md {{SNIPPET:custom_seed_rule}}\n"
                "<!-- === AUDIT_SUFFIX === -->\nPreflight {{PROJECT}}",
                encoding="utf-8",
            )
            fb_cfg = SprintAuditSeedBuilder.default_fallback_config(
                ("baseline", "dev", "comprehensive", "rfq", "version"),
                ver_rel,
                projects_root=root,
            )
            v_tpl = fb_cfg["tier_templates"]["version"]
            self.assertEqual(
                v_tpl["base_prompt"],
                "[{GEAR}]\nUpdate {PROJECT_UPPER} {PROJECT}/docs/CHANGELOG.md Verify lockstep versions cleanly.",
            )
            self.assertEqual(v_tpl["audit_suffix"], "Preflight {PROJECT}")
            wf_audit = [
                w for w in fb_cfg["workflow_presets"] if w["id"] == "qs_sprint_audit"
            ][0]
            self.assertEqual(wf_audit["base_prompt"], "[{GEAR}]\nCustom Audit Body")
            self.assertEqual(wf_audit["audit_suffix"], "Custom Audit Suffix")

    def test_stage_delta_bundle_and_cap_120kb(self) -> None:
        """Stage <=120 KB incremental delta bundle and verify zero-backtick prompt."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "qs"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            for rel_tpl in (
                "config/prompts/sprint_forensic_reducer.md",
                "qs/config/prompts/sprint_forensic_reducer.md",
            ):
                src_tpl = PROJECTS_ROOT / rel_tpl
                if src_tpl.is_file():
                    dst_tpl = root / rel_tpl
                    dst_tpl.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_tpl, dst_tpl)

            qs_paths = qs.Paths(projectsRoot=root, environ={})
            istore = store.IntermediaryStore(qs_paths, "wade")
            f5 = "\x60" * 5
            sp_json = json.dumps({"sprint_id": "SB-1", "batches": [{"id": "B1"}]})
            chat = model.Chat(
                chat_id="sb111111aaaa2222",
                account="wade",
                title="Sprint SB-1 Audit",
                sprint_id="SB-1",
                turns=[
                    model.Turn(
                        chat_id="sb111111aaaa2222", timestamp_iso="2026-12-12T10:00:00Z",
                        timestamp_utc="2026-12-12T10:00:00Z", timestamp_epoch=1797069600.0,
                        date_ymd="2026-12-12", prompt=model.Prompt("# Sprint SB-1: Plan"),
                        response=model.Response(f"Plan.\n\n{f5}text\n[SPRINT]\n{sp_json}\n[/SPRINT]\n{f5}"),
                        turn_index=1,
                    ),
                    model.Turn(
                        chat_id="sb111111aaaa2222", timestamp_iso="2026-12-12T10:02:00Z",
                        timestamp_utc="2026-12-12T10:02:00Z", timestamp_epoch=1797069720.0,
                        date_ymd="2026-12-12", prompt=model.Prompt("[MED]\n### AUTO-SPRINT BATCH B1 (1/1)"),
                        response=model.Response(f"Probe.\n\n{f5}text\n[PROBE]\ncmd: ls\n[/PROBE]\n{f5}"),
                        turn_index=2,
                    ),
                    model.Turn(
                        chat_id="sb111111aaaa2222", timestamp_iso="2026-12-12T10:04:00Z",
                        timestamp_utc="2026-12-12T10:04:00Z", timestamp_epoch=1797069840.0,
                        date_ymd="2026-12-12",
                        prompt=model.Prompt("### SPRINT AUTOMATED 1-ROUND TRACEBACK REPAIR - Batch B1\nFAIL: TestSb.test_x\n"),
                        response=model.Response(f"Fixed.\n\n{f5}text\n[FILE:qs/lib/Sb.py]\nx = 1\n[/FILE:qs/lib/Sb.py]\n{f5}"),
                        turn_index=3,
                    ),
                ],
            )
            istore.upsertChats([chat])

            todo_paths = WorkspacePaths(projects_root=root)
            p_rel0, p_est0 = SprintAuditSeedBuilder.peek_delta_bundle(todo_paths)
            self.assertIsNone(p_rel0)
            self.assertGreater(p_est0, 0)

            staged = SprintAuditSeedBuilder.stage_delta_bundle(
                todo_paths, overhead_bytes=28_000
            )
            self.assertIsNotNone(staged)
            assert staged is not None
            self.assertEqual(
                staged["delta_rel_path"], "qs/data/bundles/sprint_audit_delta_pack.txt"
            )
            self.assertLessEqual(staged["delta_bytes"] + 28_000, 122_880)
            self.assertEqual(staged["included_count"], 1)
            self.assertEqual(staged["wave_count"], 1)
            prompt = staged["reducer_prompt"]
            self.assertTrue("\x60" not in prompt, self._diag(prompt, "\x60", False))
            self.assertTrue(
                "SPRINT_ENGINE_AUDIT.md" in prompt,
                self._diag(prompt, "SPRINT_ENGINE_AUDIT.md"),
            )

            p_rel1, p_sz1 = SprintAuditSeedBuilder.peek_delta_bundle(todo_paths)
            self.assertEqual(p_rel1, "qs/data/bundles/sprint_audit_delta_pack.txt")
            self.assertEqual(p_sz1, staged["delta_bytes"])

    def test_oo_granularity_verifier_bounds(self) -> None:
        """Verify SprintAuditSeedBuilder passes OoGranularityVerifier."""
        src_path = Path(inspect.getsourcefile(SprintAuditSeedBuilder) or "").resolve()
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
