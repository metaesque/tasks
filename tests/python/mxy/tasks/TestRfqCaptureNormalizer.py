"""Unit tests for mxy.tasks.RfqCaptureNormalizer [RFQ], [RFQ:<project>], and [JSON] parity."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.CaptureParser import CaptureParser  # noqa: E402
from mxy.tasks.RfqCaptureNormalizer import RfqCaptureNormalizer  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestRfqCaptureNormalizer(unittest.TestCase):
    """Verify [RFQ], [RFQ:<project>] slug stamping/conflicts, and [JSON] alias compatibility."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for proj in ("hcip", "hays", "tasks"):
            for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                (self.root / proj / sub).mkdir(parents=True, exist_ok=True)
        self.paths = WorkspacePaths(projects_root=self.root, domain_project="hcip")
        self.parser = CaptureParser(self.paths)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_slug_validation_and_stamping_and_file_body_immunity(self) -> None:
        self.assertTrue(RfqCaptureNormalizer.is_valid_project_slug("hays"))
        self.assertFalse(RfqCaptureNormalizer.is_valid_project_slug(""))
        self.assertFalse(RfqCaptureNormalizer.is_valid_project_slug("../escape"))

        capture = (
            "`````text\n"
            "[FILE:tasks/docs/AGENTS.md]\n"
            "# Doc mentioning [RFQ:ignored_inside_file]\n"
            "[RFQ]\n"
            "[/RFQ]\n"
            "[/FILE:tasks/docs/AGENTS.md]\n\n"
            "[RFQ:hays]\n"
            '{"replies_to_stage": [{"rfq_key": "01__vendor", "reply_markdown": "Hello"}]}\n'
            "[/RFQ:hays]\n"
            "`````\n"
        )
        blocks, err = self.parser.parse_strict(capture)
        self.assertIsNone(err)
        self.assertEqual(len(blocks["RFQ"]), 1)
        self.assertEqual(blocks["RFQ"], blocks["JSON"])
        parsed = json.loads(blocks["RFQ"][0])
        self.assertEqual(parsed["project_slug"], "hays")

    def test_rejects_conflicting_slug_mismatched_tags_and_bad_slugs(self) -> None:
        conflict = (
            "`````text\n[RFQ:hays]\n"
            '{"project_slug": "hcip", "replies_to_stage": []}\n'
            "[/RFQ:hays]\n`````"
        )
        _, err_conf = self.parser.parse_strict(conflict)
        self.assertIsNotNone(err_conf)
        self.assertIn("Conflicting project_slug", err_conf or "")

        cross_family = '`````text\n[RFQ]\n{"replies_to_stage": []}\n[/JSON]\n`````'
        _, err_cross = self.parser.parse_strict(cross_family)
        self.assertIsNotNone(err_cross)
        self.assertIn("Mismatched closing tag", err_cross or "")

        bad_slug = '`````text\n[RFQ:../bad]\n{"replies_to_stage": []}\n[/RFQ]\n`````'
        _, err_bad = self.parser.parse_strict(bad_slug)
        self.assertIsNotNone(err_bad)
        self.assertIn("Invalid or empty project slug", err_bad or "")


if __name__ == "__main__":
    unittest.main()
