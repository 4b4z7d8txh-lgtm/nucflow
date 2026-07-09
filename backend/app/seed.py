"""Demo data seeder: creates a realistic sample project so the dashboard has
something to show out of the box."""

import random
from datetime import date, timedelta

from . import db, services

DEMO_SELECTIONS = {
    "project_name": "Demo NPP Unit 1",
    "reactor_type": "PWR",
    "contract_structure": "EPC",
    "scope_boundary": "nuclear_island",
    "wbs_depth": 5,
    "systems": ["JEB", "JND", "KLA"],
    "equipment_classes": ["pump", "valve", "heat_exchanger", "piping_spool", "tank"],
    "procurement_routes": {"pump": "oem_direct", "valve": "sub_vendor"},
    "contractor_model": "multi_package",
    "commissioning_approach": "system_based",
    "qa_regime": "RCC-M",
    "reporting_cadence": "weekly",
}

_SAFETY = ["SC1", "SC2", "SC3", "NNS"]


def seed_demo(actor: str = "seeder", tag_count: int = 120, seed: int = 42) -> dict:
    rng = random.Random(seed)
    result = services.create_project(DEMO_SELECTIONS, actor)
    project_id = result["project_id"]
    definition = result["definition"]
    slug = result["slug"]
    states = definition["lifecycle_states"]

    # WBS + systems
    services.insert_rows(project_id, "wbs_register", [
        {"wbs_code": "1", "level": 1, "description": "Demo NPP Unit 1",
         "budgeted_hours": 500000, "budgeted_cost": 2.5e9},
        {"wbs_code": "1.3", "parent_wbs": "1", "level": 2,
         "description": "Nuclear Island Mechanical", "budgeted_hours": 200000,
         "budgeted_cost": 8e8},
    ], actor)
    services.insert_rows(project_id, "system_register", [
        {"kks_code": s["kks"], "name": s["name"], "wbs_code": "1.3"}
        for s in definition["systems"]], actor)

    classes = [c["id"] for c in definition["equipment_classes"]]
    systems = [s["kks"] for s in definition["systems"]]

    conn = db.project_conn(slug)
    tags = []
    for i in range(tag_count):
        cls = rng.choice(classes)
        tag = {
            "tag_number": f"{rng.choice(systems)}{10 + i:03d}{cls[:2].upper()}",
            "kks_code": rng.choice(systems),
            "wbs_code": "1.3",
            "equipment_class": cls,
            "description": f"Demo {cls} #{i}",
            "safety_class": rng.choices(_SAFETY, weights=[1, 2, 3, 4])[0],
            "weight_kg": round(rng.uniform(50, 25000), 1),
            "budgeted_hours": round(rng.uniform(40, 2000), 1),
            "location_building": rng.choice(["Reactor Bldg", "Aux Bldg", "Fuel Bldg"]),
        }
        services._insert_tag(conn, definition, tag, actor)
        tags.append(tag)
    conn.commit()

    # Advance tags to varied lifecycle depths, releasing hold points on the
    # way, with backdated transition timestamps so per-item timelines show
    # realistic stage durations.
    today = date.today()
    for tag in tags:
        depth = rng.randint(0, min(11, len(states)))
        current = None
        step_date = today - timedelta(days=rng.randint(160, 240))
        for target in states[:depth]:
            hps = conn.execute(
                "SELECT id, hold_type FROM hold_points WHERE tag_number=? "
                "AND state_gate=? AND status NOT IN ('released')",
                (tag["tag_number"], target)).fetchall()
            for hp in hps:
                # Leave ~20% of hold points unreleased so the tag stalls there
                if rng.random() < 0.2:
                    break
                conn.execute(
                    "UPDATE hold_points SET status='released', released_by=?, "
                    "released_date=datetime('now') WHERE id=?", (actor, hp["id"]))
            else:
                conn.execute(
                    "UPDATE tag_register SET current_state=? WHERE tag_number=?",
                    (target, tag["tag_number"]))
                conn.execute(
                    "INSERT INTO state_transitions (tag_number, from_state, "
                    "to_state, transitioned_at, actor, evidence_doc) "
                    "VALUES (?,?,?,?,?,?)",
                    (tag["tag_number"], current, target,
                     f"{step_date} {rng.randint(7, 16):02d}:00:00", actor,
                     f"DOC-{tag['tag_number']}-{target[:6].upper()}"))
                current = target
                step_date = min(step_date + timedelta(days=rng.randint(5, 25)),
                                today)
                continue
            break
        if current == "installation_in_progress":
            conn.execute("UPDATE tag_register SET install_pct=? WHERE tag_number=?",
                         (rng.choice([30, 55, 85]), tag["tag_number"]))
    conn.commit()

    # Blockers: the PM has flagged why some items cannot advance.
    from .config_options import BLOCKER_REASONS
    reasons = [r["id"] for r in BLOCKER_REASONS]
    for tag in rng.sample(tags, 14):
        row = conn.execute(
            "SELECT current_state FROM tag_register WHERE tag_number=?",
            (tag["tag_number"],)).fetchone()
        conn.execute(
            "INSERT INTO blockers (tag_number, state, reason_category, "
            "description, raised_by, raised_date) VALUES (?,?,?,?,?,?)",
            (tag["tag_number"], row["current_state"] or "not_started",
             rng.choice(reasons), "Demo blocker", "pm-demo",
             str(today - timedelta(days=rng.randint(1, 30)))))
    conn.commit()
    conn.close()

    # Procurement, installation, punch, testing, commissioning, snapshots
    proc_rows, inst_rows, punch_rows, test_rows = [], [], [], []
    for i, tag in enumerate(tags):
        if rng.random() < 0.8:
            eta = today + timedelta(days=rng.randint(-60, 90))
            delivered = (eta + timedelta(days=rng.randint(-10, 25))
                         if rng.random() < 0.6 else None)
            proc_rows.append({
                "po_number": f"PO-{1000 + i}", "tag_number": tag["tag_number"],
                "vendor": rng.choice(["Framatome", "KSB", "Siemens", "Local Fab Co"]),
                "po_date": str(today - timedelta(days=rng.randint(100, 400))),
                "po_value": round(rng.uniform(2e4, 5e6), 0),
                "fat_planned": str(today - timedelta(days=rng.randint(0, 120))),
                "fat_actual": str(today - timedelta(days=rng.randint(0, 100)))
                              if rng.random() < 0.7 else None,
                "fat_result": rng.choices(["pass", "fail"], weights=[9, 1])[0]
                              if rng.random() < 0.7 else None,
                "eta": str(eta),
                "delivered_actual": str(delivered) if delivered else None,
            })
        if rng.random() < 0.6:
            pf = today + timedelta(days=rng.randint(-30, 60))
            inst_rows.append({
                "work_package_id": f"WP-{i // 5:04d}", "tag_number": tag["tag_number"],
                "contractor": rng.choice(["MechCo A", "MechCo B"]),
                "planned_start": str(pf - timedelta(days=30)),
                "planned_finish": str(pf),
                "actual_finish": str(pf + timedelta(days=rng.randint(-5, 15)))
                                 if rng.random() < 0.4 else None,
                "percent_complete": rng.randint(0, 100),
                "manhours_budget": tag["budgeted_hours"],
            })
        if rng.random() < 0.3:
            punch_rows.append({
                "tag_number": tag["tag_number"],
                "category": rng.choice(["A", "B", "C"]),
                "description": "Demo punch item",
                "status": rng.choices(["open", "closed"], weights=[2, 3])[0],
            })
        if rng.random() < 0.4:
            test_rows.append({
                "tag_number": tag["tag_number"],
                "test_type": rng.choice(["hydro", "pneumatic", "NDE", "flush"]),
                "procedure_ref": f"TP-{rng.randint(100, 999)}",
                "result": rng.choices(["pass", "fail"], weights=[8, 2])[0],
                "inspector": rng.choice(["QA-1", "QA-2", "Regulator"]),
            })
    services.insert_rows(project_id, "procurement", proc_rows, actor)
    services.insert_rows(project_id, "installation", inst_rows, actor)
    services.insert_rows(project_id, "punch_items", punch_rows, actor)
    services.insert_rows(project_id, "testing", test_rows, actor)
    services.insert_rows(project_id, "commissioning", [
        {"kks_code": kks, "turnover_package": f"TOP-{kks}-{n}",
         "status": rng.choice(["open", "walked_down", "turned_over", "accepted"]),
         "functional_test_result": rng.choice(["pass", None])}
        for kks in systems for n in (1, 2)], actor)

    # Weekly plant-level S-curve snapshots
    snaps = []
    planned_v = earned_v = cost = 0.0
    for week in range(26):
        d = today - timedelta(weeks=25 - week)
        planned_pct = min(100, 2.2 * (week + 1))
        actual_pct = max(0, planned_pct - rng.uniform(0, 6))
        planned_v += rng.uniform(8e6, 1.5e7)
        earned_v = planned_v * actual_pct / max(planned_pct, 0.01)
        cost = earned_v * rng.uniform(0.95, 1.15)
        snaps.append({
            "snapshot_date": str(d), "level": "plant", "ref_code": "PLANT",
            "progress_pct": round(actual_pct, 1), "planned_pct": round(planned_pct, 1),
            "earned_value": round(earned_v, 0), "planned_value": round(planned_v, 0),
            "actual_cost": round(cost, 0),
            "safety_incidents": rng.choices([0, 1], weights=[9, 1])[0],
            "trir": round(rng.uniform(0.1, 0.6), 2),
        })
    services.insert_rows(project_id, "kpi_snapshots", snaps, actor)
    return {"project_id": project_id, "slug": slug, "tags": len(tags)}
