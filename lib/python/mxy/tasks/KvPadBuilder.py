"""CSPRNG attachment EOF pad builder ([WMC-FILE-PAD ...]) for Proof-of-KV-Possession."""

import re
import secrets
from typing import Any, Dict, List, Tuple


class KvPadBuilder:
    """Builds and parses CSPRNG 8-slot 6-hex [WMC-FILE-PAD ...] attachment EOF trailers."""

    DEFAULT_FILE_SLOTS = 8
    DEFAULT_HEX_LEN = 6
    HEX_ALPHABET = "0123456789abcdef"

    SAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9_.-]+")
    FILE_ID_NUM_RE = re.compile(r"^F?0*(\d+)$", re.IGNORECASE)
    FILE_PAD_LINE_RE = re.compile(
        r"\[WMC-FILE-PAD\s+id=(F\d+)\s+file=([^\s:\]]+):\s*([^\]]+)\]",
        re.IGNORECASE,
    )
    TRAILING_PAD_RE = re.compile(
        r"(?:\r?\n)*\[WMC-FILE-PAD\s+id=F\d+\s+file=[^\]]+\]\s*$",
        re.IGNORECASE,
    )
    SLOT_PAIR_RE = re.compile(r"(\d+)\s*=\s*([0-9a-fA-F]{4,16})")

    @classmethod
    def sanitize_identifier(
        cls, raw_val: Any, fallback: str = "attachment.txt", max_len: int = 64
    ) -> str:
        """Sanitize an attachment filename or token for safe bracketed WMC-FILE-PAD headers."""
        cleaned = cls.SAFE_CHARS_RE.sub("_", str(raw_val or "").strip()).strip("_")
        trimmed = cleaned[: max(1, int(max_len))]
        return trimmed or fallback

    @classmethod
    def normalize_file_id(cls, raw_id: Any = 1, fallback_index: int = 1) -> str:
        """Normalize an integer or F{n} identifier into canonical uppercase F{n} notation."""
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            return f"F{max(1, raw_id)}"
        raw_str = str(raw_id or "").strip()
        match = cls.FILE_ID_NUM_RE.match(raw_str)
        if match:
            return f"F{max(1, int(match.group(1)))}"
        return f"F{max(1, int(fallback_index))}"

    @classmethod
    def generate_hex_secret(cls, hex_len: int = DEFAULT_HEX_LEN) -> str:
        """Generate a lowercase CSPRNG hexadecimal token of hex_len characters."""
        count = max(4, min(16, int(hex_len)))
        return "".join(secrets.choice(cls.HEX_ALPHABET) for _ in range(count))

    @classmethod
    def build_file_eof_pad(
        cls,
        file_id: Any = 1,
        file_name: str = "attachment.txt",
        slot_count: int = DEFAULT_FILE_SLOTS,
        hex_len: int = DEFAULT_HEX_LEN,
    ) -> Dict[str, Any]:
        """Mint an 8-slot 6-hex [WMC-FILE-PAD ...] trailer and structured metadata dictionary."""
        norm_id = cls.normalize_file_id(file_id)
        safe_name = cls.sanitize_identifier(file_name, fallback="attachment.txt", max_len=64)
        total_slots = max(1, min(64, int(slot_count)))
        slots: Dict[str, str] = {}
        pair_tokens: List[str] = []
        for slot_idx in range(1, total_slots + 1):
            secret = cls.generate_hex_secret(hex_len)
            slots[str(slot_idx)] = secret
            pair_tokens.append(f"{slot_idx}={secret}")

        pad_line = f"[WMC-FILE-PAD id={norm_id} file={safe_name}: {' '.join(pair_tokens)}]"
        return {
            "file_id": norm_id,
            "fileId": norm_id,
            "file_name": safe_name,
            "fileName": safe_name,
            "slot_count": total_slots,
            "slotCount": total_slots,
            "slots": slots,
            "pad_line": pad_line,
            "padLine": pad_line,
        }

    @classmethod
    def append_eof_pad_to_text(
        cls,
        content: str,
        file_id: Any = 1,
        file_name: str = "attachment.txt",
        slot_count: int = DEFAULT_FILE_SLOTS,
        hex_len: int = DEFAULT_HEX_LEN,
    ) -> Tuple[str, Dict[str, Any]]:
        """Append a fresh [WMC-FILE-PAD ...] trailer idempotently to UTF-8 pack content."""
        base_text = cls.TRAILING_PAD_RE.sub("", str(content or "")).rstrip("\r\n")
        pad_meta = cls.build_file_eof_pad(
            file_id=file_id,
            file_name=file_name,
            slot_count=slot_count,
            hex_len=hex_len,
        )
        pad_line = pad_meta["pad_line"]
        stamped = f"{base_text}\n\n{pad_line}\n" if base_text else f"{pad_line}\n"
        return stamped, pad_meta

    @classmethod
    def parse_file_eof_pads(cls, raw_text: str) -> List[Dict[str, Any]]:
        """Extract all [WMC-FILE-PAD ...] trailers and slot maps from raw_text."""
        results: List[Dict[str, Any]] = []
        for match in cls.FILE_PAD_LINE_RE.finditer(str(raw_text or "")):
            norm_id = cls.normalize_file_id(match.group(1))
            safe_name = cls.sanitize_identifier(match.group(2))
            slots: Dict[str, str] = {}
            for slot_match in cls.SLOT_PAIR_RE.finditer(match.group(3)):
                idx = int(slot_match.group(1))
                if idx >= 1:
                    slots[str(idx)] = slot_match.group(2).lower()
            if not slots:
                continue
            max_slot = max(int(k) for k in slots)
            pad_line = match.group(0)
            results.append(
                {
                    "file_id": norm_id,
                    "fileId": norm_id,
                    "file_name": safe_name,
                    "fileName": safe_name,
                    "slot_count": max_slot,
                    "slotCount": max_slot,
                    "slots": slots,
                    "pad_line": pad_line,
                    "padLine": pad_line,
                }
            )
        return results
