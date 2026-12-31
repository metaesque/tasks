# Handoff Capsule: Meta(Agent) Step 5 Audit & 3-Sprint Remediation Plan

Date: 2026-12-30
Owner: Wade Holst
Scope: Step 5 full-corpus P0/P1/P2 audit receipt and 3-sprint (15-batch)
automated Pre-Step-6 remediation specification for projects/agent

## 1. Turn-by-Turn 1-Sentence Session Arc

- **Turn 1 (Step 5 Full-Corpus Red-Team Audit):** Audited all 19 corpus files
  across Meta(Agent) and Metaxy governance, cataloging P0-1..P0-7, P1-1..P1-5,
  P2-1..P2-4, the 11-file docs/legacy/ institutional memory delta, and a
  dependency-ordered remediation blueprint.
- **Turn 2 (3-Sprint YOLO Partition & Sprint 5A Discovery Launch):** Re-sized
  the 7 conceptual remediation groups into 3 automated 5-batch ChatX sprints
  (5A, 5B, 5C) honoring <= 6 expected_files, <= 24 KB batch ceilings, <= 12
  Recon READs, and manual_actions git rm checkpoints.

## 2. Open User Questions & Resolved Execution Decisions

- **Resolved Execution Mode:** Execute Pre-Step-6 remediation via 3 sequential
  automated ChatX sprints (agent-s5a-core, agent-s5b-svcs, agent-s5c-ops)
  under autonomy_mode yolo and max_discovery_turns 2 rather than manual turns,
  15-batch mega-sprints, or 7 single-batch micro-sprints.
- **Cross-Repo Change-Id Sealer:** Keep agent sprints scoped strictly to
  target_projects ["agent"]; schedule core/bin/mxy_repos.py Change-Id and
  Core-Commit topological commit trailers as a lock-disjoint ["core"] sprint.

## 3. Prose-Locked Specifications, Batch Mandates & Legacy Doc Checklist

### Sprint 5A (agent-s5a-core): OPSEC, Multi-Repo Sync & Secret Hardening

- **B5A-1 (Public OPSEC Scrub & Metadata Hygiene - 6 files):**
  - Expected files: agent/services/proxies/litellm/utterances-agents.yaml,
    agent/services/proxies/litellm/utterances-tiers.yaml,
    agent/services/caches/memori/.provider.json,
    agent/services/caches/context-lakes/.provider.json, agent/.gitignore,
    agent/project.json.
  - Mandate (P0-3, P1-2, P1-5): Replace personal/NSFW/tax utterances in
    utterances-agents.yaml and personal geographic/studio prompts in
    utterances-tiers.yaml with domain-neutral engineering/ops defaults; scrub
    personal biographical strings in memori and context-lakes .provider.json;
    add openclaw_releases.md to agent/.gitignore; repoint project.json
    changelog to agent/docs/CHANGELOG.md.
- **B5A-2 (ClusterRepoPlan & Multi-Repo ClusterSyncer - 4 files):**
  - Expected files: agent/lib/python/mxy/agent/core/ClusterRepoPlan.py,
    agent/tests/python/mxy/agent/core/TestClusterRepoPlan.py,
    agent/lib/python/mxy/agent/core/ClusterSyncer.py,
    agent/tests/python/mxy/agent/core/TestClusterSyncer.py.
  - Mandate (P0-6, P1-1, P1-5): Extract ClusterRepoPlan (< 260L, methods <=
    75L) loading PROJECTS_ROOT/config/repos.json across all 12+ sibling repos
    (requiring metaxy and agent everywhere while enforcing SHA parity on all
    present sibling repos plus workspace on control) and centralizing OpenSSH
    options with StrictHostKeyChecking=accept-new. Shrink ClusterSyncer below
    500L and checkShaParity below 70L; delete the legacy utterances-agents.yaml
    git checkout hack.
