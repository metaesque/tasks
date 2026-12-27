# todo Architectural Decisions & Evaluated Options

Owner: Wade Holst, PhD (Metaxy Research Inc.)
Scope: Durable rationale, Tracked vs. Gitignored governance, and rejected
options for the MetaClaw todo capture router and GemClaw companion bridge.

## D-TODO-01: Request-Tagged a..Z| Output Multiplexing & gemclaw-serve Aliases

- Context: Concurrent multi-tab GemX sprint, probe, ingest, REPL, and sharded
  test runs previously interleaved raw stdout lines on the 127.0.0.1:8766
  bridge console without per-request correlation.
- Chosen Option: Introduce BridgeRequestLogFormatter allocating monotonic
  request numbers #N mapped onto a 52-slot letter cycle ('a'..'z', 'A'..'Z'),
  propagating ContextVar and worker-thread wrappers so every active action
  emits '[gemclaw-req #N {letter} START ...]' and 'DONE' banners and prefixes
  every stdout line with '  {letter}| ' on newline boundaries while keeping
  /ping, /status, OPTIONS, and empty queue peeks silent. Expose gemclaw-serve
  and gemx-bridge targets alongside todo/bin/gemx_bridge.py while retaining
  hodo-serve as a 100% backward-compatible alias.
- Evaluated & Rejected Options:
  - Per-thread numeric PID/TID prefixes: Rejected because ThreadPoolExecutor
    shard workers spawn child threads that would split one logical /run-tests
    or /ingest action across unrelated tags instead of inheriting the parent
    request's single letter.
  - Buffering entire request stdout until completion: Rejected because 180s
    unit-test suites and live [EXEC] commands require real-time streaming
    visibility inside Emacs M-x shell.

## D-TODO-02: First-Class .gitignore Governance & GitignoreHygieneVerifier

- Context: Transient companion queues, execution logs, symbol indexes, and
  host-only secrets in todo/data/ accumulated untracked git noise and risked
  accidental credential commits across multi-project sprints.
- Chosen Option: Reconcile root .gitignore, todo/.gitignore, and
  gemx/.gitignore, wire GitignoreHygieneVerifier into SeatbeltTestRunner static
  checks using git check-ignore --no-index --stdin (with pure-Python fallback
  in non-git temp dirs), and require every sprint Blueprint and
  {AGENTS,DESIGN,DECISIONS}.md update to classify new files as Tracked vs.
  Gitignored:
  - Tracked Artifacts: Source classes under todo/lib/, CLI scripts under
    todo/bin/ (including gemx_bridge.py), 1:1 unit tests under todo/tests/,
    governance docs under todo/docs/, Makefiles, and .gitignore policies.
  - Gitignored Artifacts: Secrets (todo/data/.exec_auth_token,
    todo/data/.gcloud_probe_ro/, .env*), transient bridge/runner state
    (.composer_queue/, .exec_queue/, .exec_logs/, .packs/, .partial_files/,
    .quarantine*/, .test_runs/, .tokenizers/, .sync_todos_state.json,
    last_test_output.txt, last_test_run.json, pending_sprint_launch.json,
    symbol_index.json, ui_snapshots/), personal Takeout/CAS mirrors
    (qs/data/{account,intermediary,gemini,local_cas_archive}/), regenerable
    bundles (*_bundle*.txt, *_data.txt), and OS/editor backups (*.bak, *.tmp).
