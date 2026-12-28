"""Unit tests for mxy.tasks.OrwStyleVerifier AST import and Option 1B checks."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB = PROJECTS_ROOT / "core" / "lib" / "python"
for _p in (LIB_PYTHON, COMMON_LIB):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mxy import tasks  # noqa: E402


class TestOrwStyleVerifier(unittest.TestCase):
    """Verify module-only import law, sibling isolation, and Option 1B style."""

    def _scaffold_workspace(self, root: Path) -> None:
        """Create synthetic formal projects common, alpha, and beta."""
        for proj in ("core", "alpha", "beta"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / proj / "lib" / "python" / "mxy" / proj).mkdir(
                parents=True, exist_ok=True
            )
            (root / proj / "tests" / "python" / "mxy" / proj).mkdir(
                parents=True, exist_ok=True
            )

    def test_is_pascal_and_camel_case(self) -> None:
        """Verify PascalCase, camelCase, TitleCase acronyms, and class tokens."""
        verifier_cls = tasks.OrwStyleVerifier
        self.assertTrue(verifier_cls.is_pascal_case("BorgWebServer"))
        self.assertTrue(verifier_cls.is_pascal_case("V3Codec"))
        self.assertFalse(verifier_cls.is_pascal_case("Bad_Class"))
        self.assertFalse(verifier_cls.is_pascal_case("lowerStart"))
        self.assertFalse(verifier_cls.is_pascal_case("ALLCAPS"))

        self.assertTrue(verifier_cls.is_camel_case("parseHunks"))
        self.assertTrue(verifier_cls.is_camel_case("sync"))
        self.assertFalse(verifier_cls.is_camel_case("parse_hunks"))
        self.assertFalse(verifier_cls.is_camel_case("PascalMethod"))

        self.assertTrue(verifier_cls.has_title_case_acronyms("PdfReader"))
        self.assertTrue(verifier_cls.has_title_case_acronyms("parseJson"))
        self.assertTrue(verifier_cls.has_title_case_acronyms("V3Codec"))
        self.assertFalse(verifier_cls.has_title_case_acronyms("PDFReader"))
        self.assertFalse(verifier_cls.has_title_case_acronyms("parseJSON"))

        self.assertTrue(verifier_cls.is_class_identifier("BorgWebServer"))
        self.assertTrue(verifier_cls.is_class_identifier("_PrivateHelper"))
        self.assertFalse(verifier_cls.is_class_identifier("workspace"))
        self.assertFalse(verifier_cls.is_class_identifier("MAX_BYTES"))

    def test_inspect_direct_class_imports(self) -> None:
        """Verify cross-pkg module imports and same-pkg sibling imports pass."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            verifier = tasks.OrwStyleVerifier(root)

            clean_src = (
                "from mxy.core import web, workspace\n"
                "from mxy import alpha\n"
                "import mxy.core.archive as _archive\n"
                "from .LocalLeaf import LocalLeaf\n\n"
                "class Node:\n"
                "    def build(self):\n"
                "        return web.BorgWebServer, alpha, _archive, LocalLeaf\n"
            )
            self.assertEqual(
                verifier.inspect_python_source(
                    "alpha/lib/python/mxy/alpha/Node.py", clean_src
                ),
                [],
            )

            init_boot = (
                "from mxy.core.workspace.PackageExports import PackageExports\n"
                "__all__, __getattr__, __dir__ = PackageExports.bind_package(\n"
                "    __name__, __path__, globals(), eager=False\n"
                ")\n"
            )
            self.assertEqual(
                verifier.inspect_python_source(
                    "alpha/lib/python/mxy/alpha/__init__.py", init_boot
                ),
                [],
            )

            bad_src = (
                "from mxy.core.web.BorgWebServer import BorgWebServer\n"
                "from mxy.core.workspace import AtomicFileWriter\n"
                "import mxy.alpha.PeerNode\n"
                "from .sub.ChildLeaf import ChildLeaf\n"
                "from mxy.alpha import LocalLeaf\n"
            )
            violations = verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/Caller.py", bad_src
            )
            codes = [v["code"] for v in violations]
            self.assertEqual(codes, ["DIRECT_CLASS_IMPORT"] * 5)
            self.assertIn("from mxy.core import web", violations[0]["message"])
            self.assertIn(
                "from mxy.core import workspace", violations[1]["message"]
            )
            self.assertIn(
                "from .LocalLeaf import LocalLeaf", violations[4]["message"]
            )

            test_rel_bad = "from .LocalLeaf import LocalLeaf\n"
            test_v = verifier.inspect_python_source(
                "alpha/tests/python/mxy/alpha/TestCaller.py", test_rel_bad
            )
            self.assertEqual([v["code"] for v in test_v], ["DIRECT_CLASS_IMPORT"])

    def test_inspect_cross_project_imports(self) -> None:
        """Verify sibling non-wmc.common imports trigger CROSS_PROJECT_IMPORT."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            verifier = tasks.OrwStyleVerifier(root)

            cross_src = (
                "from mxy.core import workspace\n"
                "from mxy import beta\n"
                "from mxy.beta import storage\n"
                "import mxy.beta.storage as beta_store\n"
            )
            violations = verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/Service.py", cross_src
            )
            self.assertEqual(len(violations), 3)
            self.assertTrue(
                all(v["code"] == "CROSS_PROJECT_IMPORT" for v in violations)
            )

    def test_inspect_option_1b_identifiers(self) -> None:
        """Verify Option 1B casing, TitleCase acronyms, and opt-in length caps."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            soft_verifier = tasks.OrwStyleVerifier(
                root, option_1b_projects=["alpha"]
            )
            strict_verifier = tasks.OrwStyleVerifier(
                root, option_1b_projects=["alpha"], strict_lengths=True
            )

            good_1b = (
                "class DescriptiveConfigurationStore:\n"
                "    def __init__(self, dry_run: bool = False) -> None:\n"
                "        self.dry_run = dry_run\n\n"
                "    def parseJsonPayloadSummary(self) -> bool:\n"
                "        return self._scanTokens()\n\n"
                "    def _scanTokens(self) -> bool:\n"
                "        return self.dry_run\n\n"
                "    def do_GET(self) -> None:\n"
                "        return None\n\n"
                "    def visit_ImportFrom(self, node):\n"
                "        return node\n"
            )
            self.assertEqual(
                soft_verifier.inspect_python_source(
                    "alpha/lib/python/mxy/alpha/Store.py", good_1b
                ),
                [],
            )
            strict_len_v = strict_verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/Store.py", good_1b
            )
            self.assertEqual(
                {v["code"] for v in strict_len_v},
                {"CLASS_NAME_LENGTH", "METHOD_NAME_LENGTH"},
            )

            bad_1b = (
                "class PDFReader:\n"
                "    def snake_case_method(self) -> int:\n"
                "        return 1\n\n"
                "    def parseJSON(self) -> int:\n"
                "        return 2\n\n"
                "class bad_snake_class:\n"
                "    pass\n"
            )
            v_alpha = soft_verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/BadMod.py", bad_1b
            )
            self.assertEqual(
                [v["code"] for v in v_alpha],
                [
                    "CLASS_NAME_STYLE",
                    "METHOD_NAME_STYLE",
                    "METHOD_NAME_STYLE",
                    "CLASS_NAME_STYLE",
                ],
            )
            self.assertEqual(
                soft_verifier.inspect_python_source(
                    "beta/lib/python/mxy/beta/BadMod.py", bad_1b
                ),
                [],
            )

    def test_inspect_stdlib_protocol_overrides(self) -> None:
        """Exempt HTMLParser.handle_*, HTTP do_*/log_message, & TestCase setUp*/tearDown*."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            verifier = tasks.OrwStyleVerifier(
                root, option_1b_projects=["alpha"], strict_lengths=True
            )

            stdlib_src = (
                "from html.parser import HTMLParser\n"
                "from http.server import BaseHTTPRequestHandler\n"
                "import unittest\n\n"
                "class PageParser(HTMLParser):\n"
                "    def handle_starttag(self, tag, attrs) -> None:\n"
                "        return None\n"
                "    def handle_endtag(self, tag) -> None:\n"
                "        return None\n"
                "    def handle_startendtag(self, tag, attrs) -> None:\n"
                "        return None\n"
                "    def handle_data(self, data) -> None:\n"
                "        return None\n"
                "    def handle_entityref(self, name) -> None:\n"
                "        return None\n"
                "    def handle_charref(self, name) -> None:\n"
                "        return None\n"
                "    def handle_comment(self, data) -> None:\n"
                "        return None\n"
                "    def handle_custom_directive(self, data) -> None:\n"
                "        return None\n\n"
                "class BridgeRoute(BaseHTTPRequestHandler):\n"
                "    def do_GET(self) -> None:\n"
                "        return None\n"
                "    def do_POST(self) -> None:\n"
                "        return None\n"
                "    def do_DELETE(self) -> None:\n"
                "        return None\n"
                "    def log_message(self, fmt: str, *args) -> None:\n"
                "        return None\n\n"
                "class BaseHarness(unittest.TestCase):\n"
                "    @classmethod\n"
                "    def setUpClass(cls) -> None:\n"
                "        return None\n"
                "    @classmethod\n"
                "    def tearDownClass(cls) -> None:\n"
                "        return None\n"
                "    def setUp(self) -> None:\n"
                "        return None\n"
                "    def tearDown(self) -> None:\n"
                "        return None\n"
                "    def setUpHTTPFixtureEnvironment(self) -> None:\n"
                "        return None\n"
                "    def tearDown_temp_resources(self) -> None:\n"
                "        return None\n"
            )
            self.assertEqual(
                verifier.inspect_python_source(
                    "alpha/lib/python/mxy/alpha/Protocols.py", stdlib_src
                ),
                [],
            )

            non_stdlib_bad = (
                "class PlainService:\n"
                "    def handle_custom_work(self) -> int:\n"
                "        return 1\n"
                "    def setup_snake(self) -> int:\n"
                "        return 2\n"
                "    def do_snake_task(self) -> int:\n"
                "        return 3\n"
            )
            bad_v = verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/PlainService.py", non_stdlib_bad
            )
            self.assertEqual(
                [v["symbol"] for v in bad_v],
                [
                    "PlainService.handle_custom_work",
                    "PlainService.setup_snake",
                    "PlainService.do_snake_task",
                ],
            )

    def test_verify_projects_and_run_cli(self) -> None:
        """Verify project.json opt-in, --files filter, and CLI exit codes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            (root / "alpha" / "project.json").write_text(
                json.dumps({"name": "alpha", "version": "0.1.0", "style": {"option_1b": True}}),
                encoding="utf-8",
            )
            good_py = root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Store.py"
            good_py.write_text(
                "from mxy.core import workspace\n\n"
                "class Store:\n"
                "    def readData(self):\n"
                "        return workspace.AtomicFileWriter\n",
                encoding="utf-8",
            )
            bad_py = root / "beta" / "lib" / "python" / "mxy" / "beta" / "Legacy.py"
            bad_py.write_text(
                "from mxy.core.web.BorgWebServer import BorgWebServer\n",
                encoding="utf-8",
            )

            verifier = tasks.OrwStyleVerifier(root)
            self.assertIn("alpha", verifier.load_opted_in_projects())

            opted_res = verifier.verify_projects(all_projects=True, opted_in_only=True)
            self.assertTrue(opted_res["ok"])
            self.assertEqual(opted_res["projects"], ["alpha"])
            self.assertIn("[OK]", tasks.OrwStyleVerifier.format_report(opted_res))

            inc_res = verifier.verify_projects(
                project_names=["beta"],
                only_files=["beta/lib/python/mxy/beta/Legacy.py"],
            )
            self.assertFalse(inc_res["ok"])
            self.assertEqual(inc_res["failed_projects"], ["beta"])
            self.assertIn("[FAIL]", tasks.OrwStyleVerifier.format_report(inc_res))

            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc_ok = tasks.OrwStyleVerifier.run_cli(
                    ["--projects-root", str(root), "alpha"]
                )
            self.assertEqual(rc_ok, 0)
            self.assertIn("[OK]", out_buf.getvalue())

            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_fail = tasks.OrwStyleVerifier.run_cli(
                    ["--projects-root", str(root), "beta"]
                )
            self.assertEqual(rc_fail, 1)
            self.assertIn("DIRECT_CLASS_IMPORT", err_buf.getvalue())

    def test_verify_projects_venv(self) -> None:
        """Prune .venv/dot trees and restrict Option 1B to <proj>/lib/ paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self._scaffold_workspace(root)
            (root / "alpha" / "project.json").write_text(
                json.dumps(
                    {
                        "name": "alpha",
                        "version": "0.1.0",
                        "style": {"option_1b": True},
                    }
                ),
                encoding="utf-8",
            )
            clean_lib = (
                root / "alpha" / "lib" / "python" / "mxy" / "alpha" / "Node.py"
            )
            clean_lib.write_text(
                "class Node:\n"
                "    def runCheck(self) -> bool:\n"
                "        return True\n",
                encoding="utf-8",
            )
            bad_vendor_src = (
                "from mxy.beta.Foreign import Foreign\n\n"
                "class bad_vendor_cls:\n"
                "    def snake_vendor_fn(self) -> int:\n"
                "        return 1\n"
            )
            venv_py = (
                root
                / "alpha"
                / "bin"
                / ".venv"
                / "lib"
                / "python3.14"
                / "site-packages"
                / "pkg"
                / "vendor.py"
            )
            venv_py.parent.mkdir(parents=True, exist_ok=True)
            venv_py.write_text(bad_vendor_src, encoding="utf-8")

            plain_venv_py = (
                root / "alpha" / "bin" / "venv" / "lib" / "vendor_two.py"
            )
            plain_venv_py.parent.mkdir(parents=True, exist_ok=True)
            plain_venv_py.write_text(bad_vendor_src, encoding="utf-8")

            hidden_py = root / "alpha" / "lib" / ".versions" / "old_mod.py"
            hidden_py.parent.mkdir(parents=True, exist_ok=True)
            hidden_py.write_text(bad_vendor_src, encoding="utf-8")

            verifier = tasks.OrwStyleVerifier(root)
            res = verifier.verify_projects(project_names=["alpha"])
            self.assertTrue(res["ok"])
            self.assertEqual(res["checked_files"], 1)

            non_lib_src = (
                "class snake_helper_cls:\n"
                "    def snake_helper_fn(self) -> int:\n"
                "        return 2\n"
            )
            self.assertEqual(
                verifier.inspect_python_source(
                    "alpha/bin/.venv/lib/python3.14/site-packages/mod.py",
                    non_lib_src,
                ),
                [],
            )
            lib_v = verifier.inspect_python_source(
                "alpha/lib/python/mxy/alpha/Bad.py",
                non_lib_src,
            )
            self.assertEqual(
                [v["code"] for v in lib_v],
                ["CLASS_NAME_STYLE", "METHOD_NAME_STYLE"],
            )

    def test_self_compliance_and_oo_bounds(self) -> None:
        """Verify OrwStyleVerifier and OoGranularityVerifier pass on B4 files."""
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        lib_file = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "OrwStyleVerifier.py"
        test_file = Path(__file__).resolve()
        self.assertEqual(orw.verify_file(lib_file), [])
        self.assertEqual(orw.verify_file(test_file), [])
        self.assertEqual(oo.verify_file(lib_file), [])


if __name__ == "__main__":
    unittest.main()
