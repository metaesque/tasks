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
    """Verifies split, index, next, reconcile, show, add, and launch CLI."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "config" / "local").mkdir(parents=True, exist_ok=True)
        self.backlog = self.root / "config" / "local" / "WORK_BACKLOG.md"
        self.backlog.write_text(SAMPLE_BACKLOG, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seedLaunchRouters(self) -> None:
        files = {
            "AGENTS.md": "# Root Agents\nRules.\n",
            "config/prompts/profiles/gemini_web.md": "# Gemini Web\nProfile.\n",
            "tasks/Makefile": "test:\n\techo ok\n",
            "tasks/docs/AGENTS.md": "# Tasks Agents\nInvariants.\n",
            "tasks/docs/DESIGN.md": "# Tasks Design\nOverview.\n",
            "agent/bin/magent.py": "#!/usr/bin/env python3\n",
        }
        for rel, content in files.items():
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def test_buildParser(self) -> None:
        """Parse split, next, reconcile, show, add, and launch CLI flags."""
        parser = WorkPortfolioCli.buildParser()
        s_args = parser.parse_args(["split", "--commit", "--force", "--json"])
        self.assertEqual(s_args.subcommand, "split")
        self.assertTrue(s_args.commit)
        self.assertTrue(s_args.force)
        self.assertTrue(s_args.json)

        n_args = parser.parse_args(
            [
                "next",
                "--slots",
                "3",
                "--projects",
                "qs,food",
                "--exclude-projects",
                "core,chatx",
                "--exclude",
                "A,B",
            ]
        )
        self.assertEqual(n_args.subcommand, "next")
        self.assertEqual(n_args.slots, 3)
        self.assertEqual(n_args.projects, ["qs,food"])
        self.assertEqual(n_args.exclude_projects, ["core,chatx"])
        self.assertEqual(n_args.exclude, ["A,B"])

        r_args = parser.parse_args(
            [
                "reconcile",
                "--commit",
                "--complete",
                "ID-1",
                "ID-2",
                "--complete",
                "ID-3,ID-4",
                "--json",
            ]
        )
        self.assertEqual(r_args.subcommand, "reconcile")
        self.assertTrue(r_args.commit)
        self.assertEqual(
            WorkPortfolioCli._parseCompleteIds(r_args.complete),
            ["ID-1", "ID-2", "ID-3", "ID-4"],
        )

        sh_args = parser.parse_args(["show", "W-QS", "--json"])
        self.assertEqual(sh_args.subcommand, "show")
        self.assertEqual(sh_args.work_id, "W-QS")
        self.assertTrue(sh_args.json)

        add_args = parser.parse_args(
            [
                "add",
                "W-NEW",
                "New Card",
                "--project",
                "tasks,qs",
                "--priority",
                "P1",
                "--modality",
                "local_farm",
                "--after",
                "W-CORE",
            ]
        )
        self.assertEqual(add_args.subcommand, "add")
        self.assertEqual(add_args.work_id, "W-NEW")
        self.assertEqual(add_args.title, "New Card")
        self.assertEqual(add_args.modality, "local_farm")

        l_args = parser.parse_args(
            [
                "launch",
                "W-NEW",
                "--via",
                "local_farm",
                "--dry-run",
                "--bridge-url",
                "http://127.0.0.1:9999",
                "--json",
            ]
        )
        self.assertEqual(l_args.subcommand, "launch")
        self.assertEqual(l_args.via, "local_farm")
        self.assertTrue(l_args.dry_run)
        self.assertFalse(l_args.same_window)
        self.assertEqual(l_args.bridge_url, "http://127.0.0.1:9999")

        tab_args = parser.parse_args(["launch", "W-NEW", "--tab"])
        self.assertTrue(tab_args.same_window)
        sw_args = parser.parse_args(["launch", "W-NEW", "--same-window"])
        self.assertTrue(sw_args.same_window)

    def test_formatWaveReport(self) -> None:
        """Render modality badge and relative card path without backticks."""
        report = WorkPortfolioCli.formatWaveReport(
            {
                "slots": 4,
                "total_weight": 70,
                "solver": "exact",
                "work_dir": "/tmp/work",
                "selected": [
                    {
                        "id": "WORK-1",
                        "priority": "P1",
                        "modality": "local_farm",
                        "lock_scopes": ["tasks"],
                        "rel_path": "active/tasks/WORK-1.md",
                        "title": "Sample Launcher Task",
                    }
                ],
                "skipped_lock_conflicts": [
                    {"id": "GEN-1", "overlap": ["workspace-general"]}
                ],
            }
        )
        self.assertFalse("`" in report)
        self.assertTrue("1. WORK-1 [P1] [local_farm]" in report)
        self.assertTrue("path=active/tasks/WORK-1.md" in report)
        self.assertTrue("GEN-1(workspace-general)" in report)

    def test_formatAddReport(self) -> None:
        """Render zero-backtick ASCII receipt for created work cards."""
        report = WorkPortfolioCli.formatAddReport(
            {
                "id": "ADD-1",
                "rel_path": "active/tasks/ADD-1.md",
                "overwritten": False,
                "lock_scopes": ["tasks"],
                "meta": {
                    "priority": "P1",
                    "modality": "sprint",
                    "status": "ready",
                },
                "index_output": "/tmp/work/WORK_INDEX.md",
            }
        )
        self.assertFalse("`" in report)
        self.assertTrue("Created work card ADD-1" in report)
        self.assertTrue("active/tasks/ADD-1.md" in report)

    def test_formatLaunchReport(self) -> None:
        """Render zero-backtick ASCII launch preview for sprint lane."""
        report = WorkPortfolioCli.formatLaunchReport(
            {
                "ok": True,
                "id": "LAUNCH-1",
                "via": "sprint",
                "dry_run": True,
                "endpoint": "http://127.0.0.1:8766/composer-queue",
                "pack_name": "launch_1.txt",
                "files": ["AGENTS.md"],
                "mvip_bytes": 512,
                "mvip_max_bytes": 76800,
                "window_hints": {"dock": "right", "new_window": True},
            }
        )
        self.assertFalse("`" in report)
        self.assertTrue("Launch LAUNCH-1 via sprint (dry-run)" in report)
        self.assertTrue("dock=right" in report)

    def test_runCli_split(self) -> None:
        """Execute split in dry-run and commit modes via runCli."""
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
        excl_text = out_excl.getvalue()
        self.assertTrue("W-QS [P1] [sprint]" in excl_text)
        self.assertTrue("path=active/qs/W-QS.md" in excl_text)
        self.assertFalse("1. W-CORE" in excl_text)

    def test_runCli_nextFilters(self) -> None:
        """Prioritize --projects cards with disjoint backfill and --exclude-projects."""
        WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=io.StringIO(),
        )
        for wid, proj in (("SWEEP-FOOD", "food"), ("SWEEP-NODE", "node")):
            WorkPortfolioCli.runCli(
                [
                    "--projects-root",
                    str(self.root),
                    "add",
                    wid,
                    f"{proj} sweep",
                    "--project",
                    proj,
                    "--priority",
                    "P3",
                ],
                stdout=io.StringIO(),
            )
        out_flt = io.StringIO()
        rc = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "next",
                "--slots",
                "3",
                "--projects",
                "food,node",
                "--exclude-projects",
                "core",
                "--json",
            ],
            stdout=out_flt,
        )
        self.assertEqual(rc, 0)
        wave = json.loads(out_flt.getvalue())
        self.assertEqual(
            [c["id"] for c in wave["selected"]],
            ["SWEEP-FOOD", "SWEEP-NODE", "W-QS"],
        )

    def test_runCli_show(self) -> None:
        """Inspect active card details in human and JSON modes."""
        WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "split", "--commit"],
            stdout=io.StringIO(),
        )
        out_human = io.StringIO()
        rc_h = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "show", "W-MAIL"],
            stdout=out_human,
        )
        self.assertEqual(rc_h, 0)
        txt = out_human.getvalue()
        self.assertTrue("Work Card W-MAIL (blocked)" in txt)
        self.assertTrue("missing_blockers=W-CORE" in txt)
        self.assertTrue("Blocked until W-CORE finishes." in txt)

        out_json = io.StringIO()
        rc_j = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "show", "W-QS", "--json"],
            stdout=out_json,
        )
        self.assertEqual(rc_j, 0)
        detail = json.loads(out_json.getvalue())
        self.assertEqual(detail["id"], "W-QS")
        self.assertEqual(detail["readiness"], "ready")

    def test_runCli_add(self) -> None:
        """Create a validated active card via CLI and update WORK_INDEX.md."""
        out_add = io.StringIO()
        rc = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "add",
                "W-CLI-1",
                "--title",
                "CLI Minted Card",
                "--project",
                "tasks",
                "--priority",
                "P1",
                "--modality",
                "agy",
                "--goal",
                "Verify mxy work add.",
                "--json",
            ],
            stdout=out_add,
        )
        self.assertEqual(rc, 0)
        res = json.loads(out_add.getvalue())
        self.assertTrue(res["ok"])
        self.assertEqual(res["rel_path"], "active/tasks/W-CLI-1.md")
        self.assertTrue(Path(res["file_path"]).is_file())
        self.assertTrue(Path(res["index_output"]).is_file())

    def test_runCli_launch(self) -> None:
        """Preview sprint, agy, and local_farm dry-run launches offline."""
        self._seedLaunchRouters()
        WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "add",
                "W-LAUNCH-1",
                "Direct Launch Card",
                "--project",
                "tasks",
            ],
            stdout=io.StringIO(),
        )

        out_sp = io.StringIO()
        rc_sp = WorkPortfolioCli.runCli(
            [
                "--projects-root",
                str(self.root),
                "launch",
                "W-LAUNCH-1",
                "--via",
                "sprint",
                "--dry-run",
                "--json",
            ],
            stdout=out_sp,
        )
        self.assertEqual(rc_sp, 0)
        sp_data = json.loads(out_sp.getvalue())
        self.assertTrue(sp_data["ok"] and sp_data["dry_run"])
        self.assertEqual(sp_data["window_hints"]["dock"], "right")
        self.assertTrue("AGENTS.md" in sp_data["files"])

        for lane in ("agy", "local_farm"):
            out_lane = io.StringIO()
            rc_lane = WorkPortfolioCli.runCli(
                [
                    "--projects-root",
                    str(self.root),
                    "launch",
                    "W-LAUNCH-1",
                    "--via",
                    lane,
                    "--dry-run",
                ],
                stdout=out_lane,
            )
            self.assertEqual(rc_lane, 0)
            txt = out_lane.getvalue()
            self.assertTrue(f"via {lane} (dry-run)" in txt)
            self.assertTrue("harness run" in txt and "--verify" in txt)

    def test_runCli_shell(self) -> None:
        """Verify mxy work shell and alias sh dispatch parity in local --once mode."""
        for subcmd in ("shell", "sh"):
            out_buf = io.StringIO()
            rc = WorkPortfolioCli.runCli(
                [
                    "--projects-root",
                    str(self.root),
                    subcmd,
                    "--local",
                    "--once",
                    "--json",
                ],
                stdout=out_buf,
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["items"], [])

    def test_runCli_commit(self) -> None:
        """Parse and execute mxy work commit --dry-run on a clean temporary git repo."""
        import shutil

        if shutil.which("git") is None:
            self.skipTest("git binary unavailable")
        parser = WorkPortfolioCli.buildParser()
        c_args = parser.parse_args(
            ["commit", "-m", "test msg", "--project", ".", "--dry-run", "--json"]
        )
        self.assertEqual(c_args.subcommand, "commit")
        self.assertEqual(c_args.message, "test msg")
        self.assertTrue(c_args.dry_run)
        git_env = {
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
            "HOME": str(self.root),
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@localhost",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@localhost",
        }
        (self.root / ".gitignore").write_text("config/local/\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(self.root), "init", "-b", "main"],
            env=git_env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(self.root), "add", ".gitignore"],
            env=git_env,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(self.root), "commit", "-m", "init"],
            env=git_env,
            check=True,
            capture_output=True,
        )
        out_buf = io.StringIO()
        rc = WorkPortfolioCli.runCli(
            ["--projects-root", str(self.root), "commit", "--dry-run", "--json"],
            stdout=out_buf,
        )
        self.assertEqual(rc, 0)
        res = json.loads(out_buf.getvalue())
        self.assertTrue(res["ok"])
        self.assertTrue(res["skipped"])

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
