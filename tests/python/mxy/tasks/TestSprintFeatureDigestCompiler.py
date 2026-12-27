"""Unit tests for SprintFeatureDigestCompiler."""

from __future__ import annotations

import argparse
from datetime import date
import io
import json
import tempfile
import unittest
from pathlib import Path

from mxy import tasks  # SprintFeatureDigestCompiler, SprintStateLedger, WorkspacePaths

SAMPLE_CLI_MD = """# MetaClaw Workspace CLI & Make Reference

## 1. Installed CLI Wrappers (env/bin/metaxy & bin/)

- **sprint:** default: tasks/bin/chatx_sprint.py
- **wmc:** subcommands: sprint=tasks/bin/chatx_sprint.py, test=tasks/bin/run_tests.py

## 2. Workspace Root & Shared Make Targets

- **make verify**
- **Per-Project Shared (.Makefile.inherit):** make -C PROJECT {help, test, build}

## Project: todo (tasks/docs/CLI.md)

- **Project Make Targets:** status, sprint-digest, net-doctor

### tasks/bin/chatx_sprint.py

- **Summary:** Zero-CWD CLI for SprintStateLedger.
- **Invoke:** python3 tasks/bin/chatx_sprint.py
- **Subcommands:** list, status, digest
- **Flags:** --days N, --since YYYY-MM-DD, -n, --write

### tasks/bin/run_tests.py

- **Summary:** Zero-CWD parallel unit test runner.
- **Invoke:** python3 tasks/bin/run_tests.py
- **Flags:** --affected REL_PATH, --slowest N
"""

SAMPLE_CHANGELOG = """# todo Changelog

## Sprint TEST-BATCH-FAST - 2026-12-22

- **CLI --affected and --slowest N Reporting (run_tests.py):** Added
  run_tests.py --affected filtering and ranked timing reports.

## v1.13.49 - 2026-12-19 (Sprint AUTO-ARCHIVE)

- **O(1) Archived-Turn Lookup:** Enriched /archive-chat with archived_turns.
"""


def _writeLedger(sprints_dir: Path, payload: dict) -> None:
    """Write a sprint ledger JSON fixture to sprints_dir."""
    sprints_dir.mkdir(parents=True, exist_ok=True)
    sid = payload["sprint_id"]
    (sprints_dir / f"{sid}.json").write_text(json.dumps(payload, indent=2), "utf-8")


