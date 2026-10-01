// JobCrawler web UI — one page, no framework.
const $ = (id) => document.getElementById(id);
const DAY = 86400;
const PAGE = 60;

const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

let data = { jobs: [], roles: {}, stats: {}, schedule: {} };
let profileName = "";
let searchIds = null;            // Set of ids from server-side search, or null = no query
let shown = PAGE;

const F = {
  posted: 0, families: new Set(), modes: new Set(), cities: new Set(),
  company: "", sort: "new",
};

// --- helpers ------------------------------------------------------------------
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function ago(ts) {
  if (!ts) return "";
  const s = Date.now() / 1000 - ts;
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`;
  if (s < DAY) return `${Math.round(s / 3600)}h ago`;
  if (s < 2 * DAY) return "yesterday";
  if (s < 30 * DAY) return `${Math.round(s / DAY)}d ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

function hue(str) {
  let h = 0;
  for (const ch of str || "?") h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

function logoEl(job, cls = "logo") {
  const el = document.createElement("div");
  el.className = cls;
  const initials = () => {
    el.textContent = (job.company || "?").replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/)
      .map((w) => w[0]).join("").slice(0, 2).toUpperCase() || "?";
    el.classList.add("initials");
    el.style.background = `linear-gradient(135deg, hsl(${hue(job.company)} 70% 55%), hsl(${(hue(job.company) + 40) % 360} 70% 45%))`;
  };
  if (!job.domain) { initials(); return el; }
  const img = new Image();
  img.alt = "";
  img.loading = "lazy";
  img.src = `https://www.google.com/s2/favicons?domain=${encodeURIComponent(job.domain)}&sz=64`;
  img.onerror = () => { img.remove(); initials(); };
  el.appendChild(img);
  return el;
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 2600);
}

// --- filtering --------------------------------------------------------------------
function passes(j, skip = "") {
  const now = Date.now() / 1000;
  if (skip !== "posted" && F.posted && now - j.posted > F.posted * DAY) return false;
  if (skip !== "family" && F.families.size && !F.families.has(j.family || "Other")) return false;
  if (skip !== "mode" && F.modes.size && !F.modes.has(j.mode)) return false;
  if (skip !== "city" && F.cities.size && !F.cities.has(j.city)) return false;
  if (skip !== "company" && F.company && j.company !== F.company) return false;
  if (searchIds && !searchIds.has(j.id)) return false;
  return true;
}

function sorted(list) {
  const out = [...list];
  if (F.sort === "company") out.sort((a, b) => a.company.localeCompare(b.company) || b.posted - a.posted);
  else out.sort((a, b) => b.posted - a.posted);
  return out;
}

function count(key, skip) {
  const m = new Map();
  for (const j of data.jobs) {
    if (!passes(j, skip)) continue;
    const k = j[key] || "Other";
    m.set(k, (m.get(k) || 0) + 1);
  }
  return m;
}

// --- rendering: filters ---------------------------------------------------------------
function renderChips(boxId, key, skip, set, order) {
  const counts = count(key, skip);
  const box = $(boxId);
  box.textContent = "";
  const keys = order || [...counts.keys()].sort((a, b) => counts.get(b) - counts.get(a));
  for (const k of keys) {
    const n = counts.get(k) || 0;
    if (!n && !set.has(k)) continue;
    const b = document.createElement("button");
    b.className = "chip" + (set.has(k) ? " on" : "");
    b.innerHTML = `${esc(k)} <span class="n">${n}</span>`;
    b.onclick = () => { set.has(k) ? set.delete(k) : set.add(k); update(); };
    box.appendChild(b);
  }
}

function renderCities() {
  const counts = count("city", "city");
  const box = $("f-city");
  box.textContent = "";
  const keys = [...counts.keys()].sort((a, b) =>
    (a === "Other India") - (b === "Other India") || counts.get(b) - counts.get(a));
  for (const k of keys) {
    const id = "city-" + k.replace(/\W/g, "");
    const row = document.createElement("label");
    row.className = "check";
    row.innerHTML = `<input type="checkbox" id="${id}" ${F.cities.has(k) ? "checked" : ""}>
                     <span>${esc(k)}</span><span class="n">${counts.get(k)}</span>`;
    row.querySelector("input").onchange = (e) => {
      e.target.checked ? F.cities.add(k) : F.cities.delete(k); update();
    };
    box.appendChild(row);
  }
}

