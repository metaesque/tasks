# tasks CLI & Make Target Reference

Auto-generated Zero-CWD CLI and Make target index for tasks.

## 1. Make Targets

- **make -C tasks ingest** - Ingest newest unprocessed gemini-code download from ~/Downloads (hodo)
- **make -C tasks ingest-clip** - Ingest 5-backtick capture block from system clipboard
- **make -C tasks ingest-file** - Ingest a specific capture file (pass FILE=path/to/capture.txt)
- **make -C tasks ingest-draft** - Ingest capture block and stage [JSON] Gmail reply drafts (--draft)
- **make -C tasks chatx-serve** - Launch localhost:8766 ChatX Server HTTP companion bridge with a..Z| request logs
- **make -C tasks serve** - Default project serve target delegating to chelax-serve
- **make -C tasks status** - Single-screen health report across launchd PIDs, port-8766 /status, checks, and log errors
- **make -C tasks services-install** - Install and bootstrap ChelaX Server (8766) and AudioX (8765) macOS LaunchAgents
- **make -C tasks services-uninstall** - Boot out and remove ChelaX Server and AudioX macOS LaunchAgent plists
- **make -C tasks services-status** - Probe launchctl state, HTTP bridge health, and Python code freshness
- **make -C tasks services-restart** - Kickstart immediate restart across ChelaX Server and AudioX LaunchAgents
- **make -C tasks services-logs** - Show bounded tail logs and Output paths for ChelaX Server and AudioX bridges
- **make -C tasks health-run** - Run workspace unit-test + MetaMedia canary health sweep into tasks/data/health/test_history.jsonl
- **make -C tasks health-serve** - Launch port-7707 zero-CDN Borg Health Matrix Dashboard
- **make -C tasks net-doctor** - Run VPN, IPv6 link-local, loopback, and userspace Tailscale preflight doctor
- **make -C tasks chrome** - Run preflight doctor, ensure AF_INET forwarder + PAC, and launch MetaClaw Chrome
- **make -C tasks sprint-digest** - Compile =80-col operator feature guide from recent sprints into RECENT_FEATURES.md
- **make -C tasks dashboard** - Rebuild SVG DAG/Gantt HTML dashboard, .ics feed & project_state.json without ingesting
- **make -C tasks open** - Rebuild SVG DAG/Gantt HTML dashboard and open in default browser
- **make -C tasks gcal** - Sync scheduled open tasks to dedicated secondary Google Calendar
- **make -C tasks gcal-dry** - Dry-run Google Calendar sync for open tasks and domain ticklers
- **make -C tasks normalize-addendum** - Normalize symbolic delta tags inside hcip_master_v[N]_addendum.md
- **make -C tasks work-split-dry** - Dry-run transactional split of WORK_BACKLOG.md into active work cards
- **make -C tasks work-index** - Compile active work cards into token-lean WORK_INDEX.md
- **make -C tasks work-next** - Solve and print top 4 mutually lock-disjoint ready work cards
- **Inherited (.Makefile.inherit):** help, test, index, bundle, bundle-dl, bundle-tests, scan, build, version-check, release-preflight, clean-temp, clean

## 2. CLI Entrypoints (bin/)

### tasks/bin/bump_version.py

- **Summary:** Zero-CWD per-project SemVer parity verifier and bumper.
- **Invoke:** python3 tasks/bin/bump_version.py
- **Options:**
  - version - Target X.Y.Z semantic version (mutually exclusive with --bump).
  - --projects-root - Explicit PROJECTS_ROOT directory (defaults to __file__ anchor).
  - --project SLUG - Formal project slug to check or bump (may be passed multiple times).
  - --bump - Programmatically increment patch or minor SemVer per selected project.
  - --check - Verify intra-project version parity independently per project.
  - --all-mv3 - Include present optional MV3 extensions (compactorx, audiox).
  - -q, --quiet - Suppress TextTable summary and Output: receipts.

### tasks/bin/bundle_project.py

