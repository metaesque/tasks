from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from mxy.tasks.CodeValidator import CodeValidator
from mxy.tasks.JsonPatchApplier import JsonPatchApplier
from mxy.tasks.MarkdownSectionPatchApplier import MarkdownSectionPatchApplier
from mxy.tasks.SymbolPatchApplier import SymbolPatchApplier


class PatchFormatRegistry:
    """Pluggable format registry dispatching PATCH validation, splicing, slicing, and unit digests."""

    def __init__(
        self,
        validator: Optional[CodeValidator] = None,
        symbol_applier: Optional[SymbolPatchApplier] = None,
        json_applier: Optional[JsonPatchApplier] = None,
        markdown_applier: Optional[MarkdownSectionPatchApplier] = None,
    ) -> None:
        """Initialize built-in Symbol, JSON, and Markdown format adapters with optional overrides."""
        self.validator = validator or CodeValidator()
        self.symbol_applier = symbol_applier or SymbolPatchApplier(validator=self.validator)
        self.json_applier = json_applier or JsonPatchApplier(validator=self.validator)
        self.markdown_applier = markdown_applier or MarkdownSectionPatchApplier(
            validator=self.validator
        )
        self._formats_by_id: Dict[str, Dict[str, Any]] = {}
        self._suffix_to_id: Dict[str, str] = {}
        self._register_builtin_formats()

    def register_format(
        self,
        format_id: str,
        suffixes: Sequence[str],
        validate_fn: Callable[[str, Path, str], Tuple[Optional[str], Optional[str]]],
        apply_fn: Callable[[str, str, Path], Tuple[Optional[str], Optional[str]]],
        slice_fn: Optional[Callable[[str, Path, str], Tuple[Optional[Dict[str, Any]], Optional[str]]]] = None,
        digests_fn: Optional[Callable[[str, Path], Dict[str, str]]] = None,
        patched_units_fn: Optional[Callable[[str], Tuple[Optional[List[Tuple[str, str]]], Optional[str]]]] = None,
        valid_slice_fn: Optional[Callable[[str], bool]] = None,
        prose_links: bool = False,
    ) -> None:
        """Register or replace a patch/slice format adapter for one or more file suffixes."""
        clean_id = str(format_id or "").strip()
        norm_suffixes: List[str] = []
        for raw_ext in suffixes:
            ext = str(raw_ext or "").strip().lower()
            if not ext:
                continue
            if not ext.startswith("."):
                ext = "." + ext
            norm_suffixes.append(ext)
            self._suffix_to_id[ext] = clean_id
        self._formats_by_id[clean_id] = {
            "id": clean_id,
            "suffixes": tuple(norm_suffixes),
            "validate_fn": validate_fn,
            "apply_fn": apply_fn,
            "slice_fn": slice_fn,
            "digests_fn": digests_fn,
            "patched_units_fn": patched_units_fn,
            "valid_slice_fn": valid_slice_fn,
            "prose_links": bool(prose_links),
        }

    def supported_extensions(self) -> Tuple[str, ...]:
        """Return ordered tuple of all registered file extensions supporting Mode B PATCH."""
        ordered: List[str] = []
        for fmt in self._formats_by_id.values():
            for ext in fmt["suffixes"]:
                if ext not in ordered:
                    ordered.append(ext)
        return tuple(ordered)

    def get_format_for_path(self, target_path: Path | str) -> Optional[Dict[str, Any]]:
        """Return registered format descriptor for target_path suffix, or None if unsupported."""
        ext = Path(target_path).suffix.lower()
        fmt_id = self._suffix_to_id.get(ext)
        return self._formats_by_id.get(fmt_id) if fmt_id else None

    def supports_path(self, target_path: Path | str) -> bool:
        """Return True if target_path suffix is registered for surgical Mode B PATCH."""
        return self.get_format_for_path(target_path) is not None

    def supports_slice(self, target_path: Path | str) -> bool:
        """Return True if target_path suffix supports #Symbol or #Section slice extraction."""
        fmt = self.get_format_for_path(target_path)
        return bool(fmt and callable(fmt.get("slice_fn")))

    def is_valid_slice_spec(
        self, slice_spec: str, target_path: Optional[Path | str] = None
    ) -> bool:
        """Return True if slice_spec is syntactically valid for target_path (or any slice format)."""
        spec = str(slice_spec or "").strip()
        if not spec:
            return False
        if target_path is not None:
            fmt = self.get_format_for_path(target_path)
            checker = fmt.get("valid_slice_fn") if fmt else None
            return bool(checker(spec)) if callable(checker) else False
        return any(
            callable(fmt.get("valid_slice_fn")) and bool(fmt["valid_slice_fn"](spec))
            for fmt in self._formats_by_id.values()
        )

    def validate_patch(
        self, rel_path: str, target_path: Path | str, raw_patch_text: str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Normalize and pre-validate a Mode B [PATCH:rel_path] body via its registered adapter."""
        t_path = Path(target_path)
        norm = str(raw_patch_text or "").replace("\r\n", "\n").replace("\r", "\n")
        if norm.startswith(CodeValidator.BOM):
            norm = norm[1 :]
        norm = "\n".join(self.validator.strip_outer_fence(norm.splitlines()))
        fmt = self.get_format_for_path(t_path)
        if fmt is not None and fmt.get("prose_links"):
            norm = self.validator.unwrap_inline_code_stream_links(norm)
        else:
            norm = self.validator.unwrap_stream_links(norm)
            norm = self.validator.normalize_pipe_escapes(norm)
        if not norm.strip():
            return None, f"Empty patch payload in [PATCH:{rel_path}]."
        if fmt is None:
            ext = t_path.suffix.lower() or "(none)"
            exts_str = ", ".join(self.supported_extensions())
            return (
                None,
                f"Unsupported file extension '{ext}' in [PATCH:{rel_path}]; "
                f"[PATCH] supports {exts_str} (use [FILE:...] for other files).",
            )
        return fmt["validate_fn"](rel_path, t_path, norm)

    def apply_patch(
        self, source_text: str, raw_patch_text: str, target_path: Path | str
    ) -> Tuple[Optional[str], Optional[str]]:
        """Apply raw_patch_text onto source_text using the adapter bound to target_path."""
        t_path = Path(target_path)
        fmt = self.get_format_for_path(t_path)
        if fmt is None:
            return None, f"Unsupported file extension {t_path.suffix.lower()!r} for [PATCH:{t_path}]."
        return fmt["apply_fn"](source_text, raw_patch_text, t_path)

    def extract_slice(
        self, source_text: str, target_path: Path | str, slice_spec: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Extract a #Symbol or #Section slice from source_text for target_path."""
        t_path = Path(target_path)
        fmt = self.get_format_for_path(t_path)
        if fmt is None or not callable(fmt.get("slice_fn")):
            ext = t_path.suffix.lower() or "(none)"
            return None, f"Slice extraction is not supported for '{ext}' files."
        return fmt["slice_fn"](source_text, t_path, slice_spec)

    def compute_unit_digests(self, source_text: str, target_path: Path | str) -> Dict[str, str]:
        """Return per-unit SHA-256 digests ({symbol_or_section: sha256}) for commuting checks."""
        t_path = Path(target_path)
        fmt = self.get_format_for_path(t_path)
        if fmt is None or not callable(fmt.get("digests_fn")):
            return {}
        return fmt["digests_fn"](source_text, t_path)

    def extract_patched_units(
        self, target_path: Path | str, raw_patch_text: str
    ) -> Tuple[Optional[List[Tuple[str, str]]], Optional[str]]:
        """Extract [(op, unit_spec), ...] pairs targeted by raw_patch_text when unit-addressable."""
        t_path = Path(target_path)
        fmt = self.get_format_for_path(t_path)
        if fmt is None or not callable(fmt.get("patched_units_fn")):
            return None, None
        return fmt["patched_units_fn"](raw_patch_text)

    def _register_builtin_formats(self) -> None:
        def _val_symbol(rel_p: str, _tp: Path, norm: str) -> Tuple[Optional[str], Optional[str]]:
            _hunks, err = SymbolPatchApplier.parse_hunks(norm)
            if err is not None:
                return None, f"Invalid symbol hunks in [PATCH:{rel_p}]: {err}"
            return norm.strip("\n") + "\n", None

        def _val_json(rel_p: str, _tp: Path, norm: str) -> Tuple[Optional[str], Optional[str]]:
            _ops, err = JsonPatchApplier.parse_operations(norm, validator=self.validator)
            if err is not None:
                return None, f"Invalid JSON patch in [PATCH:{rel_p}]: {err}"
            return norm.strip() + "\n", None

        def _val_md(rel_p: str, _tp: Path, norm: str) -> Tuple[Optional[str], Optional[str]]:
            _hunks, err = MarkdownSectionPatchApplier.parse_hunks(norm)
            if err is not None:
                return None, f"Invalid Markdown section hunks in [PATCH:{rel_p}]: {err}"
            return norm.strip("\n") + "\n", None

        def _units_symbol(raw: str) -> Tuple[Optional[List[Tuple[str, str]]], Optional[str]]:
            hunks, err = SymbolPatchApplier.parse_hunks(raw)
            if err is not None or hunks is None:
                return None, err
            return [(h.op, h.symbol) for h in hunks], None

        def _units_md(raw: str) -> Tuple[Optional[List[Tuple[str, str]]], Optional[str]]:
            hunks, err = MarkdownSectionPatchApplier.parse_hunks(raw)
            if err is not None or hunks is None:
                return None, err
            return [(h["op"], h["target"]) for h in hunks], None

        self.register_format(
            format_id="symbol",
            suffixes=(".py", ".js", ".mjs", ".cjs"),
            validate_fn=_val_symbol,
            apply_fn=lambda src, patch, tp: self.symbol_applier.apply_patch(src, patch, tp),
            slice_fn=lambda src, tp, spec: SymbolPatchApplier.extract_symbol_slice(
                src, tp.suffix.lower(), spec
            ),
            digests_fn=lambda src, tp: SymbolPatchApplier.compute_symbol_digests(
                src, tp.suffix.lower()
            ),
            patched_units_fn=_units_symbol,
            valid_slice_fn=SymbolPatchApplier.is_valid_symbol_spec,
        )
        self.register_format(
            format_id="json",
            suffixes=(".json",),
            validate_fn=_val_json,
            apply_fn=lambda src, patch, _tp: self.json_applier.apply_patch(src, patch),
        )
        self.register_format(
            format_id="markdown",
            suffixes=MarkdownSectionPatchApplier.SUPPORTED_SUFFIXES,
            validate_fn=_val_md,
            apply_fn=lambda src, patch, tp: self.markdown_applier.apply_patch(src, patch, tp),
            slice_fn=lambda src, _tp, spec: MarkdownSectionPatchApplier.extract_section_slice(
                src, spec
            ),
            digests_fn=lambda src, _tp: MarkdownSectionPatchApplier.compute_section_digests(src),
            patched_units_fn=_units_md,
            valid_slice_fn=MarkdownSectionPatchApplier.is_valid_section_spec,
            prose_links=True,
        )
