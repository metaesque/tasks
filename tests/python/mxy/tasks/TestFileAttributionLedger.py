"""Unit tests for mxy.tasks.FileAttributionLedger."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ANCHOR_ROOT = Path(__file__).resolve().parents[5]
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(ANCHOR_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.FileAttributionLedger import FileAttributionLedger  # noqa: E402
from mxy.tasks.GitignoreHygieneVerifier import GitignoreHygieneVerifier  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestFileAttributionLedger(unittest.TestCase):
    """Verify file attribution persistence, counters, doc guards, and 409 fast-forward."""

    def _make_workspace(self, tmp_dir: str) -> WorkspacePaths:
        root = Path(tmp_dir).resolve()
        for proj in ("tasks", "chatx", "core"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        return WorkspacePaths(projects_root=root, domain_project="tasks")

    def test_record_writes_and_prev_sha256(self) -> None:
        """Verify record_writes persists schema fields and tracks prev_sha256."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            ledger = FileAttributionLedger(
                paths, clock_fn=lambda: "2026-12-14T20:00:00Z"
            )
            mod_p = paths.projects_root / "tasks" / "lib" / "Sample.py"
            mod_p.write_text("X = 1\n", encoding="utf-8")

            first = ledger.record_writes(
                ["tasks/lib/Sample.py"],
                writer_kind=FileAttributionLedger.WRITER_SPRINT_INGEST,
                sprint_id="SPRINT-FIX-UX",
                chat_scope="/app/chat123",
                batch_id="b2",
                turn=3,
            )
            sha1 = FileAttributionLedger.compute_sha256("X = 1\n")
            rec1 = first["tasks/lib/Sample.py"]
            self.assertEqual(rec1["sha256"], sha1)
            self.assertIsNone(rec1["prev_sha256"])
            self.assertEqual(rec1["writer_kind"], "sprint_ingest")
            self.assertEqual(rec1["sprint_id"], "SPRINT-FIX-UX")
            self.assertEqual(rec1["chat_scope"], "/app/chat123")
            self.assertEqual(rec1["batch_id"], "b2")
            self.assertEqual(rec1["turn"], 3)
            self.assertEqual(rec1["updated_at"], "2026-12-14T20:00:00Z")

            mod_p.write_text("X = 2\n", encoding="utf-8")
            second = ledger.record_writes(
                ["tasks/lib/Sample.py"],
                writer_kind=FileAttributionLedger.WRITER_SPRINT_INGEST,
                sprint_id="SPRINT-FIX-UX",
                chat_scope="/app/chat123",
                batch_id="b3",
                turn=4,
            )
            sha2 = FileAttributionLedger.compute_sha256("X = 2\n")
            self.assertEqual(second["tasks/lib/Sample.py"]["sha256"], sha2)
            self.assertEqual(second["tasks/lib/Sample.py"]["prev_sha256"], sha1)
            self.assertTrue(ledger.ledger_path.is_file())

    def test_monotonic_ingest_and_test_counters(self) -> None:
        """Verify ingest_seq and test_run_id advance monotonically across instances."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            led_a = FileAttributionLedger(paths)
            self.assertEqual(led_a.next_ingest_seq(), 1)
            self.assertEqual(led_a.next_ingest_seq(), 2)
            t_id1, ing_at_t1 = led_a.next_test_run_id()
            self.assertEqual((t_id1, ing_at_t1), (1, 2))

            led_b = FileAttributionLedger(paths)
            self.assertEqual(led_b.next_ingest_seq(), 3)
            t_id2, ing_at_t2 = led_b.next_test_run_id()
            self.assertEqual((t_id2, ing_at_t2), (2, 3))

    def test_is_generated_doc_and_filter_blocks(self) -> None:
        """Verify generated CLI/INTERFACE/INVENTORY detection and gitignore rules."""
        for gen_path in (
            "WORKSPACE_CLI.md",
            "WORKSPACE_INTERFACE.md",
            "WORKSPACE_INVENTORY.md",
            "tasks/docs/CLI.md",
            "chatx/docs/INTERFACE.md",
            "core/docs/INVENTORY.md",
        ):
            self.assertTrue(
                FileAttributionLedger.is_generated_doc_path(gen_path), gen_path
            )
        for human_path in (
            "AGENTS.md",
            "tasks/docs/AGENTS.md",
            "tasks/docs/CHANGELOG.md",
            "chatx/docs/DECISIONS.md",
            "core/docs/DESIGN.md",
            "tasks/lib/python/mxy/tasks/InterfaceGenerator.py",
        ):
            self.assertFalse(
                FileAttributionLedger.is_generated_doc_path(human_path), human_path
            )

        blocks = {
            "FILE": [
                ("tasks/docs/INTERFACE.md", Path("/tmp/a"), "# bad"),
                ("tasks/lib/Ok.py", Path("/tmp/b"), "X = 1\n"),
            ],
            "PATCH": [("WORKSPACE_CLI.md", Path("/tmp/c"), "@@ replace H1\nx")],
            "APPEND": [("tasks/docs/CHANGELOG.md", Path("/tmp/d"), "- ok\n")],
        }
        stripped = FileAttributionLedger.filter_generated_doc_blocks(
            blocks, strip_in_place=True
        )
        self.assertEqual(stripped, ["tasks/docs/INTERFACE.md", "WORKSPACE_CLI.md"])
        self.assertEqual(len(blocks["FILE"]), 1)
        self.assertEqual(blocks["FILE"][0][0], "tasks/lib/Ok.py")
        self.assertEqual(blocks["PATCH"], [])
        self.assertEqual(len(blocks["APPEND"]), 1)

        verifier = GitignoreHygieneVerifier(ANCHOR_ROOT)
        ignored = verifier.check_ignored_paths(
            [
                "tasks/data/file_attributions.json",
                "tasks/data/operator_runbook.json",
                "tasks/data/OPERATOR_RUNBOOK.md",
                "tasks/data/LAST_SPRINT_ACTIONS.md",
            ]
        )
        self.assertEqual(len(ignored), 4)

    def test_fast_forward_digests_and_provenance(self) -> None:
        """Verify baseline fast-forward for safe writers and 409 provenance strings."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            ledger = FileAttributionLedger(
                paths, clock_fn=lambda: "2026-12-14T20:15:00Z"
            )
            idx_p = paths.projects_root / "tasks" / "docs" / "INTERFACE.md"
            vend_p = paths.projects_root / "chatx" / "lib" / "Vendored.js"
            same_p = paths.projects_root / "tasks" / "lib" / "Shared.py"
            other_p = paths.projects_root / "tasks" / "lib" / "Foreign.py"
            for fp in (idx_p, vend_p, same_p, other_p):
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text("v1\n", encoding="utf-8")

            old_sha = FileAttributionLedger.compute_sha256("v1\n")
            base_hashes = {
                "tasks/docs/INTERFACE.md": old_sha[:12],
                "chatx/lib/Vendored.js": old_sha[:12],
                "tasks/lib/Shared.py": old_sha[:12],
                "tasks/lib/Foreign.py": old_sha[:12],
            }

            idx_p.write_text("v2-indexer\n", encoding="utf-8")
            ledger.record_writes(["tasks/docs/INTERFACE.md"], writer_kind="auto_indexer")
            vend_p.write_text("v2-vendor\n", encoding="utf-8")
            ledger.record_writes(["chatx/lib/Vendored.js"], writer_kind="sync_vendor")
            same_p.write_text("v2-same-sprint\n", encoding="utf-8")
            ledger.record_writes(
                ["tasks/lib/Shared.py"],
                writer_kind="sprint_ingest",
                sprint_id="SP-1",
                batch_id="b1",
                turn=2,
            )
            other_p.write_text("v2-other-sprint\n", encoding="utf-8")
            ledger.record_writes(
                ["tasks/lib/Foreign.py"],
                writer_kind="sprint_ingest",
                sprint_id="SP-OTHER",
                chat_scope="/app/other99",
                batch_id="b9",
                turn=7,
            )

            ff_map, ff_rels = ledger.fast_forward_digests(
                base_hashes, sprint_id="SP-1", preserve_prefix_len=True
            )
            self.assertEqual(
                set(ff_rels),
                {"tasks/docs/INTERFACE.md", "chatx/lib/Vendored.js", "tasks/lib/Shared.py"},
            )
            self.assertEqual(len(ff_map["chatx/lib/Vendored.js"] or ""), 12)
            self.assertEqual(ff_map["tasks/lib/Foreign.py"], old_sha[:12])

            enriched = ledger.enrich_conflicts(
                [
                    {
                        "rel_path": "tasks/lib/Foreign.py",
                        "expected_sha12": old_sha[:12],
                        "message": "Base hash mismatch on Foreign.py",
                    }
                ]
            )
            prov = enriched[0]["writer_provenance"]
            self.assertTrue("writer=sprint_ingest" in prov, prov)
            self.assertTrue("sprint=SP-OTHER" in prov, prov)
            self.assertTrue("batch=b9" in prov, prov)
            self.assertTrue("scope=/app/other99" in prov, prov)
            self.assertTrue("turn=7" in prov, prov)

    def test_can_fast_forward_sync_prompts(self) -> None:
        """Verify WRITER_SYNC_PROMPTS fast-forwards compiled prompt catalogs."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            ledger = FileAttributionLedger(
                paths, clock_fn=lambda: "2026-12-15T16:30:00Z"
            )
            cat_rel = "chatx/data/prompts_catalog.json"
            cat_p = paths.projects_root / cat_rel
            cat_p.write_text('{"schema_version": 1}\n', encoding="utf-8")
            old_sha = FileAttributionLedger.compute_sha256('{"schema_version": 1}\n')

            cat_p.write_text('{"schema_version": 1, "prompts": {}}\n', encoding="utf-8")
            new_sha = FileAttributionLedger.compute_sha256(
                '{"schema_version": 1, "prompts": {}}\n'
            )
            ledger.record_writes(
                [cat_rel], writer_kind=FileAttributionLedger.WRITER_SYNC_PROMPTS
            )

            ok_ff, attr = ledger.can_fast_forward_digest(
                cat_rel, disk_sha=new_sha, active_sprint_id="PROMPT-DRY-IMPL"
            )
            self.assertTrue(ok_ff)
            assert attr is not None
            self.assertEqual(attr["writer_kind"], "sync_prompts")

            ff_map, ff_rels = ledger.fast_forward_digests(
                {cat_rel: old_sha[:12]},
                sprint_id="PROMPT-DRY-IMPL",
                preserve_prefix_len=True,
            )
            self.assertEqual(ff_rels, [cat_rel])
            self.assertEqual(ff_map[cat_rel], new_sha[:12])

    def test_can_fast_forward_digest_semver(self) -> None:
        """Verify WRITER_SEMVER_AUTOBUMP fast-forwards bumped version targets."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            ledger = FileAttributionLedger(
                paths, clock_fn=lambda: "2026-12-22T23:50:00Z"
            )
            proj_rel = "tasks/project.json"
            proj_p = paths.projects_root / proj_rel
            proj_p.write_text('{"version": "1.13.49"}\n', encoding="utf-8")
            old_sha = FileAttributionLedger.compute_sha256(
                '{"version": "1.13.49"}\n'
            )

            proj_p.write_text('{"version": "1.13.50"}\n', encoding="utf-8")
            new_sha = FileAttributionLedger.compute_sha256(
                '{"version": "1.13.50"}\n'
            )
            ledger.record_writes(
                [proj_rel],
                writer_kind=FileAttributionLedger.WRITER_SEMVER_AUTOBUMP,
                sprint_id="PROJ-SEMVER-1",
            )

            ok_ff, attr = ledger.can_fast_forward_digest(
                proj_rel, disk_sha=new_sha, active_sprint_id="OTHER-SPRINT"
            )
            self.assertTrue(ok_ff)
            assert attr is not None
            self.assertEqual(attr["writer_kind"], "semver_autobump")

            ff_map, ff_rels = ledger.fast_forward_digests(
                {proj_rel: old_sha[:12]},
                sprint_id="OTHER-SPRINT",
                preserve_prefix_len=True,
            )
            self.assertEqual(ff_rels, [proj_rel])
            self.assertEqual(ff_map[proj_rel], new_sha[:12])

    def test_list_sprint_paths(self) -> None:
        """Verify list_sprint_paths returns only paths currently owned by sprint."""
        with tempfile.TemporaryDirectory() as td:
            paths = self._make_workspace(td)
            ledger = FileAttributionLedger(
                paths, clock_fn=lambda: "2026-12-18T17:00:00Z"
            )
            p1 = paths.projects_root / "tasks" / "lib" / "Alpha.py"
            p2 = paths.projects_root / "tasks" / "lib" / "Beta.py"
            p3 = paths.projects_root / "tasks" / "lib" / "Gamma.py"
            for fp in (p1, p2, p3):
                fp.write_text("X = 1\n", encoding="utf-8")

            ledger.record_writes(
                ["tasks/lib/Beta.py", "tasks/lib/Alpha.py"],
                sprint_id="SP-ONE",
                batch_id="B1",
            )
            ledger.record_writes(
                ["tasks/lib/Gamma.py", "tasks/lib/Beta.py"],
                sprint_id="SP-TWO",
                batch_id="B1",
            )
            self.assertEqual(ledger.list_sprint_paths("SP-ONE"), ["tasks/lib/Alpha.py"])
            self.assertEqual(
                ledger.list_sprint_paths("SP-TWO"),
                ["tasks/lib/Beta.py", "tasks/lib/Gamma.py"],
            )
            self.assertEqual(ledger.list_sprint_paths(""), [])


if __name__ == "__main__":
    unittest.main()
