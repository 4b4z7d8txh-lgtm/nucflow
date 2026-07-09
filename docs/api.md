# API guide

Interactive OpenAPI documentation (try-it-out, full schemas) is auto-generated
at **`/docs`** when the server is running. This file is the narrative summary.

All request/response bodies are JSON. Mutating endpoints require an `actor`
field — it goes into the audit trail and is mandatory for nuclear traceability.
Errors return `{"detail": "<message>"}` with 400/404/409/422 status codes.

## Workflow builder

| Method & path | Purpose |
|---|---|
| `GET /api/options` | Option catalog for the wizard (phases, reactor types, systems, equipment classes, QA regimes, …) |
| `POST /api/preview-definition` | Dry-run: selections → workflow definition + map, nothing persisted |
| `POST /api/projects` | Create project: registers definition v1 (approved), writes migration script, creates the project database. Body: `{"selections": {...}, "actor": "..."}` |

Selections shape:

```json
{
  "project_name": "Unit 1",
  "reactor_type": "PWR",
  "contract_structure": "EPC",
  "scope_boundary": "nuclear_island",
  "wbs_depth": 5,
  "systems": ["JEB", "KLA", {"kks": "XYZ", "name": "Custom system"}],
  "equipment_classes": ["pump", "valve", "piping_spool"],
  "procurement_routes": {"pump": "oem_direct"},
  "contractor_model": "multi_package",
  "commissioning_approach": "system_based",
  "qa_regime": "RCC-M",
  "reporting_cadence": "weekly"
}
```

## Projects & configuration control

| Method & path | Purpose |
|---|---|
| `GET /api/projects` · `GET /api/projects/{id}` | List / fetch (includes current definition) |
| `GET /api/projects/{id}/definition` | Current workflow definition (JSON blueprint) |
| `GET /api/projects/{id}/workflow-map` | Node/edge graph for the visual map |
| `GET /api/projects/{id}/migration` | Generated DDL for the current version (text/plain) |
| `POST /api/projects/{id}/versions` | New **draft** version: `{"selections": …, "change_log": …, "actor": …}` |
| `GET /api/projects/{id}/versions` | Version history with statuses and approvals |
| `POST /api/projects/{id}/versions/{v}/approve` | Approve a draft: supersedes current version, applies additive migration |

## Data input

| Method & path | Purpose |
|---|---|
| `POST /api/projects/{id}/tags` | Create a tag; hold/witness points auto-generated from `safety_class` |
| `POST /api/projects/{id}/tags/{tag}/transition` | Advance the lifecycle state machine. Body: `{"target_state": …, "actor": …, "evidence_doc": …, "install_pct": …}`. Rejected (409) if out of sequence or blocked by an unreleased hold point |
| `PATCH /api/projects/{id}/hold-points/{hp_id}` | `{"status": "scheduled"|"witnessed"|"released", "actor": …}` |
| `POST /api/projects/{id}/entities/{entity}` | Insert rows into a whitelisted table: `{"rows": [...], "actor": …}` |
| `POST /api/projects/{id}/import/{entity}` | Bulk CSV import: `{"csv_text": "...", "actor": …}`. `tag_register` imports run through the tag pipeline (hold points generated) |
| `GET /api/projects/{id}/entities/{entity}?limit=&offset=` | Read rows (includes `hold_points`, `state_transitions`, `audit_log`) |

Insertable entities: `wbs_register`, `system_register`, `documents`,
`procurement`, `site_receipt`, `installation`, `punch_items`, `ncr`,
`testing`, `commissioning`, `kpi_snapshots` — each restricted to the
project's workflow scope and a per-entity column whitelist.

## Item flow & blockers

| Method & path | Purpose |
|---|---|
| `GET /api/projects/{id}/tags/{tag}/timeline` | Per-item flowchart data: every lifecycle stage with status (`complete` / `in_progress` / `not_started`), start/end timestamps from the transition audit trail, hold points and open blockers per stage |
| `GET /api/projects/{id}/flow` | Overall flowchart data: per-stage counts of items at it, past it, and blocked there |
| `GET /api/projects/{id}/flow/{state}/tags` | Stage occupancy: `in_progress` items (entry date + blockers) and `completed` items (completion date + current state) |
| `POST /api/projects/{id}/tags/{tag}/blockers` | Record a blocker at the item's current stage: `{"reason_category": …, "description": …, "actor": …}`. Reason must be one of the taxonomy ids from `GET /api/options` (`blocker_reasons`) |
| `PATCH /api/projects/{id}/blockers/{blocker_id}` | Clear a blocker: `{"actor": …}` (409 if already cleared) |
| `GET /api/projects/{id}/entities/blockers` | Raw blocker rows including cleared history |

The dashboard payload (`/kpi/dashboard`) includes a `blockers` section:
`open_blockers`, `blocked_tags`, `cleared_blockers`, `by_reason`, `by_state` —
and open blockers appear in `alerts` (HIGH severity for SC1/SC2 items).

## Dashboard / KPIs

| Method & path | Purpose |
|---|---|
| `GET /api/projects/{id}/kpi/dashboard` | Single payload: progress roll-up, S-curve + SPI/CPI, procurement, installation, commissioning, quality/safety, state distribution, alerts |
| `GET /api/projects/{id}/kpi/progress` | Bottom-up roll-up: plant % and per-system % |
| `GET /api/projects/{id}/kpi/systems/{kks}/tags` | Drill-down: tag-level status inside a system |

## Demo

| Method & path | Purpose |
|---|---|
| `POST /api/seed-demo` | Create the 120-tag "Demo NPP Unit 1" sample project |