function renderCompanies() {
  const counts = count("company", "company");
  const sel = $("f-company");
  sel.textContent = "";
  sel.add(new Option(`All companies (${counts.size})`, ""));
  for (const k of [...counts.keys()].sort((a, b) => a.localeCompare(b))) {
    sel.add(new Option(`${k} · ${counts.get(k)}`, k));
  }
  if (F.company && !counts.has(F.company)) sel.add(new Option(`${F.company} · 0`, F.company));
  sel.value = F.company;
}

function renderActive() {
  const box = $("active-filters");
  box.textContent = "";
  const pill = (label, clear) => {
    const b = document.createElement("button");
    b.className = "pill";
    b.innerHTML = `${esc(label)} <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>`;
    b.onclick = () => { clear(); update(); };
    box.appendChild(b);
  };
  const q = $("q").value.trim();
  if (q) pill(`“${q}”`, () => { $("q").value = ""; searchIds = null; });
  if (F.posted) pill({ 1: "Last 24h", 3: "Last 3 days", 7: "This week" }[F.posted], () => { F.posted = 0; syncSegment(); });
  for (const s of [F.families, F.modes, F.cities]) for (const v of s) pill(v, () => s.delete(v));
  if (F.company) pill(F.company, () => { F.company = ""; });
}

function syncSegment() {
  for (const b of $("f-posted").children) b.classList.toggle("on", Number(b.dataset.v) === F.posted);
}

// --- rendering: board -----------------------------------------------------------------------
function jobCard(j) {
  const now = Date.now() / 1000;
  const fresh = now - j.posted < DAY;
  const el = document.createElement("article");
  el.className = "job" + (fresh ? " fresh" : "");
  el.tabIndex = 0;
  el.appendChild(logoEl(j));
  const main = document.createElement("div");
  main.className = "job-main";
  main.innerHTML = `
    <div class="job-title" title="${esc(j.title)}">${esc(j.title)}</div>
    <div class="job-meta">
      <span class="co">${esc(j.company)}</span><span class="sep"></span>
      <span>${esc(j.city === "Other India" ? (j.location || "India").split(/[;|]/)[0] : j.city)}</span>
      <span class="tag mode-${esc(j.mode)}">${esc(j.mode)}</span>
      ${j.family ? `<span class="tag fam">${esc(j.family)}</span>` : ""}
    </div>`;
  el.appendChild(main);
  const side = document.createElement("div");
  side.className = "job-side";
  side.innerHTML = `
    <div class="when">${fresh ? '<div class="badge-new">NEW</div>' : ""}<div>${esc(ago(j.posted))}</div></div>
    <svg class="chev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>`;
  el.appendChild(side);
  el.onclick = () => openDrawer(j);
  el.onkeydown = (e) => { if (e.key === "Enter") openDrawer(j); };
  return el;
}

function bucketOf(j) {
  const s = Date.now() / 1000 - j.posted;
  if (s < DAY) return "Last 24 hours";
  if (s < 3 * DAY) return "Last 3 days";
  if (s < 7 * DAY) return "This week";
  return "Earlier";
}

function renderBoard() {
  const list = sorted(data.jobs.filter((j) => passes(j)));
  const box = $("list");
  box.textContent = "";
  const filtered = list.length !== data.jobs.length;
  $("board-title").textContent = F.posted === 1 ? "Posted in the last 24 hours" : filtered ? "Filtered openings" : "All openings";
  $("board-sub").textContent = `${list.length} of ${data.jobs.length} roles · India only · 0–1 yrs experience`;

  if (!list.length) {
    box.innerHTML = `<div class="empty"><h3>No roles match these filters</h3>
      <div>Try widening the date range or clearing a filter.</div></div>`;
    $("more").hidden = true;
    return;
  }
  const page = list.slice(0, shown);
  const frag = document.createDocumentFragment();
  let last = null;
  const groupCounts = F.sort === "new" ? list.reduce((m, j) => m.set(bucketOf(j), (m.get(bucketOf(j)) || 0) + 1), new Map()) : null;
  page.forEach((j, i) => {
    if (groupCounts) {
      const g = bucketOf(j);
      if (g !== last) {
        const h = document.createElement("div");
        h.className = "group-label";
        h.innerHTML = `${g} <span class="n">${groupCounts.get(g)}</span>`;
        frag.appendChild(h);
        last = g;
      }
    }
    const card = jobCard(j);
    card.style.animationDelay = `${Math.min(i, 12) * 18}ms`;
    frag.appendChild(card);
  });
  box.appendChild(frag);
  $("more").hidden = list.length <= shown;
  $("more").textContent = `Show more (${list.length - shown} left)`;
}

