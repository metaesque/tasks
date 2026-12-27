"""Unit tests for mxy.tasks.PreflightContractFormatter rows, templates, & advisories."""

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

from mxy import tasks  # PreflightContractFormatter, WorkspacePaths  # noqa: E402


class TestPreflightContractFormatter(unittest.TestCase):
    """Single-SUT tests for PreflightContractFormatter methods."""

    def test_format_file_row(self) -> None:
        """Renders new, existing PATCH, and 0-symbol IIFE file contract rows."""
        fmt = tasks.PreflightContractFormatter.formatFileRow
        new_row = fmt({
            "rel_path": "tasks/lib/python/mxy/tasks/NewMod.py",
            "exists": False,
            "line_ceiling": 750,
            "method_ceiling": 16,
            "mandatory_patch": False,
        })
        self.assertIn("NEW (ceiling 750L / 16m)", new_row)
        self.assertIn("FILE (< 12 KB or new)", new_row)

        big_row = fmt({
            "rel_path": "tasks/lib/python/mxy/tasks/BigMod.py",
            "exists": True,
            "lines": 710,
            "bytes": 32768,
            "oo_tier": "deep_module",
            "line_ceiling": 750,
            "line_headroom": 40,
            "public_methods": 8,
            "method_ceiling": 16,
            "method_headroom": 8,
            "near_ceiling": True,
            "collaborator_warning": True,
            "mandatory_patch": True,
            "imported_symbols": ["Path", "re"],
            "patchable_symbols": ["BigMod.run"],
        })
        self.assertIn("PATCH mandatory (>= 12 KB)", big_row)
        self.assertIn("NEAR_750L_CEILING_DELEGATE_ONLY", big_row)
        self.assertIn("patch symbols: BigMod.run", big_row)

    def test_build_stream_drop_advisory(self) -> None:
        """Emits step-down advisory only when consecutive stream drops >= 2."""
        fn = tasks.PreflightContractFormatter.buildStreamDropAdvisory
        self.assertIsNone(fn(0))
        self.assertIsNone(fn(1))
        adv = fn(2, chat_scope="/app/c1", batch_id="B3")
        self.assertIsNotNone(adv)
        self.assertIn("CONSECUTIVE_STREAM_DROP_MICRO_BATCH_SPLIT", adv["message"])

    def test_load_template(self) -> None:
        """Loads and caches Pre-Batch Mechanical Contract section from prompts dir."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            p_dir = root / "config" / "prompts"
            p_dir.mkdir(parents=True, exist_ok=True)
            (p_dir / "sprint_prebatch_contract.md").write_text(
                "## Pre-Batch Mechanical Contract\n\n{{FILE_CONTRACT_BULLETS}}\n",
                encoding="utf-8",
            )
            paths = tasks.WorkspacePaths(projects_root=root)
            cache = {}
            sec1 = tasks.PreflightContractFormatter.loadTemplate(paths, cache=cache)
            sec2 = tasks.PreflightContractFormatter.loadTemplate(paths, cache=cache)
            self.assertEqual(sec1, "{{FILE_CONTRACT_BULLETS}}")
            self.assertEqual(sec1, sec2)
            self.assertEqual(len(cache), 1)

    def test_collect_global_verifiers(self) -> None:
        """Selects active verifier advisories based on touched file types."""
        fn = tasks.PreflightContractFormatter.collectGlobalVerifiers
        self.assertEqual(fn([]), [])
        out = fn(["AGENTS.md", "tasks/lib/python/mxy/tasks/Foo.py", ".gitignore"])
        joined = " | ".join(out)
        self.assertIn("OoGranularityVerifier", joined)
        self.assertIn("GitignoreHygieneVerifier", joined)
        self.assertIn("validate_agents_hygiene", joined)
        rel_out = fn(["./.gitignore"])
        self.assertIn("GitignoreHygieneVerifier", " | ".join(rel_out))

    def test_build_batch_advisories(self) -> None:
        """Deduplicates per-file advisories and appends caller and global summaries."""
        advs = tasks.PreflightContractFormatter.buildBatchAdvisories(
            file_entries=[{"advisories": ["NEAR_750L_CEILING_DELEGATE_ONLY", "CUSTOM_WARN"]}],
            near_ceiling_files=["tasks/lib/python/mxy/tasks/A.py"],
            collab_files=["tasks/lib/python/mxy/tasks/A.py"],
            reverse_caller_tests=["tasks/tests/python/mxy/tasks/TestB.py"],
            global_verifiers=["OoGranularityVerifier"],
            caller_assertions=["TestB.py:L10: assertTrue(ok)"],
        )
        joined = "\n".join(advs)
        self.assertIn("NEAR_750L_CEILING_DELEGATE_ONLY", joined)
        self.assertIn("EXTRACT_COLLABORATOR_AT_580L", joined)
        self.assertIn("CUSTOM_WARN", joined)
        self.assertIn("TestB.py", joined)
        self.assertIn("Global Prompt & Style Verifiers: OoGranularityVerifier", joined)

    def test_format_contract(self) -> None:
        """Hydrates zero-backtick contract with entropy, tests, steering, and advisories."""
        tick = chr(96)
        md = tasks.PreflightContractFormatter.formatContract(
            {
                "sprint_id": "S-FMT",
                "batch_id": "B3",
                "files": [{
                    "rel_path": "tasks/lib/python/mxy/tasks/X.py",
                    "exists": False,
                    "line_ceiling": 750,
                    "method_ceiling": 16,
                    "mandatory_patch": False,
                }],
                "entropy_profile": {
                    "entropy_tier": "complex_file",
                    "turn_capacity_target": "80-90%",
                    "recommended_min_files": 2,
                    "recommended_max_files": 4,
                    "target_min_kb": 20,
                    "target_max_kb": 30,
                    "estimated_output_bytes": 16384,
                    "validator_file_cap": 6,
                },
                "impacted_tests": ["tasks/tests/python/mxy/tasks/TestX.py"],
                "advisories": ["Check `backticks` stripped"],
                "steering_entries": [{"id": "st1", "text": "Keep diffs tight."}],
            },
            template_text=(
                "{{FILE_CONTRACT_BULLETS}}\n"
                "- Entropy: {{ENTROPY_TARGET_LINE}}\n"
                "- Tests: {{IMPACTED_TESTS_LINE}}\n"
                "{{ADVISORY_BULLETS}}\n"
            ),
        )
        self.assertTrue(tick not in md)
        self.assertTrue("Keep diffs tight." in md)
        self.assertTrue("TestX.py" in md)
        self.assertTrue("Check backticks stripped" in md)


if __name__ == "__main__":
    unittest.main()
