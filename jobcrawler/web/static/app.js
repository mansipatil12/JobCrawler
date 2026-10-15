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
  posted: 0, families: new Set(), modes: new Set(), cities: new Set(), vias: new Set(),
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
  if (skip !== "via" && F.vias.size && !F.vias.has(j.via)) return false;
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
  for (const s of [F.families, F.modes, F.cities, F.vias]) for (const v of s) pill(v, () => s.delete(v));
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
      ${j.source === "linkedin" ? '<span class="tag li">LinkedIn</span>' : ""}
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
        ${j.source === "linkedin" ? "Open on LinkedIn" : `Apply on ${esc(j.company)}`}
        <svg viewBox="0 0 24 24"><path d="M7 17 17 7M8 7h9v9"/></svg></a>
      <button class="btn-ghost" id="copy">Copy link</button>
      <button class="btn-ghost" id="find-emails">Find recruiter emails</button>
    </div>
    <div class="d-section"><h4>About the role</h4><div class="d-desc clamp" id="d-desc"><div class="skeleton"></div></div>
      <button class="link" id="d-more" hidden>Read full description</button></div>`);
  $("copy").onclick = async () => {
    try { await navigator.clipboard.writeText(j.url); toast("Link copied"); } catch { toast("Couldn't copy"); }
  };
  $("find-emails").onclick = () => findForJob(j);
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

// --- views: Jobs | Outreach --------------------------------------------------------------------------
function setView(v) {
  document.body.classList.toggle("view-outreach", v === "outreach");
  $("outreach-view").hidden = v !== "outreach";
  for (const t of document.querySelectorAll(".tab")) {
    t.classList.toggle("on", t.dataset.view === v);
    t.setAttribute("aria-selected", String(t.dataset.view === v));
  }
  store.set("jc-view", v);
  if (location.hash !== `#${v}`) history.replaceState(null, "", v === "jobs" ? location.pathname : "#outreach");
  if (v === "outreach") loadOutreach();
}

// --- outreach --------------------------------------------------------------------------------------------
const O = { st: null, rows: [], invalid: [], tpl: null, sending: null, poll: null, armed: false };
const FALLBACK = { name: "there", first_name: "there", company: "your company", role: "a suitable role" };

function effRow(r) {
  return { ...r, company: r.company || $("o-def-company").value.trim(), role: r.role || $("o-def-role").value.trim() };
}

