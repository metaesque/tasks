"""Unit tests for mxy.tasks.WorkCardCodec."""

from pathlib import Path
import sys
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _rel in ("tasks/lib/python", "core/lib/python"):
    _p = str(PROJECTS_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.WorkCardCodec import WorkCardCodec  # noqa: E402


class TestWorkCardCodec(unittest.TestCase):
    """Verifies YAML frontmatter codec, aliases, buckets, and inference."""

    def test_normalizeLf(self) -> None:
        """Normalize CRLF and lone CR endings into LF."""
        raw = "line1\r\nline2\rline3\n"
        self.assertEqual(WorkCardCodec.normalizeLf(raw), "line1\nline2\nline3\n")

    def test_normalizeId(self) -> None:
        """Accept safe work IDs and reject traversal or blank tokens."""
        self.assertEqual(
            WorkCardCodec.normalizeId(" WORK-PORTFOLIO-1 "), "WORK-PORTFOLIO-1"
        )
        for bad in ("", "  ", "../escape", "a/b", "bad space"):
            with self.assertRaises(ValueError):
                WorkCardCodec.normalizeId(bad)

    def test_normalizeProject(self) -> None:
        """Map all post-split legacy aliases to canonical project slugs."""
        expected = {
            "todo": "tasks",
            "hodo": "tasks",
            "common": "core",
            "gemx": "chatx",
            "chelax": "chatx",
            "compactorx": "chatx",
            "rfq": "mail",
            "audiox": "audio",
            "hays75": "hays",
            "metamedia": "media",
            "metafin": "finance",
            "metafood": "food",
            "metalearn": "learn",
            "hostmon": "node",
            "metanode": "node",
            "metaclaw": "agent",
            "hcip_sim": "hcip",
            "hcip-sim": "hcip",
            "CORE": "core",
        }
        for raw, canonical in expected.items():
            self.assertEqual(WorkCardCodec.normalizeProject(raw), canonical)
        with self.assertRaises(ValueError):
            WorkCardCodec.normalizeProject("../bad")

    def test_normalizeProjects(self) -> None:
        """Deduplicate normalized project lists from strings or sequences."""
        self.assertEqual(
            WorkCardCodec.normalizeProjects("todo, common, tasks, gemx"),
            ["tasks", "core", "chatx"],
        )
        self.assertEqual(
            WorkCardCodec.normalizeProjects(["rfq", "mail", "audiox"]),
            ["mail", "audio"],
        )
        self.assertEqual(WorkCardCodec.normalizeProjects(None), [])

    def test_extractProjectsFromProse(self) -> None:
        """Map legacy slugs and ignore non-project tokens like root Makefile."""
        raw = (
            "common, hodo, hostmon, metaclaw, hcip_sim, "
            "root Makefile, config/prompts, (lockstep bump)"
        )
        self.assertEqual(
            WorkCardCodec.extractProjectsFromProse(raw),
            ["core", "tasks", "node", "agent", "hcip"],
        )
        self.assertEqual(
            WorkCardCodec.extractProjectsFromProse("root Makefile and docs"),
            [],
        )

    def test_canonicalIdKeys(self) -> None:
        """Equate METAXY- and MXY- tokens and underscore/hyphen forms."""
        keys_a = set(WorkCardCodec.canonicalIdKeys("METAXY-LOCAL-VAULT"))
        keys_b = set(WorkCardCodec.canonicalIdKeys("mxy-local-vault"))
        self.assertTrue("MXY-LOCAL-VAULT" in keys_a)
        self.assertTrue("METAXY-LOCAL-VAULT" in keys_b)
        self.assertTrue(bool(keys_a & keys_b))

    def test_normalizeDeps(self) -> None:
        """Filter none placeholders and deduplicate prerequisite IDs."""
        self.assertEqual(
            WorkCardCodec.normalizeDeps("SPRINT-1, none, SPRINT-2, SPRINT-1"),
            ["SPRINT-1", "SPRINT-2"],
        )
        self.assertEqual(WorkCardCodec.normalizeDeps(["-", "n/a"]), [])

    def test_resolveBucketRelPath(self) -> None:
        """Route 1-project cards to project dir and 0/2+ cards to general."""
        self.assertEqual(
            WorkCardCodec.resolveBucketRelPath("WP-1", ["todo"]),
            "active/tasks/WP-1.md",
        )
        self.assertEqual(
            WorkCardCodec.resolveBucketRelPath("WP-2", ["core", "tasks"]),
            "active/general/WP-2.md",
        )
        self.assertEqual(
            WorkCardCodec.resolveBucketRelPath("WP-3", []),
            "active/general/WP-3.md",
        )

    def test_renderFrontmatter(self) -> None:
        """Serialize canonical fields deterministically with safe YAML quoting."""
        fm = WorkCardCodec.renderFrontmatter(
            {
                "id": "WORK-1",
                "title": 'Alpha: Beta #1 "quoted"',
                "status": "READY",
                "priority": "p1",
                "modality": "work_item",
                "target_projects": ["todo", "common"],
                "after": [],
            }
        )
        self.assertTrue(fm.startswith("---\nid: WORK-1\n"))
        self.assertTrue('title: "Alpha: Beta #1 \\"quoted\\""' in fm)
        self.assertTrue("priority: P1\n" in fm)
        self.assertTrue("target_projects:\n  - tasks\n  - core\n" in fm)
        self.assertTrue("after: []\n" in fm)
        self.assertTrue(fm.endswith("---\n"))

    def test_parseCard_roundtrip(self) -> None:
        """Preserve 100% of body prose and metadata across render and parse."""
        body = (
            "### Sprint WORK-1: Lossless Check\n\n"
            "---\n"
            "- Keep inline, colons: yes, and trailing spaces  \n"
            "```python\nx = 1\n```\n"
        )
        meta = {
            "id": "WORK-1",
            "title": "Lossless: Check #2",
            "status": "ready",
            "priority": "P0",
            "modality": "sprint",
            "target_projects": ["gemx"],
            "after": ["BASE-0", "BASE-1"],
        }
        rendered = WorkCardCodec.renderCard(meta, body, include_split_sha=True)
        parsed_meta, parsed_body = WorkCardCodec.parseCard(rendered)
        self.assertEqual(parsed_body, body)
        self.assertEqual(parsed_meta["id"], "WORK-1")
        self.assertEqual(parsed_meta["title"], "Lossless: Check #2")
        self.assertEqual(parsed_meta["target_projects"], ["chatx"])
        self.assertEqual(parsed_meta["after"], ["BASE-0", "BASE-1"])
        self.assertEqual(
            parsed_meta["split_sha256"],
            WorkCardCodec.computeCardHash(meta, body),
        )

    def test_parseCard_inline(self) -> None:
        """Parse inline flow lists, single-quoted strings, and leading blanks."""
        raw = (
            "---\n"
            "id: ITEM-9\n"
            "title: 'Don''t lose: prose'\n"
            'target_projects: [todo, "core"]\n'
            "after: [A-1, B-2]\n"
            "---\n\n\n"
            "Leading blank preserved.\n"
        )
        meta, body = WorkCardCodec.parseCard(raw)
        self.assertEqual(meta["id"], "ITEM-9")
        self.assertEqual(meta["title"], "Don't lose: prose")
        self.assertEqual(meta["target_projects"], ["todo", "core"])
        self.assertEqual(meta["after"], ["A-1", "B-2"])
        self.assertEqual(body, "\nLeading blank preserved.\n")

    def test_parseCard_plain(self) -> None:
        """Return empty metadata and original text when frontmatter is absent."""
        plain = "### Sprint NO-FM\nBody only.\n"
        meta, body = WorkCardCodec.parseCard(plain)
        self.assertEqual(meta, {})
        self.assertEqual(body, plain)

    def test_inferMeta_path(self) -> None:
        """Infer id, bucket project, and Goal title when YAML is absent."""
        body = (
            "- **Goal:** Harden offline audio sync pipeline.\n"
            "- **Priority:** P1\n"
        )
        meta = WorkCardCodec.inferMeta(
            {}, body, rel_path="active/audiox/AUDIO-SYNC-2.md"
        )
        self.assertEqual(meta["id"], "AUDIO-SYNC-2")
        self.assertEqual(meta["title"], "Harden offline audio sync pipeline")
        self.assertEqual(meta["priority"], "P1")
        self.assertEqual(meta["target_projects"], ["audio"])

    def test_inferMeta_bullets(self) -> None:
        """Prefer Target Projects bullets and inline heading modality."""
        body = (
            "### Sprint AGENT-3LANE (Modality: interactive_chat): Multi-Lane\n"
            "- **Target Projects:** metaclaw, hodo, root Makefile\n"
            "- **After:** MXY-LOCAL-VAULT\n"
        )
        meta = WorkCardCodec.inferMeta(
            {}, body, rel_path="active/general/AGENT-3LANE.md"
        )
        self.assertEqual(meta["id"], "AGENT-3LANE")
        self.assertEqual(meta["title"], "Multi-Lane")
        self.assertEqual(meta["modality"], "interactive_chat")
        self.assertEqual(meta["target_projects"], ["agent", "tasks"])
        self.assertEqual(meta["after"], ["MXY-LOCAL-VAULT"])

    def test_computeCardHash(self) -> None:
        """Change hash on prose or metadata edits while ignoring split_sha256."""
        meta_a = {"id": "H-1", "title": "Title", "target_projects": ["tasks"]}
        meta_b = dict(meta_a, split_sha256="0" * 64)
        body = "Exact prose.\n"
        h1 = WorkCardCodec.computeCardHash(meta_a, body)
        h2 = WorkCardCodec.computeCardHash(meta_b, body)
        h3 = WorkCardCodec.computeCardHash(meta_a, "Exact prose!\n")
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)

    def test_flow_ooStyleHygiene(self) -> None:
        """Verify WorkCardCodec passes OoGranularityVerifier and OrwStyle."""
        src = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "WorkCardCodec.py"
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src), [])


if __name__ == "__main__":
    unittest.main()
