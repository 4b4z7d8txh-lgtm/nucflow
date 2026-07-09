"""NucFlow API — workflow builder, schema generator, data input, KPI dashboard.

Run:  uvicorn backend.app.main:app --reload
Docs: http://localhost:8000/docs (OpenAPI, auto-generated)
UI:   http://localhost:8000/
"""

from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config_options, db, kpi, schema_gen, seed, services, workflow

app = FastAPI(
    title="NucFlow — Nuclear New-Build Workflow & Project Database Platform",
    version="1.0.0",
    description="Workflow mapping, schema-on-select project database, and "
                "real-time KPI dashboard for NPP mechanical & equipment "
                "installation.",
)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except services.ServiceError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    except workflow.ValidationError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ------------------------------------------------------------ builder

@app.get("/api/options", tags=["workflow-builder"])
def get_options():
    """Option catalog driving the wizard UI."""
    return config_options.option_catalog()


@app.post("/api/preview-definition", tags=["workflow-builder"])
def preview_definition(selections: dict = Body(...)):
    """Dry-run: build a workflow definition + map without creating a project."""
    return _handle(workflow.build_definition, selections)


class CreateProject(BaseModel):
    selections: dict
    actor: str = Field(min_length=1)


@app.post("/api/projects", status_code=201, tags=["projects"])
def create_project(body: CreateProject):
    """Create project: definition v1, migration script, generated database."""
    return _handle(services.create_project, body.selections, body.actor)


@app.get("/api/projects", tags=["projects"])
def list_projects():
    return services.list_projects()


@app.get("/api/projects/{project_id}", tags=["projects"])
def get_project(project_id: int):
    return _handle(services.get_project, project_id)


@app.get("/api/projects/{project_id}/definition", tags=["projects"])
def get_definition(project_id: int):
    return _handle(services.get_project, project_id)["definition"]


@app.get("/api/projects/{project_id}/workflow-map", tags=["workflow-builder"])
def get_workflow_map(project_id: int):
    return _handle(services.get_project, project_id)["definition"]["workflow_map"]


@app.get("/api/projects/{project_id}/migration", tags=["projects"],
         response_class=PlainTextResponse)
def get_migration_sql(project_id: int):
    """The generated DDL for the project's current workflow version."""
    definition = _handle(services.get_project, project_id)["definition"]
    return schema_gen.generate_ddl(definition)


# ------------------------------------------------------ version control

class NewVersion(BaseModel):
    selections: dict
    change_log: str = Field(min_length=1)
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/versions", status_code=201,
          tags=["configuration-control"])
def new_version(project_id: int, body: NewVersion):
    return _handle(services.new_version, project_id, body.selections,
                   body.change_log, body.actor)


@app.get("/api/projects/{project_id}/versions", tags=["configuration-control"])
def list_versions(project_id: int):
    return _handle(services.list_versions, project_id)


class Approve(BaseModel):
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/versions/{version}/approve",
          tags=["configuration-control"])
def approve_version(project_id: int, version: int, body: Approve):
    return _handle(services.approve_version, project_id, version, body.actor)


# ------------------------------------------------------------ data input

class TagIn(BaseModel):
    tag_number: str
    kks_code: str
    equipment_class: str
    wbs_code: str | None = None
    description: str | None = None
    safety_class: str = "NNS"
    seismic_category: str = "NS"
    weight_kg: float = 0
    budgeted_hours: float = 0
    location_building: str | None = None
    location_elevation: str | None = None
    location_room: str | None = None
    attributes: dict[str, str] = {}
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/tags", status_code=201, tags=["data-input"])
def create_tag(project_id: int, body: TagIn):
    return _handle(services.create_tag, project_id, body.model_dump(), body.actor)


class TransitionIn(BaseModel):
    target_state: str
    actor: str = Field(min_length=1)
    evidence_doc: str = ""
    note: str = ""
    install_pct: float | None = None


@app.post("/api/projects/{project_id}/tags/{tag_number}/transition",
          tags=["data-input"])
def transition_tag(project_id: int, tag_number: str, body: TransitionIn):
    """State-machine transition; blocked by unreleased hold points."""
    return _handle(services.transition_tag, project_id, tag_number,
                   body.target_state, body.actor, body.evidence_doc,
                   body.note, body.install_pct)


class HoldPointUpdate(BaseModel):
    status: str
    actor: str = Field(min_length=1)


@app.patch("/api/projects/{project_id}/hold-points/{hold_point_id}",
           tags=["data-input"])
def update_hold_point(project_id: int, hold_point_id: int, body: HoldPointUpdate):
    return _handle(services.update_hold_point, project_id, hold_point_id,
                   body.status, body.actor)


