"""Unit tests for mxy.tasks.ProbeBlockLexer quote-aware and fail-closed [PROBE] lexing."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.ProbeBlockLexer import ProbeBlockLexer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402

F5 = "`" * 5


class TestProbeBlockLexer(unittest.TestCase):
    """Verify multi-line Python quotes, single-line [READ] stripping, continuations, and fail-closed guards."""

    def test_multiline_double_and_single_quoted_python_programs_stay_one_cmd_step(self) -> None:
        block = (
            f"{F5}text\n"
            "[READ]\n"
            "tasks/lib/python/mxy/tasks/WorkspacePaths.py\n"
            "[/READ]\n"
            "[PROBE]\n"
            "# H1: Run multi-line python3 -c without splitting physical lines\n"
            "cwd: tasks\n"
            'cmd: python3 -c "\n'
            "import pathlib\n"
            "msg = 'hello \"escaped\" world'\n"
            'escaped = \\"still inside double quotes\\"\n'
            "for idx in range(2):\n"
            "    print(idx, msg, escaped, 1 << 3)\n"
            '"\n'
            "cmd: python3 -c '\n"
            "vals = [10, 20]\n"
            "print(sum(vals))\n"
            "'\n"
            "ask: Does the top rail dot turn green \\\n"
            "  when hodo-serve restarts?\n"
            "[/PROBE]\n"
            f"{F5}\n"
        )
        res = ProbeBlockLexer.lex_block(block)
        self.assertTrue(res["ok"], msg=str(res))
        kinds = [e["kind"] for e in res["entries"]]
        self.assertEqual(kinds, ["HYPOTHESIS", "CWD", "CMD", "CMD", "ASK"])
        py_double = res["entries"][2]["text"]
        self.assertTrue(py_double.startswith('python3 -c "'))
        self.assertIn("for idx in range(2):\n    print(idx, msg, escaped, 1 << 3)", py_double)
        py_single = res["entries"][3]["text"]
        self.assertIn("vals = [10, 20]\nprint(sum(vals))", py_single)
        ask_txt = res["entries"][4]["text"]
        self.assertEqual(ask_txt, "Does the top rail dot turn green when hodo-serve restarts?")

    def test_single_line_read_specs_strip_cleanly_and_parse_within_ratchet_bounds(self) -> None:
        combined = (
            "[READ] tasks/lib/python/mxy/tasks/ProbeRunner.py#ProbeRunner.parse_probe_block\n"
            "[READ:chatx/lib/javascript/mxy/chatx/GemxConfig.js#GemxConfig]\n"
            "[PROBE]\n"
            "# H1: Single-line [READ] forms must never swallow [PROBE]\n"
            "cmd: git status -sb\n"
            "[/PROBE]\n"
        )
        res = ProbeBlockLexer.lex_block(combined)
        self.assertTrue(res["ok"], msg=str(res))
        self.assertEqual(
            res["entries"],
            [
                {
                    "kind": "HYPOTHESIS",
                    "text": "H1: Single-line [READ] forms must never swallow [PROBE]",
                    "line": 4,
                },
                {"kind": "CMD", "text": "git status -sb", "line": 5},
            ],
        )

        parser = CaptureParser(WorkspacePaths(PROJECTS_ROOT))
        self.assertEqual(parser.DEFAULT_MAX_DISCOVERY_TURNS, 1)
        for wrapped in (f"{F5}text\n{combined}{F5}\n", combined):
            blocks, p_err = parser.parse_strict(wrapped)
            self.assertIsNone(p_err)
            self.assertEqual(
                blocks["READ"],
                [
                    "tasks/lib/python/mxy/tasks/ProbeRunner.py#ProbeRunner.parse_probe_block",
                    "chatx/lib/javascript/mxy/chatx/GemxConfig.js#GemxConfig",
                ],
            )
            self.assertEqual(len(blocks["PROBE"]), 1)

        direct_paths, direct_err = parser.validate_read_directive(
            "[READ] tasks/lib/python/mxy/tasks/ProbeRunner.py#ProbeRunner.parse_probe_block"
        )
        self.assertIsNone(direct_err)
        self.assertEqual(
            direct_paths,
            ["tasks/lib/python/mxy/tasks/ProbeRunner.py#ProbeRunner.parse_probe_block"],
        )

        _empty_blocks, empty_err = parser.parse_strict(f"{F5}text\n[READ:]\n{F5}\n")
        self.assertIsNotNone(empty_err)

        file_with_inner_tags = (
            f"{F5}text\n"
            "[FILE:tasks/data/inline_read_guard_sample.txt]\n"
            "[/FILE]\n"
            "[READ] AGENTS.md\n"
            "[/FILE:tasks/data/inline_read_guard_sample.txt]\n"
            f"{F5}\n"
        )
        f_blocks, f_err = parser.parse_strict(file_with_inner_tags)
        self.assertIsNone(f_err)
        self.assertEqual(f_blocks["READ"], [])
        self.assertIn("[READ] AGENTS.md", f_blocks["FILE"][0][2])

        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(
            verifier.verify_file(PROJECTS_ROOT / "tasks/lib/python/mxy/tasks/CaptureParser.py"),
            [],
        )

    def test_backslash_continuations_and_bullet_prefixes(self) -> None:
        block = (
            "[PROBE]\n"
            "hypothesis: Verify trailing backslash join\n"
            "- cwd: chatx\n"
            "* cmd: rg \\\n"
            "    -n \\\n"
            "    'ProbeCardController' \\\n"
            "    lib/javascript\n"
            "$ git status -sb\n"
            "[/PROBE]\n"
        )
        res = ProbeBlockLexer.lex_block(block)
        self.assertTrue(res["ok"], msg=str(res))
        self.assertEqual(len(res["entries"]), 4)
        self.assertEqual(res["entries"][1], {"kind": "CWD", "text": "chatx", "line": 3})
        self.assertEqual(
            res["entries"][2]["text"],
            "rg -n 'ProbeCardController' lib/javascript",
        )
        self.assertEqual(res["entries"][3]["text"], "git status -sb")

    def test_lex_block_normalizes_bare_commands(self) -> None:
        """Verify bare command lines normalize to canonical cmd: entries."""
        bare_block = (
            "[PROBE]\n"
            "# H1: Support bare command lines alongside explicit prefixes\n"
            "cwd: tasks\n"
            "git status -sb\n"
            "ls -la \\\n"
            "  lib/python\n"
            'python3 -c "\n'
            "print(2 + 2)\n"
            '"\n'
            "PYTHONPATH=lib/python python3 -V\n"
            "[/PROBE]\n"
        )
        res = ProbeBlockLexer.lex_block(bare_block)
        self.assertTrue(res["ok"], msg=str(res))
        self.assertEqual(
            [e["kind"] for e in res["entries"]],
            ["HYPOTHESIS", "CWD", "CMD", "CMD", "CMD", "CMD"],
        )
        self.assertEqual(res["entries"][2]["text"], "git status -sb")
        self.assertEqual(res["entries"][3]["text"], "ls -la lib/python")
        self.assertIn("cmd: git status -sb", res["logical_lines"])
        self.assertIn("cmd: ls -la lib/python", res["logical_lines"])
        self.assertEqual(
            ProbeBlockLexer.join_probe_block_lines("[PROBE]\nwc -c AGENTS.md\n[/PROBE]\n"),
            ["cmd: wc -c AGENTS.md"],
        )

    def test_lex_block_fails_closed_invalid_syntax(self) -> None:
        """Verify mutating bare verbs, prose/questions, unclosed quotes, and heredocs fail closed."""
        for mutating_line in (
            "touch tasks/data/must_never_run.txt",
            "rm -rf tasks/data/tmp_dir",
            "FOO=1 touch tasks/data/must_never_run.txt",
        ):
            mut_block = f"[PROBE]\ncmd: head -n 1 AGENTS.md\n{mutating_line}\n[/PROBE]\n"
            res_mut = ProbeBlockLexer.lex_block(mut_block)
            self.assertFalse(res_mut["ok"], msg=f"Expected fail-closed for {mutating_line}")
            self.assertEqual(res_mut["entries"], [])

        uncontinued_ask = "[PROBE]\nask: Does the dot turn green\n  without a backslash?\n[/PROBE]\n"
        res_ua = ProbeBlockLexer.lex_block(uncontinued_ask)
        self.assertFalse(res_ua["ok"])
        self.assertEqual(res_ua["entries"], [])

        bare_question_block = "[PROBE]\nIs the drawer open right now?\n[/PROBE]\n"
        res_q = ProbeBlockLexer.lex_block(bare_question_block)
        self.assertFalse(res_q["ok"])
        self.assertEqual(res_q["entries"], [])

        bad_label_block = "[PROBE]\nnote: this is not a valid prefix\n[/PROBE]\n"
        res_lbl = ProbeBlockLexer.lex_block(bad_label_block)
        self.assertFalse(res_lbl["ok"])
        self.assertEqual(res_lbl["entries"], [])

        unclosed_double = '[PROBE]\ncmd: python3 -c "\nprint(1)\n[/PROBE]\n'
        res_ud = ProbeBlockLexer.lex_block(unclosed_double)
        self.assertFalse(res_ud["ok"])
        self.assertEqual(res_ud["entries"], [])
        self.assertIn("Unclosed double quote", res_ud["error"])

        unclosed_single = "[PROBE]\ncmd: python3 -c '\nprint(1)\n[/PROBE]\n"
        res_us = ProbeBlockLexer.lex_block(unclosed_single)
        self.assertFalse(res_us["ok"])
        self.assertEqual(res_us["entries"], [])
        self.assertIn("Unclosed single quote", res_us["error"])

        dangling_bs = "[PROBE]\ncmd: rg -n foo \\\n[/PROBE]\n"
        res_bs = ProbeBlockLexer.lex_block(dangling_bs)
        self.assertFalse(res_bs["ok"])
        self.assertEqual(res_bs["entries"], [])
        self.assertIn("backslash continuation", res_bs["error"])

        heredoc_block = "[PROBE]\npython3 - << 'PY'\nprint(1)\nPY\n[/PROBE]\n"
        res_hd = ProbeBlockLexer.lex_block(heredoc_block)
        self.assertFalse(res_hd["ok"])
        self.assertEqual(res_hd["entries"], [])
        self.assertIn("Heredoc ('<<')", res_hd["error"])

        unclosed_tag = "[PROBE]\ncmd: pwd\n"
        res_ut = ProbeBlockLexer.lex_block(unclosed_tag)
        self.assertFalse(res_ut["ok"])
        self.assertEqual(res_ut["entries"], [])
        self.assertIn("Unclosed [PROBE]", res_ut["error"])


if __name__ == "__main__":
    unittest.main()
