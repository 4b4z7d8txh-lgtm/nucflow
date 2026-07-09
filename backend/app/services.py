"""Application services: project lifecycle, tag operations, transitions,
versioning/approval, and bulk import."""

import csv
import io
import json
import sqlite3

from . import db, kpi, schema_gen, workflow
from . import state_machine as sm


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- projects

def create_project(selections: dict, actor: str) -> dict:
    """Build workflow definition, register project v1, generate DB + migration."""
    definition = workflow.build_definition(selections)
    slug = schema_gen.slugify(definition["project"]["name"])
    meta = db.meta_conn()
    try:
        cur = meta.execute(
            "INSERT INTO projects (name, slug) VALUES (?, ?)",
            (definition["project"]["name"], slug))
        project_id = cur.lastrowid
        meta.execute(
            "INSERT INTO workflow_versions (project_id, version, definition, "
            "change_log, status, created_by) VALUES (?,?,?,?,?,?)",
            (project_id, 1, json.dumps(definition), "Initial workflow definition",
             "approved", actor))
        meta.commit()
    except sqlite3.IntegrityError:
        raise ServiceError(f"Project '{definition['project']['name']}' already exists", 409)
    finally:
        meta.close()

    migration = schema_gen.write_migration(definition, 1, db.MIGRATIONS_DIR)
    conn = db.new_project_conn(slug)
    schema_gen.apply_schema(conn, definition)
    db.audit(conn, actor, "create_project", "projects", slug,
             f"v1 schema applied; migration {migration.name}")
    conn.commit()
    conn.close()
    return {"project_id": project_id, "slug": slug, "version": 1,
            "migration": migration.name, "definition": definition}


def list_projects() -> list[dict]:
    meta = db.meta_conn()
    rows = meta.execute(
        "SELECT id, name, slug, created_at, current_version FROM projects "
        "ORDER BY id").fetchall()
    meta.close()
    return [dict(r) for r in rows]


def get_project(project_id: int) -> dict:
    meta = db.meta_conn()
    row = meta.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        meta.close()
        raise ServiceError(f"Project {project_id} not found", 404)
    definition = db.load_definition(meta, project_id, row["current_version"])
    meta.close()
    return dict(row) | {"definition": definition}


def project_context(project_id: int) -> tuple[dict, dict, sqlite3.Connection]:
    """(project row, current definition, open project-db connection)."""
    p = get_project(project_id)
    return p, p["definition"], db.project_conn(p["slug"])


def new_version(project_id: int, selections: dict, change_log: str, actor: str) -> dict:
    """Create a new workflow version (draft) — configuration control."""
    p = get_project(project_id)
    definition = workflow.build_definition(selections)
    if schema_gen.slugify(definition["project"]["name"]) != p["slug"]:
        raise ServiceError("Project name in selections must match existing project")
    meta = db.meta_conn()
    version = p["current_version"] + 1
    meta.execute(
        "INSERT INTO workflow_versions (project_id, version, definition, "
        "change_log, status, created_by) VALUES (?,?,?,?,?,?)",
        (project_id, version, json.dumps(definition), change_log, "draft", actor))
    meta.commit()
    meta.close()
    return {"project_id": project_id, "version": version, "status": "draft"}


