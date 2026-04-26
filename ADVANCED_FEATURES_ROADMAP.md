# Adashi Advanced Features Blueprint

## Scope
This blueprint covers implementation of:
1. Reliability dashboard
2. Predictive assistant behavior
3. Voice upgrade pack
4. Skill marketplace
5. Real-time screen understanding
6. Multi-agent internal architecture
7. Memory 2.0 (Personal Brain)

## Current Baseline (What Exists)
- Realtime LiveKit + Gemini voice/session runtime in `agent.py`.
- Tool execution and logs already present (tool start/completion events).
- PostgreSQL memory store in `memory.py` with `memories` and `chat_history`.
- Web frontend dashboard in `frontend/src/app/page.tsx`.
- Desktop/UI automation tools and communication integrations.

## Target Architecture
1. `Agent Orchestrator` layer in backend:
- Sits above tool calls and routes work to specialist sub-agents.
- Owns policy checks, risk scoring, and approval requirements.

2. `Signal Engine` for proactive behavior:
- Ingests events from chat, tool outputs, and schedule timers.
- Produces predictions/actions with confidence score and explanation.

3. `Observability Layer`:
- Normalized event stream for latency, success/failure, retries, queue depth.
- Backed by PostgreSQL tables and optional in-memory counters.

4. `Skill Registry`:
- Declarative metadata for skills/tools with tags, permission scopes, and enabled status.
- Hot-load simple skills and validate schema before activation.

5. `Perception Layer` for screen understanding:
- Frame capture + OCR + UI-tree fusion.
- Emits semantic context objects consumed by orchestrator.

6. `Memory 2.0` model:
- Structured memory entities (Fact, Preference, Relationship, Task, Goal, Session Insight).
- Confidence, recency, source, and verification lifecycle.

## Feature Specifications

## 1) Reliability Dashboard
### Goals
- Real-time health visibility for assistant runtime.
- Diagnose failures quickly and quantify reliability.

### Backend Additions
- New table: `runtime_events`
  - `id`, `session_id`, `event_type`, `component`, `status`, `latency_ms`, `payload_json`, `created_at`.
- New table: `runtime_aggregates`
  - `window_start`, `component`, `success_rate`, `p95_latency_ms`, `error_count`, `retry_count`.
- Emit events from:
  - model connect/disconnect
  - tool start/finish/fail
  - persistence queue operations
  - audio overflow and reconnect warnings

### API Endpoints
- `GET /api/ops/health`
- `GET /api/ops/metrics?window=5m|1h|24h`
- `GET /api/ops/failures?limit=50`

### Frontend
- Add dashboard sections:
  - Uptime, success rate, tool error heatmap, p95 latency, top failure reasons.

### Acceptance
- Can identify top 3 reliability regressions in under 2 minutes.

## 2) Predictive Assistant Behavior
### Goals
- Suggest next actions before explicit prompt.
- Reduce user effort while preserving trust.

### Backend Additions
- New table: `predictive_signals`
  - `id`, `user_id`, `signal_type`, `context_json`, `score`, `created_at`.
- New table: `predicted_actions`
  - `id`, `user_id`, `action_type`, `reason`, `confidence`, `status`, `expires_at`, `created_at`.

### Logic
- Trigger windows:
  - periodic (every N mins)
  - event-driven (new unread email, unresolved WhatsApp thread, recurring routine time).
- Action policy:
  - `<0.65`: suggest only
  - `0.65-0.85`: suggest + one-click execute
  - `>0.85`: auto-execute only if action scope is LOW-RISK.

### Frontend
- "Suggested Next" panel with explainability text.
- Accept/reject/never-suggest-this controls.

### Acceptance
- At least 30% of accepted suggestions after one week without user annoyance spikes.

## 3) Voice Upgrade Pack
### Goals
- Better responsiveness, interruption quality, and natural speaking.

### Backend Additions
- Configurable voice profiles (`calm`, `executive`, `roaster`, `concise`).
- Barge-in improvements:
  - lower interruption delay
  - adaptive silence detection
  - echo suppression warmup rules.
- Speech post-processor:
  - remove filler
  - enforce concise response length caps by context.

### Metrics
- turn latency
- interruption recovery time
- transcript correction rate.

### Acceptance
- Median end-to-end voice response latency reduced by 20%.

## 4) Skill Marketplace
### Goals
- Add/remove capabilities without core code edits.

### Backend Additions
- New table: `skill_registry`
  - `skill_id`, `name`, `version`, `category`, `permissions`, `enabled`, `schema_json`, `created_at`.
