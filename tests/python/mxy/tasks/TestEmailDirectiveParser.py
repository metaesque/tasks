"""Unit tests for mxy.tasks.EmailDirectiveParser."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy import tasks  # noqa: E402


class TestEmailDirectiveParser(unittest.TestCase):
    """Tests for EMAIL_READ and EMAIL_DRAFT parsing and fail-closed guards."""

    def test_scanRawBlocks_ignores(self) -> None:
        """scanRawBlocks ignores tags inside FILE blocks and code fences."""
        ticks = chr(96) * 5
        raw = (
            f"{ticks}text\n"
            "[FILE:tasks/data/sample.py]\n"
            'TEXT = "[EMAIL_DRAFT]\\n{}\\n[/EMAIL_DRAFT]"\n'
            "[/FILE:tasks/data/sample.py]\n"
            "```text\n"
            "[EMAIL_READ]\n{}\n[/EMAIL_READ]\n"
            "```\n"
            "[EMAIL_READ]\n"
            '{"query": "from:alice@example.com"}\n'
            "[/EMAIL_READ]\n"
            f"{ticks}\n"
        )
        found, errs = tasks.EmailDirectiveParser.scanRawBlocks(raw)
        self.assertEqual(errs, [])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["channel"], "EMAIL_READ")

    def test_scanRawBlocks_unclosed(self) -> None:
        """scanRawBlocks reports unclosed EMAIL_DRAFT tags fail-closed."""
        raw = '[EMAIL_DRAFT]\n{"to": "a@example.com"}\n'
        found, errs = tasks.EmailDirectiveParser.scanRawBlocks(raw)
        self.assertEqual(found, [])
        self.assertEqual(len(errs), 1)
        self.assertEqual(errs[0]["channel"], "EMAIL_DRAFT")

    def test_parseReadJson_defaults(self) -> None:
        """parseReadJson applies bounded defaults and preserves valid opts."""
        parsed, err = tasks.EmailDirectiveParser.parseReadJson(
            json.dumps({"query": "subject:quote"})
        )
        self.assertIsNone(err)
        assert parsed is not None
        self.assertEqual(parsed["query"], "subject:quote")
        self.assertEqual(parsed["mailbox"], "[Gmail]/All Mail")
        self.assertEqual(parsed["max_messages"], 10)
        self.assertEqual(parsed["max_threads"], 5)
        self.assertTrue(parsed["redact_tokens"])
        self.assertEqual(parsed["mode"], "threads")

    def test_parseReadJson_bounds(self) -> None:
        """parseReadJson rejects out-of-range caps and boolean integers."""
        for payload in (
            {"query": ""},
            {"query": "ok", "max_messages": 26},
            {"query": "ok", "max_threads": 11},
            {"query": "ok", "max_messages": True},
            {"query": "ok", "redact_tokens": "yes"},
            {"query": "ok", "mode": "raw"},
            {"query": "ok", "extra": 1},
        ):
            parsed, err = tasks.EmailDirectiveParser.parseReadJson(
                json.dumps(payload)
            )
            self.assertIsNone(parsed)
            self.assertIsNotNone(err)

    def test_parseDraftJson_valid(self) -> None:
        """parseDraftJson normalizes recipients, references, and defaults."""
        parsed, err = tasks.EmailDirectiveParser.parseDraftJson(
            json.dumps(
                {
                    "account": "work",
                    "to": "alice@example.com, bob@example.com",
                    "cc": ["carol@example.com"],
                    "subject": "Re: Quote",
                    "body_md": "Thanks for the update.",
                    "in_reply_to": "<msg1@example.com>",
                    "references": "<msg0@example.com> <msg1@example.com>",
                    "slug": "quote-reply",
                    "forbidden_terms": ["SECRET-CODE"],
                    "stage_mode": "eml",
                }
            )
        )
        self.assertIsNone(err)
        assert parsed is not None
        self.assertEqual(
            parsed["to"], ["alice@example.com", "bob@example.com"]
        )
        self.assertEqual(parsed["cc"], ["carol@example.com"])
        self.assertEqual(
            parsed["references"],
            ["<msg0@example.com>", "<msg1@example.com>"],
        )
        self.assertEqual(parsed["stage_mode"], "eml")

    def test_parseDraftJson_forbidden(self) -> None:
        """parseDraftJson rejects send, auto_send, smtp, and expunge keys."""
        base = {
            "to": "alice@example.com",
            "subject": "Hello",
            "body_md": "Body text",
        }
        for bad_key in ("send", "auto_send", "smtp_host", "expunge"):
            payload = dict(base)
            payload[bad_key] = True
            parsed, err = tasks.EmailDirectiveParser.parseDraftJson(
                json.dumps(payload)
            )
            self.assertIsNone(parsed)
            self.assertTrue(
                "Forbidden key" in (err or ""),
                f"Expected forbidden key error for {bad_key}: {err!r}",
            )

    def test_reconcileParseResult_standalone(self) -> None:
        """reconcileParseResult strips synthetic NONE errors for email tags."""
        base_res = {
            "ok": False,
            "blocks": {"FILE": []},
            "errors": [
                {
                    "channel": "NONE",
                    "rel_path": None,
                    "line": 1,
                    "open_line": 1,
                    "message": "Zero tags found.",
                }
            ],
            "error_summary": "Zero tags found.",
        }
        raw = '[EMAIL_READ]\n{"query": "newer_than:7d"}\n[/EMAIL_READ]\n'
        out = tasks.EmailDirectiveParser.reconcileParseResult(raw, base_res)
        self.assertTrue(out["ok"], out["error_summary"])
        self.assertEqual(len(out["blocks"]["EMAIL_READ"]), 1)
        self.assertEqual(out["blocks"]["EMAIL_DRAFT"], [])

        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "EmailDirectiveParser.py"
        )
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])


if __name__ == "__main__":
    unittest.main()
