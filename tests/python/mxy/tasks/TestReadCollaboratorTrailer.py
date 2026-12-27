"""Unit tests for mxy.tasks.ReadCollaboratorTrailer local imports and 1:1 tests."""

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
from mxy.tasks.ReadCollaboratorTrailer import ReadCollaboratorTrailer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestReadCollaboratorTrailer(unittest.TestCase):
    """Verify local-import resolution, <=20 KB TestClass includes, and 3-line trailer."""

    def test_derive_test_mirror_rel_cases(self) -> None:
        """Verify owned lib/ modules map to 1:1 tests/ paths while synced copies skip."""
        self.assertEqual(
            ReadCollaboratorTrailer.derive_test_mirror_rel(
                "tasks/lib/python/mxy/tasks/CodeValidator.py"
            ),
            "tasks/tests/python/mxy/tasks/TestCodeValidator.py",
        )
        self.assertEqual(
            ReadCollaboratorTrailer.derive_test_mirror_rel(
                "core/lib/javascript/mxy/core/chromex/WorkerTimer.js"
            ),
            "core/tests/javascript/mxy/core/chromex/TestWorkerTimer.js",
        )
        self.assertIsNone(
            ReadCollaboratorTrailer.derive_test_mirror_rel(
                "chatx/lib/javascript/mxy/core/chromex/WorkerTimer.js"
            )
        )
        self.assertIsNone(
            ReadCollaboratorTrailer.derive_test_mirror_rel(
                "tasks/lib/python/mxy/tasks/__init__.py"
            )
        )
        self.assertIsNone(
            ReadCollaboratorTrailer.derive_test_mirror_rel("tasks/docs/AGENTS.md")
        )

    def test_extract_local_imports_py_and_js(self) -> None:
        """Verify Python mxy.* and JS relative ES6 imports resolve with line counts."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for proj in ("alpha", "core"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            dep_py = root / "core" / "lib" / "python" / "mxy" / "core" / "Util.py"
            dep_py.parent.mkdir(parents=True, exist_ok=True)
            dep_py.write_text("class Util:\n    X = 1\n    Y = 2\n", encoding="utf-8")

            svc_py = root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Svc.py"
            svc_py.parent.mkdir(parents=True, exist_ok=True)
            svc_py.write_text(
                "from mxy.core.Util import Util\n\nclass Svc:\n    pass\n",
                encoding="utf-8",
            )
            py_imps = ReadCollaboratorTrailer.extract_local_imports(
                paths, "alpha/lib/python/mxy/alpha/Svc.py", svc_py
            )
            self.assertEqual(
                py_imps, [("core/lib/python/mxy/core/Util.py", 3)]
            )

            peer_js = root / "alpha" / "lib" / "javascript" / "mxy" / "alpha" / "Peer.js"
            peer_js.parent.mkdir(parents=True, exist_ok=True)
            peer_js.write_text("export class Peer {\n  ok() {}\n}\n", encoding="utf-8")
            view_js = root / "alpha" / "lib" / "javascript" / "mxy" / "alpha" / "View.js"
            view_js.write_text(
                'import { Peer } from "./Peer.js";\nexport class View {}\n',
                encoding="utf-8",
            )
            js_imps = ReadCollaboratorTrailer.extract_local_imports(
                paths, "alpha/lib/javascript/mxy/alpha/View.js", view_js
            )
            self.assertEqual(
                js_imps, [("alpha/lib/javascript/mxy/alpha/Peer.js", 3)]
            )

    def test_resolve_auto_test_includes_20kb_cap(self) -> None:
        """Verify existing <=20 KB 1:1 tests auto-include while >20 KB or explicit skip."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            lib_dir = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            tst_dir = root / "alpha" / "tests" / "python" / "mxy" / "alpha"
            lib_dir.mkdir(parents=True, exist_ok=True)
            tst_dir.mkdir(parents=True, exist_ok=True)

            for cls_name in ("Small", "Huge", "Explicit"):
                (lib_dir / f"{cls_name}.py").write_text(
                    f"class {cls_name}:\n    pass\n", encoding="utf-8"
                )
            (tst_dir / "TestSmall.py").write_text(
                "class TestSmall:\n    def test_ok(self):\n        assert 1 == 1\n",
                encoding="utf-8",
            )
            (tst_dir / "TestHuge.py").write_text(
                "# big\n" + ("x = 1\n" * 4000), encoding="utf-8"
            )
            (tst_dir / "TestExplicit.py").write_text(
                "class TestExplicit:\n    pass\n", encoding="utf-8"
            )

            parsed_specs = [
                (
                    "alpha/lib/python/mxy/alpha/Small.py",
                    lib_dir / "Small.py",
                    "Small",
                    "alpha/lib/python/mxy/alpha/Small.py#Small",
                ),
                (
                    "alpha/lib/python/mxy/alpha/Huge.py",
                    lib_dir / "Huge.py",
                    None,
                    "alpha/lib/python/mxy/alpha/Huge.py",
                ),
                (
                    "alpha/lib/python/mxy/alpha/Explicit.py",
                    lib_dir / "Explicit.py",
                    None,
                    "alpha/lib/python/mxy/alpha/Explicit.py",
                ),
                (
                    "alpha/tests/python/mxy/alpha/TestExplicit.py",
                    tst_dir / "TestExplicit.py",
                    None,
                    "alpha/tests/python/mxy/alpha/TestExplicit.py",
                ),
            ]
            includes = ReadCollaboratorTrailer.resolve_auto_test_includes(
                paths, parsed_specs
            )
            self.assertEqual(
                [rel for rel, _p in includes],
                ["alpha/tests/python/mxy/alpha/TestSmall.py"],
            )

    def test_render_trailer_three_lines(self) -> None:
        """Verify render_trailer always emits exactly 3 zero-backtick lines."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            lib_dir = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            lib_dir.mkdir(parents=True, exist_ok=True)
            mod_a = lib_dir / "ModA.py"
            mod_b = lib_dir / "ModB.py"
            mod_b.write_text("class ModB:\n    pass\n", encoding="utf-8")
            mod_a.write_text(
                "from mxy.alpha.ModB import ModB\n\nclass ModA:\n    pass\n",
                encoding="utf-8",
            )

            trailer = ReadCollaboratorTrailer.render_trailer(
                paths,
                [("alpha/lib/python/mxy/alpha/ModA.py", mod_a, None, "alpha/lib/python/mxy/alpha/ModA.py")],
            )
            t_lines = trailer.splitlines()
            self.assertEqual(len(t_lines), 3)
            self.assertNotIn("`", trailer)
            self.assertIn("alpha/lib/python/mxy/alpha/ModB.py (2L)", t_lines[1])
            self.assertIn("alpha/tests/python/mxy/alpha/TestModA.py (MISSING)", t_lines[2])

    def test_extract_top_level_py_imports(self) -> None:
        """Verify top-level extractor skips function-local and TYPE_CHECKING imports."""
        ReadCollaboratorTrailer.clear_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            pkg = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            pkg.mkdir(parents=True, exist_ok=True)
            for name in ("TopPeer", "TryPeer", "LocalPeer", "TypePeer"):
                (pkg / f"{name}.py").write_text(f"class {name}:\n    pass\n", encoding="utf-8")
            src = pkg / "Entry.py"
            src.write_text(
                "from typing import TYPE_CHECKING\n"
                "from .TopPeer import TopPeer\n"
                "try:\n"
                "    from .TryPeer import TryPeer\n"
                "except ImportError:\n"
                "    TryPeer = None\n"
                "if TYPE_CHECKING:\n"
                "    from .TypePeer import TypePeer\n"
                "class Entry:\n"
                "    def run(self) -> None:\n"
                "        from .LocalPeer import LocalPeer\n"
                "        _ = LocalPeer\n",
                encoding="utf-8",
            )
            top = ReadCollaboratorTrailer.extract_top_level_py_imports(paths, src)
            top_rels = [rel for rel, _n in top]
            self.assertEqual(
                top_rels,
                [
                    "alpha/lib/python/mxy/alpha/TopPeer.py",
                    "alpha/lib/python/mxy/alpha/TryPeer.py",
                ],
            )
            all_rels = [
                rel for rel, _n in ReadCollaboratorTrailer.extract_local_imports(
                    paths, "alpha/lib/python/mxy/alpha/Entry.py", src
                )
            ]
            self.assertTrue("alpha/lib/python/mxy/alpha/LocalPeer.py" in all_rels)
            self.assertTrue("alpha/lib/python/mxy/alpha/TypePeer.py" in all_rels)

    def test_extract_top_level_py_imports_cached(self) -> None:
        """Verify mtime/size cache hits and invalidates when source file changes."""
        ReadCollaboratorTrailer.clear_cache()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            pkg = root / "alpha" / "lib" / "python" / "mxy" / "alpha"
            pkg.mkdir(parents=True, exist_ok=True)
            (pkg / "PeerA.py").write_text("class PeerA:\n    pass\n", encoding="utf-8")
            (pkg / "PeerB.py").write_text("class PeerB:\n    pass\n", encoding="utf-8")
            src = pkg / "Mod.py"
            src.write_text("from .PeerA import PeerA\n", encoding="utf-8")
            first = ReadCollaboratorTrailer.extract_top_level_py_imports(paths, src)
            self.assertEqual([r for r, _ in first], ["alpha/lib/python/mxy/alpha/PeerA.py"])
            src.write_text(
                "from .PeerA import PeerA\nfrom .PeerB import PeerB\n",
                encoding="utf-8",
            )
            second = ReadCollaboratorTrailer.extract_top_level_py_imports(paths, src)
            self.assertEqual(
                [r for r, _ in second],
                [
                    "alpha/lib/python/mxy/alpha/PeerA.py",
                    "alpha/lib/python/mxy/alpha/PeerB.py",
                ],
            )
            ReadCollaboratorTrailer.clear_cache()
            self.assertEqual(len(ReadCollaboratorTrailer._IMPORT_CACHE), 0)

    def test_oo_granularity_bounds(self) -> None:
        """Verify ReadCollaboratorTrailer satisfies OoGranularityVerifier bounds."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ReadCollaboratorTrailer.py"
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
