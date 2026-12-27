# todo Agent Directives

Agents modifying todo MUST enforce these project-specific invariants:

- Southbound Gateway, Multiplexed Logs, & Zero-CWD Paths: todo powers the
  DAG/calendar CLI (tasks/bin/sync_todos.py) and the localhost companion bridge
  (tasks/bin/chatx_bridge.py via gemclaw-serve, gemx-bridge, and alias
  hodo-serve on 127.0.0.1:8766). Route active HTTP, REPL, probe, exec, and
  test stdout through BridgeRequestLogFormatter ('a'..'Z' line prefixes with
  silent /ping, /status, and idle queue peeks) and anchor all paths via
  WorkspacePaths with zero Path.cwd() dependence.
- Heredoc-Safe CLI Orchestrator: Maintain zero literal backslashes, backticks,
  or dollar signs inside tasks/bin/sync_todos.py (use chr(92) and chr(96)
  constants) and delegate stateful logic to cohesive mxy.tasks classes.
- Atomic Writes, Lazy Bundling, & Pre-Flight Quarantine: Validate Mode B
  FILE, FILE_PART, PATCH, APPEND, MEM, RFQ (and JSON), EXEC, READ, PROBE,
  EMAIL_READ, EMAIL_DRAFT, FORM, ATTACH, SPRINT, and SPRINT_UPDATE channels
  before mutating disk. Unpack failed captures into session-sharded
  tasks/data/.quarantine/ without renaming downloads to .done, and defer
  multi-megabyte bundle rebuilds out of /ingest.
- Mode B Email Bridge & No-Op Ingest Guard: Route GET /email-accounts,
  POST /email-read (read-only IMAP coalescing > 12 KB results into a single
  pack), and POST /email-draft (human-gated IMAP Drafts or local .eml staging
  with zero SMTP sending) through BridgeEmailService. Treat standalone
  EMAIL_READ and EMAIL_DRAFT payloads as safe no-ops on POST /ingest, and load
  IMAP credentials exclusively from 0600 ~/.config/mxy/mail_credentials.json.
- Tracked vs. Gitignored Hygiene: Classify every new artifact in Blueprints
  and DESIGN/DECISIONS.md as Tracked vs. Gitignored, update root .gitignore
  and tasks/.gitignore alongside new runtime, queue, log, .email_drafts/,
  *.eml, or secret paths in tasks/data/, and keep GitignoreHygieneVerifier
  green without masking bin/, lib/, or tests/.
- Cross-OS Isolation, Sibling Discovery, & OO Ratchet: Route OS-specific
  sandboxes (macOS Seatbelt, Linux bubblewrap, Windows AST read-only checks),
  process groups, clipboards, and editor launches through OsPlatformAdapter,
  probe optional siblings (qs, rfq/metacomm, audiox/metaudio, hcip) via
  CapabilityDiscoveryService (GET /capabilities) with graceful fallbacks when
  absent, and enforce OoGranularityVerifier and 1:1 TestClass parity.
