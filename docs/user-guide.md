# User guide — workflow builder & dashboard

Open `http://localhost:8000` after starting the server
(`uvicorn backend.app.main:app`). The header's project selector switches
between projects; all tabs act on the selected project.

## 1. Building a workflow (Workflow builder tab)

The guided wizard walks through six steps. Every selection shapes both the
workflow map and the database schema that will be generated:

1. **Project** — name, reactor/plant type (PWR/BWR/SMR/other), contract
   structure (EPC/EPCM/split-package/owner's-engineer).
2. **Scope** — scope boundary (full plant, nuclear island, turbine island,
   BOP, mechanical-only) and WBS depth. The boundary decides which lifecycle
   phases are included: a mechanical-only scope, for example, drops
   commissioning and fuel-load phases, their database tables, and the
   corresponding tag lifecycle states.
3. **Systems** — pick the KKS plant systems in your contract scope.
4. **Equipment** — pick equipment classes. Each class brings its own
   technical attribute set (bore/pressure class for valves, flow/head for
   pumps…), a progress-weighting method (count / tonnes / man-hours) and
   auto-generated hold-point rules.
5. **Execution & QA** — contractor model, commissioning approach
   (system- vs area-based turnover), QA regime (ASME / RCC-M / national
   regulator), reporting cadence.
6. **Review** — shows the generated workflow map (phases, stage gates, hold
   points, equipment tracks) and the list of database tables that will be
   created. **Create project & generate database** writes the migration
   script and creates the live database.

## 2. Reading the workflow map (Workflow map tab)

- Blue boxes are lifecycle phases in execution order; equipment-class tracks
  feed Mechanical Installation.
- Hollow diamonds are stage gates; **red diamonds are hold points** — QA
  gates that require release before entering the next phase.
- Below the map: the tag lifecycle state machine for this scope and the
  hold/witness point rules per safety class.
- Download the **workflow definition (JSON)** — the machine-readable
  blueprint — or the **migration SQL** for the current version.

## 3. Entering data (Data input tab)

- **Tag register** — every component with its current lifecycle state. The
  *Advance* button moves a tag to its next state; the server asks for the
  actor (audit trail) and an evidence document reference. Transitions past an
  unreleased hold point are rejected — release the point first.
- **Open hold & witness points** — witness points are first *witnessed*
  (inspector invited, work may proceed), hold points must be *released* by
  the inspector.
- **Add equipment tag** — creating a tag automatically generates its
  hold/witness points from the selected safety class.
- **Bulk CSV import** — paste CSV (header row + data rows) for any in-scope
  entity. This is the batch-sync path for contractor data (installation
  progress, test results, KPI snapshots).

## 4. Reading the dashboard (Dashboard tab)

- **Hero tile** — plant physical progress, rolled up bottom-up from tag
  state (weighted by tonnes / man-hours / count per equipment class, then by
  budgeted hours across systems). Never manually entered.
- **SPI / CPI** — earned-value indices from the latest plant KPI snapshot.
- **S-curve** — planned vs actual progress over time; hover for exact values
  on any date.
- **Progress by system** — click a bar to drill down to tag-level status.
- **Tags by lifecycle state** — where the fleet of components sits in the
  pipeline.
- **KPI table** — procurement (PO placement, FAT pass rate, on-time
  delivery, expediting alerts), installation (work packages, punch list by
  category), commissioning (turnover packages, functional tests), quality
  (NCRs, TRIR).
- **Alerts & exceptions** — open SC1/SC2 hold points, safety-class equipment
  delivery delays, work packages past planned finish.

## 5. Changing the workflow later (Configuration control tab)

Workflow maps are under configuration control: create a new version through
the API (or re-run the wizard selections with a change log), then approve it
here. Approval supersedes the old version and applies the schema additions.
The full version history — who created, who approved, when — is retained for
regulatory inspection.