class TestSprintFeatureDigestCompiler(unittest.TestCase):
    """Tests sprint ledger scanning, changelog matching, rendering, and CLI."""

    def _seedWorkspace(self, root: Path) -> tasks.WorkspacePaths:
        """Create a minimal workspace fixture with ledgers, changelog, and CLI."""
        (root / "WORKSPACE_CLI.md").write_text(SAMPLE_CLI_MD, "utf-8")
        cl_dir = root / "tasks" / "docs"
        cl_dir.mkdir(parents=True, exist_ok=True)
        (cl_dir / "CHANGELOG.md").write_text(SAMPLE_CHANGELOG, "utf-8")
        paths = tasks.WorkspacePaths(projects_root=root, domain_project="tasks")
        _writeLedger(paths.sprints_dir, {
            "sprint_id": "TEST-BATCH-FAST",
            "status": "COMPLETED",
            "title": "Parallel test shards and --affected CLI",
            "target_projects": ["tasks"],
            "completed_at": "2026-12-22T20:25:00Z",
            "updated_at": "2026-12-22T20:25:00Z",
            "updated_epoch": 1766435100.0,
            "batches": [
                {
                    "id": "b1",
                    "title": "Add affected test planner",
                    "status": "DONE",
                    "expected_files": ["tasks/bin/run_tests.py"],
                }
            ],
            "manual_actions": [],
        })
        _writeLedger(paths.sprints_dir, {
            "sprint_id": "OLD-SPRINT",
            "status": "COMPLETED",
            "title": "Legacy sprint outside 7-day window",
            "target_projects": ["qs"],
            "completed_at": "2026-12-10T12:00:00Z",
            "updated_at": "2026-12-10T12:00:00Z",
            "updated_epoch": 1765368000.0,
            "batches": [{"id": "b1", "title": "Old batch", "status": "DONE"}],
            "manual_actions": [{"command": "qs --help"}],
        })
        _writeLedger(paths.sprints_dir, {
            "sprint_id": "IN-FLIGHT",
            "status": "RUNNING",
            "title": "Incomplete sprint must be excluded",
            "target_projects": ["tasks"],
            "updated_at": "2026-12-24T08:00:00Z",
            "updated_epoch": 1766563200.0,
            "batches": [],
        })
        return paths

    def test_sanitizeText_backticks(self) -> None:
        """Removes backticks and collapses whitespace cleanly."""
        bt = chr(96)
        raw = f"Run  {bt}sprint digest{bt}\nnow"
        self.assertEqual(
            tasks.SprintFeatureDigestCompiler.sanitizeText(raw),
            "Run sprint digest now",
        )

    def test_parseChangelog_sections(self) -> None:
        """Extracts sprint IDs, dates, and bold bullets from CHANGELOG.md."""
        secs = tasks.SprintFeatureDigestCompiler.parseChangelog(
            SAMPLE_CHANGELOG, project="todo"
        )
        self.assertEqual(len(secs), 2)
        self.assertIn("TEST-BATCH-FAST", secs[0]["sprint_ids"])
        self.assertEqual(secs[0]["date"], "2026-12-22")
        self.assertIn("AUTO-ARCHIVE", secs[1]["sprint_ids"])

    def test_compileDigest_days(self) -> None:
        """Defaults to 7-day rolling window and skips RUNNING or old ledgers."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._seedWorkspace(root)
            comp = tasks.SprintFeatureDigestCompiler(
                paths, today_fn=lambda: date(2026, 12, 24)
            )
            digest = comp.compileDigest()
            self.assertEqual(digest["sprint_count"], 1)
            entry = digest["sprints"][0]
            self.assertEqual(entry["sprint_id"], "TEST-BATCH-FAST")
            self.assertTrue(entry["changelog_matched"])
            self.assertIn("wmc test --affected", entry["commands"])

    def test_compileDigest_filters(self) -> None:
        """Honors --since, --limit, and --project filters with batch fallback."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._seedWorkspace(root)
            comp = tasks.SprintFeatureDigestCompiler(
                paths, today_fn=lambda: date(2026, 12, 24)
            )
            all_two = comp.compileDigest(since="2026-12-01")
            self.assertEqual(all_two["sprint_count"], 2)
            only_qs = comp.compileDigest(since="2026-12-01", projects=["qs"])
            self.assertEqual(only_qs["sprint_count"], 1)
            self.assertEqual(only_qs["sprints"][0]["features"], ["Old batch"])
            self.assertIn("qs --help", only_qs["sprints"][0]["commands"])
            capped = comp.compileDigest(limit=1)
            self.assertEqual(capped["sprint_count"], 1)
            self.assertEqual(capped["sprints"][0]["sprint_id"], "TEST-BATCH-FAST")

    def test_renderMarkdown_width(self) -> None:
        """Guarantees <=80-column lines and zero backticks in rendered output."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._seedWorkspace(root)
            bt = chr(96)
            _writeLedger(paths.sprints_dir, {
                "sprint_id": "LONG-LINE-TEST",
                "status": "COMPLETED",
                "title": f"Feature with {bt}backticks{bt} and " + "longword " * 14,
                "target_projects": ["tasks"],
                "completed_at": "2026-12-23T15:00:00Z",
                "updated_at": "2026-12-23T15:00:00Z",
                "updated_epoch": 1766502000.0,
                "batches": [{"id": "b1", "title": "Detail " * 20, "status": "DONE"}],
                "manual_actions": [{"command": f"{bt}make -C todo sprint-digest{bt}"}],
            })
            comp = tasks.SprintFeatureDigestCompiler(
                paths, today_fn=lambda: date(2026, 12, 24)
            )
            md = comp.renderMarkdown(comp.compileDigest(days=7))
            self.assertNotIn(bt, md)
            for line in md.splitlines():
                self.assertLessEqual(len(line), 80, f"Line > 80 cols: {line!r}")
            self.assertTrue(
                "make -C todo sprint-digest" in md,
                f"Missing command in {len(md)}B (head={md[:120]!r})",
            )

    def test_writeDigest_atomic(self) -> None:
        """Writes default RECENT_FEATURES.md and custom output paths atomically."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._seedWorkspace(root)
            comp = tasks.SprintFeatureDigestCompiler(
                paths, today_fn=lambda: date(2026, 12, 24)
            )
            default_out = comp.writeDigest("# Recent Workspace Features\n")
            self.assertEqual(default_out, (root / "tasks" / "data" / "RECENT_FEATURES.md").resolve())
            self.assertTrue(default_out.is_file())
            custom_out = comp.writeDigest("# Custom\n", output_path=root / "out" / "digest.md")
            self.assertEqual(custom_out.read_text("utf-8"), "# Custom\n")

    def test_flow_cliSubcommand(self) -> None:
        """Registers digest subcommand and handles --write, --json, and bad dates."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._seedWorkspace(root)
            store = tasks.SprintStateLedger(paths)
            shared = argparse.ArgumentParser(add_help=False)
            shared.add_argument("--json", dest="json_output", action="store_true", default=False)
            parser = argparse.ArgumentParser(prog="chatx_sprint.py", parents=[shared])
            sub = parser.add_subparsers(dest="command")
            tasks.SprintFeatureDigestCompiler.registerSubcommand(sub, shared)

            ns = parser.parse_args(["digest", "--days", "7", "--write", "--json"])
            out, err = io.StringIO(), io.StringIO()
            rc = tasks.SprintFeatureDigestCompiler.runCliCommand(
                ns, store, True, out, err, today_fn=lambda: date(2026, 12, 24)
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["sprint_count"], 1)
            self.assertTrue(Path(payload["output_path"]).is_file())

            bad_ns = parser.parse_args(["digest", "--since", "2026-12-24", "--until", "2026-12-20"])
            out2, err2 = io.StringIO(), io.StringIO()
            rc2 = tasks.SprintFeatureDigestCompiler.runCliCommand(
                bad_ns, store, False, out2, err2, today_fn=lambda: date(2026, 12, 24)
            )
            self.assertEqual(rc2, 1)
            self.assertIn("cannot be after", err2.getvalue())

    def test_flow_gemxSprintCli(self) -> None:
        """Verifies gemx_sprint.main digest dispatch and RECENT_FEATURES.md output."""
        import importlib.util

        cli_path = Path(__file__).resolve().parents[4] / "bin" / "chatx_sprint.py"
        spec = importlib.util.spec_from_file_location("gemx_sprint_digest_test", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._seedWorkspace(root)
            out, err = io.StringIO(), io.StringIO()
            rc = mod.main(
                ["--projects-root", str(root), "digest", "--since", "2026-12-01", "--write"],
                stdout=out,
                stderr=err,
            )
            self.assertEqual(rc, 0)
            rendered = out.getvalue()
            self.assertNotIn(chr(96), rendered)
            for line in rendered.splitlines():
                self.assertLessEqual(len(line), 80, f"Line > 80 cols: {line!r}")
            self.assertTrue(
                "TEST-BATCH-FAST" in rendered,
                f"Missing sprint in {len(rendered)}B (head={rendered[:120]!r})",
            )
            self.assertTrue((root / "tasks" / "data" / "RECENT_FEATURES.md").is_file())


if __name__ == "__main__":
    unittest.main()
