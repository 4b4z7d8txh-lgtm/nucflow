"""Build a self-contained static demo of NucFlow.

Bundles the real frontend (styles + app.js), a JSON snapshot of the demo
project's database tables, and an in-browser API shim (tools/demo_shim.js)
into one HTML file. The result runs entirely in the browser — mutations work
against in-memory state and reset on reload.

Usage: python tools/build_static_demo.py  (seeds the demo project if the
data/ directory is missing).
"""

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app import config_options, db  # noqa: E402

TABLES = ["wbs_register", "system_register", "tag_register", "tag_attributes",
          "documents", "procurement", "site_receipt", "installation",
          "punch_items", "ncr", "testing", "commissioning",
          "state_transitions", "hold_points", "blockers", "kpi_snapshots"]

# Theme-token overrides so the artifact viewer's light/dark toggle wins over
# the OS preference in both directions.
LIGHT_TOKENS = """
  --surface-1: #fcfcfb; --page: #f9f9f7; --ink: #0b0b0b; --ink-2: #52514e;
  --muted: #898781; --grid: #e1e0d9; --baseline: #c3c2b7;
  --border: rgba(11,11,11,0.10); --series-1: #2a78d6; --series-2: #1baf7a;
  --seq-300: #6da7ec; --seq-450: #2a78d6; --accent: #2a78d6;
"""
DARK_TOKENS = """
  --surface-1: #1a1a19; --page: #0d0d0d; --ink: #ffffff; --ink-2: #c3c2b7;
  --muted: #898781; --grid: #2c2c2a; --baseline: #383835;
  --border: rgba(255,255,255,0.10); --series-1: #3987e5; --series-2: #199e70;
  --seq-300: #256abf; --seq-450: #3987e5; --accent: #3987e5;
"""

BODY = """
<header>
  <div>
    <h1>NucFlow</h1>
    <div class="sub">Nuclear new-build mechanical &amp; equipment installation —
      workflow mapping &amp; project database</div>
  </div>
  <select id="project-select" title="Active project"></select>
</header>
<div class="demo-note">Interactive demo — the full app with the sample project
  baked in. Changes you make (transitions, blockers, new tags, new projects)
  are kept in memory and reset on reload. The real deployment runs the same UI
  against the FastAPI backend.</div>
<nav id="nav">
  <button data-tab="dashboard" class="active">Dashboard</button>
  <button data-tab="builder">Workflow builder</button>
  <button data-tab="map">Workflow map</button>
  <button data-tab="flow">Item flow</button>
  <button data-tab="data">Data input</button>
  <button data-tab="versions">Configuration control</button>
</nav>
<main>
  <section id="tab-dashboard"></section>
  <section id="tab-builder" class="hidden"></section>
  <section id="tab-map" class="hidden"></section>
  <section id="tab-flow" class="hidden"></section>
  <section id="tab-data" class="hidden"></section>
  <section id="tab-versions" class="hidden"></section>
</main>
"""


def dump_project() -> dict:
    meta = db.meta_conn()
    prow = meta.execute("SELECT * FROM projects WHERE slug=?",
                        ("demo_npp_unit_1",)).fetchone()
    if prow is None:
        meta.close()
        from backend.app import seed
        seed.seed_demo()
        meta = db.meta_conn()
        prow = meta.execute("SELECT * FROM projects WHERE slug=?",
                            ("demo_npp_unit_1",)).fetchone()
    versions = [dict(r) for r in meta.execute(
        "SELECT version, change_log, status, created_by, created_at, "
        "approved_by, approved_at FROM workflow_versions WHERE project_id=? "
        "ORDER BY version", (prow["id"],))]
    definition = db.load_definition(meta, prow["id"], prow["current_version"])
    meta.close()

    conn = db.project_conn(prow["slug"])
    tables = {}
    for t in TABLES:
        try:
            tables[t] = [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]
        except sqlite3.OperationalError:
            tables[t] = []
    conn.close()
    return {"id": prow["id"], "name": prow["name"], "slug": prow["slug"],
            "created_at": prow["created_at"],
            "current_version": prow["current_version"],
            "definition": definition, "versions": versions, "tables": tables}


def main() -> None:
    styles = (ROOT / "frontend" / "styles.css").read_text()
    app_js = (ROOT / "frontend" / "app.js").read_text()
    shim_js = (ROOT / "tools" / "demo_shim.js").read_text()
    data = {"options": config_options.option_catalog(),
            "projects": [dump_project()]}
    payload = json.dumps(data, separators=(",", ":"))

    html = f"""<title>NucFlow — interactive demo</title>
<style>
{styles}
:root[data-theme="light"] {{{LIGHT_TOKENS}}}
:root[data-theme="dark"] {{{DARK_TOKENS}}}
.demo-note {{
  background: color-mix(in srgb, var(--accent) 9%, var(--surface-1));
  border-bottom: 1px solid var(--border);
  padding: 7px 24px; font-size: 12.5px; color: var(--ink-2);
}}
</style>
{BODY}
<script>window.NUCFLOW_DEMO = {payload};</script>
<script>
{shim_js}
</script>
<script>
{app_js}
</script>
"""
    out = ROOT / "demo" / "nucflow-demo.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(html)
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB, "
          f"{len(data['projects'][0]['tables']['tag_register'])} tags)")


if __name__ == "__main__":
    main()
