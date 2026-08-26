/* NucFlow static-demo shim.
 *
 * Reimplements the FastAPI backend in the browser over a snapshot of the
 * demo project's tables (window.NUCFLOW_DEMO), by intercepting fetch('/api/…').
 * Mutations (transitions, hold points, blockers, new tags, CSV import, new
 * projects) work against in-memory state and reset on reload.
 */
(function () {
  "use strict";
  const D = window.NUCFLOW_DEMO;
  let NEXT_ID = 100000;

  /* ---- constants ported from backend/app/state_machine.py ---- */
  const LIFECYCLE = [
    ["ifc_released", "Engineering released (IFC)", "engineering"],
    ["po_placed", "PO placed", "procurement"],
    ["manufacturing", "Manufacturing in progress", "procurement"],
    ["fat_passed", "FAT passed", "procurement"],
    ["shipped", "Shipped / in transit", "procurement"],
    ["received", "Received at site", "logistics"],
    ["in_storage", "In storage / under preservation", "logistics"],
    ["issued_to_contractor", "Issued to installation contractor", "installation"],
    ["installation_in_progress", "Installation in progress", "installation"],
    ["installation_complete", "Installation complete", "installation"],
    ["punch_cleared", "Punch list cleared", "installation"],
    ["tested", "Tested", "testing"],
    ["precommissioning_complete", "Pre-commissioning complete", "precommissioning"],
    ["turned_over", "Turned over to commissioning", "commissioning"],
    ["commissioned", "Commissioned / system accepted", "commissioning"],
    ["ready_for_operation", "Ready for fuel load / operation", "fuel_load"],
  ];
  const LABELS = Object.fromEntries(LIFECYCLE.map(([i, l]) => [i, l]));
  const HOLD_RULES = {
    SC1: [["fat_passed", "hold", "FAT hold point — regulator/owner release required"],
          ["installation_complete", "hold", "Weld NDE hold point (Safety Class 1)"],
          ["tested", "hold", "Pressure test hold point — inspector release"]],
    SC2: [["fat_passed", "witness", "FAT witness point"],
          ["tested", "hold", "Pressure test hold point — inspector release"]],
    SC3: [["tested", "witness", "Pressure test witness point"]],
    NNS: [],
  };
  const SCOPE_PHASES = {
    full_plant: null, // all
    nuclear_island: ["engineering", "procurement", "logistics", "installation",
      "ei_interfaces", "testing", "precommissioning", "commissioning",
      "fuel_load", "cod"],
    turbine_island: ["engineering", "procurement", "logistics", "installation",
      "ei_interfaces", "testing", "precommissioning", "commissioning", "cod"],
    bop: ["engineering", "procurement", "logistics", "installation",
      "ei_interfaces", "testing", "precommissioning", "commissioning", "cod"],
    mechanical_only: ["engineering", "procurement", "logistics", "installation",
      "testing", "precommissioning"],
  };
  const BASE_ENTITIES = ["wbs_register", "system_register", "tag_register",
    "tag_attributes", "documents", "state_transitions", "hold_points",
    "blockers", "kpi_snapshots", "audit_log"];
  const PHASE_ENTITIES = {
    procurement: ["procurement"], logistics: ["site_receipt"],
    installation: ["installation", "punch_items", "ncr"],
    testing: ["testing"], commissioning: ["commissioning"],
  };
  const CREDIT = {
    ifc_released: 0.05, po_placed: 0.10, manufacturing: 0.20, fat_passed: 0.30,
    shipped: 0.35, received: 0.40, in_storage: 0.42, issued_to_contractor: 0.45,
    installation_in_progress: 0.45, installation_complete: 0.70,
    punch_cleared: 0.75, tested: 0.85, precommissioning_complete: 0.90,
    turned_over: 0.93, commissioned: 0.98, ready_for_operation: 1.00,
  };

  const now = () => new Date().toISOString().slice(0, 19).replace("T", " ");
  const today = () => new Date().toISOString().slice(0, 10);
  const r2 = (x) => Math.round(x * 100) / 100;
  const r1 = (x) => Math.round(x * 10) / 10;
  const ok = (x, status = 200) => new Response(JSON.stringify(x), { status });
  const err = (detail, status = 400) => ok({ detail }, status);

  const proj = (id) => D.projects.find((p) => p.id === Number(id));
  const T = (p, name) => p.tables[name] || (p.tables[name] = []);

  /* ---------------- kpi.py ports ---------------- */
  function tagProgress(t) {
    let c = t.current_state ? (CREDIT[t.current_state] || 0) : 0;
    if (t.current_state === "installation_in_progress")
      c += (t.install_pct || 0) / 100 * 0.25;
    return r2(c * 100);
  }
  function tagWeight(t, weighting) {
    const m = weighting[t.equipment_class] || "count";
    if (m === "tonnes") return Math.max((t.weight_kg || 0) / 1000, 0.001);
    if (m === "manhours") return Math.max(t.budgeted_hours || 0, 0.001);
    return 1;
  }
  function rollup(p) {
    const weighting = Object.fromEntries(
      p.definition.equipment_classes.map((c) => [c.id, c.weighting]));
    const names = Object.fromEntries(p.definition.systems.map((s) => [s.kks, s.name]));
    const sys = {};
    for (const t of T(p, "tag_register")) {
      const s = sys[t.kks_code] || (sys[t.kks_code] =
        { kks_code: t.kks_code, tag_count: 0, wsum: 0, psum: 0, budgeted_hours: 0 });
      const w = tagWeight(t, weighting);
      s.tag_count += 1; s.wsum += w; s.psum += w * tagProgress(t);
      s.budgeted_hours += t.budgeted_hours || 0;
    }
    let pw = 0, pp = 0;
    const out = Object.values(sys).map((s) => {
      const pct = s.wsum ? r2(s.psum / s.wsum) : 0;
      const h = s.budgeted_hours || 0.001;
      pw += h; pp += h * pct;
      return { kks_code: s.kks_code, name: names[s.kks_code] || s.kks_code,
               tag_count: s.tag_count, progress_pct: pct,
               budgeted_hours: r1(s.budgeted_hours) };
    }).sort((a, b) => a.kks_code < b.kks_code ? -1 : 1);
    return { plant_progress_pct: pw ? r2(pp / pw) : 0, systems: out,
             total_tags: T(p, "tag_register").length };
  }
  function systemTags(p, kks) {
    return T(p, "tag_register").filter((t) => t.kks_code === kks)
      .sort((a, b) => a.tag_number < b.tag_number ? -1 : 1)
      .map((t) => ({ tag_number: t.tag_number, equipment_class: t.equipment_class,
        safety_class: t.safety_class, current_state: t.current_state,
        install_pct: t.install_pct, weight_kg: t.weight_kg,
        budgeted_hours: t.budgeted_hours, description: t.description,
        progress_pct: tagProgress(t) }));
  }
  function scheduleCost(p) {
    const s = T(p, "kpi_snapshots").filter((r) => r.level === "plant")
      .sort((a, b) => a.snapshot_date < b.snapshot_date ? -1 : 1)
      .map((r) => ({ snapshot_date: r.snapshot_date, progress_pct: r.progress_pct,
        planned_pct: r.planned_pct, earned_value: r.earned_value,
        planned_value: r.planned_value, actual_cost: r.actual_cost,
        safety_incidents: r.safety_incidents, trir: r.trir }));
    const last = s[s.length - 1] || null;
    return { s_curve: s,
      spi: last && last.planned_value ? Math.round(last.earned_value / last.planned_value * 1000) / 1000 : null,
      cpi: last && last.actual_cost ? Math.round(last.earned_value / last.actual_cost * 1000) / 1000 : null,
      latest_snapshot: last };
  }
  function procurementKpis(p) {
    const proc = T(p, "procurement");
    const total = T(p, "tag_register").length;
    const placed = new Set(proc.map((r) => r.tag_number)).size;
    const fatDone = proc.filter((r) => r.fat_actual);
    const passed = fatDone.filter((r) => r.fat_result === "pass").length;
    const failed = fatDone.filter((r) => r.fat_result === "fail").length;
    const delivered = proc.filter((r) => r.delivered_actual);
    const onTime = delivered.filter((r) => r.delivered_actual <= r.eta).length;
    const late = proc.filter((r) => !r.delivered_actual && r.eta && r.eta < today()).length;
    return {
      po_placement_pct: total ? r1(100 * placed / total) : 0,
      fat_pass_rate_pct: (passed + failed) ? r1(100 * passed / (passed + failed)) : null,
      on_time_delivery_pct: delivered.length ? r1(100 * onTime / delivered.length) : null,
      expediting_alerts: late,
    };
  }
  function installationKpis(p) {
    const inst = T(p, "installation");
    const total = new Set(inst.map((r) => r.work_package_id)).size;
    const done = new Set(inst.filter((r) => r.actual_finish)
      .map((r) => r.work_package_id)).size;
    const byCat = {};
    for (const r of T(p, "punch_items")) {
      const c = byCat[r.category] || (byCat[r.category] = { category: r.category, open: 0, closed: 0 });
      c[r.status === "open" ? "open" : "closed"] += 1;
    }
    return { work_packages_total: total, work_packages_complete: done,
      wp_completion_pct: total ? r1(100 * done / total) : 0,
      punch_by_category: Object.values(byCat).sort((a, b) => a.category < b.category ? -1 : 1) };
  }
  function qualitySafety(p) {
    const ncr = T(p, "ncr");
    const hp = T(p, "hold_points");
    const released = hp.filter((h) => h.status === "released").length;
    const snaps = T(p, "kpi_snapshots").filter((r) => r.level === "plant")
      .sort((a, b) => a.snapshot_date < b.snapshot_date ? 1 : -1);
    return { ncr_total: ncr.length,
      ncr_open: ncr.filter((r) => r.status === "open").length,
      hold_points_total: hp.length, hold_points_released: released,
      hold_point_closure_pct: hp.length ? r1(100 * released / hp.length) : null,
      trir: snaps[0] ? snaps[0].trir : null,
      safety_incidents: snaps[0] ? snaps[0].safety_incidents : 0 };
  }
  function commissioningKpis(p) {
    if (!p.definition.entities.includes("commissioning")) return { enabled: false };
    const c = T(p, "commissioning");
    const ft = c.filter((r) => r.functional_test_result);
    const ftPass = ft.filter((r) => r.functional_test_result === "pass").length;
    return { enabled: true, turnover_packages_total: c.length,
      turnover_packages_accepted: c.filter((r) => r.status === "accepted").length,
      turned_over: c.filter((r) => r.status === "turned_over").length,
      functional_test_pass_pct: ft.length ? r1(100 * ftPass / ft.length) : null };
  }
  function blockerKpis(p) {
    const open = T(p, "blockers").filter((b) => b.status === "open");
    const group = (key) => {
      const m = {};
      for (const b of open) {
        const g = m[b[key]] || (m[b[key]] = { count: 0, tags: new Set() });
        g.count += 1; g.tags.add(b.tag_number);
      }
      return m;
    };
    const byReason = Object.entries(group("reason_category"))
      .map(([k, v]) => ({ reason_category: k, count: v.count, tags: v.tags.size }))
      .sort((a, b) => b.count - a.count);
    const byState = Object.entries(group("state"))
      .map(([k, v]) => ({ state: k, tags: v.tags.size }))
      .sort((a, b) => b.tags - a.tags);
    return { open_blockers: open.length,
      blocked_tags: new Set(open.map((b) => b.tag_number)).size,
      cleared_blockers: T(p, "blockers").filter((b) => b.status === "cleared").length,
      by_reason: byReason, by_state: byState };
  }
  function alerts(p) {
    const out = [];
    const tagsBy = Object.fromEntries(T(p, "tag_register").map((t) => [t.tag_number, t]));
    for (const b of T(p, "blockers").filter((x) => x.status === "open").slice(0, 50)) {
      const sc = (tagsBy[b.tag_number] || {}).safety_class || "NNS";
      out.push({ severity: ["SC1", "SC2"].includes(sc) ? "high" : "medium",
        type: "blocked_item", tag_number: b.tag_number,
        message: `Blocked at '${b.state}' — ${b.reason_category} (${sc})` });
    }
    for (const h of T(p, "hold_points").filter((x) => x.status === "open")) {
      const t = tagsBy[h.tag_number];
      if (t && ["SC1", "SC2"].includes(t.safety_class))
        out.push({ severity: "high", type: "open_hold_point",
          tag_number: h.tag_number,
          message: `Open ${t.safety_class} hold point: ${h.description || ""}` });
    }
    for (const r of T(p, "procurement")) {
      const t = tagsBy[r.tag_number];
      if (!r.delivered_actual && r.eta && r.eta < today() && t &&
          ["SC1", "SC2"].includes(t.safety_class))
        out.push({ severity: "high", type: "safety_class_delivery_delay",
          tag_number: r.tag_number,
          message: `${t.safety_class} equipment overdue (ETA ${r.eta})` });
    }
    for (const r of T(p, "installation")) {
      if (!r.actual_finish && r.planned_finish && r.planned_finish < today())
        out.push({ severity: "medium", type: "schedule_slippage",
          tag_number: r.tag_number,
          message: `Work package ${r.work_package_id} past planned finish ${r.planned_finish}` });
    }
    return out.slice(0, 150);
  }
  function stateDistribution(p) {
    const counts = {};
    for (const t of T(p, "tag_register"))
      counts[t.current_state || "not_started"] = (counts[t.current_state || "not_started"] || 0) + 1;
    const out = [{ state: "not_started", label: "Not started",
                   count: counts.not_started || 0 }];
    for (const [sid, label] of LIFECYCLE)
      out.push({ state: sid, label, count: counts[sid] || 0 });
    return out;
  }

  /* ---------------- services.py ports ---------------- */
  function timeline(p, tagNo) {
    const t = T(p, "tag_register").find((x) => x.tag_number === tagNo);
    if (!t) return err(`Tag '${tagNo}' not found`, 404);
    const states = p.definition.lifecycle_states;
    const entered = {};
    for (const r of T(p, "state_transitions")
        .filter((x) => x.tag_number === tagNo)
        .sort((a, b) => a.transitioned_at < b.transitioned_at ? -1 : 1))
      if (!(r.to_state in entered))
        entered[r.to_state] = [r.transitioned_at, r.actor, r.evidence_doc];
    const hps = {};
    for (const h of T(p, "hold_points").filter((x) => x.tag_number === tagNo))
      (hps[h.state_gate] = hps[h.state_gate] || []).push(h);
    const open = T(p, "blockers")
      .filter((b) => b.tag_number === tagNo && b.status === "open");
    const cur = states.indexOf(t.current_state);
    const steps = states.map((sid, i) => {
      const s = entered[sid], n = i + 1 < states.length ? entered[states[i + 1]] : null;
      const status = i < cur ? "complete" : i === cur ? "in_progress" : "not_started";
      return { state: sid, label: LABELS[sid] || sid, status,
        started_at: s ? s[0] : null, started_by: s ? s[1] : null,
        evidence_doc: s ? s[2] : null,
        finished_at: n && status === "complete" ? n[0] : null,
        hold_points: hps[sid] || [],
        blockers: open.filter((b) => b.state === sid) };
    });
    return ok({ tag: t, steps, open_blockers: open });
  }
  function flowSummary(p) {
    const states = p.definition.lifecycle_states;
    const idx = Object.fromEntries(states.map((s, i) => [s, i]));
    const at = states.map(() => 0), completed = states.map(() => 0);
    let notStarted = 0;
    for (const t of T(p, "tag_register")) {
      const i = idx[t.current_state];
      if (i === undefined) { notStarted += 1; continue; }
      at[i] += 1;
      for (let j = 0; j < i; j++) completed[j] += 1;
    }
    const blocked = { not_started: new Set() };
    for (const s of states) blocked[s] = new Set();
    for (const b of T(p, "blockers").filter((x) => x.status === "open"))
      if (blocked[b.state]) blocked[b.state].add(b.tag_number);
    return ok({ total_tags: T(p, "tag_register").length,
      not_started: { count: notStarted, blocked: blocked.not_started.size },
      stages: states.map((s, i) => ({ state: s, label: LABELS[s] || s,
        at: at[i], completed: completed[i], blocked: blocked[s].size })) });
  }
  function stageTags(p, state) {
    const states = p.definition.lifecycle_states;
    const i = states.indexOf(state);
    if (i < 0) return err(`State '${state}' is not in this project's lifecycle`, 404);
    const later = new Set(states.slice(i + 1));
    const trans = T(p, "state_transitions");
    const enteredAt = (tag, st) => {
      const r = trans.filter((x) => x.tag_number === tag && x.to_state === st)
        .map((x) => x.transitioned_at).sort();
      return r[0] || null;
    };
    const leftAt = (tag, st) => {
      const r = trans.filter((x) => x.tag_number === tag && x.from_state === st)
        .map((x) => x.transitioned_at).sort();
      return r[0] || null;
    };
    const openBl = {};
    for (const b of T(p, "blockers")
        .filter((x) => x.status === "open" && x.state === state))
      (openBl[b.tag_number] = openBl[b.tag_number] || []).push(
        { reason_category: b.reason_category, description: b.description });
    const inProgress = T(p, "tag_register").filter((t) => t.current_state === state)
      .sort((a, b) => a.tag_number < b.tag_number ? -1 : 1)
      .map((t) => ({ tag_number: t.tag_number, equipment_class: t.equipment_class,
        kks_code: t.kks_code, safety_class: t.safety_class,
        install_pct: t.install_pct, entered_at: enteredAt(t.tag_number, state),
        blockers: openBl[t.tag_number] || [] }));
    const completed = T(p, "tag_register")
      .filter((t) => later.has(t.current_state))
      .sort((a, b) => a.tag_number < b.tag_number ? -1 : 1)
      .map((t) => ({ tag_number: t.tag_number, equipment_class: t.equipment_class,
        kks_code: t.kks_code, safety_class: t.safety_class,
        current_state: t.current_state, completed_at: leftAt(t.tag_number, state) }));
    return ok({ state, in_progress: inProgress, completed });
  }
  function doTransition(p, tagNo, body) {
    const t = T(p, "tag_register").find((x) => x.tag_number === tagNo);
    if (!t) return err(`Tag '${tagNo}' not found`, 404);
    const states = p.definition.lifecycle_states;
    const target = body.target_state;
    if (!states.includes(target))
      return err(`State '${target}' is not applicable to this project scope`, 409);
    const cur = states.indexOf(t.current_state);
    if (states.indexOf(target) !== cur + 1)
      return err(`Illegal transition: expected next state '${states[cur + 1] || "(none)"}' but got '${target}'`, 409);
    for (const h of T(p, "hold_points")
        .filter((x) => x.tag_number === tagNo && x.state_gate === target)) {
      if (h.hold_type === "hold" && h.status !== "released")
        return err(`Blocked by unreleased hold point at '${target}': ${h.description || ""}`, 409);
      if (h.hold_type === "witness" && !["witnessed", "released"].includes(h.status))
        return err(`Blocked by witness point not yet witnessed at '${target}': ${h.description || ""}`, 409);
    }
    T(p, "state_transitions").push({ id: NEXT_ID++, tag_number: tagNo,
      from_state: t.current_state, to_state: target, transitioned_at: now(),
      actor: body.actor, evidence_doc: body.evidence_doc || "", note: body.note || "" });
    t.current_state = target;
    if (body.install_pct != null) t.install_pct = body.install_pct;
    return ok({ tag_number: tagNo, current_state: target });
  }
  function insertTag(p, payload) {
    const classes = new Set(p.definition.equipment_classes.map((c) => c.id));
    const systems = new Set(p.definition.systems.map((s) => s.kks));
    if (!classes.has(payload.equipment_class))
      return err(`Equipment class '${payload.equipment_class}' is not in this project's workflow`);
    if (!systems.has(payload.kks_code))
      return err(`System '${payload.kks_code}' is not in this project's workflow`);
    if (T(p, "tag_register").some((t) => t.tag_number === payload.tag_number))
      return err(`Tag '${payload.tag_number}' already exists`, 409);
    const safety = payload.safety_class || "NNS";
    T(p, "tag_register").push({ tag_number: payload.tag_number,
      kks_code: payload.kks_code, wbs_code: payload.wbs_code || null,
      equipment_class: payload.equipment_class,
      description: payload.description || null, safety_class: safety,
      seismic_category: payload.seismic_category || "NS",
      weight_kg: Number(payload.weight_kg || 0),
      budgeted_hours: Number(payload.budgeted_hours || 0),
      location_building: payload.location_building || null,
      location_elevation: null, location_room: null,
      current_state: null, install_pct: 0, created_at: now(), updated_at: now() });
    for (const rule of (p.definition.hold_point_rules[safety] || []))
      T(p, "hold_points").push({ id: NEXT_ID++, tag_number: payload.tag_number,
        state_gate: rule.state_gate, hold_type: rule.hold_type,
        description: rule.description, status: "open",
        released_by: null, released_date: null });
    return ok({ tag_number: payload.tag_number, status: "created" }, 201);
  }

  /* ---------------- workflow.py port (builder preview / create) -------- */
  function buildDefinition(sel) {
    const opt = D.options;
    for (const k of ["project_name", "reactor_type", "contract_structure",
                     "scope_boundary", "wbs_depth", "systems",
                     "equipment_classes", "contractor_model", "qa_regime",
                     "reporting_cadence"])
      if (sel[k] == null || sel[k] === "" || (Array.isArray(sel[k]) && !sel[k].length))
        throw new Error(`Missing required selection: '${k}'`);
    const known = Object.fromEntries(opt.plant_systems.map((s) => [s.kks, s]));
    const systems = sel.systems.map((s) => {
      if (typeof s === "string") {
        if (!known[s]) throw new Error(`Unknown system code: ${s}`);
        return { kks: s, name: known[s].name };
      }
      return { kks: s.kks, name: s.name };
    });
    const cat = Object.fromEntries(opt.equipment_classes.map((c) => [c.id, c]));
    const eq = sel.equipment_classes.map((cid) => {
      if (!cat[cid]) throw new Error(`Unknown equipment class: ${cid}`);
      return { id: cid, name: cat[cid].name, attributes: cat[cid].attributes,
        weighting: cat[cid].weighting,
        procurement_route: (sel.procurement_routes || {})[cid] || "oem_direct" };
    });
    const phaseIds = new Set(SCOPE_PHASES[sel.scope_boundary] ||
      opt.lifecycle_phases.map((p) => p.id));
    const phases = opt.lifecycle_phases.filter((p) => phaseIds.has(p.id));
    const states = LIFECYCLE.filter(([, , ph]) => phaseIds.has(ph)).map(([i]) => i);
    const holdRules = {};
    for (const [sc, rules] of Object.entries(HOLD_RULES))
      holdRules[sc] = rules.filter(([g]) => states.includes(g))
        .map(([g, ty, de]) => ({ state_gate: g, hold_type: ty, description: de }));
    const entities = [...BASE_ENTITIES];
    for (const [pid, ents] of Object.entries(PHASE_ENTITIES))
      if (phaseIds.has(pid)) entities.push(...ents);
    const nodes = [], edges = [];
    const ordered = [...phases].sort((a, b) => a.order - b.order);
    for (const p of ordered)
      nodes.push({ id: p.id, type: "phase", label: p.name, order: p.order });
    for (let i = 0; i + 1 < ordered.length; i++) {
      const a = ordered[i], b = ordered[i + 1];
      const gid = `gate_${a.id}_${b.id}`;
      const gt = ["testing", "commissioning", "fuel_load"].includes(b.id) ? "hold" : "gate";
      nodes.push({ id: gid, type: gt,
        label: `${gt === "hold" ? "Hold point" : "Stage gate"} (${sel.qa_regime})`,
        order: a.order });
      edges.push({ from: a.id, to: gid }, { from: gid, to: b.id });
    }
    if (ordered.some((p) => p.id === "installation"))
      for (const c of eq) {
        nodes.push({ id: `class_${c.id}`, type: "equipment_class",
          label: c.name, order: 0 });
        edges.push({ from: `class_${c.id}`, to: "installation" });
      }
    return {
      schema_version: 1, created_at: new Date().toISOString(),
      project: { name: sel.project_name, reactor_type: sel.reactor_type,
        contract_structure: sel.contract_structure,
        scope_boundary: sel.scope_boundary, wbs_depth: Number(sel.wbs_depth),
        contractor_model: sel.contractor_model,
        commissioning_approach: sel.commissioning_approach || "system_based",
        qa_regime: sel.qa_regime, reporting_cadence: sel.reporting_cadence },
      phases, systems, equipment_classes: eq, lifecycle_states: states,
      hold_point_rules: holdRules, entities,
      workflow_map: { nodes, edges },
    };
  }

  function parseCsv(text) {
    const lines = text.trim().split(/\r?\n/).filter((l) => l.trim());
    if (lines.length < 2) return [];
    const head = lines[0].split(",").map((h) => h.trim());
    return lines.slice(1).map((l) => {
      const cells = l.split(",");
      return Object.fromEntries(head.map((h, i) => [h, (cells[i] || "").trim()]));
    });
  }

  const ENTITY_SET = new Set(["wbs_register", "system_register", "tag_register",
    "tag_attributes", "documents", "procurement", "site_receipt",
    "installation", "punch_items", "ncr", "testing", "commissioning",
    "kpi_snapshots", "hold_points", "state_transitions", "audit_log",
    "blockers"]);

  /* ---------------- router ---------------- */
  function route(method, path, body) {
    const seg = path.split("/").filter(Boolean).slice(1); // drop 'api'
    const m = (pattern) => {
      const ps = pattern.split("/");
      if (ps.length !== seg.length) return null;
      const out = [];
      for (let i = 0; i < ps.length; i++) {
        if (ps[i] === "*") out.push(decodeURIComponent(seg[i]));
        else if (ps[i] !== seg[i]) return null;
      }
      return out;
    };
    let a;

    if (method === "GET" && m("options")) return ok(D.options);
    if (method === "POST" && m("preview-definition")) {
      try { return ok(buildDefinition(body)); }
      catch (e) { return err(e.message, 422); }
    }
    if (method === "GET" && m("projects"))
      return ok(D.projects.map((p) => ({ id: p.id, name: p.name, slug: p.slug,
        created_at: p.created_at, current_version: p.current_version })));
    if (method === "POST" && m("projects")) {
      let def;
      try { def = buildDefinition(body.selections); }
      catch (e) { return err(e.message, 422); }
      const slug = def.project.name.toLowerCase().replace(/[^a-z0-9]+/g, "_")
        .replace(/^_+|_+$/g, "") || "project";
      if (D.projects.some((p) => p.slug === slug))
        return err(`Project '${def.project.name}' already exists`, 409);
      const id = Math.max(...D.projects.map((p) => p.id)) + 1;
      D.projects.push({ id, name: def.project.name, slug, created_at: now(),
        current_version: 1, definition: def,
        versions: [{ version: 1, change_log: "Initial workflow definition",
          status: "approved", created_by: body.actor, created_at: now(),
          approved_by: body.actor, approved_at: now() }],
        tables: {} });
      return ok({ project_id: id, slug, version: 1,
        migration: "(in-memory demo — run locally for real migrations)",
        definition: def }, 201);
    }

    if ((a = m("projects/*")) && method === "GET") {
      const p = proj(a[0]);
      return p ? ok({ id: p.id, name: p.name, slug: p.slug,
        created_at: p.created_at, current_version: p.current_version,
        definition: p.definition }) : err("Project not found", 404);
    }
    const P = (i) => proj(i);

    if ((a = m("projects/*/definition")) && method === "GET")
      return ok(P(a[0]).definition);
    if ((a = m("projects/*/workflow-map")) && method === "GET")
      return ok(P(a[0]).definition.workflow_map);
    if ((a = m("projects/*/migration")) && method === "GET")
      return new Response("-- Static demo: migration scripts are generated by " +
        "the real backend.\n-- Run `uvicorn backend.app.main:app` locally to " +
        "produce them.\n", { status: 200 });
    if ((a = m("projects/*/versions")) && method === "GET")
      return ok(P(a[0]).versions);
    if ((a = m("projects/*/versions")) && method === "POST") {
      const p = P(a[0]);
      let def;
      try { def = buildDefinition(body.selections); }
      catch (e) { return err(e.message, 422); }
      const v = p.versions.length + 1;
      p.versions.push({ version: v, change_log: body.change_log,
        status: "draft", created_by: body.actor, created_at: now(),
        approved_by: null, approved_at: null, _definition: def });
      return ok({ project_id: p.id, version: v, status: "draft" }, 201);
    }
    if ((a = m("projects/*/versions/*/approve")) && method === "POST") {
      const p = P(a[0]);
      const v = p.versions.find((x) => x.version === Number(a[1]));
      if (!v) return err("Version not found", 404);
      if (v.status !== "draft")
        return err(`Version is '${v.status}', only drafts can be approved`);
      const cur = p.versions.find((x) => x.version === p.current_version);
      if (cur) cur.status = "superseded";
      v.status = "approved"; v.approved_by = body.actor; v.approved_at = now();
      p.current_version = v.version;
      if (v._definition) p.definition = v._definition;
      return ok({ project_id: p.id, version: v.version, status: "approved",
        migration: "(in-memory demo)" });
    }

    if ((a = m("projects/*/tags")) && method === "POST")
      return insertTag(P(a[0]), body);
    if ((a = m("projects/*/tags/*/transition")) && method === "POST")
      return doTransition(P(a[0]), a[1], body);
    if ((a = m("projects/*/tags/*/timeline")) && method === "GET")
      return timeline(P(a[0]), a[1]);
    if ((a = m("projects/*/tags/*/blockers")) && method === "POST") {
      const p = P(a[0]);
      const t = T(p, "tag_register").find((x) => x.tag_number === a[1]);
      if (!t) return err(`Tag '${a[1]}' not found`, 404);
      if (!(D.options.blocker_reasons || []).some((r) => r.id === body.reason_category))
        return err(`Unknown blocker reason: '${body.reason_category}'`);
      const state = t.current_state || "not_started";
      const id = NEXT_ID++;
      T(p, "blockers").push({ id, tag_number: a[1], state,
        reason_category: body.reason_category, description: body.description || "",
        raised_by: body.actor, raised_date: now(), status: "open",
        cleared_by: null, cleared_date: null });
      return ok({ id, tag_number: a[1], state,
        reason_category: body.reason_category, status: "open" }, 201);
    }
    if ((a = m("projects/*/blockers/*")) && method === "PATCH") {
      const b = T(P(a[0]), "blockers").find((x) => x.id === Number(a[1]));
      if (!b) return err("Blocker not found", 404);
      if (b.status === "cleared") return err("Blocker is already cleared", 409);
      b.status = "cleared"; b.cleared_by = body.actor; b.cleared_date = now();
      return ok({ id: b.id, status: "cleared" });
    }
    if ((a = m("projects/*/hold-points/*")) && method === "PATCH") {
      const h = T(P(a[0]), "hold_points").find((x) => x.id === Number(a[1]));
      if (!h) return err("Hold point not found", 404);
      h.status = body.status;
      if (body.status === "released") {
        h.released_by = body.actor; h.released_date = now();
      }
      return ok({ id: h.id, status: h.status });
    }

    if ((a = m("projects/*/entities/*"))) {
      const p = P(a[0]);
      if (!ENTITY_SET.has(a[1])) return err(`Unknown entity '${a[1]}'`, 404);
      if (!p.definition.entities.includes(a[1]) && a[1] !== "blockers")
        return err(`Entity '${a[1]}' not in this project's scope`);
      if (method === "GET") return ok(T(p, a[1]));
      if (method === "POST") {
        for (const r of body.rows) T(p, a[1]).push({ id: NEXT_ID++, ...r });
        return ok({ entity: a[1], inserted: body.rows.length, errors: [] });
      }
    }
    if ((a = m("projects/*/import/*")) && method === "POST") {
      const p = P(a[0]);
      const rows = parseCsv(body.csv_text);
      if (!rows.length) return err("CSV contained no data rows");
      if (a[1] === "tag_register") {
        let inserted = 0; const errors = [];
        rows.forEach((r, i) => {
          const res = insertTag(p, r);
          if (res.status === 201) inserted += 1;
          else errors.push({ row: i, error: "rejected (class/system/duplicate)" });
        });
        return ok({ entity: a[1], inserted, errors });
      }
      for (const r of rows) T(p, a[1]).push({ id: NEXT_ID++, ...r });
      return ok({ entity: a[1], inserted: rows.length, errors: [] });
    }

    if ((a = m("projects/*/kpi/progress")) && method === "GET")
      return ok(rollup(P(a[0])));
    if ((a = m("projects/*/kpi/systems/*/tags")) && method === "GET")
      return ok(systemTags(P(a[0]), a[1]));
    if ((a = m("projects/*/kpi/dashboard")) && method === "GET") {
      const p = P(a[0]);
      return ok({
        project: { id: p.id, name: p.name,
          reporting_cadence: p.definition.project.reporting_cadence },
        progress: rollup(p), schedule_cost: scheduleCost(p),
        procurement: p.definition.entities.includes("procurement") ? procurementKpis(p) : null,
        installation: p.definition.entities.includes("installation") ? installationKpis(p) : null,
        commissioning: commissioningKpis(p), quality_safety: qualitySafety(p),
        blockers: blockerKpis(p), state_distribution: stateDistribution(p),
        alerts: alerts(p) });
    }
    if ((a = m("projects/*/flow")) && method === "GET")
      return flowSummary(P(a[0]));
    if ((a = m("projects/*/flow/*/tags")) && method === "GET")
      return stageTags(P(a[0]), a[1]);
    if (m("seed-demo") && method === "POST")
      return err("The demo project is already loaded in this hosted demo.", 409);
    return err(`No demo route for ${method} ${path}`, 404);
  }

  const realFetch = window.fetch ? window.fetch.bind(window) : null;
  window.fetch = async function (url, opts = {}) {
    const u = typeof url === "string" ? url : url.url;
    if (!u.startsWith("/api/")) return realFetch ? realFetch(url, opts)
      : Promise.reject(new Error("no network in demo"));
    const method = (opts.method || "GET").toUpperCase();
    const path = u.split("?")[0];
    let body = null;
    if (opts.body) { try { body = JSON.parse(opts.body); } catch { body = null; } }
    try { return route(method, path, body); }
    catch (e) { return err(String((e && e.message) || e), 500); }
  };
})();
