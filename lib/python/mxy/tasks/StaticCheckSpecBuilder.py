"""Static-verifier spec builder, outcome folder, & run-meta collaborator."""

import datetime
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .WorkspacePaths import WorkspacePaths


class StaticCheckSpecBuilder:
    """Builds ordered static-verifier specs, folds outcomes, & resolves scopes."""

    VENDOR_SYNC_TRIGGER_PROJECTS = frozenset({"core", "chatx", "audio"})
    INACTIVE_SPRINT_STATUSES = frozenset({"COMPLETED", "ABORTED", "CANCELLED", "SUPERSEDED"})

    @staticmethod
    def supportsPresetsOnlyFlag(script_path: Path) -> bool:
        """Return True if sync_configs.js exists and advertises --presets-only."""
        if not script_path.is_file():
            return False
        try:
            return "--presets-only" in script_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    @classmethod
    def buildSpecs(
        cls,
        projects_root: Path,
        projects_scope: Sequence[str],
        all_projects: bool = False,
        env_path: Optional[str] = None,
        changed_files: Optional[Sequence[str]] = None,
        skip_oo_granularity: bool = False,
    ) -> List[Dict[str, Any]]:
        """Build ordered static-verifier specs for touched projects."""
        ordered_scope = [str(p).strip().strip("/") for p in projects_scope if str(p).strip()]
        scope_set = set(ordered_scope)
        has_cfg = any(tok == "config" or tok.startswith("config/") for tok in ordered_scope)
        norm_changed = (
            [] if all_projects or not changed_files
            else [re.sub(r"^(?:\./)+", "", str(f).strip().replace("\\", "/")) for f in changed_files if str(f).strip()]
        )
        node_bin = shutil.which("node", path=env_path) or shutil.which("node")
        code_scope = [p for p in ordered_scope if (projects_root / p / "lib").is_dir() or (projects_root / p / "ext").is_dir()]
        specs: List[Dict[str, Any]] = []
        sync_script, vendor_cfg = projects_root / "core" / "bin" / "sync_vendor.py", projects_root / "core" / "data" / "vendor_targets.json"
        if (all_projects or bool(scope_set & cls.VENDOR_SYNC_TRIGGER_PROJECTS)) and sync_script.is_file() and vendor_cfg.is_file():
            specs.append({"id": "sync_vendor", "project": "core", "label": "core/bin/sync_vendor.py --check --allow-pinned", "argv": [sys.executable, str(sync_script), "--projects-root", str(projects_root), "--check", "--allow-pinned"]})
        check_gemx = projects_root / "chatx" / "bin" / "check_chatx.js"
        if (all_projects or "chatx" in scope_set) and check_gemx.is_file() and node_bin:
            gemx_argv = [node_bin, "--no-warnings", "--experimental-vm-modules", str(check_gemx)]
            gemx_rels = [f[6:] if f.startswith("chatx/") else f for f in norm_changed if f.startswith("chatx/")]
            if norm_changed and gemx_rels:
                gemx_argv.extend(["--files", ",".join(gemx_rels)])
            specs.append({"id": "check_gemx", "project": "chatx", "label": "chatx/bin/check_chatx.js", "argv": gemx_argv})
        cls._appendWorkspaceVerifierSpecs(
            specs, projects_root, ordered_scope, scope_set, code_scope,
            has_cfg, norm_changed, all_projects, skip_oo_granularity,
        )
        return specs

    @staticmethod
    def _appendWorkspaceVerifierSpecs(
        specs: List[Dict[str, Any]],
        root: Path,
        ordered_scope: List[str],
        scope_set: set[str],
        code_scope: List[str],
        has_cfg: bool,
        norm_changed: List[str],
        all_projects: bool,
        skip_oo_granularity: bool,
    ) -> None:
        """Append gitignore, prompt_dry, oo_granularity, and dependency specs."""
        gi_scope = [] if all_projects else list(dict.fromkeys(p.split("/", 1)[0] for p in ordered_scope if p.split("/", 1)[0]))
        gi_script = root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "GitignoreHygieneVerifier.py"
        has_gi = any(f == ".gitignore" or (f.endswith(("/.gitignore", "GitignoreHygieneVerifier.py")) and (not gi_scope or f.split("/", 1)[0] in gi_scope)) for f in norm_changed)
        if gi_script.is_file() and (root / ".gitignore").is_file() and (all_projects or "tasks" in scope_set or has_gi):
            gi_proj = gi_scope[0] if (not all_projects and len(gi_scope) == 1 and not has_cfg) else "tasks"
            specs.append({"id": "gitignore_hygiene", "project": gi_proj, "label": "GitignoreHygieneVerifier.py", "argv": [sys.executable, str(gi_script), "--projects-root", str(root), *gi_scope]})
        dry_script = root / "core" / "lib" / "python" / "mxy" / "core" / "workspace" / "PromptDryVerifier.py"
        has_prompts = has_cfg or any(f == "AGENTS.md" or f.startswith("config/prompts/") for f in norm_changed)
        if dry_script.is_file() and (all_projects or "core" in scope_set or has_prompts or bool(code_scope)):
            dry_scope = [] if all_projects else (code_scope or gi_scope)
            dry_proj = code_scope[0] if (not all_projects and len(code_scope) == 1 and not has_cfg) else "core"
            specs.append({"id": "prompt_dry", "project": dry_proj, "label": "PromptDryVerifier.py", "argv": [sys.executable, str(dry_script), "--projects-root", str(root), *dry_scope]})
        oo_script = root / "tasks" / "lib" / "python" / "mxy" / "tasks" / "OoGranularityVerifier.py"
        oo_changed = [f for f in norm_changed if f.split("/", 1)[0] in set(code_scope)]
        if not (skip_oo_granularity and not all_projects) and oo_script.is_file() and (all_projects or (bool(code_scope) and (not norm_changed or bool(oo_changed)))):
            oo_argv = [sys.executable, str(oo_script), "--projects-root", str(root)]
            if all_projects:
                oo_argv.append("--all")
                owner_proj, lbl_tail = "tasks", "--all"
            else:
                if oo_changed:
                    oo_argv.extend(["--files", ",".join(oo_changed)])
                oo_argv.extend(code_scope)
                owner_proj, lbl_tail = (code_scope[0] if len(code_scope) == 1 else "tasks"), " ".join(code_scope)
            specs.append({"id": "oo_granularity", "project": owner_proj, "label": f"OoGranularityVerifier.py {lbl_tail}".strip(), "argv": oo_argv})
        dep_script = root / "core" / "lib" / "python" / "mxy" / "core" / "workspace" / "DependencyHygieneVerifier.py"
        dep_changed = [
            f for f in norm_changed
            if f.endswith(".py")
            and f.split("/", 1)[0] in set(code_scope)
            and len(f.split("/", 2)) >= 3
            and f.split("/", 2)[1] in ("lib", "bin")
        ]
        if dep_script.is_file() and (all_projects or (bool(code_scope) and (not norm_changed or bool(dep_changed)))):
            dep_argv = [sys.executable, str(dep_script), "--projects-root", str(root)]
            if all_projects:
                dep_proj, dep_lbl = "core", "DependencyHygieneVerifier.py"
            else:
                if dep_changed:
                    dep_argv.extend(["--files", ",".join(dep_changed)])
                dep_argv.extend(code_scope)
                dep_proj = code_scope[0] if len(code_scope) == 1 else "core"
                dep_lbl = f"DependencyHygieneVerifier.py {' '.join(code_scope)}".strip()
            specs.append({"id": "dependency_hygiene", "project": dep_proj, "label": dep_lbl, "argv": dep_argv})

    @staticmethod
    def foldOutcome(
        outcome: Dict[str, Any],
        projs: List[str],
        verbose: bool,
        failed_projects: List[str],
        project_results: Dict[str, Dict[str, Any]],
        static_results: List[Dict[str, Any]],
        failing_harnesses: List[Dict[str, Any]],
        log_parts: List[str],
        print_fail_fn: Callable[[str, str, int], None],
    ) -> Tuple[bool, int]:
        """Fold one ordered static verifier outcome into suite logs, metadata, and stdout."""
        spec, s_rc = outcome["spec"], int(outcome["rc"])
        s_out, s_elapsed = str(outcome["out"] or ""), float(outcome["elapsed"])
        hdr = f"=== Static verifier {spec['id']} ({spec['label']}) ===\n"
        log_parts.append(hdr)
        if s_out:
            log_parts.append(s_out if s_out.endswith("\n") else f"{s_out}\n")
        s_ok = s_rc == 0
        eff_rc = 0 if s_ok else (s_rc or 1)
        if not s_ok:
            print_fail_fn(spec["label"], s_out, eff_rc)
            failing_harnesses.append({"label": spec["label"], "exit_code": eff_rc, "output": s_out})
        elif verbose and s_out.strip():
            sys.stdout.write(hdr + s_out.rstrip() + "\n")
            sys.stdout.flush()
        owner_proj = spec["project"]
        static_results.append({
            "id": spec["id"], "project": owner_proj, "label": spec["label"],
            "ok": s_ok, "exit_code": s_rc, "duration_ms": int(round(s_elapsed * 1000)),
        })
        if not s_ok:
            if owner_proj not in projs:
                projs.append(owner_proj)
            if owner_proj not in failed_projects:
                failed_projects.append(owner_proj)
            if owner_proj in project_results:
                prev = project_results[owner_proj]
                prev.update(ok=False, exit_code=prev["exit_code"] or eff_rc, duration_sec=round(float(prev["duration_sec"]) + s_elapsed, 3))
            else:
                project_results[owner_proj] = {"ok": False, "exit_code": eff_rc, "duration_sec": round(s_elapsed, 3)}
        return s_ok, eff_rc

    @staticmethod
    def normalizeOriginProvenance(
        origin_session_id: Optional[str], origin_tab_id: Optional[Any], origin_chat_scope: Optional[str],
    ) -> Tuple[Optional[str], Optional[Any], Optional[str]]:
        """Normalize session_id, tab_id, and chat_scope provenance fields."""
        norm_tab: Optional[Any] = None
        if origin_tab_id is not None and not isinstance(origin_tab_id, bool):
            tab_s = str(origin_tab_id).strip()
            norm_tab = origin_tab_id if isinstance(origin_tab_id, int) else (int(tab_s) if tab_s.isdigit() else (tab_s or None))
        norm_sess = str(origin_session_id or "").strip() or (f"gemx:{norm_tab}" if norm_tab is not None else None)
        return norm_sess, norm_tab, (str(origin_chat_scope or "").strip() or None)

    @staticmethod
    def matchSprintScopePriority(
        key: str, rec: Dict[str, Any], norm_sess: Optional[str],
        norm_tab: Optional[Any], norm_scope: Optional[str], eff_scope: Optional[str],
    ) -> int:
        """Return match specificity score (3=session, 2=tab, 1=chat_scope, 0=none)."""
        if norm_sess and (key == norm_sess or rec.get("session_id") == norm_sess):
            return 3
        if norm_tab is not None and rec.get("tab_id") == norm_tab:
            return 2
        rec_cs = str(rec.get("chat_scope") or "").strip() or None
        rec_scope = WorkspacePaths.resolve_test_scope_id(rec_cs, rec.get("session_id") or key, rec.get("tab_id"))
        norm_base = re.sub(r"^/u/\d+(?=/|$)", "", norm_scope) if norm_scope else None
        rec_base = re.sub(r"^/u/\d+(?=/|$)", "", rec_cs) if rec_cs else None
        if (norm_base and rec_base == norm_base) or (eff_scope and rec_scope == eff_scope):
            return 1
        return 0

    @classmethod
    def resolveSprintTargetProjects(
        cls, paths: WorkspacePaths, origin_session_id: Optional[str],
        origin_tab_id: Optional[Any], origin_chat_scope: Optional[str],
    ) -> List[str]:
        """Resolve active sprint target_projects for the caller session, tab, or chat scope."""
        from .SprintStateLedger import SprintStateLedger

        norm_sess, norm_tab, norm_scope = cls.normalizeOriginProvenance(origin_session_id, origin_tab_id, origin_chat_scope)
        eff_scope = WorkspacePaths.resolve_test_scope_id(norm_scope, norm_sess, norm_tab) or paths.scope_id
        if not (norm_sess or norm_tab is not None or norm_scope or eff_scope):
            return []
        base_paths = paths.with_scope(None)

        def _extract_tp(rec: Dict[str, Any]) -> List[str]:
            man = rec.get("manifest") if isinstance(rec.get("manifest"), dict) else {}
            raw_tp = rec.get("target_projects") if isinstance(rec.get("target_projects"), list) else man.get("target_projects")
            return list(dict.fromkeys(str(p).strip().strip("/") for p in (raw_tp or ()) if str(p).strip()))

        alt_scope = re.sub(r"^/u/\d+(?=/|$)", "", norm_scope) if norm_scope else None
        mgr = SprintStateLedger(base_paths)
        for sc in dict.fromkeys([norm_scope, alt_scope]):
            led = mgr.resolve_active_ledger(session_id=norm_sess, tab_id=norm_tab, chat_scope=sc)
            if isinstance(led, dict) and str(led.get("status") or "").upper() not in cls.INACTIVE_SPRINT_STATUSES and (tp := _extract_tp(led)):
                return tp
        data_dir = base_paths.todo_engine_data_dir
        sprints_dir = data_dir / "sprints"
        for ledger_path in [data_dir / "active_sprint.json", *(sorted(sprints_dir.glob("*.json")) if sprints_dir.is_dir() else ())]:
            if not ledger_path.is_file():
                continue
            try:
                doc = json.loads(ledger_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            sessions = doc.get("sessions") if isinstance(doc.get("sessions"), dict) else {}
            scored = sorted(
                [(p, str(r.get("updated_at") or ""), r) for k, r in sessions.items() if isinstance(r, dict) and str(r.get("status") or "").upper() not in cls.INACTIVE_SPRINT_STATUSES and (p := cls.matchSprintScopePriority(str(k), r, norm_sess, norm_tab, norm_scope, eff_scope)) > 0],
                key=lambda item: (item[0], item[1]), reverse=True,
            )
            cands: List[Dict[str, Any]] = [it[2] for it in scored]
            sid = next((str(r.get("sprint_id") or "").strip() for r in cands if str(r.get("sprint_id") or "").strip()), "")
            for top_k, bucket in doc.items():
                if top_k != "sessions" and isinstance(bucket, dict):
                    cands.extend(r for k, r in bucket.items() if isinstance(r, dict) and str(r.get("status") or "").upper() not in cls.INACTIVE_SPRINT_STATUSES and ((sid and str(r.get("sprint_id") or k).strip() == sid) or cls.matchSprintScopePriority(str(k), r, norm_sess, norm_tab, norm_scope, eff_scope) > 0))
            if str(doc.get("status") or "").upper() not in cls.INACTIVE_SPRINT_STATUSES and ((sid and str(doc.get("sprint_id") or "").strip() == sid) or cls.matchSprintScopePriority("", doc, norm_sess, norm_tab, norm_scope, eff_scope) > 0):
                cands.append(doc)
            for rec in cands:
                if tp := _extract_tp(rec):
                    return tp
        return []

    @staticmethod
    def buildTestRunMeta(
        paths: WorkspacePaths, out_txt: Path, overall_ok: bool, exit_code: int,
        ran_projects: Sequence[str], failed_projects: Sequence[str],
        static_checks: Sequence[Dict[str, Any]], sandbox_mode: str, duration_sec: float,
        norm_sess: Optional[str], norm_tab_id: Optional[Any], norm_scope: Optional[str],
        acknowledged: bool, project_results: Optional[Dict[str, Dict[str, Any]]],
        test_scope_mode: str = "full", test_run_id: int = 0, ingest_seq: int = 0,
    ) -> Dict[str, Any]:
        """Construct structured last_test_run.json metadata dictionary."""
        ran_list, failed_list = list(ran_projects), list(failed_projects)
        passed_list = [p for p in ran_list if p not in failed_list]
        eff_proj_results = (
            dict(project_results) if isinstance(project_results, dict)
            else {p: {"ok": p not in failed_list, "exit_code": 0 if p not in failed_list else (exit_code or 1), "duration_sec": 0.0} for p in ran_list}
        )
        status_tag = "PASS" if overall_ok else "FAIL"
        proj_lbl = ", ".join(failed_list if not overall_ok else ran_list) or "none"
        summary = f"{status_tag}: {len(passed_list)}/{len(ran_list)} project(s) passed in {duration_sec:.2f}s ({proj_lbl})"
        failed_static = [s["id"] for s in static_checks if not s.get("ok")]
        if failed_static:
            summary += f" [static failed: {', '.join(failed_static)}]"
        st = out_txt.stat()
        return {
            "test_run_id": int(test_run_id), "ingest_seq": int(ingest_seq),
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "mtime": round(st.st_mtime, 3), "ok": overall_ok,
            "exit_code": 0 if overall_ok else (exit_code or 1),
            "duration_sec": round(duration_sec, 3), "projects": ran_list,
            "passed_projects": passed_list, "failed_projects": failed_list,
            "project_results": eff_proj_results, "static_checks": list(static_checks),
            "sandbox_mode": sandbox_mode,
            "test_scope_mode": "incremental" if test_scope_mode == "incremental" else "full",
            "log_rel_path": paths.format_rel(out_txt), "log_bytes": st.st_size,
            "summary": summary, "origin_session_id": norm_sess,
            "origin_tab_id": norm_tab_id, "origin_chat_scope": norm_scope,
            "acknowledged": bool(acknowledged),
        }
