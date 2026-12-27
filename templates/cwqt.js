/* Shared by the charts and sources pages: the ribbon that hides and returns, chart tooltips, and
   switching seasons without reloading. Without it the pages still work; every button is a plain link. */
(function () {
  "use strict";

  // ---------- the top ribbon ----------
  // Stays for the first KEEP pixels, fades out once someone scrolls down, and returns as soon as they scroll up.
  const KEEP = 180, DOWN = 30, UP = 14;
  const ribbon = document.getElementById("ribbon");
  if (ribbon) {
    let last = Math.max(0, scrollY), turn = last, down = false;
    const show = on => ribbon.classList.toggle("away", !on);
    addEventListener("scroll", () => {
      const end = document.documentElement.scrollHeight - innerHeight;
      const y = Math.min(Math.max(0, scrollY), end);           // ignore the bounce at the top and bottom
      if (y !== last && (y > last) !== down) { down = y > last; turn = last; }
      if (y <= KEEP) show(true);
      else if (down && y - turn > DOWN) show(false);
      else if (!down && turn - y > UP) show(true);
      last = y;
    }, { passive: true });
    ribbon.addEventListener("focusin", () => show(true));       // never hide it from keyboard users
  }

  // ---------- visit counts (only if GOATCOUNTER_CODE is set; see README.md) ----------
  const track = (path, title) => { if (window.goatcounter && goatcounter.count) goatcounter.count({ path, title, event: true }); };
  document.addEventListener("click", e => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const h = a.getAttribute("href");
    if (/^sites\/|\.pdf$/.test(h)) track("open-site-pdf", "Opened a site's PDF");
    else if (h.startsWith("mailto:")) track("feedback", "Clicked Provide Feedback");
  });

  // ---------- tooltips: any element with data-tip="title|line|line" ----------
  const box = document.createElement("div");
  box.className = "tip"; box.hidden = true; box.setAttribute("aria-hidden", "true");
  document.body.appendChild(box);
  let on = null;
  function tip(el) {
    if (el === on) return;
    if (on) on.classList.remove("tipped");
    on = el;
    if (!el) { box.hidden = true; return; }
    el.classList.add("tipped");
    box.textContent = "";
    el.dataset.tip.split("|").forEach((t, i) => {
      const line = document.createElement(i ? "span" : "b"); line.textContent = t; box.appendChild(line);
    });
    box.hidden = false;
    const r = el.getBoundingClientRect(), b = box.getBoundingClientRect(), pad = 8;
    const x = Math.min(Math.max(pad, r.left + r.width / 2 - b.width / 2), document.documentElement.clientWidth - b.width - pad);
    const above = r.top - b.height - pad;
    box.style.transform = `translate(${Math.round(x)}px, ${Math.round(above > pad ? above : r.bottom + pad)}px)`;
  }
  function marked(e) {
    const cell = e.target.closest && e.target.closest(".matrix td[class]");      // every site, every season
    if (cell && !cell.dataset.tip) {
      const n = +cell.dataset.n, year = cell.closest("table").tHead.rows[0].cells[cell.cellIndex].textContent;
      cell.dataset.tip = [cell.parentNode.cells[0].textContent, year + ": " + cell.textContent + " MPN / 100 ml", n + (n === 1 ? " sample" : " samples")].join("|");
    }
    return cell || (e.target.closest && e.target.closest("[data-tip]"));
  }
  document.addEventListener("pointerover", e => { if (e.pointerType !== "touch") tip(marked(e)); });
  document.addEventListener("pointerdown", e => { if (e.pointerType === "touch") tip(marked(e)); });
  document.addEventListener("focusin", e => tip(marked(e)));
  addEventListener("scroll", () => tip(null), { passive: true, capture: true });      // capture: also when a box inside the page scrolls

  // ---------- "i" buttons: one open at a time, closed by a click elsewhere or Escape ----------
  const closeInfo = keep => document.querySelectorAll("details.info[open]").forEach(d => { if (d !== keep) d.open = false; });
  document.addEventListener("click", e => closeInfo(e.target.closest && e.target.closest("details.info")));
  document.addEventListener("keydown", e => {
    const open = e.key === "Escape" && document.querySelector("details.info[open]");
    if (open) { open.open = false; open.querySelector("summary").focus(); }
  });

  // ---------- line charts: a line stands out while its name or a point is pointed at, or stays that way when chosen ----------
  function focusLine(chart, n) {
    chart.classList.toggle("focus", n != null);
    chart.querySelectorAll("[data-line]").forEach(x => x.classList.toggle("on", x.dataset.line === n));
  }
  const chosen = chart => { const b = chart.querySelector("button[aria-pressed='true']"); return b ? b.dataset.line : null; };
  const lineAt = e => e.target.closest && e.target.closest(".lines [data-line]");
  document.addEventListener("pointerover", e => {
    if (e.pointerType === "touch") return;
    const line = lineAt(e);
    if (line) return focusLine(line.closest(".lines"), line.dataset.line);
    document.querySelectorAll(".lines.focus").forEach(c => focusLine(c, chosen(c)));
  });
  document.addEventListener("click", e => {
    const line = lineAt(e);
    if (!line) return;
    const chart = line.closest(".lines"), n = line.dataset.line, off = chosen(chart) === n && line.matches("button");
    chart.querySelectorAll("button[data-line]").forEach(b => b.setAttribute("aria-pressed", String(!off && b.dataset.line === n)));
    focusLine(chart, off ? null : n);
  });

  // ---------- the season buttons ----------
  const views = document.getElementById("views"), view = document.getElementById("view");
  if (!views || !view) return;
  const menu = () => views.querySelector("details");
  document.addEventListener("click", e => { const m = menu(); if (m && m.open && !m.contains(e.target)) m.open = false; });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    tip(null);
    const m = menu();
    if (m && m.open) { m.open = false; m.querySelector("summary").focus(); }
  });

  // Swap in another season's content. If that fails (offline, or a page opened from a folder), follow the link.
  let asked = 0, here = location.pathname;
  async function go(url, record) {          // record: "pushState" (a click), "replaceState" (an old link) or nothing (Back)
    const mine = ++asked;
    view.classList.add("loading");
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error(res.status);
      const page = new DOMParser().parseFromString(await res.text(), "text/html");
      const next = page.getElementById("view"), buttons = page.getElementById("views");
      if (!next || !buttons) throw new Error("not a results page");
      if (mine !== asked) return;
      view.innerHTML = next.innerHTML;
      views.innerHTML = buttons.innerHTML;
      document.title = next.dataset.title;
      const official = d => d.querySelector("link[rel=canonical]");       // this view's own address
      if (official(document) && official(page)) official(document).href = official(page).getAttribute("href");
      if (record) history[record]({}, "", url);
      here = new URL(url, location.href).pathname;
      view.classList.remove("loading");
      const active = views.querySelector(".primary");
      if (active) active.focus({ preventScroll: true });
      const hash = new URL(url, location.href).hash, target = hash && document.getElementById(hash.slice(1));
      if (target) target.scrollIntoView();
      if (window.goatcounter && goatcounter.count) goatcounter.count({ path: here, title: document.title });
    } catch (err) { if (mine === asked) location.href = url; }
  }
  const plain = a => a.getAttribute("href").split("#")[0];      // without #views, which is for browsers without JavaScript
  views.addEventListener("click", e => {
    const a = e.target.closest("a[href]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    go(plain(a), "pushState");
  });
  addEventListener("popstate", () => { if (location.pathname !== here) go(location.href); });

  // Links to sections of the page as it was before December 2026 (charts.html#rain, ...). The old address
  // passes the section on, and most of them are under All years now.
  const moved = { trend: "topics", waterbody: "waterbody", rain: "rain", recovery: "recovery", heatmap: "heatmap", sites: "sites" };
  const hash = location.hash.slice(1), all = views.querySelector("a[data-view='all']"), now = views.querySelector("a");
  if (hash && !document.getElementById(hash)) {
    if (moved[hash] && all) go(plain(all) + "#" + moved[hash], "replaceState");
    else if (hash === "latest" && !now.matches("[aria-current]")) go(plain(now), "replaceState");
  }
})();
