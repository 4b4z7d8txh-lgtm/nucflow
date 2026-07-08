"""Tag-level lifecycle state machine (Section 9.2) with hold-point gating.

Every tag advances through an ordered list of states. Transitions are only
allowed to the immediate next applicable state, must be evidenced, and are
blocked while an unreleased hold point guards the target state (Section 9.4).
"""

# Ordered canonical state set. Each entry: (id, name, phase it belongs to)
LIFECYCLE_STATES = [
    ("ifc_released", "Engineering released (IFC)", "engineering"),
    ("po_placed", "PO placed", "procurement"),
    ("manufacturing", "Manufacturing in progress", "procurement"),
    ("fat_passed", "FAT passed", "procurement"),
    ("shipped", "Shipped / in transit", "procurement"),
    ("received", "Received at site", "logistics"),
    ("in_storage", "In storage / under preservation", "logistics"),
    ("issued_to_contractor", "Issued to installation contractor", "installation"),
    ("installation_in_progress", "Installation in progress", "installation"),
    ("installation_complete", "Installation complete", "installation"),
    ("punch_cleared", "Punch list cleared", "installation"),
    ("tested", "Tested", "testing"),
    ("precommissioning_complete", "Pre-commissioning complete", "precommissioning"),
    ("turned_over", "Turned over to commissioning", "commissioning"),
    ("commissioned", "Commissioned / system accepted", "commissioning"),
    ("ready_for_operation", "Ready for fuel load / operation", "fuel_load"),
]

STATE_IDS = [s[0] for s in LIFECYCLE_STATES]
STATE_INDEX = {s[0]: i for i, s in enumerate(LIFECYCLE_STATES)}
STATE_PHASE = {s[0]: s[2] for s in LIFECYCLE_STATES}

# Installation sub-milestones contributing to installation % complete
# (set/positioned, aligned, bolted/welded, insulated).
INSTALLATION_SUBMILESTONES = [
    ("set_positioned", 0.30),
    ("aligned", 0.55),
    ("bolted_welded", 0.85),
    ("insulated", 1.00),
]

# Hold/witness point rules derived from safety classification (Section 9.4).
# Each rule: state gate the point guards, point type, description.
HOLD_POINT_RULES = {
    "SC1": [
        ("fat_passed", "hold", "FAT hold point — regulator/owner release required"),
        ("installation_complete", "hold", "Weld NDE hold point (Safety Class 1)"),
        ("tested", "hold", "Pressure test hold point — inspector release"),
    ],
    "SC2": [
        ("fat_passed", "witness", "FAT witness point"),
        ("tested", "hold", "Pressure test hold point — inspector release"),
    ],
    "SC3": [
        ("tested", "witness", "Pressure test witness point"),
    ],
    "NNS": [],
}

# States that only make sense for phases in scope; if a project's workflow
# excludes a phase, tags skip its states.
def states_for_phases(phase_ids: set[str]) -> list[str]:
    return [sid for sid, _, phase in LIFECYCLE_STATES if phase in phase_ids]


class TransitionError(Exception):
    """Raised when a state transition is not allowed."""


def validate_transition(current: str | None, target: str,
                        applicable_states: list[str],
                        open_hold_points: list[dict]) -> None:
    """Validate a tag state transition.

    current: current state id (None = not yet started).
    target: requested state id.
    applicable_states: ordered state ids applicable to this tag's project scope.
    open_hold_points: hold-point rows guarding states, each with
        {'state_gate': str, 'hold_type': 'hold'|'witness', 'status': str}.

    Raises TransitionError when the move is invalid or blocked.
    """
    if target not in applicable_states:
        raise TransitionError(f"State '{target}' is not applicable to this project scope")

    cur_idx = applicable_states.index(current) if current in applicable_states else -1
    tgt_idx = applicable_states.index(target)

    if tgt_idx != cur_idx + 1:
        raise TransitionError(
            f"Illegal transition: expected next state "
            f"'{applicable_states[cur_idx + 1] if cur_idx + 1 < len(applicable_states) else '(none)'}' "
            f"but got '{target}'"
        )

    # A 'hold' point must be released before passing its gate; a 'witness'
    # point must at least be witnessed (regulator invited, work may proceed).
    for hp in open_hold_points:
        if hp["state_gate"] != target:
            continue
        if hp["hold_type"] == "hold" and hp["status"] != "released":
            raise TransitionError(
                f"Blocked by unreleased hold point at '{target}': {hp.get('description', '')}"
            )
        if hp["hold_type"] == "witness" and hp["status"] not in ("witnessed", "released"):
            raise TransitionError(
                f"Blocked by witness point not yet witnessed at '{target}': {hp.get('description', '')}"
            )
