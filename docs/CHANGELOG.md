# todo Changelog

## Sprint SPRINT-DIGEST - 2026-12-24

- **Workspace CLI Command Indexer (WorkspaceCliIndex):** Added
  WorkspaceCliIndex with 1:1 TestWorkspaceCliIndex parsing WORKSPACE_CLI.md
  installed wrappers, root and shared Make targets, and per-project scripts to
  resolve sprint changes into exact deduplicated runnable CLI and Make commands.
- **Operator Feature Digest Compiler (SprintFeatureDigestCompiler):** Added
  SprintFeatureDigestCompiler with 1:1 TestSprintFeatureDigestCompiler scanning
  COMPLETED sprint ledgers (--days, --since, --until, -n, --project) alongside
  sibling docs/CHANGELOG.md files to render <= 80-col zero-backtick operator
  guides and write optional gitignored todo/data/RECENT_FEATURES.md atomically.
- **Sprint Digest CLI & Zero-Variable Make Target (gemx_sprint.py,
  todo/Makefile):** Wired gemx_sprint.py digest (exposed via sprint digest, wmc
  sprint digest, and chelax sprint digest) and zero-variable make -C todo
  sprint-digest, and added RECENT_FEATURES.md rules to root and todo .gitignore
  files.

## Sprint TEST-BATCH-FAST - 2026-12-22

- **Warm Multi-Class Python & Parallel LPT JS Test Shards (TestClassScheduler,
  ProjectTestShardRunner):** Added MIN_SHARD_WORK_US warm-worker coalescing and
  fast sibling-class co-location in TestClassScheduler.scheduleLptShards plus
  TestClassScheduler.scheduleJsShards; wired ProjectTestShardRunner to execute
  multiple LPT-scheduled Python TestClasses per warm worker and shard Node.js
  Test*.js suites across bounded parallel workers while persisting EMA class
  durations in class_timings.json.
- **CLI --affected and --slowest N Reporting (CliTestPlanner, run_tests.py):**
  Added CliTestPlanner with 1:1 TestCliTestPlanner and wired --affected
  REL_PATH filtering (via IncrementalTestImpactResolver with automatic project
  inference and safe full-suite escalation notices) plus --slowest N <= 80-col
  ranked timing reports into todo/bin/run_tests.py.
- **Sub-2s /archive-chat Commit with Async Coalesced Refresh
  (ArchiveRefreshQueue, GeminiChatArchiveService):** Extracted single-flight
  ArchiveRefreshQueue (wmc-archive-refresh) with 1:1 TestArchiveRefreshQueue
  and updated frozen monolith GeminiChatArchiveService (0 net line growth) so
  POST /archive-chat commits Write-If-Missing mirror files synchronously under
  get_chat_lock and coalesces heavy IntermediaryStore, ChatCatalogHeaderCache,
  and digest rebuilds asynchronously off the HTTP thread.

## Sprint CHELAX-PACK-MIME - 2026-12-19

- **MIME-Safe Text Attachment Normalization (AttachmentMime,
  BridgePackSpecBuilder, BridgeRawFileService, BridgePackAndWorkspaceRoutes):**
  Added AttachmentMime with 1:1 TestAttachmentMime normalizing all UTF-8
  source, config, shell, Lisp, Org, log (.el, .sh, .bash, .zsh, .org, .meta,
  .log, .jsonl, .toml, .yaml, .yml, .sql, .proto, .mk, .conf, .ini, Makefile,
  .gitignore, and extensionless UTF-8 text files) to text/plain while
  preserving exact original filenames and keeping canonical binary MIME types
  for pdf, png, jpg, zip, gz, audio, and video across /pack, /read-file, and
  /raw-file. Omitted localPath on OS-sniff-prone text suffixes in
  BridgePackSpecBuilder so browser uploads always inject explicit text/plain.
- **Self-Documenting & Digest-Verified Pack Unpacking (PackCodec,
  WorkspaceTreeScanner, scan_workspace.py):** Added PackCodec with 1:1
  TestPackCodec and delegated WorkspaceTreeScanner pack/header/text-extension
  logic (reducing WorkspaceTreeScanner line count below its baseline). Every
  METACLAW MULTI-FILE PACK header now documents both the WMC CLI unpack
  command and a copy-pasteable standalone Python 3 stdlib unpack command.
  Added lossless verbatim packing and --unpack, --dry-run, and --verify-only
  to todo/bin/scan_workspace.py (with TestScanWorkspaceCli) enforcing strict
  path-traversal/symlink rejection and verify-all-before-write line, byte,
  and 12-hex SHA-256 verification.

## v1.13.49 - 2026-12-19 (Sprint AUTO-ARCHIVE)

- **O(1) Archived-Turn Lookup & Scope-Sync Hydration (ArchiveTurnStatusLookup,
  GeminiChatArchiveService, BridgeSessionAndLeaseRoutes,
  BridgeStatusSnapshotBuilder):** Added ArchiveTurnStatusLookup with 1:1
  TestArchiveTurnStatusLookup consuming read-only qs ChatMirrorStore
  archivedTurnNums and hudTurnStatus via lazy optional wmc.qs loading while
  union-merging in-flight saving_turns from _PENDING_TURNS; enriched
  /archive-turn, /archive-chat, POST /session-sync, and GET /status with
  archived_turns, saving_turns, and archive_status without modifying qs/ or
  exceeding GeminiChatArchiveService line headroom.
- **Lockstep v1.13.49:** Bumped HodoBridgeHandler.BRIDGE_VERSION and
  todo/project.json in atomic lockstep to v1.13.49.

## v1.13.46 - 2026-12-17

