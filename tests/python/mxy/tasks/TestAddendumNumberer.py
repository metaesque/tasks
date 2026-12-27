"""Unit tests for mxy.tasks.AddendumNumberer."""

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.AddendumNumberer import AddendumNumberer  # noqa: E402


class TestAddendumNumberer(unittest.TestCase):
    """Verify sequential [D###] and segment placeholder substitution."""

    def test_assigns_sequential_deltas(self) -> None:
        num = AddendumNumberer(default_prior_d=205)
        max_d, max_seg = num.get_counters("Existing [D205] text.")
        self.assertEqual((max_d, max_seg), (205, 0))
        out, new_d, new_seg, mapping = num.assign_ids(
            "## ADDENDUM SEGMENT [SEG_NEXT]\n* [D_NEXT_1] First\n* [D_NEXT_2] Second ([D_NEXT_1])",
            max_d,
            max_seg,
        )
        self.assertEqual((new_d, new_seg), (207, 1))
        self.assertIn("## ADDENDUM SEGMENT 1", out)
        self.assertIn("[D206] First", out)
        self.assertIn("[D207] Second ([D206])", out)
        self.assertEqual(mapping["D_NEXT_1"], "[D206]")

    def test_bare_seg_next_expands_to_parseable_segment_heading(self) -> None:
        num = AddendumNumberer(default_prior_d=250)
        out, new_d, new_seg, _ = num.assign_ids(
            "## [SEG_NEXT] - RED-TEAM DELTAS\n* [D_NEXT_1] Fix parity",
            250,
            0,
        )
        self.assertEqual((new_d, new_seg), (251, 1))
        self.assertIn("## ADDENDUM SEGMENT 1 - RED-TEAM DELTAS", out)
        self.assertEqual(num.get_counters(out), (251, 1))


if __name__ == "__main__":
    unittest.main()
