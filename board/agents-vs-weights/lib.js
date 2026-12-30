"use strict";
// Small helpers. Every string goes through textContent, so nothing from a run can become markup.
const NS = "http://www.w3.org/2000/svg", $ = i => document.getElementById(i);
const show = s => String(s).replace(/[\u202a-\u202e\u2066-\u2069\u200e\u200f]/g, "\ufffd");
function h(parent, tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = show(text); if (cls) e.className = cls; parent?.append(e); return e; }
function el(parent, tag, attrs = {}, text) { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = show(text); parent?.append(e); return e; }
const ok = v => typeof v === "number" && isFinite(v), NR = "not recorded";
const score = v => ok(v) ? v.toFixed(1) : NR, num = v => ok(v) ? Math.round(v).toLocaleString("en-US") : NR;
const short = v => !ok(v) ? NR : v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : v >= 1e4 ? Math.round(v / 1e3) + "k" : v >= 1e3 ? +(v / 1e3).toFixed(1) + "k" : String(Math.round(v));
const usd = v => !ok(v) ? NR : v === 0 ? "$0" : "$" + (v >= 1 ? v.toFixed(2) : Number(v.toPrecision(2)).toFixed(Math.min(8, 1 - Math.floor(Math.log10(v)))));
const dur = v => !ok(v) ? NR : v < 60 ? v.toFixed(1) + " s" : `${Math.floor(v / 60)} min ${Math.floor(v % 60)} s`;
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`, cap1 = s => s.charAt(0).toUpperCase() + s.slice(1);
function hover(node, title, text) {
  const tip = $("tip"), place = (x, y) => { tip.replaceChildren(); h(tip, "b", title); h(tip, "span", text); tip.style.display = "block"; tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - tip.offsetWidth - 10)) + "px"; tip.style.top = Math.max(8, Math.min(y + 14, innerHeight - tip.offsetHeight - 10)) + "px"; };
  node.addEventListener("pointermove", e => place(e.clientX, e.clientY));
  for (const x of ["pointerleave", "blur"]) node.addEventListener(x, () => { tip.style.display = "none"; });
  node.addEventListener("focus", () => { const b = node.getBoundingClientRect(); place(b.right, b.top); });
}
function info(parent, title, text) { const b = h(parent, "button", "i", "info"); b.type = "button"; b.setAttribute("aria-label", `${title}: ${text}`); hover(b, title, text); return b; }
// One fixed colour, name and icon per setup, everywhere.
const SETUPS = { oneshot: "one reply", single: "one agent", pair: "two agents" };
const base = arm => arm.replace(/-free$/, ""), setupName = s => SETUPS[base(s.arm)] ?? s.arm, setupColor = s => `var(--${SETUPS[base(s.arm)] ? base(s.arm) : "other"})`;
const PROMPT = { minimal: "told to keep reasoning minimal", free: "prompt says nothing about reasoning", other: "Claude Code's own prompt plus ours" };
const promptText = s => s.prompts.map(p => PROMPT[p] ?? p).join(", ");
function icon(s) {
  const k = base(s.arm), v = el(null, "svg", { viewBox: k === "pair" ? "0 0 30 16" : "0 0 16 16", "aria-hidden": "true", fill: "currentColor" });
  if (k === "oneshot") el(v, "path", { d: "M3 2h10a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H8l-4 3.500V11H3a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z" });
  else { robotAt(v, 0); if (k === "pair") robotAt(v, 14); }
  return v;
}
function robotAt(v, x) { const g = el(v, "g", { transform: `translate(${x} 0)` }); el(g, "path", { "fill-rule": "evenodd", d: "M7.2 1h1.6v2.600H13a2 2 0 0 1 2 2V12a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V5.600a2 2 0 0 1 2-2h4.200zM4 7v3h2.400V7zM9.600 7v3H12V7z" }); }
function chip(parent, s) { const c = h(parent, "span", null, "chip"); c.style.setProperty("--c", setupColor(s)); c.append(icon(s)); return c; }
function nameTag(parent, s, small = s.experiment) { const n = h(parent, "div", null, "name"); chip(n, s); const t = h(n, "span", setupName(s)); if (small) { t.append(" "); h(t, "small", small); } return n; }
const runNo = i => `run ${Number.isInteger(i) ? i + 1 : "?"}`; // the folders count from 0, people from 1
