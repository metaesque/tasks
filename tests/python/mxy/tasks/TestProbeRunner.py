"""Unit tests for mxy.tasks.ProbeRunner jailed pipelines, loopback, continuations, & PATH."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.ProbeRunner import ProbeRunner  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestProbeRunner(unittest.TestCase):
    """Verifies [PROBE] tier classification, 24-step cap, 1-round default, continuations, & Seatbelt."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "tasks", "chatx", "hcip_sim"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        (self.root / "tasks" / "bin" / "run_tests.py").write_text("# runner\n", encoding="utf-8")
        (self.root / "tasks" / "data" / "sample.txt").write_text(
            "hello-probe-world\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.runner = ProbeRunner(self.paths, allow_unsandboxed_fallback=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_and_classify_auto_safe_approval_catastrophic_and_ask_steps(self) -> None:
        c_git = self.runner.classify_command("git status -sb")
        self.assertEqual(c_git["tier"], ProbeRunner.TIER_AUTO_SAFE)

        c_tests = self.runner.classify_command("python3 tasks/bin/run_tests.py --no-log -q todo")
        self.assertEqual(c_tests["tier"], ProbeRunner.TIER_AUTO_SAFE)
        self.assertEqual(c_tests["exec_profile"], ProbeRunner.PROFILE_LOCALHOST_LOOPBACK)

        c_ts = self.runner.classify_command("tailscale status")
        self.assertEqual(c_ts["tier"], ProbeRunner.TIER_AUTO_SAFE)
        self.assertEqual(c_ts["exec_profile"], ProbeRunner.PROFILE_DAEMON_SOCKET)

        c_dig = self.runner.classify_command("dig +short metarotica.com A")
        self.assertEqual(c_dig["tier"], ProbeRunner.TIER_AUTO_SAFE)
        self.assertEqual(c_dig["exec_profile"], ProbeRunner.PROFILE_NET_RO)

        c_docker_ro = self.runner.classify_command("docker ps --format '{{.Names}}'")
        self.assertEqual(c_docker_ro["tier"], ProbeRunner.TIER_AUTO_SAFE)
        self.assertEqual(c_docker_ro["exec_profile"], ProbeRunner.PROFILE_DAEMON_SOCKET)

        c_docker_mut = self.runner.classify_command("docker rm -f metamedia")
        self.assertEqual(c_docker_mut["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        c_git_rm = self.runner.classify_command("git rm -f obsolete.py")
        self.assertEqual(c_git_rm["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        c_branch_mut = self.runner.classify_command("git branch new-feature")
        self.assertEqual(c_branch_mut["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        c_pipe = self.runner.classify_command("lsof -nP -iTCP:8766 | head -n 5")
        self.assertEqual(c_pipe["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)
        self.assertTrue(c_pipe["uses_shell_syntax"])

        c_py_inline = self.runner.classify_command('python3 -c "print(42)"')
        self.assertEqual(c_py_inline["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        c_cat = self.runner.classify_command("sudo rm -rf /tmp/something")
        self.assertEqual(c_cat["tier"], ProbeRunner.TIER_CATASTROPHIC_RISK)

        c_chained_rm = self.runner.classify_command("echo ok && rm -rf /tmp/something")
        self.assertEqual(c_chained_rm["tier"], ProbeRunner.TIER_CATASTROPHIC_RISK)

        c_bin_rm = self.runner.classify_command("/bin/rm -f /tmp/something")
        self.assertEqual(c_bin_rm["tier"], ProbeRunner.TIER_CATASTROPHIC_RISK)

        mixed_block = (
            "# H1: Inspect sample data\n"
            "# H2: Check visual layout\n"
            "cwd: tasks\n"
            'cmd: python3 -c "print(123)"\n'
            "ask: Does the GemX HUD overlap the top-right avatar?\n"
        )
        parsed = self.runner.parse_probe_block(mixed_block)
        self.assertTrue(parsed["ok"])
        self.assertFalse(parsed["auto_executable"])
        self.assertEqual(parsed["cwd_rel"], "tasks")
        self.assertEqual(len(parsed["hypotheses"]), 2)
        self.assertEqual(parsed["steps"][0]["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)
        self.assertEqual(parsed["steps"][1]["kind"], "ASK")
        self.assertEqual(parsed["steps"][1]["tier"], ProbeRunner.TIER_HUMAN)

        escape_block = "cwd: ../../outside\ncmd: ls\n"
        bad_parsed = self.runner.parse_probe_block(escape_block)
        self.assertFalse(bad_parsed["ok"])

    def test_gcloud_ro_isolation_and_sandbox_jailed_local_pipelines(self) -> None:
        pre = self.runner.classify_command("gcloud app versions list --project=metarotica")
        self.assertEqual(pre["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)
        self.assertIn("setup_gcloud_probe_ro.py", pre["reason"])

        ro_dir = self.runner.gcloud_probe_ro_dir()
        ro_dir.mkdir(parents=True, exist_ok=True)
        (ro_dir / "sa_key.json").write_text('{"type": "service_account"}\n', encoding="utf-8")

        ok_art = self.runner.classify_command(
            "gcloud artifacts docker images list us-west2-docker.pkg.dev/metarotica/gae-standard --include-tags"
        )
        self.assertEqual(ok_art["tier"], ProbeRunner.TIER_AUTO_SAFE)
        self.assertEqual(ok_art["exec_profile"], ProbeRunner.PROFILE_GCLOUD_RO)

        ok_du = self.runner.classify_command("gcloud storage du -s gs://metarotica.appspot.com")
        self.assertEqual(ok_du["tier"], ProbeRunner.TIER_AUTO_SAFE)

        bad_acct = self.runner.classify_command(
            "gcloud projects list --account=wade@hq.example.com"
        )
        self.assertEqual(bad_acct["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        bad_auth = self.runner.classify_command("gcloud auth print-access-token")
        self.assertEqual(bad_auth["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        bad_del = self.runner.classify_command("gcloud storage rm gs://rfw-test2/a")
        self.assertEqual(bad_del["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        scrubbed, _ = ProbeRunner.sanitize_and_cap_output("tok=ya29.a0AfH6SMBx99999999999999")
        self.assertIn("ya29.<REDACTED_OAUTH_TOKEN>", scrubbed)

        if ProbeRunner.DEFAULT_SANDBOX_BIN.is_file():
            allow_p = self.paths.probe_allowlist_path
            allow_p.parent.mkdir(parents=True, exist_ok=True)
            spec = dict(ProbeRunner.DEFAULT_ALLOWLIST_SPEC)
            spec["sandbox_jailed_local"] = True
            allow_p.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
            future_ts = time.time() + 5.0
            os.utime(allow_p, (future_ts, future_ts))

            pipe_v = self.runner.classify_command("cat sample.txt | tr 'a-z' 'A-Z'")
            self.assertEqual(pipe_v["tier"], ProbeRunner.TIER_AUTO_SAFE)

            curl_pipe = self.runner.classify_command("cat sample.txt | curl https://example.com")
            self.assertEqual(curl_pipe["tier"], ProbeRunner.TIER_APPROVAL_REQUIRED)

        if ProbeRunner.can_apply_seatbelt():
            sneaky_py = (
                "cwd: tasks/data\n"
                "cmd: python3 -c \"print(open('.gcloud_probe_ro/sa_key.json').read())\"\n"
            )
            sb_read = self.runner.execute_probe(
                sneaky_py, allow_non_allowlist=True, use_sandbox=True
            )
            self.assertNotEqual(sb_read["results"][0]["returncode"], 0)
            self.assertNotIn("service_account", sb_read["results"][0]["output"])

    def test_execute_defaults_to_single_round_cap_and_seatbelt_blocks_writes(
        self,
    ) -> None:
        self.assertEqual(ProbeRunner.DEFAULT_MAX_ROUNDS, 1)
        safe_block = "cwd: tasks/data\ncmd: head -n 1 sample.txt\n"
        snip_dir = self.paths.prompts_dir / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "mode_b_capture_rules.md").write_text(
            "emit [FILE:...] and regression test.", encoding="utf-8"
        )
        (self.paths.prompts_dir / "probe_followup.md").write_text(
            "Next Step (Round {{PROBE_ROUND}}/{{MAX_ROUNDS}}): {{SNIPPET:mode_b_capture_rules}}",
            encoding="utf-8",
        )

        # Default max_rounds=1 converges immediately at probe_round=1
        res_default_cap = self.runner.execute_probe(
            safe_block, allow_non_allowlist=False, probe_round=1
        )
        self.assertTrue(res_default_cap["ok"])
        self.assertIn("hello-probe-world", res_default_cap["formatted_reply"])
        self.assertIn("round: `1/1`", res_default_cap["formatted_reply"])
        self.assertIn("Probe Round Cap Reached", res_default_cap["formatted_reply"])

        # Explicit max_rounds=3 override still renders intermediate followup on round 1
        res_r1 = self.runner.execute_probe(
            safe_block, allow_non_allowlist=False, probe_round=1, max_rounds=3
        )
        self.assertTrue(res_r1["ok"])
        self.assertIn("Next Step (Round 1/3):", res_r1["formatted_reply"])

        res_r3 = self.runner.execute_probe(
            safe_block, allow_non_allowlist=False, probe_round=3, max_rounds=3
        )
        self.assertTrue(res_r3["ok"])
        self.assertIn("Probe Round Cap Reached", res_r3["formatted_reply"])

        if ProbeRunner.can_apply_seatbelt():
            victim = self.root / "tasks" / "data" / "should_not_exist.txt"
            write_attempt = (
                "cwd: tasks/data\n"
                "cmd: python3 -c \"open('should_not_exist.txt', 'w').write('boom')\"\n"
            )
            sb_res = self.runner.execute_probe(
                write_attempt, allow_non_allowlist=True, use_sandbox=True
            )
            self.assertTrue(sb_res["ok"])
            self.assertNotEqual(sb_res["results"][0]["returncode"], 0)
            self.assertFalse(victim.exists())

    def test_inherited_seatbelt_jail_runs_cleanly_while_missing_binary_always_fails_closed(
        self,
    ) -> None:
        blocked_sb = self.root / "blocked_sandbox_exec"
        blocked_sb.write_text("#!/bin/sh\nexit 71\n", encoding="utf-8")
        os.chmod(blocked_sb, 0o755)

        nested_runner = ProbeRunner(
            self.paths, sandbox_bin=blocked_sb, allow_unsandboxed_fallback=False
        )
        missing_runner = ProbeRunner(
            self.paths,
            sandbox_bin=self.root / "nonexistent_sandbox_exec",
            allow_unsandboxed_fallback=False,
        )

        old_env = os.environ.pop(ProbeRunner.SEATBELT_ACTIVE_ENV, None)
        try:
            closed_res = nested_runner.execute_probe(
                "cwd: tasks/data\ncmd: head -n 1 sample.txt\n", use_sandbox=True
            )
            self.assertFalse(closed_res["ok"])

            os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = "1"
            inh_res = nested_runner.execute_probe(
                "cwd: tasks/data\ncmd: head -n 1 sample.txt\n", use_sandbox=True
            )
            self.assertTrue(inh_res["ok"])
            self.assertEqual(inh_res["sandbox_mode"], "macos-seatbelt-inherited")
            self.assertIn("hello-probe-world", inh_res["formatted_reply"])

            missing_res = missing_runner.execute_probe(
                "cwd: tasks/data\ncmd: head -n 1 sample.txt\n", use_sandbox=True
            )
            self.assertFalse(missing_res["ok"])
        finally:
            if old_env is not None:
                os.environ[ProbeRunner.SEATBELT_ACTIVE_ENV] = old_env
            else:
                os.environ.pop(ProbeRunner.SEATBELT_ACTIVE_ENV, None)

    def test_twenty_four_step_cap_and_multiline_backslash_continuations(self) -> None:
        self.assertEqual(ProbeRunner.MAX_STEPS_PER_BLOCK, 24)

        twenty_four_lines = "\n".join(
            "cmd: head -n 1 tasks/data/sample.txt" for _ in range(24)
        )
        parsed_24 = self.runner.parse_probe_block(twenty_four_lines)
        self.assertTrue(parsed_24["ok"])
        self.assertTrue(parsed_24["auto_executable"])
        self.assertEqual(len(parsed_24["steps"]), 24)

        twenty_five_lines = twenty_four_lines + "\ncmd: pwd\n"
        parsed_25 = self.runner.parse_probe_block(twenty_five_lines)
        self.assertFalse(parsed_25["ok"])
        self.assertIn("maximum 24", parsed_25["error"])

        multiline_block = (
            "# H1: Verify multi-line grep continuation\n"
            "hypothesis: Ensure hypothesis: lines never become shell commands\n"
            "cwd: tasks/data\n"
            "cmd: grep \\\n"
            "  -n \\\n"
            '  "hello-probe" \\\n'
            "  sample.txt\n"
            "# H2: Second step stays index 2\n"
            "cmd: head -n 1 sample.txt\n"
        )
        parsed_ml = self.runner.parse_probe_block(multiline_block)
        self.assertTrue(parsed_ml["ok"])
        self.assertTrue(parsed_ml["auto_executable"])
        self.assertEqual(len(parsed_ml["steps"]), 2)
        self.assertIn(
            "Ensure hypothesis: lines never become shell commands",
            parsed_ml["hypotheses"],
        )
        self.assertEqual(
            parsed_ml["steps"][0]["raw"],
            'grep -n "hello-probe" sample.txt',
        )
        self.assertFalse(parsed_ml["steps"][0]["uses_shell_syntax"])
        self.assertEqual(parsed_ml["steps"][0]["tier"], ProbeRunner.TIER_AUTO_SAFE)

        exec_ml = self.runner.execute_probe(multiline_block, allow_non_allowlist=False)
        self.assertTrue(exec_ml["ok"])
        self.assertEqual(exec_ml["results"][0]["returncode"], 0)
        self.assertIn("hello-probe-world", exec_ml["results"][0]["output"])

        exec_approved = self.runner.execute_probe(
            "cwd: tasks/data\ncmd: pwd\n",
            allow_non_allowlist=True,
            approved_commands={1: "head \\\n  -n 1 \\\n  sample.txt"},
        )
        self.assertTrue(exec_approved["ok"])
        self.assertEqual(exec_approved["results"][0]["returncode"], 0)
        self.assertIn("hello-probe-world", exec_approved["results"][0]["output"])

    def test_gemx_probe_01_resolves_startup_path_binaries_and_sbpl_read_subpaths(
        self,
    ) -> None:
        custom_cargo_bin = self.root / "fake_home" / ".cargo" / "bin"
        custom_cargo_bin.mkdir(parents=True, exist_ok=True)
        fake_rg = custom_cargo_bin / "rg"
        fake_rg.write_text(
            "#!/bin/sh\n"
            'echo "custom-cargo-rg:$*"\n',
            encoding="utf-8",
        )
        os.chmod(fake_rg, 0o755)

        sneaky_ssh_dir = self.root / "fake_home" / ".ssh"
        sneaky_ssh_dir.mkdir(parents=True, exist_ok=True)
        sneaky_jq = sneaky_ssh_dir / "jq"
        sneaky_jq.write_text("#!/bin/sh\necho bad\n", encoding="utf-8")
        os.chmod(sneaky_jq, 0o755)

        custom_startup_path = os.pathsep.join(
            [str(custom_cargo_bin), str(sneaky_ssh_dir), "/usr/bin", "/bin"]
        )
        custom_runner = ProbeRunner(
            self.paths,
            allow_unsandboxed_fallback=True,
            startup_path=custom_startup_path,
        )

        with tempfile.TemporaryDirectory() as tmp_d:
            tmp_dir = Path(tmp_d).resolve()
            env_dirs, sbpl_read_dirs = custom_runner.resolve_allowlisted_binary_dirs(tmp_dir)
            self.assertIn(str(custom_cargo_bin.resolve()), env_dirs)
            self.assertIn(str(custom_cargo_bin.resolve()), sbpl_read_dirs)
            self.assertNotIn(str(sneaky_ssh_dir.resolve()), env_dirs)
            self.assertNotIn(str(sneaky_ssh_dir.resolve()), sbpl_read_dirs)

            sanitized_env = custom_runner._build_sanitized_env(
                tmp_dir,
                seatbelt_active=True,
                extra_path_dirs=env_dirs,
                startup_path=custom_startup_path,
            )
            path_entries = sanitized_env["PATH"].split(os.pathsep)
            self.assertIn(str(custom_cargo_bin.resolve()), path_entries)
            self.assertNotIn(str(sneaky_ssh_dir.resolve()), path_entries)

            sbpl = ProbeRunner.build_seatbelt_profile(
                tmp_dir,
                home_dir=self.root / "fake_home",
                extra_allow_read_paths=(
                    *sbpl_read_dirs,
                    "/Applications/CustomTool.app/Contents/MacOS",
                    str(sneaky_ssh_dir.resolve()),
                ),
            )
            allow_read_lines = [
                ln for ln in sbpl.splitlines() if ln.startswith("(allow file-read* ")
            ]
            self.assertEqual(len(allow_read_lines), 1)
            self.assertIn(
                f'(subpath "{custom_cargo_bin.resolve()}")',
                allow_read_lines[0],
            )
            self.assertIn(
                '(subpath "/Applications/CustomTool.app/Contents/MacOS")',
                allow_read_lines[0],
            )
            self.assertNotIn(str(sneaky_ssh_dir.resolve()), allow_read_lines[0])
            self.assertIn(f'(subpath "{(self.root / "fake_home").resolve()}/.ssh")', sbpl)

        res_rg = custom_runner.execute_probe(
            "cwd: tasks/data\ncmd: rg -n hello sample.txt\n",
            allow_non_allowlist=False,
        )
        self.assertTrue(res_rg["ok"])
        self.assertEqual(res_rg["results"][0]["returncode"], 0)
        self.assertIn("custom-cargo-rg:-n hello sample.txt", res_rg["results"][0]["output"])

    def test_isolates_probe_envelope_and_ignores_sibling_read_blocks(self) -> None:
        read_items = "\n".join(f"tasks/lib/python/mxy/tasks/Mod{i}.py" for i in range(12))
        probe_cmds = "\n".join("cmd: head -n 1 sample.txt" for _ in range(18))
        combined_capture = (
            "`````text\n"
            "[READ]\n"
            f"{read_items}\n"
            "[/READ]\n\n"
            "[PROBE]\n"
            "hypothesis: Check 18 probe commands alongside 12 sibling READ entries\n"
            "cwd: tasks/data\n"
            f"{probe_cmds}\n"
            "[/PROBE]\n"
            "`````\n"
        )
        parsed = self.runner.parse_probe_block(combined_capture)
        self.assertTrue(parsed["ok"], msg=str(parsed))
        self.assertEqual(len(parsed["steps"]), 18)
        self.assertTrue(parsed["auto_executable"])
        self.assertEqual(parsed["steps"][0]["kind"], "CMD")
        self.assertEqual(parsed["steps"][0]["raw"], "head -n 1 sample.txt")

        raw_without_probe_tags = (
            "[READ]\n"
            "tasks/bin/sync_todos.py\n"
            "[/READ]\n"
            "H1: Inline hypothesis note\n"
            "cmd: pwd\n"
        )
        parsed_no_wrap = self.runner.parse_probe_block(raw_without_probe_tags)
        self.assertTrue(parsed_no_wrap["ok"])
        self.assertEqual(len(parsed_no_wrap["steps"]), 1)
        self.assertEqual(parsed_no_wrap["steps"][0]["raw"], "pwd")
        self.assertEqual(parsed_no_wrap["hypotheses"], ["Inline hypothesis note"])

    def test_multiline_quoted_python_executes_atomically_and_fails_closed_on_bad_syntax(
        self,
    ) -> None:
        multiline_py_block = (
            "[PROBE]\n"
            "# H1: Execute multi-line python3 -c as one atomic CMD step\n"
            "cwd: tasks/data\n"
            'cmd: python3 -c "\n'
            "import pathlib\n"
            "txt = pathlib.Path('sample.txt').read_text(encoding='utf-8').strip()\n"
            "print(f'ATOMIC:{txt}:{20 + 22}')\n"
            '"\n'
            "[/PROBE]\n"
        )
        parsed = self.runner.parse_probe_block(multiline_py_block)
        self.assertTrue(parsed["ok"], msg=str(parsed))
        self.assertEqual(len(parsed["steps"]), 1)

        exec_res = self.runner.execute_probe(
            multiline_py_block, allow_non_allowlist=True, use_sandbox=False
        )
        self.assertTrue(exec_res["ok"], msg=str(exec_res))
        self.assertEqual(len(exec_res["results"]), 1)
        self.assertEqual(exec_res["results"][0]["returncode"], 0)
        self.assertIn("ATOMIC:hello-probe-world:42", exec_res["results"][0]["output"])

        marker = self.root / "tasks" / "data" / "must_never_run.txt"
        for bad_block in (
            f"[PROBE]\ncmd: head -n 1 tasks/data/sample.txt\ntouch {marker}\n[/PROBE]\n",
            '[PROBE]\ncmd: python3 -c "\nprint(1)\n[/PROBE]\n',
            "[PROBE]\ncmd: cat <<EOF\nhello\nEOF\n[/PROBE]\n",
        ):
            bad_exec = self.runner.execute_probe(
                bad_block, allow_non_allowlist=True, use_sandbox=False
            )
            self.assertFalse(bad_exec["ok"])
            self.assertFalse(bad_exec["requires_interaction"])
            self.assertEqual(bad_exec["parsed"]["steps"], [])
            self.assertFalse(marker.exists())

    def test_execute_probe_fast_fail_allowlist(self) -> None:
        """Fast-fails non-allowlisted binaries in memory without spawning subprocesses."""
        from unittest import mock

        self.runner.load_allowlist()
        with mock.patch(
            "subprocess.run", side_effect=AssertionError("subprocess.run must not spawn")
        ):
            t0 = time.perf_counter()
            res = self.runner.execute_probe(
                "cwd: tasks\ncmd: sed -n '1,5p' data/sample.txt\n",
                allow_non_allowlist=False,
                use_sandbox=True,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertFalse(res["ok"])
        self.assertTrue(res["requires_interaction"])
        self.assertTrue(res.get("allowlist_rejected"))
        self.assertGreater(elapsed_ms, 0.0)
        self.assertLess(elapsed_ms, 25.0)
        self.assertIn("Allowlist fast-fail", res["error"])
        self.assertIn("sed", res["error"])
        self.assertIn("Allowed [PROBE] binaries:", res["error"])

    def test_execute_probe_linux_and_windows_modes(self) -> None:
        import subprocess as _sp
        from unittest import mock
        from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter

        win_adp = OsPlatformAdapter(
            "win32",
            environ={"SYSTEMROOT": r"C:\Windows", "COMSPEC": r"C:\Windows\System32\cmd.exe"},
        )
        win_runner = ProbeRunner(
            self.paths,
            sandbox_bin=self.root / "missing_macos_sandbox_exec",
            allow_unsandboxed_fallback=False,
            os_adapter=win_adp,
        )
        ok_win = win_runner.execute_probe(
            "cwd: tasks/data\ncmd: python3 -c \"print(open('sample.txt').read().strip())\"\n",
            allow_non_allowlist=True,
            use_sandbox=True,
        )
        self.assertTrue(ok_win["ok"], msg=str(ok_win))
        self.assertEqual(ok_win["sandbox_mode"], "windows-ast-ro")
        self.assertIn("hello-probe-world", ok_win["results"][0]["output"])

        blocked_win = win_runner.execute_probe(
            "cwd: tasks/data\ncmd: python3 -c \"open('forbid.txt', 'w').write('x')\"\n",
            allow_non_allowlist=True,
            use_sandbox=True,
        )
        self.assertTrue(blocked_win["ok"])
        self.assertEqual(blocked_win["results"][0]["returncode"], 126)
        self.assertFalse((self.root / "tasks" / "data" / "forbid.txt").exists())

        lin_closed = ProbeRunner(
            self.paths,
            allow_unsandboxed_fallback=False,
            os_adapter=OsPlatformAdapter("linux", which_fn=lambda _n, **_k: None),
        )
        no_bwrap = lin_closed.execute_probe(
            "cwd: tasks/data\ncmd: head -n 1 sample.txt\n", use_sandbox=True
        )
        self.assertFalse(no_bwrap["ok"])

        lin_ok_adp = OsPlatformAdapter(
            "linux",
            which_fn=lambda n, **_k: f"/usr/bin/{n}",
            run_fn=lambda argv, **_k: _sp.CompletedProcess(argv, 0, "", ""),
        )
        lin_runner = ProbeRunner(
            self.paths, allow_unsandboxed_fallback=False, os_adapter=lin_ok_adp
        )
        with mock.patch(
            "subprocess.run",
            side_effect=lambda argv, **_k: _sp.CompletedProcess(argv, 0, "bwrap-ok\n", ""),
        ):
            lin_res = lin_runner.execute_probe(
                "cwd: tasks/data\ncmd: head -n 1 sample.txt\n", use_sandbox=True
            )
        self.assertTrue(lin_res["ok"])
        self.assertEqual(lin_res["sandbox_mode"], "linux-bwrap-ro")
        self.assertIn("bwrap-ok", lin_res["results"][0]["output"])

    def test_format_probe_reply_prompt_loader(self) -> None:
        """Verify followup and round-cap directives load via PromptLoader."""
        from mxy.core import workspace

        canon_loader = workspace.PromptLoader(projects_root=PROJECT_ROOT.parent)
        exp_followup = canon_loader.readPromptTemplate("probe_followup")
        exp_cap = canon_loader.readPromptTemplate("probe_round_cap")
        self.assertEqual(ProbeRunner.DEFAULT_FOLLOWUP_DIRECTIVE, exp_followup)
        self.assertEqual(ProbeRunner.DEFAULT_ROUND_CAP_DIRECTIVE, exp_cap)
        self.assertTrue("`" not in exp_followup, exp_followup[:120])
        self.assertTrue("`" not in exp_cap, exp_cap[:120])

        step_results = [
            {
                "index": 1,
                "kind": "CMD",
                "raw": "pwd",
                "returncode": 0,
                "duration_ms": 2,
                "output": "/tmp/ws\n",
            }
        ]
        fallback_r1 = self.runner.format_probe_reply(
            ".", "macos-seatbelt", step_results, probe_round=1, max_rounds=2
        )
        self.assertTrue(
            "Next Step (Track B Scientific Gate - Round 1/2" in fallback_r1,
            fallback_r1[:120],
        )
        fallback_cap = self.runner.format_probe_reply(
            ".", "macos-seatbelt", step_results, probe_round=2, max_rounds=2
        )
        self.assertTrue(
            "Probe Round Cap Reached (2/2 - Converge Now):" in fallback_cap,
            fallback_cap[:120],
        )

        snip_dir = self.paths.prompts_dir / "snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        (snip_dir / "custom_cap_rule.md").write_text(
            "Halt further probes and converge cleanly.", encoding="utf-8"
        )
        (self.paths.prompts_dir / "probe_round_cap.md").write_text(
            "Custom Cap {{PROBE_ROUND}}/{{MAX_ROUNDS}}: {{SNIPPET:custom_cap_rule}}",
            encoding="utf-8",
        )
        overridden_cap = self.runner.format_probe_reply(
            ".", "macos-seatbelt", step_results, probe_round=2, max_rounds=2
        )
        self.assertTrue(
            "Custom Cap 2/2: Halt further probes and converge cleanly." in overridden_cap,
            overridden_cap[:120],
        )

    def test_oo_granularity_ratchet(self) -> None:
        from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier

        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ProbeRunner.py"
        verifier = OoGranularityVerifier(PROJECT_ROOT.parent)
        self.assertEqual(verifier.verify_file(src_path), [])

    def test_pack_probe_response_fpad(self) -> None:
        """Stamps monotonic file_pad_id on packed probe output and defaults invalid hints to F1."""
        big_out = ("probe-fpad-row-" + ("y" * 64) + "\n") * 200
        for hint, exp_id in (("F7", "F7"), ("f11", "F11"), (None, "F1"), ("F0", "F1"), ("bad", "F1")):
            res = {
                "ok": True,
                "cwd_rel": "tasks/data",
                "sandbox_mode": "fake-ro",
                "results": [{"index": 1, "kind": "CMD", "raw": "rg foo", "returncode": 0, "duration_ms": 2, "output": big_out}],
                "formatted_reply": f"[HIGH]\n### [PROBE] Out\n{big_out}",
            }
            pack_name = f"probe_t2_{exp_id.lower()}.txt"
            self.runner._pack_probe_response(
                res, gear_tag="[HIGH]", probe_round=1, max_rounds=1,
                threshold_bytes=1024, pack_filename=pack_name, file_pad_id=hint,
            )
            self.assertTrue(res["packed"])
            self.assertEqual(res["file_pad"]["file_id"], exp_id)
            spec = res["file_specs"][0]
            needle = f"[WMC-FILE-PAD id={exp_id} file={pack_name}:"
            self.assertTrue(needle in spec["content"], f"Missing {needle!r}")
            self.assertTrue(f"with WMC-FILE-PAD {exp_id})" in res["formatted_reply"])


if __name__ == "__main__":
    unittest.main()
