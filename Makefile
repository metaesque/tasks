PROJECT_DESC := Universal 5-backtick capture router (hodo), ChelaX Server HTTP bridge, DAG/Gantt scheduler & indexer
PROJECT_BUILD_TARGETS := dashboard

include ../.Makefile.inherit

.PHONY: ingest ingest-clip ingest-file ingest-draft serve chatx-serve \
	status services-install services-uninstall services-status services-restart services-logs \
	health-run health-serve net-doctor chrome sprint-digest dashboard open gcal gcal-dry normalize-addendum \
	work-split-dry work-index work-next

ingest: ## Ingest newest unprocessed gemini-code download from ~/Downloads (hodo)
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" $(ARGS)

ingest-clip: ## Ingest 5-backtick capture block from system clipboard
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --clipboard $(ARGS)

ingest-file: ## Ingest a specific capture file (pass FILE=path/to/capture.txt)
	@test -n "$(FILE)" || (echo "Usage: make -C todo ingest-file FILE=path/to/capture.txt" && exit 1)
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --file "$(FILE)" $(ARGS)

ingest-draft: ## Ingest capture block and stage [JSON] Gmail reply drafts (--draft)
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --draft $(ARGS)

chatx-serve: ## Launch localhost:8766 ChatX Server HTTP companion bridge with a..Z| request logs
	@$(PYTHON) "$(PROJECT_DIR)/bin/chatx_server.py" --serve $(ARGS)

serve: chatx-serve ## Default project serve target delegating to chelax-serve

status: ## Single-screen health report across launchd PIDs, port-8766 /status, checks, and log errors
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" diagnose

services-install: ## Install and bootstrap ChelaX Server (8766) and AudioX (8765) macOS LaunchAgents
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" install

services-uninstall: ## Boot out and remove ChelaX Server and AudioX macOS LaunchAgent plists
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" uninstall

services-status: ## Probe launchctl state, HTTP bridge health, and Python code freshness
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" status

services-restart: ## Kickstart immediate restart across ChelaX Server and AudioX LaunchAgents
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" restart

services-logs: ## Show bounded tail logs and Output paths for ChelaX Server and AudioX bridges
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_services.py" logs

health-run: ## Run workspace unit-test + MetaMedia canary health sweep into tasks/data/health/test_history.jsonl
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_health.py" run

health-serve: ## Launch port-7707 zero-CDN Borg Health Matrix Dashboard
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_health.py" serve

net-doctor: ## Run VPN, IPv6 link-local, loopback, and userspace Tailscale preflight doctor
	@$(PYTHON) "$(PROJECT_DIR)/bin/net_doctor.py" --write-pac

chrome: ## Run preflight doctor, ensure AF_INET forwarder + PAC, and launch MetaClaw Chrome
	@$(PYTHON) "$(PROJECT_DIR)/bin/launch_chrome.py"

sprint-digest: ## Compile <=80-col operator feature guide from recent sprints into RECENT_FEATURES.md
	@$(PYTHON) "$(PROJECT_DIR)/bin/chatx_sprint.py" digest --write

dashboard: ## Rebuild SVG DAG/Gantt HTML dashboard, .ics feed & project_state.json without ingesting
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --no-ingest $(ARGS)

open: ## Rebuild SVG DAG/Gantt HTML dashboard and open in default browser
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --no-ingest --open $(ARGS)

gcal: ## Sync scheduled open tasks to dedicated secondary Google Calendar
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --no-ingest --gcal $(ARGS)

gcal-dry: ## Dry-run Google Calendar sync for open tasks and domain ticklers
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --no-ingest --gcal --gcal-dry-run

normalize-addendum: ## Normalize symbolic delta tags inside hcip_master_v[N]_addendum.md
	@$(PYTHON) "$(PROJECT_DIR)/bin/sync_todos.py" --no-ingest --normalize-addendum $(ARGS)

work-split-dry: ## Dry-run transactional split of WORK_BACKLOG.md into active work cards
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_work.py" split --dry-run

work-index: ## Compile active work cards into token-lean WORK_INDEX.md
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_work.py" index

work-next: ## Solve and print top 4 mutually lock-disjoint ready work cards
	@$(PYTHON) "$(PROJECT_DIR)/bin/mxy_work.py" next --slots 4
