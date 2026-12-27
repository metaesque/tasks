# MetaClaw todo Project Design

## 1. Purpose and Problem Statement

Large-scale engineering and community initiatives built collaboratively with AI
agents suffer from six recurring bottlenecks: copy-paste truncation when moving
files out of chat interfaces, manual turn-by-turn orchestration across
multi-batch code sprints, blind speculative code edits during bug triage, manual
bundle/pack assembly when handing work to a fresh chat tab, duplicate or
unscheduled action items buried in prose, and state drift between local disk and
an LLM's KV cache.

The todo project (sync_todos.py, aliased as hodo) provides the extended capture
router, optional HodoBridgeHandler plugin for ChelaX Server (with
tasks/bin/chatx_server.py acting as a thin deprecation forwarder to
chatx/bin/chatx_server.py), Seatbelt-jailed test and PROBE executor, ATTACH
multi-file packer, project bundler, O(Projects) workspace index stitcher, and
topological DAG scheduler.

## 2. Core Capabilities

* **Universal 5-Backtick Capture, SPRINT, PROBE, and ATTACH:** Ingests
  ~/Downloads, --clipboard, --file, or live 127.0.0.1:8766 payloads across
  FILE, FILE PART=k/N, PATCH, APPEND, MEM, JSON/RFQ, TODO, REM, ADD, PROBE,
  ATTACH, SPRINT, and SPRINT_UPDATE channels with base-SHA (409) and scoped
  control-plane/AST (422) gates. Acts as an optional plugin discovered by
  mxy.chatx.server.TodoPluginHook so gemx operates standalone when todo is not
  installed.
* **Fast O(Projects) Workspace Index Stitching:** WorkspaceDocStitcher decouples
  per-project doc generation from root WORKSPACE_INTERFACE.md and
  WORKSPACE_INVENTORY.md assembly. Invoking bundle_project.py --interface-only
  on a target project refreshes only that project's docs (skipping unchanged
  trees via IncrementalIndexCache unless --force is passed) and stitches root
  WORKSPACE_* files in under 0.5s by pure file concatenation of existing
  sibling docs with deterministic Table of Contents and project glue banners.
* **Seatbelt Test Jail and Autonomous POST /pack Bundling:** Executes
  run_tests.py and static verifiers inside macOS sandbox-exec
  (SeatbeltTestRunner), expands @bundle* and @data shorthands, and flattens
  nested METACLAW archives into tasks/data/.packs/.
* **Stakeholder Contact Upsert and DAG Scheduling:** Forwards JSON/RFQ
  contacts_to_upsert and facts_extracted into mxy.mail shards and renders
  offline inline-SVG DAG/Gantt dashboards plus .ics feeds.

## 3. Project Mission Control & Twelve Execution Modalities

MetaClaw generalizes workspace orchestration beyond multi-batch LLM code sprints
into Project Mission Control, separating orthogonal work-item kinds (idea,
design, bug, feature, refactor, corpus, ops) from twelve execution modalities
selected by semantic ambiguity, AST/path homomorphism, and file blast radius:

* **Direct Single-Turn Mode B Patch (1-6 files, <= 25-35 KB):** Default path for
  localized bug fixes, small features, and prompt or config adjustments without
  spawning worker tabs.
* **Transactional Host Migration Script (--dry-run / --stage / --commit):**
  Idempotent Python CLI scripts for regular path, schema, or literal migrations
  across 10-1,500+ files with in-memory syntax checks on --dry-run, SHA-256
  TOCTOU verification plus unit-test auto-rollback on --stage, and finalization
  on --commit.
* **Reusable AST / CST Codemod Engine (core/bin/codemod_style.py):**
  Deterministic Python ast/tokenize and JS syntax-tree transforms for Option 1B
  renames, module-qualified imports, single-SUT test renames, and package moves.
* **Hybrid Codemod-First + LLM-Tail (2-3 turns total):** Turn 1 builds and tests
  a deterministic codemod transforming ~90-95% of regular sites and emitting a
  residual manifest; Turn 2 applies LLM reasoning strictly to the ~5-10%
  flagged dynamic or semantic edge cases.
