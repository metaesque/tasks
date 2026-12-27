"""Workspace-contained binary media file_spec builder and GET /raw-file streamer."""

import hashlib
import json
import re
import struct
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

from .AttachmentMime import AttachmentMime
from .ProbeRunner import ProbeRunner
from .WorkspacePaths import WorkspacePaths


class BridgeRawFileService:
    """Streams workspace-contained binary media files via GET /raw-file."""

    RAW_FILE_ROUTE = "/raw-file"
    CHUNK_SIZE_BYTES = 65536
    BINARY_MEDIA_MIMES: Dict[str, str] = {
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".aac": "audio/aac",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".opus": "audio/opus",
        ".flac": "audio/flac",
        ".pdf": "application/pdf",
    }
    HARD_BLOCKED_SEGMENTS = frozenset({".exec_auth_token", ".gcloud_probe_ro"})
    COMPRESSED_AUDIO_EXTS = frozenset({".m4a", ".mp3", ".aac", ".ogg", ".opus", ".flac"})
    ALL_AUDIO_EXTS = frozenset({".m4a", ".mp3", ".aac", ".wav", ".ogg", ".opus", ".flac"})
    COMPRESSED_FALLBACK_BYTES_PER_SEC = 4096.0
    FILENAME_SPAN_RE = re.compile(
        r"_(\d{1,3})h(\d{2})m(\d{2})s_to_(\d{1,3})h(\d{2})m(\d{2})s",
        re.IGNORECASE,
    )

    @classmethod
    def mime_type_for_path(cls, path_or_name: Path | str) -> str:
        """Return canonical MIME type for a workspace media or file path."""
        raw_name = path_or_name.name if isinstance(path_or_name, Path) else str(path_or_name)
        ext = Path(raw_name).suffix.lower()
        if ext in cls.BINARY_MEDIA_MIMES:
            return cls.BINARY_MEDIA_MIMES[ext]
        return AttachmentMime.normalizeMimeType(path_or_name)

    @classmethod
    def is_binary_media_path(cls, path_or_name: Path | str) -> bool:
        """Return True when path_or_name has a streaming binary media suffix."""
        raw_name = path_or_name.name if isinstance(path_or_name, Path) else str(path_or_name)
        return Path(raw_name).suffix.lower() in cls.BINARY_MEDIA_MIMES

    @classmethod
    def _parse_span_duration(cls, filename: str) -> Optional[float]:
        match = cls.FILENAME_SPAN_RE.search(str(filename or ""))
        if not match:
            return None
        sh, sm, ss, eh, em, es = (int(g) for g in match.groups())
        start_sec = sh * 3600 + sm * 60 + ss
        end_sec = eh * 3600 + em * 60 + es
        delta = end_sec - start_sec
        return float(delta) if delta > 0 else None

    @classmethod
    def _parse_mp4_mvhd_duration(cls, file_path: Path, total_size: int) -> Optional[float]:
        if total_size < 16:
            return None
        try:
            with file_path.open("rb") as fh:
                return cls._scan_mp4_boxes(fh, 0, total_size, depth=0)
        except OSError:
            return None

    @classmethod
    def _scan_mp4_boxes(
        cls, fh: Any, start: int, limit: int, depth: int
    ) -> Optional[float]:
        if depth > 4:
            return None
        pos = start
        while pos + 8 <= limit:
            fh.seek(pos)
            hdr = fh.read(8)
            if len(hdr) < 8:
                break
            box_size, box_type = struct.unpack(">I4s", hdr)
            hdr_len = 8
            if box_size == 1:
                ext = fh.read(8)
                if len(ext) < 8:
                    break
                box_size = struct.unpack(">Q", ext)[0]
                hdr_len = 16
            elif box_size == 0:
                box_size = limit - pos
            if box_size < hdr_len or pos + box_size > limit:
                break
            payload_start = pos + hdr_len
            box_end = pos + box_size
            if box_type == b"moov":
                found = cls._scan_mp4_boxes(fh, payload_start, box_end, depth + 1)
                if found is not None:
                    return found
            elif box_type == b"mvhd":
                body_len = min(36, box_end - payload_start)
                if body_len >= 20:
                    fh.seek(payload_start)
                    body = fh.read(body_len)
                    ver = body[0]
                    if ver == 0 and len(body) >= 20:
                        timescale, duration = struct.unpack(">II", body[12:20])
                        if timescale > 0 and duration > 0:
                            return float(duration) / float(timescale)
                    elif ver == 1 and len(body) >= 32:
                        timescale, duration = struct.unpack(">IQ", body[20:32])
                        if timescale > 0 and duration > 0:
                            return float(duration) / float(timescale)
            pos = box_end
        return None

    @classmethod
    def _parse_wav_duration(cls, file_path: Path, total_size: int) -> Optional[float]:
        if total_size < 44:
            return None
        try:
            with file_path.open("rb") as fh:
                riff = fh.read(12)
                if len(riff) < 12 or riff[0:4] != b"RIFF" or riff[8:12] != b"WAVE":
                    return None
                byte_rate = 0
                data_size = 0
                pos = 12
                while pos + 8 <= total_size:
                    fh.seek(pos)
                    ch = fh.read(8)
                    if len(ch) < 8:
                        break
                    cid, csize = struct.unpack("<4sI", ch)
                    payload_pos = pos + 8
                    if cid == b"fmt " and csize >= 16:
                        fmt = fh.read(16)
                        if len(fmt) >= 16:
                            _tag, channels, sample_rate, br, _ba, bps = struct.unpack(
                                "<HHIIHH", fmt
                            )
                            byte_rate = br or (sample_rate * channels * (bps // 8))
                    elif cid == b"data":
                        data_size = min(csize, max(0, total_size - payload_pos))
                    if byte_rate > 0 and data_size > 0:
                        return float(data_size) / float(byte_rate)
                    pos = payload_pos + csize + (csize & 1)
        except OSError:
            return None
        return None

    @classmethod
    def extract_audio_duration_sec(
        cls,
        file_path: Path,
        filename: Optional[str] = None,
        size_bytes: Optional[int] = None,
    ) -> Optional[float]:
        """Compute audio duration_sec from span, MP4 mvhd, WAV header, or fallback."""
        eff_name = str(filename or file_path.name)
        ext = Path(eff_name).suffix.lower() or file_path.suffix.lower()
        if ext not in cls.ALL_AUDIO_EXTS:
            return None
        span_dur = cls._parse_span_duration(eff_name)
        if span_dur is not None:
            return round(span_dur, 3)
        total = int(size_bytes) if size_bytes is not None else int(file_path.stat().st_size)
        if ext == ".m4a":
            mp4_dur = cls._parse_mp4_mvhd_duration(file_path, total)
            if mp4_dur is not None:
                return round(mp4_dur, 3)
        elif ext == ".wav":
            wav_dur = cls._parse_wav_duration(file_path, total)
            if wav_dur is not None:
                return round(wav_dur, 3)
        if ext in cls.COMPRESSED_AUDIO_EXTS and total > 0:
            return round(float(total) / cls.COMPRESSED_FALLBACK_BYTES_PER_SEC, 3)
        return None

    @classmethod
    def compute_file_sha12(
        cls, file_path: Path, chunk_size: int = CHUNK_SIZE_BYTES
    ) -> Tuple[str, int]:
        """Stream file_path in fixed chunks and return (sha256_12, size_bytes)."""
        step = max(4096, int(chunk_size or cls.CHUNK_SIZE_BYTES))
        hasher = hashlib.sha256()
        total = 0
        with file_path.open("rb") as fh:
            while True:
                buf = fh.read(step)
                if not buf:
                    break
                hasher.update(buf)
                total += len(buf)
        return hasher.hexdigest()[:12], total

    @classmethod
    def build_raw_file_url(cls, rel_path: str, base_url: str = "") -> str:
        """Build URL-encoded /raw-file?rel_path=... route or full URL."""
        clean_rel = str(rel_path or "").strip().lstrip("/")
        encoded = urllib.parse.quote(clean_rel, safe="/_.-")
        route = f"{cls.RAW_FILE_ROUTE}?rel_path={encoded}"
        clean_base = str(base_url or "").strip().rstrip("/")
        return f"{clean_base}{route}" if clean_base else route

    @classmethod
    def build_binary_file_spec(
        cls,
        paths: WorkspacePaths,
        file_path: Path,
        rel_path: Optional[str] = None,
        upload_name: Optional[str] = None,
        sha256_12: Optional[str] = None,
        base_url: str = "",
    ) -> Dict[str, Any]:
        """Build a streaming binary file_spec dict without UTF-8 decoding."""
        norm_rel = (rel_path or paths.format_rel(file_path)).replace("\\", "/").lstrip("./")
        if sha256_12:
            sha12 = str(sha256_12)[:12].lower()
            size_bytes = int(file_path.stat().st_size)
        else:
            sha12, size_bytes = cls.compute_file_sha12(file_path)
        eff_name = str(upload_name or file_path.name).strip() or file_path.name
        mime_type = cls.mime_type_for_path(file_path)
        duration_sec = cls.extract_audio_duration_sec(
            file_path, filename=eff_name, size_bytes=size_bytes
        )
        spec: Dict[str, Any] = {
            "name": eff_name,
            "upload_name": eff_name,
            "rel_path": norm_rel,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "sha256_12": sha12,
            "is_binary": True,
            "raw_url": cls.build_raw_file_url(norm_rel, base_url=base_url),
        }
        if duration_sec is not None:
            spec["duration_sec"] = duration_sec
        return spec

    @classmethod
    def collect_sensitive_fragments(
        cls, paths: WorkspacePaths, bridge_cls: Any = None
    ) -> Tuple[str, ...]:
        """Collect lowercase sensitive_path_fragments from defaults and allowlist."""
        seen: List[str] = []
        default_frags = ProbeRunner.DEFAULT_ALLOWLIST_SPEC.get("sensitive_path_fragments") or ()
        for item in default_frags:
            low = str(item or "").strip().lower()
            if low and low not in seen:
                seen.append(low)
        live_spec: Optional[Mapping[str, Any]] = None
        try:
            from .BridgeRuntimeCoordinator import BridgeRuntimeCoordinator

            runner = BridgeRuntimeCoordinator.get_probe_runner(paths, bridge_cls=bridge_cls)
            live_spec = runner.load_allowlist()
        except Exception:
            try:
                live_spec = ProbeRunner(paths).load_allowlist()
            except Exception:
                live_spec = None
        if isinstance(live_spec, Mapping):
            for item in live_spec.get("sensitive_path_fragments") or ():
                low = str(item or "").strip().lower()
                if low and low not in seen:
                    seen.append(low)
        return tuple(seen)

    @classmethod
    def _check_sensitive_block(
        cls,
        norm_rel: str,
        resolved_path: Optional[Path],
        sensitive_fragments: Sequence[str],
    ) -> Optional[str]:
        from .BridgeSecurityGateInspector import BridgeSecurityGateInspector

        if BridgeSecurityGateInspector.is_exec_auth_token_path(norm_rel):
            return "Access to .exec_auth_token is forbidden."
        parts = [seg for seg in norm_rel.split("/") if seg and seg != "."]
        low_parts = {seg.lower() for seg in parts}
        if low_parts & cls.HARD_BLOCKED_SEGMENTS:
            return "Access to protected secret path is forbidden."
        low_rel = norm_rel.lower()
        if low_rel == "config/probe" or low_rel.startswith("config/probe/"):
            return "Access to config/probe is forbidden."
        probe_haystacks = [f"/{low_rel}"]
        if resolved_path is not None:
            res_posix = resolved_path.as_posix()
            if BridgeSecurityGateInspector.is_exec_auth_token_path(res_posix):
                return "Access to .exec_auth_token is forbidden."
            res_parts = {seg.lower() for seg in res_posix.split("/") if seg}
            if res_parts & cls.HARD_BLOCKED_SEGMENTS:
                return "Access to protected secret path is forbidden."
            probe_haystacks.append(res_posix.lower())
        for frag in sensitive_fragments:
            clean_frag = frag.rstrip("/")
            if not clean_frag:
                continue
            for hay in probe_haystacks:
                if hay.endswith(clean_frag) or f"{clean_frag}/" in hay or clean_frag in hay:
                    return f"Access to sensitive path fragment ({frag}) is forbidden."
        return None

    @classmethod
    def resolve_raw_target(
        cls,
        paths: WorkspacePaths,
        raw_rel_path: Any,
        bridge_cls: Any = None,
    ) -> Tuple[Optional[Tuple[str, Path]], Optional[Tuple[int, Dict[str, Any]]]]:
        """Validate workspace containment and secret blocks for GET /raw-file."""
        if raw_rel_path is None or not isinstance(raw_rel_path, str):
            return None, (400, {"ok": False, "error": "Missing rel_path query parameter."})
        trimmed = raw_rel_path.strip()
        if not trimmed:
            return None, (400, {"ok": False, "error": "Empty rel_path query parameter."})
        if "\x00" in trimmed or "\\" in trimmed or trimmed.startswith(("/", "~")):
            return None, (403, {"ok": False, "error": "Path must be workspace-relative POSIX."})
        raw_parts = [seg for seg in trimmed.split("/") if seg and seg != "."]
        if not raw_parts or ".." in raw_parts:
            return None, (403, {"ok": False, "error": "Path traversal outside workspace blocked."})
        norm_rel = "/".join(raw_parts)
        frags = cls.collect_sensitive_fragments(paths, bridge_cls=bridge_cls)
        pre_block = cls._check_sensitive_block(norm_rel, None, frags)
        if pre_block:
            return None, (403, {"ok": False, "blocked": True, "error": pre_block})
        root_real = paths.projects_root.resolve()
        try:
            resolved = (paths.projects_root / norm_rel).resolve()
            rel_after_resolve = resolved.relative_to(root_real).as_posix()
        except Exception:
            return None, (403, {"ok": False, "error": "Path escapes workspace containment."})
        post_block = (
            cls._check_sensitive_block(rel_after_resolve, resolved, frags)
            or cls._check_sensitive_block(norm_rel, resolved, frags)
        )
        if post_block:
            return None, (403, {"ok": False, "blocked": True, "error": post_block})
        if not resolved.exists() or not resolved.is_file():
            return None, (404, {"ok": False, "error": f"Workspace file not found: {norm_rel}"})
        return (norm_rel, resolved), None

    @classmethod
    def parse_byte_range(
        cls, range_header: Optional[str], total_size: int
    ) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
        """Parse HTTP Range header into inclusive (start, end) or error reason."""
        if range_header is None or not str(range_header).strip():
            return None, None
        raw = str(range_header).strip()
        if not raw.lower().startswith("bytes="):
            return None, "Unsupported Range unit."
        spec = raw[6:].strip()
        if "," in spec or "-" not in spec or total_size <= 0:
            return None, "Range Not Satisfiable"
        left, right = spec.split("-", 1)
        left, right = left.strip(), right.strip()
        try:
            if not left:
                suffix_len = int(right)
                if suffix_len <= 0:
                    return None, "Range Not Satisfiable"
                start = max(0, total_size - suffix_len)
                return (start, total_size - 1), None
            start = int(left)
            end = total_size - 1 if not right else min(int(right), total_size - 1)
        except ValueError:
            return None, "Malformed Range header."
        if start < 0 or start >= total_size or start > end:
            return None, "Range Not Satisfiable"
        return (start, end), None

    @classmethod
    def iter_file_chunks(
        cls,
        file_path: Path,
        start: int = 0,
        end: Optional[int] = None,
        chunk_size: int = CHUNK_SIZE_BYTES,
    ) -> Iterator[bytes]:
        """Yield bounded 64 KB binary chunks across inclusive [start, end]."""
        step = max(1024, int(chunk_size or cls.CHUNK_SIZE_BYTES))
        with file_path.open("rb") as fh:
            if start > 0:
                fh.seek(start)
            remaining = None if end is None else max(0, end - start + 1)
            while remaining is None or remaining > 0:
                to_read = step if remaining is None else min(step, remaining)
                chunk = fh.read(to_read)
                if not chunk:
                    break
                if remaining is not None:
                    remaining -= len(chunk)
                yield chunk

    @classmethod
    def prepare_stream_response(
        cls,
        paths: WorkspacePaths,
        raw_rel_path: Any,
        range_header: Optional[str] = None,
        bridge_cls: Any = None,
        chunk_size: int = CHUNK_SIZE_BYTES,
    ) -> Tuple[int, Dict[str, str], Optional[Iterator[bytes]], Optional[Dict[str, Any]]]:
        """Resolve target, apply Range, and return (status, headers, stream, err)."""
        resolved_pair, err_resp = cls.resolve_raw_target(
            paths, raw_rel_path, bridge_cls=bridge_cls
        )
        if err_resp is not None or resolved_pair is None:
            status, payload = err_resp or (400, {"ok": False, "error": "Invalid request"})
            return status, {"Cache-Control": "no-store"}, None, payload
        norm_rel, target_path = resolved_pair
        total_size = int(target_path.stat().st_size)
        mime_type = cls.mime_type_for_path(target_path)
        duration_sec = cls.extract_audio_duration_sec(target_path, size_bytes=total_size)
        base_headers = {
            "Content-Type": mime_type,
            "Accept-Ranges": "bytes",
            "Cache-Control": "no-store",
            "X-Wmc-Rel-Path": norm_rel,
        }
        if duration_sec is not None:
            base_headers["X-Wmc-Audio-Duration-Sec"] = f"{duration_sec:.3f}".rstrip("0").rstrip(".")
        byte_range, range_err = cls.parse_byte_range(range_header, total_size)
        if range_err is not None:
            hdrs = {**base_headers, "Content-Range": f"bytes */{total_size}"}
            return 416, hdrs, None, {"ok": False, "error": range_err}
        if byte_range is not None:
            start, end = byte_range
            length = end - start + 1
            hdrs = {
                **base_headers,
                "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{end}/{total_size}",
            }
            stream = cls.iter_file_chunks(target_path, start, end, chunk_size=chunk_size)
            return 206, hdrs, stream, None
        hdrs = {**base_headers, "Content-Length": str(total_size)}
        end_idx = total_size - 1 if total_size > 0 else -1
        stream = (
            iter(())
            if total_size == 0
            else cls.iter_file_chunks(target_path, 0, end_idx, chunk_size=chunk_size)
        )
        return 200, hdrs, stream, None

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        route: str,
        query_params: Mapping[str, Sequence[str]],
        origin: str = "",
        bridge_cls: Any = None,
    ) -> bool:
        """Serve GET /raw-file on HodoBridgeHandler with 64 KB chunk streaming."""
        if route != cls.RAW_FILE_ROUTE:
            return False
        rel_list = query_params.get("rel_path") or query_params.get("path") or []
        raw_rel = rel_list[0] if rel_list else ""
        req_headers = getattr(handler, "headers", None)
        range_hdr = req_headers.get("Range") if req_headers is not None else None
        ws_paths = getattr(handler, "workspace_paths", None) or getattr(handler, "paths")
        status, resp_headers, stream, err_payload = cls.prepare_stream_response(
            ws_paths,
            raw_rel,
            range_header=range_hdr,
            bridge_cls=bridge_cls,
        )
        cors_origin = origin or "*"
        expose = (
            "Content-Length, Content-Range, Accept-Ranges, "
            "X-Wmc-Rel-Path, X-Wmc-Audio-Duration-Sec"
        )
        if err_payload is not None or stream is None:
            raw_json = json.dumps(err_payload or {"ok": False}).encode("utf-8")
            handler.send_response(status)
            handler.send_header("Access-Control-Allow-Origin", cors_origin)
            handler.send_header("Access-Control-Expose-Headers", expose)
            for k, v in resp_headers.items():
                if k.lower() not in ("content-type", "content-length"):
                    handler.send_header(k, v)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(raw_json)))
            handler.end_headers()
            handler.wfile.write(raw_json)
            return True
        handler.send_response(status)
        handler.send_header("Access-Control-Allow-Origin", cors_origin)
        handler.send_header("Access-Control-Expose-Headers", expose)
        for k, v in resp_headers.items():
            handler.send_header(k, v)
        handler.end_headers()
        try:
            for chunk in stream:
                handler.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return True