- **B5A-3 (EnvInstantiator Auto-Passwords & Stdin Secret Sync - 5 files):**
  - Expected files: agent/lib/python/mxy/agent/core/EnvInstantiator.py,
    agent/tests/python/mxy/agent/core/TestEnvInstantiator.py,
    agent/bin/env_instantiate.py, agent/bin/cluster_setup.py,
    agent/bin/wizard_cluster.py.
  - Mandate (P0-6, P1-3, P1-5): Remove environ PWD fallback in
    env_instantiate.py; ensure non-interactive instantiation always mints real
    cryptographic tokens for AUTO_PASSWORD and AUTO_PASSWORD_SK via SecretStore
    (reserving dummy values strictly for teardown); add --set-stdin JSON map
    ingestion and refactor cluster_setup.py configure_env_secrets to pipe
    secrets over stdin via accept-new SSH (dropping UserKnownHostsFile
    /dev/null in cluster_setup.py and wizard_cluster.py).
- **B5A-4 (RunnerEnvSeeder Extraction & All-Service Dotenv Seeding - 4 files):**
  - Expected files: agent/lib/python/mxy/agent/core/RunnerEnvSeeder.py,
    agent/tests/python/mxy/agent/core/TestRunnerEnvSeeder.py,
    agent/lib/python/mxy/agent/core/NodeOrchestrator.py,
    agent/tests/python/mxy/agent/core/TestNodeOrchestrator.py.
  - Mandate (P0-2, P1-3, P1-5, P2-3): Extract RunnerEnvSeeder (< 280L) from
    712L NodeOrchestrator (seeding Ollama, Dual-Spark vLLM, LiteLLM, media
    runners, and a dedicated OPENCLAW_GATEWAY_TOKEN distinct from
    ACTIVE_PROXY_KEY); have NodeOrchestrator._provisionProviders instantiate
    state .env files non-interactively for EVERY mapped service so postgres,
    redis, neo4j, searxng, crawl4ai, and grafana never lack seeded passwords;
    split runner tests out of 719L TestNodeOrchestrator.py.
- **B5A-5 (Passive Make Guards, Template Tokens & ServiceProbe - 6 files):**
  - Expected files: agent/Makefile, agent/services/.Makefile.service,
    agent/services/fetchers/crawl4ai/.env.template,
    agent/services/searchers/searxng/.env.template,
    agent/lib/python/mxy/agent/services/ServiceProbe.py,
    agent/tests/python/mxy/agent/services/TestServiceProbe.py.
  - Mandate (P0-5, P1-3, P2-4): Add help, check-status, post-check-status,
    wait-healthy, verify_service, and docs to PASSIVE_SERVICE_GOALS (and
    status-local to PASSIVE_MAKE_GOALS); remove || true failure swallowing on
    apply, wait-healthy, and check-status in agent/Makefile; switch
    CRAWL4AI_API_TOKEN and SEARXNG_SECRET_KEY to change_me_to_AUTO_PASSWORD;
    fix ServiceProbe._resolveProviderDir to read plural uids from .service.json
    rather than appending 's'.
- **Sprint 5A manual_actions Checkpoint:** Run git -C agent rm -f on
  services/proxies/litellm/utterances-interests.yaml, bin/render_templates.py,
  services/gateways/openclaw/index.md.fixme, and
  services/sandboxes/docker-dood/index.md.fixme (after copying private
  overlays to METACLAW_CONFIG), delete untracked agent/openclaw_releases.md,
  and run mxy_repos.py audit --strict.

### Sprint 5B (agent-s5b-svcs): Containment, Scratch Isolation & Proxy/vLLM

- **B5B-1:** Extract GatewayConfigPatcher + TestGatewayConfigPatcher (< 340L;
  enforce dedicated OPENCLAW_GATEWAY_TOKEN with fail-closed check, provision
  isolated per-agent scratch workspaces under state/agent/scratch/ outside
  src/projects, write plugins strictly to state config_dir/extensions, set
  allowInsecureAuth false when HTTPS origin exists) + update
  .workspace.template/agents/orchestrator.yaml.