- **Summary:** Zero-CWD CLI to generate {INTERFACE,CLI,INVENTORY}.md, workspace indexes, and bundles.
- **Invoke:** python3 tasks/bin/bundle_project.py
- **Options:**
  - projects - Project names under PROJECTS_ROOT (default: all discovered formal projects)
  - --all - Dynamically process all formal {bin,data,docs,lib,tests} sibling projects
  - --projects-root - Override PROJECTS_ROOT path
  - --interface-only - Only regenerate target INTERFACE.md, CLI.md, INVENTORY.md, and stitch WORKSPACE_INTERFACE.md...
  - --force - Force regeneration of target project docs even when source trees are unchanged
  - --no-data - Skip generating PROJ/PROJ_data.txt curated data bundles
  - --with-tests - Compatibility flag (both PROJ_bundle.txt and PROJ_bundle_all.txt are always built)
  - -d, --copy-downloads - Also copy generated bundles into ~/Downloads
  - -q, --quiet - Suppress TextTable summary and Output: receipt lines

### tasks/bin/chatx_bridge.py

- **Summary:** Zero-CWD CLI entrypoint for gemclaw-serve / gemx-bridge on 127.0.0.1:8766.
- **Invoke:** python3 tasks/bin/chatx_bridge.py
- **Options:**
  - --projects-root - Explicit path to workspace PROJECTS_ROOT (defaults to __file__ anchor).
  - --project - Default domain project slug (default: hcip).
  - --downloads-dir - Optional Downloads folder override for external METACLAW pack scanning.
  - --host - Bind host for HTTP companion bridge (default: 127.0.0.1).
  - --port - Bind port for HTTP companion bridge (default: 8766).
  - -v, --verbose - Stream verbose unit-test and probe output on the bridge console.
  - --serve - Serve the HTTP companion bridge (default action when no check flag is set).
  - --watch-code - Auto-restart bridge when watched Python files change and server is idle.
  - --no-watch-code - Disable automatic Python mtime code watchdog even under launchd.
  - --log-file - Optional bounded log file path under tasks/data/logs for rotation.
  - --capabilities - Print JSON host OS and sibling repository capabilities and exit.
  - --ping - Ping a running bridge at http://host:port/ping and return exit status.
  - --self-check - Verify HodoBridgeHandler route graph and dry-run status payload.

### tasks/bin/chatx_exec.py

- **Summary:** Zero-CWD CLI for human-only @@EXEC spans and [EXEC] queue inspection/execution.
- **Invoke:** python3 tasks/bin/chatx_exec.py
- **Options:**
  - --projects-root - Explicit path to PROJECTS_ROOT
  - --bridge-url - hodo-serve base URL
  - --template - Print a 76-col @@EXEC template
  - --list - List pending [EXEC] queue items
  - --all - Include completed/skipped items in --list
  - --show - Show [EXEC] #N or next
  - --run - Run #N and stage output
  - --send - Run #N and auto-send
  - --skip - Mark #N SKIPPED
  - --kill - Kill running #N pgroup
  - --buffer-file - Buffer file containing an @@EXEC span
  - --line - 1-based cursor line in buffer-file
  - --cmd - Explicit ad-hoc command to run
  - --cwd - Workspace-relative cwd for --cmd or --template
  - --mode - Stage or send output
  - --chat-scope - Target Gemini pathname scope
  - --tab-id - Explicit Chrome tab ID
  - --focus-browser - Focus Chrome window/tab on delivery (default keeps focus in Emacs)
  - --direct - Execute locally without HTTP bridge

### tasks/bin/chatx_git.py

- **Summary:** Zero-CWD ChelaX CLI entrypoint delegating git seal/status/log/push to wmc_git.
- **Invoke:** python3 tasks/bin/chatx_git.py
- **Options:**
  - --projects-root PROJECTS_ROOT - Explicit workspace PROJECTS_ROOT override (defaults to script anchor).
  - --json - Emit structured JSON output.
