"""Offline unit tests for mxy.tasks.BridgeEmailService."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[4]
PROJECTS_ROOT = PROJECT_ROOT.parent
LIB_PYTHON = PROJECT_ROOT / "lib" / "python"
COMMON_LIB_PYTHON = PROJECTS_ROOT / "core" / "lib" / "python"
for _lib in (LIB_PYTHON, COMMON_LIB_PYTHON):
    if _lib.is_dir() and str(_lib) not in sys.path:
        sys.path.insert(0, str(_lib))

from mxy.core import mail  # CredentialsStore
from mxy import tasks  # BridgeEmailService, OoGranularityVerifier, OrwStyleVerifier, WorkspacePaths


def _makeRawEmail(sender: str, subject: str, body: str) -> bytes:
    """Build deterministic RFC 822 bytes for offline IMAP fetch tests."""
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "me@example.com"
    msg["Date"] = "Wed, 23 Dec 2026 10:00:00 -0700"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{abs(hash(subject))}@example.com>"
    msg.set_content(body)
    return msg.as_bytes()


class _FakeImap:
    """In-memory IMAP double supporting search, header/body fetch, and append."""

    def __init__(self, messages: Dict[str, bytes], fail_append: bool = False) -> None:
        """Store synthetic UID->RFC822 payloads and optional append failure."""
        self.messages = messages
        self.fail_append = fail_append
        self.appended: List[Tuple[str, bytes]] = []
        self.logged_out = False

    def select(self, mailbox: str = "INBOX", readonly: bool = True) -> Tuple[str, List[bytes]]:
        """Accept mailbox select and report synthetic UIDVALIDITY."""
        _ = (mailbox, readonly)
        return "OK", [b"[UIDVALIDITY 42] Selected"]

    def uid(self, cmd: str, *args: Any) -> Tuple[str, List[Any]]:
        """Serve UID SEARCH and UID FETCH for headers or RFC822 body PEEK."""
        up = cmd.upper()
        if up == "SEARCH":
            joined = " ".join(sorted(self.messages.keys())).encode("ascii")
            return "OK", [joined]
        if up == "FETCH":
            raw_u = args[0]
            uid_csv = (
                raw_u.decode("ascii")
                if isinstance(raw_u, (bytes, bytearray))
                else str(raw_u)
            )
            spec = str(args[1]).upper()
            out: List[Any] = []
            for uid_s in uid_csv.split(","):
                raw = self.messages.get(uid_s)
                if raw is None:
                    continue
                if "HEADER.FIELDS" in spec:
                    hdr = raw.split(b"\r\n\r\n", 1)[0]
                    if hdr == raw:
                        hdr = raw.split(b"\n\n", 1)[0]
                    meta = f"1 (UID {uid_s} X-GM-THRID 900{uid_s} BODY[HEADER] {{{len(hdr)}}})".encode("ascii")
                    out.append((meta, hdr + b"\r\n\r\n"))
                else:
                    meta = f"1 (UID {uid_s} BODY[] {{{len(raw)}}})".encode("ascii")
                    out.append((meta, raw))
            return "OK", out
        return "NO", []

    def append(self, mailbox: str, flags: Any, dt: Any, payload: bytes) -> Tuple[str, List[bytes]]:
        """Record Drafts append or simulate offline failure."""
        _ = (flags, dt)
        if self.fail_append:
            raise RuntimeError("offline imap")
        self.appended.append((mailbox, payload))
        return "OK", [b"[APPENDUID 42 77] Appended"]

    def logout(self) -> Tuple[str, List[bytes]]:
        """Mark session cleanly logged out."""
        self.logged_out = True
        return "BYE", [b"bye"]


class _FakeHandler:
    """Minimal HodoBridgeHandler stub capturing _send_json calls."""

    def __init__(self, paths: Any) -> None:
        """Bind WorkspacePaths and response capture buffer."""
        self.paths = paths
        self.sent: List[Tuple[int, Dict[str, Any], str]] = []

    def _send_json(self, status: int, payload: Dict[str, Any], origin: str = "") -> None:
        """Record emitted HTTP status, JSON payload, and CORS origin."""
        self.sent.append((status, payload, origin))


class TestBridgeEmailService(unittest.TestCase):
    """Offline tests for email-accounts, email-read, email-draft, and /ingest guard."""

    def setUp(self) -> None:
        """Create isolated temp workspace and 0600 credentials file."""
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "tasks" / "data").mkdir(parents=True, exist_ok=True)
        self.paths = tasks.WorkspacePaths(projects_root=self.root)
        self.cred = self.root / "mail_credentials.json"
        store = mail.CredentialsStore(cred_path=self.cred, environ={})
        store.initAccount(
            account_id="work",
            email="me@example.com",
            display_name="Me",
            password="app-password-123",
            set_default=True,
        )

    def tearDown(self) -> None:
        """Clean up isolated temporary directory."""
        self.tmp.cleanup()

    def test_execute_email_accounts_redacted(self) -> None:
        """GET /email-accounts lists redacted accounts without secrets."""
        code, data = tasks.BridgeEmailService.execute_email_accounts(
            self.paths,
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(code, 200)
        self.assertTrue(data["configured"])
        self.assertEqual(data["default_account"], "work")
        self.assertNotIn("app-password-123", json.dumps(data))

        missing_code, missing = tasks.BridgeEmailService.execute_email_accounts(
            self.paths,
            cred_path=self.root / "missing_creds.json",
            environ={},
        )
        self.assertEqual(missing_code, 200)
        self.assertFalse(missing["configured"])
        self.assertTrue("init_mail_credentials.py" in missing["setup_command"])

    def test_execute_email_read_inline(self) -> None:
        """Small EMAIL_READ responses return inline redacted Markdown and gm_thrid."""
        fake = _FakeImap(
            {
                "101": _makeRawEmail(
                    "alice@example.com",
                    "Quote follow-up",
                    "Authorization: Bearer tok_secret_9999999999\nPrice is 4200 CAD.",
                )
            }
        )
        code, data = tasks.BridgeEmailService.execute_email_read(
            self.paths,
            {"query": "from:alice@example.com", "account": "work"},
            imap_factory=lambda: fake,
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(code, 200, data)
        self.assertFalse(data["packed"])
        self.assertEqual(data["file_specs"], [])
        self.assertTrue("4200 CAD" in data["reply_markdown"])
        self.assertTrue("thrid=900101" in data["reply_markdown"])
        self.assertFalse("tok_secret_9999999999" in data["reply_markdown"])
        self.assertTrue(fake.logged_out)

    def test_execute_email_read_coalesced(self) -> None:
        """Payloads > 12 KB coalesce into one .packs/ file with WMC-FILE-PAD."""
        big_body = "Line of vendor technical specification.\n" * 250
        fake = _FakeImap({"201": _makeRawEmail("bob@example.com", "Spec", big_body)})
        code, data = tasks.BridgeEmailService.execute_email_read(
            self.paths,
            {
                "requests": [
                    {"query": "from:bob@example.com", "account": "work"},
                    {"query": "subject:Spec", "account": "work"},
                ],
                "turn_number": 3,
                "chat_scope": "/app/abc123",
            },
            imap_factory=lambda: fake,
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(code, 200, data)
        self.assertTrue(data["packed"])
        self.assertEqual(data["query_count"], 2)
        self.assertTrue(data["pack_name"].startswith("email_read_t3_"))
        self.assertEqual(len(data["file_specs"]), 1)
        spec_content = data["file_specs"][0]["content"]
        self.assertTrue(
            "[WMC-FILE-PAD " in spec_content,
            f"Missing WMC-FILE-PAD in {len(spec_content)}B",
        )
        self.assertTrue((self.paths.packs_dir / data["pack_name"]).is_file())

    def test_execute_email_draft_gates(self) -> None:
        """POST /email-draft blocks YOLO, unconfirmed calls, and OPSEC hits."""
        draft_body = {
            "account": "work",
            "to": ["alice@example.com"],
            "subject": "Re: Quote",
            "body_md": "Confidential SECRET_PROJECT update.",
            "forbidden_terms": ["SECRET_PROJECT"],
        }
        c_unconf, _ = tasks.BridgeEmailService.execute_email_draft(
            self.paths, draft_body, cred_path=self.cred, environ={}
        )
        self.assertEqual(c_unconf, 403)

        c_yolo, _ = tasks.BridgeEmailService.execute_email_draft(
            self.paths,
            {**draft_body, "human_confirmed": True, "auto_yolo": True},
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(c_yolo, 403)

        c_opsec, opsec_data = tasks.BridgeEmailService.execute_email_draft(
            self.paths,
            {**draft_body, "human_confirmed": True},
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(c_opsec, 422)
        self.assertTrue("OPSEC" in opsec_data["error"])

    def test_execute_email_draft_stages(self) -> None:
        """Confirmed EMAIL_DRAFT appends to IMAP Drafts or falls back to .eml."""
        fake_ok = _FakeImap({})
        payload = {
            "human_confirmed": True,
            "account": "work",
            "to": ["alice@example.com"],
            "subject": "Re: Quote",
            "body_md": "Thanks **Alice**, looks good.",
            "slug": "alice-quote",
            "stage_mode": "imap_or_eml",
        }
        code_ok, data_ok = tasks.BridgeEmailService.execute_email_draft(
            self.paths,
            payload,
            imap_factory=lambda: fake_ok,
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(code_ok, 200, data_ok)
        self.assertEqual(len(fake_ok.appended), 1)

        fake_fail = _FakeImap({}, fail_append=True)
        code_fb, data_fb = tasks.BridgeEmailService.execute_email_draft(
            self.paths,
            payload,
            imap_factory=lambda: fake_fail,
            cred_path=self.cred,
            environ={},
        )
        self.assertEqual(code_fb, 200, data_fb)
        self.assertTrue(str(data_fb["eml_path"]).endswith(".eml"))
        self.assertTrue((self.root / data_fb["eml_path"]).is_file())

    def test_check_ingest_noop_routes(self) -> None:
        """check_ingest_noop guards /ingest and route dispatchers match paths."""
        noop = tasks.BridgeEmailService.check_ingest_noop(
            {"EMAIL_DRAFT": [{"to": ["a@b.com"]}], "FILE": []}
        )
        self.assertIsNotNone(noop)
        assert noop is not None
        self.assertEqual(noop[0], 200)
        self.assertTrue(noop[1]["email_only_noop"])

        mixed = tasks.BridgeEmailService.check_ingest_noop(
            {"EMAIL_READ": [{"query": "x"}], "FILE": [("a.py", Path("a.py"), "x=1")]}
        )
        self.assertIsNone(mixed)

        handler = _FakeHandler(self.paths)
        self.assertFalse(tasks.BridgeEmailService.handle_get_route(handler, "/ping"))
        self.assertTrue(
            tasks.BridgeEmailService.handle_post_route(
                handler, "/email-draft", {"to": ["a@b.com"]}
            )
        )
        self.assertEqual(handler.sent[0][0], 403)

        oo = tasks.OoGranularityVerifier(PROJECTS_ROOT)
        orw = tasks.OrwStyleVerifier(PROJECTS_ROOT)
        mod_p = (
            PROJECT_ROOT / "lib" / "python" / "mxy" / "tasks" / "BridgeEmailService.py"
        )
        self.assertEqual(oo.verify_file(mod_p), [])
        self.assertEqual(orw.verify_file(mod_p), [])


if __name__ == "__main__":
    unittest.main()
