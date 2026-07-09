/* NucFlow SPA: workflow builder wizard, workflow map, data input, dashboard. */
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const state = { projectId: null, project: null, options: null, wizard: {}, step: 0 };

const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const text = await res.text();
  let data;
  try { data = JSON.parse(text); } catch { data = text; }
  if (!res.ok) throw new Error((data && data.detail) || res.statusText);
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null) continue;
    node.append(c.nodeType ? c : document.createTextNode(c));
  }
  return node;
}

/* ------------------------------------------------------------ navigation */

$("#nav").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tab]");
  if (!btn) return;
  for (const b of $("#nav").children) b.classList.toggle("active", b === btn);
  for (const s of document.querySelectorAll("main > section"))
    s.classList.toggle("hidden", s.id !== `tab-${btn.dataset.tab}`);
  render(btn.dataset.tab);
});

function activeTab() {
  return $("#nav button.active").dataset.tab;
}

$("#project-select").addEventListener("change", async (e) => {
  state.projectId = Number(e.target.value) || null;
  state.project = state.projectId ? await api(`/api/projects/${state.projectId}`) : null;
  render(activeTab());
});

async function loadProjects(selectId) {
  const projects = await api("/api/projects");
  const sel = $("#project-select");
  sel.replaceChildren(
    el("option", { value: "" }, projects.length ? "— select project —" : "no projects yet"),
    ...projects.map((p) => el("option", { value: p.id }, `${p.name} (v${p.current_version})`)));
  if (selectId) sel.value = String(selectId);
  else if (projects.length === 1) sel.value = String(projects[0].id);
  state.projectId = Number(sel.value) || null;
  state.project = state.projectId ? await api(`/api/projects/${state.projectId}`) : null;
}

function render(tab) {
  ({ dashboard: renderDashboard, builder: renderBuilder, map: renderMap,
     flow: renderFlow, data: renderData, versions: renderVersions }[tab])();
}

function gotoFlow(tagNumber) {
  state.flowTag = tagNumber;
  $('#nav button[data-tab="flow"]').click();
}

function needProject(root) {
  root.replaceChildren(el("div", { class: "card" },
    el("h2", {}, "No project selected"),
    el("p", {}, "Create a project in the Workflow builder tab, or load the demo project: "),
    el("button", { class: "primary", onclick: async (e) => {
      e.target.disabled = true;
      const r = await api("/api/seed-demo", { method: "POST" }).catch((err) => {
        root.prepend(el("div", { class: "msg err" }, err.message));
      });
      if (r) { await loadProjects(r.project_id); render(activeTab()); }
    } }, "Seed demo project (120 tags)")));
}

/* ------------------------------------------------------------ dashboard */

async function renderDashboard() {
  const root = $("#tab-dashboard");
  if (!state.projectId) return needProject(root);
  if (!state.options) state.options = await api("/api/options");
  const d = await api(`/api/projects/${state.projectId}/kpi/dashboard`);
  const sc = d.schedule_cost;
  root.replaceChildren(
    el("div", { class: "tiles" },
      tile("Plant physical progress", `${d.progress.plant_progress_pct}%`, null, true),
      tile("Schedule Performance Index", sc.spi ?? "—", spiDelta(sc.spi)),
      tile("Cost Performance Index", sc.cpi ?? "—", spiDelta(sc.cpi)),
      tile("Equipment tags", String(d.progress.total_tags)),
      tile("Blocked items", String(d.blockers.blocked_tags),
           d.blockers.blocked_tags
             ? { text: `${d.blockers.open_blockers} open blockers`, cls: "bad" }
             : { text: "nothing blocked", cls: "good" }),
      tile("Open alerts", String(d.alerts.length),
           d.alerts.length ? { text: "needs attention", cls: "bad" } : null),
      tile("Hold point closure", d.quality_safety.hold_point_closure_pct != null
           ? `${d.quality_safety.hold_point_closure_pct}%` : "—")),
    el("div", { class: "grid cols-2" },
      chartCard("S-curve — planned vs. actual progress", (c) => sCurve(c, sc.s_curve)),
      chartCard("Progress by system (weighted roll-up — click to drill down)",
                (c) => systemBars(c, d.progress.systems)),
      chartCard("Tags by lifecycle state", (c) => stateBars(c, d.state_distribution)),
      chartCard("Blocked items by reason (open blockers)",
                (c) => blockerBars(c, d.blockers)),
      kpiTablesCard(d)),
    el("div", { class: "card" },
      el("h2", {}, `Alerts & exceptions (${d.alerts.length})`),
      d.alerts.length
        ? d.alerts.slice(0, 30).map((a) => el("div", { class: "alert" },
            el("span", { class: `sev ${a.severity}` },
               a.severity === "high" ? "▲ HIGH" : "● MED"),
            el("span", {}, a.tag_number ? `[${a.tag_number}] ` : "", a.message)))
        : el("p", { class: "muted" }, "No open exceptions.")),
    el("div", { id: "drilldown" }));
}

function tile(label, value, delta, hero = false) {
  return el("div", { class: "tile" },
    el("div", { class: "label" }, label),
    el("div", { class: `value${hero ? " hero" : ""}` }, value),
    delta ? el("div", { class: `delta ${delta.cls || ""}` }, delta.text) : null);
}

function spiDelta(v) {
  if (v == null) return null;
  return v >= 1 ? { text: "on / ahead of plan", cls: "good" }
                : { text: "behind plan", cls: "bad" };
}

function chartCard(title, draw) {
  const card = el("div", { class: "card" }, el("h2", {}, title));
  const holder = el("div", { class: "chart" });
  card.append(holder);
  draw(holder);
  return card;
}