// Mirrors outreach.render on the server: the resume sentence follows the
// "Attach my resume" checkbox, including sentences typed by hand.
const RESUME_ATTACHED = "I've attached my resume.";
const RESUME_OFFER = "I'd be happy to share my resume.";
const ATTACHED_PHRASES = [
  [/my resume is attached[;,]\s*happy to share anything else that would help\.?/gi, "I'd be happy to share my resume, or anything else that would help."],
  [/I(?:'|\u2019)ve attached my (?:resume|cv)(?: here| for your reference)?\.?/gi, RESUME_OFFER],
  [/(?:please find )?my (?:resume|cv) (?:is )?attached\.?/gi, RESUME_OFFER],
  [/(?:please find )?attached (?:is )?my (?:resume|cv)\.?/gi, RESUME_OFFER],
];

function renderText(text, r) {
  const name = (r.name || "").trim();
  const attached = $("o-attach").checked && !!O.st?.resume;
  const v = {
    name: name || FALLBACK.name, first_name: name ? name.split(/\s+/)[0] : FALLBACK.first_name,
    company: (r.company || "").trim() || FALLBACK.company, role: (r.role || "").trim() || FALLBACK.role,
    my_name: O.st?.me || "", my_email: O.st?.sender || "",
    resume_line: attached ? RESUME_ATTACHED : RESUME_OFFER,
  };
  if (!(r.role || "").trim()) text = text.replace(/\b(?:the|a|an) (\{role\})/gi, "$1");
  if (!attached) for (const [re, repl] of ATTACHED_PHRASES) text = text.replace(re, repl);
  return text.replace(/\{(\w+)\}/g, (m, k) => (k in v ? v[k] : m));
}

async function loadOutreach() {
  try { O.st = await api("GET", "/api/outreach"); } catch (e) { toast(e.message); return; }
  $("o-sender").textContent = O.st.sender || "your Gmail";
  $("o-today").textContent = O.st.sent_today;
  const capped = O.st.daily_limit > 0;
  $("o-limit").textContent = O.st.daily_limit;
  $("o-limit").parentElement.hidden = !capped;
  $("o-quota-fill").parentElement.hidden = !capped;
  if (capped) $("o-quota-fill").style.width = `${Math.min(100, (O.st.sent_today / O.st.daily_limit) * 100)}%`;
  if (!O.tpl || !O.st.templates.some((t) => t.id === O.tpl.id)) {
    if (!O.tpl || O.tpl.id) selectTemplate(O.st.templates[0]);
  }
  renderTemplateSelect();
  $("t-ph").innerHTML = O.st.placeholders.map((p) => `<button class="ph" data-ph="{${p}}">{${p}}</button>`).join(" ");
  for (const b of $("t-ph").children) b.onclick = () => insertPlaceholder(b.dataset.ph);
  $("o-attach").disabled = !O.st.resume;
  if (!O.st.resume) $("o-attach").checked = false;
  renderLog();
  renderPreview();
  loadSources();
  if (O.st.running && !O.poll) watchBatch(O.st.running);
}

function renderTemplateSelect() {
  const sel = $("t-select");
  sel.innerHTML = O.st.templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")
    + (O.tpl && !O.tpl.id ? `<option value="" selected>${esc(O.tpl.name || "New template")} (unsaved)</option>` : "");
  if (O.tpl?.id) sel.value = O.tpl.id;
}

function selectTemplate(t) {
  O.tpl = { ...t };
  $("t-name").value = t.name; $("t-subject").value = t.subject; $("t-body").value = t.body;
  markDirty();
  renderPreview();
}

function editorTemplate() {
  return { id: O.tpl?.id ?? null, name: $("t-name").value, subject: $("t-subject").value, body: $("t-body").value };
}

function markDirty() {
  const e = editorTemplate(), saved = O.st?.templates.find((t) => t.id === e.id);
  $("t-dirty").hidden = !!saved && saved.name === e.name && saved.subject === e.subject && saved.body === e.body;
}

let lastField = null;
function insertPlaceholder(ph) {
  const el = lastField || $("t-body");
  const [a, b] = [el.selectionStart ?? el.value.length, el.selectionEnd ?? el.value.length];
  el.value = el.value.slice(0, a) + ph + el.value.slice(b);
  el.focus(); el.selectionStart = el.selectionEnd = a + ph.length;
  markDirty(); renderPreview();
}

let parseTimer = null;
async function parsePaste() {
  const text = $("o-paste").value;
  if (!text.trim()) { O.rows = []; O.invalid = []; renderRecipients(); return; }
  try {
    const d = await api("POST", "/api/outreach/parse", { text });
    // Keep any edits made in the table for addresses still present.
    const prev = new Map(O.rows.map((r) => [r.email, r]));
    O.rows = d.rows.map((r) => prev.get(r.email) ? { ...r, ...pick(prev.get(r.email)) } : r);
    O.invalid = d.invalid;
  } catch (e) { toast(e.message); }
  renderRecipients();
}
const pick = (r) => ({ name: r.name, company: r.company, role: r.role });

function sendable() {
  const inc = $("o-recent").checked;
  return O.rows.filter((r) => inc || !r.recent).map(effRow);
}

function renderRecipients() {
  const recent = O.rows.filter((r) => r.recent).length;
  const n = sendable().length;
  $("o-count-chip").textContent = `${O.rows.length} valid`;
  const chips = [];
  if (O.rows.length) chips.push(`<span class="tag mode-Remote">${O.rows.length} recruiters</span>`);
  if (recent) chips.push(`<span class="tag mode-Hybrid">${recent} emailed in the last 14 days${$("o-recent").checked ? "" : " — skipped"}</span>`);
  if (O.invalid.length) chips.push(`<span class="tag" style="background:var(--danger-soft);color:var(--danger)" title="${esc(O.invalid.join("\n"))}">${O.invalid.length} ${O.invalid.length === 1 ? "line" : "lines"} without an email — ignored</span>`);
  $("o-summary").innerHTML = chips.join("");
  const t = $("o-table");
  t.innerHTML = O.rows.length ? `<thead><tr><th>Email</th><th>Name</th><th>Company</th><th>Role</th><th></th></tr></thead><tbody></tbody>` : "";
  const tb = t.querySelector("tbody");
  O.rows.forEach((r, i) => {
    const tr = document.createElement("tr");
    if (r.recent) tr.className = "recent" + ($("o-recent").checked ? "" : " skip");
    tr.innerHTML = `<td class="em" title="${esc(r.email)}">${esc(r.email)}</td>
      <td><input data-k="name" value="${esc(r.name)}" placeholder="—"></td>
      <td><input data-k="company" value="${esc(r.company)}" placeholder="${esc($("o-def-company").value || "—")}"></td>
      <td><input data-k="role" value="${esc(r.role)}" placeholder="${esc($("o-def-role").value || "—")}"></td>
      <td><button class="x-btn" title="Remove">${X_ICON}</button></td>`;
    for (const inp of tr.querySelectorAll("input")) inp.oninput = () => { O.rows[i][inp.dataset.k] = inp.value; renderPreview(); };
    tr.querySelector("button").onclick = () => {
      const email = O.rows[i].email;
      O.rows.splice(i, 1);
      $("o-paste").value = $("o-paste").value.split("\n").filter((l) => !l.toLowerCase().includes(email)).join("\n");
      renderRecipients();
    };
    tb.appendChild(tr);
  });
  const who = $("p-who"), keep = who.value;
  who.innerHTML = O.rows.length ? O.rows.map((r) => `<option value="${esc(r.email)}">${esc(r.name || r.email)}</option>`).join("")
    : `<option value="">Sample recruiter</option>`;
  if (O.rows.some((r) => r.email === keep)) who.value = keep;
  updateSendBar();
  renderPreview();
}

function renderPreview() {
  if (!O.st) return;
  const base = O.rows.find((r) => r.email === $("p-who").value) || O.rows[0]
    || { email: "recruiter@company.com", name: "Priya Sharma", company: "", role: "" };
  const r = effRow(base), t = editorTemplate();
  $("p-to").textContent = r.name ? `${r.name} <${r.email}>` : r.email;
  $("p-subject").textContent = renderText(t.subject, r) || "—";
  // Highlight leftover [bracketed notes] from a starter template so they get edited.
  $("p-body").innerHTML = esc(renderText(t.body, r)).replace(/\[[^\]\n]{3,}\]/g, (m) => `<mark>${m}</mark>`);
  $("p-att").innerHTML = $("o-attach").checked && O.st.resume
    ? `<span class="att"><svg viewBox="0 0 24 24" style="width:14px;height:14px"><path d="m21 12-8.5 8.5a5 5 0 0 1-7-7L14 5a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L15 8"/></svg>${esc(O.st.resume_name)}</span>` : "";
}

function updateSendBar() {
  const n = sendable().length, capped = !O.st || O.st.daily_limit > 0;
  const left = !O.st ? 0 : capped ? O.st.daily_limit - O.st.sent_today : Infinity;
  const btn = $("o-send");
  disarm();
  if (O.sending) return;
  btn.disabled = !n || n > left;
  const secs = Math.round(n * (O.st?.delay_seconds ?? 4));
  $("send-info").innerHTML = !n ? "Add recruiters to send."
    : n > left ? `<b>${n}</b> emails, but only <b>${Math.max(left, 0)}</b> left today.`
    : `<b>${n}</b> ${n === 1 ? "email" : "emails"} · about ${secs < 60 ? `${secs}s` : `${Math.ceil(secs / 60)} min`} ${capped ? ` · ${left - n} left today after` : ""}`;
  btn.querySelector("span").textContent = n ? `Send ${n}` : "Send";
}

function disarm() {
  O.armed = false;
  $("o-send").classList.remove("confirm");
}

async function sendClick() {
  const t = editorTemplate(), list = sendable();
  $("o-err").textContent = "";
  if (/\[[^\]\n]{3,}\]/.test(t.body + t.subject)) {
    $("o-err").textContent = "The template still has [bracketed] notes — replace them with your own words first.";
    return;
  }
  if (!t.subject.trim() || !t.body.trim()) { $("o-err").textContent = "Subject and body can't be empty."; return; }
  if (!O.armed) {
    O.armed = true;
    const btn = $("o-send");
    btn.classList.add("confirm");
    btn.querySelector("span").textContent = `Confirm: email ${list.length}`;
    setTimeout(() => { if (O.armed) updateSendBar(); }, 5000);
    return;
  }
  disarm();
  try {
    const d = await api("POST", "/api/outreach/send", {
      template: { ...t, name: t.name || "Untitled" }, recipients: list,
      attach_resume: $("o-attach").checked, allow_recent: $("o-recent").checked,
    });
    toast(`Sending ${d.total} ${d.total === 1 ? "email" : "emails"}…`);
    clearRecipients();
    watchBatch(d.id);
  } catch (e) { $("o-err").textContent = e.message; }
}

