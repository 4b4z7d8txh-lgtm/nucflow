# NucFlow

Workflow mapping & project database platform for **nuclear new-build mechanical
& equipment installation** — from procurement through installation, testing and
commissioning to commercial operation.

NucFlow lets a project team:

1. **Build a workflow map** through a guided, option-driven wizard (reactor
   type, contract structure, scope boundary, systems, equipment classes, QA
   regime, …).
2. **Generate a relational project database from the map** (schema-on-select:
   only the tables implied by the selected phases are created), with versioned
   migration scripts.
3. **Populate it** through forms, a REST API and bulk CSV import.
4. **Track progress in a real-time KPI dashboard** — physical progress rolled
   up bottom-up from tag level, S-curve/SPI/CPI, procurement, installation,
   commissioning and quality/safety KPIs, with drill-down and exception alerts.

## Quick start

```bash
pip install -r backend/requirements.txt
uvicorn backend.app.main:app --reload
# open http://localhost:8000        → web UI
# open http://localhost:8000/docs   → interactive OpenAPI docs
```

Click **"Seed demo project"** on first launch to load a 120-tag sample project
with procurement, installation, testing, commissioning and 26 weeks of KPI
snapshot history.

Run the test suite:

```bash
python -m pytest backend/tests
```

## How it works

```
wizard selections ──► workflow definition (JSON, versioned, approval workflow)
                          │
                          ├──► visual workflow map (phases, gates, hold points)
                          ├──► migration script (migrations/<project>_vNNN.sql)
                          └──► project SQLite database (data/project_<slug>.db)
```

- **Tag-level tracking.** Every physical component is a row in `tag_register`
  with a 16-state lifecycle state machine (IFC released → PO placed → … →
  commissioned). Transitions are strictly sequential, must name an actor and
  evidence document, and are recorded in an immutable `state_transitions`
  audit log.
- **Hold & witness points.** Created automatically per tag from its safety
  classification (SC1/SC2/SC3/NNS) and the project QA regime. The server
  **blocks** any state transition past an unreleased hold point.
- **Bottom-up roll-up.** System % complete = weighted mean of its tags
  (weight = tonnes for piping/steel, man-hours for rotating equipment, count
  for valves/instruments); plant % = systems weighted by budgeted hours.
  Aggregates are never entered manually.
- **Configuration control.** Every workflow change is a new version with a
  change log; draft versions must be approved before their (additive) schema
  migration applies. All data mutations land in `audit_log`.

## Repository layout

| Path | Contents |
|---|---|
| `backend/app/config_options.py` | Wizard option catalog (phases, systems, equipment classes, QA regimes) |
| `backend/app/workflow.py` | Selections → versioned workflow definition + map graph |
| `backend/app/state_machine.py` | Tag lifecycle states, hold-point rules, transition validation |
| `backend/app/schema_gen.py` | Definition → DDL, migration scripts, schema apply |
| `backend/app/services.py` | Projects, tags, transitions, versioning, bulk import |
| `backend/app/kpi.py` | Roll-ups, S-curve/SPI/CPI, procurement/installation/quality KPIs, alerts |
| `backend/app/seed.py` | Demo project generator |
| `backend/app/main.py` | FastAPI application (REST API + serves the UI) |
| `frontend/` | Single-page UI: wizard, workflow map, data input, dashboard |
| `docs/` | Data dictionary, API guide, user guide |
| `migrations/` | Generated migration scripts (one committed as an example) |
| `data/` | Runtime SQLite databases (git-ignored) |

## Scaling notes

SQLite keeps the platform dependency-free for development and pilots; the DDL
is deliberately portable ANSI SQL so `schema_gen.py` can target
PostgreSQL/SQL Server for production volumes (50k–300k+ tags). Key access
paths (`tag_register` by system/class/state, `state_transitions` by tag/time,
`kpi_snapshots` by date) are indexed, and current-status tables are separate
from historical transaction logs so dashboard reads stay fast as history grows.
