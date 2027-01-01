"""Zero-CWD workspace path resolver, @bundle shorthand expander, and [FILE:...] sandbox."""

import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_COMMON_LIB_PYTHON = Path(__file__).resolve().parents[5] / "core" / "lib" / "python"
if _COMMON_LIB_PYTHON.is_dir() and str(_COMMON_LIB_PYTHON) not in sys.path:
    sys.path.insert(0, str(_COMMON_LIB_PYTHON))

from mxy.core import workspace  # BaseWorkspacePaths  # noqa: E402


class WorkspacePaths:
    """Resolves engine state dirs (tasks/data, mail/data, config/) and domain data dirs."""

    FORMAL_PROJECT_DIRS = ("bin", "data", "docs", "lib", "tests")
    KNOWN_PROJECTS = (
        "agent", "audio", "canary", "chatx", "config", "core",
        "finance", "food", "hays", "hcip", "learn", "mail",
        "media", "node", "qs", "tasks", "trawler",
    )
    FORBIDDEN_PARTS = {".git", "__pycache__", ".venv", "venv", "env", "node_modules"}
    MANIFEST_FILENAME = "project_state.json"
    WORKSPACE_INVENTORY_FILENAME = "WORKSPACE_INVENTORY.md"
    ROOT_ALLOWED_FILES = (
        "AGENTS.md", "project_state.json", "Makefile", ".Makefile.inherit",
        ".gitignore", "WORKSPACE_CLI.md", "WORKSPACE_INTERFACE.md",
        "WORKSPACE_INVENTORY.md",
    )
    STATE_FILENAME = ".sync_todos_state.json"
    PARTIAL_DIRNAME = ".partial_files"
    PACKS_DIRNAME = ".packs"
    QUARANTINE_DIRNAME = ".quarantine"
    QUARANTINE_PREV_DIRNAME = ".quarantine.prev"
    TEST_RUNS_DIRNAME = ".test_runs"
    LAST_TEST_OUTPUT_FILENAME = "last_test_output.txt"
    LAST_TEST_RUN_FILENAME = "last_test_run.json"
    PENDING_SPRINT_LAUNCH_FILENAME = "pending_sprint_launch.json"
    LAST_SPRINT_ACTIONS_FILENAME = "LAST_SPRINT_ACTIONS.md"
    DELTA_INT_RE = re.compile(r"\[D([0-9]{1,5})\]")
    ATTACH_SHORTHAND_RE = re.compile(
        r"^@(bundle_all|bundle|data):([A-Za-z0-9_-]+)$",
        re.IGNORECASE,
    )
    SAFE_PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")

    EXACT_LEGACY_REMAPS = {
        "hcip/data/meta_operations_manual.md": "AGENTS.md",
        "hcip/bin/sync_todos.py": "tasks/bin/sync_todos.py",
        "hcip/bin/hcip_todo_svg.py": "tasks/lib/python/mxy/tasks/hcip_todo_svg.py",
        "hcip/data/build_deck.py": "hcip/bin/build_deck.py",
        "hcip/data/split_md_for_gemini.py": "hcip/bin/split_md_for_gemini.py",
        "hcip/data/vendors/dispatch_rfqs.py": "mail/bin/dispatch_rfqs.py",
        "hcip/data/vendors/HISTORY": "mail/docs/CHANGELOG.md",
        "hcip/data/mail/argon_output.json": "hcip/data/mail/draft_output.json",
        "hcip/data/vendors/argon_output.json": "hcip/data/mail/draft_output.json",
        "mail/data/draft_output.json": "hcip/data/mail/draft_output.json",
        "hcip/data/hcip_todo_dashboard.html": "hcip/data/tasks/hcip_todo_dashboard.html",
        "hcip/data/hcip_todos.ics": "hcip/data/tasks/hcip_todos.ics",
    }

    LEGACY_TODO_RE = re.compile(
        r"^hcip/data/(hcip_(?:todo|playbook)_v[0-9]+\.md)$", re.IGNORECASE
    )
    VERSIONED_SIM_MODULE_RE = re.compile(
        r"^(?:hcip_sim/data|hcip/data/sim)/(sim_(?:manifest|styles|data|kernel|cad|viz|ui|main))_v[0-9]+(\.(?:md|css|js|html))$",
        re.IGNORECASE,
    )

    def __init__(
        self,
        projects_root: Optional[Path] = None,
        domain_project: str = "hcip",
        explicit_data_dir: Optional[str] = None,
        scope_id: Optional[str] = None,
    ) -> None:
        """Initialize workspace roots anchored via __file__ unless overridden."""
        default_root = Path(__file__).resolve().parents[5]
        self.projects_root: Path = (
            Path(projects_root).expanduser().resolve() if projects_root else default_root
        )
        self.domain_project: str = domain_project
        self.scope_id: Optional[str] = self.sanitize_scope_id(scope_id) if scope_id else None

        self.config_root: Path = self.projects_root / "config"
        self.todo_project_root: Path = self.projects_root / "tasks"
        self.todo_engine_data_dir: Path = self.todo_project_root / "data"
        self.rfq_project_root: Path = self.projects_root / "mail"
        self.rfq_engine_data_dir: Path = self.projects_root / "mail" / "data"

        if explicit_data_dir:
            base = Path(explicit_data_dir).expanduser().resolve()
            if base.name == "todo" and base.parent.name == "data":
                self.domain_data_dir = base.parent
                self.domain_todo_dir = base
            else:
                self.domain_data_dir = base
                self.domain_todo_dir = base / "tasks"
        else:
            self.domain_data_dir = (self.projects_root / domain_project / "data").resolve()
            self.domain_todo_dir = self.domain_data_dir / "tasks"

        self.domain_rfq_dir: Path = self.domain_data_dir / "mail"

    @classmethod
    def sanitize_scope_id(cls, raw_scope: Optional[str]) -> Optional[str]:
        """Normalize a session or tab scope_id into a safe shard directory name."""
        raw = str(raw_scope or "").strip()
        if not raw or raw == ".":
            return None
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")
        if not cleaned:
            return None
        reserved = {
            "files", "latest", "manifest.json", "channels.json", "errors.txt",
            "raw_capture.txt", "assembled_receipts.json", "patch_blocks",
            "json_blocks", "attach_blocks", "sprint_blocks", "sprint_update_blocks",
        }
        if cleaned.lower() in reserved:
            cleaned = f"scope_{cleaned}"
        return cleaned[:80]

    @classmethod
    def resolve_test_scope_id(
        cls,
        chat_scope: Optional[str] = None,
        session_id: Optional[str] = None,
        tab_id: Optional[Any] = None,
    ) -> Optional[str]:
        """Derive normalized test shard scope_id from chat_scope, session_id, or tab_id."""
        tab_tok = (
            f"tab_{str(tab_id).strip()}"
            if tab_id is not None and not isinstance(tab_id, bool) and str(tab_id).strip()
            else None
        )
        return (
            cls.sanitize_scope_id(chat_scope)
            or cls.sanitize_scope_id(session_id)
            or cls.sanitize_scope_id(tab_tok)
        )

    def with_scope(self, scope_id: Optional[str]) -> "WorkspacePaths":
        """Return a WorkspacePaths view bound to the normalized session scope_id."""
        norm_scope = self.sanitize_scope_id(scope_id)
        if norm_scope == self.scope_id:
            return self
        return WorkspacePaths(
            projects_root=self.projects_root,
            domain_project=self.domain_project,
            explicit_data_dir=str(self.domain_data_dir),
            scope_id=norm_scope,
        )

    @classmethod
    def discover_formal_projects(cls, projects_root: Path) -> List[str]:
        """Return sorted child project names containing {bin, data, docs, lib, tests}."""
        root = Path(projects_root).expanduser().resolve()
        if not root.is_dir():
            return []
        discovered: List[str] = []
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            if child.is_symlink() or not child.is_dir() or child.name.startswith((".", "_")):
                continue
            if all((child / req).is_dir() for req in cls.FORMAL_PROJECT_DIRS):
                discovered.append(child.name)
        return discovered

    def ensure_dirs(self) -> None:
        """Create engine and domain data directories if missing."""
        dirs = (
            self.todo_engine_data_dir, self.rfq_engine_data_dir,
            self.domain_data_dir, self.domain_todo_dir, self.domain_rfq_dir,
        )
        for folder in dirs:
            folder.mkdir(parents=True, exist_ok=True)

    @property
    def workspace_inventory_path(self) -> Path:
        """Return unified workspace inventory path at PROJECTS_ROOT/WORKSPACE_INVENTORY.md."""
        return self.projects_root / self.WORKSPACE_INVENTORY_FILENAME

    @property
    def probe_allowlist_path(self) -> Path:
        """Return editable JSON allowlist path at config/probe/allowlist.json."""
        return self.config_root / "probe" / "allowlist.json"

    @property
    def prompts_dir(self) -> Path:
        """Return canonical shared prompt Markdown directory at config/prompts/."""
        return self.config_root / "prompts"

    @property
    def partial_files_root_dir(self) -> Path:
        """Return root multi-turn partial file directory at tasks/data/.partial_files/."""
        return self.todo_engine_data_dir / self.PARTIAL_DIRNAME

    @property
    def partial_files_dir(self) -> Path:
        """Return active (optionally session-sharded) partial file staging directory."""
        if self.scope_id:
            return self.partial_files_root_dir / self.scope_id
        return self.partial_files_root_dir

    @property
    def packs_dir(self) -> Path:
        """Return transient multi-file [ATTACH] pack directory in tasks/data/.packs/."""
        return self.todo_engine_data_dir / self.PACKS_DIRNAME

    @property
    def quarantine_root_dir(self) -> Path:
        """Return root quarantine directory at tasks/data/.quarantine/."""
        return self.todo_engine_data_dir / self.QUARANTINE_DIRNAME

    @property
    def quarantine_dir(self) -> Path:
        """Return active (optionally session-sharded) quarantine directory."""
        if self.scope_id:
            return self.quarantine_root_dir / self.scope_id
        return self.quarantine_root_dir

    @property
    def quarantine_prev_root_dir(self) -> Path:
        """Return root rotated previous quarantine directory at tasks/data/.quarantine.prev/."""
        return self.todo_engine_data_dir / self.QUARANTINE_PREV_DIRNAME

    @property
    def quarantine_prev_dir(self) -> Path:
        """Return rotated previous quarantine directory matching active scope_id."""
        if self.scope_id:
            return self.quarantine_prev_root_dir / self.scope_id
        return self.quarantine_prev_root_dir

    @property
    def quarantine_files_dir(self) -> Path:
        """Return full-subpath unpacked file tree at tasks/data/.quarantine/files/."""
        return self.quarantine_dir / "files"

    @property
    def quarantine_channels_path(self) -> Path:
        """Return quarantined companion channels JSON at tasks/data/.quarantine/channels.json."""
        return self.quarantine_dir / "channels.json"

    @property
    def quarantine_errors_path(self) -> Path:
        """Return Emacs-clickable error summary at tasks/data/.quarantine/ERRORS.txt."""
        return self.quarantine_dir / "ERRORS.txt"

    @property
    def quarantine_raw_capture_path(self) -> Path:
        """Return verbatim failed capture archive at tasks/data/.quarantine/raw_capture.txt."""
        return self.quarantine_dir / "raw_capture.txt"

    @property
    def sync_state_path(self) -> Path:
        """Return primary ingestion hash state file path in tasks/data/."""
        return self.todo_engine_data_dir / self.STATE_FILENAME

    def scoped_test_runs_dir(self, scope_id: Optional[str] = None) -> Path:
        """Return sharded tasks/data/.test_runs/scope_id dir or tasks/data when unscoped."""
        eff = self.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        if eff:
            return self.todo_engine_data_dir / self.TEST_RUNS_DIRNAME / eff
        return self.todo_engine_data_dir

    @property
    def last_test_output_path(self) -> Path:
        """Return ANSI-stripped latest unit-test output log path (sharded when scoped)."""
        return self.scoped_test_runs_dir() / self.LAST_TEST_OUTPUT_FILENAME

    @property
    def last_test_run_path(self) -> Path:
        """Return latest unit-test run metadata JSON path (sharded when scoped)."""
        return self.scoped_test_runs_dir() / self.LAST_TEST_RUN_FILENAME

    @property
    def pending_sprint_launch_path(self) -> Path:
        """Return transient CLI --sprint launch queue file in tasks/data/."""
        return self.todo_engine_data_dir / self.PENDING_SPRINT_LAUNCH_FILENAME

    @property
    def last_sprint_actions_path(self) -> Path:
        """Return persisted post-sprint manual action checklist path in tasks/data/."""
        return self.todo_engine_data_dir / self.LAST_SPRINT_ACTIONS_FILENAME

    @property
    def sprints_dir(self) -> Path:
        """Return server-authoritative sprint ledger directory in tasks/data/sprints/."""
        return self.todo_engine_data_dir / "sprints"

    @property
    def active_sprint_path(self) -> Path:
        """Return active session-to-sprint index JSON path in tasks/data/active_sprint.json."""
        return self.todo_engine_data_dir / "active_sprint.json"

    @property
    def issues_dir(self) -> Path:
        """Return black-box diagnostic issue bundle archive directory in tasks/data/issues/."""
        return self.todo_engine_data_dir / "issues"

    @property
    def latest_issue_bundle_path(self) -> Path:
        """Return latest black-box issue bundle path in tasks/data/issues/LATEST_ISSUE.txt."""
        return self.issues_dir / "LATEST_ISSUE.txt"

    @property
    def ui_snapshots_dir(self) -> Path:
        """Return sanitized UI anomaly snapshot directory in tasks/data/ui_snapshots/."""
        return self.todo_engine_data_dir / "ui_snapshots"

    @property
    def symbol_index_path(self) -> Path:
        """Return persisted per-symbol SHA-256 sidecar path at tasks/data/symbol_index.json."""
        return self.todo_engine_data_dir / "symbol_index.json"

    @property
    def quarantine_latest_pointer_path(self) -> Path:
        """Return LATEST pointer path inside tasks/data/.quarantine/LATEST."""
        return self.quarantine_root_dir / "LATEST"

    @property
    def partial_latest_pointer_path(self) -> Path:
        """Return LATEST pointer path inside tasks/data/.partial_files/LATEST."""
        return self.partial_files_root_dir / "LATEST"

    def scoped_partial_files_dir(self, scope_id: Optional[str] = None) -> Path:
        """Return session-sharded .partial_files/scope_id dir or root when unscoped."""
        eff = self.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        return (self.partial_files_root_dir / eff) if eff else self.partial_files_root_dir

    def scoped_quarantine_dir(self, scope_id: Optional[str] = None) -> Path:
        """Return session-sharded .quarantine/scope_id dir or root when unscoped."""
        eff = self.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        return (self.quarantine_root_dir / eff) if eff else self.quarantine_root_dir

    @staticmethod
    def _is_populated_quarantine_tree(cand_dir: Path) -> bool:
        """Return True if cand_dir holds active quarantine manifest, raw capture, or files."""
        if not cand_dir.is_dir():
            return False
        return (
            (cand_dir / "manifest.json").is_file()
            or (cand_dir / "raw_capture.txt").is_file()
            or (cand_dir / "files").is_dir()
        )

    def _write_scope_pointer(self, root_dir: Path, ptr_path: Path, scope_id: Optional[str]) -> None:
        """Atomically record the active shard name (or '.' for root) inside ptr_path."""
        root_dir.mkdir(parents=True, exist_ok=True)
        norm = self.sanitize_scope_id(scope_id) or "."
        tmp_p = root_dir / ".LATEST.tmp"
        tmp_p.write_text(f"{norm}\n", encoding="utf-8")
        tmp_p.replace(ptr_path)

    def _find_newest_matching_shard(
        self, root_dir: Path, predicate: Callable[[Path], bool]
    ) -> Optional[str]:
        """Return newest valid child shard directory name in root_dir satisfying predicate."""
        shards: List[Tuple[int, str]] = []
        for child in root_dir.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                if self.sanitize_scope_id(child.name) == child.name and predicate(child):
                    shards.append((child.stat().st_mtime_ns, child.name))
        shards.sort(reverse=True)
        return shards[0][1] if shards else None

    def write_latest_quarantine_scope(self, scope_id: Optional[str]) -> None:
        """Atomically record the latest active quarantine shard ('.' for root) in LATEST."""
        self._write_scope_pointer(
            self.quarantine_root_dir, self.quarantine_latest_pointer_path, scope_id
        )

    def resolve_latest_quarantine_scope(self) -> Optional[str]:
        """Return active shard scope_id from LATEST (None when root or none active)."""
        root_q = self.quarantine_root_dir
        if not root_q.is_dir():
            return None
        ptr = self.quarantine_latest_pointer_path
        if ptr.is_file():
            raw = ptr.read_text(encoding="utf-8", errors="replace").strip()
            if raw == "." and self._is_populated_quarantine_tree(root_q):
                return None
            cand_scope = self.sanitize_scope_id(raw)
            if cand_scope and self._is_populated_quarantine_tree(root_q / cand_scope):
                return cand_scope
        if self._is_populated_quarantine_tree(root_q):
            return None
        return self._find_newest_matching_shard(root_q, self._is_populated_quarantine_tree)

    def refresh_latest_quarantine_pointer(self) -> Optional[str]:
        """Reconcile LATEST after promoting a shard and remove empty .quarantine root."""
        root_q = self.quarantine_root_dir
        if not root_q.is_dir():
            return None
        newest = self._find_newest_matching_shard(root_q, self._is_populated_quarantine_tree)
        if newest:
            self.write_latest_quarantine_scope(newest)
            return newest
        if self._is_populated_quarantine_tree(root_q):
            self.write_latest_quarantine_scope(".")
            return None
        self.quarantine_latest_pointer_path.unlink(missing_ok=True)
        if not any(root_q.iterdir()):
            root_q.rmdir()
        return None

    def has_active_quarantine(self, scope_id: Optional[str] = None) -> bool:
        """Return True if the specified scope (or any scope via LATEST) has quarantine data."""
        eff = self.sanitize_scope_id(scope_id) if scope_id is not None else self.scope_id
        if eff:
            return self._is_populated_quarantine_tree(self.quarantine_root_dir / eff)
        root_q = self.quarantine_root_dir
        if self._is_populated_quarantine_tree(root_q):
            return True
        return self.resolve_latest_quarantine_scope() is not None

    def write_latest_partial_scope(self, scope_id: Optional[str]) -> None:
        """Atomically record the latest partial-staging shard ('.' for root) in LATEST."""
        self._write_scope_pointer(
            self.partial_files_root_dir, self.partial_latest_pointer_path, scope_id
        )

    def resolve_latest_partial_scope(self) -> Optional[str]:
        """Return active partial-files shard scope_id from LATEST when pending .part.json exist."""
        root_p = self.partial_files_root_dir
        if not root_p.is_dir():
            return None
        has_parts = lambda d: d.is_dir() and any(d.glob("*.part.json"))
        ptr = self.partial_latest_pointer_path
        if ptr.is_file():
            raw = ptr.read_text(encoding="utf-8", errors="replace").strip()
            if raw == "." and has_parts(root_p):
                return None
            cand = self.sanitize_scope_id(raw)
            if cand and has_parts(root_p / cand):
                return cand
        if has_parts(root_p):
            return None
        return self._find_newest_matching_shard(root_p, has_parts)

    def resolve_latest_issue_bundle(self) -> Optional[Path]:
        """Return LATEST_ISSUE.txt if present, else newest issue_*.txt in tasks/data/issues/."""
        if self.latest_issue_bundle_path.is_file():
            return self.latest_issue_bundle_path
        if not self.issues_dir.is_dir():
            return None
        cands = [p for p in self.issues_dir.glob("issue_*.txt") if p.is_file() and not p.is_symlink()]
        if not cands:
            return None
        cands.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        return cands[0]

    @property
    def legacy_sync_state_paths(self) -> List[Path]:
        """Return fallback pre-migration sync state paths for seamless state carry-over."""
        return [
            self.domain_todo_dir / self.STATE_FILENAME,
            self.domain_data_dir / self.STATE_FILENAME,
        ]

    def find_manifest_path(self) -> Optional[Path]:
        """Locate project_state.json at PROJECTS_ROOT."""
        cand = self.projects_root / self.MANIFEST_FILENAME
        return cand if cand.exists() else None

    def detect_active_version(self) -> int:
        """Detect highest integer version N across domain_*vN*.md files."""
        versions: List[int] = []
        for folder in (self.domain_data_dir, self.domain_todo_dir):
            if not folder.is_dir():
                continue
            for p in folder.glob("*_v*.md"):
                if p.name.endswith((".done", ".bak", ".quarantined")):
                    continue
                m = re.search(r"_v([0-9]+)(?:_|\.)", p.name, re.IGNORECASE)
                if m:
                    versions.append(int(m.group(1)))
        return max(versions) if versions else 10

    def detect_highest_delta_id(
        self, active_ver: Optional[int] = None, default_prior_d: int = 205
    ) -> int:
        """Return highest [D###] watermark across master, llm, and addendum specs."""
        if not self.domain_data_dir.is_dir():
            return default_prior_d
        ver_cap = active_ver if active_ver is not None else self.detect_active_version()
        pref = self.domain_project
        max_d = default_prior_d
        patterns = (f"{pref}_master_v*.md", f"{pref}_llm_v*.md", f"{pref}_*addendum*.md")

        for pat in patterns:
            for p in self.domain_data_dir.glob(pat):
                if not p.is_file() or p.name.endswith((".done", ".bak", ".tmp", ".quarantined")):
                    continue
                m_ver = re.search(r"_v([0-9]+)(?:_|\.)", p.name, re.IGNORECASE)
                if m_ver and int(m_ver.group(1)) > ver_cap:
                    continue
                try:
                    raw = p.read_text(encoding="utf-8-sig", errors="replace")
                except OSError:
                    continue
                for m_d in self.DELTA_INT_RE.finditer(raw):
                    val = int(m_d.group(1))
                    if val > max_d:
                        max_d = val
        return max_d

    def find_prior_playbook(self, active_ver: int) -> Optional[Path]:
        """Locate highest existing domain_playbook_vK.md with K below active_ver."""
        if not self.domain_todo_dir.is_dir():
            return None
        pref = self.domain_project
        cands: List[Tuple[int, float, Path]] = []
        for p in self.domain_todo_dir.glob(f"{pref}_playbook*.md"):
            if not p.is_file() or p.name.endswith((".done", ".bak", ".tmp", ".quarantined")):
                continue
            m = re.search(r"_v([0-9]+)(?:_|\.)", p.name, re.IGNORECASE)
            v_num = int(m.group(1)) if m else 0
            if 0 < v_num < active_ver and p.stat().st_size > 0:
                cands.append((v_num, p.stat().st_mtime, p))
        if not cands:
            return None
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return cands[0][2]

    def resolve_targets(
        self,
        todo_override: Optional[str] = None,
        rem_override: Optional[str] = None,
        add_override: Optional[str] = None,
        json_override: Optional[str] = None,
    ) -> Dict[str, Path]:
        """Resolve target files for TODO, REM, ADD, and JSON locked to active domain project."""
        ver = self.detect_active_version()
        pref = self.domain_project

        def pick_for_active_ver(
            search_dir: Path, glob_pat: str, default_name: str, override: Optional[str]
        ) -> Path:
            if override:
                return Path(override).expanduser().resolve()
            canonical = search_dir / default_name
            if canonical.exists():
                return canonical
            matches: List[Tuple[int, float, Path]] = []
            if search_dir.is_dir():
                for p in search_dir.glob(glob_pat):
                    if p.name.endswith((".done", ".bak", ".tmp", ".quarantined")):
                        continue
                    m = re.search(r"_v([0-9]+)(?:_|\.)", p.name, re.IGNORECASE)
                    v_num = int(m.group(1)) if m else 0
                    if v_num >= ver:
                        matches.append((v_num, p.stat().st_mtime, p))
            if matches:
                matches.sort(key=lambda x: (x[0], x[1]), reverse=True)
                return matches[0][2]
            return canonical

        json_target = (
            Path(json_override).expanduser().resolve()
            if json_override
            else self.domain_rfq_dir / "draft_output.json"
        )
        return {
            "TODO": pick_for_active_ver(self.domain_todo_dir, f"{pref}_todo*.md", f"{pref}_todo_v{ver}.md", todo_override),
            "REM": pick_for_active_ver(self.domain_todo_dir, f"{pref}_playbook*.md", f"{pref}_playbook_v{ver}.md", rem_override),
            "ADD": pick_for_active_ver(self.domain_data_dir, f"{pref}_*addendum*.md", f"{pref}_master_v{ver}_addendum.md", add_override),
            "JSON": json_target,
        }

    def expand_attach_shorthands(
        self, raw_token: str
    ) -> Tuple[Optional[List[str]], Optional[str], Optional[str]]:
        """Expand @bundle, @bundle_all, @data, @issue:latest, or @chat:id into path list."""
        token = str(raw_token or "").strip().strip("'").strip('"')
        if not token:
            return None, None, "Empty file token in [ATTACH] files list."
        if not token.startswith("@"):
            return [token], None, None

        if token.lower() == "@issue:latest":
            found_issue = self.resolve_latest_issue_bundle()
            if found_issue is None:
                return None, None, "No recorded issue bundle found in tasks/data/issues/ for @issue:latest."
            return [self.format_rel(found_issue)], None, None

        if token.lower().startswith("@chat:"):
            from mxy.tasks.GeminiChatArchiveService import GeminiChatArchiveService

            rels, c_err = GeminiChatArchiveService(self).expand_shorthand_rels(token)
            if c_err is not None or not rels:
                return None, None, c_err or f"Invalid @chat shorthand: {raw_token!r}"
            return rels, None, None

        m = self.ATTACH_SHORTHAND_RE.match(token)
        if not m:
            return (
                None, None,
                f"Invalid [ATTACH] shorthand {raw_token!r}; expected @bundle:proj, @bundle_all:proj, @data:proj, @issue:latest, or @chat:id.",
            )

        kind, proj = m.group(1).lower(), m.group(2).strip()
        proj_dir = (self.projects_root / proj).resolve()
        try:
            proj_dir.relative_to(self.projects_root)
        except ValueError:
            return None, None, f"Invalid project '{proj}' in [ATTACH] shorthand {raw_token!r}."
        if not proj_dir.is_dir():
            return None, None, f"Unknown project '{proj}' in [ATTACH] shorthand {raw_token!r}."

        suffix_map = {
            "bundle": f"{proj}/{proj}_bundle.txt",
            "bundle_all": f"{proj}/{proj}_bundle_all.txt",
            "data": f"{proj}/{proj}_data.txt",
        }
        return [suffix_map[kind]], proj, None

    def expand_attach_shorthand(
        self, raw_token: str
    ) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """Expand @bundle:proj, @bundle_all:proj, @data:proj, @issue:latest, or @chat:id."""
        rels, proj, err = self.expand_attach_shorthands(raw_token)
        if err is not None or not rels:
            return None, None, err
        return rels[0], proj, None

    @classmethod
    def sanitize_pack_filename(
        cls, raw_name: Optional[str], default_name: str = "attach_pack.txt"
    ) -> Tuple[Optional[str], Optional[str]]:
        """Validate and normalize a leaf pack filename for tasks/data/.packs/."""
        clean = str(raw_name or "").strip() or default_name
        if "/" in clean or "\\" in clean or ".." in clean or "\x00" in clean:
            return None, f"Invalid pack_name {raw_name!r}: path separators and '..' are forbidden."
        if not cls.SAFE_PACK_NAME_RE.match(clean):
            return None, f"Invalid pack_name {raw_name!r}: must match [A-Za-z0-9_.-]+."
        if "." not in clean or not clean.lower().endswith((".txt", ".md")):
            clean = f"{clean}.txt"
        return clean, None

    def remap_legacy_rel_path(self, rel_clean: str) -> Tuple[str, bool]:
        """Remap deprecated pre-migration and versioned sim_*_v[N] relative paths."""
        was_remapped = False
        mapped = rel_clean
        if mapped in self.EXACT_LEGACY_REMAPS:
            return self.EXACT_LEGACY_REMAPS[mapped], True
        if mapped.startswith("hcip_sim/data/"):
            mapped = f"hcip/data/sim/{mapped[len('hcip_sim/data/'):]}"
            was_remapped = True
        m_sim = self.VERSIONED_SIM_MODULE_RE.match(mapped)
        if m_sim:
            return f"hcip/data/sim/{m_sim.group(1).lower()}{m_sim.group(2).lower()}", True
        if was_remapped:
            return mapped, True
        if mapped.startswith("hcip/data/vendors/"):
            return f"hcip/data/mail/{mapped[len('hcip/data/vendors/'):]}", True
        if mapped.startswith("hcip/data/docs/"):
            return f"hcip/data/contracts/{mapped[len('hcip/data/docs/'):]}", True
        m_todo = self.LEGACY_TODO_RE.match(mapped)
        if m_todo:
            return f"hcip/data/tasks/{m_todo.group(1)}", True
        return mapped, False

    def _resolve_root_mode_b_files(self) -> Tuple[str, ...]:
        """Return union of ROOT_ALLOWED_FILES and rootModeBFiles policy."""
        allowed = list(self.ROOT_ALLOWED_FILES)
        try:
            for name in workspace.BaseWorkspacePaths.rootModeBFiles(self.projects_root):
                if name not in allowed:
                    allowed.append(name)
        except (OSError, ValueError):
            pass
        return tuple(allowed)

    def resolve_safe_file_target(self, raw_rel_path: str) -> Tuple[Optional[Path], Optional[str]]:
        """Validate and resolve [FILE:rel/path] inside root, overlay, or metaxy/bin."""
        rel_clean = re.sub(r"^(?:\./\s*)+", "", raw_rel_path.strip().strip("'").strip('"')).strip()
        if not rel_clean:
            return None, "Empty path in [FILE:...] tag."
        if "\x00" in rel_clean or rel_clean.startswith(("/", "~")):
            return None, f"Absolute or home-relative paths are forbidden in [FILE:{raw_rel_path}]."
        if "\\" in rel_clean:
            return None, f"Backslashes are forbidden in [FILE:{raw_rel_path}]; use forward slashes."
        if rel_clean.startswith("../"):
            return None, f"Parent traversal ('../') is forbidden in [FILE:{raw_rel_path}]."
        rel_clean, _ = self.remap_legacy_rel_path(rel_clean)
        if rel_clean not in self._resolve_root_mode_b_files():
            if "/" not in rel_clean:
                return None, f"Missing project directory prefix in [FILE:{raw_rel_path}]."
            first_seg = rel_clean.split("/", 1)[0]
            if first_seg not in self.KNOWN_PROJECTS and not (self.projects_root / first_seg).is_dir():
                try:
                    reg = {d for r in workspace.RepoManifest(projects_root=self.projects_root).listRepos() for d in (r.get("dir"), r.get("target_dir"), *(r.get("bundled_dirs") or ()), *(r.get("target_bundled_dirs") or ()))}
                except (OSError, ValueError):
                    reg = set()
                if first_seg not in reg:
                    return None, f"Unknown top-level project '{first_seg}' in [FILE:{raw_rel_path}]."
        if rel_clean.startswith("metaxy/bin/") and (m_link := self.projects_root / "metaxy").is_symlink():
            cand, allow_root = (self.projects_root / rel_clean).resolve(), (m_link / "bin").resolve()
            ov_err = None if cand.is_relative_to(allow_root) else f"Target path escapes projects root ({self.projects_root}): [FILE:{raw_rel_path}]"
        else:
            cand, allow_root, ov_err = workspace.LocalOverlayResolver.resolveAllowedTarget(self.projects_root, rel_clean)
        if ov_err is not None or cand is None or allow_root is None:
            return None, ov_err or f"Target path escapes projects root ({self.projects_root}): [FILE:{raw_rel_path}]"
        if not (rel_parts := cand.relative_to(allow_root).parts):
            return None, f"Target path points to projects root directory: [FILE:{raw_rel_path}]"
        if (bad := next((p for p in rel_parts if p in self.FORBIDDEN_PARTS), None)):
            return None, f"Forbidden directory segment '{bad}' in [FILE:{raw_rel_path}]."
        if cand.name.lower().endswith((".done", ".bak", ".quarantined")):
            return None, f"Refusing to target .done, .bak, or .quarantined file in [FILE:{raw_rel_path}]."
        if cand.exists() and cand.is_dir():
            return None, f"Target path is an existing directory, not a file: [FILE:{raw_rel_path}]."
        return cand, None

    def format_rel(self, path: Path) -> str:
        """Format path relative to projects_root, local overlay, or metaxy/bin."""
        if (rel := workspace.LocalOverlayResolver.formatRel(self.projects_root, path)) is not None:
            return rel
        res, m_link = path.resolve(), self.projects_root / "metaxy"
        if m_link.is_symlink() and res != (mb := (m_link / "bin").resolve()) and res.is_relative_to(mb):
            return f"metaxy/bin/{res.relative_to(mb).as_posix()}"
        return str(path)
