"""Progress roll-up and KPI computation (Sections 5 and 9.3).

All aggregate progress is computed bottom-up from tag-level status — never
entered manually at aggregate level. Weighting per equipment class:
  - tonnes:   weight_kg drives the tag's weight in the roll-up
  - manhours: budgeted_hours drives it
  - count:    each tag weighs 1
System % = weighted mean of its tags; plant % = mean of systems weighted by
budgeted hours (earned-value basis).
"""

import sqlite3

from . import state_machine as sm

# Earned progress credited to a tag by lifecycle state (fraction of 1.0).
# Installation-phase states additionally interpolate with install_pct.
_STATE_CREDIT = {
    None: 0.0,
    "ifc_released": 0.05,
    "po_placed": 0.10,
    "manufacturing": 0.20,
    "fat_passed": 0.30,
    "shipped": 0.35,
    "received": 0.40,
    "in_storage": 0.42,
    "issued_to_contractor": 0.45,
    "installation_in_progress": 0.45,  # + install_pct * 0.25
    "installation_complete": 0.70,
    "punch_cleared": 0.75,
    "tested": 0.85,
    "precommissioning_complete": 0.90,
    "turned_over": 0.93,
    "commissioned": 0.98,
    "ready_for_operation": 1.00,
}


def tag_progress(row: sqlite3.Row) -> float:
    state = row["current_state"]
    credit = _STATE_CREDIT.get(state, 0.0)
    if state == "installation_in_progress":
        credit += (row["install_pct"] or 0) / 100.0 * 0.25
    return round(credit * 100, 2)


def _tag_weight(row: sqlite3.Row, weighting: dict[str, str]) -> float:
    method = weighting.get(row["equipment_class"], "count")
    if method == "tonnes":
        return max((row["weight_kg"] or 0) / 1000.0, 0.001)
    if method == "manhours":
        return max(row["budgeted_hours"] or 0, 0.001)
    return 1.0


def class_weighting(definition: dict) -> dict[str, str]:
    return {c["id"]: c["weighting"] for c in definition["equipment_classes"]}


def rollup(conn: sqlite3.Connection, definition: dict) -> dict:
    """Bottom-up progress roll-up: tag -> system -> plant."""
    weighting = class_weighting(definition)
    tags = conn.execute(
        "SELECT tag_number, kks_code, equipment_class, safety_class, "
        "current_state, install_pct, weight_kg, budgeted_hours "
        "FROM tag_register").fetchall()

    systems: dict[str, dict] = {}
    for row in tags:
        s = systems.setdefault(row["kks_code"], {
            "kks_code": row["kks_code"], "tag_count": 0,
            "_wsum": 0.0, "_psum": 0.0, "budgeted_hours": 0.0,
        })
        w = _tag_weight(row, weighting)
        s["tag_count"] += 1
        s["_wsum"] += w
        s["_psum"] += w * tag_progress(row)
        s["budgeted_hours"] += row["budgeted_hours"] or 0

    names = {s["kks"]: s["name"] for s in definition["systems"]}
    sys_out = []
    plant_wsum = plant_psum = 0.0
    for s in systems.values():
        pct = round(s["_psum"] / s["_wsum"], 2) if s["_wsum"] else 0.0
        hours = s["budgeted_hours"] or 0.001
        plant_wsum += hours
        plant_psum += hours * pct
        sys_out.append({
            "kks_code": s["kks_code"],
            "name": names.get(s["kks_code"], s["kks_code"]),
            "tag_count": s["tag_count"],
            "progress_pct": pct,
            "budgeted_hours": round(s["budgeted_hours"], 1),
        })
    sys_out.sort(key=lambda x: x["kks_code"])

    return {
        "plant_progress_pct": round(plant_psum / plant_wsum, 2) if plant_wsum else 0.0,
        "systems": sys_out,
        "total_tags": len(tags),
    }


def system_tags(conn: sqlite3.Connection, definition: dict, kks: str) -> list[dict]:
    """Drill-down: tag-level status for one system."""
    rows = conn.execute(
        "SELECT tag_number, equipment_class, safety_class, current_state, "
        "install_pct, weight_kg, budgeted_hours, description "
        "FROM tag_register WHERE kks_code=? ORDER BY tag_number", (kks,)).fetchall()
    return [dict(r) | {"progress_pct": tag_progress(r)} for r in rows]


