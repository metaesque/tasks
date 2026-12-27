"""Idempotent provisioner for the isolated read-only GCP [PROBE] service account."""

import datetime
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from mxy.tasks.ProbeRunner import ProbeRunner
from mxy.tasks.WorkspacePaths import WorkspacePaths


class GcloudProbeConfigurator:
    """Creates metaclaw-probe-ro, grants org read-only roles, & writes isolated key."""

    DEFAULT_SA_NAME = "metaclaw-probe-ro"
    DEFAULT_ORG_ID = "421485013789"
    DEFAULT_HOST_PROJECT = "holst-scripts"
    DEFAULT_TARGET_PROJECT = "metarotica"

    READONLY_ORG_ROLES = (
        "roles/viewer",
        "roles/iam.securityReviewer",
        "roles/orgpolicy.policyViewer",
        "roles/cloudasset.viewer",
    )

    REQUIRED_HOST_APIS = (
        "iam.googleapis.com",
        "cloudresourcemanager.googleapis.com",
        "orgpolicy.googleapis.com",
        "cloudasset.googleapis.com",
        "artifactregistry.googleapis.com",
        "run.googleapis.com",
        "appengine.googleapis.com",
    )

    TRANSIENT_PROPAGATION_ERRORS = (
        "does not exist",
        "not found",
        "was not found",
    )

    TRANSIENT_JWT_KEY_ERRORS = (
        "invalid jwt signature",
        "invalid_grant",
    )

    def __init__(
        self,
        paths: WorkspacePaths,
        run_cmd: Optional[Callable[[List[str]], subprocess.CompletedProcess]] = None,
        gcloud_bin: Optional[str] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Bind WorkspacePaths and optional injectable subprocess/sleep helpers."""
        self.paths: WorkspacePaths = paths
        self._run_cmd = run_cmd
        self._gcloud_bin = gcloud_bin
        self._sleep_fn = sleep_fn

    def probe_ro_dir(self) -> Path:
        """Return isolated credential directory 'tasks/data/.gcloud_probe_ro'."""
        return self.paths.projects_root / "tasks" / "data" / ".gcloud_probe_ro"

    def key_file_path(self) -> Path:
        """Return path to isolated service-account JSON key."""
        return self.probe_ro_dir() / "sa_key.json"

    def meta_file_path(self) -> Path:
        """Return path to probe_meta.json recording SA identity and default project."""
        return self.probe_ro_dir() / "probe_meta.json"

    def resolve_gcloud_binary(self) -> str:
        """Locate gcloud executable across PATH and common macOS SDK paths."""
        if self._gcloud_bin:
            return self._gcloud_bin
        found = shutil.which("gcloud")
        if found:
            return found
        for cand in (
            Path.home() / "google-cloud-sdk" / "bin" / "gcloud",
            Path("/opt/homebrew/bin/gcloud"),
            Path("/usr/local/bin/gcloud"),
        ):
            if cand.is_file():
                return str(cand)
        raise FileNotFoundError("Could not find 'gcloud' CLI binary on this machine.")

    def _exec(self, argv: List[str]) -> subprocess.CompletedProcess:
        if self._run_cmd is not None:
            return self._run_cmd(argv)
        return subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)

    def _exec_with_propagation_retry(
        self,
        argv: List[str],
        max_attempts: int = 6,
        base_delay_sec: float = 2.0,
    ) -> subprocess.CompletedProcess:
        """Retry IAM bindings and key creation across GCP global SA propagation lag."""
        last_proc = self._exec(argv)
        for attempt in range(1, max_attempts):
            if last_proc.returncode == 0:
                return last_proc
            err_low = f"{last_proc.stderr or ''} {last_proc.stdout or ''}".lower()
            if not any(tok in err_low for tok in self.TRANSIENT_PROPAGATION_ERRORS):
                return last_proc
            self._sleep_fn(base_delay_sec * attempt)
            last_proc = self._exec(argv)
        return last_proc

    @classmethod
    def format_sa_email(cls, sa_name: str, host_project: str) -> str:
        """Format '<sa_name>@<host_project>.iam.gserviceaccount.com'."""
        return f"{sa_name.strip()}@{host_project.strip()}.iam.gserviceaccount.com"

    def build_provisioning_plan(
        self,
        host_project: str = DEFAULT_HOST_PROJECT,
        org_id: Optional[str] = DEFAULT_ORG_ID,
        extra_projects: Sequence[str] = (),
        admin_account: str = "admin@example.com",
        sa_name: str = DEFAULT_SA_NAME,
    ) -> List[Dict[str, Any]]:
        """Build ordered gcloud command plan to enable APIs, create SA, and bind roles."""
        gcloud = self.resolve_gcloud_binary()
        sa_email = self.format_sa_email(sa_name, host_project)
        acct_flags = ["--account", admin_account] if admin_account else []

        steps: List[Dict[str, Any]] = [
            {
                "label": f"Enable read-only management APIs on host project '{host_project}'",
                "argv": [
                    gcloud,
                    "services",
                    "enable",
                    *self.REQUIRED_HOST_APIS,
                    "--project",
                    host_project,
                    *acct_flags,
                    "--quiet",
                ],
                "allow_exists": False,
                "retry_propagation": False,
            },
            {
                "label": f"Ensure service account '{sa_email}' exists",
                "argv": [
                    gcloud,
                    "iam",
                    "service-accounts",
                    "create",
                    sa_name,
                    "--display-name",
                    "MetaClaw Read-Only Probe Agent",
                    "--project",
                    host_project,
                    *acct_flags,
                    "--quiet",
                ],
                "allow_exists": True,
                "retry_propagation": False,
            },
        ]

        if org_id:
            for role in self.READONLY_ORG_ROLES:
                steps.append(
                    {
                        "label": f"Bind {role} on organization {org_id}",
                        "argv": [
                            gcloud,
                            "organizations",
                            "add-iam-policy-binding",
                            str(org_id),
                            "--member",
                            f"serviceAccount:{sa_email}",
                            "--role",
                            role,
                            "--condition=None",
                            *acct_flags,
                            "--quiet",
                        ],
                        "allow_exists": False,
                        "retry_propagation": True,
                    }
                )

        for proj in dict.fromkeys([host_project, *extra_projects]):
            if not proj or org_id:
                continue
            for role in ("roles/viewer", "roles/iam.securityReviewer"):
                steps.append(
                    {
                        "label": f"Bind {role} on project {proj}",
                        "argv": [
                            gcloud,
                            "projects",
                            "add-iam-policy-binding",
                            proj,
                            "--member",
                            f"serviceAccount:{sa_email}",
                            "--role",
                            role,
                            "--condition=None",
                            *acct_flags,
                            "--quiet",
                        ],
                        "allow_exists": False,
                        "retry_propagation": True,
                    }
                )

        return steps

    def provision(
        self,
        host_project: str = DEFAULT_HOST_PROJECT,
        org_id: Optional[str] = DEFAULT_ORG_ID,
        default_project: str = DEFAULT_TARGET_PROJECT,
        extra_projects: Sequence[str] = (),
        admin_account: str = "admin@example.com",
        sa_name: str = DEFAULT_SA_NAME,
        rotate_key: bool = False,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Execute provisioning plan and write 0600 sa_key.json + probe_meta.json."""
        gcloud = self.resolve_gcloud_binary()
        sa_email = self.format_sa_email(sa_name, host_project)
        plan = self.build_provisioning_plan(
            host_project=host_project,
            org_id=org_id,
            extra_projects=extra_projects,
            admin_account=admin_account,
            sa_name=sa_name,
        )

        executed_commands: List[str] = [" ".join(step["argv"]) for step in plan]
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "sa_email": sa_email,
                "key_path": str(self.key_file_path()),
                "commands": executed_commands,
            }

        for step in plan:
            if step.get("retry_propagation"):
                proc = self._exec_with_propagation_retry(step["argv"])
            else:
                proc = self._exec(step["argv"])
            stderr_low = (proc.stderr or "").lower()
            if proc.returncode != 0:
                if step.get("allow_exists") and "already exists" in stderr_low:
                    continue
                raise RuntimeError(
                    f"Failed step ({step['label']}): {(proc.stderr or proc.stdout).strip()}"
                )

        ro_dir = self.probe_ro_dir()
        ro_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(ro_dir, 0o700)

        key_path = self.key_file_path()
        created_new_key = False
        if rotate_key or not key_path.is_file():
            acct_flags = ["--account", admin_account] if admin_account else []
            key_argv = [
                gcloud,
                "iam",
                "service-accounts",
                "keys",
                "create",
                str(key_path),
                "--iam-account",
                sa_email,
                "--project",
                host_project,
                *acct_flags,
                "--quiet",
            ]
            executed_commands.append(" ".join(key_argv))
            k_proc = self._exec_with_propagation_retry(key_argv)
            if k_proc.returncode != 0:
                raise RuntimeError(
                    f"Failed creating SA key: {(k_proc.stderr or k_proc.stdout).strip()}"
                )
            if key_path.is_file():
                os.chmod(key_path, 0o600)
            created_new_key = True

        meta = {
            "schema_version": "1.0",
            "sa_email": sa_email,
            "host_project": host_project,
            "org_id": org_id,
            "default_project": default_project,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        self.meta_file_path().write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        os.chmod(self.meta_file_path(), 0o600)

        return {
            "ok": True,
            "dry_run": False,
            "sa_email": sa_email,
            "key_created": created_new_key,
            "key_path": str(key_path),
            "meta_path": str(self.meta_file_path()),
        }

    def verify_probe_smoke(
        self,
        runner: ProbeRunner,
        target_project: str = DEFAULT_TARGET_PROJECT,
        max_attempts: int = 6,
        delay_sec: float = 3.0,
    ) -> Dict[str, Any]:
        """Run Seatbelt gcloud probe smoke check, retrying fresh RSA key propagation lag."""
        cmd_block = (
            f"cmd: gcloud projects describe {target_project} --format='value(projectNumber)'\n"
        )
        last_res: Dict[str, Any] = {}
        for attempt in range(max_attempts):
            last_res = runner.execute_probe(
                cmd_block,
                allow_non_allowlist=False,
                use_sandbox=True,
            )
            if last_res.get("ok") and last_res.get("results"):
                step0 = last_res["results"][0]
                if step0.get("returncode") == 0:
                    return last_res
                out_low = str(step0.get("output") or "").lower()
                if (
                    attempt + 1 < max_attempts
                    and any(tok in out_low for tok in self.TRANSIENT_JWT_KEY_ERRORS)
                ):
                    self._sleep_fn(delay_sec)
                    continue
            break
        return last_res
