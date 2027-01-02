"""Unit tests for mxy.tasks.PresetPackCapper."""

from pathlib import Path
import sys
import unittest
from typing import Dict, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.PresetPackCapper import PresetPackCapper  # noqa: E402


class TestPresetPackCapper(unittest.TestCase):
    """Verifies <=250 KB dev/baseline bundle fallback and <=120 KB Recon cap."""

    @staticmethod
    def _makeResolver(
        table: Dict[str, int]
    ):
        def _resolve(
            raw_tok: str, profile_id: Optional[str]
        ) -> Tuple[Optional[str], int, Optional[int]]:
            tok = str(raw_tok or "").strip()
            if "{PROFILE}" in tok and profile_id:
                tok = tok.replace("{PROFILE}", profile_id)
            if tok in table:
                return tok, table[tok], None
            return None, 0, None

        return _resolve

    def test_isBaselineOrRecon(self) -> None:
        """Detect baseline tiers and recon preset IDs or pack names."""
        self.assertTrue(PresetPackCapper.isBaselineOrRecon({"tier": "baseline"}))
        self.assertTrue(PresetPackCapper.isBaselineOrRecon({"id": "sp_recon"}))
        self.assertFalse(PresetPackCapper.isBaselineOrRecon({"tier": "dev"}))

    def test_isCappedPreset(self) -> None:
        """Apply <=250 KB default cap to dev and baseline tiers only."""
        self.assertTrue(PresetPackCapper.isCappedPreset({"tier": "dev"}))
        self.assertTrue(PresetPackCapper.isCappedPreset({"tier": "baseline"}))
        self.assertFalse(
            PresetPackCapper.isCappedPreset({"tier": "comprehensive"})
        )
        self.assertFalse(PresetPackCapper.isCappedPreset({"tier": "rfq"}))

    def test_expandBundleDocs(self) -> None:
        """Expand @bundle:<proj> into existing 5-doc project briefings."""
        capper = PresetPackCapper(
            self._makeResolver(
                {
                    "media/docs/AGENTS.md": 6_000,
                    "media/docs/DESIGN.md": 18_000,
                    "media/docs/DECISIONS.md": 12_000,
                    "media/docs/CLI.md": 10_000,
                    "media/docs/INVENTORY.md": 42_000,
                    "media/docs/INTERFACE.md": 270_000,
                }
            )
        )
        docs = capper.expandBundleDocs("@bundle:media", "gemini_web", set())
        names = [d[0] for d in docs]
        self.assertEqual(
            names,
            [
                "media/docs/AGENTS.md",
                "media/docs/DESIGN.md",
                "media/docs/DECISIONS.md",
                "media/docs/CLI.md",
                "media/docs/INVENTORY.md",
            ],
        )

    def test_capPackFiles_small(self) -> None:
        """Preserve compact <=250 KB @bundle:<proj> on dev presets."""
        capper = PresetPackCapper(
            self._makeResolver(
                {
                    "AGENTS.md": 25_000,
                    "WORKSPACE_CLI.md": 18_000,
                    "@bundle:food": 45_000,
                    "food/docs/AGENTS.md": 3_000,
                }
            )
        )
        res = capper.capPackFiles(
            {"id": "food:dev", "tier": "dev"},
            ["AGENTS.md", "WORKSPACE_CLI.md", "@bundle:food"],
        )
        self.assertIn("@bundle:food", res["resolved_files"])
        self.assertEqual(res["demoted_files"], [])
        self.assertLessEqual(
            res["estimated_bytes"], PresetPackCapper.DEFAULT_PACK_MAX_BYTES
        )

    def test_capPackFiles_oversized(self) -> None:
        """Fallback >250 KB @bundle:<proj> to 5 lean project docs <=250 KB."""
        capper = PresetPackCapper(
            self._makeResolver(
                {
                    "AGENTS.md": 25_000,
                    "config/prompts/profiles/gemini_web.md": 5_500,
                    "WORKSPACE_CLI.md": 20_000,
                    "@bundle:media": 920_000,
                    "media/docs/AGENTS.md": 6_200,
                    "media/docs/DESIGN.md": 19_000,
                    "media/docs/DECISIONS.md": 12_000,
                    "media/docs/CLI.md": 10_200,
                    "media/docs/INVENTORY.md": 42_100,
                    "config/local/work/WORK_INDEX.md": 12_000,
                }
            )
        )
        req = [
            "AGENTS.md",
            "config/prompts/profiles/gemini_web.md",
            "WORKSPACE_CLI.md",
            "@bundle:media",
        ]
        res = capper.capPackFiles(
            {"id": "media:dev", "tier": "dev"},
            [*req, "config/local/work/WORK_INDEX.md"],
            required_files=req,
        )
        self.assertNotIn("@bundle:media", res["resolved_files"])
        self.assertIn("@bundle:media", res["demoted_files"])
        self.assertIn("WORKSPACE_CLI.md", res["resolved_files"])
        for leaf in ("AGENTS.md", "DESIGN.md", "DECISIONS.md", "CLI.md", "INVENTORY.md"):
            self.assertIn(f"media/docs/{leaf}", res["resolved_files"])
        self.assertLessEqual(
            res["estimated_bytes"], PresetPackCapper.DEFAULT_PACK_MAX_BYTES
        )

    def test_capPackFiles_total(self) -> None:
        """Fallback <=250 KB @bundle and trim optional files when total >250 KB."""
        capper = PresetPackCapper(
            self._makeResolver(
                {
                    "AGENTS.md": 25_000,
                    "WORKSPACE_CLI.md": 24_000,
                    "@bundle:qs": 215_000,
                    "qs/docs/AGENTS.md": 5_000,
                    "qs/docs/DESIGN.md": 14_000,
                    "qs/docs/INVENTORY.md": 22_000,
                    "@data:qs": 190_000,
                }
            )
        )
        req = ["AGENTS.md", "WORKSPACE_CLI.md", "@bundle:qs"]
        res = capper.capPackFiles(
            {"id": "qs:dev", "tier": "dev"},
            [*req, "@data:qs"],
            required_files=req,
        )
        self.assertNotIn("@bundle:qs", res["resolved_files"])
        self.assertNotIn("@data:qs", res["resolved_files"])
        self.assertIn("qs/docs/AGENTS.md", res["resolved_files"])
        self.assertLessEqual(
            res["estimated_bytes"], PresetPackCapper.DEFAULT_PACK_MAX_BYTES
        )

    def test_capReconFiles_interface(self) -> None:
        """Substitute oversized INTERFACE.md with WORKSPACE_INTERFACE + INVENTORY."""
        capper = PresetPackCapper(
            self._makeResolver(
                {
                    "AGENTS.md": 24_000,
                    "WORKSPACE_INTERFACE.md": 38_000,
                    "tasks/docs/AGENTS.md": 2_500,
                    "tasks/docs/INTERFACE.md": 180_000,
                    "tasks/docs/INVENTORY.md": 20_000,
                }
            )
        )
        res = capper.capReconFiles(
            ["AGENTS.md", "tasks/docs/AGENTS.md", "tasks/docs/INTERFACE.md"]
        )
        self.assertNotIn("tasks/docs/INTERFACE.md", res["resolved_files"])
        self.assertIn("WORKSPACE_INTERFACE.md", res["resolved_files"])
        self.assertIn("tasks/docs/INVENTORY.md", res["resolved_files"])
        self.assertLessEqual(
            res["estimated_bytes"], PresetPackCapper.RECON_PACK_MAX_BYTES
        )

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify PresetPackCapper passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "PresetPackCapper.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