// After a send starts, empty the list so the next batch can be pasted while
// this one goes out. The template stays as it is.
function clearRecipients() {
  $("o-paste").value = "";
  $("o-def-company").value = "";
  $("o-def-role").value = "";
  $("o-recent").checked = false;
  O.rows = []; O.invalid = [];
  renderRecipients();
}

function watchBatch(id) {
  O.sending = id;
  $("o-send").disabled = true;
  $("o-send").querySelector("span").textContent = "Sending…";
  $("o-progress").hidden = false;
  const tick = async () => {
    let b;
    try { b = await api("GET", `/api/outreach/batch/${id}`); } catch { clearInterval(O.poll); O.poll = null; O.sending = null; return; }
    const done = b.sent + b.failed;
    $("o-prog-fill").style.width = `${b.total ? (done / b.total) * 100 : 100}%`;
    $("o-prog-text").textContent = b.state === "running"
      ? `Sent ${b.sent}/${b.total}${b.failed ? ` · ${b.failed} failed` : ""}${b.current ? ` · now ${b.current}` : ""}`
      : `${b.state === "cancelled" ? "Stopped" : "Done"} · ${b.sent} sent${b.failed ? ` · ${b.failed} failed` : ""}${b.skipped ? ` · ${b.skipped} skipped` : ""}`;
    if (b.state !== "running") {
      clearInterval(O.poll); O.poll = null; O.sending = null;
      if (b.fatal) $("o-err").textContent = b.fatal;
      toast(b.failed ? `${b.sent} sent, ${b.failed} failed — see the log` : `${b.sent} ${b.sent === 1 ? "email" : "emails"} sent`);
      setTimeout(() => { $("o-progress").hidden = true; }, 6000);
      await loadOutreach();
      renderRecipients();
    }
  };
  tick();
  O.poll = setInterval(tick, 1000);
}