- New table: `skill_installations`
  - `installation_id`, `skill_id`, `env`, `status`, `installed_at`.

### Engine
- Validate manifest schema before activation.
- Scope permissions by skill category (read-only, messaging, automation, privileged).
- Soft-disable and rollback for faulty skills.

### Frontend
- Marketplace view: discover, install, enable/disable, permission badge.

### Acceptance
- Install/disable skill in under 60 seconds without restart.

## 5) Real-time Screen Understanding
### Goals
- Understand user on-screen context and recommend relevant actions.

### Pipeline
1. Acquire frame (throttled).
2. OCR text extraction.
3. UI element map from automation tree.
4. Context synthesizer outputs `ScreenContext` object:
- app_name, active_task_guess, actionable_entities, confidence.

### Backend Additions
- New table: `screen_context_events`
  - `id`, `session_id`, `app_name`, `context_json`, `confidence`, `created_at`.

### Safety
- Exclude sensitive apps/fields by policy list.
- Never store raw screenshots by default; store structured context only.

### Acceptance
- Correct app/task inference precision > 80% on top 10 workflows.

## 6) Multi-agent Internal Architecture
### Goals
- Specialization without chaotic behavior.

### Roles
- `Supervisor`: intent decomposition and policy enforcement.
- `Comms Agent`: email/WhatsApp drafting and follow-up.
- `Ops Agent`: system and UI automation.
- `Research Agent`: web and context synthesis.
- `Memory Agent`: retrieval/writeback and consolidation.

### Orchestration
- Shared task envelope:
  - `task_id`, `goal`, `constraints`, `deadline`, `risk_level`, `owner_agent`, `status`.
- Max parallel sub-tasks per session: configurable.
- Escalation to user when risk or ambiguity high.

### Acceptance
- Complex goal completion quality improves measurably versus single-agent baseline.

## 7) Memory 2.0 (Personal Brain)
### Goals
- Long-term personalization with confidence and lifecycle management.

### Schema Additions
- New table: `memory_entities`
  - `entity_id`, `user_id`, `entity_type`, `content_json`, `confidence`, `source`, `last_verified_at`, `created_at`, `updated_at`.
- New table: `memory_links`
  - `from_entity_id`, `to_entity_id`, `relation_type`, `weight`, `created_at`.
- New table: `memory_feedback`
  - `entity_id`, `feedback_type`, `notes`, `created_at`.

### Entity Types
- Fact, Preference, Relationship, Goal, Task, Routine, Constraint.

### Lifecycle
- write
- reinforce
- decay
- verify
- archive.

### Acceptance
- Memory recall relevance and correctness improve with user feedback loop.

## Security and Guardrails (Across All Features)
- Keep action-risk tiers: LOW, MEDIUM, HIGH.
- Require explicit confirmation for HIGH risk actions.
- Add immutable audit log for decisions and tool calls.
- Preserve secret hygiene and no client-exposed sensitive keys.

## Delivery Plan
### Phase 1 (Week 1)
- Reliability dashboard backend events + frontend metrics panel.
- Memory 2.0 core tables and compatibility adapters.

### Phase 2 (Week 2)
- Predictive signals engine + suggestion UI.
- Voice upgrade pack latency and interruption tuning.

### Phase 3 (Week 3)
- Multi-agent supervisor + two specialist agents (Comms, Ops).
- Skill registry foundation and local marketplace UI.

### Phase 4 (Week 4)
- Real-time screen understanding pipeline.
- Skill install/disable workflow and policy controls.

## Success KPIs
- Tool success rate >= 97%.
- p95 tool latency reduced by 25%.
- Suggestion acceptance rate >= 30%.
- Voice interruption recovery under 1.0s median.
- Memory correction rate trend downward week-over-week.

## Risks and Mitigations
1. Over-automation risk
- Mitigation: strict risk tiers + user approvals.

2. Privacy risk from screen context
- Mitigation: structured context storage only; no raw image retention by default.

3. Complexity from multi-agent orchestration
- Mitigation: phased rollout and deterministic supervisor contracts.

4. Skill security drift
- Mitigation: signed manifests, permission scopes, and kill-switch disable.

## Immediate Next Build Order (Recommended)
1. Reliability dashboard
2. Memory 2.0
3. Predictive assistant behavior
4. Voice upgrade pack
5. Multi-agent architecture
6. Skill marketplace
7. Real-time screen understanding
