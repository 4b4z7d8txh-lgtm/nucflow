# Data dictionary

The project database is **generated from the workflow definition**
(schema-on-select). Base tables always exist; phase-conditional tables are
created only when the corresponding lifecycle phase is in the project scope.
Tag numbers and KKS system codes are the linking keys across all tables,
giving end-to-end traceability per component.

## Base tables (always generated)

### wbs_register
| Column | Type | Notes |
|---|---|---|
| wbs_code | TEXT PK | WBS code, hierarchical (e.g. `1.3.2`) |
| parent_wbs | TEXT FK → wbs_register | Parent node |
| level | INTEGER 1–5 | 1 = plant … 5 = component/tag level |
| description | TEXT | |
| plant_area | TEXT | |
| budgeted_hours / budgeted_cost | REAL | Earned-value basis for roll-ups |

### system_register
| Column | Type | Notes |
|---|---|---|
| kks_code | TEXT PK | KKS/plant system code (e.g. `JEB`) |
| name | TEXT | System name |
| discipline | TEXT | default `mechanical` |
| wbs_code | TEXT FK | Link into WBS |
| plant_area | TEXT | |

### tag_register — the master component register
| Column | Type | Notes |
|---|---|---|
| tag_number | TEXT PK | Unique tag ID, master key of the whole model |
| kks_code | TEXT FK → system_register | Parent system |
| wbs_code | TEXT FK → wbs_register | Cost/schedule link |
| equipment_class | TEXT | pump, valve, piping_spool, … (project-configured) |
| description | TEXT | |
| safety_class | TEXT | `SC1` `SC2` `SC3` `NNS` — drives hold-point generation |
| seismic_category | TEXT | I / II / NS |
| weight_kg, budgeted_hours | REAL | Roll-up weights (per-class weighting method) |
| location_building/elevation/room | TEXT | Physical location |
| current_state | TEXT | Lifecycle state-machine position (see below) |
| install_pct | REAL | Sub-milestone % while `installation_in_progress` |
| created_at, updated_at | TEXT | |

Indexes: `kks_code`, `equipment_class`, `current_state`.

Lifecycle states (project scope may clip the tail):
`ifc_released → po_placed → manufacturing → fat_passed → shipped → received →
in_storage → issued_to_contractor → installation_in_progress →
installation_complete → punch_cleared → tested → precommissioning_complete →
turned_over → commissioned → ready_for_operation`

### tag_attributes
Class-specific technical attributes as key/value rows (hybrid
relational + flexible attributes — valves carry `bore_mm`/`pressure_class`,
pumps carry `flow_m3h`/`head_m`, …). PK `(tag_number, attr_name)`.

### documents
Drawing/document register with revision control. PK `(doc_number, revision)`;
optional links to `tag_number` and `kks_code`.

### state_transitions — audit trail of the state machine
| Column | Notes |
|---|---|
| tag_number, from_state, to_state | What moved |
| transitioned_at, actor | When and by whom (required) |
| evidence_doc, note | Supporting evidence reference |

### hold_points
Auto-generated per tag from its safety class at tag creation.
| Column | Notes |
|---|---|
| tag_number, state_gate | Which lifecycle transition the point guards |
| hold_type | `hold` (must be `released` to pass) or `witness` (must be `witnessed`) |
| status | `open → scheduled → witnessed → released` |
| released_by, released_date | Sign-off record |

### blockers
Current blocker per item, recorded by the project manager at the item's
lifecycle stage; drives the blocked-items overview on the dashboard.
| Column | Notes |
|---|---|
| tag_number | FK → tag_register |
| state | Lifecycle stage the item was at when blocked (`not_started` if none) |
| reason_category | Taxonomy id: `design_documentation`, `material_delivery`, `predecessor_work`, `resources_labour`, `quality_ncr`, `hold_point_release`, `site_access`, `other` |
| description | Free-text detail |
| raised_by, raised_date | Who flagged it, when |
| status | `open` / `cleared` (cleared rows are kept as history) |
| cleared_by, cleared_date | Resolution record |

Indexes: `tag_number`, `status`. The table is added to older project
databases automatically on connect.

### kpi_snapshots
Date-stamped progress/EVM/safety snapshots at `plant`, `system` or `tag`
level: `progress_pct`, `planned_pct`, `earned_value`, `planned_value`,
`actual_cost`, `safety_incidents`, `trir`. Feeds the S-curve and SPI/CPI.

### audit_log
Every mutation: timestamp, actor, action, entity, ref, detail.

## Phase-conditional tables

| Table | Generated when phase | Key content |
|---|---|---|
| procurement | Procurement | PO number/value, vendor, route, FAT planned/actual/result, ETA, actual delivery, logistics status. PK `(po_number, tag_number)` |
| site_receipt | Site Logistics & Storage | Receipt inspection, preservation status, storage location, damage reports |
| installation | Mechanical Installation | Work package ID, contractor, planned/actual start-finish, % complete, man-hours budget/actual. PK `(work_package_id, tag_number)` |
| punch_items | Mechanical Installation | Category A/B/C, raised/closed dates, status |
| ncr | Mechanical Installation | Non-conformance reports, severity, status |
| testing | Testing | Test type, procedure ref, result, NDE report ref, inspector |
| commissioning | Commissioning | Turnover package per system, status (`open → walked_down → turned_over → accepted`), functional test result |

## Meta database (`data/meta.db`)

| Table | Purpose |
|---|---|
| projects | id, name, slug, current approved version |
| workflow_versions | Full JSON definition per version, change log, status (`draft → approved → superseded`), created/approved by+at — nuclear configuration control |