function renderLog() {
  const ul = $("o-log");
  const h = O.st.history;
  $("o-log-count").textContent = h.length ? `${h.filter((x) => x.status === "sent").length} sent` : "";
  if (!h.length) { ul.innerHTML = `<li class="muted" style="display:block">Nothing sent yet.</li>`; return; }
  ul.innerHTML = h.map((x) => `
    <li title="${esc(x.error || "")}">
      <span class="to">${esc(x.name ? `${x.name} · ${x.email}` : x.email)}</span>
      <span class="stat-chip ${esc(x.status)}">${esc(x.status)}</span>
      <span class="meta">${esc(x.error && x.status !== "sent" ? x.error : x.subject || "")}</span>
      <span class="when">${esc(dayClock(x.at))}</span>
    </li>`).join("");
}

async function saveTemplate() {
  const btn = $("t-save");
  $("t-err").textContent = "";
  btn.disabled = true;
  try {
    const saved = await api("POST", "/api/outreach/templates", editorTemplate());
    O.tpl = saved;
    await loadOutreach();
    selectTemplate(saved);
    renderTemplateSelect();
    toast("Template saved");
  } catch (e) { $("t-err").textContent = e.message; }
  btn.disabled = false;
}

// --- crawl history ------------------------------------------------------------------------------
// --- contact finder ---------------------------------------------------------------------------------------
const FC = { poll: null, results: [], picked: new Set(), seen: new Set() };
const KIND = { recruiting: "careers inbox", person: "person", general: "general inbox", other: "not for hiring" };
const CONF = {
  found: "Published on the page linked — real address",
  pattern: "Built from the company's address format, seen on several real addresses",
  guessed: "A guess from the name — may bounce",
};

