"""Workflow-definition engine.

Converts the wizard selections into a versioned, machine-readable workflow
definition (JSON). The definition is the schema blueprint consumed by
schema_gen and the node/edge source for the visual workflow map.
"""

from datetime import datetime, timezone

from . import config_options as opts
from . import state_machine as sm

SCHEMA_VERSION = 1

# Which lifecycle phases each scope boundary implies.
_SCOPE_PHASES = {
    "full_plant": {p["id"] for p in opts.LIFECYCLE_PHASES},
    "nuclear_island": {"engineering", "procurement", "logistics", "installation",
                       "ei_interfaces", "testing", "precommissioning",
                       "commissioning", "fuel_load", "cod"},
    "turbine_island": {"engineering", "procurement", "logistics", "installation",
                       "ei_interfaces", "testing", "precommissioning",
                       "commissioning", "cod"},
    "bop": {"engineering", "procurement", "logistics", "installation",
            "ei_interfaces", "testing", "precommissioning", "commissioning", "cod"},
    "mechanical_only": {"engineering", "procurement", "logistics", "installation",
                        "testing", "precommissioning"},
}

# Entity groups always present, plus phase-conditional ones (schema-on-select).
_BASE_ENTITIES = ["wbs_register", "system_register", "tag_register",
                  "tag_attributes", "documents", "state_transitions",
                  "hold_points", "blockers", "kpi_snapshots", "audit_log"]
_PHASE_ENTITIES = {
    "procurement": ["procurement"],
    "logistics": ["site_receipt"],
    "installation": ["installation", "punch_items", "ncr"],
    "testing": ["testing"],
    "commissioning": ["commissioning"],
}


class ValidationError(Exception):
    pass


def _require(selections: dict, key: str, allowed=None):
    val = selections.get(key)
    if val in (None, "", []):
        raise ValidationError(f"Missing required selection: '{key}'")
    if allowed is not None and val not in allowed:
        raise ValidationError(f"Invalid value for '{key}': {val!r}")
    return val


def build_definition(selections: dict) -> dict:
    """Build a workflow definition from wizard selections.

    Expected selections keys:
      project_name, reactor_type, contract_structure, scope_boundary,
      wbs_depth, systems (list of kks codes or custom {kks,name}),
      equipment_classes (list of class ids),
      procurement_routes (dict class_id -> route id, optional),
      contractor_model, commissioning_approach, qa_regime, reporting_cadence
    """
    name = _require(selections, "project_name")
    reactor = _require(selections, "reactor_type", opts.REACTOR_TYPES)
    contract = _require(selections, "contract_structure", opts.CONTRACT_STRUCTURES)
    scope = _require(selections, "scope_boundary",
                     [s["id"] for s in opts.SCOPE_BOUNDARIES])
    wbs_depth = int(_require(selections, "wbs_depth"))
    if wbs_depth not in opts.WBS_DEPTHS:
        raise ValidationError(f"Invalid WBS depth: {wbs_depth}")
    qa_regime = _require(selections, "qa_regime", opts.QA_REGIMES)
    cadence = _require(selections, "reporting_cadence", opts.REPORTING_CADENCES)
    contractor_model = _require(selections, "contractor_model",
                                [c["id"] for c in opts.CONTRACTOR_MODELS])
    commissioning = selections.get("commissioning_approach", "system_based")

    # Systems: accept known KKS codes or custom {kks, name} objects.
    known = {s["kks"]: s for s in opts.PLANT_SYSTEMS}
    systems = []
    for s in _require(selections, "systems"):
        if isinstance(s, str):
            if s not in known:
                raise ValidationError(f"Unknown system code: {s}")
            systems.append({"kks": s, "name": known[s]["name"]})
        else:
            if not s.get("kks") or not s.get("name"):
                raise ValidationError("Custom system requires 'kks' and 'name'")
            systems.append({"kks": s["kks"], "name": s["name"]})

    class_catalog = {c["id"]: c for c in opts.EQUIPMENT_CLASSES}
    routes = selections.get("procurement_routes", {})
    eq_classes = []
    for cid in _require(selections, "equipment_classes"):
        if cid not in class_catalog:
            raise ValidationError(f"Unknown equipment class: {cid}")
        cat = class_catalog[cid]
        eq_classes.append({
            "id": cid,
            "name": cat["name"],
            "attributes": cat["attributes"],
            "weighting": cat["weighting"],
            "procurement_route": routes.get(cid, "oem_direct"),
        })

    phase_ids = set(_SCOPE_PHASES[scope])
    phases = [p for p in opts.LIFECYCLE_PHASES if p["id"] in phase_ids]

    # Tag lifecycle states applicable to this scope, and per-safety-class
    # hold point rules (auto-generated, Section 9.6).
    applicable_states = sm.states_for_phases(phase_ids)
    hold_point_rules = {
        sc: [
            {"state_gate": gate, "hold_type": htype, "description": desc}
            for gate, htype, desc in rules if gate in applicable_states
        ]
        for sc, rules in sm.HOLD_POINT_RULES.items()
    }

    entities = list(_BASE_ENTITIES)
    for pid, ents in _PHASE_ENTITIES.items():
        if pid in phase_ids:
            entities.extend(ents)

    definition = {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project": {
            "name": name,
            "reactor_type": reactor,
            "contract_structure": contract,
            "scope_boundary": scope,
            "wbs_depth": wbs_depth,
            "contractor_model": contractor_model,
            "commissioning_approach": commissioning,
            "qa_regime": qa_regime,
            "reporting_cadence": cadence,
        },
        "phases": phases,
        "systems": systems,
        "equipment_classes": eq_classes,
        "lifecycle_states": applicable_states,
        "hold_point_rules": hold_point_rules,
        "entities": entities,
        "workflow_map": _build_map(phases, eq_classes, qa_regime),
    }
    return definition


def _build_map(phases: list[dict], eq_classes: list[dict], qa_regime: str) -> dict:
    """Node/edge graph for the visual workflow map.

    Phases become swim-lane nodes in lifecycle order, with a stage gate
    between consecutive phases and hold/witness markers on QA-relevant gates.
    """
    nodes, edges = [], []
    ordered = sorted(phases, key=lambda p: p["order"])
    for p in ordered:
        nodes.append({"id": p["id"], "type": "phase", "label": p["name"],
                      "order": p["order"]})
    for a, b in zip(ordered, ordered[1:]):
        gate_id = f"gate_{a['id']}_{b['id']}"
        gate_type = "hold" if b["id"] in ("testing", "commissioning", "fuel_load") else "gate"
        nodes.append({
            "id": gate_id, "type": gate_type,
            "label": f"{'Hold point' if gate_type == 'hold' else 'Stage gate'} ({qa_regime})",
            "order": a["order"],
        })
        edges.append({"from": a["id"], "to": gate_id})
        edges.append({"from": gate_id, "to": b["id"]})

    # Equipment classes appear as parallel tracks feeding installation.
    if any(p["id"] == "installation" for p in ordered):
        for c in eq_classes:
            nid = f"class_{c['id']}"
            nodes.append({"id": nid, "type": "equipment_class",
                          "label": c["name"], "order": 0})
            edges.append({"from": nid, "to": "installation"})
    return {"nodes": nodes, "edges": edges}
