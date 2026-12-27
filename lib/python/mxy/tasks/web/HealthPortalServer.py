"""Port-7707 BorgWebServer portal hosting the workspace health matrix UI."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from mxy import tasks  # ContinuousTestScheduler, TestHealthLedger
from mxy.core import web  # BlobStoreAdapter, BorgWebServer, OidcAndMagicLinkAuth, RolePolicyEngine
from mxy.core import workspace  # BaseWorkspacePaths

from .HealthDashboardRenderer import HealthDashboardRenderer

BridgeCaller = Callable[[str, Dict[str, Any], float], Tuple[int, Dict[str, Any]]]


class HealthPortalServer:
    """Serves port-7707 health matrix HTML, JSON APIs, and Borg endpoints."""

    DEFAULT_HOST = "127.0.0.1"
    DEFAULT_PORT = 7707
    DEFAULT_BRIDGE_URL = "http://127.0.0.1:8766"
    VERSION = "1.0.0"

    def __init__(
        self,
        projects_root: Optional[Path | str] = None,
        ledger: Optional[tasks.TestHealthLedger] = None,
        scheduler: Optional[tasks.ContinuousTestScheduler] = None,
        bridge_url: str = DEFAULT_BRIDGE_URL,
        cors_origin: str = "*",
        secret_key: Optional[str] = None,
        bridge_caller: Optional[BridgeCaller] = None,
        clock_fn: Callable[[], float] = time.time,
        environ: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind workspace root, ledger, scheduler, BorgWebServer, and seams."""
        self._root = workspace.BaseWorkspacePaths.resolveWorkspaceRoot(
            anchor_file=Path(__file__),
            projects_root=projects_root,
        )
        self._environ = dict(os.environ if environ is None else environ)
        self._clock_fn = clock_fn
        self._cors_origin = str(cors_origin or "*")
        self._bridge_url = str(bridge_url or self.DEFAULT_BRIDGE_URL).rstrip("/")
        self._bridge_caller = (
            bridge_caller if bridge_caller is not None else self._defaultBridgePost
        )
        self._ledger = ledger or tasks.TestHealthLedger(
            projects_root=self._root, clock_fn=clock_fn
        )
        self._scheduler = scheduler or tasks.ContinuousTestScheduler(
            projects_root=self._root,
            ledger=self._ledger,
            clock_fn=clock_fn,
            quiet=True,
        )
        self._borg = self._buildBorgServer(secret_key=secret_key)

    def _buildBorgServer(self, secret_key: Optional[str] = None) -> web.BorgWebServer:
        """Construct read-only mxy.core.web.BorgWebServer for Borg routes."""
        policy = web.RolePolicyEngine(
            roles={
                "public": {"read_scopes": ["health:read", "artifact:read"]},
                "root": {
                    "read_scopes": ["*"],
                    "write_scopes": ["*", "health:write"],
                    "inherits": ["public"],
                },
            },
            default_roles=("public",),
        )
        eff_secret = (
            secret_key
            or self._environ.get("WMC_HEALTH_SECRET")
            or "metaclaw-local-health-7707-key"
        )
        auth = web.OidcAndMagicLinkAuth(
            secret_key=eff_secret,
            policy=policy,
            profile_id="todo-health",
            clock_fn=self._clock_fn,
            allow_anonymous_public=True,
        )
        blob_root = self._ledger.historyPath().parent
        blob_store = web.BlobStoreAdapter(blob_root)
        return web.BorgWebServer(
            project_name="tasks",
            projects_root=self._root,
            blob_store=blob_store,
            auth=auth,
            policy=policy,
            version=self.VERSION,
            gemx_bridge_url=self._bridge_url,
            enable_gemx_bridge=True,
            bridge_caller=self._bridge_caller,
            clock_fn=self._clock_fn,
            cors_origin=self._cors_origin,
        )

    @classmethod
    def resolvePort(
        cls,
        environ: Optional[Mapping[str, str]] = None,
        default_port: int = DEFAULT_PORT,
    ) -> int:
        """Resolve listening port honoring PORT env var or default 7707."""
        env = os.environ if environ is None else environ
        raw = str(env.get("PORT") or "").strip()
        if raw:
            try:
                val = int(raw)
                if 1 <= val <= 65535:
                    return val
            except ValueError:
                pass
        return int(default_port)

    @staticmethod
    def _defaultBridgePost(
        url: str, payload: Dict[str, Any], timeout_sec: float = 5.0
    ) -> Tuple[int, Dict[str, Any]]:
        """POST JSON payload to loopback ChelaX Server bridge and parse reply."""
        raw_body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=raw_body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Chelax-Client": "health-portal-7707",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                txt = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(txt) if txt.strip() else {}
                return int(resp.status), parsed if isinstance(parsed, dict) else {"raw": txt}
        except urllib.error.HTTPError as exc:
            txt = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            return int(exc.code), {"ok": False, "error": txt[:200]}
        except (OSError, urllib.error.URLError, ValueError) as exc:
            return 502, {"ok": False, "error": str(exc)}

    def discoverCanaryDomains(self) -> List[str]:
        """Read dynamic domain keys from media/data/sites.json read-only."""
        sites_file = self._root / "media" / "data" / "sites.json"
        if not sites_file.is_file():
            return []
        try:
            raw = json.loads(sites_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if isinstance(raw, dict):
            if isinstance(raw.get("domains"), list):
                return sorted(
                    str(d.get("domain") or d.get("slug") or "").strip().lower()
                    for d in raw["domains"]
                    if isinstance(d, Mapping) and (d.get("domain") or d.get("slug"))
                )
            return sorted(
                str(k).strip().lower()
                for k, v in raw.items()
                if isinstance(v, Mapping) and str(k).strip()
            )
        return []

    def buildSummary(self, days: int = tasks.TestHealthLedger.DEFAULT_DAYS) -> Dict[str, Any]:
        """Compute live health summary across discovered projects and domains."""
        projects = workspace.BaseWorkspacePaths.discoverFormalProjects(self._root)
        domains = self.discoverCanaryDomains()
        return self._ledger.summarizeHealth(
            days=max(1, int(days)),
            expected_projects=projects,
            expected_domains=domains,
        )

    def listActions(self) -> Dict[str, Any]:
        """Return declarative /actionz descriptors for health portal actions."""
        return {
            "ok": True,
            "actions": [
                {
                    "id": "run_health_sweep",
                    "title": "Run Workspace Health Sweep",
                    "description": "Execute unit tests and MetaMedia canary checks.",
                },
                {
                    "id": "stage_repair_prompt",
                    "title": "Stage Repair Prompt",
                    "description": "Enqueue repair prompt on loopback 127.0.0.1:8766.",
                },
            ],
        }

    def executeAction(
        self, action_id: str, payload: Optional[Mapping[str, Any]] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute run_health_sweep or stage_repair_prompt portal actions."""
        body = dict(payload or {})
        if action_id == "run_health_sweep":
            projects = body.get("projects")
            canary_mode = str(body.get("canary_mode") or "offline")
            res = self._scheduler.runOnce(
                projects=projects if isinstance(projects, list) else None,
                include_canaries=bool(body.get("include_canaries", True)),
                canary_mode=canary_mode,
                record_ledger=bool(body.get("record_ledger", True)),
            )
            return 200, {"ok": bool(res.get("ok")), "action_id": action_id, "result": res}

        if action_id == "stage_repair_prompt":
            prompt_text = str(body.get("prompt") or "").strip()
            if not prompt_text:
                return 400, {"ok": False, "error": "Missing non-empty repair prompt."}
            req_payload = {
                "action": "enqueue",
                "mode": "stage",
                "target": str(body.get("target_chat") or "current"),
                "gear": str(body.get("gear") or "HIGH"),
                "prompt": prompt_text,
                "source_label": "health-portal-7707",
            }
            url = f"{self._bridge_url}/composer-queue"
            code, reply = self._bridge_caller(url, req_payload, 5.0)
            ok = 200 <= int(code) < 300
            return (200 if ok else int(code)), {
                "ok": ok,
                "action_id": action_id,
                "bridge_url": url,
                "bridge_status": int(code),
                "bridge_reply": reply,
            }

        return 404, {"ok": False, "error": f"Unknown action_id: {action_id!r}"}

    def _corsHeaders(self) -> Dict[str, str]:
        """Build standard CORS headers for loopback browser fetches."""
        return {
            "Access-Control-Allow-Origin": self._cors_origin,
            "Access-Control-Allow-Methods": "GET, HEAD, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
        }

    def _jsonResponse(
        self, status: int, payload: Mapping[str, Any], head_only: bool = False
    ) -> Tuple[int, Dict[str, str], Iterator[bytes]]:
        """Encode JSON dictionary into an HTTP response tuple."""
        raw = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": str(len(raw)),
            "Cache-Control": "no-store",
            **self._corsHeaders(),
        }
        return int(status), headers, (iter(()) if head_only else iter((raw,)))

    @staticmethod
    def _parsePositiveInt(qs: Mapping[str, List[str]], key: str, default: int) -> int:
        """Parse positive integer query parameter with safe fallback."""
        vals = qs.get(key) or []
        if not vals:
            return default
        try:
            parsed = int(vals[0])
            return parsed if parsed > 0 else default
        except ValueError:
            return default

    def dispatchRequest(
        self,
        method: str,
        raw_target: str,
        headers: Optional[Mapping[str, str]] = None,
        body: bytes = b"",
    ) -> Tuple[int, Dict[str, str], Iterator[bytes]]:
        """Dispatch HTTP requests across dashboard, API, and Borg routes."""
        verb = str(method or "GET").upper()
        parsed = urllib.parse.urlsplit(str(raw_target or "/"))
        path = parsed.path or "/"
        qs = urllib.parse.parse_qs(parsed.query)
        head_only = verb == "HEAD"

        if verb == "OPTIONS":
            return 204, self._corsHeaders(), iter(())

        if path in ("/healthz", "/statusz", "/artifactz") or path.startswith("/artifactz/"):
            return self._borg.dispatchRequest(verb, raw_target, headers=headers, body=body)

        if path in ("/", "/health") and verb in ("GET", "HEAD"):
            days = self._parsePositiveInt(qs, "days", tasks.TestHealthLedger.DEFAULT_DAYS)
            summary = self.buildSummary(days=days)
            return HealthDashboardRenderer.buildHtmlResponse(
                summary=summary,
                head_only=head_only,
                cors_headers=self._corsHeaders(),
            )

        if path == "/api/health/summary" and verb in ("GET", "HEAD"):
            days = self._parsePositiveInt(qs, "days", tasks.TestHealthLedger.DEFAULT_DAYS)
            return self._jsonResponse(200, self.buildSummary(days=days), head_only=head_only)

        if path == "/api/health/history" and verb in ("GET", "HEAD"):
            days = self._parsePositiveInt(qs, "days", tasks.TestHealthLedger.DEFAULT_DAYS)
            limit = self._parsePositiveInt(qs, "limit", 100)
            records = self._ledger.loadRecords(days=days, limit=limit)
            return self._jsonResponse(
                200,
                {"ok": True, "days": days, "count": len(records), "records": records},
                head_only=head_only,
            )

        if path == "/actionz" and verb in ("GET", "HEAD"):
            return self._jsonResponse(200, self.listActions(), head_only=head_only)

        if path == "/actionz" and verb == "POST":
            try:
                req_obj = json.loads((body or b"{}").decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return self._jsonResponse(400, {"ok": False, "error": "Invalid JSON body."})
            if not isinstance(req_obj, Mapping):
                return self._jsonResponse(400, {"ok": False, "error": "Expected JSON object."})
            action_id = str(req_obj.get("action_id") or req_obj.get("action") or "").strip()
            inner = req_obj.get("payload") if isinstance(req_obj.get("payload"), Mapping) else req_obj
            code, res = self.executeAction(action_id, inner)
            return self._jsonResponse(code, res)

        return self._jsonResponse(404, {"ok": False, "error": f"Not found: {path}"})

    def createHttpServer(
        self,
        host: str = DEFAULT_HOST,
        port: Optional[int] = None,
        bind_and_activate: bool = True,
    ) -> ThreadingHTTPServer:
        """Create a ThreadingHTTPServer bound to this HealthPortalServer."""
        portal = self
        eff_port = self.resolvePort(self._environ) if port is None else int(port)

        class _Handler(BaseHTTPRequestHandler):
            """Thin HTTP adapter forwarding requests into HealthPortalServer."""

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return None

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length > 0 else b""
                st, hdrs, chunks = portal.dispatchRequest(
                    self.command, self.path, headers=dict(self.headers.items()), body=raw_body
                )
                self.send_response(st)
                for k, v in hdrs.items():
                    self.send_header(k, v)
                self.end_headers()
                for chunk in chunks:
                    if chunk:
                        self.wfile.write(chunk)

            do_GET = _handle
            do_HEAD = _handle
            do_POST = _handle
            do_OPTIONS = _handle

        return ThreadingHTTPServer(
            (str(host), eff_port), _Handler, bind_and_activate=bind_and_activate
        )
