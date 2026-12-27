"""Offline unit tests for mxy.tasks.TailscaleCoexistenceManager."""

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

from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.TailscaleCoexistenceManager import TailscaleCoexistenceManager  # noqa: E402


class TestTailscaleCoexistenceManager(unittest.TestCase):
    """Verifies deterministic PAC generation, atomic writes, and SSH TRAMP output."""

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
        self.mgr = TailscaleCoexistenceManager(projects_root=self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_pacOutputPath(self) -> None:
        """Resolves gitignored tasks/data/network/metaclaw_network.pac path."""
        out = self.mgr.pacOutputPath()
        self.assertEqual(
            out,
            (self.root / "tasks" / "data" / "network" / "metaclaw_network.pac").resolve(),
        )

    def test_renderPacScript_forwarder(self) -> None:
        """Routes loopback DIRECT, tailnet SOCKS5, and public via IPv4 forwarder."""
        pac = self.mgr.renderPacScript(use_ipv4_forwarder=True)
        self.assertTrue('return "DIRECT";' in pac, f"Missing DIRECT in {len(pac)}B")
        self.assertTrue('SOCKS5 127.0.0.1:1055' in pac, f"Missing SOCKS5 in {len(pac)}B")
        self.assertTrue('100.64.0.0", "255.192.0.0"' in pac, "Missing CGNAT rule")
        self.assertTrue('.ts.net' in pac, "Missing .ts.net suffix")
        self.assertTrue('PROXY 127.0.0.1:18080; DIRECT' in pac, "Missing IPv4 forwarder")

    def test_renderPacScript_direct(self) -> None:
        """Routes public HTTPS DIRECT when IPv4 forwarder is disabled."""
        pac = self.mgr.renderPacScript(use_ipv4_forwarder=False)
        self.assertTrue('return "DIRECT";' in pac, "Missing DIRECT fallback")
        self.assertFalse("PROXY 127.0.0.1:18080" in pac)

    def test_writePacFile(self) -> None:
        """Atomically writes deterministic PAC file to tasks/data/network/."""
        written = self.mgr.writePacFile()
        self.assertTrue(written.is_file())
        body = written.read_text(encoding="utf-8")
        self.assertEqual(body, self.mgr.renderPacScript())

    def test_renderSshTrampConfig(self) -> None:
        """Emits SSH / Emacs TRAMP ProxyCommand stanzas for cluster nodes."""
        snippet = self.mgr.renderSshTrampConfig()
        self.assertTrue("Host control compute spark1 spark2 *.ts.net" in snippet)
        self.assertTrue("ProxyCommand nc -X 5 -x 127.0.0.1:1055 %h %p" in snippet)

    def test_flow_ooGranularityBounds(self) -> None:
        """Verifies TailscaleCoexistenceManager satisfies OO granularity bounds."""
        rel = "tasks/lib/python/mxy/tasks/TailscaleCoexistenceManager.py"
        src = (PROJECTS_ROOT / rel).read_text(encoding="utf-8")
        self.assertEqual(OoGranularityVerifier(PROJECTS_ROOT).inspect_python_file(rel, src), [])


if __name__ == "__main__":
    unittest.main()
