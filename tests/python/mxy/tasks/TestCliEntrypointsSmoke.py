"""Universal Zero-CWD --help subprocess smoke tests across formal bin/* CLIs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCliEntrypointsSmoke(unittest.TestCase):
    """Verifies formal project bin/*.py and bin/*.js CLIs boot with --help."""

    SUBPROCESS_TIMEOUT_SEC = 30
    MAX_WORKERS = 4

    @staticmethod
    def discoverCliScripts(projects_root: Path) -> List[Path]:
        """Discover sorted formal sibling project bin/*.py and bin/*.js CLIs."""
        root = Path(projects_root).expanduser().resolve()
        scripts: List[Path] = []
        for proj in WorkspacePaths.discover_formal_projects(root):
            bin_dir = root / proj / "bin"
            if not bin_dir.is_dir():
                continue
            for pat in ("*.py", "*.js"):
                for cand in bin_dir.glob(pat):
                    if not cand.is_file() or cand.name.startswith("_"):
                        continue
                    scripts.append(cand.resolve())
        return sorted(scripts, key=lambda p: p.as_posix())

    @classmethod
    def runHelpSmoke(
        cls,
        scripts: Sequence[Path],
        projects_root: Path,
        cwd_dir: Path,
        node_bin: str | None = None,
    ) -> List[str]:
        """Execute --help for scripts from cwd_dir and return failure lines."""
        eff_node = node_bin if node_bin is not None else shutil.which("node")
        cache_dir = cwd_dir / ".cli_smoke_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        env: Dict[str, str] = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["MPLCONFIGDIR"] = str(cache_dir)
        env["XDG_CACHE_HOME"] = str(cache_dir)

        def _probeOne(script_path: Path) -> Tuple[str, str | None]:
            rel = script_path.resolve().relative_to(projects_root).as_posix()
            if script_path.suffix.lower() == ".js":
                if not eff_node:
                    return rel, "node binary not found in PATH"
                cmd = [eff_node, str(script_path), "--help"]
            else:
                cmd = [sys.executable, str(script_path), "--help"]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(cwd_dir),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=cls.SUBPROCESS_TIMEOUT_SEC,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return rel, f"timed out after {cls.SUBPROCESS_TIMEOUT_SEC}s"
            except OSError as exc:
                return rel, f"OSError: {exc}"
            if proc.returncode != 0:
                tail = " ".join(
                    ((proc.stderr or "") + " " + (proc.stdout or "")).split()
                )[:220]
                return rel, f"exit={proc.returncode} output={tail!r}"
            return rel, None

        workers = max(1, min(cls.MAX_WORKERS, len(scripts)))
        failures: List[str] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for rel_p, err_msg in pool.map(_probeOne, scripts):
                if err_msg is not None:
                    failures.append(f"{rel_p}: {err_msg}")
        return failures

    def test_discoverCliScripts_syntheticZeroCwd(self) -> None:
        """Accepts Zero-CWD CLIs and flags CWD-coupled or broken parsers."""
        with tempfile.TemporaryDirectory() as ws_tmp, tempfile.TemporaryDirectory() as cwd_tmp:
            ws_root = Path(ws_tmp).resolve()
            isolated_cwd = Path(cwd_tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (ws_root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            (ws_root / "alpha" / "data" / "marker.txt").write_text(
                "ok\n", encoding="utf-8"
            )

            good_py = ws_root / "alpha" / "bin" / "good_cli.py"
            good_py.write_text(
                '"""Zero-CWD synthetic CLI."""\n'
                "import argparse\n"
                "from pathlib import Path\n\n"
                "ROOT = Path(__file__).resolve().parents[2]\n\n"
                "def main() -> int:\n"
                "    assert (ROOT / 'alpha' / 'data' / 'marker.txt').is_file()\n"
                "    ap = argparse.ArgumentParser(description='Good CLI.')\n"
                "    ap.add_argument('--flag', action='store_true', help='Toggle.')\n"
                "    ap.parse_args()\n"
                "    return 0\n\n"
                "if __name__ == '__main__':\n"
                "    raise SystemExit(main())\n",
                encoding="utf-8",
            )
            good_js = ws_root / "alpha" / "bin" / "good_cli.js"
            good_js.write_text(
                "if (process.argv.includes('--help')) {\n"
                "  console.log('Usage: good_cli.js [--help]');\n"
                "  process.exit(0);\n"
                "}\n",
                encoding="utf-8",
            )

            discovered = self.discoverCliScripts(ws_root)
            expected = [good_js.resolve(), good_py.resolve()]
            self.assertEqual(discovered, expected)
            ok_failures = self.runHelpSmoke(discovered, ws_root, isolated_cwd)
            self.assertEqual(ok_failures, [])

            bad_cwd = ws_root / "alpha" / "bin" / "bad_cwd.py"
            bad_cwd.write_text(
                "from pathlib import Path\n"
                "assert (Path.cwd() / 'alpha' / 'data' / 'marker.txt').is_file()\n",
                encoding="utf-8",
            )
            bad_failures = self.runHelpSmoke(
                self.discoverCliScripts(ws_root), ws_root, isolated_cwd
            )
            self.assertEqual(len(bad_failures), 1)
            self.assertTrue(
                bad_failures[0].startswith("alpha/bin/bad_cwd.py:"),
                f"Unexpected failure entry: {bad_failures[0]!r}",
            )

    def test_flow_allWorkspaceCliHelpZeroCwd(self) -> None:
        """Runs --help across all formal workspace bin/*.{py,js} entrypoints."""
        scripts = self.discoverCliScripts(PROJECTS_ROOT)
        self.assertGreater(len(scripts), 10)
        rels = {p.relative_to(PROJECTS_ROOT).as_posix() for p in scripts}
        self.assertTrue("tasks/bin/chatx_sprint.py" in rels)
        self.assertTrue("tasks/bin/bundle_project.py" in rels)

        with tempfile.TemporaryDirectory() as scratch_tmp:
            isolated_cwd = Path(scratch_tmp).resolve()
            failures = self.runHelpSmoke(scripts, PROJECTS_ROOT, isolated_cwd)
            summary = "\n".join(failures[:12])
            self.assertTrue(
                not failures,
                f"{len(failures)}/{len(scripts)} CLI --help smoke failure(s):\n{summary}",
            )

    def test_flow_bundleProjectStreams(self) -> None:
        """Streams and flushes per-project index lines before workspace stitching."""
        import importlib.util
        from unittest.mock import patch
        from mxy import tasks  # InterfaceGenerator, WorkspaceDocStitcher

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "bundle_project.py"
        spec = importlib.util.spec_from_file_location("bundle_project_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            for proj in ("alpha", "beta"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (ws_root / proj / sub).mkdir(parents=True, exist_ok=True)
            events: List[str] = []

            class _FlushRecorder:
                def write(self, text: str) -> int:
                    if text.strip():
                        events.append(text.strip())
                    return len(text)

                def flush(self) -> None:
                    events.append("FLUSH")

            orig_stitch = tasks.WorkspaceDocStitcher.stitchWorkspaceInterface

            def _spy_stitch(self_stitcher, *args, **kwargs):
                events.append("STITCH")
                return orig_stitch(self_stitcher, *args, **kwargs)

            indexer = tasks.InterfaceGenerator(ws_root)
            with (
                patch.object(sys, "stdout", _FlushRecorder()),
                patch.object(
                    tasks.WorkspaceDocStitcher,
                    "stitchWorkspaceInterface",
                    autospec=True,
                    side_effect=_spy_stitch,
                ),
            ):
                mod._run_interface_only(ws_root, indexer, ["alpha", "beta"], all_formal=False)

            self.assertTrue("STITCH" in events, f"Missing STITCH marker in {events[:12]!r}")
            before_stitch = events[: events.index("STITCH")]
            joined = "\n".join(before_stitch)
            self.assertTrue("alpha/docs/INTERFACE.md" in joined)
            self.assertTrue("beta/docs/INVENTORY.md" in joined)
            self.assertGreaterEqual(before_stitch.count("FLUSH"), 6)

    def test_flow_chelaxEntrypoints(self) -> None:
        """Verifies all four chelax_*.py CLIs and tasks/Makefile chelax-serve aliases."""
        import ast
        import importlib.util
        import io
        import json

        bin_dir = PROJECTS_ROOT / "tasks" / "bin"
        chelax_names = (
            "chatx_server.py",
            "chatx_exec.py",
            "chatx_prompt.py",
            "chatx_sprint.py",
        )
        chelax_paths = [bin_dir / name for name in chelax_names]
        for script_p in chelax_paths:
            self.assertTrue(script_p.is_file(), f"Missing {script_p}")
            tree = ast.parse(script_p.read_text(encoding="utf-8"))
            cwd_calls = [
                node for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and (node.func.value.id, node.func.attr) in {("Path", "cwd"), ("os", "getcwd")}
            ]
            self.assertEqual(cwd_calls, [], script_p.name)

        with tempfile.TemporaryDirectory() as cwd_tmp:
            failures = self.runHelpSmoke(chelax_paths, PROJECTS_ROOT, Path(cwd_tmp).resolve())
            self.assertEqual(failures, [], "\n".join(failures))

        for hdr_cli in ()  :
            spec = importlib.util.spec_from_file_location(f"smoke_{hdr_cli}", bin_dir / hdr_cli)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.assertEqual(mod.CLIENT_HEADER, "X-Chelax-Client")
            self.assertEqual(mod.build_parser().prog, hdr_cli)

        sp_spec = importlib.util.spec_from_file_location("smoke_chelax_sprint", bin_dir / "chatx_sprint.py")
        assert sp_spec is not None and sp_spec.loader is not None
        sp_mod = importlib.util.module_from_spec(sp_spec)
        sp_spec.loader.exec_module(sp_mod)
        with tempfile.TemporaryDirectory() as ws_tmp:
            ws_root = Path(ws_tmp).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (ws_root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            buf = io.StringIO()
            rc = sp_mod.main(["--projects-root", str(ws_root), "--json", "list"], stdout=buf)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

        mk_txt = (PROJECTS_ROOT / "tasks" / "Makefile").read_text(encoding="utf-8")
        for target in (
            "chatx-serve:",
            "serve: chatx-serve",
        ):
            self.assertTrue(target in mk_txt, f"Missing {target!r} in tasks/Makefile")

    def test_flow_bundleProjectReceipts(self) -> None:
        """Emits TextTable header, Output: receipts, --force, and honors --quiet."""
        import contextlib
        import importlib.util
        import io

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "bundle_project.py"
        spec = importlib.util.spec_from_file_location("bundle_receipts_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (ws_root / "alpha" / sub).mkdir(parents=True, exist_ok=True)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mod.main(["--projects-root", str(ws_root), "--interface-only", "alpha"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            for needle in ("ARTIFACT", "PATH", "Output: alpha/docs/INTERFACE.md", "Output: WORKSPACE_INTERFACE.md"):
                self.assertTrue(needle in out, f"Missing {needle!r} in {len(out)}B (head={out[:120]!r})")

            f_buf = io.StringIO()
            with contextlib.redirect_stdout(f_buf):
                rc_f = mod.main(["--projects-root", str(ws_root), "--interface-only", "--force", "alpha"])
            self.assertEqual(rc_f, 0)
            self.assertTrue("Output: alpha/docs/INTERFACE.md" in f_buf.getvalue())

            q_buf = io.StringIO()
            with contextlib.redirect_stdout(q_buf):
                rc_q = mod.main(["--projects-root", str(ws_root), "--interface-only", "--quiet", "alpha"])
            self.assertEqual(rc_q, 0)
            self.assertEqual(q_buf.getvalue(), "")

    def test_flow_scanWorkspaceReceipts(self) -> None:
        """Emits TextTable and Output: receipts on -o and --pack, keeping stdout clean."""
        import contextlib
        import importlib.util
        import io

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "scan_workspace.py"
        spec = importlib.util.spec_from_file_location("scan_receipts_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            sample = ws_root / "alpha" / "hello.txt"
            sample.parent.mkdir(parents=True, exist_ok=True)
            sample.write_text("hello world\n", encoding="utf-8")

            scan_out = ws_root / "scan.md"
            buf_o = io.StringIO()
            with contextlib.redirect_stdout(buf_o):
                rc_o = mod.main(["-r", str(ws_root), "-o", str(scan_out)])
            self.assertEqual(rc_o, 0)
            out_o = buf_o.getvalue()
            for needle in ("ACTION", "PATH", "Output: scan.md"):
                self.assertTrue(needle in out_o, f"Missing {needle!r} in {len(out_o)}B (head={out_o[:120]!r})")

            pack_out = ws_root / "bundle.txt"
            buf_p = io.StringIO()
            with contextlib.redirect_stdout(buf_p):
                rc_p = mod.main(["-r", str(ws_root), "--pack", str(pack_out), "alpha/hello.txt"])
            self.assertEqual(rc_p, 0)
            out_p = buf_p.getvalue()
            for needle in ("ACTION", "Output: bundle.txt"):
                self.assertTrue(needle in out_p, f"Missing {needle!r} in {len(out_p)}B (head={out_p[:120]!r})")

            buf_raw = io.StringIO()
            with contextlib.redirect_stdout(buf_raw):
                rc_r = mod.main(["-r", str(ws_root)])
            self.assertEqual(rc_r, 0)
            raw_out = buf_raw.getvalue()
            self.assertTrue("Output:" not in raw_out, f"Unexpected receipt in stdout ({len(raw_out)}B)")

    def test_flow_netDoctorReceipts(self) -> None:
        """Emits TextTable and Output: receipt for --write-pac while preserving --json."""
        import contextlib
        import importlib.util
        import io
        import json
        from unittest.mock import patch

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "net_doctor.py"
        spec = importlib.util.spec_from_file_location("net_doc_receipts_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        fake_report = {"ok": True, "checks": []}
        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            (ws_root / "tasks" / "data" / "network").mkdir(parents=True, exist_ok=True)
            with (
                patch.object(mod.tasks.NetworkEgressDoctor, "runDiagnostics", return_value=fake_report),
                patch.object(mod.tasks.NetworkEgressDoctor, "formatReport", return_value="NET OK\n"),
            ):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = mod.main(["--projects-root", str(ws_root), "--write-pac", "--direct"])
                self.assertEqual(rc, 0)
                out = buf.getvalue()
                for needle in ("ARTIFACT", "MODE", "Output: tasks/data/network/metaclaw_network.pac"):
                    self.assertTrue(needle in out, f"Missing {needle!r} in {len(out)}B (head={out[:120]!r})")

                j_buf = io.StringIO()
                with contextlib.redirect_stdout(j_buf):
                    rc_j = mod.main(["--projects-root", str(ws_root), "--write-pac", "--json"])
                self.assertEqual(rc_j, 0)
                payload = json.loads(j_buf.getvalue())
                self.assertEqual(payload["pac_rel_path"], "tasks/data/network/metaclaw_network.pac")

    def test_flow_bumpVersionReceipts(self) -> None:
        """Emits TextTable and workspace-relative Output: receipts on per-project bump."""
        import contextlib
        import importlib.util
        import io
        import json

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "bump_version.py"
        spec = importlib.util.spec_from_file_location("bump_receipts_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            for rel, body in (
                ("tasks/project.json", {"name": "tasks", "version": "1.0.0"}),
                ("chatx/project.json", {"name": "chatx", "version": "1.0.0"}),
                ("chatx/manifest.json", {"name": "chatx", "version": "1.0.0"}),
                ("chatx/package.json", {"name": "chatx", "version": "1.0.0"}),
                ("chatx/data/gemx_defaults.json", {"version": "1.0.0"}),
            ):
                fp = ws_root / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(json.dumps(body) + "\n", encoding="utf-8")
            bridge_p = ws_root / "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
            bridge_p.parent.mkdir(parents=True, exist_ok=True)
            bridge_p.write_text("BRIDGE_VERSION = '1.0.0'\n", encoding="utf-8")
            gemx_cfg = ws_root / "chatx/lib/javascript/mxy/chatx/GemxConfig.js"
            gemx_cfg.parent.mkdir(parents=True, exist_ok=True)
            gemx_cfg.write_text(
                "export class GemxConfig {\n  static FALLBACK_VERSION = '1.0.0';\n}\n",
                encoding="utf-8",
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mod.main(["--projects-root", str(ws_root), "--project", "tasks", "--bump", "patch"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            for needle in (
                "TARGET",
                "VERSION",
                "Output: tasks/project.json",
                "Output: tasks/lib/python/mxy/tasks/HodoBridgeHandler.py",
            ):
                self.assertTrue(needle in out, f"Missing {needle!r} in {len(out)}B (head={out[:120]!r})")
            self.assertTrue("Output: chatx/manifest.json" not in out)

            chk_buf = io.StringIO()
            with contextlib.redirect_stdout(chk_buf):
                rc_chk = mod.main(["--projects-root", str(ws_root), "--check"])
            self.assertEqual(rc_chk, 0, chk_buf.getvalue())
            self.assertTrue("tasks=1.0.1" in chk_buf.getvalue())
            self.assertTrue("chatx=1.0.0" in chk_buf.getvalue())

    def test_flow_chatxExecReceipts(self) -> None:
        """Prints <= 78-col staged composer item ID and target scope receipts in chatx_exec."""
        import importlib.util
        import io
        from unittest.mock import patch

        cli_path = PROJECTS_ROOT / "tasks" / "bin" / "chatx_exec.py"
        spec = importlib.util.spec_from_file_location("chatx_exec_receipts_mod", cli_path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        fake_http = {
            "ok": True,
            "exit_code": 0,
            "output_bytes": 42,
            "item": {"selector": "#3", "status": "COMPLETED"},
            "composer_item": {
                "item_id": "cmp-0007-abc123",
                "mode": "stage",
                "should_send": False,
                "chat_scope": "/app/exec_receipt_chat",
            },
        }
        with tempfile.TemporaryDirectory() as td:
            ws_root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (ws_root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            out_buf = io.StringIO()
            with patch.object(mod, "_post_exec_http", return_value=fake_http):
                rc = mod.main(
                    ["--projects-root", str(ws_root), "--run", "#3"],
                    stdout=out_buf,
                )
            self.assertEqual(rc, 0)
            lines = [ln for ln in out_buf.getvalue().splitlines() if ln.strip()]
            self.assertTrue(
                any("cmp-0007-abc123" in ln and "/app/exec_receipt_chat" in ln for ln in lines),
                f"Missing staged receipt in {lines!r}",
            )
            for ln in lines:
                self.assertLessEqual(len(ln), 78)

            out_cmd = io.StringIO()
            rc_dir = mod.main(
                [
                    "--projects-root", str(ws_root), "--direct",
                    "--cmd", f"{sys.executable} -c \"print('ok')\"",
                    "--chat-scope", "/app/direct_scope",
                ],
                stdout=out_cmd,
            )
            self.assertEqual(rc_dir, 0)
            dir_lines = [ln for ln in out_cmd.getvalue().splitlines() if ln.strip()]
            self.assertTrue(
                any("[composer cmp-" in ln and "/app/direct_scope" in ln for ln in dir_lines),
                f"Missing direct staged receipt in {dir_lines!r}",
            )
            for ln in dir_lines:
                self.assertLessEqual(len(ln), 78)


if __name__ == "__main__":
    unittest.main()