// --- rendering: hero + rail ---------------------------------------------------------------------
function renderHero() {
  const s = data.stats, sc = data.schedule;
  const h = new Date().getHours();
  const part = h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  $("greeting").textContent = profileName ? `${part}, ${profileName.split(" ")[0]}` : part;
  $("subline").innerHTML = `<b>${s.fresh} new ${s.fresh === 1 ? "role" : "roles"}</b> posted in the last 24 hours, out of
    <b>${s.total}</b> open matches across <b>${s.companies}</b> companies. Next email at <b>${clock(sc.next_run)}</b>.`;
  $("k-fresh").textContent = s.fresh;
  $("k-total").textContent = s.total;
  $("k-companies").textContent = `across ${s.companies} companies`;
  const hiring = new Set(data.jobs.filter((j) => Date.now() / 1000 - j.posted < DAY).map((j) => j.company));
  $("k-hiring").textContent = s.companies;
  $("k-hiring-foot").textContent = `${hiring.size} posted in the last 24h`;
  $("k-last").textContent = sc.last_run ? ago(sc.last_run) : "never";
  if (sc.last_status === "failed") $("k-watch").textContent = "last crawl failed — retry";
  $("k-watch").textContent = `${s.watched} companies watched`;
}

function renderPrefs() {
  const counts = new Map();
  for (const j of data.jobs) if (j.family) counts.set(j.family, (counts.get(j.family) || 0) + 1);
  const box = $("prefs");
  box.innerHTML = Object.entries(data.roles).map(([fam, roles]) => `
    <div>
      <div class="pref-fam">${esc(fam)} <span class="n">${counts.get(fam) || 0} open</span></div>
      <div class="pref-roles">${roles.map((r) => `<span>${esc(r)}</span>`).join("")}</div>
    </div>`).join("");
}

function renderTops() {
  // Companies with the most open roles for you; click one to filter the board.
  const box = $("tops");
  box.textContent = "";
  const by = new Map();
  for (const j of data.jobs) {
    const e = by.get(j.company) || { job: j, n: 0, fresh: 0 };
    e.n++;
    if (Date.now() / 1000 - j.posted < DAY) e.fresh++;
    by.set(j.company, e);
  }
  const top = [...by.values()].sort((a, b) => b.n - a.n).slice(0, 6);
  if (!top.length) { box.innerHTML = `<div class="muted">No openings yet.</div>`; return; }
  for (const { job, n, fresh } of top) {
    const a = document.createElement("a");
    a.className = "top"; a.href = "#";
    a.onclick = (e) => { e.preventDefault(); F.company = job.company; update(); window.scrollTo({ top: 0, behavior: "smooth" }); };
    a.appendChild(logoEl(job));
    const mid = document.createElement("div");
    mid.style.minWidth = "0";
    mid.innerHTML = `<div class="top-t">${esc(job.company)}</div><div class="top-c">${fresh ? `${fresh} new today` : "no new today"}</div>`;
    a.appendChild(mid);
    const c = document.createElement("div");
    c.className = "top-s"; c.textContent = `${n} roles`;
    a.appendChild(c);
    box.appendChild(a);
  }
}

function renderSchedule() {
  const sc = data.schedule;
  const nextH = new Date(sc.next_run * 1000).getHours();
  $("sched").innerHTML = `
    <div class="times"><span class="${nextH === 9 ? "next" : ""}">9:00 AM</span><span class="${nextH === 21 ? "next" : ""}">9:00 PM</span></div>
    <div class="sched-row">Window <b>last 24 hours</b></div>
    <div class="sched-row">Recipients <b>${sc.recipients} inbox${sc.recipients === 1 ? "" : "es"}</b></div>
    <div class="sched-row">Location <b>India only</b></div>`;
}

async function loadProfile() {
  try {
    const d = await fetch("/api/profile").then((r) => r.json());
    if (d.name) {
      profileName = d.name;
      $("p-name").textContent = d.name;
      $("avatar").textContent = d.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
    }
    $("p-headline").textContent = [d.headline, d.location].filter(Boolean).join(" · ");
    $("exp").innerHTML = (d.experience || []).slice(0, 4).map((e) => `
      <li><div><div class="org">${esc(e.org)}</div><div class="role">${esc(e.role)}${e.years ? ` · ${esc(e.years)}` : ""}</div></div></li>`).join("");
    if (data.jobs.length) renderHero();
  } catch { /* profile is decoration; the board works without it */ }
}