def approve_version(project_id: int, version: int, actor: str) -> dict:
    """Approve a draft version: supersede current, apply schema additions."""
    p = get_project(project_id)
    meta = db.meta_conn()
    row = meta.execute(
        "SELECT status, definition FROM workflow_versions WHERE project_id=? AND version=?",
        (project_id, version)).fetchone()
    if row is None:
        meta.close()
        raise ServiceError("Version not found", 404)
    if row["status"] != "draft":
        meta.close()
        raise ServiceError(f"Version is '{row['status']}', only drafts can be approved")
    definition = json.loads(row["definition"])
    meta.execute(
        "UPDATE workflow_versions SET status='superseded' WHERE project_id=? "
        "AND version=? ", (project_id, p["current_version"]))
    meta.execute(
        "UPDATE workflow_versions SET status='approved', approved_by=?, "
        "approved_at=datetime('now') WHERE project_id=? AND version=?",
        (actor, project_id, version))
    meta.execute("UPDATE projects SET current_version=? WHERE id=?",
                 (version, project_id))
    meta.commit()
    meta.close()

    migration = schema_gen.write_migration(definition, version, db.MIGRATIONS_DIR)
    conn = db.project_conn(p["slug"])
    schema_gen.apply_schema(conn, definition)  # additive: CREATE IF NOT EXISTS
    db.audit(conn, actor, "approve_version", "workflow_versions",
             f"v{version}", f"migration {migration.name}")
    conn.commit()
    conn.close()
    return {"project_id": project_id, "version": version, "status": "approved",
            "migration": migration.name}


def list_versions(project_id: int) -> list[dict]:
    get_project(project_id)
    meta = db.meta_conn()
    rows = meta.execute(
        "SELECT version, change_log, status, created_by, created_at, "
        "approved_by, approved_at FROM workflow_versions WHERE project_id=? "
        "ORDER BY version", (project_id,)).fetchall()
    meta.close()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- tags

def create_tag(project_id: int, payload: dict, actor: str) -> dict:
    p, definition, conn = project_context(project_id)
    class_ids = {c["id"] for c in definition["equipment_classes"]}
    system_ids = {s["kks"] for s in definition["systems"]}
    if payload.get("equipment_class") not in class_ids:
        conn.close()
        raise ServiceError(
            f"Equipment class '{payload.get('equipment_class')}' is not in "
            f"this project's workflow (configured: {sorted(class_ids)})")
    if payload.get("kks_code") not in system_ids:
        conn.close()
        raise ServiceError(
            f"System '{payload.get('kks_code')}' is not in this project's workflow")
    try:
        _insert_tag(conn, definition, payload, actor)
        conn.commit()
    except sqlite3.IntegrityError as e:
        raise ServiceError(f"Tag insert failed: {e}", 409)
    finally:
        conn.close()
    return {"tag_number": payload["tag_number"], "status": "created"}


def _insert_tag(conn, definition, payload: dict, actor: str) -> None:
    """Insert a tag plus its auto-generated hold points and attributes."""
    safety = payload.get("safety_class", "NNS")
    conn.execute(
        "INSERT INTO tag_register (tag_number, kks_code, wbs_code, "
        "equipment_class, description, safety_class, seismic_category, "
        "weight_kg, budgeted_hours, location_building, location_elevation, "
        "location_room) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (payload["tag_number"], payload["kks_code"], payload.get("wbs_code"),
         payload["equipment_class"], payload.get("description"),
         safety, payload.get("seismic_category", "NS"),
         float(payload.get("weight_kg") or 0),
         float(payload.get("budgeted_hours") or 0),
         payload.get("location_building"), payload.get("location_elevation"),
         payload.get("location_room")))
    # Auto-generate hold/witness points from safety classification (9.4/9.6)
    for rule in definition["hold_point_rules"].get(safety, []):
        conn.execute(
            "INSERT INTO hold_points (tag_number, state_gate, hold_type, description) "
            "VALUES (?,?,?,?)",
            (payload["tag_number"], rule["state_gate"], rule["hold_type"],
             rule["description"]))
    for name, value in (payload.get("attributes") or {}).items():
        conn.execute(
            "INSERT INTO tag_attributes (tag_number, attr_name, attr_value) "
            "VALUES (?,?,?)", (payload["tag_number"], name, str(value)))
    db.audit(conn, actor, "create", "tag_register", payload["tag_number"], "")


