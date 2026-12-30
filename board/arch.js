"use strict";
// Theme switch and the highlighted tab. No data is loaded; the page is static.
(function () {
  const root = document.documentElement, key = "wbc-theme", btn = document.getElementById("theme");
  const NS = "http://www.w3.org/2000/svg";
  function icon(dark) {
    const s = document.createElementNS(NS, "svg"); s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2"); s.setAttribute("aria-hidden", "true");
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", dark ? "M12 3v2M12 19v2M3 12h2M19 12h2M5.600 5.600l1.400 1.400M17 17l1.400 1.400M5.600 18.400L7 17M17 7l1.400-1.400M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z" : "M20 14.500A8 8 0 0 1 9.500 4a8 8 0 1 0 10.500 10.500z");
    s.append(p); btn.replaceChildren(s);
  }
  function set(t) { root.dataset.theme = t; icon(t === "dark"); }
  let saved = null; try { saved = localStorage.getItem(key); } catch (e) { /* private mode */ }
  set(saved || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  btn.addEventListener("click", function () { const t = root.dataset.theme === "dark" ? "light" : "dark"; set(t); try { localStorage.setItem(key, t); } catch (e) { /* ignore */ } });
  const links = Array.from(document.querySelectorAll(".tabs a")), map = new Map();
  for (const a of links) { const el = document.getElementById(a.hash.slice(1)); if (el) map.set(el, a); }
  function mark() {
    let cur = links[0];
    for (const [el, a] of map) if (el.getBoundingClientRect().top < 140) cur = a;
    for (const a of links) { if (a === cur) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current"); }
  }
  if (map.size) { addEventListener("scroll", mark, { passive: true }); mark(); }   // tabs that lead to other pages keep their own mark
})();
