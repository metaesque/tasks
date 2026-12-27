"""Unit tests for BridgeRawFileService binary specs, gates, and Range streaming."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Tuple

import mxy.tasks
from mxy.tasks.BridgeRawFileService import BridgeRawFileService
from mxy.tasks.WorkspacePaths import WorkspacePaths


class _MockRawHttpHandler:
    def __init__(
        self, paths: WorkspacePaths, headers: Dict[str, str] | None = None
    ) -> None:
        self.workspace_paths = paths
        self.headers = headers or {}
        self.status_code = 0
        self.sent_headers: List[Tuple[str, str]] = []
        self.wfile = io.BytesIO()

    def send_response(self, code: int) -> None:
        self.status_code = code

    def send_header(self, key: str, val: str) -> None:
        self.sent_headers.append((key, val))

    def end_headers(self) -> None:
        pass

    def header_map(self) -> Dict[str, str]:
        return {k: v for k, v in self.sent_headers}


class TestBridgeRawFileService(unittest.TestCase):
    """Verify binary media detection, secret blocks, and 64 KB Range streaming."""

    def _make_workspace(self, root: Path) -> WorkspacePaths:
        for proj in ("tasks", "audio"):
            for sub in ("bin", "data", "docs", "lib", "tests"):
                (root / proj / sub).mkdir(parents=True, exist_ok=True)
        (root / "config" / "probe").mkdir(parents=True, exist_ok=True)
        return WorkspacePaths(projects_root=root)

    def test_import_wmc_todo_no_cycle(self) -> None:
        self.assertIs(mxy.tasks.BridgeRawFileService, BridgeRawFileService)
        self.assertTrue(hasattr(mxy.tasks, "BridgeSecurityGateInspector"))
        self.assertTrue(hasattr(mxy.tasks, "BridgePackAndWorkspaceRoutes"))

    def test_is_binary_media_path_and_mimes(self) -> None:
        cases = {
            "audio/data/rec/part01.m4a": ("audio/mp4", True),
            "audio/data/rec/call.MP3": ("audio/mpeg", True),
            "audio/data/rec/raw.wav": ("audio/wav", True),
            "audio/data/rec/voice.ogg": ("audio/ogg", True),
            "audio/data/rec/master.flac": ("audio/flac", True),
            "hcip/data/quotes/vendor.PDF": ("application/pdf", True),
            "tasks/lib/python/mxy/tasks/WorkspacePaths.py": ("text/x-python", False),
            "AGENTS.md": ("application/octet-stream", False),
        }
        for rel, (expected_mime, expected_bin) in cases.items():
            self.assertEqual(BridgeRawFileService.is_binary_media_path(rel), expected_bin)
            if expected_bin:
                self.assertEqual(BridgeRawFileService.mime_type_for_path(rel), expected_mime)

    def test_mime_type_for_path_text(self) -> None:
        """Normalizes source, shell, Lisp, Org, log, and Makefile paths to text/plain."""
        for rel in (
            "qs/etc/metaqs.el",
            "qs/etc/metaqs.sh",
            "docs/notes.org",
            "logs/run.jsonl",
            "Makefile",
            ".gitignore",
            "README_LOCAL",
        ):
            self.assertEqual(BridgeRawFileService.mime_type_for_path(rel), "text/plain")
        self.assertEqual(BridgeRawFileService.mime_type_for_path("pic.png"), "image/png")
        self.assertEqual(BridgeRawFileService.mime_type_for_path("a.gz"), "application/gzip")

    def test_build_binary_file_spec_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._make_workspace(root)
            media_file = root / "audio" / "data" / "chunks" / "chunk_01.m4a"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            raw_bytes = b"\x00\x00\x00\x18ftypM4A \xff\xfe\xfd\x80binary"
            media_file.write_bytes(raw_bytes)
            expected_sha12 = hashlib.sha256(raw_bytes).hexdigest()[:12]

            spec = BridgeRawFileService.build_binary_file_spec(
                paths,
                media_file,
                upload_name="audiox__chunk_01.m4a",
            )
            self.assertEqual(spec["name"], "audiox__chunk_01.m4a")
            self.assertEqual(spec["upload_name"], "audiox__chunk_01.m4a")
            self.assertEqual(spec["rel_path"], "audio/data/chunks/chunk_01.m4a")
            self.assertEqual(spec["mime_type"], "audio/mp4")
            self.assertEqual(spec["size_bytes"], len(raw_bytes))
            self.assertEqual(spec["sha256_12"], expected_sha12)
            self.assertIs(spec["is_binary"], True)
            self.assertEqual(
                spec["raw_url"],
                "/raw-file?rel_path=audio/data/chunks/chunk_01.m4a",
            )
            self.assertNotIn("content", spec)

    def test_resolve_raw_target_blocks_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as ext_tmp:
            root = Path(tmp).resolve()
            outside_root = Path(ext_tmp).resolve()
            paths = self._make_workspace(root)

            secret_token = root / "tasks" / "data" / ".exec_auth_token"
            secret_token.write_text("top-secret-token\n", encoding="utf-8")
            allowlist_p = root / "config" / "probe" / "allowlist.json"
            allowlist_p.write_text(
                json.dumps({"sensitive_path_fragments": ["/.ssh", "/.custom_vault"]}),
                encoding="utf-8",
            )
            ro_key = root / "tasks" / "data" / ".gcloud_probe_ro" / "sa_key.json"
            ro_key.parent.mkdir(parents=True, exist_ok=True)
            ro_key.write_text("{}", encoding="utf-8")

            vault_file = root / "tasks" / "data" / ".custom_vault" / "key.m4a"
            vault_file.parent.mkdir(parents=True, exist_ok=True)
            vault_file.write_bytes(b"vault")

            outside_file = outside_root / "escape.m4a"
            outside_file.write_bytes(b"outside")
            ext_link = root / "audio" / "data" / "escape_link.m4a"
            ext_link.symlink_to(outside_file)

            tok_link = root / "audio" / "data" / "innocent.m4a"
            tok_link.symlink_to(secret_token)

            _, empty_err = BridgeRawFileService.resolve_raw_target(paths, "")
            self.assertIsNotNone(empty_err)
            self.assertEqual(empty_err[0], 400)

            blocked_inputs = (
                "tasks/data/.exec_auth_token",
                ".exec_auth_token",
                "config/probe/allowlist.json",
                "config/probe",
                "tasks/data/.gcloud_probe_ro/sa_key.json",
                "audio/data/.ssh/id_ed25519",
                "tasks/data/.custom_vault/key.m4a",
                "../escape.m4a",
                "/etc/passwd",
                "~/secret.m4a",
                "audiox\\data\\part.m4a",
                "audio/data/escape_link.m4a",
                "audio/data/innocent.m4a",
            )
            for candidate in blocked_inputs:
                target, err = BridgeRawFileService.resolve_raw_target(paths, candidate)
                self.assertIsNone(target, f"Expected block on {candidate}")
                self.assertIsNotNone(err)
                self.assertEqual(err[0], 403, f"Expected 403 on {candidate}, got {err}")

    def test_prepare_stream_response_chunks_64kb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._make_workspace(root)
            wav_path = root / "audio" / "data" / "session.wav"
            payload = (b"RIFFWAVE" * 18750) + b"TAIL7"
            self.assertEqual(len(payload), 150005)
            wav_path.write_bytes(payload)
            expected_digest = hashlib.sha256(payload).hexdigest()

            status, hdrs, stream, err = BridgeRawFileService.prepare_stream_response(
                paths, "audio/data/session.wav"
            )
            self.assertEqual(status, 200)
            self.assertIsNone(err)
            self.assertIsNotNone(stream)
            self.assertEqual(hdrs["Content-Type"], "audio/wav")
            self.assertEqual(hdrs["Content-Length"], "150005")
            chunks = list(stream or ())
            self.assertEqual([len(c) for c in chunks], [65536, 65536, 18933])
            joined = b"".join(chunks)
            self.assertEqual(len(joined), len(payload))
            self.assertEqual(hashlib.sha256(joined).hexdigest(), expected_digest)

            r_status, r_hdrs, r_stream, r_err = BridgeRawFileService.prepare_stream_response(
                paths, "audio/data/session.wav", range_header="bytes=10-29"
            )
            self.assertEqual(r_status, 206)
            self.assertIsNone(r_err)
            self.assertEqual(r_hdrs["Content-Range"], "bytes 10-29/150005")
            self.assertEqual(r_hdrs["Content-Length"], "20")
            self.assertEqual(b"".join(r_stream or ()), payload[10:30])

            s_status, s_hdrs, s_stream, _ = BridgeRawFileService.prepare_stream_response(
                paths, "audio/data/session.wav", range_header="bytes=-5"
            )
            self.assertEqual(s_status, 206)
            self.assertEqual(s_hdrs["Content-Range"], "bytes 150000-150004/150005")
            self.assertEqual(b"".join(s_stream or ()), b"TAIL7")

            bad_status, bad_hdrs, bad_stream, bad_err = (
                BridgeRawFileService.prepare_stream_response(
                    paths, "audio/data/session.wav", range_header="bytes=200000-200010"
                )
            )
            self.assertEqual(bad_status, 416)
            self.assertIsNone(bad_stream)
            self.assertIsNotNone(bad_err)
            self.assertEqual(bad_hdrs["Content-Range"], "bytes */150005")

    def test_handle_get_route_streams_and_404s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._make_workspace(root)
            pdf_path = root / "tasks" / "data" / "brief.pdf"
            pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
            pdf_path.write_bytes(pdf_bytes)

            unrelated = _MockRawHttpHandler(paths)
            self.assertFalse(
                BridgeRawFileService.handle_get_route(unrelated, "/ping", {})
            )

            ok_handler = _MockRawHttpHandler(paths, headers={"Range": "bytes=0-7"})
            handled = BridgeRawFileService.handle_get_route(
                ok_handler,
                "/raw-file",
                {"rel_path": ["tasks/data/brief.pdf"]},
                origin="chrome-extension://gemx",
            )
            self.assertTrue(handled)
            self.assertEqual(ok_handler.status_code, 206)
            self.assertEqual(ok_handler.wfile.getvalue(), b"%PDF-1.7")
            self.assertEqual(
                ok_handler.header_map()["Access-Control-Allow-Origin"],
                "chrome-extension://gemx",
            )

            sec_handler = _MockRawHttpHandler(paths)
            BridgeRawFileService.handle_get_route(
                sec_handler,
                "/raw-file",
                {"rel_path": ["tasks/data/.exec_auth_token"]},
            )
            self.assertEqual(sec_handler.status_code, 403)
            sec_body = json.loads(sec_handler.wfile.getvalue().decode("utf-8"))
            self.assertFalse(sec_body["ok"])

            miss_handler = _MockRawHttpHandler(paths)
            BridgeRawFileService.handle_get_route(
                miss_handler,
                "/raw-file",
                {"rel_path": ["audio/data/missing.m4a"]},
            )
            self.assertEqual(miss_handler.status_code, 404)

    def _build_mp4_mvhd(
        self, version: int, timescale: int, duration: int, largesize: bool = False
    ) -> bytes:
        ftyp = struct.pack(">I4s4sI", 16, b"ftyp", b"M4A ", 0)
        if version == 0:
            mvhd_body = bytes([0, 0, 0, 0]) + struct.pack(">IIII", 0, 0, timescale, duration)
        else:
            mvhd_body = bytes([1, 0, 0, 0]) + struct.pack(">QQIQ", 0, 0, timescale, duration)
        mvhd = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + mvhd_body
        if largesize:
            moov = struct.pack(">I4sQ", 1, b"moov", 16 + len(mvhd)) + mvhd
        else:
            moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
        return ftyp + moov

    def test_extract_audio_duration_span(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._make_workspace(root)
            clip = root / "audio" / "data" / "mtg_00h30m00s_to_01h00m00s.m4a"
            clip.write_bytes(b"placeholder")
            dur = BridgeRawFileService.extract_audio_duration_sec(clip)
            self.assertEqual(dur, 1800.0)
            spec = BridgeRawFileService.build_binary_file_spec(paths, clip)
            self.assertEqual(spec["duration_sec"], 1800.0)

    def test_extract_audio_duration_mvhd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            v0 = root / "clip_v0.m4a"
            v0.write_bytes(self._build_mp4_mvhd(0, 48000, 48000 * 900))
            self.assertEqual(BridgeRawFileService.extract_audio_duration_sec(v0), 900.0)

            v1 = root / "clip_v1.m4a"
            v1.write_bytes(self._build_mp4_mvhd(1, 1000, 1800500, largesize=True))
            self.assertEqual(BridgeRawFileService.extract_audio_duration_sec(v1), 1800.5)

    def test_extract_audio_duration_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            wav_p = root / "tone.wav"
            byte_rate = 16000 * 1 * 2
            data_bytes = b"\x00" * (byte_rate * 12)
            fmt_chunk = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 16000, byte_rate, 2, 16)
            data_chunk = struct.pack("<4sI", b"data", len(data_bytes)) + data_bytes
            riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt_chunk) + len(data_chunk), b"WAVE")
            wav_p.write_bytes(riff + fmt_chunk + data_chunk)
            self.assertEqual(BridgeRawFileService.extract_audio_duration_sec(wav_p), 12.0)

    def test_extract_audio_duration_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            aac_p = root / "voice.aac"
            aac_p.write_bytes(b"\xff" * (4096 * 60))
            self.assertEqual(BridgeRawFileService.mime_type_for_path(aac_p), "audio/aac")
            self.assertEqual(BridgeRawFileService.extract_audio_duration_sec(aac_p), 60.0)

            opus_p = root / "voice.opus"
            opus_p.write_bytes(b"\x01" * (4096 * 45))
            self.assertEqual(BridgeRawFileService.mime_type_for_path(opus_p), "audio/opus")
            self.assertEqual(BridgeRawFileService.extract_audio_duration_sec(opus_p), 45.0)

            pdf_p = root / "doc.pdf"
            pdf_p.write_bytes(b"%PDF-1.7\n")
            self.assertIsNone(BridgeRawFileService.extract_audio_duration_sec(pdf_p))

    def test_prepare_stream_response_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = self._make_workspace(root)
            clip = root / "audio" / "data" / "part01_00h00m00s_to_00h30m00s.m4a"
            clip.write_bytes(b"\x00" * 64)
            status, hdrs, _stream, err = BridgeRawFileService.prepare_stream_response(
                paths, "audio/data/part01_00h00m00s_to_00h30m00s.m4a"
            )
            self.assertEqual(status, 200)
            self.assertIsNone(err)
            self.assertEqual(hdrs["X-Wmc-Audio-Duration-Sec"], "1800")

            handler = _MockRawHttpHandler(paths)
            handled = BridgeRawFileService.handle_get_route(
                handler,
                "/raw-file",
                {"rel_path": ["audio/data/part01_00h00m00s_to_00h30m00s.m4a"]},
            )
            self.assertTrue(handled)
            hmap = handler.header_map()
            self.assertEqual(hmap["X-Wmc-Audio-Duration-Sec"], "1800")
            self.assertTrue("X-Wmc-Audio-Duration-Sec" in hmap["Access-Control-Expose-Headers"])


if __name__ == "__main__":
    unittest.main()