def transition_tag(project_id: int, tag_number: str, target_state: str,
                   actor: str, evidence_doc: str = "", note: str = "",
                   install_pct: float | None = None) -> dict:
    """Advance a tag through its lifecycle, enforcing order and hold points."""
    p, definition, conn = project_context(project_id)
    try:
        row = conn.execute(
            "SELECT current_state FROM tag_register WHERE tag_number=?",
            (tag_number,)).fetchone()
        if row is None:
            raise ServiceError(f"Tag '{tag_number}' not found", 404)
        hold_points = [dict(r) for r in conn.execute(
            "SELECT state_gate, hold_type, status, description FROM hold_points "
            "WHERE tag_number=? AND status != 'released'", (tag_number,))]
        try:
            sm.validate_transition(row["current_state"], target_state,
                                   definition["lifecycle_states"], hold_points)
        except sm.TransitionError as e:
            raise ServiceError(str(e), 409)
        if not actor:
            raise ServiceError("Transition requires an 'actor' for the audit trail")

        conn.execute(
            "UPDATE tag_register SET current_state=?, updated_at=datetime('now')"
            + (", install_pct=?" if install_pct is not None else "")
            + " WHERE tag_number=?",
            ((target_state, install_pct, tag_number) if install_pct is not None
             else (target_state, tag_number)))
        conn.execute(
            "INSERT INTO state_transitions (tag_number, from_state, to_state, "
            "actor, evidence_doc, note) VALUES (?,?,?,?,?,?)",
            (tag_number, row["current_state"], target_state, actor,
             evidence_doc, note))
        db.audit(conn, actor, "transition", "tag_register", tag_number,
                 f"{row['current_state']} -> {target_state}")
        conn.commit()
    finally:
        conn.close()
    return {"tag_number": tag_number, "current_state": target_state}


def update_hold_point(project_id: int, hold_point_id: int, status: str,
                      actor: str) -> dict:
    if status not in ("open", "scheduled", "witnessed", "released"):
        raise ServiceError(f"Invalid hold point status: {status}")
    p, definition, conn = project_context(project_id)
    try:
        row = conn.execute("SELECT id FROM hold_points WHERE id=?",
                           (hold_point_id,)).fetchone()
        if row is None:
            raise ServiceError("Hold point not found", 404)
        if status == "released":
            conn.execute(
                "UPDATE hold_points SET status=?, released_by=?, "
                "released_date=datetime('now') WHERE id=?",
                (status, actor, hold_point_id))
        else:
            conn.execute("UPDATE hold_points SET status=? WHERE id=?",
                         (status, hold_point_id))
        db.audit(conn, actor, "hold_point_update", "hold_points",
                 str(hold_point_id), status)
        conn.commit()
    finally:
        conn.close()
    return {"id": hold_point_id, "status": status}


# ---------------------------------------------------------------- blockers

def raise_blocker(project_id: int, tag_number: str, reason_category: str,
                  description: str, actor: str) -> dict:
    """Record why an item cannot advance from its current lifecycle step."""
    from .config_options import BLOCKER_REASONS
    if reason_category not in {r["id"] for r in BLOCKER_REASONS}:
        raise ServiceError(f"Unknown blocker reason: '{reason_category}'")
    p, definition, conn = project_context(project_id)
    try:
        row = conn.execute(
            "SELECT current_state FROM tag_register WHERE tag_number=?",
            (tag_number,)).fetchone()
        if row is None:
            raise ServiceError(f"Tag '{tag_number}' not found", 404)
        state = row["current_state"] or "not_started"
        cur = conn.execute(
            "INSERT INTO blockers (tag_number, state, reason_category, "
            "description, raised_by) VALUES (?,?,?,?,?)",
            (tag_number, state, reason_category, description, actor))
        db.audit(conn, actor, "raise_blocker", "blockers", str(cur.lastrowid),
                 f"{tag_number} at {state}: {reason_category}")
        conn.commit()
        return {"id": cur.lastrowid, "tag_number": tag_number, "state": state,
                "reason_category": reason_category, "status": "open"}
    finally:
        conn.close()


