"""Unit tests for mxy.tasks.ProbeSeatbeltExecutor SBPL, bwrap, Windows AST, & OO bounds."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.ProbeSeatbeltExecutor import ProbeSeatbeltExecutor  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestProbeSeatbeltExecutor(unittest.TestCase):
    """Verifies SBPL generation, DEVNULL stdin, Linux/Windows seams, and OO bounds."""

    def test_build_seatbelt_profile_and_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td).resolve()
            ro_src = tmp_dir / "ro_src"
            ro_src.mkdir(parents=True, exist_ok=True)
            (ro_src / "sa_key.json").write_text('{"type":"service_account"}\n', encoding="utf-8")
            (ro_src / "probe_meta.json").write_text(
                '{"default_project":"hcip-ro-1"}\n', encoding="utf-8"
            )

            profile = ProbeSeatbeltExecutor.build_seatbelt_profile(
                allowed_tmp_dir=tmp_dir,
                include_net_deny=True,
                allow_localhost_net=True,
                extra_allow_read_paths=("/opt/custom/bin", str(Path.home() / ".ssh")),
            )
            self.assertIn("(deny file-write*)", profile)
            self.assertIn('(allow network-outbound (remote ip "localhost:*"))', profile)
            self.assertIn('/opt/custom/bin"', profile)
            self.assertNotIn(f'(allow file-read* (subpath "{Path.home()}/.ssh"))', profile)

            env = ProbeSeatbeltExecutor.build_sanitized_env(
                tmp_dir=tmp_dir,
                default_spec=ProbeRunner.DEFAULT_ALLOWLIST_SPEC,
                seatbelt_active=True,
                extra_path_dirs=["/opt/custom/bin"],
            )
            self.assertEqual(env[ProbeSeatbeltExecutor.SEATBELT_ACTIVE_ENV], "1")
            ProbeSeatbeltExecutor.stage_gcloud_ro_env(ro_src, tmp_dir, env)
            self.assertEqual(env["CLOUDSDK_CORE_PROJECT"], "hcip-ro-1")
            self.assertTrue(Path(env["CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE"]).is_file())

            raw_secret = "API_KEY=supersecretvalue123 ya29.abcdef0123456789abcdef " + ("z" * 26000)
            sanitized, truncated = ProbeSeatbeltExecutor.sanitize_and_cap_output(raw_secret)
            self.assertTrue(truncated)
            self.assertIn("<REDACTED_SECRET>", sanitized)
            self.assertIn("ya29.<REDACTED_OAUTH_TOKEN>", sanitized)

    def test_execute_cmd_step_forces_devnull(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            runner = ProbeRunner(paths, allow_unsandboxed_fallback=True)
            fake_sb = root / "fake_sandbox_exec"
            fake_sb.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_sb.chmod(0o755)
            runner.sandbox_bin = fake_sb

            seen_stdin = []

            def _fake_run(argv, **kwargs):
                seen_stdin.append(kwargs.get("stdin"))
                return subprocess.CompletedProcess(argv, 0, stdout="ok-eof\n", stderr="")

            class _FreshCacheOwner:
                pass

            with mock.patch("subprocess.run", side_effect=_fake_run):
                self.assertTrue(
                    ProbeSeatbeltExecutor.can_apply_seatbelt(fake_sb, cache_owner=_FreshCacheOwner)
                )
                self.assertTrue(
                    ProbeSeatbeltExecutor.supports_seatbelt_net_clause(
                        fake_sb, cache_owner=_FreshCacheOwner
                    )
                )
                self.assertTrue(
                    ProbeSeatbeltExecutor.supports_seatbelt_signal_clause(
                        fake_sb, cache_owner=_FreshCacheOwner
                    )
                )
                step_res, err = ProbeSeatbeltExecutor.execute_cmd_step(
                    runner=runner,
                    idx=1,
                    effective_cmd="pwd",
                    recheck={"uses_shell_syntax": False, "exec_profile": ProbeRunner.PROFILE_LOCAL_STRICT},
                    resolved_cwd=root,
                    sandbox_active=False,
                    inherited_seatbelt=False,
                    extra_deny=(),
                    timeout_sec=5.0,
                )

            self.assertIsNone(err)
            assert step_res is not None
            self.assertEqual(step_res["output"], "ok-eof")
            self.assertGreaterEqual(len(seen_stdin), 4)
            for st_arg in seen_stdin:
                self.assertEqual(st_arg, subprocess.DEVNULL)

    def test_execute_cmd_step_windows_and_linux(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            runner = ProbeRunner(paths, allow_unsandboxed_fallback=True)

            win_adp = OsPlatformAdapter(
                "win32",
                environ={"SYSTEMROOT": r"C:\Windows", "COMSPEC": r"C:\Windows\System32\cmd.exe"},
            )
            runner.os_adapter = win_adp
            win_env = ProbeSeatbeltExecutor.build_sanitized_env(
                root, ProbeRunner.DEFAULT_ALLOWLIST_SPEC, os_adapter=win_adp
            )
            self.assertEqual(win_env["SYSTEMROOT"], r"C:\Windows")
            sh_argv = ProbeSeatbeltExecutor.prepare_exec_argv(
                "dir", True, win_env, os_adapter=win_adp
            )
            self.assertEqual(sh_argv[0], r"C:\Windows\System32\cmd.exe")

            blocked_res, blocked_err = ProbeSeatbeltExecutor.execute_cmd_step(
                runner=runner,
                idx=1,
                effective_cmd="python3 -c \"open('bad.txt', 'w')\"",
                recheck={"uses_shell_syntax": False, "exec_profile": ProbeRunner.PROFILE_LOCAL_STRICT},
                resolved_cwd=root,
                sandbox_active=True,
                inherited_seatbelt=False,
                extra_deny=(),
                timeout_sec=5.0,
                sandbox_mode=OsPlatformAdapter.MODE_WINDOWS_AST,
            )
            self.assertIsNone(blocked_err)
            assert blocked_res is not None
            self.assertEqual(blocked_res["returncode"], 126)
            self.assertIn("AST READONLY BLOCKED", blocked_res["output"])

            captured_bwrap = []
            lin_adp = OsPlatformAdapter(
                "linux",
                which_fn=lambda n, **_k: f"/usr/bin/{n}",
            )
            runner.os_adapter = lin_adp

            def _fake_bwrap_run(argv, **_kw):
                captured_bwrap.append(list(argv))
                return subprocess.CompletedProcess(argv, 0, stdout="linux-ok\n", stderr="")

            with mock.patch("subprocess.run", side_effect=_fake_bwrap_run):
                lin_res, lin_err = ProbeSeatbeltExecutor.execute_cmd_step(
                    runner=runner,
                    idx=2,
                    effective_cmd="python3 -c \"print(1+1)\"",
                    recheck={"uses_shell_syntax": False, "exec_profile": ProbeRunner.PROFILE_LOCAL_STRICT},
                    resolved_cwd=root,
                    sandbox_active=True,
                    inherited_seatbelt=False,
                    extra_deny=(),
                    timeout_sec=5.0,
                    sandbox_mode=OsPlatformAdapter.MODE_LINUX_BWRAP,
                )
            self.assertIsNone(lin_err)
            assert lin_res is not None
            self.assertEqual(lin_res["output"], "linux-ok")
            self.assertEqual(captured_bwrap[0][0], "/usr/bin/bwrap")

    def test_flow_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProbeSeatbeltExecutor.py"
        )
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/ProbeSeatbeltExecutor.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])

    def test_prepare_exec_argv_prefers_venv_python(self) -> None:
        """Verify Seatbelt env and argv prefer lexical VIRTUAL_ENV or .venv python3."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            venv_bin = root / ".venv" / "bin"
            venv_bin.mkdir(parents=True, exist_ok=True)
            real_py = root / "sys_bin" / "python3.14"
            real_py.parent.mkdir(parents=True, exist_ok=True)
            real_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            real_py.chmod(0o755)
            venv_py = venv_bin / "python3"
            venv_py.symlink_to(real_py)

            with mock.patch.dict("os.environ", {"VIRTUAL_ENV": str(root / ".venv")}, clear=False):
                env = ProbeSeatbeltExecutor.build_sanitized_env(
                    tmp_dir=root,
                    default_spec=ProbeRunner.DEFAULT_ALLOWLIST_SPEC,
                    seatbelt_active=True,
                )
                self.assertEqual(env["PATH"].split(":")[0], str(venv_bin))
                argv = ProbeSeatbeltExecutor.prepare_exec_argv(
                    "python3 -c 'print(1)'", False, env, cwd=root
                )
                self.assertEqual(argv[0], str(venv_py))

            with mock.patch.dict("os.environ", {"VIRTUAL_ENV": ""}, clear=False):
                with mock.patch.object(sys, "executable", "/usr/bin/python3"):
                    with mock.patch.object(sys, "prefix", "/usr"):
                        with mock.patch.object(sys, "base_prefix", "/usr"):
                            argv_cwd = ProbeSeatbeltExecutor.prepare_exec_argv(
                                "python3 -V", False, {"PATH": "/usr/bin"}, cwd=root
                            )
            self.assertEqual(argv_cwd[0], str(venv_py))

    def test_build_sanitized_env_venv(self) -> None:
        """Verify sanitized PATH prepends lexical and resolved sys.executable dirs uniquely."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            venv_bin = root / ".venv" / "bin"
            venv_bin.mkdir(parents=True, exist_ok=True)
            real_bin = root / "brew_bin"
            real_bin.mkdir(parents=True, exist_ok=True)
            real_py = real_bin / "python3.14"
            real_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            real_py.chmod(0o755)
            venv_py = venv_bin / "python3"
            venv_py.symlink_to(real_py)

            with mock.patch.dict("os.environ", {"VIRTUAL_ENV": ""}, clear=False):
                with mock.patch.object(sys, "executable", str(venv_py)):
                    with mock.patch.object(sys, "prefix", str(root / ".venv")):
                        with mock.patch.object(sys, "base_prefix", str(root)):
                            env = ProbeSeatbeltExecutor.build_sanitized_env(
                                tmp_dir=root,
                                default_spec=ProbeRunner.DEFAULT_ALLOWLIST_SPEC,
                                extra_path_dirs=[str(venv_bin), "/usr/bin", str(real_bin)],
                            )
            parts = env["PATH"].split(os.pathsep)
            self.assertEqual(parts[0], str(venv_bin))
            self.assertEqual(parts[1], str(real_bin))
            self.assertEqual(len(parts), len(set(parts)))
            self.assertLess(parts.index(str(venv_bin)), parts.index("/usr/bin"))


if __name__ == "__main__":
    unittest.main()
