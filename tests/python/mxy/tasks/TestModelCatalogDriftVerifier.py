"""Unit tests for mxy.tasks.ModelCatalogDriftVerifier 4-model web picker sync."""

import shutil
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

from mxy.tasks.ModelCatalogDriftVerifier import ModelCatalogDriftVerifier  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestModelCatalogDriftVerifier(unittest.TestCase):
    """Verifies per-slot cache persistence and 4-option Gemini web drift checks."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            PROJECTS_ROOT / "config" / "model_tiers.json",
            self.root / "config" / "model_tiers.json",
        )
        self.verifier = ModelCatalogDriftVerifier(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _baseline_models(self) -> list[dict]:
        """Return live Google AI Ultra 5-option web picker baseline models."""
        levels = ["LOW", "MED", "HIGH"]
        return [
            {"slug": "auto", "label": "Auto", "thinking_levels": []},
            {"slug": "4-hydrogen", "label": "4 Hydrogen", "thinking_levels": list(levels)},
            {"slug": "4-neon", "label": "4 Neon", "thinking_levels": list(levels)},
            {"slug": "4-carbon", "label": "4 Carbon", "thinking_levels": list(levels)},
            {"slug": "4-helium", "label": "4 Helium", "thinking_levels": list(levels)},
        ]

    def test_record_slot_snapshot(self) -> None:
        """Persists 4-model live picker snapshot and verifies zero drift."""
        self.assertEqual(
            ModelCatalogDriftVerifier.normalize_slot_key("https://gemini.google.com/u/2/app"),
            "2",
        )
        saved = self.verifier.record_slot_snapshot(
            {"accountSlot": 1, "triggerLabel": "4 Neon High", "models": self._baseline_models()}
        )
        self.assertEqual(saved["account_slot"], 1)
        self.assertTrue(self.verifier.cache_path.is_file())

        summary = self.verifier.verify_all_cached_slots()
        self.assertFalse(summary["has_drift"])
        self.assertEqual(summary["severity"], "none")
        self.assertEqual(summary["drift_count"], 0)
        self.assertEqual(summary["slots"]["1"]["status"], "in_sync")

    def test_verify_snapshot_drift(self) -> None:
        """Flags unexpected thinking-level drift and retired/new picker models."""
        drifted = self._baseline_models()
        drifted[2]["thinking_levels"] = ["LOW", "MED"]
        drifted.append({"slug": "4-argon", "label": "4 Argon", "thinking_levels": ["LOW", "MED"]})
        self.verifier.record_slot_snapshot({"account_slot": 0, "models": drifted})

        summary = self.verifier.verify_all_cached_slots()
        self.assertTrue(summary["has_drift"])
        self.assertEqual(summary["severity"], "warn")
        kinds = {item["kind"] for item in summary["slots"]["0"]["items"]}
        self.assertTrue("disabled_tier" in kinds, f"Expected disabled_tier in {kinds}")
        self.assertTrue("new_model" in kinds, f"Expected new_model in {kinds}")
        self.assertTrue("config/model_tiers.json" in summary["review_files"])

    def test_verify_all_cached_slots_missing(self) -> None:
        """Treats absent model_tiers.json as non-blocking unconfigured status."""
        with tempfile.TemporaryDirectory() as bare_tmp:
            bare_root = Path(bare_tmp).resolve()
            bare_verifier = ModelCatalogDriftVerifier(projects_root=bare_root)
            empty_res = bare_verifier.verify_all_cached_slots()
            self.assertFalse(empty_res["has_drift"])
            self.assertEqual(empty_res["drift_count"], 0)

            bare_verifier.record_slot_snapshot(
                {"account_slot": 0, "models": self._baseline_models()}
            )
            unconf_res = bare_verifier.verify_all_cached_slots()
            self.assertFalse(unconf_res["has_drift"])
            self.assertEqual(unconf_res["slots"]["0"]["status"], "unconfigured")

    def test_flow_oo_granularity_bounds(self) -> None:
        """Verifies ModelCatalogDriftVerifier passes OoGranularityVerifier."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        rel = "tasks/lib/python/mxy/tasks/ModelCatalogDriftVerifier.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(verifier.inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