def clear_blocker(project_id: int, blocker_id: int, actor: str) -> dict:
    p, definition, conn = project_context(project_id)
    try:
        row = conn.execute("SELECT status FROM blockers WHERE id=?",
                           (blocker_id,)).fetchone()
        if row is None:
            raise ServiceError("Blocker not found", 404)
        if row["status"] == "cleared":
            raise ServiceError("Blocker is already cleared", 409)
        conn.execute(
            "UPDATE blockers SET status='cleared', cleared_by=?, "
            "cleared_date=datetime('now') WHERE id=?", (actor, blocker_id))
        db.audit(conn, actor, "clear_blocker", "blockers", str(blocker_id), "")
        conn.commit()
    finally:
        conn.close()
    return {"id": blocker_id, "status": "cleared"}


# ---------------------------------------------------------------- item flow

def tag_timeline(project_id: int, tag_number: str) -> dict:
    """Complete lifecycle flowchart for one item: every applicable stage with
    status (complete / in_progress / not_started), start/end dates from the
    transition audit trail, plus hold points and open blockers per stage."""
    p, definition, conn = project_context(project_id)
    try:
        tag = conn.execute(
            "SELECT tag_number, kks_code, equipment_class, safety_class, "
            "description, current_state, install_pct FROM tag_register "
            "WHERE tag_number=?", (tag_number,)).fetchone()
        if tag is None:
            raise ServiceError(f"Tag '{tag_number}' not found", 404)
        states = definition["lifecycle_states"]
        entered = {}  # state -> (date, actor, evidence) of transition INTO it
        for r in conn.execute(
                "SELECT to_state, transitioned_at, actor, evidence_doc "
                "FROM state_transitions WHERE tag_number=? "
                "ORDER BY transitioned_at, id", (tag_number,)):
            entered.setdefault(r["to_state"],
                               (r["transitioned_at"], r["actor"], r["evidence_doc"]))
        hold_points = {}
        for r in conn.execute(
                "SELECT state_gate, hold_type, status, description "
                "FROM hold_points WHERE tag_number=?", (tag_number,)):
            hold_points.setdefault(r["state_gate"], []).append(dict(r))
        open_blockers = [dict(r) for r in conn.execute(
            "SELECT id, state, reason_category, description, raised_by, "
            "raised_date FROM blockers WHERE tag_number=? AND status='open'",
            (tag_number,))]

        cur_idx = states.index(tag["current_state"]) \
            if tag["current_state"] in states else -1
        labels = dict((sid, name) for sid, name, _ in sm.LIFECYCLE_STATES)
        steps = []
        for i, sid in enumerate(states):
            start = entered.get(sid)
            nxt = entered.get(states[i + 1]) if i + 1 < len(states) else None
            status = ("complete" if i < cur_idx
                      else "in_progress" if i == cur_idx else "not_started")
            steps.append({
                "state": sid,
                "label": labels.get(sid, sid),
                "status": status,
                "started_at": start[0] if start else None,
                "started_by": start[1] if start else None,
                "evidence_doc": start[2] if start else None,
                "finished_at": nxt[0] if (nxt and status == "complete") else None,
                "hold_points": hold_points.get(sid, []),
                "blockers": [b for b in open_blockers if b["state"] == sid],
            })
        return {"tag": dict(tag), "steps": steps,
                "open_blockers": open_blockers}
    finally:
        conn.close()