def schedule_cost_kpis(conn: sqlite3.Connection) -> dict:
    """SPI/CPI and S-curve series from plant-level KPI snapshots."""
    rows = conn.execute(
        "SELECT snapshot_date, progress_pct, planned_pct, earned_value, "
        "planned_value, actual_cost, safety_incidents, trir "
        "FROM kpi_snapshots WHERE level='plant' ORDER BY snapshot_date").fetchall()
    series = [dict(r) for r in rows]
    latest = series[-1] if series else None
    spi = cpi = None
    if latest and latest["planned_value"]:
        spi = round(latest["earned_value"] / latest["planned_value"], 3)
    if latest and latest["actual_cost"]:
        cpi = round(latest["earned_value"] / latest["actual_cost"], 3)
    return {"s_curve": series, "spi": spi, "cpi": cpi,
            "latest_snapshot": latest}


def procurement_kpis(conn: sqlite3.Connection) -> dict:
    total, placed = conn.execute(
        "SELECT (SELECT COUNT(*) FROM tag_register), COUNT(DISTINCT tag_number) "
        "FROM procurement").fetchone()
    fat = conn.execute(
        "SELECT SUM(fat_result='pass') AS passed, SUM(fat_result='fail') AS failed "
        "FROM procurement WHERE fat_actual IS NOT NULL").fetchone()
    delivery = conn.execute(
        "SELECT SUM(delivered_actual IS NOT NULL) AS delivered, "
        "SUM(delivered_actual IS NOT NULL AND delivered_actual <= eta) AS on_time "
        "FROM procurement").fetchone()
    late_open = conn.execute(
        "SELECT COUNT(*) FROM procurement "
        "WHERE delivered_actual IS NULL AND eta < date('now')").fetchone()[0]
    fat_total = (fat["passed"] or 0) + (fat["failed"] or 0)
    return {
        "po_placement_pct": round(100.0 * placed / total, 1) if total else 0.0,
        "fat_pass_rate_pct": round(100.0 * (fat["passed"] or 0) / fat_total, 1)
                             if fat_total else None,
        "on_time_delivery_pct": round(100.0 * (delivery["on_time"] or 0) /
                                      delivery["delivered"], 1)
                                if delivery["delivered"] else None,
        "expediting_alerts": late_open,
    }


def installation_kpis(conn: sqlite3.Connection) -> dict:
    wp = conn.execute(
        "SELECT COUNT(DISTINCT work_package_id) AS total, "
        "COUNT(DISTINCT CASE WHEN actual_finish IS NOT NULL THEN work_package_id END) AS done "
        "FROM installation").fetchone()
    punch = conn.execute(
        "SELECT category, SUM(status='open') AS open, SUM(status='closed') AS closed "
        "FROM punch_items GROUP BY category ORDER BY category").fetchall()
    return {
        "work_packages_total": wp["total"],
        "work_packages_complete": wp["done"],
        "wp_completion_pct": round(100.0 * wp["done"] / wp["total"], 1)
                             if wp["total"] else 0.0,
        "punch_by_category": [dict(r) for r in punch],
    }


def quality_safety_kpis(conn: sqlite3.Connection) -> dict:
    ncr = conn.execute(
        "SELECT COUNT(*) AS total, SUM(status='open') AS open FROM ncr").fetchone()
    hp = conn.execute(
        "SELECT COUNT(*) AS total, SUM(status='released') AS released, "
        "SUM(status='open') AS open FROM hold_points").fetchone()
    latest = conn.execute(
        "SELECT trir, safety_incidents FROM kpi_snapshots "
        "WHERE level='plant' ORDER BY snapshot_date DESC LIMIT 1").fetchone()
    return {
        "ncr_total": ncr["total"], "ncr_open": ncr["open"] or 0,
        "hold_points_total": hp["total"],
        "hold_points_released": hp["released"] or 0,
        "hold_point_closure_pct": round(100.0 * (hp["released"] or 0) / hp["total"], 1)
                                  if hp["total"] else None,
        "trir": latest["trir"] if latest else None,
        "safety_incidents": latest["safety_incidents"] if latest else 0,
    }


def commissioning_kpis(conn: sqlite3.Connection, definition: dict) -> dict:
    if "commissioning" not in definition["entities"]:
        return {"enabled": False}
    top = conn.execute(
        "SELECT COUNT(*) AS total, SUM(status='accepted') AS accepted, "
        "SUM(status='turned_over') AS turned_over FROM commissioning").fetchone()
    ft = conn.execute(
        "SELECT SUM(functional_test_result='pass') AS passed, "
        "COUNT(functional_test_result) AS total FROM commissioning "
        "WHERE functional_test_result IS NOT NULL").fetchone()
    return {
        "enabled": True,
        "turnover_packages_total": top["total"],
        "turnover_packages_accepted": top["accepted"] or 0,
        "turned_over": top["turned_over"] or 0,
        "functional_test_pass_pct": round(100.0 * (ft["passed"] or 0) / ft["total"], 1)
                                    if ft["total"] else None,
    }


