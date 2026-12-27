"""AF_INET-only local HTTP/CONNECT forwarder and Chrome launch argv builder."""

import copy
import json
import select
import shutil
import socket
import socketserver
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

ResolveIpv4Fn = Callable[[str, int], str]
ConnectFn = Callable[[str, int, float], Any]
ProbeFn = Callable[[str, int, float], bool]
SelectFn = Callable[[Sequence[Any], Sequence[Any], Sequence[Any], float], Tuple[List[Any], List[Any], List[Any]]]


class _Ipv4TcpServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Threaded AF_INET-only TCP server for local single-stack forwarding."""

    address_family = socket.AF_INET
    allow_reuse_address = True
    daemon_threads = True


class LocalIpv4Forwarder:
    """Forces single-stack IPv4 browser egress and builds MetaClaw Chrome argv."""

    DEFAULT_CONFIG_REL = Path("config") / "network" / "network_coexistence.json"
    REQUIRED_CHROME_FLAGS = (
        "--silent-debugger-extension-api",
        "--proxy-bypass-list=<-loopback>",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
    )
    BUILTIN_CONFIG: Dict[str, Any] = {
        "schema_version": 1,
        "ipv4_forwarder": {"enabled": True, "host": "127.0.0.1", "port": 18080},
        "pac": {"output_rel": "tasks/data/network/metaclaw_network.pac"},
        "chrome": {
            "binary_candidates": [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/usr/bin/google-chrome",
                "/usr/bin/chromium",
            ],
            "default_url": "https://gemini.google.com/app",
            "extra_flags": list(REQUIRED_CHROME_FLAGS),
        },
    }

    def __init__(
        self,
        projects_root: Optional[Path] = None,
        config_path: Optional[Path] = None,
        host: Optional[str] = None,
        port: Optional[int] = None,
        resolve_ipv4_fn: Optional[ResolveIpv4Fn] = None,
        connect_fn: Optional[ConnectFn] = None,
        probe_fn: Optional[ProbeFn] = None,
        exists_fn: Optional[Callable[[Path], bool]] = None,
        which_fn: Optional[Callable[[str], Optional[str]]] = None,
    ) -> None:
        """Bind workspace root, AF_INET bind address, and injectable seams."""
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
        self._config_cache: Optional[Dict[str, Any]] = None
        fwd = self.loadConfig().get("ipv4_forwarder", {})
        self.host = str(host or fwd.get("host", "127.0.0.1"))
        self.port = int(port if port is not None else fwd.get("port", 18080))
        self._resolve_ipv4_fn = resolve_ipv4_fn or self._defaultResolveIpv4
        self._connect_fn = connect_fn or self._defaultConnectIpv4
        self._probe_fn = probe_fn or self._defaultProbeIpv4
        self._exists_fn = exists_fn or (lambda p: p.is_file())
        self._which_fn = which_fn or shutil.which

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

    def resolveIpv4(self, host: str, port: int) -> str:
        """Resolve host strictly over AF_INET and reject IPv6-only literals."""
        clean = str(host or "").strip()
        if not clean or ":" in clean or clean.startswith("["):
            raise ValueError(f"IPv6 or invalid host rejected: {host!r}")
        return self._resolve_ipv4_fn(clean, int(port))

    def openIpv4Upstream(self, host: str, port: int, timeout: float = 5.0) -> Any:
        """Resolve host via AF_INET and open a single-stack IPv4 socket."""
        ipv4_addr = self.resolveIpv4(host, port)
        return self._connect_fn(ipv4_addr, int(port), float(timeout))

    def isListening(self, timeout: float = 0.5) -> bool:
        """Return True when the local AF_INET forwarder port accepts TCP."""
        return bool(self._probe_fn(self.host, self.port, float(timeout)))

    @classmethod
    def parseConnectTarget(cls, raw_target: str, default_port: int = 443) -> Tuple[str, int]:
        """Parse CONNECT host:port or HTTP absolute URI into (host, port)."""
        token = str(raw_target or "").strip()
        if not token:
            raise ValueError("Empty target")
        if "://" in token:
            parsed = urlsplit(token)
            if not parsed.hostname or ":" in parsed.hostname:
                raise ValueError(f"Invalid IPv4 target URI: {raw_target!r}")
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            return parsed.hostname, int(port)
        if token.startswith("[") or token.count(":") > 1:
            raise ValueError(f"IPv6 literal target rejected: {raw_target!r}")
        if ":" in token:
            host_part, port_part = token.rsplit(":", 1)
            return host_part.strip(), int(port_part)
        return token, int(default_port)

    def handleClient(
        self,
        client_sock: Any,
        timeout: float = 5.0,
        select_fn: Optional[SelectFn] = None,
    ) -> str:
        """Handle one HTTP or HTTPS CONNECT request strictly over IPv4."""
        raw_head = self._readHeaders(client_sock)
        if not raw_head:
            return "empty"
        first_line = raw_head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        parts = first_line.split()
        if len(parts) < 3:
            client_sock.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return "bad_request"
        method, target, version = parts[0].upper(), parts[1], parts[2]
        try:
            host, port = self.parseConnectTarget(target, 443 if method == "CONNECT" else 80)
            upstream = self.openIpv4Upstream(host, port, timeout=timeout)
        except (OSError, ValueError):
            client_sock.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            return "bad_gateway"
        try:
            if method == "CONNECT":
                client_sock.sendall(f"{version} 200 Connection Established\r\n\r\n".encode("ascii"))
            else:
                upstream.sendall(raw_head)
            self._relaySockets(client_sock, upstream, timeout=timeout, select_fn=select_fn)
            return "connect_ok" if method == "CONNECT" else "http_ok"
        finally:
            upstream.close()

    def createServer(self, bind_and_activate: bool = True) -> _Ipv4TcpServer:
        """Create a threaded AF_INET-only TCPServer bound to self.host:port."""
        owner = self

        class _ForwardHandler(socketserver.BaseRequestHandler):
            """Dispatches accepted client sockets to LocalIpv4Forwarder."""

            def handle(self) -> None:
                """Handle one incoming client socket connection."""
                owner.handleClient(self.request)

        return _Ipv4TcpServer(
            (self.host, self.port),
            _ForwardHandler,
            bind_and_activate=bind_and_activate,
        )

    def resolveChromeBinary(self, override: Optional[str] = None) -> str:
        """Locate Google Chrome binary from override, config candidates, or PATH."""
        if override:
            return str(override)
        chrome_cfg = self.loadConfig().get("chrome", {})
        for cand in chrome_cfg.get("binary_candidates", []):
            path = Path(str(cand))
            if self._exists_fn(path):
                return str(path)
        for name in ("google-chrome", "chromium", "chrome"):
            found = self._which_fn(name)
            if found:
                return found
        return "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

    def buildChromeLaunchCommand(
        self,
        pac_path: Path,
        chrome_bin: Optional[str] = None,
        url: Optional[str] = None,
        user_data_dir: Optional[Path] = None,
        extra_flags: Optional[Sequence[str]] = None,
    ) -> List[str]:
        """Build single-stack IPv4 Chrome launch argv with silent debugger flag."""
        cfg_chrome = self.loadConfig().get("chrome", {})
        binary = self.resolveChromeBinary(override=chrome_bin)
        pac_uri = Path(pac_path).resolve().as_uri()
        argv = [binary, f"--proxy-pac-url={pac_uri}"]
        seen = {f"--proxy-pac-url={pac_uri}"}
        flag_sources = list(self.REQUIRED_CHROME_FLAGS)
        flag_sources.extend(str(f) for f in cfg_chrome.get("extra_flags", []))
        if extra_flags:
            flag_sources.extend(str(f) for f in extra_flags)
        for flag in flag_sources:
            if flag and flag not in seen:
                argv.append(flag)
                seen.add(flag)
        if user_data_dir is not None:
            argv.append(f"--user-data-dir={Path(user_data_dir).resolve()}")
        target_url = str(url if url is not None else cfg_chrome.get("default_url", "")).strip()
        if target_url:
            argv.append(target_url)
        return argv

    @staticmethod
    def _readHeaders(client_sock: Any, max_bytes: int = 16384) -> bytes:
        """Read HTTP request head up to CRLFCRLF or max_bytes."""
        buf = bytearray()
        while b"\r\n\r\n" not in buf and len(buf) < max_bytes:
            chunk = client_sock.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    def _relaySockets(
        left: Any,
        right: Any,
        timeout: float = 5.0,
        select_fn: Optional[SelectFn] = None,
    ) -> None:
        """Bidirectionally pump bytes between client and AF_INET upstream."""
        selector = select_fn or select.select
        pair = [left, right]
        while True:
            readable, _, _ = selector(pair, [], [], timeout)
            if not readable:
                break
            for sock in readable:
                data = sock.recv(8192)
                if not data:
                    return
                peer = right if sock is left else left
                peer.sendall(data)

    @staticmethod
    def _defaultResolveIpv4(host: str, port: int) -> str:
        """Resolve host using socket.AF_INET only and return first IPv4 address."""
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            raise OSError(f"No IPv4 address for {host}")
        return str(infos[0][4][0])

    @staticmethod
    def _defaultConnectIpv4(ipv4_addr: str, port: int, timeout: float) -> socket.socket:
        """Connect a new socket.AF_INET TCP socket to ipv4_addr:port."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((ipv4_addr, port))
        return sock

    @staticmethod
    def _defaultProbeIpv4(host: str, port: int, timeout: float) -> bool:
        """Return True when AF_INET TCP connect to host:port succeeds."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
            return True
        except OSError:
            return False
        finally:
            sock.close()
