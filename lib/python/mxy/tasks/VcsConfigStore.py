"""VCS configuration loader, OPSEC preflight verifier, and commit synthesizer."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .GitignoreHygieneVerifier import GitignoreHygieneVerifier
from .WorkspacePaths import WorkspacePaths


class VcsConfigStore:
    """Loads config/vcs.json, runs OPSEC preflight, and builds commit messages."""

    SCHEMA_VERSION = 1
    DEFAULT_CONFIG_REL = "config/vcs.json"
    DEFAULT_MAX_STAGED_BYTES = 2 * 1024 * 1024
    SAFE_BRANCH_TOKEN_RE = re.compile(r"[^A-Za-z0-9._-]+")
    SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
        ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
        ("GITHUB_TOKEN", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
        ("GITHUB_PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
        ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
        ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
        ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")),
        ("APP_PASSWORD", re.compile(r"GMAIL_APP_PASSWORD\s*=\s*['\"]?[A-Za-z0-9]{8,}")),
    )
    PII_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
        ("SSN_OR_SIN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    )
    DEFAULT_CONFIG: Dict[str, Any] = {
        "schema_version": 1,
        "default_provider": "github",
        "auto_seal_on_complete": True,
        "auto_ff_main": True,
        "auto_push_on_complete": False,
        "branch_prefix": "sprint/",
        "author_name": "MetaClaw Sprint Sealer",
        "author_email": "metaclaw@localhost",
        "opsec": {
            "require_gitignore_hygiene": True,
            "scan_secrets": True,
            "scan_pii": True,
            "max_staged_file_bytes": DEFAULT_MAX_STAGED_BYTES,
            "blocked_path_fragments": [
                ".env",
                ".exec_auth_token",
                ".gcloud_probe_ro",
                "credentials",
                "sa_key.json",
                "id_rsa",
                "id_ed25519",
                ".pem",
                ".p12",
                ".key",
            ],
            "blocked_extensions": [".pem", ".key", ".p12", ".pfx", ".kdbx", ".sqlite3"],
        },
        "providers": {
            "github": {
                "enabled": True,
                "kind": "github",
                "remote": "origin",
                "base_branch": "main",
                "push_requires_confirm": True,
            },
            "local_metaclaw": {
                "enabled": False,
                "kind": "local_metaclaw",
                "remote": "metaclaw-local",
                "base_branch": "main",
                "push_requires_confirm": True,
            },
        },
    }

    def __init__(
        self,
        paths: WorkspacePaths,
        config_path: Optional[Path] = None,
    ) -> None:
        """Bind WorkspacePaths and optional explicit config/vcs.json override."""
        self.paths: WorkspacePaths = paths
        self.config_path: Path = (
            Path(config_path).expanduser().resolve()
            if config_path is not None
            else (self.paths.projects_root / self.DEFAULT_CONFIG_REL)
        )

    @staticmethod
    def _normalizeRel(raw_rel: Any) -> str:
        """Normalize workspace-relative POSIX path without leading slashes."""
        clean = str(raw_rel or "").strip().replace("\\", "/")
        while clean.startswith("./"):
            clean = clean[2:]
        return clean.lstrip("/")

    def loadConfig(self) -> Dict[str, Any]:
        """Load config/vcs.json merged over safe defaults."""
        cfg = copy.deepcopy(self.DEFAULT_CONFIG)
        if not self.config_path.is_file():
            return cfg
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cfg
        if not isinstance(raw, Mapping):
            return cfg
        for key in (
            "default_provider",
            "auto_seal_on_complete",
            "auto_ff_main",
            "auto_push_on_complete",
            "branch_prefix",
            "author_name",
            "author_email",
        ):
            if key in raw and raw[key] is not None:
                cfg[key] = raw[key]
        if isinstance(raw.get("opsec"), Mapping):
            cfg["opsec"].update(dict(raw["opsec"]))
        if isinstance(raw.get("providers"), Mapping):
            for name, spec in raw["providers"].items():
                if isinstance(spec, Mapping):
                    merged = dict(cfg["providers"].get(name, {}))
                    merged.update(dict(spec))
                    cfg["providers"][str(name)] = merged
        return cfg

    def resolveProvider(
        self,
        provider_name: Optional[str] = None,
        remote_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Resolve active VCS provider configuration and remote name."""
        cfg = self.loadConfig()
        providers = cfg.get("providers") or {}
        chosen = str(provider_name or cfg.get("default_provider") or "github").strip()
        spec = providers.get(chosen)
        if not isinstance(spec, Mapping):
            raise ValueError(f"Unknown VCS provider: {chosen!r}")
        out = dict(spec)
        out["name"] = chosen
        if remote_override and str(remote_override).strip():
            out["remote"] = str(remote_override).strip()
        out.setdefault("remote", "origin")
        out.setdefault("base_branch", "main")
        out.setdefault("push_requires_confirm", True)
        return out

    def isAutoSealEnabled(self) -> bool:
        """Return True when Stage-4 completion auto-sealing is enabled."""
        return bool(self.loadConfig().get("auto_seal_on_complete", True))

    def isAutoFfMainEnabled(self) -> bool:
        """Return True when clean main fast-forward is enabled by default."""
        return bool(self.loadConfig().get("auto_ff_main", True))

    def isAutoPushEnabled(self) -> bool:
        """Return True when Stage-4 auto-push to remote is enabled."""
        return bool(self.loadConfig().get("auto_push_on_complete", False))

    def formatBranchName(self, sprint_id: str) -> str:
        """Format canonical per-sprint branch name such as sprint/<sprint_id>."""
        cfg = self.loadConfig()
        prefix = str(cfg.get("branch_prefix") or "sprint/").strip()
        if prefix and not prefix.endswith("/"):
            prefix = f"{prefix}/"
        token = self.SAFE_BRANCH_TOKEN_RE.sub("-", str(sprint_id or "").strip()).strip("-.")
        if not token:
            raise ValueError(f"Invalid sprint_id for branch name: {sprint_id!r}")
        return f"{prefix}{token}"

    @classmethod
    def scanContentOpsec(
        cls,
        rel_path: str,
        text: str,
        scan_secrets: bool = True,
        scan_pii: bool = True,
    ) -> List[Dict[str, str]]:
        """Scan UTF-8 file text for high-confidence secrets or sensitive PII."""
        findings: List[Dict[str, str]] = []
        if scan_secrets:
            for code, pat in cls.SECRET_PATTERNS:
                if pat.search(text):
                    findings.append({
                        "code": f"OPSEC_{code}",
                        "rel_path": rel_path,
                        "message": f"Blocked secret pattern {code} detected in {rel_path}.",
                    })
        if scan_pii:
            for code, pat in cls.PII_PATTERNS:
                if pat.search(text):
                    findings.append({
                        "code": f"OPSEC_{code}",
                        "rel_path": rel_path,
                        "message": f"Blocked PII pattern {code} detected in {rel_path}.",
                    })
        return findings

    def _checkPathPolicy(
        self,
        norm_rel: str,
        opsec: Mapping[str, Any],
    ) -> List[Dict[str, str]]:
        """Check one normalized path against blocked fragments and suffixes."""
        low = norm_rel.lower()
        violations: List[Dict[str, str]] = []
        for frag in opsec.get("blocked_path_fragments") or ():
            clean_frag = str(frag).strip().lower()
            if not clean_frag:
                continue
            if clean_frag == ".env" and low.endswith(".env.example"):
                continue
            if clean_frag in low:
                violations.append({
                    "code": "OPSEC_BLOCKED_PATH",
                    "rel_path": norm_rel,
                    "message": f"Path {norm_rel} matches blocked fragment {clean_frag!r}.",
                })
                break
        for ext in opsec.get("blocked_extensions") or ():
            clean_ext = str(ext).strip().lower()
            if clean_ext and low.endswith(clean_ext):
                violations.append({
                    "code": "OPSEC_BLOCKED_EXT",
                    "rel_path": norm_rel,
                    "message": f"Path {norm_rel} has blocked secret extension {clean_ext!r}.",
                })
                break
        return violations

    def verifyStagedPaths(
        self,
        rel_paths: Sequence[str],
        deleted_paths: Sequence[str] = (),
        content_by_rel: Optional[Mapping[str, bytes]] = None,
        verifier: Optional[GitignoreHygieneVerifier] = None,
    ) -> Dict[str, Any]:
        """Run gitignore hygiene, path policy, size cap, and secret/PII scans."""
        cfg = self.loadConfig()
        opsec = cfg.get("opsec") or {}
        norm_staged = [self._normalizeRel(p) for p in rel_paths if self._normalizeRel(p)]
        norm_deleted = [self._normalizeRel(p) for p in deleted_paths if self._normalizeRel(p)]
        violations: List[Dict[str, str]] = []
        hygiene = verifier or GitignoreHygieneVerifier(self.paths.projects_root)
        if opsec.get("require_gitignore_hygiene", True) and norm_staged:
            ignored = hygiene.check_ignored_paths(norm_staged)
            for rel in sorted(ignored):
                violations.append({
                    "code": "GITIGNORE_VIOLATION",
                    "rel_path": rel,
                    "message": f"Staged path {rel} is matched by .gitignore rules.",
                })
        max_bytes = int(opsec.get("max_staged_file_bytes") or self.DEFAULT_MAX_STAGED_BYTES)
        scan_sec = bool(opsec.get("scan_secrets", True))
        scan_pii = bool(opsec.get("scan_pii", True))
        for rel in norm_staged:
            violations.extend(self._checkPathPolicy(rel, opsec))
            raw_bytes = self._readCandidateBytes(rel, content_by_rel)
            if raw_bytes is None:
                continue
            if len(raw_bytes) > max_bytes:
                violations.append({
                    "code": "OPSEC_MAX_BYTES",
                    "rel_path": rel,
                    "message": f"File {rel} ({len(raw_bytes)} B) exceeds {max_bytes} B cap.",
                })
            if b"\x00" not in raw_bytes[:4096]:
                text = raw_bytes.decode("utf-8", errors="ignore")
                violations.extend(
                    self.scanContentOpsec(rel, text, scan_secrets=scan_sec, scan_pii=scan_pii)
                )
        return {
            "ok": len(violations) == 0,
            "checked_staged_count": len(norm_staged),
            "checked_deleted_count": len(norm_deleted),
            "violations": violations,
        }

    def _readCandidateBytes(
        self,
        norm_rel: str,
        content_by_rel: Optional[Mapping[str, bytes]],
    ) -> Optional[bytes]:
        """Read candidate file bytes from override map or resolved workspace disk."""
        if content_by_rel is not None and norm_rel in content_by_rel:
            return bytes(content_by_rel[norm_rel])
        target_p, err = self.paths.resolve_safe_file_target(norm_rel)
        if err is not None or target_p is None or not target_p.is_file():
            return None
        try:
            return target_p.read_bytes()
        except OSError:
            return None

    @classmethod
    def buildCommitMessage(
        cls,
        sprint_id: str,
        ledger: Optional[Mapping[str, Any]] = None,
        staged_paths: Sequence[str] = (),
        deleted_paths: Sequence[str] = (),
        test_receipt: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Synthesize structured commit message with scope, batches, and tests."""
        led = ledger if isinstance(ledger, Mapping) else {}
        projs = [str(p).strip() for p in (led.get("target_projects") or ()) if str(p).strip()]
        if not projs:
            projs = sorted({
                p.split("/", 1)[0]
                for p in [*staged_paths, *deleted_paths]
                if "/" in str(p)
            })
        scope = ",".join(projs[:3]) if projs else "workspace"
        title = str(led.get("title") or led.get("name") or sprint_id).strip()
        subject = f"sprint({scope}): {sprint_id} - {title}"
        if len(subject) > 96:
            subject = subject[:93].rstrip() + "..."
        lines: List[str] = [subject, "", f"Sprint-ID: {sprint_id}", f"Projects: {', '.join(projs) or 'workspace'}"]
        batches = [b for b in (led.get("batches") or ()) if isinstance(b, Mapping)]
        if batches:
            lines.append("")
            lines.append("Batches:")
            for batch in batches:
                bid = str(batch.get("id") or "?").strip()
                bstatus = str(batch.get("status") or "PENDING").upper()
                btitle = str(batch.get("title") or batch.get("name") or bid).strip()
                lines.append(f"- {bid} [{bstatus}]: {btitle}")
        lines.append("")
        lines.append(f"Paths: {len(staged_paths)} staged, {len(deleted_paths)} deleted")
        if isinstance(test_receipt, Mapping) and test_receipt:
            verdict = "PASS" if test_receipt.get("ok") else "UNVERIFIED"
            ran = ", ".join(str(p) for p in (test_receipt.get("ran_projects") or ())) or scope
            lines.append(f"Tests: {verdict} ({ran})")
        else:
            lines.append("Tests: NOT_RECORDED")
        return "\n".join(lines) + "\n"
