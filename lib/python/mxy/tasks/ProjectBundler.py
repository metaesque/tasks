"""Packs a MetaClaw project's docs, manifests/Makefile, ext, bin, lib, tests, and curated data."""

import datetime
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from mxy.tasks.InterfaceGenerator import InterfaceGenerator


class ProjectBundler:
    """Builds <proj>/<proj>_bundle.txt, <proj>_bundle_all.txt, and curated <proj>_data.txt."""

    BUNDLE_SUFFIX = "_bundle.txt"
    BUNDLE_ALL_SUFFIX = "_bundle_all.txt"
    DATA_BUNDLE_SUFFIX = "_data.txt"
    PACK_SUFFIX = "_pack.txt"
    MAX_DATA_FILE_BYTES = 512 * 1024

    APP_PASSWORD_SECRET_RE = re.compile(
        r"(GMAIL_APP_PASSWORD\s*=\s*['\"]?)"
        r"(?!x{4}(?:\s+x{4}){3}\b)([a-z]{4}(?:\s+[a-z]{4}){3})(['\"]?)",
        re.IGNORECASE,
    )
    VER_FILE_RE = re.compile(
        r"^(?P<stem>.+)_v(?P<ver>\d+)(?P<suffix>(?:_[a-zA-Z0-9_]+)?\.[a-zA-Z0-9]+)$"
    )
    GENERATED_HTML_ICS_RE = re.compile(
        r"(?:_(?:webapp|deck|pr|site)_v\d+\.html|_todo_dashboard\.html|_todos\.ics)$",
        re.IGNORECASE,
    )

    TEXT_EXTS = {
        ".py",
        ".js",
        ".mjs",
        ".cjs",
        ".json",
        ".md",
        ".txt",
        ".html",
        ".css",
        ".sh",
        ".toml",
    }
    DATA_TEXT_EXTS = {
        ".json",
        ".md",
        ".txt",
        ".css",
        ".js",
        ".html",
        ".dot",
        ".csv",
        ".yml",
        ".yaml",
        ".toml",
        ".sql",
        ".sh",
    }
    ROOT_CONFIG_FILES = (
        "Makefile",
        "manifest.json",
        "package.json",
        "pyproject.toml",
        "requirements.txt",
    )
    EXTENSIONLESS_NAMES = {"makefile", "dockerfile"}
    SKIP_DIRS = {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        "data",
        ".archive",
        ".partial_files",
        "_uid_attachments",
        "out_rfqs",
        "vendor_threads",
    }
    DATA_SKIP_DIRS = {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".archive",
        "_legacy_archive",
        "archive",
        ".partial_files",
        "_uid_attachments",
        "out_rfqs",
        "vendor_threads",
        "prompts",
        "meetings",
        "chunks",
    }
    DATA_SKIP_FILENAMES = {
        "last_test_output.txt",
        "last_test_run.json",
        "rfq_uid_cache.json",
        "rfq_dispatch_state.json",
        "draft_output.json",
        "pending_draft_prompt.md",
        "gcal_credentials.json",
        "gcal_token.json",
        "meta_operations_manual.md",
    }

    def __init__(self, projects_root: Path) -> None:
        """Anchor bundler at PROJECTS_ROOT."""
        self.projects_root: Path = Path(projects_root).expanduser().resolve()
        self.indexer = InterfaceGenerator(self.projects_root)

    def _resolve_contained_path(
        self, candidate: Path, container: Optional[Path] = None
    ) -> Optional[Path]:
        """Resolve candidate only when contained inside projects_root and container."""
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError):
            return None
        if not resolved.is_relative_to(self.projects_root):
            return None
        if container is not None and not resolved.is_relative_to(container):
            return None
        return resolved

    def _walk_contained_files(
        self,
        root_dir: Path,
        container: Path,
        skip_dirs: Set[str],
        skip_dot_dirs: bool = False,
        prune_deep_audiox: bool = False,
        allow_internal_file_symlinks: bool = False,
    ) -> List[Path]:
        """Walk root_dir without descending into directory symlinks or escaping roots."""
        if root_dir.is_symlink():
            return []
        resolved_start = self._resolve_contained_path(root_dir, container)
        if resolved_start is None or not resolved_start.is_dir():
            return []
        results: List[Path] = []
        for dirpath, dirnames, filenames in os.walk(
            resolved_start, topdown=True, followlinks=False
        ):
            base = Path(dirpath)
            rel_dir = base.relative_to(resolved_start).parts
            if prune_deep_audiox and rel_dir and rel_dir[0] == "audio":
                dirnames[:] = []
            else:
                kept_dirs: List[str] = []
                for d_name in sorted(dirnames):
                    if d_name in skip_dirs or (skip_dot_dirs and d_name.startswith(".")):
                        continue
                    sub_dir = base / d_name
                    if sub_dir.is_symlink():
                        continue
                    if self._resolve_contained_path(sub_dir, container) is None:
                        continue
                    kept_dirs.append(d_name)
                dirnames[:] = kept_dirs
            for f_name in sorted(filenames):
                f_path = base / f_name
                if f_path.is_symlink() and not allow_internal_file_symlinks:
                    continue
                resolved_f = self._resolve_contained_path(f_path, container)
                if resolved_f is not None and resolved_f.is_file():
                    results.append(resolved_f)
        return results

    def _is_bundlable_file(self, path: Path, proj_root: Path) -> bool:
        proj_resolved = self._resolve_contained_path(proj_root, self.projects_root)
        if proj_resolved is None:
            return False
        resolved = self._resolve_contained_path(path, proj_resolved)
        if resolved is None or not resolved.is_file():
            return False
        rel_parts = resolved.relative_to(proj_resolved).parts
        if any(part in self.SKIP_DIRS for part in rel_parts[: -1]):
            return False
        low = resolved.name.lower()
        if low.endswith(
            (
                ".bak",
                ".tmp",
                ".done",
                self.BUNDLE_SUFFIX,
                self.BUNDLE_ALL_SUFFIX,
                self.DATA_BUNDLE_SUFFIX,
                self.PACK_SUFFIX,
            )
        ):
            return False
        if low in self.EXTENSIONLESS_NAMES:
            return True
        return resolved.suffix.lower() in self.TEXT_EXTS

    @classmethod
    def _superseded_filenames_in_dir(cls, files: List[Path]) -> Set[str]:
        """Return filenames superseded by a higher _v<N> sibling in the same directory."""
        families: Dict[Tuple[str, str], List[Tuple[int, str]]] = {}
        by_name: Dict[str, float] = {}
        for f in files:
            try:
                by_name[f.name] = f.stat().st_mtime
            except OSError:
                by_name[f.name] = 0.0
            m = cls.VER_FILE_RE.match(f.name)
            if m:
                key = (m.group("stem"), m.group("suffix"))
                families.setdefault(key, []).append((int(m.group("ver")), f.name))

        superseded: Set[str] = set()
        for (stem, suffix), entries in families.items():
            max_ver = max(v for v, _ in entries)
            for ver, fname in entries:
                if ver < max_ver:
                    superseded.add(fname)
            unversioned = f"{stem}{suffix}"
            if unversioned in by_name:
                superseded.add(unversioned)
        return superseded

    def collect_project_data_files(self, project_name: str) -> List[Path]:
        """Collect curated, non-superseded text/JSON files inside <project>/data/."""
        raw_proj = self.projects_root / project_name
        proj_root = self._resolve_contained_path(raw_proj, self.projects_root)
        if raw_proj.is_symlink() or proj_root is None or not proj_root.is_dir():
            return []
        raw_data = proj_root / "data"
        data_root = self._resolve_contained_path(raw_data, proj_root)
        if raw_data.is_symlink() or data_root is None or not data_root.is_dir():
            return []

        walked = self._walk_contained_files(
            raw_data,
            data_root,
            skip_dirs=self.DATA_SKIP_DIRS,
            skip_dot_dirs=True,
            prune_deep_audiox=True,
            allow_internal_file_symlinks=False,
        )
        candidates_by_dir: Dict[Path, List[Path]] = {}
        for cand in walked:
            rel_parts = cand.relative_to(data_root).parts
            if any(p.startswith(".") or p in self.DATA_SKIP_DIRS for p in rel_parts[: -1]):
                continue
            if rel_parts and rel_parts[0] == "audio" and len(rel_parts) > 2:
                continue

            fname = cand.name
            low = fname.lower()
            if fname.startswith(".") or low in self.DATA_SKIP_FILENAMES:
                continue
            if low.endswith(
                (
                    ".bak",
                    ".tmp",
                    ".done",
                    ".prev.json",
                    self.BUNDLE_SUFFIX,
                    self.BUNDLE_ALL_SUFFIX,
                    self.DATA_BUNDLE_SUFFIX,
                    self.PACK_SUFFIX,
                )
            ):
                continue
            if self.GENERATED_HTML_ICS_RE.search(low):
                continue
            if cand.suffix.lower() not in self.DATA_TEXT_EXTS:
                continue
            try:
                if cand.stat().st_size > self.MAX_DATA_FILE_BYTES:
                    continue
            except OSError:
                continue

            candidates_by_dir.setdefault(cand.parent, []).append(cand)

        collected: List[Path] = []
        for dir_p in sorted(candidates_by_dir.keys(), key=lambda p: p.as_posix()):
            dir_files = sorted(candidates_by_dir[dir_p], key=lambda p: p.name)
            superseded = self._superseded_filenames_in_dir(dir_files)
            for fp in dir_files:
                if fp.name not in superseded:
                    collected.append(fp)
        return collected

    @classmethod
    def redact_bundle_secrets(cls, content: str, rel_label: str) -> str:
        """Redact exposed GMAIL_APP_PASSWORD values before emitting upload bundles."""
        if not cls.APP_PASSWORD_SECRET_RE.search(content):
            return content
        print(
            f"  [SECURITY WARN] Redacted GMAIL_APP_PASSWORD literal while bundling {rel_label}!",
            file=sys.stderr,
        )
        return cls.APP_PASSWORD_SECRET_RE.sub(r"\1<REDACTED_APP_PASSWORD>\3", content)

    def collect_project_files(self, project_name: str, include_tests: bool = False) -> List[Path]:
        """Collect deterministic ordered list of source, manifest, ext, doc, and optional test files."""
        raw_proj = self.projects_root / project_name
        proj_root = self._resolve_contained_path(raw_proj, self.projects_root)
        if raw_proj.is_symlink() or proj_root is None or not proj_root.is_dir():
            return []
        collected: List[Path] = []
        seen: Set[Path] = set()

        def add_all(paths: List[Path]) -> None:
            for p in paths:
                rp = self._resolve_contained_path(p, proj_root)
                if rp is not None and rp not in seen and self._is_bundlable_file(rp, proj_root):
                    seen.add(rp)
                    collected.append(rp)

        docs_dir = proj_root / "docs"
        if docs_dir.is_dir() and not docs_dir.is_symlink():
            iface = docs_dir / "INTERFACE.md"
            if iface.exists():
                add_all([iface])
            add_all(sorted(docs_dir.glob("*.md")))

        for root_cfg in self.ROOT_CONFIG_FILES:
            rc = proj_root / root_cfg
            if not rc.is_symlink() and rc.is_file():
                add_all([rc])

        for sub in ("ext", "bin", "lib"):
            s_dir = proj_root / sub
            if s_dir.is_dir() and not s_dir.is_symlink():
                add_all(
                    self._walk_contained_files(
                        s_dir,
                        proj_root,
                        skip_dirs=self.SKIP_DIRS,
                        allow_internal_file_symlinks=True,
                    )
                )

        if not (proj_root / "lib").is_dir() and not (proj_root / "ext").is_dir():
            add_all([p for p in sorted(proj_root.glob("*")) if not p.is_dir()])

        tests_dir = proj_root / "tests"
        if include_tests and tests_dir.is_dir() and not tests_dir.is_symlink():
            add_all(
                self._walk_contained_files(
                    tests_dir,
                    proj_root,
                    skip_dirs=self.SKIP_DIRS,
                    allow_internal_file_symlinks=True,
                )
            )

        return collected

    def _write_formatted_bundle(
        self,
        bundle_title: str,
        files: List[Path],
        bundle_path: Path,
        extra_header_lines: Optional[List[str]] = None,
        copy_to_downloads: bool = False,
        downloads_dir: Optional[Path] = None,
    ) -> Path:
        """Render and atomically write a # METACLAW bundle with 12-char SHA-256 manifest."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        manifest_rows: List[str] = []
        body_sections: List[str] = []
        total_bytes = 0
        total_lines = 0

        entries: List[Tuple[str, str, int, int, str]] = []
        for f_path in files:
            rel = f_path.relative_to(self.projects_root).as_posix()
            raw_content = f_path.read_text(encoding="utf-8", errors="replace")
            content = self.redact_bundle_secrets(raw_content, rel)
            if content and not content.endswith("\n"):
                content += "\n"
            f_bytes = len(content.encode("utf-8"))
            f_lines = content.count("\n")
            f_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
            total_bytes += f_bytes
            total_lines += f_lines
            entries.append((rel, content, f_lines, f_bytes, f_sha))

        sep_len = 88
        while any((("=" * sep_len) + "\nFILE: ") in item[1] for item in entries):
            sep_len += 4
        sep = "=" * sep_len

        for rel, content, f_lines, f_bytes, f_sha in entries:
            manifest_rows.append(
                f"  - {rel:<56} | {f_lines:>5} lines | {f_bytes:>8,} B | sha256:{f_sha}"
            )
            body_sections.append(
                f"{sep}\nFILE: {rel} ({f_lines} lines, {f_bytes:,} bytes)\n{sep}\n{content.rstrip()}\n"
            )

        header = [
            f"# {bundle_title}",
            f"# Generated : {stamp}",
            f"# Files     : {len(files)} ({total_lines:,} lines, {total_bytes:,} bytes)",
            *(extra_header_lines or []),
            "# Manifest  :",
            *manifest_rows,
            "",
        ]

        full_bundle = "\n".join(header) + "\n" + "\n".join(body_sections)
        tmp_b = bundle_path.with_suffix(".txt.tmp")
        tmp_b.write_text(full_bundle, encoding="utf-8")
        tmp_b.replace(bundle_path)

        if copy_to_downloads:
            dl = (downloads_dir or (Path.home() / "Downloads")).expanduser().resolve()
            if dl.is_dir():
                shutil.copy2(bundle_path, dl / bundle_path.name)

        return bundle_path

    def bundle_project(
        self,
        project_name: str,
        include_tests: bool = False,
        copy_to_downloads: bool = False,
        downloads_dir: Optional[Path] = None,
        output_filename: Optional[str] = None,
        refresh_interface: bool = True,
    ) -> Path:
        """Write <project>/<project>_bundle.txt (or _bundle_all.txt) and prune legacy data/ copies."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")

        if refresh_interface:
            self.indexer.generate_project_interface(project_name)

        files = self.collect_project_files(project_name, include_tests=include_tests)

        default_name = (
            f"{project_name}{self.BUNDLE_ALL_SUFFIX}"
            if include_tests
            else f"{project_name}{self.BUNDLE_SUFFIX}"
        )
        target_name = output_filename or default_name
        bundle_path = proj_root / target_name

        legacy_data_bundle = proj_root / "data" / target_name
        if legacy_data_bundle.is_file():
            legacy_data_bundle.unlink(missing_ok=True)

        return self._write_formatted_bundle(
            bundle_title=f"METACLAW SINGLE-FILE PROJECT BUNDLE: {project_name}",
            files=files,
            bundle_path=bundle_path,
            extra_header_lines=[f"# Tests Incl: {include_tests}"],
            copy_to_downloads=copy_to_downloads,
            downloads_dir=downloads_dir,
        )

    def bundle_project_data(
        self,
        project_name: str,
        copy_to_downloads: bool = False,
        downloads_dir: Optional[Path] = None,
        output_filename: Optional[str] = None,
    ) -> Optional[Path]:
        """Write curated <project>/<project>_data.txt if active data files exist, else None."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")

        target_name = output_filename or f"{project_name}{self.DATA_BUNDLE_SUFFIX}"
        bundle_path = proj_root / target_name
        data_files = self.collect_project_data_files(project_name)
        if not data_files:
            if bundle_path.is_file():
                bundle_path.unlink(missing_ok=True)
            return None

        return self._write_formatted_bundle(
            bundle_title=f"METACLAW SINGLE-FILE PROJECT DATA BUNDLE: {project_name}",
            files=data_files,
            bundle_path=bundle_path,
            extra_header_lines=["# Scope     : Curated active <project>/data configs & specs"],
            copy_to_downloads=copy_to_downloads,
            downloads_dir=downloads_dir,
        )

    def bundle_project_pair(
        self,
        project_name: str,
        copy_to_downloads: bool = False,
        downloads_dir: Optional[Path] = None,
    ) -> Tuple[Path, Path]:
        """Regenerate INTERFACE.md once and emit (<proj>_bundle.txt, <proj>_bundle_all.txt)."""
        proj_root = (self.projects_root / project_name).resolve()
        if not proj_root.is_dir():
            raise FileNotFoundError(f"Project directory not found: {proj_root}")

        self.indexer.generate_project_interface(project_name)
        slim_path = self.bundle_project(
            project_name,
            include_tests=False,
            copy_to_downloads=copy_to_downloads,
            downloads_dir=downloads_dir,
            refresh_interface=False,
        )
        all_path = self.bundle_project(
            project_name,
            include_tests=True,
            copy_to_downloads=copy_to_downloads,
            downloads_dir=downloads_dir,
            refresh_interface=False,
        )
        return slim_path, all_path
