"""Unit tests for mxy.tasks.KvPadBuilder CSPRNG attachment EOF pad generation and parsing."""

import re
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

from mxy.tasks.KvPadBuilder import KvPadBuilder  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestKvPadBuilder(unittest.TestCase):
    """Verifies [WMC-FILE-PAD ...] formatting, CSPRNG uniqueness, idempotency, and OO bounds."""

    def test_build_file_eof_pad_emits_8_slot_6_hex_without_angle_brackets(self) -> None:
        pad_a = KvPadBuilder.build_file_eof_pad(1, "sprint_seed_pack.txt")
        pad_b = KvPadBuilder.build_file_eof_pad("f02", "bad name<>:[1].txt")

        self.assertEqual(pad_a["file_id"], "F1")
        self.assertEqual(pad_a["fileId"], "F1")
        self.assertEqual(pad_a["slot_count"], 8)
        self.assertEqual(len(pad_a["slots"]), 8)
        self.assertNotIn("<", pad_a["pad_line"])
        self.assertNotIn(">", pad_a["pad_line"])
        self.assertRegex(
            pad_a["pad_line"],
            r"^\[WMC-FILE-PAD id=F1 file=sprint_seed_pack\.txt: "
            r"1=[0-9a-f]{6} 2=[0-9a-f]{6} 3=[0-9a-f]{6} 4=[0-9a-f]{6} "
            r"5=[0-9a-f]{6} 6=[0-9a-f]{6} 7=[0-9a-f]{6} 8=[0-9a-f]{6}\]$",
        )

        self.assertEqual(pad_b["file_id"], "F2")
        self.assertNotIn("<", pad_b["file_name"])
        self.assertNotIn(">", pad_b["file_name"])
        self.assertNotEqual(pad_a["slots"], pad_b["slots"])

    def test_append_eof_pad_is_idempotent_and_round_trips_parser(self) -> None:
        raw_pack = "# METACLAW MULTI-FILE PACK\nBody line 1\nBody line 2\n"
        stamped_1, meta_1 = KvPadBuilder.append_eof_pad_to_text(
            raw_pack, file_id=1, file_name="pair_pack.txt"
        )
        self.assertTrue(stamped_1.endswith(meta_1["pad_line"] + "\n"))

        stamped_2, meta_2 = KvPadBuilder.append_eof_pad_to_text(
            stamped_1, file_id=1, file_name="pair_pack.txt"
        )
        matches = re.findall(r"\[WMC-FILE-PAD\b", stamped_2)
        self.assertEqual(len(matches), 1)
        self.assertIn("Body line 2\n\n" + meta_2["pad_line"], stamped_2)

        parsed = KvPadBuilder.parse_file_eof_pads(stamped_2)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["file_id"], "F1")
        self.assertEqual(parsed[0]["file_name"], "pair_pack.txt")
        self.assertEqual(parsed[0]["slots"], meta_2["slots"])

        empty_stamped, empty_meta = KvPadBuilder.append_eof_pad_to_text("", file_id="invalid")
        self.assertEqual(empty_meta["file_id"], "F1")
        self.assertEqual(empty_stamped, empty_meta["pad_line"] + "\n")

    def test_kv_pad_builder_satisfies_oo_granularity_bounds(self) -> None:
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        src_path = PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "KvPadBuilder.py"
        violations = verifier.inspect_python_file(
            "tasks/lib/python/mxy/tasks/KvPadBuilder.py",
            src_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