def flow_summary(project_id: int) -> dict:
    """Overall project flowchart: per lifecycle stage, how many items are
    currently at it, have completed it, and are blocked there."""
    p, definition, conn = project_context(project_id)
    try:
        states = definition["lifecycle_states"]
        idx = {s: i for i, s in enumerate(states)}
        at = [0] * len(states)
        completed = [0] * len(states)
        not_started = 0
        for r in conn.execute(
                "SELECT current_state, COUNT(*) AS n FROM tag_register "
                "GROUP BY current_state"):
            i = idx.get(r["current_state"])
            if i is None:
                not_started += r["n"]
                continue
            at[i] += r["n"]
            for j in range(i):
                completed[j] += r["n"]
        blocked = {s: 0 for s in states}
        blocked["not_started"] = 0
        for r in conn.execute(
                "SELECT b.state, COUNT(DISTINCT b.tag_number) AS n FROM blockers b "
                "WHERE b.status='open' GROUP BY b.state"):
            if r["state"] in blocked:
                blocked[r["state"]] += r["n"]
        labels = dict((sid, name) for sid, name, _ in sm.LIFECYCLE_STATES)
        total = conn.execute("SELECT COUNT(*) FROM tag_register").fetchone()[0]
        return {
            "total_tags": total,
            "not_started": {"count": not_started,
                            "blocked": blocked["not_started"]},
            "stages": [{
                "state": s, "label": labels.get(s, s),
                "at": at[i], "completed": completed[i], "blocked": blocked[s],
            } for i, s in enumerate(states)],
        }
    finally:
        conn.close()


def stage_tags(project_id: int, state: str) -> dict:
    """Occupancy of one stage: items currently at it (with open blockers)
    and items that have completed it (with the date they moved on)."""
    p, definition, conn = project_context(project_id)
    try:
        states = definition["lifecycle_states"]
        if state not in states:
            raise ServiceError(f"State '{state}' is not in this project's "
                               f"lifecycle", 404)
        i = states.index(state)
        later = states[i + 1:]
        in_progress = []
        for r in conn.execute(
                "SELECT t.tag_number, t.equipment_class, t.kks_code, "
                "t.safety_class, t.install_pct, "
                "(SELECT MIN(transitioned_at) FROM state_transitions s "
                " WHERE s.tag_number=t.tag_number AND s.to_state=?) AS entered_at "
                "FROM tag_register t WHERE t.current_state=? "
                "ORDER BY t.tag_number", (state, state)):
            in_progress.append(dict(r))
        blockers = {}
        for r in conn.execute(
                "SELECT tag_number, reason_category, description FROM blockers "
                "WHERE status='open' AND state=?", (state,)):
            blockers.setdefault(r["tag_number"], []).append(
                {"reason_category": r["reason_category"],
                 "description": r["description"]})
        for row in in_progress:
            row["blockers"] = blockers.get(row["tag_number"], [])
        completed = []
        if later:
            q_marks = ",".join("?" * len(later))
            for r in conn.execute(
                    f"SELECT t.tag_number, t.equipment_class, t.kks_code, "
                    f"t.safety_class, t.current_state, "
                    f"(SELECT MIN(transitioned_at) FROM state_transitions s "
                    f" WHERE s.tag_number=t.tag_number AND s.from_state=?) AS completed_at "
                    f"FROM tag_register t WHERE t.current_state IN ({q_marks}) "
                    f"ORDER BY t.tag_number", (state, *later)):
                completed.append(dict(r))
        return {"state": state, "in_progress": in_progress,
                "completed": completed}
    finally:
        conn.close()


# ---------------------------------------------------------------- generic rows

