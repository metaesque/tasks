"""Bridge HTTP service for Mode B EMAIL_READ and human-gated EMAIL_DRAFT."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from mxy.core import mail  # AccountConfig, CredentialsStore, ImapClient, MimeCodec, OpsecGuard, ThreadCleaner
from mxy.core import workspace  # AtomicFileWriter

from .BridgeReadFilesService import BridgeReadFilesService
from .EmailDirectiveParser import EmailDirectiveParser
from .KvPadBuilder import KvPadBuilder
from .WorkspacePaths import WorkspacePaths


class BridgeEmailService:
    """Serves /email-accounts, /email-read (>12 KB coalescing), and /email-draft."""

    PACK_THRESHOLD_BYTES = 12_288
    EMAIL_DRAFTS_DIRNAME = ".email_drafts"
    SETUP_CMD = "python3 core/bin/init_mail_credentials.py --init"

    @classmethod
    def email_drafts_dir(cls, paths: WorkspacePaths) -> Path:
        """Return gitignored local .eml fallback directory under tasks/data/."""
        return paths.projects_root / "tasks" / "data" / cls.EMAIL_DRAFTS_DIRNAME

    @classmethod
    def check_ingest_noop(
        cls,
        blocks: Mapping[str, Any],
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        """Return 200 no-op payload when blocks hold only EMAIL_READ/DRAFT."""
        reads = list(blocks.get("EMAIL_READ") or ())
        drafts = list(blocks.get("EMAIL_DRAFT") or ())
        if not reads and not drafts:
            return None
        write_keys = (
            "FILE", "FILE_PART", "PATCH", "APPEND", "TODO", "REM",
            "ADD", "JSON", "RFQ", "MEM", "SPRINT_UPDATE",
        )
        if any(blocks.get(k) for k in write_keys):
            return None
        if drafts:
            msg = "Standalone [EMAIL_DRAFT] requires human-gated POST /email-draft."
        else:
            msg = "Standalone [EMAIL_READ] requires discovery POST /email-read."
        return 200, {
            "ok": True,
            "email_only_noop": True,
            "counts": {
                "EMAIL_READ": len(reads),
                "EMAIL_DRAFT": len(drafts),
            },
            "written_files": [],
            "touched_projects": [],
            "message": msg,
        }

    @classmethod
    def execute_email_accounts(
        cls,
        paths: WorkspacePaths,
        cred_path: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """List redacted mail accounts and credentials-file readiness."""
        _ = paths
        env = os.environ if environ is None else environ
        store = mail.CredentialsStore(cred_path=cred_path, environ=env)
        c_path = store.credentialsPath()
        if not c_path.exists():
            return 200, {
                "ok": True,
                "configured": False,
                "path": str(c_path),
                "default_account": "",
                "accounts": [],
                "setup_command": cls.SETUP_CMD,
            }
        try:
            raw = store.loadRaw(missing_ok=False)
            accounts = store.listAccounts()
        except Exception as exc:
            return 200, {
                "ok": True,
                "configured": False,
                "path": str(c_path),
                "default_account": "",
                "accounts": [],
                "error": str(exc),
                "setup_command": cls.SETUP_CMD,
            }
        return 200, {
            "ok": True,
            "configured": bool(accounts),
            "path": str(c_path),
            "default_account": str(raw.get("default_account") or ""),
            "accounts": accounts,
            "setup_command": cls.SETUP_CMD,
        }

    @classmethod
    def _extract_read_specs(
        cls,
        body: Mapping[str, Any],
    ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
        """Extract and validate one or more EMAIL_READ specs from request body."""
        specs: List[Dict[str, Any]] = []
        raw_text = body.get("raw_text")
        if isinstance(raw_text, str) and raw_text.strip():
            found, scan_errs = EmailDirectiveParser.scanRawBlocks(raw_text)
            if scan_errs:
                return None, str(scan_errs[0]["message"])
            read_blocks = [b for b in found if b["channel"] == "EMAIL_READ"]
            if not read_blocks:
                return None, "No [EMAIL_READ] block found in raw_text."
            for item in read_blocks:
                parsed, err = EmailDirectiveParser.parseReadJson(item["body"])
                if err is not None or parsed is None:
                    return None, err or "Invalid [EMAIL_READ] payload."
                specs.append(parsed)
            return specs, None
        raw_reqs = body.get("requests")
        if isinstance(raw_reqs, list) and raw_reqs:
            for item in raw_reqs:
                if not isinstance(item, Mapping):
                    return None, "Each item in 'requests' must be an object."
                parsed, err = EmailDirectiveParser.parseReadJson(json.dumps(dict(item)))
                if err is not None or parsed is None:
                    return None, err or "Invalid [EMAIL_READ] request item."
                specs.append(parsed)
            return specs, None
        direct = {
            k: body[k]
            for k in EmailDirectiveParser.ALLOWED_READ_KEYS
            if k in body
        }
        parsed, err = EmailDirectiveParser.parseReadJson(json.dumps(direct))
        if err is not None or parsed is None:
            return None, err or "Invalid [EMAIL_READ] payload."
        return [parsed], None

    @classmethod
    def _bound_header_rows(
        cls,
        headers: Sequence[Mapping[str, Any]],
        max_threads: int,
        max_messages: int,
    ) -> List[Dict[str, Any]]:
        """Bound indexed IMAP header rows by max_threads and max_messages."""
        selected: List[Dict[str, Any]] = []
        seen_threads: List[str] = []
        for row in headers:
            thrid = str(
                row.get("gm_thrid")
                or row.get("thrid")
                or row.get("thread_id")
                or row.get("x_gm_thrid")
                or row.get("uid")
                or ""
            )
            if thrid and thrid not in seen_threads:
                if len(seen_threads) >= max_threads:
                    continue
                seen_threads.append(thrid)
            selected.append(dict(row))
            if len(selected) >= max_messages:
                break
        return selected

    @classmethod
    def _fetch_single_read(
        cls,
        spec: Mapping[str, Any],
        cfg: Any,
        imap_factory: Optional[Callable[[], Any]],
        environ: Mapping[str, str],
    ) -> Dict[str, Any]:
        """Execute one read-only IMAP query and return cleaned redacted records."""
        client = mail.ImapClient(
            account=cfg,
            imap_factory=imap_factory,
            environ=environ,
        )
        imap = client.connect()
        try:
            headers = mail.ImapClient.indexHeaders(
                imap,
                spec["mailbox"],
                spec["query"],
            )
            bounded = cls._bound_header_rows(
                headers,
                int(spec["max_threads"]),
                int(spec["max_messages"]),
            )
            messages: List[Dict[str, Any]] = []
            if spec["mode"] == "headers":
                for row in bounded:
                    hdr_map = row.get("headers") if isinstance(row.get("headers"), Mapping) else {}
                    subj = str(row.get("subject") or hdr_map.get("subject") or "")
                    if spec["redact_tokens"] and subj:
                        subj, _ = mail.OpsecGuard.redactTokens(subj)
                    messages.append(
                        {
                            "uid": str(row.get("uid") or ""),
                            "thrid": str(row.get("gm_thrid") or row.get("thrid") or ""),
                            "from": str(row.get("from") or hdr_map.get("from") or ""),
                            "date": str(row.get("date") or hdr_map.get("date") or ""),
                            "subject": subj,
                        }
                    )
            elif bounded:
                uids = [str(r.get("uid") or "") for r in bounded if r.get("uid")]
                raw_by_uid = mail.ImapClient.fetchRawMessages(imap, uids)
                cleaner = mail.ThreadCleaner(
                    self_addrs=[cfg.email],
                    redact_tokens=bool(spec["redact_tokens"]),
                )
                for row in bounded:
                    uid_s = str(row.get("uid") or "")
                    raw_b = raw_by_uid.get(uid_s)
                    if raw_b is None:
                        continue
                    parsed = cleaner.parseMessage(
                        raw_b,
                        redact_tokens=bool(spec["redact_tokens"]),
                    )
                    if spec["redact_tokens"]:
                        parsed = mail.OpsecGuard.redactMessage(parsed)
                    parsed["uid"] = uid_s
                    parsed["thrid"] = str(
                        row.get("gm_thrid") or row.get("thrid") or row.get("thread_id") or ""
                    )
                    messages.append(parsed)
            return {
                "account": cfg.account_id,
                "email": cfg.email,
                "query": spec["query"],
                "mailbox": spec["mailbox"],
                "mode": spec["mode"],
                "matched_headers": len(headers),
                "returned_messages": len(messages),
                "messages": messages,
            }
        finally:
            mail.ImapClient.safeLogout(imap)

    @classmethod
    def _render_read_markdown(cls, results: Sequence[Mapping[str, Any]]) -> str:
        """Render read-only IMAP query results as zero-backtick Markdown."""
        lines: List[str] = ["### EMAIL_READ Discovery Results"]
        for idx, res in enumerate(results, 1):
            lines.append(
                f"\n#### Query {idx}: {res['query']} "
                f"(account={res['account']}, mailbox={res['mailbox']}, "
                f"messages={res['returned_messages']}/{res['matched_headers']})"
            )
            msgs = res.get("messages") or []
            if not msgs:
                lines.append("- No matching messages found.")
                continue
            for m_idx, msg in enumerate(msgs, 1):
                subj = str(msg.get("subject") or "(no subject)").replace("`", "")
                sender = str(msg.get("from") or msg.get("from_addr") or "").replace("`", "")
                date_s = str(msg.get("date") or "")
                body_s = str(
                    msg.get("delta_body")
                    or msg.get("plain_body")
                    or msg.get("full_body")
                    or ""
                ).strip()
                lines.append(
                    f"- Message {m_idx} (uid={msg.get('uid', '')}, "
                    f"thrid={msg.get('thrid', '')}): From {sender} | "
                    f"Date {date_s} | Subject {subj}"
                )
                if body_s:
                    lines.append(body_s.replace("`", ""))
        return "\n".join(lines).rstrip() + "\n"

    @classmethod
    def execute_email_read(
        cls,
        paths: WorkspacePaths,
        body: Mapping[str, Any],
        imap_factory: Optional[Callable[[], Any]] = None,
        cred_path: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        """Execute read-only IMAP discovery with >12 KB pack coalescing."""
        specs, err = cls._extract_read_specs(body)
        if err is not None or specs is None:
            return 422, {"ok": False, "error": err or "Invalid EMAIL_READ."}
        env = os.environ if environ is None else environ
        results: List[Dict[str, Any]] = []
        for spec in specs:
            try:
                cfg = mail.AccountConfig.loadAccount(
                    account_id=spec["account"] or None,
                    cred_path=cred_path,
                    environ=env,
                    fallback_env=True,
                )
            except (FileNotFoundError, PermissionError, KeyError, ValueError) as exc:
                return 400, {
                    "ok": False,
                    "error": f"{exc} Run: {cls.SETUP_CMD}",
                    "setup_command": cls.SETUP_CMD,
                }
            try:
                results.append(cls._fetch_single_read(spec, cfg, imap_factory, env))
            except Exception as exc:
                return 502, {"ok": False, "error": f"IMAP read failed: {exc}"}

        md_text = cls._render_read_markdown(results)
        raw_bytes = len(md_text.encode("utf-8"))
        threshold = int(body.get("pack_threshold_bytes") or cls.PACK_THRESHOLD_BYTES)
        if raw_bytes <= threshold:
            return 200, {
                "ok": True,
                "packed": False,
                "total_bytes": raw_bytes,
                "query_count": len(results),
                "results": results,
                "reply_markdown": md_text,
                "file_specs": [],
            }

        scope_hint = str(body.get("chat_scope") or body.get("session_id") or "email")
        pack_name = BridgeReadFilesService.format_scoped_pack_filename(
            "email_read",
            md_text,
            turn_number=body.get("turn_number"),
            scope_hint=scope_hint,
        )
        padded, file_pad = KvPadBuilder.append_eof_pad_to_text(
            md_text,
            file_id=1,
            file_name=pack_name,
        )
        raw_packs_dir = paths.packs_dir
        packs_dir = raw_packs_dir() if callable(raw_packs_dir) else raw_packs_dir
        packs_dir.mkdir(parents=True, exist_ok=True)
        pack_path = packs_dir / pack_name
        workspace.AtomicFileWriter.writeTextAtomic(pack_path, padded)
        pack_rel = paths.format_rel(pack_path)
        padded_bytes = len(padded.encode("utf-8"))
        spec_entry = {
            "name": pack_name,
            "rel_path": pack_rel,
            "content": padded,
            "mime_type": "text/plain",
            "bytes": padded_bytes,
            "file_pad": file_pad,
        }
        summary = (
            f"### EMAIL_READ Discovery Results (packed into {pack_name}, "
            f"{padded_bytes:,} bytes across {len(results)} query block(s))\n"
            f"- Attached pack: {pack_rel}\n"
        )
        return 200, {
            "ok": True,
            "packed": True,
            "pack_name": pack_name,
            "pack_rel_path": pack_rel,
            "total_bytes": raw_bytes,
            "packed_bytes": padded_bytes,
            "query_count": len(results),
            "results": results,
            "file_pad": file_pad,
            "file_specs": [spec_entry],
            "reply_markdown": summary,
        }

    @classmethod
    def _extract_draft_spec(
        cls,
        body: Mapping[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Extract and validate one EMAIL_DRAFT payload from request body."""
        if isinstance(body.get("raw_text"), str) and body["raw_text"].strip():
            found, scan_errs = EmailDirectiveParser.scanRawBlocks(body["raw_text"])
            if scan_errs:
                return None, str(scan_errs[0]["message"])
            draft_blocks = [b for b in found if b["channel"] == "EMAIL_DRAFT"]
            if not draft_blocks:
                return None, "No [EMAIL_DRAFT] block found in raw_text."
            return EmailDirectiveParser.parseDraftJson(draft_blocks[0]["body"])
        raw_draft = body.get("draft")
        if isinstance(raw_draft, Mapping):
            return EmailDirectiveParser.parseDraftJson(json.dumps(dict(raw_draft)))
        direct = {
            k: v
            for k, v in body.items()
            if k not in {
                "human_confirmed", "auto_yolo", "session_id",
                "tab_id", "chat_scope", "raw_text", "draft",
            }
        }
        return EmailDirectiveParser.parseDraftJson(json.dumps(direct))

    @classmethod
    def execute_email_draft(
        cls, paths: WorkspacePaths, body: Mapping[str, Any],
        imap_factory: Optional[Callable[[], Any]] = None, cred_path: Optional[Path | str] = None,
        environ: Optional[Mapping[str, str]] = None
    ) -> Tuple[int, Dict[str, Any]]:
        """Stage a human-confirmed RFC 5322 email into IMAP Drafts or .eml."""
        if body.get("auto_yolo"):
            return 403, {
                "ok": False,
                "error": "EMAIL_DRAFT is strictly human-gated and forbidden under YOLO.",
            }
        if body.get("human_confirmed") is not True:
            return 403, {
                "ok": False,
                "error": "EMAIL_DRAFT requires explicit human_confirmed=true from an operator click.",
            }
        spec, err = cls._extract_draft_spec(body)
        if err is not None or spec is None:
            return 422, {"ok": False, "error": err or "Invalid EMAIL_DRAFT payload."}

        env = os.environ if environ is None else environ
        stage_mode = spec["stage_mode"]
        cfg: Optional[Any] = None
        try:
            cfg = mail.AccountConfig.loadAccount(
                account_id=spec["account"] or None,
                cred_path=cred_path,
                environ=env,
                fallback_env=True,
            )
        except (FileNotFoundError, PermissionError, KeyError, ValueError) as exc:
            if stage_mode != "eml":
                return 400, {
                    "ok": False,
                    "error": f"{exc} Run: {cls.SETUP_CMD}",
                    "setup_command": cls.SETUP_CMD,
                }

        sender_email = cfg.email if cfg is not None else "draft@localhost"
        from_hdr = cfg.senderHeader() if cfg is not None else sender_email
        codec = mail.MimeCodec(sender_email=sender_email)
        plain_body = mail.MimeCodec.stripMd(spec["body_md"])
        html_body = codec.markdownToHtml(spec["body_md"])
        try:
            mail.OpsecGuard.checkOutbound(
                spec["forbidden_terms"],
                subject=spec["subject"],
                plain_body=plain_body,
                html_body=html_body,
                context_label="EMAIL_DRAFT",
            )
        except ValueError as exc:
            return 422, {"ok": False, "error": f"OPSEC check failed: {exc}"}

        msg_dto = {
            "from_addr": from_hdr,
            "from": from_hdr,
            "sender": from_hdr,
            "to": ", ".join(spec["to"]),
            "cc": ", ".join(spec["cc"]),
            "subject": spec["subject"],
            "plain_body": plain_body,
            "html_body": html_body,
            "in_reply_to": spec["in_reply_to"] or None,
            "references": " ".join(spec["references"]) or None,
        }
        mime_msg = mail.MimeCodec.buildMessage(msg_dto)
        drafts_dir = cls.email_drafts_dir(paths)
        drafts_dir.mkdir(parents=True, exist_ok=True)
        slug = spec["slug"] or "email_draft"
        client = mail.ImapClient(
            account=cfg,
            imap_factory=imap_factory,
            fallback_dir=drafts_dir,
            environ=env,
        )
        try:
            if stage_mode == "eml":
                staged = client.stageEml(mime_msg, slug=slug, out_dir=drafts_dir)
            else:
                staged = client.stageDraft(
                    mime_msg,
                    slug=slug,
                    fallback_dir=drafts_dir,
                    allow_fallback=(stage_mode == "imap_or_eml"),
                )
        except Exception as exc:
            return 502, {"ok": False, "error": f"Draft staging failed: {exc}"}

        eml_raw = staged.get("eml_path") or staged.get("path") or ""
        eml_rel = (
            paths.format_rel(Path(eml_raw))
            if eml_raw and Path(eml_raw).exists()
            else str(eml_raw)
        )
        return 200, {
            "ok": True,
            "human_confirmed": True,
            "account": cfg.account_id if cfg is not None else (spec["account"] or "local"),
            "to": spec["to"],
            "cc": spec["cc"],
            "subject": spec["subject"],
            "stage_mode": stage_mode,
            "staged_via": staged.get("backend") or staged.get("mode") or stage_mode,
            "eml_path": eml_rel,
            "receipt": staged,
        }

    @classmethod
    def handle_get_route(
        cls,
        handler: Any,
        route: str,
        query_params: Optional[Mapping[str, Sequence[str]]] = None,
        origin: str = "",
    ) -> bool:
        """Dispatch GET /email-accounts on HodoBridgeHandler."""
        _ = query_params
        if route != "/email-accounts":
            return False
        status, payload = cls.execute_email_accounts(handler.paths)
        handler._send_json(status, payload, origin)
        return True

    @classmethod
    def handle_post_route(
        cls,
        handler: Any,
        route: str,
        body: Mapping[str, Any],
        origin: str = "",
        req_session_id: Any = None,
        req_tab_id: Any = None,
        req_chat_scope: Any = None,
    ) -> bool:
        """Dispatch POST /email-read and POST /email-draft on HodoBridgeHandler."""
        if route not in ("/email-read", "/email-draft"):
            return False
        enriched = dict(body or {})
        if req_session_id and not enriched.get("session_id"):
            enriched["session_id"] = req_session_id
        if req_tab_id is not None and "tab_id" not in enriched:
            enriched["tab_id"] = req_tab_id
        if req_chat_scope and not enriched.get("chat_scope"):
            enriched["chat_scope"] = req_chat_scope
        if route == "/email-read":
            status, payload = cls.execute_email_read(handler.paths, enriched)
        else:
            status, payload = cls.execute_email_draft(handler.paths, enriched)
        handler._send_json(status, payload, origin)
        return True