- **HUD Quota Fetch, /usage Exclusion, Compact Rail, & Resilience Pairing
  (Sprint HUD-QUOTA-RES-46):** Synchronized HodoBridgeHandler.BRIDGE_VERSION
  and todo/project.json in atomic lockstep to v1.13.46 alongside common and
  gemx updates covering receiver-bound WorkerGlobalScope quota fetches,
  non-chat /u/{N}/usage HUD exclusion with passive 1-shot snapshots, compact
  top-rail layout with Triage in Actions and '$' Sprint label truncation,
  Start-Here historical stale-block auto-skip, 25s upload chip-spinner timeout
  recovery, macOS chrome.windows.update right-docked geometry, and FIFO
  cross-tab picker mutex serialization.

## Sprint MC0-TIER-CONFIG - 2026-12-17

- **VPN and Userspace Tailscale Coexistence Doctor and PAC Generator
  (NetworkEgressDoctor, TailscaleCoexistenceManager, net_doctor.py):** Added
  tracked config/network/network_coexistence.json and gitignored data/network/
  in todo/.gitignore; implemented offline-testable preflight diagnostics
  checking IPv4 vs IPv6 egress/ASN parity, macOS IPv6 link-local status,
  sub-5ms proxy-free 127.0.0.1:8766 loopback reachability, and Tailscale
  reachability to control, compute, spark1, and spark2 via kernel tailnet or
  userspace 127.0.0.1:1055 SOCKS5, plus deterministic metaclaw_network.pac and
  SSH/Emacs TRAMP ProxyCommand generation.
- **Single-Stack IPv4 Chrome Launcher and Makefile Targets
  (LocalIpv4Forwarder, launch_chrome.py, todo/Makefile):** Added an
  AF_INET-only local HTTP/HTTPS CONNECT forwarder on 127.0.0.1:18080 and
  zero-CWD launch_chrome.py preflighting network health, starting/verifying
  the forwarder and PAC file, and launching Chrome with
  --silent-debugger-extension-api, --proxy-pac-url,
  --proxy-bypass-list=<-loopback>, --disable-background-timer-throttling, and
  --disable-renderer-backgrounding, wired to zero-variable net-doctor and
  chrome targets in todo/Makefile.
- **Per-Model Thinking-Level Schema, Arch-Sweep Prompt, and GET
  /prompts-catalog (config/model_tiers.json, ModelTierResolver,
  BridgePromptsCatalogRoute, HodoBridgeHandler):** Added explicit
  supports_thinking_levels booleans across expected_catalog.models and
  model_families (true for Carbon, Neon, Hydrogen, Gemma; false for Auto and
  Llama Scout) with supportsThinkingLevels and formatEffortHeader enforcement
  in ModelTierResolver; authored config/prompts/sprint_project_arch_sweep.md;
  and exposed GET /prompts-catalog via BridgePromptsCatalogRoute wired into
  HodoBridgeHandler.do_GET at zero net line growth.

## Sprint HEALTH-DASH-SVC - 2026-12-17

- **Supervised AudioX Burst Debounce and Child Watermark Freshness
  (ProcessWatchSupervisor, LaunchdServiceManager, ServiceDiagnosticReporter):**
  Added multi-file mtime burst quiet-settle (burst_quiet_sec) and minimum
  respawn cooldown (min_respawn_interval_sec) to ProcessWatchSupervisor with
  atomic child reload watermark persistence in audiox-bridge.state.json, and
  extracted ServiceDiagnosticReporter so LaunchdServiceManager stays under its
  750L monolith ceiling while evaluating freshness against the live child
  worker instead of the older parent supervisor PID.
- **Unified Single-Screen Server Status CLI (wmc_services.py, chelax_server.py,
  todo/Makefile):** Added wmc_services.py diagnose, chelax_server.py --diagnose,
  and zero-variable make -C todo status reporting launchd PIDs and code
  freshness, port-8766 /status latency, version parity, active operations and
  leases, read-only check_gemx, sync_vendor, and bump_version checks, and
  recent bridge log errors.
- **Workspace Test and MetaMedia Canary Health Ledger + Port-7707 Borg
  Dashboard (TestHealthLedger, ContinuousTestScheduler, wmc.todo.web,
  wmc_health.py):** Added gitignored todo/data/health/test_history.jsonl
  persistence with failure onset timestamps and commit SHAs, ProgressTable
  continuous sweeps, sanitizer-safe zero-CDN HTML and 7-day SVG sparkline
  dashboard rendering, and HealthPortalServer on port 7707 composing read-only
  wmc.common.web.BorgWebServer with 1-click Copy and Stage repair-prompt
  actions, plus make -C todo health-run and health-serve targets.

## Sprint AX-HOOK-RESCALE - 2026-12-17

- **Subpackage-Aware AudioX Hook Resolution (CorpusPostBatchHookDispatcher):**
  Added _resolve_audiox_symbol across top-level and subpackage modules
  (wmc.audiox.chunk and wmc.audiox.corpus) for ChunkTranscriptPostHook,
  CorpusLayerPostHook, and ConversationAssembler so POST /corpus-hook never
  skips ChunkTimestampNormalizer on multi-part transcripts.
- **Lock-Free Sub-5ms GET /status and Mid-Flight Watchdog Deferral
  (StatusSnapshotCache, BridgeRuntimeCoordinator, DaemonCodeWatchdog,
  HodoBridgeHandler):** Added Option 1B StatusSnapshotCache (with 1:1 tests)
  to serve copy-on-write GET /status snapshots in under 5 ms with live
  active_operation and watchdog overlays during concurrent Seatbelt test runs,
  and added beginInFlight, endInFlight, and in_flight_fn deferral guards to
  DaemonCodeWatchdog so os.execv hot-reloads wait until tests and ingests
  finish.
- **Tail-Batch Coalescer and Runbook Actions Ack (BatchTailCoalescer,
  BatchEntropyCalibrator, OperatorRunbookStore, gemx_sprint.py):** Added
  Option 1B BatchTailCoalescer (with 1:1 tests) delegated from
  BatchEntropyCalibrator.auto_split_batches at <= 0 net line growth to fold
  trivial < 8 KB changelog and version micro-batches into the preceding
  substantive batch, and added --ack <sprint_id|--all> support to
  gemx_sprint.py actions and OperatorRunbookStore.mark_all_done.