- **B5B-2:** Refactor services/gateways/openclaw/{patch_routing.py,
  auto_approve.py,docker-compose.yml,Makefile} (remove PROXY_ENV_FILE so
  GEMINI_API_KEY never enters gateway container; remove /var/run/docker.sock,
  static docker binary, and group_add 0; mount src/projects read-only plus
  state/agent/scratch read-write; replace docker kill with stop-patch-start;
  require explicit device confirmation or --approve-first in auto_approve.py).
- **B5B-3:** Harden services/sandboxes/docker-dood/{docker-compose.yml,
  Makefile} and services/sandboxes/gvisor/Makefile (network_mode none, user
  1000:1000, cap_drop ALL, no-new-privileges, read-only rootfs, mount scratch
  instead of METACLAW_WORKSPACE, delete boot pip install, verify real runsc).
- **B5B-4:** Extract LitellmRuntimePatcher + TestLitellmRuntimePatcher from
  681L services/proxies/litellm/advanced/patch_entrypoint.py with zero
  import-time side effects and all methods <= 75L.
- **B5B-5:** Update services/proxies/litellm/config.yaml (explicit master_key,
  budget_duration 30d scoped to cloud fallbacks so $0.00 local tiers never
  deadlock), services/runners/vllm/{docker-compose.yml,Makefile} (rank-aware
  healthcheck + wait-healthy:: wait-api + pinned image tag), and drop
  privileged: true from comfyui/stableaudio docker-compose.amd.yml.

### Sprint 5C (agent-s5c-ops): Storage/Conduits OO, magent CLI & Legacy Docs

- **B5C-1:** Extract ClawDiskManager + TestClawDiskManager + thin
  clawdisk_setup.py (delete recursive chmod -R 0777 / chown -R; never export
  /home/metaclaw containing ~/.config/mxy/agent/secrets or ~/.ssh; scope NFS
  exports to explicit shared subdirs and /32 node IPs from profile.json; use
  hard,noatime,timeo=150,retrans=3 and idempotent exportfs -ra).
- **B5C-2:** Decompose 1,133L bin/audit_conduits.py into ConduitProber +
  ConduitAuditor + 1:1 tests under mxy.agent.hardware (methods <= 80L,
  accept-new SSH) and slim TestHardwareRegistry.py.
- **B5C-3:** Mount AGENT_STATE_DIR read-only into fluentbit and telegraf
  compose files; point fluent-bit.conf at evacuated
  /state/agent/services/runners/ollama/ollama.log; make
  power_kasa.py:is_control_plane() fail closed to False when profile.json is
  absent; update kasa_alert.sh to query VictoriaMetrics; relocate Kasa tests
  to tests/python/ with context-safe assertions.
- **B5C-4:** Extract AgentCli + TestAgentCli (replacing TestMagentHarness.py)
  unifying magent verbs without importlib/sys.argv mutation; fix
  HarnessService.py duplicate docstring and CWD-first check; add -sTCP:LISTEN
  to ollama/Makefile and browser.py (dropping shell=True); remove userdel -r
  from ollama/install.sh; add vllm-runner to verify_shutdown.py; strip legacy
  -include .env from service Makefiles.