- **Subcommands:**
  - **seal** - Stage and commit only sprint-attributed paths onto sprint/ID.
    - sprint_id - Target sprint identifier to seal.
    - --dry-run - Preview attributed paths, OPSEC checks, and commit message without writing.
    - --ff-main - Fast-forward base branch when worktree is clean.
    - --no-ff-main - Disable base branch fast-forward even when enabled in config/vcs.json.
    - --provider PROVIDER - VCS provider name override.
    - --remote REMOTE - Git remote name override.
    - --extra-path EXTRA_PATH - Additional workspace-relative path to include in sprint scope.
  - **status** - Inspect active branch, VCS config, and sprint seal receipt.
    - sprint_id - Optional sprint identifier to inspect.
  - **log** - List newest-first persisted per-sprint seal receipts.
    - -n, --limit LIMIT (default: 10) - Maximum number of seal receipts to display (default: 10).
  - **push** - Run OPSEC verification and push sprint/ID to configured remote.
    - sprint_id - Sealed sprint identifier to push.
    - --confirm - Explicit confirmation gate required to execute git push.
    - --dry-run - Verify commit tree OPSEC and remote target without pushing.
    - --provider PROVIDER - VCS provider name override.
    - --remote REMOTE - Git remote name override.

### tasks/bin/chatx_prompt.py

- **Summary:** Zero-CWD CLI to extract =76-col @@PROMPT spans, switch tabs, or jump to quarantine.
- **Invoke:** python3 tasks/bin/chatx_prompt.py
- **Options:**
  - --projects-root - Explicit path to PROJECTS_ROOT
  - --bridge-url - hodo-serve base URL
  - --buffer-file - Path to buffer file containing @@PROMPT
  - --line - 1-based cursor line in buffer-file
  - --stdin - Read buffer or prompt text from stdin
  - --text - Explicit outbound prompt text
  - --template - Print a 76-col @@PROMPT template
  - --handoff - Stage ACOK Two-Step Handoff prompt
  - --list-tabs - List open Gemini Chrome tabs
  - --switch-tab - Switch active Gemini tab by #seq, id, or scope
  - --latest-quarantine - Print absolute path to newest active quarantine ERRORS.txt inside PROJECTS_ROOT
  - --mode - Stage or auto-send
  - --target - Target Gemini tab
  - --gear - Thinking gear tag (XHIGH, HIGH, MED, LOW, or NONE)
  - --model - Explicit Gemini model override (such as carbon or neon)
  - --file - Workspace file or shorthand
  - --pack-name - Optional multi-file pack name
  - --chat-scope - Target Gemini pathname scope
  - --tab-id - Explicit Chrome tab ID
  - --focus-browser - Focus Chrome window/tab on delivery (default keeps focus in Emacs)
  - --direct - Write directly to local queue store

### tasks/bin/chatx_server.py

- **Summary:** Thin deprecation forwarder delegating ChelaX Server to chatx/bin/chatx_server.py.
- **Invoke:** python3 tasks/bin/chatx_server.py
- **Options:**
  - --projects-root PROJECTS_ROOT - Explicit workspace PROJECTS_ROOT override (defaults to __file__ anchor).
  - --project PROJECT (default: hcip) - Optional domain project slug forwarded to todo plugin when installed.
  - --host HOST (default: 127.0.0.1) - Bind host for HTTP companion bridge (default: 127.0.0.1).
  - --port PORT (default: 8766) - Bind port for HTTP companion bridge (default: 8766).
  - --downloads-dir DOWNLOADS_DIR - Optional Downloads folder override for external pack scanning.
  - -v, --verbose - Enable verbose HTTP bridge request logging.
  - --serve - Serve the HTTP companion bridge on host:port.
  - --self-check - Run zero-bind route and status dry-run boot canary.
  - --diagnose - Run cross-OS ChelaX server health diagnostics.
  - --no-checks - Skip optional workspace static checks when running --diagnose.
  - --json - Emit JSON output when running --diagnose.
  - --watch-code - Compatibility flag accepted for supervised daemon invocations.
  - --no-watch-code - Disable code watching when running under legacy supervisors.

### tasks/bin/chatx_sprint.py

