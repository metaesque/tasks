"""Unit tests for mxy.tasks.ModelTierResolver 4-model web catalog & thinking schema."""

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

from mxy.tasks.ModelTierResolver import ModelTierResolver  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestModelTierResolver(unittest.TestCase):
    """Verifies 4-option Gemini web picker catalog, thinking flags, and API gears."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        src_cfg = PROJECTS_ROOT / "config" / "model_tiers.json"
        shutil.copy2(src_cfg, self.root / "config" / "model_tiers.json")
        self.resolver = ModelTierResolver(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_loadConfig_catalog(self) -> None:
        """Validates 5-model web catalog and explicit supports_thinking_levels flags."""
        cfg = self.resolver.loadConfig()
        self.assertEqual(cfg["ladder"], ["frontier", "standard", "mechanical", "fast"])
        models = cfg["expected_catalog"]["models"]
        self.assertEqual(
            [m["label"] for m in models],
            ["Auto", "4 Hydrogen", "4 Neon", "4 Carbon", "4 Helium"],
        )
        by_slug = {m["slug"]: m for m in models}
        self.assertFalse(by_slug["auto"]["supports_thinking_levels"])
        self.assertEqual(by_slug["auto"]["thinking_levels"], [])
        for slug in ("4-hydrogen", "4-neon", "4-carbon", "4-helium"):
            self.assertTrue(by_slug[slug]["supports_thinking_levels"])
            self.assertEqual(by_slug[slug]["thinking_levels"], ["LOW", "MED", "HIGH"])
        families = cfg["model_families"]
        self.assertTrue(families["gemma"]["supports_thinking_levels"])
        self.assertTrue(families["helium"]["supports_thinking_levels"])
        self.assertFalse(families["llama-scout"]["supports_thinking_levels"])

    def test_normalizeTier(self) -> None:
        """Normalizes valid ladder tiers and rejects unknown tier strings."""
        self.assertEqual(self.resolver.normalize_tier(None), (None, None))
        self.assertEqual(self.resolver.normalize_tier(" FRONTIER "), ("frontier", None))
        bad_tier, err = self.resolver.normalize_tier("ultra")
        self.assertIsNone(bad_tier)
        self.assertTrue("Invalid tier" in (err or ""), f"Unexpected error: {err!r}")

    def test_supportsThinkingLevels(self) -> None:
        """Reports true for Carbon/Neon/Hydrogen/Gemma and false for Auto/Llama Scout."""
        for model in ("4 Carbon", "4 Neon", "4 Hydrogen", "Gemma 3", "gemma"):
            self.assertTrue(self.resolver.supportsThinkingLevels(model), model)
        for model in ("Auto", "auto", "Llama Scout", "llama-4-scout"):
            self.assertFalse(self.resolver.supportsThinkingLevels(model), model)

    def test_formatEffortHeader(self) -> None:
        """Emits bracketed effort header only for models supporting thinking levels."""
        self.assertEqual(self.resolver.formatEffortHeader("4 Neon", "MED"), "[MED]")
        self.assertEqual(self.resolver.formatEffortHeader("Gemma 3", "HIGH"), "[HIGH]")
        self.assertEqual(self.resolver.formatEffortHeader("Auto", "HIGH"), "")
        self.assertEqual(self.resolver.formatEffortHeader("Llama Scout", "MED"), "")
        self.assertEqual(self.resolver.formatEffortHeader("4 Carbon", "NONE"), "")

    def test_resolveRoutineTier(self) -> None:
        """Resolves unpinned impl seeds/Recon to mechanical and Blueprint to standard."""
        self.assertEqual(self.resolver.resolveRoutineTier(kind="impl", role="seed"), "mechanical")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="impl", role="recon"), "mechanical")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="impl", role="blueprint"), "standard")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="impl", role="state_machine"), "standard")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="impl", role="batch"), "mechanical")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="corpus", role="seed"), "mechanical")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="design", role="seed"), "standard")
        self.assertEqual(self.resolver.resolveRoutineTier(kind="design", role="batch"), "standard")

        builtin_resolver = ModelTierResolver(projects_root=self.root / "missing_root")
        self.assertEqual(builtin_resolver.loadConfig()["default_tier"], "standard")
        self.assertEqual(builtin_resolver.resolveRoutineTier(kind="impl", role="seed"), "mechanical")
        self.assertEqual(builtin_resolver.resolveRoutineTier(kind="impl", role="recon"), "mechanical")
        self.assertEqual(builtin_resolver.resolveRoutineTier(kind="impl", role="blueprint"), "standard")
        self.assertEqual(builtin_resolver.resolveRoutineTier(kind="impl", role="batch"), "mechanical")

    def test_resolveExecutionTarget_routing(self) -> None:
        """Routes mechanical/standard to 4 Neon and scopes XHIGH to openclaw_api."""
        fast = self.resolver.resolveExecutionTarget(tier="fast")
        self.assertEqual((fast["model"], fast["gear"]), ("4 Hydrogen", "LOW"))
        self.assertEqual(fast["effort_header"], "[LOW]")

        mech = self.resolver.resolveExecutionTarget(tier="mechanical")
        self.assertEqual((mech["model"], mech["gear"]), ("4 Neon", "MED"))
        self.assertTrue(mech["supports_thinking_levels"])

        std = self.resolver.resolveExecutionTarget(tier="standard")
        self.assertEqual((std["model"], std["gear"]), ("4 Neon", "HIGH"))

        web_front = self.resolver.resolveExecutionTarget(tier="frontier")
        self.assertEqual((web_front["model"], web_front["gear"]), ("4 Carbon", "HIGH"))

        web_xhigh = self.resolver.resolveExecutionTarget(gear="XHIGH", profile="gemini_web")
        self.assertEqual((web_xhigh["tier"], web_xhigh["gear"]), ("frontier", "HIGH"))

        api_front = self.resolver.resolveExecutionTarget(tier="frontier", profile="openclaw_api")
        self.assertEqual((api_front["model"], api_front["gear"]), ("4 Carbon", "XHIGH"))

        kv_kept = self.resolver.resolveExecutionTarget(gear="MED", active_model="4 Carbon")
        self.assertEqual((kv_kept["model"], kv_kept["gear"]), ("4 Carbon", "MED"))
        self.assertTrue(kv_kept["kv_affinity_retained"])

        explicit_std = self.resolver.resolveExecutionTarget(tier="standard", active_model="4 Carbon")
        self.assertEqual(explicit_std["model"], "4 Neon")
        self.assertFalse(explicit_std["kv_affinity_retained"])

    def test_resolveExecutionTarget_noThinking(self) -> None:
        """Omits effort tokens when targeting Auto or Llama Scout."""
        auto_res = self.resolver.resolveExecutionTarget(model="Auto", gear="HIGH")
        self.assertFalse(auto_res["supports_thinking_levels"])
        self.assertEqual(auto_res["gear"], "NONE")
        self.assertEqual(auto_res["effort_header"], "")

        scout_res = self.resolver.resolveExecutionTarget(model="Llama Scout", gear="MED")
        self.assertFalse(scout_res["supports_thinking_levels"])
        self.assertEqual(scout_res["gear"], "NONE")
        self.assertEqual(scout_res["effort_header"], "")

    def test_resolveExecutionTarget_defaults(self) -> None:
        """Enforces 4-Neon MED on impl seeds/Recon and 4-Neon HIGH on Blueprints."""
        seed = self.resolver.resolveExecutionTarget(kind="impl", role="seed")
        self.assertEqual((seed["tier"], seed["model"], seed["gear"]), ("mechanical", "4 Neon", "MED"))

        recon = self.resolver.resolveExecutionTarget(kind="impl", role="recon")
        self.assertEqual((recon["tier"], recon["model"], recon["gear"]), ("mechanical", "4 Neon", "MED"))

        blueprint = self.resolver.resolveExecutionTarget(kind="impl", role="blueprint")
        self.assertEqual((blueprint["tier"], blueprint["model"], blueprint["gear"]), ("standard", "4 Neon", "HIGH"))

        sm = self.resolver.resolveExecutionTarget(kind="impl", role="state_machine")
        self.assertEqual((sm["tier"], sm["model"], sm["gear"]), ("standard", "4 Neon", "HIGH"))

        batch = self.resolver.resolveExecutionTarget(kind="impl", role="batch")
        self.assertEqual((batch["tier"], batch["model"], batch["gear"]), ("mechanical", "4 Neon", "MED"))

        omitted = self.resolver.resolveExecutionTarget()
        self.assertEqual((omitted["tier"], omitted["model"], omitted["gear"]), ("mechanical", "4 Neon", "MED"))

    def test_resolveExecutionTarget_strikes(self) -> None:
        """Escalates to 4 Carbon HIGH only on 2-strike repair or Neon quota lock."""
        strike1 = self.resolver.resolveExecutionTarget(kind="impl", role="batch", repair_strikes=1)
        self.assertEqual((strike1["tier"], strike1["model"], strike1["gear"]), ("mechanical", "4 Neon", "MED"))
        self.assertFalse(strike1["escalated"])

        strike2 = self.resolver.resolveExecutionTarget(kind="impl", role="batch", repair_strikes=2)
        self.assertEqual((strike2["tier"], strike2["model"], strike2["gear"]), ("frontier", "4 Carbon", "HIGH"))
        self.assertTrue(strike2["escalated"])

        quota_fb = self.resolver.resolveExecutionTarget(
            kind="impl", role="batch", neon_quota_exhausted=True
        )
        self.assertEqual((quota_fb["tier"], quota_fb["model"], quota_fb["gear"]), ("frontier", "4 Carbon", "HIGH"))
        self.assertTrue(quota_fb["fallback_used"])

    def test_escalateOneTier_ladder(self) -> None:
        """Escalates fast -> 4 Neon MED -> 4 Neon HIGH -> 4 Carbon HIGH/XHIGH."""
        step1 = self.resolver.escalate_one_tier("fast")
        self.assertEqual((step1["tier"], step1["model"], step1["gear"]), ("mechanical", "4 Neon", "MED"))
        self.assertTrue(step1["escalated"])

        step2 = self.resolver.escalate_one_tier("mechanical")
        self.assertEqual((step2["tier"], step2["model"], step2["gear"]), ("standard", "4 Neon", "HIGH"))

        step3_web = self.resolver.escalate_one_tier("standard")
        self.assertEqual((step3_web["tier"], step3_web["model"], step3_web["gear"]), ("frontier", "4 Carbon", "HIGH"))

        step3_api = self.resolver.escalateOneTier("standard", profile="openclaw_api")
        self.assertEqual((step3_api["tier"], step3_api["gear"]), ("frontier", "XHIGH"))

        ceiling = self.resolver.escalate_one_tier("frontier")
        self.assertEqual(ceiling["tier"], "frontier")
        self.assertFalse(ceiling["escalated"])

    def test_applyNeonQuotaFallback(self) -> None:
        """Falls back from 4 Neon to 4 Carbon HIGH on quota exhaustion."""
        fb = self.resolver.apply_neon_quota_fallback("4 Neon", "HIGH", True)
        self.assertTrue(fb["fallback_used"])
        self.assertEqual((fb["model"], fb["gear"]), ("4 Carbon", "HIGH"))

        no_fb = self.resolver.apply_neon_quota_fallback("4 Carbon", "HIGH", True)
        self.assertFalse(no_fb["fallback_used"])
        self.assertEqual(no_fb["model"], "4 Carbon")

    def test_applyNeonQuotaFallback_med(self) -> None:
        """Falls back from 4 Neon MED to 4 Carbon HIGH under built-in or file config."""
        builtin_resolver = ModelTierResolver(projects_root=self.root / "missing_root")
        fb = builtin_resolver.applyNeonQuotaFallback("4 Neon", "MED", True)
        self.assertTrue(fb["fallback_used"])
        self.assertEqual((fb["tier"], fb["model"], fb["gear"]), ("frontier", "4 Carbon", "HIGH"))

    def test_flow_ooGranularityBounds(self) -> None:
        """Verifies ModelTierResolver satisfies OoGranularityVerifier bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        rel = "tasks/lib/python/mxy/tasks/ModelTierResolver.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(verifier.inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
