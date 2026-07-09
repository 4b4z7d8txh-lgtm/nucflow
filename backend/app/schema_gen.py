"""Database schema generator.

Converts a workflow definition into relational DDL (schema-on-select: only
entities implied by the selected phases are generated), writes a versioned
migration script, and applies it to the project's SQLite database.

The DDL sticks to portable ANSI-ish SQL so the same generator can target
PostgreSQL/SQL Server with minor dialect tweaks.
"""

import re
from pathlib import Path

# DDL fragments per entity group. Tag/system codes are the linking keys
# throughout, giving end-to-end traceability per tag.
_ENTITY_DDL = {
    "wbs_register": """
CREATE TABLE IF NOT EXISTS wbs_register (
    wbs_code      TEXT PRIMARY KEY,
    parent_wbs    TEXT REFERENCES wbs_register(wbs_code),
    level         INTEGER NOT NULL CHECK (level BETWEEN 1 AND 5),
    description   TEXT NOT NULL,
    plant_area    TEXT,
    budgeted_hours REAL DEFAULT 0,
    budgeted_cost  REAL DEFAULT 0
);""",
    "system_register": """
CREATE TABLE IF NOT EXISTS system_register (
    kks_code    TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    discipline  TEXT DEFAULT 'mechanical',
    wbs_code    TEXT REFERENCES wbs_register(wbs_code),
    plant_area  TEXT
);""",
    "tag_register": """
CREATE TABLE IF NOT EXISTS tag_register (
    tag_number       TEXT PRIMARY KEY,
    kks_code         TEXT NOT NULL REFERENCES system_register(kks_code),
    wbs_code         TEXT REFERENCES wbs_register(wbs_code),
    equipment_class  TEXT NOT NULL,
    description      TEXT,
    safety_class     TEXT NOT NULL DEFAULT 'NNS'
                     CHECK (safety_class IN ('SC1','SC2','SC3','NNS')),
    seismic_category TEXT DEFAULT 'NS',
    weight_kg        REAL DEFAULT 0,
    budgeted_hours   REAL DEFAULT 0,
    location_building  TEXT,
    location_elevation TEXT,
    location_room      TEXT,
    current_state    TEXT,
    install_pct      REAL DEFAULT 0,
    created_at       TEXT DEFAULT (datetime('now')),
    updated_at       TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_tag_kks ON tag_register(kks_code);
CREATE INDEX IF NOT EXISTS idx_tag_class ON tag_register(equipment_class);
CREATE INDEX IF NOT EXISTS idx_tag_state ON tag_register(current_state);""",
    "tag_attributes": """
CREATE TABLE IF NOT EXISTS tag_attributes (
    tag_number TEXT NOT NULL REFERENCES tag_register(tag_number),
    attr_name  TEXT NOT NULL,
    attr_value TEXT,
    PRIMARY KEY (tag_number, attr_name)
);""",
    "documents": """
CREATE TABLE IF NOT EXISTS documents (
    doc_number TEXT NOT NULL,
    revision   TEXT NOT NULL DEFAULT '0',
    title      TEXT,
    doc_type   TEXT,
    status     TEXT DEFAULT 'draft',
    tag_number TEXT REFERENCES tag_register(tag_number),
    kks_code   TEXT REFERENCES system_register(kks_code),
    issued_at  TEXT,
    PRIMARY KEY (doc_number, revision)
);
CREATE INDEX IF NOT EXISTS idx_doc_tag ON documents(tag_number);""",
    "procurement": """
CREATE TABLE IF NOT EXISTS procurement (
    po_number        TEXT NOT NULL,
    tag_number       TEXT NOT NULL REFERENCES tag_register(tag_number),
    vendor           TEXT,
    procurement_route TEXT,
    po_date          TEXT,
    po_value         REAL DEFAULT 0,
    fat_planned      TEXT,
    fat_actual       TEXT,
    fat_result       TEXT CHECK (fat_result IN ('pass','fail',NULL)),
    eta              TEXT,
    delivered_actual TEXT,
    logistics_status TEXT,
    PRIMARY KEY (po_number, tag_number)
);
CREATE INDEX IF NOT EXISTS idx_proc_tag ON procurement(tag_number);""",
    "site_receipt": """
CREATE TABLE IF NOT EXISTS site_receipt (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number         TEXT NOT NULL REFERENCES tag_register(tag_number),
    receipt_date       TEXT,
    inspection_result  TEXT,
    preservation_status TEXT,
    storage_location   TEXT,
    damage_report      TEXT
);
CREATE INDEX IF NOT EXISTS idx_receipt_tag ON site_receipt(tag_number);""",
    "installation": """
CREATE TABLE IF NOT EXISTS installation (
    work_package_id TEXT NOT NULL,
    tag_number      TEXT NOT NULL REFERENCES tag_register(tag_number),
    contractor      TEXT,
    planned_start   TEXT,
    planned_finish  TEXT,
    actual_start    TEXT,
    actual_finish   TEXT,
    percent_complete REAL DEFAULT 0 CHECK (percent_complete BETWEEN 0 AND 100),
    manhours_budget REAL DEFAULT 0,
    manhours_actual REAL DEFAULT 0,
    PRIMARY KEY (work_package_id, tag_number)
);
CREATE INDEX IF NOT EXISTS idx_inst_tag ON installation(tag_number);""",
    "punch_items": """
CREATE TABLE IF NOT EXISTS punch_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number  TEXT NOT NULL REFERENCES tag_register(tag_number),
    category    TEXT NOT NULL CHECK (category IN ('A','B','C')),
    description TEXT,
    raised_date TEXT DEFAULT (date('now')),
    closed_date TEXT,
    status      TEXT DEFAULT 'open' CHECK (status IN ('open','closed'))
);
CREATE INDEX IF NOT EXISTS idx_punch_tag ON punch_items(tag_number);
CREATE INDEX IF NOT EXISTS idx_punch_status ON punch_items(status);""",
    "ncr": """
CREATE TABLE IF NOT EXISTS ncr (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number  TEXT REFERENCES tag_register(tag_number),
    description TEXT,
    severity    TEXT,
    raised_date TEXT DEFAULT (date('now')),
    closed_date TEXT,
    status      TEXT DEFAULT 'open' CHECK (status IN ('open','closed'))
);""",
    "testing": """
CREATE TABLE IF NOT EXISTS testing (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number    TEXT NOT NULL REFERENCES tag_register(tag_number),
    test_type     TEXT NOT NULL,
    procedure_ref TEXT,
    planned_date  TEXT,
    actual_date   TEXT,
    result        TEXT CHECK (result IN ('pass','fail',NULL)),
    report_ref    TEXT,
    inspector     TEXT
);
CREATE INDEX IF NOT EXISTS idx_test_tag ON testing(tag_number);""",
    "commissioning": """
CREATE TABLE IF NOT EXISTS commissioning (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    kks_code         TEXT NOT NULL REFERENCES system_register(kks_code),
    turnover_package TEXT NOT NULL,
    status           TEXT DEFAULT 'open'
                     CHECK (status IN ('open','walked_down','turned_over','accepted')),
    planned_date     TEXT,
    actual_date      TEXT,
    functional_test_result TEXT
);
CREATE INDEX IF NOT EXISTS idx_comm_kks ON commissioning(kks_code);""",
    "state_transitions": """
CREATE TABLE IF NOT EXISTS state_transitions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number     TEXT NOT NULL REFERENCES tag_register(tag_number),
    from_state     TEXT,
    to_state       TEXT NOT NULL,
    transitioned_at TEXT DEFAULT (datetime('now')),
    actor          TEXT NOT NULL,
    evidence_doc   TEXT,
    note           TEXT
);
CREATE INDEX IF NOT EXISTS idx_trans_tag ON state_transitions(tag_number);
CREATE INDEX IF NOT EXISTS idx_trans_time ON state_transitions(transitioned_at);""",
    "hold_points": """
CREATE TABLE IF NOT EXISTS hold_points (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number  TEXT NOT NULL REFERENCES tag_register(tag_number),
    state_gate  TEXT NOT NULL,
    hold_type   TEXT NOT NULL CHECK (hold_type IN ('hold','witness')),
    description TEXT,
    status      TEXT DEFAULT 'open'
                CHECK (status IN ('open','scheduled','witnessed','released')),
    released_by TEXT,
    released_date TEXT
);
CREATE INDEX IF NOT EXISTS idx_hp_tag ON hold_points(tag_number);
CREATE INDEX IF NOT EXISTS idx_hp_status ON hold_points(status);""",
    "blockers": """
CREATE TABLE IF NOT EXISTS blockers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tag_number      TEXT NOT NULL REFERENCES tag_register(tag_number),
    state           TEXT NOT NULL,
    reason_category TEXT NOT NULL,
    description     TEXT,
    raised_by       TEXT NOT NULL,
    raised_date     TEXT DEFAULT (datetime('now')),
    status          TEXT DEFAULT 'open' CHECK (status IN ('open','cleared')),
    cleared_by      TEXT,
    cleared_date    TEXT
);
CREATE INDEX IF NOT EXISTS idx_block_tag ON blockers(tag_number);
CREATE INDEX IF NOT EXISTS idx_block_status ON blockers(status);""",
    "kpi_snapshots": """
CREATE TABLE IF NOT EXISTS kpi_snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date TEXT NOT NULL,
    level         TEXT NOT NULL CHECK (level IN ('plant','system','tag')),
    ref_code      TEXT NOT NULL,
    progress_pct  REAL,
    planned_pct   REAL,
    earned_value  REAL,
    planned_value REAL,
    actual_cost   REAL,
    safety_incidents INTEGER DEFAULT 0,
    trir          REAL
);
CREATE INDEX IF NOT EXISTS idx_kpi_date ON kpi_snapshots(snapshot_date);
CREATE INDEX IF NOT EXISTS idx_kpi_ref ON kpi_snapshots(level, ref_code);""",
    "audit_log": """
CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT DEFAULT (datetime('now')),
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    entity  TEXT NOT NULL,
    ref     TEXT,
    detail  TEXT
);""",
}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "project"


def generate_ddl(definition: dict) -> str:
    """Produce the full DDL script for a workflow definition."""
    parts = [
        f"-- Generated schema for project: {definition['project']['name']}",
        f"-- Workflow definition schema_version: {definition['schema_version']}",
        f"-- Scope: {definition['project']['scope_boundary']} | "
        f"QA regime: {definition['project']['qa_regime']}",
        "",
    ]
    unknown = [e for e in definition["entities"] if e not in _ENTITY_DDL]
    if unknown:
        raise ValueError(f"No DDL template for entities: {unknown}")
    for entity in definition["entities"]:
        parts.append(_ENTITY_DDL[entity].strip())
        parts.append("")
    return "\n".join(parts)


def write_migration(definition: dict, version: int, migrations_dir: Path) -> Path:
    """Write the DDL as a versioned migration script and return its path."""
    migrations_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(definition["project"]["name"])
    path = migrations_dir / f"{slug}_v{version:03d}.sql"
    path.write_text(generate_ddl(definition), encoding="utf-8")
    return path


def apply_schema(conn, definition: dict) -> None:
    """Apply the generated DDL to a SQLite connection."""
    conn.executescript(generate_ddl(definition))
    conn.commit()