class RowsIn(BaseModel):
    rows: list[dict]
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/entities/{entity}", tags=["data-input"])
def insert_rows(project_id: int, entity: str, body: RowsIn):
    return _handle(services.insert_rows, project_id, entity, body.rows, body.actor)


class CsvIn(BaseModel):
    csv_text: str
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/import/{entity}", tags=["data-input"])
def import_csv(project_id: int, entity: str, body: CsvIn):
    """Bulk CSV import (batch sync from contractors, Section 9.5)."""
    return _handle(services.import_csv, project_id, entity, body.csv_text,
                   body.actor)


@app.get("/api/projects/{project_id}/entities/{entity}", tags=["data-input"])
def list_rows(project_id: int, entity: str,
              limit: int = Query(200, le=1000), offset: int = 0):
    return _handle(services.list_rows, project_id, entity, limit, offset)


# ------------------------------------------------------------ item flow

@app.get("/api/projects/{project_id}/tags/{tag_number}/timeline",
         tags=["item-flow"])
def tag_timeline(project_id: int, tag_number: str):
    """Per-item flowchart: every lifecycle stage with status
    (complete/in_progress/not_started), start/end dates, hold points and
    open blockers."""
    return _handle(services.tag_timeline, project_id, tag_number)


@app.get("/api/projects/{project_id}/flow", tags=["item-flow"])
def flow_summary(project_id: int):
    """Overall project flowchart: per-stage counts of items at / completed /
    blocked."""
    return _handle(services.flow_summary, project_id)


@app.get("/api/projects/{project_id}/flow/{state}/tags", tags=["item-flow"])
def stage_tags(project_id: int, state: str):
    """Items currently at one stage (with blockers) and items past it."""
    return _handle(services.stage_tags, project_id, state)


class BlockerIn(BaseModel):
    reason_category: str
    description: str = ""
    actor: str = Field(min_length=1)


@app.post("/api/projects/{project_id}/tags/{tag_number}/blockers",
          status_code=201, tags=["item-flow"])
def raise_blocker(project_id: int, tag_number: str, body: BlockerIn):
    """Record the current blocker for an item at its lifecycle stage."""
    return _handle(services.raise_blocker, project_id, tag_number,
                   body.reason_category, body.description, body.actor)


class BlockerClear(BaseModel):
    actor: str = Field(min_length=1)


@app.patch("/api/projects/{project_id}/blockers/{blocker_id}",
           tags=["item-flow"])
def clear_blocker(project_id: int, blocker_id: int, body: BlockerClear):
    return _handle(services.clear_blocker, project_id, blocker_id, body.actor)


# ------------------------------------------------------------ dashboard

@app.get("/api/projects/{project_id}/kpi/progress", tags=["dashboard"])
def kpi_progress(project_id: int):
    """Bottom-up roll-up: plant % -> system % (drill into tags separately)."""
    p, definition, conn = _handle(services.project_context, project_id)
    try:
        return kpi.rollup(conn, definition)
    finally:
        conn.close()


@app.get("/api/projects/{project_id}/kpi/systems/{kks}/tags", tags=["dashboard"])
def kpi_system_tags(project_id: int, kks: str):
    """Drill-down: tag-level status inside one system."""
    p, definition, conn = _handle(services.project_context, project_id)
    try:
        return kpi.system_tags(conn, definition, kks)
    finally:
        conn.close()


@app.get("/api/projects/{project_id}/kpi/dashboard", tags=["dashboard"])
def kpi_dashboard(project_id: int):
    """Single payload with every KPI category for the dashboard UI."""
    p, definition, conn = _handle(services.project_context, project_id)
    try:
        return {
            "project": {"id": p["id"], "name": p["name"],
                        "reporting_cadence":
                            definition["project"]["reporting_cadence"]},
            "progress": kpi.rollup(conn, definition),
            "schedule_cost": kpi.schedule_cost_kpis(conn),
            "procurement": kpi.procurement_kpis(conn)
                           if "procurement" in definition["entities"] else None,
            "installation": kpi.installation_kpis(conn)
                            if "installation" in definition["entities"] else None,
            "commissioning": kpi.commissioning_kpis(conn, definition),
            "quality_safety": kpi.quality_safety_kpis(conn),
            "blockers": kpi.blocker_kpis(conn),
            "state_distribution": kpi.state_distribution(conn),
            "alerts": kpi.alerts(conn, definition),
        }
    finally:
        conn.close()


# ------------------------------------------------------------ demo & UI

@app.post("/api/seed-demo", tags=["demo"])
def seed_demo():
    """Create the demo project with sample data (idempotent per name)."""
    return _handle(seed.seed_demo)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
