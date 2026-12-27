#!/usr/bin/env python3
"""Unit tests for CapabilityDiscoveryService optional sibling and OS discovery."""

import pkgutil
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

import mxy.tasks  # noqa: E402

mxy.tasks.__path__ = pkgutil.extend_path(mxy.tasks.__path__, mxy.tasks.__name__)

from mxy.tasks.CapabilityDiscoveryService import CapabilityDiscoveryService  # noqa: E402
from mxy.tasks.OoGranularityVerifier import OoGranularityVerifier  # noqa: E402
from mxy.tasks.OsPlatformAdapter import OsPlatformAdapter  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class TestCapabilityDiscoveryService(unittest.TestCase):
    """Verifies optional sibling probing, metacomm/metaudio aliases, and fallbacks."""

    def test_discover_minimal_todo_gemx_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "chatx"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)
            win_adp = OsPlatformAdapter(
                "win32",
                environ={},
                which_fn=lambda n, **_k: "code.cmd" if n == "code" else None,
            )
            code, cap = CapabilityDiscoveryService.execute_request(
                paths, bridge_version="1.13.21", os_adapter=win_adp
            )
            self.assertEqual(code, 200)
            self.assertTrue(cap["ok"])
            self.assertEqual(cap["version"], "1.13.21")
            self.assertEqual(cap["platform"]["os_family"], "windows")
            self.assertEqual(cap["platform"]["sandbox_mode"], "windows-ast-ro")
            for sib in ("qs", "mail", "audio", "hcip"):
                self.assertFalse(cap["siblings"][sib]["installed"])
                self.assertIsNone(cap["siblings"][sib]["slug"])
                self.assertEqual(cap["siblings"][sib]["features"], [])
            self.assertFalse(cap["features"]["chat_archive"])
            self.assertFalse(cap["features"]["rfq_draft"])

    def test_probe_sibling_metacomm_and_metaudio_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for proj in ("tasks", "metacomm", "metaudio"):
                for sub in WorkspacePaths.FORMAL_PROJECT_DIRS:
                    (root / proj / sub).mkdir(parents=True, exist_ok=True)
            (root / "metacomm" / "lib" / "python" / "mxy" / "mail").mkdir(
                parents=True, exist_ok=True
            )
            (root / "metaudio" / "manifest.json").write_text("{}\n", encoding="utf-8")

            paths = WorkspacePaths(projects_root=root)
            svc = CapabilityDiscoveryService(
                paths, os_adapter=OsPlatformAdapter("darwin")
            )
            self.assertTrue(svc.is_sibling_available("mail"))
            self.assertTrue(svc.is_sibling_available("metacomm"))
            self.assertTrue(svc.is_sibling_available("audio"))
            self.assertTrue(svc.is_sibling_available("metaudio"))
            self.assertFalse(svc.is_sibling_available("qs"))

            rfq_info = svc.probe_sibling("metacomm")
            self.assertEqual(rfq_info["id"], "mail")
            self.assertEqual(rfq_info["slug"], "metacomm")
            self.assertTrue(rfq_info["python_package"])
            self.assertIn("rfq_draft", rfq_info["features"])

            audio_info = svc.probe_sibling("metaudio")
            self.assertEqual(audio_info["id"], "audio")
            self.assertEqual(audio_info["slug"], "metaudio")
            self.assertIn("audio_bridge", audio_info["features"])

    def test_discover_live_workspace_siblings(self) -> None:
        paths = WorkspacePaths(projects_root=PROJECTS_ROOT)
        svc = CapabilityDiscoveryService(paths)
        snap = svc.discover()
        self.assertTrue(snap["ok"])
        self.assertIn("tasks", snap["formal_projects"])
        self.assertEqual(snap["aliases"]["metacomm"], "mail")
        self.assertEqual(snap["aliases"]["metaudio"], "audio")

    def test_flow_oo_granularity_bounds(self) -> None:
        src_path = (
            PROJECT_ROOT
            / "lib"
            / "python"
            / "mxy"
            / "tasks"
            / "CapabilityDiscoveryService.py"
        )
        verifier = OoGranularityVerifier(PROJECTS_ROOT)
        self.assertEqual(verifier.verify_file(src_path), [])


if __name__ == "__main__":
    unittest.main()
