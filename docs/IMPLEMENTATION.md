# Technical Architecture (`todo` v4.10)

## 1. Directory & Module Layout

*   `tasks/bin/` — Zero-CWD CLI entrypoints:
    *   `sync_todos.py` (`hodo`): 5-backtick capture router, `-Q` /
        `--quarantine` promoter, `127.0.0.1:8766` `gemx` HTTP bridge
        (`--serve`), and DAG builder.
    *   `run_tests.py`: Isolated Python `unittest` and JS `node --test` runner
        teeing `tasks/data/last_test_output.txt` and `last_test_run.json`.
    *   `bundle_project.py`: Generates `INTERFACE.md`, `WORKSPACE_INTERFACE.md`,
        `<proj>_bundle.txt`, `<proj>_bundle_all.txt`, and `<proj>_data.txt`.
    *   `scan_workspace.py`: Token-concise workspace AST/file scanner and
        nested-bundle-flattening multi-file packer (`--pack` / `-l`).
*   `tasks/lib/python/mxy/tasks/` — Nineteen single-class modules mirrored 1:1
    under `tasks/tests/python/mxy/tasks/`: `AddendumNumberer`,
    `AtomicFileStager`, `CaptureParser`, `CodeValidator`, `GcalSyncer`,
    `GcloudProbeConfigurator`, `HodoBridgeHandler`, `InterfaceGenerator`,
    `LedgerApplier`, `ProbeRunner`, `ProjectBundler`, `QuarantineManager`,
    `SeatbeltTestRunner`, `TaskItem`, `TodoDagScheduler`,
    `TodoDashboardRenderer`, `TodoIcsWriter`, `WorkspacePaths`, and
    `WorkspaceTreeScanner`.

## 2. Engine, Config, & Domain Data Routing (`--project=<proj>`, default `hcip`)

*   `CONFIG` roots: `config/probe/allowlist.json` & `config/prompts/*.md`
*   `STATE`, `QUARANTINE`, `PACK`, & `TEST` targets:
    `tasks/data/.sync_todos_state.json`, `tasks/data/.quarantine/` (rotated to
    `.quarantine.prev/`), `tasks/data/.partial_files/`, `tasks/data/.packs/`, and
    `tasks/data/last_test_{output.txt,run.json}`
*   `JSON` target: `<proj>/data/mail/draft_output.json`
*   `TODO`, `REM`, & `ADD` targets:
    `<proj>/data/tasks/<proj>_{todo,playbook}_v<V>.md` and
    `<proj>/data/<proj>_master_v<V>_addendum.md`