async function loadSources() {
  try {
    const s = await api("GET", "/api/contacts/sources");
    $("f-sources").textContent = ["website", s.search && "search", s.hunter && "hunter"].filter(Boolean).join(" + ");
  } catch { /* the hint is cosmetic */ }
}

async function findClick() {
  const text = $("f-input").value.trim();
  if (!text || FC.poll) return;
  let job;
  try { job = await api("POST", "/api/contacts/find", { text, refresh: $("f-refresh").checked }); }
  catch (e) { toast(e.message); return; }
  FC.results = []; FC.picked.clear(); FC.seen.clear();
  $("f-go").disabled = true; $("f-progress").hidden = false;
  renderFound();
  const tick = async () => {
    let j;
    try { j = await api("GET", `/api/contacts/find/${job.id}`); } catch { j = { state: "done", results: FC.results }; }
    FC.results = j.results;
    $("f-prog-fill").style.width = `${(j.done / j.total) * 100}%`;
    $("f-prog-text").textContent = j.state === "done" ? "" : `Searching ${j.current || "…"} (${j.done + 1} of ${j.total})`;
    renderFound();
    if (j.state === "done") {
      clearInterval(FC.poll); FC.poll = null;
      $("f-go").disabled = false; $("f-progress").hidden = true;
    }
  };
  FC.poll = setInterval(tick, 1000);
  tick();
}

function renderFound() {
  const box = $("f-results");
  box.innerHTML = "";
  for (const res of FC.results) {
    const sec = document.createElement("div");
    sec.className = "f-co";
    sec.innerHTML = `<div class="f-co-head">${esc(res.company)}
        ${res.domain ? `<span class="dom">${esc(res.domain)}${res.pattern ? ` · ${esc(res.pattern)}` : ""}${res.cached ? " · saved results" : ""}</span>` : ""}</div>
      ${(res.notes || []).map((n) => `<div class="f-note">${esc(n)}</div>`).join("")}
      ${res.contacts.length ? "" : res.domain ? `<div class="f-note">No addresses found.</div>` : ""}`;
    for (const c of res.contacts) {
      if (!FC.seen.has(c.email)) {          // tick the trustworthy ones the first time they appear
        FC.seen.add(c.email);
        if (c.confidence !== "guessed" && c.kind !== "other") FC.picked.add(c.email);
      }
      const row = document.createElement("label");
      row.className = "f-row" + (c.kind === "other" || c.confidence === "guessed" ? " dim" : "");
      const who = [c.name, c.title, c.note].filter(Boolean).join(" · ");
      row.innerHTML = `<input type="checkbox" ${FC.picked.has(c.email) ? "checked" : ""}>
        <div style="min-width:0"><div class="em" title="${esc(c.email)}">${esc(c.email)}</div>
          <div class="who">${esc(who || KIND[c.kind] || "")}${c.source_url ? ` · <a href="${esc(c.source_url)}" target="_blank" rel="noopener">source</a>` : ""}</div></div>
        <div class="f-tags"><span class="tag">${esc(KIND[c.kind] || c.kind)}</span>
          <span class="tag c-${esc(c.confidence)}" title="${esc(CONF[c.confidence] || "")}">${esc(c.confidence)}</span></div>`;
      row.querySelector("input").onchange = (e) => {
        if (e.target.checked) FC.picked.add(c.email); else FC.picked.delete(c.email);
        row.classList.toggle("dim", !e.target.checked && (c.kind === "other" || c.confidence === "guessed"));
        updateAddBar();
      };
      sec.appendChild(row);
    }
    box.appendChild(sec);
  }
  updateAddBar();
}