- **B5C-5:** Redirect DocCompiler.compileCatalog and ServiceCatalog.backupFile
  to state/agent/; reconcile features/kasa/docs/; migrate 100% of missing
  institutional memory from agent/docs/legacy/*.md into active
  agent/docs/{AGENTS,DESIGN,DECISIONS,IMPLEMENTATION,CHANGELOG}.md:
  1. JSON5 hot-reload vs bind-restart split, deterministic peer/channel
     bindings, Context Engine plugin seam, and Swarm Code Mode concurrency
     caps (from legacy/AGENTS.md).
  2. Half-duplex Wi-Fi jitter proof, per-plane NIC minimums (1G/2.5G/10G),
     4-kind storage provenance (3-2-1 QS vs RAID media vs sequential weights
     vs NVMe DB/Git), Mac Studio M5 Ultra base-SSD + local TB5 enclosure math
     and NAS/NAND quotes, deterministic bin-packing + spark1 Hanoi staging +
     jdupes/rmlint dedup, workspace-state.json setupCompletedAt onboarding
     suppression, complexity vector-space failure proof, Google 100-item
     embedding cap, LMArena 5-Arena taxonomy, multi-tenant hot-VRAM priority
     queues, and ClawRouter 14-dim heuristic evaluation (from
     legacy/ARCHITECTURE.md, anonymized for public OPSEC).
  3. Exact historical bug root causes: Strix Halo ROCm flags, Shaw Wi-Fi
     bridge UDP isolation, Telegraf UID-999 chroot paradox, VictoriaMetrics 1M
     vs 30d crash, Llama-4 start_header_id Modelfile fix, 90 GB RAM threshold
     (from legacy/CHANGELOG.md).
  4. Searcher vs Fetcher vs Browser 3-stage distinction (from legacy/DEMOS.md),
     Emacs TRAMP workflow, LogsQL/MetricsQL/telegraf --test/VNC/Funnel
     runbooks, and new-service checklist (from legacy/HOWTO.md).
  5. May 2026 rolling 5h/weekly compute-unit quota burn proof (from
     legacy/INFO.md), 4-category inference hosting taxonomy, 6 Docker
     containerization penalties, semantic-router GEMINI_API_KEY env quirk, and
     4-paradigm latency/cost table (from legacy/INSTALL.md).
  6. ghcr.io tag existence rule and mandatory Compose healthcheck rule (from
     legacy/LLM.md).
- **Sprint 5C manual_actions Checkpoint:** git -C agent rm -rf docs/legacy
  docs/MANIFEST.files bin/legacy bin/newcode.py bin/destruct.py bin/newpwd.py
  bin/check_config.sh bin/parse_prompts_oc.py
  services/proxies/litellm/advanced/upgrade_proxy.sh.

## 4. Rejected Options & Why

- **Single 15-Batch Mega-Sprint:** Rejected because Recon is capped at <= 12
  READs per turn (max 24 over 2 turns), insufficient for 35+ files, and 17+
  turns push Gemini Web past 650k tokens into YELLOW/RED KV degradation.
- **Seven Separate 1-to-2-Batch Micro-Sprints:** Rejected because 7 Recon +
  Blueprint bootstrap cycles add 14+ non-coding turns across shared core files.
- **Parallel Lock-Overlapping ATTACH Launchers on agent:** Rejected because
  AGENTS.md Section 5 forbids sequential or lock-overlapping ATTACH blocks
  targeting the same project in one turn.

## 5. Disk Mutation & Baseline Receipt

- **Created in Current Turn:** tasks/data/handoffs/handoff_20261230_agent_s5_plan.md
  (apply write fence to disk before clicking Sprint 5A ATTACH).
- **Active Repository Baselines:** metaxy@2c6b2f4, tasks@61d0e69, agent dirty=0
  on tracked logic (482.6 KB untracked agent/openclaw_releases.md flagged for
  cleanup in Sprint 5A).

## 6. Escape Pointers & MVIP Discovery Manifest

- **Escape Pointers:** Step 5 Full-Corpus Red-Team Audit (current chat Turn 1);
  tasks/data/handoffs/handoff_20261230_p7.md (@chat:705989641#Turn1-Turn16).
- **Sprint 5A/5B/5C MVIP Pack (71.2 KB <= 75 KB ceiling):** AGENTS.md,
  config/prompts/profiles/gemini_web.md, Makefile, .Makefile.inherit,
  agent/docs/AGENTS.md, agent/docs/INTERFACE.md.
