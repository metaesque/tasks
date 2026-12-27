"""Canonical MIME-type normalizer for UTF-8 text and binary bridge attachments."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Dict, Optional, Set


class AttachmentMime:
    """Classifies workspace attachments into text/plain or canonical binary MIMEs."""

    TEXT_PLAIN_MIME = "text/plain"
    OCTET_STREAM_MIME = "application/octet-stream"
    SAMPLE_BYTES = 4096

    BINARY_EXTENSIONS: Set[str] = {
        ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
        ".xlsx", ".xls", ".docx", ".doc", ".pptx", ".ppt",
        ".m4a", ".mp3", ".aac", ".wav", ".ogg", ".opus", ".flac",
        ".mp4", ".mov", ".webm",
        ".zip", ".gz", ".tgz", ".tar", ".7z",
        ".woff", ".woff2", ".ttf", ".otf",
    }

    BINARY_MIME_MAP: Dict[str, str] = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".ico": "image/x-icon",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".ppt": "application/vnd.ms-powerpoint",
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".aac": "audio/aac",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".opus": "audio/opus",
        ".flac": "audio/flac",
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".zip": "application/zip",
        ".gz": "application/gzip",
        ".tgz": "application/gzip",
        ".tar": "application/x-tar",
        ".7z": "application/x-7z-compressed",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
        ".ttf": "font/ttf",
        ".otf": "font/otf",
    }

    TEXT_EXTENSIONS: Set[str] = {
        ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".dart",
        ".html", ".css", ".json", ".jsonl", ".md", ".markdown", ".txt",
        ".text", ".dot", ".ics", ".csv", ".yml", ".yaml", ".toml",
        ".sh", ".bash", ".zsh", ".el", ".org", ".meta", ".log",
        ".sql", ".proto", ".mk", ".conf", ".ini", ".xml", ".gitignore",
    }

    TEXT_FILENAMES: Set[str] = {
        "Makefile",
        ".Makefile.inherit",
        "Dockerfile",
        ".gitignore",
        "LICENSE",
        "README",
    }

    TEXT_FILENAMES_LOWER: Set[str] = {n.lower() for n in TEXT_FILENAMES}

    SAFE_LOCAL_PATH_TEXT_EXTS: Set[str] = {
        ".txt",
        ".py",
        ".md",
        ".markdown",
    }

    _TEXT_LIKE_APP_MIMES: Set[str] = {
        "application/json",
        "application/javascript",
        "application/ecmascript",
        "application/xml",
        "application/x-sh",
        "application/x-shellscript",
        "application/x-yaml",
        "application/toml",
    }

    @classmethod
    def _extractLeafName(cls, path_or_name: Path | str) -> str:
        raw = path_or_name.name if isinstance(path_or_name, Path) else str(path_or_name or "")
        return raw.replace("\\", "/").rsplit("/", 1)[-1].strip()

    @classmethod
    def binaryMimeForPath(cls, path_or_name: Path | str) -> Optional[str]:
        """Return canonical binary MIME type for a binary suffix, or None."""
        leaf = cls._extractLeafName(path_or_name)
        ext = Path(leaf).suffix.lower()
        if ext in cls.BINARY_MIME_MAP:
            return cls.BINARY_MIME_MAP[ext]
        if ext in cls.BINARY_EXTENSIONS:
            return cls.OCTET_STREAM_MIME
        return None

    @classmethod
    def isBinaryPath(cls, path_or_name: Path | str) -> bool:
        """Return True when path_or_name ends with a known binary extension."""
        leaf = cls._extractLeafName(path_or_name)
        return Path(leaf).suffix.lower() in cls.BINARY_EXTENSIONS

    @classmethod
    def isTextPath(cls, path_or_name: Path | str) -> bool:
        """Return True when path_or_name matches a known UTF-8 text name or suffix."""
        leaf = cls._extractLeafName(path_or_name)
        if not leaf:
            return False
        ext = Path(leaf).suffix.lower()
        if ext in cls.BINARY_EXTENSIONS:
            return False
        return ext in cls.TEXT_EXTENSIONS or leaf.lower() in cls.TEXT_FILENAMES_LOWER

    @classmethod
    def isUtf8TextSample(cls, sample: bytes) -> bool:
        """Return True when raw byte sample has no NUL bytes and decodes as UTF-8."""
        if b"\x00" in sample:
            return False
        if not sample:
            return True
        for trim in range(min(4, len(sample))):
            chunk = sample[: len(sample) - trim] if trim else sample
            try:
                chunk.decode("utf-8")
                return True
            except UnicodeDecodeError:
                continue
        return False

    @classmethod
    def isUtf8TextFile(cls, file_path: Path) -> bool:
        """Return True when file_path is a non-binary UTF-8 text file on disk."""
        if cls.isBinaryPath(file_path):
            return False
        try:
            with file_path.open("rb") as fh:
                sample = fh.read(cls.SAMPLE_BYTES)
        except OSError:
            return False
        return cls.isUtf8TextSample(sample)

    @classmethod
    def allowsLocalPathUpload(cls, path_or_name: Path | str) -> bool:
        """Return True when OS localPath file-input upload is MIME-safe."""
        leaf = cls._extractLeafName(path_or_name)
        ext = Path(leaf).suffix.lower()
        if ext in cls.BINARY_EXTENSIONS:
            return True
        return ext in cls.SAFE_LOCAL_PATH_TEXT_EXTS

    @classmethod
    def normalizeMimeType(
        cls,
        path_or_name: Path | str,
        explicit_mime: Optional[str] = None,
        file_path: Optional[Path] = None,
    ) -> str:
        """Return text/plain for UTF-8 text files and canonical binary MIMEs for binaries."""
        leaf = cls._extractLeafName(path_or_name)
        ext = Path(leaf).suffix.lower()
        bin_mime = cls.binaryMimeForPath(leaf)
        if bin_mime is not None:
            return bin_mime
        if cls.isTextPath(leaf):
            return cls.TEXT_PLAIN_MIME

        disk_p = file_path if isinstance(file_path, Path) else (
            path_or_name if isinstance(path_or_name, Path) else None
        )
        if disk_p is not None and disk_p.is_file():
            if cls.isUtf8TextFile(disk_p):
                return cls.TEXT_PLAIN_MIME
            return cls.OCTET_STREAM_MIME

        clean_exp = str(explicit_mime or "").split(";")[0].strip().lower()
        if clean_exp.startswith("text/") or clean_exp in cls._TEXT_LIKE_APP_MIMES:
            return cls.TEXT_PLAIN_MIME
        if clean_exp and clean_exp != cls.OCTET_STREAM_MIME:
            return clean_exp

        if not ext or (leaf.startswith(".") and "." not in leaf[1:]):
            return cls.TEXT_PLAIN_MIME

        guessed, _enc = mimetypes.guess_type(leaf)
        low_guess = str(guessed or "").strip().lower()
        if not low_guess or low_guess.startswith("text/") or low_guess in cls._TEXT_LIKE_APP_MIMES:
            return cls.TEXT_PLAIN_MIME
        return low_guess