- Evaluated & Rejected Options:
  - Blanket todo/data/* ignore rule: Rejected because curated checklists,
    sprint ledgers, or explicit tracked fixtures can reside in project data/
    subtrees; explicit transient/secret rules plus unmasked bin/, lib/, and
    tests/ probes provide exact fail-closed verification.
  - Plain git check-ignore without --no-index: Rejected because legacy tracked
    files in .git/index cause git check-ignore to return non-ignored until
    untracked manually, whereas --no-index verifies the .gitignore ruleset
    deterministically inside read-only sandboxes.

## D-TODO-03: Cross-OS OsPlatformAdapter & CapabilityDiscoveryService

- Context: External collaborators testing GemClaw on Windows and Linux hit
  macOS-only assumptions (/usr/bin/sandbox-exec, pbpaste/pbcopy, osascript,
  POSIX os.killpg, start_new_session, pipe select, and hard wmc.qs imports).
- Chosen Option: Encapsulate OS detection, macos-seatbelt-ro vs. linux-bwrap-ro
  vs. windows-ast-ro (pure-Python AST read-only inline code validator plus
  SYSTEMROOT/COMSPEC/PATHEXT/TEMP env preservation), Windows
  CREATE_NEW_PROCESS_GROUP + CTRL_BREAK_EVENT + taskkill termination, cross-OS
  clipboard and editor argv resolution inside OsPlatformAdapter, and expose
  CapabilityDiscoveryService on GET /capabilities with lazy wmc.qs imports in
  GeminiChatArchiveService.
- Evaluated & Rejected Options:
  - Disabling probe safety checks entirely on Windows: Rejected because AST
    inspection of inline Python snippets plus allowlisted read-only binaries
    blocks file writes, subprocess spawns, and network mutations without
    requiring third-party Windows kernel drivers.
  - Hard-requiring all sibling repositories at import time: Rejected because
    standalone GemClaw installations must boot cleanly with only common, todo,
    gemx, and config present.

## D-TODO-04: Twelve-Modality Execution Taxonomy & Turn-0 Pushback Gate

- Context: Root AGENTS.md Section 5 and preset prompts previously presented a
  binary choice between <= 6-file direct Mode B edits and multi-batch LLM
  SPRINTs. Consequently, Mission Control streamed ~400+ historical batches of
  homomorphic syntax, import, and rename refactors through autoregressive LLM
  output tokens, paying repeated 50k-250k KV prefill burn, per-batch Seatbelt
  test latency, stochastic 422 repair churn, and multi-tab browser IPC overhead.
- Chosen Option: Adopt the 12-modality execution taxonomy in todo/docs/DESIGN.md
  Section 3 and enforce a Turn-0 Modality Selection & Pushback Gate across
  AGENTS.md, chat_presets.json, sprint_recon.md, and sprint_plan.md. Whenever a
  task touches > 6 files or exhibits high structural repetition, agents must
  evaluate Transactional Scripts (--dry-run/--stage/--commit), AST/CST Codemods,
  Verifier --fix modes, Hybrid Codemod+Tail, Declarative Codegen, and Local-Farm
  Map-Reduce first, pushing back against file-streaming SPRINTs unless > 50% of
  touched files require novel cross-module control flow. Pair prospective gating
  with a retrospective qs modality auditor (make -C qs modality-audit).
- Evaluated & Rejected Options:
  - Pure multi-batch LLM sprints for homomorphic refactors: Rejected because
    25-80 sequential LLM batches waste hours and quota on work an AST codemod
    or transactional script executes deterministically in < 3 seconds with a
    single transactional test gate.
  - Unchecked single-pass --apply scripts without staging: Rejected in favor of
    --dry-run (in-memory syntax/invariant checks), --stage (TOCTOU SHA-256 guard
    + test gate with automatic rollback), and --commit finalization.

## D-TODO-05: Federated Work-Item Cards & Hybrid Python-LLM Portfolio Solver

- Context: Storing 90+ mixed architecture specs, bug reports, Takeout stream
  plans, and design explorations inside a single 218 KB config/SPRINTS_BACKLOG.md
  file biased every prompt toward sprints, consumed ~55k tokens per triage read,
  and created 409 merge contention, while the per-project GitHub repository
  split (public Apache-2.0 metaesque vs. private metawade) requires strict OPSEC
  isolation between public engine roadmaps and private venture/personal tasks.
- Chosen Option: Migrate from monolithic sprint-named backlog files to neutral
  Work Items stored as structured Markdown cards (machine-parsed key-value
  header bullets + full institutional-memory Markdown sections) across federated
  roots: private config/work/active/{general,PROJECT}/{ID}.md by default plus
  optional OPSEC-verified PROJECT/docs/work/active/{ID}.md inside standalone
  repos, indexed into a compact router table and scheduled via a two-stage
  pipeline (deterministic Python Maximum-Weight Independent Set lock/modality
  solver feeding bounded candidate packs to Project Mission Control for semantic
  deduplication, re-architecting, and 4-slot concurrent launcher dispatch).
- Evaluated & Rejected Options:
  - Keeping one monolithic WORK_BACKLOG.md file: Rejected because loading 200+
    KB of unrelated specs on triage turns immediately pushes Mission Control
    sessions past the 180k-token attention sweet spot.
  - Pure JSON per-item files (config/work/*.json): Rejected because multi-
    paragraph root-cause analyses, math proofs, and rejected-option rationales
    are error-prone to edit and diff as escaped JSON strings compared to native
    80-column Markdown cards with a strict key-value header block.
  - Storing all per-project work cards exclusively inside PROJECT/docs/work/:
    Rejected as an OPSEC hazard because private personal or HCIP-coupled tasks
    targeting public Apache-2.0 engines (qs, common, todo/metativity, rfq) must
    remain in private config/work/ rather than leaking into public git history.

## D-TODO-06: Sub-180k Episode Rotation, Client Compaction, & Direct GCal Sync

- Context: Empirical 2025-2026 long-context evaluations (including Chroma
  Context Rot benchmarks on coherent same-domain haystacks and multi-hop agent
  compaction studies) alongside workspace telemetry show reasoning degradation
  above ~170k-200k tokens, sharp > 200k quota/cost step-ups, destructive Turn-1
  AGENTS.md eviction under provider FIFO compaction, and compounding recall loss
  across multi-hop recursive prose summaries. Separately, static .ics calendar
  exports required manual import steps unsuitable for a Google-Calendar-only
  operator workflow.
- Chosen Option: Run interactive Mission Control and R&D sessions as focused
  episodes rotated proactively at ~160k-180k tokens; pin verbatim Tier-0
  governance routers (AGENTS.md, profile, WORKSPACE_CLI.md, docs/AGENTS.md) on
  every clean-tab seed; persist discovered rules and falsified hypotheses
  immediately to DESIGN.md, DECISIONS.md, and 6-Block Lossless Handoff Capsules
  (reserving de-bloated qs transcript.md attachments strictly for 1-turn post-
  compaction rescue rather than extended chatting in compacted tabs); and sync
  scheduled DAG tasks and HCIP/haysinnovation.ca ticklers directly to Google
  Calendar API v3 via idempotent payload-hashed upsert and stale-event pruning
  in GcalSyncer.
- Evaluated & Rejected Options:
  - Pushing interactive chats to 700k-850k tokens: Rejected due to coherent-
    haystack softmax dilution, stale mid-chat code slices, and > 200k quota
    drain.
  - Multi-hop recursive prose-only chat summaries: Rejected because lossy
    prose-only chaining drops exact SHA receipts, rejected options, and negative
    constraints after ~5-6 hops and busts prefix caches.
  - Static .ics file export as primary calendar workflow: Superseded by direct
    OAuth2 Google Calendar API v3 upsert and pruning on dedicated secondary
    calendars.
