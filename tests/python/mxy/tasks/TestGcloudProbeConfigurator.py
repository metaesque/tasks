"""Unit tests for mxy.tasks.GcloudProbeConfigurator."""

import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parents[4]
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
if str(LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(LIB_PYTHON))

from mxy.tasks.GcloudProbeConfigurator import GcloudProbeConfigurator  # noqa: E402
from mxy.tasks.WorkspacePaths import WorkspacePaths  # noqa: E402


class _FakeSmokeRunner:
    def __init__(self) -> None:
        self.calls = 0

    def execute_probe(self, *_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            return {
                "ok": True,
                "results": [
                    {
                        "returncode": 1,
                        "output": "ERROR: ('invalid_grant: Invalid JWT Signature.')",
                    }
                ],
            }
        return {
            "ok": True,
            "results": [{"returncode": 0, "output": "582636665927\n"}],
        }


class TestGcloudProbeConfigurator(unittest.TestCase):
    """Verifies dry-run plan, SA/JWT propagation retries, & 0600 key permissions."""

    def test_provision_idempotent_propagation_retry_and_smoke_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / "tasks" / sub).mkdir(parents=True, exist_ok=True)
            paths = WorkspacePaths(projects_root=root)

            calls: List[List[str]] = []
            sleeps: List[float] = []
            org_bind_attempts = 0

            def fake_runner(argv: List[str]) -> subprocess.CompletedProcess:
                nonlocal org_bind_attempts
                calls.append(argv)
                if "keys" in argv and "create" in argv:
                    key_out = Path(argv[argv.index("create") + 1])
                    key_out.write_text('{"type": "service_account"}\n', encoding="utf-8")
                    return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")
                if "service-accounts" in argv and "create" in argv:
                    return subprocess.CompletedProcess(
                        argv, 1, stdout="", stderr="ERROR: Service account already exists"
                    )
                if "organizations" in argv and "add-iam-policy-binding" in argv:
                    org_bind_attempts += 1
                    if org_bind_attempts == 1:
                        return subprocess.CompletedProcess(
                            argv,
                            1,
                            stdout="",
                            stderr=(
                                "ERROR: (gcloud.organizations.add-iam-policy-binding) "
                                "INVALID_ARGUMENT: Service account metaclaw-probe-ro@holst-scripts"
                                ".iam.gserviceaccount.com does not exist."
                            ),
                        )
                return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

            cfg = GcloudProbeConfigurator(
                paths,
                run_cmd=fake_runner,
                gcloud_bin="/usr/local/bin/gcloud",
                sleep_fn=sleeps.append,
            )
            dry = cfg.provision(dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(len(calls), 0)

            live = cfg.provision(
                host_project="holst-scripts",
                org_id="421485013789",
                default_project="metarotica",
                admin_account="admin@example.com",
            )
            self.assertTrue(live["ok"])
            self.assertTrue(live["key_created"])
            self.assertEqual(sleeps, [2.0])
            self.assertTrue(cfg.key_file_path().is_file())
            mode = stat.S_IMODE(cfg.key_file_path().stat().st_mode)
            self.assertEqual(mode, 0o600)

            meta = json.loads(cfg.meta_file_path().read_text(encoding="utf-8"))
            self.assertEqual(
                meta["sa_email"], "metaclaw-probe-ro@holst-scripts.iam.gserviceaccount.com"
            )

            # Verify fresh RSA key JWT propagation retry
            fake_probe = _FakeSmokeRunner()
            smoke = cfg.verify_probe_smoke(fake_probe, target_project="metarotica", delay_sec=3.0)  # type: ignore[arg-type]
            self.assertEqual(fake_probe.calls, 2)
            self.assertEqual(smoke["results"][0]["returncode"], 0)
            self.assertIn(3.0, sleeps)


if __name__ == "__main__":
    unittest.main()
