"""Control-plane path guard, high-risk code scanner, base-hash, & pre-write gate."""

import ast
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from mxy.tasks.BridgePackAndWorkspaceRoutes import BridgePackAndWorkspaceRoutes
from mxy.tasks.BridgeSessionAndLeaseRoutes import BridgeSessionAndLeaseRoutes
from mxy.tasks.BridgeWorkspaceCatalog import BridgeWorkspaceCatalog
from mxy.tasks.FileAttributionLedger import FileAttributionLedger
from mxy.tasks.SprintStateLedger import SprintStateLedger
from mxy.tasks.WorkspacePaths import WorkspacePaths


class BridgeSecurityGateInspector:
    """Inspects Mode B mutations for control-plane edits, risky primitives, & write conflicts."""

    PROTECTED_CONTROL_PLANE_RELS: Set[str] = {
        "Makefile", ".Makefile.inherit", ".gitignore", "config/probe/allowlist.json",
        "tasks/bin/run_tests.py", "tasks/bin/sync_todos.py", "core/bin/sync_vendor.py",
        "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py", "tasks/lib/python/mxy/tasks/ProbeRunner.py",
        "tasks/lib/python/mxy/tasks/SeatbeltTestRunner.py", "tasks/lib/python/mxy/tasks/WorkspacePaths.py",
        "tasks/lib/python/mxy/tasks/AtomicFileStager.py", "tasks/lib/python/mxy/tasks/QuarantineManager.py",
        "mail/bin/dispatch_rfqs.py",
    }

    HIGH_RISK_SUBPROCESS_BINS: Set[str] = {
        "sudo", "rm", "srm", "dd", "mkfs", "diskutil",
        "launchctl", "crontab", "sh", "bash", "zsh",
    }

    SUBPROCESS_CALL_NAMES: Set[str] = {
        "subprocess.run", "subprocess.Popen", "subprocess.call",
        "subprocess.check_call", "subprocess.check_output",
    }

    PY_SHELL_EXEC_CALLS: Set[str] = {
        "os.system", "os.popen", "posix.system", "pty.spawn",
        "os.execl", "os.execle", "os.execlp",
        "os.execv", "os.execve", "os.execvp", "os.execvpe",
    }

    JS_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
    JS_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
    JS_CHILD_EXEC_RE = re.compile(
        r"\bexecSync\s*\(|\bchild_process\s*\.\s*(?:exec|execSync)\s*\("
        r"|(?:import|require)[^{;\n]*\bexec\b[^{;\n]*child_process"
    )
    JS_SPAWN_SHELL_RE = re.compile(r"\bspawn(?:Sync)?\s*\([\s\S]{0,160}?\bshell\s*:\s*true\b")
    JS_RECURSIVE_RM_RE = re.compile(r"\b(?:rmSync|rm|rmdirSync|rmdir)\s*\([\s\S]{0,160}?\brecursive\s*:\s*true\b")
    JS_DYNAMIC_EVAL_RE = re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(")
    SH_HIGH_RISK_RE = re.compile(
        r"\bsudo\b|\brm\s+(?:-[A-Za-z]*[rf][A-Za-z]*|--recursive)\b"
        r"|\b(?:mkfs|diskutil\s+erase|dd\s+if=)\b"
    )
    PY_FALLBACK_PART_RISK_RE = re.compile(
        r"\bshutil\.rmtree\s*\(|\bos\.(?:system|popen|exec[lv][pe]*)\s*\("
        r"|\bpty\.spawn\s*\(|\bshell\s*=\s*True\b"
    )

    RMTREE_TEMPDIR_HINT = "Hint: use tempfile.TemporaryDirectory in unit tests instead of shutil.rmtree (or WorkspaceStagingCleaner for project/data staging)."

    GENERATED_WRITE_BLOCK_RE = re.compile(
        r"^\[(FILE|PATCH|APPEND):([^\]\n]+?)\][ \t]*\r?\n[\s\S]*?"
        r"^\[/\1(?::[^\n\]]+)?\][ \t]*\r?$",
        re.MULTILINE,
    )
    MODE_B_ANY_TAG_RE = re.compile(
        r"^\[(?:FILE|PATCH|APPEND|TODO|REM|ADD|JSON|RFQ|ATTACH|SPRINT|"
        r"SPRINT_UPDATE|READ|PROBE|EXEC|MEM)\b",
        re.MULTILINE,
    )
    CLIENT_HEADER_NAMES: Tuple[str, ...] = (
        "X-Chatx-Client",
        "X-Chelax-Client",
        "X-WMC-Hodo-Client",
    )
    ALLOWED_CLIENT_PREFIXES: Tuple[str, ...] = (
        "chatx",
        "mxy",
        "chelax",
        "gemx",
        "openclaw",
        "hodo",
        "gemclaw",
        "farm",
        "local-farm",
    )

    @classmethod
    def strip_mixed_generated_doc_blocks(
        cls, paths: WorkspacePaths, raw_text: str
    ) -> Tuple[str, List[str]]:
        """Strip generated CLI/INTERFACE/INVENTORY blocks when other blocks exist."""
        found_docs: List[str] = []

        def _strip_match(match: re.Match[str]) -> str:
            rel_tok = match.group(2).strip().split()[0].strip()
            target_p, err = paths.resolve_safe_file_target(rel_tok)
            norm_rel = (
                paths.format_rel(target_p)
                if (err is None and target_p is not None)
                else rel_tok.replace("\\", "/").lstrip("./").lstrip("/")
            )
            if FileAttributionLedger.is_generated_doc_path(norm_rel):
                if norm_rel not in found_docs:
                    found_docs.append(norm_rel)
                return ""
            return match.group(0)

        candidate = cls.GENERATED_WRITE_BLOCK_RE.sub(_strip_match, raw_text or "")
        if not found_docs or not cls.MODE_B_ANY_TAG_RE.search(candidate):
            return raw_text, []
        return candidate, found_docs

    @classmethod
    def guard_generated_doc_writes(
        cls,
        blocks: Dict[str, Any],
        resolved_patch_files: Sequence[Tuple[str, Path, str]] = (),
    ) -> Tuple[
        List[str],
        List[Tuple[str, Path, str]],
        Optional[Tuple[int, Dict[str, Any]]],
    ]:
        """Strip mixed generated-doc writes or reject standalone edits with 422."""
        stripped = FileAttributionLedger.filter_generated_doc_blocks(
            blocks, strip_in_place=True
        )
        kept_resolved: List[Tuple[str, Path, str]] = []
        for entry in resolved_patch_files or ():
            norm_rel = str(entry[0] or "").strip().replace("\\", "/").lstrip("./")
            if FileAttributionLedger.is_generated_doc_path(norm_rel):
                if norm_rel not in stripped:
                    stripped.append(norm_rel)
            else:
                kept_resolved.append(entry)
        if isinstance(resolved_patch_files, list) and len(kept_resolved) != len(
            resolved_patch_files
        ):
            resolved_patch_files[:] = kept_resolved
        if isinstance(blocks.get("RESOLVED_PATCH_FILES"), list):
            blocks["RESOLVED_PATCH_FILES"] = [
                e
                for e in blocks["RESOLVED_PATCH_FILES"]
                if not FileAttributionLedger.is_generated_doc_path(str(e[0] or ""))
            ]
        if not stripped:
            return [], kept_resolved, None
        blocks["STRIPPED_GENERATED_DOCS"] = list(stripped)
        actionable_keys = (
            "FILE", "FILE_PART", "PATCH", "APPEND", "TODO", "REM", "ADD",
            "JSON", "RFQ", "MEM", "EXEC", "ATTACH", "SPRINT", "SPRINT_SEED",
            "SPRINT_UPDATE", "READ", "PROBE",
        )
        has_other = bool(kept_resolved) or any(
            bool(blocks.get(k)) for k in actionable_keys
        )
        if has_other:
            return stripped, kept_resolved, None
        joined = ", ".join(stripped)
        return (
            stripped,
            kept_resolved,
            (
                422,
                {
                    "ok": False,
                    "generated_doc_blocked": True,
                    "error_code": "GENERATED_DOC_WRITE_FORBIDDEN",
                    "blocked_files": stripped,
                    "error": (
                        f"Manual Mode B writes to auto-generated index docs "
                        f"({joined}) are forbidden; hodo-serve regenerates them."
                    ),
                },
            ),
        )

    @classmethod
    def format_high_risk_hint(cls, findings: Sequence[Dict[str, str]]) -> str:
        """Return a self-teaching remediation hint when high-risk findings match."""
        if any("rmtree" in str(f.get("reason") or "") for f in findings):
            return cls.RMTREE_TEMPDIR_HINT
        return ""

    @classmethod
    def is_protected_control_plane_path(cls, norm_rel: str) -> bool:
        """Return True if norm_rel is a build, runner, bridge, secret, or allowlist path."""
        clean = norm_rel.strip().lstrip("./")
        if cls.is_exec_auth_token_path(clean):
            return True
        if (
            clean in cls.PROTECTED_CONTROL_PLANE_RELS
            or clean == "config/probe"
            or clean.startswith("config/probe/")
        ):
            return True
        if clean.endswith(("/Makefile", "/.Makefile.inherit", "/package.json")):
            return True
        return False

    @classmethod
    def is_exec_auth_token_path(cls, raw_path: Any) -> bool:
        """Return True when raw_path points to the host-only .exec_auth_token secret."""
        norm = str(raw_path or "").replace("\\", "/").strip() if raw_path is not None else ""
        return bool(norm) and ".exec_auth_token" in [s for s in norm.split("/") if s and s != "."]

    @classmethod
    def extract_client_header(cls, headers: Any) -> Tuple[Optional[str], str]:
        """Extract first matching X-Chatx-Client or legacy client header."""
        if headers is None:
            return None, ""
        hdr_items = headers.items() if hasattr(headers, "items") else ()
        h_map = {str(k).strip().lower(): str(v).strip() for k, v in hdr_items if v is not None}
        for name in cls.CLIENT_HEADER_NAMES:
            val = h_map.get(name.lower(), "")
            if val:
                return name, val
        return None, ""

    @classmethod
    def validate_client_header(cls, headers: Any) -> Tuple[bool, str]:
        """Accept valid X-Chatx-Client or legacy client header prefixes."""
        _hdr_name, val = cls.extract_client_header(headers)
        if val.lower().startswith(cls.ALLOWED_CLIENT_PREFIXES):
            return True, val
        return False, f"Missing or invalid {' or '.join(cls.CLIENT_HEADER_NAMES)} header."

    @classmethod
    def evaluate_exec_queue_http_gate(
        cls, paths: WorkspacePaths, action: str, headers: Any = None
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Reject browser Origin/Sec-Fetch-Site or missing 0600 X-Wmc-Exec-Token on /exec-queue."""
        if headers is None:
            return None
        act = str(action or "peek").strip().lower()
        hdr_items = headers.items() if hasattr(headers, "items") else ()
        h_map: Dict[str, str] = {
            str(k).strip().lower(): str(v).strip()
            for k, v in hdr_items
            if v is not None
        }
        has_browser_hdr = bool(h_map.get("origin") or h_map.get("sec-fetch-site"))
        browser_allowed = ("enqueue", "list", "peek")
        host_mutating = ("run", "send", "skip", "kill")

        if has_browser_hdr and act not in browser_allowed:
            return 403, {
                "ok": False,
                "error_code": "EXEC_BROWSER_ORIGIN_FORBIDDEN",
                "error": (
                    f"Forbidden: browser or extension callers cannot invoke "
                    f"/exec-queue action '{act}'."
                ),
            }
        if act in host_mutating:
            from mxy.tasks.ExecQueueStore import ExecQueueStore

            tok = h_map.get("x-wmc-exec-token") or ""
            if not ExecQueueStore(paths).verify_auth_token(tok):
                return 403, {
                    "ok": False,
                    "error_code": "EXEC_AUTH_TOKEN_REQUIRED",
                    "error": (
                        f"Forbidden: valid 0600 X-Wmc-Exec-Token required for "
                        f"/exec-queue action '{act}'."
                    ),
                }
        return None

    @classmethod
    def normalize_authorized_control_plane_files(
        cls,
        paths: WorkspacePaths,
        raw_authorized: Optional[Iterable[str]],
    ) -> Set[str]:
        """Normalize scoped pre-authorized paths while unconditionally excluding config/probe/*."""
        authorized: Set[str] = set()
        if not raw_authorized or isinstance(raw_authorized, (str, bytes)):
            return authorized
        for item in raw_authorized:
            if not isinstance(item, str) or not item.strip():
                continue
            target_p, p_err = paths.resolve_safe_file_target(item.strip())
            if p_err is not None or target_p is None:
                continue
            norm_rel = paths.format_rel(target_p)
            if norm_rel == "config/probe" or norm_rel.startswith("config/probe/"):
                continue
            authorized.add(norm_rel)
        return authorized

    @staticmethod
    def _resolve_ast_call_name(func_node: ast.AST) -> str:
        """Flatten an ast.Call func expression into a dotted identifier if static."""
        parts: List[str] = []
        cur = func_node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            parts.reverse()
            return ".".join(parts)
        return ""

    @staticmethod
    def _extract_first_cmd_token(arg_node: ast.AST) -> str:
        """Extract leading command string from subprocess arg0 if statically literal."""
        if isinstance(arg_node, ast.Constant) and isinstance(arg_node.value, str):
            tokens = arg_node.value.strip().split()
            return tokens[0] if tokens else ""
        if isinstance(arg_node, (ast.List, ast.Tuple)) and arg_node.elts:
            first = arg_node.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return first.value.strip()
        return ""

    @staticmethod
    def _collect_python_import_aliases(
        tree: ast.AST,
    ) -> Tuple[Set[str], Set[str], Set[str]]:
        """Collect shutil module aliases, direct rmtree imports, and direct subprocess imports."""
        shutil_aliases: Set[str] = {"shutil"}
        rmtree_direct: Set[str] = set()
        subproc_direct: Set[str] = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "shutil" and alias.asname:
                        shutil_aliases.add(alias.asname)
            elif isinstance(node, ast.ImportFrom):
                if node.module == "shutil":
                    for alias in node.names:
                        if alias.name == "rmtree":
                            rmtree_direct.add(alias.asname or "rmtree")
                elif node.module == "subprocess":
                    for alias in node.names:
                        if alias.name in ("run", "Popen", "call", "check_call", "check_output"):
                            subproc_direct.add(alias.asname or alias.name)
        return shutil_aliases, rmtree_direct, subproc_direct

    @classmethod
    def scan_python_high_risk(
        cls, code_text: str, allow_part_fallback: bool = False
    ) -> List[str]:
        """Inspect Python AST for destructive filesystem or arbitrary shell primitives."""
        try:
            tree = ast.parse(code_text)
        except SyntaxError:
            if allow_part_fallback and cls.PY_FALLBACK_PART_RISK_RE.search(code_text):
                return ["contains high-risk shell or rmtree primitive in partial Python chunk"]
            return []

        shutil_aliases, rmtree_direct, subproc_direct = cls._collect_python_import_aliases(tree)
        reasons: List[str] = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            cname = cls._resolve_ast_call_name(node.func)
            if not cname:
                continue

            if cname in rmtree_direct or (
                "." in cname
                and cname.rsplit(".", 1)[1] == "rmtree"
                and cname.rsplit(".", 1)[0] in shutil_aliases
            ):
                reasons.append("calls shutil.rmtree()")
                continue

            if cname in cls.PY_SHELL_EXEC_CALLS:
                reasons.append(f"calls {cname}()")
                continue

            if cname in ("eval", "exec", "__import__"):
                reasons.append(f"calls builtin {cname}()")
                continue

            if cname in cls.SUBPROCESS_CALL_NAMES or cname in subproc_direct:
                for kw in node.keywords:
                    if kw.arg == "shell":
                        if not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                            reasons.append(f"calls {cname}() with shell!=False")
                if node.args:
                    cmd0 = cls._extract_first_cmd_token(node.args[0])
                    if cmd0:
                        leaf = Path(cmd0).name.lower()
                        if leaf in cls.HIGH_RISK_SUBPROCESS_BINS:
                            reasons.append(f"invokes '{leaf}' via {cname}()")

        return list(dict.fromkeys(reasons))

    @classmethod
    def scan_js_high_risk(cls, code_text: str) -> List[str]:
        """Scan comment-stripped JS/TS code for shell execution or recursive rmSync."""
        stripped = cls.JS_BLOCK_COMMENT_RE.sub(" ", code_text)
        stripped = cls.JS_LINE_COMMENT_RE.sub(" ", stripped)
        reasons: List[str] = []
        if cls.JS_CHILD_EXEC_RE.search(stripped):
            reasons.append("invokes child_process exec/execSync")
        if cls.JS_SPAWN_SHELL_RE.search(stripped):
            reasons.append("invokes spawn with shell: true")
        if cls.JS_RECURSIVE_RM_RE.search(stripped):
            reasons.append("invokes recursive filesystem deletion")
        if cls.JS_DYNAMIC_EVAL_RE.search(stripped):
            reasons.append("invokes dynamic eval / new Function")
        return reasons

    @classmethod
    def scan_shell_high_risk(cls, code_text: str) -> List[str]:
        """Scan shell scripts for sudo, recursive or forced rm, or disk formatting."""
        non_comment = "\n".join(
            ln for ln in code_text.splitlines() if not ln.lstrip().startswith("#")
        )
        if cls.SH_HIGH_RISK_RE.search(non_comment):
            return ["contains sudo, recursive rm, or disk-formatting command"]
        return []

    @classmethod
    def inspect_high_risk_operations(
        cls,
        paths: WorkspacePaths,
        blocks: Dict[str, Any],
        authorized_control_plane_files: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, str]]:
        """Return list of unauthorized control-plane or high-risk code findings across FILE/FILE_PART/PATCH."""
        auth_set = cls.normalize_authorized_control_plane_files(
            paths, authorized_control_plane_files
        )
        findings: List[Dict[str, str]] = []
        seen: Set[Tuple[str, str]] = set()

        def record(rel_str: str, why: str) -> None:
            key = (rel_str, why)
            if key not in seen:
                seen.add(key)
                findings.append({"rel_path": rel_str, "reason": why})

        candidates: List[Tuple[Path, str, bool]] = []
        for _raw_rel, target_p, valid_body in blocks.get("FILE", []) or []:
            candidates.append((target_p, valid_body, False))
        for _raw_rel, target_p, valid_body in blocks.get("RESOLVED_PATCH_FILES", []) or []:
            candidates.append((target_p, valid_body, False))
        for _raw_rel, target_p, _p_idx, _p_tot, chunk_body in blocks.get("FILE_PART", []) or []:
            candidates.append((target_p, chunk_body, True))

        for target_p, body_text, is_part in candidates:
            norm_rel = paths.format_rel(target_p)
            if cls.is_protected_control_plane_path(norm_rel) and norm_rel not in auth_set:
                record(norm_rel, "modifies protected control-plane file")

            ext = target_p.suffix.lower()
            if ext == ".py":
                for reason in cls.scan_python_high_risk(body_text, allow_part_fallback=is_part):
                    record(norm_rel, reason)
            elif ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"):
                for reason in cls.scan_js_high_risk(body_text):
                    record(norm_rel, reason)
            elif ext in (".sh", ".bash", ".zsh"):
                for reason in cls.scan_shell_high_risk(body_text):
                    record(norm_rel, reason)

        return findings

    @classmethod
    def check_base_hash_conflicts(
        cls,
        file_entries: List[Tuple[str, Path, str]],
        base_hashes: Dict[str, str],
    ) -> List[Dict[str, str]]:
        """Detect files modified externally since the chat bundle was uploaded."""
        conflicts: List[Dict[str, str]] = []
        if not base_hashes:
            return conflicts

        for rel_p, target_path, incoming_body in file_entries:
            norm_rel = rel_p.strip().lstrip("./")
            expected_sha = str(base_hashes.get(norm_rel) or "").strip().lower()
            if not expected_sha or not target_path.is_file():
                continue
            try:
                disk_text = target_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if disk_text == incoming_body:
                continue
            disk_sha = BridgeWorkspaceCatalog.compute_sha12_text(disk_text)
            if disk_sha != expected_sha[: 12]:
                conflicts.append(
                    {
                        "rel_path": norm_rel,
                        "expected_sha12": expected_sha[: 12],
                        "disk_sha12": disk_sha,
                    }
                )
        return conflicts

    @classmethod
    def _evaluate_compaction_evidence_gate(
        cls,
        paths: WorkspacePaths,
        broker: Any,
        eff_sess: Optional[str],
        file_entries: List[Tuple[str, Path, str]],
        raw_patches: List[Tuple[str, Path, str]],
        symbol_base_hashes: Optional[Dict[str, str]],
        is_verbose: bool,
        bridge_cls: Any,
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Return 409 COMPACTION_STALE_CONTEXT with staged slices when post-compaction reads are missing."""
        if not eff_sess or not (file_entries or raw_patches):
            return None
        comp_gate = broker.evaluate_pre_write_evidence_gate(
            session_id=eff_sess,
            file_entries=file_entries,
            patch_entries=raw_patches,
            symbol_base_hashes=symbol_base_hashes,
        )
        if comp_gate.get("allowed", True):
            return None
        missing = list(comp_gate.get("missing_slices") or [])
        read_fn = getattr(bridge_cls, "execute_read_files_request", None)
        _, read_resp = (
            read_fn(paths, raw_files=missing[: 12], verbose=is_verbose)
            if callable(read_fn)
            else BridgePackAndWorkspaceRoutes.execute_read_files_request(
                paths, raw_files=missing[: 12], verbose=is_verbose, bridge_cls=bridge_cls
            )
        )
        return 409, {
            "ok": False,
            "conflict": True,
            "error_code": "COMPACTION_STALE_CONTEXT",
            "missing_slices": missing,
            "recovery_pack": comp_gate.get("recovery_pack"),
            "staged_slices": read_resp.get("files") or [],
            "staged_reply": read_resp.get("formatted_reply") or "",
            "error": (
                "Post-compaction Pre-Write Evidence Gate blocked blind write on "
                f"{', '.join(missing)}. Re-read staged slices before retrying."
            ),
        }

    @classmethod
    def _evaluate_commuting_hash_conflicts(
        cls, paths: WorkspacePaths, broker: Any, eff_sess: Optional[str],
        file_entries: List[Tuple[str, Path, str]], raw_patches: List[Tuple[str, Path, str]],
        resolved_patch_files: Sequence[Tuple[str, Path, str]],
        base_hashes: Optional[Dict[str, str]], symbol_base_hashes: Optional[Dict[str, str]],
        bridge_cls: Any, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Return 409 Disk conflict with writer provenance on uncommuted collisions."""
        if not (base_hashes or symbol_base_hashes or eff_sess):
            return None
        from mxy.tasks.BridgePostApplyFinalizer import BridgePostApplyFinalizer

        store = SprintStateLedger(paths)
        led = store.resolve_active_ledger(
            sprint_id=sprint_id, session_id=eff_sess, chat_scope=chat_scope
        )
        eff_sid = sprint_id
        if not eff_sid and isinstance(led, dict) and led.get("status") not in store.TERMINAL_SPRINT_STATUSES:
            eff_sid = str(led.get("sprint_id") or "").strip() or None
        BridgePostApplyFinalizer.fast_forward_sprint_baselines(
            paths, sprint_id=eff_sid, session_id=eff_sess, chat_scope=chat_scope
        )

        attr_ledger = FileAttributionLedger(paths)
        target_rels = list(
            dict.fromkeys(
                [r for r, _, _ in file_entries]
                + [paths.format_rel(tp) for _, tp, _ in raw_patches]
            )
        )
        eff_base = base_hashes
        if base_hashes:
            ff_map, ff_rels = attr_ledger.fast_forward_digests(
                base_hashes,
                sprint_id=eff_sid,
                candidate_rels=target_rels,
                preserve_prefix_len=True,
            )
            eff_base = {k: str(v) for k, v in ff_map.items() if v is not None}
            if isinstance(base_hashes, dict) and ff_rels:
                for rel_k in ff_rels:
                    if rel_k in eff_base:
                        base_hashes[rel_k] = eff_base[rel_k]

        for rel_k in target_rels:
            ok_ff, _ = attr_ledger.can_fast_forward_digest(
                rel_k, active_sprint_id=eff_sid
            )
            if not ok_ff:
                continue
            if eff_sess:
                broker.record_reads(eff_sess, [rel_k], chat_scope=chat_scope)
            if isinstance(symbol_base_hashes, dict):
                prefix = f"{rel_k}#"
                sym_keys = [k for k in symbol_base_hashes if k == rel_k or k.startswith(prefix)]
                if sym_keys:
                    snap = broker.refresh_file_symbols(rel_k) or {}
                    live_syms = snap.get("symbols") or {}
                    for sk in sym_keys:
                        if sk == rel_k and snap.get("file_sha256"):
                            symbol_base_hashes[sk] = str(snap["file_sha256"])
                        elif sk.startswith(prefix) and sk[len(prefix):] in live_syms:
                            symbol_base_hashes[sk] = str(live_syms[sk[len(prefix):]])

        conflicts: List[Dict[str, Any]] = []
        if eff_base and file_entries:
            hash_fn = getattr(bridge_cls, "check_base_hash_conflicts", None) or cls.check_base_hash_conflicts
            conflicts.extend(hash_fn(file_entries, eff_base))

        non_noop_patches: List[Tuple[str, Path, str]] = []
        resolved_by_rel = {paths.format_rel(tp): body for _, tp, body in resolved_patch_files}
        for raw_r, tp, p_body in raw_patches:
            rel_k = paths.format_rel(tp)
            if tp.is_file() and rel_k in resolved_by_rel:
                if tp.read_text(encoding="utf-8", errors="replace") == resolved_by_rel[rel_k]:
                    continue
            non_noop_patches.append((raw_r, tp, p_body))

        if non_noop_patches and (eff_base or symbol_base_hashes):
            conflicts.extend(
                broker.check_write_conflicts(
                    session_id=eff_sess,
                    patch_entries=non_noop_patches,
                    base_hashes=eff_base,
                    symbol_base_hashes=symbol_base_hashes,
                )
            )
        if not conflicts:
            return None
        enriched = attr_ledger.enrich_conflicts(conflicts)
        names = ", ".join(dict.fromkeys(c["rel_path"] for c in enriched))
        prov_summary = "; ".join(
            dict.fromkeys(
                f"{c['rel_path']}: {c['writer_provenance']}" for c in enriched
            )
        )
        return 409, {
            "ok": False,
            "conflict": True,
            "conflicts": enriched,
            "writer_provenances": {
                c["rel_path"]: c["writer_provenance"] for c in enriched
            },
            "error": (
                f"Disk conflict on {names}: modified externally "
                f"since bundle upload [{prov_summary}]. "
                "Re-bundle or confirm force overwrite."
            ),
        }

    @classmethod
    def evaluate_ingest_write_gates(
        cls,
        paths: WorkspacePaths,
        blocks: Dict[str, Any],
        resolved_patch_files: Sequence[Tuple[str, Path, str]],
        eff_sess: Optional[str],
        base_hashes: Optional[Dict[str, str]],
        symbol_base_hashes: Optional[Dict[str, str]],
        force_overwrite: bool,
        allow_high_risk: bool,
        authorized_control_plane_files: Optional[Iterable[str]],
        is_verbose: bool,
        bridge_cls: Any = None,
        sprint_id: Optional[str] = None,
        chat_scope: Optional[str] = None,
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Evaluate generated-doc, compaction, commuting 409, and 422 gates."""
        _stripped, eff_resolved, gen_err = cls.guard_generated_doc_writes(
            blocks, resolved_patch_files
        )
        if gen_err is not None:
            return gen_err

        file_entries = [
            (paths.format_rel(tp), tp, body) for _, tp, body in (blocks.get("FILE") or [])
        ]
        raw_patches = list(blocks.get("PATCH") or [])

        if not force_overwrite:
            broker = BridgeSessionAndLeaseRoutes.get_session_broker(paths, bridge_cls=bridge_cls)
            comp_resp = cls._evaluate_compaction_evidence_gate(
                paths, broker, eff_sess, file_entries, raw_patches,
                symbol_base_hashes, is_verbose, bridge_cls,
            )
            if comp_resp is not None:
                return comp_resp
            hash_resp = cls._evaluate_commuting_hash_conflicts(
                paths, broker, eff_sess, file_entries, raw_patches,
                eff_resolved, base_hashes, symbol_base_hashes, bridge_cls,
                sprint_id=sprint_id, chat_scope=chat_scope,
            )
            if hash_resp is not None:
                return hash_resp

        if not allow_high_risk and (
            file_entries or blocks.get("FILE_PART") or eff_resolved
        ):
            risk_fn = getattr(bridge_cls, "inspect_high_risk_operations", None) or cls.inspect_high_risk_operations
            risk_findings = risk_fn(
                paths, blocks, authorized_control_plane_files=authorized_control_plane_files
            )
            if risk_findings:
                summary = "; ".join(f"{f['rel_path']} ({f['reason']})" for f in risk_findings[: 3])
                hint = cls.format_high_risk_hint(risk_findings)
                hint_suffix = f" {hint}" if hint else ""
                payload: Dict[str, Any] = {
                    "ok": False,
                    "high_risk_blocked": True,
                    "findings": risk_findings,
                    "error": (
                        f"Security gate paused apply: {summary}.{hint_suffix} Review code above "
                        "and click 'Confirm Privileged Apply' if intentional."
                    ),
                }
                if hint:
                    payload["hint"] = hint
                return 422, payload
        return None
