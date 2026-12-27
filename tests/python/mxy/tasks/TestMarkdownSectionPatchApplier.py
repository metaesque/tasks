import unittest
from pathlib import Path

from mxy.tasks.MarkdownSectionPatchApplier import MarkdownSectionPatchApplier
import inspect
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier


SAMPLE_DOC = """# MetaClaw Backlog

Top-level intro line 1.
Top-level intro line 2.

## 1. Standing Invariants

Invariant preamble paragraph.

````markdown
# Ignored Heading Inside Fence
### Skipped Level Inside Fence Is Safe
@@ replace Ignored Hunk Header Inside Fence
````

### 1.1 KV Physics

KV physics details.

### 1.2 Typography

Typography details.

## 2. Active Roadmap

### Sprint 6

Old Sprint 6 body.

### Sprint 7

Sprint 7 body.
"""


class TestMarkdownSectionPatchApplier(unittest.TestCase):
    """Unit tests for fence-safe ATX Markdown subsection splicing, slicing, and digests."""

    def setUp(self) -> None:
        self.applier = MarkdownSectionPatchApplier()

    def test_supports_path_and_section_spec_validation(self) -> None:
        self.assertTrue(MarkdownSectionPatchApplier.supports_path(Path("config/SPRINTS_BACKLOG.md")))
        self.assertTrue(MarkdownSectionPatchApplier.supports_path("notes.markdown"))
        self.assertFalse(MarkdownSectionPatchApplier.supports_path("module.py"))
        self.assertTrue(
            MarkdownSectionPatchApplier.is_valid_section_spec(
                "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6"
            )
        )
        self.assertTrue(
            MarkdownSectionPatchApplier.is_valid_section_spec("MetaClaw Backlog >> #preamble")
        )
        self.assertFalse(MarkdownSectionPatchApplier.is_valid_section_spec("#preamble"))
        self.assertFalse(
            MarkdownSectionPatchApplier.is_valid_section_spec("MetaClaw Backlog >> #preamble >> Sub")
        )
        self.assertFalse(MarkdownSectionPatchApplier.is_valid_section_spec("MetaClaw Backlog >> "))

    def test_index_sections_ignores_fenced_hashes_and_computes_hierarchy(self) -> None:
        sections, err = MarkdownSectionPatchApplier.index_sections(SAMPLE_DOC)
        self.assertIsNone(err)
        assert sections is not None
        paths = [sec["path"] for sec in sections]
        self.assertEqual(
            paths,
            [
                "MetaClaw Backlog",
                "MetaClaw Backlog >> 1. Standing Invariants",
                "MetaClaw Backlog >> 1. Standing Invariants >> 1.1 KV Physics",
                "MetaClaw Backlog >> 1. Standing Invariants >> 1.2 Typography",
                "MetaClaw Backlog >> 2. Active Roadmap",
                "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7",
            ],
        )

    def test_index_sections_rejects_non_h1_root_skipped_levels_and_duplicate_siblings(self) -> None:
        non_h1 = "## Starts At Level Two\n\nBody.\n"
        sections, err = MarkdownSectionPatchApplier.index_sections(non_h1)
        self.assertIsNone(sections)
        self.assertIn("level 1", err or "")

        skipped = "# Root\n\n### Skipped H2\n\nBody.\n"
        sections, err = MarkdownSectionPatchApplier.index_sections(skipped)
        self.assertIsNone(sections)
        self.assertIn("skipped Markdown heading level", err or "")

        dup_sibling = "# Root\n\n## Overview\n\nA.\n\n## overview\n\nB.\n"
        sections, err = MarkdownSectionPatchApplier.index_sections(dup_sibling)
        self.assertIsNone(sections)
        self.assertIn("duplicate sibling", err or "")

        same_title_diff_parents = (
            "# Root\n\n## Alpha\n\n### Notes\n\nA.\n\n## Beta\n\n### Notes\n\nB.\n"
        )
        sections, err = MarkdownSectionPatchApplier.index_sections(same_title_diff_parents)
        self.assertIsNone(err)
        assert sections is not None
        self.assertEqual(len(sections), 5)

    def test_extract_section_slice_and_preamble_slice(self) -> None:
        sec_info, err = MarkdownSectionPatchApplier.extract_section_slice(
            SAMPLE_DOC, "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6"
        )
        self.assertIsNone(err)
        assert sec_info is not None
        self.assertEqual(sec_info["kind"], "markdown_section")
        self.assertEqual(sec_info["slice"], "### Sprint 6\n\nOld Sprint 6 body.\n")

        pre_info, err = MarkdownSectionPatchApplier.extract_section_slice(
            SAMPLE_DOC, "MetaClaw Backlog >> #preamble"
        )
        self.assertIsNone(err)
        assert pre_info is not None
        self.assertEqual(pre_info["kind"], "markdown_preamble")
        self.assertEqual(pre_info["slice"], "Top-level intro line 1.\nTop-level intro line 2.\n")

        empty_pre, err = MarkdownSectionPatchApplier.extract_section_slice(
            SAMPLE_DOC, "MetaClaw Backlog >> 2. Active Roadmap >> #preamble"
        )
        self.assertIsNone(err)
        assert empty_pre is not None
        self.assertEqual(empty_pre["slice"], "")

    def test_replace_insert_and_delete_subsections_preserve_spacing_and_fences(self) -> None:
        patch_text = "\n".join(
            [
                "@@ replace MetaClaw Backlog >> #preamble",
                "Updated root preamble paragraph.",
                "",
                "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Sprint 6",
                "",
                "Updated Sprint 6 with fenced hunk example:",
                "",
                "~~~text",
                "@@ delete Not A Real Hunk",
                "# Comment inside tilde fence",
                "~~~",
                "",
                "@@ insert_before MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Sprint 5.5",
                "",
                "Inserted before Sprint 6.",
                "",
                "@@ insert_after MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7",
                "### Sprint 8",
                "",
                "Inserted at EOF after Sprint 7.",
                "",
                "@@ delete MetaClaw Backlog >> 1. Standing Invariants >> 1.2 Typography",
            ]
        )
        updated, err = self.applier.apply_patch(SAMPLE_DOC, patch_text, Path("BACKLOG.md"))
        self.assertIsNone(err)
        assert updated is not None

        self.assertIn("# MetaClaw Backlog\n\nUpdated root preamble paragraph.\n\n## 1. Standing Invariants\n", updated)
        self.assertNotIn("1.2 Typography", updated)
        self.assertIn("### Sprint 5.5\n\nInserted before Sprint 6.\n\n### Sprint 6\n", updated)
        self.assertIn("@@ delete Not A Real Hunk", updated)
        self.assertTrue(updated.endswith("### Sprint 8\n\nInserted at EOF after Sprint 7.\n"))
        self.assertNotIn("\n\n\n## ", updated)
        self.assertNotIn("\n\n\n### ", updated)

    def test_preamble_delete_preserves_parent_heading_and_child_sections(self) -> None:
        patch_text = "@@ delete MetaClaw Backlog >> #preamble\n"
        updated, err = self.applier.apply_patch(SAMPLE_DOC, patch_text)
        self.assertIsNone(err)
        assert updated is not None
        self.assertTrue(updated.startswith("# MetaClaw Backlog\n\n## 1. Standing Invariants\n"))

    def test_apply_patch_rejects_overlapping_ancestor_and_post_patch_level_skip(self) -> None:
        overlap_patch = (
            "@@ replace MetaClaw Backlog >> 2. Active Roadmap\n"
            "## 2. Active Roadmap\n\nReplaced all.\n\n"
            "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6\n"
            "### Sprint 6\n\nChild.\n"
        )
        res, err = self.applier.apply_patch(SAMPLE_DOC, overlap_patch)
        self.assertIsNone(res)
        self.assertIn("overlapping Markdown targets", err or "")

        skip_h3_to_h5_patch = (
            "@@ insert_after MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7\n"
            "##### Skipped Level Five\n\nInvalid jump from H3 to H5.\n"
        )
        res2, err2 = self.applier.apply_patch(SAMPLE_DOC, skip_h3_to_h5_patch)
        self.assertIsNone(res2)
        self.assertIn("Post-patch Markdown hierarchy invalid", err2 or "")

        skip_h2_to_h4_patch = (
            "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> #preamble\n"
            "#### Skipped Level Four\n\nInvalid jump from H2 to H4.\n"
        )
        res3, err3 = self.applier.apply_patch(SAMPLE_DOC, skip_h2_to_h4_patch)
        self.assertIsNone(res3)
        self.assertIn("Post-patch Markdown hierarchy invalid", err3 or "")

    def test_compute_section_digests_commute_across_disjoint_subsections(self) -> None:
        before = MarkdownSectionPatchApplier.compute_section_digests(SAMPLE_DOC)
        updated, err = self.applier.apply_patch(
            SAMPLE_DOC,
            "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6\n### Sprint 6\n\nChanged.\n",
        )
        self.assertIsNone(err)
        assert updated is not None
        after = MarkdownSectionPatchApplier.compute_section_digests(updated)

        self.assertEqual(
            before["MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7"],
            after["MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7"],
        )
        self.assertEqual(
            before["MetaClaw Backlog >> 1. Standing Invariants"],
            after["MetaClaw Backlog >> 1. Standing Invariants"],
        )
        self.assertEqual(
            before["MetaClaw Backlog >> #preamble"],
            after["MetaClaw Backlog >> #preamble"],
        )
        self.assertNotEqual(
            before["MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6"],
            after["MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6"],
        )
        self.assertNotEqual(
            before["MetaClaw Backlog >> 2. Active Roadmap"],
            after["MetaClaw Backlog >> 2. Active Roadmap"],
        )

    def test_apply_patch_idempotent_rename_reapply(self) -> None:
        rename_patch = "\n".join(
            [
                "@@ replace MetaClaw Backlog >> #preamble",
                "Updated root preamble paragraph.",
                "",
                "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Completed Sprint 6 — v1.13.10",
                "",
                "Final Sprint 6 implementation summary:",
                "- Verified lexical symlink inventory paths.",
                "- Verified idempotent companion apply.",
            ]
        )
        first, err1 = self.applier.apply_patch(SAMPLE_DOC, rename_patch, Path("BACKLOG.md"))
        self.assertIsNone(err1)
        assert first is not None
        self.assertIn("### Completed Sprint 6 — v1.13.10", first)
        self.assertNotIn("Old Sprint 6 body.", first)

        second, err2 = self.applier.apply_patch(first, rename_patch, Path("BACKLOG.md"))
        self.assertIsNone(err2)
        self.assertEqual(second, first)

        mismatched_stale = "\n".join(
            [
                "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Completed Sprint 6 — v1.13.10",
                "",
                "Different conflicting body that was never applied.",
            ]
        )
        rejected, err3 = self.applier.apply_patch(first, mismatched_stale, Path("BACKLOG.md"))
        self.assertIsNone(rejected)
        self.assertIn("not found", err3 or "")
        self.assertIn("Candidate section paths:", err3 or "")

    def test_apply_patch_idempotent_insert_delete(self) -> None:
        combo_patch = "\n".join(
            [
                "@@ insert_before MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Sprint 5.5",
                "",
                "Inserted before Sprint 6.",
                "",
                "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
                "### Sprint 6 (Done)",
                "",
                "Renamed Sprint 6 body.",
                "",
                "@@ insert_after MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7",
                "### Sprint 8",
                "",
                "Inserted at EOF after Sprint 7.",
                "",
                "@@ delete MetaClaw Backlog >> 1. Standing Invariants >> 1.2 Typography",
            ]
        )
        once, err1 = self.applier.apply_patch(SAMPLE_DOC, combo_patch, Path("BACKLOG.md"))
        self.assertIsNone(err1)
        assert once is not None

        twice, err2 = self.applier.apply_patch(once, combo_patch, Path("BACKLOG.md"))
        self.assertIsNone(err2)
        self.assertEqual(twice, once)

        bad_root_del = "@@ delete NonExistentRoot >> 1.2 Typography\n"
        res_bad, err_bad = self.applier.apply_patch(once, bad_root_del, Path("BACKLOG.md"))
        self.assertIsNone(res_bad)
        self.assertIn("not found", err_bad or "")

    def test_resolve_section_target_suffix_paths(self) -> None:
        sections, err = MarkdownSectionPatchApplier.index_sections(SAMPLE_DOC)
        self.assertIsNone(err)
        assert sections is not None

        res_h2_h3, err1 = MarkdownSectionPatchApplier.resolve_section_target(
            sections, "2. Active Roadmap >> Sprint 6"
        )
        self.assertIsNone(err1)
        assert res_h2_h3 is not None
        self.assertEqual(
            res_h2_h3["canonical_target"],
            "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6",
        )

        res_leaf, err2 = MarkdownSectionPatchApplier.resolve_section_target(
            sections, "sprint 7"
        )
        self.assertIsNone(err2)
        assert res_leaf is not None
        self.assertEqual(
            res_leaf["canonical_target"],
            "MetaClaw Backlog >> 2. Active Roadmap >> Sprint 7",
        )

        sl_pre, err3 = MarkdownSectionPatchApplier.extract_section_slice(
            SAMPLE_DOC, "1. Standing Invariants >> #preamble"
        )
        self.assertIsNone(err3)
        assert sl_pre is not None
        self.assertEqual(
            sl_pre["symbol"], "MetaClaw Backlog >> 1. Standing Invariants >> #preamble"
        )
        self.assertTrue(sl_pre["slice"].startswith("Invariant preamble paragraph.\n"))
        self.assertIn("# Ignored Heading Inside Fence", sl_pre["slice"])

        suffix_patch = "\n".join(
            [
                "@@ replace 1. Standing Invariants >> #preamble",
                "Updated invariant preamble via suffix.",
                "",
                "@@ replace Sprint 6",
                "### Sprint 6",
                "",
                "Updated Sprint 6 via unique leaf selector.",
                "",
                "@@ insert_after 2. Active Roadmap >> Sprint 7",
                "### Sprint 8",
                "",
                "Appended via H2 >> H3 suffix.",
            ]
        )
        patched, p_err = self.applier.apply_patch(SAMPLE_DOC, suffix_patch)
        self.assertIsNone(p_err)
        assert patched is not None
        self.assertIn("Updated invariant preamble via suffix.", patched)
        self.assertIn("Updated Sprint 6 via unique leaf selector.", patched)
        self.assertTrue(patched.endswith("### Sprint 8\n\nAppended via H2 >> H3 suffix.\n"))

    def test_resolve_section_target_paren_prefix(self) -> None:
        paren_doc = (
            "# MetaClaw Sprint Ledger\n\n"
            "## 1. Completed Sprints (2026 Q4)\n\n"
            "### Sprint 2C-R11 (Priority #2 — Pre-Mount Rollback & Quiescence, v1.13.10)\n\n"
            "Original Sprint 2C-R11 summary.\n\n"
            "### Sprint 2E-5 (Emacs Visual Overlays & Lock-Safe APPEND, v1.13.11)\n\n"
            "Draft Sprint 2E-5 scope.\n"
        )
        sl, s_err = MarkdownSectionPatchApplier.extract_section_slice(
            paren_doc, "Sprint 2E-5"
        )
        self.assertIsNone(s_err)
        assert sl is not None
        self.assertIn("Draft Sprint 2E-5 scope.", sl["slice"])

        patch_text = "\n".join(
            [
                "@@ replace 1. Completed Sprints >> Sprint 2E-5",
                "### Sprint 2E-5 (Emacs Visual Overlays & Lock-Safe APPEND, v1.13.11)",
                "",
                "Locked Sprint 2E-5 architecture.",
            ]
        )
        updated, u_err = self.applier.apply_patch(paren_doc, patch_text)
        self.assertIsNone(u_err)
        assert updated is not None
        self.assertIn("Locked Sprint 2E-5 architecture.", updated)

        wrong_paren = (
            "@@ replace Sprint 2E-5 (Wrong Version v9.9.9)\n"
            "### Sprint 2E-5 (Wrong Version v9.9.9)\n\nBody.\n"
        )
        bad_res, bad_err = self.applier.apply_patch(paren_doc, wrong_paren)
        self.assertIsNone(bad_res)
        self.assertIn("not found", bad_err or "")
        self.assertIn("Candidate section paths:", bad_err or "")

    def test_resolve_section_target_delim_prefixes(self) -> None:
        delim_doc = (
            "# Operations Guide\n\n"
            "## 1. Effort Gate: Runtime Verification\n\n"
            "Gate intro.\n\n"
            "### Step 1, Outline Cap, and Hygiene\n\n"
            "Old Step 1.\n\n"
            "## v1.13.20 - 2026-12-05\n\n"
            "### P0-SAFE-COMP - Non-Destructive Append\n\n"
            "Old P0 body.\n\n"
            "### Track A \u2013 Direct Fix\n\n"
            "Old Track A.\n\n"
            "### Track B \u2014 Escalate\n\n"
            "Old Track B.\n"
        )
        for query, expected_sub in (
            ("1. Effort Gate >> #preamble", "Gate intro."),
            ("Step 1", "Old Step 1."),
            ("Step 1, Outline Cap", "Old Step 1."),
            ("v1.13.20 >> P0-SAFE-COMP", "Old P0 body."),
            ("Track A", "Old Track A."),
            ("Track B", "Old Track B."),
        ):
            sl, err = MarkdownSectionPatchApplier.extract_section_slice(delim_doc, query)
            self.assertIsNone(err, msg=f"Unexpected error on {query!r}: {err}")
            assert sl is not None
            self.assertIn(expected_sub, sl["slice"])

        patch_txt = "\n".join(
            [
                "@@ replace 1. Effort Gate >> Step 1",
                "### Step 1, Outline Cap, and Hygiene",
                "",
                "Updated Step 1 via colon and comma prefixes.",
                "",
                "@@ replace v1.13.20 >> P0-SAFE-COMP",
                "### P0-SAFE-COMP - Non-Destructive Append",
                "",
                "Updated P0 body via dash prefixes.",
            ]
        )
        patched, p_err = self.applier.apply_patch(delim_doc, patch_txt)
        self.assertIsNone(p_err)
        assert patched is not None
        self.assertIn("Updated Step 1 via colon and comma prefixes.", patched)
        self.assertIn("Updated P0 body via dash prefixes.", patched)

        zero_sl, zero_err = MarkdownSectionPatchApplier.extract_section_slice(
            delim_doc, "1. Effort Gate: Nonexistent Subtitle"
        )
        self.assertIsNone(zero_sl)
        self.assertIn("not found", zero_err or "")
        self.assertIn("Candidate section paths:", zero_err or "")

        ambig_delim_doc = (
            "# Root\n\n"
            "## Gate: Alpha\n\nA.\n\n"
            "## Gate: Beta\n\nB.\n\n"
            "## Item, One\n\n1.\n\n"
            "## Item, Two\n\n2.\n\n"
            "## Step 1 - Init\n\nI.\n\n"
            "## Step 1 - Run\n\nR.\n"
        )
        for ambig_q in ("Gate", "Item", "Step 1"):
            a_sl, a_err = MarkdownSectionPatchApplier.extract_section_slice(
                ambig_delim_doc, ambig_q
            )
            self.assertIsNone(a_sl)
            self.assertIn(f"Ambiguous Markdown section '{ambig_q}'", a_err or "")

    def test_resolve_section_target_ambiguous_422(self) -> None:
        ambig_doc = (
            "# Root Spec\n\n"
            "## Alpha Subsystem\n\n"
            "### Notes\n\nAlpha notes.\n\n"
            "### Phase 1 (Frontend)\n\nFE.\n\n"
            "## Beta Subsystem\n\n"
            "### Notes\n\nBeta notes.\n\n"
            "### Phase 1 (Backend)\n\nBE.\n"
        )
        sl_dup, dup_err = MarkdownSectionPatchApplier.extract_section_slice(
            ambig_doc, "Notes"
        )
        self.assertIsNone(sl_dup)
        self.assertIn("Ambiguous Markdown section 'Notes'", dup_err or "")
        self.assertIn("Root Spec >> Alpha Subsystem >> Notes", dup_err or "")
        self.assertIn("Root Spec >> Beta Subsystem >> Notes", dup_err or "")

        p_ambig, p_err = self.applier.apply_patch(
            ambig_doc, "@@ replace Phase 1\n### Phase 1 (Frontend)\n\nUpdated.\n"
        )
        self.assertIsNone(p_ambig)
        self.assertIn("Ambiguous Markdown section 'Phase 1'", p_err or "")
        self.assertIn("Phase 1 (Frontend)", p_err or "")
        self.assertIn("Phase 1 (Backend)", p_err or "")

        ok_disambig, ok_err = self.applier.apply_patch(
            ambig_doc, "@@ replace Beta Subsystem >> Notes\n### Notes\n\nUpdated Beta.\n"
        )
        self.assertIsNone(ok_err)
        self.assertIn("Updated Beta.", ok_disambig or "")

    def test_apply_patch_suffix_non_overlap(self) -> None:
        anc_overlap = (
            "@@ replace 2. Active Roadmap\n"
            "## 2. Active Roadmap\n\nReplaced parent.\n\n"
            "@@ replace Sprint 6\n"
            "### Sprint 6\n\nChild via leaf.\n"
        )
        r1, e1 = self.applier.apply_patch(SAMPLE_DOC, anc_overlap)
        self.assertIsNone(r1)
        self.assertIn("overlapping Markdown targets", e1 or "")

        dup_resolved = (
            "@@ replace MetaClaw Backlog >> 2. Active Roadmap >> Sprint 6\n"
            "### Sprint 6\n\nFirst.\n\n"
            "@@ replace Sprint 6\n"
            "### Sprint 6\n\nSecond.\n"
        )
        r2, e2 = self.applier.apply_patch(SAMPLE_DOC, dup_resolved)
        self.assertIsNone(r2)
        self.assertIn("duplicate", e2 or "")

    def test_oo_granularity_verifier_bounds(self) -> None:
        src_path = Path(inspect.getsourcefile(MarkdownSectionPatchApplier) or "").resolve()
        verifier = OoGranularityVerifier(src_path.parents[5])
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
