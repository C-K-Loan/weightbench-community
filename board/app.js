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
    open: new Set(), filter: "all", busy: false, failed: false,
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

  // One row per entry. state: pending | ranked | few | other.
  function makeRow(e, testData) {
    const r = {
      e: e, id: String(e.id), mean: isNum(e.mean) ? e.mean : null, state: "",
      reason: "", rank: null, tied: false, tieNext: false
    };
    if (e.status === "pending") r.state = "pending";
    else if (e.status !== "approved") { r.state = "other"; r.reason = "status " + txt(e.status); }
    else if (e.kind !== "fixed") { r.state = "other"; r.reason = "kind " + txt(e.kind); }
    else if (e.level !== "L3") { r.state = "other"; r.reason = "level " + txt(e.level); }
    else if (e.fake === true && testData !== true) { r.state = "other"; r.reason = "fake, not in ranks"; }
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

  // Rows whose 95% intervals overlap with the row above share its rank.
  function overlaps(a, b) {
    const x = a.e, y = b.e;
    return isNum(x.lo) && isNum(x.hi) && isNum(y.lo) && isNum(y.hi) && x.lo <= y.hi && y.lo <= x.hi;
  }
  function rankRows(rows) {
    const list = rows.filter(function (r) { return r.state === "ranked"; }).sort(byScore);
    list.forEach(function (r, i) {
      const above = i > 0 ? list[i - 1] : null;
      if (above && overlaps(above, r)) { r.rank = above.rank; r.tied = true; above.tieNext = true; }
      else r.rank = i + 1;
    });
  }

  // Groups are task sets. The biggest group is the main board.
  function buildGroups(data) {
    const testData = data.test_data === true;
    const byKey = new Map();
    for (const e of data.entries) {
      const tasks = taskNames(e);
      const key = tasks.join("\n");
      if (!byKey.has(key)) byKey.set(key, { tasks: tasks, rows: [] });
      byKey.get(key).rows.push(makeRow(e, testData));
    }
    const groups = Array.from(byKey.values());
    groups.forEach(function (g) { rankRows(g.rows); g.rows.sort(byScore); });
    groups.sort(function (a, b) { return (b.rows.length - a.rows.length) || (b.tasks.length - a.tasks.length); });
    groups.forEach(function (g, i) { g.main = i === 0; });
    return groups;
  }

  function passes(r) {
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
    if (r.rank !== null) pos.textContent = (r.tied || r.tieNext ? "=" : "") + r.rank;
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
    if (r.tied) chips.append(chip("ok", "tied"));
    if (r.state === "few") chips.append(chip("dash", isNum(e.repeats) ? repeatsWord(e.repeats) : "repeats unknown"));
    if (r.state === "other") chips.append(chip("dash", "not ranked: " + r.reason));
    const flagged = isNum(e.flagged) ? e.flagged : 0;
    if (flagged > 0) chips.append(chip("bad", flagged + " flagged, count 0"));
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
    row("Runs", txt(e.n_runs) + " runs, " + txt(e.n_tasks) + " tasks, " + txt(e.repeats) + " repeats per task");
    row("Kind, level", txt(e.kind) + ", " + txt(e.level));
    row("Pull request", isNum(e.pr) ? "#" + e.pr : "unknown");
    row("Submitted", txt(e.submitted_at));
    if (r.state !== "pending") row("Approved", txt(e.approved_at) + " by " + txt(e.approved_by));
    row("Trace", r.state === "pending" ? "traces are published after approval" : txt(e.trace_path, "none"));
    row("Flags", txt(isNum(e.flagged) ? e.flagged : 0) + " flagged, " + txt(isNum(e.infra) ? e.infra : 0) + " infra runs not counted");
    row("Author", txt(e.author));
    det.append(dl);

    const tasks = taskNames(e);
    if (tasks.length) {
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
    const h = el("h3", null, g.main ? "Main board" : "Other task set");
    h.append(el("small", null, g.tasks.length + " tasks"));
    sec.append(h);
    sec.append(el("p", "note", (g.main ? "Ranks compare only rows on these tasks: " : "Not ranked with the main board. Tasks: ") + (g.tasks.length ? g.tasks.join(", ") : "none listed")));
    const list = el("div", "rows");
    rows.forEach(function (r) { list.append(rowEl(r, testData)); });
    sec.append(list);
    return sec;
  }

  function renderChanges() {
    const d = state.data;
    const list = d && Array.isArray(d.changes) ? d.changes.filter(function (c) { return c && typeof c === "object"; }) : [];
    const items = list.slice().sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); }).slice(0, MAX_CHANGES);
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
      for (const g of state.groups) {
        const rows = g.rows.filter(passes);
        if (!rows.length) continue;
        shown += rows.length;
        frag.append(groupEl(g, rows, testData));
      }
      if (!shown) frag.append(el("p", "empty", state.filter === "all" ? "No entries yet." : "No " + state.filter + " entries."));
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
