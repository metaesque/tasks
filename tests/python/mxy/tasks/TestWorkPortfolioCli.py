"""Unit tests for mxy.tasks.WorkPortfolioCli and tasks/bin/mxy_work.py."""

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkPortfolioCli import WorkPortfolioCli  # noqa: E402

SAMPLE_BACKLOG = """# Portfolio Backlog

### Sprint W-CORE: Core Refactor
- Status: ready
- Priority: P0
- Target Projects: core

Core work prose.

### Sprint W-QS: QS Cleanup
- Status: ready
- Priority: P1
- Target Projects: qs

QS work prose.

### Work Item W-MAIL: Mail Follow-up
- Status: ready
- Priority: P1
- Target Projects: mail
- After: W-CORE

Blocked until W-CORE finishes.
"""


class TestWorkPortfolioCli(unittest.TestCase):
    """Verifies split, index, next, and reconcile CLI subcommands."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "config" / "local").mkdir(parents=True, exist_ok=True)
        self.backlog = self.root / "config" / "local" / "WORK_BACKLOG.md"
        self.backlog.write_text(SAMPLE_BACKLOG, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_buildParser(self) -> None:
        """Parse split, index, next, and reconcile flags with defaults."""
        parser = WorkPortfolioCli.buildParser()
        s_args = parser.parse_args(["split", "--commit", "--force", "--json"])
        self.assertEqual(s_args.subcommand, "split")
        self.assertTrue(s_args.commit)
        self.assertTrue(s_args.force)
        self.assertTrue(s_args.json)

        n_args = parser.parse_args(["next", "--slots", "3", "--exclude", "A,B"])
        self.assertEqual(n_args.subcommand, "next")
        self.assertEqual(n_args.slots, 3)
        self.assertEqual(n_args.exclude, ["A,B"])

        r_args = parser.parse_args(
            ["reconcile", "--commit", "--complete", "ID-1", "ID-2", "--complete", "ID-3,ID-4", "--json"]
        )
        self.assertEqual(r_args.subcommand, "reconcile")
        self.assertTrue(r_args.commit)
        self.assertTrue(r_args.json)
        self.assertEqual(
            WorkPortfolioCli._parseCompleteIds(r_args.complete),
            ["ID-1", "ID-2", "ID-3", "ID-4"],
        )

    def test_runCli_split(self) -> None:
        """Execute split in dry-run, stage, and commit modes via runCli."""
        out_dry = io.StringIO()
        rc_dry = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--dry-run", "--json"],
            stdout=out_dry,
        )
        self.assertEqual(rc_dry, 0)
        dry_data = json.loads(out_dry.getvalue())
        self.assertEqual(dry_data["mode"], "dry-run")
        self.assertEqual(dry_data["counts"]["create"], 3)
        self.assertEqual(dry_data["written"], [])

        out_commit = io.StringIO()
        rc_commit = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=out_commit,
        )
        self.assertEqual(rc_commit, 0)
        self.assertTrue("Work backlog split (commit)" in out_commit.getvalue())
        self.assertTrue(
            (self.root / "config" / "local" / "work" / "active" / "core" / "W-CORE.md").is_file()
        )

    def test_runCli_index(self) -> None:
        """Compile WORK_INDEX.md to disk and preview via --stdout."""
        WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=io.StringIO(),
        )
        out_std = io.StringIO()
        rc_std = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "index", "--stdout"],
            stdout=out_std,
        )
        self.assertEqual(rc_std, 0)
        self.assertTrue("# Work Portfolio Index" in out_std.getvalue())
        index_p = self.root / "config" / "local" / "work" / "WORK_INDEX.md"
        self.assertFalse(index_p.exists())

        out_write = io.StringIO()
        rc_write = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "index", "--json"],
            stdout=out_write,
        )
        self.assertEqual(rc_write, 0)
        data = json.loads(out_write.getvalue())
        self.assertTrue(data["written"])
        self.assertTrue(index_p.is_file())

    def test_runCli_next(self) -> None:
        """Solve top disjoint wave and honor --exclude overrides."""
        WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=io.StringIO(),
        )
        out_next = io.StringIO()
        rc_next = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "next", "--slots", "4", "--json"],
            stdout=out_next,
        )
        self.assertEqual(rc_next, 0)
        wave = json.loads(out_next.getvalue())
        self.assertEqual(
            [c["id"] for c in wave["selected"]], ["W-CORE", "W-QS"]
        )

        out_excl = io.StringIO()
        rc_excl = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "next",
                "--exclude",
                "W-CORE",
            ],
            stdout=out_excl,
        )
        self.assertEqual(rc_excl, 0)
        self.assertTrue("W-QS" in out_excl.getvalue())
        self.assertFalse("1. W-CORE" in out_excl.getvalue())

    def test_runCli_reconcile(self) -> None:
        """Preview and commit completed cards via ledger and --complete flags."""
        WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=io.StringIO(),
        )
        sprints_dir = self.root / "tasks" / "data" / "sprints"
        sprints_dir.mkdir(parents=True, exist_ok=True)
        (sprints_dir / "W-CORE.json").write_text(
            json.dumps(
                {
                    "sprint_id": "W-CORE",
                    "status": "COMPLETED",
                    "completed_at": "2026-12-28T00:00:00Z",
                }
            ),
            encoding="utf-8",
        )

        out_dry = io.StringIO()
        rc_dry = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "reconcile",
                "--dry-run",
                "--complete",
                "W-QS",
                "--json",
            ],
            stdout=out_dry,
        )
        self.assertEqual(rc_dry, 0)
        dry_data = json.loads(out_dry.getvalue())
        self.assertEqual(dry_data["mode"], "dry-run")
        self.assertEqual(dry_data["matched_count"], 2)
        self.assertEqual(dry_data["moved_count"], 0)

        out_commit = io.StringIO()
        rc_commit = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "reconcile",
                "--commit",
                "--complete",
                "W-QS",
            ],
            stdout=out_commit,
        )
        self.assertEqual(rc_commit, 0)
        self.assertTrue("Work card reconcile (commit)" in out_commit.getvalue())
        work_dir = self.root / "config" / "local" / "work"
        self.assertTrue(
            (work_dir / "completed" / "2026-12" / "W-CORE.md").is_file()
        )
        self.assertFalse((work_dir / "active" / "core" / "W-CORE.md").exists())
        self.assertFalse((work_dir / "active" / "qs" / "W-QS.md").exists())
        self.assertTrue((work_dir / "active" / "mail" / "W-MAIL.md").is_file())

    def test_runCli_missing(self) -> None:
        """Return exit code 1 with error message when backlog file is missing."""
        self.backlog.unlink()
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        rc = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--dry-run"],
            stdout=out_buf,
            stderr=err_buf,
        )
        self.assertEqual(rc, 1)
        self.assertTrue("[ERROR]" in err_buf.getvalue())

    def test_flow_scriptEntrypoint(self) -> None:
        """Execute tasks/bin/mxy_work.py directly via subprocess zero-CWD."""
        script = PROJECT_ROOT / "bin" / "mxy_work.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--projects-root",
                str(self.root),
                "split",
                "--dry-run",
                "--json",
            ],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["counts"]["create"], 3)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkPortfolioCli and mxy_work.py pass OO and OrwStyle."""
        lib_src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkPortfolioCli.py"
        )
        bin_src = PROJECT_ROOT / "bin" / "mxy_work.py"
        oo = OoGranularityVerifier(PROJECTS_ROOT)
        orw = OrwStyleVerifier(PROJECTS_ROOT)
        self.assertEqual(oo.verify_file(lib_src), [])
        self.assertEqual(orw.verify_file(lib_src), [])
        self.assertEqual(orw.verify_file(bin_src), [])


if __name__ == "__main__":
    unittest.main()