# Whitelist of entities accepting generic row inserts, with allowed columns.
_INSERTABLE = {
    "wbs_register": ["wbs_code", "parent_wbs", "level", "description",
                     "plant_area", "budgeted_hours", "budgeted_cost"],
    "system_register": ["kks_code", "name", "discipline", "wbs_code", "plant_area"],
    "documents": ["doc_number", "revision", "title", "doc_type", "status",
                  "tag_number", "kks_code", "issued_at"],
    "procurement": ["po_number", "tag_number", "vendor", "procurement_route",
                    "po_date", "po_value", "fat_planned", "fat_actual",
                    "fat_result", "eta", "delivered_actual", "logistics_status"],
    "site_receipt": ["tag_number", "receipt_date", "inspection_result",
                     "preservation_status", "storage_location", "damage_report"],
    "installation": ["work_package_id", "tag_number", "contractor",
                     "planned_start", "planned_finish", "actual_start",
                     "actual_finish", "percent_complete", "manhours_budget",
                     "manhours_actual"],
    "punch_items": ["tag_number", "category", "description", "raised_date",
                    "closed_date", "status"],
    "ncr": ["tag_number", "description", "severity", "raised_date",
            "closed_date", "status"],
    "testing": ["tag_number", "test_type", "procedure_ref", "planned_date",
                "actual_date", "result", "report_ref", "inspector"],
    "commissioning": ["kks_code", "turnover_package", "status", "planned_date",
                      "actual_date", "functional_test_result"],
    "kpi_snapshots": ["snapshot_date", "level", "ref_code", "progress_pct",
                      "planned_pct", "earned_value", "planned_value",
                      "actual_cost", "safety_incidents", "trir"],
}


def insert_rows(project_id: int, entity: str, rows: list[dict], actor: str) -> dict:
    """Insert rows into a whitelisted entity table (form or bulk import)."""
    if entity not in _INSERTABLE:
        raise ServiceError(f"Entity '{entity}' does not accept direct inserts", 404)
    p, definition, conn = project_context(project_id)
    if entity not in definition["entities"]:
        conn.close()
        raise ServiceError(
            f"Entity '{entity}' is not part of this project's workflow scope")
    allowed = _INSERTABLE[entity]
    inserted, errors = 0, []
    try:
        for i, row in enumerate(rows):
            cols = [c for c in allowed if row.get(c) not in (None, "")]
            if not cols:
                errors.append({"row": i, "error": "no recognized columns"})
                continue
            sql = (f"INSERT INTO {entity} ({', '.join(cols)}) "
                   f"VALUES ({', '.join('?' * len(cols))})")
            try:
                conn.execute(sql, [row[c] for c in cols])
                inserted += 1
            except sqlite3.Error as e:
                errors.append({"row": i, "error": str(e)})
        db.audit(conn, actor, "bulk_insert", entity, "",
                 f"{inserted} rows inserted, {len(errors)} errors")
        conn.commit()
    finally:
        conn.close()
    return {"entity": entity, "inserted": inserted, "errors": errors}


def import_csv(project_id: int, entity: str, csv_text: str, actor: str) -> dict:
    """Bulk import from CSV text (Section 9.5). Tags use the tag pipeline so
    hold points are auto-generated; other entities use generic inserts."""
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = [dict(r) for r in reader]
    if not rows:
        raise ServiceError("CSV contained no data rows")
    if entity == "tag_register":
        p, definition, conn = project_context(project_id)
        inserted, errors = 0, []
        try:
            for i, row in enumerate(rows):
                try:
                    _insert_tag(conn, definition, row, actor)
                    inserted += 1
                except (sqlite3.Error, KeyError) as e:
                    errors.append({"row": i, "error": str(e)})
            conn.commit()
        finally:
            conn.close()
        return {"entity": entity, "inserted": inserted, "errors": errors}
    return insert_rows(project_id, entity, rows, actor)


def list_rows(project_id: int, entity: str, limit: int = 200,
              offset: int = 0) -> list[dict]:
    if entity not in set(_INSERTABLE) | {"tag_register", "hold_points",
                                         "state_transitions", "audit_log",
                                         "tag_attributes", "blockers"}:
        raise ServiceError(f"Unknown entity '{entity}'", 404)
    p, definition, conn = project_context(project_id)
    # 'blockers' is exempt from the scope check: the table is added to older
    # project databases on connect, but their stored definitions predate it.
    if entity not in definition["entities"] and entity != "blockers":
        conn.close()
        raise ServiceError(f"Entity '{entity}' not in this project's scope")
    rows = conn.execute(
        f"SELECT * FROM {entity} LIMIT ? OFFSET ?",
        (min(limit, 1000), offset)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
