"""Enforces <=250 KB dev/baseline and <=120 KB Recon Quick-Seed pack caps."""

import re
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

ResolveTokenFn = Callable[
    [str, Optional[str]], Tuple[Optional[str], int, Optional[int]]
]


class PresetPackCapper:
    """Caps dev/baseline presets at 250 KB and Recon seeds at 120 KB."""

    DEFAULT_PACK_MAX_BYTES: int = 250 * 1024
    RECON_PACK_MAX_BYTES: int = 120 * 1024
    DEFAULT_PROFILE: str = "gemini_web"
    BUNDLE_RE = re.compile(r"^@bundle:([A-Za-z0-9_.-]+)$", re.IGNORECASE)
    INTERFACE_DOC_RE = re.compile(r"^([A-Za-z0-9_.-]+)/docs/INTERFACE\.md$")
    BUNDLE_FALLBACK_DOCS: Tuple[str, ...] = (
        "AGENTS.md",
        "DESIGN.md",
        "DECISIONS.md",
        "CLI.md",
        "INVENTORY.md",
    )
    DEMOTE_DOC_SUFFIXES: Tuple[str, ...] = (
        "/docs/INTERFACE.md",
        "/docs/DECISIONS.md",
        "/docs/DESIGN.md",
        "/docs/CLI.md",
        "/docs/IMPLEMENTATION.md",
        "/docs/ROADMAP.md",
        "/docs/INVENTORY.md",
    )

    def __init__(self, resolve_fn: ResolveTokenFn) -> None:
        """Bind single-token file resolver callback."""
        self._resolve_fn = resolve_fn

    @staticmethod
    def isBaselineOrRecon(preset: Mapping[str, Any]) -> bool:
        """Return True when preset targets a baseline or Recon seed pack."""
        tier = str(preset.get("tier") or "").strip().lower()
        pid = str(preset.get("id") or "").strip().lower()
        pack_name = str(preset.get("pack_name") or "").strip().lower()
        return tier == "baseline" or "recon" in pid or "recon" in pack_name

    @classmethod
    def isCappedPreset(cls, preset: Mapping[str, Any]) -> bool:
        """Return True when preset enforces the <=250 KB dev/baseline cap."""
        tier = str(preset.get("tier") or "").strip().lower()
        return tier in ("baseline", "dev") or cls.isBaselineOrRecon(preset)

    def expandBundleDocs(
        self,
        bundle_tok: str,
        profile: Optional[str],
        excl_set: AbstractSet[str],
    ) -> List[Tuple[str, int]]:
        """Resolve <proj>/docs/{AGENTS,DESIGN,DECISIONS,CLI,INVENTORY}.md."""
        match = self.BUNDLE_RE.match(str(bundle_tok or "").strip())
        if not match:
            return []
        proj = match.group(1)
        docs: List[Tuple[str, int]] = []
        for leaf in self.BUNDLE_FALLBACK_DOCS:
            cand = f"{proj}/docs/{leaf}"
            if cand in excl_set:
                continue
            r_tok, b_sz, _ = self._resolve_fn(cand, profile)
            if r_tok and r_tok not in excl_set and b_sz > 0:
                docs.append((r_tok, b_sz))
        return docs

    def _replaceBundles(
        self,
        items: List[str],
        sizes: Dict[str, int],
        demoted: List[str],
        profile: Optional[str],
        excl_set: AbstractSet[str],
        max_bytes: int,
    ) -> List[str]:
        """Fallback >max_bytes @bundle:<proj> tokens to lean project docs."""
        out: List[str] = []
        cur_total = sum(sizes.get(t, 0) for t in items)
        for tok in items:
            if not self.BUNDLE_RE.match(tok):
                out.append(tok)
                continue
            b_sz = sizes.get(tok, 0)
            if b_sz <= max_bytes and cur_total <= max_bytes:
                out.append(tok)
                continue
            fallback_docs = self.expandBundleDocs(tok, profile, excl_set)
            if not fallback_docs:
                out.append(tok)
                continue
            added_bytes = 0
            for d_tok, d_sz in fallback_docs:
                if d_tok not in out and d_tok not in items:
                    out.append(d_tok)
                    sizes[d_tok] = d_sz
                    added_bytes += d_sz
                elif d_tok not in out:
                    out.append(d_tok)
            cur_total = cur_total - b_sz + added_bytes
            if tok not in demoted:
                demoted.append(tok)
        return out

    def _trimOverflow(
        self,
        items: List[str],
        sizes: Dict[str, int],
        demoted: List[str],
        req_set: AbstractSet[str],
        max_bytes: int,
    ) -> List[str]:
        """Drop optional attachments and secondary docs to fit max_bytes."""
        cand = list(items)
        if sum(sizes.get(t, 0) for t in cand) <= max_bytes:
            return cand
        opt_cands = [
            t
            for t in cand
            if t not in req_set and not t.endswith("/docs/AGENTS.md")
        ]
        for tok in sorted(opt_cands, key=lambda t: sizes.get(t, 0), reverse=True):
            if sum(sizes.get(t, 0) for t in cand) <= max_bytes:
                break
            if len(cand) <= 1:
                break
            cand = [t for t in cand if t != tok]
            if tok not in demoted:
                demoted.append(tok)
        return self._demoteDocs(cand, sizes, demoted, max_bytes)

    def capPackFiles(
        self,
        preset: Mapping[str, Any],
        resolved_files: Sequence[str],
        profile: Optional[str] = None,
        max_bytes: int = DEFAULT_PACK_MAX_BYTES,
        exclude_files: Optional[Sequence[str]] = None,
        required_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Enforce <=250 KB cap on dev/baseline packs with @bundle fallback."""
        eff_prof = (
            self.DEFAULT_PROFILE
            if profile is None
            else (str(profile).strip().lower() or None)
        )
        excl_set = {
            str(x).strip() for x in (exclude_files or ()) if str(x).strip()
        }
        req_set = {
            str(x).strip()
            for x in (required_files or ())
            if str(x).strip() and not self.BUNDLE_RE.match(str(x).strip())
        }
        items: List[str] = []
        sizes: Dict[str, int] = {}
        for raw_f in resolved_files:
            r_tok, b_sz, _ = self._resolve_fn(raw_f, eff_prof)
            tok = r_tok or str(raw_f).strip()
            if tok and tok not in sizes and tok not in excl_set:
                items.append(tok)
                sizes[tok] = b_sz
        if not self.isCappedPreset(preset):
            return {
                "resolved_files": items,
                "estimated_bytes": sum(sizes[t] for t in items),
                "demoted_files": [],
            }
        demoted: List[str] = []
        cand = self._replaceBundles(
            items, sizes, demoted, eff_prof, excl_set, max_bytes
        )
        cand = self._trimOverflow(cand, sizes, demoted, req_set, max_bytes)
        return {
            "resolved_files": cand,
            "estimated_bytes": sum(sizes.get(t, 0) for t in cand),
            "demoted_files": demoted,
        }

    def _subInterfaces(
        self,
        items: List[str],
        sizes: Dict[str, int],
        cand_sub: List[str],
        eff_prof: Optional[str],
        excl_set: AbstractSet[str],
        max_bytes: int,
    ) -> List[str]:
        """Substitute oversized <proj>/docs/INTERFACE.md with compact routers."""
        if not any(self.INTERFACE_DOC_RE.match(t) for t in items):
            return list(items)
        ws_tok, ws_sz, _ = (
            (None, 0, None)
            if "WORKSPACE_INTERFACE.md" in excl_set
            else self._resolve_fn("WORKSPACE_INTERFACE.md", eff_prof)
        )
        cand_items: List[str] = []
        inserted_ws = ws_tok in sizes if ws_tok else True
        for tok in items:
            m_if = self.INTERFACE_DOC_RE.match(tok)
            if not m_if:
                cand_items.append(tok)
                continue
            cand_sub.append(tok)
            if ws_tok and not inserted_ws:
                cand_items.append(ws_tok)
                sizes[ws_tok] = ws_sz
                inserted_ws = True
            inv_tok, inv_sz, _ = self._resolve_fn(
                f"{m_if.group(1)}/docs/INVENTORY.md", eff_prof
            )
            if inv_tok and inv_tok not in cand_items and inv_tok not in items:
                cand_items.append(inv_tok)
                sizes[inv_tok] = inv_sz
        for drop_tok in ("WORKSPACE_INVENTORY.md", "WORKSPACE_INTERFACE.md"):
            if (
                sum(sizes.get(t, 0) for t in cand_items) > max_bytes
                and drop_tok in cand_items
                and any(t.endswith("/docs/INVENTORY.md") for t in cand_items)
            ):
                cand_items = [t for t in cand_items if t != drop_tok]
                if drop_tok not in cand_sub:
                    cand_sub.append(drop_tok)
        return cand_items

    @classmethod
    def _demoteDocs(
        cls,
        cand_items: List[str],
        sizes: Dict[str, int],
        cand_sub: List[str],
        max_bytes: int,
    ) -> List[str]:
        """Demote secondary project docs largest-first when over max_bytes."""
        out = list(cand_items)
        for suffix in cls.DEMOTE_DOC_SUFFIXES:
            matching = sorted(
                (t for t in out if t.endswith(suffix)),
                key=lambda t: sizes.get(t, 0),
                reverse=True,
            )
            for d_tok in matching:
                if sum(sizes.get(t, 0) for t in out) <= max_bytes:
                    break
                proj_p = d_tok[: -len(suffix)]
                has_fb = f"{proj_p}/docs/AGENTS.md" in out or (
                    suffix != "/docs/INVENTORY.md"
                    and f"{proj_p}/docs/INVENTORY.md" in out
                )
                if has_fb:
                    out = [t for t in out if t != d_tok]
                    if d_tok not in cand_sub:
                        cand_sub.append(d_tok)
        return out

    def _demoteInvs(
        self,
        cand_items: List[str],
        cand_sub: List[str],
        sizes: Dict[str, int],
        eff_prof: Optional[str],
        max_bytes: int,
    ) -> List[str]:
        """Downgrade or drop secondary INVENTORY.md routers when over cap."""
        out = list(cand_items)
        if sum(sizes.get(t, 0) for t in out) <= max_bytes:
            return out
        inv_tokens = [t for t in out if t.endswith("/docs/INVENTORY.md")]
        ordered = sorted(
            inv_tokens,
            key=lambda t: (
                0 if t == "core/docs/INVENTORY.md" else 1,
                sizes.get(t, 0),
            ),
        )
        for inv_tok in ordered:
            if sum(sizes.get(t, 0) for t in out) <= max_bytes:
                break
            proj_p = inv_tok[: -len("/docs/INVENTORY.md")]
            ag_tok, ag_sz, _ = self._resolve_fn(
                f"{proj_p}/docs/AGENTS.md", eff_prof
            )
            if (
                ag_tok
                and 0 < ag_sz < sizes.get(inv_tok, 0)
                and ag_tok not in out
            ):
                out[out.index(inv_tok)] = ag_tok
                sizes[ag_tok] = ag_sz
                if inv_tok not in cand_sub:
                    cand_sub.append(inv_tok)
            elif len([t for t in out if t.endswith("/docs/INVENTORY.md")]) > 1:
                out = [t for t in out if t != inv_tok]
                if inv_tok not in cand_sub:
                    cand_sub.append(inv_tok)
        return out

    def capReconFiles(
        self,
        resolved_files: Sequence[str],
        profile: Optional[str] = None,
        max_bytes: int = RECON_PACK_MAX_BYTES,
        exclude_files: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Cap Recon or baseline seed files at max_bytes via router indexes."""
        eff_prof = (
            self.DEFAULT_PROFILE
            if profile is None
            else (str(profile).strip().lower() or None)
        )
        excl_set = {
            str(x).strip() for x in (exclude_files or ()) if str(x).strip()
        }
        items: List[str] = []
        sizes: Dict[str, int] = {}
        for raw_f in resolved_files:
            r_tok, b_sz, _ = self._resolve_fn(raw_f, eff_prof)
            tok = r_tok or str(raw_f).strip()
            if tok and tok not in sizes and tok not in excl_set:
                items.append(tok)
                sizes[tok] = b_sz
        orig_total = sum(sizes[t] for t in items)
        if orig_total <= max_bytes:
            return {
                "resolved_files": items,
                "estimated_bytes": orig_total,
                "substituted_interfaces": [],
            }
        cand_sub: List[str] = []
        cand = self._subInterfaces(
            items, sizes, cand_sub, eff_prof, excl_set, max_bytes
        )
        cand = self._demoteDocs(cand, sizes, cand_sub, max_bytes)
        cand = self._demoteInvs(cand, cand_sub, sizes, eff_prof, max_bytes)
        cand_total = sum(sizes.get(t, 0) for t in cand)
        if cand_total >= orig_total:
            return {
                "resolved_files": items,
                "estimated_bytes": orig_total,
                "substituted_interfaces": [],
            }
        return {
            "resolved_files": cand,
            "estimated_bytes": cand_total,
            "substituted_interfaces": cand_sub,
        }
