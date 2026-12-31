# Handoff Capsule: Meta(Agent) Post-5C Red-Team Verification & Closure Plan

Date: 2026-12-31
Owner: Wade Holst
Scope: Post-Sprint-5A/5B/5C full-corpus red-team audit of projects/agent and
sequential YOLO sprint orchestration prior to Step 6 (OpenClaw v2026.12.23)

## 1. Turn-by-Turn 1-Sentence Session Arc

- **Turn 1 (Baseline Step 5 Full-Corpus Audit):** Audited pre-remediation
  Meta(Agent) across 19 corpus files, cataloging P0-1..P0-7, P1-1..P1-5,
  P2-1..P2-4, and the 11-file docs/legacy/ institutional memory delta.
- **Turn 2 (3-Sprint YOLO Partition & Sprint 5A Launch):** Partitioned core
  remediation into 3 sequential ChatX YOLO sprints (5A, 5B, 5C), persisted
  handoff_20261230_agent_s5_plan.md, and launched Sprint 5A (agent-s5a-core).
- **Turn 3 (Sprint 5B Launch):** Following Sprint 5A completion, launched
  Sprint 5B (agent-s5b-svcs) covering GatewayConfigPatcher, DooD/gVisor
  sandbox hardening, LitellmRuntimePatcher, and vLLM healthchecks.
- **Turn 4 (Sprint 5C Launch):** Following Sprint 5B completion, launched
  Sprint 5C (agent-s5c-ops) covering ClawDiskManager, ConduitProber and
  ConduitAuditor, KasaTelemetry, AgentCli, and docs/legacy/ migration.
- **Turn 5 (Post-5C Gap Analysis & Re-Audit Handoff):** Identified Turn 1
  sub-items omitted from 5A..5C batch caps plus cross-sprint seam risks and
  spawned this fresh Frontier HIGH post-remediation red-team chat.

## 2. Open Objectives & Audit Mandate for Fresh Chat