function updateAddBar() {
  const n = FC.picked.size;
  $("f-add-bar").hidden = !FC.results.some((r) => r.contacts.length);
  $("f-add-info").textContent = `${n} selected`;
  $("f-add").disabled = !n;
}

function addFound() {
  const have = new Set(O.rows.map((r) => r.email));
  const lines = [];
  for (const res of FC.results) for (const c of res.contacts) {
    if (FC.picked.has(c.email) && !have.has(c.email)) {
      lines.push([c.email, (c.name || "").replace(/,/g, " "), res.company.replace(/,/g, " ")].join(", "));
      have.add(c.email);
    }
  }
  if (!lines.length) { toast("Already in the recruiter list"); return; }
  const cur = $("o-paste").value.replace(/\s+$/, "");
  $("o-paste").value = (cur ? cur + "\n" : "") + lines.join("\n");
  parsePaste();
  toast(`Added ${lines.length} ${lines.length === 1 ? "address" : "addresses"}`);
}

function findForJob(j) {
  closeDrawer();
  setView("outreach");
  $("f-input").value = j.company;
  if (!$("o-def-role").value.trim()) $("o-def-role").value = j.title;
  $("find-card").scrollIntoView({ behavior: "smooth", block: "start" });
  findClick();
}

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
  renderChips("f-via", "via", "via", F.vias, ["Company site", "LinkedIn"]);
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
  F.posted = 0; F.families.clear(); F.modes.clear(); F.cities.clear(); F.vias.clear(); F.company = "";
  $("q").value = ""; searchIds = null; syncSegment(); update();
};
$("more").onclick = () => { shown += PAGE; update(false); };
$("scan").onclick = startScan;
for (const t of document.querySelectorAll(".tab")) t.onclick = () => setView(t.dataset.view);
$("o-paste").addEventListener("input", () => { clearTimeout(parseTimer); parseTimer = setTimeout(parsePaste, 350); });
for (const id of ["o-def-company", "o-def-role"]) $(id).addEventListener("input", () => { renderRecipients(); });
$("o-recent").onchange = renderRecipients;
$("o-attach").onchange = renderPreview;
$("p-who").onchange = renderPreview;
for (const id of ["t-name", "t-subject", "t-body"]) {
  $(id).addEventListener("input", () => { markDirty(); renderPreview(); disarm(); });
  $(id).addEventListener("focus", () => { if (id !== "t-name") lastField = $(id); });
}
$("t-select").onchange = (e) => {
  if (!$("t-dirty").hidden && !confirm("Discard unsaved changes to this template?")) { renderTemplateSelect(); return; }
  const t = O.st.templates.find((x) => String(x.id) === e.target.value);
  if (t) selectTemplate(t);
  renderTemplateSelect();
};
$("t-new").onclick = () => {
  if (!$("t-dirty").hidden && !confirm("Discard unsaved changes to this template?")) return;
  selectTemplate({ id: null, name: "New template", subject: "", body: "Hi {first_name},\n\n\n\nBest,\n{my_name}" });
  renderTemplateSelect(); $("t-dirty").hidden = false; $("t-subject").focus();
};
armDelete($("t-del"), async () => {
  if (!O.tpl?.id) { O.tpl = null; await loadOutreach(); return; }
  try { await api("DELETE", `/api/outreach/templates/${O.tpl.id}`); O.tpl = null; await loadOutreach(); toast("Template deleted"); }
  catch (e) { $("t-err").textContent = e.message; }
  $("t-del").classList.remove("confirm"); $("t-del").innerHTML = '<svg viewBox="0 0 24 24"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/></svg>';
});
$("t-save").onclick = saveTemplate;
$("o-send").onclick = sendClick;
$("f-go").onclick = findClick;
$("f-add").onclick = addFound;
$("f-input").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) findClick(); });
$("o-cancel").onclick = () => { if (O.sending) api("POST", `/api/outreach/batch/${O.sending}/cancel`).catch(() => {}); };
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
setView(location.hash === "#outreach" ? "outreach" : (store.get("jc-view") === "outreach" ? "outreach" : "jobs"));
