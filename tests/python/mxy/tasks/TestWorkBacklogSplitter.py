"""Unit tests for mxy.tasks.WorkBacklogSplitter."""

import json
import os
from pathlib import Path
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
from mxy.tasks.WorkBacklogSplitter import WorkBacklogSplitter  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402

SAMPLE_BACKLOG = """# Workspace Backlog

## 1. Standing Rules

Intro prose ignored by section splitter.

## 3. Active Queue

### Sprint ALPHA-1: First Sprint Title
- **Status:** ready
- **Priority:** P0
- **Target Projects:** todo
- **After:** none

Goal: Verify 100% lossless prose preservation.

```markdown
### Sprint FAKE-INSIDE-FENCE: Must Not Split
Body inside fence stays inside ALPHA-1.
```

#### Sub-Deliverable 1.1
Keep every line verbatim.

### Work Item BETA-2: Cross-Project Cleanup
- Status: planned
- Priority: P1
- Target Projects: common, gemx
- Depends On: ALPHA-1

Preserve multi-project routing into active/general/.

## 4. Appendix

Trailing appendix excluded from BETA-2.
"""


class TestWorkBacklogSplitter(unittest.TestCase):
    """Verifies lossless backlog splitting, transactional modes, and guards."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "config" / "local").mkdir(parents=True, exist_ok=True)
        self.splitter = WorkBacklogSplitter(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolveSourcePath(self) -> None:
        """Prefer config/local/WORK_BACKLOG.md and fall back to config/."""
        fallback = self.root / "config" / "WORK_BACKLOG.md"
        local_src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        fallback.write_text("# Fallback\n", encoding="utf-8")
        self.assertEqual(self.splitter.resolveSourcePath(), fallback)
        local_src.write_text("# Local\n", encoding="utf-8")
        self.assertEqual(self.splitter.resolveSourcePath(), local_src)

    def test_parseBacklog_lossless(self) -> None:
        """Split Sprint and Work Item sections fence-safely without data loss."""
        cards = WorkBacklogSplitter.parseBacklog(SAMPLE_BACKLOG)
        self.assertEqual([c["id"] for c in cards], ["ALPHA-1", "BETA-2"])

        first = cards[0]
        self.assertEqual(first["meta"]["modality"], "sprint")
        self.assertEqual(first["meta"]["priority"], "P0")
        self.assertEqual(first["meta"]["target_projects"], ["tasks"])
        self.assertEqual(first["rel_path"], "active/tasks/ALPHA-1.md")
        self.assertTrue("FAKE-INSIDE-FENCE" in first["body"])
        self.assertTrue("#### Sub-Deliverable 1.1" in first["body"])

        second = cards[1]
        self.assertEqual(second["meta"]["modality"], "work_item")
        self.assertEqual(second["meta"]["status"], "planned")
        self.assertEqual(second["meta"]["target_projects"], ["core", "chatx"])
        self.assertEqual(second["meta"]["after"], ["ALPHA-1"])
        self.assertEqual(second["rel_path"], "active/general/BETA-2.md")
        self.assertFalse("Trailing appendix" in second["body"])

    def test_parseBacklog_hyphen(self) -> None:
        """Extract full hyphenated work IDs before parens, colons, or em-dash."""
        backlog = (
            "### Sprint AGENT-3LANE (Modality: interactive_chat, Priority: P0): "
            "Three-Lane Agent Architecture\n"
            "- Target Projects: metaclaw, root Makefile\n\n"
            "Body A.\n\n"
            "### Work Item HCIP-SIM-V2\u2014Thermal Model Update\n"
            "- Target Projects: hcip_sim\n\n"
            "Body B.\n\n"
            "### Sprint METAXY-LOCAL-VAULT (Modality: sprint)\n"
            "- Goal: Carve out local vault\n"
            "- Target Projects: hostmon\n"
        )
        cards = WorkBacklogSplitter.parseBacklog(backlog)
        self.assertEqual(
            [c["id"] for c in cards],
            ["AGENT-3LANE", "HCIP-SIM-V2", "METAXY-LOCAL-VAULT"],
        )
        self.assertEqual(cards[0]["meta"]["title"], "Three-Lane Agent Architecture")
        self.assertEqual(cards[0]["meta"]["modality"], "interactive_chat")
        self.assertEqual(cards[0]["meta"]["priority"], "P0")
        self.assertEqual(cards[0]["meta"]["target_projects"], ["agent"])
        self.assertEqual(cards[0]["rel_path"], "active/agent/AGENT-3LANE.md")

        self.assertEqual(cards[1]["meta"]["title"], "Thermal Model Update")
        self.assertEqual(cards[1]["meta"]["target_projects"], ["hcip"])
        self.assertEqual(cards[1]["rel_path"], "active/hcip/HCIP-SIM-V2.md")

        self.assertEqual(cards[2]["meta"]["title"], "Carve out local vault")
        self.assertEqual(cards[2]["meta"]["target_projects"], ["node"])

    def test_parseBacklog_duplicate(self) -> None:
        """Reject duplicate Sprint or Work Item IDs in the same backlog."""
        dup = "### Sprint DUP-1: A\nOne\n### Work Item DUP-1: B\nTwo\n"
        with self.assertRaises(ValueError):
            WorkBacklogSplitter.parseBacklog(dup)

    def test_parseBacklog_prose(self) -> None:
        """Strip parenthetical and connector prose from Target Projects and After."""
        prose_backlog = (
            "### Sprint PROSE-1: Lockstep Notes\n"
            "- Target Projects: common, todo (lockstep version bump) "
            "+ config/prompts + root Makefile\n"
            "- After: BASE-1 (completed), BASE-2 (optional)\n"
            "\n"
            "Body stays untouched.\n"
        )
        cards = WorkBacklogSplitter.parseBacklog(prose_backlog)
        self.assertEqual(len(cards), 1)
        meta = cards[0]["meta"]
        self.assertEqual(meta["target_projects"], ["core", "tasks"])
        self.assertEqual(meta["after"], ["BASE-1", "BASE-2"])
        self.assertTrue("(lockstep version bump)" in cards[0]["body"])

    def test_split_dryRun(self) -> None:
        """Plan active cards in dry-run mode without creating any files."""
        src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        src.write_text(SAMPLE_BACKLOG, encoding="utf-8")
        res = self.splitter.split(mode="dry-run")
        self.assertTrue(res["ok"])
        self.assertEqual(res["counts"]["create"], 2)
        self.assertEqual(res["written"], [])
        self.assertFalse((self.root / "config" / "local" / "work").exists())

    def test_split_stage(self) -> None:
        """Stage candidate cards and manifest under .staging/ without committing."""
        src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        src.write_text(SAMPLE_BACKLOG, encoding="utf-8")
        res = self.splitter.split(mode="stage")
        self.assertEqual(len(res["written"]), 2)
        work_dir = self.root / "config" / "local" / "work"
        staged_alpha = work_dir / ".staging" / "active" / "tasks" / "ALPHA-1.md"
        manifest = work_dir / ".staging" / "stage_manifest.json"
        self.assertTrue(staged_alpha.is_file())
        self.assertTrue(manifest.is_file())
        self.assertFalse((work_dir / "active" / "tasks" / "ALPHA-1.md").exists())
        parsed_manifest = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(parsed_manifest["counts"]["create"], 2)

    def test_split_commit(self) -> None:
        """Commit cards losslessly, persist state, and stay idempotent on rerun."""
        src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        src.write_text(SAMPLE_BACKLOG, encoding="utf-8")
        first = self.splitter.split(mode="commit")
        self.assertEqual(first["counts"]["create"], 2)
        work_dir = self.root / "config" / "local" / "work"
        alpha_p = work_dir / "active" / "tasks" / "ALPHA-1.md"
        self.assertTrue(alpha_p.is_file())
        meta, body = WorkCardCodec.parseCard(alpha_p.read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], "ALPHA-1")
        self.assertTrue("FAKE-INSIDE-FENCE" in body)

        second = self.splitter.split(mode="commit")
        self.assertEqual(second["counts"]["unchanged"], 2)
        self.assertEqual(second["written"], [])

    def test_split_completed(self) -> None:
        """Skip sections already archived in completed/ unless force=True."""
        src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        src.write_text(
            "### Sprint METAXY-LOCAL-VAULT: Vault Split\n"
            "- Target Projects: core\n\nBody.\n",
            encoding="utf-8",
        )
        done_p = (
            self.root
            / "config"
            / "local"
            / "work"
            / "completed"
            / "2026-12"
            / "MXY-LOCAL-VAULT.md"
        )
        done_p.parent.mkdir(parents=True, exist_ok=True)
        done_p.write_text("---\nid: MXY-LOCAL-VAULT\nstatus: completed\n---\n", encoding="utf-8")

        res = self.splitter.split(mode="commit")
        self.assertEqual(res["counts"]["unchanged"], 1)
        self.assertEqual(res["items"][0]["reason"], "already_completed")
        self.assertEqual(res["written"], [])

    def test_split_handEdited(self) -> None:
        """Protect hand-edited and newer cards unless force=True is passed."""
        src = self.root / "config" / "local" / "WORK_BACKLOG.md"
        src.write_text(SAMPLE_BACKLOG, encoding="utf-8")
        self.splitter.split(mode="commit")

        work_dir = self.root / "config" / "local" / "work"
        alpha_p = work_dir / "active" / "tasks" / "ALPHA-1.md"
        beta_p = work_dir / "active" / "general" / "BETA-2.md"

        alpha_p.write_text(
            alpha_p.read_text(encoding="utf-8") + "\nHand-edited note.\n",
            encoding="utf-8",
        )
        updated_backlog = SAMPLE_BACKLOG.replace(
            "Preserve multi-project routing",
            "Updated backlog prose for BETA-2",
        )
        src.write_text(updated_backlog, encoding="utf-8")
        future_mtime = src.stat().st_mtime + 120.0
        os.utime(beta_p, (future_mtime, future_mtime))

        protected = self.splitter.split(mode="commit", force=False)
        self.assertEqual(protected["counts"]["skip_hand_edited"], 2)
        self.assertEqual(protected["written"], [])
        self.assertTrue("Hand-edited note." in alpha_p.read_text(encoding="utf-8"))

        forced = self.splitter.split(mode="commit", force=True)
        self.assertEqual(forced["counts"]["update"], 2)
        self.assertFalse("Hand-edited note." in alpha_p.read_text(encoding="utf-8"))
        self.assertTrue(
            "Updated backlog prose for BETA-2" in beta_p.read_text(encoding="utf-8")
        )

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkBacklogSplitter passes OO and OrwStyle verifiers."""
        src = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "WorkBacklogSplitter.py"
        )
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
