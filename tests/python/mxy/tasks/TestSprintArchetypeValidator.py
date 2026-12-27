"""Unit tests for mxy.tasks.SprintArchetypeValidator archetypes, hooks, and input_files."""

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

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.SprintArchetypeValidator import SprintArchetypeValidator  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestSprintArchetypeValidator(unittest.TestCase):
    """Verifies sprint kind normalizers, post_batch_hook slugs, input_files, and OO bounds."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "audio"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_normalize_kind_defaults_and_errors(self) -> None:
        self.assertEqual(SprintArchetypeValidator.normalize_kind(None), ("impl", None))
        self.assertEqual(SprintArchetypeValidator.normalize_kind("  "), ("impl", None))
        for valid in ("impl", "DESIGN", "Corpus", "audit"):
            kind, err = SprintArchetypeValidator.normalize_kind(valid)
            self.assertIsNone(err)
            self.assertEqual(kind, valid.lower())

        bad_tok, tok_err = SprintArchetypeValidator.normalize_kind("spike")
        self.assertIsNone(bad_tok)
        self.assertTrue("kind" in (tok_err or ""), f"Unexpected error: {tok_err!r}")

        bad_type, type_err = SprintArchetypeValidator.normalize_kind(42)
        self.assertIsNone(bad_type)
        self.assertTrue("string" in (type_err or ""), f"Unexpected error: {type_err!r}")

    def test_normalize_post_batch_hook_bounds(self) -> None:
        self.assertEqual(
            SprintArchetypeValidator.normalize_post_batch_hook(None), (None, None)
        )
        ok_min, err_min = SprintArchetypeValidator.normalize_post_batch_hook("ab")
        self.assertIsNone(err_min)
        self.assertEqual(ok_min, "ab")

        max_slug = "a" + ("b" * 31)
        ok_max, err_max = SprintArchetypeValidator.normalize_post_batch_hook(max_slug)
        self.assertIsNone(err_max)
        self.assertEqual(ok_max, max_slug)

        for invalid in ("", "a", "a" + ("b" * 32), "1hook", "BadHook", "bad-hook", 7):
            hk, h_err = SprintArchetypeValidator.normalize_post_batch_hook(
                invalid, "[SPRINT]"
            )
            self.assertIsNone(hk)
            self.assertTrue(
                "post_batch_hook" in (h_err or ""),
                f"Missing post_batch_hook in {(h_err or '')[:120]!r}",
            )

    def test_normalize_gear_and_discovery_turns(self) -> None:
        self.assertEqual(SprintArchetypeValidator.normalize_gear("[medium]"), ("MED", None))
        self.assertEqual(SprintArchetypeValidator.normalize_gear("[XHIGH]"), ("XHIGH", None))
        self.assertEqual(SprintArchetypeValidator.normalize_gear("Extra High"), ("XHIGH", None))
        self.assertEqual(SprintArchetypeValidator.normalize_gear(None, "HIGH"), ("HIGH", None))
        self.assertEqual(
            SprintArchetypeValidator.normalize_gear("NONE", allow_none=True), ("NONE", None)
        )
        bad_g, g_err = SprintArchetypeValidator.normalize_gear("NONE")
        self.assertIsNone(bad_g)
        self.assertTrue("gear" in (g_err or ""), f"Unexpected error: {g_err!r}")

        self.assertEqual(
            SprintArchetypeValidator.normalize_max_discovery_turns(None, 0), (0, None)
        )
        self.assertEqual(
            SprintArchetypeValidator.normalize_max_discovery_turns("8", 1), (3, None)
        )
        bad_d, d_err = SprintArchetypeValidator.normalize_max_discovery_turns(True)
        self.assertIsNone(bad_d)
        self.assertTrue("boolean" in (d_err or ""), f"Unexpected error: {d_err!r}")

    def test_normalize_tier_and_model_routing(self) -> None:
        for tier_raw in ("FRONTIER", "standard", "Mechanical", " fast "):
            norm_t, err_t = SprintArchetypeValidator.normalize_tier(tier_raw)
            self.assertIsNone(err_t)
            self.assertEqual(norm_t, tier_raw.strip().lower())

        bad_t, err_bt = SprintArchetypeValidator.normalize_tier("ultra")
        self.assertIsNone(bad_t)
        self.assertTrue("tier" in (err_bt or ""), f"Unexpected error: {err_bt!r}")

        norm_m, err_m = SprintArchetypeValidator.normalize_model("  4 Neon  ")
        self.assertIsNone(err_m)
        self.assertEqual(norm_m, "4 Neon")

        bad_m, err_bm = SprintArchetypeValidator.normalize_model(123)
        self.assertIsNone(bad_m)
        self.assertTrue("model" in (err_bm or ""), f"Unexpected error: {err_bm!r}")

    def test_normalize_autonomy_mode_design_lock(self) -> None:
        self.assertEqual(
            SprintArchetypeValidator.normalize_autonomy_mode("yolo", kind="design"),
            ("manual", None),
        )
        self.assertEqual(
            SprintArchetypeValidator.normalize_autonomy_mode(None, kind="design"),
            ("manual", None),
        )
        self.assertEqual(
            SprintArchetypeValidator.normalize_autonomy_mode("yolo", kind="impl"),
            ("yolo", None),
        )
        bad_m, m_err = SprintArchetypeValidator.normalize_autonomy_mode(
            "invalid", kind="design"
        )
        self.assertIsNone(bad_m)
        self.assertTrue("autonomy_mode" in (m_err or ""), f"Unexpected: {m_err!r}")

    def test_resolve_header_archetype_corpus(self) -> None:
        meta, err = SprintArchetypeValidator.resolve_header_archetype(
            {
                "kind": "corpus",
                "post_batch_hook": "corpus_rollup",
                "tier": "FRONTIER",
                "model": "4 Neon",
            },
            "[SPRINT]",
            is_batch_manifest=True,
        )
        self.assertIsNone(err)
        assert meta is not None
        self.assertEqual(meta["kind"], "corpus")
        self.assertTrue(meta["data_only"])
        self.assertEqual(meta["max_discovery_turns"], 0)
        self.assertEqual(meta["post_batch_hook"], "corpus_rollup")
        self.assertEqual(meta["tier"], "frontier")
        self.assertEqual(meta["model"], "4 Neon")

        seed_meta, s_err = SprintArchetypeValidator.resolve_header_archetype(
            {"kind": "corpus"}, "[SPRINT] seed", is_batch_manifest=False
        )
        self.assertIsNone(s_err)
        assert seed_meta is not None
        self.assertTrue(seed_meta["data_only"])
        self.assertEqual(seed_meta["max_discovery_turns"], 1)

    def test_enrich_attach_archetype_design_corpus(self) -> None:
        base = {"target": "new", "auto_send": True, "files": [], "prompt": "Design"}
        des, d_err = SprintArchetypeValidator.enrich_attach_archetype(
            {
                "kind": "design",
                "autonomy_mode": "yolo",
                "post_batch_hook": "adr_hook",
                "tier": "standard",
                "model": "4 Carbon",
            },
            base,
        )
        self.assertIsNone(d_err)
        assert des is not None
        self.assertEqual(des["kind"], "design")
        self.assertFalse(des["auto_send"])
        self.assertEqual(des["autonomy_mode"], "manual")
        self.assertEqual(des["post_batch_hook"], "adr_hook")
        self.assertEqual(des["tier"], "standard")
        self.assertEqual(des["model"], "4 Carbon")

        corp, c_err = SprintArchetypeValidator.enrich_attach_archetype(
            {"kind": "corpus"}, base
        )
        self.assertIsNone(c_err)
        assert corp is not None
        self.assertEqual(corp["kind"], "corpus")
        self.assertTrue(corp["data_only"])

    def test_apply_batch_archetype_hook_and_tests(self) -> None:
        spec = {"id": "B1", "title": "Wave", "gear": "MED", "expected_files": ["a"], "prompt": "p"}
        inherited, err1 = SprintArchetypeValidator.apply_batch_archetype(
            {}, spec, "b1", default_run_tests=False, default_hook="top_hook"
        )
        self.assertIsNone(err1)
        assert inherited is not None
        self.assertFalse(inherited["run_tests"])
        self.assertEqual(inherited["post_batch_hook"], "top_hook")
        self.assertNotIn("input_files", inherited)

        raw_spec = {
            "name": "part01.m4a",
            "path": "./audio/data/calls/c1/part01.m4a",
            "raw_file_path": "/raw-file?path=audio%2Fdata%2Fcalls%2Fc1%2Fpart01.m4a",
        }
        overridden, err2 = SprintArchetypeValidator.apply_batch_archetype(
            {
                "run_tests": True,
                "post_batch_hook": "batch_hook",
                "tier": "mechanical",
                "model": "4 Neon",
                "input_files": ["./audio/data/calls/c1/brief.md", raw_spec],
                "context_files": ["audio/data/calls/c1/brief.md", "./audio/data/calls/c1/part02.m4a"],
            },
            spec,
            "b1",
            default_run_tests=False,
            default_hook="top_hook",
            paths=self.paths,
        )
        self.assertIsNone(err2)
        assert overridden is not None
        self.assertTrue(overridden["run_tests"])
        self.assertEqual(overridden["post_batch_hook"], "batch_hook")
        self.assertEqual(overridden["tier"], "mechanical")
        self.assertEqual(overridden["model"], "4 Neon")
        self.assertNotIn("context_files", overridden)
        self.assertEqual(len(overridden["input_files"]), 3)
        self.assertEqual(overridden["input_files"][0], "audio/data/calls/c1/brief.md")
        self.assertEqual(overridden["input_files"][1]["path"], "audio/data/calls/c1/part01.m4a")
        self.assertEqual(overridden["input_files"][2], "audio/data/calls/c1/part02.m4a")

        for invalid_in in (
            "not-a-list",
            ["../escape.m4a"],
            ["/abs/part01.m4a"],
            [{"name": "part01.m4a", "url": "https://evil.example/raw-file"}],
            [123],
        ):
            bad_out, bad_err = SprintArchetypeValidator.apply_batch_archetype(
                {"input_files": invalid_in}, spec, "b-bad", paths=self.paths
            )
            self.assertIsNone(bad_out)
            self.assertIsNotNone(bad_err)

    def test_flow_oo_granularity_bounds(self) -> None:
        self.assertTrue(self.paths.projects_root.is_dir())
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        for leaf in ("SprintArchetypeValidator.py", "CaptureDirectiveValidator.py"):
            rel = f"tasks/lib/python/mxy/tasks/{leaf}"
            src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(verifier.inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
