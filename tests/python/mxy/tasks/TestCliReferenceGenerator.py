"""Unit tests for mxy.tasks.CliReferenceGenerator CLI & Makefile indexing."""

"""Unit tests for mxy.tasks.CliReferenceGenerator CLI & Makefile indexing."""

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

from mxy.core import workspace  # WorkspaceEnvInstaller  # noqa: E402
from mxy.tasks.CliReferenceGenerator import CliReferenceGenerator  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestCliReferenceGenerator(unittest.TestCase):
    """Verifies Python/JS CLI introspection, Makefile parsing, and <= 35 KB caps."""

    def _scaffoldProject(self, root: Path, name: str) -> Path:
        """Create formal {bin,data,docs,lib,tests} directories for a test project."""
        proj_dir = root / name
        for sub in ("bin", "data", "docs", "lib", "tests"):
            (proj_dir / sub).mkdir(parents=True, exist_ok=True)
        return proj_dir

    def test_introspectPythonCli_subparsers(self) -> None:
        """Introspects subparsers, configureParser hooks, and main() safely."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proj = self._scaffoldProject(root, "alpha")
            pkg_dir = proj / "lib" / "python" / "mxy" / "alpha"
            pkg_dir.mkdir(parents=True, exist_ok=True)
            (pkg_dir / "CliHooks.py").write_text(
                '"""Delegated subparser registration helper."""\n\n'
                "import argparse\n\n"
                "def configureParser(sub: argparse._SubParsersAction) -> None:\n"
                '    """Attach export subcommand."""\n'
                '    p = sub.add_parser("export", aliases=["exp"], help="Export records.")\n'
                '    p.add_argument("--format", choices=["json", "csv"], default="json", help="Output format.")\n',
                encoding="utf-8",
            )

            marker_file = root / "must_not_exist.txt"
            cli_builder = proj / "bin" / "alpha_tool.py"
            cli_builder.write_text(
                '"""Zero-CWD alpha management CLI with `backticks` stripped."""\n\n'
                "import argparse\n"
                "from pathlib import Path\n"
                "from mxy.alpha.CliHooks import configureParser\n\n"
                f"DEFAULT_ROOT = Path({str(root)!r})\n\n"
                "def build_parser() -> argparse.ArgumentParser:\n"
                '    p = argparse.ArgumentParser(prog="alpha_tool.py", description="Manage alpha.")\n'
                '    p.add_argument("--projects-root", default=str(DEFAULT_ROOT), metavar="DIR", help="Root dir.")\n'
                '    p.add_argument("-n", "--limit", type=int, default=10, metavar="N", help="Row cap.")\n'
                '    sub = p.add_subparsers(dest="cmd")\n'
                "    configureParser(sub)\n"
                "    return p\n\n"
                "def main() -> int:\n"
                f"    Path({str(marker_file)!r}).write_text('ran', encoding='utf-8')\n"
                "    return 0\n",
                encoding="utf-8",
            )

            cli_cfg = proj / "bin" / "cfg_hook_tool.py"
            cli_cfg.write_text(
                '"""Top-level configureParser hook CLI."""\n\n'
                "import argparse\n\n"
                "def configureParser(parser: argparse.ArgumentParser) -> None:\n"
                '    parser.add_argument("--verify", action="store_true", help="Verify state.")\n',
                encoding="utf-8",
            )

            cli_inline = proj / "bin" / "inline_main.py"
            cli_inline.write_text(
                '"""Inline main() parser CLI."""\n\n'
                "import argparse\n"
                "from pathlib import Path\n\n"
                "def main(argv=None) -> int:\n"
                '    ap = argparse.ArgumentParser(description="Inline runner.")\n'
                '    ap.add_argument("--dry-run", action="store_true", help="Preview only.")\n'
                "    ns = ap.parse_args(argv)\n"
                f"    Path({str(marker_file)!r}).write_text(str(ns), encoding='utf-8')\n"
                '    raise RuntimeError("Main body executed past parse_args!")\n',
                encoding="utf-8",
            )

            gen = CliReferenceGenerator(root)
            spec_b = gen.introspectPythonCli(cli_builder)
            self.assertEqual(spec_b["rel"], "alpha/bin/alpha_tool.py")
            self.assertTrue(chr(96) not in spec_b["summary"])
            opt_labels = [o["label"] for o in spec_b["options"]]
            self.assertIn("--projects-root DIR", opt_labels)
            self.assertIn("-n, --limit N", opt_labels)
            root_opt = next(o for o in spec_b["options"] if "--projects-root" in o["label"])
            self.assertIn("PROJECTS_ROOT", root_opt["meta"])
            self.assertEqual(len(spec_b["subcommands"]), 1)
            sub_exp = spec_b["subcommands"][0]
            self.assertEqual(sub_exp["name"], "export|exp")
            self.assertEqual(sub_exp["help"], "Export records.")
            self.assertIn("choices: json|csv", sub_exp["options"][0]["meta"])

            spec_cfg = gen.introspectPythonCli(cli_cfg)
            self.assertEqual([o["label"] for o in spec_cfg["options"]], ["--verify"])

            spec_in = gen.introspectPythonCli(cli_inline)
            self.assertEqual(spec_in["summary"], "Inline main() parser CLI.")
            self.assertEqual([o["label"] for o in spec_in["options"]], ["--dry-run"])
            self.assertFalse(marker_file.exists())

    def test_introspectPythonCli_astFallback(self) -> None:
        """Falls back to static AST parser extraction when imports are missing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            proj = self._scaffoldProject(root, "beta")
            cli_p = proj / "bin" / "offline_cli.py"
            cli_p.write_text(
                '"""CLI importing an absent external library."""\n\n'
                "import argparse\n"
                "import nonexistent_third_party_pkg_xyz\n\n"
                "def main() -> None:\n"
                "    ap = argparse.ArgumentParser()\n"
                '    ap.add_argument("--bucket", metavar="NAME", help="Target bucket.")\n'
                "    sub = ap.add_subparsers()\n"
                '    sub.add_parser("sync", help="Sync objects.")\n',
                encoding="utf-8",
            )
            gen = CliReferenceGenerator(root)
            spec = gen.introspectPythonCli(cli_p)
            self.assertEqual(spec["summary"], "CLI importing an absent external library.")
            self.assertEqual([o["label"] for o in spec["options"]], ["--bucket NAME"])
            self.assertEqual([s["name"] for s in spec["subcommands"]], ["sync"])

    def test_introspectJsCli_andMakeTargets(self) -> None:
        """Extracts Node parseArgs/argv flags and Makefile phony & %-pattern rules."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "Makefile").write_text(
                ".PHONY: help index \\\n\tbundle\n\n"
                "help: ## Show root help\n\t@true\n"
                "index: ## Refresh CLI and interface indexes\n\t@true\n"
                "rfq-status-%: ## Check RFQ status for project %\n\t@true\n",
                encoding="utf-8",
            )
            (root / ".Makefile.inherit").write_text(
                ".PHONY: help test clean\n"
                "test: ## Run unit tests\n\t@true\n"
                "clean: ## Clean temp artifacts\n\t@true\n",
                encoding="utf-8",
            )
            proj = self._scaffoldProject(root, "webx")
            (proj / "Makefile").write_text(
                "include ../.Makefile.inherit\n\n"
                ".PHONY: sync-configs\n"
                "sync-configs: ## Sync extension prompt JSON\n\t@true\n"
                "seed-%: ## Seed slot %\n\t@true\n",
                encoding="utf-8",
            )
            js_cli = proj / "bin" / "sync_configs.js"
            js_cli.write_text(
                "#!/usr/bin/env node\n"
                "/**\n * Sync prompt templates into MV3 extension data.\n */\n"
                "import { parseArgs } from 'node:util';\n"
                "//   --check          Verify without writing\n"
                "const { values } = parseArgs({\n"
                "  options: {\n"
                "    check: { type: 'boolean', short: 'c' },\n"
                "    out: { type: 'string', short: 'o' },\n"
                "  },\n"
                "});\n"
                "if (process.argv.includes('--dry-run')) process.exit(0);\n",
                encoding="utf-8",
            )

            gen = CliReferenceGenerator(root)
            root_mk = gen.parseMakefileTargets(root / "Makefile")
            t_map = {t["target"]: t for t in root_mk}
            self.assertIn("index", t_map)
            self.assertIn("bundle", t_map)
            self.assertEqual(t_map["rfq-status-%"]["kind"], "pattern")

            js_spec = gen.introspectJsCli(js_cli)
            self.assertEqual(
                js_spec["summary"], "Sync prompt templates into MV3 extension data."
            )
            labels = " | ".join(o["label"] for o in js_spec["options"])
            self.assertTrue("--check" in labels, f"Missing --check in {labels!r}")
            self.assertTrue("-o, --out VALUE" in labels, f"Missing --out in {labels!r}")
            self.assertTrue("--dry-run" in labels, f"Missing --dry-run in {labels!r}")

            cli_p = gen.generateProjectCli("webx")
            doc = cli_p.read_text(encoding="utf-8")
            self.assertTrue(chr(96) not in doc)
            self.assertTrue(
                "make -C webx sync-configs" in doc,
                f"Missing sync-configs in {len(doc)}B (head={doc[:120]!r})",
            )
            self.assertTrue("seed-%" in doc)
            self.assertTrue("Inherited (.Makefile.inherit):" in doc)

    def test_generateWorkspaceCli_capAndIdempotent(self) -> None:
        """Enforces zero backticks, idempotent writes, and <= 35 KB workspace ceiling."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "Makefile").write_text(
                ".PHONY: index\nindex: ## Build indexes\n\t@true\n",
                encoding="utf-8",
            )
            names = []
            for p_idx in range(12):
                p_name = f"proj{p_idx:02d}"
                names.append(p_name)
                p_dir = self._scaffoldProject(root, p_name)
                for s_idx in range(5):
                    (p_dir / "bin" / f"tool_{s_idx}.py").write_text(
                        '"""Synthetic tool with <script> and sha256:abcdef0123456789 stripped."""\n'
                        "import argparse\n\n"
                        "def build_parser() -> argparse.ArgumentParser:\n"
                        "    p = argparse.ArgumentParser()\n"
                        + "".join(
                            f'    p.add_argument("--opt-{k}", metavar="<map>", help="Detailed option help text number {k} for budget testing.")\n'
                            for k in range(10)
                        )
                        + "    return p\n",
                        encoding="utf-8",
                    )

            gen = CliReferenceGenerator(root)
            ws_path = gen.generateWorkspaceCli(names, refresh_project_clis=True)
            self.assertTrue(ws_path.is_file())
            self.assertTrue((root / "proj00" / "docs" / "CLI.md").is_file())

            ws_txt = ws_path.read_text(encoding="utf-8")
            ws_bytes = len(ws_txt.encode("utf-8"))
            self.assertLessEqual(ws_bytes, CliReferenceGenerator.MAX_WORKSPACE_CLI_BYTES)
            self.assertLessEqual(ws_bytes, 35 * 1024)
            self.assertTrue(chr(96) not in ws_txt)
            self.assertTrue("sha256:" not in ws_txt.lower())
            self.assertTrue("<" not in ws_txt and ">" not in ws_txt)
            self.assertTrue(
                "proj00/docs/CLI.md" in ws_txt,
                f"Missing proj00 header in {ws_bytes}B (head={ws_txt[:120]!r})",
            )

            mtime_before = ws_path.stat().st_mtime_ns
            gen.generateWorkspaceCli(names, refresh_project_clis=False)
            self.assertEqual(ws_path.stat().st_mtime_ns, mtime_before)

    def test_renderWrapperSummary_routes(self) -> None:
        """Renders all env/bin/metaxy wrappers, primary targets, and subcommands."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "Makefile").write_text(
                ".PHONY: help\nhelp: ## Root help\n\t@true\n",
                encoding="utf-8",
            )
            gen = CliReferenceGenerator(root)
            doc = gen.renderWorkspaceCli([])

            wrap_hdr = "## 1. Installed CLI Wrappers (env/bin/metaxy & bin/)"
            make_hdr = "## 2. Workspace Root & Shared Make Targets"
            self.assertTrue(
                wrap_hdr in doc,
                f"Missing {wrap_hdr!r} in {len(doc)}B (head={doc[:120]!r})",
            )
            self.assertTrue(
                make_hdr in doc,
                f"Missing {make_hdr!r} in {len(doc)}B (head={doc[:120]!r})",
            )
            self.assertLess(doc.index(wrap_hdr), doc.index(make_hdr))

            for name in workspace.CliWrapperCatalog.NAMED_BINARIES:
                needle = f"- **{name}:**"
                self.assertTrue(
                    needle in doc,
                    f"Missing wrapper {needle!r} in {len(doc)}B (head={doc[:120]!r})",
                )
            for expected in (
                "default: media/bin/media.py",
                "default: tasks/bin/sync_todos.py",
                "serve-api=media/bin/serve_api.py",
                "status=tasks/bin/mxy_services.py (prepends: diagnose)",
                "env=core/bin/install_workspace_env.py",
            ):
                self.assertTrue(
                    expected in doc,
                    f"Missing route {expected!r} in {len(doc)}B (head={doc[:120]!r})",
                )
            self.assertTrue(chr(96) not in doc)
            self.assertTrue("<" not in doc and ">" not in doc)

    def test_flow_ooGranularityBounds(self) -> None:
        """Verifies CliReferenceGenerator stays <= 450L and passes OoGranularityVerifier."""
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        rel = "tasks/lib/python/mxy/tasks/CliReferenceGenerator.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(verifier.inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