- **Summary:** Zero-CWD CLI to inspect, pause, complete, and sync GemX SprintStateLedger state.
- **Invoke:** python3 tasks/bin/chatx_sprint.py
- **Options:**
  - -n, --limit N - Limit output to newest N matching sprint ledgers.
  - --status STATUS - Filter sprints by status.
  - --active-only - Exclude COMPLETED and SUPERSEDED sprints.
  - --completed-on YYYY-MM-DD - Show sprints completed on exact YYYY-MM-DD date.
  - --since, --start YYYY-MM-DD - Show completed sprints finished on or after YYYY-MM-DD (alias: --start).
  - --until, --end YYYY-MM-DD - Show completed sprints finished on or before YYYY-MM-DD (alias: --end).
  - --wide - Render full untruncated sprint IDs and titles beyond 80 columns.
  - --full-id - Render full untruncated sprint IDs without 16-char elision.
  - --projects-root PATH - Explicit workspace root override.
  - --json - Emit structured JSON output.
  - --sync-scopes - Reconcile active_sprint.json chat_scopes and sessions statuses.
  - --reason REASON - Pause reason recorded in ledger.
  - --mark-batches-done - Mark remaining non-skipped batches DONE.
  - --by NEW_ID - Replacement sprint_id that supersedes OLD_ID.
  - --check - Check cached or supplied model catalog for non-blocking drift.
  - --snapshot FILE - Optional JSON snapshot file to audit instead of disk cache.
  - --slot SLOT - Optional /u/{N} account slot filter.
  - action_op - Runbook operation: list or done.
  - sprint_id - Target sprint_id (required for done; optional filter for list).
  - --pending - List only sprints with pending unverified actions.
  - --ack SPRINT_ID - Acknowledge actions for SPRINT_ID (or pair with --all).
  - --all - Acknowledge all pending sprints when paired with --ack.
  - queue_op - Queue operation: list, enqueue/add, admit, remove, or clear.
  - queue_target - Seed/manifest file path for enqueue/add, or sprint_id/queue_id for remove.
  - -f, --file FILE - Seed or manifest file path to enqueue.
  - --current-5h-pct PCT - Live 5-hour quota percentage (75 current, =80 projected).
  - --estimated-batches N - Optional estimated batch count override on enqueue.
  - --estimated-5h-pct PCT - Optional estimated 5-hour quota percentage override on enqueue.
  - --dry-run - Evaluate admission without removing from sprint_queue.json.
  - --stage-launch - Write pending_sprint_launch.json when an item is admitted.
  - --chat-scope SCOPE - Resolve sprint by chat scope.
  - --session-id SESSION - Resolve sprint by session identifier.
- **Subcommands:**
  - **list** - List recorded sprint ledgers newest-first in aligned = 80-column table.
  - **pause** - Mark a sprint PAUSED and sync active_sprint.json.
  - **complete** - Mark a sprint COMPLETED and sync active_sprint.json.
  - **supersede** - Mark OLD_ID SUPERSEDED by NEW_ID and sync active_sprint.json.
  - **models** - Audit discovered Gemini model catalog against config/model_tiers.json.
  - **actions** - List or acknowledge post-sprint operator runbook actions.
  - **queue** - Manage 80-percent-cap drain-to-completion queued sprint seeds and manifests.
  - **sync-scopes** - Reconcile active_sprint.json chat_scopes statuses.
  - **status** - Show detailed status for a sprint.

### tasks/bin/chatx_tabs.py

- **Summary:** Zero-CWD CLI entrypoint for 'chelax tabs' per-tab server telemetry.
- **Invoke:** python3 tasks/bin/chatx_tabs.py

### tasks/bin/launch_chrome.py

- **Summary:** Zero-CWD single-stack IPv4 MetaClaw Chrome launcher with silent debugger flag.
- **Invoke:** python3 tasks/bin/launch_chrome.py
- **Options:**
  - --config - Override network_coexistence.json path.
  - --chrome-bin - Explicit Google Chrome binary path.
  - --url - Initial URL to open in Chrome.
  - --user-data-dir - Optional Chrome user-data-dir.
  - --skip-preflight - Skip NetworkEgressDoctor.
  - --strict-preflight - Abort if preflight fails.
  - --no-forwarder - Skip AF_INET forwarder (DIRECT PAC).
  - --serve-forwarder - Run AF_INET forwarder foreground.
  - --dry-run - Print plan and argv without launching.
  - --json - Emit structured JSON output.

