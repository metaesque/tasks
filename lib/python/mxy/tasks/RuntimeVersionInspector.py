"""Reads on-disk HodoBridgeHandler, todo, and GemX manifest versions."""

import ast
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence


class RuntimeVersionInspector:
    """Inspects live on-disk bridge, todo, and GemX versions for GET /status."""

    BRIDGE_REL_PATH = "tasks/lib/python/mxy/tasks/HodoBridgeHandler.py"
    TODO_MANIFEST_REL_PATH = "tasks/project.json"
    GEMX_MANIFEST_REL_PATH = "chatx/manifest.json"
    SAFE_PROJ_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
    BRIDGE_VERSION_RE = re.compile(
        r'^\s*BRIDGE_VERSION\s*(?::[^=\n]+)?=\s*[\'"]([^\'"]+)[\'"]',
        re.MULTILINE,
    )

    def __init__(self, projects_root: Path) -> None:
        """Bind resolved workspace projects_root directory."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()

    @staticmethod
    def _collect_ast_version_values(stmts: Sequence[ast.stmt]) -> List[str]:
        """Return ordered non-empty string values assigned to BRIDGE_VERSION in stmts."""
        values: List[str] = []
        for stmt in stmts:
            if isinstance(stmt, ast.Assign):
                is_match = any(
                    isinstance(t, ast.Name) and t.id == "BRIDGE_VERSION" for t in stmt.targets
                )
                if is_match and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    val = stmt.value.value.strip()
                    if val:
                        values.append(val)
            elif (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id == "BRIDGE_VERSION"
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            ):
                val = stmt.value.value.strip()
                if val:
                    values.append(val)
        return values

    @classmethod
    def extract_bridge_version_from_source(cls, source_text: str) -> Optional[str]:
        """Extract the effective HodoBridgeHandler.BRIDGE_VERSION string from Python source."""
        if not source_text:
            return None
        try:
            tree = ast.parse(source_text)
            class_vals: List[str] = []
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and node.name == "HodoBridgeHandler":
                    class_vals.extend(cls._collect_ast_version_values(node.body))
            if class_vals:
                return class_vals[-1]
            mod_vals = cls._collect_ast_version_values(tree.body)
            if mod_vals:
                return mod_vals[-1]
        except SyntaxError:
            pass

        matches = [m.strip() for m in cls.BRIDGE_VERSION_RE.findall(source_text) if m.strip()]
        return matches[-1] if matches else None

    def read_disk_bridge_version(self) -> Optional[str]:
        """Read the current on-disk BRIDGE_VERSION from HodoBridgeHandler.py."""
        bridge_path = self.projects_root / self.BRIDGE_REL_PATH
        if not bridge_path.is_file():
            return None
        try:
            raw = bridge_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return self.extract_bridge_version_from_source(raw)

    def read_disk_project_version(self, project: str) -> Optional[str]:
        """Read the current on-disk version string from <project>/project.json."""
        clean = str(project or "").strip()
        if not self.SAFE_PROJ_RE.match(clean):
            return None
        manifest_path = self.projects_root / clean / "project.json"
        if not manifest_path.is_file():
            return None
        try:
            parsed = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        ver = parsed.get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None

    def read_disk_gemx_version(self) -> Optional[str]:
        """Read the current on-disk GemX version string from gemx/manifest.json."""
        manifest_path = self.projects_root / self.GEMX_MANIFEST_REL_PATH
        if not manifest_path.is_file():
            return None
        try:
            parsed = json.loads(manifest_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return None
        if not isinstance(parsed, dict):
            return None
        ver = parsed.get("version")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
        return None

    def inspect_versions(self, running_bridge_version: str) -> Dict[str, Optional[str]]:
        """Return running bridge version alongside live todo, bridge, and GemX disk versions."""
        clean_running = str(running_bridge_version or "").strip() or None
        return {
            "running_bridge_version": clean_running,
            "disk_bridge_version": self.read_disk_bridge_version(),
            "disk_todo_version": self.read_disk_project_version("tasks"),
            "disk_gemx_version": self.read_disk_gemx_version(),
        }