// --- drawer ---------------------------------------------------------------------------------------
async function openDrawer(j) {
  const body = $("drawer-body");
  body.innerHTML = "";
  const head = document.createElement("div");
  head.className = "d-head";
  head.appendChild(logoEl(j));
  const t = document.createElement("div");
  t.innerHTML = `<div class="d-co">${esc(j.company)}</div><h3 class="d-title">${esc(j.title)}</h3>`;
  head.appendChild(t);
  body.appendChild(head);
  body.insertAdjacentHTML("beforeend", `
    <div class="d-tags">
      <span class="tag">${esc(j.location || "India")}</span>
      <span class="tag mode-${esc(j.mode)}">${esc(j.mode)}</span>
      ${j.family ? `<span class="tag fam">${esc(j.family)}</span>` : ""}
      <span class="tag">Posted ${esc(ago(j.posted))}</span>
    </div>
    <div class="d-actions">
      <a class="btn-primary" href="${esc(j.url || "#")}" target="_blank" rel="noopener">
        Apply on ${esc(j.company)}
        <svg viewBox="0 0 24 24"><path d="M7 17 17 7M8 7h9v9"/></svg></a>
      <button class="btn-ghost" id="copy">Copy link</button>
    </div>
    <div class="d-section"><h4>About the role</h4><div class="d-desc clamp" id="d-desc"><div class="skeleton"></div></div>
      <button class="link" id="d-more" hidden>Read full description</button></div>`);
  $("copy").onclick = async () => {
    try { await navigator.clipboard.writeText(j.url); toast("Link copied"); } catch { toast("Couldn't copy"); }
  };
  $("scrim").hidden = false;
  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");

  try {
    const d = await fetch(`/api/job/${encodeURIComponent(j.id)}`).then((r) => r.json());
    const desc = $("d-desc");
    desc.textContent = d.description || "This board doesn't publish a description here — open the posting for details.";
    const more = $("d-more");
    more.hidden = desc.scrollHeight <= desc.clientHeight + 4;
    more.onclick = () => { desc.classList.remove("clamp"); more.hidden = true; };
  } catch {
    $("d-desc").textContent = "Couldn't load the description.";
  }
}

function closeDrawer() {
  $("drawer").classList.remove("open");
  $("drawer").setAttribute("aria-hidden", "true");
  $("scrim").hidden = true;
  $("filters").classList.remove("open");
}

