"""Unit tests for mxy.tasks.ReadShorthandResolver @transcript and @sprint shorthands."""

import json
import os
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
from mxy.tasks.ReadShorthandResolver import ReadShorthandResolver  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeArchiveSvc:
    """Stub archive service returning configurable transcript paths."""

    def __init__(self, target: Path) -> None:
        """Store path returned by materialize_chat_digest."""
        self.target = target

    def materialize_chat_digest(self, _paths: WorkspacePaths, _chat_id: str) -> Path:
        """Return configured path."""
        return self.target


class TestReadShorthandResolver(unittest.TestCase):
    """Verifies @transcript and @sprint shorthand parsing, lookup, and confinement."""

    def setUp(self) -> None:
        """Create isolated workspace root with todo and qs directories."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "qs"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)

    def tearDown(self) -> None:
        """Clean up temporary workspace directory."""
        self.tmp.cleanup()

    def test_parse_shorthand_valid_and_invalid(self) -> None:
        """Parses valid @transcript/@sprint tokens and rejects traversal."""
        self.assertTrue(ReadShorthandResolver.is_shorthand("@transcript:abc#L1-L5"))
        self.assertTrue(ReadShorthandResolver.is_shorthand("@sprint:2C-2C"))
        self.assertFalse(ReadShorthandResolver.is_shorthand("tasks/docs/AGENTS.md"))

        parsed, err = ReadShorthandResolver.parse_shorthand("@transcript:my_chat#L2-L9")
        self.assertIsNone(err)
        self.assertEqual(parsed, ("transcript", "my_chat", "L2-L9"))

        bad_parsed, bad_err = ReadShorthandResolver.parse_shorthand("@sprint:../secret")
        self.assertIsNone(bad_parsed)
        self.assertIsNotNone(bad_err)

        empty_parsed, empty_err = ReadShorthandResolver.parse_shorthand("@transcript:")
        self.assertIsNone(empty_parsed)
        self.assertIsNotNone(empty_err)

    def test_resolve_alias_formats(self) -> None:
        """Resolves string, dict chat_id, and URL aliases from chat_aliases.json."""
        aliases_file = self.root / "tasks" / "data" / "chat_aliases.json"
        aliases_file.write_text(
            json.dumps(
                {
                    "aliases": {
                        "ops": "chat_ops_1",
                        "Design": {"chat_id": "chat_design_2"},
                        "live": {"url": "https://gemini.google.com/app/chat_url_3"},
                        "evil": "../../etc/passwd",
                    }
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(
            ReadShorthandResolver.resolve_alias(self.paths, "ops"), "chat_ops_1"
        )
        self.assertEqual(
            ReadShorthandResolver.resolve_alias(self.paths, "design"), "chat_design_2"
        )
        self.assertEqual(
            ReadShorthandResolver.resolve_alias(self.paths, "live"), "chat_url_3"
        )
        self.assertEqual(
            ReadShorthandResolver.resolve_alias(self.paths, "evil"), "evil"
        )
        self.assertEqual(
            ReadShorthandResolver.resolve_alias(self.paths, "latest"), "latest"
        )

    def test_resolve_transcript_archive_svc(self) -> None:
        """Uses archive service when safe and rejects paths escaping PROJECTS_ROOT."""
        digest = self.root / "tasks" / "data" / "chat_archives" / "c42_digest.md"
        digest.parent.mkdir(parents=True, exist_ok=True)
        digest.write_text("# Digest c42\n", encoding="utf-8")

        rel, err = ReadShorthandResolver.resolve_transcript(
            self.paths, "c42", archive_svc=_FakeArchiveSvc(digest)
        )
        self.assertIsNone(err)
        self.assertEqual(rel, "tasks/data/chat_archives/c42_digest.md")

        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp).resolve() / "leak.md"
            outside_file.write_text("secret\n", encoding="utf-8")
            bad_rel, bad_err = ReadShorthandResolver.resolve_transcript(
                self.paths, "c99", archive_svc=_FakeArchiveSvc(outside_file)
            )
            self.assertIsNone(bad_rel)
            self.assertIsNotNone(bad_err)

    def test_resolve_transcript_disk_and_latest(self) -> None:
        """Resolves transcript by alias and selects newest file for latest."""
        aliases_file = self.root / "tasks" / "data" / "chat_aliases.json"
        aliases_file.write_text(
            json.dumps({"aliases": {"plan": {"chat_id": "chat_plan_7"}}}),
            encoding="utf-8",
        )
        arch_dir = self.root / "tasks" / "data" / "chat_archives"
        arch_dir.mkdir(parents=True, exist_ok=True)
        older = arch_dir / "chat_plan_7.md"
        newer = arch_dir / "chat_newest_9.md"
        older.write_text("# Plan\n", encoding="utf-8")
        newer.write_text("# Newest\n", encoding="utf-8")
        os.utime(older, (1700000000, 1700000000))
        os.utime(newer, (1700005000, 1700005000))

        rel_alias, err_alias = ReadShorthandResolver.resolve_transcript(
            self.paths, "plan"
        )
        self.assertIsNone(err_alias)
        self.assertEqual(rel_alias, "tasks/data/chat_archives/chat_plan_7.md")

        rel_latest, err_latest = ReadShorthandResolver.resolve_transcript(
            self.paths, "latest"
        )
        self.assertIsNone(err_latest)
        self.assertEqual(rel_latest, "tasks/data/chat_archives/chat_newest_9.md")

    def test_resolve_sprint_by_id_and_active(self) -> None:
        """Resolves @sprint:<id>, @sprint:active, and @sprint:latest safely."""
        sprints_dir = self.root / "tasks" / "data" / "sprints"
        sprints_dir.mkdir(parents=True, exist_ok=True)
        s1 = sprints_dir / "S1-ALPHA.json"
        s2 = sprints_dir / "S2-BETA.json"
        s1.write_text('{"sprint_id": "S1-ALPHA"}\n', encoding="utf-8")
        s2.write_text('{"sprint_id": "S2-BETA"}\n', encoding="utf-8")
        os.utime(s1, (1700000000, 1700000000))
        os.utime(s2, (1700009000, 1700009000))
        (sprints_dir / "active_index.json").write_text(
            json.dumps({"active_sprint_id": "S1-ALPHA"}), encoding="utf-8"
        )

        rel_id, err_id = ReadShorthandResolver.resolve_sprint(self.paths, "S2-BETA")
        self.assertIsNone(err_id)
        self.assertEqual(rel_id, "tasks/data/sprints/S2-BETA.json")

        rel_act, err_act = ReadShorthandResolver.resolve_sprint(self.paths, "active")
        self.assertIsNone(err_act)
        self.assertEqual(rel_act, "tasks/data/sprints/S1-ALPHA.json")

        rel_miss, err_miss = ReadShorthandResolver.resolve_sprint(self.paths, "NOPE")
        self.assertIsNone(rel_miss)
        self.assertIsNotNone(err_miss)

    def test_expand_shorthand_and_raw_text(self) -> None:
        """Preserves #Lx-Ly slices and expands shorthands inside [READ] blocks."""
        sprints_dir = self.root / "tasks" / "data" / "sprints"
        sprints_dir.mkdir(parents=True, exist_ok=True)
        (sprints_dir / "2C-2C.json").write_text('{"ok": true}\n', encoding="utf-8")

        exp, err = ReadShorthandResolver.expand_shorthand(
            self.paths, "@sprint:2C-2C#L1-L2"
        )
        self.assertIsNone(err)
        self.assertEqual(exp, "tasks/data/sprints/2C-2C.json#L1-L2")

        raw = "[READ]\n@sprint:2C-2C#L1-L2\n[/READ]"
        exp_raw, raw_err = ReadShorthandResolver.expand_raw_text(self.paths, raw)
        self.assertIsNone(raw_err)
        self.assertEqual(exp_raw, "[READ]\ntasks/data/sprints/2C-2C.json#L1-L2\n[/READ]")

        inline_exp, inline_err = ReadShorthandResolver.expand_raw_text(
            self.paths, "[READ] @sprint:2C-2C#L1-L1"
        )
        self.assertIsNone(inline_err)
        self.assertEqual(inline_exp, "[READ] tasks/data/sprints/2C-2C.json#L1-L1")

    def test_oo_granularity_bounds(self) -> None:
        """Verifies ReadShorthandResolver satisfies OoGranularityVerifier bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ReadShorthandResolver.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/ReadShorthandResolver.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
