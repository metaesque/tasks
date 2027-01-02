"""Direct multi-lane work-card launcher for sprint, agy, and local_farm."""

import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib import error as url_error
from urllib import request as url_request

from mxy.core import workspace  # BaseWorkspacePaths, LocalOverlayResolver

from .ComposerSprintSeedNormalizer import ComposerSprintSeedNormalizer
from .WorkCardCatalog import WorkCardCatalog
from .WorkCardCodec import WorkCardCodec

HttpPostFn = Callable[[str, Mapping[str, Any]], Tuple[int, Dict[str, Any]]]
RunCmdFn = Callable[[Sequence[str], Path], subprocess.CompletedProcess[str]]


class WorkCardLauncher:
    """Dispatches work cards to ChatX sprint composer-queue or magent harness."""

    DEFAULT_BRIDGE_URL: str = "http://127.0.0.1:8766"
    COMPOSER_QUEUE_ROUTE: str = "/composer-queue"
    MAX_MVIP_BYTES: int = 75 * 1024
    MAX_PACK_NAME_CHARS: int = 20
    DEFAULT_HTTP_TIMEOUT_SEC: float = 15.0
    VALID_LANES: Tuple[str, ...] = ("sprint", "agy", "local_farm")
    HARNESS_LANES: Tuple[str, ...] = ("agy", "local_farm")
    CORE_ROUTERS: Tuple[str, ...] = (
        "AGENTS.md",
        "config/prompts/profiles/gemini_web.md",
    )
    RECON_TEMPLATE_REL: str = "config/prompts/sprint_recon.md"
    RECON_TIER: str = "mechanical"
    RECON_MODEL: str = "4 Carbon"
    RECON_HOME_ROW: str = "/carbon med"
    SPAWN_RIGHT_WINDOW: str = "right_docked_window"
    SPAWN_SAME_WINDOW: str = "same_window_tab"

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        work_dir: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
        http_post_fn: Optional[HttpPostFn] = None,
        run_cmd_fn: Optional[RunCmdFn] = None,
    ) -> None:
        """Bind zero-CWD workspace root, catalog, and injectable I/O seams."""
        self._environ = dict(environ) if environ is not None else None
        self.base_paths = workspace.BaseWorkspacePaths(
            anchor_file=Path(__file__),
            projects_root=projects_root,
            project_name="tasks",
            environ=self._environ,
        )
        self.projects_root = self.base_paths.projects_root
        self._explicit_work_dir = (
            Path(work_dir).expanduser().resolve() if work_dir else None
        )
        self._catalog = WorkCardCatalog(
            projects_root=self.projects_root,
            work_dir=self._explicit_work_dir,
            environ=self._environ,
        )
        self._http_post_fn = http_post_fn or self._defaultHttpPost
        self._run_cmd_fn = run_cmd_fn or self._defaultRunCmd

    @classmethod
    def _defaultHttpPost(
        cls, url: str, payload: Mapping[str, Any]
    ) -> Tuple[int, Dict[str, Any]]:
        """POST JSON payload to localhost ChatX bridge with X-Chatx-Client."""
        body = json.dumps(payload).encode("utf-8")
        req = url_request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-Chatx-Client": "mxy-work-launch",
            },
            method="POST",
        )
        try:
            with url_request.urlopen(
                req, timeout=cls.DEFAULT_HTTP_TIMEOUT_SEC
            ) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {"ok": True}
                return int(resp.status), parsed
        except url_error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except ValueError:
                parsed = {"ok": False, "error": raw or str(exc)}
            return int(exc.code), parsed
        except url_error.URLError as exc:
            return 0, {"ok": False, "error": str(exc.reason or exc)}

    @staticmethod
    def _defaultRunCmd(
        argv: Sequence[str], cwd: Path
    ) -> subprocess.CompletedProcess[str]:
        """Execute harness subprocess anchored at projects_root."""
        return subprocess.run(
            list(argv),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=False,
        )

    def _resolvePythonExe(self) -> str:
        """Resolve workspace virtualenv python3 falling back to sys.executable."""
        venv_py = self.projects_root / ".venv" / "bin" / "python3"
        if venv_py.is_file():
            return str(venv_py)
        return sys.executable

    def _cardFileRef(self, card: Mapping[str, Any]) -> str:
        """Return workspace- or overlay-relative POSIX path for card."""
        raw_fp = str(card.get("file_path") or "").strip()
        if not raw_fp:
            return str(card.get("rel_path") or "")
        mapped = workspace.LocalOverlayResolver.formatRel(
            self.projects_root, raw_fp, environ=self._environ
        )
        if mapped:
            return mapped
        fp = Path(raw_fp).resolve()
        try:
            return fp.relative_to(self.projects_root.resolve()).as_posix()
        except ValueError:
            return str(fp)

    @classmethod
    def _formatPackName(cls, work_id: str) -> str:
        """Format a deterministic <= 20-char .txt MVIP pack filename."""
        slug = re.sub(r"[^a-z0-9_]+", "_", work_id.lower()).strip("_") or "work"
        max_stem = cls.MAX_PACK_NAME_CHARS - 4
        return f"{slug[:max_stem]}.txt"

    @classmethod
    def _buildTaskDesc(cls, card: Mapping[str, Any]) -> str:
        """Build concise <= 500-char backtick-free objective preserving sprint_id."""
        work_id = str(card.get("id") or "WORK").strip()
        title = str(card.get("title") or work_id).replace("`", "").strip()
        projs = list(card.get("target_projects") or [])
        scope_str = ", ".join(projs) if projs else "workspace-general"
        card_rel = str(card.get("rel_path") or f"{work_id}.md")
        lines = [
            f"# Sprint {work_id}: {title}",
            (
                f"Authoritative sprint_id: {work_id} "
                "(preserve this exact sprint_id in your [SPRINT] manifest; "
                "do not rename it)."
            ),
            (
                f"Implement work card {card_rel} scoped to {scope_str}. "
                "Locate target files, OO headroom, and 1:1 tests."
            ),
        ]
        return "\n".join(lines)

    def _loadReconTemplate(self) -> str:
        """Load tracked config/prompts/sprint_recon.md template when present."""
        tpl_path = self.projects_root / self.RECON_TEMPLATE_REL
        if tpl_path.is_file():
            raw = tpl_path.read_text(encoding="utf-8").strip()
            if "{{TASK_DESCRIPTION}}" in raw:
                return raw.replace("`", "")
        return "{{TASK_DESCRIPTION}}"

    def _buildReconPrompt(self, card: Mapping[str, Any]) -> str:
        """Render deduplicated /carbon med Turn-1 Recon prompt from template."""
        task_desc = self._buildTaskDesc(card)
        body = self._loadReconTemplate().replace(
            "{{TASK_DESCRIPTION}}", task_desc
        )
        return ComposerSprintSeedNormalizer.dedupePromptHeaders(
            f"{self.RECON_HOME_ROW}\n{body}", gear="MED"
        )

    def _resolveAbsPath(self, ref: str) -> Path:
        """Resolve a workspace-relative or absolute file reference."""
        candidate = Path(ref)
        if candidate.is_absolute():
            return candidate
        return self.projects_root / candidate

    def buildMvipPack(
        self,
        card: Mapping[str, Any],
        max_bytes: int = MAX_MVIP_BYTES,
    ) -> Dict[str, Any]:
        """Select <= max_bytes MVIP router files for card target_projects."""
        projs = WorkCardCodec.normalizeProjects(card.get("target_projects"))
        card_ref = self._cardFileRef(card)
        required: List[str] = list(self.CORE_ROUTERS)
        for proj in projs:
            required.append(f"{proj}/docs/AGENTS.md")
        if card_ref:
            required.append(card_ref)

        optional: List[str] = []
        for proj in projs:
            optional.append(f"{proj}/Makefile")
            optional.append(f"{proj}/docs/INVENTORY.md")
        optional.append("WORKSPACE_INTERFACE.md")
        for proj in projs:
            optional.append(f"{proj}/docs/DESIGN.md")

        selected: List[str] = []
        dropped: List[Dict[str, Any]] = []
        seen: set[str] = set()
        total_bytes = 0

        for tier_name, candidates in (
            ("required", required),
            ("optional", optional),
        ):
            for ref in candidates:
                if not ref or ref in seen:
                    continue
                seen.add(ref)
                abs_p = self._resolveAbsPath(ref)
                if not abs_p.is_file():
                    continue
                size = abs_p.stat().st_size
                if total_bytes + size <= max_bytes:
                    selected.append(ref)
                    total_bytes += size
                else:
                    dropped.append(
                        {"path": ref, "bytes": size, "tier": tier_name}
                    )

        return {
            "files": selected,
            "total_bytes": total_bytes,
            "max_bytes": max_bytes,
            "dropped_files": dropped,
        }

    def buildSprintPayload(
        self,
        card: Mapping[str, Any],
        max_bytes: int = MAX_MVIP_BYTES,
        *,
        same_window: bool = False,
        warmup_turn1: bool = False,
    ) -> Dict[str, Any]:
        """Build /composer-queue enqueue payload with 4 Carbon MED Recon seed."""
        # TODO(mxy): shim-sunset — drop legacy window_dock once external callers read target/spawn_mode [when: CLI-HIERARCHY]
        work_id = str(card.get("id") or "WORK").strip()
        title = str(card.get("title") or work_id)
        projs = WorkCardCodec.normalizeProjects(card.get("target_projects"))
        mvip = self.buildMvipPack(card, max_bytes=max_bytes)
        task_desc = self._buildTaskDesc(card)
        prompt_txt = self._buildReconPrompt(card)
        target = "new" if same_window else "window"
        spawn_mode = (
            self.SPAWN_SAME_WINDOW if same_window else self.SPAWN_RIGHT_WINDOW
        )
        dock = "same_window" if same_window else "right"
        seed_manifest = {
            "sprint_id": work_id,
            "title": title,
            "target_projects": projs,
            "autonomy_mode": "yolo",
            "max_discovery_turns": 1,
            "gear": "MED",
            "tier": self.RECON_TIER,
            "model": self.RECON_MODEL,
            "prompt": task_desc,
        }
        return {
            "action": "enqueue",
            "mode": "send",
            "target": target,
            "gear": "MED",
            "tier": self.RECON_TIER,
            "model": self.RECON_MODEL,
            "allow_family_switch": True,
            "warmup_turn1": bool(warmup_turn1),
            "pack_name": self._formatPackName(work_id),
            "files": mvip["files"],
            "prompt": prompt_txt,
            "source_label": "mxy-work-launch",
            "start_sprint_discovery": True,
            "sprint_id": work_id,
            "title": title,
            "target_projects": projs,
            "autonomy_mode": "yolo",
            "max_discovery_turns": 1,
            "seed_discovery_state": {
                "seedManifest": seed_manifest,
                "autonomyMode": "yolo",
                "maxDiscoveryTurns": 1,
                "gear": "MED",
                "tier": self.RECON_TIER,
                "model": self.RECON_MODEL,
            },
            "spawn_mode": spawn_mode,
            "window_dock": dock,
            "window_hints": {
                "dock": dock,
                "position": "tab" if same_window else "right",
                "new_window": not same_window,
            },
            "mvip_bytes": mvip["total_bytes"],
            "mvip_max_bytes": mvip["max_bytes"],
            "mvip_dropped": mvip["dropped_files"],
        }

    def buildHarnessArgv(
        self, card: Mapping[str, Any], via: str
    ) -> List[str]:
        """Build zero-CWD magent harness run argv with --provider and --verify."""
        clean_via = str(via or "").strip().lower()
        if clean_via not in self.HARNESS_LANES:
            raise ValueError(
                f"Harness lane must be one of {self.HARNESS_LANES}, "
                f"got {via!r}"
            )
        magent_bin = self.projects_root / "agent" / "bin" / "magent.py"
        projs = WorkCardCodec.normalizeProjects(card.get("target_projects"))
        argv: List[str] = [
            self._resolvePythonExe(),
            str(magent_bin),
            "harness",
            "run",
            "--provider",
            clean_via,
            "--cwd",
            str(self.projects_root),
            "--verify",
        ]
        for proj in projs:
            argv.extend(["--add-dir", str(self.projects_root / proj)])
        argv.extend(["--prompt", self._buildTaskDesc(card)])
        return argv

    def _dispatchSprint(
        self,
        card: Mapping[str, Any],
        bridge_url: str,
        dry_run: bool,
        *,
        same_window: bool = False,
        warmup_turn1: bool = False,
    ) -> Dict[str, Any]:
        """Preview or POST sprint payload to /composer-queue."""
        endpoint = bridge_url.rstrip("/") + self.COMPOSER_QUEUE_ROUTE
        payload = self.buildSprintPayload(
            card, same_window=same_window, warmup_turn1=warmup_turn1
        )
        base: Dict[str, Any] = {
            "ok": True,
            "id": card["id"],
            "via": "sprint",
            "dry_run": bool(dry_run),
            "endpoint": endpoint,
            "target": payload["target"],
            "spawn_mode": payload["spawn_mode"],
            "tier": payload["tier"],
            "model": payload["model"],
            "warmup_turn1": payload["warmup_turn1"],
            "pack_name": payload["pack_name"],
            "files": payload["files"],
            "mvip_bytes": payload["mvip_bytes"],
            "mvip_max_bytes": payload["mvip_max_bytes"],
            "mvip_dropped": payload["mvip_dropped"],
            "window_hints": payload["window_hints"],
            "payload": payload,
        }
        if dry_run:
            return base
        status_code, resp = self._http_post_fn(endpoint, payload)
        ok_flag = 200 <= status_code < 300 and bool(resp.get("ok", True))
        base["ok"] = ok_flag
        base["http_status"] = status_code
        base["response"] = resp
        if not ok_flag:
            base["error"] = str(
                resp.get("error") or f"Bridge POST failed (HTTP {status_code})"
            )
        return base

    def _dispatchHarness(
        self,
        card: Mapping[str, Any],
        via: str,
        dry_run: bool,
    ) -> Dict[str, Any]:
        """Preview or execute magent harness run for agy or local_farm."""
        argv = self.buildHarnessArgv(card, via)
        base: Dict[str, Any] = {
            "ok": True,
            "id": card["id"],
            "via": via,
            "dry_run": bool(dry_run),
            "cwd": str(self.projects_root),
            "argv": argv,
        }
        if dry_run:
            return base
        proc = self._run_cmd_fn(argv, self.projects_root)
        base["returncode"] = int(proc.returncode)
        base["stdout"] = proc.stdout or ""
        base["stderr"] = proc.stderr or ""
        base["ok"] = proc.returncode == 0
        if proc.returncode != 0:
            base["error"] = (
                (proc.stderr or proc.stdout or "").strip()
                or f"magent harness run exited with {proc.returncode}"
            )
        return base

    def launch(
        self,
        work_id: str,
        via: str = "sprint",
        *,
        dry_run: bool = False,
        same_window: bool = False,
        warmup_turn1: bool = False,
        bridge_url: str = DEFAULT_BRIDGE_URL,
        work_dir: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        """Launch work_id via sprint, agy, or local_farm (or dry-run)."""
        clean_via = str(via or "").strip().lower()
        if clean_via not in self.VALID_LANES:
            raise ValueError(
                f"Unsupported launch lane {via!r}; "
                f"choose from {', '.join(self.VALID_LANES)}"
            )
        card = self._catalog.showCard(work_id, work_dir=work_dir)
        if clean_via == "sprint":
            return self._dispatchSprint(
                card,
                bridge_url,
                dry_run=dry_run,
                same_window=same_window,
                warmup_turn1=warmup_turn1,
            )
        return self._dispatchHarness(card, clean_via, dry_run=dry_run)

    @classmethod
    def formatLaunchReport(cls, result: Mapping[str, Any]) -> str:
        """Render a concise zero-backtick ASCII launch receipt or preview."""
        tag = "[OK]" if result.get("ok") else "[ERROR]"
        mode = "dry-run" if result.get("dry_run") else "dispatched"
        via = str(result.get("via") or "sprint")
        lines: List[str] = [
            f"{tag} Launch {result.get('id')} via {via} ({mode})",
        ]
        if via == "sprint":
            lines.append(f"  endpoint: {result.get('endpoint')}")
            lines.append(
                f"  pack    : {result.get('pack_name')} "
                f"({len(result.get('files') or [])} files, "
                f"{result.get('mvip_bytes', 0)}/{result.get('mvip_max_bytes', 0)} B)"
            )
            hints = result.get("window_hints") or {}
            lines.append(
                f"  window  : dock={hints.get('dock', 'right')} "
                f"new_window={hints.get('new_window', True)}"
            )
            for rel in result.get("files") or []:
                lines.append(f"  - {rel}")
        else:
            lines.append(f"  cwd     : {result.get('cwd')}")
            cmd_str = " ".join(str(x) for x in (result.get("argv") or []))
            lines.append(f"  command : {cmd_str}")
            if "returncode" in result:
                lines.append(f"  exit    : {result.get('returncode')}")
        if result.get("error"):
            lines.append(f"  error   : {result.get('error')}")
        return "\n".join(lines)