## Sprint STREAM-STEER-SRV - 2026-12-17

- **Live Streaming Output for make index and make test:** Added an optional
  on_project_done callback across IncrementalIndexCache.syncWorkspaceIndexes,
  InterfaceGenerator.syncWorkspaceIndexes, and todo/bin/bundle_project.py so
  each project's Interface Index, CLI Reference, and Project Inventory lines
  print and flush immediately upon completion. Extracted TestOutputStreamMux
  (with 1:1 tests) from ProjectTestShardRunner (reducing runner size below
  680L) and switched default test runs in ProjectTestShardRunner and
  todo/bin/run_tests.py to flush suite headers upfront and stream completed
  class/method rows and atomic error blocks live while retaining optional
  --sort-classes deterministic capture.
- **Mid-Sprint Dynamic Steering Queue and .dynamic.md Drop-File:** Added
  SprintSteerQueue (with 1:1 tests and todo/.gitignore rules for
  data/sprints/*.steer.jsonl, *.dynamic.md, and *.dynamic.draining.*.tmp)
  implementing two-phase settlement (PENDING -> STAGED -> DELIVERED) and
  atomic .dynamic.md draining. Wired SprintSteerQueue into
  BridgeBatchPreflightInspector (POST /batch-preflight top-of-contract
  injection), BridgeRuntimeCoordinator (GET /status drain and delivery
  reconciliation), and todo/bin/gemx_sprint.py steer (add, list, status,
  clear) at <= 0 net line growth on danger-zone files.
- **Formal ChelaX Server Naming and Zero-CWD CLI Entrypoints:** Established
  ChelaX Server as the canonical server name across HodoBridgeHandler and
  BridgeSecurityGateInspector, accepting X-Chelax-Client alongside legacy
  X-WMC-Hodo-Client across bridge security gates and CORS headers. Added
  zero-CWD todo/bin/chelax_server.py, chelax_exec.py, chelax_prompt.py, and
  chelax_sprint.py entrypoints, updated todo/Makefile with canonical
  chelax-serve and backward-compatible gemclaw-serve, gemx-bridge, and
  hodo-serve aliases, and verified all entrypoints in TestCliEntrypointsSmoke.

## Sprint LOCAL-CAP-TRIM - 2026-12-17

- **Project-Local Cap Scanner and Preflight Subpackage Surfacing:** Added
  ProjectSubpackageCapScanner (with 1:1 tests) to scan project.json and
  Python/JS audit suites for class, file, ClassDef (645-650L), method (65L),
  subpackage file-count (10-file), and serialized JS stage function (85L
  _install*Stage) caps; refactored ProjectLocalCapResolver to delegate cap
  scanning and wired BridgeBatchPreflightInspector to surface subpackage
  file-count advisories and stage bounds in POST /batch-preflight.
- **Project-Local +15% AST Cliff Compaction and Binding OO-Trim Targets:**
  Wired ProjectLocalCapResolver binding ceilings into
  CodeValidator.compact_line_cliffs so multi-line signatures, calls, and
  literals auto-compact within +15% of binding local class/file, method, and
  _install*Stage bounds with AST and node --check verification, and aligned
  IngestRepairMerger.partitionOoViolations and verifyOoBounds to binding local
  ceilings so Automated 1-File OO-Trim targets project-local caps instead of
  stopping at 750L.
- **Zero-Byte Marker Files and Split-Header Imports Canonicalizer:** Updated
  CaptureParser to permit 0-byte FILE payloads strictly on .gitkeep and
  __init__.py markers while rejecting other empty files, added
  ClassConstantAndImportIndexer.canonicalize_split_imports_replace to
  auto-preserve leading stdlib and sys.path bootstrap lines on split-header
  test modules during replace __imports__, and wired SymbolPatchApplier to
  apply canonicalized headers instead of quarantining with HTTP 422.
- **Sprint List TextTable Cutover:** Refactored todo/bin/gemx_sprint.py
  format_sprint_list_table to delegate rendering directly to read-only
  wmc.common.log.TextTable while preserving 16-char ID, 8-char STATE (MM-DD
  dates), %2d/%2d BAT, 8-char CHAT, and single trailing dollar ($) truncation,
  with single-SUT delegation parity tests in TestGemxSprintCli.

## Sprint PREFLIGHT-LIST - 2026-12-17

- **Compact 80-Column Sprint List Table With Dollar Truncation:** Updated
  todo/bin/gemx_sprint.py (_truncate_cell, format_sprint_list_table, and
  --full-id help) and TestGemxSprintCli to replace 3-character ellipsis
  truncation with a single trailing dollar sign ($), widen the default ID
  column from 14 to 16 characters, rename STATE/DONE to 8-character STATE with
  5-character MM-DD completed dates, and right-align BAT values via %2d/%2d.
- **Sub-40ms Unhydrated Collaborator AST Cards and Cycle Detector:** Extended
  ReadCollaboratorTrailer with an mtime-cached top-level Python import
  extractor (skipping function-local and TYPE_CHECKING blocks), added
  CollaboratorAstCardBuilder (with 1:1 tests and ProjectLocalCapResolver
  delegation) for mtime-cached 1-line AST contract cards listing class
  constants, __init__, and self / @classmethod cls / @staticmethod signatures,
  plus INTRA_PACKAGE_IMPORT_CYCLE_RISK warnings under lazy PackageExports.
- **Lockstep Semver and Cross-Batch Symbol Deletion Guards:** Added
  PreflightReleaseAndSymbolGuard wired alongside CollaboratorAstCardBuilder
  into BridgeBatchPreflightInspector (POST /batch-preflight) to surface
  mtime-cached lockstep version test assertions (including TestGemxConfig and
  TestHodoBridgeHandler) when CHANGELOG.md, manifest.json, project.json, or
  bump_version.py are edited, and warn against deleting intra-project symbols
  still referenced by remaining sprint batches while staying under 40ms warm.

## v1.13.43 - 2026-12-17

- **Monolith Prompt-Symbol Slice and Read-Only Preflight:** Added
  BatchPromptSlicePlanner wired into BridgeBatchPreflightInspector so >= 750L
  monoliths auto-match ClassName.method, topLevelFn, and test('...') spans via
  SymbolPatchApplier up to 24 KB alongside #__imports__, and prompt-referenced
  workspace paths outside expected_files and active KV context auto-attach up
  to 40 KB as read-only inputs.
- **Deterministic Blueprint Auto-Splitter:** Upgraded
  BatchEntropyCalibrator.auto_split_batches (with paths forwarded from
  CaptureDirectiveValidator) to partition complex_file batches creating >= 2
  new lib classes or exceeding 25 KB HIGH / 30 KB MED estimated output into
  paired (Class, TestClass) sub-batches upfront.
- **4-Neon Default Routing Enforcement and Lockstep v1.13.43:** Synchronized
  ModelTierResolver built-in defaults with config/model_tiers.json, added
  resolveRoutineTier so unpinned impl seeds and Blueprints default to standard
  4 Neon HIGH and routine batches default to mechanical 4 Neon MED (reserving
  4 Carbon for frontier, Neon quota fallback, or 2-strike escalation), and
  bumped HodoBridgeHandler.BRIDGE_VERSION and todo/project.json to v1.13.43
  for Sprint HYDRATE-MONO-43.

## v1.13.42 - 2026-12-17

- **GET /raw-file Audio Duration Extraction and Exposure Headers:** Extended
  BridgeRawFileService with extract_audio_duration_sec resolving audio
  duration_sec from _HHhMMmSSs_to_HHhMMmSSs filename spans, pure-Python
  MP4/M4A mvhd atoms (v0 32-bit, v1 64-bit, and largesize boxes), pure-Python
  WAV RIFF fmt/data headers, and a 4 KB/s fallback for compressed audio
  extensions (.m4a, .mp3, .aac, .ogg, .opus, .flac), added .aac and .opus MIME
  mappings, attached duration_sec to build_binary_file_spec, and exposed
  X-Wmc-Audio-Duration-Sec via Access-Control-Expose-Headers on GET /raw-file.
- **Metaclaw Core Lockstep v1.13.42:** Bumped HodoBridgeHandler.BRIDGE_VERSION
  and todo/project.json in lockstep with common and gemx to v1.13.42 for
  Sprint PICKER-AUDIO-42.

## Sprint SINGLE-SUT-42 - 2026-12-17

- **Single-SUT TestMethodAnchorVerifier Enforcement:** Upgraded
  TestMethodAnchorVerifier and TestTestMethodAnchorVerifier to enforce
  opt-in single-SUT AST rules when project.json sets single_sut_tests true
  (or explicit strict override), rejecting _and_ multi-method names with
  MULTI_METHOD_TEST_NAME directing flows to test_flow_{scenario} and
  enforcing exact test_{method} or <= 12-char single-word suffixes via
  SINGLE_SUT_SUFFIX_INVALID.
- **Governance Docs, Prompt Sync, and Keep-Awake Flag:** Updated AGENTS.md
  Sections 2 and 3 (within the 25,600-byte cap), config/prompts/sprint_plan.md,
  and config/prompts/profiles/gemini_web.md to codify single-SUT unit-test
  naming, leaf-project zero-shim direct caller rewiring, and the Chrome
  --silent-debugger-extension-api keep-awake launch flag; updated
  GitignoreHygieneVerifier to recognize make sync-prompts alongside
  sync_prompts.py during active sprints.
- **Clean-Project Opt-In:** Enabled single_sut_tests true in
  trawler/project.json and hays75/project.json after verifying zero legacy
  _and_ unit tests while keeping metafin, common, and todo opted out.

## v1.13.41 - 2026-12-17

- **Target-Scoped Static Verifiers and Out-of-Scope Test Receipts:** Updated
  SeatbeltTestRunner and GitignoreHygieneVerifier to scope unit suites,
  required .gitignore checks, project-prefixed mandatory probes, stray prompt
  checks, and config/prompts backup checks strictly to active sprint
  target_projects while stamping skipped_out_of_scope receipts and tolerating
  in-flight sync_prompts backups until sprint completion.
- **Active-Sprint New-Project Auto-Bootstrap and Lockstep v1.13.41:** Updated
  IngestRepairMerger.prepareIngest to auto-create formal bin, data, docs, lib,
  and tests directories whenever an active registered sprint targets a new
  project slug, extended bump_version.py and lockstep tests for dynamic
  multi-MV3 parity, and prepared v1.13.41 release notes for Sprint
  PICKER-SCOPE-41.

## v1.13.40 - 2026-12-16

- **Multi-Provider Slash Headers and Symbolic Chat Aliases:** Extended
  EmacsPromptExtractor to parse /[provider] <model> [level] headers
  (gemini, gemma, llama, qwen, claude) plus target=window and symbolic
  target aliases, and added persistent todo/data/chat_aliases.json support
  via ChatAliasStore and BridgeComposerQueueService.
- **Mode B @transcript and @sprint READ Shorthands:** Added
  ReadShorthandResolver wired into BridgeReadFilesService to expand
  @transcript:<chat_id|alias|latest> and @sprint:<sprint_id|active|latest>
  (preserving #Lx-Ly slices safely inside PROJECTS_ROOT), generalized
  GeminiChatArchiveService shorthands for @transcript:<id|latest> at zero
  net line growth, and aligned v1.13.40 release notes for Sprint
  2C-2C-SLASH-WIN.

## v1.13.39 - 2026-12-16

- **Venv-First Seatbelt Python Resolution:** Updated ProbeSeatbeltExecutor to
  prefer lexical active VIRTUAL_ENV and workspace .venv/bin/python3 binaries
  ahead of /usr/bin/python3 3.9 without dereferencing venv symlinks.
- **HCIP RFQ Seed Preset Expansion:** Updated project_overrides.hcip.rfq and
  workflow_presets hcip_rfq_drafter in config/presets/chat_presets.json to
  include hcip/data/finance/bom.json, hcip/data/finance/compute_options.json,
  and hcip/data/rfq/NEXT_STEPS.md.
- **Multi-MV3 bump_version.py and Lockstep v1.13.39:** Extended
  todo/bin/bump_version.py to bump and optionally verify present MV3 extension
  manifests alongside core targets, and bumped HodoBridgeHandler and
  todo/project.json in lockstep to v1.13.39 for Wade Holst.

## v1.13.38 - 2026-12-16

- **Emacs @@PROMPT and Composer Queue Slash Parity:** Updated
  EmacsPromptExtractor, BridgeComposerQueueService, and gemx_prompt.py
  for column-0 /{model} {level} home-row headers with allowFamilySwitch
  override while leaving POSIX /path lines untouched.
- **0-Token 7..12-File Auto-Split in Python:** Extended
  BatchEntropyCalibrator and CaptureDirectiveValidator to pair 1:1
  TestClass mirrors and auto-split 7..12-file SPRINT and SPRINT_UPDATE
  batches into <= 6-file sub-batches without repair-turn token burn.
- **Prior-Batch AST Delta Preflight and v1.13.38:** Upgraded
  BridgeBatchPreflightInspector to emit prior-batch public AST signature
  deltas in PRE-BATCH MECHANICAL CONTRACT, and bumped todo/project.json
  and HodoBridgeHandler.BRIDGE_VERSION in lockstep to v1.13.38.

## v1.13.37 - 2026-12-15

- **Calibration-Fed 80-Percent-Cap SprintQueueScheduler Predictor:**
  Upgraded SprintQueueScheduler (Option 1B, zero wmc.qs imports) to load
  optional gitignored qs/data/quota_calibration.json via injectable
  calibration_path and apply empirical per-tier and by_slug_gear 5h burn
  rates (with 4-neon HIGH and MED routine defaults and fallback to
  pct_per_batch when absent) across estimatePayloadCost, enqueue,
  collectInflightState, listQueue, and admitNext.
- **4 Neon Routine Routing Pairing and Lockstep v1.13.37:** Paired
  HodoBridgeHandler with 4 Neon default routine sprint and batch routing
  (2-strike Carbon HIGH escalation), ThinkingIdleGuard, BusyStreamWaiter,
  16-character rescue_<id5>.txt packs, and 1-click idle Reload ChelaX, and
  bumped todo/project.json and HodoBridgeHandler.BRIDGE_VERSION in lockstep
  to v1.13.37 for Wade Holst.

## v1.13.36 - 2026-12-15

- **Per-Batch input_files Sprint Validation:** Updated todo Python sprint
  manifest and SPRINT_UPDATE validators to allow, normalize, and preserve
  per-batch input_files (and context_files aliases or localhost /raw-file
  binary specs) on BatchSpec entries without pre-authorizing control-plane
  writes.
- **Direct Pre-Seeded SPRINT Queue Normalization and Lockstep v1.13.36:**
  Extracted ComposerSprintSeedNormalizer with 1:1 unit tests so pre-seeded
  [SPRINT] manifests enqueued via POST /composer-queue parse into direct
  sprint_manifest handoff items packing shared context_files and Batch-1
  input_files (/raw-file binary media specs) while launching Batch 1 directly
  without redundant Turn-0 blueprint echoes, and bumped todo/project.json and
  HodoBridgeHandler.BRIDGE_VERSION in lockstep to v1.13.36 for Wade Holst.

## v1.13.35 - 2026-12-15

- **Sprint Flow Recovery Pairing and Lockstep v1.13.35:** Bumped
  todo/project.json, HodoBridgeHandler.BRIDGE_VERSION, and 8-target lockstep
  verification assertions in TestHodoBridgeHandler to v1.13.35 in atomic
  lockstep with common and gemx for virtual-scroll turn-watermark exemptions,
  unpatched-disk re-test guards, Turn-24/28 intra-batch debug leases, parent
  respawn/reclaim controls, tabId session restore, >180s thinking-stall
  auto-recovery, and clean-slate staging for Wade Holst.

## v1.13.34 - 2026-12-15

- **Named PATH CLI Wrappers and Workspace Env Integration:** Integrated todo
  zero-CWD CLI entrypoints with METACLAW_WORKSPACE_ROOT resolution and
  WorkspaceEnvInstaller (make install-env and make check-env) so active
  virtualenv site-packages load PEP 420 wmc.* packages via
  metaclaw_workspace.pth and named CLI wrappers dispatch from active venv bin/
  and gitignored PROJECTS_ROOT/bin/.
- **Latest-Turn Repair Pairing and Lockstep v1.13.34:** Paired HodoBridgeHandler
  with GemX latest-turn historical-skip and same-file repair fixes plus
  AttachSubCardHelper multi-ATTACH sub-card keying, and bumped todo/project.json
  and HodoBridgeHandler in atomic lockstep with common and gemx to v1.13.34.

## v1.13.33 - 2026-12-14

- **Sub-300ms Mtime-Incremental Workspace Indexing:** Added
  IncrementalIndexCache (gitignored todo/data/index_mtime_cache.json) wired
  into InterfaceGenerator and todo/bin/bundle_project.py (--all
  --interface-only) to cache per-project source, bin, test, and Makefile
  mtime_ns signatures, skip unchanged projects, and stitch cached sections
  directly into WORKSPACE_INTERFACE.md, WORKSPACE_CLI.md, and
  WORKSPACE_INVENTORY.md.
- **80-Percent-Cap Drain-to-Completion Sprint Queue:** Added
  SprintQueueScheduler (gitignored todo/data/sprint_queue.json) wired across
  BridgeSprintAndSessionRoutes (/sprint-ledger queue ops),
  BridgeRuntimeCoordinator GET /status sprint_queue telemetry, and
  todo/bin/gemx_sprint.py queue (list, enqueue/add, admit, remove, and clear)
  so new lock-disjoint sprints admit only when current 5h quota is below 75%
  and projected 5h usage stays at or below 80%, and bumped HodoBridgeHandler
  to v1.13.33.

## v1.13.32 - 2026-12-14

- **FileAttributionLedger, Baseline Fast-Forward, and 409 Provenance:** Added
  FileAttributionLedger (gitignored todo/data/file_attributions.json) wired
  across BridgeSecurityGateInspector, BridgePostApplyFinalizer, and
  IngestRepairMerger to auto-fast-forward safe sync_vendor, auto_indexer, and
  same-sprint baselines, strip mixed generated-doc writes or reject standalone
  generated-doc writes with HTTP 422 GENERATED_DOC_WRITE_FORBIDDEN, and enrich
  true HTTP 409 conflicts with exact writer, sprint, batch, and turn
  provenance.
- **Monotonic ingest_seq and test_run_id Stamping:** Stamped monotonic
  ingest_seq and test_run_id counters across POST /ingest,
  POST /apply-quarantine, POST /run-tests, GET /test-output,
  POST /ack-test-run, and SeatbeltTestRunner sharded last_test_run.json
  artifacts so GemX rejects stale or superseded failure logs deterministically.
- **Persistent OperatorRunbookStore and Actions CLI:** Added
  OperatorRunbookStore (gitignored todo/data/operator_runbook.json and
  todo/data/OPERATOR_RUNBOOK.md) wired into POST /complete-sprint and
  todo/bin/gemx_sprint.py actions (list, --pending, and done) so post-sprint
  manual actions accumulate across sprints without overwriting prior checklists,
  and bumped HodoBridgeHandler to v1.13.32.

## v1.13.31 - 2026-12-14

- **Lockstep SemVer Check, Single-Category Fences, and Archive Clean:**
  Updated todo/bin/bump_version.py --check to select the highest parsed SemVer
  across all 8 lockstep targets via ProjectVersionManager.parseSemver, added
  CaptureFenceCategoryValidator wired into CaptureDirectiveValidator and
  CaptureParser to enforce single-category Mode B fences with historical
  replay compatibility, added OoHeadroomTrailerFormatter for live 1-line
  OO-TRAILER read footers and zero-backtick frozen monolith INTERFACE.md
  ceilings, and stripped non-fenced WMC-BLOCK-RECEIPTS trailers from
  POST /archive-chat and POST /archive-turn user prompts in
  GeminiChatArchiveService.
- **Post-Ingest Watchdog Grace and Idempotent Launchd Control:** Added a 5.0s
  monotonic post-ingest hot-reload grace window across HodoBridgeHandler,
  DaemonLogRotator.isBridgeIdle, and DaemonCodeWatchdog, and hardened
  LaunchdServiceManager to reject root or sudo execution (euid 0), poll
  launchctl unload completion after bootout, and fall back to OS PID start
  times via ps when HTTP status omits started_at_ns.
- **Soft-Commit OO Debt, Staged 422 Lists, and AnnAssign Indexing:** Updated
  IngestRepairMerger and BridgeIngestAndQuarantineRoutes to soft-commit
  syntax-clean writes below the 1,100-line backstop with HTTP 200
  oo_debt_items, report clean staged_quarantine_files on syntax quarantines,
  honor skip_oo_granularity on intermediate batch POST /run-tests runs, index
  bare and initialized PEP 526 ast.AnnAssign class attributes in
  ClassConstantAndImportIndexer, and bump HodoBridgeHandler to v1.13.31.

## v1.13.30 - 2026-12-14

- **Bridge Latency, Symlink Safety, and Launchd Hardening:** Delivered sub-5ms
  lock-free GET /status, non-blocking stale-while-revalidate GET
  /workspace-files, external symlink skipping, launchd 24576-FD limits with a
  pre-exec --self-check reload canary, async POST /archive-turn persistence,
  TestBridgeRequestRouter coverage, and WORKSPACE_CLI.md allowlist parity.
- **Single-Test CLI, Sibling PYTHONPATH, and -k Regex Filtering:** Wired
  SingleTestTargetResolver into ProjectTestShardRunner and todo/bin/run_tests.py
  so project slugs, Test*.py/Test*.js paths, ::ClassName selectors, bare
  TestClass names, priority sibling PYTHONPATHs (common, todo, qs, rfq,
  audiox), and -k / --keyword REGEX filters execute deterministically.
- **Per-Method >= 680L Danger Banners and Canonical Changelogs:** Added
  DANGER_ZONE_LINES = 680 per-method line-count extraction and zero-backtick
  danger banners in PackHeadroomGuard delegated by BridgeBatchPreflightInspector
  and BridgeReadFilesService, aligned SprintAuditSeedBuilder,
  ChatPresetCatalog, and todo/project.json strictly to
  {project}/docs/CHANGELOG.md, and bumped HodoBridgeHandler BRIDGE_VERSION in
  lockstep to v1.13.30.

## v4.10 - 2026-11-20

- **Sprint Manifest and Self-Healing Validation:** Added Mode B SPRINT and
  SPRINT_UPDATE schema validation in CaptureParser,
  AtomicFileStager.inspect_pending_parts, and
  QuarantineManager.overlay_quarantine_files (merge_quarantine=True) for
  single-file syntax self-healing during automated safe-branch sprints.
- **Seatbelt Test Runner and Loopback Probes:** Added SeatbeltTestRunner
  (TestSeatbeltTestRunner) and upgraded ProbeRunner (PROFILE_LOCALHOST_LOOPBACK
  with nested XNU Seatbelt inheritance and PromptLoader) and HodoBridgeHandler
  (v1.7.0, POST /run-tests, scoped authorized_control_plane_files, and missing
  wmc.common vendor auto-sync).

## v4.9 - 2026-11-18

- **Single-Sweep Capture Quarantine Diagnostics:** Upgraded CaptureParser
  (parse_with_quarantine) to validate every FILE, JSON, and ATTACH block in a
  single sweep and report all syntax and schema errors with exact file and line
  numbers rather than stopping at the first failure.
- **Emacs Quarantine Promotion Pipeline:** Added QuarantineManager
  (TestQuarantineManager), hodo -Q (--quarantine), --quarantine-check, and
  POST /apply-quarantine on HodoBridgeHandler (v1.6.0) to unpack failed
  captures into todo/data/.quarantine/files/{proj}/{subpath} plus ERRORS.txt
  and atomically promote Emacs-repaired files and companion channels.

## v4.8 - 2026-11-18

- **Mode B Attach Packing and Contact Forwarding:** Added Mode B ATTACH
  validation, POST /pack (todo/data/.packs/), and JSON contact-upsert
  forwarding to wmc.rfq.

## v4.1-v4.7 - 2026-11-14 to 2026-11-18

- **Single-Class Decomposition and Localhost Bridge:** Decomposed wmc.todo into
  single-class modules with 1:1 unit tests, HodoBridgeHandler (127.0.0.1:8766),
  ProbeRunner, and {proj}_data.txt bundles.

## Sprint ARCH-SWEEP-TODO - 2026-12-18

- **Danger-Zone Bridge and Runner Decompositions (B1-B7):** Extracted seven
  single-mandate collaborators with 1:1 TestClass mirrors to restore healthy OO
  headroom below 750L across core ChelaX Server modules: BridgeTestStatusStore
  from BridgeDiagnosticsAndProbeRoutes, BridgeStatusSnapshotBuilder from
  BridgeRuntimeCoordinator, PreflightContractFormatter from
  BridgeBatchPreflightInspector, StaticCheckSpecBuilder from
  SeatbeltTestRunner, BridgePackSpecBuilder from
  BridgePackAndWorkspaceRoutes, ReadSliceExtractor from
  BridgeReadFilesService, and BridgeVendorAndIndexSyncer from
  BridgePostApplyFinalizer.
- **Slow-Test Hotspot Optimization (B4, B8):** Accelerated
  TestSeatbeltTestRunner, TestChatPresetCatalog, TestHodoBridgeHandler, and
  TestProjectTestShardRunner via shared setUpClass fixtures and injected
  runners, eliminating multi-second per-test workspace setup overhead while
  preserving 100% assertion coverage.
- **File-Writing CLI TextTable Summaries and Output Receipts (B9):** Upgraded
  todo/bin/bundle_project.py, todo/bin/scan_workspace.py,
  todo/bin/net_doctor.py, and todo/bin/bump_version.py to use module-qualified
  wmc.todo and wmc.common.log imports, emit aligned TextTable summaries and
  workspace-relative Output: receipts whenever files are written, and preserve
  existing --json, --quiet, and raw stdout contracts, verified by smoke tests
  in TestCliEntrypointsSmoke.

## v1.13.47 - 2026-12-18 (Sprint CHELAX-BIN-ENV)

- **Mechanical Orwellian Filename Gate (CaptureFilenameGate):** Added
  CaptureFilenameGate with 1:1 TestCaptureFilenameGate wired through
  CaptureFenceCategoryValidator and CaptureDirectiveValidator (with zero edits
  to frozen CaptureParser.py) to reject newly created Mode B FILE and FILE PART
  paths whose basename stem contains _and_ case-insensitively with a
  self-teaching 422 fix hint while exempting existing on-disk files.
- **AGENTS.md Brevity Rule & Lockstep v1.13.47:** Added the single-concept
  filename rule to AGENTS.md Section 3 within the 25,600-byte ceiling and
  bumped HodoBridgeHandler.BRIDGE_VERSION and todo/project.json in lockstep to
  v1.13.47.

## v1.13.48 - 2026-12-18 (Sprint TEST-PAR-LOGS-48)

- **Transaction-Grouped Regex Server Log Search (ServerLogParser):** Added
  ServerLogParser with 1:1 TestServerLogParser wired into wmc_services.py and
  chelax_server.py (logs -g/--grep REGEX [--full] [-i/--ignore-case] [-n
  LIMIT]) to group cycling a|..Z| request transactions and unprefixed daemon
  blocks, condense passing middle lines into [... N lines condensed ...] while
  retaining headers, +/-3 match context lines, error/traceback lines, and DONE
  receipts, and clamp output to <= 80 columns.
- **5-to-10-Worker Per-Class Parallel Test Runner & Concise AI Mode:** Added
  TestClassScheduler with 1:1 TestTestClassScheduler and upgraded
  WmcTestLineFormatter, WmcStreamTestResult, TestOutputStreamMux,
  ProjectTestShardRunner, wmc_node_test_reporter.mjs, and todo/bin/run_tests.py
  to schedule Python AST TestFile.py::ClassName and Node Test*.js suites across
  5-to-10 LPT workers using cached class durations in gitignored
  todo/data/.test_runs/class_timings.json (fail-safe inside Seatbelt), default
  to Concise AI Mode (1 <= 80-col summary line per class plus full tracebacks
  and captured stdio strictly on failures), and emit atomic per-class headers
  with per-method Column-69 timings on -v/--verbose or WMC_TEST_VERBOSE=1.
- **Lockstep v1.13.48:** Bumped HodoBridgeHandler.BRIDGE_VERSION and
  todo/project.json in atomic lockstep to v1.13.48.

## Sprint CHELAX-GITHUB-1 - 2026-12-18

- **Path-Scoped GIT_INDEX_FILE Per-Sprint Sealer (SprintGitSealer,
  VcsConfigStore, FileAttributionLedger):** Added tracked config/vcs.json
  (GitHub-first origin/main provider with sprint/ branch prefix, OPSEC caps,
  and a disabled local_metaclaw seam), gitignored todo/data/.vcs_sealer.lock
  and todo/data/vcs_seals.json, FileAttributionLedger.list_sprint_paths, and
  concurrency-safe SprintGitSealer using a locked temporary scratch
  GIT_INDEX_FILE initialized from HEAD so sealing stages only sprint-attributed
  creations, edits, and deletions without touching dirty sibling sprint files.
- **Zero-CWD wmc_git / chelax_git CLIs & Stage-4 Bridge Hook
  (wmc_git.py, chelax_git.py, BridgeSprintAndSessionRoutes):** Added offline-
  tested seal, status, log, and OPSEC-gated push CLIs plus optional Stage-4
  auto-sealing on POST /complete-sprint and git_seal/git_status ops on
  POST /sprint-ledger.

## Sprint CHELAX-WATCHDOG - 2026-12-18

- **Green-Test Hot-Reload Gate (ReloadTestGate, DaemonCodeWatchdog):** Added
  ReloadTestGate with 1:1 TestReloadTestGate inspecting root and sharded
  last_test_run.json ledgers for todo and common, and wired both pre-exec
  --self-check and green-test gating into DaemonCodeWatchdog so broken code or
  failing todo/common unit tests block os.execv, keep the live server online,
  auto-unblock once tests pass, and expose watchdog.reload_blocked_reason and
  test_gate_ok on GET /status.
- **Fast Zero-Bind --self-check Boot Canary and Status Surfacing
  (gemx_bridge.py, chelax_server.py, BridgeStatusSnapshotBuilder,
  ServiceDiagnosticReporter):** Hardened run_self_check across gemx_bridge.py
  and chelax_server.py to import the full HodoBridgeHandler route graph and
  dry-run /status without binding TCP port 8766, enabled --self-check and
  ReloadTestGate by default in _serveWithLifecycle, and surfaced
  watchdog.reload_blocked_reason across GET /status and make -C todo status.
- **Cross-OS ServiceSupervisor and Unit Renderer (ServiceUnitRenderer,
  ServiceSupervisor, wmc_services.py, LaunchdServiceManager):** Extracted
  ServiceUnitRenderer and ServiceSupervisor with 1:1 offline unit tests
  supporting macOS launchd plists, Linux systemd --user units, and Windows
  user-scope background supervisor scripts via 100% dependency-injected command
  runners (zero live launchctl or systemctl calls in tests), wired
  ServiceSupervisor behind wmc_services.py (--platform, --units-dir), and
  aligned LaunchdServiceManager.status health checks with watchdog reload
  blocks.

## Sprint CHELAX-SERVER-XPLAT - 2026-12-20

- **Thin ChelaX Server Deprecation Forwarder (todo/bin/chelax_server.py):**
  Reduced todo/bin/chelax_server.py to a thin deprecation forwarder delegating
  to gemx/bin/chelax_server.py while preserving --self-check, --diagnose, logs,
  and existing todo CLI test contracts.
- **Fast O(Projects) Concatenating WorkspaceDocStitcher:** Added
  WorkspaceDocStitcher with 1:1 TestWorkspaceDocStitcher wired into
  todo/bin/bundle_project.py (adding --force) and TestCliEntrypointsSmoke so
  per-project index refreshes update only the target project's docs (skipping
  unchanged trees unless --force is set) and stitch root WORKSPACE_INTERFACE.md
  and WORKSPACE_INVENTORY.md in under 0.5s by pure file concatenation of
  existing sibling docs with deterministic Table of Contents and project glue
  banners without re-parsing sibling source trees.

## Sprint SPRINT-STAGE4-RL - 2027-01-01

- **Mandatory Stage-4 Operator Verification Commands
  (config/prompts/sprint_plan.md):** Updated the Turn-2 Blueprint template so
  every impl Blueprint populates top-level manual_actions with 2-4 concrete
  Stage-4 operator verification or feature-discovery CLI commands while
  retaining the 3-way daemon restart exclusions and Chrome reload guidance.
- **Unconditional Stage-4 Action Persistence (SprintCompletionFinisher):**
  Added _mergeManualActions and updated SprintCompletionFinisher.finishSprint
  to merge and deduplicate sprint-declared manual_actions from both arguments
  and ledger state, persisting non-empty actions into OperatorRunbookStore and
  tasks/data/LAST_SPRINT_ACTIONS.md on every Stage-4 completion (including
  clean main seals) with 1:1 coverage in TestSprintCompletionFinisher.

## Sprint MC-ROUTING-SEED - 2027-01-02

- **Carbon-T1 Recon & Warm-Up Default Off (WorkCardLauncher):** Set
  warmup_turn1=False by default across buildSprintPayload, _dispatchSprint, and
  launch while preserving explicit opt-in, and routed Turn-1 Recon payloads to
  4 Carbon MED (/carbon med) with allow_family_switch=True.
- **Slim Seed Presets, 250 KB Pack Cap, & Media Mission Control
  (PresetPackCapper, ChatPresetCatalog, chat_presets.json):** Removed
  WORKSPACE_INTERFACE.md and WORKSPACE_INVENTORY.md from per-project dev and
  comprehensive tier_templates, extracted PresetPackCapper enforcing a <= 250
  KB cap on dev and baseline presets (falling back from > 250 KB @bundle:{proj}
  shorthands to {proj}/docs/{AGENTS,DESIGN,DECISIONS,CLI,INVENTORY}.md), and
  added the lean [X] media_mission_control workflow preset.
- **Project-Filtered Wave Backfill & P3 SWEEP Portfolio (WorkIndexCompiler,
  WorkPortfolioCli):** Added --projects (Phase-1 prioritized disjoint solve
  plus Phase-2 disjoint backfill) and --exclude-projects to mxy work next and
  WorkIndexCompiler.solveWave, and authored nine unblocked P3 SWEEP-{PROJ}
  backfill cards across hays, finance, food, learn, node, trawler, mail, qs,
  and audio.
