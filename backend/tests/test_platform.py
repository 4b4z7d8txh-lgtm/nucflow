"""End-to-end tests for the NucFlow platform.

Uses an isolated temp data directory per test session so tests never touch
real project databases.
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.app import db, schema_gen, seed, services, workflow
from backend.app import state_machine as sm


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(db, "MIGRATIONS_DIR", tmp_path / "migrations")


@pytest.fixture
def client():
    from backend.app.main import app
    return TestClient(app)


SELECTIONS = {
    "project_name": "Test NPP",
    "reactor_type": "PWR",
    "contract_structure": "EPC",
    "scope_boundary": "mechanical_only",
    "wbs_depth": 4,
    "systems": ["JEB", "KLA"],
    "equipment_classes": ["pump", "valve", "piping_spool"],
    "contractor_model": "single",
    "qa_regime": "ASME",
    "reporting_cadence": "weekly",
}


# ---------------------------------------------------------------- workflow

def test_definition_schema_on_select():
    d = workflow.build_definition(SELECTIONS)
    # mechanical_only scope excludes commissioning/fuel-load phases
    phase_ids = {p["id"] for p in d["phases"]}
    assert "commissioning" not in phase_ids
    assert "installation" in phase_ids
    # entity list follows the phases
    assert "commissioning" not in d["entities"]
    assert "procurement" in d["entities"]
    # lifecycle states clipped to scope
    assert "commissioned" not in d["lifecycle_states"]
    assert "installation_complete" in d["lifecycle_states"]
    # hold point rules only reference in-scope gates
    for rules in d["hold_point_rules"].values():
        for r in rules:
            assert r["state_gate"] in d["lifecycle_states"]


def test_definition_full_scope_has_commissioning():
    d = workflow.build_definition(SELECTIONS | {"scope_boundary": "full_plant",
                                                "commissioning_approach": "system_based"})
    assert "commissioning" in d["entities"]
    assert "commissioned" in d["lifecycle_states"]


def test_definition_validation_errors():
    with pytest.raises(workflow.ValidationError):
        workflow.build_definition(SELECTIONS | {"reactor_type": "Fusion"})
    with pytest.raises(workflow.ValidationError):
        workflow.build_definition({k: v for k, v in SELECTIONS.items()
                                   if k != "project_name"})
    with pytest.raises(workflow.ValidationError):
        workflow.build_definition(SELECTIONS | {"systems": ["NOPE"]})


def test_workflow_map_nodes_and_edges():
    d = workflow.build_definition(SELECTIONS)
    ids = {n["id"] for n in d["workflow_map"]["nodes"]}
    assert "engineering" in ids and "class_pump" in ids
    for e in d["workflow_map"]["edges"]:
        assert e["from"] in ids and e["to"] in ids


# ---------------------------------------------------------------- schema gen

def test_generated_ddl_applies_and_matches_entities():
    d = workflow.build_definition(SELECTIONS)
    conn = sqlite3.connect(":memory:")
    schema_gen.apply_schema(conn, d)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for entity in d["entities"]:
        assert entity in tables
    assert "commissioning" not in tables  # schema-on-select


def test_migration_file_written(tmp_path):
    d = workflow.build_definition(SELECTIONS)
    path = schema_gen.write_migration(d, 1, tmp_path / "mig")
    assert path.exists()
    assert "CREATE TABLE" in path.read_text()


# ---------------------------------------------------------------- state machine

def test_transition_must_be_sequential():
    states = sm.states_for_phases({"engineering", "procurement"})
    sm.validate_transition(None, "ifc_released", states, [])
    with pytest.raises(sm.TransitionError):
        sm.validate_transition(None, "manufacturing", states, [])
    with pytest.raises(sm.TransitionError):
        sm.validate_transition("po_placed", "po_placed", states, [])


def test_hold_point_blocks_transition():
    states = sm.states_for_phases({"engineering", "procurement"})
    hp = [{"state_gate": "fat_passed", "hold_type": "hold", "status": "open",
           "description": "FAT hold"}]
    with pytest.raises(sm.TransitionError, match="hold point"):
        sm.validate_transition("manufacturing", "fat_passed", states, hp)
    hp[0]["status"] = "released"
    sm.validate_transition("manufacturing", "fat_passed", states, hp)


def test_witness_point_allows_after_witnessed():
    states = sm.states_for_phases({"engineering", "procurement"})
    hp = [{"state_gate": "fat_passed", "hold_type": "witness", "status": "open",
           "description": "FAT witness"}]
    with pytest.raises(sm.TransitionError):
        sm.validate_transition("manufacturing", "fat_passed", states, hp)
    hp[0]["status"] = "witnessed"
    sm.validate_transition("manufacturing", "fat_passed", states, hp)


# ---------------------------------------------------------------- services/API

def test_end_to_end_project_flow(client):
    r = client.post("/api/projects",
                    json={"selections": SELECTIONS, "actor": "alice"})
    assert r.status_code == 201, r.text
    pid = r.json()["project_id"]

    # duplicate project rejected
    assert client.post("/api/projects",
                       json={"selections": SELECTIONS, "actor": "alice"}
                       ).status_code == 409

    # reference data
    client.post(f"/api/projects/{pid}/entities/system_register", json={
        "rows": [{"kks_code": "JEB", "name": "Primary Circuit"},
                 {"kks_code": "KLA", "name": "HVAC"}], "actor": "alice"})

    # tag creation auto-generates SC1 hold points
    r = client.post(f"/api/projects/{pid}/tags", json={
        "tag_number": "JEB001PU", "kks_code": "JEB", "equipment_class": "pump",
        "safety_class": "SC1", "budgeted_hours": 500,
        "attributes": {"flow_m3h": "120"}, "actor": "alice"})
    assert r.status_code == 201, r.text
    hps = client.get(f"/api/projects/{pid}/entities/hold_points").json()
    assert {h["state_gate"] for h in hps} == {"fat_passed",
                                              "installation_complete", "tested"}

    # class not in workflow rejected
    r = client.post(f"/api/projects/{pid}/tags", json={
        "tag_number": "X1", "kks_code": "JEB", "equipment_class": "turbine",
        "actor": "alice"})
    assert r.status_code == 400

    # transitions: sequential ok, skipping blocked, hold point blocked
    for state in ("ifc_released", "po_placed", "manufacturing"):
        r = client.post(f"/api/projects/{pid}/tags/JEB001PU/transition",
                        json={"target_state": state, "actor": "bob",
                              "evidence_doc": "DOC-1"})
        assert r.status_code == 200, r.text
    r = client.post(f"/api/projects/{pid}/tags/JEB001PU/transition",
                    json={"target_state": "fat_passed", "actor": "bob"})
    assert r.status_code == 409 and "hold point" in r.json()["detail"]

    fat_hp = next(h for h in hps if h["state_gate"] == "fat_passed")
    r = client.patch(f"/api/projects/{pid}/hold-points/{fat_hp['id']}",
                     json={"status": "released", "actor": "inspector"})
    assert r.status_code == 200
    r = client.post(f"/api/projects/{pid}/tags/JEB001PU/transition",
                    json={"target_state": "fat_passed", "actor": "bob"})
    assert r.status_code == 200

    # audit trail recorded
    trans = client.get(f"/api/projects/{pid}/entities/state_transitions").json()
    assert len(trans) == 4
    assert all(t["actor"] for t in trans)

    # CSV bulk import of tags
    csv_text = ("tag_number,kks_code,equipment_class,safety_class,budgeted_hours\n"
                "KLA001VA,KLA,valve,SC3,40\nKLA002VA,KLA,valve,NNS,40\n")
    r = client.post(f"/api/projects/{pid}/import/tag_register",
                    json={"csv_text": csv_text, "actor": "alice"})
    assert r.status_code == 200 and r.json()["inserted"] == 2

    # KPI roll-up reflects tag progress bottom-up
    prog = client.get(f"/api/projects/{pid}/kpi/progress").json()
    assert prog["total_tags"] == 3
    jeb = next(s for s in prog["systems"] if s["kks_code"] == "JEB")
    assert jeb["progress_pct"] == 30.0  # fat_passed credit
    assert prog["plant_progress_pct"] > 0

    # drill-down
    tags = client.get(f"/api/projects/{pid}/kpi/systems/JEB/tags").json()
    assert tags[0]["tag_number"] == "JEB001PU"
    assert tags[0]["progress_pct"] == 30.0

    # dashboard payload has every category
    dash = client.get(f"/api/projects/{pid}/kpi/dashboard").json()
    for key in ("progress", "schedule_cost", "procurement", "installation",
                "quality_safety", "state_distribution", "alerts"):
        assert key in dash
    assert dash["commissioning"] == {"enabled": False}  # out of scope

    # migration SQL retrievable
    r = client.get(f"/api/projects/{pid}/migration")
    assert "CREATE TABLE" in r.text

    # out-of-scope entity rejected
    r = client.get(f"/api/projects/{pid}/entities/commissioning")
    assert r.status_code == 400


def test_version_control_flow(client):
    pid = client.post("/api/projects", json={
        "selections": SELECTIONS, "actor": "alice"}).json()["project_id"]

    # new draft version widening scope to full plant
    r = client.post(f"/api/projects/{pid}/versions", json={
        "selections": SELECTIONS | {"scope_boundary": "full_plant",
                                    "commissioning_approach": "system_based"},
        "change_log": "Scope extended to full plant incl. commissioning",
        "actor": "alice"})
    assert r.status_code == 201
    v = r.json()["version"]
    assert v == 2

    # still v1 until approved
    assert client.get(f"/api/projects/{pid}").json()["current_version"] == 1

    r = client.post(f"/api/projects/{pid}/versions/{v}/approve",
                    json={"actor": "project_director"})
    assert r.status_code == 200
    p = client.get(f"/api/projects/{pid}").json()
    assert p["current_version"] == 2
    assert "commissioning" in p["definition"]["entities"]

    versions = client.get(f"/api/projects/{pid}/versions").json()
    assert [x["status"] for x in versions] == ["superseded", "approved"]

    # commissioning table now exists (additive migration applied)
    r = client.get(f"/api/projects/{pid}/entities/commissioning")
    assert r.status_code == 200


def test_tag_timeline_and_flow(client):
    pid = client.post("/api/projects", json={
        "selections": SELECTIONS, "actor": "alice"}).json()["project_id"]
    client.post(f"/api/projects/{pid}/entities/system_register", json={
        "rows": [{"kks_code": "JEB", "name": "Primary Circuit"}], "actor": "alice"})
    for tag, safety in (("JEB001PU", "NNS"), ("JEB002PU", "NNS")):
        client.post(f"/api/projects/{pid}/tags", json={
            "tag_number": tag, "kks_code": "JEB", "equipment_class": "pump",
            "safety_class": safety, "actor": "alice"})
    # advance tag 1 two steps, tag 2 one step
    for tag, n in (("JEB001PU", 2), ("JEB002PU", 1)):
        for state in ("ifc_released", "po_placed")[:n]:
            client.post(f"/api/projects/{pid}/tags/{tag}/transition",
                        json={"target_state": state, "actor": "bob"})

    # per-item timeline: statuses and dates derived from the audit trail
    tl = client.get(f"/api/projects/{pid}/tags/JEB001PU/timeline").json()
    steps = {s["state"]: s for s in tl["steps"]}
    assert steps["ifc_released"]["status"] == "complete"
    assert steps["ifc_released"]["started_at"] is not None
    assert steps["ifc_released"]["finished_at"] is not None
    assert steps["po_placed"]["status"] == "in_progress"
    assert steps["po_placed"]["finished_at"] is None
    assert steps["manufacturing"]["status"] == "not_started"
    assert client.get(
        f"/api/projects/{pid}/tags/NOPE/timeline").status_code == 404

    # overall flow: per-stage at/completed counts
    flow = client.get(f"/api/projects/{pid}/flow").json()
    stages = {s["state"]: s for s in flow["stages"]}
    assert stages["ifc_released"] == {
        "state": "ifc_released", "label": "Engineering released (IFC)",
        "at": 1, "completed": 1, "blocked": 0}
    assert stages["po_placed"]["at"] == 1

    # stage occupancy: in-progress vs completed lists
    occ = client.get(f"/api/projects/{pid}/flow/ifc_released/tags").json()
    assert [t["tag_number"] for t in occ["in_progress"]] == ["JEB002PU"]
    assert [t["tag_number"] for t in occ["completed"]] == ["JEB001PU"]
    assert occ["completed"][0]["completed_at"] is not None

    # blockers: raise, aggregate, timeline visibility, clear
    r = client.post(f"/api/projects/{pid}/tags/JEB002PU/blockers", json={
        "reason_category": "material_delivery",
        "description": "Casing casting delayed at foundry", "actor": "pm"})
    assert r.status_code == 201
    bid = r.json()["id"]
    assert r.json()["state"] == "ifc_released"
    assert client.post(f"/api/projects/{pid}/tags/JEB002PU/blockers", json={
        "reason_category": "bogus", "actor": "pm"}).status_code == 400

    flow = client.get(f"/api/projects/{pid}/flow").json()
    assert {s["state"]: s["blocked"] for s in flow["stages"]}["ifc_released"] == 1
    tl2 = client.get(f"/api/projects/{pid}/tags/JEB002PU/timeline").json()
    cur = next(s for s in tl2["steps"] if s["state"] == "ifc_released")
    assert cur["blockers"][0]["reason_category"] == "material_delivery"

    dash = client.get(f"/api/projects/{pid}/kpi/dashboard").json()
    assert dash["blockers"]["blocked_tags"] == 1
    assert dash["blockers"]["by_reason"][0]["reason_category"] == "material_delivery"
    assert any(a["type"] == "blocked_item" for a in dash["alerts"])

    r = client.patch(f"/api/projects/{pid}/blockers/{bid}",
                     json={"actor": "pm"})
    assert r.status_code == 200
    assert client.patch(f"/api/projects/{pid}/blockers/{bid}",
                        json={"actor": "pm"}).status_code == 409
    dash = client.get(f"/api/projects/{pid}/kpi/dashboard").json()
    assert dash["blockers"]["blocked_tags"] == 0
    assert dash["blockers"]["cleared_blockers"] == 1


def test_seed_demo_and_dashboard(client):
    r = client.post("/api/seed-demo")
    assert r.status_code == 200, r.text
    pid = r.json()["project_id"]
    dash = client.get(f"/api/projects/{pid}/kpi/dashboard").json()
    assert dash["progress"]["total_tags"] == 120
    assert dash["progress"]["plant_progress_pct"] > 0
    assert dash["schedule_cost"]["spi"] is not None
    assert dash["schedule_cost"]["cpi"] is not None
    assert len(dash["schedule_cost"]["s_curve"]) == 26
    assert dash["procurement"]["po_placement_pct"] > 0
    assert dash["commissioning"]["enabled"] is True
    assert isinstance(dash["alerts"], list)
    # state distribution covers full lifecycle order
    assert dash["state_distribution"][0]["state"] == "not_started"
    # seeded blockers feed the blocked-items overview
    assert dash["blockers"]["blocked_tags"] > 0
    assert dash["blockers"]["by_reason"]
    # seeded timelines carry backdated stage durations
    flow = client.get(f"/api/projects/{pid}/flow").json()
    assert flow["total_tags"] == 120
    busiest = max(flow["stages"], key=lambda s: s["at"])
    occ = client.get(f"/api/projects/{pid}/flow/{busiest['state']}/tags").json()
    assert len(occ["in_progress"]) == busiest["at"]
