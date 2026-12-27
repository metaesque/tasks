"""Unit tests for EmacsPromptExtractor, gemx_prompt CLI, and mxy-chatx-prompt.el."""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.BridgeComposerQueueService import BridgeComposerQueueService  # noqa: E402
from mxy.tasks.EmacsPromptExtractor import EmacsPromptExtractor  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


def _load_gemx_prompt_cli() -> object:
    spec = importlib.util.spec_from_file_location(
        "gemx_prompt_cli", PROJECT_ROOT / "bin" / "chatx_prompt.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestEmacsPromptExtractor(unittest.TestCase):
    """Verify <=76-col spans, multi-line file headers, CLI flags, and Emacs overlays."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("tasks", "chatx", "hcip"):
            for req in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / req).mkdir(parents=True, exist_ok=True)
        (self.root / "AGENTS.md").write_text("# Root Agents\n", encoding="utf-8")
        (self.root / "tasks" / "docs" / "AGENTS.md").write_text(
            "# Todo Agents\n", encoding="utf-8"
        )
        self.paths = WorkspacePaths(projects_root=self.root)
        self.paths.ensure_dirs()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extract_spans_prompt_and_exec(self) -> None:
        buf = (
            "# Scratchpad for Wade Holst\n\n"
            "@@PROMPT [HIGH] target=new files=AGENTS.md status=STAGED@14:20 -----\n"
            "Audit the southbound queue handshake.\n"
            "@@END --------------------------------------------------------------\n\n"
            "@@EXEC cwd=todo mode=send focus_browser=true -----------------------\n"
            "# Run todo unit suite\n"
            "python3 -m unittest discover -s tests\n"
            "@@END --------------------------------------------------------------\n"
        )
        spans, err = EmacsPromptExtractor.extract_spans(buf, paths=self.paths)
        self.assertIsNone(err)
        self.assertEqual(len(spans), 2)
        self.assertEqual(spans[0]["kind"], "PROMPT")
        self.assertEqual(spans[0]["attrs"]["gear"], "HIGH")
        self.assertEqual(spans[0]["attrs"]["target"], "new")
        self.assertEqual(spans[0]["attrs"]["files"], ["AGENTS.md"])
        self.assertEqual(spans[0]["attrs"]["status"], "STAGED@14:20")
        self.assertIn("Audit the southbound queue handshake.", spans[0]["body"])
        self.assertEqual(spans[1]["kind"], "EXEC")
        self.assertEqual(spans[1]["attrs"]["mode"], "send")
        self.assertTrue(spans[1]["attrs"]["focus_browser"])
        self.assertEqual(spans[1]["exec_spec"]["cwd"], "todo")

    def test_extract_spans_multiline_file_headers(self) -> None:
        long_rel = "tasks/docs/AGENTS.md"
        buf = (
            "@@PROMPT [HIGH] target=current -------------------------------------\n"
            "file: AGENTS.md\n"
            f"file: {long_rel}\n\n"
            "- First bullet in clean prompt body\n"
            "- Second bullet without file header lines\n"
            "@@END --------------------------------------------------------------\n"
        )
        spans, err = EmacsPromptExtractor.extract_spans(buf, paths=self.paths)
        self.assertIsNone(err)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0]["attrs"]["files"], ["AGENTS.md", long_rel])
        self.assertNotIn("file:", spans[0]["body"])
        self.assertTrue(spans[0]["body"].startswith("- First bullet"))

        buf_file = self.root / "tasks" / "data" / "multi_file_prompt.md"
        buf_file.write_text(buf, encoding="utf-8")
        cli = _load_gemx_prompt_cli()
        out = io.StringIO()
        rc = cli.main(
            [
                "--projects-root",
                str(self.root),
                "--buffer-file",
                str(buf_file),
                "--line",
                "4",
                "--direct",
            ],
            stdout=out,
        )
        self.assertEqual(rc, 0)
        queued = BridgeComposerQueueService(self.paths).list_items()
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["file_count"], 1)
        self.assertNotIn("file:", queued[0]["prompt"])

    def test_stamp_span_header_status_76_col_cap(self) -> None:
        hdr = "@@PROMPT [HIGH] target=current files=AGENTS.md,tasks/docs/AGENTS.md -"
        s1 = EmacsPromptExtractor.stamp_span_header_status(hdr, "STAGED@09:15")
        self.assertLessEqual(len(s1), 76)
        self.assertIn("status=STAGED@09:15", s1)

        s2 = EmacsPromptExtractor.stamp_span_header_status(s1, "SENT@09:18")
        self.assertLessEqual(len(s2), 76)
        self.assertIn("status=SENT@09:18", s2)
        self.assertNotIn("STAGED", s2)

        spans, err = EmacsPromptExtractor.extract_spans(
            f"{s2}\nBody line.\n@@END\n", paths=self.paths
        )
        self.assertIsNone(err)
        self.assertEqual(spans[0]["attrs"]["status"], "SENT@09:18")

    def test_extract_spans_ignores_code_fences(self) -> None:
        ticks3 = "\x60" * 3
        buf = (
            f"{ticks3}text\n@@PROMPT [LOW]\nIgnored.\n@@END\n{ticks3}\n\n"
            "@@PROMPT [MED] target=current\n"
            f"{ticks3}python\n@@END\n{ticks3}\n"
            "Final line after fence.\n@@END\n"
        )
        spans, err = EmacsPromptExtractor.extract_spans(buf, paths=self.paths)
        self.assertIsNone(err)
        self.assertEqual(len(spans), 1)
        self.assertIn("Final line after fence.", spans[0]["body"])

    def test_extract_spans_rejects_wide_banner(self) -> None:
        wide_header = "@@PROMPT [HIGH] " + ("-" * 65)
        spans, err = EmacsPromptExtractor.extract_spans(
            f"{wide_header}\nBody text\n@@END\n", paths=self.paths
        )
        self.assertEqual(spans, [])
        self.assertIn("76", err or "")

    def test_extract_exec_envelopes_and_templates(self) -> None:
        ticks5 = "\x60" * 5
        capture = f"{ticks5}text\n[EXEC]\ncwd: tasks\necho ok\n[/EXEC]\n{ticks5}\n"
        envs, err = EmacsPromptExtractor.extract_exec_envelopes(capture, paths=self.paths)
        self.assertIsNone(err)
        self.assertEqual(len(envs), 1)
        self.assertEqual(envs[0]["cwd"], "tasks")

        p_tpl = EmacsPromptExtractor.format_prompt_span(body="Check.", gear="HIGH")
        e_tpl = EmacsPromptExtractor.format_exec_span(command="pwd", cwd="todo")
        for ln in (p_tpl + e_tpl).splitlines():
            self.assertLessEqual(len(ln), 76)

    def test_parse_home_row_header_and_posix(self) -> None:
        cases = [
            ("/carbon high\nDesign kernel", "4 Carbon", "4-carbon", "HIGH", True, "Design kernel"),
            ("/NEON MEDIUM\nImplement", "4 Neon", "4-neon", "MED", True, "Implement"),
            ("/neon med\nRefactor", "4 Neon", "4-neon", "MED", True, "Refactor"),
            ("/hydrogen low\nCheck", "4 Hydrogen", "4-hydrogen", "LOW", True, "Check"),
            ("/argon xhigh\nProve", "4 Argon", "4-argon", "XHIGH", True, "Prove"),
            ("/auto none\nFast", "Auto", "auto", "NONE", True, "Fast"),
            ("/hydrogen\nDefault low", "4 Hydrogen", "4-hydrogen", "LOW", False, "Default low"),
            ("/auto\nDefault med", "Auto", "auto", "MED", False, "Default med"),
        ]
        for raw, exp_model, exp_slug, exp_gear, exp_has_g, exp_body in cases:
            parsed = EmacsPromptExtractor.parse_home_row_header(raw)
            self.assertIsNotNone(parsed, msg=raw)
            assert parsed is not None
            self.assertEqual(parsed["model"], exp_model)
            self.assertEqual(parsed["model_slug"], exp_slug)
            self.assertEqual(parsed["effective_gear"], exp_gear)
            self.assertEqual(parsed["has_explicit_gear"], exp_has_g)
            self.assertTrue(parsed["allow_family_switch"])
            self.assertEqual(parsed["prompt_body"], exp_body)

        for non_hdr in (
            "/Users/alice/src/todo/file.py",
            "/mnt/nas/backup.tar",
            "/auto/dir/mount.txt",
            " /carbon high\nIndented",
            "Line 1\n/neon med\nLine 3",
            "/auto mount failed on boot",
        ):
            self.assertIsNone(EmacsPromptExtractor.parse_home_row_header(non_hdr), msg=non_hdr)

        prof_path = PROJECTS_ROOT / "config" / "prompts" / "profiles" / "gemini_web.md"
        prof_txt = prof_path.read_text(encoding="utf-8")
        self.assertNotIn("\x60", prof_txt)
        self.assertNotIn("\u2014", prof_txt)
        self.assertIn("/{model}", prof_txt)
        self.assertIn("allowFamilySwitch=true", prof_txt)
        for idx, ln in enumerate(prof_txt.splitlines(), 1):
            self.assertLessEqual(len(ln), 80, msg=f"gemini_web.md:{idx} > 80 cols")

    def test_parse_home_row_header_multi_provider(self) -> None:
        """Verify /[provider] <model> [level] headers, level-free models, and POSIX guards."""
        cases = [
            ("/gemini neon med\nRun batch", "gemini", "4 Neon", "4-neon", "MED", True, True, "Run batch"),
            ("/gemma e4b med\nSummarize", "gemma", "Gemma E4B", "gemma-e4b", "MED", True, True, "Summarize"),
            ("/gemma 31b high\nAudit", "gemma", "Gemma 31B", "gemma-31b", "HIGH", True, True, "Audit"),
            ("/llama scout\nAnalyze logs", "llama", "Llama Scout", "llama-scout", "NONE", False, False, "Analyze logs"),
            ("/llama maverick\nDraft plan", "llama", "Llama Maverick", "llama-maverick", "NONE", False, False, "Draft plan"),
            ("/qwen 32b\nParse table", "qwen", "Qwen 32B", "qwen-32b", "NONE", False, False, "Parse table"),
            ("/claude sonnet high\nReview", "claude", "Claude Sonnet", "claude-sonnet", "HIGH", True, True, "Review"),
        ]
        for raw, prov, model, slug, gear, has_g, sup_th, body in cases:
            parsed = EmacsPromptExtractor.parse_home_row_header(raw)
            self.assertIsNotNone(parsed, msg=raw)
            assert parsed is not None
            self.assertEqual(parsed["provider"], prov)
            self.assertEqual(parsed["model"], model)
            self.assertEqual(parsed["model_slug"], slug)
            self.assertEqual(parsed["effective_gear"], gear)
            self.assertEqual(parsed["has_explicit_gear"], has_g)
            self.assertEqual(parsed["supports_thinking"], sup_th)
            self.assertEqual(parsed["prompt_body"], body)

        for non_hdr in (
            "/gemini/neon/med",
            "/llama/scout",
            "/llama unknown\nBody",
            "/llama scout extra trailing text",
            "/Users/alice/src/a.py",
            "/mnt/data/archive.tar",
        ):
            self.assertIsNone(EmacsPromptExtractor.parse_home_row_header(non_hdr), msg=non_hdr)

    def test_parse_span_header_attrs_window_alias(self) -> None:
        """Verify target=window, symbolic alias targets, and multi-provider span headers."""
        a_win = EmacsPromptExtractor.parse_span_header_attrs("/gemma e4b med target=window", "PROMPT")
        self.assertEqual(a_win["provider"], "gemma")
        self.assertEqual(a_win["model"], "Gemma E4B")
        self.assertEqual(a_win["gear"], "MED")
        self.assertEqual(a_win["target"], "window")

        a_alias = EmacsPromptExtractor.parse_span_header_attrs("/llama scout target=SprintMC", "PROMPT")
        self.assertEqual(a_alias["provider"], "llama")
        self.assertEqual(a_alias["model_slug"], "llama-scout")
        self.assertEqual(a_alias["gear"], "NONE")
        self.assertEqual(a_alias["target"], "sprintmc")

        a_bad = EmacsPromptExtractor.parse_span_header_attrs("target=../escape", "PROMPT")
        self.assertEqual(a_bad["target"], "current")

    def test_extract_spans_home_row_and_cli(self) -> None:
        buf = (
            "@@PROMPT /carbon high target=new -----------------------------------\n"
            "Audit architecture via header slash syntax.\n"
            "@@END --------------------------------------------------------------\n\n"
            "@@PROMPT [HIGH] target=current -------------------------------------\n"
            "/neon medium\n"
            "file: AGENTS.md\n\n"
            "Implement body slash override.\n"
            "@@END --------------------------------------------------------------\n\n"
            "@@PROMPT [MED] target=current --------------------------------------\n"
            "/Users/alice/src/tasks/bin/chatx_prompt.py stays untouched.\n"
            "@@END --------------------------------------------------------------\n"
        )
        spans, err = EmacsPromptExtractor.extract_spans(buf, paths=self.paths)
        self.assertIsNone(err)
        self.assertEqual(len(spans), 3)
        self.assertEqual(spans[0]["attrs"]["model"], "4 Carbon")
        self.assertEqual(spans[0]["attrs"]["gear"], "HIGH")
        self.assertTrue(spans[0]["attrs"]["allow_family_switch"])

        self.assertEqual(spans[1]["attrs"]["model"], "4 Neon")
        self.assertEqual(spans[1]["attrs"]["gear"], "MED")
        self.assertTrue(spans[1]["attrs"]["allow_family_switch"])
        self.assertEqual(spans[1]["attrs"]["files"], ["AGENTS.md"])
        self.assertEqual(spans[1]["body"], "Implement body slash override.")

        self.assertIsNone(spans[2]["attrs"]["model"])
        self.assertFalse(spans[2]["attrs"]["allow_family_switch"])
        self.assertTrue(spans[2]["body"].startswith("/Users/alice/src/"))

        buf_p = self.root / "tasks" / "data" / "homerow_spans.md"
        buf_p.write_text(buf, encoding="utf-8")
        cli = _load_gemx_prompt_cli()
        self.assertEqual(
            cli.main(
                ["--projects-root", str(self.root), "--buffer-file", str(buf_p), "--line", "6", "--direct"],
                stdout=io.StringIO(),
            ),
            0,
        )
        self.assertEqual(
            cli.main(
                ["--projects-root", str(self.root), "--text", "/argon xhigh\nProve theorem", "--direct"],
                stdout=io.StringIO(),
            ),
            0,
        )
        items = BridgeComposerQueueService(self.paths).list_items()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["model"], "4 Neon")
        self.assertEqual(items[0]["gear"], "MED")
        self.assertTrue(items[0]["allow_family_switch"])
        self.assertEqual(items[0]["prompt"], "[MED]\nImplement body slash override.")
        self.assertEqual(items[1]["model"], "4 Argon")
        self.assertEqual(items[1]["gear"], "XHIGH")
        self.assertTrue(items[1]["allow_family_switch"])
        self.assertEqual(items[1]["prompt"], "[XHIGH]\nProve theorem")

    def test_gemx_prompt_cli_tabs_and_quarantine(self) -> None:
        svc = BridgeComposerQueueService(self.paths, stdout=io.StringIO())
        svc.record_open_tabs(
            [{"tab_id": 88, "active": True, "chat_scope": "/app/c88", "title": "Main"}],
            last_focused_tab_id=88,
        )
        q_old = self.paths.todo_engine_data_dir / ".quarantine" / "old_s" / "ERRORS.txt"
        q_new = self.paths.todo_engine_data_dir / ".quarantine" / "new_s" / "ERRORS.txt"
        q_old.parent.mkdir(parents=True, exist_ok=True)
        q_new.parent.mkdir(parents=True, exist_ok=True)
        q_old.write_text("old error\n", encoding="utf-8")
        time.sleep(0.01)
        q_new.write_text("newest error\n", encoding="utf-8")

        cli = _load_gemx_prompt_cli()
        out_tabs = io.StringIO()
        self.assertEqual(
            cli.main(["--projects-root", str(self.root), "--list-tabs", "--direct"], stdout=out_tabs),
            0,
        )
        self.assertIn("tab=88", out_tabs.getvalue())

        out_sw = io.StringIO()
        self.assertEqual(
            cli.main(
                ["--projects-root", str(self.root), "--switch-tab", "#1", "--direct"],
                stdout=out_sw,
            ),
            0,
        )
        self.assertEqual(svc.list_items()[-1]["mode"], "tab_switch")

        out_q = io.StringIO()
        self.assertEqual(
            cli.main(["--projects-root", str(self.root), "--latest-quarantine"], stdout=out_q),
            0,
        )
        self.assertEqual(Path(out_q.getvalue().strip()), q_new.resolve())

        def _stage_emacs_batch_workspace(self) -> Path:
            """Stage mxy-chatx-prompt.el and todo/common Python symlinks into self.root."""
            src_el = PROJECTS_ROOT / "config" / "emacs" / "mxy-chatx-prompt.el"
            dst_el = self.root / "config" / "emacs" / "mxy-chatx-prompt.el"
            dst_el.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_el, dst_el)
            shutil.copy2(
                PROJECT_ROOT / "bin" / "chatx_prompt.py",
                self.root / "tasks" / "bin" / "chatx_prompt.py",
            )
            if not (self.root / "tasks" / "lib" / "python").exists():
                os.symlink(LIB_PYTHON, self.root / "tasks" / "lib" / "python")
            (self.root / "core" / "lib").mkdir(parents=True, exist_ok=True)
            if not (self.root / "core" / "lib" / "python").exists():
                os.symlink(COMMON_LIB_PYTHON, self.root / "core" / "lib" / "python")
            return dst_el

        def test_emacs_batch_root_reload_and_overlays(self) -> None:
            """Verify Emacs config reload, status stamping, and coalesced idle overlay reuse."""
            emacs_bin = shutil.which("emacs")
            if not emacs_bin:
                self.skipTest("emacs binary unavailable")

            dst_el = self._stage_emacs_batch_workspace()
            q_err = self.paths.todo_engine_data_dir / ".quarantine" / "s1" / "ERRORS.txt"
            q_err.parent.mkdir(parents=True, exist_ok=True)
            q_err.write_text("line 1 quarantine failure\n", encoding="utf-8")
            BridgeComposerQueueService(self.paths, stdout=io.StringIO()).record_open_tabs(
                [{"tab_id": 55, "active": True, "chat_scope": "/app/t55"}],
                last_focused_tab_id=55,
            )

            el_dst = json.dumps(str(dst_el))
            el_py = json.dumps(str(sys.executable))
            el_root = json.dumps(str(self.root))
            el_tmp = json.dumps(str(self.paths.todo_engine_data_dir))
            el_q = json.dumps(str(q_err))

            elisp_check = f"""
    (progn
      (setq temporary-file-directory {el_tmp})
      (setq mxy-chatx-projects-root "/tmp/stale-wrong-root")
      (load-file {el_dst})
      (setq mxy-chatx-python-program {el_py} mxy-chatx-bridge-url "http://127.0.0.1:1")
      (mxy-chatx-reload-config)
      (setq mxy-chatx-python-program {el_py} mxy-chatx-bridge-url "http://127.0.0.1:1")
      (unless (equal (expand-file-name mxy-chatx-projects-root) (expand-file-name {el_root}))
        (error "bad root: %s" mxy-chatx-projects-root))
      (unless (eq (lookup-key mxy-chatx-prompt-map (kbd "q")) #'mxy-chatx-open-latest-quarantine)
        (error "missing q keybinding"))
      (unless (eq (lookup-key mxy-chatx-prompt-map (kbd "t")) #'mxy-chatx-switch-tab)
        (error "missing t keybinding"))
      (with-temp-buffer
        (mxy-chatx-prompt-insert "HIGH")
        (insert "- Bullet item one")
        (mxy-chatx-refresh-overlays)
        (let ((ov0 (car mxy-chatx--span-overlays)))
          (unless (eq (overlay-get ov0 'mxy-chatx-state) 'PENDING) (error "expected PENDING"))
          (goto-char (point-min)) (forward-line 1)
          (mxy-chatx-prompt-stage nil)
          (goto-char (point-min))
          (let ((hdr (buffer-substring-no-properties (line-beginning-position) (line-end-position))))
            (unless (<= (length hdr) 76) (error "header > 76: %d" (length hdr)))
            (unless (string-match-p "status=STAGED@" hdr) (error "missing STAGED stamp: %s" hdr))
            (unless (eq (overlay-get ov0 'mxy-chatx-state) 'STAGED) (error "expected STAGED")))
          (goto-char (point-min)) (forward-line 1) (end-of-line)
          (insert " edited")
          (unless (timerp mxy-chatx--idle-timer) (error "expected coalesced idle timer"))
          (timer-event-handler mxy-chatx--idle-timer)
          (unless (eq ov0 (car mxy-chatx--span-overlays)) (error "expected in-place overlay reuse"))
          (unless (eq (overlay-get ov0 'mxy-chatx-state) 'MODIFIED) (error "expected MODIFIED"))
          (mxy-chatx-prompt-send nil)
          (unless (eq (overlay-get ov0 'mxy-chatx-state) 'SENT) (error "expected SENT"))))
      (let ((opened (mxy-chatx-open-latest-quarantine)))
        (unless (equal (file-truename opened) (file-truename {el_q}))
          (error "unexpected quarantine path: %s" opened)))
      (mxy-chatx-switch-tab nil "#1")
      (princ "EMACS_BATCH_OK\\n"))
    """
            proc = subprocess.run(
                [emacs_bin, "--batch", "--eval", elisp_check],
                capture_output=True,
                text=True,
                timeout=20.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("EMACS_BATCH_OK", proc.stdout)

        def test_emacs_after_change_500_edits_sub_25ms(self) -> None:
            """Benchmark 500 simulated edits on a 2,000-line buffer in <25ms with 0 subprocesses."""
            emacs_bin = shutil.which("emacs")
            if not emacs_bin:
                self.skipTest("emacs binary unavailable")

            dst_el = self._stage_emacs_batch_workspace()
            el_dst = json.dumps(str(dst_el))
            elisp_bench = f"""
    (progn
      (require 'cl-lib)
      (load-file {el_dst})
      (with-temp-buffer
        (dotimes (i 20)
          (insert (format "## Section %d\\n\\n" i))
          (dotimes (_ 35) (insert "Narrative context line outside prompt spans.\\n"))
          (if (= i 10)
              (insert "@@PROMPT [HIGH] target=current status=STAGED@12:00 ------------------\\n"
                      "- Middle target span line 1\\n- Middle target span line 2\\n"
                      "@@END --------------------------------------------------------------\\n\\n")
            (insert "@@PROMPT [MED] target=current --------------------------------------\\n"
                    "- Unrelated prompt span body\\n"
                    "@@END --------------------------------------------------------------\\n\\n"))
          (insert "@@EXEC cwd=todo ----------------------------------------------------\\n"
                  "echo ok\\n"
                  "@@END --------------------------------------------------------------\\n\\n")
          (dotimes (_ 55) (insert "Trailing notes line for 2000-line buffer.\\n")))
        (unless (>= (count-lines (point-min) (point-max)) 2000)
          (error "expected >= 2000 lines"))
        (mxy-chatx--enable-buffer-overlays)
        (goto-char (point-min))
        (re-search-forward "Middle target span line 1")
        (let* ((mid-ov (nth 10 mxy-chatx--span-overlays))
               (first-ov (car mxy-chatx--span-overlays))
               (subproc-count 0)
               (temp-writes 0)
               (line-no-calls 0)
               (timer-allocs 0)
               (orig-idle (symbol-function 'run-with-idle-timer)))
          (unless (eq (overlay-get mid-ov 'mxy-chatx-state) 'STAGED)
            (error "expected initial STAGED state"))
          (cl-letf (((symbol-function 'call-process)
                     (lambda (&rest _) (setq subproc-count (1+ subproc-count)) (error "forbidden call-process")))
                    ((symbol-function 'start-process)
                     (lambda (&rest _) (setq subproc-count (1+ subproc-count)) (error "forbidden start-process")))
                    ((symbol-function 'write-region)
                     (lambda (&rest _) (setq temp-writes (1+ temp-writes)) (error "forbidden write-region")))
                    ((symbol-function 'make-temp-file)
                     (lambda (&rest _) (setq temp-writes (1+ temp-writes)) (error "forbidden make-temp-file")))
                    ((symbol-function 'line-number-at-pos)
                     (lambda (&rest _) (setq line-no-calls (1+ line-no-calls)) (error "forbidden line-number-at-pos")))
                    ((symbol-function 'run-with-idle-timer)
                     (lambda (secs repeat fn &rest args)
                       (setq timer-allocs (1+ timer-allocs))
                       (apply orig-idle secs repeat fn args))))
            (let ((t0 (float-time)))
              (dotimes (_ 500)
                (insert "x"))
              (let ((elapsed-ms (* 1000.0 (- (float-time) t0))))
                (unless (< elapsed-ms 25.0)
                  (error "500 edits took %.3fms (>= 25ms)" elapsed-ms))
                (unless (= timer-allocs 1)
                  (error "expected 1 coalesced idle timer, got %d" timer-allocs))
                (timer-event-handler mxy-chatx--idle-timer)
                (unless (= subproc-count 0) (error "subprocesses spawned: %d" subproc-count))
                (unless (= temp-writes 0) (error "temp writes: %d" temp-writes))
                (unless (= line-no-calls 0) (error "line-number-at-pos calls: %d" line-no-calls))
                (unless (eq mid-ov (nth 10 mxy-chatx--span-overlays)) (error "mid-ov not reused in place"))
                (unless (eq first-ov (car mxy-chatx--span-overlays)) (error "first-ov disturbed"))
                (unless (eq (overlay-get mid-ov 'mxy-chatx-state) 'MODIFIED)
                  (error "expected MODIFIED after idle rescan"))
                (princ (format "BENCH_OK elapsed_ms=%.3f subprocs=%d timers=%d\\n"
                               elapsed-ms subproc-count timer-allocs))))))))
    """
            proc = subprocess.run(
                [emacs_bin, "--batch", "--eval", elisp_bench],
                capture_output=True,
                text=True,
                timeout=20.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
            self.assertIn("BENCH_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
