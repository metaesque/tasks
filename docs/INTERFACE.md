# tasks Project Interface Index

Auto-generated interface index. Attach alongside CLI scripts or WORKSPACE_INTERFACE.md
so AI collaborators can pinpoint exact class files before requesting source.

## 1. CLI Entrypoints (bin/)

- See tasks/docs/CLI.md and WORKSPACE_CLI.md for CLI flags, subcommands, and Make targets.
- Entrypoints (20): bump_version.py, bundle_project.py, chatx_bridge.py, chatx_exec.py, chatx_git.py, chatx_prompt.py, chatx_server.py, chatx_sprint.py, chatx_tabs.py, launch_chrome.py, mxy_git.py, mxy_health.py, mxy_release.py, mxy_services.py, mxy_work.py, net_doctor.py, run_tests.py, scan_workspace.py, setup_gcloud_probe_ro.py, sync_todos.py

## 2. Python Library Classes (lib/python/mxy/)

### tasks/lib/python/mxy/tasks/AddendumNumberer.py (106 lines, 4,472 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestAddendumNumberer.py))

- Summary: Sequential [D###] and ADDENDUM SEGMENT auto-numberer for specification addenda.
- Class AddendumNumberer - Assigns sequential [D###] tags to symbolic [D_NEXT_k] placeholders.
  - __init__(self, default_prior_d: int = 205) -> None - Set baseline prior delta number when starting a fresh addendum file.
  - get_counters(self, existing_text: str) -> Tuple[int, int] - Return (highest_d_number, highest_segment_number) in existing_text.
  - assign_ids(self, block_text: str, prior_max_d: int, prior_max_seg: int) -> Tuple[str, int, int, Dict[str, str]] - Replace symbolic delta/segment placeholders; return (text, max_d, max_seg, map).
  - normalize_file_in_place(self, add_path: Path) -> int - Rewrite non-standard delta placeholders inside an existing addendum file.

### tasks/lib/python/mxy/tasks/AppendDirectiveApplier.py (465 lines, 21,306 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestAppendDirectiveApplier.py))

- Summary: Validator, parser reconciler, and tail-deduplicated writer for Mode B [APPEND:rel/path].
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class AppendDirectiveApplier - Validates and applies lock-safe [APPEND:rel/path] blocks with tail-hash deduplication.
  - supports_path(cls, target_path: Path | str) -> bool - Return True when target_path has an allowed [APPEND:...] file extension.
  - parse_append_tag_arg(cls, raw_arg: str) -> Tuple[str, Optional[str]] - Parse [APPEND:rel/path] header argument and reject PART=k/N chunking.
  - validate_append_directive(cls, paths: WorkspacePaths, validator: CodeValidator, raw_arg: str, raw_body: str) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]] - Validate [APPEND:rel/path] containment, extension rules, and body syntax.
  - normalize_for_dedup(cls, suffix: str, text: str) -> str - Normalize text by suffix for deterministic tail-hash deduplication.
  - compute_append_hash(cls, norm_rel: str, suffix: str, body: str) -> str - Compute SHA-256 digest for (norm_rel, normalized_body) deduplication.
  - is_already_in_tail(cls, suffix: str, existing_text: str, body: str) -> bool - Return True when the normalized tail of existing_text already matches body.
  - apply_append_entries(cls, paths: WorkspacePaths, append_entries: Sequence[Tuple[str, Path, str]], seen_hashes: Set[str], source_label: str = 'ingest', stager: Any = None) -> Tuple[int, List[str], Optional[str]] - Atomically append validated entries with normalized tail-hash deduplication.
  - reconcile_parse_result(cls, raw_text: str, orig_pwq: Callable[[str], Dict[str, Any]], parser: Any) -> Dict[str, Any] - Extract top-level [APPEND:rel/path] blocks fence-safely and merge with orig_pwq.

### tasks/lib/python/mxy/tasks/ArchiveRefreshQueue.py (194 lines, 7,751 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestArchiveRefreshQueue.py))

- Summary: Single-flight coalescing background worker for deferred Tier-2 chat refreshes.
- Class ArchiveRefreshQueue - Coalesces heavy IntermediaryStore, HeaderCache, and digest rebuilds off HTTP.
  - setRefreshFn(cls, refresh_fn: Optional[Callable[[Dict[str, Any]], None]]) -> Optional[Callable[[Dict[str, Any]], None]] - Install or clear injectable refresh callback and return prior callback.
  - resetState(cls) -> None - Clear queued refreshes and custom callback for isolated unit tests.
  - hasPending(cls, chat_id: Optional[str] = None, projects_root: Optional[Path] = None) -> bool - Return True when matching refreshes are queued or currently running.
  - pendingCount(cls, projects_root: Optional[Path] = None) -> int - Return count of queued and in-flight refresh entries.
  - enqueue(cls, service: Any, chat_id: str, account: str, norm_body: Optional[Mapping[str, Any]] = None) -> bool - Coalesce deferred Tier-2 refresh by (root, account, chat_id) and wake worker.
  - flush(cls, chat_id: Optional[str] = None, projects_root: Optional[Path] = None, timeout_sec: float = 10.0) -> bool - Wait until queued and in-flight Tier-2 refreshes settle within timeout_sec.

### tasks/lib/python/mxy/tasks/ArchiveTurnStatusLookup.py (178 lines, 7,727 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestArchiveTurnStatusLookup.py))

- Summary: Read-only O(1) archived-turn and in-flight saving-turn status lookup for todo.
- Class ArchiveTurnStatusLookup - Queries O(1) archived_turns from qs mirrors and merges in-flight saving turns.
  - extractChatId(cls, raw_scope_or_id: Any = None) -> Optional[str] - Extract a validated Gemini chat_id from a URL, /app/ scope, or bare ID.
  - pendingSavingTurns(cls, paths: WorkspacePaths, chat_id: str, archive_cls: Any = None) -> List[int] - Return sorted positive turn numbers queued in GeminiChatArchiveService.
  - lookupStatus(cls, paths: WorkspacePaths, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, account: str = '', expected_total: Optional[int] = None, qs_loader: Optional[Callable[[Path], Optional[Dict[str, Any]]]] = None, archive_cls: Any = None) -> Dict[str, Any] - Return O(1) archived_turns and saving_turns status for chat_id or chat_scope.
  - enrichResponse(cls, svc: Any, resp: Dict[str, Any], chat_id: str, account: str = '', pending_turn: Optional[int] = None) -> Dict[str, Any] - Attach O(1) archived_turns and saving_turns onto an archive route response.

### tasks/lib/python/mxy/tasks/AtomicFileStager.py (699 lines, 32,104 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestAtomicFileStager.py))

- Summary: Atomic [FILE] writer, multi-turn PART=k/N assembler, and draft_output.json writer.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.SprintStateLedger (SprintStateLedger)
- Class AtomicFileStager - Writes validated files atomically with .bak backups, part staging, and receipts.
  - __init__(self, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, scope_id: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None) -> None - Bind workspace paths, syntax validator, and optional (scope, sprint, batch) key.
  - format_shard_name(cls, scope_id: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None) -> Optional[str] - Build deterministic .partial_files shard folder name for (scope, sprint, batch).
  - for_ingest_context(cls, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, scope_id: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, prune_on_batch: bool = False) -> 'AtomicFileStager' - Resolve active (scope_id, sprint_id, batch_id) context and optionally prune old parts.
  - prune_stale_partials(self, scope_id: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None) -> int - Remove stale .part.json buffers from prior sprints or batches within the same scope.
  - load_assembled_receipts(self, scope_id: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None) -> List[Dict[str, Any]] - Load validated bounded assembled-part receipts from .partial_files/.
  - write_files(self, file_entries: List[Tuple[str, Path, str]], source_label: str) -> Tuple[int, List[str]] - Atomically write complete [FILE:...] payloads; return (count_written, rel_paths).
  - stage_or_assemble_parts(self, part_entries: List[Tuple[str, Path, int, int, str]], source_label: str, scope_id: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None) -> Tuple[int, List[str], Optional[str]] - Stage PART=k/N chunks in (scope, sprint, batch) shard and write once complete.
  - inspect_pending_parts(self, part_entries: Optional[Sequence[Tuple[str, Path, int, int, str]]] = None, scope_id: Optional[str] = None) -> List[Dict[str, Any]] - Return structured metadata for incomplete PART=k/N files in active shard.
  - write_draft_json(self, json_blocks: List[str], json_target: Path, source_label: str) -> bool - Merge and overwrite [JSON] reply/quote payload at json_target with .prev backup.

### tasks/lib/python/mxy/tasks/AttachmentMime.py (206 lines, 7,434 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestAttachmentMime.py))

- Summary: Canonical MIME-type normalizer for UTF-8 text and binary bridge attachments.
- Class AttachmentMime - Classifies workspace attachments into text/plain or canonical binary MIMEs.
  - binaryMimeForPath(cls, path_or_name: Path | str) -> Optional[str] - Return canonical binary MIME type for a binary suffix, or None.
  - isBinaryPath(cls, path_or_name: Path | str) -> bool - Return True when path_or_name ends with a known binary extension.
  - isTextPath(cls, path_or_name: Path | str) -> bool - Return True when path_or_name matches a known UTF-8 text name or suffix.
  - isUtf8TextSample(cls, sample: bytes) -> bool - Return True when raw byte sample has no NUL bytes and decodes as UTF-8.
  - isUtf8TextFile(cls, file_path: Path) -> bool - Return True when file_path is a non-binary UTF-8 text file on disk.
  - allowsLocalPathUpload(cls, path_or_name: Path | str) -> bool - Return True when OS localPath file-input upload is MIME-safe.
  - normalizeMimeType(cls, path_or_name: Path | str, explicit_mime: Optional[str] = None, file_path: Optional[Path] = None) -> str - Return text/plain for UTF-8 text files and canonical binary MIMEs for binaries.

### tasks/lib/python/mxy/tasks/BatchEntropyCalibrator.py (739 lines, 32,790 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBatchEntropyCalibrator.py))

- Summary: Entropy-calibrated batch sizing and single-shot K-leaf split planner.
- WMC Imports: mxy.core (workspace)
- Class BatchEntropyCalibrator - Calibrates 80-90% turn-capacity batch budgets and K-leaf split plans.
  - compute_validator_file_cap(cls, rel_paths: Sequence[str]) -> int - Return 6-file (or 8-file config/doc-weighted) validator ceiling.
  - pair_expected_file_paths(cls, rel_paths: Sequence[str]) -> List[List[str]] - Group expected_files in FIFO order keeping 1:1 (Class, TestClass) pairs.
  - partition_auto_split_files(cls, rel_paths: Sequence[str], max_per_batch: int = MAX_EXPECTED_FILES, max_auto_split: int = MAX_AUTO_SPLIT_FILES) -> Tuple[Optional[List[List[str]]], Optional[str]] - Partition 7..12 expected_files into balanced <=6-file paired chunks.
  - auto_split_batches(cls, batches: Sequence[Mapping[str, Any]], reserved_ids_lower: Optional[Sequence[str]] = None, label_prefix: str = '[SPRINT] batches', paths: Optional[WorkspacePaths] = None) -> Tuple[Optional[List[Dict[str, Any]]], bool, Optional[str]] - Auto-split oversized batches and coalesce trivial < 8 KB tail batches.
  - auto_split_split_current(cls, cur_patch: Mapping[str, Any], insert_batches: Sequence[Mapping[str, Any]]) -> Tuple[Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]], bool, Optional[str]] - Auto-split 7..12-file current_batch and insert_batches inside split_current.
  - pair_lib_and_test_units(cls, file_entries: Sequence[Mapping[str, Any]]) -> List[List[Dict[str, Any]]] - Group lib modules with matching 1:1 TestClass entries in FIFO order.
  - estimate_entry_output_bytes(cls, entry: Mapping[str, Any]) -> int - Estimate visible Mode B output bytes for one inspected file entry.
  - calibrate_batch(cls, file_entries: Sequence[Mapping[str, Any]], gear: str = 'MED', consecutive_stream_drops: int = 0) -> Dict[str, Any] - Calibrate 80-90% turn-capacity visible KB and file-count targets.
  - partition_k_leaf_batches(cls, file_entries: Sequence[Mapping[str, Any]], batch_id: str = 'B1', gear: str = 'MED', consecutive_stream_drops: int = 0) -> Dict[str, Any] - Partition active batch entries into K right-sized leaf batches in 1 shot.
  - inspect_paths_for_split(cls, paths: WorkspacePaths, rel_paths: Sequence[str]) -> List[Dict[str, Any]] - Inspect verified disk line counts and PATCH/FILE modes for rel_paths.
  - evaluate_split_current(cls, paths: WorkspacePaths, current_files: Sequence[str], insert_batches: Sequence[Mapping[str, Any]], gear: str = 'MED', current_id: str = 'B1') -> Tuple[bool, Dict[str, Any]] - Verify split_current partitions all remaining work into right-sized K leaves.
  - build_stream_drop_advisory(cls, consecutive_drops: Any, chat_scope: Optional[str] = None, batch_id: str = '', projects_root: Optional[Path] = None) -> Optional[Dict[str, Any]] - Build 12-15 KB step-down advisory when consecutive drops >= 2.

### tasks/lib/python/mxy/tasks/BatchPromptSlicePlanner.py (272 lines, 11,648 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBatchPromptSlicePlanner.py))

- Summary: Plans >=750L monolith #Symbol slices (<=24 KB) and read-only prompt paths (<=40 KB).
- Class BatchPromptSlicePlanner - Matches prompt/title symbols on >=750L monoliths and read-only workspace paths.
  - extract_prompt_tokens(cls, prompt_text: str = '', title: str = '') -> Dict[str, Any] - Extract qualified symbols, bare identifiers, and JS call titles from text.
  - select_monolith_slices(cls, paths: WorkspacePaths, file_entries: Sequence[Mapping[str, Any]], prompt_text: str = '', title: str = '', max_bytes: int = DEFAULT_SLICE_MAX_BYTES) -> Dict[str, Any] - Select #__imports__ plus up to max_bytes of prompt-matched #Symbol slices.
  - extract_readonly_paths(cls, paths: WorkspacePaths, prompt_text: str = '', expected_files: Sequence[str] = (), active_kv_files: Sequence[str] = (), max_bytes: int = DEFAULT_READONLY_MAX_BYTES) -> Dict[str, Any] - Extract existing workspace-relative paths from prompt_text up to max_bytes.
  - plan_batch_hydration(cls, paths: WorkspacePaths, file_entries: Sequence[Mapping[str, Any]], prompt_text: str = '', title: str = '', expected_files: Sequence[str] = (), active_kv_files: Sequence[str] = (), slice_max_bytes: int = DEFAULT_SLICE_MAX_BYTES, readonly_max_bytes: int = DEFAULT_READONLY_MAX_BYTES) -> Dict[str, Any] - Combine >=750L monolith slice specs and <=40 KB read-only prompt inputs.

### tasks/lib/python/mxy/tasks/BatchTailCoalescer.py (225 lines, 8,945 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBatchTailCoalescer.py))

- Summary: Coalesces trivial < 8 KB tail changelog and version micro-batches.
- Class BatchTailCoalescer - Folds trivial < 8 KB version/changelog tail batches into prior batches.
  - isTrivialMetadataFile(cls, rel_path: str) -> bool - Return True when rel_path is a changelog, manifest, project, or version file.
  - isSubstantiveBatch(cls, batch: Mapping[str, Any]) -> bool - Return True when batch modifies at least one code or test file.
  - computeFileCap(cls, rel_paths: Sequence[str]) -> int - Return 6-file default or 8-file config/doc-weighted batch ceiling.
  - estimateFileOutputBytes(cls, rel_path: str, paths: Optional[WorkspacePaths] = None) -> int - Estimate Mode B visible output bytes for one tail metadata file.
  - estimateBatchOutputBytes(cls, batch: Mapping[str, Any], paths: Optional[WorkspacePaths] = None) -> int - Estimate total visible Mode B output bytes for batch.
  - canCoalesceTail(cls, prev_batch: Mapping[str, Any], tail_batch: Mapping[str, Any], paths: Optional[WorkspacePaths] = None, max_tail_bytes: int = MAX_TAIL_BYTES) -> Tuple[bool, str] - Evaluate whether tail_batch can fold safely into prev_batch.
  - mergeBatches(cls, prev_batch: Mapping[str, Any], tail_batch: Mapping[str, Any]) -> Dict[str, Any] - Merge trivial tail_batch expected_files and prompt into prev_batch.
  - coalesceTailBatches(cls, batches: Sequence[Mapping[str, Any]], paths: Optional[WorkspacePaths] = None, max_tail_bytes: int = MAX_TAIL_BYTES) -> Tuple[List[Dict[str, Any]], bool] - Fold trailing < 8 KB version/changelog micro-batches into prior batches.

### tasks/lib/python/mxy/tasks/BridgeBatchPreflightInspector.py (630 lines, 38,122 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeBatchPreflightInspector.py))

- Summary: Sub-40ms pre-batch OO headroom, PATCH/FILE mode, and impacted-test inspector.
- Class BridgeBatchPreflightInspector - Computes <40ms per-file OO headroom, >=12 KB PATCH mode, and reverse-import test impact.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths, OO verifier, cap resolver, cards, and guards.
  - infer_target_projects(self, rel_paths: Sequence[str], explicit_projects: Optional[Sequence[str]] = None) -> List[str] - Infer ordered formal testable project slugs from rel_paths.
  - inspect_file(self, rel_path: str) -> Dict[str, Any] - Inspect rel_path for OO headroom, local caps, symbols, & PATCH mode.
  - format_contract_markdown(cls, preflight: Mapping[str, Any], paths: Optional[WorkspacePaths] = None) -> str - Hydrate zero-backtick Pre-Batch Contract with top steering banner.
  - inspect_batch(self, raw_files: Sequence[str], batch_id: str = '', gear: str = '', target_projects: Optional[Sequence[str]] = None, sprint_id: str = '', session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, consecutive_stream_drops: int = 0, prior_batch_files: Optional[Sequence[str]] = None, batch_prompt: str = '', batch_title: str = '', active_kv_files: Optional[Sequence[str]] = None, remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any] - Inspect batch files, steering notes, entropy, cards, release guards, & contract.
  - execute_request(cls, paths: WorkspacePaths, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]] - Validate and execute a POST /batch-preflight request body.

### tasks/lib/python/mxy/tasks/BridgeComposerQueueService.py (740 lines, 40,342 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeComposerQueueService.py))

- Summary: Persistent southbound composer stage/send queue, <=78-col receipts, & route helpers.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.tasks.ExecQueueStore (ExecQueueStore), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.ComposerSprintSeedNormalizer (ComposerSprintSeedNormalizer), mxy.tasks.ChatAliasStore (ChatAliasStore), mxy.tasks.EmacsPromptExtractor (EmacsPromptExtractor), mxy.tasks.BridgeSecurityGateInspector (BridgeSecurityGateInspector), mxy.tasks.ExecRunner (ExecRunner)
- Class BridgeComposerQueueService - Manages outbound Gemini composer items, tab claims, and <=78-col receipts.
  - __init__(self, paths: WorkspacePaths, stdout: Optional[Any] = None, osascript_runner: Optional[Callable[[List[str]], bool]] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> None - Bind WorkspacePaths, optional stdout stream, and cross-OS browser focus seams.
  - utc_now_iso() -> str - Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ.
  - queue_path(self) -> Path - Return canonical JSON queue path at tasks/data/.composer_queue/composer_queue.json.
  - aliases_path(self) -> Path - Return persistent JSON path for .composer_queue/chat_aliases.json.
  - manage_aliases(self, action: str = 'aliases', alias: Optional[str] = None, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None, selector: Optional[Any] = None) -> Dict[str, Any] - Set, delete, or list persistent symbolic chat aliases.
  - format_banner_line(cls, prefix: str, detail: str, max_cols: int = MAX_BANNER_COLS) -> str - Format a single single-line notice strictly capped at <= 78 columns.
  - enqueue_item(self, prompt: str = '', mode: str = 'stage', target: str = 'current', gear: str = 'NONE', files: Optional[Sequence[str]] = None, file_specs: Optional[Sequence[Mapping[str, Any]]] = None, pack_name: Optional[str] = None, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None, focus_browser: bool = False, source_label: str = 'cli', emit_stdout: bool = True, wave_pack_rel: Optional[str] = None, model: Optional[str] = None, allow_family_switch: bool = False, extra_fields: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Validate, persist, and log an outbound stage/send composer queue item.
  - record_open_tabs(self, open_tabs: Sequence[Mapping[str, Any]], last_focused_tab_id: Optional[Any] = None) -> List[Dict[str, Any]] - Persist observed open Gemini Chrome tabs from relay heartbeats and return indexed rows.
  - list_tabs(self) -> List[Dict[str, Any]] - Return indexed open Gemini Chrome tabs (#1..#N) with active and focus markers.
  - format_tabs_lines(self, max_cols: int = MAX_BANNER_COLS) -> List[str] - Format <= 78-column human-readable lines listing open Gemini Chrome tabs.
  - switch_tab(self, selector: Any, focus_browser: bool = False, source_label: str = 'cli', emit_stdout: bool = True) -> Dict[str, Any] - Enqueue a zero-payload Chrome tab switch and optionally raise Google Chrome on macOS.
  - claim_next_item(self, open_tabs: Optional[Sequence[Mapping[str, Any]]] = None, last_focused_tab_id: Optional[Any] = None, claim_ttl_sec: float = DEFAULT_CLAIM_TTL_SEC) -> Optional[Dict[str, Any]] - Atomically claim the oldest eligible PENDING or expired-CLAIMED item.
  - record_delivery_receipt(self, item_id: str, ok: bool = True, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, sent: bool = False, staged: bool = True, focused: bool = False, error: Optional[str] = None, emit_stdout: bool = True) -> Optional[Dict[str, Any]] - Record Chrome extension delivery receipt and emit <=78-col stdout line.
  - list_items(self, include_terminal: bool = False, limit: int = 50) -> List[Dict[str, Any]] - Return queued composer items filtered by terminal state and bounded by limit.
  - peek_status_summary(self, max_pending_preview: int = 5) -> Dict[str, Any] - Build lightweight lock-free-friendly composer queue metadata for GET /status.
  - execute_composer_queue_request(cls, paths: WorkspacePaths, body: Mapping[str, Any], stdout: Optional[Any] = None, osascript_runner: Optional[Callable[[List[str]], bool]] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> Tuple[int, Dict[str, Any]] - Dispatch POST /composer-queue actions (enqueue, claim, receipt, tabs, alias).
  - execute_exec_queue_request(cls, paths: WorkspacePaths, body: Mapping[str, Any], runner_fn: Optional[Callable[..., Tuple[int, Dict[str, Any]]]] = None, headers: Optional[Mapping[str, Any]] = None) -> Tuple[int, Dict[str, Any]] - Dispatch POST /exec-queue actions enforcing host-only token and Origin gates.

### tasks/lib/python/mxy/tasks/BridgeConcurrencyCoordinator.py (689 lines, 27,712 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeConcurrencyCoordinator.py))

- Summary: Per-project reader/writer concurrency, multi-op telemetry, and <=50ms catalog cache.
- WMC Imports: mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class BridgeConcurrencyCoordinator - Coordinates FIFO per-project RW locks, multi-op status, and workspace file caching.
  - reset_state(cls, bridge_cls: Any = None) -> None - Reset lock queues, active operations, and catalog caches for isolated tests.
  - index_lock(cls, bridge_cls: Any = None) -> threading.Lock - Return dedicated lock serializing cross-project workspace index stitching.
  - expand_write_scopes(cls, paths: WorkspacePaths, rel_paths: Iterable[str], extra_projects: Iterable[str] = ()) -> List[str] - Map workspace-relative write paths to project lock scopes and vendor targets.
  - infer_quarantine_write_scopes(cls, paths: WorkspacePaths, eff_scope: Optional[str] = None) -> List[str] - Infer project write scopes from unpacked quarantine shard files on disk.
  - infer_ingest_write_scopes(cls, paths: WorkspacePaths, raw_text: str, merge_quarantine: bool = False, eff_scope: Optional[str] = None) -> List[str] - Infer touched project write scopes from FILE, PATCH, APPEND, and domain channels.
  - acquire_locks(cls, route: str, mode: str = MODE_WRITE, scopes: Optional[Sequence[str]] = None, session_id: Optional[str] = None, bridge_cls: Any = None) -> Tuple[str, int] - Acquire FIFO-fair shared TEST or exclusive WRITE project locks; return (token, ms).
  - release_locks(cls, token_id: Optional[str] = None, bridge_cls: Any = None) -> None - Release held lock token (or calling thread's latest token) and wake eligible waiters.
  - set_operation(cls, route: str, phase: str, session_id: Optional[str] = None, tab_id: Optional[Any] = None, started_at_iso: Optional[str] = None, started_at_epoch: Optional[float] = None, mono_start: Optional[float] = None, scopes: Optional[Sequence[str]] = None, op_id: Optional[str] = None, bridge_cls: Any = None) -> Dict[str, Any] - Register or update a thread-scoped active operation snapshot for GET /status.
  - clear_operation(cls, op_id: Optional[str] = None, bridge_cls: Any = None) -> None - Clear the calling thread's (or specified) active operation entry.
  - get_active_operations(cls, bridge_cls: Any = None) -> List[Dict[str, Any]] - Return ordered list of all currently active bridge operations for GET /status.
  - get_active_operation(cls, bridge_cls: Any = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Optional[Dict[str, Any]] - Return caller-matched active_operation (or oldest active fallback) for GET /status.
  - bump_workspace_generation(cls, bridge_cls: Any = None) -> int - Increment monotonic workspace write generation while keeping stale entries for SWR.
  - wait_workspace_refresh(cls, bridge_cls: Any = None, timeout_sec: float = 5.0) -> bool - Wait for any in-flight workspace catalog refresh workers to settle.
  - cached_list_workspace_files(cls, paths: WorkspacePaths, downloads_dir: Optional[Path], compute_fn: Callable[[], List[Dict[str, Any]]], bridge_cls: Any = None) -> List[Dict[str, Any]] - Serve atomic SWR RAM snapshot in <5ms or single-flight cold scan.

### tasks/lib/python/mxy/tasks/BridgeDiagnosticsAndProbeRoutes.py (566 lines, 31,209 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeDiagnosticsAndProbeRoutes.py))

- Summary: HTTP route collaborator for Seatbelt test runs, issue bundles, UI snapshots, & probes.
- WMC Imports: mxy.tasks.BridgeReadFilesService (BridgeReadFilesService), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator)
- Class BridgeDiagnosticsAndProbeRoutes - Serves /run-tests, /test-output, /ack-test-run, /probe, /ui-snapshot, & /report-issue.
  - normalize_file_pad_id(cls, raw_id: Any) -> str - Validate optional F{n} file_pad_id (n >= 1) and default to 'F1'.
  - read_last_test_status(cls, paths: WorkspacePaths, include_output: bool = False, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, bridge_cls: Any = None) -> Dict[str, Any] - Load sharded per-chat/session test status without unscoped fallback.
  - run_tests_for_projects(cls, paths: WorkspacePaths, target_projects: Optional[Sequence[str]] = None, verbose: Optional[bool] = None, all_projects: bool = False, run_static_checks: bool = True, use_sandbox: bool = True, include_output: bool = False, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False, bridge_cls: Any = None) -> Dict[str, Any] - Execute Seatbelt-jailed unit tests, persist logs, and extract traceback_slices.
  - execute_run_tests_request(cls, paths: WorkspacePaths, raw_projects: Any = None, all_projects: bool = False, run_static_checks: bool = True, include_output: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, changed_files: Any = None, skip_oo_granularity: bool = False, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Serialize POST /run-tests under FIFO mutex, publish active_operation, and run tests.
  - execute_ack_test_run(cls, paths: WorkspacePaths, mtime: Optional[Any] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, bridge_cls: Any = None, test_run_id: Optional[Any] = None) -> Tuple[int, Dict[str, Any]] - Mark target sharded (or explicit CLI) last_test_run.json acknowledged.
  - execute_ui_snapshot_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Persist a sanitized <= 16 KB UI anomaly snapshot via IssueBundleRecorder.
  - execute_report_issue_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Record a black-box diagnostic issue bundle + LATEST_ISSUE.txt via IssueBundleRecorder.
  - execute_probe_request(cls, paths: WorkspacePaths, raw_text: str, allow_non_allowlist: bool = False, allow_catastrophic: bool = False, approved_commands: Optional[Dict[int, str]] = None, human_responses: Optional[Dict[int, str]] = None, use_sandbox: bool = True, gear_tag: str = '[HIGH]', probe_round: Optional[int] = None, max_rounds: int = ProbeRunner.DEFAULT_MAX_ROUNDS, verbose: Optional[bool] = None, allow_unsandboxed_fallback: bool = False, turn_number: Optional[Any] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, read_files: Optional[Sequence[str]] = None, file_pad_id: Optional[Any] = None, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Execute [PROBE] (and sibling [READ]) with single-pack promotion.
  - handle_get_route(cls, handler: Any, route: str, origin: str, query_params: Optional[Dict[str, List[str]]] = None) -> bool - Dispatch GET /test-output route with optional query provenance parameters.
  - handle_post_route(cls, handler: Any, route: str, body: Dict[str, Any], origin: str, req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None) -> bool - Dispatch POST /ack-test-run, /ui-snapshot, /report-issue, /run-tests, and /probe.

### tasks/lib/python/mxy/tasks/BridgeEmailService.py (558 lines, 22,297 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeEmailService.py))

- Summary: Bridge HTTP service for Mode B EMAIL_READ and human-gated EMAIL_DRAFT.
- WMC Imports: mxy.core (mail), mxy.core (workspace)
- Class BridgeEmailService - Serves /email-accounts, /email-read (>12 KB coalescing), and /email-draft.
  - email_drafts_dir(cls, paths: WorkspacePaths) -> Path - Return gitignored local .eml fallback directory under tasks/data/.
  - check_ingest_noop(cls, blocks: Mapping[str, Any]) -> Optional[Tuple[int, Dict[str, Any]]] - Return 200 no-op payload when blocks hold only EMAIL_READ/DRAFT.
  - execute_email_accounts(cls, paths: WorkspacePaths, cred_path: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, Any]] - List redacted mail accounts and credentials-file readiness.
  - execute_email_read(cls, paths: WorkspacePaths, body: Mapping[str, Any], imap_factory: Optional[Callable[[], Any]] = None, cred_path: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, Any]] - Execute read-only IMAP discovery with >12 KB pack coalescing.
  - execute_email_draft(cls, paths: WorkspacePaths, body: Mapping[str, Any], imap_factory: Optional[Callable[[], Any]] = None, cred_path: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, Any]] - Stage a human-confirmed RFC 5322 email into IMAP Drafts or .eml.
  - handle_get_route(cls, handler: Any, route: str, query_params: Optional[Mapping[str, Sequence[str]]] = None, origin: str = '') -> bool - Dispatch GET /email-accounts on HodoBridgeHandler.
  - handle_post_route(cls, handler: Any, route: str, body: Mapping[str, Any], origin: str = '', req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None) -> bool - Dispatch POST /email-read and POST /email-draft on HodoBridgeHandler.

### tasks/lib/python/mxy/tasks/BridgeIngestAndQuarantineRoutes.py (741 lines, 52,594 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeIngestAndQuarantineRoutes.py))

- Summary: HTTP route collaborator for Mode B /ingest, /apply-quarantine, & quarantine overlays.
- WMC Imports: mxy.tasks.AddendumNumberer (AddendumNumberer), mxy.tasks.AtomicFileStager (AtomicFileStager), mxy.tasks.BridgePostApplyFinalizer (BridgePostApplyFinalizer), mxy.tasks.BridgeSecurityGateInspector (BridgeSecurityGateInspector), mxy.tasks.CaptureParser (CaptureParser), mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.FileAttributionLedger (FileAttributionLedger), mxy.tasks.InterfaceGenerator (InterfaceGenerator), mxy.tasks.LedgerApplier (LedgerApplier), mxy.tasks.QuarantineManager (QuarantineManager), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.TodoDagScheduler (TodoDagScheduler), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator), mxy.tasks.EmacsClientLauncher (EmacsClientLauncher), mxy.tasks.DaemonLogRotator (DaemonLogRotator)
- Class BridgeIngestAndQuarantineRoutes - Serves /ingest and /apply-quarantine with FIFO serialization and write gates.
  - evaluate_ingest_write_gates(cls, paths: WorkspacePaths, blocks: Dict[str, Any], resolved_patch_files: Sequence[Tuple[str, Path, str]], eff_sess: Optional[str], base_hashes: Optional[Dict[str, str]], symbol_base_hashes: Optional[Dict[str, str]], force_overwrite: bool, allow_high_risk: bool, authorized_control_plane_files: Optional[Iterable[str]], is_verbose: bool, bridge_cls: Any = None, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None) -> Optional[Tuple[int, Dict[str, Any]]] - Delegate pre-write compaction, hash-conflict, and high-risk gates.
  - execute_ingest(cls, paths: WorkspacePaths, raw_text: str, source_label: str = 'chatx-bridge', base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False, allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None, merge_quarantine: Optional[bool] = None, sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, symbol_base_hashes: Optional[Dict[str, str]] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, auto_format: bool = False, bridge_cls: Any = None, turn_number: Optional[Any] = None, quarantine_id: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Coordinate per-project WRITE locks, enforce gates, and apply Mode B.
  - execute_apply_quarantine(cls, paths: WorkspacePaths, source_label: str = 'gemx-quarantine', base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False, allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None, sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, bridge_cls: Any = None, turn_number: Optional[Any] = None, quarantine_id: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Coordinate per-project WRITE locks, validate quarantine shard, and promote.
  - execute_open_in_emacs(cls, paths: WorkspacePaths, body: Dict[str, Any], popen_fn: Optional[Callable[..., Any]] = None, which_fn: Optional[Callable[[str], Optional[str]]] = None) -> Tuple[int, Dict[str, Any]] - Validate target containment inside PROJECTS_ROOT and spawn non-blocking emacsclient.
  - handle_post_route(cls, handler: Any, route: str, body: Dict[str, Any], origin: str, req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None) -> bool - Dispatch POST /ingest, /apply-quarantine, and /open-in-emacs HTTP routes.

### tasks/lib/python/mxy/tasks/BridgeInteractiveRepl.py (304 lines, 12,961 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeInteractiveRepl.py))

- Summary: Non-blocking daemon stdin REPL for gemclaw-serve / hodo-serve inside Emacs M-x shell.
- WMC Imports: mxy.tasks.BridgeComposerQueueService (BridgeComposerQueueService), mxy.tasks.BridgeRequestLogFormatter (BridgeRequestLogFormatter), mxy.tasks.ExecQueueStore (ExecQueueStore), mxy.tasks.ExecRunner (ExecRunner), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class BridgeInteractiveRepl - Reads :list, :show, :run, :send, :skip, :kill, :tabs, :tab, and !<cmd> on stdin.
  - __init__(self, paths: WorkspacePaths, stdin: Optional[Any] = None, stdout: Optional[Any] = None, runner: Optional[ExecRunner] = None, bridge_cls: Any = None, osascript_runner: Optional[Callable[[List[str]], bool]] = None) -> None - Bind WorkspacePaths, multiplexed stdout, ExecRunner, and tab-switch service.
  - format_help_lines(cls) -> List[str] - Return <= 73-column M-x shell REPL command reference lines.
  - handle_line(self, raw_line: str, background_exec: bool = False) -> Dict[str, Any] - Parse and execute a single REPL command line inside a request scope.
  - start(self) -> Optional[threading.Thread] - Start the non-blocking daemon stdin reader thread if stdin is readable.
  - stop(self, timeout_sec: float = 1.0) -> None - Drain EOF if closed, signal the REPL reader to stop, and join workers.

### tasks/lib/python/mxy/tasks/BridgePackAndWorkspaceRoutes.py (514 lines, 23,462 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgePackAndWorkspaceRoutes.py))

- WMC Imports: mxy.core.workspace.GeminiTokenCounter (GeminiTokenCounter), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker)
- Class BridgePackAndWorkspaceRoutes - Serves /workspace-files, /prompts, /prompt-registry, /presets, /seed-preset, /read-*, & /pack.
  - to_safe_upload_name(raw_name: str) -> str - Mirror GeminiPageRuntime.toSafeUploadName (.json/.dot -> .txt wrapper).
  - is_packable_text_file(cls, file_path: Path) -> bool - Return True if file_path is a UTF-8 text file eligible for multi-file packing.
  - disambiguate_upload_name(cls, rel_path: str, leaf_name: str, colliding_leaf_names_lower: Set[str]) -> str - Apply __ path disambiguation when leaf_name collides or is multi-project.
  - execute_pack_request(cls, paths: WorkspacePaths, raw_files: Any, mode: str = 'auto', pack_name: Optional[Any] = None, verbose: Optional[bool] = None, bridge_cls: Any = None, prune_routers: bool = False, active_files: Optional[Sequence[str]] = None) -> Tuple[int, Dict[str, Any]] - Expand shorthands, refresh bundles, and return packed or raw file_specs.
  - execute_read_files_request(cls, paths: WorkspacePaths, raw_files: Any = None, raw_text: Optional[str] = None, verbose: Optional[bool] = None, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Delegate /read-files execution to BridgeReadFilesService with binary guard.
  - execute_count_tokens_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Count Gemini tokens for text, batch texts, or turn parts via GeminiTokenCounter.
  - handle_get_route(cls, handler: Any, route: str, query_params: Dict[str, List[str]], origin: str, active_version: int) -> bool - Dispatch GET /workspace-files, /prompts, /prompt-registry, & /presets.
  - handle_post_route(cls, handler: Any, route: str, body: Dict[str, Any], origin: str, req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None) -> bool - Dispatch POST /seed-preset, /count-tokens, /read-*, and /pack routes.

### tasks/lib/python/mxy/tasks/BridgePackSpecBuilder.py (243 lines, 11,863 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgePackSpecBuilder.py))

- Summary: Upload-name disambiguation, packability, and file_spec builder for /pack.
- Class BridgePackSpecBuilder - Builds disambiguated text, binary media, and packed file_specs for /pack.
  - toSafeUploadName(raw_name: str) -> str - Mirror GeminiPageRuntime.toSafeUploadName (.json/.dot -> .txt wrapper).
  - isPackableTextFile(cls, file_path: Path) -> bool - Return True if file_path is a UTF-8 text file eligible for multi-file packing.
  - disambiguateUploadName(cls, rel_path: str, leaf_name: str, colliding_leaf_names_lower: Set[str]) -> str - Apply __ path disambiguation when leaf_name collides or is multi-project.
  - validatePackInputs(paths: WorkspacePaths, raw_files: Any, mode: str = 'auto', pack_name: Optional[Any] = None, active_files: Optional[Sequence[str]] = None) -> Tuple[Optional[Tuple[str, str]], Optional[Tuple[int, Dict[str, Any]]]] - Validate /pack mode, pack_name, files list, and optional active_files.
  - buildSingleBinarySpec(cls, paths: WorkspacePaths, norm_rel: str, bin_p: Path, colliding_leaves: Set[str], bridge_cls: Any = None) -> Dict[str, Any] - Build a streaming binary media spec or inline base64 binary spec.
  - buildIndividualSpecs(cls, paths: WorkspacePaths, text_items: Sequence[Tuple[str, Path]], binary_items: Sequence[Tuple[str, Path]], include_text: bool, bridge_cls: Any = None) -> List[Dict[str, Any]] - Build individual text, streaming binary media, and base64 binary specs.
  - assemblePackSpecs(cls, paths: WorkspacePaths, resolved_items: Sequence[Tuple[str, Path]], clean_mode: str, safe_pack_name: str, has_multipart_chat: bool, bridge_cls: Any = None) -> Tuple[Optional[Tuple[bool, Optional[str], Optional[Dict[str, Any]], List[Dict[str, Any]]]], Optional[Tuple[int, Dict[str, Any]]]] - Partition text/binary items, enforce tray cap, and build packed/individual specs.

### tasks/lib/python/mxy/tasks/BridgePostApplyFinalizer.py (480 lines, 22,769 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgePostApplyFinalizer.py))

- Summary: Post-apply vendor sync, broker commit, dashboard, test, and index finalizer.
- WMC Imports: mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator)
- Class BridgePostApplyFinalizer - Finalizes committed Mode B writes across vendor copies, brokers, tests, and indexes.
  - auto_sync_common_vendors(cls, paths: WorkspacePaths, written_rels: Sequence[str], sync_common_targets: Optional[Sequence[str]] = None, bridge_cls: Any = None) -> List[str] - Sync @mxy/core JS vendor copies and stamp sync_vendor attributions.
  - auto_sync_prompt_catalogs(cls, paths: WorkspacePaths, written_rels: Sequence[str]) -> List[str] - Compile MV3 prompts_catalog.json files when config/prompts/ changes.
  - should_defer_workspace_interface(cls, paths: WorkspacePaths, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, pending_parts: Optional[Sequence[Dict[str, Any]]] = None) -> bool - Return True during intermediate active-sprint batches; False at Stage-4 or non-sprint.
  - refresh_indexes_after_write(cls, paths: WorkspacePaths, indexer: InterfaceGenerator, active_ver: int, touched_projects: Sequence[str], eff_written: List[str], route_label: str, origin_session_id: Optional[str], origin_tab_id: Optional[Any], bridge_cls: Any = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, defer_workspace_interface: Optional[bool] = None) -> Tuple[int, int] - Refresh project and workspace interface, CLI, and inventory docs.
  - fast_forward_sprint_baselines(cls, paths: WorkspacePaths, sprint_id: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> List[str] - Auto-fast-forward sprint baseline_digests for safe writers.
  - record_ingest_attributions_and_baselines(cls, paths: WorkspacePaths, written_rels: Sequence[str], opts: Mapping[str, Any], ledger: Optional[Dict[str, Any]] = None, cur_batch: Optional[Dict[str, Any]] = None) -> None - Record sprint_ingest attributions and fast-forward sprint baselines.
  - finalize_post_apply(cls, paths: WorkspacePaths, targets: Dict[str, Path], active_ver: int, counts: Dict[str, int], written_rels: List[str], attach_directives: List[Dict[str, Any]], scheduler: TodoDagScheduler, applier: LedgerApplier, indexer: InterfaceGenerator, sprint_manifests: Optional[List[Dict[str, Any]]] = None, sprint_seeds: Optional[List[Dict[str, Any]]] = None, sprint_updates: Optional[List[Dict[str, Any]]] = None, read_requests: Optional[List[Dict[str, Any]] | List[str]] = None, pending_parts: Optional[List[Dict[str, Any]]] = None, sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False, is_verbose: bool = False, route_label: str = '/ingest', origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, phase_timings: Optional[Dict[str, int]] = None, bridge_cls: Any = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, turn_number: Optional[Any] = None) -> Dict[str, Any] - Sync vendors, update session broker/leases, run jailed tests, and refresh indexes.

### tasks/lib/python/mxy/tasks/BridgePromptsCatalogRoute.py (156 lines, 5,642 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgePromptsCatalogRoute.py))

- Summary: HTTP GET /prompts-catalog route listing named templates from config/prompts/.
- Class BridgePromptsCatalogRoute - Serves GET /prompts-catalog for HUD template browsing and insertion.
  - extractTemplateMeta(cls, paths: WorkspacePaths, file_path: Path, include_body: bool = False) -> Dict[str, Any] - Extract HUD-ready metadata and optional body for one prompt file.
  - buildCatalogPayload(cls, paths: WorkspacePaths, query_params: Optional[Mapping[str, Sequence[str]]] = None) -> Dict[str, Any] - Build sorted GET /prompts-catalog JSON payload with optional filters.
  - handleGetRoute(cls, handler: Any, route: str, query_params: Optional[Mapping[str, Sequence[str]]] = None, origin: str = '') -> bool - Dispatch GET /prompts-catalog on HodoBridgeHandler.

### tasks/lib/python/mxy/tasks/BridgeRawFileService.py (508 lines, 21,869 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeRawFileService.py))

- Summary: Workspace-contained binary media file_spec builder and GET /raw-file streamer.
- Class BridgeRawFileService - Streams workspace-contained binary media files via GET /raw-file.
  - mime_type_for_path(cls, path_or_name: Path | str) -> str - Return canonical MIME type for a workspace media or file path.
  - is_binary_media_path(cls, path_or_name: Path | str) -> bool - Return True when path_or_name has a streaming binary media suffix.
  - extract_audio_duration_sec(cls, file_path: Path, filename: Optional[str] = None, size_bytes: Optional[int] = None) -> Optional[float] - Compute audio duration_sec from span, MP4 mvhd, WAV header, or fallback.
  - compute_file_sha12(cls, file_path: Path, chunk_size: int = CHUNK_SIZE_BYTES) -> Tuple[str, int] - Stream file_path in fixed chunks and return (sha256_12, size_bytes).
  - build_raw_file_url(cls, rel_path: str, base_url: str = '') -> str - Build URL-encoded /raw-file?rel_path=... route or full URL.
  - build_binary_file_spec(cls, paths: WorkspacePaths, file_path: Path, rel_path: Optional[str] = None, upload_name: Optional[str] = None, sha256_12: Optional[str] = None, base_url: str = '') -> Dict[str, Any] - Build a streaming binary file_spec dict without UTF-8 decoding.
  - collect_sensitive_fragments(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> Tuple[str, ...] - Collect lowercase sensitive_path_fragments from defaults and allowlist.
  - resolve_raw_target(cls, paths: WorkspacePaths, raw_rel_path: Any, bridge_cls: Any = None) -> Tuple[Optional[Tuple[str, Path]], Optional[Tuple[int, Dict[str, Any]]]] - Validate workspace containment and secret blocks for GET /raw-file.
  - parse_byte_range(cls, range_header: Optional[str], total_size: int) -> Tuple[Optional[Tuple[int, int]], Optional[str]] - Parse HTTP Range header into inclusive (start, end) or error reason.
  - iter_file_chunks(cls, file_path: Path, start: int = 0, end: Optional[int] = None, chunk_size: int = CHUNK_SIZE_BYTES) -> Iterator[bytes] - Yield bounded 64 KB binary chunks across inclusive [start, end].
  - prepare_stream_response(cls, paths: WorkspacePaths, raw_rel_path: Any, range_header: Optional[str] = None, bridge_cls: Any = None, chunk_size: int = CHUNK_SIZE_BYTES) -> Tuple[int, Dict[str, str], Optional[Iterator[bytes]], Optional[Dict[str, Any]]] - Resolve target, apply Range, and return (status, headers, stream, err).
  - handle_get_route(cls, handler: Any, route: str, query_params: Mapping[str, Sequence[str]], origin: str = '', bridge_cls: Any = None) -> bool - Serve GET /raw-file on HodoBridgeHandler with 64 KB chunk streaming.

### tasks/lib/python/mxy/tasks/BridgeReadFilesService.py (473 lines, 25,086 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeReadFilesService.py))

- Summary: Workspace multi-file and #Symbol slice reader for HodoBridgeHandler.
- Class BridgeReadFilesService - Validates and executes /read-files requests across UTF-8 files and slices.
  - normalize_file_pad_id(cls, raw_id: Any) -> str - Validate optional F{n} file_pad_id (n >= 1) and default to 'F1'.
  - parse_line_range_spec(cls, raw_spec: str) -> Tuple[Optional[Tuple[int, int, str]], Optional[str]] - Parse L{start}-L{end} or L{start}-{end} into (start, end, canonical).
  - split_read_spec(cls, raw_spec: str) -> Tuple[str, Optional[str], Optional[str]] - Split a [READ] entry into (rel_path, canonical_slice_spec, error).
  - supports_read_slice(cls, target_path: Path, sym_part: str, registry: Optional[PatchFormatRegistry] = None) -> bool - Return True when target_path supports sym_part as #Lx-Ly or slice.
  - collect_read_specs(cls, paths: WorkspacePaths, raw_files: Any, raw_text: Optional[str]) -> Tuple[Optional[List[str]], Optional[List[Tuple[str, Path, Optional[str], str]]], Optional[Tuple[int, Dict[str, Any]]]] - Parse and validate /read-files paths (up to 24 files or slices).
  - format_scoped_pack_filename(prefix: str, payload_key: str, turn_number: Optional[Any] = None, fallback_turn: Optional[Any] = None, scope_hint: Optional[str] = None) -> str - Build '{prefix}_t{turn}_{scope6}.txt' filename with turn >= 1.
  - extract_probe_and_read_blocks(cls, paths: WorkspacePaths, raw_text: str) -> Tuple[Optional[str], List[str], Optional[str]] - Extract [PROBE] body and sibling [READ] specs from raw_text.
  - coalesce_discovery_probe_response(cls, paths: WorkspacePaths, probe_res: Dict[str, Any], read_specs: Sequence[str], gear_tag: str = '[HIGH]', probe_round: Optional[int] = None, turn_number: Optional[Any] = None, scope_hint: Optional[str] = None, threshold_bytes: Optional[int] = None, bridge_cls: Any = None, file_pad_id: Optional[Any] = None) -> Optional[Tuple[int, Dict[str, Any]]] - Coalesce sibling [READ] + [PROBE] into one discovery pack.
  - execute_read_files_request(cls, paths: WorkspacePaths, raw_files: Any = None, raw_text: Optional[str] = None, verbose: Optional[bool] = None, bridge_cls: Any = None, is_text_file_fn: Optional[Callable[[Path], bool]] = None, turn_number: Optional[Any] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, pack_result: bool = True, file_pad_id: Optional[Any] = None) -> Tuple[int, Dict[str, Any]] - Validate 1..24 workspace paths or slices and return results.

### tasks/lib/python/mxy/tasks/BridgeRequestLogFormatter.py (356 lines, 12,975 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeRequestLogFormatter.py))

- Summary: Request-tagged a..Z| stdout multiplexer and START/DONE banner formatter.
- Class BridgeRequestLogFormatter - Multiplexes bridge, REPL, probe, exec, and test stdout with a..Z| tags.
  - __init__(self, target_stream: Optional[Any] = None) -> None - Bind underlying unwrapped text stream and per-thread line buffers.
  - slot_for_seq(cls, seq: int) -> str - Map 1-based request number seq onto cycling 52-slot letter a..Z.
  - allocate_slot(cls) -> Tuple[int, str] - Atomically allocate and return the next monotonic (seq, letter) pair.
  - reset_state(cls, start_seq: int = 0, restore_stdout: bool = False) -> None - Reset sequence counter, active context, and optional stdout wrapper.
  - get_active_context(cls) -> Optional[Dict[str, Any]] - Return active request logging context dict for current flow, or None.
  - format_banner(cls, phase: str, seq: int, letter: str, action: str, detail: str = '', duration_sec: Optional[float] = None) -> str - Format a single-line '[gemclaw-req #N {letter} PHASE ...]' banner.
  - is_idle_queue_request(cls, route: str, body: Optional[Dict[str, Any]] = None, status_code: Optional[int] = None, payload: Optional[Dict[str, Any]] = None) -> bool - Return True when a queue route request is an idle peek or empty claim.
  - install_stdout(cls, stream: Optional[Any] = None) -> 'BridgeRequestLogFormatter' - Idempotently wrap sys.stdout (or explicit stream) for multiplexing.
  - begin_scope(cls, action: str, detail: str = '', stream: Optional[Any] = None, emit_banners: bool = True, inherit_existing: bool = True, bind_context: bool = True) -> Dict[str, Any] - Start or inherit a request logging scope and emit optional START.
  - end_scope(cls, ctx: Optional[Dict[str, Any]], status: str = '', detail: str = '') -> Optional[str] - Flush buffered lines, restore context, and emit idempotent DONE.
  - request_scope(cls, action: str, detail: str = '', stream: Optional[Any] = None, emit_banners: bool = True, inherit_existing: bool = True) -> Iterator[Dict[str, Any]] - Context manager wrapping an action in START/DONE and a..Z| logs.
  - wrap_callable(cls, fn: Callable[..., Any], ctx: Optional[Dict[str, Any]] = None) -> Callable[..., Any] - Bind active (or explicit) request context onto fn for worker threads.
  - write(self, text: str) -> int - Buffer and prefix lines with ' {letter}| ' when a scope is active.
  - flush(self) -> None - Flush the wrapped target stream under the stream write lock.

### tasks/lib/python/mxy/tasks/BridgeRequestRouter.py (99 lines, 4,173 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeRequestRouter.py))

- Summary: HTTP route handlers for Gemini model catalog ingestion and drift status.
- Class BridgeRequestRouter - Dispatches /model-catalog POST and GET endpoints for companion bridge.
  - record_model_catalog(cls, paths: WorkspacePaths, body: Any) -> Tuple[int, Dict[str, Any]] - Validate, persist, and drift-check a discovered per-slot model catalog.
  - get_model_catalog_payload(cls, paths: WorkspacePaths, qs: Optional[Mapping[str, Sequence[str]]] = None) -> Dict[str, Any] - Return cached per-slot discovered catalogs and drift summary.
  - handle_post_route(cls, handler: Any, path: str, body: Any, origin: str = '') -> bool - Handle POST /model-catalog on handler and return True when matched.
  - handle_get_route(cls, handler: Any, path: str, qs: Optional[Mapping[str, Sequence[str]]] = None, origin: str = '') -> bool - Handle GET /model-catalog and /model-catalog/drift on handler.

### tasks/lib/python/mxy/tasks/BridgeRuntimeCoordinator.py (506 lines, 20,640 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeRuntimeCoordinator.py))

- Summary: Bridge runtime singletons, multi-op telemetry, & /status snapshot builder.
- WMC Imports: mxy.tasks.AtomicFileStager (AtomicFileStager), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator), mxy.tasks.IssueBundleRecorder (IssueBundleRecorder), mxy.tasks.LeaseRegistry (LeaseRegistry), mxy.tasks.ModelCatalogDriftVerifier (ModelCatalogDriftVerifier), mxy.tasks.ProbeRunner (ProbeRunner), mxy.tasks.RuntimeVersionInspector (RuntimeVersionInspector), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.TracebackSliceExtractor (TracebackSliceExtractor), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker)
- Class BridgeRuntimeCoordinator - Coordinates bridge per-project locks, active_operations telemetry, singletons, and /status.
  - update_quota_status(cls, body: Mapping[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Validate and store a per-account Gemini usage quota snapshot in memory.
  - get_quota_status(cls, bridge_cls: Any = None, account_slot: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Return per-account Gemini quota snapshot summary for GET /status.
  - get_session_broker(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> WorkspaceSessionBroker - Return singleton WorkspaceSessionBroker bound to paths.projects_root.
  - get_lease_registry(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> LeaseRegistry - Return singleton LeaseRegistry bound to paths.projects_root.
  - get_tab_registry(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> BridgeTabRegistry - Return singleton BridgeTabRegistry bound to paths.projects_root.
  - get_probe_runner(cls, paths: WorkspacePaths, allow_unsandboxed_fallback: bool = False, bridge_cls: Any = None) -> ProbeRunner - Return cached ProbeRunner per workspace root so allowlist mtime hot-reload persists.
  - resolve_session_and_scope(cls, paths: WorkspacePaths, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Tuple[Optional[str], Optional[str]] - Normalize optional session_id and tab_id into (session_id, shard_scope_id).
  - extract_traceback_slices(paths: WorkspacePaths, ok_flag: bool, raw_output: str, log_sha12: Optional[str] = None, log_bytes: Optional[int] = None) -> List[Dict[str, Any]] - Extract or return memoized failing symbol slices on test failure.
  - enter_mutation_fifo(cls, route: str, session_id: Optional[str] = None, bridge_cls: Any = None, scopes: Optional[Sequence[str]] = None, mode: str = BridgeConcurrencyCoordinator.MODE_WRITE) -> int - Acquire FIFO-fair lock (wildcard WRITE when scopes omitted; per-project when scoped).
  - exit_mutation_fifo(cls, bridge_cls: Any = None, token_id: Optional[str] = None) -> None - Release held mutation or test lock to eligible FIFO waiters.
  - set_active_operation(cls, route: str, phase: str, session_id: Optional[str] = None, tab_id: Optional[Any] = None, started_at_iso: Optional[str] = None, started_at_epoch: Optional[float] = None, mono_start: Optional[float] = None, scopes: Optional[Sequence[str]] = None, op_id: Optional[str] = None, bridge_cls: Any = None) -> Dict[str, Any] - Publish thread-scoped active operation snapshot read by GET /status.
  - clear_active_operation(cls, bridge_cls: Any = None, op_id: Optional[str] = None) -> None - Clear calling thread's active operation entry once route finishes.
  - get_active_operations(cls, bridge_cls: Any = None) -> List[Dict[str, Any]] - Read ordered list of all currently active operations for GET /status.
  - get_active_operation(cls, bridge_cls: Any = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Optional[Dict[str, Any]] - Read caller-matched (or oldest) active_operation snapshot for GET /status.
  - build_status_payload(cls, handler: Any, qs: Dict[str, List[str]], active_ver: Optional[int] = None) -> Dict[str, Any] - Assemble lock-free GET /status snapshot with multi-op telemetry.

### tasks/lib/python/mxy/tasks/BridgeSecurityGateInspector.py (728 lines, 31,288 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeSecurityGateInspector.py))

- Summary: Control-plane path guard, high-risk code scanner, base-hash, & pre-write gate.
- WMC Imports: mxy.tasks.BridgePackAndWorkspaceRoutes (BridgePackAndWorkspaceRoutes), mxy.tasks.BridgeSessionAndLeaseRoutes (BridgeSessionAndLeaseRoutes), mxy.tasks.BridgeWorkspaceCatalog (BridgeWorkspaceCatalog), mxy.tasks.FileAttributionLedger (FileAttributionLedger), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.BridgePostApplyFinalizer (BridgePostApplyFinalizer), mxy.tasks.ExecQueueStore (ExecQueueStore)
- Class BridgeSecurityGateInspector - Inspects Mode B mutations for control-plane edits, risky primitives, & write conflicts.
  - strip_mixed_generated_doc_blocks(cls, paths: WorkspacePaths, raw_text: str) -> Tuple[str, List[str]] - Strip generated CLI/INTERFACE/INVENTORY blocks when other blocks exist.
  - guard_generated_doc_writes(cls, blocks: Dict[str, Any], resolved_patch_files: Sequence[Tuple[str, Path, str]] = ()) -> Tuple[List[str], List[Tuple[str, Path, str]], Optional[Tuple[int, Dict[str, Any]]]] - Strip mixed generated-doc writes or reject standalone edits with 422.
  - format_high_risk_hint(cls, findings: Sequence[Dict[str, str]]) -> str - Return a self-teaching remediation hint when high-risk findings match.
  - is_protected_control_plane_path(cls, norm_rel: str) -> bool - Return True if norm_rel is a build, runner, bridge, secret, or allowlist path.
  - is_exec_auth_token_path(cls, raw_path: Any) -> bool - Return True when raw_path points to the host-only .exec_auth_token secret.
  - extract_client_header(cls, headers: Any) -> Tuple[Optional[str], str] - Extract first matching X-Chatx-Client or legacy client header.
  - validate_client_header(cls, headers: Any) -> Tuple[bool, str] - Accept valid X-Chatx-Client or legacy client header prefixes.
  - evaluate_exec_queue_http_gate(cls, paths: WorkspacePaths, action: str, headers: Any = None) -> Optional[Tuple[int, Dict[str, Any]]] - Reject browser Origin/Sec-Fetch-Site or missing 0600 X-Wmc-Exec-Token on /exec-queue.
  - normalize_authorized_control_plane_files(cls, paths: WorkspacePaths, raw_authorized: Optional[Iterable[str]]) -> Set[str] - Normalize scoped pre-authorized paths while unconditionally excluding config/probe/*.
  - scan_python_high_risk(cls, code_text: str, allow_part_fallback: bool = False) -> List[str] - Inspect Python AST for destructive filesystem or arbitrary shell primitives.
  - scan_js_high_risk(cls, code_text: str) -> List[str] - Scan comment-stripped JS/TS code for shell execution or recursive rmSync.
  - scan_shell_high_risk(cls, code_text: str) -> List[str] - Scan shell scripts for sudo, recursive or forced rm, or disk formatting.
  - inspect_high_risk_operations(cls, paths: WorkspacePaths, blocks: Dict[str, Any], authorized_control_plane_files: Optional[Iterable[str]] = None) -> List[Dict[str, str]] - Return list of unauthorized control-plane or high-risk code findings across FILE/FILE_PART/PATCH.
  - check_base_hash_conflicts(cls, file_entries: List[Tuple[str, Path, str]], base_hashes: Dict[str, str]) -> List[Dict[str, str]] - Detect files modified externally since the chat bundle was uploaded.
  - evaluate_ingest_write_gates(cls, paths: WorkspacePaths, blocks: Dict[str, Any], resolved_patch_files: Sequence[Tuple[str, Path, str]], eff_sess: Optional[str], base_hashes: Optional[Dict[str, str]], symbol_base_hashes: Optional[Dict[str, str]], force_overwrite: bool, allow_high_risk: bool, authorized_control_plane_files: Optional[Iterable[str]], is_verbose: bool, bridge_cls: Any = None, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None) -> Optional[Tuple[int, Dict[str, Any]]] - Evaluate generated-doc, compaction, commuting 409, and 422 gates.

### tasks/lib/python/mxy/tasks/BridgeSessionAndLeaseRoutes.py (177 lines, 8,164 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeSessionAndLeaseRoutes.py))

- Summary: HTTP route collaborator for multi-session working-set sync and predictive file leases.
- WMC Imports: mxy.tasks.LeaseRegistry (LeaseRegistry), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker)
- Class BridgeSessionAndLeaseRoutes - Serves /session-sync and /release-leases across WorkspaceSessionBroker & LeaseRegistry.
  - get_session_broker(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> WorkspaceSessionBroker - Return singleton WorkspaceSessionBroker bound to paths.projects_root.
  - get_lease_registry(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> LeaseRegistry - Return singleton LeaseRegistry bound to paths.projects_root.
  - execute_session_sync_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Synchronize session Read/Write sets, compaction state, and file leases.
  - execute_release_leases_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Release completed file leases or reap all session state on tab close.
  - handle_post_route(cls, handler: Any, route: str, body: Dict[str, Any], origin: str) -> bool - Dispatch POST /session-sync and /release-leases routes.

### tasks/lib/python/mxy/tasks/BridgeSprintAndSessionRoutes.py (675 lines, 36,437 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeSprintAndSessionRoutes.py))

- Summary: HTTP route collaborator for sprint ledgers, launch claims, reconciliation, and actions.
- Class BridgeSprintAndSessionRoutes - Serves /sprint-ledger, /reconcile-sprint, /claim-sprint-launch, /complete-sprint, & leases.
  - register_corpus_hook(cls, hook_slug: str, callback: Callable[[WorkspacePaths, Dict[str, Any]], Dict[str, Any]]) -> str - Register an in-process POST /corpus-hook plugin callback by validated slug.
  - clear_corpus_hooks(cls) -> None - Clear all registered POST /corpus-hook callbacks for isolated tests.
  - execute_corpus_hook(cls, paths: WorkspacePaths, body: Mapping[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Execute a POST /corpus-hook built-in or plugin via CorpusPostBatchHookDispatcher.
  - peek_pending_sprint_launch(cls, paths: WorkspacePaths, bridge_cls: Any = None) -> Optional[Dict[str, Any]] - Return lightweight metadata for pending_sprint_launch.json without claiming it.
  - execute_claim_sprint_launch(cls, paths: WorkspacePaths, expected_launch_id: Optional[str] = None, verbose: Optional[bool] = None, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Atomically claim and remove tasks/data/pending_sprint_launch.json.
  - execute_complete_sprint(cls, paths: WorkspacePaths, sprint_id: str = '', title: str = '', manual_actions: Any = None, completed_batches: Any = None, verbose: Optional[bool] = None, bridge_cls: Any = None, auto_seal: Optional[bool] = None) -> Tuple[int, Dict[str, Any]] - Accumulate manual actions, auto-bump SemVer, and optionally seal sprint.
  - execute_sprint_ledger_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Execute headless SprintStateLedger queries and mutations for GemX and OpenClaw.
  - execute_reconcile_sprint(cls, paths: WorkspacePaths, sprint_id: Any = '', started_at_epoch: Any = 0.0, expected_files: Any = None, verbose: Optional[bool] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Reconcile sprint expected_files, PART=k/N staging, and ledger hashes.
  - execute_session_sync_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Delegate /session-sync execution to BridgeSessionAndLeaseRoutes.
  - execute_release_leases_request(cls, paths: WorkspacePaths, body: Dict[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Delegate /release-leases execution to BridgeSessionAndLeaseRoutes.
  - handle_post_route(cls, handler: Any, route: str, body: Dict[str, Any], origin: str, req_session_id: Any = None, req_tab_id: Any = None, req_chat_scope: Any = None) -> bool - Dispatch POST sprint-ledger, reconcile, launch-claim, complete, corpus-hook, & leases.

### tasks/lib/python/mxy/tasks/BridgeStatusSnapshotBuilder.py (507 lines, 21,409 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeStatusSnapshotBuilder.py))

- Summary: Uncached GET /status snapshot, live overlay, steer, & quota status builder.
- Class BridgeStatusSnapshotBuilder - Assembles GET /status snapshots, live overlays, steer summaries, & quota state.
  - normalizeAccountSlot(raw_slot: Any = None, chat_scope: Optional[str] = None) -> Optional[str] - Normalize an optional /u/{N} account slot integer or path prefix to string.
  - coerceOptionalPct(raw_val: Any, field_name: str) -> Tuple[Optional[float], Optional[str]] - Validate an optional percentage value in [0.0, 100.0].
  - coerceOptionalEpochMs(raw_val: Any, field_name: str) -> Tuple[Optional[int], Optional[str]] - Validate an optional positive epoch millisecond (or second) timestamp.
  - updateQuotaStatus(cls, body: Mapping[str, Any], r_lock: threading.Lock, r_box: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Validate and store a per-account Gemini usage quota snapshot in memory.
  - getQuotaStatus(cls, r_lock: threading.Lock, r_box: Dict[str, Any], account_slot: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Return per-account Gemini quota snapshot summary for GET /status.
  - collectDaemonTelemetry(handler: Any, bridge_cls: Any, r_box: Mapping[str, Any], watchdog: Optional[Any]) -> Dict[str, Any] - Collect optional started_at_ns and watchdog status snapshot.
  - collectSprintSteerStatus(paths: WorkspacePaths, sprint_ledger: SprintStateLedger, active_index: Mapping[str, Any], session_id: Optional[str], chat_scope: Optional[str], explicit_sprint_id: Optional[str] = None) -> Optional[Dict[str, Any]] - Drain .dynamic.md, reconcile ledger deliveries, and return steering summary.
  - buildUncached(cls, handler: Any, paths: WorkspacePaths, bridge_cls: Any, coordinator_cls: Any, raw_sess: Optional[str], raw_tab: Optional[Any], raw_scope: Optional[str], raw_slot: Optional[str], raw_sprint: Optional[str], eff_sess: Optional[str], eff_scope: Optional[str], active_ver: Optional[int]) -> Dict[str, Any] - Build fresh GET /status snapshot from workspace state and queues.
  - beginHttpTiming(cls, handler: Any, method: str, raw_path: str, coordinator_cls: Any) -> Tuple[str, Dict[str, List[str]], Optional[str]] - Start wall/CPU request timing and apply /status query heartbeat metadata.
  - bindPostTimingBody(cls, handler: Any, body: Mapping[str, Any]) -> Tuple[Optional[str], Optional[Any], Optional[str], Optional[str]] - Bind POST provenance and optional heartbeat fields onto active timing.
  - finishHttpTiming(cls, handler: Any, status_code: int, coordinator_cls: Any) -> Optional[Dict[str, Any]] - Record completed HTTP wall/CPU timing into BridgeTabRegistry.
  - dispatchGetTabs(cls, handler: Any, route: str, qs: Mapping[str, List[str]], origin: str, coordinator_cls: Any) -> bool - Dispatch GET /tabs through BridgeTabRegistry.handle_get_route.
  - applyLiveOverlay(cls, snap: Dict[str, Any], handler: Any, bridge_cls: Any, coordinator_cls: Any, cache: StatusSnapshotCache, eff_sess: Optional[str], raw_tab: Optional[Any], raw_slot: Optional[str], raw_scope: Optional[str]) -> None - Overlay lock-free in-memory active operations, quota, and watchdog.

### tasks/lib/python/mxy/tasks/BridgeTabRegistry.py (750 lines, 32,387 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeTabRegistry.py))

- Summary: Thread-safe per-tab telemetry registry with rolling windows and CPU time.
- Class BridgeTabRegistry - Tracks live Gemini tabs, heartbeats, and 1m/10m/60m command vs poll metrics.
  - __init__(self, stale_sec: float = DEFAULT_STALE_SEC, mono_clock: Callable[[], float] = time.monotonic, wall_clock: Callable[[], float] = time.time, cpu_clock: Callable[[], float] = time.thread_time) -> None - Bind stale TTL and injectable monotonic, wall, and thread CPU clocks.
  - classify_request(cls, method: str, route: str) -> bool - Return True when HTTP method/route is poll traffic rather than command.
  - extract_heartbeat_from_query(cls, query_params: Optional[Mapping[str, Sequence[str]]]) -> Dict[str, Any] - Extract optional tab title, sprint, and JS-heap fields from query params.
  - begin_timing(self) -> Tuple[float, float] - Capture (mono_start, cpu_start) timestamps for an HTTP request.
  - record_request(self, method: str, route: str, *, wall_ms: Optional[float] = None, cpu_ms: Optional[float] = None, started_timing: Optional[Tuple[float, float]] = None, tab_id: Any = None, session_id: Optional[str] = None, chat_scope: Optional[str] = None, status_code: int = 200, heartbeat: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Record one HTTP request with wall/CPU ms and optional heartbeat info.
  - update_heartbeat(self, metadata: Mapping[str, Any]) -> Dict[str, Any] - Update tab title, sprint, and JS-heap fields from a tab heartbeat.
  - sync_open_tabs(self, open_tabs: Sequence[Mapping[str, Any]], last_focused_tab_id: Any = None) -> List[Dict[str, Any]] - Reconcile authoritative open Gemini tabs and prune closed tab records.
  - build_tabs_payload(self, include_stale: bool = False, include_unscoped: bool = False) -> Dict[str, Any] - Build complete GET /tabs JSON telemetry payload across tracked tabs.
  - build_status_telemetry(self, tab_id: Any = None, session_id: Optional[str] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Build compact tab_telemetry overlay for GET /status and #gxDot tooltips.
  - handle_get_route(cls, handler: Any, route: str, query_params: Optional[Mapping[str, Sequence[str]]] = None, origin: str = '', registry: Optional['BridgeTabRegistry'] = None) -> bool - Dispatch GET /tabs on HodoBridgeHandler and return True when matched.
  - reset(self) -> None - Clear all tracked tabs and rolling request events for isolated tests.

### tasks/lib/python/mxy/tasks/BridgeTabsReporter.py (410 lines, 16,200 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeTabsReporter.py))

- Summary: HTTP client and TextTable CLI reporter for ChelaX GET /tabs telemetry.
- WMC Imports: mxy.core (log)
- Class BridgeTabsReporter - Queries GET /tabs on localhost:8766 and formats rolling telemetry tables.
  - __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout_sec: float = DEFAULT_TIMEOUT_SEC, http_get_fn: Optional[HttpGetFn] = None, sleep_fn: Callable[[float], None] = time.sleep, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None) -> None - Bind bridge host, port, timeout, and injectable HTTP/sleep/IO seams.
  - buildUrl(self, include_stale: bool = False, include_unscoped: bool = False) -> str - Build the GET /tabs URL with optional stale and unscoped query flags.
  - fetchTabs(self, include_stale: bool = False, include_unscoped: bool = False) -> Dict[str, Any] - Fetch and decode GET /tabs telemetry from the ChelaX bridge.
  - sortTabs(cls, tabs: Sequence[Mapping[str, Any]], sort_by: str = DEFAULT_SORT, window: str = DEFAULT_WINDOW) -> List[Dict[str, Any]] - Sort tab telemetry rows deterministically by the selected metric key.
  - formatTable(cls, payload: Mapping[str, Any], window: str = DEFAULT_WINDOW, sort_by: str = DEFAULT_SORT, max_width: Optional[int] = None) -> str - Render GET /tabs payload as an aligned TextTable report string.
  - buildParser(cls) -> argparse.ArgumentParser - Build zero-CWD argument parser for chatx_tabs.py.
  - runCli(cls, argv: Optional[Sequence[str]] = None, http_get_fn: Optional[HttpGetFn] = None, sleep_fn: Callable[[float], None] = time.sleep, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None, max_cycles: Optional[int] = None) -> int - Execute chelax_tabs CLI once or in --watch mode and return exit code.

### tasks/lib/python/mxy/tasks/BridgeTestStatusStore.py (293 lines, 13,994 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeTestStatusStore.py))

- Summary: Sharded test-status lookup, seq-id stamping, & ack store for ChelaX bridge.
- WMC Imports: mxy.core (workspace)
- Class BridgeTestStatusStore - Manages sharded test-run status reads, seq stamps, and acknowledgements.
  - ensureTestSeqStamps(paths: WorkspacePaths, payload: Optional[Dict[str, Any]], allocate_if_missing: bool = False) -> Tuple[Optional[int], int] - Resolve or allocate monotonic (test_run_id, ingest_seq) on test payloads.
  - extractTracebackSlices(cls, paths: WorkspacePaths, ok_flag: bool, raw_output: str, bridge_cls: Any = None, log_sha12: Optional[str] = None, log_bytes: Optional[int] = None) -> List[Dict[str, Any]] - Extract or return memoized failing symbol slices on test failure.
  - findMatchingTestShard(paths: WorkspacePaths, c_sess: str, c_tab: str, include_unscoped: bool = False) -> Optional[WorkspacePaths] - Locate newest .test_runs shard matching session/tab (or latest overall).
  - resolveIsolatedTestPaths(cls, paths: WorkspacePaths, chat_scope: Optional[str], session_id: Optional[str], tab_id: Optional[Any]) -> Tuple[Optional[WorkspacePaths], bool, str, str] - Resolve sharded WorkspacePaths for isolated callers without global fallback.
  - readLastTestStatus(cls, paths: WorkspacePaths, include_output: bool = False, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, bridge_cls: Any = None) -> Dict[str, Any] - Load sharded per-chat/session test status without unscoped fallback.
  - executeAckTestRun(cls, paths: WorkspacePaths, mtime: Optional[Any] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, bridge_cls: Any = None, test_run_id: Optional[Any] = None) -> Tuple[int, Dict[str, Any]] - Mark target sharded (or explicit CLI) last_test_run.json acknowledged.

### tasks/lib/python/mxy/tasks/BridgeVendorAndIndexSyncer.py (420 lines, 17,304 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeVendorAndIndexSyncer.py))

- Summary: Vendor sync, prompt catalog compilation, & post-write index refresh collaborator.
- WMC Imports: mxy.core (workspace)
- Class BridgeVendorAndIndexSyncer - Syncs @mxy/core JS vendors, prompt catalogs, and post-write workspace indexes.
  - resolveVendorEngineCls(bridge_cls: Any = None) -> Any - Resolve VendorSyncEngine via bridge_cls module globals when patched in tests.
  - collectProjectsToSync(cls, paths: WorkspacePaths, src_dir: Path, cfg: Dict[str, Any], written_rels: Sequence[str], sync_common_targets: Optional[Sequence[str]]) -> List[str] - Select downstream projects needing @mxy/core JS vendor sync.
  - autoSyncCommonVendors(cls, paths: WorkspacePaths, written_rels: Sequence[str], sync_common_targets: Optional[Sequence[str]] = None, bridge_cls: Any = None) -> List[str] - Sync @mxy/core JS vendor copies, stamp attributions, and bump MV3 SemVer.
  - autoSyncPromptCatalogs(cls, paths: WorkspacePaths, written_rels: Sequence[str]) -> List[str] - Compile MV3 prompts_catalog.json files and prune config/prompts backups.
  - shouldDeferWorkspaceInterface(cls, paths: WorkspacePaths, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, pending_parts: Optional[Sequence[Dict[str, Any]]] = None) -> bool - Return True during intermediate active-sprint batches; False at Stage-4 or non-sprint.
  - refreshIndexesAfterWrite(cls, paths: WorkspacePaths, indexer: InterfaceGenerator, active_ver: int, touched_projects: Sequence[str], eff_written: List[str], route_label: str, origin_session_id: Optional[str], origin_tab_id: Optional[Any], bridge_cls: Any = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, defer_workspace_interface: Optional[bool] = None) -> Tuple[int, int] - Refresh project and workspace interface, CLI, and inventory docs.

### tasks/lib/python/mxy/tasks/BridgeWorkspaceCatalog.py (727 lines, 30,487 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestBridgeWorkspaceCatalog.py))

- Summary: Workspace file catalog, bundle freshness manager, SHA-12 cache, and prompt loader.
- WMC Imports: mxy.core.workspace.PromptLoader (PromptLoader), mxy.tasks.InterfaceGenerator (InterfaceGenerator), mxy.tasks.ProjectBundler (ProjectBundler), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.WorkspaceTreeScanner (WorkspaceTreeScanner), mxy.core.workspace.ProjectPromptRegistry (ProjectPromptRegistry), mxy.tasks.GeminiChatArchiveService (GeminiChatArchiveService), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator)
- Class BridgeWorkspaceCatalog - Manages workspace file enumeration, bundle freshness, SHA-12 caches, and prompt registries.
  - compute_sha12_text(text: str) -> str - Compute 12-char lowercase hex SHA-256 matching ProjectBundler manifest digests.
  - cached_file_sha12(cls, abs_path: Path, bridge_cls: Any = None, cache_lock: Optional[threading.Lock] = None) -> Optional[str] - Return 12-char SHA-256 digest cached by (st_mtime_ns, st_size).
  - parse_bundle_manifest_entries(cls, raw_text: str, paths: Optional[WorkspacePaths] = None, bridge_cls: Any = None) -> List[Dict[str, Any]] - Extract constituent file entries from a METACLAW bundle or pack header.
  - load_canonical_prompts(cls, paths: WorkspacePaths) -> Dict[str, Any] - Load canonical config/prompts/*.md templates via shared PromptLoader.
  - load_prompt_registry_response(cls, paths: WorkspacePaths, query_params: Optional[Dict[str, List[str]]] = None) -> Tuple[int, Dict[str, Any]] - Load ProjectPromptRegistry snapshot for GET /prompt-registry.
  - ensure_fresh_project_bundles(cls, paths: WorkspacePaths, project_names: Optional[Iterable[str]] = None, refresh_workspace_inventory: bool = True, bridge_cls: Any = None, bundle_lock: Optional[threading.Lock] = None) -> List[str] - Auto-rebuild stale project bundles and ensure persisted project/workspace inventories.
  - stitch_workspace_interface(cls, paths: WorkspacePaths, indexer: Optional[InterfaceGenerator] = None) -> Path - Render slim model-agnostic WORKSPACE_INTERFACE.md without regenerating per-project files.
  - stitch_workspace_inventory(cls, paths: WorkspacePaths, indexer: Optional[InterfaceGenerator] = None) -> Path - Assemble WORKSPACE_INVENTORY.md reusing persisted INVENTORY.md on untouched projects.
  - build_file_entry_dict(cls, paths: WorkspacePaths, abs_path: Path, category: str, external_only: bool = False, bridge_cls: Any = None) -> Optional[Dict[str, Any]] - Build structured metadata, sha256_12, and optional METACLAW manifest_files.
  - scan_downloads_metaclaw_packs(cls, paths: WorkspacePaths, downloads_dir: Optional[Path], bridge_cls: Any = None) -> List[Dict[str, Any]] - Perform read-only header scan of METACLAW packs and bundles inside downloads_dir.
  - list_workspace_files(cls, paths: WorkspacePaths, downloads_dir: Optional[Path] = None, bridge_cls: Any = None, bypass_cache: bool = False) -> List[Dict[str, Any]] - Collect bundles, inventories, governance docs, configs, RFQ specs, chats, and packs.

### tasks/lib/python/mxy/tasks/CapabilityDiscoveryService.py (174 lines, 7,142 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCapabilityDiscoveryService.py))

- Summary: Dynamic capability discovery across optional sibling repos and host OS adapters.
- WMC Imports: mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.ProbeRunner (ProbeRunner), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class CapabilityDiscoveryService - Probes installed optional sibling repos and cross-OS runtime capabilities.
  - __init__(self, paths: WorkspacePaths, os_adapter: Optional[OsPlatformAdapter] = None, sandbox_bin: Optional[Path] = None) -> None - Bind WorkspacePaths, optional OsPlatformAdapter, and Seatbelt binary path.
  - probe_sibling(self, name_or_alias: str) -> Dict[str, Any] - Probe a single optional sibling repo by canonical ID or alias.
  - is_sibling_available(self, name_or_alias: str) -> bool - Return True when canonical sibling or alias is installed in projects_root.
  - discover(self, bridge_version: Optional[str] = None, seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None, seatbelt_inherited_fn: Optional[Callable[[], bool]] = None) -> Dict[str, Any] - Build JSON-serializable host OS and optional sibling capability map.
  - execute_request(cls, paths: WorkspacePaths, bridge_version: Optional[str] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> Tuple[int, Dict[str, Any]] - Execute GET /capabilities and return (200, capabilities_payload).

### tasks/lib/python/mxy/tasks/CaptureDirectiveValidator.py (749 lines, 40,931 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCaptureDirectiveValidator.py))

- Summary: Schema validator for Mode B [ATTACH], [SPRINT], and [SPRINT_UPDATE] directives.
- WMC Imports: mxy.tasks.AppendDirectiveApplier (AppendDirectiveApplier), mxy.tasks.MemDirectiveApplier (MemDirectiveApplier)
- Class CaptureDirectiveValidator - Validates Mode B JSON directives and delegates sprint launch and download helpers.
  - validate_attach_directive(cls, paths: WorkspacePaths, validator: CodeValidator, raw_attach_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate an [ATTACH] ... [/ATTACH] JSON directive.
  - validate_append_directive(cls, paths: WorkspacePaths, validator: CodeValidator, raw_arg: str, raw_body: str) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]] - Validate a lock-safe [APPEND:rel/path] directive via AppendDirectiveApplier.
  - validate_mem_directive(cls, validator: CodeValidator, raw_mem_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]] - Validate a Mode B [MEM] ... [/MEM] directive via MemDirectiveApplier.
  - validate_fence_categories(cls, fence_or_blocks: Any, allow_historical_replay: bool = False) -> Tuple[Optional[str], Optional[str]] - Validate single-category Mode B fence purity and new-file '_and_' gate.
  - normalize_manual_action(cls, raw_item: Any) -> Optional[Dict[str, str]] - Normalize a manual action string or dict into {'title', 'command', 'note'}.
  - validate_manual_actions(cls, raw_actions: Any, context_label: str, field_name: str = 'manual_actions') -> Tuple[Optional[List[Dict[str, str]]], Optional[str]] - Validate and deduplicate manual_actions or append_manual_actions lists.
  - derive_test_mirror_path(cls, rel_path: str) -> Optional[str] - Return 1:1 s/lib/tests/ TestClass mirror path for a workspace lib module, or None.
  - is_valid_sprint_id(cls, raw_sprint_id: Any, allow_legacy: bool = False) -> bool - Return True when raw_sprint_id matches <=16-char Blueprint (or <=80-char legacy) cap.
  - validate_sprint_seed_manifest(cls, paths: WorkspacePaths, validator: CodeValidator, raw_sprint_text: str, allow_legacy_sprint_id: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a Stage-0 batchless [SPRINT] discovery seed manifest.
  - validate_sprint_manifest(cls, paths: WorkspacePaths, validator: CodeValidator, raw_sprint_text: str, allow_legacy_sprint_id: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a Turn-0 [SPRINT] ... [/SPRINT] JSON manifest.
  - validate_sprint_update(cls, paths: WorkspacePaths, validator: CodeValidator, raw_update_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a dynamic [SPRINT_UPDATE] ... [/SPRINT_UPDATE] JSON directive.
  - is_batchless_sprint_object(raw_obj: Any) -> bool - Return True if raw_obj is a dict whose 'batches' field is absent, None, or [].
  - parse_sprint_launch_text(cls, parser: Any, raw_text: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]] - Parse a --sprint file payload into ('seed'|'manifest', payload, err).
  - write_pending_sprint_launch(paths: WorkspacePaths, kind: str, payload: Dict[str, Any], source_file: str = 'cli') -> Dict[str, Any] - Atomically write tasks/data/pending_sprint_launch.json and return record.
  - is_candidate_download(cls, filename: str) -> bool - Return True if filename matches Gemini's one-click code download naming.
  - find_newest_download(cls, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0) -> Optional[Path] - Locate newest unprocessed Gemini download file newer than watermark_mtime.

### tasks/lib/python/mxy/tasks/CaptureFenceCategoryValidator.py (326 lines, 13,626 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCaptureFenceCategoryValidator.py))

- Summary: Single-category Mode B fence validator with historical replay compatibility.
- Class CaptureFenceCategoryValidator - Validates single-category Mode B fences with historical replay support.
  - classifyChannel(cls, channel: str) -> Optional[str] - Map a Mode B channel token onto its canonical fence category, or None.
  - collectCategories(cls, parse_or_blocks: Mapping[str, Any]) -> Dict[str, List[str]] - Extract ordered category-to-channels mapping from parsed Mode B data.
  - scanRawFenceChannels(cls, raw_text: str) -> List[str] - Scan top-level Mode B channels in raw fence text ignoring code bodies.
  - validateCategories(cls, category_channels: Mapping[str, Sequence[str]], allow_historical_replay: bool = False) -> Tuple[Optional[str], Optional[Dict[str, Any]]] - Enforce single-category purity unless historical replay permits mix.
  - validateParseResult(cls, parse_or_blocks: Mapping[str, Any], allow_historical_replay: bool = False) -> Tuple[Optional[str], Optional[str]] - Validate a parsed blocks or quarantine dict for single-category purity.
  - validateRawFence(cls, raw_text: str, allow_historical_replay: bool = False) -> Tuple[Optional[str], Optional[str]] - Validate raw Mode B fence text for single-category purity.
  - reconcileParseResult(cls, parse_res: Dict[str, Any], allow_historical_replay: bool = False) -> Dict[str, Any] - Stamp fence category metadata, category errors, and new-file '_and_' gate.

### tasks/lib/python/mxy/tasks/CaptureFilenameGate.py (135 lines, 5,582 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCaptureFilenameGate.py))

- Summary: Mechanical Mode B filename gate rejecting new '_and_' file stems.
- Class CaptureFilenameGate - Rejects newly created Mode B FILE paths whose basename stem contains '_and_'.
  - hasConjunctionStem(cls, rel_path_or_name: str | Path) -> bool - Return True when basename stem contains '_and_' case-insensitively.
  - formatViolationMessage(cls, rel_path: str) -> str - Return self-teaching 422 fix hint for a new '_and_' Mode B FILE path.
  - validateNewFilePath(cls, rel_path: str, target_path: Optional[Path] = None) -> Optional[str] - Validate one Mode B FILE path, exempting existing on-disk files.
  - collectViolations(cls, parse_or_blocks: Mapping[str, Any]) -> List[Dict[str, Any]] - Collect deduplicated 422 filename errors for newly created FILE paths.
  - validateParseResult(cls, parse_or_blocks: Mapping[str, Any]) -> Optional[str] - Return first 422 filename violation message for parsed blocks, or None.
  - reconcileParseResult(cls, parse_res: Dict[str, Any]) -> Dict[str, Any] - Append new-file '_and_' violations onto a CaptureParser result dict.

### tasks/lib/python/mxy/tasks/CaptureLaunchAndDownloadHelper.py (363 lines, 16,353 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCaptureLaunchAndDownloadHelper.py))

- Summary: CLI --sprint launch file parser, short pack namer, & Gemini download locator.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class CaptureLaunchAndDownloadHelper - Handles CLI sprint launch payloads, <=20-char pack slugs, and download discovery.
  - format_short_pack_name(cls, raw_name: Any = None, sprint_id: str = '', batch_id: str = '', default_name: str = 'pack.txt', max_chars: int = MAX_PACK_NAME_CHARS) -> str - Format a deterministic <= 14-char .txt pack filename from sprint_id/batch_id or raw_name.
  - is_data_only_artifact_path(cls, raw_path: Any) -> bool - Return True when raw_path is a safe non-code artifact under proj/data/....
  - is_data_only_launch_payload(cls, payload: Any) -> bool - Return True when payload sets data_only: true or 100% of batch expected_files are data artifacts.
  - is_batchless_sprint_object(raw_obj: Any) -> bool - Return True if raw_obj is a dict whose 'batches' field is absent, None, or [].
  - parse_sprint_launch_text(cls, parser: Any, raw_text: str, seed_validator: Callable[[WorkspacePaths, CodeValidator, str], Tuple[Optional[Dict[str, Any]], Optional[str]]], manifest_validator: Callable[[WorkspacePaths, CodeValidator, str], Tuple[Optional[Dict[str, Any]], Optional[str]]]) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]] - Parse a --sprint file payload (tagged [SPRINT] or raw JSON) into ('seed'|'manifest', payload, err).
  - write_pending_sprint_launch(cls, paths: WorkspacePaths, kind: str, payload: Dict[str, Any], source_file: str = 'cli') -> Dict[str, Any] - Atomically write tasks/data/pending_sprint_launch.json and return record.
  - is_candidate_download(cls, filename: str) -> bool - Return True if filename matches Gemini's one-click code download naming.
  - find_newest_download(cls, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0) -> Optional[Path] - Locate newest unprocessed Gemini download file newer than watermark_mtime.

### tasks/lib/python/mxy/tasks/CaptureParser.py (1203 lines, 57,576 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCaptureParser.py) | Frozen Monolith: 0 net growth (ratchet <= 1265L))

- Summary: Strict 5-backtick capture parser with multi-error collection and quarantine extraction.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.JsonPatchApplier (JsonPatchApplier), mxy.tasks.PatchFormatRegistry (PatchFormatRegistry), mxy.tasks.SymbolPatchApplier (SymbolPatchApplier), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.RfqCaptureNormalizer (RfqCaptureNormalizer), mxy.tasks.BridgeReadFilesService (BridgeReadFilesService), mxy.tasks.CaptureDirectiveValidator (CaptureDirectiveValidator), mxy.tasks.EmacsPromptExtractor (EmacsPromptExtractor)
- Class CaptureParser - Parses [FILE], [FILE PART=k/N], [PATCH], [JSON], [TODO], [REM], [ADD], [PROBE], [READ], [ATTACH], [SPRINT], and [SPRINT_UPDATE].
  - __init__(self, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, allow_historical_replay: bool = False) -> None - Bind workspace paths, validator, patch registry, and Mode B reconcilers.
  - extract_error_line(cls, err_msg: str) -> int - Extract 1-indexed file line number from a Python, JSON, or Node syntax error.
  - parse_file_tag_arg(self, raw_arg: str) -> Tuple[str, Optional[int], Optional[int], Optional[str]] - Parse [FILE:rel/path] or [FILE:rel/path PART=k/N]; return (path, idx, total, err).
  - parse_patch_tag_arg(self, raw_arg: str) -> Tuple[str, Optional[str]] - Parse [PATCH:rel/path] and reject PART=k/N chunking on surgical patches.
  - match_tag_line(self, line: str) -> Tuple[Optional[str], Optional[str], Optional[str]] - Classify a potential tag line as ('OPEN'|'CLOSE', tag_name, optional_arg).
  - split_read_spec(cls, raw_spec: str) -> Tuple[str, Optional[str], Optional[str]] - Split a [READ] entry into (rel_path, optional_symbol_or_section_or_range, optional_error).
  - validate_patch_payload(self, rel_path: str, target_path: Path, raw_body: str) -> Tuple[Optional[str], Optional[str]] - Pre-validate [PATCH:rel_path] extension and hunk/JSON/Markdown syntax via PatchFormatRegistry.
  - validate_append_directive(self, raw_arg: str, raw_body: str) -> Tuple[Optional[Tuple[str, Path, str]], Optional[str]] - Pre-validate [APPEND:rel_path] containment, extension, and body payload.
  - validate_read_directive(self, raw_read_text: str) -> Tuple[Optional[List[str]], Optional[str]] - Parse and validate a [READ] block or single-line spec into 1..24 safe workspace paths or slices.
  - validate_attach_directive(self, raw_attach_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate an [ATTACH] ... [/ATTACH] JSON directive.
  - normalize_manual_action(cls, raw_item: Any) -> Optional[Dict[str, str]] - Normalize a manual action string or dict into {'title', 'command', 'note'}.
  - validate_sprint_seed_manifest(self, raw_sprint_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a Stage-0 batchless [SPRINT] discovery seed manifest.
  - validate_sprint_manifest(self, raw_sprint_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a Turn-0 [SPRINT] ... [/SPRINT] JSON manifest.
  - validate_sprint_update(self, raw_update_text: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate a dynamic [SPRINT_UPDATE] ... [/SPRINT_UPDATE] JSON directive.
  - parse_sprint_launch_text(self, raw_text: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]] - Parse a --sprint file payload (tagged [SPRINT] or raw JSON) into ('seed'|'manifest', payload, err).
  - write_pending_sprint_launch(self, kind: str, payload: Dict[str, Any], source_file: str = 'cli') -> Dict[str, Any] - Atomically write tasks/data/pending_sprint_launch.json and return record.
  - format_errors_summary(errors: List[Dict[str, Any]]) -> Optional[str] - Format collected error dicts into None, single message, or numbered multi-error list.
  - parse_with_quarantine(self, raw_text: str) -> Dict[str, Any] - Parse all blocks while collecting every syntax/schema error and quarantine candidate.
  - parse_strict(self, raw_text: str, allow_historical_replay: Optional[bool] = None) -> Tuple[Dict[str, Any], Optional[str]] - Parse and pre-flight validate all capture blocks in raw_text.
  - is_candidate_download(self, filename: str) -> bool - Return True if filename matches Gemini's one-click code download naming.
  - find_newest_download(self, downloads_dir: Path, watermark_mtime: float = 0.0, max_age_hours: float = 168.0) -> Optional[Path] - Locate newest unprocessed Gemini download file newer than watermark_mtime.

### tasks/lib/python/mxy/tasks/ChatAliasStore.py (362 lines, 13,811 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestChatAliasStore.py))

- Summary: Atomic store and tab-selector resolver for symbolic Gemini chat aliases.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter)
- Class ChatAliasStore - Persists symbolic chat aliases in .composer_queue/chat_aliases.json.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths for zero-CWD chat_aliases.json resolution.
  - utcNowIso() -> str - Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ.
  - aliasesPath(self) -> Path - Return canonical JSON path at .composer_queue/chat_aliases.json.
  - loadAliases(self) -> Dict[str, Dict[str, Any]] - Load and sanitize persisted symbolic chat aliases from disk.
  - saveAliases(self, aliases: Mapping[str, Dict[str, Any]]) -> None - Atomically persist aliases map to chat_aliases.json.
  - manageAliases(self, action: str = 'aliases', alias: Optional[str] = None, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None, selector: Optional[Any] = None, tabs: Sequence[Mapping[str, Any]] = (), tab_resolver: Optional[Callable[[Any, Sequence[Mapping[str, Any]]], Tuple[Optional[Any], Optional[str], str]]] = None) -> Dict[str, Any] - Set, delete, or list persistent symbolic chat aliases.
  - validateAttachTarget(cls, raw_target: Any, valid_targets: Sequence[str] = ('new', 'current')) -> Tuple[Optional[str], Optional[str]] - Validate [ATTACH] target ('new', 'current', or 'alias:<slug>').
  - resolveTargetAlias(self, target: str, chat_scope: Optional[str], tab_id: Optional[Any], valid_targets: Sequence[str] = ('current', 'new')) -> Tuple[str, Optional[str], Optional[Any], Optional[str]] - Resolve symbolic target=<alias> into (target, scope, tab_id, slug).
  - matchSwitchSelector(self, raw_selector: str, tabs: Sequence[Mapping[str, Any]]) -> Optional[Tuple[Optional[Any], Optional[str], str]] - Match an alias selector against open tabs or return None if unaliased.

### tasks/lib/python/mxy/tasks/ChatPresetCatalog.py (648 lines, 32,377 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestChatPresetCatalog.py))

- Summary: Declarative 3-tier Quick-Seed catalog, optional-file guard, and prompt hydrator.
- WMC Imports: mxy.core.workspace.PromptLoader (PromptLoader), mxy.tasks.PresetPackCapper (PresetPackCapper), mxy.tasks.ProjectBundler (ProjectBundler), mxy.tasks.SprintAuditSeedBuilder (SprintAuditSeedBuilder), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.core (workspace)
- Class ChatPresetCatalog - Resolves Quick-Seed project tiers, version preflights, and workflows.
  - __init__(self, paths: WorkspacePaths, config_path: Optional[Path] = None) -> None - Bind WorkspacePaths, ProjectBundler, PromptLoader, and config path.
  - load_config(self) -> Dict[str, Any] - Load config/presets/chat_presets.json and merge built-in tiers/workflows.
  - cap_recon_seed_files(self, resolved_files: Sequence[str], profile: Optional[str] = None, max_bytes: int = RECON_SEED_PACK_MAX_BYTES, exclude_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Cap Recon or baseline seed files at max_bytes via PresetPackCapper.
  - resolve_preset_files(self, preset: Mapping[str, Any], profile: Optional[str] = None, stage_dynamic: bool = False) -> Dict[str, Any] - Resolve required, optional, and dynamic version/audit bundle files.
  - compose_preset_prompt(self, preset: Mapping[str, Any], gear: Optional[str] = None, include_audit_suffix: bool = True, steering_note: str = '') -> str - Hydrate a preset prompt with optional audit suffix and steering.
  - get_preset(self, preset_id: Optional[str] = None, project: Optional[str] = None, tier: Optional[str] = None) -> Optional[Dict[str, Any]] - Look up a single preset definition by preset_id or (project, tier).
  - list_presets(self, project: Optional[str] = None, tier: Optional[str] = None, profile: Optional[str] = None) -> Dict[str, Any] - List available presets with resolved file counts and token estimates.
  - seed_preset(self, pack_fn: Callable[..., Tuple[int, Dict[str, Any]]], preset_id: Optional[str] = None, project: Optional[str] = None, tier: Optional[str] = None, profile: Optional[str] = None, mode: Optional[str] = None, pack_name: Optional[str] = None, gear: Optional[str] = None, include_audit_suffix: bool = True, steering_note: str = '') -> Tuple[int, Dict[str, Any]] - Resolve preset files, pack via pack_fn, and return hydrated payload.
  - handle_get_presets(cls, paths: WorkspacePaths, query_params: Optional[Mapping[str, Sequence[str]]] = None) -> Tuple[int, Dict[str, Any]] - HTTP helper serving GET /presets query parameters.
  - handle_post_seed_preset(cls, paths: WorkspacePaths, body: Mapping[str, Any], pack_fn: Callable[..., Tuple[int, Dict[str, Any]]]) -> Tuple[int, Dict[str, Any]] - HTTP helper serving POST /seed-preset JSON payloads.

### tasks/lib/python/mxy/tasks/ClassConstantAndImportIndexer.py (607 lines, 26,552 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestClassConstantAndImportIndexer.py))

- Summary: Python class-constant, split-bootstrap __imports__, and JS field-span collaborator.
- Class ClassConstantAndImportIndexer - Indexes Python class attributes, guards split sys.path imports, and scans JS fields.
  - scan_python_import_header(cls, tree: ast.Module) -> Tuple[List[ast.AST], List[ast.AST], List[ast.AST], bool] - Partition leading Python imports and detect mid-header sys.path bootstraps.
  - collect_import_bound_names(stmts: Sequence[ast.AST]) -> Set[str] - Collect local bound identifier names introduced by Import and ImportFrom nodes.
  - validate_split_imports_replace(cls, orig_slice: str, new_body: str, filename: str) -> Optional[str] - Guard split-bootstrap __imports__ replacements so stdlib imports above sys.path survive.
  - canonicalize_split_imports_replace(cls, orig_slice: str, new_body: str, filename: str) -> Tuple[Optional[str], Optional[str]] - Auto-preserve leading stdlib and sys.path bootstrap lines on split __imports__.
  - index_python_class_attributes(cls, cls_node: ast.ClassDef, cls_body_col: int, span_bounds_fn: Any, span_cls: Any) -> List[Any] - Index class-body Assign, PEP 526 AnnAssign, and store attribute spans.
  - index_python_top_class_assign(stmt: ast.AST, declared_classes: Set[str], span_bounds_fn: Any, span_cls: Any) -> Optional[Any] - Index top-level ClassName.ATTR Assign or PEP 526 AnnAssign spans.
  - scan_js_expr_end(cls, tokens: Sequence[Any], start_idx: int, limit_idx: int, target_depth: int) -> int - Scan an ES6 initializer expression to its closing semicolon or ASI boundary.
  - hunk_join_sep(target_span: Any, sibling_body: Optional[str] = None) -> str - Select single-newline adjacency for imports and constants vs blank-line method spacing.
  - compute_delete_char_range(norm_src: str, span: Any) -> Tuple[int, int] - Compute deletion range preserving blank separators around members.
  - dedupe_same_symbol_hunks(cls, sym_hunks: Sequence[Any], target_span: Any, ext: str, filename: str, align_fn: Any = None, sig_fn: Any = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Deduplicate identical same-symbol hunks and reject conflicts.
  - coalesce_adjacent_delete_ops(cls, norm_src: str, resolved_ops: Sequence[Tuple[int, int, str, Any, Any]]) -> List[Tuple[int, int, str, Any, Any]] - Coalesce adjacent or touching delete ops sharing blank separators.
  - coalesce_adjacent_write_ops(cls, norm_src: str, resolved_ops: Sequence[Tuple[int, int, str, Any, Any]], ext: str, sig_fn: Any = None, index_fn: Any = None) -> List[Tuple[int, int, str, Any, Any]] - Coalesce adjacent or touching same-parent replace and insert hunks.

### tasks/lib/python/mxy/tasks/CliReferenceGenerator.py (745 lines, 33,149 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCliReferenceGenerator.py))

- Summary: Auto-generates backtick-free docs/CLI.md and root WORKSPACE_CLI.md indexes.
- WMC Imports: mxy.core (workspace)
- Class CliReferenceGenerator - Introspects Python/JS bin entrypoints and Makefiles into CLI.md indexes.
  - __init__(self, projects_root: Path) -> None - Anchor CLI reference generator at resolved PROJECTS_ROOT.
  - discoverFormalProjects(self) -> List[str] - Return sorted formal sibling project names under PROJECTS_ROOT.
  - sanitizeText(cls, raw: Any, max_chars: int = 140) -> str - Strip inline backticks, hashes, and raw angle tags into 1-line text.
  - introspectPythonCli(self, script_path: Path) -> Dict[str, Any] - Introspect a Python CLI script without executing its command body.
  - introspectJsCli(self, script_path: Path) -> Dict[str, Any] - Introspect a Node.js CLI script statically for summary, flags, & help.
  - parseMakefileTargets(self, makefile_path: Path) -> List[Dict[str, str]] - Extract .PHONY and %-pattern targets with ## help from a Makefile.
  - renderProjectCli(self, project_name: str) -> str - Render backtick-free Markdown for PROJECT/docs/CLI.md.
  - generateProjectCli(self, project_name: str) -> Path - Generate and atomically persist PROJECT/docs/CLI.md when changed.
  - renderWrapperSummary(self) -> List[str] - Render zero-backtick top summary of env/bin/metaxy CLI wrappers.
  - renderWorkspaceCli(self, project_names: Optional[Sequence[str]] = None) -> str - Render root WORKSPACE_CLI.md bounded strictly under 35 KB.
  - generateWorkspaceCli(self, project_names: Optional[Sequence[str]] = None, refresh_project_clis: bool = True) -> Path - Generate per-project docs/CLI.md sheets and root WORKSPACE_CLI.md.

### tasks/lib/python/mxy/tasks/CliTestPlanner.py (197 lines, 7,938 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCliTestPlanner.py))

- Summary: CLI planner for --affected impact targeting and --slowest N timing reports.
- Class CliTestPlanner - Plans --affected test specs and formats <= 80-col --slowest N reports.
  - parseAffectedPaths(cls, raw_items: Optional[Sequence[Any]]) -> List[str] - Parse space- or comma-separated --affected path arguments into POSIX rels.
  - validateSlowestLimit(cls, raw_limit: Optional[Any]) -> Optional[int] - Validate optional --slowest N limit requiring an integer >= 1.
  - discoverFormalProjects(cls, projects_root: Path) -> List[str] - Return sorted formal sibling project slugs under projects_root.
  - inferAffectedProjects(cls, projects_root: Path, changed_paths: Sequence[str], explicit_projects: Optional[Sequence[str]] = None, all_projects: bool = False) -> List[str] - Infer formal target projects from changed_paths when projects are omitted.
  - planAffectedSpecs(cls, projects_root: Path, raw_affected: Sequence[Any], explicit_projects: Optional[Sequence[str]] = None, all_projects: bool = False) -> Dict[str, Any] - Resolve --affected paths into run_tests project_specs and escalation notices.
  - formatSlowestReport(cls, limit: int, class_timings: Mapping[str, int], method_timings: Sequence[Tuple[str, int]] = ()) -> str - Format a deterministic <= 80-col top-N slowest classes and tests report.

### tasks/lib/python/mxy/tasks/CodeValidator.py (743 lines, 32,862 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCodeValidator.py))

- Summary: In-memory text normalizer, 80-col formatter, and syntax validator for Mode B.
- WMC Imports: mxy.core (workspace), mxy.tasks.TestMethodAnchorVerifier (TestMethodAnchorVerifier), mxy.tasks.ProjectLocalCapResolver (ProjectLocalCapResolver), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.SymbolPatchApplier (SymbolPatchApplier)
- Class CodeValidator - Validates and optionally formats Python, JSON, JS, and Markdown payloads.
  - __init__(self, which_fn: Optional[Callable[[str], Optional[str]]] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None, auto_format: bool = False) -> None - Bind optional binary lookup, subprocess runner, and ingest auto_format flag.
  - clear_js_syntax_cache(cls) -> None - Clear the in-memory JavaScript syntax validation cache.
  - clean_zero_width(self, text: str) -> str - Strip BOM and zero-width spaces and normalize non-breaking spaces.
  - unescape_brackets(self, text: str) -> str - Unescape markdown-escaped square brackets (\[and\]).
  - normalize_pipe_escapes(self, text: str) -> str - Normalize LaTeX pipe-escape corruption back to ASCII |.
  - unwrap_stream_links(self, text: str) -> str - Strip chat-stream https://... auto-links inside non-prose files.
  - unwrap_inline_code_stream_links(self, text: str) -> str - Strip chat-stream https://... auto-links inside Markdown code spans.
  - count_leading_backticks(self, line: str) -> int - Count consecutive leading backtick characters on a line.
  - strip_outer_fence(self, lines: List[str]) -> List[str] - Strip a wrapping 3+, 4+, or 5+ backtick fence around a line list.
  - normalize_chunk(self, target_path: Path, raw_content: str) -> str - Normalize line endings, BOM, outer fences, pipe escapes, and MD lead-ins.
  - check_markdown_bold_lead_ins(cls, rel_path: str, norm_text: str, max_chars: int = MAX_BOLD_LEAD_IN_CHARS) -> Optional[str] - Report all Markdown typography and bold-lead-in violations in one pass.
  - compact_line_cliffs(self, rel_path: str, target_path: Path, norm_text: str, local_caps: Optional[Dict[str, Optional[int]]] = None) -> str - Auto-compact multi-line calls, signatures, and literals within +15% of caps.
  - validate_test_anchors(self, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None) -> Optional[str] - Reject zero-assertion no-op bodies on newly added or modified test methods.
  - maybe_format_code(self, rel_path: str, target_path: Path, norm_text: str, line_width: int = DEFAULT_FORMAT_LINE_WIDTH, max_lines: Optional[int] = None, max_method_lines: int = 110) -> str - Run optional idempotent 80-col ruff/prettier formatting with Seatbelt fallback.
  - format_ingest_entries(self, entries: Sequence[Tuple[str, Path, str]], line_caps: Optional[Dict[str, int]] = None) -> List[Tuple[str, Path, str]] - Format a sequence of (rel_path, target_path, body) entries idempotently.
  - validate_file_content(self, rel_path: str, target_path: Path, raw_content: str, baseline_source: Optional[str] = None) -> Tuple[str, Optional[str]] - Normalize, check AST + bytecode/JSON/JS/MD rules, and optionally format.
  - validate_json_block(self, raw_json_text: str) -> Tuple[Optional[Any], Optional[str]] - Parse and validate a [JSON] capture block into a dict or list.

### tasks/lib/python/mxy/tasks/CollaboratorAstCardBuilder.py (440 lines, 18,996 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCollaboratorAstCardBuilder.py))

- Summary: Mtime-cached 1-line AST collaborator contract cards and import-cycle detector.
- Class CollaboratorAstCardBuilder - Builds mtime-cached 1-line AST cards and intra-package cycle warnings.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths for intra-project collaborator AST inspection.
  - clear_cache(cls) -> None - Clear all mtime-keyed AST card, PackageExports, and stem index caches.
  - summarize_file_card(cls, paths: WorkspacePaths, rel_path: str) -> Optional[Dict[str, Any]] - Return mtime-cached 1-line AST contract card dict for a workspace .py file.
  - discover_unhydrated_collaborators(self, target_files: Sequence[str], batch_prompt: str = '', active_kv_files: Optional[Sequence[str]] = None) -> List[str] - Discover unhydrated direct sibling and intra-project wmc modules.
  - collect_cards(self, target_files: Sequence[str], batch_prompt: str = '', active_kv_files: Optional[Sequence[str]] = None, max_cards: int = MAX_CARDS) -> List[Dict[str, Any]] - Collect up to max_cards mtime-cached 1-line AST collaborator cards.
  - detect_import_cycles(self, target_files: Sequence[str], batch_prompt: str = '', active_kv_files: Optional[Sequence[str]] = None) -> List[Dict[str, Any]] - Warn when a same-package sibling already imports an active target at top level.
  - format_markdown(cls, cards: Sequence[Mapping[str, Any]], cycle_warnings: Sequence[Mapping[str, Any]] = ()) -> str - Render zero-backtick Markdown for collaborator AST cards and cycle warnings.
  - inspect_collaborators(self, target_files: Sequence[str], batch_prompt: str = '', active_kv_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Collect unhydrated collaborator AST cards, cycle warnings, and Markdown.

### tasks/lib/python/mxy/tasks/ComposerSprintSeedNormalizer.py (677 lines, 27,218 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestComposerSprintSeedNormalizer.py))

- Summary: Pre-seeded [SPRINT] manifest normalizer for /composer-queue items.
- Class ComposerSprintSeedNormalizer - Normalizes /composer-queue items and pre-seeded [SPRINT] wave manifests.
  - extract_standalone_sprint_json(cls, raw_prompt: str) -> Optional[str] - Extract inner JSON text when raw_prompt is a standalone [SPRINT] block.
  - dedupePromptHeaders(cls, prompt: str, gear: str = 'NONE') -> str - Collapse stacked /model, [GEAR], and # <ID> headers into one form.
  - resolve_file_specs(cls, paths: WorkspacePaths, files: Optional[Sequence[str]], file_specs: Optional[Sequence[Mapping[str, Any]]], pack_name: Optional[str], pack_mode: str = 'auto') -> List[Dict[str, Any]] - Validate secret blocks and pack or resolve composer file_specs.
  - normalize_enqueue_fields(cls, prompt: str, mode: str, target: str, gear: str, resolved_specs: Sequence[Mapping[str, Any]], chat_scope: Optional[str], tab_id: Optional[Any]) -> Tuple[str, str, str, str, Optional[Any], Optional[str], str] - Validate and normalize mode, target, gear, prompt, tab, and selector.
  - build_runtime_plan_and_seed_state(cls, manifest: Mapping[str, Any], shared_text_files: Sequence[str], turn1_prompt: str, turn1_gear: str, pack_name: str, should_send: bool) -> Dict[str, Any] - Construct seed_sprint_state matching GemX SprintController handoffs.
  - normalize_enqueue_request(cls, paths: WorkspacePaths, prompt: str = '', mode: str = 'stage', target: str = 'current', gear: str = 'NONE', files: Optional[Sequence[str]] = None, file_specs: Optional[Sequence[Mapping[str, Any]]] = None, pack_name: Optional[str] = None, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None, wave_pack_rel: Optional[str] = None, target_alias: Optional[str] = None, warmup_turn1: Optional[bool] = None) -> Dict[str, Any] - Normalize a standard or pre-seeded [SPRINT] composer enqueue payload.

### tasks/lib/python/mxy/tasks/ContinuousTestScheduler.py (319 lines, 11,809 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestContinuousTestScheduler.py))

- Summary: Workspace unit-test and MetaMedia canary health sweep scheduler.
- WMC Imports: mxy.core (log), mxy.core (workspace)
- Class ContinuousTestScheduler - Runs workspace unit tests and MetaMedia canaries with ProgressTable.
  - __init__(self, projects_root: Optional[Path | str] = None, ledger: Optional[TestHealthLedger] = None, python_exe: Optional[Path | str] = None, run_cmd_fn: Optional[Callable[[Sequence[str], Optional[Dict[str, str]]], CmdResult]] = None, clock_fn: Callable[[], float] = time.time, mono_clock_fn: Callable[[], float] = time.monotonic, sleep_fn: Callable[[float], None] = time.sleep, stream: Optional[TextIO] = None, quiet: bool = False, json_mode: bool = False) -> None - Bind workspace root, TestHealthLedger, subprocess runner, & ProgressTable.
  - discoverProjects(self, projects: Optional[Sequence[str]] = None) -> List[str] - Return ordered formal workspace projects filtered by optional list.
  - runProjectTests(self, project: str) -> Dict[str, Any] - Execute one project's unit tests via tasks/bin/run_tests.py subprocess.
  - runCanaries(self, mode: str = 'offline', only_domain: Optional[str] = None) -> Dict[str, Any] - Run MetaMedia CanaryHealthAdapter via subprocess with zero cross-imports.
  - runOnce(self, projects: Optional[Sequence[str]] = None, include_canaries: bool = True, canary_mode: str = 'offline', only_domain: Optional[str] = None, record_ledger: bool = True) -> Dict[str, Any] - Execute one workspace test + MetaMedia canary sweep and record JSONL.
  - runLoop(self, interval_sec: float = DEFAULT_INTERVAL_SEC, max_cycles: Optional[int] = None, stop_event: Optional[threading.Event] = None, **run_kwargs: Any) -> List[Dict[str, Any]] - Run periodic health sweeps until stop_event or max_cycles is reached.

### tasks/lib/python/mxy/tasks/CorpusPostBatchHookDispatcher.py (593 lines, 27,054 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestCorpusPostBatchHookDispatcher.py))

- Summary: Dispatches POST /corpus-hook built-ins and plugins with lazy audiox hooks.
- WMC Imports: mxy.core (workspace)
- Class CorpusPostBatchHookDispatcher - Executes built-in and custom post-batch corpus hooks for POST /corpus-hook.
  - register_hook(cls, hook_slug: str, callback: HookCallback) -> str - Register an in-process POST /corpus-hook callback by validated slug.
  - clear_hooks(cls) -> None - Clear all registered custom POST /corpus-hook callbacks.
  - is_builtin_hook(cls, hook_slug: str) -> bool - Return True when hook_slug names a built-in corpus hook.
  - load_audiox_module(cls, paths: WorkspacePaths, audiox_loader: Optional[AudioxLoader] = None) -> Optional[Any] - Lazily load optional sibling mxy.audio when installed in workspace.
  - verify_summary_zero_jsonl(cls, markdown_text: str, rel_label: str = 'summary.md') -> Optional[str] - Verify Layer-B summary.md is non-empty and free of JSONL or index blocks.
  - run_transcribe_chunk(cls, paths: WorkspacePaths, body: Mapping[str, Any], audiox_loader: Optional[AudioxLoader] = None) -> Dict[str, Any] - Validate chunk transcripts, delegate to audiox, and stitch complete parts.
  - run_corpus_layer_a(cls, paths: WorkspacePaths, body: Mapping[str, Any], audiox_loader: Optional[AudioxLoader] = None) -> Dict[str, Any] - Validate Layer-A forensic artifacts and delegate sanitization to audiox.
  - run_corpus_layer_b(cls, paths: WorkspacePaths, body: Mapping[str, Any], audiox_loader: Optional[AudioxLoader] = None) -> Dict[str, Any] - Verify Layer-B zero-JSONL summary.md and compile 5-file conversation views.
  - execute_hook(cls, paths: WorkspacePaths, body: Mapping[str, Any], bridge_cls: Any = None, audiox_loader: Optional[AudioxLoader] = None) -> Tuple[int, Dict[str, Any]] - Dispatch POST /corpus-hook across custom plugins and built-in corpus hooks.

### tasks/lib/python/mxy/tasks/DaemonCodeWatchdog.py (577 lines, 23,856 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestDaemonCodeWatchdog.py))

- Summary: Idle-safe Python source mtime watchdog for automatic daemon hot-reload.
- Class DaemonCodeWatchdog - Polls workspace Python mtimes and triggers debounced idle-safe re-exec.
  - __init__(self, watch_paths: Iterable[Path], roots_fn: Optional[Callable[[], Iterable[Path]]] = None, is_idle_fn: Optional[Callable[[], bool]] = None, on_shutdown_fn: Optional[Callable[[], None]] = None, reexec_fn: Optional[Callable[[str, List[str]], None]] = None, clock_fn: Callable[[], float] = time.monotonic, stat_ns_fn: Optional[Callable[[Path], int]] = None, poll_sec: float = DEFAULT_POLL_SEC, debounce_sec: float = DEFAULT_DEBOUNCE_SEC, executable: Optional[str] = None, argv: Optional[Sequence[str]] = None, self_check_fn: Optional[Callable[[], Any]] = None, self_check_cmd: Optional[Sequence[str]] = None, enable_self_check: bool = False, self_check_timeout_sec: float = DEFAULT_SELF_CHECK_TIMEOUT_SEC, post_ingest_grace_sec: float = 5.0, last_ingest_mono_fn: Optional[Callable[[], Optional[float]]] = None, in_flight_fn: Optional[Callable[[], bool]] = None, test_gate_fn: Optional[Callable[[], Any]] = None, projects_root: Optional[Path] = None, enable_test_gate: bool = False) -> None - Initialize baseline .py mtime snapshot and injectable runtime seams.
  - buildSelfCheckArgv(executable: str, argv: Sequence[str]) -> List[str] - Build subprocess --self-check argv from daemon executable and argv.
  - runSelfCheck(self) -> Tuple[bool, str] - Run optional self-check canary before allowing daemon shutdown/re-exec.
  - snapshot(self) -> Dict[str, int] - Return a fresh canonical path-to-mtime_ns dictionary across roots.
  - latestMtimeNs(self) -> int - Return maximum observed st_mtime_ns across watched Python files.
  - diffSnapshot(self, current: Optional[Dict[str, int]] = None) -> List[str] - Seed newly discovered dynamic roots and return changed .py paths.
  - noteIngestActivity(self, mono_ts: Optional[float] = None) -> float - Record monotonic post-ingest timestamp to hold off hot-reload.
  - beginInFlight(self, label: str = 'op') -> str - Mark a sprint test or batch ingest mid-flight to defer hot-reload.
  - endInFlight(self, token: Optional[str]) -> bool - Release an in-flight token so pending hot-reloads may proceed.
  - pollOnce(self) -> bool - Execute one mtime check tick and trigger shutdown when settled/idle.
  - start(self) -> None - Start background daemon watchdog thread if not already active.
  - stop(self, join_timeout: float = 2.0) -> None - Signal background poll loop to stop and join if off-thread.
  - isReloadRequested(self) -> bool - Return True once debounced code mutation and idle gates succeeded.
  - changedFiles(self) -> List[str] - Return copy of changed Python file paths observed by the watchdog.
  - reexec(self) -> None - Replace current process image via injected reexec_fn when safe.
  - reexecIfRequested(self) -> bool - Invoke reexec on the caller thread when reload was triggered.
  - status(self) -> Dict[str, Any] - Return structured watchdog health, canary, and grace telemetry.

### tasks/lib/python/mxy/tasks/DaemonLogRotator.py (229 lines, 9,025 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestDaemonLogRotator.py))

- Summary: Bounded copy-truncate log rotation and idle inspection for bridge daemons.
- Class DaemonLogRotator - Manages size-bounded daemon logs, launchd detection, and idle checks.
  - __init__(self, log_path: Path, max_bytes: int = DEFAULT_MAX_BYTES, backup_count: int = DEFAULT_BACKUP_COUNT) -> None - Configure target log path, byte ceiling, and backup retention.
  - logPath(self) -> Path - Return canonical resolved path to the active log file.
  - backupPaths(self) -> List[Path] - Return ordered backup paths from .1 through .backup_count.
  - rotateIfNeeded(self) -> bool - Cascade backups and truncate active log in-place when over cap.
  - appendText(self, text: str) -> None - Append UTF-8 text to active log and rotate if size exceeds cap.
  - readTail(self, max_lines: int = DEFAULT_TAIL_LINES, max_bytes: int = DEFAULT_TAIL_MAX_BYTES) -> str - Read bounded trailing lines and bytes from the active log file.
  - defaultLogsDir(cls, projects_root: Path) -> Path - Return canonical tasks/data/logs directory under projects_root.
  - isLaunchdEnv(cls, env: Optional[Mapping[str, str]] = None) -> bool - Return True when running inside a MetaClaw macOS launchd job.
  - resolveDynamicWatchRoots(cls, projects_root: Path, modules: Optional[Mapping[str, Any]] = None, sys_path: Optional[Sequence[str]] = None) -> List[Path] - Return optional sibling lib dirs (such as qs/lib) once imported.
  - recordIngestActivity(cls, bridge_cls: Any, mono_ts: Optional[float] = None, clock_fn: Callable[[], float] = time.monotonic) -> float - Stamp monotonic post-ingest timestamp on bridge_cls and watchdog.
  - isBridgeIdle(cls, bridge_cls: Any, in_flight_requests: int = 0, post_ingest_grace_sec: float = DEFAULT_POST_INGEST_GRACE_SEC, clock_fn: Callable[[], float] = time.monotonic) -> bool - Return True when zero requests, locks, jobs, or ingest grace hold.

### tasks/lib/python/mxy/tasks/EmacsClientLauncher.py (290 lines, 11,946 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestEmacsClientLauncher.py))

- Summary: Contained non-blocking cross-OS editor jump launcher for POST /open-in-emacs.
- WMC Imports: mxy.core.workspace.BaseWorkspacePaths (BaseWorkspacePaths), mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class EmacsClientLauncher - Validates workspace-contained file jumps and spawns non-blocking editor.
  - __init__(self, paths: WorkspacePaths, popen_fn: Optional[Callable[..., Any]] = None, which_fn: Optional[Callable[[str], Optional[str]]] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> None - Bind WorkspacePaths and optional subprocess, lookup, and OS adapter seams.
  - build_command(abs_path: Path, line: int = 1, emacsclient_bin: str = 'emacsclient') -> List[str] - Build the strict 4-element zero-eval emacsclient -n +line abs_path argv list.
  - resolve_target_path(self, rel_path: Optional[str] = None, scope_id: Optional[str] = None) -> Tuple[Optional[Path], Optional[int], Optional[str], int] - Validate rel_path (or newest quarantine ERRORS.txt) strictly inside PROJECTS_ROOT.
  - open_target(self, rel_path: Optional[str] = None, line: Any = 1, scope_id: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Validate target containment and invoke non-blocking cross-OS editor.
  - execute_request(cls, paths: WorkspacePaths, body: Mapping[str, Any], popen_fn: Optional[Callable[..., Any]] = None, which_fn: Optional[Callable[[str], Optional[str]]] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> Tuple[int, Dict[str, Any]] - Validate and dispatch a POST /open-in-emacs JSON request payload.

### tasks/lib/python/mxy/tasks/EmacsPromptExtractor.py (746 lines, 32,187 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestEmacsPromptExtractor.py))

- Summary: Fence-safe <= 76-col @@PROMPT / @@EXEC span and Mode B [EXEC] envelope parser.
- WMC Imports: mxy.core.workspace.BaseWorkspacePaths (BaseWorkspacePaths), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class EmacsPromptExtractor - Extracts <= 76-col @@PROMPT / @@EXEC spans and Mode B [EXEC] envelopes safely.
  - resolve_home_row_model(cls, raw_model: Optional[Any]) -> Optional[Dict[str, Any]] - Resolve a closed model token, slug, or label to canonical metadata.
  - parse_home_row_header(cls, raw_text: str) -> Optional[Dict[str, Any]] - Parse a line-1 column-0 /[provider] <model> [level] header safely.
  - parse_span_header_attrs(cls, raw_tail: str, kind: str) -> Dict[str, Any] - Parse gear tags, /[provider] <model> headers, status, and span attrs.
  - extract_spans(cls, raw_text: str, paths: Optional[WorkspacePaths] = None, strict_columns: bool = True) -> Tuple[List[Dict[str, Any]], Optional[str]] - Extract all top-level fence-safe @@PROMPT and @@EXEC spans from raw_text.
  - extract_span_at_line(cls, raw_text: str, line_no: int = 1, kind: Optional[str] = None, paths: Optional[WorkspacePaths] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Select the span enclosing 1-based line_no or nearest preceding matching span.
  - parse_exec_payload(cls, raw_body: str, paths: Optional[WorkspacePaths] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate an [EXEC] or @@EXEC body into cwd, command, and comment.
  - extract_exec_envelopes(cls, raw_text: str, paths: Optional[WorkspacePaths] = None) -> Tuple[List[Dict[str, Any]], Optional[str]] - Extract fence-safe Mode B [EXEC] ... [/EXEC] envelopes from raw_text.
  - wrap_prose_76(cls, text: str, width: int = MAX_SPAN_COLUMNS) -> str - Wrap plain prose paragraphs at <= 76 columns while preserving code fences.
  - format_prompt_span(cls, body: str = '', gear: str = 'HIGH', target: str = 'current', width: int = MAX_SPAN_COLUMNS) -> str - Format a <= 76-column @@PROMPT ... @@END block ready for Emacs insertion.
  - format_exec_span(cls, command: str = '', cwd: str = '.', width: int = MAX_SPAN_COLUMNS) -> str - Format a <= 76-column @@EXEC ... @@END block ready for Emacs insertion.
  - stamp_span_header_status(cls, header_line: str, status_value: str, width: int = MAX_SPAN_COLUMNS) -> str - Stamp status=VALUE onto an @@PROMPT or @@EXEC header line within <= 76 columns.

### tasks/lib/python/mxy/tasks/EmailDirectiveParser.py (485 lines, 17,892 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestEmailDirectiveParser.py))

- Summary: Fence-safe RFC 8259 JSON parser for Mode B EMAIL_READ and EMAIL_DRAFT.
- Class EmailDirectiveParser - Parses and validates Mode B EMAIL_READ and human-gated EMAIL_DRAFT.
  - scanRawBlocks(cls, raw_text: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]] - Extract top-level EMAIL_READ and EMAIL_DRAFT blocks fence-safely.
  - parseReadJson(cls, raw_body: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate one RFC 8259 JSON EMAIL_READ directive payload.
  - parseDraftJson(cls, raw_body: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate one human-gated RFC 8259 JSON EMAIL_DRAFT.
  - reconcileParseResult(cls, raw_text: str, parse_res: Dict[str, Any]) -> Dict[str, Any] - Parse EMAIL_READ and EMAIL_DRAFT blocks into parse_res non-destructively.

### tasks/lib/python/mxy/tasks/ExecQueueStore.py (459 lines, 18,957 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestExecQueueStore.py))

- Summary: Persistent human-gated [EXEC] queue store and GET /status peek provider.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.tasks.EmacsPromptExtractor (EmacsPromptExtractor), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class ExecQueueStore - Manages pending and historical human-gated [EXEC] items in tasks/data/.exec_queue.
  - auth_token_path(self) -> Path - Return canonical 0600 CSPRNG secret path at tasks/data/.exec_auth_token.
  - ensure_auth_token(self) -> str - Mint or load the 0600 256-bit hex secret at tasks/data/.exec_auth_token.
  - verify_auth_token(self, candidate: Optional[Any]) -> bool - Verify candidate token in constant time against tasks/data/.exec_auth_token.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths and initialize the .exec_queue directory.
  - utc_now_iso() -> str - Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ.
  - queue_path(self) -> Path - Return canonical JSON ledger path at tasks/data/.exec_queue/exec_queue.json.
  - normalize_selector(raw_selector: Any) -> Optional[str] - Normalize a #N, integer N, 'next', or exec_id selector token.
  - enqueue_block(self, raw_or_parsed: Union[str, Mapping[str, Any]], source_label: str = 'capture', chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, mode: Optional[str] = None) -> Dict[str, Any] - Validate and append one human-gated [EXEC] item in PENDING state.
  - enqueue_many(self, items: Sequence[Union[str, Mapping[str, Any]]], source_label: str = 'capture', chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, mode: Optional[str] = None) -> List[Dict[str, Any]] - Enqueue a sequence of [EXEC] payloads and return their persisted records.
  - list_items(self, status_filter: Optional[str] = None, include_terminal: bool = True, limit: int = 50) -> List[Dict[str, Any]] - List persisted [EXEC] items filtered by optional status or active-only flag.
  - get_item(self, selector: Optional[Any] = None) -> Optional[Dict[str, Any]] - Retrieve a queued [EXEC] item by #N / exec_id, or oldest PENDING when None.
  - update_item(self, selector: Any, **fields: Any) -> Optional[Dict[str, Any]] - Update mutable status and execution telemetry fields on a queued [EXEC] item.
  - mark_skipped(self, selector: Optional[Any] = None, reason: str = 'Skipped by operator.') -> Optional[Dict[str, Any]] - Mark the selected (or oldest PENDING) [EXEC] item SKIPPED without running it.
  - peek_status_summary(self, max_pending_preview: int = 5) -> Dict[str, Any] - Build lightweight lock-free-friendly [EXEC] queue metadata for GET /status.
  - format_list_lines(self, include_terminal: bool = False, max_cols: int = 78) -> List[str] - Format <= 78-column queue summary rows for REPL :list and CLI output.

### tasks/lib/python/mxy/tasks/ExecRunner.py (655 lines, 26,313 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestExecRunner.py))

- Summary: Strictly human-triggered process-group [EXEC] runner and post-exec hash refresher.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.core.workspace.BaseWorkspacePaths (BaseWorkspacePaths), mxy.tasks.BridgeComposerQueueService (BridgeComposerQueueService), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator), mxy.tasks.BridgeRuntimeCoordinator (BridgeRuntimeCoordinator), mxy.tasks.BridgeWorkspaceCatalog (BridgeWorkspaceCatalog), mxy.tasks.ExecQueueStore (ExecQueueStore), mxy.tasks.KvPadBuilder (KvPadBuilder), mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker)
- Class ExecRunner - Executes human-approved [EXEC] commands in a killable process group and stages output.
  - __init__(self, paths: WorkspacePaths, store: Optional[ExecQueueStore] = None, composer_service: Optional[BridgeComposerQueueService] = None, stdout: Optional[Any] = None, popen_fn: Optional[Callable[..., Any]] = None, killpg_fn: Optional[Callable[[int, int], None]] = None, bridge_cls: Any = None, os_adapter: Optional[OsPlatformAdapter] = None, env: Optional[Mapping[str, str]] = None) -> None - Bind WorkspacePaths, queue stores, and cross-OS subprocess/signal seams.
  - logs_dir(self) -> Path - Return persistent execution log directory at tasks/data/.exec_logs.
  - build_exec_env(cls, base_env: Optional[Mapping[str, str]] = None, executable: Optional[str] = None) -> Dict[str, str] - Build child env prepending lexical and resolved active venv bin onto PATH.
  - refresh_workspace_state(self, pre_snapshot: Mapping[str, Tuple[int, int]], session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> List[str] - Bump workspace generation and refresh WorkspaceSessionBroker hashes post-exec.
  - format_exec_reply(cls, record: Mapping[str, Any], output_text: str, duration_sec: float, log_rel_path: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]]] - Format inline (<=10,240B) or WMC-FILE-PAD attachment (>10,240B) composer payload.
  - run_item(self, selector: Optional[Any] = None, mode: Optional[str] = None, gear: str = 'NONE', focus_browser: bool = False, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None, session_id: Optional[str] = None, stage_output: bool = True) -> Dict[str, Any] - Execute a pending human-gated [EXEC] item in its own process group.
  - run_ad_hoc(self, command: str, cwd: str = '.', mode: str = 'stage', stage_output: bool = False, focus_browser: bool = False, chat_scope: Optional[str] = None, tab_id: Optional[Any] = None) -> Dict[str, Any] - Enqueue and immediately execute a human ad-hoc !<cmd> or @@EXEC command.
  - kill_running(self, selector: Optional[Any] = None) -> Dict[str, Any] - Terminate the active process group for selector (or the latest running item).
  - execute_http_action(cls, paths: WorkspacePaths, action: str, body: Mapping[str, Any], stdout: Optional[Any] = None, bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Execute host-authenticated POST /exec-queue run, send, or kill actions.

### tasks/lib/python/mxy/tasks/FileAttributionLedger.py (449 lines, 18,353 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestFileAttributionLedger.py))

- Summary: Persistent per-file writer attribution ledger and monotonic run sequence store.
- WMC Imports: mxy.core (workspace)
- Class FileAttributionLedger - Tracks file writer provenance, monotonic seq counters, and 409 fast-forwards.
  - __init__(self, paths: WorkspacePaths, ledger_path: Optional[Path] = None, clock_fn: Optional[Callable[[], str]] = None) -> None - Bind WorkspacePaths, optional explicit ledger_path, and UTC clock seam.
  - compute_sha256(text: str) -> str - Compute full 64-hex SHA-256 digest over LF-normalized UTF-8 text.
  - compute_file_sha256(self, rel_path: str) -> Optional[str] - Compute 64-hex LF-normalized SHA-256 of workspace file, or None.
  - is_generated_doc_path(cls, rel_path: str) -> bool - Return True if rel_path is an auto-generated CLI/INTERFACE/INVENTORY doc.
  - filter_generated_doc_blocks(cls, blocks: MutableMapping[str, Any], strip_in_place: bool = True) -> List[str] - Collect and optionally strip auto-generated index docs from Mode B blocks.
  - load(self) -> Dict[str, Any] - Load tasks/data/file_attributions.json or return empty default state.
  - get_attribution(self, rel_path: str) -> Optional[Dict[str, Any]] - Return persisted attribution record for rel_path, or None if untracked.
  - list_sprint_paths(self, sprint_id: str) -> List[str] - Return sorted workspace-relative paths attributed to sprint_id.
  - record_writes(self, rel_paths: Sequence[str], writer_kind: str = WRITER_SPRINT_INGEST, sprint_id: Optional[str] = None, chat_scope: Optional[str] = None, batch_id: Optional[str] = None, turn: Optional[Any] = None, pre_sha_by_rel: Optional[Mapping[str, Optional[str]]] = None, updated_at: Optional[str] = None) -> Dict[str, Dict[str, Any]] - Persist writer provenance entries for committed workspace-relative paths.
  - next_ingest_seq(self) -> int - Atomically increment and persist monotonic ingest_seq counter.
  - next_test_run_id(self) -> Tuple[int, int] - Atomically increment test_run_id and return (test_run_id, ingest_seq).
  - can_fast_forward_digest(self, rel_path: str, disk_sha: Optional[str] = None, active_sprint_id: Optional[str] = None, exclude_batch_id: Optional[str] = None) -> Tuple[bool, Optional[Dict[str, Any]]] - Return (can_fast_forward, attribution) for disk_sha on rel_path.
  - fast_forward_digests(self, digests_map: Mapping[str, Optional[str]], sprint_id: Optional[str] = None, candidate_rels: Optional[Sequence[str]] = None, exclude_batch_id: Optional[str] = None, preserve_prefix_len: bool = False) -> Tuple[Dict[str, Optional[str]], List[str]] - Auto-fast-forward baseline_digests or base_hashes for safe writers.
  - format_conflict_provenance(self, rel_path: str, disk_sha: Optional[str] = None) -> str - Format exact writer provenance string for a 409 hash conflict.
  - enrich_conflicts(self, conflicts: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]] - Attach attribution metadata and writer_provenance strings to 409 items.

### tasks/lib/python/mxy/tasks/FormDirectiveParser.py (246 lines, 10,169 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestFormDirectiveParser.py))

- Summary: Non-disk parser and validator for Mode B [FORM] JSON directives.
- Class FormDirectiveParser - Parses and validates non-disk [FORM] JSON blocks with security checks.
  - isSensitiveFieldKey(cls, raw_key: Any) -> bool - Return True when raw_key matches password, payment, MFA, or CSRF.
  - scanRawFormBlocks(cls, raw_text: str) -> Tuple[List[Tuple[int, str]], List[Dict[str, Any]]] - Extract top-level [FORM] blocks ignoring code fences and FILE bodies.
  - validateFieldEntry(cls, entry: Any, idx: int = 0) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Validate and normalize one [FORM] field directive entry.
  - parseFormJson(cls, raw_body: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Parse and validate one [FORM] JSON object payload.
  - reconcileParseResult(cls, raw_text: str, parse_res: Dict[str, Any]) -> Dict[str, Any] - Parse [FORM] blocks into parse_res without touching disk write channels.

### tasks/lib/python/mxy/tasks/GcalSyncer.py (365 lines, 15,193 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestGcalSyncer.py))

- Summary: Optional OAuth2 Google Calendar API v3 idempotent sync for tasks and ticklers.
- Class GcalSyncer - Upserts open TaskItems and domain ticklers onto a secondary Google Calendar.
  - __init__(self, paths: WorkspacePaths, calendar_summary: str = '', home_dir: Optional[Path] = None) -> None - Configure workspace lookup paths, home directory seam, and calendar name.
  - resolve_credentials_path(self) -> Optional[Path] - Resolve gcal_credentials.json checking 0600 ~/.config/mxy first.
  - resolve_token_path(self) -> Tuple[Optional[Path], Path] - Return (existing_token_path, canonical_mxy_write_path) for OAuth tokens.
  - compute_payload_hash(cls, body: Mapping[str, Any]) -> str - Compute deterministic SHA-256 digest of a Calendar event payload.
  - build_task_event(cls, task: TaskItem) -> Dict[str, Any] - Build a Google Calendar v3 event body with payload hash for a TaskItem.
  - build_tickler_event(cls, tickler: Mapping[str, Any]) -> Optional[Dict[str, Any]] - Build a Google Calendar v3 all-day event body with hash for a tickler.
  - sync_tasks(self, tasks: List[TaskItem], ticklers: Optional[Sequence[Mapping[str, Any]]] = None, dry_run: bool = False, prune_stale: bool = True, service: Optional[Any] = None) -> Dict[str, Any] - Sync open tasks and ticklers to Google Calendar and return summary counts.

### tasks/lib/python/mxy/tasks/GcloudProbeConfigurator.py (347 lines, 12,598 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestGcloudProbeConfigurator.py))

- Summary: Idempotent provisioner for the isolated read-only GCP [PROBE] service account.
- WMC Imports: mxy.tasks.ProbeRunner (ProbeRunner), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class GcloudProbeConfigurator - Creates metaclaw-probe-ro, grants org read-only roles, & writes isolated key.
  - __init__(self, paths: WorkspacePaths, run_cmd: Optional[Callable[[List[str]], subprocess.CompletedProcess]] = None, gcloud_bin: Optional[str] = None, sleep_fn: Callable[[float], None] = time.sleep) -> None - Bind WorkspacePaths and optional injectable subprocess/sleep helpers.
  - probe_ro_dir(self) -> Path - Return isolated credential directory 'tasks/data/.gcloud_probe_ro'.
  - key_file_path(self) -> Path - Return path to isolated service-account JSON key.
  - meta_file_path(self) -> Path - Return path to probe_meta.json recording SA identity and default project.
  - resolve_gcloud_binary(self) -> str - Locate gcloud executable across PATH and common macOS SDK paths.
  - format_sa_email(cls, sa_name: str, host_project: str) -> str - Format '<sa_name>@<host_project>.iam.gserviceaccount.com'.
  - build_provisioning_plan(self, host_project: str = DEFAULT_HOST_PROJECT, org_id: Optional[str] = DEFAULT_ORG_ID, extra_projects: Sequence[str] = (), admin_account: str = 'admin@example.com', sa_name: str = DEFAULT_SA_NAME) -> List[Dict[str, Any]] - Build ordered gcloud command plan to enable APIs, create SA, and bind roles.
  - provision(self, host_project: str = DEFAULT_HOST_PROJECT, org_id: Optional[str] = DEFAULT_ORG_ID, default_project: str = DEFAULT_TARGET_PROJECT, extra_projects: Sequence[str] = (), admin_account: str = 'admin@example.com', sa_name: str = DEFAULT_SA_NAME, rotate_key: bool = False, dry_run: bool = False) -> Dict[str, Any] - Execute provisioning plan and write 0600 sa_key.json + probe_meta.json.
  - verify_probe_smoke(self, runner: ProbeRunner, target_project: str = DEFAULT_TARGET_PROJECT, max_attempts: int = 6, delay_sec: float = 3.0) -> Dict[str, Any] - Run Seatbelt gcloud probe smoke check, retrying fresh RSA key propagation lag.

### tasks/lib/python/mxy/tasks/GeminiChatArchiveService.py (749 lines, 37,653 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestGeminiChatArchiveService.py))

- Summary: Headless bridge service for mxy.qs Gemini chat archival and @chat:{id} digest packing.
- WMC Imports: mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.qs.ProviderSpec (ProviderSpec), mxy.qs.takeout.gemini.Chat (Chat), mxy.qs.takeout.gemini.ChatCatalogHeaderCache (ChatCatalogHeaderCache), mxy.qs.takeout.gemini.ChatDigestBundler (ChatDigestBundler), mxy.qs.takeout.gemini.GeminiChatMirrorStore (GeminiChatMirrorStore), mxy.qs.takeout.gemini.Prompt (Prompt), mxy.qs.WorkspacePaths (WorkspacePaths), mxy.tasks.BridgeConcurrencyCoordinator (BridgeConcurrencyCoordinator), mxy.core.workspace.AtomicFileWriter (AtomicFileWriter)
- Class GeminiChatArchiveService - Delegates /archive-chat, /archive-turn, GET /workspace-files, and @chat: shorthands to mxy.qs.
  - get_chat_lock(cls, chat_id: str) -> threading.RLock - Return a reentrant process-wide threading lock scoped to chat_id.
  - __init__(self, paths: WorkspacePaths, qs_loader: Optional[Callable[[Path], Optional[Dict[str, Any]]]] = None) -> None - Bind todo WorkspacePaths and lazily resolve optional sibling mxy.qs backend.
  - is_chat_shorthand(cls, raw_token: str) -> bool - Return True if raw_token starts with @chat: or @transcript:.
  - parse_chat_shorthand(cls, raw_token: str) -> Tuple[Optional[str], Optional[str]] - Validate @chat/@transcript:{chat_id|latest}; return (selector, error).
  - discover_accounts(self) -> List[str] - Discover all account slugs across qs/data/account and qs/data/intermediary/gemini_apps.
  - flush_pending_turns(cls, chat_id: Optional[str] = None, projects_root: Optional[Path] = None, timeout_sec: float = 10.0) -> bool - Wait until queued /archive-turn writes and Tier-2 refreshes settle.
  - enqueue_archive_turn(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]] - Coalesce POST /archive-turn latest-wins per (account, chat_id, turn_index).
  - handle_archive_chat(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]] - Persist mirror files synchronously under get_chat_lock and defer Tier-2 refresh.
  - handle_archive_turn(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]] - Drain queued turns for chat_id and persist body synchronously under get_chat_lock.
  - handle_post_route(cls, paths: WorkspacePaths, route: str, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]] - Dispatch POST /archive-chat or async coalesced POST /archive-turn.
  - find_archived_chat(self, selector: str, account: Optional[str] = None, _skip_flush: bool = False) -> Tuple[Optional[str], Optional[Any], Optional[str]] - Locate an archived Chat by exact/prefix chat_id or 'latest' across accounts.
  - bundle_chat_digest(self, raw_token_or_id: str, mode: str = DEFAULT_DIGEST_MODE, include_thoughts: bool = False, max_tokens: Optional[int] = None, turns_spec: Optional[str] = None, account: Optional[str] = None, _skip_flush: bool = False) -> Tuple[Optional[List[Path]], Optional[str]] - Compile an archived chat into <= 320k-token whole-turn Markdown digest file(s).
  - expand_shorthand_rels(self, raw_token: str) -> Tuple[Optional[List[str]], Optional[str]] - Expand @chat:{chat_id} or @chat:latest into workspace-relative digest path(s).
  - list_workspace_chat_entries(self) -> List[Dict[str, Any]] - List already-materialized fresh chat digests in < 10ms via ChatCatalogHeaderCache.
  - append_workspace_entries(cls, paths: WorkspacePaths, entries: List[Dict[str, Any]], seen_rels: Set[str], entry_builder: Callable[[WorkspacePaths, Path, str], Optional[Dict[str, Any]]]) -> None - Append archived chat digest files with shorthand metadata into GET /workspace-files.

### tasks/lib/python/mxy/tasks/GitThreeWayMerger.py (413 lines, 20,612 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestGitThreeWayMerger.py))

- Summary: Fenced index-free git merge-file 3-way auto-merger, SHA-256 BASE cache, & shadow checkpoints.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.PatchFormatRegistry (PatchFormatRegistry)
- Class GitThreeWayMerger - Caches served BASE texts by SHA-256, runs index-free 3-way merges, and writes checkpoint refs.
  - __init__(self, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, patch_registry: Optional[Any] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess[str]]] = None, git_bin: str = 'git') -> None - Bind WorkspacePaths, validator, PatchFormatRegistry, and injectable subprocess seam.
  - compute_sha256(text: str) -> str - Compute lowercase 64-hex SHA-256 of LF-normalized UTF-8 text.
  - has_cached_sha(self, sha_prefix: str) -> bool - Return True when sha_prefix (12..64 hex chars) is present in the in-memory BASE cache.
  - cache_base_text(self, rel_path: str, content: str, sha256_hex: Optional[str] = None, source_route: str = '') -> str - Cache LF-normalized BASE file text keyed by SHA-256 and per-path history.
  - cache_files(self, rel_paths: Sequence[str], content_by_rel: Optional[Mapping[str, str]] = None, source_route: str = '') -> Dict[str, str] - Cache multiple served workspace files by SHA-256 for /pack, /read-files, & /workspace-files.
  - lookup_base_text(self, expected_sha: str, rel_path: Optional[str] = None) -> Optional[Tuple[str, str]] - Resolve (full_sha256, base_text) from SHA-256 or >=12-hex prefix (or latest path history).
  - merge_texts(self, rel_path: str, target_path: Path, ours_text: str, base_text: str, theirs_text: str) -> Dict[str, Any] - Run 3-way merge across OURS, BASE, and THEIRS in a temp dir without touching .git/index.
  - consume_staged_merge(self, rel_path: str, live_disk_text: str) -> Optional[str] - Pop and return staged 3-way merged text matching (rel_path, live_disk_sha256).
  - merge_file_write(self, rel_path: str, target_path: Path, incoming_body: str, expected_sha: str, stage_result: bool = True) -> Dict[str, Any] - Resolve a [FILE] write when live disk OURS drifted from served BASE expected_sha.
  - merge_patch_write(self, rel_path: str, target_path: Path, patch_bodies: Sequence[str], expected_sha: str = '', stage_result: bool = True) -> Dict[str, Any] - Construct THEIRS from cached BASE + patch_bodies and 3-way merge against live OURS.
  - record_checkpoint(self, sprint_id: str, batch_id: str, written_files: Sequence[str] = (), message: str = '') -> Dict[str, Any] - Record an optional green-batch git plumbing checkpoint under refs/metaclaw/checkpoints/.

### tasks/lib/python/mxy/tasks/GitignoreHygieneVerifier.py (696 lines, 26,641 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestGitignoreHygieneVerifier.py))

- Summary: Static verifier ensuring secrets/transients are gitignored and source trees stay unmasked.
- WMC Imports: mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class GitignoreHygieneVerifier - Verifies workspace .gitignore coverage for secrets/transients and source trees.
  - __init__(self, projects_root: Path, git_bin: Optional[str] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess]] = None) -> None - Bind workspace root and injectable git binary and subprocess seams.
  - collect_unmasked_probes(self, project_names: Optional[Sequence[str]] = None) -> List[str] - Build canonical source/test/config probe paths that stay unmasked.
  - check_ignored_paths(self, rel_paths: Sequence[str]) -> Set[str] - Return subset of workspace-relative rel_paths ignored by .gitignore rules.
  - verify_workspace(self, project_names: Optional[Sequence[str]] = None, require_project_gitignores: bool = True, present_only: bool = False) -> Dict[str, Any] - Verify .gitignore coverage, unmasked sources, and stray prompts.
  - format_report(cls, result: Dict[str, Any]) -> str - Render a concise human- and CI-readable verification summary.

### tasks/lib/python/mxy/tasks/HodoBridgeHandler.py (632 lines, 39,876 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestHodoBridgeHandler.py))

- Summary: Sandboxed localhost HTTP companion bridge (v1.13.5) for gemx auto-ingest, quarantine, probes, & sprints.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.core.workspace.VendorSyncEngine (VendorSyncEngine), mxy.tasks.BridgeDiagnosticsAndProbeRoutes (BridgeDiagnosticsAndProbeRoutes), mxy.tasks.BridgeEmailService (BridgeEmailService), mxy.tasks.BridgeIngestAndQuarantineRoutes (BridgeIngestAndQuarantineRoutes), mxy.tasks.BridgePackAndWorkspaceRoutes (BridgePackAndWorkspaceRoutes), mxy.tasks.BridgeRawFileService (BridgeRawFileService), mxy.tasks.BridgeRuntimeCoordinator (BridgeRuntimeCoordinator), mxy.tasks.BridgeSecurityGateInspector (BridgeSecurityGateInspector), mxy.tasks.BridgeSprintAndSessionRoutes (BridgeSprintAndSessionRoutes), mxy.tasks.BridgeWorkspaceCatalog (BridgeWorkspaceCatalog), mxy.tasks.GeminiChatArchiveService (GeminiChatArchiveService), mxy.tasks.IssueBundleRecorder (IssueBundleRecorder), mxy.tasks.LeaseRegistry (LeaseRegistry), mxy.tasks.ProbeRunner (ProbeRunner), mxy.tasks.SeatbeltTestRunner (SeatbeltTestRunner), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker), mxy.tasks.BridgeBatchPreflightInspector (BridgeBatchPreflightInspector), mxy.tasks.BridgeRequestLogFormatter (BridgeRequestLogFormatter), mxy.tasks.DaemonLogRotator (DaemonLogRotator), mxy.tasks.BridgeInteractiveRepl (BridgeInteractiveRepl), mxy.tasks.CapabilityDiscoveryService (CapabilityDiscoveryService), mxy.tasks.BridgePromptsCatalogRoute (BridgePromptsCatalogRoute), mxy.tasks.BridgeComposerQueueService (BridgeComposerQueueService)
- Class HodoBridgeHandler(BaseHTTPRequestHandler) - Serves /ping, /status, /workspace-files, /prompts, /test-output, /batch-preflight, /read-*, /pack, /archive-*, /ingest, /apply-quarantine, /run-tests, & /probe.
  - execute_count_tokens_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Count Gemini tokens via BridgePackAndWorkspaceRoutes and GeminiTokenCounter.
  - execute_batch_preflight_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Compute sub-40ms OO headroom, PATCH/FILE mode, and impacted tests for batch files.
  - compute_sha12_text(text: str) -> str - Compute 12-char lowercase hex SHA-256 matching ProjectBundler manifest digests.
  - parse_bundle_manifest_entries(cls, raw_text: str, paths: Optional[WorkspacePaths] = None) -> List[Dict[str, Any]] - Extract constituent file entries from a METACLAW bundle or pack header.
  - inspect_high_risk_operations(cls, paths: WorkspacePaths, blocks: Dict[str, Any], authorized_control_plane_files: Optional[Iterable[str]] = None) -> List[Dict[str, str]] - Return list of unauthorized control-plane or high-risk code findings across FILE/FILE_PART/PATCH.
  - load_canonical_prompts(cls, paths: WorkspacePaths) -> Dict[str, Any] - Load canonical config/prompts/*.md templates via shared PromptLoader.
  - load_prompt_registry_response(cls, paths: WorkspacePaths, query_params: Optional[Dict[str, List[str]]] = None) -> Tuple[int, Dict[str, Any]] - Load ProjectPromptRegistry snapshot for GET /prompt-registry.
  - ensure_fresh_project_bundles(cls, paths: WorkspacePaths, project_names: Optional[Iterable[str]] = None, refresh_workspace_inventory: bool = True) -> List[str] - Auto-rebuild stale project bundles and ensure persisted inventories.
  - list_workspace_files(cls, paths: WorkspacePaths, downloads_dir: Optional[Path] = None) -> List[Dict[str, Any]] - Collect bundles, inventories, governance docs, configs, RFQ specs, chats, and packs.
  - execute_pack_request(cls, paths: WorkspacePaths, raw_files: Any, mode: str = 'auto', pack_name: Optional[Any] = None, verbose: Optional[bool] = None) -> Tuple[int, Dict[str, Any]] - Expand shorthands, refresh bundles, and pack or return disambiguated file_specs.
  - read_last_test_status(cls, paths: WorkspacePaths, include_output: bool = False, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Load sharded or unscoped last_test_run.json, optional output, and traceback_slices.
  - check_base_hash_conflicts(cls, file_entries: List[Tuple[str, Path, str]], base_hashes: Dict[str, str]) -> List[Dict[str, str]] - Detect files modified externally since the chat bundle was uploaded.
  - run_tests_for_projects(cls, paths: WorkspacePaths, target_projects: Optional[Sequence[str]] = None, verbose: Optional[bool] = None, all_projects: bool = False, run_static_checks: bool = True, use_sandbox: bool = True, include_output: bool = False, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, changed_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Execute jailed unit tests, persist logs, and extract slices.
  - execute_run_tests_request(cls, paths: WorkspacePaths, raw_projects: Any = None, all_projects: bool = False, run_static_checks: bool = True, include_output: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, changed_files: Any = None) -> Tuple[int, Dict[str, Any]] - Serialize POST /run-tests under FIFO mutex and run tests.
  - execute_ack_test_run(cls, paths: WorkspacePaths, mtime: Optional[Any] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Mark sharded and matching root last_test_run.json acknowledged without mutating log mtime.
  - execute_ui_snapshot_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Persist a sanitized <= 16 KB UI anomaly snapshot via IssueBundleRecorder.
  - execute_report_issue_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Record a black-box diagnostic issue bundle + LATEST_ISSUE.txt via IssueBundleRecorder.
  - execute_sprint_ledger_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Execute headless SprintStateLedger queries and mutations for GemX and OpenClaw.
  - peek_pending_sprint_launch(cls, paths: WorkspacePaths) -> Optional[Dict[str, Any]] - Return lightweight metadata for pending_sprint_launch.json without claiming it.
  - execute_read_files_request(cls, paths: WorkspacePaths, raw_files: Any = None, raw_text: Optional[str] = None, verbose: Optional[bool] = None) -> Tuple[int, Dict[str, Any]] - Validate 1..12 safe workspace paths or #Symbol slices and return redacted contents.
  - execute_claim_sprint_launch(cls, paths: WorkspacePaths, expected_launch_id: Optional[str] = None, verbose: Optional[bool] = None) -> Tuple[int, Dict[str, Any]] - Atomically claim and remove tasks/data/pending_sprint_launch.json for one caller.
  - execute_complete_sprint(cls, paths: WorkspacePaths, sprint_id: str = '', title: str = '', manual_actions: Any = None, completed_batches: Any = None, verbose: Optional[bool] = None) -> Tuple[int, Dict[str, Any]] - Persist post-sprint manual action checklist to tasks/data/LAST_SPRINT_ACTIONS.md.
  - execute_reconcile_sprint(cls, paths: WorkspacePaths, sprint_id: Any = '', started_at_epoch: Any = 0.0, expected_files: Any = None, verbose: Optional[bool] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Reconcile sprint expected_files, parts, and ledger hashes.
  - execute_probe_request(cls, paths: WorkspacePaths, raw_text: str, allow_non_allowlist: bool = False, allow_catastrophic: bool = False, approved_commands: Optional[Dict[int, str]] = None, human_responses: Optional[Dict[int, str]] = None, use_sandbox: bool = True, gear_tag: str = '[HIGH]', probe_round: Optional[int] = None, max_rounds: int = ProbeRunner.DEFAULT_MAX_ROUNDS, verbose: Optional[bool] = None, allow_unsandboxed_fallback: bool = False) -> Tuple[int, Dict[str, Any]] - Parse and execute a [PROBE] payload via ProbeRunner.
  - execute_session_sync_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Synchronize session Read/Write sets, compaction state, and file leases.
  - execute_release_leases_request(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Release completed file leases or reap all session state on tab close.
  - execute_ingest(cls, paths: WorkspacePaths, raw_text: str, source_label: str = 'chatx-bridge', base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False, allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None, merge_quarantine: bool = False, sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, symbol_base_hashes: Optional[Dict[str, str]] = None, sprint_id: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Serialize /ingest via FIFO mutex, gate, and apply Mode B.
  - execute_apply_quarantine(cls, paths: WorkspacePaths, source_label: str = 'gemx-quarantine', base_hashes: Optional[Dict[str, str]] = None, force_overwrite: bool = False, allow_high_risk: bool = False, authorized_control_plane_files: Optional[Iterable[str]] = None, sync_common_targets: Optional[Sequence[str]] = None, run_tests: bool = False, stage_drafts: bool = False, verbose: Optional[bool] = None, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, sprint_id: Optional[str] = None) -> Tuple[int, Dict[str, Any]] - Serialize /apply-quarantine, validate shard, and promote.
  - execute_open_in_emacs(cls, paths: WorkspacePaths, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]] - Validate workspace containment and launch non-blocking emacsclient via BridgeIngestAndQuarantineRoutes.
  - create_server(cls, paths: WorkspacePaths, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, verbose: bool = False, downloads_dir: Optional[Path] = None) -> ThreadingHTTPServer - Instantiate a ThreadingHTTPServer bound to WorkspacePaths on 127.0.0.1.
  - serve_forever(cls, paths: WorkspacePaths, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, verbose: bool = False, downloads_dir: Optional[Path] = None) -> None - Run the localhost ChelaX Server HTTP companion daemon and stdin REPL.
  - log_message(self, format: str, *args: Any) -> None - Suppress noisy per-poll HTTP access logs on stderr.
  - do_OPTIONS(self) -> None - Handle CORS preflight OPTIONS requests.
  - do_GET(self) -> None - Serve /ping, /status, /tabs, /capabilities, /raw-file, and GET routes.
  - do_POST(self) -> None - Serve /ingest, /probe, /run-tests, queues, and POST routes.

### tasks/lib/python/mxy/tasks/IncrementalIndexCache.py (555 lines, 24,876 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestIncrementalIndexCache.py))

- Summary: Mtime-incremental signature and section stitcher for workspace indexes.
- WMC Imports: mxy.core (workspace)
- Class IncrementalIndexCache - Caches per-project mtime_ns signatures and stitches workspace indexes.
  - __init__(self, projects_root: Path, cache_path: Optional[Path] = None) -> None - Bind resolved projects_root and optional explicit JSON cache_path.
  - load(self) -> Dict[str, Any] - Load persisted cache dictionary from disk or initialize empty state.
  - save(self) -> Optional[Path] - Persist cache atomically when mutated and target tasks/data exists.
  - computeProjectSignature(self, project_name: str) -> str - Compute deterministic SHA-256 signature of project source/bin/Makefile.
  - computeRootSignature(self, root_files: Sequence[str], include_config: bool = False) -> str - Compute deterministic signature for root governance files and config.
  - isProjectFresh(self, project_name: str, signature: Optional[str] = None) -> bool - Return True when cached signature and on-disk project docs are current.
  - syncProject(self, indexer: Any, project_name: str, force: bool = False) -> Dict[str, Any] - Refresh project docs/{INTERFACE,CLI,INVENTORY}.md only when stale.
  - stitchWorkspaceInterface(self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True) -> str - Concatenate cached compact project interface sections into WORKSPACE_INTERFACE.
  - stitchWorkspaceCli(self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True) -> str - Concatenate cached CLI sections into WORKSPACE_CLI (<35 KB guarded).
  - stitchWorkspaceInventory(self, indexer: Any, project_names: Sequence[str], refresh_projects: bool = True) -> str - Concatenate cached root/config and project inventories into WORKSPACE_INVENTORY.
  - syncWorkspaceIndexes(self, indexer: Any, project_names: Optional[Sequence[str]] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any] - Incrementally sync all project docs and stitch workspace indexes.

### tasks/lib/python/mxy/tasks/IncrementalTestImpactResolver.py (426 lines, 20,986 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestIncrementalTestImpactResolver.py))

- Summary: Incremental 1:1 mirror and depth-2 reverse-import test impact resolver across Python and JS.
- Class IncrementalTestImpactResolver - Resolves impacted Python and JS unit tests from changed_files with safe full-suite escalation.
  - __init__(self, projects_root: Path) -> None - Bind resolved workspace projects_root without Path.cwd().
  - is_foundation_file(cls, rel_path: str) -> bool - Return True when rel_path requires full-suite escalation.
  - resolve_mirror_test(self, rel_path: str) -> Optional[str] - Return existing 1:1 s/lib/tests/ TestClass mirror path for rel_path, or None.
  - resolve(self, changed_files: Optional[Sequence[str | Path]], target_projects: Sequence[str]) -> Dict[str, Any] - Resolve per-project incremental test lists or full-suite escalations for target_projects.
  - stage_env_filter(self, changed_files: Optional[Sequence[str | Path]], target_projects: Sequence[str], tmp_dir: Path, env: Dict[str, str]) -> str - Resolve test impact and write tmp_dir/wmc_only_tests.json into env when incremental.
  - get_project_tests(self, proj: str) -> List[Dict[str, Any]] - Return cached Test*.py and Test*.js descriptors for proj.

### tasks/lib/python/mxy/tasks/IngestReceiptAuditor.py (640 lines, 25,547 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestIngestReceiptAuditor.py))

- Summary: Four-bucket ingest receipt accounting, audit logs, and pending guard.
- Class IngestReceiptAuditor - Computes 4-bucket ingest receipts, audit logs, and pending-quarantine guards.
  - parseMergeOptions(cls, body: Mapping[str, Any]) -> Tuple[Optional[bool], Optional[str]] - Parse tri-state merge_quarantine (True/False/None) and quarantine_id.
  - snapshotPreState(cls, paths: WorkspacePaths, blocks: Optional[Mapping[str, Any]] = None, targets: Optional[Mapping[str, Path]] = None, quarantine_dir: Optional[Path] = None, raw_text: Optional[str] = None) -> Dict[str, Dict[str, Any]] - Capture pre-write SHA-256 and line counts for candidate target paths.
  - buildPendingStatus(cls, paths: WorkspacePaths, *, scope_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Optional[Dict[str, Any]] - Return compact active pending_quarantine metadata for status or guards.
  - evaluatePendingGuard(cls, paths: WorkspacePaths, *, merge_quarantine: Optional[bool] = None, quarantine_id: Optional[str] = None, scope_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Dict[str, Any] - Evaluate tri-state merge_quarantine guard against active pending shards.
  - buildReceipts(cls, paths: WorkspacePaths, *, pre_state: Mapping[str, Mapping[str, Any]], counts: Mapping[str, Any], written_rels: Sequence[str], direct_blocks: Optional[Mapping[str, Any]] = None, raw_text: Optional[str] = None, promoted_from_quarantine: bool = False, quarantine_id: Optional[str] = None, targets: Optional[Mapping[str, Path]] = None, sprint_updates: Optional[Sequence[Any]] = None) -> Dict[str, Any] - Compute disjoint 4-bucket ingest receipts and per-artifact op_receipts.
  - emitStartLog(cls, *, request_id: Any, chat_scope: Optional[str] = None, chat_id: Optional[str] = None, turn: Optional[Any] = None, merge_quarantine: Optional[bool] = None, quarantine_id: Optional[str] = None, emit_fn: Optional[Callable[[str], None]] = None) -> str - Emit single-line INGEST_START bridge audit log.
  - emitCommitLogs(cls, *, request_id: Any, receipts: Mapping[str, Any], quarantine_id: Optional[str] = None, emit_fn: Optional[Callable[[str], None]] = None) -> List[str] - Emit one INGEST_OP per artifact and a closing INGEST_COMMIT summary.
  - emitQuarantineLog(cls, *, request_id: Any, quarantine_info: Mapping[str, Any], chat_scope: Optional[str] = None, chat_id: Optional[str] = None, turn: Optional[Any] = None, emit_fn: Optional[Callable[[str], None]] = None) -> str - Emit single-line INGEST_QUARANTINE summary log on validation failure.
  - attachReceiptsAndAudit(cls, paths: WorkspacePaths, payload: Dict[str, Any], *, request_id: Any, pre_state: Mapping[str, Mapping[str, Any]], counts: Mapping[str, Any], written_rels: Sequence[str], direct_blocks: Optional[Mapping[str, Any]] = None, raw_text: Optional[str] = None, promoted_from_quarantine: bool = False, quarantine_id: Optional[str] = None, targets: Optional[Mapping[str, Path]] = None, sprint_updates: Optional[Sequence[Any]] = None, pending_guard: Optional[Mapping[str, Any]] = None, emit_fn: Optional[Callable[[str], None]] = None) -> Dict[str, Any] - Attach 4-bucket receipts, pending warnings, and emit INGEST_OP/COMMIT logs.
  - enrichQuarantineResponse(cls, resp: Dict[str, Any], quarantine_info: Mapping[str, Any], *, request_id: Any, chat_scope: Optional[str] = None, turn: Optional[Any] = None, emit_fn: Optional[Callable[[str], None]] = None) -> Dict[str, Any] - Stamp quarantine_id + staged_files onto failure response and log.

### tasks/lib/python/mxy/tasks/IngestRepairMerger.py (744 lines, 38,322 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestIngestRepairMerger.py))

- Summary: Quarantine PATCH hunk merger, >12 KB new-file repair converter, & claim sync.
- Class IngestRepairMerger - Merges quarantined PATCH shards, converts >12 KB new files, & clears claims.
  - snapshotMissingTargets(cls, paths: WorkspacePaths, raw_text: str) -> Set[str] - Return workspace-relative FILE targets in raw_text not yet on disk.
  - isIntraBatchCreated(cls, paths: WorkspacePaths, norm_rel: str, opts: Mapping[str, Any]) -> bool - Return True when norm_rel was created inside the active batch.
  - trySynthesizePatch(cls, disk_src: str, new_src: str, target_p: Path) -> Optional[str] - Synthesize a byte-verified [PATCH] payload when top-level spans align.
  - commuteBatchBaseHashes(cls, paths: WorkspacePaths, base_hashes: Optional[Dict[str, str]], candidate_rels: Sequence[str], opts: Mapping[str, Any]) -> Optional[Dict[str, str]] - Refresh base_hashes for attributed writers and intra-batch new files.
  - prepareIngest(cls, paths: WorkspacePaths, validator: CodeValidator, parser: CaptureParser, raw_text: str, opts: Dict[str, Any]) -> Tuple[str, Dict[str, Any], List[Tuple[str, Path, str]]] - Strip mixed generated docs, bootstrap sprint dirs, and convert repairs.
  - prepareOverlay(cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager, validator: CodeValidator, raw_text: str, opts: Dict[str, Any]) -> Dict[str, Any] - Merge quarantined non-overlapping PATCH hunks & run quarantine overlay.
  - syncDoneClaims(cls, paths: WorkspacePaths, opts: Mapping[str, Any]) -> int - Clear broker line claims and new-file sets for DONE sprint batches.
  - finalizeCommit(cls, paths: WorkspacePaths, written_rels: Sequence[str], pre_missing: Set[str], payload: Dict[str, Any], opts: Dict[str, Any]) -> None - Record intra-batch new files, attributions, base_hashes, & clear claims.
  - partitionOoViolations(cls, paths: WorkspacePaths, file_entries: Sequence[Tuple[str, Path, str]], resolved_patches: Sequence[Tuple[str, Path, str]], hard_backstop: int = HARD_OO_LINE_BACKSTOP) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int] - Partition OO violations using binding local caps into <1,100L soft debt vs backstop.
  - verifyOoBounds(cls, paths: WorkspacePaths, file_entries: Sequence[Tuple[str, Path, str]], resolved_patches: Sequence[Tuple[str, Path, str]]) -> Tuple[List[Dict[str, Any]], int] - Run <25ms in-memory OoGranularityVerifier checks on changed modules.
  - listStagedQuarantineFiles(cls, paths: WorkspacePaths, quarantine_mgr: QuarantineManager, errors: Sequence[Mapping[str, Any]] = ()) -> List[str] - List validated clean files already staged in the active quarantine shard.

### tasks/lib/python/mxy/tasks/InterfaceGenerator.py (750 lines, 39,760 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestInterfaceGenerator.py))

- Summary: AST/ES6 project interface and persisted inventory generator (INTERFACE.md & INVENTORY.md).
- WMC Imports: mxy.tasks.WorkspaceTreeScanner (WorkspaceTreeScanner)
- Class InterfaceGenerator - Extracts Python/JS contracts, generates persisted inventories, and stamps project_state.json.
  - __init__(self, projects_root: Path) -> None - Anchor generator at PROJECTS_ROOT.
  - discover_formal_projects(self) -> List[str] - Discover immediate child projects containing {bin, data, docs, lib, tests}.
  - generate_project_interface(self, project_name: str) -> Path - Scan project_name source files and write detailed backtick-free, hash-free INTERFACE.md.
  - render_workspace_interface(self, project_names: Optional[List[str]] = None) -> str - Render the compacted zero-elision WORKSPACE_INTERFACE.md router.
  - generate_workspace_interface(self, project_names: Optional[List[str]] = None, refresh_project_interfaces: bool = True) -> Path - Refresh detailed project INTERFACE.md files and write slim WORKSPACE_INTERFACE.md.
  - generateProjectCli(self, project_name: str) -> Path - Generate zero-backtick docs/CLI.md via CliReferenceGenerator.
  - generate_project_cli(self, project_name: str) -> Path - Snake-case compatibility alias for generateProjectCli.
  - generateWorkspaceCli(self, project_names: Optional[List[str]] = None, refresh_project_clis: bool = True) -> Path - Generate project docs/CLI.md files and root WORKSPACE_CLI.md.
  - generate_workspace_cli(self, project_names: Optional[List[str]] = None, refresh_project_clis: bool = True) -> Path - Snake-case compatibility alias for generateWorkspaceCli.
  - generate_project_inventory(self, project_name: str) -> Path - Scan project_name via WorkspaceTreeScanner with method names to docs/INVENTORY.md.
  - generate_workspace_inventory(self, project_names: Optional[List[str]] = None) -> Path - Refresh method-aware project INVENTORY.md files and formal WORKSPACE_INVENTORY.md.
  - syncWorkspaceIndexes(self, project_names: Optional[List[str]] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any] - Incrementally sync unchanged projects and stitch workspace indexes.
  - sync_workspace_indexes(self, project_names: Optional[List[str]] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any] - Snake-case compatibility alias for syncWorkspaceIndexes.
  - refresh_workspace_telemetry(self, active_ver: int = 10, written_rel_paths: Optional[List[str]] = None) -> Optional[Path] - Stamp live exists/bytes/lines/mtime metrics into project_state.json.

### tasks/lib/python/mxy/tasks/InterfaceParseCache.py (252 lines, 10,809 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestInterfaceParseCache.py))

- Summary: In-memory file contract, AST/span, and inventory cache for InterfaceGenerator.
- WMC Imports: mxy.tasks.SymbolPatchApplier (SymbolPatchApplier)
- Class InterfaceParseCache - Memoizes parsed Python/JS interface summaries and per-project INVENTORY.md sections.
  - clear(cls) -> None - Clear all in-memory summary, AST/span, and inventory caches.
  - get_file_summary(cls, file_path: Path, mtime_ns: int, size_bytes: int, tier_params: Tuple[Any, ...]) -> Optional[List[str]] - Return a fresh copy of cached contract summary lines on hit, else None.
  - put_file_summary(cls, file_path: Path, mtime_ns: int, size_bytes: int, tier_params: Tuple[Any, ...], lines: List[str]) -> List[str] - Store rendered contract summary lines keyed by (abs_path, st_mtime_ns, st_size, tier_params).
  - get_py_ast(cls, py_path: Path, mtime_ns: int, size_bytes: int, rel_label: str) -> Tuple[str, int, int, Optional[ast.Module], Optional[Tuple[Optional[int], str]]] - Read and AST-parse a Python file at most once per (abs_path, st_mtime_ns, st_size).
  - get_js_spans(cls, js_path: Path, mtime_ns: int, size_bytes: int) -> Tuple[str, List[str], int, int, Optional[List[Any]], Optional[str]] - Read and index JavaScript symbol spans at most once per (abs_path, st_mtime_ns, st_size).
  - render_js_regex_fallback(cls, norm: str, hdr_ln: str, slim: bool, dense: bool, req_exp: bool, max_params: int, compact_fn: Any) -> List[str] - Render regex-based JS fallback contract lines when brace span indexing fails.
  - format_js_contract_lines(hdr_ln: str, mod_doc: str, class_spans: List[Any], c_docs: Dict[str, str], m_by_cls: Dict[str, List[Tuple[str, str, bool]]], top_funcs: List[Tuple[str, str]], proj_name: str, slim: bool, dense: bool, doc_cap: int, max_methods: Optional[int], clip_fn: Any, select_fn: Any) -> List[str] - Assemble detailed or slim Markdown contract lines from indexed JS spans.
  - compute_project_fingerprint(cls, projects_root: Path, proj_root: Path) -> Tuple[Tuple[str, int, int], ...] - Compute lexical workspace-relative stat fingerprint without dereferencing external symlinks.
  - get_project_inventory(cls, projects_root: Path, project_name: str, fingerprint: Tuple[Tuple[str, int, int], ...]) -> Optional[str] - Return cached per-project INVENTORY.md markdown when fingerprint is unchanged.
  - put_project_inventory(cls, projects_root: Path, project_name: str, fingerprint: Tuple[Tuple[str, int, int], ...], inv_md: str) -> str - Cache rendered per-project INVENTORY.md markdown keyed by directory stat fingerprint.

### tasks/lib/python/mxy/tasks/IssueBundleRecorder.py (342 lines, 14,117 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestIssueBundleRecorder.py))

- Summary: Headless black-box diagnostic issue bundle and UI anomaly snapshot recorder.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.tasks.ProjectBundler (ProjectBundler), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class IssueBundleRecorder - Writes sanitized UI anomaly snapshots and single-file black-box issue bundles.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths for tasks/data/issues/ and tasks/data/ui_snapshots/.
  - utc_now() -> datetime.datetime - Return timezone-aware UTC datetime.
  - sanitize_slug(cls, raw_text: str, default_slug: str = 'report') -> str - Convert free-form note or reason text into a bounded lowercase filename slug.
  - redact_sensitive_text(cls, raw_text: str, label: str = 'issue_bundle.txt') -> str - Redact secrets and plain email addresses from diagnostic text.
  - latest_ui_snapshot_path(self) -> Path - Return path to tasks/data/ui_snapshots/LATEST_UI_SNAPSHOT.json.
  - save_ui_snapshot(self, snapshot: Mapping[str, Any], reason: str = 'manual_snap', session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Sanitize, bound, and persist a UI anomaly DOM skeleton snapshot.
  - record_issue_bundle(self, note: str = '', source: str = 'cli', session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, page_state: str = '', ui_snapshot: Optional[Mapping[str, Any]] = None, flight_events: Optional[Sequence[Mapping[str, Any]]] = None, console_errors: Optional[Sequence[Any]] = None, extra_context: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Write timestamped black-box issue bundle + LATEST_ISSUE.txt for @issue:latest.

### tasks/lib/python/mxy/tasks/JsCallSpanIndexer.py (654 lines, 30,387 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestJsCallSpanIndexer.py))

- Summary: JavaScript test/describe call-span, classic-IIFE declaration, and @section indexer.
- WMC Imports: mxy.tasks.SymbolPatchApplier (SymbolSpan)
- Class JsCallSpanIndexer - Indexes JS test/describe calls, 1-level classic-IIFE symbols, and @section blocks.
  - canonicalize_call_spec(cls, raw_spec: str) -> Optional[str] - Validate and canonicalize a top-level JS test(...) or describe(...) selector.
  - is_valid_call_spec(cls, raw_spec: str) -> bool - Return True if raw_spec is a valid JS test(...) or describe(...) call selector.
  - canonicalize_section_spec(cls, raw_spec: str) -> Optional[str] - Validate and canonicalize '@section name' or '// @section name' to '@section name'.
  - is_valid_section_spec(cls, raw_spec: str) -> bool - Return True if raw_spec is a valid '@section name' selector.
  - is_valid_symbol_extension(cls, raw_spec: str) -> bool - Return True for valid JS call spans, '@section name', or dotted Namespace.prop specs.
  - canonicalize_symbol_spec(cls, raw_spec: str) -> str - Canonicalize JS call or @section selectors, else return trimmed raw_spec.
  - match_hunk_header(cls, stripped_line: str, fallback_re: Any) -> Optional[Tuple[str, str]] - Parse an @@ op target header supporting spaced JS call and @section selectors.
  - index_call_spans(cls, norm_source: str, tokens: Sequence[Any], lines: Sequence[str], offsets: Sequence[int], span_cls: Any) -> List[Any] - Index top-level Node test('title', ...) and describe('title', ...) spans from tokens.
  - index_call_spans_from_source(cls, source_text: str, applier_cls: Any) -> List[Any] - Lex JS source via applier_cls and return top-level test/describe SymbolSpan items.
  - index_extended_spans_from_source(cls, source_text: str, applier_cls: Any, existing_spans: Sequence[Any] = ()) -> List[Any] - Index JS call spans, 1-level classic-IIFE symbols, Namespace.prop, and @section blocks.
  - compute_call_span_digests(cls, source_text: str, applier_cls: Any) -> Dict[str, str] - Return {canonical_call_spec: sha256_hex} for unambiguous top-level JS test/describe spans.
  - normalize_section_hunks(cls, sym_hunks: Sequence[Any], target_span: Any) -> List[Any] - Canonicalize '// @section' header lines inside section hunks.
  - coalesce_same_symbol_hunks(cls, sym_hunks: Sequence[Any], target_span: Any, norm_src: str, applier: Any, ext: str = '.js', filename: str = 'test.js', all_spans: Sequence[Any] = (), mutated_ranges: Sequence[Tuple[int, int]] = ()) -> Tuple[Optional[List[Tuple[int, int, str, Any, Any]]], Optional[str]] - Coalesce and deduplicate hunks on a JS call or @section span.

### tasks/lib/python/mxy/tasks/JsonPatchApplier.py (437 lines, 16,712 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestJsonPatchApplier.py))

- Summary: Keyed-predicate JSON mutator for surgical [PATCH:<proj>/path.json] operations.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator)
- Class _PathStep - Single parsed JSON navigation step (dict key or object-array [key=val] predicate).
- Class JsonPatchOp - Validated JSON patch operation.
- Class JsonPatchApplier - Applies fail-closed set, upsert, append, and delete operations to JSON documents.
  - __init__(self, validator: Optional[CodeValidator] = None) -> None - Bind CodeValidator for pipe-escape and JSON block hygiene.
  - parse_path(cls, raw_path: str) -> Tuple[Optional[Tuple[_PathStep, ...]], Optional[str]] - Parse a dot/slash JSON selector path with optional [key=val] predicates.
  - parse_operations(cls, raw_patch_text: str, validator: Optional[CodeValidator] = None) -> Tuple[Optional[List[JsonPatchOp]], Optional[str]] - Parse and validate a JSON patch operations payload.
  - apply_patch(self, source_text: str, raw_patch_text: str) -> Tuple[Optional[str], Optional[str]] - Apply all keyed JSON operations atomically and serialize canonical 2-space JSON.

### tasks/lib/python/mxy/tasks/KvPadBuilder.py (135 lines, 5,330 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestKvPadBuilder.py))

- Summary: CSPRNG attachment EOF pad builder ([WMC-FILE-PAD ...]) for Proof-of-KV-Possession.
- Class KvPadBuilder - Builds and parses CSPRNG 8-slot 6-hex [WMC-FILE-PAD ...] attachment EOF trailers.
  - sanitize_identifier(cls, raw_val: Any, fallback: str = 'attachment.txt', max_len: int = 64) -> str - Sanitize an attachment filename or token for safe bracketed WMC-FILE-PAD headers.
  - normalize_file_id(cls, raw_id: Any = 1, fallback_index: int = 1) -> str - Normalize an integer or F{n} identifier into canonical uppercase F{n} notation.
  - generate_hex_secret(cls, hex_len: int = DEFAULT_HEX_LEN) -> str - Generate a lowercase CSPRNG hexadecimal token of hex_len characters.
  - build_file_eof_pad(cls, file_id: Any = 1, file_name: str = 'attachment.txt', slot_count: int = DEFAULT_FILE_SLOTS, hex_len: int = DEFAULT_HEX_LEN) -> Dict[str, Any] - Mint an 8-slot 6-hex [WMC-FILE-PAD ...] trailer and structured metadata dictionary.
  - append_eof_pad_to_text(cls, content: str, file_id: Any = 1, file_name: str = 'attachment.txt', slot_count: int = DEFAULT_FILE_SLOTS, hex_len: int = DEFAULT_HEX_LEN) -> Tuple[str, Dict[str, Any]] - Append a fresh [WMC-FILE-PAD ...] trailer idempotently to UTF-8 pack content.
  - parse_file_eof_pads(cls, raw_text: str) -> List[Dict[str, Any]] - Extract all [WMC-FILE-PAD ...] trailers and slot maps from raw_text.

### tasks/lib/python/mxy/tasks/LaunchdServiceManager.py (703 lines, 28,724 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestLaunchdServiceManager.py))

- Summary: User-level macOS launchd LaunchAgent manager for MetaClaw HTTP bridges.
- WMC Imports: mxy.core (workspace)
- Class LaunchdServiceManager - Installs, controls, and probes macOS LaunchAgents for workspace bridges.
  - __init__(self, projects_root: Path, launch_agents_dir: Optional[Path] = None, logs_dir: Optional[Path] = None, python_exe: Optional[Path] = None, default_project: str = 'hcip', run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None, http_get_fn: Optional[Callable[[str, float], HttpResult]] = None, clock_fn: Callable[[], float] = time.time, uid_fn: Callable[[], int] = os.getuid, euid_fn: Optional[Callable[[], int]] = None, sleep_fn: Callable[[float], None] = time.sleep) -> None - Initialize workspace anchors and injectable OS/network seams.
  - resolvePythonExe(self) -> Path - Locate PROJECTS_ROOT virtualenv Python without stripping symlinks.
  - serviceSpecs(self, names: Optional[Iterable[str]] = None) -> List[Dict[str, Any]] - Resolve requested service names or aliases into ordered spec dicts.
  - buildPlist(self, service_name: str) -> Dict[str, Any] - Construct macOS LaunchAgent plist payload for a single service.
  - install(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Write LaunchAgent plists, prepare bounded logs, and bootstrap jobs.
  - uninstall(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Boot out LaunchAgents from launchd and delete plist files.
  - start(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Bootstrap unloaded installed LaunchAgents and kickstart execution.
  - stop(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Boot out running LaunchAgents while keeping installed plist files.
  - restart(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Force immediate restart via launchctl kickstart -k (or bootstrap).
  - status(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Probe launchctl state, HTTP health, freshness, and watchdog blocks.
  - readLogs(self, names: Optional[Iterable[str]] = None, max_lines: int = DaemonLogRotator.DEFAULT_TAIL_LINES) -> Dict[str, Any] - Return bounded log tails and explicit file paths for services.

### tasks/lib/python/mxy/tasks/LeaseRegistry.py (356 lines, 14,875 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestLeaseRegistry.py))

- Summary: Headless predictive file-lease registry with 90s TTL and PAUSED downgrade.
- WMC Imports: mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class LeaseRegistry - Manages 90s heartbeat-renewed expected_files leases across GemX and OpenClaw.
  - __init__(self, paths: WorkspacePaths, default_ttl_sec: float = DEFAULT_TTL_SEC, clock_fn: Callable[[], float] = time.time) -> None - Bind WorkspacePaths, default 90s TTL, and injectable monotonic/epoch clock.
  - normalize_session_id(session_id: Optional[str] = None, tab_id: Optional[Any] = None, default_session: str = 'cli:local') -> str - Normalize transport-agnostic session_id (e.g. gemx:<tab_id>, openclaw:<id>).
  - reap_expired(self) -> List[str] - Evict sessions whose 90s heartbeat TTL expired and bump lease_version.
  - acquire_or_renew(self, session_id: Optional[str], expected_files: Sequence[str], tab_id: Optional[Any] = None, sprint_id: Optional[str] = None, batch_id: Optional[str] = None, status: str = 'RUNNING', ttl_sec: Optional[float] = None, force: bool = False) -> Dict[str, Any] - Reserve or heartbeat-renew expected_files leases for session_id.
  - release_files(self, session_id: Optional[str], completed_files: Sequence[str], tab_id: Optional[Any] = None) -> Dict[str, Any] - Progressively release finished files from session_id's active lease set.
  - set_session_status(self, session_id: Optional[str], status: str, tab_id: Optional[Any] = None, ttl_sec: Optional[float] = None) -> Dict[str, Any] - Downgrade session leases to ADVISORY on PAUSED or restore EXCLUSIVE on RUNNING.
  - release_session(self, session_id: Optional[str], tab_id: Optional[Any] = None, reason: str = 'released') -> Dict[str, Any] - Immediately release all leases held by session_id (tab close or sprint end).
  - check_write_collisions(self, session_id: Optional[str], target_files: Sequence[str], tab_id: Optional[Any] = None) -> List[Dict[str, Any]] - Return active EXCLUSIVE lease collisions held by other sessions on target_files.
  - get_status_summary(self) -> Dict[str, Any] - Return active lease holders and monotonic lease_version for GET /status.

### tasks/lib/python/mxy/tasks/LedgerApplier.py (730 lines, 35,470 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestLedgerApplier.py))

- Summary: Applies [TODO]/[REM]/[ADD]/[JSON]/[PATCH] blocks, forwards contact upserts, and runs RFQ v6.1 draft.
- WMC Imports: mxy.tasks.AddendumNumberer (AddendumNumberer), mxy.tasks.AtomicFileStager (AtomicFileStager), mxy.tasks.CaptureParser (CaptureParser), mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.GitThreeWayMerger (GitThreeWayMerger), mxy.tasks.JsonPatchApplier (JsonPatchApplier), mxy.tasks.SymbolPatchApplier (SymbolPatchApplier), mxy.tasks.TodoDagScheduler (TodoDagScheduler), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.PatchFormatRegistry (PatchFormatRegistry), mxy.mail (catalog, core, message), mxy.tasks.ExecQueueStore (ExecQueueStore), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.AppendDirectiveApplier (AppendDirectiveApplier), mxy.tasks.MemDirectiveApplier (MemDirectiveApplier)
- Class LedgerApplier - Applies parsed capture channels idempotently and coordinates RFQ/contact drafting.
  - __init__(self, paths: WorkspacePaths, stager: Optional[AtomicFileStager] = None, numberer: Optional[AddendumNumberer] = None, scheduler: Optional[TodoDagScheduler] = None, validator: Optional[CodeValidator] = None, symbol_applier: Optional[SymbolPatchApplier] = None, json_applier: Optional[JsonPatchApplier] = None, patch_registry: Optional[Any] = None, merger: Optional[GitThreeWayMerger] = None) -> None - Wire dependencies for capture ingestion, surgical patching, 3-way merge, & ledgers.
  - resolve_patches(self, patch_entries: Sequence[Tuple[str, Path, str]], base_overrides: Optional[Dict[str, str]] = None, base_hashes: Optional[Mapping[str, str]] = None) -> Tuple[List[Tuple[str, Path, str]], List[Dict[str, Any]]] - Resolve patch entries sequentially against overrides, live disk, or 3-way BASE merge.
  - forward_rfq_contact_updates(self, parsed_obj: Dict[str, Any], project_slug: str) -> Tuple[Dict[str, Any], List[str], Optional[str]] - Validate and apply contacts_to_upsert & facts_extracted into data/rfq/.
  - load_state(self) -> Dict[str, Any] - Load ingestion hash state from tasks/data/.sync_todos_state.json (with fallback).
  - save_state(self, state: Dict[str, Any]) -> None - Persist ingestion hash state atomically into tasks/data/.sync_todos_state.json.
  - sha256_raw(self, text: str) -> str - Compute normalized raw SHA-256 digest of a capture file.
  - apply_blocks(self, blocks: Dict[str, Any], targets: Dict[str, Path], state: Dict[str, Any], source_label: str) -> Tuple[Dict[str, int], List[str], Optional[str]] - Write [FILE]/[FILE_PART]/[PATCH]/[APPEND]/[MEM]/[RFQ]/[JSON], upsert contacts, and append ledgers.
  - infer_rfq_project_for_target(self, json_target: Path) -> str - Infer RFQ <project> slug from <projects_root>/<project>/data/mail/... when possible.
  - build_rfq_draft_argv(self, dispatch_script: Path, json_target: Path, overwrite_drafts: bool = False, project_slug: Optional[str] = None) -> List[str] - Build v6.1 positional argv for mail/bin/dispatch_rfqs.py <project> draft <file>.
  - run_rfq_draft_command(self, json_target: Path, overwrite_drafts: bool = False, project_slug: Optional[str] = None) -> int - Invoke mail/bin/dispatch_rfqs.py <project> draft to stage Gmail reply drafts.

### tasks/lib/python/mxy/tasks/LocalIpv4Forwarder.py (287 lines, 11,970 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestLocalIpv4Forwarder.py))

- Summary: AF_INET-only local HTTP/CONNECT forwarder and Chrome launch argv builder.
- Class _Ipv4TcpServer(socketserver.ThreadingMixIn, socketserver.TCPServer) - Threaded AF_INET-only TCP server for local single-stack forwarding.
- Class LocalIpv4Forwarder - Forces single-stack IPv4 browser egress and builds MetaClaw Chrome argv.
  - __init__(self, projects_root: Optional[Path] = None, config_path: Optional[Path] = None, host: Optional[str] = None, port: Optional[int] = None, resolve_ipv4_fn: Optional[ResolveIpv4Fn] = None, connect_fn: Optional[ConnectFn] = None, probe_fn: Optional[ProbeFn] = None, exists_fn: Optional[Callable[[Path], bool]] = None, which_fn: Optional[Callable[[str], Optional[str]]] = None) -> None - Bind workspace root, AF_INET bind address, and injectable seams.
  - loadConfig(self, reload: bool = False) -> Dict[str, Any] - Load network_coexistence.json or built-in defaults when absent.
  - resolveIpv4(self, host: str, port: int) -> str - Resolve host strictly over AF_INET and reject IPv6-only literals.
  - openIpv4Upstream(self, host: str, port: int, timeout: float = 5.0) -> Any - Resolve host via AF_INET and open a single-stack IPv4 socket.
  - isListening(self, timeout: float = 0.5) -> bool - Return True when the local AF_INET forwarder port accepts TCP.
  - parseConnectTarget(cls, raw_target: str, default_port: int = 443) -> Tuple[str, int] - Parse CONNECT host:port or HTTP absolute URI into (host, port).
  - handleClient(self, client_sock: Any, timeout: float = 5.0, select_fn: Optional[SelectFn] = None) -> str - Handle one HTTP or HTTPS CONNECT request strictly over IPv4.
  - createServer(self, bind_and_activate: bool = True) -> _Ipv4TcpServer - Create a threaded AF_INET-only TCPServer bound to self.host:port.
  - resolveChromeBinary(self, override: Optional[str] = None) -> str - Locate Google Chrome binary from override, config candidates, or PATH.
  - buildChromeLaunchCommand(self, pac_path: Path, chrome_bin: Optional[str] = None, url: Optional[str] = None, user_data_dir: Optional[Path] = None, extra_flags: Optional[Sequence[str]] = None) -> List[str] - Build single-stack IPv4 Chrome launch argv with silent debugger flag.

### tasks/lib/python/mxy/tasks/MarkdownSectionPatchApplier.py (724 lines, 34,077 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestMarkdownSectionPatchApplier.py))

- WMC Imports: mxy.tasks.CodeValidator (CodeValidator)
- Class MarkdownSectionPatchApplier - Applies fence-safe ATX section and preamble hunks and extracts slices for Markdown files.
  - __init__(self, validator: Optional[CodeValidator] = None) -> None - Bind optional CodeValidator for zero-width, pipe-escape, and stream-link hygiene.
  - supports_path(cls, target_path: Path | str) -> bool - Return True if target_path has a supported Markdown suffix (.md or .markdown).
  - normalize_heading_title(cls, raw_title: str) -> str - Strip leading ATX hash markers, optional closing hashes, and excess whitespace.
  - canonicalize_section_spec(cls, raw_spec: str) -> Tuple[Optional[str], Optional[str]] - Validate and normalize a 'H1 >> H2' or 'H1 >> #preamble' section path.
  - is_valid_section_spec(cls, section_spec: str) -> bool - Return True if section_spec is a valid canonicalizable ATX section or preamble path.
  - parse_hunks(cls, raw_patch_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]] - Parse fence-aware @@ op SectionPath hunks and fail closed on syntax or overlap errors.
  - index_sections(cls, source_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]] - Index contiguous ATX sections and preamble spans while ignoring fenced code blocks.
  - resolve_section_target(cls, sections: Sequence[Dict[str, Any]], section_spec: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Resolve exact, unique suffix, or unique paren/colon/comma/dash prefix section path.
  - extract_section_slice(cls, source_text: str, section_spec: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Extract 1-based start/end lines and verbatim text slice for section_spec or #preamble.
  - compute_section_digests(cls, source_text: str) -> Dict[str, str] - Return {section_or_preamble_path: sha256_hex} over LF-normalized slices.
  - apply_patch(self, source_text: str, raw_patch_text: str, target_path: Optional[Path | str] = None) -> Tuple[Optional[str], Optional[str]] - Apply Markdown subsection and preamble hunks in reverse span order and verify hierarchy.

### tasks/lib/python/mxy/tasks/MemDirectiveApplier.py (731 lines, 30,365 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestMemDirectiveApplier.py))

- Summary: Decoupled Mode B [MEM] parser, validator, quarantine helper, and JSONL/Markdown applier.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class MemDirectiveApplier - Validates and applies Mode B [MEM] blocks into qs/data/memory/ with zero mxy.qs imports.
  - normalize_clean_text(cls, raw_text: Any) -> str - Strip backticks, replace em/en-dashes, and normalize founder full names.
  - validate_record(cls, raw: Mapping[str, Any], default_recorded_at: str = '', default_source_ref: str = '') -> Dict[str, Any] - Validate and canonicalize one MEM or STORY dict while rejecting DO-NOT-INGEST.
  - validate_mem_directive(cls, validator: CodeValidator, raw_mem_text: str) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]] - Parse and validate a [MEM] payload (JSON object, JSON array, or JSONL lines).
  - reconcile_parse_result(cls, raw_text: str, parse_fn: Callable[[str], Dict[str, Any]], parser: Any) -> Dict[str, Any] - Extract and validate [MEM] blocks while preserving sibling line numbers.
  - render_memory_markdown(cls, records: Sequence[Mapping[str, Any]]) -> str - Render zero-backtick, zero-em-dash MEMORY.md grouped by scope and category.
  - render_stories_markdown(cls, records: Sequence[Mapping[str, Any]]) -> str - Render chronological Story Weaver STORIES_INDEX.md grouped by story_slug.
  - upsert_and_compile(cls, projects_root: Path, records_batches: Sequence[Sequence[Mapping[str, Any]]], source_label: str = '', clock_fn: Optional[Callable[[], str]] = None) -> Dict[str, Any] - Upsert MEM/STORY records into qs/data/memory/memories.jsonl and compile Markdown.
  - apply_mem_channel(cls, paths: WorkspacePaths, mem_blocks: Sequence[Any], counts: Dict[str, int], written_rels: List[str], seen_hashes: Set[str], source_label: str) -> Optional[str] - Validate, deduplicate, and apply parsed [MEM] blocks via LedgerApplier.

### tasks/lib/python/mxy/tasks/ModelCatalogDriftVerifier.py (286 lines, 11,771 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestModelCatalogDriftVerifier.py))

- Summary: Persists per-slot Gemini model snapshots and verifies drift vs model_tiers.json.
- Class ModelCatalogDriftVerifier - Compares discovered live model catalogs against config/model_tiers.json.
  - __init__(self, projects_root: Optional[Path] = None, config_path: Optional[Path] = None, cache_path: Optional[Path] = None) -> None - Initialize drift verifier with workspace paths and per-slot cache file.
  - normalize_slot_key(cls, slot_or_url: Any) -> str - Normalize an integer slot or /u/{N} URL into a canonical string slot key.
  - load_discovered_cache(self) -> Dict[str, Any] - Load per-slot discovered catalog snapshots from disk cache.
  - record_slot_snapshot(self, snapshot: Dict[str, Any], account_slot: Optional[Any] = None) -> Dict[str, Any] - Normalize and persist a discovered catalog snapshot for one /u/{N} slot.
  - verify_snapshot(self, snapshot: Optional[Dict[str, Any]], account_slot: str = '0') -> Dict[str, Any] - Compare one discovered slot snapshot against expected_catalog for drift.
  - verify_all_cached_slots(self) -> Dict[str, Any] - Run non-blocking drift checks across all cached /u/{N} account slots.

### tasks/lib/python/mxy/tasks/ModelTierResolver.py (423 lines, 18,102 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestModelTierResolver.py))

- Summary: Resolves 4-tier capability ladder, profile gear scoping, and fallback.
- Class ModelTierResolver - Resolves tier, model, and gear routing from config/model_tiers.json.
  - __init__(self, projects_root: Optional[Path] = None, config_path: Optional[Path] = None) -> None - Initialize resolver with workspace root or explicit config_path.
  - loadConfig(self, reload: bool = False) -> Dict[str, Any] - Load model_tiers.json or return built-in defaults when absent.
  - slugifyModel(cls, raw_model: str) -> str - Normalize a Gemini model label or slug into lowercase hyphen slug.
  - supportsThinkingLevels(self, model: Optional[str]) -> bool - Return True when model or family supports explicit thinking levels.
  - formatEffortHeader(self, model: Optional[str], gear: Optional[str]) -> str - Return '[GEAR]' header when model supports thinking levels, else ''.
  - isApiProfile(self, profile: Optional[str] = None) -> bool - Return True when profile supports API-only gears such as XHIGH.
  - normalizeTier(self, raw_tier: Any) -> Tuple[Optional[str], Optional[str]] - Validate optional tier token against the configured 4-tier ladder.
  - tierForGear(self, gear: str) -> str - Map a normalized thinking gear token to its capability tier.
  - resolveRoutineTier(self, kind: str = 'impl', role: str = 'batch', is_batch: Optional[bool] = None) -> str - Resolve default 4-Neon capability tier for unpinned seeds or batches.
  - resolveExecutionTarget(self, tier: Optional[str] = None, gear: Optional[str] = None, model: Optional[str] = None, active_model: Optional[str] = None, profile: Optional[str] = None, kind: str = 'impl', role: str = 'batch', is_batch: Optional[bool] = None, repair_strikes: int = 0, neon_quota_exhausted: bool = False) -> Dict[str, Any] - Resolve tier, model, slug, and profile-scoped gear with 4-Neon defaults.
  - escalateOneTier(self, current_tier: str, profile: Optional[str] = None) -> Dict[str, Any] - Escalate one step upward along the ladder (fast -> ... -> frontier).
  - applyNeonQuotaFallback(self, model: str, gear: str, quota_throttled: bool = True) -> Dict[str, Any] - Fallback from 4 Neon to 4 Carbon HIGH when 4 Neon quota is exhausted.

### tasks/lib/python/mxy/tasks/NetworkEgressDoctor.py (376 lines, 15,523 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestNetworkEgressDoctor.py))

- Summary: Preflight diagnostics for VPN, IPv6 link-local, loopback, and Tailscale.
- Class NetworkEgressDoctor - Runs fast VPN, IPv6, loopback, and userspace Tailscale diagnostics.
  - __init__(self, projects_root: Optional[Path] = None, config_path: Optional[Path] = None, http_get_fn: Optional[Callable[[str, float], HttpResult]] = None, run_cmd_fn: Optional[Callable[[Sequence[str], float], CmdResult]] = None, tcp_probe_fn: Optional[Callable[[str, int, float], TcpProbeResult]] = None, clock_fn: Optional[Callable[[], float]] = None, env: Optional[Mapping[str, str]] = None) -> None - Bind workspace root, config path, and injectable network/OS seams.
  - loadConfig(self, reload: bool = False) -> Dict[str, Any] - Load network_coexistence.json or built-in defaults when absent.
  - checkEgressParity(self) -> Dict[str, Any] - Compare public IPv4 vs IPv6 egress IP and ASN parity.
  - checkIpv6LinkLocal(self) -> Dict[str, Any] - Inspect macOS network services for IPv6 link-local configuration.
  - checkLoopback(self) -> Dict[str, Any] - Verify <5ms proxy-free loopback reachability to 127.0.0.1:8766.
  - checkTailscaleNodes(self) -> Dict[str, Any] - Verify Tailscale reachability to cluster nodes via kernel or SOCKS5.
  - runDiagnostics(self) -> Dict[str, Any] - Run all preflight network coexistence diagnostics and summarize.
  - formatReport(cls, report: Mapping[str, Any]) -> str - Render a compact <= 80-column ASCII diagnostic report.

### tasks/lib/python/mxy/tasks/OoGranularityVerifier.py (728 lines, 43,223 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestOoGranularityVerifier.py))

- Summary: Deep-Module OO granularity verifier and legacy monolith line-count ratchet.
- WMC Imports: mxy.tasks.SymbolPatchApplier (SymbolPatchApplier), mxy.tasks.TestMethodAnchorVerifier (TestMethodAnchorVerifier), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class OoGranularityVerifier - Enforces Deep-Module bounds, ratchets, and candidate hygiene.
  - __init__(self, projects_root: Path, max_class_lines: int = DEFAULT_MAX_CLASS_LINES, max_public_methods: int = DEFAULT_MAX_PUBLIC_METHODS, max_method_lines: int = DEFAULT_MAX_METHOD_LINES, monolith_growth_allowance: int = DEFAULT_MONOLITH_GROWTH_ALLOWANCE, monolith_baselines: Optional[Mapping[str, int]] = None, extra_legacy_sub750_files: Optional[Iterable[str]] = None) -> None - Configure OO bounds, workspace root, and monolith baselines.
  - is_synced_common_copy(self, rel_path: str) -> bool - Return True if rel_path is a synced wmc copy in another project.
  - inspect_python_file(self, rel_path: str, source_text: str) -> List[Dict[str, Any]] - Check Deep-Module class, method, and density bounds on .py code.
  - inspect_js_file(self, rel_path: str, source_text: str) -> List[Dict[str, Any]] - Check Deep-Module class, method, and density bounds on .js code.
  - verify_file(self, file_path: Path) -> List[Dict[str, Any]] - Verify one .py or .js file against OO bounds or ratchets.
  - inspect_candidate_deltas(self, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None) -> List[Dict[str, Any]] - Verify candidate deltas for OO bounds, <=80c docs, and _private.
  - verify_projects(self, project_names: Optional[Sequence[str]] = None, all_projects: bool = False, only_files: Optional[Sequence[Any]] = None) -> Dict[str, Any] - Scan lib/ and ext/ across projects or files for OO bounds.
  - format_report(cls, result: Dict[str, Any]) -> str - Render a human- and CI-readable summary of OO check results.

### tasks/lib/python/mxy/tasks/OoHeadroomTrailerFormatter.py (271 lines, 11,792 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestOoHeadroomTrailerFormatter.py))

- Summary: Formats 1-line live OO headroom READ trailers and monolith INTERFACE tags.
- Class OoHeadroomTrailerFormatter - Computes live OoGranularityVerifier READ trailers and monolith ceilings.
  - supportsCodePath(cls, path_or_rel: Path | str) -> bool - Return True when path_or_rel targets a Python or JavaScript file.
  - resolvePathsFromTarget(norm_rel: str, target_path: Optional[Path] = None, paths: Optional[WorkspacePaths] = None) -> Optional[WorkspacePaths] - Resolve WorkspacePaths from explicit paths or target_path parents.
  - inspectMetrics(cls, norm_rel: str, source_text: str, paths: Optional[WorkspacePaths] = None) -> Optional[Dict[str, Any]] - Inspect live OO line, monolith, method-count, and method-span bounds.
  - formatReadTrailer(cls, norm_rel: str, source_text: str, paths: Optional[WorkspacePaths] = None) -> Optional[str] - Format a 1-line live OoGranularityVerifier headroom trailer.
  - augmentReadEntry(cls, norm_rel: str, target_path: Path, source_text: str, entry: Dict[str, Any], section_text: str, paths: Optional[WorkspacePaths] = None) -> str - Stamp oo_headroom_trailer onto entry and append 1-line trailer.
  - formatInterfaceMonolithSuffix(cls, norm_rel: str, n_lines: int, projects_root: Optional[Path] = None, slim: bool = False) -> str - Return zero-backtick frozen monolith ceiling suffix for INTERFACE.md.

### tasks/lib/python/mxy/tasks/OperatorRunbookStore.py (512 lines, 21,226 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestOperatorRunbookStore.py))

- Summary: Persistent accumulating operator runbook store and CLI handler for sprints.
- WMC Imports: mxy.core (workspace)
- Class OperatorRunbookStore - Accumulates per-sprint manual_actions in JSON and OPERATOR_RUNBOOK.md.
  - __init__(self, paths: WorkspacePaths, json_path: Optional[Path] = None, markdown_path: Optional[Path] = None, clock_fn: Optional[Callable[[], str]] = None) -> None - Bind WorkspacePaths, runbook JSON/Markdown paths, and UTC clock seam.
  - load(self) -> Dict[str, Any] - Load tasks/data/operator_runbook.json or return an empty runbook dict.
  - upsert_sprint_actions(self, sprint_id: str, title: str = '', manual_actions: Any = None, completed_batches: Optional[Sequence[str]] = None) -> Dict[str, Any] - Accumulate or merge manual_actions for sprint_id without clobbering history.
  - mark_done(self, sprint_id: str) -> Optional[Dict[str, Any]] - Mark all operator actions for sprint_id completed and refresh Markdown.
  - mark_all_done(self) -> List[Dict[str, Any]] - Mark all pending sprints and operator actions done and refresh Markdown.
  - list_sprints(self, pending_only: bool = False, sprint_id: Optional[str] = None) -> List[Dict[str, Any]] - Return newest-first accumulated sprint entries with pending/done counts.
  - render_last_sprint_markdown(cls, entry: Mapping[str, Any]) -> str - Render single-sprint LAST_SPRINT_ACTIONS.md checklist from an entry.
  - render_runbook_markdown(self, payload: Optional[Mapping[str, Any]] = None) -> str - Render accumulating OPERATOR_RUNBOOK.md newest-first across all sprints.
  - execute_cli_actions(cls, paths: WorkspacePaths, action_op: str = 'list', sprint_id: Optional[str] = None, pending_only: bool = False, ack: Optional[str] = None, ack_all: bool = False, json_output: bool = False, out: Any = None, err: Any = None) -> int - Execute 'chatx_sprint.py actions [list|done|--ack]' CLI subcommands.

### tasks/lib/python/mxy/tasks/OrwStyleVerifier.py (749 lines, 29,867 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestOrwStyleVerifier.py))

- Summary: AST verifier for Python module-only imports, isolation, and Option 1B style.
- WMC Imports: mxy.core (workspace)
- Class OrwStyleVerifier - Verifies wmc module-only imports, project isolation, and Option 1B names.
  - __init__(self, projects_root: Path, max_class_chars: int = DEFAULT_MAX_CLASS_CHARS, max_method_chars: int = DEFAULT_MAX_METHOD_CHARS, option_1b_projects: Optional[Iterable[str]] = None, allowed_cross_imports: Optional[Mapping[str, Sequence[str]]] = None, strict_lengths: bool = False) -> None - Bind workspace root, Option 1B rules, and opt-in length caps.
  - is_class_identifier(cls, token: str) -> bool - Return True when token looks like a PascalCase class or module stem.
  - is_pascal_case(cls, name: str) -> bool - Return True when name is strict PascalCase without underscores.
  - is_camel_case(cls, name: str) -> bool - Return True when name is strict camelCase without underscores.
  - has_title_case_acronyms(cls, name: str) -> bool - Return True when name avoids 3+ uppercase acronym runs (PDF/JSON).
  - load_opted_in_projects(self) -> Set[str] - Return project slugs opted into Option 1B via CLI or project.json.
  - is_option_1b_enabled(self, project_name: Optional[str]) -> bool - Return True when Option 1B class and method rules apply to project.
  - inspect_python_source(self, rel_path: str, source_text: str, check_option_1b: Optional[bool] = None) -> List[Dict[str, Any]] - Inspect Python source_text for import, isolation, and Option 1B.
  - verify_file(self, file_path: Path, check_option_1b: Optional[bool] = None) -> List[Dict[str, Any]] - Verify one on-disk .py file against OrwStyleVerifier rules.
  - verify_projects(self, project_names: Optional[Sequence[str]] = None, all_projects: bool = False, only_files: Optional[Sequence[Any]] = None, opted_in_only: bool = False) -> Dict[str, Any] - Scan Python trees across projects or files for import and style rules.
  - format_report(cls, result: Mapping[str, Any]) -> str - Render a concise human- and CI-readable verification report.
  - run_cli(cls, argv: Optional[Sequence[str]] = None) -> int - Execute OrwStyleVerifier CLI arguments and return POSIX exit code.

### tasks/lib/python/mxy/tasks/OsPlatformAdapter.py (611 lines, 24,476 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestOsPlatformAdapter.py))

- Summary: Cross-OS sandbox, process-group, clipboard, focus, and editor adapter.
- Class OsPlatformAdapter - Encapsulates macOS, Linux, and Windows host execution and UI seams.
  - __init__(self, platform_name: Optional[str] = None, environ: Optional[Mapping[str, str]] = None, which_fn: Optional[Callable[..., Optional[str]]] = None, run_fn: Optional[Callable[..., subprocess.CompletedProcess]] = None, popen_fn: Optional[Callable[..., Any]] = None, killpg_fn: Optional[Callable[[int, int], None]] = None) -> None - Bind OS family and injectable env, lookup, and subprocess seams.
  - normalize_os_family(cls, raw_platform: str) -> str - Normalize sys.platform or friendly OS string into canonical family.
  - supports_pipe_select(self) -> bool - Return True when selectors/select work on anonymous subprocess pipes.
  - augment_sanitized_env(self, env: Dict[str, str], tmp_dir: Path) -> Dict[str, str] - Populate OS-required environment keys for sanitized child processes.
  - build_shell_argv(self, command: str) -> List[str] - Build shell command argv using cmd.exe on Windows or bash/sh on POSIX.
  - validate_python_ast_readonly(cls, code_text: str) -> Tuple[bool, Optional[str]] - Validate a Python -c snippet AST for strictly read-only execution.
  - extract_python_inline_code(cls, argv: Sequence[str]) -> Optional[str] - Extract inline code string when argv invokes python -c <code>, else None.
  - build_bwrap_argv(self, inner_argv: Sequence[str], tmp_dir: Path, cwd: Path, unshare_net: bool = True, extra_deny_dirs: Sequence[str] = (), bwrap_bin: Optional[str] = None) -> List[str] - Wrap inner_argv in a Linux bubblewrap read-only filesystem jail.
  - resolve_sandbox_backend(self, use_sandbox: bool = True, allow_unsandboxed_fallback: bool = False, seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None, seatbelt_inherited_fn: Optional[Callable[[], bool]] = None) -> Tuple[bool, bool, str] - Resolve (sandbox_active, inherited_jail, mode_label) across OS families.
  - popen_group_kwargs(self) -> Dict[str, Any] - Return subprocess.Popen kwargs placing child in an isolated group.
  - terminate_process_group(self, proc: Any, pgid: int = 0, force: bool = False) -> Dict[str, Any] - Terminate a spawned process group safely on POSIX or Windows.
  - read_clipboard(self) -> Tuple[Optional[str], Optional[str]] - Read UTF-8 plaintext from the OS clipboard without macOS-only crashes.
  - write_clipboard(self, text: str) -> Tuple[bool, Optional[str]] - Write UTF-8 plaintext to the OS clipboard across macOS, Windows, and Linux.
  - focus_chrome_window(self, app_name: str = 'Google Chrome', osascript_runner: Optional[Callable[[List[str]], bool]] = None) -> bool - Raise Google Chrome on macOS or return False cleanly on non-macOS hosts.
  - build_editor_argv(self, target_path: Path, line: int = 1) -> Tuple[Optional[List[str]], Optional[str]] - Resolve cross-OS non-blocking editor argv for target_path and line.
  - describe_capabilities(self, seatbelt_can_apply_fn: Optional[Callable[[], bool]] = None, seatbelt_inherited_fn: Optional[Callable[[], bool]] = None) -> Dict[str, Any] - Return JSON-serializable host OS, sandbox, clipboard, and editor status.

### tasks/lib/python/mxy/tasks/PackCodec.py (486 lines, 20,356 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPackCodec.py))

- Summary: Self-documenting, lossless, digest-verified codec for METACLAW packs.
- WMC Imports: mxy.core (workspace)
- Class PackCodec - Packs and digest-verifies METACLAW multi-file bundles safely.
  - validateSafeRelPath(cls, raw_rel: str) -> str - Validate a pack-relative POSIX path, rejecting traversal and drives.
  - resolveSafeDestPath(cls, dest_dir: Path, raw_rel: str) -> Tuple[str, Path] - Resolve raw_rel strictly inside dest_dir, rejecting symlinks and escapes.
  - buildPackHeader(cls, resolved_base: Path, collected: Sequence[Tuple[str, str, int, int, str]], total_lines: int, total_bytes: int) -> List[str] - Render self-documenting METACLAW multi-file pack header and manifest.
  - parseManifest(cls, raw_text: str) -> List[Dict[str, Any]] - Parse manifest rows preceding the first FILE divider into metadata dicts.
  - unwrapBundle(cls, raw_text: str) -> Optional[List[Tuple[str, str]]] - Unwrap a METACLAW bundle or multi-file pack into (rel_path, body) pairs.
  - packFiles(cls, base_dir: Path, rel_paths: Iterable[str], output_path: Path, ignore_missing: bool = False) -> Tuple[int, int, Path] - Flatten nested METACLAW bundles and pack files verbatim with SHA-256.
  - verifyPack(cls, pack_path: Path, dest_dir: Optional[Path] = None) -> Dict[str, Any] - Parse and verify every manifest entry, path, size, line count, and digest.
  - unpackPack(cls, pack_path: Path, dest_dir: Optional[Path] = None, dry_run: bool = False, verify_only: bool = False) -> Dict[str, Any] - Verify all files before writing, then extract verbatim into dest_dir.

### tasks/lib/python/mxy/tasks/PackHeadroomGuard.py (560 lines, 22,522 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPackHeadroomGuard.py))

- Summary: OO-HEADROOM header stamper and 240 KB / 300 KB POST /pack size guard.
- Class PackHeadroomGuard - Stamps [OO-HEADROOM] code headers and computes /pack size guard metadata.
  - supports_headroom_header(cls, path_or_rel: Path | str) -> bool - Return True when path_or_rel has a .py, .js, .mjs, or .cjs suffix.
  - count_text_lines(text: str) -> int - Count LF-normalized physical lines in text, returning 0 when empty.
  - format_headroom_tag(cls, current_lines: int, max_lines: int = MAX_OO_LINES) -> str - Format [OO-HEADROOM: current / 750L (...)] tag for current_lines.
  - format_path_headroom_tag(cls, path_or_rel: Path | str, current_lines: int, max_lines: int = MAX_OO_LINES) -> Optional[str] - Return [OO-HEADROOM: ...] for supported code paths, else None.
  - extract_method_line_counts(cls, path_or_rel: Path | str, source_text: str) -> List[Tuple[str, int]] - Return descending (symbol, line_count) method spans for code files.
  - format_danger_zone_banner(cls, path_or_rel: Path | str, source_text: str, current_lines: Optional[int] = None, max_lines: int = MAX_OO_LINES, danger_lines: int = DANGER_ZONE_LINES, top_n: int = DEFAULT_DANGER_TOP_METHODS) -> Optional[str] - Format zero-backtick >=680L danger banner with per-method line counts.
  - append_danger_zone_section(cls, section_text: str, path_or_rel: Path | str, source_text: str, current_lines: Optional[int] = None, max_lines: int = MAX_OO_LINES, danger_lines: int = DANGER_ZONE_LINES) -> str - Append >=680L danger-zone method line banner to a read section safely.
  - stamp_pack_headers(cls, raw_pack_text: str, max_lines: int = MAX_OO_LINES) -> str - Stamp [OO-HEADROOM] onto .py/.js/.mjs/.cjs pack banners safely.
  - estimate_tokens(cls, byte_count: int) -> int - Estimate Gemini token count from UTF-8 byte_count (~4 bytes/token).
  - prune_seed_or_handoff_items(cls, resolved_items: Sequence[Tuple[str, Path]], active_files: Optional[Sequence[str]] = None, max_bytes: int = CONTINUATION_CAP_BYTES, inventory_drop_bytes: int = INVENTORY_DROP_THRESHOLD_BYTES, reserve_pack_overhead: bool = False) -> Tuple[List[Tuple[str, Path]], List[str]] - Deduplicate root/inventory routers and trim seed or handoff items <=240 KB.
  - compute_pack_guard_metadata(cls, resolved_items: Sequence[Tuple[str, Path]], file_specs: Sequence[Mapping[str, Any]], continuation_cap_bytes: int = CONTINUATION_CAP_BYTES, rollback_guard_bytes: int = TURN1_ROLLBACK_GUARD_BYTES) -> Dict[str, Any] - Compute POST /pack byte/token caps, constituent_bytes, and 300 KB warning.
  - build_packed_text_spec(cls, paths: WorkspacePaths, text_items: Sequence[Tuple[str, Path]], safe_pack_name: str, to_safe_name_fn: Callable[[str], str], bridge_cls: Any = None) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]] - Build a METACLAW text pack with [OO-HEADROOM] banners and EOF KV pad.

### tasks/lib/python/mxy/tasks/PatchFormatRegistry.py (235 lines, 11,386 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPatchFormatRegistry.py))

- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.JsonPatchApplier (JsonPatchApplier), mxy.tasks.MarkdownSectionPatchApplier (MarkdownSectionPatchApplier), mxy.tasks.SymbolPatchApplier (SymbolPatchApplier)
- Class PatchFormatRegistry - Pluggable format registry dispatching PATCH validation, splicing, slicing, and unit digests.
  - __init__(self, validator: Optional[CodeValidator] = None, symbol_applier: Optional[SymbolPatchApplier] = None, json_applier: Optional[JsonPatchApplier] = None, markdown_applier: Optional[MarkdownSectionPatchApplier] = None) -> None - Initialize built-in Symbol, JSON, and Markdown format adapters with optional overrides.
  - register_format(self, format_id: str, suffixes: Sequence[str], validate_fn: Callable[[str, Path, str], Tuple[Optional[str], Optional[str]]], apply_fn: Callable[[str, str, Path], Tuple[Optional[str], Optional[str]]], slice_fn: Optional[Callable[[str, Path, str], Tuple[Optional[Dict[str, Any]], Optional[str]]]] = None, digests_fn: Optional[Callable[[str, Path], Dict[str, str]]] = None, patched_units_fn: Optional[Callable[[str], Tuple[Optional[List[Tuple[str, str]]], Optional[str]]]] = None, valid_slice_fn: Optional[Callable[[str], bool]] = None, prose_links: bool = False) -> None - Register or replace a patch/slice format adapter for one or more file suffixes.
  - supported_extensions(self) -> Tuple[str, ...] - Return ordered tuple of all registered file extensions supporting Mode B PATCH.
  - get_format_for_path(self, target_path: Path | str) -> Optional[Dict[str, Any]] - Return registered format descriptor for target_path suffix, or None if unsupported.
  - supports_path(self, target_path: Path | str) -> bool - Return True if target_path suffix is registered for surgical Mode B PATCH.
  - supports_slice(self, target_path: Path | str) -> bool - Return True if target_path suffix supports #Symbol or #Section slice extraction.
  - is_valid_slice_spec(self, slice_spec: str, target_path: Optional[Path | str] = None) -> bool - Return True if slice_spec is syntactically valid for target_path (or any slice format).
  - validate_patch(self, rel_path: str, target_path: Path | str, raw_patch_text: str) -> Tuple[Optional[str], Optional[str]] - Normalize and pre-validate a Mode B [PATCH:rel_path] body via its registered adapter.
  - apply_patch(self, source_text: str, raw_patch_text: str, target_path: Path | str) -> Tuple[Optional[str], Optional[str]] - Apply raw_patch_text onto source_text using the adapter bound to target_path.
  - extract_slice(self, source_text: str, target_path: Path | str, slice_spec: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Extract a #Symbol or #Section slice from source_text for target_path.
  - compute_unit_digests(self, source_text: str, target_path: Path | str) -> Dict[str, str] - Return per-unit SHA-256 digests ({symbol_or_section: sha256}) for commuting checks.
  - extract_patched_units(self, target_path: Path | str, raw_patch_text: str) -> Tuple[Optional[List[Tuple[str, str]]], Optional[str]] - Extract [(op, unit_spec), ...] pairs targeted by raw_patch_text when unit-addressable.

### tasks/lib/python/mxy/tasks/PreflightContractFormatter.py (263 lines, 14,699 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPreflightContractFormatter.py))

- Summary: Zero-backtick Pre-Batch Mechanical Contract formatter and advisory builder.
- WMC Imports: mxy.core (workspace)
- Class PreflightContractFormatter - Formats Pre-Batch Mechanical Contract Markdown, rows, and batch advisories.
  - formatFileRow(cls, entry: Mapping[str, Any]) -> str - Render one zero-backtick file row for the Pre-Batch Contract.
  - buildStreamDropAdvisory(cls, consecutive_drops: Any, chat_scope: Optional[str] = None, batch_id: str = '') -> Optional[Dict[str, Any]] - Delegate >=2 consecutive ERROR_STREAM step-down advisory to BatchEntropyCalibrator.
  - loadTemplate(cls, paths: Optional[WorkspacePaths] = None, cache: Optional[Dict[str, Tuple[int, str]]] = None, cache_lock: Optional[threading.Lock] = None) -> str - Load and cache Pre-Batch Mechanical Contract section via PromptLoader.
  - collectGlobalVerifiers(cls, norm_rels: Sequence[str]) -> List[str] - Resolve global prompt, AGENTS.md hygiene, and style verifiers for norm_rels.
  - buildBatchAdvisories(cls, file_entries: Sequence[Mapping[str, Any]], near_ceiling_files: Sequence[str], collab_files: Sequence[str], reverse_caller_tests: Sequence[str], global_verifiers: Sequence[str] = (), caller_assertions: Sequence[str] = ()) -> List[str] - Assemble deduplicated headroom, symbol, shadowing, and caller advisories.
  - formatContract(cls, preflight: Mapping[str, Any], paths: Optional[WorkspacePaths] = None, template_text: Optional[str] = None) -> str - Hydrate zero-backtick Pre-Batch Contract with top steering banner.

### tasks/lib/python/mxy/tasks/PreflightReleaseAndSymbolGuard.py (442 lines, 18,193 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPreflightReleaseAndSymbolGuard.py))

- Summary: Lockstep semver assertion surfacer and cross-batch symbol deletion guard.
- Class PreflightReleaseAndSymbolGuard - Surfaces lockstep version test assertions and cross-batch symbol retention guards.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths for lockstep version and sprint-ledger inspections.
  - clear_cache(cls) -> None - Clear all mtime-keyed lockstep assertion and defined-symbol caches.
  - find_lockstep_trigger_files(cls, expected_files: Sequence[str]) -> List[str] - Return expected_files matching CHANGELOG.md, manifest.json, project.json, or bump_version.py.
  - inspect_lockstep_semver(self, expected_files: Sequence[str]) -> Optional[Dict[str, Any]] - Surface per-project version test assertions for touched version files.
  - inspect_symbol_retention(self, expected_files: Sequence[str], sprint_id: str = '', batch_id: str = '', remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> List[Dict[str, Any]] - Warn when intra-project symbols in expected_files are referenced by remaining batches.
  - format_markdown(cls, semver_advisory: Optional[Mapping[str, Any]] = None, symbol_warnings: Sequence[Mapping[str, Any]] = ()) -> str - Render zero-backtick Markdown sections for lockstep semver and symbol retention.
  - inspect_batch_guards(self, expected_files: Sequence[str], sprint_id: str = '', batch_id: str = '', remaining_batches: Optional[Sequence[Mapping[str, Any]]] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Run lockstep semver and cross-batch symbol retention guards in one pass.

### tasks/lib/python/mxy/tasks/PresetPackCapper.py (363 lines, 13,140 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestPresetPackCapper.py))

- Summary: Enforces <=250 KB dev/baseline and <=120 KB Recon Quick-Seed pack caps.
- Class PresetPackCapper - Caps dev/baseline presets at 250 KB and Recon seeds at 120 KB.
  - __init__(self, resolve_fn: ResolveTokenFn) -> None - Bind single-token file resolver callback.
  - isBaselineOrRecon(preset: Mapping[str, Any]) -> bool - Return True when preset targets a baseline or Recon seed pack.
  - isCappedPreset(cls, preset: Mapping[str, Any]) -> bool - Return True when preset enforces the <=250 KB dev/baseline cap.
  - expandBundleDocs(self, bundle_tok: str, profile: Optional[str], excl_set: AbstractSet[str]) -> List[Tuple[str, int]] - Resolve <proj>/docs/{AGENTS,DESIGN,DECISIONS,CLI,INVENTORY}.md.
  - capPackFiles(self, preset: Mapping[str, Any], resolved_files: Sequence[str], profile: Optional[str] = None, max_bytes: int = DEFAULT_PACK_MAX_BYTES, exclude_files: Optional[Sequence[str]] = None, required_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Enforce <=250 KB cap on dev/baseline packs with @bundle fallback.
  - capReconFiles(self, resolved_files: Sequence[str], profile: Optional[str] = None, max_bytes: int = RECON_PACK_MAX_BYTES, exclude_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Cap Recon or baseline seed files at max_bytes via router indexes.

### tasks/lib/python/mxy/tasks/ProbeBlockLexer.py (435 lines, 17,480 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProbeBlockLexer.py))

- Summary: Fail-closed quote- and continuation-aware lexer for Mode B [PROBE] envelopes.
- Class ProbeBlockLexer - Lexes [PROBE] blocks while tracking quotes, backslash continuations, and heredocs.
  - has_unescaped_trailing_backslash(line: str) -> bool - Return True when line ends with an odd count of trailing backslashes.
  - collapse_command_continuations(cls, raw_cmd: str) -> str - Collapse unquoted and double-quoted trailing backslash continuations in raw_cmd.
  - extract_envelope_lines(cls, raw_block: str) -> Tuple[Optional[List[Tuple[int, str]]], Optional[str]] - Isolate (1-based line, text) pairs inside [PROBE]...[/PROBE] and strip [READ].
  - lex_block(cls, raw_block: str) -> Dict[str, Any] - Lex raw_block into validated entries or fail closed with zero executable steps.
  - join_probe_block_lines(cls, raw_block: str) -> List[str] - Return canonical logical lines when raw_block lexes cleanly, else empty list.

### tasks/lib/python/mxy/tasks/ProbeRunner.py (1397 lines, 56,814 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProbeRunner.py) | Frozen Monolith: 0 net growth (ratchet <= 1455L))

- Summary: Sandboxed read-only [PROBE] parser, hot-reloading allowlist classifier, and executor.
- WMC Imports: mxy.core.workspace.PromptLoader (PromptLoader), mxy.tasks.KvPadBuilder (KvPadBuilder), mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.ProjectBundler (ProjectBundler), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.ProbeBlockLexer (ProbeBlockLexer), mxy.tasks.ProbeSeatbeltExecutor (ProbeSeatbeltExecutor), mxy.tasks.WorkspaceSessionBroker (WorkspaceSessionBroker)
- Class ProbeRunner - Parses [PROBE] blocks, hot-reloads config/probe/allowlist.json, and runs in Seatbelt.
  - __init__(self, paths: WorkspacePaths, sandbox_bin: Optional[Path] = None, allow_unsandboxed_fallback: bool = False, allowlist_path: Optional[Path] = None, startup_path: Optional[str] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> None - Bind workspace paths, allowlist path, startup PATH, Seatbelt binary, and OS adapter.
  - gcloud_probe_ro_dir(self) -> Path - Return isolated directory holding metaclaw-probe-ro key and metadata.
  - has_gcloud_probe_credentials(self) -> bool - Return True if isolated read-only GCP service-account key is provisioned.
  - load_allowlist(self) -> Dict[str, Any] - Load and hot-reload config/probe/allowlist.json whenever its mtime changes.
  - collapse_command_continuations(cls, raw_cmd: str) -> str - Join physical trailing-backslash continuation lines inside a single command string.
  - extract_probe_envelope_lines(cls, raw_block: str) -> List[str] - Isolate lines inside [PROBE]...[/PROBE] and strip block or single-line [READ] specs.
  - join_probe_block_lines(cls, raw_block: str) -> List[str] - Join quote-aware and trailing-backslash continuations on isolated [PROBE] entries.
  - resolve_allowlisted_binary_dirs(self, tmp_dir: Optional[Path] = None) -> Tuple[List[str], Tuple[str, ...]] - Resolve allowlisted binaries via startup PATH; return (env_dirs, sbpl_read_dirs).
  - has_unquoted_shell_syntax(raw_cmd: str) -> bool - Return True if raw_cmd contains unquoted pipes, redirects, chaining, or subshells.
  - classify_command(self, raw_cmd: str, base_cwd: Optional[Path] = None) -> Dict[str, Any] - Classify a single diagnostic command into AUTO_SAFE, APPROVAL_REQUIRED, or CATASTROPHIC_RISK.
  - parse_probe_block(self, raw_block: str) -> Dict[str, Any] - Parse a [PROBE] block fail-closed into hypotheses, validated cwd, and <= 24 steps.
  - can_apply_seatbelt(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN) -> bool - Return True if sandbox-exec exists and XNU allows sandbox_apply in this process.
  - is_inherited_seatbelt_jail(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN) -> bool - Return True when sandbox_bin exists and XNU already jailed the parent process.
  - build_seatbelt_profile(cls, allowed_tmp_dir: Path, home_dir: Optional[Path] = None, include_net_deny: bool = True, allow_localhost_net: bool = False, allow_docker_socket: bool = False, extra_deny_read_paths: Tuple[str, ...] = (), include_signal_deny: bool = False, extra_allow_read_paths: Tuple[str, ...] = ()) -> str - Build macOS Seatbelt SBPL profile scoped to the step's capability profile.
  - sanitize_and_cap_output(cls, raw_output: str) -> Tuple[str, bool] - Redact exposed secrets/tokens and cap combined command output to 24 KB.
  - format_probe_reply(self, cwd_rel: str, sandbox_mode: str, results: List[Dict[str, Any]], gear_tag: str = '[HIGH]', probe_round: Optional[int] = None, max_rounds: int = DEFAULT_MAX_ROUNDS) -> str - Render structured Markdown reply + Track B directive ready for composer staging.
  - execute_probe(self, raw_block: str, allow_non_allowlist: bool = False, allow_catastrophic: bool = False, approved_commands: Optional[Dict[int, str]] = None, human_responses: Optional[Dict[int, str]] = None, use_sandbox: bool = True, timeout_sec: float = DEFAULT_TIMEOUT_SEC, gear_tag: str = '[HIGH]', probe_round: Optional[int] = None, max_rounds: int = DEFAULT_MAX_ROUNDS) -> Dict[str, Any] - Validate and execute a [PROBE] block, fast-failing non-allowlisted binaries in <5ms.

### tasks/lib/python/mxy/tasks/ProbeSeatbeltExecutor.py (737 lines, 31,773 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProbeSeatbeltExecutor.py))

- Summary: macOS XNU Seatbelt capability inspector, SBPL builder, & jailed probe step executor.
- WMC Imports: mxy.tasks.OsPlatformAdapter (OsPlatformAdapter), mxy.tasks.ProjectBundler (ProjectBundler)
- Class ProbeSeatbeltExecutor - Builds Seatbelt SBPL profiles, stages clean probe envs, and runs jailed commands.
  - collect_allowlisted_binary_names(spec: Dict[str, Any]) -> List[str] - Collect unique allowlisted binary basenames from the active allowlist spec.
  - resolve_allowlisted_binary_dirs(cls, spec: Dict[str, Any], startup_path: str, tmp_dir: Optional[Path] = None) -> Tuple[List[str], Tuple[str, ...]] - Resolve allowlisted binaries via startup PATH; return (env_dirs, sbpl_read_dirs).
  - can_apply_seatbelt(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None) -> bool - Return True if sandbox-exec exists and XNU allows sandbox_apply in this process.
  - is_inherited_seatbelt_jail(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None) -> bool - Return True when sandbox_bin exists and XNU already jailed the parent process.
  - supports_seatbelt_net_clause(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None) -> bool - Probe once per (pid, sandbox_bin) whether sandbox-exec accepts remote ip filters.
  - supports_seatbelt_signal_clause(cls, sandbox_bin: Path = DEFAULT_SANDBOX_BIN, cache_owner: Any = None) -> bool - Probe once per (pid, sandbox_bin) whether '(deny signal (target others))' works.
  - build_seatbelt_profile(cls, allowed_tmp_dir: Path, home_dir: Optional[Path] = None, include_net_deny: bool = True, allow_localhost_net: bool = False, allow_docker_socket: bool = False, extra_deny_read_paths: Tuple[str, ...] = (), include_signal_deny: bool = False, extra_allow_read_paths: Tuple[str, ...] = (), sensitive_fragments: Optional[Sequence[str]] = None) -> str - Build macOS Seatbelt SBPL profile scoped to the step's capability profile.
  - build_sanitized_env(cls, tmp_dir: Path, default_spec: Dict[str, Any], seatbelt_active: bool = False, extra_path_dirs: Optional[Sequence[str]] = None, startup_path: Optional[str] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> Dict[str, str] - Construct minimal secret-free environment dictionary for probe child processes.
  - stage_gcloud_ro_env(ro_src: Path, tmp_dir: Path, env: Dict[str, str]) -> None - Stage isolated metaclaw-probe-ro SA key inside tmp_dir for a gcloud step.
  - sanitize_and_cap_output(cls, raw_output: str) -> Tuple[str, bool] - Redact exposed secrets/tokens and cap combined command output to 24 KB.
  - prepare_exec_argv(cls, clean_cmd: str, uses_shell: bool, env: Dict[str, str], tailscale_app_bin: Path = MACOS_TAILSCALE_APP_BIN, os_adapter: Optional[OsPlatformAdapter] = None, cwd: Optional[Path] = None) -> List[str] - Build final child argv resolving Python, Tailscale, and PATH binaries.
  - execute_cmd_step(cls, runner: Any, idx: int, effective_cmd: str, recheck: Dict[str, Any], resolved_cwd: Path, sandbox_active: bool, inherited_seatbelt: bool, extra_deny: Tuple[str, ...], timeout_sec: float, sandbox_mode: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Execute one classified probe command inside temporary OS jail and return result.

### tasks/lib/python/mxy/tasks/ProcessWatchSupervisor.py (388 lines, 14,736 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProcessWatchSupervisor.py))

- Summary: Idle-safe child-process watchdog supervisor for zero-edit bridge reload.
- WMC Imports: mxy.core (workspace)
- Class ProcessWatchSupervisor - Supervises a bridge child process and respawns on idle .py changes.
  - __init__(self, cmd: Sequence[str], watch_paths: Iterable[Path], cwd: Optional[Path] = None, log_path: Optional[Path] = None, state_path: Optional[Path] = None, poll_sec: float = DaemonCodeWatchdog.DEFAULT_POLL_SEC, debounce_sec: float = DaemonCodeWatchdog.DEFAULT_DEBOUNCE_SEC, burst_quiet_sec: Optional[float] = None, min_respawn_interval_sec: Optional[float] = None, term_timeout_sec: float = DEFAULT_TERM_TIMEOUT_SEC, popen_fn: Optional[Callable[..., Any]] = None, list_procs_fn: Optional[Callable[[], List[ProcRow]]] = None, watchdog_factory: Optional[Callable[..., DaemonCodeWatchdog]] = None, clock_fn: Callable[[], float] = time.time, mono_clock_fn: Callable[[], float] = time.monotonic, sleep_fn: Callable[[float], None] = time.sleep) -> None - Configure supervised command, watched Python paths, and OS seams.
  - forAudioxBridge(cls, projects_root: Path, python_exe: Optional[Path] = None, project: str = 'hcip', port: int = 8765, audio_root: Optional[Path] = None, log_path: Optional[Path] = None, **kwargs: Any) -> 'ProcessWatchSupervisor' - Build a supervisor targeting audio/bin/prep_interview_audio.py.
  - isChildIdle(self) -> bool - Return True when zero descendant ffmpeg or ffprobe jobs are active.
  - terminateChild(self) -> None - Send SIGTERM to supervised child and escalate to SIGKILL on timeout.
  - triggerReload(self) -> None - Mark reload latch and terminate current child for clean respawn.
  - stop(self) -> None - Request permanent supervisor shutdown and terminate active child.
  - reloadCount(self) -> int - Return number of code-mtime reloads triggered during this session.
  - statePath(self) -> Optional[Path] - Return resolved child reload watermark sidecar path, if enabled.
  - persistChildState(self, child_pid: Optional[int], baseline_mtime_ns: int = 0) -> Optional[Dict[str, Any]] - Atomically persist active child PID and reload watermark metadata.
  - installSignalHandlers(self) -> None - Forward SIGTERM and SIGINT on main thread into graceful stop().
  - run(self, max_spawns: Optional[int] = None) -> int - Supervise child lifecycle, coalescing bursts and persisting state.

### tasks/lib/python/mxy/tasks/ProjectBundler.py (523 lines, 19,105 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProjectBundler.py))

- Summary: Packs a MetaClaw project's docs, manifests/Makefile, ext, bin, lib, tests, and curated data.
- WMC Imports: mxy.tasks.InterfaceGenerator (InterfaceGenerator)
- Class ProjectBundler - Builds <proj>/<proj>_bundle.txt, <proj>_bundle_all.txt, and curated <proj>_data.txt.
  - __init__(self, projects_root: Path) -> None - Anchor bundler at PROJECTS_ROOT.
  - collect_project_data_files(self, project_name: str) -> List[Path] - Collect curated, non-superseded text/JSON files inside <project>/data/.
  - redact_bundle_secrets(cls, content: str, rel_label: str) -> str - Redact exposed GMAIL_APP_PASSWORD values before emitting upload bundles.
  - collect_project_files(self, project_name: str, include_tests: bool = False) -> List[Path] - Collect deterministic ordered list of source, manifest, ext, doc, and optional test files.
  - bundle_project(self, project_name: str, include_tests: bool = False, copy_to_downloads: bool = False, downloads_dir: Optional[Path] = None, output_filename: Optional[str] = None, refresh_interface: bool = True) -> Path - Write <project>/<project>_bundle.txt (or _bundle_all.txt) and prune legacy data/ copies.
  - bundle_project_data(self, project_name: str, copy_to_downloads: bool = False, downloads_dir: Optional[Path] = None, output_filename: Optional[str] = None) -> Optional[Path] - Write curated <project>/<project>_data.txt if active data files exist, else None.
  - bundle_project_pair(self, project_name: str, copy_to_downloads: bool = False, downloads_dir: Optional[Path] = None) -> Tuple[Path, Path] - Regenerate INTERFACE.md once and emit (<proj>_bundle.txt, <proj>_bundle_all.txt).

### tasks/lib/python/mxy/tasks/ProjectLocalCapResolver.py (621 lines, 26,994 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProjectLocalCapResolver.py))

- Summary: Discovers project-local OO caps, caller assertions, and import shadowing.
- Class ProjectLocalCapResolver - Resolves stricter project-local AST ceilings and preflight advisories.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths and ProjectSubpackageCapScanner for cap scans.
  - clearCache(cls) -> None - Clear cached per-project cap discovery entries.
  - resolveProjectCaps(self, project_name: str) -> Dict[str, Optional[int]] - Discover stricter project-local class, file, method, subpackage, and JS caps.
  - resolveFileBounds(self, norm_rel: str, oo_tier: str, is_prod: bool, default_line_cap: Optional[int], default_method_cap: Optional[int]) -> Dict[str, Optional[int]] - Combine global OO bounds with stricter project-local ceilings.
  - inspectSubpackageCounts(self, norm_rels: Sequence[str]) -> Dict[str, Any] - Delegate live Python subpackage module-count audits to ProjectSubpackageCapScanner.
  - formatHeadroomTag(norm_rel: str, lines: int, oo_tier: str, line_ceiling: Optional[int], default_max_lines: int = OoGranularityVerifier.DEFAULT_MAX_CLASS_LINES) -> Optional[str] - Format [OO-HEADROOM] using stricter project-local ceiling when active.
  - findShadowingImports(cls, norm_rel: str, source_text: str) -> List[str] - Flag 'import mxy.pkg.Class as mod' statements that shadow PackageExports.
  - extractCallerPreviews(self, file_entries: Sequence[Mapping[str, Any]], reverse_caller_tests: Sequence[str], tokens: Set[str]) -> Tuple[List[str], List[str]] - Return (reverse_caller_snippets, <=6 matching assertion previews).
  - formatCallerAdvisory(cls, reverse_caller_tests: Sequence[str], assertion_previews: Sequence[str] = ()) -> str - Format Reverse-Caller Test Advisory with <=6 assertion preview lines.
  - extractPublicSignatures(cls, norm_rel: str, source_text: str) -> Dict[str, str] - Extract public class, method, and function signatures from code.
  - collectPriorBatchDeltas(self, sprint_id: str = '', batch_id: str = '', prior_batch_files: Optional[Sequence[str]] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> List[Dict[str, Any]] - Collect public AST signature deltas from prior completed batches.
  - formatPriorBatchDeltas(cls, deltas: Sequence[Mapping[str, Any]]) -> str - Render zero-backtick Prior-Batch Signature Deltas Markdown block.
  - inspectCollaborators(self, target_files: Sequence[str], batch_prompt: str = '', active_kv_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Delegate unhydrated collaborator AST cards and import-cycle checks.
  - formatCollaboratorCards(cls, cards: Sequence[Mapping[str, Any]], cycle_warnings: Sequence[Mapping[str, Any]] = ()) -> str - Delegate zero-backtick collaborator AST card and cycle Markdown formatting.

### tasks/lib/python/mxy/tasks/ProjectSemverBumper.py (476 lines, 20,508 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProjectSemverBumper.py))

- Summary: Per-project semantic version parity checker and programmatic patch bumper.
- WMC Imports: mxy.core (workspace)
- Class ProjectSemverBumper - Checks and bumps independent intra-project SemVer targets safely.
  - __init__(self, paths_or_root: WorkspacePaths | Path | str) -> None - Bind WorkspacePaths or PROJECTS_ROOT for zero-CWD version operations.
  - incrementSemver(cls, version: str, part: str = 'patch') -> str - Increment a valid X.Y.Z SemVer string by patch or minor.
  - resolveProjectTargets(self, project: str) -> List[Dict[str, str]] - Return deduplicated intra-project version targets strictly under proj/.
  - selectHighestSemver(cls, versions: Iterable[Optional[str]]) -> Optional[str] - Return highest parsed X.Y.Z SemVer string from versions, or None.
  - readProjectVersions(self, project: str) -> Dict[str, Optional[str]] - Read current version values across project's intra-project targets.
  - checkProjectParity(self, project: str, expected_version: Optional[str] = None) -> Dict[str, Any] - Verify intra-project version parity for one project independently.
  - checkWorkspaceParity(self, projects: Optional[Sequence[str]] = None, include_optional_mv3: bool = False, expected_version: Optional[str] = None) -> Dict[str, Any] - Verify intra-project parity across selected projects independently.
  - bumpProject(self, project: str, new_version: Optional[str] = None, bump_part: Optional[str] = None) -> Dict[str, Any] - Atomically bump one project's intra-project targets without peers.
  - isSubstantivePath(cls, rel_path: str) -> Optional[str] - Return project slug if rel_path is a substantive code/CLI/web/manifest write.
  - classifyBumpableProjects(self, rel_paths: Sequence[str]) -> List[str] - Return sorted formal project slugs with substantive writes and targets.
  - autoBumpSprintProjects(self, sprint_id: str, ledger: Optional[Mapping[str, Any]] = None, attr_ledger: Optional[FileAttributionLedger] = None, rel_paths: Optional[Sequence[str]] = None) -> Dict[str, Any] - Auto-bump patch SemVer for impl sprint projects prior to git sealing.
  - bumpVendorSyncedProjects(self, changed_rels: Sequence[str], attr_ledger: Optional[FileAttributionLedger] = None) -> Dict[str, Any] - Auto-bump patch SemVer for MV3 extensions with changed vendor digests.

### tasks/lib/python/mxy/tasks/ProjectSubpackageCapScanner.py (329 lines, 14,330 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProjectSubpackageCapScanner.py))

- Summary: Scans project.json and Python/JS audit suites for local AST and subpackage caps.
- Class ProjectSubpackageCapScanner - Discovers project-local AST/JS caps and audits live subpackage file counts.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths for manifest, audit suite, and subpackage scans.
  - clearCache(cls) -> None - Clear cached per-project cap discovery snapshots.
  - resolveProjectCaps(self, project_name: str) -> Dict[str, Optional[int]] - Discover stricter project-local class, file, method, subpackage, and JS caps.
  - inspectSubpackageCounts(self, norm_rels: Sequence[str], proj_caps_by_proj: Optional[Mapping[str, Mapping[str, Optional[int]]]] = None) -> Dict[str, Any] - Audit live and projected Python subpackage module counts against local caps.

### tasks/lib/python/mxy/tasks/ProjectTestShardRunner.py (590 lines, 28,998 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestProjectTestShardRunner.py))

- Summary: Multi-core intra-project LPT/class-sharded Python unittest and Node --test runner.
- WMC Imports: mxy.tasks, mxy.tasks.TestLineFormatter (TestLineFormatter), mxy.tasks.StreamTestResult (StreamTestResult)
- Class ProjectTestShardRunner - Partitions Python suites via LPT byte/class sharding, filters targets, & bounds Node concurrency.
  - compute_worker_budget(cls, task_count: int, max_workers: Optional[int] = None, environ: Optional[Mapping[str, str]] = None) -> int - Compute 5-to-10 worker count via TestClassScheduler honoring explicit overrides.
  - configure_suite_env(cls, base_env: Mapping[str, str], project_count: int = 1) -> Dict[str, str] - Copy base_env and assign bounded 5-to-10 WMC_TEST_WORKERS budget when unset.
  - discover_python_test_files(cls, proj: str, proj_root: Path) -> List[Path] - Return deterministically sorted Test*.py paths under <proj>/tests/python/mxy/<proj>.
  - expand_python_test_targets(cls, test_files: Sequence[Union[Path, str]], split_threshold_bytes: int = LARGE_PY_TEST_FILE_BYTES) -> List[Tuple[Union[Path, str], int]] - Expand Test*.py files into atomic TestFile.py::ClassName targets with weights.
  - partition_python_shards(cls, test_files: Sequence[Union[Path, str]], max_shards: Optional[int] = None, min_shard_files: int = DEFAULT_PY_SHARD_MIN_FILES, environ: Optional[Mapping[str, str]] = None, split_threshold_bytes: int = LARGE_PY_TEST_FILE_BYTES, projects_root: Optional[Path] = None, timings_us: Optional[Mapping[str, int]] = None, min_shard_work_us: Optional[int] = None) -> List[List[Union[Path, str]]] - Pack atomic Python TestClass targets into warm LPT duration-balanced shards.
  - build_pythonpath_env(cls, proj: str, proj_root: Path, projects_root: Path, base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str] - Build env with active project, tests/python, and sibling PYTHONPATH.
  - multiplex_commands(cls, specs: Sequence[Tuple[List[str], Path, Optional[Dict[str, str]]]], log_parts: Optional[List[str]] = None, emit_live: bool = True, meta_prefix: Optional[str] = None, live_stream: Optional[Any] = None, sort_classes: bool = False) -> Tuple[List[int], List[Dict[str, Any]]] - Multiplex concurrent subprocess pipes with optional alphabetical class sorting.
  - stream_and_capture(cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None, emit_live: bool = True) -> Tuple[int, str] - Run cmd via newline-bounded pipe multiplexing and return (exit_code, output).
  - run_python_suite(cls, proj: str, proj_root: Path, projects_root: Path, quiet: bool, log_parts: List[str], emit_live: bool = True, max_shards: Optional[int] = None, min_shard_files: int = DEFAULT_PY_SHARD_MIN_FILES, base_env: Optional[Mapping[str, str]] = None, only_test_files: Optional[Sequence[Union[str, Path]]] = None, verbose: Optional[bool] = None, keyword: Optional[str] = None, sort_classes: bool = False) -> bool - Run project Python suite across atomic TestClass LPT shards.
  - run_project_suite(cls, proj: str, proj_root: Path, projects_root: Path, quiet: bool, log_parts: List[str], emit_live: bool = True, base_env: Optional[Mapping[str, str]] = None, only_test_files: Optional[Sequence[Union[str, Path]]] = None, emit_empty_summary: bool = False, live_stream: Optional[Any] = None, verbose: Optional[bool] = None, keyword: Optional[str] = None, sort_classes: bool = False) -> Dict[str, Any] - Run project Python and JS suites with warm LPT shards and timing cache.
  - run_js_suite(cls, proj: str, proj_root: Path, log_parts: List[str], emit_live: bool = True, max_concurrency: Optional[int] = None, base_env: Optional[Mapping[str, str]] = None, only_test_files: Optional[Sequence[Union[str, Path]]] = None, verbose: Optional[bool] = None, keyword: Optional[str] = None, sort_classes: bool = False) -> bool - Run project Node.js test suite across parallel LPT shards with cached timings.
  - run_py_shard_worker_cli(cls, argv: Optional[Sequence[str]] = None) -> int - Execute a Python shard worker subprocess via StreamTestResult.

### tasks/lib/python/mxy/tasks/QuarantineBatchLedger.py (493 lines, 20,151 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestQuarantineBatchLedger.py))

- Summary: Turn-scoped quarantine batch IDs, manifest lifecycle, and pending lookups.
- Class QuarantineBatchLedger - Manages turn-scoped quarantine_id minting, lifecycle state, and lookups.
  - utcNowIso(cls) -> str - Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ.
  - computeCaptureHash(cls, raw_text: str) -> str - Return 64-hex SHA-256 digest of LF-normalized UTF-8 capture text.
  - extractChatId(cls, raw_scope_or_id: Any = None) -> str - Extract lowercase Gemini chat_id from URL, /app/ scope, or bare ID.
  - normalizeTurnIndex(cls, raw_turn: Any = None) -> int - Normalize an optional turn index into a non-negative integer.
  - mintBatchId(cls, scope_id: Optional[str] = None, tab_id: Optional[Any] = None, turn_index: Optional[Any] = None, raw_text: str = '', capture_hash: Optional[str] = None) -> str - Mint deterministic turn-scoped ID like gemx_{tab}_t{turn}_{sha6}.
  - buildManifestMeta(cls, *, raw_text: str = '', staged_summary: Sequence[Tuple[str, bool]] = (), scope_id: Optional[str] = None, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, turn_index: Optional[Any] = None, quarantine_id: Optional[str] = None, status: str = STATUS_PENDING, prior_manifest: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Build turn-scoped lifecycle metadata fields for manifest.json.
  - recordBatchHistory(cls, paths: WorkspacePaths, manifest: Mapping[str, Any]) -> Optional[Path] - Persist batch lifecycle snapshot under .quarantine.prev/.batches/.
  - supersedeActiveManifest(cls, paths: WorkspacePaths, q_dir: Path, superseded_by: str) -> Optional[Dict[str, Any]] - Mark an existing pending manifest in q_dir superseded before rotation.
  - markManifestPromoted(cls, paths: WorkspacePaths, q_dir: Path, promoted_files: Sequence[str] = ()) -> Optional[Dict[str, Any]] - Atomically mark active manifest status=promoted and archive record.
  - loadBatchRecord(cls, paths: WorkspacePaths, quarantine_id: str) -> Optional[Dict[str, Any]] - Load lifecycle metadata for quarantine_id from active shards or history.
  - findPendingBatch(cls, paths: WorkspacePaths, *, scope_id: Optional[str] = None, quarantine_id: Optional[str] = None, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Optional[Dict[str, Any]] - Locate an active status=pending quarantine batch matching caller scope.
  - validateMergeTarget(cls, paths: WorkspacePaths, *, quarantine_id: Optional[str] = None, scope_id: Optional[str] = None, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Validate explicit or inferred merge target, rejecting stale batch IDs.

### tasks/lib/python/mxy/tasks/QuarantineManager.py (1091 lines, 49,562 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestQuarantineManager.py) | Frozen Monolith: 0 net growth (ratchet <= 1225L))

- Summary: Unpacks failed Mode B captures into tasks/data/.quarantine/ for repair, overlay, & promotion.
- WMC Imports: mxy.tasks.CaptureParser (CaptureParser), mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.LedgerApplier (LedgerApplier), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.QuarantineShardInspector (QuarantineShardInspector)
- Class QuarantineManager - Materializes failed captures as workspace-mirrored files and promotes repaired trees.
  - __init__(self, paths: WorkspacePaths, validator: Optional[CodeValidator] = None, applier: Optional[LedgerApplier] = None, scope_id: Optional[str] = None) -> None - Bind workspace paths, validator, ledger applier, and optional shard scope_id.
  - paths(self) -> WorkspacePaths - Resolve active WorkspacePaths shard using explicit scope_id or LATEST fallback.
  - is_editor_temp_file(filename: str) -> bool - Return True if filename is an Emacs/Vim/macOS backup, swap, or lock artifact.
  - save_quarantine(self, raw_text: str, parse_result: Dict[str, Any], source_label: str = 'capture', extra_error: Optional[str] = None, *, chat_id: Optional[str] = None, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, turn_index: Optional[Any] = None, quarantine_id: Optional[str] = None) -> Dict[str, Any] - Materialize a failed capture block into tasks/data/.quarantine/.
  - overlay_quarantine_files(self, raw_text: str, parse_result: Optional[Dict[str, Any]] = None, source_label: str = 'sprint-repair') -> Dict[str, Any] - Overlay partial syntax-repair [FILE] or [PATCH] blocks onto .quarantine/ and re-validate.
  - inspect_and_validate_quarantine(self) -> Dict[str, Any] - Re-validate every file, patch block, and channel in tasks/data/.quarantine/.
  - apply_quarantine(self, targets: Dict[str, Path], state: Dict[str, Any], source_label: Optional[str] = None) -> Tuple[bool, Dict[str, Any]] - Validate all quarantined files/patches/channels and promote them if 100% clean.

### tasks/lib/python/mxy/tasks/QuarantineShardInspector.py (744 lines, 34,603 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestQuarantineShardInspector.py))

- Summary: Validator, raw-capture syncer, manifest writer, & ERRORS.txt renderer for quarantine shards.
- WMC Imports: mxy.tasks.CaptureParser (CaptureParser), mxy.tasks.PatchFormatRegistry (PatchFormatRegistry), mxy.tasks.WorkspacePaths (WorkspacePaths), mxy.tasks.MemDirectiveApplier (MemDirectiveApplier)
- Class QuarantineShardInspector - Inspects, syncs, and validates unpacked Mode B quarantine shards on disk.
  - resolve_jump_path(cls, paths: WorkspacePaths, err: Dict[str, Any]) -> str - Return PROJECTS_ROOT-relative jump path into tasks/data/.quarantine/ for ERRORS.txt.
  - render_errors_report(cls, paths: WorkspacePaths, source_label: str, errors: Sequence[Dict[str, Any]], staged_files: Sequence[Tuple[str, bool]]) -> str - Render Emacs compilation-mode friendly ERRORS.txt report.
  - write_manifest_file(cls, mgr: Any, q_dir: Path, source_label: str, staged_summary: Sequence[Tuple[str, bool]], block_counts: Mapping[str, int], errors: Sequence[Dict[str, Any]], patch_origins: Optional[Sequence[str]] = None, prior_manifest: Optional[Dict[str, Any]] = None, rotated_prev_rel: Optional[str] = None, min_mtime: Optional[float] = None, batch_meta: Optional[Mapping[str, Any]] = None) -> None - Write manifest.json atomically and update LATEST quarantine shard pointer.
  - should_reparse_raw_capture(cls, mgr: Any, q_dir: Path, manifest_p: Path) -> bool - Return True if raw_capture.txt was edited after manifest.json or unpacked files.
  - sync_unpacked_from_raw_capture(cls, mgr: Any, parser: CaptureParser) -> Tuple[List[Dict[str, Any]], float, List[str]] - Re-parse raw_capture.txt in place without rotating .quarantine to .quarantine.prev.
  - inspect_and_validate(cls, mgr: Any) -> Dict[str, Any] - Re-validate every file, patch block, and channel in active quarantine shard.

### tasks/lib/python/mxy/tasks/ReadCollaboratorTrailer.py (394 lines, 16,179 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestReadCollaboratorTrailer.py))

- Summary: Local-import and 1:1 TestClass trailer and <=20 KB test auto-includer.
- Class ReadCollaboratorTrailer - Renders 3-line /read-files collaborator trailers and <=20 KB test includes.
  - clear_cache(cls) -> None - Clear cached mtime-keyed local and top-level import entries.
  - count_file_lines(file_path: Path) -> int - Count LF-normalized lines in file_path, returning 0 on missing/empty.
  - derive_test_mirror_rel(cls, rel_path: str) -> Optional[str] - Derive 1:1 s/lib/tests/ TestClass path for an owned lib/ module, or None.
  - extract_local_imports(cls, paths: WorkspacePaths, rel_path: str, target_path: Path) -> List[Tuple[str, int]] - Extract mtime-cached deduplicated local imports as (rel_path, lines).
  - extract_top_level_py_imports(cls, paths: WorkspacePaths, target_path: Path) -> List[Tuple[str, int]] - Extract mtime-cached module top-level Python imports skipping TYPE_CHECKING.
  - resolve_auto_test_includes(cls, paths: WorkspacePaths, parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]], max_test_bytes: int = MAX_AUTO_TEST_BYTES) -> List[Tuple[str, Path]] - Resolve existing <=20 KB 1:1 TestClass files for read lib/ modules.
  - render_trailer(cls, paths: WorkspacePaths, parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]], auto_included_tests: Sequence[str] = ()) -> str - Render a 3-line local-import and 1:1 TestClass path/line-count trailer.
  - augment_read_results(cls, paths: WorkspacePaths, parsed_specs: Sequence[Tuple[str, Path, Optional[str], str]], file_entries: List[Dict[str, Any]], reply_sections: List[str], total_bytes: int, max_single: int, max_batch: int, is_text_file_fn: Optional[Callable[[Path], bool]], read_spec_fn: Callable[..., Tuple[Optional[Dict[str, Any]], str, int, bool, bool, Optional[Tuple[int, Dict[str, Any]]]]], max_test_bytes: int = MAX_AUTO_TEST_BYTES) -> Tuple[List[str], str, int] - Auto-include <=20 KB 1:1 TestClass files and append the 3-line trailer.

### tasks/lib/python/mxy/tasks/ReadShorthandResolver.py (366 lines, 15,096 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestReadShorthandResolver.py))

- Summary: Expands @transcript and @sprint Mode B [READ] shorthands inside PROJECTS_ROOT.
- Class ReadShorthandResolver - Resolves @transcript:<id|alias|latest> and @sprint:<id> read shorthands.
  - is_shorthand(cls, raw_spec: str) -> bool - Return True when raw_spec starts with @transcript: or @sprint:.
  - parse_shorthand(cls, raw_spec: str) -> Tuple[Optional[Tuple[str, str, Optional[str]]], Optional[str]] - Parse @transcript/@sprint shorthand into (kind, selector, slice_spec).
  - resolve_alias(cls, paths: WorkspacePaths, selector: str, alias_store: Any = None) -> str - Resolve symbolic chat alias via chat_aliases.json or return selector.
  - resolve_transcript(cls, paths: WorkspacePaths, selector: str, alias_store: Any = None, archive_svc: Any = None) -> Tuple[Optional[str], Optional[str]] - Resolve @transcript:<chat_id|alias|latest> to a workspace-relative path.
  - resolve_sprint(cls, paths: WorkspacePaths, sprint_id: str) -> Tuple[Optional[str], Optional[str]] - Resolve @sprint:<sprint_id|active|latest> to a workspace-relative path.
  - expand_shorthand(cls, paths: WorkspacePaths, raw_spec: str, alias_store: Any = None, archive_svc: Any = None) -> Tuple[Optional[str], Optional[str]] - Expand @transcript or @sprint spec while preserving optional #slice.
  - expand_raw_text(cls, paths: WorkspacePaths, raw_text: str, alias_store: Any = None, archive_svc: Any = None) -> Tuple[Optional[str], Optional[str]] - Expand @transcript and @sprint lines inside raw [READ] directive text.

### tasks/lib/python/mxy/tasks/ReadSliceExtractor.py (332 lines, 18,979 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestReadSliceExtractor.py))

- Summary: Line-range, #Symbol, and Markdown #Section slice extractor for /read-files.
- Class ReadSliceExtractor - Parses [READ] slice specs and extracts full, line-range, symbol, or section slices.
  - parseLineRangeSpec(cls, raw_spec: str) -> Tuple[Optional[Tuple[int, int, str]], Optional[str]] - Parse L{start}-L{end} or L{start}-{end} into (start, end, canonical).
  - splitReadSpec(cls, raw_spec: str) -> Tuple[str, Optional[str], Optional[str]] - Split a [READ] entry into (rel_path, canonical_slice_spec, error).
  - supportsReadSlice(cls, target_path: Path, sym_part: str, registry: Optional[PatchFormatRegistry] = None) -> bool - Return True when target_path supports sym_part as #Lx-Ly or slice.
  - fenceForContent(text: str, min_ticks: int = 4) -> str - Return a backtick fence strictly longer than any run inside text.
  - buildMissingFileEntry(norm_rel: str, target_p: Path, symbol_spec: Optional[str], req_spec: str) -> Tuple[Dict[str, Any], str] - Build structured metadata and reply line for a missing file.
  - buildFullFileEntry(cls, norm_rel: str, target_p: Path, req_spec: str, safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch_bytes: int) -> Tuple[Optional[Dict[str, Any]], str, int, Optional[Tuple[int, Dict[str, Any]]]] - Build full-file read result and fenced Markdown section.
  - extractSymbolEntry(cls, norm_rel: str, target_p: Path, symbol_spec: str, req_spec: str, safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch_bytes: int) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]] - Extract a single #Symbol slice entry and formatted Markdown section.
  - extractRegistrySliceEntry(cls, norm_rel: str, target_p: Path, symbol_spec: str, req_spec: str, safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch: int) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]] - Extract a registered slice such as a Markdown section or #preamble.
  - extractLineRangeEntry(cls, norm_rel: str, target_p: Path, start_ln: int, end_ln: int, canon_range: str, req_spec: str, safe_content: str, full_sha12: str, mtime: float, total_bytes: int, max_batch: int) -> Tuple[Optional[Dict[str, Any]], str, int, bool, Optional[Tuple[int, Dict[str, Any]]]] - Extract a 1-based inclusive #Lx-Ly line-range slice.
  - readSingleParsedSpec(cls, norm_rel: str, target_p: Path, symbol_spec: Optional[str], req_spec: str, total_bytes: int, max_single: int, max_batch: int, is_text_file_fn: Optional[Callable[[Path], bool]], paths: Optional[WorkspacePaths] = None) -> Tuple[Optional[Dict[str, Any]], str, int, bool, bool, Optional[Tuple[int, Dict[str, Any]]]] - Read one validated file or #Symbol/#Section/#Lx-Ly spec.

### tasks/lib/python/mxy/tasks/ReloadTestGate.py (191 lines, 7,094 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestReloadTestGate.py))

- Summary: Green-test hot-reload gate inspecting latest todo and common test runs.
- Class ReloadTestGate - Checks latest todo and common unit-test ledgers before daemon reload.
  - __init__(self, projects_root: Path | str, watched_projects: Sequence[str] = DEFAULT_WATCHED_PROJECTS) -> None - Bind workspace root and watched project slugs for reload gating.
  - discoverRunFiles(self) -> List[Path] - Return existing root and sharded last_test_run.json ledger paths.
  - stateSignature(self) -> Tuple[Tuple[str, int, int], ...] - Return deterministic (path, mtime_ns, size) signature of run files.
  - evaluate(self) -> Dict[str, Any] - Inspect latest runs per watched project and return gate verdict.
  - check(self) -> Tuple[bool, str] - Return (ok, reason) tuple suitable for DaemonCodeWatchdog gating.

### tasks/lib/python/mxy/tasks/RfqCaptureNormalizer.py (261 lines, 11,102 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestRfqCaptureNormalizer.py))

- Summary: Normalizer and validator for canonical [RFQ] / [RFQ:<project>] and legacy [JSON] blocks.
- Class RfqCaptureNormalizer - Validates [RFQ] / [RFQ:<project>] tag parity, stamps project_slug, and syncs blocks['RFQ'].
  - is_valid_project_slug(cls, raw_slug: str) -> bool - Return True if raw_slug is a safe non-empty project identifier.
  - strip_tag_decorations(cls, raw_line: str, validator: Any) -> str - Strip outer Markdown list/heading/bold/backtick wrappers matching CaptureParser.
  - match_rfq_or_json_tag(cls, cleaned_line: str) -> Optional[Tuple[str, str, Optional[str]]] - Classify cleaned_line as ('OPEN'|'CLOSE', 'RFQ'|'JSON', optional_slug) or None.
  - scan_top_level_envelopes(cls, clean_lines: Sequence[str], parser: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]] - Scan outer-fence-stripped lines for top-level [RFQ] and [JSON] block envelopes.
  - reconcile_parse_result(cls, raw_text: str, parse_res: Dict[str, Any], parser: Any) -> Dict[str, Any] - Reconcile [RFQ] / [RFQ:<project>] blocks and mirror blocks['RFQ'] == blocks['JSON'].

### tasks/lib/python/mxy/tasks/RuntimeVersionInspector.py (125 lines, 5,291 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestRuntimeVersionInspector.py))

- Summary: Reads on-disk HodoBridgeHandler, todo, and GemX manifest versions.
- Class RuntimeVersionInspector - Inspects live on-disk bridge, todo, and GemX versions for GET /status.
  - __init__(self, projects_root: Path) -> None - Bind resolved workspace projects_root directory.
  - extract_bridge_version_from_source(cls, source_text: str) -> Optional[str] - Extract the effective HodoBridgeHandler.BRIDGE_VERSION string from Python source.
  - read_disk_bridge_version(self) -> Optional[str] - Read the current on-disk BRIDGE_VERSION from HodoBridgeHandler.py.
  - read_disk_project_version(self, project: str) -> Optional[str] - Read the current on-disk version string from <project>/project.json.
  - read_disk_gemx_version(self) -> Optional[str] - Read the current on-disk GemX version string from gemx/manifest.json.
  - inspect_versions(self, running_bridge_version: str) -> Dict[str, Optional[str]] - Return running bridge version alongside live todo, bridge, and GemX disk versions.

### tasks/lib/python/mxy/tasks/SeatbeltTestRunner.py (570 lines, 32,634 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSeatbeltTestRunner.py))

- Summary: Kernel-jailed macOS Seatbelt unit-test & static-verifier runner for HodoBridgeHandler.
- WMC Imports: mxy.core (workspace), mxy.tasks.TestLineFormatter (TestLineFormatter), mxy.tasks.ProjectTestShardRunner (ProjectTestShardRunner)
- Class SeatbeltTestRunner - Runs tasks/bin/run_tests.py and fast static verifiers inside a read-only Seatbelt jail.
  - __init__(self, paths: WorkspacePaths, sandbox_bin: Optional[Path] = None, allow_unsandboxed_fallback: Optional[bool] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess]] = None, os_adapter: Optional[OsPlatformAdapter] = None, venv_sync: Optional[Any] = None) -> None - Bind WorkspacePaths, sandbox binary, subprocess seam, and OsPlatformAdapter.
  - resolve_target_projects(self, target_projects: Optional[Sequence[str]] = None, all_projects: bool = False) -> List[str] - Resolve ordered formal testable project names under projects_root.
  - build_test_env(tmp_dir: Path, seatbelt_active: bool = True, extra_pythonpaths: Optional[Sequence[str]] = None, os_adapter: Optional[OsPlatformAdapter] = None) -> Dict[str, str] - Construct clean test environment isolated to tmp_dir for TMPDIR and caches.
  - build_static_check_specs(self, projects_scope: Sequence[str], all_projects: bool = False, env_path: Optional[str] = None, changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False) -> List[Dict[str, Any]] - Build ordered static-verifier specs for touched projects.
  - persist_test_artifacts(self, overall_ok: bool, exit_code: int, ran_projects: Sequence[str], failed_projects: Sequence[str], static_checks: Sequence[Dict[str, Any]], sandbox_mode: str, duration_sec: float, raw_output: str, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, acknowledged: bool = False, project_results: Optional[Dict[str, Dict[str, Any]]] = None, test_scope_mode: str = 'full', test_run_id: Optional[int] = None, ingest_seq: Optional[int] = None) -> Dict[str, Any] - Persist ANSI-stripped last_test_output.txt and last_test_run.json.
  - run_suite(self, target_projects: Optional[Sequence[str]] = None, all_projects: bool = False, run_static_checks: bool = True, use_sandbox: bool = True, verbose: bool = False, persist_logs: bool = True, timeout_sec: float = DEFAULT_SUITE_TIMEOUT_SEC, origin_session_id: Optional[str] = None, origin_tab_id: Optional[Any] = None, origin_chat_scope: Optional[str] = None, changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False, test_run_id: Optional[int] = None, ingest_seq: Optional[int] = None) -> Dict[str, Any] - Run unit tests + optional static checks in active sandbox and emit 80-col banner.

### tasks/lib/python/mxy/tasks/ServerLogParser.py (297 lines, 10,940 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestServerLogParser.py))

- Summary: Transaction-grouped regex search and condensation for ChelaX server logs.
- Class ServerLogParser - Groups a|..Z| request transactions and daemon blocks for regex search.
  - parseBlocks(cls, raw_text: str) -> List[Dict[str, Any]] - Parse cycling a|..Z| request transactions and unprefixed daemon blocks.
  - searchBlocks(cls, raw_text: str, pattern: str, ignore_case: bool = False, limit: Optional[int] = None) -> List[Dict[str, Any]] - Return transaction or daemon blocks whose start, inner, or done lines match.
  - clampLine(cls, line: str, max_cols: int = MAX_COLS) -> str - Clamp a single rendered log line to at most max_cols characters.
  - condenseBlock(cls, block: Mapping[str, Any], compiled_re: Pattern[str], full: bool = False, context_lines: int = DEFAULT_CONTEXT_LINES) -> List[str] - Condense passing middle lines while preserving headers, context, errors, and done.
  - formatMatches(cls, blocks: Sequence[Mapping[str, Any]], pattern: str, ignore_case: bool = False, full: bool = False, max_cols: int = MAX_COLS) -> str - Render matched transaction and daemon blocks within max_cols columns.
  - searchFile(cls, log_path: Path | str, pattern: str, ignore_case: bool = False, full: bool = False, limit: Optional[int] = DEFAULT_MATCH_LIMIT, max_bytes: int = DEFAULT_MAX_SCAN_BYTES) -> Dict[str, Any] - Search a bounded trailing window of log_path for matching blocks.

### tasks/lib/python/mxy/tasks/ServiceDiagnosticReporter.py (491 lines, 19,955 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestServiceDiagnosticReporter.py))

- Summary: Child watermark freshness evaluator and single-screen service diagnostics.
- Class ServiceDiagnosticReporter - Evaluates supervised child freshness and runs unified diagnostics.
  - __init__(self, projects_root: Path, service_manager: Optional[Any] = None, logs_dir: Optional[Path] = None, run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None, http_get_fn: Optional[Callable[[str, float], HttpResult]] = None, clock_fn: Callable[[], float] = time.time, mono_clock_fn: Callable[[], float] = time.monotonic) -> None - Bind workspace root, service manager seam, and injectable probes.
  - defaultStatePath(cls, log_path: Path | str) -> Path - Map a daemon log path to its sibling .state.json sidecar path.
  - readChildState(cls, state_path: Optional[Path | str], expected_supervisor_pid: Optional[int] = None) -> Dict[str, Any] - Load persisted supervised child watermark JSON when valid.
  - parsePsLstartNs(raw_text: str) -> int - Parse ps lstart timestamp output into epoch nanoseconds, or 0.
  - probePidStartNs(cls, pid: Optional[int], run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None) -> int - Query OS process start time in nanoseconds via ps -p pid -o lstart=.
  - evaluateCodeFreshness(cls, spec: Mapping[str, Any], is_online: bool, http_payload: Mapping[str, Any], pid: Optional[int] = None, clock_fn: Callable[[], float] = time.time, run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None) -> Tuple[str, bool, int, int] - Evaluate watched .py mtime freshness honoring live child watermarks.
  - probeBridgeStatus(self, host: str = DEFAULT_BRIDGE_HOST, port: int = DEFAULT_BRIDGE_PORT, timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC) -> Dict[str, Any] - Probe port-8766 /status for latency, versions, ops, locks, & watchdog.
  - runReadOnlyChecks(self) -> List[Dict[str, Any]] - Execute read-only check_gemx, sync_vendor, and bump_version checks.
  - extractRecentLogErrors(cls, log_entries: Sequence[Mapping[str, Any]], max_errors: int = DEFAULT_MAX_LOG_ERRORS) -> List[Dict[str, str]] - Scan bounded service log tails and return recent error lines.
  - diagnose(self, names: Optional[Iterable[str]] = None, log_lines: int = 80, include_checks: bool = True, max_log_errors: int = DEFAULT_MAX_LOG_ERRORS) -> Dict[str, Any] - Collect single-screen launchd, port-8766, check, and log diagnostics.
  - formatReport(cls, report: Mapping[str, Any]) -> str - Render a compact <= 80-column single-screen ASCII diagnostic report.

### tasks/lib/python/mxy/tasks/ServiceSupervisor.py (564 lines, 24,878 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestServiceSupervisor.py))

- Summary: Cross-OS user-scope service supervisor for MetaClaw HTTP bridges.
- WMC Imports: mxy.core (workspace)
- Class ServiceSupervisor - Manages macOS launchd, Linux systemd --user, and Windows bridge services.
  - __init__(self, projects_root: Path, platform_name: Optional[str] = None, units_dir: Optional[Path] = None, launch_agents_dir: Optional[Path] = None, logs_dir: Optional[Path] = None, python_exe: Optional[Path] = None, default_project: str = 'hcip', run_cmd_fn: Optional[Callable[[Sequence[str]], CmdResult]] = None, http_get_fn: Optional[Callable[[str, float], HttpResult]] = None, clock_fn: Callable[[], float] = time.time, uid_fn: Optional[Callable[[], int]] = None, euid_fn: Optional[Callable[[], int]] = None, sleep_fn: Callable[[float], None] = time.sleep) -> None - Bind workspace paths, OS family, and injectable command/HTTP seams.
  - osFamily(self) -> str - Return normalized host OS family (darwin, linux, or windows).
  - resolvePythonExe(self) -> Path - Locate workspace virtualenv Python for the active OS family.
  - serviceSpecs(self, names: Optional[Iterable[str]] = None) -> List[Dict[str, Any]] - Resolve requested service names or aliases into ordered specs.
  - renderUnit(self, service_name: str) -> Dict[str, Any] - Render the native unit or launcher script artifact for service_name.
  - install(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Write OS service units/scripts, prepare logs, and start services.
  - uninstall(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Stop services and remove user-scope units or Windows scripts.
  - start(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Start installed user-scope services for the active OS.
  - stop(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Stop running user-scope services while keeping installed units.
  - restart(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Restart user-scope services immediately for the active OS.
  - status(self, names: Optional[Iterable[str]] = None) -> Dict[str, Any] - Probe OS supervisor state, HTTP health, freshness, and watchdog blocks.
  - readLogs(self, names: Optional[Iterable[str]] = None, max_lines: int = DaemonLogRotator.DEFAULT_TAIL_LINES) -> Dict[str, Any] - Return bounded log tails and explicit file paths across OSes.

### tasks/lib/python/mxy/tasks/ServiceUnitRenderer.py (325 lines, 13,348 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestServiceUnitRenderer.py))

- Summary: Pure cross-OS service catalog and unit/script renderer for bridges.
- Class ServiceUnitRenderer - Renders macOS plists, Linux systemd --user units, and Windows scripts.
  - normalizePlatform(cls, raw_platform: str) -> str - Map OsPlatformAdapter family tokens onto darwin, linux, or windows.
  - defaultUnitsDir(cls, os_family: str, home_dir: Optional[Path] = None) -> Path - Return default user-scope service unit directory for os_family.
  - resolvePythonExe(cls, projects_root: Path, explicit_python: Optional[Path] = None, os_family: Optional[str] = None) -> Path - Locate workspace virtualenv Python without stripping symlinks.
  - buildServiceCatalog(cls, projects_root: Path, units_dir: Path, logs_dir: Optional[Path] = None, python_exe: Optional[Path] = None, default_project: str = 'hcip', os_family: str = 'darwin') -> Dict[str, Dict[str, Any]] - Assemble canonical cross-OS specs for gemx-bridge and audiox-bridge.
  - resolveServiceSpecs(cls, catalog: Mapping[str, Dict[str, Any]], names: Optional[Iterable[str]] = None) -> List[Dict[str, Any]] - Resolve service names or aliases into ordered catalog spec dicts.
  - renderLaunchdPlist(cls, spec: Mapping[str, Any], projects_root: Path) -> Dict[str, Any] - Construct macOS LaunchAgent plist dictionary for spec.
  - renderLaunchdXml(cls, spec: Mapping[str, Any], projects_root: Path) -> str - Serialize macOS LaunchAgent plist dictionary into XML text.
  - renderSystemdUnit(cls, spec: Mapping[str, Any], projects_root: Path) -> str - Render a Linux systemd --user .service unit file for spec.
  - renderWindowsScripts(cls, spec: Mapping[str, Any], projects_root: Path) -> Dict[str, str] - Render user-scope Windows PowerShell and CMD supervisor scripts.

### tasks/lib/python/mxy/tasks/SessionClaimLedger.py (263 lines, 11,472 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSessionClaimLedger.py))

- Summary: Per-file line-range claim tracker and DONE-batch scope commuter.
- Class SessionClaimLedger - Tracks per-session line-range claims and commutes DONE sprint batches.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths and initialize thread-safe line-claim table.
  - matchesScope(c_sid: Optional[str], c_scope: Optional[str], sprint_id: Optional[str], chat_scope: Optional[str]) -> bool - Return True when claim or session belongs to (sprint_id, chat_scope).
  - hasClaims(self, norm_rel: str) -> bool - Return True when norm_rel currently holds one or more line claims.
  - clearClaims(self, sprint_id: Optional[str], chat_scope: Optional[str] = None, batch_id: Optional[str] = None, sessions: Optional[Mapping[str, Dict[str, Any]]] = None) -> int - Clear prior-batch line claims and commute read sets for matching scope.
  - syncClaims(self, sess: Dict[str, Any], expanded_claims: Optional[Mapping[str, Sequence[Tuple[int, int]]]] = None, batch_id: Optional[str] = None, batch_status: Optional[str] = None, sessions: Optional[Mapping[str, Dict[str, Any]]] = None) -> bool - Update per-file line claims and clear completed scope claims on DONE.
  - commuteDoneScope(self, norm_id: str, sessions: Mapping[str, Dict[str, Any]], symbol_index: Mapping[str, Dict[str, Any]], broker_lock: threading.RLock) -> Tuple[Optional[str], Optional[str], Set[str], Dict[str, Dict[str, Any]]] - Resolve DONE ledger batches, clear stale claims, and build scope reads.
  - checkLineConflicts(self, norm_id: str, sid: Optional[str], c_scope: Optional[str], done_bids: Set[str], norm_rel: str, spans: Sequence[Tuple[int, int]]) -> List[Dict[str, Any]] - Return 409 line_range_conflict entries for overlapping foreign claims.
  - checkPatchConflicts(self, norm_id: str, sid: Optional[str], c_scope: Optional[str], done_bids: Set[str], norm_rel: str, target_p: Path, p_list: Sequence[str], patch_registry: PatchFormatRegistry) -> List[Dict[str, Any]] - Check active foreign line-range claims against patched symbol spans.

### tasks/lib/python/mxy/tasks/SingleTestTargetResolver.py (380 lines, 14,935 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSingleTestTargetResolver.py))

- Summary: Zero-CWD resolver for single-file/class test targets, -k regex, & PYTHONPATH.
- Class SingleTestTargetResolver - Resolves CLI project, Test*.py/Test*.js, and bare TestClass test targets.
  - __init__(self, projects_root: Path) -> None - Anchor resolver to canonical projects_root without Path.cwd().
  - discoverProjects(self) -> List[str] - Return cached sorted formal sibling projects under projects_root.
  - validateKeywordRegex(cls, raw_keyword: Optional[str]) -> Optional[Pattern[str]] - Compile optional -k / --keyword REGEX or raise ValueError on bad syntax.
  - filterTestCaseNames(cls, names: Iterable[str], keyword_pattern: Optional[str | Pattern[str]], class_qualname: str = '') -> List[str] - Filter unittest method names matching keyword_pattern on name or qualname.
  - buildSiblingPythonpaths(self, proj: Optional[str] = None, extra_paths: Optional[Sequence[str]] = None) -> List[str] - Build ordered PYTHONPATH entries across target and sibling projects.
  - buildPythonpathEnv(self, proj: str, base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str] - Return environment copy with sibling PYTHONPATH configured for proj.
  - resolveTargets(self, raw_tokens: Optional[Sequence[str]] = None, all_projects: bool = False) -> Dict[str, Any] - Resolve CLI tokens into ordered per-project full or single-test specs.

### tasks/lib/python/mxy/tasks/SprintArchetypeValidator.py (434 lines, 18,976 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintArchetypeValidator.py))

- Summary: Archetype kind, model-tier routing, post_batch_hook, and batch input validator.
- Class SprintArchetypeValidator - Validates sprint kind archetypes, model tiers, hooks, and input_files.
  - normalize_kind(cls, raw_kind: Any, default_kind: Optional[str] = DEFAULT_KIND) -> Tuple[Optional[str], Optional[str]] - Validate optional 1-token sprint kind in impl, design, corpus, audit.
  - normalize_post_batch_hook(cls, raw_hook: Any, label: str = '[SPRINT]') -> Tuple[Optional[str], Optional[str]] - Validate optional post_batch_hook slug matching [a-z][a-z0-9_]{1,31}.
  - normalize_gear(cls, raw_gear: Any, default_gear: Optional[str] = 'MED', allow_none: bool = False) -> Tuple[Optional[str], Optional[str]] - Normalize a gear token into XHIGH, HIGH, MED, LOW (or NONE if allowed).
  - normalize_tier(cls, raw_tier: Any, label: str = '[SPRINT]') -> Tuple[Optional[str], Optional[str]] - Validate optional tier in frontier, standard, mechanical, or fast.
  - normalize_model(cls, raw_model: Any, label: str = '[SPRINT]') -> Tuple[Optional[str], Optional[str]] - Validate optional explicit model label or slug string.
  - enrich_model_routing(cls, raw_obj: Mapping[str, Any], out: Dict[str, Any], label: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Validate and attach optional tier and model routing fields onto out.
  - normalize_autonomy_mode(cls, raw_mode: Any, default_mode: str = 'yolo', kind: str = DEFAULT_KIND) -> Tuple[Optional[str], Optional[str]] - Normalize autonomy_mode and force manual whenever kind is design.
  - normalize_max_discovery_turns(cls, raw_val: Any, default_turns: int = DEFAULT_MAX_DISCOVERY_TURNS) -> Tuple[Optional[int], Optional[str]] - Validate and clamp max_discovery_turns into 0..3.
  - resolve_header_archetype(cls, parsed: Dict[str, Any], label: str, is_batch_manifest: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Resolve kind, post_batch_hook, data_only, discovery, and routing.
  - enrich_attach_archetype(cls, parsed: Dict[str, Any], out: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Validate and apply kind, post_batch_hook, design locks, and routing.
  - validate_batch_input_files(cls, raw_batch: Mapping[str, Any], label: str, paths: Optional[Any] = None) -> Tuple[Optional[List[Any]], bool, Optional[str]] - Validate optional per-batch input_files and context_files alias.
  - merge_batch_input_files(cls, target_batch: Dict[str, Any], incoming_files: List[Any]) -> None - Merge deduplicated per-batch input_files entries onto target_batch.
  - apply_batch_archetype(cls, raw_batch: Dict[str, Any], spec: Dict[str, Any], label: str, default_run_tests: bool = True, default_hook: Optional[str] = None, paths: Optional[Any] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Validate BatchSpec run_tests, post_batch_hook, tier/model, and inputs.

### tasks/lib/python/mxy/tasks/SprintAuditSeedBuilder.py (260 lines, 11,659 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintAuditSeedBuilder.py))

- Summary: Builds Quick-Seed templates and <=120 KB Audit Sprints delta packs.
- WMC Imports: mxy.core (workspace), mxy.qs.takeout.gemini (digest)
- Class SprintAuditSeedBuilder - Registers and stages the <=120 KB qs_sprint_audit Quick-Seed workflow.
  - build_audit_preset_def(cls, projects_root: Optional[Path] = None) -> Dict[str, Any] - Return declarative workflow preset metadata for Audit Sprints.
  - version_tier_template(cls, version_prompt_file: str, projects_root: Optional[Path] = None) -> Dict[str, Any] - Return Update Version tier template hydrated via PromptLoader.
  - default_fallback_config(cls, valid_tiers: Sequence[str], version_prompt_file: str, projects_root: Optional[Path] = None) -> Dict[str, Any] - Return minimal fallback Quick-Seed config including Audit Sprints.
  - ensure_workflow_list(cls, parsed_cfg: Dict[str, Any], projects_root: Path) -> None - Inject qs_sprint_audit into parsed_cfg workflows when qs exists.
  - peek_delta_bundle(cls, paths: WorkspacePaths) -> Tuple[Optional[str], int] - Inspect cached sprint_audit_delta_pack.txt without rebuilding on GET.
  - stage_delta_bundle(cls, paths: WorkspacePaths, overhead_bytes: int = 0) -> Optional[Dict[str, Any]] - Compile <=120 KB SprintAuditWaveExporter delta bundle for /seed-preset.

### tasks/lib/python/mxy/tasks/SprintCompletionFinisher.py (605 lines, 26,816 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintCompletionFinisher.py))

- Summary: Stage-4 sprint finisher for .bak cleanup, direct main seal, and work cards.
- Class SprintCompletionFinisher - Prunes .bak files, seals clean main commits, and reconciles work cards.
  - __init__(self, paths: WorkspacePaths, config_store: Optional[VcsConfigStore] = None, attr_ledger: Optional[FileAttributionLedger] = None, sprint_ledger: Optional[SprintStateLedger] = None, sealer: Optional[SprintGitSealer] = None, reconciler: Optional[WorkCardReconciler] = None, index_compiler: Optional[WorkIndexCompiler] = None, runbook_store: Optional[OperatorRunbookStore] = None, git_bin: Optional[str] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess[Any]]] = None, clock_fn: Optional[Callable[[], str]] = None, work_dir: Optional[Path | str] = None, sprints_dir: Optional[Path | str] = None) -> None - Bind workspace paths, VCS/work collaborators, and injectable seams.
  - pruneProjectBackups(self, projects: Sequence[str] = ()) -> Dict[str, Any] - Remove .bak backup files under target project trees outside prompts.
  - collectOwnedPaths(self, sprint_id: str, ledger: Optional[Mapping[str, Any]] = None, extra_paths: Sequence[str] = (), target_projects: Sequence[str] = ()) -> Tuple[Set[str], List[str]] - Collect sprint-owned paths including SemVer, project docs, and root docs.
  - partitionDirtyWorktree(self, wt_dir: Path, wt_prefix: str, owned_paths: Set[str], nested_projects: Set[str]) -> Dict[str, Any] - Split worktree porcelain paths into sprint-owned vs foreign dirty sets.
  - commitWorktreesOnMain(self, sprint_id: str, ledger: Optional[Mapping[str, Any]] = None, extra_paths: Sequence[str] = (), target_projects: Sequence[str] = (), auto_push: Optional[bool] = None) -> Dict[str, Any] - Path-scoped commit of sprint-owned files on main, optionally pushing.
  - reconcileWorkCards(self, sprint_id: str) -> Dict[str, Any] - Archive active work card for sprint_id and recompile WORK_INDEX.md.
  - buildManualCommitAction(cls, sprint_id: str, reason: str, foreign_files: Sequence[str] = (), target_projects: Sequence[str] = ()) -> Dict[str, str] - Build a concrete fallback manual git commit action without backticks.
  - finishSprint(self, sprint_id: str, title: str = '', manual_actions: Optional[Sequence[Mapping[str, Any]]] = None, completed_batches: Optional[Sequence[str]] = None, version_bumps: Optional[Mapping[str, Any]] = None, auto_seal: Optional[bool] = None, auto_push: Optional[bool] = None, autonomy_mode: Optional[str] = None) -> Dict[str, Any] - Run Stage-4 .bak cleanup, card reconcile, main seal, and actions.

### tasks/lib/python/mxy/tasks/SprintFeatureDigestCompiler.py (651 lines, 24,645 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintFeatureDigestCompiler.py))

- Summary: Compiles <=80-col zero-backtick operator feature digests from completed sprints.
- WMC Imports: mxy.core (workspace)
- Class SprintFeatureDigestCompiler - Scans completed sprint ledgers, changelogs, and CLI indexes into a digest.
  - __init__(self, paths: WorkspacePaths, ledger_store: Optional[SprintStateLedger] = None, cli_index: Optional[WorkspaceCliIndex] = None, today_fn: Optional[Callable[[], date]] = None) -> None - Bind WorkspacePaths, SprintStateLedger, WorkspaceCliIndex, and clock.
  - sanitizeText(cls, raw: str) -> str - Collapse whitespace and strip all backticks from prose text.
  - parseChangelog(cls, text: str, project: str = '') -> List[Dict[str, Any]] - Parse H2 sections and bold feature bullets from a CHANGELOG.md file.
  - compileDigest(self, days: Optional[int] = None, since: Optional[str] = None, until: Optional[str] = None, limit: Optional[int] = None, projects: Sequence[str] = ()) -> Dict[str, Any] - Compile structured feature digest payload for matching completed sprints.
  - renderMarkdown(self, digest: Mapping[str, Any], max_cols: int = _MAX_COLS, output_rel: Optional[str] = None) -> str - Render digest payload as an <=80-col zero-backtick operator guide.
  - writeDigest(self, rendered: str, output_path: Optional[Path | str] = None) -> Path - Atomically write rendered digest to output_path or RECENT_FEATURES.md.
  - registerSubcommand(cls, subparsers: Any, shared_parent: argparse.ArgumentParser) -> argparse.ArgumentParser - Register the digest subcommand on chatx_sprint.py argparse subparsers.
  - runCliCommand(cls, ns: argparse.Namespace, store: SprintStateLedger, json_output: bool, out: Any, err: Any, today_fn: Optional[Callable[[], date]] = None) -> int - Execute chatx_sprint.py digest subcommand and return POSIX exit code.

### tasks/lib/python/mxy/tasks/SprintGitSealer.py (709 lines, 31,935 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintGitSealer.py))

- Summary: Concurrency-safe path-isolated GIT_INDEX_FILE sprint sealer and pusher.
- WMC Imports: mxy.core (workspace)
- Class SprintGitSealer - Seals and pushes path-scoped per-sprint branches safely under concurrency.
  - __init__(self, paths: WorkspacePaths, config_store: Optional[VcsConfigStore] = None, attr_ledger: Optional[FileAttributionLedger] = None, sprint_ledger: Optional[SprintStateLedger] = None, git_bin: Optional[str] = None, run_cmd: Optional[Callable[..., subprocess.CompletedProcess[Any]]] = None, clock_fn: Optional[Callable[[], str]] = None) -> None - Bind workspace paths, ledgers, VCS config, and injectable seams.
  - collectSprintPaths(self, sprint_id: str, extra_paths: Sequence[str] = ()) -> Tuple[List[str], List[str], List[str]] - Collect sprint-attributed (staged, deleted, skipped_foreign) paths.
  - sealSprint(self, sprint_id: str, dry_run: bool = False, ff_main: Optional[bool] = None, provider: Optional[str] = None, remote: Optional[str] = None, extra_paths: Sequence[str] = ()) -> Dict[str, Any] - Seal sprint-attributed paths onto sprint/<id> via scratch index.
  - getStatus(self, sprint_id: Optional[str] = None) -> Dict[str, Any] - Return git branch, HEAD, nested worktrees, and sprint seal status.
  - listSeals(self, limit: int = 20) -> List[Dict[str, Any]] - Return newest-first persisted sprint seal receipts.
  - pushSprint(self, sprint_id: str, confirm: bool = False, provider: Optional[str] = None, remote: Optional[str] = None, dry_run: bool = False) -> Dict[str, Any] - Run OPSEC verification on sprint/<id> and push matching worktrees.

### tasks/lib/python/mxy/tasks/SprintLedgerSuperseder.py (370 lines, 15,312 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintLedgerSuperseder.py))

- Summary: Explicit sprint supersede and cross-tab continuation parent reconciler.
- Class SprintLedgerSuperseder - Transitions superseded parent sprint ledgers and syncs active_sprint.json.
  - sync_index_statuses(cls, store: Any, index_obj: Dict[str, Any]) -> int - Synchronize sessions and chat_scopes pointer statuses with sprint ledgers.
  - resolve_parent_sprint_ids(cls, store: Any, manifest: Mapping[str, Any], safe_id: str, norm_sess: str, clean_scope: str, active_idx: Mapping[str, Any]) -> List[str] - Identify all parent sprint IDs superseded when safe_id registers.
  - supersede_for_registration(cls, store: Any, manifest: Mapping[str, Any], safe_id: str, norm_sess: str, clean_scope: str, active_idx: Dict[str, Any], now_iso: str) -> List[str] - Transition resolved non-terminal parent sprints to SUPERSEDED on disk.
  - supersede_sprint(cls, store: Any, sprint_id: str, by_sprint_id: str, reason: Optional[str] = None) -> Optional[Dict[str, Any]] - Mark sprint_id SUPERSEDED by by_sprint_id and sync active_sprint.json.

### tasks/lib/python/mxy/tasks/SprintQueueScheduler.py (748 lines, 36,701 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintQueueScheduler.py))

- Summary: 80%-cap drain-to-completion lock-disjoint sprint queue scheduler.
- WMC Imports: mxy.core (workspace)
- Class SprintQueueScheduler - Persists queued sprint seeds and admits lock-disjoint work under 80% 5h cap.
  - __init__(self, paths: WorkspacePaths, ledger_store: Optional[SprintStateLedger] = None, queue_path: Optional[Path] = None, pct_per_batch: float = DEFAULT_PCT_PER_BATCH, active_ttl_sec: float = DEFAULT_ACTIVE_TTL_SEC, clock_fn: Callable[[], float] = time.time, calibration_path: Optional[Path | str] = None) -> None - Bind WorkspacePaths, SprintStateLedger, calibration path, and clock.
  - calibrationPath(self) -> Path - Return configured gitignored qs/data/quota_calibration.json path.
  - loadCalibration(self) -> Optional[Dict[str, Any]] - Load optional quota_calibration.json burn table, or None when absent.
  - queuePath(self) -> Path - Return canonical gitignored JSON path tasks/data/sprint_queue.json.
  - expandLockScopes(cls, target_projects: Sequence[str], expected_files: Sequence[str] = ()) -> List[str] - Expand target_projects and file prefixes into project lock scopes.
  - estimatePayloadCost(cls, kind: str, payload: Mapping[str, Any], pct_per_batch: float = DEFAULT_PCT_PER_BATCH, explicit_batches: Optional[int] = None, explicit_pct: Optional[float] = None, calibration: Optional[Mapping[str, Any]] = None) -> Tuple[int, float] - Compute (estimated_batches, estimated_5h_pct) using calibration or rate.
  - enqueue(self, payload: Optional[Mapping[str, Any]] = None, raw_text: Optional[str] = None, estimated_batches: Optional[int] = None, estimated_5h_pct: Optional[float] = None, source_label: str = 'cli') -> Dict[str, Any] - Validate and persist a queued sprint seed or manifest in FIFO order.
  - remove(self, selector: str) -> Optional[Dict[str, Any]] - Remove a queued sprint matching sprint_id or queue_id; return entry.
  - clear(self, include_history: bool = False) -> int - Clear all pending queued sprint items and return cleared count.
  - collectInflightState(self, pct_per_batch: Optional[float] = None, calibration: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Inspect non-terminal SprintStateLedger runs for locks and 5h burn.
  - listQueue(self, current_5h_pct: Optional[float] = None, pct_per_batch: Optional[float] = None, include_history: bool = False) -> Dict[str, Any] - Return FIFO queue items annotated with lock and 80%-cap drain readiness.
  - admitNext(self, current_5h_pct: Optional[float] = None, pct_per_batch: Optional[float] = None, dry_run: bool = False, session_id: Optional[str] = None, chat_scope: Optional[str] = None, stage_pending_launch: bool = False) -> Dict[str, Any] - Admit first FIFO lock-disjoint item under <75% current and <=80% cap.
  - peekStatusSummary(self, current_5h_pct: Optional[float] = None, max_preview: int = 5) -> Dict[str, Any] - Build lightweight sprint queue telemetry summary for GET /status.
  - executeLedgerOp(self, op: str, body: Mapping[str, Any], bridge_cls: Any = None) -> Tuple[int, Dict[str, Any]] - Dispatch queue_enqueue, queue_list, queue_admit, queue_remove, and queue_clear.

### tasks/lib/python/mxy/tasks/SprintStateLedger.py (878 lines, 46,885 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintStateLedger.py) | Frozen Monolith: 0 net growth (ratchet <= 948L))

- Summary: Headless server-authoritative sprint ledger and SHA-256 disk reconciler for GemX and OpenClaw.
- WMC Imports: mxy.core (workspace)
- Class SprintStateLedger - Manages tasks/data/sprints/<sprint_id>.json, active_sprint.json, and SHA-256 reconciliation.
  - __init__(self, paths: WorkspacePaths) -> None - Bind WorkspacePaths and ensure sprint ledger storage exists on disk.
  - utc_now_iso() -> str - Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ.
  - sanitize_sprint_id(cls, raw_sprint_id: Any) -> Optional[str] - Validate and normalize a safe sprint_id filename stem; return None if invalid.
  - normalize_session_id(session_id: Optional[str] = None, tab_id: Optional[Any] = None, default_session: str = 'cli:local') -> str - Normalize transport-agnostic session_id (e.g. gemx:<tab_id> or openclaw:<agent_id>).
  - ledger_path(self, sprint_id: str) -> Optional[Path] - Return contained path tasks/data/sprints/<sprint_id>.json or None on invalid ID.
  - compute_file_sha256(self, rel_path: str) -> Optional[str] - Compute full 64-hex SHA-256 digest of LF-normalized workspace file, or None if missing.
  - load_active_index(self) -> Dict[str, Any] - Load tasks/data/active_sprint.json or return an empty index structure.
  - save_active_index(self, index_obj: Dict[str, Any]) -> None - Persist tasks/data/active_sprint.json atomically with synced scope statuses.
  - load_ledger(self, sprint_id: str) -> Optional[Dict[str, Any]] - Load tasks/data/sprints/<sprint_id>.json if present and valid, else None.
  - save_ledger(self, ledger: Dict[str, Any]) -> Path - Persist a sprint ledger dictionary atomically to tasks/data/sprints/<sprint_id>.json.
  - resolve_active_ledger(self, sprint_id: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Optional[Dict[str, Any]] - Locate ledger by explicit sprint_id or exact chat_scope before CLI fallback.
  - register_or_update_sprint(self, manifest: Mapping[str, Any], session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, manifest_turn_number: Optional[int] = None, status: str = 'RUNNING') -> Dict[str, Any] - Create or update a sprint ledger, supersede parents, and sync index.
  - capture_batch_baseline(self, sprint_id: str, batch_index: Optional[int] = None, force_reset: bool = True) -> Optional[Dict[str, Any]] - Snapshot pre-batch SHA-256 baseline digests for the active or specified batch.
  - apply_sprint_update(self, sprint_id: str, update_payload: Mapping[str, Any], chat_scope: Optional[str] = None) -> Optional[Dict[str, Any]] - Apply an idempotent dynamic [SPRINT_UPDATE] directive to tasks/data/sprints/<sprint_id>.json.
  - record_external_writes(self, written_rels: Sequence[str], source_label: str = 'cli-hodo', session_id: Optional[str] = None, sprint_manifests: Optional[Sequence[Mapping[str, Any]]] = None, sprint_updates: Optional[Sequence[Mapping[str, Any]]] = None, sprint_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Optional[Dict[str, Any]] - Record CLI hodo / hodo -Q / bridge writes and manifests onto the matching sprint ledger.
  - reconcile(self, sprint_id: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, started_at_epoch: float = 0.0, expected_files: Optional[Sequence[str]] = None) -> Dict[str, Any] - Reconcile sprint ledger against live SHA-256 disk state, fast-forwarding completed batches.
  - mutate_batch(self, sprint_id: str, action: str, batch_selector: Any, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Execute start_here, mark_done, or skip_batch on a batch row in the sprint ledger.
  - record_batch_test_result(self, sprint_id: str, passed: bool, batch_selector: Optional[Any] = None) -> Optional[Dict[str, Any]] - Mark test result on the current or specified batch and advance when passed.
  - mark_completed(self, sprint_id: str) -> Optional[Dict[str, Any]] - Mark a sprint ledger COMPLETED and synchronize active_sprint.json statuses.
  - supersede_sprint(self, sprint_id: str, by_sprint_id: str, reason: Optional[str] = None) -> Optional[Dict[str, Any]] - Mark sprint_id SUPERSEDED by by_sprint_id and sync active_sprint.json.

### tasks/lib/python/mxy/tasks/SprintSteerQueue.py (468 lines, 20,380 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintSteerQueue.py))

- Summary: Per-sprint mid-flight steering queue and atomic .dynamic.md drop-file drainer.
- Class SprintSteerQueue - Manages per-sprint steer.jsonl two-phase settlement and atomic .dynamic.md drains.
  - __init__(self, paths: WorkspacePaths, clock_fn: Optional[Callable[[], float]] = None) -> None - Bind WorkspacePaths and optional wall-clock callable for timestamps.
  - steerPath(self, sprint_id: str) -> Path - Return gitignored tasks/data/sprints/<sprint_id>.steer.jsonl path.
  - dynamicPath(self, sprint_id: str) -> Path - Return gitignored tasks/data/sprints/<sprint_id>.dynamic.md drop-file path.
  - loadEntries(self, sprint_id: str) -> List[Dict[str, Any]] - Return all persisted steering entries for sprint_id.
  - enqueue(self, sprint_id: str, text: str, source: str = 'cli') -> Dict[str, Any] - Append a new PENDING steering note for sprint_id.
  - drainDynamicFile(self, sprint_id: str) -> Optional[Dict[str, Any]] - Atomically rename, ingest, and unlink <sprint_id>.dynamic.md if present.
  - reconcileLedger(self, sprint_id: str, ledger: Optional[Mapping[str, Any]] = None, completed_batch_ids: Optional[Sequence[str]] = None) -> int - Settle STAGED entries whose batch finished according to ledger or overrides.
  - stageForBatch(self, sprint_id: str, batch_id: str, drain_dynamic: bool = True, ledger: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Drain .dynamic.md, settle prior batches, and stage PENDING notes for batch_id.
  - clear(self, sprint_id: str, include_delivered: bool = False) -> int - Remove pending/staged (or all) steering entries for sprint_id and return count.
  - getStatusSummary(self, sprint_id: str, drain_dynamic: bool = True, ledger: Optional[Mapping[str, Any]] = None) -> Dict[str, Any] - Drain .dynamic.md, reconcile ledger deliveries, and return status summary.
  - formatPreflightBanner(cls, entries: Sequence[Mapping[str, Any]], sprint_id: str = '', batch_id: str = '') -> str - Render prominent backtick-free Markdown banner for top of Pre-Batch Contract.
  - registerCliParser(cls, subparsers: Any, shared_parent: Any) -> Any - Register the steer subcommand on chatx_sprint.py argparse subparsers.
  - executeCliSteer(cls, ns: argparse.Namespace, store: Any, resolve_sprint_fn: Callable[..., Optional[str]], json_output: bool, out: Any, err: Any) -> int - Execute chatx_sprint.py steer status, list, add, or clear subcommand.

### tasks/lib/python/mxy/tasks/SprintUpdateMerger.py (246 lines, 11,464 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSprintUpdateMerger.py))

- Summary: Stateless idempotent batch-queue merger for SprintStateLedger [SPRINT_UPDATE] mutations.
- Class SprintUpdateMerger - Applies idempotent, case-insensitive [SPRINT_UPDATE] mutations onto a sprint ledger.
  - dedupe_ledger_batches(cls, raw_batches: Iterable[Any], normalize_rel_list_fn: Callable[[Any], List[str]]) -> List[Dict[str, Any]] - Deduplicate ledger batch entries by case-insensitive batch ID while merging expected_files.
  - compute_split_sizing_meta(cls, paths: Any, current_batch: Mapping[str, Any], inserted_batches: Iterable[Mapping[str, Any]]) -> Dict[str, Any] - Compute K-leaf count and verified tail-batch sizing metadata for split_current.
  - apply_split_current(cls, batches: List[Dict[str, Any]], cur_idx: int, update_payload: Mapping[str, Any], normalize_rel_list_fn: Callable[[Any], List[str]], normalize_batch_fn: Callable[..., Dict[str, Any]], ensure_baseline_fn: Callable[..., None], paths: Optional[Any] = None) -> List[Dict[str, Any]] - Merge split_current rescope and novel insert_batches idempotently by case-insensitive ID.
  - apply_queue_op(cls, op: str, batches: List[Dict[str, Any]], cur_idx: int, raw_insert: Iterable[Any], normalize_batch_fn: Callable[..., Dict[str, Any]], ensure_baseline_fn: Callable[..., None]) -> List[Dict[str, Any]] - Apply insert_next, append, or replace_remaining without duplicating batch IDs.
  - apply_to_ledger(cls, ledger_mgr: Any, ledger: Dict[str, Any], update_payload: Mapping[str, Any]) -> Dict[str, Any] - Mutate ledger batches and manual_actions in place for update_payload and return ledger.

### tasks/lib/python/mxy/tasks/StaticCheckSpecBuilder.py (289 lines, 17,331 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestStaticCheckSpecBuilder.py))

- Summary: Static-verifier spec builder, outcome folder, & run-meta collaborator.
- Class StaticCheckSpecBuilder - Builds ordered static-verifier specs, folds outcomes, & resolves scopes.
  - supportsPresetsOnlyFlag(script_path: Path) -> bool - Return True if sync_configs.js exists and advertises --presets-only.
  - buildSpecs(cls, projects_root: Path, projects_scope: Sequence[str], all_projects: bool = False, env_path: Optional[str] = None, changed_files: Optional[Sequence[str]] = None, skip_oo_granularity: bool = False) -> List[Dict[str, Any]] - Build ordered static-verifier specs for touched projects.
  - foldOutcome(outcome: Dict[str, Any], projs: List[str], verbose: bool, failed_projects: List[str], project_results: Dict[str, Dict[str, Any]], static_results: List[Dict[str, Any]], failing_harnesses: List[Dict[str, Any]], log_parts: List[str], print_fail_fn: Callable[[str, str, int], None]) -> Tuple[bool, int] - Fold one ordered static verifier outcome into suite logs, metadata, and stdout.
  - normalizeOriginProvenance(origin_session_id: Optional[str], origin_tab_id: Optional[Any], origin_chat_scope: Optional[str]) -> Tuple[Optional[str], Optional[Any], Optional[str]] - Normalize session_id, tab_id, and chat_scope provenance fields.
  - matchSprintScopePriority(key: str, rec: Dict[str, Any], norm_sess: Optional[str], norm_tab: Optional[Any], norm_scope: Optional[str], eff_scope: Optional[str]) -> int - Return match specificity score (3=session, 2=tab, 1=chat_scope, 0=none).
  - resolveSprintTargetProjects(cls, paths: WorkspacePaths, origin_session_id: Optional[str], origin_tab_id: Optional[Any], origin_chat_scope: Optional[str]) -> List[str] - Resolve active sprint target_projects for the caller session, tab, or chat scope.
  - buildTestRunMeta(paths: WorkspacePaths, out_txt: Path, overall_ok: bool, exit_code: int, ran_projects: Sequence[str], failed_projects: Sequence[str], static_checks: Sequence[Dict[str, Any]], sandbox_mode: str, duration_sec: float, norm_sess: Optional[str], norm_tab_id: Optional[Any], norm_scope: Optional[str], acknowledged: bool, project_results: Optional[Dict[str, Dict[str, Any]]], test_scope_mode: str = 'full', test_run_id: int = 0, ingest_seq: int = 0) -> Dict[str, Any] - Construct structured last_test_run.json metadata dictionary.

### tasks/lib/python/mxy/tasks/StatusSnapshotCache.py (209 lines, 7,475 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestStatusSnapshotCache.py))

- Summary: Lock-free copy-on-write snapshot cache and in-flight activity tracker.
- Class StatusSnapshotCache - Serves lock-free <5ms status snapshots and tracks mid-flight work.
  - __init__(self, ttl_sec: float = DEFAULT_TTL_SEC, clock_fn: Callable[[], float] = time.monotonic) -> None - Initialize snapshot TTL, clock seam, and copy-on-write state.
  - beginActivity(self, kind: str = 'op', meta: Optional[Mapping[str, Any]] = None) -> str - Register an active in-flight operation and return its token.
  - endActivity(self, token: Optional[str]) -> bool - Unregister a completed in-flight operation token.
  - hasActiveWork(self, kinds: Optional[Sequence[str]] = None) -> bool - Return True lock-free when any matching activity is mid-flight.
  - activeSummary(self) -> Dict[str, Any] - Return a lock-free snapshot of active mid-flight operations.
  - getCached(self, scope_key: str = '') -> Optional[Dict[str, Any]] - Read the latest cached snapshot for scope_key without locks.
  - store(self, payload: Mapping[str, Any], scope_key: str = '') -> Dict[str, Any] - Atomically publish a copy-on-write snapshot for scope_key.
  - invalidate(self, scope_key: Optional[str] = None) -> None - Invalidate one scope_key or all cached snapshots copy-on-write.
  - getOrRefresh(self, builder_fn: Callable[[], Mapping[str, Any]], scope_key: str = '', force: bool = False, allow_stale_on_busy: bool = True) -> Dict[str, Any] - Serve fresh cache lock-free, or try-lock refresh without blocking.
  - getFastSnapshot(self, builder_fn: Callable[[], Mapping[str, Any]], scope_key: str = '', overlay_fn: Optional[Callable[[Dict[str, Any]], None]] = None, defer_refresh_when_active: bool = True) -> Dict[str, Any] - Serve cached snapshot immediately when busy/active and apply overlay.
  - stats(self) -> Dict[str, Any] - Return lock-free cache hit, miss, stale-serve, and activity metrics.

### tasks/lib/python/mxy/tasks/StreamTestResult.py (322 lines, 12,939 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestStreamTestResult.py))

- Summary: Buffered class-grouped unittest.TestResult with Column-69 microsecond rows.
- WMC Imports: mxy.tasks.TestLineFormatter (TestLineFormatter)
- Class StreamTestResult(unittest.TestResult) - Collects completed tests per class and flushes sorted Column-69 blocks.
  - __init__(self, stream: Optional[Any] = None, descriptions: bool = False, verbosity: int = 1, buffer: bool = True, clock_ns: Callable[[], int] = time.perf_counter_ns, verbose: Optional[bool] = None, concise: Optional[bool] = None) -> None - Initialize class-buffered TestResult with stream, clock, & mode.
  - startTestRun(self) -> None - Mark explicit suite execution active so classes flush sorted at completion.
  - stopTestRun(self) -> None - Flush all buffered class blocks in alphabetical ClassName and method order.
  - flush(self) -> None - Emit buffered class blocks sorted by ClassName and method.
  - startTest(self, test: unittest.case.TestCase) -> None - Record start timestamp and activate per-test stdio buffering.
  - addSuccess(self, test: unittest.case.TestCase) -> None - Mark the active test as passed without printing docstrings.
  - addSkip(self, test: unittest.case.TestCase, reason: str) -> None - Record a skipped test row with compact 's' status.
  - addExpectedFailure(self, test: unittest.case.TestCase, err: Any) -> None - Record an expected failure under 's xfail' status.
  - addUnexpectedSuccess(self, test: unittest.case.TestCase) -> None - Record an unexpected success under 'F uok' failing outcome.
  - addFailure(self, test: unittest.case.TestCase, err: Any) -> None - Drain buffered stdio and record an enriched FAIL traceback block.
  - addError(self, test: unittest.case.TestCase, err: Any) -> None - Drain buffered stdio and record an enriched ERROR traceback block.
  - addSubTest(self, test: unittest.case.TestCase, subtest: unittest.case.TestCase, err: Any) -> None - Capture failing subTest tracebacks into 80-col divider error blocks.
  - stopTest(self, test: unittest.case.TestCase) -> None - Restore stdio, compute microseconds, and buffer the completed method entry.
  - to_summary_meta(self, max_timings: int = 10) -> Dict[str, Any] - Build JSON count, slowest-timing, and per-class timing metadata.
  - run_suite(cls, suite: unittest.TestSuite, stream: Optional[Any] = None, buffer: bool = True, meta_prefix: Optional[str] = None, verbose: Optional[bool] = None, concise: Optional[bool] = None) -> 'StreamTestResult' - Execute suite with StreamTestResult and optional JSON summary.

### tasks/lib/python/mxy/tasks/SymbolPatchApplier.py (1077 lines, 54,027 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestSymbolPatchApplier.py) | Frozen Monolith: 0 net growth (ratchet <= 1155L))

- Summary: AST and ES6-lexer symbol-span resolver, surgical patch splicer, and #Symbol reader.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.ClassConstantAndImportIndexer (ClassConstantAndImportIndexer), mxy.tasks.JsCallSpanIndexer (JsCallSpanIndexer)
- Class SymbolSpan - Exact 1-based line and 0-based character offsets for an indexed code symbol.
- Class PatchHunk - Single parsed @@ <op> <Symbol> directive inside a [PATCH:...] payload.
- Class _JsToken - Structural token produced by the deterministic ES6 character lexer.
- Class SymbolPatchApplier - Applies symbol-targeted hunks and extracts #Symbol slices for .py and .js files.
  - __init__(self, validator: Optional[CodeValidator] = None) -> None - Bind CodeValidator for pipe-escape normalization.
  - supports_path(cls, target_path: Path) -> bool - Return True if target_path has a supported Python or JavaScript suffix.
  - is_valid_symbol_spec(cls, symbol_spec: str) -> bool - Return True if symbol_spec matches Class.member, topLevelName, @section, or JS call.
  - parse_hunks(cls, raw_patch_text: str) -> Tuple[Optional[List[PatchHunk]], Optional[str]] - Parse @@ <op> <Symbol> hunks, ignoring benign '@@ end' lines and failing closed on errors.
  - index_symbols(cls, source_text: str, suffix: str, include_call_spans: bool = False) -> Tuple[Optional[List[SymbolSpan]], Optional[str]] - Index top-level, class-member, and optional JS call/IIFE/@section spans.
  - extract_symbol_slice(cls, source_text: str, suffix: str, symbol_spec: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]] - Return 1-based line bounds and declaration slice for symbol_spec.
  - compute_symbol_digests(cls, source_text: str, suffix: str) -> Dict[str, str] - Return {symbol_spec: sha256_hex} for unambiguous indexed symbols.
  - compose_same_symbol_hunks(self, sym_hunks: Sequence[PatchHunk], target_span: SymbolSpan, norm_src: str, ext: str, filename: str, all_spans: Sequence[SymbolSpan] = (), mutated_ranges: Sequence[Tuple[int, int]] = ()) -> Tuple[Optional[List[Tuple[int, int, str, PatchHunk, SymbolSpan]]], Optional[str]] - Compose and deduplicate hunks targeting a single symbol span.
  - apply_patch(self, source_text: str, raw_patch_text: str, target_path: Path) -> Tuple[Optional[str], Optional[str]] - Apply symbol hunks in reverse order while preserving other bytes.

### tasks/lib/python/mxy/tasks/TailscaleCoexistenceManager.py (182 lines, 6,969 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTailscaleCoexistenceManager.py))

- Summary: Deterministic metaclaw_network.pac and SSH TRAMP ProxyCommand generator.
- WMC Imports: mxy.core (workspace)
- Class TailscaleCoexistenceManager - Generates metaclaw_network.pac and userspace Tailscale SSH TRAMP stanzas.
  - __init__(self, projects_root: Optional[Path] = None, config_path: Optional[Path] = None) -> None - Bind workspace root and network_coexistence.json path.
  - loadConfig(self, reload: bool = False) -> Dict[str, Any] - Load network_coexistence.json or built-in defaults when absent.
  - pacOutputPath(self) -> Path - Return resolved path for gitignored metaclaw_network.pac.
  - renderPacScript(self, use_ipv4_forwarder: Optional[bool] = None) -> str - Render deterministic FindProxyForURL PAC script for Chrome.
  - writePacFile(self, output_path: Optional[Path] = None, use_ipv4_forwarder: Optional[bool] = None) -> Path - Atomically write metaclaw_network.pac to disk and return its Path.
  - renderSshTrampConfig(self, nodes: Optional[Sequence[str]] = None) -> str - Render SSH and Emacs TRAMP ProxyCommand stanzas for userspace Tailscale.

### tasks/lib/python/mxy/tasks/TaskItem.py (30 lines, 926 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTaskItem.py))

- Summary: Dataclass representing a parsed execution checklist item and its DAG schedule.
- Class TaskItem - Single task parsed from a project TODO markdown ledger.

### tasks/lib/python/mxy/tasks/TestClassScheduler.py (507 lines, 19,900 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTestClassScheduler.py))

- Summary: Per-class LPT test scheduler, duration cache, and concise summary formatter.
- Class TestClassScheduler - Schedules atomic TestClass units across 5-10 LPT workers with cached timings.
  - isConciseMode(cls, verbose: Optional[bool] = None, environ: Optional[Mapping[str, str]] = None) -> bool - Return True for default Concise AI Mode unless verbose mode is enabled.
  - computeWorkerBudget(cls, task_count: int, max_workers: Optional[int] = None, environ: Optional[Mapping[str, str]] = None) -> int - Compute 5-to-10 parallel worker count honoring explicit overrides.
  - discoverPythonClasses(cls, test_files: Sequence[Union[Path, str]]) -> List[Tuple[str, int]] - Expand Test*.py paths into atomic TestFile.py::ClassName units with weights.
  - cacheKeyForTarget(cls, target: Union[Path, str], projects_root: Optional[Path] = None) -> str - Normalize a test target path or ClassName into a stable cache key.
  - loadTimings(cls, projects_root: Path, cache_path: Optional[Path] = None) -> Dict[str, int] - Load cached per-class duration_us map from gitignored class_timings.json.
  - saveTimings(cls, projects_root: Path, updates: Mapping[str, int], cache_path: Optional[Path] = None) -> bool - Merge and atomically persist class durations, failing safely in Seatbelt.
  - scheduleLptShards(cls, targets: Sequence[Union[Path, str]], projects_root: Optional[Path] = None, timings_us: Optional[Mapping[str, int]] = None, max_workers: Optional[int] = None, environ: Optional[Mapping[str, str]] = None, expand_py_classes: bool = True, min_shard_work_us: Optional[int] = None) -> List[List[str]] - Pack atomic test targets into work-aware LPT warm worker shards.
  - scheduleJsShards(cls, js_files: Sequence[Union[Path, str]], js_test_dir: Optional[Path] = None, proj: str = '', projects_root: Optional[Path] = None, timings_us: Optional[Mapping[str, int]] = None, max_workers: Optional[int] = None, environ: Optional[Mapping[str, str]] = None, min_shard_work_us: Optional[int] = None) -> List[List[str]] - Pack JS Test*.js files into bounded parallel LPT shards using cached durations.
  - formatDurationUs(cls, duration_us: int) -> str - Format microsecond duration into a compact <= 7-char string.
  - formatConciseClassLine(cls, class_name: str, passed: int, total: int, failed: int = 0, skipped: int = 0, duration_us: int = 0) -> str - Format a single <= 80-col concise per-class summary line.
  - parseConciseClassLine(cls, line: str) -> Optional[Dict[str, Any]] - Parse a concise per-class summary line into structured counts, or None.

### tasks/lib/python/mxy/tasks/TestHealthLedger.py (419 lines, 17,606 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTestHealthLedger.py))

- Summary: Append-only workspace test and MetaMedia canary health JSONL ledger.
- WMC Imports: mxy.core (workspace)
- Class TestHealthLedger - Persists timestamped test/canary runs with onset and sparkline rollups.
  - __init__(self, projects_root: Optional[Path | str] = None, history_path: Optional[Path | str] = None, clock_fn: Callable[[], float] = time.time, git_sha_fn: Optional[Callable[[Path], str]] = None) -> None - Bind workspace root, gitignored JSONL path, clock, and git SHA seam.
  - historyPath(self) -> Path - Return resolved gitignored test_history.jsonl path.
  - resolveGitSha(self) -> str - Resolve current short git commit SHA via injected git_sha_fn.
  - statusTone(cls, raw_status: Any) -> str - Map PASS/HEALTHY to green, UPSTREAM_REMOVED to amber, FAIL/BROKEN red.
  - recordRun(self, projects: Sequence[Mapping[str, Any]] = (), canaries: Sequence[Mapping[str, Any]] = (), kind: str = 'sweep', duration_sec: float = 0.0, commit_sha: Optional[str] = None, recorded_epoch: Optional[float] = None) -> Dict[str, Any] - Append one timestamped health snapshot line to test_history.jsonl.
  - loadRecords(self, days: Optional[int] = None, limit: Optional[int] = None) -> List[Dict[str, Any]] - Stream JSONL history records filtered by optional trailing days/limit.
  - computeOnset(cls, history_rows: Sequence[Mapping[str, Any]], status_key: str = 'status') -> Dict[str, Any] - Find first failing timestamp and commit SHA of current failure streak.
  - buildSparklineSeries(cls, history_rows: Sequence[Mapping[str, Any]], status_key: str = 'status', max_points: int = DEFAULT_SPARKLINE_POINTS) -> List[Dict[str, Any]] - Project bounded chronological sparkline points with color tones.
  - buildRepairPrompt(cls, kind: str, target: str, latest_entry: Mapping[str, Any], onset: Optional[Mapping[str, Any]] = None) -> str - Synthesize a concise backtick-free repair prompt with onset context.
  - summarizeHealth(self, days: int = DEFAULT_DAYS, expected_projects: Optional[Iterable[str]] = None, expected_domains: Optional[Iterable[str]] = None) -> Dict[str, Any] - Build 7-day workspace test and MetaMedia canary health summary.

### tasks/lib/python/mxy/tasks/TestLineFormatter.py (618 lines, 24,291 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTestLineFormatter.py))

- Summary: Formats class-grouped Column-69 microsecond test rows, 80-col dividers, and banners.
- Class TestLineFormatter - Renders alphabetical class blocks, Column-69 rows, 80-col dividers, and banners.
  - is_verbose_enabled(cls, environ: Optional[Mapping[str, str]] = None) -> bool - Return True when WMC_TEST_VERBOSE enables passing stdout capture.
  - middle_elide(cls, label: str, max_chars: int = METHOD_COL_WIDTH) -> str - Middle-elide label to at most max_chars characters using three dots.
  - normalize_class_name(cls, raw_class: str) -> str - Strip mxy.{proj}. package prefixes and leading Test* class prefixes.
  - normalize_method_name(cls, raw_method: str, class_name: str = '') -> str - Strip redundant class prefixes and leading test_* method prefixes.
  - split_test_id(cls, raw_id: str) -> Tuple[str, str] - Split a dotted unittest test.id() or holder label into (ClassName, method).
  - format_test_id(cls, raw_id: str) -> str - Convert a dotted unittest test.id() or holder label to Class.method.
  - format_test_row(cls, label: str, duration_us: int, status: str = '.', elide: Optional[bool] = None, note: str = '') -> str - Render one Column-69 method row with 55-char method and 7-digit microseconds.
  - format_captured_output(cls, raw_output: str) -> str - Prefix captured test stdout/stderr lines with ' |' for note/failure blocks.
  - extract_subprocess_output(cls, exc: Optional[BaseException]) -> str - Extract non-empty CalledProcessError stderr and stdout from exc chain.
  - enrich_traceback(cls, traceback_text: str, exc: Optional[BaseException] = None) -> str - Append non-empty CalledProcessError stderr/stdout onto traceback_text.
  - format_error_block(cls, kind: str, label: str, traceback_text: str, exc: Optional[BaseException] = None, captured_output: str = '') -> str - Frame a FAIL or ERROR traceback (plus optional captured stdio) in 80-col dividers.
  - format_class_block(cls, class_name: str, entries: Sequence[Any], concise: bool = False) -> str - Render concise class summary or verbose Column-69 method block.
  - format_slowest_hotspots(cls, timings: Sequence[Tuple[str, int]], threshold_us: int = SLOW_TEST_THRESHOLD_US, limit: int = MAX_HOTSPOTS) -> str - Format <= 80-col top-N slowest test warnings exceeding threshold_us.
  - format_project_summary(cls, proj: str, test_count: int, duration_sec: float, ok: bool) -> str - Render per-project summary line mxy.{proj} : N tests in X.XXX seconds.
  - format_summary_banner(cls, ok: bool, detail: str) -> str - Render an exact 80-column '=== PASS/FAIL: ... ===' summary banner.
  - compact_failure_log(cls, raw_log: str) -> str - Omit passing classes and rows while retaining failure context.

### tasks/lib/python/mxy/tasks/TestMethodAnchorVerifier.py (528 lines, 21,054 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTestMethodAnchorVerifier.py))

- Summary: Candidate-delta AST verifier rejecting zero-assertion no-op test methods.
- WMC Imports: mxy.tasks.SymbolPatchApplier (SymbolPatchApplier)
- Class TestMethodAnchorVerifier - Inspects added or modified test methods and rejects zero-assertion stubs.
  - is_test_file_path(cls, rel_path: str) -> bool - Return True when rel_path points inside a test tree rather than lib/ext.
  - is_single_sut_enabled(cls, rel_path: str, projects_root: Optional[Path] = None, single_sut_tests: Optional[bool] = None) -> bool - Return True when single-SUT mode is forced or enabled in project.json.
  - resolve_sut_mirror_path(cls, rel_path: str, projects_root: Optional[Path] = None) -> Optional[Path] - Resolve existing 1:1 lib/ SUT mirror .py path for a Test*.py file.
  - extract_sut_method_names(cls, sut_source: str) -> Set[str] - Extract public method and function names (exact and snake_case).
  - has_meaningful_assertion(cls, fn_node: ast.AST, helper_nodes: Optional[Mapping[str, ast.AST]] = None) -> bool - Return True when fn_node executes at least one non-tautological assertion.
  - inspect_python_source(cls, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None, *, projects_root: Optional[Path] = None, single_sut_tests: Optional[bool] = None, sut_methods: Optional[Sequence[str]] = None) -> List[Dict[str, Any]] - Inspect added or modified Python test_* methods for assertions and SUT.
  - inspect_js_source(cls, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None) -> List[Dict[str, Any]] - Inspect newly added or modified JS test(...) spans for empty no-op bodies.
  - inspect_candidate_deltas(cls, rel_path: str, candidate_source: str, baseline_source: Optional[str] = None, *, projects_root: Optional[Path] = None, single_sut_tests: Optional[bool] = None, sut_methods: Optional[Sequence[str]] = None) -> List[Dict[str, Any]] - Return AST test-anchor violations on new or modified test definitions.
  - format_error_message(cls, violations: Sequence[Mapping[str, Any]]) -> Optional[str] - Format a concise self-teaching error string when no-op tests exist.

### tasks/lib/python/mxy/tasks/TestOutputStreamMux.py (351 lines, 14,825 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTestOutputStreamMux.py))

- Summary: Non-blocking subprocess pipe multiplexer with atomic class framing and sorting.
- Class TestOutputStreamMux - Multiplexes test worker pipes with atomic concise/verbose class framing.
  - emitChunk(cls, text: str, out_stream: Any, log_parts: Optional[List[str]] = None, emit_live: bool = True) -> None - Write and flush non-empty text to out_stream when live and record in log_parts.
  - renderSortedGroup(cls, states: Sequence[Dict[str, Any]], fmt_cls: Any = None) -> str - Render buffered worker lines sorted alphabetically by class and method.
  - emitLine(cls, st: Dict[str, Any], raw_line: str, fmt_cls: Any, meta_prefix: Optional[str], write_fn: Callable[[str], None], sort_classes: bool = False, mux_state: Optional[Dict[str, Any]] = None) -> None - Parse worker metadata/row counts and buffer or stream one completed line.
  - drainSelector(cls, sel: selectors.BaseSelector, states: List[Dict[str, Any]], fmt_cls: Any, meta_prefix: Optional[str], write_fn: Callable[[str], None], sort_classes: bool = False) -> None - Drain non-blocking worker pipes until EOF using incremental UTF-8 decoding.
  - multiplexSpecs(cls, specs: Sequence[Tuple[List[str], Path, Optional[Dict[str, str]]]], log_parts: Optional[List[str]] = None, emit_live: bool = True, meta_prefix: Optional[str] = None, live_stream: Optional[Any] = None, sort_classes: bool = False, section_groups: Optional[Sequence[Tuple[str, int]]] = None) -> Tuple[List[int], List[Dict[str, Any]]] - Spawn worker specs, stream or sort output, and return exit codes and metadata.

### tasks/lib/python/mxy/tasks/TicklerLoader.py (308 lines, 12,455 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTicklerLoader.py))

- Summary: Domain tickler loader merging curated JSON and Markdown ledgers into events.
- Class TicklerLoader - Loads, deduplicates, and normalizes domain ticklers into all-day events.
  - __init__(self, paths: Optional[WorkspacePaths] = None, json_path: Optional[Path] = None, md_path: Optional[Path] = None) -> None - Bind zero-CWD workspace paths and optional tickler ledger overrides.
  - parse_iso_date(cls, raw_due: Any) -> Optional[datetime.date] - Parse leading YYYY-MM-DD calendar date or return None if invalid.
  - load_json(self, path: Optional[Path] = None) -> List[Dict[str, Any]] - Parse curated_ticklers.json records into raw normalized dictionaries.
  - load_markdown(self, path: Optional[Path] = None) -> List[Dict[str, Any]] - Parse dated obligations and provenance from FUTURE_TICKLERS.md.
  - deduplicate(cls, json_items: Sequence[Mapping[str, Any]], md_items: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]] - Deduplicate ticklers by ID, preferring JSON fields with merged provenance.
  - to_event_dict(cls, item: Mapping[str, Any]) -> Optional[Dict[str, Any]] - Normalize a dated tickler record into an all-day calendar event dict.
  - load(self) -> List[Dict[str, Any]] - Load, deduplicate, and return normalized all-day tickler event dicts.

### tasks/lib/python/mxy/tasks/TodoDagScheduler.py (303 lines, 12,991 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTodoDagScheduler.py))

- Summary: Markdown checklist parser and topological DAG critical-path scheduler.
- WMC Imports: mxy.tasks.CodeValidator (CodeValidator), mxy.tasks.TaskItem (TaskItem)
- Class TodoDagScheduler - Parses TODO markdown checklists and computes start/end dates and deadline slips.
  - __init__(self, validator: Optional[CodeValidator] = None) -> None - Bind text cleaner helper.
  - is_valid_id_token(self, tok: str) -> bool - Return True if tok is a valid explicit task identifier (e.g., CORP-01).
  - parse_task_bullet(self, raw_line: str) -> Optional[Tuple[bool, str]] - Parse '- [ ] ...' or '- [x] ...'; return (is_done, body) or None.
  - extract_explicit_task_id(self, body: str) -> Optional[str] - Extract leading **[TASK-ID]**, [TASK-ID], or [TASK-ID] token if present.
  - get_existing_task_ids(self, todo_path: Path) -> Set[str] - Return set of all explicit task IDs currently in todo_path.
  - parse_todos_file(self, todo_path: Path) -> List[TaskItem] - Parse all checklist items from todo_path into TaskItem objects.
  - compute_schedule(self, tasks: List[TaskItem], today: Optional[datetime.date] = None) -> None - Mutate tasks in place with topological start/end dates, blockers, and slips.

### tasks/lib/python/mxy/tasks/TodoDashboardRenderer.py (631 lines, 29,196 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTodoDashboardRenderer.py))

- Summary: Offline inline-SVG dependency DAG, Gantt timeline, and HTML dashboard renderer.
- WMC Imports: mxy.tasks.TaskItem (TaskItem)
- Class TodoDashboardRenderer - Renders interactive offline HTML/SVG execution dashboards from scheduled TaskItems.
  - task_palette(self, task: TaskItem) -> Dict[str, str] - Return SVG fill, stroke, bar, text, and badge colors for a TaskItem state.
  - build_svg_dag(self, tasks: List[TaskItem]) -> str - Render the barycentric prerequisite dependency graph as an inline SVG string.
  - build_svg_gantt(self, tasks: List[TaskItem], today: Optional[datetime.date] = None) -> str - Render the critical-path Gantt timeline as an inline SVG string.
  - render_html_dashboard(self, tasks: List[TaskItem], source_md: Path, today: Optional[datetime.date] = None) -> str - Build complete standalone HTML document containing KPIs, DAG, Gantt, and ledger.
  - write_html_dashboard(self, tasks: List[TaskItem], out_html: Path, source_md: Path, today: Optional[datetime.date] = None) -> None - Write complete offline SVG/HTML dashboard atomically to out_html.

### tasks/lib/python/mxy/tasks/TodoIcsWriter.py (84 lines, 3,303 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTodoIcsWriter.py))

- Summary: RFC 5545 iCalendar (.ics) feed generator for scheduled open TaskItems.
- WMC Imports: mxy.tasks.TaskItem (TaskItem)
- Class TodoIcsWriter - Serializes scheduled open TaskItems into an RFC 5545 VCALENDAR file.
  - __init__(self, calendar_summary: str = '') -> None - Set calendar display name for X-WR-CALNAME.
  - ics_escape(text: str) -> str - Escape backslashes, semicolons, commas, and newlines per RFC 5545.
  - render_ics_calendar(self, tasks: List[TaskItem]) -> str - Render scheduled open tasks into an RFC 5545 CRLF-delimited calendar string.
  - write_ics_calendar(self, tasks: List[TaskItem], out_ics: Path) -> None - Write RFC 5545 calendar feed atomically to out_ics.

### tasks/lib/python/mxy/tasks/TracebackSliceExtractor.py (437 lines, 18,683 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestTracebackSliceExtractor.py))

- Summary: Headless Python unittest and Node --test traceback symbol-slice extractor.
- WMC Imports: mxy.tasks.SymbolPatchApplier (SymbolPatchApplier, SymbolSpan), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class TracebackSliceExtractor - Extracts deduplicated workspace #Symbol slices from Python and Node failure logs.
  - compute_log_memo_key(raw_log_text: str, log_sha12: Optional[str] = None, log_bytes: Optional[int] = None) -> Tuple[str, int] - Compute canonical (log_sha12, log_bytes) key for failure logs.
  - clear_memo_cache(cls) -> None - Clear the process-wide memoized traceback slice cache.
  - __init__(self, paths: WorkspacePaths, max_slices: int = DEFAULT_MAX_SLICES, max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES, max_single_slice_bytes: int = DEFAULT_MAX_SINGLE_SLICE_BYTES, max_full_span_lines: int = DEFAULT_MAX_FULL_SPAN_LINES) -> None - Bind WorkspacePaths and output slice count, line, and byte ceilings.
  - parse_workspace_frames(self, raw_log_text: str) -> List[Dict[str, Any]] - Parse and prioritize failing workspace frames from Python and Node logs.
  - extract_from_text(self, raw_log_text: str, log_sha12: Optional[str] = None, log_bytes: Optional[int] = None) -> List[Dict[str, Any]] - Extract or return memoized workspace code slices from raw_log_text.
  - format_slices_markdown(cls, slices: Sequence[Mapping[str, Any]]) -> str - Format extracted traceback slices with exact surgical PATCH target selectors.

### tasks/lib/python/mxy/tasks/VcsConfigStore.py (342 lines, 14,243 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestVcsConfigStore.py))

- Summary: VCS configuration loader, OPSEC preflight verifier, and commit synthesizer.
- Class VcsConfigStore - Loads config/vcs.json, runs OPSEC preflight, and builds commit messages.
  - __init__(self, paths: WorkspacePaths, config_path: Optional[Path] = None) -> None - Bind WorkspacePaths and optional explicit config/vcs.json override.
  - loadConfig(self) -> Dict[str, Any] - Load config/vcs.json merged over safe defaults.
  - resolveProvider(self, provider_name: Optional[str] = None, remote_override: Optional[str] = None) -> Dict[str, Any] - Resolve active VCS provider configuration and remote name.
  - isAutoSealEnabled(self) -> bool - Return True when Stage-4 completion auto-sealing is enabled.
  - isAutoFfMainEnabled(self) -> bool - Return True when clean main fast-forward is enabled by default.
  - isAutoPushEnabled(self) -> bool - Return True when Stage-4 auto-push to remote is enabled.
  - formatBranchName(self, sprint_id: str) -> str - Format canonical per-sprint branch name such as sprint/<sprint_id>.
  - scanContentOpsec(cls, rel_path: str, text: str, scan_secrets: bool = True, scan_pii: bool = True) -> List[Dict[str, str]] - Scan UTF-8 file text for high-confidence secrets or sensitive PII.
  - verifyStagedPaths(self, rel_paths: Sequence[str], deleted_paths: Sequence[str] = (), content_by_rel: Optional[Mapping[str, bytes]] = None, verifier: Optional[GitignoreHygieneVerifier] = None) -> Dict[str, Any] - Run gitignore hygiene, path policy, size cap, and secret/PII scans.
  - buildCommitMessage(cls, sprint_id: str, ledger: Optional[Mapping[str, Any]] = None, staged_paths: Sequence[str] = (), deleted_paths: Sequence[str] = (), test_receipt: Optional[Mapping[str, Any]] = None) -> str - Synthesize structured commit message with scope, batches, and tests.

### tasks/lib/python/mxy/tasks/WorkBacklogSplitter.py (543 lines, 20,892 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkBacklogSplitter.py))

- Summary: Transactional lossless splitter from WORK_BACKLOG.md into work cards.
- WMC Imports: mxy.core (workspace)
- Class WorkBacklogSplitter - Splits WORK_BACKLOG.md Sprint and Work Item sections into active cards.
  - __init__(self, projects_root: Optional[Path | str] = None, source_path: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> None - Bind zero-CWD workspace root, optional source backlog, and work dir.
  - resolveSourcePath(self, source_path: Optional[Path | str] = None) -> Path - Resolve config/local/WORK_BACKLOG.md falling back to config/.
  - resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path - Resolve target work directory defaulting to config/local/work.
  - parseBacklog(cls, raw_text: str) -> List[Dict[str, Any]] - Parse Sprint and Work Item sections preserving 100% of body prose.
  - loadSplitState(self, work_dir: Path) -> Dict[str, Any] - Load persisted split receipt state from .split_state.json.
  - planSplit(self, source_path: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, force: bool = False) -> Dict[str, Any] - Parse backlog and compute transactional create/update/skip plan.
  - split(self, mode: str = 'dry-run', force: bool = False, source_path: Optional[Path | str] = None, work_dir: Optional[Path | str] = None) -> Dict[str, Any] - Execute backlog split in dry-run, stage, or commit mode.

### tasks/lib/python/mxy/tasks/WorkCardCatalog.py (331 lines, 12,924 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkCardCatalog.py))

- Summary: Card inspection and validated creation collaborator for mxy work.
- WMC Imports: mxy.core (workspace)
- Class WorkCardCatalog - Inspects work cards and creates validated active cards atomically.
  - __init__(self, projects_root: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> None - Bind zero-CWD workspace root and optional work directory override.
  - resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path - Resolve work portfolio root defaulting to config/local/work.
  - findCard(self, work_id: str, work_dir: Optional[Path | str] = None) -> Optional[Dict[str, Any]] - Locate a card by canonical ID across active and completed trees.
  - showCard(self, work_id: str, work_dir: Optional[Path | str] = None) -> Dict[str, Any] - Load full metadata, locks, blockers, and body prose for work_id.
  - addCard(self, work_id: str, title: str, *, target_projects: Sequence[str] | str = (), priority: str = WorkCardCodec.DEFAULT_PRIORITY, modality: str = WorkCardCodec.DEFAULT_MODALITY, status: str = WorkCardCodec.DEFAULT_STATUS, after: Sequence[str] | str = (), body: str = '', goal: str = '', overwrite: bool = False, work_dir: Optional[Path | str] = None, recompile_index: bool = True) -> Dict[str, Any] - Create a validated active work card and recompile WORK_INDEX.md.
  - formatShowReport(cls, detail: Mapping[str, Any]) -> str - Render full card metadata, lock scopes, blockers, and body prose.
  - formatAddReport(cls, result: Mapping[str, Any]) -> str - Render a concise ASCII receipt for a newly created work card.

### tasks/lib/python/mxy/tasks/WorkCardCodec.py (621 lines, 22,669 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkCardCodec.py))

- Summary: Stdlib-only YAML frontmatter codec and bucket resolver for work cards.
- Class WorkCardCodec - Parses, serializes, routes, and hashes lossless Markdown work cards.
  - normalizeLf(text: str) -> str - Convert CRLF and lone CR line endings to canonical LF.
  - computeSha256(cls, text: str) -> str - Return 64-char lowercase hex SHA-256 of LF-normalized UTF-8 text.
  - normalizeId(cls, raw_id: str) -> str - Validate and normalize a safe work-card identifier token.
  - normalizeProject(cls, raw_project: str) -> str - Normalize a project slug and map legacy aliases to canonical names.
  - normalizeProjects(cls, raw_projects: Optional[Sequence[str] | str]) -> List[str] - Normalize and deduplicate project slugs while preserving order.
  - extractProjectsFromProse(cls, raw_val: str) -> List[str] - Extract canonical known project slugs from prose ignoring noise.
  - canonicalIdKeys(cls, raw_id: str) -> Tuple[str, ...] - Return normalized match keys equating METAXY- and MXY- prefixes.
  - normalizeDeps(cls, raw_after: Optional[Sequence[str] | str]) -> List[str] - Normalize and deduplicate prerequisite work IDs in order.
  - normalizeMeta(cls, raw_meta: Mapping[str, Any]) -> Dict[str, Any] - Normalize work card frontmatter fields into canonical types.
  - resolveBucketRelPath(cls, work_id: str, target_projects: Optional[Sequence[str] | str] = ()) -> str - Resolve canonical active/<project|general>/<ID>.md relative path.
  - renderFrontmatter(cls, meta: Mapping[str, Any]) -> str - Serialize normalized metadata dictionary into YAML frontmatter.
  - computeCardHash(cls, meta: Mapping[str, Any], body: str) -> str - Hash canonical frontmatter (excluding split_sha256) plus body.
  - renderCard(cls, meta: Mapping[str, Any], body: str, include_split_sha: bool = False) -> str - Render YAML frontmatter plus verbatim LF-normalized body prose.
  - parseCard(cls, raw_text: str) -> Tuple[Dict[str, Any], str] - Parse leading YAML frontmatter and return (meta, verbatim_body).
  - inferMeta(cls, raw_meta: Mapping[str, Any], body: str, rel_path: Optional[str] = None) -> Dict[str, Any] - Infer missing frontmatter fields from rel_path, heading, and bullets.

### tasks/lib/python/mxy/tasks/WorkCardLauncher.py (483 lines, 18,464 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkCardLauncher.py))

- Summary: Direct multi-lane work-card launcher for sprint, agy, and local_farm.
- WMC Imports: mxy.core (workspace)
- Class WorkCardLauncher - Dispatches work cards to ChatX sprint composer-queue or magent harness.
  - __init__(self, projects_root: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None, http_post_fn: Optional[HttpPostFn] = None, run_cmd_fn: Optional[RunCmdFn] = None) -> None - Bind zero-CWD workspace root, catalog, and injectable I/O seams.
  - buildMvipPack(self, card: Mapping[str, Any], max_bytes: int = MAX_MVIP_BYTES) -> Dict[str, Any] - Select <= max_bytes MVIP router files for card target_projects.
  - buildSprintPayload(self, card: Mapping[str, Any], max_bytes: int = MAX_MVIP_BYTES, *, same_window: bool = False, warmup_turn1: bool = False) -> Dict[str, Any] - Build /composer-queue enqueue payload with 4 Carbon MED Recon seed.
  - buildHarnessArgv(self, card: Mapping[str, Any], via: str) -> List[str] - Build zero-CWD magent harness run argv with --provider and --verify.
  - launch(self, work_id: str, via: str = 'sprint', *, dry_run: bool = False, same_window: bool = False, warmup_turn1: bool = False, bridge_url: str = DEFAULT_BRIDGE_URL, work_dir: Optional[Path | str] = None) -> Dict[str, Any] - Launch work_id via sprint, agy, or local_farm (or dry-run).
  - formatLaunchReport(cls, result: Mapping[str, Any]) -> str - Render a concise zero-backtick ASCII launch receipt or preview.

### tasks/lib/python/mxy/tasks/WorkCardReconciler.py (461 lines, 18,308 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkCardReconciler.py))

- Summary: Reconciles active work cards against completed sprints and ledgers.
- WMC Imports: mxy.core (workspace)
- Class WorkCardReconciler - Moves completed or superseded active work cards into completed/YYYY-MM/.
  - __init__(self, projects_root: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, sprints_dir: Optional[Path | str] = None, completed_doc: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None, clock_fn: Optional[Callable[[], datetime]] = None) -> None - Bind zero-CWD workspace paths, optional overrides, and clock seam.
  - resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path - Resolve work portfolio root defaulting to config/local/work.
  - resolveSprintsDir(self, sprints_dir: Optional[Path | str] = None) -> Path - Resolve SprintStateLedger directory defaulting to tasks/data/sprints.
  - resolveCompletedDoc(self, completed_doc: Optional[Path | str] = None) -> Path - Resolve config/local/WORK_COMPLETED.md falling back to config/.
  - extractMonth(cls, raw_text: Any, fallback_month: str) -> str - Extract leading YYYY-MM month token from raw_text or use fallback.
  - collectLedgerEvidence(self, sprints_dir: Optional[Path | str] = None) -> Dict[str, Dict[str, Any]] - Scan SprintStateLedger JSON files for COMPLETED and SUPERSEDED IDs.
  - parseCompletedDoc(cls, raw_text: str, fallback_month: str = '') -> Dict[str, Dict[str, Any]] - Parse WORK_COMPLETED.md headings, checkboxes, and tables safely.
  - collectEvidence(self, sprints_dir: Optional[Path | str] = None, completed_doc: Optional[Path | str] = None, complete_ids: Iterable[str] = ()) -> Tuple[Dict[str, Dict[str, Any]], Path, Path] - Merge explicit --complete IDs, SprintStateLedger, and completed doc.
  - planReconcile(self, work_dir: Optional[Path | str] = None, sprints_dir: Optional[Path | str] = None, completed_doc: Optional[Path | str] = None, complete_ids: Iterable[str] = ()) -> Dict[str, Any] - Cross-check active cards against completion sources without writing.
  - reconcile(self, mode: str = 'dry-run', work_dir: Optional[Path | str] = None, sprints_dir: Optional[Path | str] = None, completed_doc: Optional[Path | str] = None, complete_ids: Iterable[str] = ()) -> Dict[str, Any] - Execute completed-card reconciliation in dry-run or commit mode.

### tasks/lib/python/mxy/tasks/WorkExecShell.py (445 lines, 18,673 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkExecShell.py))

- Summary: Interactive /exec-queue bridge REPL for mxy work shell (alias sh).
- Class WorkExecShell - Interactive REPL attaching to 127.0.0.1:8766 /exec-queue or local store.
  - __init__(self, projects_root: Optional[Path | str] = None, bridge_url: str = DEFAULT_BRIDGE_URL, local_mode: bool = False, http_post_fn: Optional[ExecHttpPostFn] = None, store: Optional[ExecQueueStore] = None, runner: Optional[ExecRunner] = None) -> None - Bind workspace paths, bridge URL, local fallback, and HTTP seam.
  - registerParser(cls, sub: Any) -> Any - Register the shell subcommand (alias sh) on a work CLI parser.
  - dispatchAction(self, action: str, selector: Optional[str] = None, reason: str = '', include_terminal: bool = False, stdout: Optional[Any] = None) -> Dict[str, Any] - Execute list, inspect, run, send, skip, or kill via bridge or local.
  - formatHelpLines(cls) -> List[str] - Return concise <= 80-col one-keystroke help rows without backticks.
  - formatQueueLines(cls, items: Sequence[Mapping[str, Any]]) -> List[str] - Format compact queue summary lines for shell display.
  - formatInspectLines(cls, item: Mapping[str, Any]) -> List[str] - Format detailed inspection view for one [EXEC] queue card.
  - formatReceiptLines(cls, result: Mapping[str, Any]) -> List[str] - Format structured execution receipt with chat_scope and output tail.
  - handleLine(self, raw_line: str, stdout: Optional[Any] = None, stderr: Optional[Any] = None, as_json: bool = False) -> Tuple[bool, int] - Parse and dispatch one interactive REPL command line.
  - runShell(self, stdin: Optional[Any] = None, stdout: Optional[Any] = None, stderr: Optional[Any] = None, once: bool = False, include_terminal: bool = False, as_json: bool = False) -> int - Run one-shot snapshot or interactive /exec-queue approval REPL.

### tasks/lib/python/mxy/tasks/WorkIndexCompiler.py (560 lines, 21,463 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkIndexCompiler.py))

- Summary: Deterministic WORK_INDEX.md compiler and priority-weighted wave solver.
- WMC Imports: mxy.core (workspace)
- Class WorkIndexCompiler - Scans work cards, compiles WORK_INDEX.md, and solves N-slot waves.
  - __init__(self, projects_root: Optional[Path | str] = None, work_dir: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> None - Bind zero-CWD workspace paths and optional work directory override.
  - resolveWorkDir(self, work_dir: Optional[Path | str] = None) -> Path - Resolve work portfolio root defaulting to config/local/work.
  - priorityWeight(cls, raw_priority: Any) -> int - Map priority token or positive integer string to numeric weight.
  - expandLockScopes(cls, target_projects: Optional[Sequence[str] | str]) -> List[str] - Expand target projects into sorted mutex lock scopes.
  - scanCards(self, work_dir: Optional[Path | str] = None) -> Dict[str, Any] - Scan active/, completed/, and done/ card trees under work_dir.
  - evaluateReadiness(cls, active_cards: Sequence[Mapping[str, Any]], completed_ids: Iterable[str] = ()) -> List[Dict[str, Any]] - Annotate active cards with readiness state and missing blockers.
  - solveWave(cls, ready_cards: Sequence[Mapping[str, Any]], slots: int = DEFAULT_SLOTS, exclude_ids: Iterable[str] = (), include_projects: Optional[Sequence[str] | str] = None, exclude_projects: Optional[Sequence[str] | str] = None) -> Dict[str, Any] - Compute up to slots disjoint ready cards with project backfill.
  - selectNextWave(self, slots: int = DEFAULT_SLOTS, work_dir: Optional[Path | str] = None, exclude_ids: Iterable[str] = (), include_projects: Optional[Sequence[str] | str] = None, exclude_projects: Optional[Sequence[str] | str] = None) -> Dict[str, Any] - Scan work_dir and solve the next N-slot mutually disjoint wave.
  - renderIndexMarkdown(cls, scan_result: Mapping[str, Any], wave_result: Optional[Mapping[str, Any]] = None) -> str - Render a concise, token-lean, zero-backtick WORK_INDEX.md overview.
  - compileIndex(self, work_dir: Optional[Path | str] = None, output_path: Optional[Path | str] = None, write: bool = True, slots: int = DEFAULT_SLOTS) -> Dict[str, Any] - Scan active cards, solve top wave, and compile WORK_INDEX.md.

### tasks/lib/python/mxy/tasks/WorkPortfolioCli.py (726 lines, 27,466 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkPortfolioCli.py))

- Summary: Zero-CWD CLI orchestrator for work backlog splitting, indexing, and waves.
- Class WorkPortfolioCli - Implements split, index, and next subcommands for mxy work.
  - __init__(self, projects_root: Optional[Path | str] = None, environ: Optional[Mapping[str, str]] = None) -> None - Bind zero-CWD workspace root and optional environment seam.
  - buildParser(cls) -> argparse.ArgumentParser - Build backtick-free argparse parser for mxy work subcommands.
  - formatSplitReport(cls, result: Mapping[str, Any]) -> str - Format a concise ASCII summary for split results.
  - formatIndexReport(cls, result: Mapping[str, Any]) -> str - Format a concise ASCII receipt for index compilation.
  - formatWaveReport(cls, result: Mapping[str, Any]) -> str - Format a single-screen ASCII table for selected wave slots.
  - formatReconcileReport(cls, result: Mapping[str, Any]) -> str - Format a concise ASCII summary for completed-card reconciliation.
  - formatShowReport(cls, detail: Mapping[str, Any]) -> str - Format full card inspection report without backticks.
  - formatAddReport(cls, result: Mapping[str, Any]) -> str - Format concise ASCII receipt for a newly created work card.
  - formatLaunchReport(cls, result: Mapping[str, Any]) -> str - Format concise ASCII receipt or dry-run preview for card launch.
  - execute(self, args: argparse.Namespace, stdout: Optional[Any] = None, stderr: Optional[Any] = None) -> int - Dispatch parsed subcommand and emit human or JSON output.
  - runCli(cls, argv: Optional[Sequence[str]] = None, stdout: Optional[Any] = None, stderr: Optional[Any] = None, environ: Optional[Mapping[str, str]] = None) -> int - Parse argv and execute mxy work CLI returning POSIX exit code.

### tasks/lib/python/mxy/tasks/WorkspaceCliIndex.py (409 lines, 16,507 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceCliIndex.py))

- Summary: Parser and command resolver for WORKSPACE_CLI.md wrappers and Make targets.
- Class WorkspaceCliIndex - Indexes WORKSPACE_CLI.md wrappers, scripts, and Make targets.
  - __init__(self, wrappers: Mapping[str, Dict[str, Any]], root_make: Sequence[str], shared_make: Sequence[str], project_make: Mapping[str, List[str]], scripts: Mapping[str, Dict[str, Any]], source_path: Optional[Path] = None) -> None - Store parsed wrapper, Make target, and script index tables.
  - fromText(cls, text: str, source_path: Optional[Path] = None) -> 'WorkspaceCliIndex' - Parse WORKSPACE_CLI.md Markdown text into a WorkspaceCliIndex.
  - fromRoot(cls, projects_root: Path | str) -> 'WorkspaceCliIndex' - Load WORKSPACE_CLI.md from projects_root or return an empty index.
  - cleanCommand(cls, raw: str) -> str - Normalize whitespace and strip backticks and shell prompts.
  - preferredInvocation(self, script_rel: str) -> Optional[str] - Return preferred wrapper command or Invoke string for script_rel.
  - projectTargets(self, project: str) -> List[str] - Return declared project-specific Make targets for project.
  - scriptEntry(self, script_rel: str) -> Optional[Dict[str, Any]] - Return indexed script metadata for script_rel, or None.
  - matchCommands(self, target_projects: Sequence[str] = (), expected_files: Sequence[str] = (), changelog_text: str = '', manual_actions: Sequence[Mapping[str, Any]] = (), max_commands: int = 8) -> List[str] - Resolve exact deduplicated CLI and Make commands for a sprint.

### tasks/lib/python/mxy/tasks/WorkspaceDocStitcher.py (368 lines, 14,425 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceDocStitcher.py))

- Summary: Fast O(Projects) concatenating stitcher for root WORKSPACE_* Markdown docs.
- Class WorkspaceDocStitcher - Stitches root WORKSPACE_INTERFACE.md and WORKSPACE_INVENTORY.md in O(Projects).
  - __init__(self, projects_root: Path | str) -> None - Anchor stitcher at resolved PROJECTS_ROOT without Path.cwd().
  - discoverFormalProjects(self) -> List[str] - Return sorted formal sibling project directories under projects_root.
  - sanitizeMarkdown(cls, raw_text: str) -> str - Normalize LF endings and strip inline backticks and hash tokens.
  - formatCompactBytes(num_bytes: int) -> str - Format a byte count concisely as B, K, or M.
  - writeIfChanged(out_path: Path, content: str) -> Path - Write UTF-8 LF text atomically only when absent or changed on disk.
  - readProjectDoc(self, project_name: str, doc_filename: str) -> Optional[Dict[str, Any]] - Read one persisted <project>/docs/<doc_filename> with zero source parsing.
  - renderWorkspaceInterface(self, project_names: Optional[Sequence[str]] = None) -> str - Concatenate existing <project>/docs/INTERFACE.md files with deterministic TOC.
  - stitchWorkspaceInterface(self, project_names: Optional[Sequence[str]] = None) -> Path - Assemble and atomically write root WORKSPACE_INTERFACE.md.
  - renderWorkspaceInventory(self, project_names: Optional[Sequence[str]] = None) -> str - Concatenate existing <project>/docs/INVENTORY.md files with deterministic TOC.
  - stitchWorkspaceInventory(self, project_names: Optional[Sequence[str]] = None) -> Path - Assemble and atomically write root WORKSPACE_INVENTORY.md.
  - refreshAndStitch(self, targets: Optional[Sequence[str]] = None, force: bool = False, all_formal: bool = False, indexer: Optional[Any] = None, cache: Optional[Any] = None, on_project_done: Optional[Callable[[Dict[str, Any]], Any]] = None) -> Dict[str, Any] - Refresh target docs and stitch root WORKSPACE_{INTERFACE,CLI,INVENTORY}.md.

### tasks/lib/python/mxy/tasks/WorkspaceInterfaceCompactor.py (618 lines, 28,729 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceInterfaceCompactor.py))

- Summary: Lossless WORKSPACE_INTERFACE.md compactor with Legend and relative headers.
- WMC Imports: mxy.tasks.InterfaceParseCache (InterfaceParseCache)
- Class WorkspaceInterfaceCompactor - Renders compact zero-elision WORKSPACE_INTERFACE.md across projects.
  - __init__(self, projects_root: Path) -> None - Bind resolved workspace projects_root directory.
  - sanitize_text(cls, raw: str) -> str - Strip backticks, hash tokens, leading dashes, and trailing period.
  - build_legend_lines(cls, stamp: str = '') -> List[str] - Build the 4-line top Legend block for WORKSPACE_INTERFACE.md.
  - tighten_signature_defaults(cls, sig: str) -> str - Format params tightly as f(a,b=None) without spaces around '=' or ','.
  - extract_cli_version_and_summary(cls, filename: str, raw_summary: str) -> Tuple[str, str] - Extract optional version tag and clean summary for a CLI header.
  - format_relative_lib_header_path(rel_path: str, proj_name: str, is_py: bool) -> str - Format a library or extension path relative to its section base.
  - render_synced_copies_block(proj_name: str, synced_pairs: Sequence[Tuple[str, str]]) -> List[str] - Collapse Read-Only Synced Copies into 1 mapping rule line + module list.
  - summarize_py_compact(self, py_path: Path, is_lib: bool, proj_root: Path) -> List[str] - Render cached compact Markdown contract lines for one Python file.
  - summarize_js_compact(self, js_path: Path, is_lib: bool, proj_root: Path, is_ext: bool = False, is_cli: bool = False) -> List[str] - Render cached compact Markdown contract lines for one JS module.
  - render_project_section(self, project_name: str) -> List[str] - Render compact zero-elision interface lines for one formal project.
  - render_workspace_interface(self, project_names: Sequence[str]) -> str - Render the complete compacted WORKSPACE_INTERFACE.md router.

### tasks/lib/python/mxy/tasks/WorkspaceMultiRepoCommitter.py (616 lines, 25,118 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceMultiRepoCommitter.py))

- Summary: Topological, hygiene-gated multi-repo committer for mxy work commit.
- Class WorkspaceMultiRepoCommitter - Commits root first and dirty sibling repos second after hygiene checks.
  - __init__(self, projects_root: Optional[Path | str] = None, config_store: Optional[VcsConfigStore] = None, hygiene_verifier: Optional[GitignoreHygieneVerifier] = None, git_bin: Optional[str] = None, run_cmd: Optional[RunGitFn] = None, clock_fn: Optional[Callable[[], str]] = None) -> None - Bind workspace paths, OPSEC/hygiene verifiers, and git seams.
  - registerParser(cls, sub: Any) -> Any - Register the commit subcommand on a work CLI subparser.
  - discoverRepos(self, filter_projects: Sequence[str] = ()) -> List[Tuple[str, Path, str]] - Discover root '.' first followed by sorted nested sibling git repos.
  - inspectRepoDirty(self, repo_key: str, wt_dir: Path, wt_prefix: str) -> Dict[str, Any] - Collect branch and non-gitignored dirty paths for one repository.
  - checkRepoHygiene(self, plan: Mapping[str, Any]) -> List[Dict[str, str]] - Run stray-artifact, private-leak, gitignore, and OPSEC gates.
  - buildChangeId(message: str, plans: Sequence[Mapping[str, Any]], stamp: str) -> str - Mint a deterministic 40-hex Change-Id trailer for a commit wave.
  - buildCommitMessage(subject: str, change_id: str, core_commit: Optional[str] = None) -> str - Append Change-Id and optional Core-Commit trailers to subject.
  - commitAll(self, message: str = 'chore(workspace): multi-repo sync', projects: Sequence[str] = (), dry_run: bool = False, push: bool = False) -> Dict[str, Any] - Pre-gate all dirty repos fail-closed, then commit topologically.
  - formatCommitReport(cls, result: Mapping[str, Any]) -> str - Render zero-backtick ASCII summary for multi-repo commit results.

### tasks/lib/python/mxy/tasks/WorkspacePaths.py (723 lines, 34,000 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspacePaths.py) | Frozen Monolith: 0 net growth (ratchet <= 788L))

- Summary: Zero-CWD workspace path resolver, @bundle shorthand expander, and [FILE:...] sandbox.
- WMC Imports: mxy.core (workspace), mxy.tasks.GeminiChatArchiveService (GeminiChatArchiveService)
- Class WorkspacePaths - Resolves engine state dirs (tasks/data, mail/data, config/) and domain data dirs.
  - __init__(self, projects_root: Optional[Path] = None, domain_project: str = 'hcip', explicit_data_dir: Optional[str] = None, scope_id: Optional[str] = None) -> None - Initialize workspace roots anchored via __file__ unless overridden.
  - sanitize_scope_id(cls, raw_scope: Optional[str]) -> Optional[str] - Normalize a session or tab scope_id into a safe shard directory name.
  - resolve_test_scope_id(cls, chat_scope: Optional[str] = None, session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Optional[str] - Derive normalized test shard scope_id from chat_scope, session_id, or tab_id.
  - with_scope(self, scope_id: Optional[str]) -> 'WorkspacePaths' - Return a WorkspacePaths view bound to the normalized session scope_id.
  - discover_formal_projects(cls, projects_root: Path) -> List[str] - Return sorted child project names containing {bin, data, docs, lib, tests}.
  - ensure_dirs(self) -> None - Create engine and domain data directories if missing.
  - workspace_inventory_path(self) -> Path - Return unified workspace inventory path at PROJECTS_ROOT/WORKSPACE_INVENTORY.md.
  - probe_allowlist_path(self) -> Path - Return editable JSON allowlist path at config/probe/allowlist.json.
  - prompts_dir(self) -> Path - Return canonical shared prompt Markdown directory at config/prompts/.
  - partial_files_root_dir(self) -> Path - Return root multi-turn partial file directory at tasks/data/.partial_files/.
  - partial_files_dir(self) -> Path - Return active (optionally session-sharded) partial file staging directory.
  - packs_dir(self) -> Path - Return transient multi-file [ATTACH] pack directory in tasks/data/.packs/.
  - quarantine_root_dir(self) -> Path - Return root quarantine directory at tasks/data/.quarantine/.
  - quarantine_dir(self) -> Path - Return active (optionally session-sharded) quarantine directory.
  - quarantine_prev_root_dir(self) -> Path - Return root rotated previous quarantine directory at tasks/data/.quarantine.prev/.
  - quarantine_prev_dir(self) -> Path - Return rotated previous quarantine directory matching active scope_id.
  - quarantine_files_dir(self) -> Path - Return full-subpath unpacked file tree at tasks/data/.quarantine/files/.
  - quarantine_channels_path(self) -> Path - Return quarantined companion channels JSON at tasks/data/.quarantine/channels.json.
  - quarantine_errors_path(self) -> Path - Return Emacs-clickable error summary at tasks/data/.quarantine/ERRORS.txt.
  - quarantine_raw_capture_path(self) -> Path - Return verbatim failed capture archive at tasks/data/.quarantine/raw_capture.txt.
  - sync_state_path(self) -> Path - Return primary ingestion hash state file path in tasks/data/.
  - scoped_test_runs_dir(self, scope_id: Optional[str] = None) -> Path - Return sharded tasks/data/.test_runs/scope_id dir or tasks/data when unscoped.
  - last_test_output_path(self) -> Path - Return ANSI-stripped latest unit-test output log path (sharded when scoped).
  - last_test_run_path(self) -> Path - Return latest unit-test run metadata JSON path (sharded when scoped).
  - pending_sprint_launch_path(self) -> Path - Return transient CLI --sprint launch queue file in tasks/data/.
  - last_sprint_actions_path(self) -> Path - Return persisted post-sprint manual action checklist path in tasks/data/.
  - sprints_dir(self) -> Path - Return server-authoritative sprint ledger directory in tasks/data/sprints/.
  - active_sprint_path(self) -> Path - Return active session-to-sprint index JSON path in tasks/data/active_sprint.json.
  - issues_dir(self) -> Path - Return black-box diagnostic issue bundle archive directory in tasks/data/issues/.
  - latest_issue_bundle_path(self) -> Path - Return latest black-box issue bundle path in tasks/data/issues/LATEST_ISSUE.txt.
  - ui_snapshots_dir(self) -> Path - Return sanitized UI anomaly snapshot directory in tasks/data/ui_snapshots/.
  - symbol_index_path(self) -> Path - Return persisted per-symbol SHA-256 sidecar path at tasks/data/symbol_index.json.
  - quarantine_latest_pointer_path(self) -> Path - Return LATEST pointer path inside tasks/data/.quarantine/LATEST.
  - partial_latest_pointer_path(self) -> Path - Return LATEST pointer path inside tasks/data/.partial_files/LATEST.
  - scoped_partial_files_dir(self, scope_id: Optional[str] = None) -> Path - Return session-sharded .partial_files/scope_id dir or root when unscoped.
  - scoped_quarantine_dir(self, scope_id: Optional[str] = None) -> Path - Return session-sharded .quarantine/scope_id dir or root when unscoped.
  - write_latest_quarantine_scope(self, scope_id: Optional[str]) -> None - Atomically record the latest active quarantine shard ('.' for root) in LATEST.
  - resolve_latest_quarantine_scope(self) -> Optional[str] - Return active shard scope_id from LATEST (None when root or none active).
  - refresh_latest_quarantine_pointer(self) -> Optional[str] - Reconcile LATEST after promoting a shard and remove empty .quarantine root.
  - has_active_quarantine(self, scope_id: Optional[str] = None) -> bool - Return True if the specified scope (or any scope via LATEST) has quarantine data.
  - write_latest_partial_scope(self, scope_id: Optional[str]) -> None - Atomically record the latest partial-staging shard ('.' for root) in LATEST.
  - resolve_latest_partial_scope(self) -> Optional[str] - Return active partial-files shard scope_id from LATEST when pending .part.json exist.
  - resolve_latest_issue_bundle(self) -> Optional[Path] - Return LATEST_ISSUE.txt if present, else newest issue_*.txt in tasks/data/issues/.
  - legacy_sync_state_paths(self) -> List[Path] - Return fallback pre-migration sync state paths for seamless state carry-over.
  - find_manifest_path(self) -> Optional[Path] - Locate project_state.json at PROJECTS_ROOT.
  - detect_active_version(self) -> int - Detect highest integer version N across domain_*vN*.md files.
  - detect_highest_delta_id(self, active_ver: Optional[int] = None, default_prior_d: int = 205) -> int - Return highest [D###] watermark across master, llm, and addendum specs.
  - find_prior_playbook(self, active_ver: int) -> Optional[Path] - Locate highest existing domain_playbook_vK.md with K below active_ver.
  - resolve_targets(self, todo_override: Optional[str] = None, rem_override: Optional[str] = None, add_override: Optional[str] = None, json_override: Optional[str] = None) -> Dict[str, Path] - Resolve target files for TODO, REM, ADD, and JSON locked to active domain project.
  - expand_attach_shorthands(self, raw_token: str) -> Tuple[Optional[List[str]], Optional[str], Optional[str]] - Expand @bundle, @bundle_all, @data, @issue:latest, or @chat:id into path list.
  - expand_attach_shorthand(self, raw_token: str) -> Tuple[Optional[str], Optional[str], Optional[str]] - Expand @bundle:proj, @bundle_all:proj, @data:proj, @issue:latest, or @chat:id.
  - sanitize_pack_filename(cls, raw_name: Optional[str], default_name: str = 'attach_pack.txt') -> Tuple[Optional[str], Optional[str]] - Validate and normalize a leaf pack filename for tasks/data/.packs/.
  - remap_legacy_rel_path(self, rel_clean: str) -> Tuple[str, bool] - Remap deprecated pre-migration and versioned sim_*_v[N] relative paths.
  - resolve_safe_file_target(self, raw_rel_path: str) -> Tuple[Optional[Path], Optional[str]] - Validate and resolve [FILE:rel/path] inside root, overlay, or metaxy/bin.
  - format_rel(self, path: Path) -> str - Format path relative to projects_root, local overlay, or metaxy/bin.

### tasks/lib/python/mxy/tasks/WorkspaceSessionBroker.py (733 lines, 36,486 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceSessionBroker.py))

- Summary: Headless multi-session Read/Write working-set broker and compaction evidence gate.
- WMC Imports: mxy.core.workspace.AtomicFileWriter (AtomicFileWriter), mxy.tasks.GitThreeWayMerger (GitThreeWayMerger), mxy.tasks.PatchFormatRegistry (PatchFormatRegistry), mxy.tasks.SprintStateLedger (SprintStateLedger), mxy.tasks.SymbolPatchApplier (SymbolPatchApplier), mxy.tasks.WorkspacePaths (WorkspacePaths)
- Class WorkspaceSessionBroker - Tracks headless per-session Read/Write sets, symbol SHA-256s, and compaction gates.
  - __init__(self, paths: WorkspacePaths) -> None - Bind paths, lock, patch registry, merger, claims, and symbol index.
  - normalize_session_id(session_id: Optional[str] = None, tab_id: Optional[Any] = None, default_session: str = 'cli:local') -> str - Normalize transport-agnostic session_id across gemx, openclaw, farm, and cli.
  - compute_sha256_text(text: str) -> str - Compute full 64-character lowercase hex SHA-256 of LF-normalized UTF-8 text.
  - expand_write_targets(self, rel_paths: Iterable[str]) -> List[str] - Expand workspace-relative write paths to include synced @mxy/core copies.
  - refresh_file_symbols(self, rel_path: str, content_override: Optional[str] = None, persist: bool = True) -> Optional[Dict[str, Any]] - Compute or reuse cached file + per-symbol/section SHA-256 digests and cache BASE text.
  - sync_session(self, session_id: Optional[str] = None, tab_id: Optional[Any] = None, chat_scope: Optional[str] = None, sprint_id: Optional[str] = None, turn_count: Optional[int] = None, compacted: Optional[bool] = None, compacted_at_turn: Optional[int] = None, read_files: Optional[Sequence[str]] = None, planned_writes: Optional[Sequence[str]] = None, in_flight_writes: Optional[Sequence[str]] = None, batch_id: Optional[str] = None, batch_status: Optional[str] = None, line_claims: Optional[Mapping[str, Sequence[Tuple[int, int]]]] = None) -> Dict[str, Any] - Sync session compaction, batch claims, reads, and planned writes.
  - record_reads(self, session_id: Optional[str], read_specs: Sequence[str], tab_id: Optional[Any] = None, chat_scope: Optional[str] = None) -> Dict[str, Any] - Record full-file or #Symbol/#Section reads against live digests.
  - cache_served_files(self, rel_paths: Sequence[str], content_by_rel: Optional[Mapping[str, str]] = None, source_route: str = '/pack') -> Dict[str, str] - Cache served BASE file texts by SHA-256 across /pack, /read-files, and /workspace-files.
  - record_batch_checkpoint(self, sprint_id: str, batch_id: str, written_files: Sequence[str] = (), message: str = '', chat_scope: Optional[str] = None) -> Dict[str, Any] - Record a green-batch checkpoint and clear completed batch claims.
  - clear_batch_claims(self, sprint_id: Optional[str], chat_scope: Optional[str] = None, batch_id: Optional[str] = None) -> int - Clear or commute prior-batch claims owned by (sprint_id, chat_scope).
  - check_write_conflicts(self, session_id: Optional[str] = None, file_entries: Sequence[Tuple[str, Path, str]] = (), patch_entries: Sequence[Tuple[str, Path, str]] = (), base_hashes: Optional[Mapping[str, str]] = None, symbol_base_hashes: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]] - Check commuting SHA-256s, line claims, and 3-way auto-merge gates.
  - build_anchor_recovery_pack_spec(self, session_id: Optional[str] = None, touched_rel_paths: Sequence[str] = (), missing_slices: Sequence[str] = ()) -> Dict[str, Any] - Build a <= 20 KB Anchor Recovery Pack spec for compacted sessions.
  - evaluate_pre_write_evidence_gate(self, session_id: Optional[str] = None, file_entries: Sequence[Tuple[str, Path, str]] = (), patch_entries: Sequence[Tuple[str, Path, str]] = (), symbol_base_hashes: Optional[Mapping[str, str]] = None) -> Dict[str, Any] - Block blind post-compaction overwrites or patches lacking post-compaction reads.
  - record_committed_writes(self, written_rels: Sequence[str], writer_session_id: Optional[str] = None, tab_id: Optional[Any] = None) -> Dict[str, Any] - Refresh symbol_index.json incrementally for written targets and flag stale peers.
  - remove_session(self, session_id: Optional[str], tab_id: Optional[Any] = None) -> bool - Remove a closed tab or terminated agent session from the in-memory broker.
  - get_session_snapshot(self, session_id: Optional[str]) -> Dict[str, Any] - Return a JSON-serializable working-set summary for session_id.
  - get_status_summary(self, for_session_id: Optional[str] = None) -> Dict[str, Any] - Return lock-free-friendly summary counters for GET /status.

### tasks/lib/python/mxy/tasks/WorkspaceTreeScanner.py (612 lines, 25,133 bytes | Test: OK (tasks/tests/python/mxy/tasks/TestWorkspaceTreeScanner.py) | Frozen Monolith: 0 net growth (ratchet <= 790L))

- Summary: Token-concise workspace directory scanner with AST/ES6 symbol and test-parity hints.
- Class WorkspaceTreeScanner - Renders compact, high-signal project file inventories for LLM refactoring turns.
  - __init__(self, expand_caches: bool = False, include_backups: bool = False) -> None - Configure cache-directory collapsing and backup/dotfile filtering.
  - format_compact_bytes(num_bytes: int) -> str - Format byte count concisely as 512B, 14.6K, or 2.3M.
  - format_compact_mtime(mtime: float, ref_year: Optional[int] = None) -> str - Format mtime as MM-DD for current-year files or YYYY-MM for older files.
  - is_always_skipped_dir_name(cls, dir_name: str) -> bool - Return True if dir_name is VCS/build/transient state never included in inventories.
  - should_skip_file(self, path: Path) -> bool - Return True if path is OS/editor/transient/inventory/backup/bundle noise.
  - should_auto_collapse_data_subdir(self, dir_path: Path, resolved_root: Path) -> bool - Return True if dir_path is inside <proj>/data/ and has >25 files or 2-hex shard dirs.
  - detect_superseded_hints(cls, files_in_dir: Sequence[Path]) -> Dict[str, str] - Identify files superseded by a higher _v<N> sibling in the same directory.
  - check_wmc_test_parity(file_path: Path, root_dir: Path) -> Optional[str] - Return test parity marker if file_path is inside lib/*/wmc/<proj>/.
  - summarize_python_ast(text: str) -> str - Extract compact cli/class/function signature summary from Python source.
  - summarize_javascript(cls, text: str) -> str - Extract compact ES6 class, exported function, or IIFE namespace hints from JS.
  - summarize_json(cls, text: str) -> str - Extract top-level list count or dict key preview from JSON text.
  - is_text_file(self, file_path: Path) -> bool - Return True if file_path has a text extension or tracked text filename.
  - inspect_file(self, file_path: Path, root_dir: Path, superseded_hint: Optional[str] = None) -> Tuple[str, int] - Inspect a single file and return (formatted_bullet_line, size_bytes).
  - summarize_collapsed_dir(self, dir_path: Path, root_dir: Optional[Path] = None) -> Tuple[int, int] - Count (file_count, total_bytes) inside a collapsed cache directory.
  - scan(self, root_dir: Path, focus_subdirs: Optional[Sequence[str]] = None, scope_label: Optional[str] = None) -> str - Scan root_dir (or focus_subdirs beneath it) and return backtick-free, hash-free Markdown.
  - read_listfile(listfile_path: Path) -> List[str] - Parse newline-delimited file paths from listfile_path, ignoring '#' comments.
  - unwrap_metaclaw_bundle(cls, raw_text: str) -> Optional[List[Tuple[str, str]]] - If raw_text is a METACLAW bundle/pack, return flattened (rel_path, body) pairs.
  - pack_files(cls, base_dir: Path, rel_paths: Iterable[str], output_path: Path, ignore_missing: bool = False) -> Tuple[int, int, Path] - Flatten nested METACLAW bundles and pack files verbatim with SHA-256 digests.

### tasks/lib/python/mxy/tasks/web/HealthDashboardRenderer.py (273 lines, 10,929 bytes | Test: OK (tasks/tests/python/mxy/tasks/web/TestHealthDashboardRenderer.py))

- Summary: Zero-CDN port-7707 Borg health matrix HTML dashboard renderer.
- Class HealthDashboardRenderer - Renders workspace unit-test grid and MetaMedia canary health matrix.
  - renderKpiBar(cls, summary: Mapping[str, Any]) -> str - Render top-level workspace and MetaMedia canary KPI cards.
  - renderProjectGrid(cls, projects: Sequence[Mapping[str, Any]]) -> str - Render the formal workspace unit-test tile grid with sparklines.
  - renderCanaryMatrix(cls, canaries: Sequence[Mapping[str, Any]]) -> str - Render the MetaMedia extractor canary table with onset and actions.
  - renderHtml(cls, summary: Mapping[str, Any], title: str = DEFAULT_TITLE, actionz_path: str = '/actionz') -> str - Render full standalone zero-CDN HTML5 dashboard for port 7707.
  - buildHtmlResponse(cls, summary: Mapping[str, Any], head_only: bool = False, cors_headers: Optional[Mapping[str, str]] = None, title: str = DEFAULT_TITLE, actionz_path: str = '/actionz') -> Tuple[int, Dict[str, str], Iterator[bytes]] - Encode rendered dashboard HTML into an HTTP 200 GET/HEAD tuple.

### tasks/lib/python/mxy/tasks/web/HealthMatrixAssets.py (259 lines, 12,330 bytes | Test: OK (tasks/tests/python/mxy/tasks/web/TestHealthMatrixAssets.py))

- Summary: Sanitizer-safe zero-CDN HTML, CSS, SVG sparkline, and JS asset builders.
- Class HealthMatrixAssets - Builds sanitizer-safe HTML5 tags, dark CSS, SVG sparklines, and JS.
  - escape(value: object) -> str - Escape arbitrary text safely for HTML body and attribute contexts.
  - openTag(cls, name: str, attrs: Optional[Mapping[str, object]] = None) -> str - Build an opening HTML or SVG tag using chr(60)/chr(62) delimiters.
  - closeTag(cls, name: str) -> str - Build a closing HTML or SVG tag using chr(60)/chr(62) delimiters.
  - wrapTag(cls, name: str, body: str = '', attrs: Optional[Mapping[str, object]] = None) -> str - Wrap body content inside matching opening and closing tags.
  - renderSparklineSvg(cls, points: Sequence[Mapping[str, Any]], width: int = 84, height: int = 18) -> str - Render a compact 7-day inline SVG status sparkline bar strip.
  - renderCss(cls) -> str - Return dark high-contrast zero-CDN CSS for the health matrix UI.
  - renderJs(cls, actionz_path: str = '/actionz') -> str - Return zero-CDN client JS for repair-prompt copy and /actionz staging.
  - renderDocument(cls, title: str, body_html: str, actionz_path: str = '/actionz') -> str - Assemble a complete sanitizer-safe zero-CDN HTML5 document.

### tasks/lib/python/mxy/tasks/web/HealthPortalServer.py (372 lines, 15,405 bytes | Test: OK (tasks/tests/python/mxy/tasks/web/TestHealthPortalServer.py))

- Summary: Port-7707 BorgWebServer portal hosting the workspace health matrix UI.
- WMC Imports: mxy.core (web), mxy.core (workspace)
- Class HealthPortalServer - Serves port-7707 health matrix HTML, JSON APIs, and Borg endpoints.
  - __init__(self, projects_root: Optional[Path | str] = None, ledger: Optional[tasks.TestHealthLedger] = None, scheduler: Optional[tasks.ContinuousTestScheduler] = None, bridge_url: str = DEFAULT_BRIDGE_URL, cors_origin: str = '*', secret_key: Optional[str] = None, bridge_caller: Optional[BridgeCaller] = None, clock_fn: Callable[[], float] = time.time, environ: Optional[Mapping[str, str]] = None) -> None - Bind workspace root, ledger, scheduler, BorgWebServer, and seams.
  - resolvePort(cls, environ: Optional[Mapping[str, str]] = None, default_port: int = DEFAULT_PORT) -> int - Resolve listening port honoring PORT env var or default 7707.
  - discoverCanaryDomains(self) -> List[str] - Read dynamic domain keys from media/data/sites.json read-only.
  - buildSummary(self, days: int = tasks.TestHealthLedger.DEFAULT_DAYS) -> Dict[str, Any] - Compute live health summary across discovered projects and domains.
  - listActions(self) -> Dict[str, Any] - Return declarative /actionz descriptors for health portal actions.
  - executeAction(self, action_id: str, payload: Optional[Mapping[str, Any]] = None) -> Tuple[int, Dict[str, Any]] - Execute run_health_sweep or stage_repair_prompt portal actions.
  - dispatchRequest(self, method: str, raw_target: str, headers: Optional[Mapping[str, str]] = None, body: bytes = b'') -> Tuple[int, Dict[str, str], Iterator[bytes]] - Dispatch HTTP requests across dashboard, API, and Borg routes.
  - createHttpServer(self, host: str = DEFAULT_HOST, port: Optional[int] = None, bind_and_activate: bool = True) -> ThreadingHTTPServer - Create a ThreadingHTTPServer bound to this HealthPortalServer.
