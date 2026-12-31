"use strict";
// Community leaderboard. Reads data/board.json and builds the page with createElement and textContent only.
(function () {
  const DATA_URL = "data/board.json";
  const EVERY_MS = 60000;
  const FRESH_MS = 5000;
  const MIN_REPEATS = 3;
  const MAX_CHANGES = 10;

  const state = {
    groups: [], data: null, text: null, known: null, fresh: new Map(),
    open: new Set(), filter: "all", axis: {}, axisKey: "", busy: false, failed: false,
    goodAt: null, checkedAt: null
  };

  const $ = function (id) { return document.getElementById(id); };
  const isNum = function (x) { return typeof x === "number" && isFinite(x); };
  const clamp = function (x) { return Math.max(0, Math.min(100, x * 100)); };
  const txt = function (x, fallback) {
    return x === null || x === undefined || x === "" ? (fallback || "unknown") : String(x);
  };
  const repeatsWord = function (n) { return n + (n === 1 ? " repeat" : " repeats"); };
  const clock = function (d) { return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }); };

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function chip(kind, text) { return el("span", "chip" + (kind ? " " + kind : ""), text); }
  function taskNames(e) {
    return e.per_task && typeof e.per_task === "object" ? Object.keys(e.per_task).sort() : [];
  }

  // The 13 experiment design axes. The check works them out for every run, nobody types them in.
  const AXES = { A: "Target", B: "Author", C: "Feedback", D: "Tools", E: "Knowledge", F: "Budget", G: "Team", H: "Training", I: "Test", J: "Repeats", K: "Released", L: "Start", M: "Prompt" };
  const WORDS = {
    A: { read: "read weights", edit: "edit weights", scratch: "write from zero", repair: "repair weights" }, B: { llm: "an AI model" },
    C: { "k runs": "limited test runs", none: "no test runs" }, D: { sandbox: "sandbox, no network", full: "with network", none: "no tools" },
    E: { spec: "task text only", hint: "with hints", data: "with examples" }, G: { single: "one agent", roles: "team with roles" },
    J: { CI: "3 or more", none: "fewer than 3" }, K: { none: "nothing" }, L: { zero: "empty network", pretrained: "trained network", damaged: "damaged network" }
  };
  const valuesOf = function (e, a) { return e.axes && Array.isArray(e.axes[a]) ? e.axes[a].map(String) : []; };
  const word = function (a, v) { return (WORDS[a] && WORDS[a][v]) || v; };
  const isTeam = function (e) { return Array.isArray(e.agents) && e.agents.some(function (n) { return n > 1; }); };

  // One list per axis on which the entries differ. Rebuilt only when the choices change, so an open list does not close.
  function axisFilters(entries) {
    const known = entries.filter(function (e) { return e.axes; });
    const show = Object.keys(AXES).filter(function (a) { return a !== "J" && new Set(known.map(function (e) { return valuesOf(e, a).join("|"); })).size > 1; });
    const lists = show.map(function (a) { return [a, Array.from(new Set(known.flatMap(function (e) { return valuesOf(e, a); }))).sort()]; });
    const key = JSON.stringify(lists);
    if (key === state.axisKey) return;
    state.axisKey = key;
    Object.keys(state.axis).forEach(function (a) { if (!lists.some(function (l) { return l[0] === a && l[1].includes(state.axis[a]); })) delete state.axis[a]; });
    $("axes").replaceChildren(...lists.map(function (l) {
      const label = el("label", null, AXES[l[0]] + " "), sel = el("select");
      sel.dataset.axis = l[0];
      const any = el("option", null, "any"); any.value = ""; sel.append(any);
      l[1].forEach(function (v) { const o = el("option", null, word(l[0], v)); o.value = v; sel.append(o); });
      sel.value = state.axis[l[0]] || "";
      label.append(sel);
      return label;
    }));
  }

  // One row per entry. state: pending | ranked | few | other.
  function makeRow(e, testData) {
    const r = {
      e: e, id: String(e.id), mean: isNum(e.mean) ? e.mean : null, state: "",
      reason: "", rank: null, tied: false
    };
    if (e.status === "pending") r.state = "pending";
    else if (e.status !== "approved") { r.state = "other"; r.reason = "status " + txt(e.status); }
    else if (e.kind !== "fixed") { r.state = "other"; r.reason = "kind " + txt(e.kind); }
    else if (e.level !== "L3") { r.state = "other"; r.reason = "level " + txt(e.level); }
    else if (e.fake === true && testData !== true) { r.state = "other"; r.reason = "fake, not in ranks"; }
    else if (e.tuned === true) { r.state = "other"; r.reason = "tuned on the benchmark"; }
    else if (e.harness_verified === "declared") { r.state = "other"; r.reason = "harness not verified"; }
    else if (r.mean === null) { r.state = "other"; r.reason = "no score"; }
    else if (!isNum(e.repeats) || e.repeats < MIN_REPEATS) r.state = "few";
    else r.state = "ranked";
    return r;
  }

  function byScore(a, b) {
    const x = a.mean === null ? -Infinity : a.mean;
    const y = b.mean === null ? -Infinity : b.mean;
    if (x !== y) return x > y ? -1 : 1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  }

  // The main board is one fixed list: the 18 tasks whose start network is the paper's. Only rows that ran all of them get a rank.
  const MAIN_TASKS = [
    "TR01-BEH-001", "TR01-BKD-001", "TR01-BKD-002", "TR01-DWF-001", "TR01-DWF-002", "TR02-CTRL-001", "TR02-CTRL-002", "TR02-CTRL-003",
    "TR02-CTRL-004", "TR02-SUPER-001", "TR04-GAME-001", "TR04-GAME-002", "TR04-GAME-003", "TR04-GO-001", "TR04-GRAFT-001", "TR04-HORIZON-001",
    "TR05-DEAD-001", "TR05-DEAD-002"
  ];

  // The same system sent in twice by one author is one row: its runs are put together, so nobody is ranked by the better of two tries.
  function pool(rows) {
    const by = new Map(), out = [];
    rows.forEach(function (r) {
      const key = r.e.system_sha256 ? JSON.stringify([r.e.author, r.e.system_sha256]) : null;
      if (!key || (r.state !== "few" && r.state !== "ranked")) { out.push(r); return; }
      const first = by.get(key);
      if (!first) { by.set(key, r); out.push(r); return; }
      const e = Object.assign({}, first.e), n = first.e.repeats || 1, m = r.e.repeats || 1;
      e.per_task = {};
      MAIN_TASKS.forEach(function (t) { e.per_task[t] = (first.e.per_task[t] * n + r.e.per_task[t] * m) / (n + m); });
      e.repeats = n + m; e.flagged = (first.e.flagged || 0) + (r.e.flagged || 0); e.n_runs = (first.e.n_runs || 0) + (r.e.n_runs || 0);
      e.infra = (first.e.infra || 0) + (r.e.infra || 0); e.lo = null; e.hi = null;
      e.unfinished = (first.e.unfinished || 0) + (r.e.unfinished || 0);
      const s1 = first.e.se_runs, s2 = r.e.se_runs;   // only one known: keep it, which is too large rather than too small
      e.se_runs = isNum(s1) && isNum(s2) ? Math.sqrt(Math.pow(n * s1, 2) + Math.pow(m * s2, 2)) / (n + m) : isNum(s1) ? s1 : isNum(s2) ? s2 : null;
      first.e = e; first.pooled = (first.pooled || 1) + 1; first.mean = e.mean = mainMean(e);
      first.state = e.repeats < MIN_REPEATS || !isNum(e.se_runs) ? "few" : "ranked";
    });
    // Without a config in the log nothing proves the effort. Two rows that differ only there are marked, so a reader can judge.
    out.forEach(function (r) {
      const like = function (o) { return o.e.author === r.e.author && o.e.system && r.e.system && o.e.system.model === r.e.system.model && o.e.system.harness === r.e.system.harness; };
      r.twin = r.e.harness_verified === "vendor" && out.some(function (o) { return o !== r && like(o); });
    });
    return out;
  }
  function mainMean(e) {
    return MAIN_TASKS.reduce(function (sum, t) { return sum + e.per_task[t]; }, 0) / MAIN_TASKS.length;
  }

  // Clearly better: the difference, task by task, is larger than luck (95%). The error is the larger of two: the one seen across
  // tasks, and the one that comes from repeating runs.
  function clearlyBetter(a, b) {
    const d = MAIN_TASKS.map(function (t) { return a.e.per_task[t] - b.e.per_task[t]; });
    const mean = d.reduce(function (x, y) { return x + y; }, 0) / d.length;
    const varc = d.reduce(function (x, y) { return x + (y - mean) * (y - mean); }, 0) / (d.length - 1);
    const runs = Math.pow(a.e.se_runs || 0, 2) + Math.pow(b.e.se_runs || 0, 2);
    return mean > 2.11 * Math.sqrt(Math.max(varc / d.length, runs));   // t value for 18 tasks
  }
  // Rank = 1 + the number of systems that are clearly better.
  function rankRows(rows) {
    const list = rows.filter(function (r) { return r.state === "ranked"; }).sort(byScore);
    list.forEach(function (r) { r.rank = 1 + list.filter(function (o) { return clearlyBetter(o, r); }).length; });
    list.forEach(function (r) { r.tied = list.some(function (o) { return o !== r && o.rank === r.rank; }); });
  }

  function buildGroups(data) {
    const testData = data.test_data === true;
    const main = [], part = [];
    for (const e of data.entries) {
      const r = makeRow(e, testData);
      const all = MAIN_TASKS.every(function (t) { return e.per_task && isNum(e.per_task[t]); });
      if (all) { r.mean = mainMean(e); main.push(r); } else part.push(r);
    }
    const groups = [];
    if (main.length || !part.length) groups.push({ main: true, tasks: MAIN_TASKS, rows: pool(main) });
    if (part.length) groups.push({ main: false, tasks: [], rows: part });
    groups.forEach(function (g) { if (g.main) rankRows(g.rows); else g.rows.forEach(function (r) { if (r.state === "ranked") r.state = "part"; }); g.rows.sort(byScore); });
    return groups;
  }

  function passes(r) {
    if (!Object.keys(state.axis).every(function (a) { return valuesOf(r.e, a).includes(state.axis[a]); })) return false;
    if (state.filter === "ranked") return r.rank !== null;
    if (state.filter === "pending") return r.state === "pending";
    return true;
  }

  // Stable color per entry id, so a row keeps its color when others move.
  function colorOf(id) {
    let h = 0;
    for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
    return h % 5;
  }

  // an experiment has one score per setting; one mean over all of them would say nothing
  function sidesOf(e) {
    const x = e.experiment, s = x && typeof x === "object" && Array.isArray(x.sides) ? x.sides.filter(function (v) { return v && isNum(v.mean); }) : [];
    return s.length ? s : null;
  }

  function rowEl(r, testData) {
    const e = r.e;
    const sys = e.system && typeof e.system === "object" ? e.system : {};
    const fresh = state.fresh.has(r.id) && Date.now() - state.fresh.get(r.id) < FRESH_MS;
    const isOpen = state.open.has(r.id);

    const wrap = el("div", "row" + (fresh ? " new" : ""));
    const lb = el("div", "lb" + (r.state === "pending" ? " pend" : "") + (r.state === "few" ? " few" : ""));
    lb.tabIndex = 0;
    lb.setAttribute("role", "button");
    lb.setAttribute("aria-expanded", isOpen ? "true" : "false");
    lb.dataset.key = r.id;

    const pos = el("span", "pos");
    if (r.rank !== null) pos.textContent = (r.tied ? "=" : "") + r.rank;
    else {
      pos.textContent = "·";
      pos.title = r.state === "pending" ? "pending approval, no rank" : "no rank";
    }

    const nm = el("span", "nm", txt(sys.model, "unknown model"));
    const harness = [txt(sys.harness), sys.harness_version ? String(sys.harness_version) : ""].join(" ").trim();
    const effort = sys.reasoning_effort === null ? "effort not set" : "effort " + txt(sys.reasoning_effort);
    nm.append(el("small", null, harness + " · " + effort));
    const chips = el("span", "chips");
    if (r.state === "pending") chips.append(chip("dash", "pending approval"));
    if (isTeam(e)) chips.append(chip("", "team of " + Math.max.apply(null, e.agents)));
    if (r.pooled) chips.append(chip("", r.pooled + " submissions put together"));
    if (r.twin) chips.append(chip("dash", "same author and model twice, effort only declared"));
    if (r.tied) chips.append(chip("ok", "tied"));
    if (r.state === "few") chips.append(chip("dash", isNum(e.repeats) ? repeatsWord(e.repeats) : "repeats unknown"));
    const exp = sidesOf(e);
    if (exp) {
      chips.append(chip("", "experiment: " + txt(e.experiment.name)));
      exp.forEach(function (s) { chips.append(chip("dash", txt(e.experiment.field) + " " + txt(s.value) + ": " + s.mean.toFixed(2))); });
    } else if (r.state === "other") chips.append(chip("dash", "not ranked: " + r.reason));
    const flagged = isNum(e.flagged) ? e.flagged : 0;
    if (flagged > 0) chips.append(chip("bad", flagged + " of " + txt(e.n_runs) + " runs flagged, count 0"));
    if (e.infra > 0) chips.append(chip("dash", e.infra + " of " + txt(e.n_runs) + " runs not counted, technical failure"));
    if (e.unfinished > 0) chips.append(chip("dash", e.unfinished + " more started, declared unfinished"));
    if (chips.childNodes.length) nm.append(chips);

    const track = el("span", "track c" + (colorOf(r.id) + 1));
    track.setAttribute("aria-hidden", "true");
    const bar = el("i");
    const mark = el("s");
    track.append(bar, mark);
    if (r.mean !== null) bar.style.width = clamp(r.mean) + "%";
    else bar.style.width = "0%";
    if (r.mean !== null && isNum(e.lo) && isNum(e.hi)) {
      const lo = clamp(Math.min(e.lo, e.hi)), hi = clamp(Math.max(e.lo, e.hi));
      mark.style.left = lo + "%";
      mark.style.width = (hi - lo) + "%";
      track.title = "95% interval " + e.lo.toFixed(2) + " to " + e.hi.toFixed(2);
    } else mark.hidden = true;

    const val = el("span", "val", r.mean === null ? "no score" : r.mean.toFixed(2));
    val.append(el("small", null, isNum(e.repeats) ? repeatsWord(e.repeats) : "repeats unknown"));

    if (exp) { track.hidden = true; val.textContent = "per setting"; val.append(el("small", null, "no single score")); }
    lb.append(pos, nm, track, val);
    wrap.append(lb, detailEl(r, testData));
    return wrap;
  }

  function detailEl(r, testData) {
    const e = r.e;
    const sys = e.system && typeof e.system === "object" ? e.system : {};
    const det = el("div", "det" + (r.state === "pending" ? " pend" : ""));
    det.hidden = !state.open.has(r.id);

    const dl = el("dl", "kv");
    const row = function (k, v) { dl.append(el("dt", null, k), el("dd", null, v)); };
    row("Model", txt(sys.model));
    row("Harness", [txt(sys.harness), sys.harness_version ? String(sys.harness_version) : ""].join(" ").trim());
    row("Effort", sys.reasoning_effort === null ? "not set" : txt(sys.reasoning_effort));
    const exp = sidesOf(e);
    row("Runs", txt(e.n_runs) + " runs, " + txt(e.n_tasks) + (e.n_tasks === 1 ? " task" : " tasks") + (exp ? ", " + exp.length + " settings" : ", " + txt(e.repeats) + (e.repeats === 1 ? " repeat per task" : " repeats per task")));
    row("System id", e.system_sha256 ? String(e.system_sha256).slice(0, 12) + ", harness " + txt(e.harness_verified) : exp ? "one per setting, see the dataset" : "none, sent in before 2026-12-30");
    row("Kind, level", txt(e.kind) + ", " + txt(e.level));
    if (exp) row("Experiment", txt(e.experiment.name) + ", only " + txt(e.experiment.field) + " differs: " + exp.map(function (s) { return txt(s.value) + " = " + s.mean.toFixed(2) + " (" + txt(s.runs) + " runs)"; }).join(", "));
    row("Pull request", isNum(e.pr) ? "#" + e.pr : "unknown");
    row("Submitted", txt(e.submitted_at));
    if (r.state !== "pending") row("Approved", txt(e.approved_at) + " by " + txt(e.approved_by));
    row("Trace", r.state === "pending" ? "traces are published after approval" : txt(e.trace_path, "none"));
    row("Flags", txt(isNum(e.flagged) ? e.flagged : 0) + " flagged, " + txt(isNum(e.infra) ? e.infra : 0) + " infra runs not counted" + (e.unfinished > 0 ? ", " + e.unfinished + " declared unfinished" : ""));
    row("Author", txt(e.author));
    det.append(dl);

    if (e.axes) {
      det.append(el("h4", null, "Place in the taxonomy, 13 design axes"));
      const ax = el("dl", "kv");
      Object.keys(AXES).forEach(function (a) {
        const vals = valuesOf(e, a).map(function (v) { return word(a, v); });
        ax.append(el("dt", null, a + "  " + AXES[a]), el("dd", null, vals.length ? vals.join(", ") : "unknown"));
      });
      det.append(ax);
    }
    const tasks = taskNames(e);
    if (tasks.length && !exp) {
      det.append(el("h4", null, "Score per task"));
      const list = el("ul", "tasks");
      for (const t of tasks) {
        const v = e.per_task[t];
        const li = el("li", "tk");
        const mt = el("span", "mtrack");
        const mi = el("i");
        mi.style.width = (isNum(v) ? clamp(v) : 0) + "%";
        mt.append(mi);
        li.append(el("span", "tn", t), mt, el("span", "tv", isNum(v) ? v.toFixed(2) : "n/a"));
        list.append(li);
      }
      det.append(list);
    }
    return det;
  }

  function groupEl(g, rows, testData) {
    const sec = el("section", "card group");
    const h = el("h3", null, g.main ? "Main board" : "Only some of the tasks, no rank");
    if (g.main) h.append(el("small", null, g.tasks.length + " tasks"));
    sec.append(h);
    sec.append(el("p", "note", g.main
      ? "Score: the plain mean over these " + g.tasks.length + " tasks. A rank needs all of them, 3 runs each; it is 1 plus the number of systems that are clearly better, so equal ranks are normal. The paper averages over groups of tasks instead, so its numbers differ. The benchmark's simple rule without AI already scores 1.0 on TR02-SUPER-001."
      : "These scores are means over different tasks: do not compare them with each other or with the main board. Open a row to see its tasks."));
    const list = el("div", "rows");
    rows.forEach(function (r) { list.append(rowEl(r, testData)); });
    sec.append(list);
    return sec;
  }

  function renderChanges() {
    const d = state.data;
    const list = d && Array.isArray(d.changes) ? d.changes.filter(function (c) { return c && typeof c === "object"; }) : [];
    const items = list.slice().reverse().sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); }).slice(0, MAX_CHANGES);
    const ul = $("changes");
    if (!items.length) { ul.replaceChildren(el("li", "note", "No changes yet.")); return; }
    ul.replaceChildren(...items.map(function (c) {
      const li = el("li");
      li.append(el("span", "mono", txt(c.date)), document.createTextNode(" " + txt(c.text, "")));
      return li;
    }));
  }

  function render() {
    const d = state.data;
    const testData = !!d && d.test_data === true;
    $("banner").hidden = !testData;
    const host = $("groups");
    const active = document.activeElement;
    const focusKey = active && active.dataset && active.dataset.key ? active.dataset.key : null;

    const frag = document.createDocumentFragment();
    let shown = 0;
    if (d) {
      axisFilters(d.entries);
      for (const g of state.groups) {
        const rows = g.rows.filter(passes);
        if (!rows.length) continue;
        shown += rows.length;
        frag.append(groupEl(g, rows, testData));
      }
      if (!shown) frag.append(el("p", "empty", state.filter === "all" && !Object.keys(state.axis).length ? "No entries yet." : "No entries match these filters."));
    } else {
      frag.append(el("p", "empty", "Loading..."));
    }
    host.replaceChildren(frag);

    if (focusKey) {
      const back = Array.from(host.querySelectorAll(".lb")).find(function (x) { return x.dataset.key === focusKey; });
      if (back) back.focus({ preventScroll: true });
    }
    renderChanges();
  }

  function status() {
    const s = $("status");
    const d = state.data;
    let msg;
    if (!d) msg = state.failed ? "could not load data/board.json" : "Loading...";
    else if (state.failed) msg = "could not refresh. Showing data from " + clock(state.goodAt) + ".";
    else msg = "Updated " + txt(d.updated) + ". Checked " + clock(state.checkedAt) + ".";
    s.textContent = msg;
    s.classList.toggle("warn", state.failed);
  }

  function accept(text) {
    const obj = JSON.parse(text);
    if (!obj || typeof obj !== "object" || !Array.isArray(obj.entries)) throw new Error("bad board.json shape");
    obj.entries = obj.entries.filter(function (e) { return e && typeof e === "object" && typeof e.id === "string"; });
    const ids = new Set(obj.entries.map(function (e) { return e.id; }));
    if (state.known) ids.forEach(function (id) { if (!state.known.has(id)) state.fresh.set(id, Date.now()); });
    state.known = ids;
    Array.from(state.open).forEach(function (id) { if (!ids.has(id)) state.open.delete(id); });
    state.data = obj;
    state.text = text;
    state.groups = buildGroups(obj);
    render();
  }

  async function load() {
    if (state.busy) return;
    state.busy = true;
    try {
      const res = await fetch(DATA_URL, { cache: "no-store", credentials: "omit" });
      if (!res.ok) throw new Error("status " + res.status);
      const text = await res.text();
      if (text !== state.text) accept(text);
      state.failed = false;
      state.goodAt = new Date();
      state.checkedAt = state.goodAt;
    } catch (err) {
      state.failed = true;
    } finally {
      state.busy = false;
      status();
    }
  }

  function toggle(lb) {
    const key = lb.dataset.key;
    const open = !state.open.has(key);
    if (open) state.open.add(key); else state.open.delete(key);
    lb.setAttribute("aria-expanded", open ? "true" : "false");
    const det = lb.parentElement && lb.parentElement.querySelector(":scope > .det");
    if (det) det.hidden = !open;
  }

  $("filters").addEventListener("click", function (ev) {
    const b = ev.target.closest("button[data-f]");
    if (!b) return;
    state.filter = b.dataset.f;
    Array.from($("filters").querySelectorAll("button")).forEach(function (x) {
      x.setAttribute("aria-pressed", x === b ? "true" : "false");
    });
    render();
  });
  $("axes").addEventListener("change", function (ev) {
    const a = ev.target.dataset.axis;
    if (!a) return;
    if (ev.target.value) state.axis[a] = ev.target.value; else delete state.axis[a];
    render();
  });
  $("groups").addEventListener("click", function (ev) {
    const lb = ev.target.closest(".lb");
    if (lb) toggle(lb);
  });
  $("groups").addEventListener("keydown", function (ev) {
    const t = ev.target;
    if ((ev.key === "Enter" || ev.key === " ") && t.classList && t.classList.contains("lb")) {
      ev.preventDefault();
      toggle(t);
    }
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) load(); });

  load();
  setInterval(load, EVERY_MS);
})();
