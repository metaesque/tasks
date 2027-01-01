"""Unit tests for mxy.tasks.WorkCardLauncher."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict, List, Mapping, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkCardCatalog import WorkCardCatalog  # noqa: E402
from mxy.tasks.WorkCardLauncher import WorkCardLauncher  # noqa: E402


class TestWorkCardLauncher(unittest.TestCase):
    """Verifies MVIP packing, /composer-queue POSTs, and magent harness runs."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work_dir = self.root / "config" / "local" / "work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._seedWorkspaceFiles()
        self.catalog = WorkCardCatalog(
            projects_root=self.root, work_dir=self.work_dir
        )
        self.catalog.addCard(
            "WORK-DEMO-1",
            "Direct Launch Smoke",
            target_projects=["tasks"],
            priority="P1",
            modality="sprint",
            goal="Verify direct multi-lane launcher.",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _seedWorkspaceFiles(self) -> None:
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

    def test_buildMvipPack(self) -> None:
        """Assemble required routers, project docs, Makefile, and card file."""
        launcher = WorkCardLauncher(
            projects_root=self.root, work_dir=self.work_dir
        )
        card = self.catalog.showCard("WORK-DEMO-1")
        mvip = launcher.buildMvipPack(card)
        self.assertTrue("AGENTS.md" in mvip["files"])
        self.assertTrue(
            "config/prompts/profiles/gemini_web.md" in mvip["files"]
        )
        self.assertTrue("tasks/docs/AGENTS.md" in mvip["files"])
        self.assertTrue("tasks/Makefile" in mvip["files"])
        self.assertTrue("tasks/docs/DESIGN.md" in mvip["files"])
        self.assertTrue(
            "config/local/work/active/tasks/WORK-DEMO-1.md" in mvip["files"]
        )
        self.assertLessEqual(
            mvip["total_bytes"], WorkCardLauncher.MAX_MVIP_BYTES
        )
        self.assertEqual(mvip["dropped_files"], [])

    def test_buildMvipPack_cap(self) -> None:
        """Drop oversized optional DESIGN.md to honor <= 75 KB MVIP ceiling."""
        big_design = self.root / "tasks" / "docs" / "DESIGN.md"
        big_design.write_text("X" * (80 * 1024), encoding="utf-8")
        launcher = WorkCardLauncher(
            projects_root=self.root, work_dir=self.work_dir
        )
        card = self.catalog.showCard("WORK-DEMO-1")
        mvip = launcher.buildMvipPack(card)
        self.assertLessEqual(
            mvip["total_bytes"], WorkCardLauncher.MAX_MVIP_BYTES
        )
        self.assertTrue("tasks/docs/AGENTS.md" in mvip["files"])
        self.assertFalse("tasks/docs/DESIGN.md" in mvip["files"])
        dropped_paths = [d["path"] for d in mvip["dropped_files"]]
        self.assertEqual(dropped_paths, ["tasks/docs/DESIGN.md"])

    def test_buildSprintPayload(self) -> None:
        """Build Turn-1 Recon payload with sprint_id and right-docked hints."""
        launcher = WorkCardLauncher(
            projects_root=self.root, work_dir=self.work_dir
        )
        card = self.catalog.showCard("WORK-DEMO-1")
        payload = launcher.buildSprintPayload(card)
        self.assertEqual(payload["action"], "enqueue")
        self.assertEqual(payload["mode"], "send")
        self.assertEqual(payload["target"], "new")
        self.assertEqual(payload["gear"], "MED")
        self.assertEqual(payload["sprint_id"], "WORK-DEMO-1")
        self.assertTrue(payload["start_sprint_discovery"])
        self.assertEqual(payload["window_dock"], "right")
        self.assertEqual(payload["window_hints"]["dock"], "right")
        self.assertTrue(
            "Authoritative sprint_id: WORK-DEMO-1" in payload["prompt"]
        )
        self.assertLessEqual(
            len(payload["pack_name"]), WorkCardLauncher.MAX_PACK_NAME_CHARS
        )

    def test_buildHarnessArgv(self) -> None:
        """Build zero-CWD magent harness run argv with --verify flag."""
        launcher = WorkCardLauncher(
            projects_root=self.root, work_dir=self.work_dir
        )
        card = self.catalog.showCard("WORK-DEMO-1")
        argv = launcher.buildHarnessArgv(card, "local_farm")
        self.assertTrue(argv[1].endswith("agent/bin/magent.py"))
        self.assertEqual(argv[2:4], ["harness", "run"])
        self.assertTrue("--verify" in argv)
        self.assertTrue("--backend" in argv and "local_farm" in argv)
        self.assertTrue("--sprint-id" in argv and "WORK-DEMO-1" in argv)

    def test_launch_sprint(self) -> None:
        """POST MVIP sprint payload to 127.0.0.1:8766/composer-queue."""
        posted: List[Tuple[str, Mapping[str, Any]]] = []

        def fakePost(
            url: str, body: Mapping[str, Any]
        ) -> Tuple[int, Dict[str, Any]]:
            posted.append((url, body))
            return 200, {"ok": True, "item_id": "cq_1"}

        launcher = WorkCardLauncher(
            projects_root=self.root,
            work_dir=self.work_dir,
            http_post_fn=fakePost,
        )
        res = launcher.launch("WORK-DEMO-1", via="sprint", dry_run=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["http_status"], 200)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][0], "http://127.0.0.1:8766/composer-queue")
        self.assertEqual(posted[0][1]["window_dock"], "right")

    def test_launch_dryRun(self) -> None:
        """Skip HTTP POST and subprocess execution when dry_run=True."""
        calls: List[str] = []

        def failPost(
            url: str, body: Mapping[str, Any]
        ) -> Tuple[int, Dict[str, Any]]:
            calls.append(f"post:{url}")
            return 500, {"ok": False}

        def failCmd(
            argv: Sequence[str], cwd: Path
        ) -> subprocess.CompletedProcess[str]:
            calls.append(f"cmd:{cwd}")
            return subprocess.CompletedProcess(list(argv), 1, "", "err")

        launcher = WorkCardLauncher(
            projects_root=self.root,
            work_dir=self.work_dir,
            http_post_fn=failPost,
            run_cmd_fn=failCmd,
        )
        res_s = launcher.launch("WORK-DEMO-1", via="sprint", dry_run=True)
        res_a = launcher.launch("WORK-DEMO-1", via="agy", dry_run=True)
        res_f = launcher.launch("WORK-DEMO-1", via="local_farm", dry_run=True)
        self.assertTrue(res_s["ok"] and res_s["dry_run"])
        self.assertTrue(res_a["ok"] and res_a["dry_run"])
        self.assertTrue(res_f["ok"] and res_f["dry_run"])
        self.assertEqual(calls, [])

    def test_launch_agy(self) -> None:
        """Execute magent harness run for agy lane via run_cmd_fn."""
        seen: List[Tuple[List[str], Path]] = []

        def fakeCmd(
            argv: Sequence[str], cwd: Path
        ) -> subprocess.CompletedProcess[str]:
            seen.append((list(argv), cwd))
            return subprocess.CompletedProcess(list(argv), 0, "done\n", "")

        launcher = WorkCardLauncher(
            projects_root=self.root,
            work_dir=self.work_dir,
            run_cmd_fn=fakeCmd,
        )
        res = launcher.launch("WORK-DEMO-1", via="agy", dry_run=False)
        self.assertTrue(res["ok"])
        self.assertEqual(res["returncode"], 0)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1], self.root)
        self.assertTrue("agy" in seen[0][0])
        self.assertTrue("--verify" in seen[0][0])

    def test_launch_farm(self) -> None:
        """Propagate non-zero exit status on failed local_farm harness run."""
        def failCmd(
            argv: Sequence[str], cwd: Path
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                list(argv), 2, "", "farm unreachable"
            )

        launcher = WorkCardLauncher(
            projects_root=self.root,
            work_dir=self.work_dir,
            run_cmd_fn=failCmd,
        )
        res = launcher.launch("WORK-DEMO-1", via="local_farm", dry_run=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["returncode"], 2)
        self.assertTrue("farm unreachable" in res["error"])

    def test_launch_invalid(self) -> None:
        """Reject unsupported launch lanes with ValueError."""
        launcher = WorkCardLauncher(
            projects_root=self.root, work_dir=self.work_dir
        )
        with self.assertRaises(ValueError):
            launcher.launch("WORK-DEMO-1", via="unknown")

    def test_formatLaunchReport(self) -> None:
        """Render zero-backtick ASCII receipts for sprint and harness lanes."""
        sprint_txt = WorkCardLauncher.formatLaunchReport(
            {
                "ok": True,
                "id": "WORK-DEMO-1",
                "via": "sprint",
                "dry_run": True,
                "endpoint": "http://127.0.0.1:8766/composer-queue",
                "pack_name": "work_demo_1.txt",
                "files": ["AGENTS.md", "tasks/docs/AGENTS.md"],
                "mvip_bytes": 1200,
                "mvip_max_bytes": 76800,
                "window_hints": {"dock": "right", "new_window": True},
            }
        )
        self.assertFalse("`" in sprint_txt)
        self.assertTrue("Launch WORK-DEMO-1 via sprint (dry-run)" in sprint_txt)
        self.assertTrue("dock=right" in sprint_txt)

        farm_txt = WorkCardLauncher.formatLaunchReport(
            {
                "ok": True,
                "id": "WORK-DEMO-1",
                "via": "local_farm",
                "dry_run": False,
                "cwd": "/tmp/ws",
                "argv": ["python3", "agent/bin/magent.py", "harness", "run"],
                "returncode": 0,
            }
        )
        self.assertFalse("`" in farm_txt)
        self.assertTrue("via local_farm (dispatched)" in farm_txt)
        self.assertTrue("exit    : 0" in farm_txt)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkCardLauncher passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkCardLauncher.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
