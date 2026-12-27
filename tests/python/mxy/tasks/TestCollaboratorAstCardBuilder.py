"""Unit tests for mxy.tasks.CollaboratorAstCardBuilder AST cards and cycle checks."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
for _lib in (PROJECT_ROOT / "lib" / "python", PROJECTS_ROOT / "core" / "lib" / "python"):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.CollaboratorAstCardBuilder import CollaboratorAstCardBuilder  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OrwStyleVerifier import OrwStyleVerifier  # noqa: E402
from mxy.tasks.ReadCollaboratorTrailer import ReadCollaboratorTrailer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCollaboratorAstCardBuilder(unittest.TestCase):
    """Verify mtime-cached 1-line AST collaborator cards and circular-import warnings."""

    def setUp(self) -> None:
        """Create an isolated temporary formal project tree and clear AST caches."""
        CollaboratorAstCardBuilder.clear_cache()
        ReadCollaboratorTrailer.clear_cache()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        for proj in ("alpha", "core"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root)
        self.pkg = self.root / "alpha" / "lib" / "python" / "mxy" / "alpha"
        self.pkg.mkdir(parents=True, exist_ok=True)
        (self.pkg / "__init__.py").write_text(
            "from mxy.core.workspace.PackageExports import PackageExports\n",
            encoding="utf-8",
        )
        self.builder = CollaboratorAstCardBuilder(self.paths)

    def tearDown(self) -> None:
        """Remove isolated temporary directory."""
        self._tmp.cleanup()

    def test_summarize_file_card(self) -> None:
        """Verify 1-line AST card lists constants, __init__, self, cls, & staticmethod."""
        peer = self.pkg / "PeerSvc.py"
        peer.write_text(
            "class PeerSvc:\n"
            "    MAX_RETRIES = 3\n"
            "    TAG: str = 'v1'\n"
            "    _SECRET = 9\n"
            "    def __init__(self, root, dry=False):\n"
            "        self.root = root\n"
            "    def run(self, task_id):\n"
            "        return task_id\n"
            "    @classmethod\n"
            "    def build(cls, cfg):\n"
            "        return cls(cfg)\n"
            "    @staticmethod\n"
            "    def parse(raw):\n"
            "        return raw\n"
            "    def _private(self):\n"
            "        return None\n",
            encoding="utf-8",
        )
        rel = "alpha/lib/python/mxy/alpha/PeerSvc.py"
        card = CollaboratorAstCardBuilder.summarize_file_card(self.paths, rel)
        self.assertIsNotNone(card)
        assert card is not None
        line = card["card_line"]
        self.assertTrue("MAX_RETRIES=3" in line, f"Missing constant in {line!r}")
        self.assertTrue("TAG='v1'" in line, f"Missing annotated constant in {line!r}")
        self.assertFalse("_SECRET" in line, f"Leaked private const in {line!r}")
        self.assertTrue("__init__(self, root, dry=False)" in line, f"Missing __init__ in {line!r}")
        self.assertTrue("run(self, task_id)" in line, f"Missing self method in {line!r}")
        self.assertTrue("@classmethod build(cls, cfg)" in line, f"Missing cls tag in {line!r}")
        self.assertTrue("@staticmethod parse(raw)" in line, f"Missing staticmethod in {line!r}")
        self.assertFalse("_private" in line, f"Leaked private method in {line!r}")
        self.assertFalse("`" in line)

    def test_summarize_file_card_cached(self) -> None:
        """Verify AST card cache hits on warm calls and refreshes on file edit."""
        peer = self.pkg / "CachePeer.py"
        peer.write_text("class CachePeer:\n    A = 1\n    def alpha(self):\n        pass\n", encoding="utf-8")
        rel = "alpha/lib/python/mxy/alpha/CachePeer.py"
        first = CollaboratorAstCardBuilder.summarize_file_card(self.paths, rel)
        self.assertIsNotNone(first)
        assert first is not None
        self.assertTrue("alpha(self)" in first["card_line"])
        peer.write_text("class CachePeer:\n    A = 2\n    def beta(self, x):\n        return x\n", encoding="utf-8")
        second = CollaboratorAstCardBuilder.summarize_file_card(self.paths, rel)
        self.assertIsNotNone(second)
        assert second is not None
        self.assertTrue("beta(self, x)" in second["card_line"])
        self.assertTrue("A=2" in second["card_line"])

    def test_collect_cards(self) -> None:
        """Verify imports and prompt names emit cards while hydrated files skip."""
        (self.pkg / "ImportedPeer.py").write_text(
            "class ImportedPeer:\n    def ping(self):\n        return True\n", encoding="utf-8"
        )
        (self.pkg / "PromptPeer.py").write_text(
            "class PromptPeer:\n    @classmethod\n    def load(cls):\n        return cls()\n", encoding="utf-8"
        )
        (self.pkg / "HydratedPeer.py").write_text(
            "class HydratedPeer:\n    def ok(self):\n        return True\n", encoding="utf-8"
        )
        (self.pkg / "Target.py").write_text(
            "from .ImportedPeer import ImportedPeer\n"
            "from .HydratedPeer import HydratedPeer\n"
            "class Target:\n    pass\n",
            encoding="utf-8",
        )
        cards = self.builder.collect_cards(
            ["alpha/lib/python/mxy/alpha/Target.py"],
            batch_prompt="Wire PromptPeer and HydratedPeer cleanly.",
            active_kv_files=["alpha/lib/python/mxy/alpha/HydratedPeer.py"],
        )
        rels = [c["rel_path"] for c in cards]
        self.assertEqual(
            rels,
            [
                "alpha/lib/python/mxy/alpha/ImportedPeer.py",
                "alpha/lib/python/mxy/alpha/PromptPeer.py",
            ],
        )

    def test_detect_import_cycles(self) -> None:
        """Verify sibling top-level import triggers cycle risk while local import does not."""
        (self.pkg / "TargetMod.py").write_text("class TargetMod:\n    pass\n", encoding="utf-8")
        (self.pkg / "TopCaller.py").write_text(
            "from .TargetMod import TargetMod\nclass TopCaller:\n    pass\n", encoding="utf-8"
        )
        (self.pkg / "SafeCaller.py").write_text(
            "class SafeCaller:\n    def run(self):\n        from .TargetMod import TargetMod\n        return TargetMod\n",
            encoding="utf-8",
        )
        warns = self.builder.detect_import_cycles(["alpha/lib/python/mxy/alpha/TargetMod.py"])
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["code"], CollaboratorAstCardBuilder.CYCLE_WARNING_CODE)
        self.assertEqual(warns[0]["sibling_file"], "alpha/lib/python/mxy/alpha/TopCaller.py")
        self.assertTrue(warns[0]["lazy_package_exports"])
        self.assertTrue("PackageExports" in warns[0]["message"])

    def test_format_markdown(self) -> None:
        """Verify zero-backtick Markdown output contains cards and cycle headers."""
        md = CollaboratorAstCardBuilder.format_markdown(
            [{"card_line": "alpha/lib/python/mxy/alpha/P.py (P, 10L): run(self)"}],
            [{"code": CollaboratorAstCardBuilder.CYCLE_WARNING_CODE, "message": "Cycle risk."}],
        )
        self.assertFalse("`" in md)
        self.assertTrue("### Unhydrated Collaborator AST Cards" in md)
        self.assertTrue("### Intra-Package Import Cycle Warnings" in md)
        self.assertTrue("Cycle risk." in md)

    def test_flow_oo_compliance(self) -> None:
        """Verify CollaboratorAstCardBuilder passes OO and OrwStyle checks."""
        src_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "CollaboratorAstCardBuilder.py"
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).verify_file(src_p), [])
        self.assertEqual(OrwStyleVerifier(PROJECTS_ROOT).verify_file(src_p), [])


if __name__ == "__main__":
    unittest.main()
