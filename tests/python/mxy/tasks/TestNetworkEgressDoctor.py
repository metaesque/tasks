"""Offline mocked unit tests for mxy.tasks.NetworkEgressDoctor."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.tasks.NetworkEgressDoctor import NetworkEgressDoctor  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402


class TestNetworkEgressDoctor(unittest.TestCase):
    """Verifies VPN egress parity, IPv6 link-local, loopback, and Tailscale checks."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        cfg_dir = self.root / "config" / "network"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_path = cfg_dir / "network_coexistence.json"
        self.cfg_path.write_text(
            (PROJECTS_ROOT / "config" / "network" / "network_coexistence.json").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_loadConfig(self) -> None:
        """Loads tracked network_coexistence.json and falls back when absent."""
        doc = NetworkEgressDoctor(projects_root=self.root)
        cfg = doc.loadConfig()
        self.assertEqual(cfg["loopback"]["port"], 8766)
        self.assertEqual(cfg["tailscale"]["nodes"], ["control", "compute", "spark1", "spark2"])

        missing_doc = NetworkEgressDoctor(projects_root=self.root / "missing")
        self.assertEqual(missing_doc.loadConfig()["loopback"]["max_latency_ms"], 5.0)

    def test_checkEgressParity_singleStack(self) -> None:
        """Accepts single-stack IPv4 when IPv6 probe is unreachable."""
        def fake_http(url: str, _t: float):
            if "v6." in url:
                return 0, "", "No route to host"
            return 200, json.dumps({"ip": "198.51.100.10", "org": "AS64500 VPN"}), None

        doc = NetworkEgressDoctor(projects_root=self.root, http_get_fn=fake_http)
        res = doc.checkEgressParity()
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "single_stack_ipv4")
        self.assertEqual(res["ipv4"]["asn"], "AS64500")

    def test_checkEgressParity_mismatch(self) -> None:
        """Flags dual-stack ASN mismatch when IPv6 leaks outside VPN."""
        def fake_http(url: str, _t: float):
            if "v6." in url:
                return 200, json.dumps({"ip": "2001:db8::9", "org": "AS64501 ISP"}), None
            return 200, json.dumps({"ip": "198.51.100.10", "org": "AS64500 VPN"}), None

        doc = NetworkEgressDoctor(projects_root=self.root, http_get_fn=fake_http)
        res = doc.checkEgressParity()
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "asn_mismatch")

    def test_checkIpv6LinkLocal_clean(self) -> None:
        """Passes when all macOS network services use Link-local only or Off."""
        def fake_cmd(argv, _t: float):
            if "-listallnetworkservices" in argv:
                return 0, "An asterisk (*) denotes disabled.\nWi-Fi\n*Bluetooth PAN\n", ""
            return 0, "IPv6: Link-local only\n", ""

        doc = NetworkEgressDoctor(projects_root=self.root, run_cmd_fn=fake_cmd)
        res = doc.checkIpv6LinkLocal()
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "link_local_ok")
        self.assertEqual(len(res["services"]), 1)

    def test_checkIpv6LinkLocal_exposed(self) -> None:
        """Flags macOS service configured for Automatic IPv6."""
        def fake_cmd(argv, _t: float):
            if "-listallnetworkservices" in argv:
                return 0, "Wi-Fi\n", ""
            return 0, "IPv6: Automatic\n", ""

        doc = NetworkEgressDoctor(projects_root=self.root, run_cmd_fn=fake_cmd)
        res = doc.checkIpv6LinkLocal()
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "ipv6_auto_exposed")

    def test_checkLoopback_fast(self) -> None:
        """Passes when 127.0.0.1:8766 responds under 5ms without proxy leaks."""
        doc = NetworkEgressDoctor(
            projects_root=self.root,
            tcp_probe_fn=lambda h, p, _t: (True, 1.25, None),
            env={},
        )
        res = doc.checkLoopback()
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ok")
        self.assertLess(res["latency_ms"], 5.0)

    def test_checkLoopback_proxyLeak(self) -> None:
        """Fails when HTTP_PROXY is set without 127.0.0.1 and localhost NO_PROXY."""
        doc = NetworkEgressDoctor(
            projects_root=self.root,
            tcp_probe_fn=lambda h, p, _t: (True, 0.9, None),
            env={"HTTP_PROXY": "http://127.0.0.1:9999", "NO_PROXY": "example.com"},
        )
        res = doc.checkLoopback()
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "proxy_leak")
        self.assertIn("HTTP_PROXY", res["proxy_leaks"])

    def test_checkTailscaleNodes_socks5(self) -> None:
        """Accepts all four cluster nodes via userspace 127.0.0.1:1055 SOCKS5."""
        ts_json = json.dumps(
            {
                "Peer": {
                    "p1": {"HostName": "control", "Online": True, "TailscaleIPs": ["100.64.0.1"]},
                    "p2": {"HostName": "compute", "Online": True, "TailscaleIPs": ["100.64.0.2"]},
                    "p3": {"HostName": "spark1", "Online": True, "TailscaleIPs": ["100.64.0.3"]},
                    "p4": {"HostName": "spark2", "Online": True, "TailscaleIPs": ["100.64.0.4"]},
                }
            }
        )
        doc = NetworkEgressDoctor(
            projects_root=self.root,
            run_cmd_fn=lambda argv, _t: (0, ts_json, ""),
            tcp_probe_fn=lambda h, p, _t: (p == 1055, 0.8, None),
        )
        res = doc.checkTailscaleNodes()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "userspace_socks5")
        self.assertEqual(res["missing_nodes"], [])

    def test_formatReport(self) -> None:
        """Renders compact <= 80-column ASCII summary lines for diagnostics."""
        report = {
            "ok": True,
            "status": "PASS",
            "checks": {
                "egress": {"ok": True, "detail": "Single-stack IPv4."},
                "ipv6_link_local": {"ok": True, "detail": "Link-local only."},
                "loopback": {"ok": True, "detail": "127.0.0.1:8766 in 1.10ms."},
                "tailscale": {"ok": True, "detail": "4 nodes via userspace_socks5."},
            },
        }
        rendered = NetworkEgressDoctor.formatReport(report)
        self.assertTrue("PASS" in rendered, f"Missing PASS in {rendered!r}")
        for line in rendered.splitlines():
            self.assertLessEqual(len(line), 80)

    def test_flow_fullDiagnostics(self) -> None:
        """Aggregates all four checks and verifies OO granularity bounds."""
        ts_json = json.dumps(
            {
                "Peer": {
                    k: {"HostName": k, "Online": True, "TailscaleIPs": ["100.64.0.10"]}
                    for k in ("control", "compute", "spark1", "spark2")
                }
            }
        )
        def fake_cmd(argv, _t: float):
            if argv[0] == "tailscale":
                return 0, ts_json, ""
            if "-listallnetworkservices" in argv:
                return 0, "Wi-Fi\n", ""
            return 0, "IPv6: Link-local only\n", ""

        doc = NetworkEgressDoctor(
            projects_root=self.root,
            http_get_fn=lambda u, _t: (0, "", "off")
            if "v6." in u
            else (200, json.dumps({"ip": "198.51.100.5", "org": "AS64500 VPN"}), None),
            run_cmd_fn=fake_cmd,
            tcp_probe_fn=lambda h, p, _t: (True, 1.1, None),
            env={},
        )
        summary = doc.runDiagnostics()
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["failed_checks"], [])

        rel = "tasks/lib/python/mxy/tasks/NetworkEgressDoctor.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
