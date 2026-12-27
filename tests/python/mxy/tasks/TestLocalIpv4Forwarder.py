"""Offline mocked unit tests for mxy.tasks.LocalIpv4Forwarder."""

import socket
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.LocalIpv4Forwarder import LocalIpv4Forwarder  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class _FakeSocket:
    """In-memory socket stub supporting recv, sendall, and close."""

    def __init__(self, chunks: List[bytes]) -> None:
        self._chunks = list(chunks)
        self.sent: List[bytes] = []
        self.closed = False

    def recv(self, _size: int) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""

    def sendall(self, data: bytes) -> None:
        self.sent.append(bytes(data))

    def close(self) -> None:
        self.closed = True


class TestLocalIpv4Forwarder(unittest.TestCase):
    """Verifies AF_INET resolution, CONNECT forwarding, and Chrome launch argv."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        cfg_dir = self.root / "config" / "network"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "network_coexistence.json").write_text(
            (PROJECTS_ROOT / "config" / "network" / "network_coexistence.json").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_loadConfig(self) -> None:
        """Loads configured bind host/port and falls back cleanly when missing."""
        fwd = LocalIpv4Forwarder(projects_root=self.root)
        self.assertEqual((fwd.host, fwd.port), ("127.0.0.1", 18080))
        missing = LocalIpv4Forwarder(projects_root=self.root / "missing")
        self.assertEqual(missing.loadConfig()["ipv4_forwarder"]["port"], 18080)

    def test_resolveIpv4_afInet(self) -> None:
        """Delegates hostname resolution strictly to AF_INET resolver seam."""
        calls = []
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            resolve_ipv4_fn=lambda h, p: calls.append((h, p)) or "142.250.72.14",
        )
        self.assertEqual(fwd.resolveIpv4("gemini.google.com", 443), "142.250.72.14")
        self.assertEqual(calls, [("gemini.google.com", 443)])

    def test_resolveIpv4_rejectsIpv6(self) -> None:
        """Rejects IPv6 literal hosts to guarantee single-stack IPv4 egress."""
        fwd = LocalIpv4Forwarder(projects_root=self.root)
        with self.assertRaises(ValueError):
            fwd.resolveIpv4("2001:4860:4860::8888", 443)
        with self.assertRaises(ValueError):
            fwd.resolveIpv4("[::1]", 443)

    def test_openIpv4Upstream(self) -> None:
        """Connects upstream using the resolved IPv4 address."""
        dialed = []
        fake_up = _FakeSocket([])
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            resolve_ipv4_fn=lambda h, p: "203.0.113.5",
            connect_fn=lambda ip, p, t: dialed.append((ip, p, t)) or fake_up,
        )
        sock = fwd.openIpv4Upstream("example.com", 443, timeout=3.0)
        self.assertIs(sock, fake_up)
        self.assertEqual(dialed, [("203.0.113.5", 443, 3.0)])

    def test_isListening(self) -> None:
        """Reports forwarder port readiness via injected probe seam."""
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            probe_fn=lambda h, p, _t: h == "127.0.0.1" and p == 18080,
        )
        self.assertTrue(fwd.isListening())

    def test_parseConnectTarget(self) -> None:
        """Parses CONNECT host:port and HTTP URIs while rejecting IPv6 literals."""
        self.assertEqual(
            LocalIpv4Forwarder.parseConnectTarget("gemini.google.com:443"),
            ("gemini.google.com", 443),
        )
        self.assertEqual(
            LocalIpv4Forwarder.parseConnectTarget("http://example.com/status"),
            ("example.com", 80),
        )
        with self.assertRaises(ValueError):
            LocalIpv4Forwarder.parseConnectTarget("[2001:db8::1]:443")

    def test_resolveChromeBinary(self) -> None:
        """Prefers explicit override, then existing config candidate, then PATH."""
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            exists_fn=lambda p: str(p).endswith("Google Chrome"),
            which_fn=lambda _n: None,
        )
        self.assertTrue(fwd.resolveChromeBinary().endswith("Google Chrome"))
        self.assertEqual(fwd.resolveChromeBinary("/opt/custom/chrome"), "/opt/custom/chrome")

    def test_buildChromeLaunchCommand(self) -> None:
        """Assembles required silent-debugger, PAC, loopback, and keep-awake flags."""
        pac = self.root / "tasks" / "data" / "network" / "metaclaw_network.pac"
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            exists_fn=lambda p: str(p).endswith("Google Chrome"),
        )
        argv = fwd.buildChromeLaunchCommand(
            pac_path=pac,
            user_data_dir=self.root / "profile",
        )
        self.assertTrue("--silent-debugger-extension-api" in argv)
        self.assertTrue(f"--proxy-pac-url={pac.resolve().as_uri()}" in argv)
        self.assertTrue("--proxy-bypass-list=<-loopback>" in argv)
        self.assertTrue("--disable-background-timer-throttling" in argv)
        self.assertTrue("--disable-renderer-backgrounding" in argv)
        self.assertEqual(argv[-1], "https://gemini.google.com/app")

    def test_flow_connectRelay(self) -> None:
        """Establishes CONNECT tunnel over AF_INET and passes OO verifier."""
        client = _FakeSocket(
            [b"CONNECT gemini.google.com:443 HTTP/1.1\r\nHost: gemini.google.com:443\r\n\r\n", b"ping", b""]
        )
        upstream = _FakeSocket([b"pong", b""])
        fwd = LocalIpv4Forwarder(
            projects_root=self.root,
            resolve_ipv4_fn=lambda h, p: "142.250.72.14",
            connect_fn=lambda ip, p, t: upstream,
        )
        rounds = iter([[client], [upstream], [client]])
        status = fwd.handleClient(
            client,
            select_fn=lambda r, w, x, t: (next(rounds, []), [], []),
        )
        self.assertEqual(status, "connect_ok")
        self.assertEqual(client.sent[0], b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self.assertEqual(upstream.sent, [b"ping"])
        self.assertTrue(upstream.closed)

        srv = fwd.createServer(bind_and_activate=False)
        self.assertEqual(srv.address_family, socket.AF_INET)
        srv.server_close()

        rel = "tasks/lib/python/mxy/tasks/LocalIpv4Forwarder.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