### tasks/bin/mxy_git.py

- **Summary:** Zero-CWD CLI for path-scoped per-sprint git sealing, status, log, and push.
- **Invoke:** python3 tasks/bin/mxy_git.py
- **Options:**
  - --projects-root - Explicit workspace PROJECTS_ROOT override.
  - --json - Emit structured JSON output.
  - sprint_id - Target sprint identifier to seal.
  - --dry-run - Preview attributed paths, OPSEC checks, and commit message without writing.
  - --ff-main - Fast-forward base branch when worktree is clean.
  - --no-ff-main - Disable base branch fast-forward even when enabled in config/vcs.json.
  - --provider - VCS provider name override.
  - --remote - Git remote name override.
  - --extra-path - Additional workspace-relative path to include in sprint scope.
  - -n, --limit - Maximum number of seal receipts to display (default: 10).
  - --confirm - Explicit confirmation gate required to execute git push.
- **Subcommands:**
  - **seal** - Stage and commit only sprint-attributed paths onto sprint/ID.
  - **status** - Inspect active branch, VCS config, and sprint seal receipt.
  - **log** - List newest-first persisted per-sprint seal receipts.
  - **push** - Run OPSEC verification and push sprint/ID to configured remote.

### tasks/bin/mxy_health.py

- **Summary:** Zero-CWD CLI for workspace test/canary health sweeps and port-7707 portal.
- **Invoke:** python3 tasks/bin/mxy_health.py
- **Options:**
  - --projects-root - Explicit workspace PROJECTS_ROOT override (defaults to script anchor).
  - --history-file - Optional override path for test_history.jsonl.
  - projects - Optional project filter list.
  - --canary-mode - MetaMedia canary mode (default: offline).
  - --domain - Filter MetaMedia canary domain.
  - --no-canaries - Skip MetaMedia canaries.
  - --no-record - Do not append JSONL history.
  - -q, --quiet - Suppress ProgressTable rows.
  - --json - Emit JSON result payload.
  - --days - Trailing window in days (default: 7).
  - --interval - Seconds between sweeps.
  - --max-cycles - Optional max sweep cycles.
  - --host - Bind host.
  - --port - Bind port (default: PORT env or 7707).
  - --bridge-url - Loopback ChelaX Server bridge URL (default: http://127.0.0.1:8766).
- **Subcommands:**
  - **run** - Execute one workspace + canary health sweep.
  - **summary** - Print 7-day workspace and canary health summary.
  - **loop** - Run periodic workspace + canary health sweeps.
  - **serve** - Launch port-7707 Borg Health Matrix Dashboard.

### tasks/bin/mxy_release.py

- **Summary:** Zero-CWD project version manifest, preflight delta, and release tag CLI.
- **Invoke:** python3 tasks/bin/mxy_release.py
- **Options:**
  - --projects-root - Explicit PROJECTS_ROOT directory (defaults to script anchor).
  - project - Formal project slug to verify.
  - --version - Optional expected X.Y.Z semantic version.
  - --stage - Write preflight Markdown into tasks/data/.packs/ and print receipt.
  - --strict - Exit non-zero when lockstep version parity fails.
  - --overwrite - Overwrite an existing project.json manifest.
  - version - Target X.Y.Z semantic version.
  - --create-manifest - Create PROJECT/project.json if it does not yet exist.
  - -m, --message - Annotated git tag message.
  - --confirm - Explicit human confirmation gate required to create git tags.
  - --allow-dirty - Allow tagging when scoped project files have uncommitted edits.
- **Subcommands:**
  - **check** - Verify project.json and version_targets parity.
  - **preflight** - Print git tag delta and release preflight report.
  - **init** - Initialize declarative PROJECT/project.json manifest.
  - **bump** - Atomically bump project.json and configured version targets.
  - **tag** - Cut a human-gated annotated PROJECT-vVERSION git tag.

### tasks/bin/mxy_services.py

- **Summary:** Zero-CWD CLI for MetaClaw macOS launchd bridge daemons and log inspection.
- **Invoke:** python3 tasks/bin/mxy_services.py
- **Options:**
  - services - Optional service names (gemx, audiox, or all).
  - --json - Emit structured JSON payload instead of human table output.
  - -n, --lines - Trailing log lines scanned per service for errors (default: 80).
  - --no-checks - Skip read-only check_gemx, sync_vendor, and bump_version checks.
  - -n, --lines, --limit - Max tail lines (default: 60) or max matched blocks with -g (default: 10).
  - -g, --grep REGEX - Filter transaction-grouped a|..Z| and daemon blocks matching REGEX.
  - -i, --ignore-case - Case-insensitive regex matching for -g/--grep.
  - --full - Disable middle-line condensation when using -g/--grep.
  - --project
  - --host
  - --port
  - --audio-root
  - --log-file
  - --state-file
  - --projects-root - Explicit workspace PROJECTS_ROOT override (defaults to script anchor).
  - --platform - Optional OS supervisor backend override (darwin, linux, windows).
  - --units-dir - Optional user-scope service units directory override.
  - --launch-agents-dir - Optional LaunchAgents directory override for isolated testing.
  - --logs-dir - Optional bounded daemon logs directory override.
- **Subcommands:**
  - **diagnose** - Run single-screen supervisor, port-8766, check, and log diagnostics.
  - **logs** - Print bounded daemon log tails or transaction-grouped regex search.
  - **supervise-audio** - Supervise audiox prep_interview_audio.py --serve with mtime auto-reload.

### tasks/bin/mxy_work.py

- **Summary:** Zero-CWD CLI for work backlog splitting, WORK_INDEX.md, and wave solving.
- **Invoke:** python3 tasks/bin/mxy_work.py

### tasks/bin/net_doctor.py

- **Summary:** Zero-CWD CLI for VPN/Tailscale coexistence diagnostics, PAC, and TRAMP config.
- **Invoke:** python3 tasks/bin/net_doctor.py
- **Options:**
  - --projects-root - Override PROJECTS_ROOT path.
  - --config - Override network_coexistence.json path.
  - --json - Emit structured JSON report.
  - -q, --quiet - Suppress non-JSON text output.
  - --write-pac - Write metaclaw_network.pac.
  - --direct - Use DIRECT instead of IPv4 forwarder in PAC.
  - --ssh-config - Print SSH/TRAMP ProxyCommand stanza.
  - --strict - Exit 1 when any diagnostic check fails.

### tasks/bin/run_tests.py

- **Summary:** Zero-CWD streaming unit test runner for MetaClaw Python and Node projects.
- **Invoke:** python3 tasks/bin/run_tests.py
- **Options:**
  - projects - Project names, Test*.py/Test*.js paths, ::ClassName, or bare TestClass targets (default: todo)
  - --all - Dynamically run tests across all formal sibling projects
  - -k, --keyword REGEX - Only run Python unittest methods or Node tests matching REGEX
  - --affected REL_PATH - Run only tests impacted by workspace-relative changed file path(s)
  - --slowest N - Print top N slowest test classes and methods before the summary banner
  - --projects-root - Override PROJECTS_ROOT path
  - -q, --quiet - Minimal test output
  - -v, --verbose - Verbose mode: print per-class headers, per-method timings, and captured stdio via WMC_TEST_VERBOSE=1
  - --sort-classes - Buffer worker stdout and flush classes in deterministic alphabetical order
  - --no-banner - Suppress trailing 80-col PASS/FAIL summary banner (used by parent harness)
  - --no-log - Do not overwrite tasks/data/last_test_output.txt and last_test_run.json
  - --no-env-sync - Skip stamp-gated .venv uv/pip requirements sync before running tests

### tasks/bin/scan_workspace.py

- **Summary:** scan_workspace.py (v1.5) - Token-concise workspace scanner, packer, and verifier.
- **Invoke:** python3 tasks/bin/scan_workspace.py
- **Options:**
  - subdirs - Optional subdirectories (or file paths when using --pack) to narrow focus to.
  - -r, --root - Explicit base directory to scan (defaults to current directory unless -w is set).
  - -w, --workspace
  - -o, --output - Output file for inventory scan, or destination directory when using --unpack.
  - -c, --copy - Copy generated Markdown inventory (or packed bundle) to system clipboard.
  - --expand-caches - List individual files inside cache/archive dirs (_uid_attachments, out_rfqs, etc.).
  - --all - Include dotfiles, .bak backups, and *_bundle{,_all}.txt files.
  - --pack OUT_FILE - Pack the listed file paths into a single uploadable text bundle at OUT_FILE.
  - --unpack PACK_FILE - Verify digests and unpack a METACLAW multi-file pack into -o/--output DEST_DIR.
  - --dry-run - Verify pack paths and SHA-256 digests without writing files when using --unpack.
  - --verify-only - Verify pack manifest, line/byte counts, and SHA-256 digests without unpacking.
  - -l, --listfile LIST_FILE - Read newline-delimited file paths to pack (ignores '#' comments and blank lines).
  - --ignore-missing - Skip missing or non-file paths with a stderr [SKIP] note when using --pack.
  - -q, --quiet - Suppress TextTable summary and Output: receipt when writing files.

### tasks/bin/setup_gcloud_probe_ro.py

- **Summary:** Zero-CWD CLI bootstrapper for the isolated metaclaw-probe-ro GCP service account.
- **Invoke:** python3 tasks/bin/setup_gcloud_probe_ro.py
- **Options:**
  - --host-project - GCP project hosting the metaclaw-probe-ro service account (default: holst-scripts).
  - --org-id - GCP Organization ID to grant read-only viewer roles (default: 421485013789).
  - --default-project - Default project when --project is omitted in gcloud probes (default: metarotica).
  - --admin-account - Admin gcloud account used only during one-time setup (default: admin@example.com).
  - --rotate-key - Mint a fresh sa_key.json even if one already exists locally.
  - --verify-only - Skip IAM provisioning and verify existing sa_key.json inside macOS Seatbelt.
  - --dry-run - Print planned gcloud IAM commands without executing them.

### tasks/bin/sync_todos.py

- **Summary:** sync_todos.py (v4.12) - Thin OO CLI Orchestrator for the MetaClaw todo Project.
- **Invoke:** python3 tasks/bin/sync_todos.py
- **Options:**
  - --projects-root - Explicit path to workspace/src/projects
  - --project - Domain project name (default: hcip)
  - --data-dir - Explicit override path to PROJECT/data
  - --downloads-dir - Downloads folder to scan
  - --file - Specific capture file to validate and ingest
  - --sprint - Validate a Stage-0 seed or full [SPRINT] manifest file and queue pending_sprint_launch.json
  - --issue - Record a sanitized black-box diagnostic issue bundle into tasks/data/issues/ with note
  - --clipboard - Ingest capture block from system clipboard
  - -Q, --quarantine - Validate and promote repaired files/channels from tasks/data/.quarantine/
  - --quarantine-check - Dry-run validate all files in tasks/data/.quarantine/ without promoting
  - -t, --test - Run unit tests for touched projects after ingest or quarantine promotion
  - --no-ingest - Rebuild SVG/ICS, inventories, and telemetry only
  - --serve - Run localhost HTTP companion bridge (default 127.0.0.1:8766) for gemx
  - -v, --verbose - Stream full unit-test and probe command output in --serve / --test mode
  - --host - Bind host for --serve (default: 127.0.0.1)
  - --port - Bind port for --serve (default: 8766)
  - --draft - Invoke mail/bin/dispatch_rfqs.py PROJECT draft on PROJECT/data/mail/draft_output.json
  - --draft-overwrite - Pass --overwrite when staging Gmail reply drafts via --draft
  - --stage
  - --stage-overwrite
  - --normalize-addendum - Normalize symbolic delta tags in PROJECT_master_vN_addendum.md
  - --todo-file - Override target TODO markdown path
  - --rem-file - Override target Playbook markdown path
  - --add-file - Override target Addendum markdown path
  - --json-file - Override target draft JSON output path
  - --open - Open dashboard HTML in browser
  - --no-open - Suppress browser open
  - --gcal - Sync scheduled tasks to Google Calendar
  - --gcal-dry-run - Preview Google Calendar sync counts without mutating remote events