def blocker_kpis(conn: sqlite3.Connection) -> dict:
    """Blocked-item overview: how many items are blocked, and for which
    reasons / at which lifecycle stages."""
    totals = conn.execute(
        "SELECT COUNT(*) AS open_blockers, COUNT(DISTINCT tag_number) AS blocked_tags "
        "FROM blockers WHERE status='open'").fetchone()
    by_reason = [dict(r) for r in conn.execute(
        "SELECT reason_category, COUNT(*) AS count, "
        "COUNT(DISTINCT tag_number) AS tags FROM blockers WHERE status='open' "
        "GROUP BY reason_category ORDER BY count DESC")]
    by_state = [dict(r) for r in conn.execute(
        "SELECT state, COUNT(DISTINCT tag_number) AS tags FROM blockers "
        "WHERE status='open' GROUP BY state ORDER BY tags DESC")]
    cleared = conn.execute(
        "SELECT COUNT(*) FROM blockers WHERE status='cleared'").fetchone()[0]
    return {"open_blockers": totals["open_blockers"],
            "blocked_tags": totals["blocked_tags"],
            "cleared_blockers": cleared,
            "by_reason": by_reason, "by_state": by_state}


def alerts(conn: sqlite3.Connection, definition: dict) -> list[dict]:
    """Exception reporting: overdue hold points, safety-class delays, slippage."""
    out = []
    for r in conn.execute(
            "SELECT b.tag_number, b.state, b.reason_category, t.safety_class "
            "FROM blockers b JOIN tag_register t USING (tag_number) "
            "WHERE b.status='open' ORDER BY t.safety_class LIMIT 50"):
        out.append({
            "severity": "high" if r["safety_class"] in ("SC1", "SC2") else "medium",
            "type": "blocked_item", "tag_number": r["tag_number"],
            "message": f"Blocked at '{r['state']}' — {r['reason_category']} "
                       f"({r['safety_class']})"})
    for r in conn.execute(
            "SELECT h.tag_number, h.description, t.safety_class "
            "FROM hold_points h JOIN tag_register t USING (tag_number) "
            "WHERE h.status='open' AND t.safety_class IN ('SC1','SC2') "
            "ORDER BY t.safety_class LIMIT 50"):
        out.append({"severity": "high", "type": "open_hold_point",
                    "tag_number": r["tag_number"],
                    "message": f"Open {r['safety_class']} hold point: {r['description']}"})
    if "procurement" in definition["entities"]:
        for r in conn.execute(
                "SELECT p.tag_number, p.eta, t.safety_class FROM procurement p "
                "JOIN tag_register t USING (tag_number) "
                "WHERE p.delivered_actual IS NULL AND p.eta < date('now') "
                "AND t.safety_class IN ('SC1','SC2') LIMIT 50"):
            out.append({"severity": "high", "type": "safety_class_delivery_delay",
                        "tag_number": r["tag_number"],
                        "message": f"{r['safety_class']} equipment overdue (ETA {r['eta']})"})
    if "installation" in definition["entities"]:
        for r in conn.execute(
                "SELECT work_package_id, tag_number, planned_finish FROM installation "
                "WHERE actual_finish IS NULL AND planned_finish < date('now') LIMIT 50"):
            out.append({"severity": "medium", "type": "schedule_slippage",
                        "tag_number": r["tag_number"],
                        "message": f"Work package {r['work_package_id']} past planned "
                                   f"finish {r['planned_finish']}"})
    return out


def state_distribution(conn: sqlite3.Connection) -> list[dict]:
    """Tag counts per lifecycle state, in lifecycle order (for funnel chart)."""
    counts = dict(conn.execute(
        "SELECT COALESCE(current_state,'not_started'), COUNT(*) "
        "FROM tag_register GROUP BY current_state").fetchall())
    out = [{"state": "not_started", "label": "Not started",
            "count": counts.get("not_started", 0)}]
    for sid, label, _ in sm.LIFECYCLE_STATES:
        out.append({"state": sid, "label": label, "count": counts.get(sid, 0)})
    return out
