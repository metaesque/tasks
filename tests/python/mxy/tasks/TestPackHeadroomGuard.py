"""Unit tests for mxy.tasks.PackHeadroomGuard headroom tags and 300 KB pack guard."""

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

from mxy import tasks  # noqa: E402  # PackHeadroomGuard


class TestPackHeadroomGuard(unittest.TestCase):
    """Verifies [OO-HEADROOM] stamping, >=680L banners, and 240/300 KB guards."""

    def setUp(self) -> None:
        """Create isolated temporary workspace root with code and doc fixtures."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for sub in tasks.WorkspacePaths.FORMAL_PROJECT_DIRS:
            (self.root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        """Clean up temporary workspace root."""
        self.tmp.cleanup()

    def test_supports_headroom_header(self) -> None:
        """Matches .py, .js, .mjs, and .cjs paths (with or without #Symbol)."""
        guard = tasks.PackHeadroomGuard
        self.assertTrue(guard.supports_headroom_header("alpha/lib/Mod.py"))
        self.assertTrue(guard.supports_headroom_header("chatx/lib/View.js#View.mount"))
        self.assertTrue(guard.supports_headroom_header("chatx/bin/tool.mjs"))
        self.assertTrue(guard.supports_headroom_header("chatx/bin/legacy.cjs"))
        self.assertFalse(guard.supports_headroom_header("alpha/docs/AGENTS.md"))
        self.assertFalse(guard.supports_headroom_header("alpha/project.json"))
        self.assertFalse(guard.supports_headroom_header("Makefile"))

    def test_count_text_lines(self) -> None:
        """Counts physical lines consistently across LF, CRLF, and trailing-EOF."""
        guard = tasks.PackHeadroomGuard
        self.assertEqual(guard.count_text_lines(""), 0)
        self.assertEqual(guard.count_text_lines("one\n"), 1)
        self.assertEqual(guard.count_text_lines("one\ntwo"), 2)
        self.assertEqual(guard.count_text_lines("one\r\ntwo\r\nthree\r\n"), 3)

    def test_format_headroom_tag_and_frozen(self) -> None:
        """Formats remaining headroom below 750L and FROZEN MONOLITH at >=750L."""
        guard = tasks.PackHeadroomGuard
        self.assertEqual(
            guard.format_headroom_tag(240),
            "[OO-HEADROOM: 240 / 750L (+510 max net lines)]",
        )
        self.assertEqual(
            guard.format_headroom_tag(750),
            "[OO-HEADROOM: 750 / 750L (+0 max net lines -- FROZEN MONOLITH)]",
        )
        self.assertEqual(
            guard.format_headroom_tag(1344),
            "[OO-HEADROOM: 1344 / 750L (+0 max net lines -- FROZEN MONOLITH)]",
        )
        self.assertIsNone(guard.format_path_headroom_tag("AGENTS.md", 300))
        self.assertEqual(
            guard.format_path_headroom_tag("alpha/lib/A.js", 749),
            "[OO-HEADROOM: 749 / 750L (+1 max net lines)]",
        )

    def test_extract_method_line_counts_py_and_js(self) -> None:
        """Extracts descending per-method line counts across Python and JS code."""
        guard = tasks.PackHeadroomGuard
        py_src = (
            "def helper_fn():\n    return 1\n\n"
            "class Widget:\n"
            "    def small(self):\n        return 2\n\n"
            "    def larger(self):\n"
            + "".join("        x = 1\n" for _ in range(5))
            + "        return x\n"
        )
        py_counts = guard.extract_method_line_counts("alpha/lib/Widget.py", py_src)
        self.assertEqual(py_counts[0], ("Widget.larger", 7))
        self.assertIn(("Widget.small", 2), py_counts)
        self.assertIn(("helper_fn", 2), py_counts)

        js_src = (
            "export class Panel {\n"
            "  short() {\n    return 1;\n  }\n"
            "  tall() {\n"
            + "".join("    const v = 1;\n" for _ in range(6))
            + "    return 2;\n  }\n"
            "}\n"
        )
        js_counts = guard.extract_method_line_counts("chatx/lib/Panel.js", js_src)
        self.assertEqual(js_counts[0][0], "Panel.tall")
        self.assertGreater(js_counts[0][1], js_counts[1][1])
        self.assertEqual(
            guard.extract_method_line_counts("alpha/docs/AGENTS.md", "# Doc\n"),
            [],
        )

    def test_format_danger_zone_banner_thresholds(self) -> None:
        """Suppresses <680L/non-code, emits 680..749L danger, and >=750L frozen."""
        guard = tasks.PackHeadroomGuard
        tick = chr(96)
        self.assertEqual(guard.DANGER_ZONE_LINES, 680)
        py_679 = (
            "class Safe:\n    def run(self):\n"
            + "".join("        x = 1\n" for _ in range(676))
            + "        return x\n"
        )
        self.assertIsNone(guard.format_danger_zone_banner("alpha/lib/Safe.py", py_679))
        self.assertIsNone(
            guard.format_danger_zone_banner(
                "alpha/docs/SPEC.md", "line\n" * 710
            )
        )

        py_700 = (
            "class NearCap:\n"
            "    def heavy(self):\n"
            + "".join("        a = 1\n" for _ in range(40))
            + "        return a\n"
            "    def medium(self):\n"
            + "".join("        b = 2\n" for _ in range(15))
            + "        return b\n"
            + "# pad\n" * 640
        )
        near_banner = guard.format_danger_zone_banner(
            "alpha/lib/NearCap.py#NearCap.heavy", py_700
        )
        self.assertIsNotNone(near_banner)
        assert near_banner is not None
        self.assertTrue("[OO-DANGER-ZONE: alpha/lib/NearCap.py is 700/750L" in near_banner)
        self.assertTrue("+50L headroom, >=680L danger zone" in near_banner)
        self.assertTrue("NearCap.heavy (42L)" in near_banner)
        self.assertTrue("NearCap.medium (17L)" in near_banner)
        self.assertFalse(tick in near_banner)

        js_760 = (
            "export class Monolith {\n"
            "  giant() {\n"
            + "".join("    const k = 1;\n" for _ in range(30))
            + "    return 1;\n  }\n}\n"
            + "// filler\n" * 725
        )
        mono_banner = guard.format_danger_zone_banner(
            "chatx/lib/Monolith.js", js_760, current_lines=760
        )
        self.assertIsNotNone(mono_banner)
        assert mono_banner is not None
        self.assertTrue("FROZEN MONOLITH (+0 max net lines)" in mono_banner)
        self.assertTrue("Monolith.giant" in mono_banner)
        self.assertFalse(tick in mono_banner)

    def test_append_danger_zone_section_unwrap(self) -> None:
        """Appends idempotent danger banners on >=680L sections and keeps unwrap."""
        guard = tasks.PackHeadroomGuard
        fence4 = chr(96) * 4
        src_685 = (
            "class Reader:\n    def parse(self):\n"
            + "".join("        v = 1\n" for _ in range(20))
            + "        return v\n"
            + "# filler\n" * 662
        )
        base_sec = f"#### alpha/lib/Reader.py (685 lines)\n{fence4}text\nbody\n{fence4}"
        augmented = guard.append_danger_zone_section(
            base_sec, "alpha/lib/Reader.py", src_685
        )
        self.assertTrue("[OO-DANGER-ZONE: alpha/lib/Reader.py is 685/750L" in augmented)
        self.assertTrue("Reader.parse (22L)" in augmented)
        self.assertEqual(
            guard.append_danger_zone_section(
                augmented, "alpha/lib/Reader.py", src_685
            ),
            augmented,
        )
        self.assertEqual(
            guard.append_danger_zone_section(
                base_sec, "alpha/lib/Reader.py", "x = 1\n", current_lines=120
            ),
            base_sec,
        )

    def test_stamp_pack_headers_unwrap_roundtrip(self) -> None:
        """Stamps .py/.js pack headers while preserving unwrap_metaclaw_bundle."""
        py_rel = "alpha/lib/python/mxy/alpha/Small.py"
        js_rel = "alpha/lib/javascript/mxy/alpha/Frozen.js"
        md_rel = "alpha/docs/NOTES.md"
        for rel in (py_rel, js_rel, md_rel):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        py_body = "class Small:\n    pass\n"
        js_body = "".join(f"// line {idx}\n" for idx in range(760))
        md_body = "# Notes\n\nPlain prose.\n"
        (self.root / py_rel).write_text(py_body, encoding="utf-8")
        (self.root / js_rel).write_text(js_body, encoding="utf-8")
        (self.root / md_rel).write_text(md_body, encoding="utf-8")

        out_pack = self.root / "tasks" / "data" / ".packs" / "roundtrip.txt"
        tasks.WorkspaceTreeScanner.pack_files(
            self.root, [py_rel, js_rel, md_rel], out_pack
        )
        raw_pack = out_pack.read_text(encoding="utf-8")
        stamped = tasks.PackHeadroomGuard.stamp_pack_headers(raw_pack)

        exp_py = "[OO-HEADROOM: 2 / 750L (+748 max net lines)]"
        exp_js = "[OO-HEADROOM: 760 / 750L (+0 max net lines -- FROZEN MONOLITH)]"
        self.assertTrue(
            exp_py in stamped,
            f"Missing {exp_py!r} in {len(stamped)}B (head={stamped[:120]!r})",
        )
        self.assertTrue(
            exp_js in stamped,
            f"Missing {exp_js!r} in {len(stamped)}B (head={stamped[:120]!r})",
        )
        self.assertFalse(
            "NOTES.md (3 lines, 25 bytes) [OO-HEADROOM:" in stamped,
            "Markdown banner should not carry OO-HEADROOM",
        )
        self.assertEqual(tasks.PackHeadroomGuard.stamp_pack_headers(stamped), stamped)

        base_unwrapped = tasks.WorkspaceTreeScanner.unwrap_metaclaw_bundle(raw_pack)
        stamped_unwrapped = tasks.WorkspaceTreeScanner.unwrap_metaclaw_bundle(stamped)
        self.assertIsNotNone(base_unwrapped)
        self.assertEqual(stamped_unwrapped, base_unwrapped)

    def test_compute_pack_guard_metadata_caps(self) -> None:
        """Flags 240 KB continuation cap and >300 KB Turn-1 rollback warning."""
        f_a = self.root / "alpha" / "docs" / "a.txt"
        f_b = self.root / "alpha" / "docs" / "b.txt"
        f_a.write_text("a" * 1000, encoding="utf-8")
        f_b.write_text("b" * 2500, encoding="utf-8")
        resolved = [("alpha/docs/a.txt", f_a), ("alpha/docs/b.txt", f_b)]

        small_meta = tasks.PackHeadroomGuard.compute_pack_guard_metadata(
            resolved, [{"bytes": 3600}]
        )
        self.assertEqual(small_meta["total_pack_bytes"], 3600)
        self.assertEqual(small_meta["continuation_cap_bytes"], 245_760)
        self.assertEqual(small_meta["turn1_rollback_guard_bytes"], 307_200)
        self.assertFalse(small_meta["over_continuation_cap"])
        self.assertFalse(small_meta["over_turn1_rollback_guard"])
        self.assertIsNone(small_meta["rollback_warning"])
        self.assertEqual(
            small_meta["constituent_bytes"],
            {"alpha/docs/a.txt": 1000, "alpha/docs/b.txt": 2500},
        )

        mid_meta = tasks.PackHeadroomGuard.compute_pack_guard_metadata(
            resolved, [{"bytes": 260_000}]
        )
        self.assertTrue(mid_meta["over_continuation_cap"])
        self.assertFalse(mid_meta["over_turn1_rollback_guard"])
        self.assertIsNone(mid_meta["rollback_warning"])

        over_meta = tasks.PackHeadroomGuard.compute_pack_guard_metadata(
            resolved, [{"bytes": 320_000}]
        )
        self.assertTrue(over_meta["over_continuation_cap"])
        self.assertTrue(over_meta["over_turn1_rollback_guard"])
        warn = str(over_meta["rollback_warning"] or "")
        self.assertTrue("300 KB" in warn and "240 KB" in warn)
        self.assertFalse("`" in warn)

    def test_build_packed_text_spec_headroom(self) -> None:
        """Builds a padded text pack spec carrying [OO-HEADROOM] and manifest rows."""
        py_rel = "alpha/lib/python/mxy/alpha/Mod.py"
        py_abs = self.root / py_rel
        py_abs.parent.mkdir(parents=True, exist_ok=True)
        py_abs.write_text("class Mod:\n    VALUE = 1\n", encoding="utf-8")

        spec, pack_rel, err = tasks.PackHeadroomGuard.build_packed_text_spec(
            self.paths,
            [(py_rel, py_abs)],
            "mod_pack.txt",
            lambda n: n,
        )
        self.assertIsNone(err)
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(pack_rel, "tasks/data/.packs/mod_pack.txt")
        self.assertEqual(spec["packed_constituent_count"], 1)
        buf = spec["content"]
        needle = "[OO-HEADROOM: 2 / 750L (+748 max net lines)]"
        self.assertTrue(
            needle in buf,
            f"Missing {needle!r} in {len(buf)}B (head={buf[:120]!r})",
        )

    def test_prune_seed_or_handoff_items_routers(self) -> None:
        """Drops root routers when project INTERFACE exists and >180 KB INVENTORY."""
        files = {
            "AGENTS.md": 20_000,
            "WORKSPACE_INTERFACE.md": 160_000,
            "WORKSPACE_INVENTORY.md": 90_000,
            "alpha/docs/AGENTS.md": 4_000,
            "alpha/docs/INTERFACE.md": 140_000,
            "alpha/docs/INVENTORY.md": 50_000,
        }
        resolved = []
        for rel, sz in files.items():
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("x" * sz, encoding="utf-8")
            resolved.append((rel, fp))

        kept, pruned = tasks.PackHeadroomGuard.prune_seed_or_handoff_items(resolved)
        kept_rels = [r for r, _ in kept]
        self.assertEqual(
            kept_rels,
            ["AGENTS.md", "alpha/docs/AGENTS.md", "alpha/docs/INTERFACE.md"],
        )
        self.assertEqual(
            pruned,
            [
                "WORKSPACE_INTERFACE.md",
                "WORKSPACE_INVENTORY.md",
                "alpha/docs/INVENTORY.md",
            ],
        )

        root_only = [
            item for item in resolved if not item[0].startswith("alpha/docs/I")
        ]
        kept_fb, pruned_fb = tasks.PackHeadroomGuard.prune_seed_or_handoff_items(
            root_only
        )
        self.assertEqual(
            [r for r, _ in kept_fb],
            ["AGENTS.md", "WORKSPACE_INTERFACE.md", "alpha/docs/AGENTS.md"],
        )
        self.assertEqual(pruned_fb, ["WORKSPACE_INVENTORY.md"])

    def test_prune_seed_or_handoff_items_cap240k(self) -> None:
        """Trims mirrors and optional files to <=240 KB while keeping active_files."""
        specs = {
            "AGENTS.md": 22_000,
            "config/prompts/profiles/gemini_web.md": 3_600,
            "alpha/docs/AGENTS.md": 4_200,
            "alpha/docs/INTERFACE.md": 130_000,
            "alpha/lib/javascript/mxy/core/Mirror.js": 12_000,
            "alpha/data/bulk_ctx.md": 110_000,
            "alpha/lib/python/mxy/alpha/Active.py": 18_000,
        }
        resolved = []
        for rel, sz in specs.items():
            fp = self.root / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text("y" * sz, encoding="utf-8")
            resolved.append((rel, fp))

        kept, pruned = tasks.PackHeadroomGuard.prune_seed_or_handoff_items(
            resolved,
            active_files=["alpha/lib/python/mxy/alpha/Active.py"],
        )
        kept_rels = [r for r, _ in kept]
        self.assertIn("AGENTS.md", kept_rels)
        self.assertIn("config/prompts/profiles/gemini_web.md", kept_rels)
        self.assertIn("alpha/docs/AGENTS.md", kept_rels)
        self.assertIn("alpha/docs/INTERFACE.md", kept_rels)
        self.assertIn("alpha/lib/python/mxy/alpha/Active.py", kept_rels)
        self.assertNotIn("alpha/lib/javascript/mxy/core/Mirror.js", kept_rels)
        self.assertNotIn("alpha/data/bulk_ctx.md", kept_rels)
        self.assertIn("alpha/data/bulk_ctx.md", pruned)
        kept_bytes = sum(tp.stat().st_size for _, tp in kept)
        self.assertLessEqual(
            kept_bytes, tasks.PackHeadroomGuard.CONTINUATION_CAP_BYTES
        )

    def test_flow_oo_granularity_verifier(self) -> None:
        """Verifies PackHeadroomGuard passes OoGranularityVerifier with 0 issues."""
        verifier = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "PackHeadroomGuard.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/PackHeadroomGuard.py",
            src_p.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
