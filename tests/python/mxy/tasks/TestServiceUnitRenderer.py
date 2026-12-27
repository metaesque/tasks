"""Unit tests for mxy.tasks.ServiceUnitRenderer."""

import plistlib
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
from mxy.tasks.ServiceUnitRenderer import ServiceUnitRenderer  # noqa: E402


class TestServiceUnitRenderer(unittest.TestCase):
    """Single-SUT tests for cross-OS unit and script rendering."""

    def test_defaultUnitsDir(self) -> None:
        """Maps darwin, macos, linux, and windows to user-scope unit directories."""
        home = Path("/tmp/test_home")
        self.assertEqual(
            ServiceUnitRenderer.defaultUnitsDir("darwin", home),
            home / "Library" / "LaunchAgents",
        )
        self.assertEqual(
            ServiceUnitRenderer.defaultUnitsDir("macos", home),
            home / "Library" / "LaunchAgents",
        )
        self.assertEqual(
            ServiceUnitRenderer.defaultUnitsDir("linux", home),
            home / ".config" / "systemd" / "user",
        )
        self.assertEqual(
            ServiceUnitRenderer.defaultUnitsDir("win32", home),
            home / "AppData" / "Local" / "MetaClaw" / "services",
        )

    def test_buildServiceCatalog(self) -> None:
        """Builds gemx-bridge and audiox-bridge specs with OS unit paths."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            units = root / "units"
            logs = root / "logs"
            cat = ServiceUnitRenderer.buildServiceCatalog(
                root, units, logs, Path("/opt/venv/bin/python3"), "hcip", "linux"
            )
            self.assertEqual(sorted(cat.keys()), ["audio-bridge", "chatx-bridge"])
            self.assertEqual(
                cat["chatx-bridge"]["unit_path"],
                units / "metaxy-chatx-bridge.service",
            )
            self.assertIn("--watch-code", cat["chatx-bridge"]["program_args"])

    def test_resolveServiceSpecs(self) -> None:
        """Resolves short aliases, unit names, and rejects unknown services."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cat = ServiceUnitRenderer.buildServiceCatalog(
                root, root / "u", root / "l", Path("/usr/bin/python3"), "hcip", "linux"
            )
            gemx_only = ServiceUnitRenderer.resolveServiceSpecs(cat, ["gemx"])
            self.assertEqual([s["slug"] for s in gemx_only], ["chatx-bridge"])
            by_unit = ServiceUnitRenderer.resolveServiceSpecs(
                cat, ["metaxy-audio-bridge.service"]
            )
            self.assertEqual([s["slug"] for s in by_unit], ["audio-bridge"])
            with self.assertRaises(ValueError):
                ServiceUnitRenderer.resolveServiceSpecs(cat, ["nonexistent"])

    def test_renderLaunchdXml(self) -> None:
        """Renders valid XML plist with KeepAlive, RunAtLoad, and fd limits."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cat = ServiceUnitRenderer.buildServiceCatalog(
                root, root / "u", root / "l", Path("/opt/bin/python3"), "hcip", "darwin"
            )
            xml_text = ServiceUnitRenderer.renderLaunchdXml(cat["chatx-bridge"], root)
            parsed = plistlib.loads(xml_text.encode("utf-8"))
            self.assertEqual(parsed["Label"], "com.metaxy.chatx-bridge")
            self.assertTrue(parsed["KeepAlive"])
            self.assertEqual(parsed["SoftResourceLimits"]["NumberOfFiles"], 24576)

    def test_renderSystemdUnit(self) -> None:
        """Renders systemd --user unit with Restart, LimitNOFILE, and WantedBy."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cat = ServiceUnitRenderer.buildServiceCatalog(
                root, root / "u", root / "l", Path("/opt/bin/python3"), "hcip", "linux"
            )
            unit = ServiceUnitRenderer.renderSystemdUnit(cat["chatx-bridge"], root)
            for needle in (
                "[Unit]",
                "[Service]",
                "ExecStart=/opt/bin/python3",
                "Restart=on-failure",
                "LimitNOFILE=24576",
                'Environment="WMC_SYSTEMD_SERVICE=1"',
                "WantedBy=default.target",
            ):
                self.assertTrue(
                    needle in unit,
                    f"Missing {needle!r} in {len(unit)}B (head={unit[:120]!r})",
                )

    def test_renderWindowsScripts(self) -> None:
        """Renders PowerShell background launcher and CMD wrapper with PID write."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cat = ServiceUnitRenderer.buildServiceCatalog(
                root, root / "u", root / "l", Path("C:/venv/python.exe"), "hcip", "windows"
            )
            scripts = ServiceUnitRenderer.renderWindowsScripts(cat["chatx-bridge"], root)
            self.assertTrue(
                "Start-Process" in scripts["ps1"] and "Set-Content" in scripts["ps1"],
                f"Unexpected ps1 head={scripts['ps1'][:120]!r}",
            )
            self.assertTrue(
                "powershell.exe -NoProfile" in scripts["cmd"],
                f"Unexpected cmd head={scripts['cmd'][:120]!r}",
            )

    def test_flow_oo_granularity(self) -> None:
        """Verifies ServiceUnitRenderer passes OoGranularityVerifier bounds."""
        mod_path = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "ServiceUnitRenderer.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(mod_path), [])


if __name__ == "__main__":
    unittest.main()
