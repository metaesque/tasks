"""Sequential [D###] and ADDENDUM SEGMENT auto-numberer for specification addenda."""

import re
import shutil
from pathlib import Path
from typing import Dict, List, Tuple


class AddendumNumberer:
    """Assigns sequential [D###] tags to symbolic [D_NEXT_k] placeholders."""

    DELTA_INT_RE = re.compile(r"\[D([0-9]{1,5})\]")
    SEG_INT_RE = re.compile(r"(?:ADDENDUM[ ]+)?SEGMENT[ ]+([0-9]+)", re.IGNORECASE)
    BARE_SEG_NEXT_RE = re.compile(r"(?<!SEGMENT )\[SEG_NEXT\]", re.IGNORECASE)
    PREFIXED_SEG_NEXT_RE = re.compile(r"\[SEG_NEXT\]", re.IGNORECASE)
    PLACEHOLDER_RE = re.compile(
        r"\[(D_NEXT(?:_[0-9]+)?|D_[A-Za-z][A-Za-z0-9_-]*|ADD-[A-Za-z0-9_-]+)\]"
    )
    SPECIAL_META = {"D_PRIOR_MAX", "D_FIRST", "D_LAST"}

    def __init__(self, default_prior_d: int = 205) -> None:
        """Set baseline prior delta number when starting a fresh addendum file."""
        self.default_prior_d = default_prior_d

    def get_counters(self, existing_text: str) -> Tuple[int, int]:
        """Return (highest_d_number, highest_segment_number) in existing_text."""
        d_nums = [int(m.group(1)) for m in self.DELTA_INT_RE.finditer(existing_text)]
        seg_nums = [int(m.group(1)) for m in self.SEG_INT_RE.finditer(existing_text)]
        max_d = max(d_nums) if d_nums else self.default_prior_d
        max_seg = max(seg_nums) if seg_nums else 0
        return max_d, max_seg

    def assign_ids(
        self, block_text: str, prior_max_d: int, prior_max_seg: int
    ) -> Tuple[str, int, int, Dict[str, str]]:
        """Replace symbolic delta/segment placeholders; return (text, max_d, max_seg, map)."""
        mapping: Dict[str, str] = {}
        cur_d = prior_max_d
        allocated: List[int] = []

        def repl(match: re.Match) -> str:
            nonlocal cur_d
            inner = match.group(1)
            up = inner.upper()
            if up in self.SPECIAL_META:
                return match.group(0)
            if up == "D_NEXT":
                cur_d += 1
                allocated.append(cur_d)
                return f"[D{cur_d}]"
            if up not in mapping:
                cur_d += 1
                allocated.append(cur_d)
                mapping[up] = f"[D{cur_d}]"
            return mapping[up]

        out = self.PLACEHOLDER_RE.sub(repl, block_text)
        explicit_ds = [
            int(m.group(1))
            for m in self.DELTA_INT_RE.finditer(out)
            if int(m.group(1)) > prior_max_d
        ]
        all_new = allocated if allocated else explicit_ds
        new_max_d = max(all_new) if all_new else prior_max_d
        first_d = min(all_new) if all_new else (prior_max_d + 1)
        last_d = max(all_new) if all_new else first_d

        next_seg = prior_max_seg + 1
        has_seg = (
            ("ADDENDUM SEGMENT" in out.upper())
            or ("[SEG_NEXT]" in out.upper())
            or ("SEG_NEXT" in out.upper())
        )
        new_max_seg = next_seg if has_seg else prior_max_seg

        out = self.BARE_SEG_NEXT_RE.sub(f"ADDENDUM SEGMENT {next_seg}", out)
        out = self.PREFIXED_SEG_NEXT_RE.sub(str(next_seg), out)
        out = out.replace("SEG_NEXT", str(next_seg))
        out = out.replace("[D_PRIOR_MAX]", f"[D{prior_max_d}]")
        out = out.replace("[D_FIRST]", f"[D{first_d}]")
        out = out.replace("[D_LAST]", f"[D{last_d}]")
        return out, new_max_d, new_max_seg, mapping

    def normalize_file_in_place(self, add_path: Path) -> int:
        """Rewrite non-standard delta placeholders inside an existing addendum file."""
        if not add_path.exists():
            print(f"  i Addendum file does not exist yet: {add_path}")
            return 0

        raw = add_path.read_text(encoding="utf-8-sig", errors="replace")
        max_d, max_seg = self.get_counters(raw)
        updated, new_max_d, _, mapping = self.assign_ids(raw, max_d, max_seg)

        if not mapping and updated == raw:
            print(f"  i {add_path.name} already uses sequential [D###] tags (highest = [D{max_d}]).")
            return 0

        bak_path = Path(str(add_path) + ".bak")
        shutil.copy2(add_path, bak_path)
        add_path.write_text(updated, encoding="utf-8")
        preview = ", ".join(f"[{k}]->{v}" for k, v in list(mapping.items())[:10])
        print(
            f"  + Normalized {len(mapping)} tag(s) in {add_path.name} "
            f"(backup at {bak_path.name}; new highest = [D{new_max_d}]): {preview}"
        )
        return len(mapping)