* **Declarative Single-Source-of-Truth + Deterministic Codegen:** Schema and
  catalog compilers (sync_vendor.py, sync_prompts.py, model_tiers.json, proto3)
  projecting one canonical source across downstream consumers in under 1 second.
* **Verifier-Driven Autofixers (Verifier --fix Modes):** Deterministic local
  autofix flags on style, test-anchor, prompt-DRY, and Markdown 80-col hygiene
  verifiers eliminating 1-2 LLM repair turns per mechanical violation.
* **Architectural Indirection & Config Parameterization:** Upfront extraction of
  shared Paths, project.json, or base-class seams across 2-8 core files to
  prevent future O(N) cross-codebase sweeps.
* **Headless Local-Farm Map-Reduce (spark1 + spark2 256 GB Pool):** Stateless
  per-file worker pools on local open-weight models gated by immediate AST and
  1:1 Seatbelt unit tests at zero browser-tab or Gemini Web quota cost.
* **Ingest-Time Canonicalizing Filters:** Server-side normalizers in
  HodoBridgeHandler /ingest repairing benign LLM surface quirks (duplicate
  slash/gear headers, trailing whitespace) without 422 quarantine churn.
* **Differential Shadow Harnesses:** Equivalence runners asserting
  legacy_fn(x) == new_fn(x) across real corpus fixtures prior to parser or
  monolith cutovers.
* **Inverted Script-Driven AST Micro-Calls:** Deterministic Python outer loops
  dispatching bounded method slices from symbol_index.json to a model, splicing
  via SymbolPatchApplier, and running 1:1 unit tests immediately.
* **Pure Multi-Batch LLM Sprint (7-35 files of Novel Logic):** Reserved for
  genuinely novel cross-module state machines, UI flows, or protocols where
  more than half of touched files require bespoke architectural synthesis.

## 4. Federated Work-Item Portfolio & Two-Stage Solver

To eliminate the ~55k-token context tax and 409 edit contention of a single
monolithic backlog file while respecting OPSEC boundaries across public
Apache-2.0 (metaesque) and private (metawade) per-project Git repositories, work
items use structured per-item Markdown cards across two federated roots:

* **Private Umbrella Root (config/work/active/{general,PROJECT}/{ID}.md):**
  Default home for cross-project initiatives, incubating new-project ideas, and
  private or venture-coupled items touching public engines.
* **Optional Repo-Local Root (PROJECT/docs/work/active/{ID}.md):** Auto-scanned
  root for self-contained, single-project cards verified OPSEC-clean for that
  repository's standalone git history.
* **Two-Stage Programmatic + LLM Triage:** A deterministic Python portfolio
  solver parses card metadata headers (id, kind, status, touch_projects, after,
  hold_until, urgency, impact, est_files, homomorphism, ambiguity, modality),
  expands transitive vendor-sync and SSoT project locks alongside live bridge
  leases, enforces deterministic Turn-0 modality pushback rules, and solves
  Maximum-Weight Independent Set packing for N concurrent conflict-free slots
  before Project Mission Control performs semantic deduplication, grooming, and
  modality-specific launcher dispatch.

## 5. Sub-180k Episode Topology & Artifact Hygiene

* **Focused <= 160k-180k Token Episodes:** Interactive Mission Control and
  design sessions rotate proactively around 160k-180k tokens (ahead of coherent-
  haystack attention dilution, the 200k long-context quota cliff, and provider
  FIFO eviction of Turn-1 governance), pinning Tier-0 governance routers
  verbatim and persisting durable state into DESIGN.md, DECISIONS.md, and
  6-Block Lossless Handoff Capsules.
* **Tracked vs. Gitignored Portfolio & Calendar Artifacts:** Track structured
  work cards and indexes (config/work/active/**/*.md,
  config/work/completed/**/*.md, config/WORK_ARCHITECTURE.md,
  config/WORK_INDEX.md, config/WORK_COMPLETED.md, and OPSEC-clean
  PROJECT/docs/work/**/*.md). Keep generated modality/forensic ledgers
  (qs/data/bundles/sprint_modality_ledger.jsonl,
  qs/data/bundles/sprint_modality_audit.md) and OAuth Google Calendar tokens
  (~/.config/hcip/gcal_credentials.json, ~/.config/hcip/gcal_token.json)
  strictly gitignored or outside workspace repositories.