function kpiTablesCard(d) {
  const rows = [];
  if (d.procurement) rows.push(
    ["PO placement", `${d.procurement.po_placement_pct}%`],
    ["FAT pass rate", pct(d.procurement.fat_pass_rate_pct)],
    ["On-time delivery", pct(d.procurement.on_time_delivery_pct)],
    ["Expediting alerts", String(d.procurement.expediting_alerts)]);
  if (d.installation) rows.push(
    ["Work packages complete", `${d.installation.work_packages_complete}/${d.installation.work_packages_total} (${d.installation.wp_completion_pct}%)`],
    ...d.installation.punch_by_category.map((p) =>
      [`Punch cat. ${p.category} open / closed`, `${p.open} / ${p.closed}`]));
  if (d.commissioning && d.commissioning.enabled) rows.push(
    ["Turnover packages accepted", `${d.commissioning.turnover_packages_accepted}/${d.commissioning.turnover_packages_total}`],
    ["Functional test pass", pct(d.commissioning.functional_test_pass_pct)]);
  rows.push(["Open NCRs", `${d.quality_safety.ncr_open} of ${d.quality_safety.ncr_total}`],
            ["TRIR (latest)", d.quality_safety.trir ?? "—"]);
  return el("div", { class: "card" },
    el("h2", {}, "Procurement · Installation · Commissioning · Quality"),
    el("table", { class: "data" }, el("tbody", {},
      rows.map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", { class: "num" }, v))))));
}

const pct = (v) => (v == null ? "—" : `${v}%`);

/* ---- S-curve: 2-series line chart, crosshair + tooltip, direct end labels */

function sCurve(holder, series) {
  if (!series || !series.length) {
    holder.append(el("p", { class: "muted" }, "No KPI snapshots yet — import kpi_snapshots data."));
    return;
  }
  const W = 560, H = 260, m = { t: 16, r: 96, b: 26, l: 36 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const xs = series.map((_, i) => m.l + (i / Math.max(series.length - 1, 1)) * iw);
  const y = (v) => m.t + ih - (v / 100) * ih;
  const defs = [
    { key: "planned_pct", name: "Planned", color: css("--series-2") },
    { key: "actual", name: "Actual", color: css("--series-1"),
      get: (r) => r.progress_pct },
  ];
  const svg = el2("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
                          "aria-label": "S-curve planned vs actual progress" });
  for (const g of [0, 25, 50, 75, 100]) {
    svg.append(mkline(m.l, y(g), W - m.r, y(g), css("--grid"), 1));
    svg.append(mktext(m.l - 6, y(g) + 4, `${g}`, "end", css("--muted"), 10));
  }
  svg.append(mkline(m.l, m.t + ih, W - m.r, m.t + ih, css("--baseline"), 1));
  const val = (s, r) => (s.get ? s.get(r) : r[s.key]) ?? 0;
  const last = series[series.length - 1];
  const ends = [];
  for (const s of defs) {
    const pts = series.map((r, i) => `${xs[i]},${y(val(s, r))}`).join(" ");
    svg.append(el2("polyline", { points: pts, fill: "none", stroke: s.color,
      "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    const ly = y(val(s, last));
    svg.append(el2("circle", { cx: xs[xs.length - 1], cy: ly, r: 4, fill: s.color,
                               stroke: css("--surface-1"), "stroke-width": 2 }));
    ends.push({ s, ly, label: `${s.name} ${val(s, last).toFixed(1)}%` });
  }
  // Direct end labels; when series converge, spread labels apart and connect
  // each to its line-end with a thin leader line.
  ends.sort((a, b) => a.ly - b.ly);
  ends.forEach((e) => (e.labelY = e.ly));
  for (let i = 1; i < ends.length; i++)
    ends[i].labelY = Math.max(ends[i].labelY, ends[i - 1].labelY + 15);
  for (const e of ends) {
    if (Math.abs(e.labelY - e.ly) > 2)
      svg.append(mkline(xs[xs.length - 1] + 5, e.ly, W - m.r + 6, e.labelY - 3,
                        css("--baseline"), 1));
    svg.append(mktext(W - m.r + 8, e.labelY + 3, e.label, "start", css("--ink-2"), 11));
  }
  const cross = mkline(0, m.t, 0, m.t + ih, css("--baseline"), 1);
  cross.style.display = "none";
  svg.append(cross);
  // x labels: first / mid / last snapshot dates
  [[0, "start"], [Math.floor(series.length / 2), "middle"],
   [series.length - 1, "end"]].forEach(([i, anchor]) =>
    svg.append(mktext(xs[i], H - 8, series[i].snapshot_date, anchor, css("--muted"), 10)));

  const tip = el("div", { class: "tooltip" });
  holder.append(svg, tip,
    el("div", { class: "legend" }, defs.map((s) => el("div", { class: "item" },
      el("span", { class: "key", style: `border-color:${s.color}` }),
      el("span", {}, s.name)))));

  svg.addEventListener("pointermove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const px = ((ev.clientX - rect.left) / rect.width) * W;
    let i = 0;
    for (let k = 0; k < xs.length; k++) if (Math.abs(xs[k] - px) < Math.abs(xs[i] - px)) i = k;
    cross.style.display = "";
    cross.setAttribute("x1", xs[i]); cross.setAttribute("x2", xs[i]);
    tip.replaceChildren(el("div", { class: "t-date" }, series[i].snapshot_date),
      ...defs.map((s) => el("div", { class: "row" },
        el("span", { class: "key", style: `border-color:${s.color}` }),
        el("span", {}, s.name),
        el("span", { class: "val" }, `${val(s, series[i]).toFixed(1)}%`))));
    tip.style.display = "block";
    const tx = (xs[i] / W) * rect.width;
    tip.style.left = `${Math.min(tx + 12, rect.width - 150)}px`;
    tip.style.top = "20px";
  });
  svg.addEventListener("pointerleave", () => {
    tip.style.display = "none"; cross.style.display = "none";
  });
}

/* ---- horizontal bar helpers: ≤24px bars, 4px rounded data-end, hover tip */

function hBars(holder, items, { unit = "%", max = 100, onClick } = {}) {
  if (!items.length) {
    holder.append(el("p", { class: "muted" }, "No data yet."));
    return;
  }
  const W = 560, barH = 20, gap = 10, labelW = 170, valW = 60;
  const H = items.length * (barH + gap) + 8;
  const iw = W - labelW - valW;
  const svg = el2("svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  const tip = el("div", { class: "tooltip" });
  items.forEach((it, i) => {
    const yy = 4 + i * (barH + gap);
    const w = Math.max((it.value / max) * iw, 0);
    const lab = it.label.length > 26 ? it.label.slice(0, 25) + "…" : it.label;
    svg.append(mktext(labelW - 8, yy + barH / 2 + 4, lab, "end", css("--ink-2"), 11));
    svg.append(el2("rect", { x: labelW, y: yy, width: iw, height: barH,
                             fill: css("--grid"), opacity: 0.35, rx: 4 }));
    const bar = el2("path", { d: roundedRight(labelW, yy, w, barH, 4),
                              fill: it.color || css("--series-1"),
                              style: onClick ? "cursor:pointer" : "" });
    const hit = el2("rect", { x: labelW, y: yy - gap / 2, width: iw, height: barH + gap,
                              fill: "transparent",
                              style: onClick ? "cursor:pointer" : "" });
    const show = (ev) => {
      bar.setAttribute("opacity", "0.82");
      tip.replaceChildren(el("div", { class: "row" },
        el("span", {}, it.label),
        el("span", { class: "val" }, `${it.value}${unit}`)),
        ...(it.extra ? [el("div", { class: "t-date" }, it.extra)] : []));
      tip.style.display = "block";
      const rect = svg.getBoundingClientRect();
      tip.style.left = `${Math.min(((labelW + w) / W) * rect.width + 10, rect.width - 150)}px`;
      tip.style.top = `${(yy / H) * rect.height}px`;
    };
    const hide = () => { bar.removeAttribute("opacity"); tip.style.display = "none"; };
    for (const t of [bar, hit]) {
      t.addEventListener("pointermove", show);
      t.addEventListener("pointerleave", hide);
      if (onClick) t.addEventListener("click", () => onClick(it));
    }
    svg.append(bar, hit);
    svg.append(mktext(W - valW + 6, yy + barH / 2 + 4,
                      `${it.value}${unit}`, "start", css("--ink"), 11));
  });
  holder.append(svg, tip);
}

function systemBars(holder, systems) {
  hBars(holder, systems.map((s) => ({
    label: `${s.kks_code} — ${s.name}`, value: s.progress_pct,
    extra: `${s.tag_count} tags · ${s.budgeted_hours} budgeted hrs`, kks: s.kks_code,
  })), { onClick: (it) => drillDown(it.kks) });
}

function blockerBars(holder, blockers) {
  if (!blockers.by_reason.length) {
    holder.append(el("p", { class: "muted" }, "No open blockers — nothing is stuck."));
    return;
  }
  const items = blockers.by_reason.map((r) => ({
    label: reasonName(r.reason_category), value: r.tags,
    extra: `${r.count} open blocker(s)`,
  }));
  const max = Math.max(...items.map((i) => i.value), 1);
  hBars(holder, items, { unit: "", max });
  holder.append(el("p", { class: "muted", style: "margin:6px 0 0" },
    "Bar length = number of blocked items per reason. Stage-level detail is " +
    "in the Item flow tab."));
}

function stateBars(holder, dist) {
  const items = dist.filter((d) => d.count > 0).map((d) => ({
    label: d.label, value: d.count,
  }));
  const max = Math.max(...items.map((i) => i.value), 1);
  hBars(holder, items, { unit: "", max });
}

async function drillDown(kks) {
  const tags = await api(`/api/projects/${state.projectId}/kpi/systems/${kks}/tags`);
  const dd = $("#drilldown");
  dd.replaceChildren(el("div", { class: "card" },
    el("h2", {}, `Drill-down: system ${kks} — ${tags.length} tags`),
    tableOf(tags, ["tag_number", "equipment_class", "safety_class",
                   "current_state", "progress_pct", "budgeted_hours"])));
  dd.scrollIntoView({ behavior: "smooth" });
}

/* svg helpers */
const SVGNS = "http://www.w3.org/2000/svg";
function el2(tag, attrs) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
}
const mkline = (x1, y1, x2, y2, stroke, w) =>
  el2("line", { x1, y1, x2, y2, stroke, "stroke-width": w });
function mktext(x, y, str, anchor, fill, size) {
  const t = el2("text", { x, y, "text-anchor": anchor, fill,
    "font-size": size, "font-family": "system-ui, sans-serif" });
  t.textContent = str;
  return t;
}
function roundedRight(x, y, w, h, r) {
  const rr = Math.min(r, w);
  return `M${x},${y} h${w - rr} a${rr},${rr} 0 0 1 ${rr},${rr} v${h - 2 * rr} ` +
         `a${rr},${rr} 0 0 1 -${rr},${rr} h-${w - rr} Z`;
}

function tableOf(rows, cols) {
  if (!rows.length) return el("p", { class: "muted" }, "No rows.");
  return el("div", { class: "table-wrap" }, el("table", { class: "data" },
    el("thead", {}, el("tr", {}, cols.map((c) =>
      el("th", { class: typeof rows[0][c] === "number" ? "num" : "" }, c)))),
    el("tbody", {}, rows.map((r) => el("tr", {}, cols.map((c) =>
      el("td", { class: typeof r[c] === "number" ? "num" : "" },
         r[c] == null ? "—" : String(r[c]))))))));
}

/* ------------------------------------------------------------ builder */

const WIZARD_STEPS = ["Project", "Scope", "Systems", "Equipment", "Execution & QA", "Review"];

async function renderBuilder() {
  const root = $("#tab-builder");
  if (!state.options) state.options = await api("/api/options");
  const o = state.options;
  const w = state.wizard;
  const stepBar = el("div", { class: "wizard-steps" }, WIZARD_STEPS.map((s, i) =>
    el("span", { class: `step ${i < state.step ? "done" : i === state.step ? "current" : ""}` },
       `${i + 1}. ${s}`)));
  const body = el("div", {});
  const msg = el("div", {});

  const field = (label, input) => el("label", { class: "field" }, el("span", {}, label), input);
  const sel = (key, values, names) => {
    const s = el("select", { onchange: (e) => (w[key] = e.target.value) },
      values.map((v, i) => el("option", { value: v }, names ? names[i] : v)));
    if (w[key]) s.value = w[key]; else w[key] = values[0];
    return s;
  };
  const checks = (key, items, idField, nameField) => {
    w[key] = w[key] || [];
    return el("div", { class: "checks" }, items.map((it) => {
      const id = idField ? it[idField] : it;
      const cb = el("input", { type: "checkbox", onchange: (e) => {
        w[key] = e.target.checked ? [...w[key], id] : w[key].filter((x) => x !== id);
      } });
      if (w[key].includes(id)) cb.checked = true;
      return el("label", {}, cb, nameField ? `${id} — ${it[nameField]}` : String(it));
    }));
  };

  const steps = [
    () => body.append(
      field("Project name", el("input", { type: "text", value: w.project_name || "",
        oninput: (e) => (w.project_name = e.target.value) })),
      field("Reactor / plant type", sel("reactor_type", o.reactor_types)),
      field("Contract structure", sel("contract_structure", o.contract_structures))),
    () => body.append(
      field("Scope boundary", sel("scope_boundary",
        o.scope_boundaries.map((s) => s.id), o.scope_boundaries.map((s) => s.name))),
      field("WBS depth (level 1 = plant … 5 = component/tag)",
        sel("wbs_depth", o.wbs_depths.map(String))),
      el("p", { class: "muted" }, "The scope boundary decides which lifecycle phases, " +
        "database tables and tag states are generated (schema-on-select.)")),
    () => body.append(
      el("h3", {}, "Plant systems (KKS codes)"),
      checks("systems", o.plant_systems, "kks", "name")),
    () => body.append(
      el("h3", {}, "Equipment classes in scope"),
      checks("equipment_classes", o.equipment_classes, "id", "name"),
      el("p", { class: "muted" }, "Each class carries its own technical attribute set, " +
        "progress weighting (count / tonnes / man-hours) and auto-generated hold-point rules.")),
    () => body.append(
      field("Installation contractor model", sel("contractor_model",
        o.contractor_models.map((c) => c.id), o.contractor_models.map((c) => c.name))),
      field("Commissioning approach", sel("commissioning_approach",
        o.commissioning_approaches.map((c) => c.id), o.commissioning_approaches.map((c) => c.name))),
      field("Regulatory / QA regime", sel("qa_regime", o.qa_regimes)),
      field("Reporting cadence", sel("reporting_cadence", o.reporting_cadences))),
    async () => {
      try {
        const preview = await api("/api/preview-definition", {
          method: "POST", body: { ...w, wbs_depth: Number(w.wbs_depth) } });
        body.append(
          el("p", {}, `Workflow definition preview — ${preview.phases.length} phases, `,
            `${preview.systems.length} systems, ${preview.equipment_classes.length} equipment classes, `,
            `${preview.entities.length} database tables, ${preview.lifecycle_states.length} tag lifecycle states.`),
          el("div", { class: "workflow-map" }, drawMap(preview.workflow_map)),
          el("h3", {}, "Tables to be generated"),
          el("p", {}, preview.entities.map((t) => el("code", { class: "inline" }, t + " "))),
          el("button", { class: "primary", onclick: async (e) => {
            e.target.disabled = true;
            try {
              const r = await api("/api/projects", { method: "POST",
                body: { selections: { ...w, wbs_depth: Number(w.wbs_depth) },
                        actor: "builder-ui" } });
              msg.replaceChildren(el("div", { class: "msg ok" },
                `Project created (id ${r.project_id}). Migration ${r.migration} generated and applied.`));
              state.step = 0; state.wizard = {};
              await loadProjects(r.project_id);
            } catch (err) {
              msg.replaceChildren(el("div", { class: "msg err" }, err.message));
              e.target.disabled = false;
            }
          } }, "Create project & generate database"));
      } catch (err) {
        body.append(el("div", { class: "msg err" }, err.message));
      }
    },
  ];

  const nav = el("div", { style: "display:flex; gap:8px; margin-top:14px" },
    el("button", { class: "ghost", onclick: () => { state.step = Math.max(0, state.step - 1); renderBuilder(); } }, "Back"),
    state.step < WIZARD_STEPS.length - 1
      ? el("button", { class: "primary", onclick: () => {
          if (state.step === 0 && !w.project_name) {
            msg.replaceChildren(el("div", { class: "msg err" }, "Project name is required."));
            return;
          }
          state.step += 1; renderBuilder();
        } }, "Next")
      : null);

  root.replaceChildren(el("div", { class: "card" },
    el("h2", {}, "Guided workflow builder"), stepBar, msg, body, nav));
  await steps[state.step]();
}

/* ------------------------------------------------------------ workflow map */

function drawMap(map) {
  const phases = map.nodes.filter((n) => n.type === "phase")
    .sort((a, b) => a.order - b.order);
  const gates = map.nodes.filter((n) => n.type === "gate" || n.type === "hold");
  const classes = map.nodes.filter((n) => n.type === "equipment_class");
  const colW = 148, boxW = 128, boxH = 46, y0 = 30 + (classes.length ? 90 : 0);
  const W = Math.max(phases.length * colW + 40, 600);
  const H = y0 + 120;
  const svg = el2("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
                          "aria-label": "Workflow map" });
  const x = new Map();
  phases.forEach((p, i) => x.set(p.id, 20 + i * colW));

  // equipment class tracks feeding installation
  const instX = x.get("installation");
  classes.forEach((c, i) => {
    const cx = 20 + i * (boxW + 12);
    svg.append(el2("rect", { x: cx, y: 12, width: boxW, height: 30, rx: 8,
      fill: "none", stroke: css("--baseline"), "stroke-width": 1 }));
    svg.append(mktext(cx + boxW / 2, 31, c.label, "middle", css("--ink-2"), 10));
    if (instX != null)
      svg.append(el2("path", { d: `M${cx + boxW / 2},42 C ${cx + boxW / 2},${y0 - 20} ${instX + boxW / 2},60 ${instX + boxW / 2},${y0}`,
        fill: "none", stroke: css("--grid"), "stroke-width": 1 }));
  });

  phases.forEach((p, i) => {
    const px = x.get(p.id);
    svg.append(el2("rect", { x: px, y: y0, width: boxW, height: boxH, rx: 10,
      fill: css("--series-1"), opacity: 0.14 }));
    svg.append(el2("rect", { x: px, y: y0, width: boxW, height: boxH, rx: 10,
      fill: "none", stroke: css("--series-1"), "stroke-width": 1.5 }));
    wrapText(svg, p.label, px + boxW / 2, y0 + boxH / 2, boxW - 12, css("--ink"), 10.5);
    if (i < phases.length - 1) {
      const gate = gates.find((g) => g.id === `gate_${p.id}_${phases[i + 1].id}`);
      const gx = px + boxW + (colW - boxW) / 2, gy = y0 + boxH / 2;
      svg.append(mkline(px + boxW, gy, x.get(phases[i + 1].id), gy, css("--baseline"), 1.5));
      if (gate) {
        const isHold = gate.type === "hold";
        svg.append(el2("path", {
          d: `M${gx},${gy - 7} l7,7 l-7,7 l-7,-7 Z`,
          fill: isHold ? css("--status-critical") : css("--surface-1"),
          stroke: isHold ? css("--status-critical") : css("--muted"),
          "stroke-width": 1.5 }));
        svg.append(mktext(gx, gy + 24, isHold ? "hold" : "gate", "middle", css("--muted"), 9));
      }
    }
  });
  return svg;
}

function wrapText(svg, str, cx, cy, maxW, fill, size) {
  const words = str.split(" ");
  const lines = [];
  let line = "";
  for (const w of words) {
    if ((line + " " + w).length * size * 0.55 > maxW && line) { lines.push(line); line = w; }
    else line = line ? `${line} ${w}` : w;
  }
  lines.push(line);
  const y0 = cy - ((lines.length - 1) * (size + 2)) / 2;
  lines.forEach((l, i) =>
    svg.append(mktext(cx, y0 + i * (size + 2) + size / 3, l, "middle", fill, size)));
}

async function renderMap() {
  const root = $("#tab-map");
  if (!state.projectId) return needProject(root);
  const def = state.project.definition;
  root.replaceChildren(
    el("div", { class: "card" },
      el("h2", {}, `Workflow map — ${state.project.name} (v${state.project.current_version})`),
      el("p", { class: "muted" },
        `Scope: ${def.project.scope_boundary} · QA regime: ${def.project.qa_regime} · ` +
        `red diamonds are hold points requiring release before the next phase.`),
      el("div", { class: "workflow-map" }, drawMap(def.workflow_map))),
    el("div", { class: "card" },
      el("h2", {}, "Tag lifecycle state machine"),
      el("p", {}, def.lifecycle_states.map((s, i) => [
        i ? " → " : null, el("code", { class: "inline" }, s)])),
      el("h3", {}, "Hold / witness point rules by safety class"),
      tableOf(Object.entries(def.hold_point_rules).flatMap(([sc, rules]) =>
        rules.map((r) => ({ safety_class: sc, ...r }))),
        ["safety_class", "state_gate", "hold_type", "description"])),
    el("div", { class: "card" },
      el("h2", {}, "Workflow definition file"),
      el("p", { class: "muted" }, "Machine-readable blueprint that generated the database schema."),
      el("button", { class: "ghost", onclick: () => {
        const blob = new Blob([JSON.stringify(def, null, 2)], { type: "application/json" });
        const a = el("a", { href: URL.createObjectURL(blob),
                            download: `workflow-definition-v${state.project.current_version}.json` });
        a.click();
      } }, "Download definition (JSON)"),
      " ",
      el("button", { class: "ghost", onclick: async () => {
        const sql = await fetch(`/api/projects/${state.projectId}/migration`).then((r) => r.text());
        const blob = new Blob([sql], { type: "text/plain" });
        const a = el("a", { href: URL.createObjectURL(blob), download: "migration.sql" });
        a.click();
      } }, "Download migration SQL")));
}

/* ------------------------------------------------------------ item flow */

/* Serpentine flowchart of lifecycle stages. Status is never color-alone:
   each node carries an icon (✓ done, ▶ in progress, ○ not started) and
   blocked nodes add a ⚠ badge. */
function snakeFlow(container, nodes, { cols = 4, onClick } = {}) {
  const NW = 205, NH = 64, HG = 34, VG = 34, PAD = 6;
  const rows = Math.ceil(nodes.length / cols);
  const W = cols * NW + (cols - 1) * HG + PAD * 2;
  const H = rows * NH + (rows - 1) * VG + PAD * 2;
  const svg = el2("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
                           "aria-label": "Lifecycle flowchart" });
  const styles = {
    complete: { border: css("--status-good"), icon: "✓", wash: 0.10 },
    in_progress: { border: css("--accent"), icon: "▶", wash: 0.14 },
    not_started: { border: css("--baseline"), icon: "○", wash: 0 },
  };
  const pos = (i) => {
    const row = Math.floor(i / cols);
    let col = i % cols;
    if (row % 2 === 1) col = cols - 1 - col;   // serpentine
    return { x: PAD + col * (NW + HG), y: PAD + row * (NH + VG), row };
  };
  const arrow = (x1, y1, x2, y2) => {
    svg.append(mkline(x1, y1, x2, y2, css("--baseline"), 1.5));
    const ang = Math.atan2(y2 - y1, x2 - x1);
    const ax = x2 - 7 * Math.cos(ang), ay = y2 - 7 * Math.sin(ang);
    svg.append(el2("path", {
      d: `M${x2},${y2} L${ax + 4 * Math.sin(ang)},${ay - 4 * Math.cos(ang)} ` +
         `L${ax - 4 * Math.sin(ang)},${ay + 4 * Math.cos(ang)} Z`,
      fill: css("--baseline") }));
  };
  nodes.forEach((n, i) => {
    const { x, y, row } = pos(i);
    const st = styles[n.status] || styles.not_started;
    const border = n.blocked ? css("--status-critical") : st.border;
    if (st.wash)
      svg.append(el2("rect", { x, y, width: NW, height: NH, rx: 10,
        fill: st.border, opacity: st.wash }));
    svg.append(el2("rect", { x, y, width: NW, height: NH, rx: 10, fill: "none",
      stroke: border, "stroke-width": n.status === "in_progress" || n.blocked ? 2 : 1.2 }));
    const ink = n.status === "not_started" ? css("--muted") : css("--ink");
    const icon = mktext(x + 12, y + 20, st.icon, "start",
                        n.blocked ? css("--status-critical") : border, 12);
    svg.append(icon);
    const title = mktext(x + 28, y + 20,
      n.label.length > 26 ? n.label.slice(0, 25) + "…" : n.label,
      "start", ink, 10.5);
    title.setAttribute("font-weight", "600");
    svg.append(title);
    if (n.line1) svg.append(mktext(x + 12, y + 38, n.line1, "start", css("--ink-2"), 9.5));
    if (n.line2) svg.append(mktext(x + 12, y + 53, n.line2, "start",
      n.blocked ? css("--status-critical") : css("--muted"), 9.5));
    if (n.blocked)
      svg.append(mktext(x + NW - 12, y + 20, "⚠", "end", css("--status-critical"), 12));
    if (onClick) {
      const hit = el2("rect", { x, y, width: NW, height: NH, rx: 10,
        fill: "transparent", style: "cursor:pointer" });
      hit.addEventListener("click", () => onClick(n));
      hit.addEventListener("pointerenter", () => hit.setAttribute("fill", "rgba(128,128,128,0.08)"));
      hit.addEventListener("pointerleave", () => hit.setAttribute("fill", "transparent"));
      svg.append(hit);
    }
    if (i < nodes.length - 1) {
      const nx = pos(i + 1);
      if (nx.row === row) {
        if (row % 2 === 0) arrow(x + NW, y + NH / 2, nx.x, y + NH / 2);
        else arrow(x, y + NH / 2, nx.x + NW, y + NH / 2);
      } else {
        arrow(x + NW / 2, y + NH, x + NW / 2, nx.y);
      }
    }
  });
  container.append(svg);
}

const shortDate = (ts) => (ts ? ts.slice(0, 10) : null);
const reasonName = (id) => {
  const r = (state.options?.blocker_reasons || []).find((x) => x.id === id);
  return r ? r.name : id;
};

async function renderFlow() {
  const root = $("#tab-flow");
  if (!state.projectId) return needProject(root);
  if (!state.options) state.options = await api("/api/options");
  const pid = state.projectId;
  const tags = await api(`/api/projects/${pid}/entities/tag_register?limit=1000`);
  const msg = el("div", {});

  // --- item selector + per-item flowchart
  const picker = el("input", { type: "text", list: "tag-list",
    placeholder: "type or pick a tag number…", value: state.flowTag || "" });
  const itemHolder = el("div", {});
  const showItem = async () => {
    const tag = picker.value.trim();
    if (!tag) return;
    state.flowTag = tag;
    let tl;
    try { tl = await api(`/api/projects/${pid}/tags/${encodeURIComponent(tag)}/timeline`); }
    catch (err) {
      itemHolder.replaceChildren(el("div", { class: "msg err" }, err.message));
      return;
    }
    itemHolder.replaceChildren(itemFlowCard(tl, pid, showItem));
  };
  picker.addEventListener("change", showItem);

  root.replaceChildren(msg,
    el("div", { class: "card" },
      el("h2", {}, "Item lifecycle flowchart"),
      el("p", { class: "muted" },
        "Pick a tag to see its complete flow with stage status and dates. " +
        "✓ complete · ▶ in progress · ○ not started · ⚠ blocked."),
      el("div", { style: "display:flex; gap:8px; max-width:480px" }, picker,
        el("button", { class: "primary", onclick: showItem }, "Show")),
      el("datalist", { id: "tag-list" },
        tags.map((t) => el("option", { value: t.tag_number },
                           `${t.equipment_class} · ${t.kks_code}`))),
      itemHolder),
    el("div", { class: "card" },
      el("h2", {}, "Project flow — items per stage"),
      el("p", { class: "muted" },
        "Click a stage to list the items currently at it and the items past it."),
      await projectFlowBlock(pid)));
  if (state.flowTag) await showItem();
}

function itemFlowCard(tl, pid, refresh) {
  const t = tl.tag;
  const nodes = tl.steps.map((s) => {
    let line1 = "—", line2 = "";
    if (s.started_at) {
      line1 = s.finished_at
        ? `${shortDate(s.started_at)} → ${shortDate(s.finished_at)}`
        : `since ${shortDate(s.started_at)}`;
    }
    if (s.state === "installation_in_progress" && s.status === "in_progress"
        && t.install_pct) line1 += ` · ${t.install_pct}%`;
    const hpOpen = s.hold_points.filter((h) => h.status !== "released").length;
    const parts = [];
    if (hpOpen) parts.push(`${hpOpen} hold pt open`);
    if (s.blockers.length)
      parts.push(`blocked: ${reasonName(s.blockers[0].reason_category)}`);
    line2 = parts.join(" · ");
    return { id: s.state, label: s.label, status: s.status,
             blocked: s.blockers.length > 0, line1, line2 };
  });
  const wrap = el("div", {});
  const head = el("p", { style: "margin:14px 0 8px" },
    el("strong", {}, t.tag_number), `  ${t.equipment_class} · ${t.kks_code} · `,
    el("span", { class: "pill" }, t.safety_class),
    t.description ? `  ${t.description}` : "");
  const flowBox = el("div", { class: "workflow-map" });
  snakeFlow(flowBox, nodes, { cols: 4 });
  wrap.append(head, flowBox, blockerPanel(tl, pid, refresh));
  return wrap;
}

function blockerPanel(tl, pid, refresh) {
  const t = tl.tag;
  const panel = el("div", {});
  panel.append(el("h3", {}, `Blockers (${tl.open_blockers.length} open)`));
  if (tl.open_blockers.length) {
    panel.append(el("div", { class: "table-wrap" }, el("table", { class: "data" },
      el("thead", {}, el("tr", {}, ["Stage", "Reason", "Description",
        "Raised by", "Raised", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, tl.open_blockers.map((b) => el("tr", {},
        el("td", {}, b.state),
        el("td", {}, reasonName(b.reason_category)),
        el("td", {}, b.description || ""),
        el("td", {}, b.raised_by),
        el("td", {}, shortDate(b.raised_date) || ""),
        el("td", {}, el("button", { class: "ghost", onclick: async (e) => {
          const actor = prompt("Cleared by (for audit trail):", "pm");
          if (!actor) return;
          e.target.disabled = true;
          await api(`/api/projects/${pid}/blockers/${b.id}`,
                    { method: "PATCH", body: { actor } });
          refresh();
        } }, "Clear"))))))));
  }
  const reasonSel = el("select", {},
    (state.options?.blocker_reasons || []).map((r) =>
      el("option", { value: r.id }, r.name)));
  const desc = el("input", { type: "text", placeholder: "description (what exactly is blocking?)" });
  panel.append(el("div", { style: "display:flex; gap:8px; margin-top:10px; flex-wrap:wrap" },
    reasonSel, desc,
    el("button", { class: "ghost", onclick: async (e) => {
      const actor = prompt("Raised by (project manager):", "pm");
      if (!actor) return;
      e.target.disabled = true;
      await api(`/api/projects/${pid}/tags/${encodeURIComponent(t.tag_number)}/blockers`,
        { method: "POST", body: { reason_category: reasonSel.value,
                                  description: desc.value, actor } });
      refresh();
    } }, "Report blocker at current stage")));
  return panel;
}

async function projectFlowBlock(pid) {
  const flow = await api(`/api/projects/${pid}/flow`);
  const wrap = el("div", {});
  const detail = el("div", {});
  const nodes = flow.stages.map((s) => ({
    id: s.state, label: s.label,
    status: s.at > 0 ? "in_progress" : s.completed > 0 ? "complete" : "not_started",
    blocked: s.blocked > 0,
    line1: `${s.at} here · ${s.completed} past`,
    line2: s.blocked ? `${s.blocked} blocked` : "",
  }));
  const flowBox = el("div", { class: "workflow-map" });
  snakeFlow(flowBox, nodes, { cols: 4, onClick: async (n) => {
    const occ = await api(`/api/projects/${pid}/flow/${n.id}/tags`);
    const tagLink = (r) => el("a", { href: "#", onclick: (e) => {
      e.preventDefault(); gotoFlow(r.tag_number);
    } }, r.tag_number);
    detail.replaceChildren(
      el("h3", {}, `${n.label} — ${occ.in_progress.length} at this stage, ` +
                   `${occ.completed.length} past it`),
      el("div", { class: "grid cols-2" },
        el("div", {},
          el("h3", {}, "At this stage now"),
          occ.in_progress.length ? el("div", { class: "table-wrap" },
            el("table", { class: "data" },
              el("thead", {}, el("tr", {}, ["Tag", "Class", "Safety", "Since",
                "Blocker"].map((h) => el("th", {}, h)))),
              el("tbody", {}, occ.in_progress.map((r) => el("tr", {},
                el("td", {}, tagLink(r)),
                el("td", {}, r.equipment_class),
                el("td", {}, r.safety_class),
                el("td", {}, shortDate(r.entered_at) || "—"),
                el("td", {}, r.blockers.length
                  ? el("span", { style: `color:${css("--status-critical")}` },
                       "⚠ " + reasonName(r.blockers[0].reason_category))
                  : "—"))))))
            : el("p", { class: "muted" }, "None.")),
        el("div", {},
          el("h3", {}, "Completed this stage"),
          occ.completed.length ? el("div", { class: "table-wrap" },
            el("table", { class: "data" },
              el("thead", {}, el("tr", {}, ["Tag", "Class", "Completed",
                "Now at"].map((h) => el("th", {}, h)))),
              el("tbody", {}, occ.completed.map((r) => el("tr", {},
                el("td", {}, tagLink(r)),
                el("td", {}, r.equipment_class),
                el("td", {}, shortDate(r.completed_at) || "—"),
                el("td", {}, el("span", { class: "pill state" }, r.current_state)))))))
            : el("p", { class: "muted" }, "None."))));
    detail.scrollIntoView({ behavior: "smooth" });
  } });
  wrap.append(
    el("p", { class: "muted" },
      `${flow.total_tags} tags total · ${flow.not_started.count} not started` +
      (flow.not_started.blocked ? ` (${flow.not_started.blocked} blocked)` : "")),
    flowBox, detail);
  return wrap;
}

/* ------------------------------------------------------------ data input */

async function renderData() {
  const root = $("#tab-data");
  if (!state.projectId) return needProject(root);
  const def = state.project.definition;
  const pid = state.projectId;
  const [tags, holdPoints] = await Promise.all([
    api(`/api/projects/${pid}/entities/tag_register?limit=500`),
    api(`/api/projects/${pid}/entities/hold_points?limit=500`),
  ]);
  const msg = el("div", {});
  const openHP = holdPoints.filter((h) => h.status !== "released");

  const tagRows = tags.map((t) => {
    const states = def.lifecycle_states;
    const idx = states.indexOf(t.current_state);
    const next = states[idx + 1];
    return el("tr", {},
      el("td", {}, el("a", { href: "#", title: "Open item flowchart",
        onclick: (e) => { e.preventDefault(); gotoFlow(t.tag_number); } },
        t.tag_number)),
      el("td", {}, t.equipment_class),
      el("td", {}, t.kks_code),
      el("td", {}, el("span", { class: "pill" }, t.safety_class)),
      el("td", {}, el("span", { class: "pill state" }, t.current_state || "not started")),
      el("td", {}, next ? el("button", { class: "ghost", onclick: async (e) => {
        e.target.disabled = true;
        const actor = prompt(`Advance ${t.tag_number} to '${next}'.\nActor name (for audit trail):`, "site-engineer");
        if (!actor) { e.target.disabled = false; return; }
        try {
          await api(`/api/projects/${pid}/tags/${encodeURIComponent(t.tag_number)}/transition`,
            { method: "POST", body: { target_state: next, actor,
              evidence_doc: prompt("Evidence document ref (optional):") || "" } });
          renderData();
        } catch (err) {
          msg.replaceChildren(el("div", { class: "msg err" }, err.message));
          e.target.disabled = false;
          msg.scrollIntoView();
        }
      } }, `→ ${next}`) : el("span", { class: "muted" }, "complete")));
  });

  root.replaceChildren(msg,
    el("div", { class: "card" },
      el("h2", {}, `Tag register (${tags.length} tags)`),
      el("p", { class: "muted" }, "Transitions follow the state machine strictly; " +
        "moves past unreleased hold points are blocked by the server."),
      el("div", { class: "table-wrap" }, el("table", { class: "data" },
        el("thead", {}, el("tr", {}, ["Tag", "Class", "System", "Safety", "Current state", "Advance"]
          .map((h) => el("th", {}, h)))),
        el("tbody", {}, tagRows)))),
    el("div", { class: "card" },
      el("h2", {}, `Open hold & witness points (${openHP.length})`),
      el("div", { class: "table-wrap" }, el("table", { class: "data" },
        el("thead", {}, el("tr", {}, ["Tag", "Gate", "Type", "Status", "Description", ""]
          .map((h) => el("th", {}, h)))),
        el("tbody", {}, openHP.slice(0, 100).map((h) => el("tr", {},
          el("td", {}, h.tag_number), el("td", {}, h.state_gate),
          el("td", {}, h.hold_type), el("td", {}, h.status),
          el("td", {}, h.description || ""),
          el("td", {}, el("button", { class: "ghost", onclick: async (e) => {
            const actor = prompt("Inspector / releasing authority:", "qa-inspector");
            if (!actor) return;
            e.target.disabled = true;
            const status = h.hold_type === "witness" && h.status === "open" ? "witnessed" : "released";
            await api(`/api/projects/${pid}/hold-points/${h.id}`,
              { method: "PATCH", body: { status, actor } });
            renderData();
          } }, h.hold_type === "witness" && h.status === "open" ? "Witness" : "Release")))))))),
    el("div", { class: "grid cols-2" },
      addTagCard(def, pid, msg),
      csvImportCard(def, pid, msg)));
}

function addTagCard(def, pid, msg) {
  const f = {};
  const input = (key, label, type = "text") =>
    el("label", { class: "field" }, el("span", {}, label),
      el("input", { type, oninput: (e) => (f[key] = e.target.value) }));
  const select = (key, label, opts) => {
    f[key] = opts[0][0];
    return el("label", { class: "field" }, el("span", {}, label),
      el("select", { onchange: (e) => (f[key] = e.target.value) },
        opts.map(([v, n]) => el("option", { value: v }, n))));
  };
  return el("div", { class: "card" },
    el("h2", {}, "Add equipment tag"),
    input("tag_number", "Tag number (KKS)"),
    select("kks_code", "System", def.systems.map((s) => [s.kks, `${s.kks} — ${s.name}`])),
    select("equipment_class", "Equipment class",
      def.equipment_classes.map((c) => [c.id, c.name])),
    select("safety_class", "Safety class",
      [["NNS", "NNS (non-nuclear)"], ["SC3", "SC3"], ["SC2", "SC2"], ["SC1", "SC1"]]),
    input("weight_kg", "Weight (kg)", "number"),
    input("budgeted_hours", "Budgeted man-hours", "number"),
    el("button", { class: "primary", onclick: async (e) => {
      e.target.disabled = true;
      try {
        await api(`/api/projects/${pid}/tags`, { method: "POST",
          body: { ...f, weight_kg: Number(f.weight_kg || 0),
                  budgeted_hours: Number(f.budgeted_hours || 0), actor: "data-entry-ui" } });
        msg.replaceChildren(el("div", { class: "msg ok" },
          `Tag ${f.tag_number} created; hold points auto-generated for ${f.safety_class}.`));
        renderData();
      } catch (err) {
        msg.replaceChildren(el("div", { class: "msg err" }, err.message));
        e.target.disabled = false;
      }
    } }, "Create tag"));
}

function csvImportCard(def, pid, msg) {
  const entities = ["tag_register", ...def.entities.filter((e) =>
    ["procurement", "site_receipt", "installation", "punch_items", "ncr",
     "testing", "commissioning", "kpi_snapshots", "wbs_register",
     "system_register", "documents"].includes(e))];
  let entity = entities[0];
  const ta = el("textarea", {
    placeholder: "tag_number,kks_code,equipment_class,safety_class,budgeted_hours\n" +
                 "JEB901PU,JEB,pump,SC2,320" });
  return el("div", { class: "card" },
    el("h2", {}, "Bulk CSV import"),
    el("p", { class: "muted" }, "Batch sync from contractors: header row + data rows. " +
      "Tag imports auto-generate hold points."),
    el("label", { class: "field" }, el("span", {}, "Target entity"),
      el("select", { onchange: (e) => (entity = e.target.value) },
        entities.map((x) => el("option", { value: x }, x)))),
    ta,
    el("div", { style: "margin-top:10px" },
      el("button", { class: "primary", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const r = await api(`/api/projects/${pid}/import/${entity}`,
            { method: "POST", body: { csv_text: ta.value, actor: "csv-import" } });
          msg.replaceChildren(el("div", { class: `msg ${r.errors.length ? "err" : "ok"}` },
            `Imported ${r.inserted} rows into ${entity}` +
            (r.errors.length ? `; ${r.errors.length} errors: ${JSON.stringify(r.errors.slice(0, 3))}` : ".")));
          renderData();
        } catch (err) {
          msg.replaceChildren(el("div", { class: "msg err" }, err.message));
        }
        e.target.disabled = false;
      } }, "Import")));
}

/* ------------------------------------------------------------ versions */

async function renderVersions() {
  const root = $("#tab-versions");
  if (!state.projectId) return needProject(root);
  const versions = await api(`/api/projects/${state.projectId}/versions`);
  const msg = el("div", {});
  root.replaceChildren(msg, el("div", { class: "card" },
    el("h2", {}, "Workflow versions (configuration control)"),
    el("p", { class: "muted" }, "Every workflow change is a new version with a change log. " +
      "Draft versions must be approved before their schema changes apply — nuclear " +
      "configuration-control practice."),
    el("div", { class: "table-wrap" }, el("table", { class: "data" },
      el("thead", {}, el("tr", {},
        ["Version", "Status", "Change log", "Created by", "Created", "Approved by", ""]
          .map((h) => el("th", {}, h)))),
      el("tbody", {}, versions.map((v) => el("tr", {},
        el("td", {}, `v${v.version}`),
        el("td", {}, el("span", { class: "pill" }, v.status)),
        el("td", {}, v.change_log || ""),
        el("td", {}, v.created_by),
        el("td", {}, v.created_at),
        el("td", {}, v.approved_by || "—"),
        el("td", {}, v.status === "draft"
          ? el("button", { class: "primary", onclick: async (e) => {
              const actor = prompt("Approving authority:", "project-director");
              if (!actor) return;
              e.target.disabled = true;
              try {
                await api(`/api/projects/${state.projectId}/versions/${v.version}/approve`,
                  { method: "POST", body: { actor } });
                state.project = await api(`/api/projects/${state.projectId}`);
                await loadProjects(state.projectId);
                renderVersions();
              } catch (err) {
                msg.replaceChildren(el("div", { class: "msg err" }, err.message));
                e.target.disabled = false;
              }
            } }, "Approve")
          : null))))))));
}

/* ------------------------------------------------------------ boot */

(async function boot() {
  await loadProjects();
  render("dashboard");
})();
