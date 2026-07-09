"""Storage layer.

A single meta database (meta.db) tracks projects and versioned workflow
definitions (configuration control: every change is a new version with a
change log and approval status). Each project gets its own generated SQLite
database whose schema comes from its workflow definition.
"""

import json
import sqlite3
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"

_META_DDL = """
CREATE TABLE IF NOT EXISTS projects (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    slug       TEXT NOT NULL UNIQUE,
    created_at TEXT DEFAULT (datetime('now')),
    current_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS workflow_versions (
    project_id INTEGER NOT NULL REFERENCES projects(id),
    version    INTEGER NOT NULL,
    definition TEXT NOT NULL,
    change_log TEXT,
    status     TEXT NOT NULL DEFAULT 'draft'
               CHECK (status IN ('draft','submitted','approved','superseded')),
    created_by TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now')),
    approved_by TEXT,
    approved_at TEXT,
    PRIMARY KEY (project_id, version)
);
"""


def _configure(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def meta_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = _configure(sqlite3.connect(DATA_DIR / "meta.db"))
    conn.executescript(_META_DDL)
    return conn


def project_db_path(slug: str) -> Path:
    return DATA_DIR / f"project_{slug}.db"


def project_conn(slug: str) -> sqlite3.Connection:
    path = project_db_path(slug)
    if not path.exists():
        raise FileNotFoundError(f"Project database not found: {path}")
    conn = _configure(sqlite3.connect(path))
    # Additive upgrade for databases generated before the blockers feature.
    from .schema_gen import _ENTITY_DDL
    conn.executescript(_ENTITY_DDL["blockers"])
    return conn


def new_project_conn(slug: str) -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return _configure(sqlite3.connect(project_db_path(slug)))


def load_definition(meta: sqlite3.Connection, project_id: int,
                    version: int | None = None) -> dict:
    if version is None:
        row = meta.execute(
            "SELECT definition FROM workflow_versions WHERE project_id=? "
            "ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
    else:
        row = meta.execute(
            "SELECT definition FROM workflow_versions WHERE project_id=? AND version=?",
            (project_id, version)).fetchone()
    if row is None:
        raise LookupError(f"No workflow definition for project {project_id}")
    return json.loads(row["definition"])


def audit(conn: sqlite3.Connection, actor: str, action: str,
          entity: str, ref: str = "", detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log (actor, action, entity, ref, detail) VALUES (?,?,?,?,?)",
        (actor, action, entity, ref, detail))
