"""Unit tests for mxy.tasks.FormDirectiveParser."""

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


class TestFormDirectiveParser(unittest.TestCase):
    """Verify non-disk [FORM] JSON parsing, security filtering, and style."""

    def test_isSensitiveFieldKey(self) -> None:
        """Detect password, payment, MFA, CSRF, and ViewState keys."""
        p_cls = tasks.FormDirectiveParser
        for bad in (
            "user_password",
            "credit_card_number",
            "card_cvv",
            "mfa_code",
            "totp",
            "__VIEWSTATE",
            "csrf_token",
            "RequestVerificationToken",
        ):
            self.assertTrue(p_cls.isSensitiveFieldKey(bad), msg=f"Missed {bad}")
        for ok in ("project_title", "org_name", "grant_summary", "city"):
            self.assertFalse(p_cls.isSensitiveFieldKey(ok), msg=f"False pos {ok}")

    def test_scanRawFormBlocks(self) -> None:
        """Extract top-level [FORM] blocks while ignoring embedded FILE literals."""
        p_cls = tasks.FormDirectiveParser
        ticks5 = chr(96) * 5
        raw = (
            f"{ticks5}text\n"
            "[FILE:tasks/data/sample.txt]\n"
            "[FORM]\n{\"fields\":[]}\n[/FORM]\n"
            "[/FILE:tasks/data/sample.txt]\n"
            "[FORM]\n"
            "{\"fields\":[{\"field_id\":\"title\",\"value\":\"HCIP\"}]}\n"
            "[/FORM]\n"
            f"{ticks5}\n"
        )
        blocks, errs = p_cls.scanRawFormBlocks(raw)
        self.assertEqual(errs, [])
        self.assertEqual(len(blocks), 1)
        self.assertTrue('"HCIP"' in blocks[0][1])

        unclosed_blocks, unclosed_errs = p_cls.scanRawFormBlocks("[FORM]\n{\"fields\":[]}\n")
        self.assertEqual(unclosed_blocks, [])
        self.assertEqual(len(unclosed_errs), 1)
        self.assertTrue("Unclosed [FORM]" in unclosed_errs[0]["message"])

    def test_validateFieldEntry(self) -> None:
        """Validate safe fields and reject sensitive keys or invalid kinds."""
        p_cls = tasks.FormDirectiveParser
        ok_entry, ok_err = p_cls.validateFieldEntry({
            "field_id": "summary",
            "selector": "#summary",
            "kind": "textarea",
            "value": "Waste-heat greenhouse.",
            "max_chars": 500,
            "max_words": 80,
            "note": "Concise pitch",
        })
        self.assertIsNone(ok_err)
        self.assertEqual(ok_entry["field_id"], "summary")
        self.assertEqual(ok_entry["max_chars"], 500)

        aria_entry, aria_err = p_cls.validateFieldEntry({
            "field_id": "province",
            "kind": "copy_only",
            "value": "Alberta",
        })
        self.assertIsNone(aria_err)
        self.assertTrue(aria_entry["copy_only"])

        bad_sec, sec_err = p_cls.validateFieldEntry({
            "field_id": "login_password",
            "value": "hunter2",
        })
        self.assertIsNone(bad_sec)
        self.assertTrue("sensitive" in (sec_err or ""))

        bad_kind, kind_err = p_cls.validateFieldEntry({
            "field_id": "title",
            "kind": "submit",
            "value": "Go",
        })
        self.assertIsNone(bad_kind)
        self.assertTrue("unsupported kind" in (kind_err or ""))

    def test_parseFormJson(self) -> None:
        """Parse valid [FORM] JSON as non-disk and reject malformed payloads."""
        p_cls = tasks.FormDirectiveParser
        payload = json.dumps({
            "target_url": "https://portal.example.ca/apply",
            "form_title": "Grant Application",
            "fields": [
                {"field_id": "org", "kind": "text", "value": "Acme Ag-Energy Corp."},
                {"field_id": "agree", "kind": "checkbox", "value": True},
            ],
        })
        parsed, err = p_cls.parseFormJson(payload)
        self.assertIsNone(err)
        self.assertTrue(parsed["non_disk"])
        self.assertEqual(len(parsed["fields"]), 2)

        bad_empty, err_empty = p_cls.parseFormJson('{"fields": []}')
        self.assertIsNone(bad_empty)
        self.assertTrue("non-empty 'fields'" in (err_empty or ""))

        bad_json, err_json = p_cls.parseFormJson("{not json")
        self.assertIsNone(bad_json)
        self.assertTrue("invalid JSON" in (err_json or ""))

    def test_reconcileParseResult(self) -> None:
        """Attach validated [FORM] payloads onto parse_res with zero disk writes."""
        p_cls = tasks.FormDirectiveParser
        raw = (
            "[FORM]\n"
            '{"target_url":"https://portal.example.ca","fields":'
            '[{"field_id":"applicant","kind":"text","value":"Acme Ag-Energy"}]}\n'
            "[/FORM]\n"
        )
        base = {"ok": True, "blocks": {"FILE": []}, "errors": [], "error_summary": None}
        out = p_cls.reconcileParseResult(raw, base)
        self.assertTrue(out["ok"], msg=out["error_summary"])
        self.assertEqual(len(out["blocks"]["FORM"]), 1)
        self.assertEqual(out["blocks"]["FILE"], [])

        bad_raw = (
            "[FORM]\n"
            '{"fields":[{"field_id":"csrf_token","value":"abc"}]}\n'
            "[/FORM]\n"
        )
        bad_base = {"ok": True, "blocks": {}, "errors": [], "error_summary": None}
        bad_out = p_cls.reconcileParseResult(bad_raw, bad_base)
        self.assertFalse(bad_out["ok"])
        self.assertTrue("sensitive" in (bad_out["error_summary"] or ""))

    def test_flow_static_verifiers(self) -> None:
        """Verify FormDirectiveParser and test mirror pass OO and OrwStyle checks."""
        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "FormDirectiveParser.py"
        tst_p = PROJECT_ROOT / "tests" / "python" / "mxy" / "tasks" / "TestFormDirectiveParser.py"
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(tst_p), [])


if __name__ == "__main__":
    unittest.main()
