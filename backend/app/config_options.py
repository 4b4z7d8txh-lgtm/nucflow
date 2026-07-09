"""Catalog of workflow-builder configuration options.

This is the single source of truth for the guided wizard (Section 3.1 of the
project specification). The frontend renders these steps dynamically; the
workflow engine consumes the user's selections to produce a workflow
definition, which in turn drives database schema generation.
"""

LIFECYCLE_PHASES = [
    {"id": "engineering", "name": "Engineering / Design", "order": 1},
    {"id": "procurement", "name": "Procurement", "order": 2},
    {"id": "logistics", "name": "Site Logistics & Storage", "order": 3},
    {"id": "installation", "name": "Mechanical Installation", "order": 4},
    {"id": "ei_interfaces", "name": "Electrical & I&C Interfaces", "order": 5},
    {"id": "testing", "name": "Testing", "order": 6},
    {"id": "precommissioning", "name": "Pre-commissioning", "order": 7},
    {"id": "commissioning", "name": "Commissioning", "order": 8},
    {"id": "fuel_load", "name": "Fuel Load & Startup", "order": 9},
    {"id": "cod", "name": "Commercial Operation (COD)", "order": 10},
]

REACTOR_TYPES = ["PWR", "BWR", "SMR", "Other"]

CONTRACT_STRUCTURES = ["EPC", "EPCM", "Split-package", "Owner's-engineer"]

SCOPE_BOUNDARIES = [
    {"id": "full_plant", "name": "Full plant"},
    {"id": "nuclear_island", "name": "Nuclear Island"},
    {"id": "turbine_island", "name": "Turbine Island"},
    {"id": "bop", "name": "Balance of Plant (BOP)"},
    {"id": "mechanical_only", "name": "Mechanical discipline only"},
]

WBS_DEPTHS = [1, 2, 3, 4, 5]

# Representative KKS-style system codes. Users may also add custom systems.
PLANT_SYSTEMS = [
    {"kks": "JEB", "name": "Primary Circuit", "island": "nuclear_island"},
    {"kks": "LBA", "name": "Secondary Circuit / Main Steam", "island": "turbine_island"},
    {"kks": "PE", "name": "Cooling Water", "island": "bop"},
    {"kks": "KLA", "name": "HVAC (Nuclear)", "island": "nuclear_island"},
    {"kks": "SMK", "name": "Cranes & Hoists", "island": "bop"},
    {"kks": "JND", "name": "Residual Heat Removal", "island": "nuclear_island"},
    {"kks": "LAB", "name": "Feedwater", "island": "turbine_island"},
    {"kks": "GHC", "name": "Fire Protection", "island": "bop"},
]

# Equipment classes with class-specific technical attribute sets (Section 9.1)
# and progress-weighting methods (Section 9.3).
EQUIPMENT_CLASSES = [
    {
        "id": "pump", "name": "Pumps", "weighting": "manhours",
        "attributes": ["flow_m3h", "head_m", "power_kw", "seal_type"],
    },
    {
        "id": "valve", "name": "Valves", "weighting": "count",
        "attributes": ["bore_mm", "pressure_class", "actuation", "end_connection"],
    },
    {
        "id": "heat_exchanger", "name": "Heat Exchangers", "weighting": "manhours",
        "attributes": ["duty_kw", "shell_material", "tube_material", "design_pressure_bar"],
    },
    {
        "id": "rpv", "name": "Reactor Pressure Vessel", "weighting": "manhours",
        "attributes": ["design_pressure_bar", "design_temp_c", "wall_thickness_mm"],
    },
    {
        "id": "steam_generator", "name": "Steam Generators", "weighting": "manhours",
        "attributes": ["tube_count", "heat_transfer_area_m2", "design_pressure_bar"],
    },
    {
        "id": "turbine", "name": "Turbines", "weighting": "manhours",
        "attributes": ["rated_power_mw", "speed_rpm", "stages"],
    },
    {
        "id": "tank", "name": "Tanks & Vessels", "weighting": "tonnes",
        "attributes": ["volume_m3", "material", "design_pressure_bar"],
    },
    {
        "id": "piping_spool", "name": "Piping Spools", "weighting": "tonnes",
        "attributes": ["line_class", "diameter_mm", "material", "weld_count"],
    },
    {
        "id": "crane", "name": "Cranes", "weighting": "manhours",
        "attributes": ["capacity_t", "span_m", "lift_height_m"],
    },
    {
        "id": "hvac_unit", "name": "HVAC Units", "weighting": "count",
        "attributes": ["airflow_m3h", "filtration_class", "cooling_capacity_kw"],
    },
]

PROCUREMENT_ROUTES = [
    {"id": "oem_direct", "name": "OEM direct"},
    {"id": "sub_vendor", "name": "Sub-vendor"},
    {"id": "national", "name": "National supply chain"},
]

CONTRACTOR_MODELS = [
    {"id": "single", "name": "Single mechanical contractor"},
    {"id": "multi_package", "name": "Multiple package contractors"},
]

COMMISSIONING_APPROACHES = [
    {"id": "system_based", "name": "System-based turnover"},
    {"id": "area_based", "name": "Area-based turnover"},
]

QA_REGIMES = ["ASME", "RCC-M", "National regulator"]

REPORTING_CADENCES = ["daily", "weekly", "monthly"]

SAFETY_CLASSES = ["SC1", "SC2", "SC3", "NNS"]  # NNS = non-nuclear safety

# Reason taxonomy for per-item blockers, so the dashboard can aggregate
# "how many items are blocked and why".
BLOCKER_REASONS = [
    {"id": "design_documentation", "name": "Design / documentation missing"},
    {"id": "material_delivery", "name": "Material / equipment delivery"},
    {"id": "predecessor_work", "name": "Predecessor work incomplete"},
    {"id": "resources_labour", "name": "Resources / labour availability"},
    {"id": "quality_ncr", "name": "Quality issue / open NCR"},
    {"id": "hold_point_release", "name": "Awaiting hold point release"},
    {"id": "site_access", "name": "Site / area access"},
    {"id": "other", "name": "Other"},
]


def option_catalog() -> dict:
    """Full catalog served to the wizard frontend."""
    return {
        "lifecycle_phases": LIFECYCLE_PHASES,
        "reactor_types": REACTOR_TYPES,
        "contract_structures": CONTRACT_STRUCTURES,
        "scope_boundaries": SCOPE_BOUNDARIES,
        "wbs_depths": WBS_DEPTHS,
        "plant_systems": PLANT_SYSTEMS,
        "equipment_classes": EQUIPMENT_CLASSES,
        "procurement_routes": PROCUREMENT_ROUTES,
        "contractor_models": CONTRACTOR_MODELS,
        "commissioning_approaches": COMMISSIONING_APPROACHES,
        "qa_regimes": QA_REGIMES,
        "reporting_cadences": REPORTING_CADENCES,
        "safety_classes": SAFETY_CLASSES,
        "blocker_reasons": BLOCKER_REASONS,
    }