// --- settings: recipients + companies -------------------------------------------------------------------
async function api(method, url, body) {
  const r = await fetch(url, {
    method, headers: { "Content-Type": "application/json", "X-JobCrawler": "1" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || `request failed (${r.status})`);
  return d;
}

const X_ICON = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>';
let settings = null, justAdded = "";

// Two-step delete: the first click arms the button, the second confirms.
function armDelete(btn, onConfirm) {
  btn.onclick = () => {
    if (!btn.classList.contains("confirm")) {
      btn.classList.add("confirm"); btn.textContent = "Remove?";
      setTimeout(() => { if (btn.isConnected) { btn.classList.remove("confirm"); btn.innerHTML = X_ICON; } }, 3000);
      return;
    }
    onConfirm();
  };
}

async function openSettings() {
  const body = $("drawer-body");
  body.innerHTML = `
    <h3 class="set-title">Settings</h3>
    <div class="set-sub">Changes save to <code>config.yaml</code> and apply to every crawl, including the scheduled ones.</div>
    <div class="set-sec">
      <h4>Email recipients <span class="n" id="r-count"></span></h4>
      <div class="set-note" id="r-note"></div>
      <ul class="recips" id="recips"></ul>
      <form class="field-row" id="r-form">
        <input class="field" id="r-input" type="email" placeholder="name@example.com" autocomplete="off" required>
        <button class="btn-primary" type="submit">Add</button>
      </form>
      <div class="err" id="r-err"></div>
    </div>
    <div class="set-sec">
      <h4>Companies <span class="n" id="c-count"></span></h4>
      <div class="set-note">Paste the company's careers page, or a link to its job board. JobCrawler finds the board,
        checks it loads, and shows how many openings pass your filters before you add it.</div>
      <form class="field-row" id="c-form">
        <input class="field" id="c-url" placeholder="e.g. careers.example.com or jobs.lever.co/example" autocomplete="off" required>
        <button class="btn-primary" type="submit" id="c-find"><span>Find board</span></button>
      </form>
      <details class="manual"><summary>Or enter the board by hand</summary>
        <div class="grid2" style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px">
          <select class="select" id="m-board"></select>
          <input class="field" id="m-slug" placeholder="slug, e.g. figma or tenant/wd5/Site">
        </div>
        <button class="btn-ghost" id="m-go" style="margin-top:8px">Check this board</button>
      </details>
      <div class="err" id="c-err"></div>
      <div id="c-found"></div>
      <div class="co-tools"><input class="field" id="c-filter" placeholder="Filter companies…" autocomplete="off"></div>
      <ul class="co-list" id="co-list"></ul>
    </div>`;
  $("scrim").hidden = false;
  $("drawer").classList.add("open");
  $("drawer").setAttribute("aria-hidden", "false");

  $("r-form").onsubmit = async (e) => {
    e.preventDefault();
    const v = $("r-input").value.trim();
    $("r-err").textContent = "";
    try {
      await api("POST", "/api/settings/recipients", { recipients: [...settings.recipients, v] });
      $("r-input").value = "";
      toast(`${v} will get the next email`);
      await loadSettings();
    } catch (err) { $("r-err").textContent = err.message; }
  };
  $("c-form").onsubmit = (e) => { e.preventDefault(); findBoard({ url: $("c-url").value }); };
  $("m-go").onclick = (e) => {
    e.preventDefault();
    const board = $("m-board").value, slug = $("m-slug").value.trim();
    if (!slug) { $("c-err").textContent = "Enter the slug first."; return; }
    showFound({ board, slug, name: slug.split("/")[0].replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
                domain: "", search: ["workday", "oracle"].includes(board) ? "India" : "" }, true);
  };
  $("c-filter").oninput = renderCompanyList;
  await loadSettings();
}

async function loadSettings() {
  settings = await api("GET", "/api/settings");
  $("r-count").textContent = settings.recipients.length;
  $("r-note").innerHTML = `Every crawl's email goes to all of these, sent from <b>${esc(settings.sender)}</b>.`;
  const ul = $("recips");
  ul.textContent = "";
  for (const r of settings.recipients) {
    const li = document.createElement("li");
    li.className = "recip";
    li.innerHTML = `<span class="av" style="background:hsl(${hue(r)} 60% 50%)">${esc(r[0].toUpperCase())}</span>
      <span class="addr" title="${esc(r)}">${esc(r)}</span>
      <button class="x-btn" title="${settings.recipients.length === 1 ? "Keep at least one recipient" : "Remove"}"
        ${settings.recipients.length === 1 ? "disabled" : ""}>${X_ICON}</button>`;
    armDelete(li.querySelector("button"), async () => {
      try {
        await api("POST", "/api/settings/recipients", { recipients: settings.recipients.filter((x) => x !== r) });
        toast(`Removed ${r}`); await loadSettings();
      } catch (err) { $("r-err").textContent = err.message; }
    });
    ul.appendChild(li);
  }
  $("m-board").innerHTML = settings.boards.map((b) => `<option>${esc(b)}</option>`).join("");
  $("c-count").textContent = settings.companies.length;
  renderCompanyList();
  if (data.schedule) { data.schedule.recipients = settings.recipients.length; renderSchedule(); }
}

function renderCompanyList() {
  const q = ($("c-filter").value || "").toLowerCase();
  const ul = $("co-list");
  ul.textContent = "";
  const rows = settings.companies.filter((c) => !q || c.name.toLowerCase().includes(q) || c.board.includes(q));
  if (!rows.length) { ul.innerHTML = `<li class="co"><span></span><span class="muted">No companies match.</span></li>`; return; }
  for (const c of rows) {
    const li = document.createElement("li");
    li.className = "co" + (c.name === justAdded ? " new" : "");
    li.appendChild(logoEl({ company: c.name, domain: c.domain }));
    li.insertAdjacentHTML("beforeend", `
      <div style="min-width:0"><div class="co-name">${esc(c.name)}</div><div class="co-board">${esc(c.board)}</div></div>
      <span class="co-open">${c.open} open</span>
      <button class="x-btn" title="Stop watching ${esc(c.name)}">${X_ICON}</button>`);
    armDelete(li.querySelector("button"), async () => {
      try {
        await api("DELETE", `/api/companies/${encodeURIComponent(c.name)}`);
        toast(`Stopped watching ${c.name}`); await loadSettings();
      } catch (err) { $("c-err").textContent = err.message; }
    });
    ul.appendChild(li);
  }
}

async function findBoard(payload) {
  const btn = $("c-find");
  $("c-err").textContent = ""; $("c-found").innerHTML = "";
  btn.disabled = true; btn.querySelector("span").textContent = "Checking…";
  try {
    showFound(await api("POST", "/api/companies/detect", payload));
  } catch (err) {
    $("c-err").textContent = err.message;
  } finally {
    btn.disabled = false; btn.querySelector("span").textContent = "Find board";
  }
}

function showFound(f, unchecked = false) {
  const p = f.preview;
  $("c-found").innerHTML = `
    <div class="found">
      <div class="found-top">Found <b>${esc(f.board)}</b> board <code>${esc(f.slug)}</code>
        ${f.search ? `· searching <code>${esc(f.search)}</code>` : ""}</div>
      ${p ? `<div class="found-stats">
        <div><b>${p.total}</b><span>open now</span></div>
        <div><b>${p.india}</b><span>in India</span></div>
        <div><b>${p.match}</b><span>match your filters</span></div></div>
        ${p.sample.length ? `<ul class="found-sample">${p.sample.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}`
        : unchecked ? `<div class="set-note" style="margin:8px 0 0">The board is checked when you add it.</div>` : ""}
      <div class="grid2" style="margin-top:6px">
        <div><label class="field-label" for="f-name">Company name</label><input class="field" id="f-name" value="${esc(f.name)}"></div>
        <div><label class="field-label" for="f-domain">Website (for the logo)</label><input class="field" id="f-domain" value="${esc(f.domain)}" placeholder="example.com"></div>
      </div>
      <div class="actions">
        <button class="btn-ghost" id="f-cancel">Cancel</button>
        <button class="btn-primary" id="f-add"><span>Add company</span></button>
      </div>
    </div>`;
  $("f-cancel").onclick = () => { $("c-found").innerHTML = ""; };
  $("f-add").onclick = async () => {
    const btn = $("f-add");
    btn.disabled = true; btn.querySelector("span").textContent = "Adding…";
    $("c-err").textContent = "";
    const entry = { name: $("f-name").value.trim(), board: f.board, slug: f.slug, search: f.search || "",
                    domain: $("f-domain").value.trim().replace(/^https?:\/\//, "").replace(/\/.*$/, "") };
    try {
      await api("POST", "/api/companies", entry);
      justAdded = entry.name;
      $("c-found").innerHTML = ""; $("c-url").value = ""; $("c-filter").value = "";
      toast(`${entry.name} added — its jobs appear after the next crawl`);
      await loadSettings();
    } catch (err) {
      $("c-err").textContent = err.message;
      btn.disabled = false; btn.querySelector("span").textContent = "Add company";
    }
  };
}

// --- crawl history ------------------------------------------------------------------------------
const ICONS = {
  ok: '<path d="m5 12 5 5 9-10"/>',
  partial: '<path d="M12 8v5M12 17h.01"/><circle cx="12" cy="12" r="9"/>',
  failed: '<path d="M6 6l12 12M18 6 6 18"/>',
  missed: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  running: '<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>',
};
const STATE_LABEL = { ok: "Success", partial: "Partial", failed: "Failed", missed: "Missed", running: "Running" };
const TRIGGER = { scheduled: "Scheduled", manual: "Dashboard", terminal: "Terminal" };
let crawlLog = [];

function dayClock(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const y = new Date(now); y.setDate(now.getDate() - 1);
  const day = d.toDateString() === now.toDateString() ? "Today"
    : d.toDateString() === y.toDateString() ? "Yesterday"
    : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
  return `${day}, ${clock(ts)}`;
}

function duration(r) {
  if (!r.finished) return "";
  const s = Math.round(r.finished - r.started);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

// Boards fail with long library errors; show what actually went wrong.
function friendly(msg) {
  const m = String(msg || "");
  const [who, ...rest] = m.split(": ");
  const err = rest.join(": ") || m;
  const why = /429|Too Many Requests/.test(err) ? "rate-limited by the site, try again later"
    : /Timeout|timed out/i.test(err) ? "timed out"
    : /ConnectionError|NameResolution|Max retries/i.test(err) ? "couldn't connect"
    : /(\d{3}) (Client|Server) Error/.test(err) ? `site returned error ${err.match(/(\d{3}) (Client|Server)/)[1]}`
    : err.length > 90 ? err.slice(0, 90) + "…" : err;
  return rest.length ? `${who}: ${why}` : why;
}

function runItem(r) {
  const li = document.createElement("li");
  li.className = `run st-${r.status}`;
  let meta = "";
  if (r.status === "ok" || r.status === "partial") {
    const bits = [`<b>${r.new_count ?? 0} new</b>`, `${r.closed_count ?? 0} closed`];
    if (r.companies) bits.push(`${r.companies - (r.failed || []).length}/${r.companies} companies`);
    if (r.emailed !== null && r.emailed !== undefined) bits.push(r.emailed ? `emailed ${r.emailed}` : "nothing to email");
    if (duration(r)) bits.push(duration(r));
    meta = bits.join(" · ");
  } else if (r.status === "running") {
    meta = "In progress…";
  } else {
    meta = esc(r.message || "Failed");
  }
  const failedList = (r.failed || []).length ? `<details><summary>${r.failed.length} ${r.failed.length === 1 ? "company" : "companies"} failed to load</summary>
      <ul>${r.failed.map((f) => `<li title="${esc(f)}">${esc(friendly(f))}</li>`).join("")}</ul></details>` : "";
  li.innerHTML = `
    <div class="run-ic"><svg viewBox="0 0 24 24">${ICONS[r.status] || ICONS.failed}</svg></div>
    <div>
      <div class="run-top"><span class="run-when">${esc(dayClock(r.started))}</span>
        <span class="run-trig">${esc(TRIGGER[r.trigger] || r.trigger)}</span>
        <span class="run-state">${STATE_LABEL[r.status] || r.status}</span></div>
      <div class="run-meta">${meta}</div>${failedList}
    </div>`;
  return li;
}

function renderCrawls(d) {
  crawlLog = d.crawls || [];
  const latest = crawlLog[0];
  const lastReal = crawlLog.find((r) => r.status !== "missed");
  const btn = $("crawl-status"), dot = $("cs-dot"), text = $("cs-text");
  const st = d.running || scanning ? "running" : latest ? latest.status : "";
  btn.className = "crawl-status" + (st ? ` st-${st}` : "");
  dot.className = "cs-dot" + (st ? ` st-${st}` : "");
  if (st === "running") text.textContent = "Crawling…";
  else if (!latest) text.textContent = `Next crawl ${clock(d.next_run)}`;
  else if (st === "failed") text.textContent = `Crawl failed ${ago(latest.started)} · retry`;
  else if (st === "missed") text.textContent = `Missed ${clock(latest.started)} crawl · retry`;
  else if (st === "partial") text.textContent = `Crawled ${ago(latest.started)} · ${(latest.failed || []).length} failed`;
  else text.textContent = `Crawled ${ago(latest.started)} · next ${clock(d.next_run)}`;

  $("pop-sub").textContent = `Runs daily at 9:00 AM and 9:00 PM · next ${dayClock(d.next_run)}`;
  const alert = $("pop-alert");
  if (latest && (latest.status === "failed" || latest.status === "missed") && st !== "running") {
    alert.hidden = false;
    alert.innerHTML = `<b>${latest.status === "missed" ? "Missed crawl" : "Crawl failed"} · ${esc(dayClock(latest.started))}</b>
      ${esc(friendly(latest.message || ""))}. Crawl now to catch up — new roles from the last 24 hours will be emailed.`;
  } else alert.hidden = true;

  const ul = $("runs");
  ul.textContent = "";
  if (!crawlLog.length) ul.innerHTML = `<li class="muted">No crawls logged yet. The first scheduled crawl is at ${esc(clock(d.next_run))}.</li>`;
  for (const r of crawlLog) ul.appendChild(runItem(r));
  if (lastReal && data.schedule) data.schedule.last_status = lastReal.status;
}

async function loadCrawls() {
  try { renderCrawls(await fetch("/api/crawls").then((r) => r.json())); } catch { /* keep last view */ }
}

function togglePop(open) {
  const pop = $("crawl-pop");
  const show = open ?? pop.hidden;
  pop.hidden = !show;
  $("crawl-status").setAttribute("aria-expanded", String(show));
  if (show) loadCrawls();
}

// --- crawl (SSE) ------------------------------------------------------------------------------------
let scanning = false;

function startScan() {
  if (scanning) return;
  scanning = true;
  const email = $("crawl-email").checked;
  const buttons = [$("scan"), $("crawl-retry")];
  for (const b of buttons) { b.disabled = true; b.classList.add("busy"); b.querySelector("span").textContent = "Crawling…"; }
  $("progress").hidden = false;
  const fill = $("progress-fill"), text = $("progress-text");
  fill.style.width = "2%";
  text.textContent = "Starting crawl…";
  loadCrawls();
  const es = new EventSource(`/api/scan?limit=3000&email=${email ? "true" : "false"}`);

  const finish = (msg) => {
    es.close();
    scanning = false;
    for (const b of buttons) { b.disabled = false; b.classList.remove("busy"); b.querySelector("span").textContent = "Crawl now"; }
    fill.style.width = "100%";
    text.textContent = msg;
    setTimeout(() => { $("progress").hidden = true; }, 3000);
    loadState(); loadCrawls();
  };

  es.onmessage = (ev) => {
    const d = JSON.parse(ev.data);
    if (d.type === "fetch") {
      fill.style.width = `${Math.round((d.done / d.of) * 92)}%`;
      text.textContent = `${d.done}/${d.of} companies · ${d.company}${d.error ? " (failed)" : ` · ${d.count} open`}`;
    } else if (d.type === "fetched") {
      fill.style.width = "96%";
      text.textContent = email ? `${d.new} new · sending email…` : `${d.new} new · ${d.closed} closed`;
    } else if (d.type === "error") {
      finish(d.message);
      toast(`Crawl failed: ${d.message}`);
    } else if (d.type === "done") {
      const mail = d.emailed === null || d.emailed === undefined ? "" : d.emailed ? ` · emailed ${d.emailed}` : " · nothing new to email";
      const msg = d.status === "failed" ? "Crawl failed — every company failed to load"
        : d.status === "partial" ? `Done in ${d.elapsed}s · ${d.failed} companies failed${mail}`
        : `Done in ${d.elapsed}s${mail}`;
      finish(msg);
      toast(d.status === "failed" ? "Crawl failed — try again" : "Crawl complete");
    }
  };
  es.onerror = () => { finish("Connection lost"); toast("Crawl connection lost — check the history"); };
}

// --- state ------------------------------------------------------------------------------------------------
function update(resetPage = true) {
  if (resetPage) shown = PAGE;
  renderChips("f-family", "family", "family", F.families, [...Object.keys(data.roles), "Other"]);
  renderChips("f-mode", "mode", "mode", F.modes, ["On-site", "Hybrid", "Remote"]);
  renderCities();
  renderCompanies();
  renderActive();
  renderBoard();
}

async function loadState() {
  try {
    data = await fetch("/api/state").then((r) => r.json());
  } catch {
    $("list").innerHTML = `<div class="empty"><h3>Can't reach the server</h3><div>Is <code>./run-web.sh</code> running?</div></div>`;
    return;
  }
  renderHero(); renderPrefs(); renderTops(); renderSchedule();
  update(false);
  if (data.scanning && !scanning) toast("A crawl is already running");
}

let debounce = null;
async function runSearch() {
  const q = $("q").value.trim();
  if (!q) { searchIds = null; update(); return; }
  try {
    const d = await fetch(`/api/search?q=${encodeURIComponent(q)}`).then((r) => r.json());
    searchIds = d.ids === null ? null : new Set(d.ids);
  } catch { searchIds = null; }
  update();
}

// --- wiring -----------------------------------------------------------------------------------------------
function applyTheme(t) {
  if (t) document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
}
applyTheme(store.get("jc-theme"));
$("theme").onclick = () => {
  const cur = document.documentElement.dataset.theme
    || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark";
  applyTheme(next); store.set("jc-theme", next);
};

$("q").addEventListener("input", () => { clearTimeout(debounce); debounce = setTimeout(runSearch, 220); });
$("q").addEventListener("keydown", (e) => { if (e.key === "Escape") { $("q").value = ""; runSearch(); } });
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== $("q")) { e.preventDefault(); $("q").focus(); }
  if (e.key === "Escape") { closeDrawer(); togglePop(false); }
});
for (const b of $("f-posted").children) {
  b.onclick = () => { F.posted = Number(b.dataset.v); syncSegment(); update(); };
}
$("f-company").onchange = (e) => { F.company = e.target.value; update(); };
$("sort").onchange = (e) => { F.sort = e.target.value; store.set("jc-sort", F.sort); update(); };
$("reset").onclick = () => {
  F.posted = 0; F.families.clear(); F.modes.clear(); F.cities.clear(); F.company = "";
  $("q").value = ""; searchIds = null; syncSegment(); update();
};
$("more").onclick = () => { shown += PAGE; update(false); };
$("scan").onclick = startScan;
$("open-settings").onclick = openSettings;
$("manage-settings").onclick = openSettings;
$("crawl-retry").onclick = startScan;
$("crawl-status").onclick = (e) => { e.stopPropagation(); togglePop(); };
$("pop-close").onclick = () => togglePop(false);
$("crawl-pop").onclick = (e) => e.stopPropagation();
document.addEventListener("click", () => { if (!$("crawl-pop").hidden) togglePop(false); });
$("crawl-email").checked = store.get("jc-email") !== "0";
$("crawl-email").onchange = (e) => store.set("jc-email", e.target.checked ? "1" : "0");
setInterval(loadCrawls, 60000);
$("scrim").onclick = closeDrawer;
$("drawer-close").onclick = closeDrawer;
$("open-filters").onclick = () => { $("filters").classList.add("open"); $("scrim").hidden = false; };

F.sort = ["new", "company"].includes(store.get("jc-sort")) ? store.get("jc-sort") : "new";
$("sort").value = F.sort;
$("list").innerHTML = '<div class="skeleton"></div>'.repeat(5);
loadState().then(loadProfile);
loadCrawls();
