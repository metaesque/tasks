"""Parser and command resolver for WORKSPACE_CLI.md wrappers and Make targets."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

_BACKTICK = chr(96)
_WRAPPER_RE = re.compile(r"^- \*\*([A-Za-z0-9_.-]+):\*\*\s*(.+)$")
_ROOT_MAKE_RE = re.compile(r"^- \*\*make\s+([A-Za-z0-9_.-]+)\*\*\s*$")
_SHARED_MAKE_RE = re.compile(r"make -C PROJECT \{([^}]+)\}")
_PROJECT_HDR_RE = re.compile(r"^## Project:\s+([A-Za-z0-9_.-]+)\b")
_PROJ_MAKE_RE = re.compile(r"^- \*\*Project Make Targets:\*\*\s*(.+)$")
_SCRIPT_HDR_RE = re.compile(r"^###\s+([A-Za-z0-9_./-]+\.(?:py|js|mjs|sh))\s*$")
_META_RE = re.compile(r"^- \*\*(Summary|Invoke|Subcommands|Flags):\*\*\s*(.+)$")
_SUBCMD_RE = re.compile(
    r"^([A-Za-z0-9_.-]+)=([A-Za-z0-9_./-]+)(?:\s+\(prepends:\s*([^)]+)\))?$"
)
_EXPLICIT_MAKE_RE = re.compile(
    r"\bmake(?:\s+-C\s+([A-Za-z0-9_.-]+))?\s+([A-Za-z0-9_.-]+)\b"
)
_SCRIPT_MENTION_RE = re.compile(
    r"\b([A-Za-z0-9_.-]+\.(?:py|js|mjs|sh))(?:\s+([a-z0-9_.-]+|--[a-z0-9_.-]+))?"
)
_GENERIC_TARGETS = frozenset({
    "help", "test", "tests", "build", "index", "bundle", "bundle-dl",
    "bundle-tests", "scan", "clean", "clean-temp", "status", "serve",
    "check", "verify", "open", "list", "web", "stage", "publish",
})
_WRAPPER_PRIORITY = (
    "sprint", "qs", "mm", "rfq", "hcip", "audiox", "hays75",
    "metafin", "wmc", "chelax", "metamedia",
)


class WorkspaceCliIndex:
    """Indexes WORKSPACE_CLI.md wrappers, scripts, and Make targets."""

    def __init__(
        self,
        wrappers: Mapping[str, Dict[str, Any]],
        root_make: Sequence[str],
        shared_make: Sequence[str],
        project_make: Mapping[str, List[str]],
        scripts: Mapping[str, Dict[str, Any]],
        source_path: Optional[Path] = None,
    ) -> None:
        """Store parsed wrapper, Make target, and script index tables."""
        self.wrappers: Dict[str, Dict[str, Any]] = dict(wrappers)
        self.root_make: List[str] = list(root_make)
        self.shared_make: List[str] = list(shared_make)
        self.project_make: Dict[str, List[str]] = {
            k: list(v) for k, v in project_make.items()
        }
        self.scripts: Dict[str, Dict[str, Any]] = dict(scripts)
        self.source_path: Optional[Path] = source_path
        self._script_to_wrapper = self._buildScriptToWrapper()
        self._basename_to_scripts = self._buildBasenameMap()

    @classmethod
    def fromText(
        cls, text: str, source_path: Optional[Path] = None
    ) -> "WorkspaceCliIndex":
        """Parse WORKSPACE_CLI.md Markdown text into a WorkspaceCliIndex."""
        wrappers: Dict[str, Dict[str, Any]] = {}
        root_make: List[str] = []
        shared_make: List[str] = []
        project_make: Dict[str, List[str]] = {}
        scripts: Dict[str, Dict[str, Any]] = {}
        section = ""
        cur_proj = ""
        cur_script = ""

        for raw_line in str(text or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("## 1."):
                section, cur_proj, cur_script = "wrappers", "", ""
                continue
            if line.startswith("## 2."):
                section, cur_proj, cur_script = "make", "", ""
                continue
            m_proj = _PROJECT_HDR_RE.match(line)
            if m_proj:
                section, cur_proj, cur_script = "project", m_proj.group(1), ""
                project_make.setdefault(cur_proj, [])
                continue
            if section == "wrappers":
                cls._parseWrapperLine(line, wrappers)
            elif section == "make":
                cls._parseRootMakeLine(line, root_make, shared_make)
            elif section == "project":
                cur_script = cls._parseProjectLine(
                    line, cur_proj, cur_script, project_make, scripts
                )

        return cls(
            wrappers=wrappers,
            root_make=root_make,
            shared_make=shared_make,
            project_make=project_make,
            scripts=scripts,
            source_path=source_path,
        )

    @classmethod
    def fromRoot(cls, projects_root: Path | str) -> "WorkspaceCliIndex":
        """Load WORKSPACE_CLI.md from projects_root or return an empty index."""
        cli_path = Path(projects_root).expanduser().resolve() / "WORKSPACE_CLI.md"
        if not cli_path.is_file():
            return cls({}, [], [], {}, {}, source_path=cli_path)
        return cls.fromText(cli_path.read_text("utf-8"), source_path=cli_path)

    @classmethod
    def cleanCommand(cls, raw: str) -> str:
        """Normalize whitespace and strip backticks and shell prompts."""
        text = str(raw or "").replace(_BACKTICK, "").strip()
        text = re.sub(r"^\$\s+", "", text)
        return re.sub(r"\s+", " ", text).strip()

    def preferredInvocation(self, script_rel: str) -> Optional[str]:
        """Return preferred wrapper command or Invoke string for script_rel."""
        norm = str(script_rel or "").strip().lstrip("./")
        if not norm:
            return None
        if norm in self._script_to_wrapper:
            return self._script_to_wrapper[norm]
        entry = self.scripts.get(norm)
        if isinstance(entry, dict) and entry.get("invoke"):
            return self.cleanCommand(str(entry["invoke"]))
        return None

    def projectTargets(self, project: str) -> List[str]:
        """Return declared project-specific Make targets for project."""
        return list(self.project_make.get(str(project or "").strip(), []))

    def scriptEntry(self, script_rel: str) -> Optional[Dict[str, Any]]:
        """Return indexed script metadata for script_rel, or None."""
        norm = str(script_rel or "").strip().lstrip("./")
        entry = self.scripts.get(norm)
        return dict(entry) if isinstance(entry, dict) else None

    def matchCommands(
        self,
        target_projects: Sequence[str] = (),
        expected_files: Sequence[str] = (),
        changelog_text: str = "",
        manual_actions: Sequence[Mapping[str, Any]] = (),
        max_commands: int = 8,
    ) -> List[str]:
        """Resolve exact deduplicated CLI and Make commands for a sprint."""
        cap = max(1, int(max_commands))
        projects = [str(p).strip() for p in target_projects if str(p).strip()]
        seen: set[str] = set()
        results: List[str] = []

        def _add(cmd: Optional[str]) -> None:
            clean = self.cleanCommand(cmd or "")
            if not clean or clean in seen or len(results) >= cap:
                return
            seen.add(clean)
            results.append(clean)

        for cmd in self._extractManualCommands(manual_actions):
            _add(cmd)
        for cmd in self._extractTextMakeCommands(changelog_text, projects, expected_files):
            _add(cmd)
        for cmd in self._extractExpectedFileCommands(expected_files):
            _add(cmd)
        for cmd in self._extractTextScriptCommands(changelog_text, projects):
            _add(cmd)
        return results

    @classmethod
    def _parseWrapperLine(
        cls, line: str, wrappers: Dict[str, Dict[str, Any]]
    ) -> None:
        """Parse one Section 1 installed wrapper bullet into wrappers."""
        m = _WRAPPER_RE.match(line)
        if not m:
            return
        name = m.group(1).strip()
        rest = m.group(2).strip()
        entry: Dict[str, Any] = {"default": None, "subcommands": {}}
        for part in [p.strip() for p in rest.split("|") if p.strip()]:
            if part.startswith("default:"):
                entry["default"] = part[len("default:"):].strip()
            elif part.startswith("subcommands:"):
                raw_subs = part[len("subcommands:"):].strip()
                for item in [s.strip() for s in raw_subs.split(",") if s.strip()]:
                    ms = _SUBCMD_RE.match(item)
                    if ms:
                        entry["subcommands"][ms.group(1)] = {
                            "script": ms.group(2).strip(),
                            "prepends": (ms.group(3) or "").strip(),
                        }
        wrappers[name] = entry

    @classmethod
    def _parseRootMakeLine(
        cls, line: str, root_make: List[str], shared_make: List[str]
    ) -> None:
        """Parse one Section 2 root or shared Make target bullet."""
        m_root = _ROOT_MAKE_RE.match(line)
        if m_root:
            target = m_root.group(1).strip()
            if target and target not in root_make:
                root_make.append(target)
            return
        m_shared = _SHARED_MAKE_RE.search(line)
        if m_shared:
            for item in m_shared.group(1).split(","):
                target = item.strip()
                if target and target not in shared_make:
                    shared_make.append(target)

    @classmethod
    def _parseProjectLine(
        cls,
        line: str,
        cur_proj: str,
        cur_script: str,
        project_make: Dict[str, List[str]],
        scripts: Dict[str, Dict[str, Any]],
    ) -> str:
        """Parse project Make targets or bin script metadata lines."""
        m_make = _PROJ_MAKE_RE.match(line)
        if m_make and cur_proj:
            targets = [
                t.strip() for t in m_make.group(1).split(",") if t.strip()
            ]
            project_make[cur_proj] = targets
            return cur_script
        m_script = _SCRIPT_HDR_RE.match(line)
        if m_script:
            rel = m_script.group(1).strip()
            scripts[rel] = {
                "project": cur_proj,
                "summary": "",
                "invoke": "",
                "subcommands": [],
                "flags": [],
            }
            return rel
        m_meta = _META_RE.match(line)
        if m_meta and cur_script and cur_script in scripts:
            key = m_meta.group(1).lower()
            val = cls.cleanCommand(m_meta.group(2))
            if key in {"subcommands", "flags"}:
                scripts[cur_script][key] = [
                    x.strip() for x in val.split(",") if x.strip()
                ]
            else:
                scripts[cur_script][key] = val
        return cur_script

    def _buildScriptToWrapper(self) -> Dict[str, str]:
        """Build reverse map from script rel_path to highest-priority wrapper."""
        ranked: Dict[str, Tuple[int, str]] = {}
        prio_map = {name: i for i, name in enumerate(_WRAPPER_PRIORITY)}
        for wname, meta in self.wrappers.items():
            base_rank = prio_map.get(wname, len(_WRAPPER_PRIORITY)) * 10
            default_script = meta.get("default")
            if default_script:
                self._considerWrapper(ranked, default_script, base_rank, wname)
            for sub, smeta in (meta.get("subcommands") or {}).items():
                script = str(smeta.get("script") or "").strip()
                if not script:
                    continue
                prep = str(smeta.get("prepends") or "").strip()
                rank = base_rank + (3 if prep else 1)
                self._considerWrapper(ranked, script, rank, f"{wname} {sub}")
        return {script: pair[1] for script, pair in ranked.items()}

    @staticmethod
    def _considerWrapper(
        ranked: Dict[str, Tuple[int, str]], script: str, rank: int, cmd: str
    ) -> None:
        """Keep the lowest-rank (shortest tie-break) wrapper command for script."""
        cur = ranked.get(script)
        if cur is None or (rank, len(cmd), cmd) < (cur[0], len(cur[1]), cur[1]):
            ranked[script] = (rank, cmd)

    def _buildBasenameMap(self) -> Dict[str, List[str]]:
        """Map script basenames (e.g. chatx_sprint.py) to workspace rel_paths."""
        by_name: Dict[str, List[str]] = {}
        for rel in sorted(self.scripts.keys()):
            name = Path(rel).name
            by_name.setdefault(name, []).append(rel)
        return by_name

    def _extractManualCommands(
        self, manual_actions: Sequence[Mapping[str, Any]]
    ) -> List[str]:
        """Extract cleaned runnable command strings from ledger manual_actions."""
        cmds: List[str] = []
        for item in manual_actions or ():
            if not isinstance(item, Mapping):
                continue
            raw = self.cleanCommand(str(item.get("command") or ""))
            if not raw:
                continue
            for part in raw.split("&&"):
                cleaned = self.cleanCommand(part)
                if cleaned:
                    cmds.append(cleaned)
        return cmds

    def _extractTextMakeCommands(
        self,
        changelog_text: str,
        projects: Sequence[str],
        expected_files: Sequence[str],
    ) -> List[str]:
        """Match explicit make invocations and touched project Makefile targets."""
        text = self.cleanCommand(changelog_text)
        cmds: List[str] = []
        if text:
            for m in _EXPLICIT_MAKE_RE.finditer(text):
                proj, target = m.group(1), m.group(2)
                if proj:
                    if self._isKnownProjectTarget(proj, target):
                        cmds.append(f"make -C {proj} {target}")
                elif target in self.root_make:
                    cmds.append(f"make {target}")

        makefile_projs = {
            f.split("/", 1)[0]
            for f in expected_files
            if str(f).endswith("/Makefile")
        }
        scan_projs = list(dict.fromkeys(list(projects) + sorted(makefile_projs)))
        for proj in scan_projs:
            for target in self.project_make.get(proj, []):
                if "%" in target or target in _GENERIC_TARGETS:
                    continue
                if text and re.search(rf"(?<![A-Za-z0-9_-]){re.escape(target)}(?![A-Za-z0-9_-])", text):
                    cmds.append(f"make -C {proj} {target}")
        return cmds

    def _isKnownProjectTarget(self, project: str, target: str) -> bool:
        """Return True when target is declared for project or shared Make."""
        if target in self.shared_make:
            return True
        for declared in self.project_make.get(project, []):
            if declared == target:
                return True
            if "%*" in declared:
                prefix = declared.split("%*", 1)[0]
                if prefix and target.startswith(prefix):
                    return True
        return False

    def _extractExpectedFileCommands(
        self, expected_files: Sequence[str]
    ) -> List[str]:
        """Resolve CLI commands for bin scripts touched in expected_files."""
        cmds: List[str] = []
        for raw_path in expected_files or ():
            rel = str(raw_path or "").strip().lstrip("./")
            if "/bin/" not in rel:
                continue
            inv = self.preferredInvocation(rel)
            if inv:
                cmds.append(inv)
        return cmds

    def _extractTextScriptCommands(
        self, changelog_text: str, projects: Sequence[str]
    ) -> List[str]:
        """Resolve CLI commands for indexed script names mentioned in text."""
        text = self.cleanCommand(changelog_text)
        if not text:
            return []
        cmds: List[str] = []
        proj_set = set(projects)
        for m in _SCRIPT_MENTION_RE.finditer(text):
            base = m.group(1)
            arg = (m.group(2) or "").strip().rstrip(".,;:)]")
            candidates = self._basename_to_scripts.get(base, [])
            if not candidates:
                continue
            chosen = candidates[0]
            if proj_set:
                for rel in candidates:
                    if rel.split("/", 1)[0] in proj_set:
                        chosen = rel
                        break
            inv = self.preferredInvocation(chosen)
            if not inv:
                continue
            if arg and self._isKnownArg(chosen, arg):
                cmds.append(f"{inv} {arg}")
            else:
                cmds.append(inv)
        return cmds

    def _isKnownArg(self, script_rel: str, arg: str) -> bool:
        """Return True when arg matches a documented subcommand or flag."""
        entry = self.scripts.get(script_rel) or {}
        if arg in (entry.get("subcommands") or []):
            return True
        for raw_flag in entry.get("flags") or []:
            tok = raw_flag.split()[0]
            if tok == arg:
                return True
        return False
