"""Unit tests for mxy.tasks.AtomicFileStager."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.AtomicFileStager import AtomicFileStager  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestAtomicFileStager(unittest.TestCase):
    """Verify multi-part staging, inspect_pending_parts, and idempotent PART=k/N receipts."""

    def test_two_part_assembly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            stager = AtomicFileStager(paths)
            target = root / "tasks" / "bin" / "app.py"

            with contextlib.redirect_stdout(io.StringIO()):
                w1, _, err1 = stager.stage_or_assemble_parts(
                    [("tasks/bin/app.py", target, 1, 2, "def add(a, b):\n")], "turn1"
                )
            self.assertIsNone(err1)
            self.assertEqual(w1, 0)
            self.assertFalse(target.exists())

            with contextlib.redirect_stdout(io.StringIO()):
                w2, rels, err2 = stager.stage_or_assemble_parts(
                    [("tasks/bin/app.py", target, 2, 2, "    return a + b\n")], "turn2"
                )
            self.assertIsNone(err2)
            self.assertEqual(w2, 1)
            self.assertEqual(rels, ["tasks/bin/app.py"])
            self.assertIn("return a + b", target.read_text(encoding="utf-8"))

    def test_inspect_pending_parts_and_idempotent_retry_written_rels(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            stager = AtomicFileStager(paths)
            target = root / "tasks" / "bin" / "calc.py"

            part1 = [("tasks/bin/calc.py", target, 1, 3, "def mul(a, b):\n")]
            with contextlib.redirect_stdout(io.StringIO()):
                stager.stage_or_assemble_parts(part1, "t1")

            pend1 = stager.inspect_pending_parts(part1)
            self.assertEqual(len(pend1), 1)
            self.assertEqual(pend1[0]["rel_path"], "tasks/bin/calc.py")
            self.assertEqual(pend1[0]["received_part"], 1)
            self.assertEqual(pend1[0]["received_parts"], [1])
            self.assertEqual(pend1[0]["total_parts"], 3)
            self.assertEqual(pend1[0]["next_part"], 2)
            self.assertEqual(pend1[0]["missing_parts"], [2, 3])
            self.assertEqual(stager.inspect_pending_parts(None), pend1)

            part2 = [("tasks/bin/calc.py", target, 2, 3, "    prod = a * b\n")]
            with contextlib.redirect_stdout(io.StringIO()):
                stager.stage_or_assemble_parts(part2, "t2")
            pend2 = stager.inspect_pending_parts(part2)
            self.assertEqual(pend2[0]["received_part"], 2)
            self.assertEqual(pend2[0]["received_parts"], [1, 2])
            self.assertEqual(pend2[0]["next_part"], 3)
            self.assertEqual(pend2[0]["missing_parts"], [3])

            part3 = [("tasks/bin/calc.py", target, 3, 3, "    return prod\n")]
            with contextlib.redirect_stdout(io.StringIO()):
                w3, rels3, err3 = stager.stage_or_assemble_parts(part3, "t3")
            self.assertIsNone(err3)
            self.assertEqual(w3, 1)
            self.assertEqual(rels3, ["tasks/bin/calc.py"])
            self.assertEqual(stager.inspect_pending_parts(part3), [])
            self.assertEqual(stager.inspect_pending_parts(None), [])

            # Re-emitting byte-identical content on a retry turn keeps written_rels populated
            same_body = target.read_text(encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                w_retry, rels_retry = stager.write_files(
                    [("tasks/bin/calc.py", target, same_body)], "retry-turn"
                )
            self.assertEqual(w_retry, 0)
            self.assertEqual(rels_retry, ["tasks/bin/calc.py"])

    def test_idempotent_part_n_of_n_receipt_reingest_mismatch_and_missing_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            stager = AtomicFileStager(paths)
            target = root / "tasks" / "bin" / "worker.py"

            p1 = [("tasks/bin/worker.py", target, 1, 2, "def run_worker(x):\n")]
            p2 = [("tasks/bin/worker.py", target, 2, 2, "    return x + 10\n")]
            with contextlib.redirect_stdout(io.StringIO()):
                stager.stage_or_assemble_parts(p1, "cli-hodo-p1")
                w_done, rels_done, err_done = stager.stage_or_assemble_parts(p2, "cli-hodo-p2")

            self.assertIsNone(err_done)
            self.assertEqual(w_done, 1)
            self.assertEqual(rels_done, ["tasks/bin/worker.py"])
            self.assertEqual(stager.inspect_pending_parts(None), [])

            receipts = stager.load_assembled_receipts()
            self.assertEqual(len(receipts), 1)
            self.assertEqual(receipts[0]["rel_path"], "tasks/bin/worker.py")
            self.assertEqual(receipts[0]["total_parts"], 2)
            self.assertEqual(len(receipts[0]["sha256_12"]), 12)
            self.assertGreater(receipts[0]["timestamp"], 0.0)

            # 1. Re-ingesting matching PART=2/2 alone (e.g. browser retry after CLI hodo) is idempotent
            with contextlib.redirect_stdout(io.StringIO()):
                w_idem, rels_idem, err_idem = stager.stage_or_assemble_parts(p2, "browser-retry")
            self.assertIsNone(err_idem)
            self.assertEqual(w_idem, 0)
            self.assertEqual(rels_idem, ["tasks/bin/worker.py"])
            self.assertEqual(stager.inspect_pending_parts(None), [])
            self.assertEqual(list(paths.partial_files_dir.glob("*.part.json")), [])

            # 2. Re-ingesting PART=2/2 with DIFFERENT chunk content stages normally (awaiting PART=1/2)
            p2_changed = [("tasks/bin/worker.py", target, 2, 2, "    return x + 999\n")]
            with contextlib.redirect_stdout(io.StringIO()):
                w_diff, rels_diff, err_diff = stager.stage_or_assemble_parts(
                    p2_changed, "different-p2"
                )
            self.assertIsNone(err_diff)
            self.assertEqual(w_diff, 0)
            self.assertEqual(rels_diff, [])
            pend_diff = stager.inspect_pending_parts(None)
            self.assertEqual(len(pend_diff), 1)
            self.assertEqual(pend_diff[0]["missing_parts"], [1])

            # Clean up staged partial and verify modified live disk content also blocks receipt match
            for sf in paths.partial_files_dir.glob("*.part.json"):
                sf.unlink()
            target.write_text("def run_worker(x):\n    return x + 42\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                w_disk_mod, rels_disk_mod, _ = stager.stage_or_assemble_parts(p2, "disk-modified")
            self.assertEqual(w_disk_mod, 0)
            self.assertEqual(rels_disk_mod, [])
            for sf in paths.partial_files_dir.glob("*.part.json"):
                sf.unlink()

            # 3. Missing target file on disk does not match receipt and stages normally
            target.unlink()
            with contextlib.redirect_stdout(io.StringIO()):
                w_missing, rels_missing, _ = stager.stage_or_assemble_parts(p2, "target-deleted")
            self.assertEqual(w_missing, 0)
            self.assertEqual(rels_missing, [])
            self.assertEqual(len(stager.inspect_pending_parts(None)), 1)

    def test_assembled_receipts_bounded_to_64_entries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            stager = AtomicFileStager(paths)

            with contextlib.redirect_stdout(io.StringIO()):
                for idx in range(70):
                    rel = f"tasks/bin/mod_{idx:03d}.py"
                    target = root / rel
                    stager.stage_or_assemble_parts(
                        [
                            (rel, target, 1, 2, f"VAL_{idx} = (\n"),
                            (rel, target, 2, 2, f"    {idx}\n)\n"),
                        ],
                        f"batch-{idx}",
                    )

            receipts = stager.load_assembled_receipts()
            self.assertEqual(len(receipts), AtomicFileStager.MAX_ASSEMBLED_RECEIPTS)
            self.assertEqual(receipts[0]["rel_path"], "tasks/bin/mod_006.py")
            self.assertEqual(receipts[-1]["rel_path"], "tasks/bin/mod_069.py")
            self.assertEqual(stager.inspect_pending_parts(None), [])

    def test_session_sharded_partial_files_isolate_concurrent_sessions_and_update_latest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()

            rel = "tasks/bin/shared_target.py"
            target = root / rel
            stager_a = AtomicFileStager(paths, scope_id="gemx:101")
            stager_b = AtomicFileStager(paths, scope_id="openclaw:agent-2")

            with contextlib.redirect_stdout(io.StringIO()):
                stager_a.stage_or_assemble_parts(
                    [(rel, target, 1, 2, "def version() -> str:\n")], "sess-a"
                )
                stager_b.stage_or_assemble_parts(
                    [(rel, target, 1, 2, "def version() -> int:\n")], "sess-b"
                )

            self.assertEqual(len(stager_a.inspect_pending_parts(None)), 1)
            self.assertEqual(len(stager_b.inspect_pending_parts(None)), 1)
            self.assertEqual(paths.resolve_latest_partial_scope(), "openclaw_agent-2")

            # Unscoped stager inspects LATEST active shard automatically
            unscoped = AtomicFileStager(paths)
            self.assertEqual(len(unscoped.inspect_pending_parts(None)), 1)

            # Completing sess-a writes 'a' without touching sess-b's pending PART 1/2
            with contextlib.redirect_stdout(io.StringIO()):
                w_a, rels_a, err_a = stager_a.stage_or_assemble_parts(
                    [(rel, target, 2, 2, "    return 'from_a'\n")], "sess-a"
                )
            self.assertIsNone(err_a)
            self.assertEqual(w_a, 1)
            self.assertEqual(rels_a, [rel])
            self.assertIn("return 'from_a'", target.read_text(encoding="utf-8"))
            self.assertEqual(stager_a.inspect_pending_parts(None), [])
            self.assertEqual(len(stager_b.inspect_pending_parts(None)), 1)
            self.assertEqual(len(unscoped.load_assembled_receipts()), 1)

    def test_stage_parts_scoped_sprint_batch_prune(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()

            rel = "tasks/bin/batched_mod.py"
            target = root / rel
            stager_b1 = AtomicFileStager(
                paths, scope_id="gemx:11", sprint_id="P2.6", batch_id="B1"
            )
            stager_other = AtomicFileStager(
                paths, scope_id="gemx:22", sprint_id="3A", batch_id="B10"
            )
            other_rel = "tasks/bin/parallel_3a.py"
            other_target = root / other_rel

            with contextlib.redirect_stdout(io.StringIO()):
                stager_b1.stage_or_assemble_parts(
                    [(rel, target, 1, 2, "def stale_b1() -> int:\n")], "b1-t1"
                )
                stager_other.stage_or_assemble_parts(
                    [(other_rel, other_target, 1, 2, "def keep_3a() -> int:\n")], "3a-t1"
                )
            self.assertEqual(len(stager_b1.inspect_pending_parts(None)), 1)
            self.assertEqual(len(stager_other.inspect_pending_parts(None)), 1)

            # Starting B2 on gemx:11 auto-prunes gemx:11's orphaned B1 .part.json without touching gemx:22
            stager_b2 = AtomicFileStager(
                paths, scope_id="gemx:11", sprint_id="P2.6", batch_id="B2"
            )
            with contextlib.redirect_stdout(io.StringIO()):
                w_or, rels_or, err_or = stager_b2.stage_or_assemble_parts(
                    [(rel, target, 2, 2, "    return 99\n")], "b2-orphan-p2"
                )
            self.assertIsNone(err_or)
            self.assertEqual(w_or, 0)
            self.assertEqual(rels_or, [])
            self.assertFalse(target.exists())
            self.assertEqual(stager_b1.inspect_pending_parts(None), [])
            self.assertEqual(len(stager_other.inspect_pending_parts(None)), 1)

            # Supplying B2's missing PART=1/2 completes B2 cleanly and records (sprint_id, batch_id) receipt
            with contextlib.redirect_stdout(io.StringIO()):
                w_ok, rels_ok, err_ok = stager_b2.stage_or_assemble_parts(
                    [(rel, target, 1, 2, "def fresh_b2() -> int:\n")], "b2-p1"
                )
            self.assertIsNone(err_ok)
            self.assertEqual(w_ok, 1)
            self.assertEqual(rels_ok, [rel])
            self.assertIn("def fresh_b2()", target.read_text(encoding="utf-8"))
            receipts = stager_b2.load_assembled_receipts()
            self.assertEqual(len(receipts), 1)
            self.assertEqual(receipts[0]["sprint_id"], "P2.6")
            self.assertEqual(receipts[0]["batch_id"], "B2")

            # Restarting PART=1/3 over an existing PART=1/3 in B3 resets stale parts cleanly
            rel3 = "tasks/bin/restart_mod.py"
            target3 = root / rel3
            stager_b3 = AtomicFileStager(
                paths, scope_id="gemx:11", sprint_id="P2.6", batch_id="B3"
            )
            with contextlib.redirect_stdout(io.StringIO()):
                stager_b3.stage_or_assemble_parts([(rel3, target3, 1, 3, "def old_v() -> int:\n")], "b3-p1-a")
                stager_b3.stage_or_assemble_parts([(rel3, target3, 2, 3, "    x = 1\n")], "b3-p2-a")
                w_rst, _, _ = stager_b3.stage_or_assemble_parts(
                    [(rel3, target3, 1, 3, "def new_v() -> int:\n")], "b3-p1-restart"
                )
            self.assertEqual(w_rst, 0)
            self.assertEqual(stager_b3.inspect_pending_parts(None)[0]["missing_parts"], [2, 3])

    def test_write_files_prompts(self) -> None:
        """Skip .bak creation under config/prompts/ while keeping code .bak backups."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "tasks" / "bin").mkdir(parents=True)
            prof_dir = root / "config" / "prompts" / "profiles"
            prof_dir.mkdir(parents=True)
            paths = WorkspacePaths(projects_root=root)
            paths.ensure_dirs()
            stager = AtomicFileStager(paths)

            code_p = root / "tasks" / "bin" / "tool.py"
            code_p.write_text("X = 1\n", encoding="utf-8")
            prompt_p = prof_dir / "local_farm.md"
            prompt_p.write_text("# v1\n", encoding="utf-8")
            stale_bak = prof_dir / "local_farm.md.bak"
            stale_bak.write_text("# stale\n", encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()):
                written, rels = stager.write_files(
                    [
                        ("tasks/bin/tool.py", code_p, "X = 2\n"),
                        ("config/prompts/profiles/local_farm.md", prompt_p, "# v2\n"),
                    ],
                    "test-turn",
                )
            self.assertEqual(written, 2)
            self.assertEqual(
                rels,
                ["tasks/bin/tool.py", "config/prompts/profiles/local_farm.md"],
            )
            self.assertTrue((root / "tasks" / "bin" / "tool.py.bak").is_file())
            self.assertFalse(stale_bak.exists())


if __name__ == "__main__":
    unittest.main()