- **Primary Objective 1 (Post-5C Full-Corpus Red-Team Audit):** Inspect the
  attached post-5C @bundle_all:agent corpus (and use READ/PROBE for any
  unbundled services/**, features/**, dotfiles, or git status checks) to
  verify all 5A..5C fixes on disk, catch cross-sprint seam regressions, and
  catalog all remaining P0, P1, and P2 defects with exact file paths,
  symbols/targets, and failure mechanisms.
- **Primary Objective 2 (Sequential YOLO Sprint Closure):** Partition all
  verified remaining agent findings into 1..2 bounded sequential MVIP YOLO
  sprints (agent-s5d-..., <= 5-6 batches per sprint, <= 6 expected_files and
  <= 22-24 KB per batch, 1:1 Seatbelt tests), persist a sprint plan file, and
  emit the first start_sprint_discovery true ATTACH launcher.

## 3. Prose-Locked Audit Checklist (Unclosed Items & Cross-Sprint Seams)

1. **P0-5 Docker Network Segmentation & Internal Auth:** Check whether
   crawl4ai-fetcher and browseruse-browser still share flat openclaw-network
   with unauthenticated qdrant-vectordb, neo4j-graphdb (check APOC file
   import/export flags), victorialogs-logger, and victoriametrics-tsdb,
   whether crawl4ai/browseruse still receive master ACTIVE_PROXY_KEY, and
   whether ComfyUI/VictoriaLogs/VictoriaMetrics expose unauthenticated write
   or RCE surfaces on MESH_BIND_IP.
2. **P0-1 & P0-2 Gateway/Sandbox Seam Verification:** Verify openclaw-gateway
   docker-compose.yml and patch_routing.py / GatewayConfigPatcher: confirm
   GEMINI_API_KEY is absent from gateway env while lexical_predictive.js and
   semantic_predictive.js still receive a working proxy key and base URL;
   verify nested METACLAW_WORKSPACE vs src/projects:ro vs state/agent/scratch
   mount safety; check URL ?token= vs #token= handling, tailscale serve
   side-effects in Makefile patch, and docker-dood / gVisor fail-closed rules.
3. **P0-6 SSH Host-Key & Secret Transport Completeness:** Audit every ssh,
   scp, and rsync call across bin/*.py (including cluster_exec.py,
   fetch_hardware_state.py, sync_cluster.py) and features/kasa/bin/stress.py
   to ensure zero remaining StrictHostKeyChecking=no or argv secret leaks.
4. **P1-1..P1-5 OO Granularity, Zero-CWD, & Pinning Sweep:** Verify every
   file in agent/ is < 750L (target < 680L) and every method/function is <=
   90L (including services/runners/vllm/pull_models.py 2-class-in-script
   extraction if still 561L); check remaining floating :latest tags across all
   services/**/.env.template and docker-compose*.yml files; verify zero
   Path.cwd()/PWD drift and zero legacy in-tree config paths in bin/ scripts
   (create_modelfile.py, openclaw_releases.py, parse_prompts_gem.py,
   litellm/advanced/*.py).
5. **P2 Hygiene, Deletions, & Headless Test Portability:** Verify git status
   and tracked inventory to confirm manual_actions git rm deletions from 5A
   and 5C (utterances-interests.yaml, render_templates.py, index.md.fixme,
   docs/legacy/*, docs/MANIFEST.files, newcode.py, TestMagentHarness.py,
   features/kasa/bin/test_*.py) actually ran and left zero dangling
   references in agent/Makefile, docs/CORE.files, or .MANIFEST.files.ignore;
   audit .workspace.template/agents/judge.yaml + orchestrator/*, prune unused
   packages in bin/requirements.txt, check PackageExports __init__.py files
   and 1:1 s/lib/tests/ parity, and verify make -C agent test handles
   missing node binary cleanly on headless Linux control nodes.
6. **Out-of-Repo Boundary Note:** Keep agent sprints scoped to
   target_projects ["agent"]; if core/bin/mxy_repos.py Change-Id trailers or
   root/core wmc.common doc updates are still needed, emit a separate
   lock-disjoint ["core"] sprint plan rather than mixing target_projects.

## 4. Rejected Options & Why

- **Proceeding Directly to Step 6 Without Re-Auditing Post-5C Disk State:**
  Rejected because ~5 Turn 1 sub-items were excluded from 5A..5C batch caps
  and 15+ automated batches across 45+ files carry high cross-file seam risk
  (compose env/mount wiring, dangling deleted-file refs) before layering 6
  months of OpenClaw v2026.12.23 upstream changes on top.
- **Spawning Direct MVIP Sprint Discovery Without a Full-Corpus Audit First:**
  Rejected because start_sprint_discovery true forbids attaching lib/ and
  services/ source (> 75 KB), forcing blind 12-file READ sampling instead of
  holistic verification across the entire refactored repository.

## 5. Disk Mutation & Baseline Receipt

- **Completed Sprints Prior to Rotation:** agent-s5a-core, agent-s5b-svcs,
  and agent-s5c-ops reported complete by operator.
- **Created in Current Turn:**
  tasks/data/handoffs/handoff_20261231_agent_s5_reaudit.md (apply write fence
  to disk and ensure agent bundle is fresh via make -C agent bundle before
  clicking ATTACH).

## 6. Escape Pointers & Upfront Attachment Manifest

- **Escape Pointers:** tasks/data/handoffs/handoff_20261230_agent_s5_plan.md
  (3-sprint remediation spec); tasks/data/handoffs/handoff_20261230_p7.md
  (Part 7 roadmap Steps 3..8).
- **Upfront Attachments for Re-Audit Chat:** This capsule,
  handoff_20261230_agent_s5_plan.md, AGENTS.md, gemini_web.md, Makefile,
  .Makefile.inherit, config/repos.json, and @bundle_all:agent.
