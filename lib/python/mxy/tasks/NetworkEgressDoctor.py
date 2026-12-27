"""Preflight diagnostics for VPN, IPv6 link-local, loopback, and Tailscale."""

import copy
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

CmdResult = Tuple[int, str, str]
HttpResult = Tuple[int, str, Optional[str]]
TcpProbeResult = Tuple[bool, float, Optional[str]]


class NetworkEgressDoctor:
    """Runs fast VPN, IPv6, loopback, and userspace Tailscale diagnostics."""

    DEFAULT_CONFIG_REL = Path("config") / "network" / "network_coexistence.json"
    PROXY_ENV_KEYS = (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    )
    BUILTIN_CONFIG: Dict[str, Any] = {
        "schema_version": 1,
        "egress_probes": {
            "ipv4_url": "https://ipinfo.io/json",
            "ipv6_url": "https://v6.ipinfo.io/json",
            "timeout_sec": 2.5,
        },
        "loopback": {
            "host": "127.0.0.1",
            "port": 8766,
            "path": "/ping",
            "max_latency_ms": 5.0,
            "timeout_sec": 1.0,
        },
        "tailscale": {
            "nodes": ["control", "compute", "spark1", "spark2"],
            "socks5_host": "127.0.0.1",
            "socks5_port": 1055,
            "domain_suffix": ".ts.net",
            "probe_timeout_sec": 1.5,
        },
    }

    def __init__(
        self,
        projects_root: Optional[Path] = None,
        config_path: Optional[Path] = None,
        http_get_fn: Optional[Callable[[str, float], HttpResult]] = None,
        run_cmd_fn: Optional[Callable[[Sequence[str], float], CmdResult]] = None,
        tcp_probe_fn: Optional[Callable[[str, int, float], TcpProbeResult]] = None,
        clock_fn: Optional[Callable[[], float]] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Bind workspace root, config path, and injectable network/OS seams."""
        base_root = (
            Path(projects_root).resolve()
            if projects_root is not None
            else Path(__file__).resolve().parents[5]
        )
        self.projects_root = base_root
        self._explicit_config = config_path is not None
        self.config_path = (
            Path(config_path).resolve()
            if config_path is not None
            else (base_root / self.DEFAULT_CONFIG_REL)
        )
        self._http_get_fn = http_get_fn or self._defaultHttpGet
        self._run_cmd_fn = run_cmd_fn or self._defaultRunCmd
        self._tcp_probe_fn = tcp_probe_fn or self._defaultTcpProbe
        self._clock_fn = clock_fn or time.monotonic
        self._env = dict(os.environ if env is None else env)
        self._config_cache: Optional[Dict[str, Any]] = None

    def loadConfig(self, reload: bool = False) -> Dict[str, Any]:
        """Load network_coexistence.json or built-in defaults when absent."""
        if self._config_cache is not None and not reload:
            return self._config_cache
        if not self.config_path.is_file() and not self._explicit_config:
            self._config_cache = copy.deepcopy(self.BUILTIN_CONFIG)
            return self._config_cache
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected JSON object in {self.config_path}")
        self._config_cache = raw
        return raw

    def checkEgressParity(self) -> Dict[str, Any]:
        """Compare public IPv4 vs IPv6 egress IP and ASN parity."""
        probes = self.loadConfig().get("egress_probes", {})
        timeout = float(probes.get("timeout_sec", 2.5))
        v4 = self._probeEgressUrl(str(probes.get("ipv4_url", "")), timeout)
        v6 = self._probeEgressUrl(str(probes.get("ipv6_url", "")), timeout)
        if not v4["ok"]:
            return {
                "ok": False,
                "status": "ipv4_unreachable",
                "ipv4": v4,
                "ipv6": v6,
                "detail": v4.get("error") or "IPv4 egress probe failed.",
            }
        if not v6["ok"]:
            return {
                "ok": True,
                "status": "single_stack_ipv4",
                "ipv4": v4,
                "ipv6": v6,
                "detail": f"Single-stack IPv4 ({v4['ip']} {v4['asn']}); IPv6 inactive.",
            }
        same_asn = bool(v4["asn"] and v4["asn"] == v6["asn"])
        return {
            "ok": same_asn,
            "status": "dual_stack_parity" if same_asn else "asn_mismatch",
            "ipv4": v4,
            "ipv6": v6,
            "detail": (
                f"Dual-stack ASN parity ({v4['asn']})."
                if same_asn
                else f"Split egress ASN: IPv4={v4['asn']} vs IPv6={v6['asn']}."
            ),
        }

    def checkIpv6LinkLocal(self) -> Dict[str, Any]:
        """Inspect macOS network services for IPv6 link-local configuration."""
        rc, out, err = self._run_cmd_fn(["networksetup", "-listallnetworkservices"], 2.0)
        if rc != 0:
            return {
                "ok": False,
                "status": "probe_error",
                "services": [],
                "detail": err.strip() or f"networksetup exited {rc}",
            }
        services = [
            line.strip()
            for line in out.splitlines()
            if line.strip() and not line.startswith("An asterisk") and not line.startswith("*")
        ]
        inspected: List[Dict[str, str]] = []
        non_link_local: List[str] = []
        for svc in services:
            s_rc, s_out, _ = self._run_cmd_fn(["networksetup", "-getinfo", svc], 2.0)
            mode = "unknown"
            if s_rc == 0:
                for line in s_out.splitlines():
                    if line.strip().lower().startswith("ipv6:"):
                        mode = line.split(":", 1)[1].strip()
                        break
            inspected.append({"service": svc, "ipv6_mode": mode})
            if mode.lower() not in ("link-local only", "off"):
                non_link_local.append(f"{svc}={mode}")
        ok = len(non_link_local) == 0
        detail = (
            f"All {len(inspected)} service(s) IPv6 Link-Local/Off."
            if ok
            else "Non-link-local IPv6: " + ", ".join(non_link_local)
        )
        return {
            "ok": ok,
            "status": "link_local_ok" if ok else "ipv6_auto_exposed",
            "services": inspected,
            "detail": detail,
        }

    def checkLoopback(self) -> Dict[str, Any]:
        """Verify <5ms proxy-free loopback reachability to 127.0.0.1:8766."""
        lb = self.loadConfig().get("loopback", {})
        host = str(lb.get("host", "127.0.0.1"))
        port = int(lb.get("port", 8766))
        max_ms = float(lb.get("max_latency_ms", 5.0))
        timeout = float(lb.get("timeout_sec", 1.0))
        proxy_leaks = self._findLoopbackProxyLeaks()
        t0 = self._clock_fn()
        reachable, probed_ms, err = self._tcp_probe_fn(host, port, timeout)
        elapsed_ms = probed_ms if probed_ms >= 0.0 else (self._clock_fn() - t0) * 1000.0
        fast_enough = reachable and elapsed_ms < max_ms
        ok = fast_enough and not proxy_leaks
        if not reachable:
            status, detail = "unreachable", err or f"{host}:{port} unreachable."
        elif proxy_leaks:
            status = "proxy_leak"
            detail = "Proxy env without loopback bypass: " + ", ".join(proxy_leaks)
        elif not fast_enough:
            status = "slow_loopback"
            detail = f"{host}:{port} latency {elapsed_ms:.2f}ms >= {max_ms:.1f}ms."
        else:
            status = "ok"
            detail = f"{host}:{port} reachable in {elapsed_ms:.2f}ms (proxy-free)."
        return {
            "ok": ok,
            "status": status,
            "host": host,
            "port": port,
            "latency_ms": round(elapsed_ms, 3),
            "max_latency_ms": max_ms,
            "proxy_leaks": proxy_leaks,
            "detail": detail,
        }

    def checkTailscaleNodes(self) -> Dict[str, Any]:
        """Verify Tailscale reachability to cluster nodes via kernel or SOCKS5."""
        ts = self.loadConfig().get("tailscale", {})
        nodes = [str(n) for n in ts.get("nodes", ["control", "compute", "spark1", "spark2"])]
        socks_host = str(ts.get("socks5_host", "127.0.0.1"))
        socks_port = int(ts.get("socks5_port", 1055))
        timeout = float(ts.get("probe_timeout_sec", 1.5))

        rc, out, _ = self._run_cmd_fn(["tailscale", "status", "--json"], timeout)
        peer_map = self._parseTailscalePeers(out) if rc == 0 else {}
        socks_ok, socks_ms, _ = self._tcp_probe_fn(socks_host, socks_port, timeout)
        mode = "userspace_socks5" if socks_ok else ("kernel_tailnet" if peer_map else "offline")

        node_results: Dict[str, Dict[str, Any]] = {}
        missing: List[str] = []
        for node in nodes:
            peer = peer_map.get(node.lower())
            if peer is not None:
                online = bool(peer.get("online"))
                node_results[node] = {
                    "reachable": online,
                    "via": mode,
                    "ip": peer.get("ip", ""),
                }
                if not online:
                    missing.append(node)
            else:
                node_results[node] = {
                    "reachable": socks_ok,
                    "via": "userspace_socks5" if socks_ok else "unreachable",
                    "ip": "",
                }
                if not socks_ok:
                    missing.append(node)
        ok = len(missing) == 0 and mode != "offline"
        detail = (
            f"All {len(nodes)} tailnet nodes reachable via {mode}."
            if ok
            else f"Unreachable tailnet nodes ({mode}): " + ", ".join(missing)
        )
        return {
            "ok": ok,
            "mode": mode,
            "socks5_reachable": socks_ok,
            "socks5_latency_ms": round(max(0.0, socks_ms), 3),
            "nodes": node_results,
            "missing_nodes": missing,
            "detail": detail,
        }

    def runDiagnostics(self) -> Dict[str, Any]:
        """Run all preflight network coexistence diagnostics and summarize."""
        egress = self.checkEgressParity()
        ipv6 = self.checkIpv6LinkLocal()
        loopback = self.checkLoopback()
        tailscale = self.checkTailscaleNodes()
        checks = {
            "egress": egress,
            "ipv6_link_local": ipv6,
            "loopback": loopback,
            "tailscale": tailscale,
        }
        failed = [name for name, res in checks.items() if not res.get("ok")]
        return {
            "ok": len(failed) == 0,
            "status": "PASS" if not failed else "WARN",
            "failed_checks": failed,
            "checks": checks,
        }

    @classmethod
    def formatReport(cls, report: Mapping[str, Any]) -> str:
        """Render a compact <= 80-column ASCII diagnostic report."""
        status = str(report.get("status", "UNKNOWN"))
        lines = [f"=== MetaClaw Network Egress Doctor [{status}] ==="]
        checks = report.get("checks", {})
        for key in ("egress", "ipv6_link_local", "loopback", "tailscale"):
            entry = checks.get(key, {})
            tag = "OK  " if entry.get("ok") else "FAIL"
            detail = str(entry.get("detail", ""))
            row = f"[{tag}] {key:<15} {detail}"
            lines.append(row[:80])
        return "\n".join(lines) + "\n"

    def _probeEgressUrl(self, url: str, timeout: float) -> Dict[str, Any]:
        """Fetch JSON egress metadata and extract IP and normalized ASN."""
        if not url:
            return {"ok": False, "ip": "", "asn": "", "error": "Missing probe URL."}
        code, body, err = self._http_get_fn(url, timeout)
        if err or code != 200:
            return {"ok": False, "ip": "", "asn": "", "error": err or f"HTTP {code}"}
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            return {"ok": False, "ip": "", "asn": "", "error": str(exc)}
        ip = str(data.get("ip") or "").strip()
        org = str(data.get("org") or data.get("asn") or "").strip()
        asn = org.split()[0].upper() if org else ""
        return {"ok": bool(ip), "ip": ip, "asn": asn, "org": org, "error": None}

    def _findLoopbackProxyLeaks(self) -> List[str]:
        """Return proxy env vars active without 127.0.0.1/localhost NO_PROXY."""
        active = [k for k in self.PROXY_ENV_KEYS if str(self._env.get(k, "")).strip()]
        if not active:
            return []
        no_proxy = str(self._env.get("NO_PROXY") or self._env.get("no_proxy") or "")
        tokens = {t.strip().lower() for t in no_proxy.split(",") if t.strip()}
        if "127.0.0.1" in tokens and "localhost" in tokens:
            return []
        return active

    @staticmethod
    def _parseTailscalePeers(raw_json: str) -> Dict[str, Dict[str, Any]]:
        """Extract lowercase hostname -> {online, ip} from tailscale status JSON."""
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError:
            return {}
        peers = payload.get("Peer")
        if not isinstance(peers, dict):
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for item in peers.values():
            if not isinstance(item, dict):
                continue
            host = str(item.get("HostName") or "").strip().lower()
            if not host:
                dns = str(item.get("DNSName") or "").strip().rstrip(".").lower()
                host = dns.split(".", 1)[0] if dns else ""
            if not host:
                continue
            ips = item.get("TailscaleIPs") or []
            out[host] = {
                "online": bool(item.get("Online", False)),
                "ip": str(ips[0]) if ips else "",
            }
        return out

    @staticmethod
    def _defaultHttpGet(url: str, timeout: float) -> HttpResult:
        """Fetch url via urllib without system proxy interference."""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={"User-Agent": "metaclaw-net-doctor/1"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                return int(resp.status), resp.read(8192).decode("utf-8", "replace"), None
        except (OSError, urllib.error.URLError) as exc:
            return 0, "", str(exc)

    @staticmethod
    def _defaultRunCmd(argv: Sequence[str], timeout: float) -> CmdResult:
        """Execute a read-only OS diagnostic command with bounded timeout."""
        try:
            proc = subprocess.run(
                list(argv), capture_output=True, text=True, timeout=timeout, check=False
            )
            return int(proc.returncode), proc.stdout, proc.stderr
        except (OSError, subprocess.SubprocessError) as exc:
            return 127, "", str(exc)

    @staticmethod
    def _defaultTcpProbe(host: str, port: int, timeout: float) -> TcpProbeResult:
        """Measure TCP connect latency to host:port over AF_INET."""
        t0 = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True, (time.monotonic() - t0) * 1000.0, None
        except OSError as exc:
            return False, (time.monotonic() - t0) * 1000.0, str(exc)
