"use strict";
/* The session token lives only in this closure: no cookie, no localStorage (works in an opaque-origin iframe). */
const BASE = window.API_BASE.startsWith("__") ? "." : window.API_BASE;
const app = document.getElementById("app"), dlg = document.getElementById("dlg");
const UI = { screen: "loading", lang: "en", theme: matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark", error: "", busy: false, menu: false };
let token = null, user = null, lockReason = "", adm = null;
const freshAdm = () => ({ tab: "dashboard", overview: null, users: null, audit: null, cases: null, models: null, confirm: null, notice: "", exported: null, q: "", error: "" });

/* ---------- helpers ---------- */
const L = (k, n) => { const s = ((n === 1 && S[k + "1"]) || S[k] || [k, k])[UI.lang === "ta" ? 1 : 0]; return n === undefined ? s : s.replace("{n}", n); };
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => "&#" + c.charCodeAt(0) + ";");
/* Icons: features/settings/src/pages/route.rs Page::icon (dashboard = General, model = Models); the rest are crates/lagoon-icons/src/lib.rs */
const P = {
  dashboard: '<path d="M4 4h16v16H4z M4 10h16M10 10v10M7 7h1" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
  model: '<path d="M12 2 22 7 12 12 2 7Z M2 12l10 5 10-5M2 17l10 5 10-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>',
  users: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h.01"/> <path d="M3 18h.01"/> <path d="M3 6h.01"/> <path d="M8 12h13"/> <path d="M8 18h13"/> <path d="M8 6h13"/></g>',
  audit: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/> <path d="M14 2v4a2 2 0 0 0 2 2h4"/> <path d="M10 9H8"/> <path d="M16 13H8"/> <path d="M16 17H8"/></g>',
  exp: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/></g>',
  lock: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2" ry="2"/> <path d="M7 11V7a5 5 0 0 1 10 0v4"/></g>',
  eye: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/> <circle cx="12" cy="12" r="3"/></g>',
  eyeOff: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/> <path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/> <path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/> <path d="m2 2 20 20"/></g>',
  theme: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="13.5" cy="6.5" r=".5" fill="currentColor"/> <circle cx="17.5" cy="10.5" r=".5" fill="currentColor"/> <circle cx="8.5" cy="7.5" r=".5" fill="currentColor"/> <circle cx="6.5" cy="12.5" r=".5" fill="currentColor"/> <path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z"/></g>',
  plus: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/> <path d="M12 5v14"/></g>',
  check: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></g>',
  warn: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/> <path d="M12 9v4"/> <path d="M12 17h.01"/></g>',
  close: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/> <path d="m6 6 12 12"/></g>',
  chev: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></g>',
  down: '<g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/> <polyline points="7 10 12 15 17 10"/> <line x1="12" x2="12" y1="15" y2="3"/></g>',
};
const I = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${P[n]}</svg>`;
/* crates/opencode-ui/src/widgets.rs arcnave_wordmark + motion.rs: create-done.png plays once; still.png under reduced motion */
const wordmark = () => `<div class="wordmark" role="img" aria-label="ArcNave"><picture class="wm-mark"><source srcset="still.png" media="(prefers-reduced-motion: reduce)"><img src="create-done.png" width="40" height="32.5" alt=""></picture><span class="wm-name" aria-hidden="true">arcnave</span></div>`;
/* crates/opencode-ui/src/widgets.rs:107 OPENCODE_LOGO ("arcnave-mark") */
const smallMark = () => `<svg class="small-mark" viewBox="0 0 24 24" role="img" aria-label="ArcNave"><g fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><rect x="2.5" y="4" width="19" height="12" rx="2.5"/><path d="M9 9v2 M15 9v2 M2 20Q12 18 22 20"/></g><circle cx="12" cy="19" r="1.2" fill="currentColor"/></svg>`;
const fmtTime = t => new Date(t).toLocaleString(UI.lang === "ta" ? "ta-IN" : "en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const alertBox = (msg, ok) => msg ? `<p class="${ok ? "note" : "alert"}" role="${ok ? "status" : "alert"}">${esc(msg)}</p>` : "";
const errText = e => e.status === 409 ? L("errDup") : e.status === 0 ? L("errNet") : `${L("errGen")} ${e.message || ""}`;
const spinner = () => `<span class="spin" role="status" aria-label="${L("loading")}"></span>`;

/* ---------- API ---------- */
async function api(path, opts = {}) {
  const headers = {}, mine = token;
  if (token) headers["X-Session-Token"] = token;
  let body = opts.body;
  if (body) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  let res;
  try { res = await fetch(BASE + path, { method: opts.method || (body ? "POST" : "GET"), headers, body }); }
  catch { throw { status: 0 }; }
  const data = await res.json().catch(() => ({}));
  if (mine && mine !== token) throw { status: -1 };        /* answered after lock or sign out: drop it */
  if (!res.ok) {
    if (res.status === 401 && mine) { lock("idle", false); throw { status: -1 }; }
    throw { status: res.status, message: typeof data.detail === "string" ? data.detail : "" };
  }
  lastTouch = Date.now();
  return data;
}
function download(ticket) {
  const a = document.createElement("a");
  a.href = `${BASE}/api/download/${ticket}`; a.download = ""; a.rel = "noopener";
  document.body.append(a); a.click(); a.remove();
}

/* ---------- lock and inactivity (server enforces the same timeout) ---------- */
let lastInput = Date.now(), lastTouch = Date.now();
const limitMs = () => user.inactivity_timeout_min * 60000;
function lock(reason, tellServer = true) {
  if (!token) return;
  if (tellServer) fetch(BASE + "/api/auth/lock", { method: "POST", headers: { "X-Session-Token": token } }).catch(() => {});
  token = null; adm = null; lockReason = reason; closeDialog();       /* data is dropped, not just hidden */
  UI.screen = "lock"; UI.error = ""; UI.busy = false; UI.menu = false; render();
}
const checkIdle = () => { if (token && Date.now() - lastInput >= limitMs()) { lock("idle"); return true; } return false; };
setInterval(checkIdle, 1000);
document.addEventListener("visibilitychange", checkIdle);
for (const ev of ["pointerdown", "keydown", "wheel", "touchstart", "input"]) addEventListener(ev, () => {
  if (!token || checkIdle()) return;
  lastInput = Date.now();
  if (lastInput - lastTouch > Math.min(20000, limitMs() / 4)) { lastTouch = lastInput; api("/api/auth/touch", { method: "POST" }).catch(() => {}); }
}, { capture: true, passive: true });

/* ---------- controls ---------- */
const iconBtn = (act, icon, label, v) => `<button type="button" class="icon-btn" data-act="${act}"${v ? ` data-v="${v}"` : ""} aria-label="${label}" title="${label}">${I(icon)}</button>`;
const btn = (act, label, v, cls = "", icon) => `<button type="button" class="btn ${cls}" data-act="${act}"${v !== undefined ? ` data-v="${v}"` : ""}>${icon ? I(icon) : ""}<span>${label}</span></button>`;
const tools = () => `${iconBtn("theme", "theme", L(UI.theme === "dark" ? "toLight" : "toDark"))}<div class="langs" role="group" aria-label="${L("language")}"><button type="button" data-act="lang" data-v="en" aria-pressed="${UI.lang === "en"}" aria-label="English">EN</button><button type="button" data-act="lang" data-v="ta" lang="ta" aria-pressed="${UI.lang === "ta"}">தமிழ்</button></div>`;
const titlebar = () => `<header class="titlebar">${smallMark()}<span class="grow"></span>${tools()}${iconBtn("lock", "lock", L("lockNow"))}</header>`;
const field = (id, label, type = "text", value = "", extra = "") => `<div class="field"><label for="${id}">${label}</label><div class="input"><input id="${id}" name="${id}" type="${type}" value="${esc(value)}" autocomplete="off" ${extra}>${type === "password" ? iconBtn("peek", "eye", L("show"), id) : ""}</div></div>`;
const submit = (label, busyLabel) => `<button class="btn contrast big" ${UI.busy ? 'aria-disabled="true"' : ""}>${UI.busy ? `<span class="spin"></span><span>${L(busyLabel)}</span>` : `<span>${L(label)}</span>`}</button>`;

/* ---------- auth screens: apps/desktop/src/workspace/servers/connect_screen/view.rs ---------- */
const connect = (title, desc, body) => `<main class="connect"><div class="corner">${tools()}</div><div class="connect-col">${wordmark()}
  <header class="connect-head"><h1>${title}</h1>${desc ? `<p>${desc}</p>` : ""}</header>${body}</div></main>`;
const loadingScreen = () => `<main class="connect"><div class="connect-col center">${UI.error ? `${alertBox(UI.error)}${btn("retry", L("retry"))}` : spinner()}</div></main>`;
const setupScreen = () => connect(L("setupT"), "", `<form class="form" data-form="setup" novalidate>
  ${field("fn", L("fullName"))}${field("un", L("user"), "text", "", 'autocapitalize="none"')}${field("p1", L("pass"), "password")}${field("p2", L("pass2"), "password")}
  <p class="hint">${L("min8")}</p>${alertBox(UI.error && L(UI.error))}${submit("create", "creating")}</form>`);
const loginScreen = () => connect(L("signinT"), "", `<form class="form" data-form="login" novalidate>
  ${field("un", L("user"), "text", "", 'autocapitalize="none"')}${field("pw", L("pass"), "password")}
  ${alertBox(UI.error && L(UI.error))}${submit("signin", "signing")}<p class="hint mid">${L("forgot")}</p></form>`);
const lockScreen = () => connect(L("locked"), lockReason === "idle" ? L("lockedIdle", user.inactivity_timeout_min) : L("lockedMan"), `<form class="form" data-form="unlock" novalidate>
  <p class="who-line"><b>${esc(user.full_name)}</b><span>${esc(user.username)}</span></p>${field("pw", L("pass"), "password")}
  ${alertBox(UI.error && L(UI.error))}${submit("unlock", "unlocking")}${btn("signout", L("other"), undefined, "ghost big")}</form>`);
const ioScreen = () => `${titlebar()}<main class="panel"><div class="connect-col center io">${wordmark()}
  <h1>${esc(user.full_name)}</h1><p class="muted">${L("ioSoon")}</p>${btn("signout", L("signout"))}</div></main>`;

/* ---------- Administrator: features/settings/src/{shell.rs, rows.rs, pages/mod.rs, pages/sidebar_nav.rs} ---------- */
const TABS = ["dashboard", "users", "audit", "exp", "model"];
const header = (title, desc, actions = "") => `<header class="page-head"><div><h1>${title}</h1><p>${desc}</p></div>${actions ? `<div class="actions">${actions}</div>` : ""}</header>`;
const section = (title, rows, action = "", attrs = "") => `<section class="section" ${attrs}>${title ? `<div class="section-head"><h2>${title}</h2>${action}</div>` : ""}<div class="card">${rows}</div></section>`;
const row = (title, desc, control = "", cls = "") => `<div class="row ${cls}"><div class="copy"><div class="row-title">${title}</div>${desc ? `<div class="row-desc">${desc}</div>` : ""}</div>${control !== "" ? `<div class="control">${control}</div>` : ""}</div>`;
const value = (id, v) => `<span class="value" data-value="${id}">${v}</span>`;
const badge = t => `<span class="badge">${t}</span>`;

function dashboardPage() {
  const o = adm.overview;
  const head = header(L("dashboard"), L("dashboardD"));
  if (!o) return head + (adm.error ? "" : spinner());
  const go = (tab, label) => btn("tab", label, tab);
  const block = (tab, title, rows, label) => section(title, rows, go(tab, label), `data-block="${tab}"`);
  return head
    + block("users", L("ioAccounts"), row(L("active"), "", value("io_active", o.officers_active)) + row(L("disabled"), "", value("io_disabled", o.officers_disabled)), L("manage"))
    + block("audit", L("audit"), row(L("entries"), "", value("audit_entries", o.audit_entries)) + row(L("latestAt"), "", value("audit_latest", o.audit_latest ? fmtTime(o.audit_latest) : L("none"))), L("view"))
    + block("exp", L("exp"), row(L("made"), "", value("exports_made", o.exports_made)) + row(L("casesN"), "", value("cases", o.cases)), L("exportB"))
    + block("model", L("model"), row(L("current"), "", value("model", o.model ? `${esc(o.model.name)} ${esc(o.model.version)}` : L("none"))), L("update"));
}
function userRow(u) {
  const officer = u.role === "IO";
  const bits = [esc(u.username), officer ? "" : L("adminR"), esc(u.designation), esc(u.station), esc(u.district)].filter(Boolean).join(" · ");
  const controls = `${u.is_active ? "" : badge(L("disabled"))}${u.user_id === user.user_id ? badge(L("you")) : ""}${btn("pw", L("setPw"), u.user_id)}${officer ? btn("toggle", L(!u.is_active ? "enable" : adm.confirm === u.user_id ? "disableQ" : "disable"), u.user_id, u.is_active ? "danger" : "") : ""}`;
  return row(esc(u.full_name), bits, controls, "wrap-row").replace('class="row ', `data-user="${esc(u.username)}" class="row `);
}
function usersPage() {
  const head = header(L("users"), L("usersD"), btn("add", L("addUser"), undefined, "", "plus")) + alertBox(adm.notice, true);
  if (!adm.users) return head + (adm.error ? "" : spinner());
  const officers = adm.users.filter(u => u.role === "IO");
  return head + section(L("ioAccounts"), officers.length ? officers.map(userRow).join("") : row(L("noOfficers"), ""))
    + section(L("adminR"), adm.users.filter(u => u.role !== "IO").map(userRow).join(""));
}
const actionName = a => S["a_" + a] ? L("a_" + a) : a.replace(/_/g, " ");
/* The install folder is not part of the record the Administrator needs on screen; the export keeps full paths. */
const shortPath = s => String(s).replace(/(\/[^\s",:]+)*?\/(data\/|sample-evidence)/g, "$2");
function auditRows() {
  const q = adm.q.trim().toLowerCase();
  const list = adm.audit.filter(e => !q || `${e.username} ${e.action} ${actionName(e.action)}`.toLowerCase().includes(q));
  if (!list.length) return row(L("noEntries"), "");
  return list.map(e => {
    const d = e.details_json && Object.keys(e.details_json).length ? Object.entries(e.details_json).map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ") : "";
    const more = [e.case_id ? `${L("whichCase")} ${e.case_id}` : "", e.source_file_ref ? shortPath(e.source_file_ref) : "", d ? shortPath(d) : ""].filter(Boolean).map(esc).join(" · ");
    return row(esc(actionName(e.action)), `${esc(e.username)} · <time>${fmtTime(e.event_time)}</time>${more ? `<span class="more">${more}</span>` : ""}`).replace('class="row ', `data-action="${esc(e.action)}" class="row `);
  }).join("");
}
function auditPage() {
  const head = header(L("audit"), L("appendOnly"), btn("auditx", L("exportCsv"), "csv", "", "down") + btn("auditx", L("exportJson"), "json", "", "down"));
  if (!adm.audit) return head + (adm.error ? "" : spinner());
  return head + `<div class="input search"><input id="logq" type="search" placeholder="${L("findLog")}" aria-label="${L("findLog")}"></div>`
    + `<div class="card" id="logs">${auditRows()}</div>${adm.audit.length >= 500 ? `<p class="hint">${L("latest")}</p>` : ""}`;
}
const select = (id, label, options) => `<select class="select" id="${id}" aria-label="${label}">${options}</select>`;
function exportPage() {
  const head = header(L("exp"), L("expS"));
  if (!adm.cases) return head + (adm.error ? "" : spinner());
  if (!adm.cases.length) return head + section("", row(L("noCaseExp"), ""));
  const x = adm.exported;
  return head + `<form data-form="anon" class="stack">${section("", row(L("whichCase"), "", select("ec", L("whichCase"), adm.cases.map(c => `<option value="${c.case_id}">${esc(c.crime_number)} · ${esc(c.officer)}</option>`).join("")), "wrap-row")
      + row(L("format"), "", select("ef", L("format"), `<option value="json">JSON</option><option value="jsonl">JSONL</option>`))
      + row(`<label for="ich">${L("inclChat")}</label>`, "", `<input type="checkbox" role="switch" class="switch" id="ich">`))}
    <div class="form-end">${submit("runExp", "checking")}</div></form>`
    + (x ? `<div class="stack" data-exported>${alertBox(L("expDone"), true)}${section("", row(esc(x.file), `${L("rowsN", x.total_rows)}<span class="more mono">SHA-256 ${x.sha256}</span>`))}</div>` : "");
}
function modelPage() {
  const head = header(L("model"), L("modelD"));
  const m = adm.models;
  if (!m) return head + (adm.error ? "" : spinner());
  const cur = m.models.find(x => x.is_active);
  const detail = x => `${esc([x.quantization, fmtTime(x.registered_at)].filter(Boolean).join(" · "))}<span class="more mono">SHA-256 ${x.sha256}</span>`;
  const folder = shortPath(m.folder);
  const form = m.files.length ? `<form data-form="model" class="stack" novalidate>${section(L("register"),
      row(L("modelFile"), "", select("mf", L("modelFile"), m.files.map(f => `<option>${esc(f)}</option>`).join("")))
      + ["mn:modelName", "mv:modelVer", "mq:quant"].map(x => { const [id, k] = x.split(":"); return row(`<label for="${id}">${L(k)}</label>`, "", `<div class="input small"><input id="${id}" autocomplete="off" maxlength="${id === "mn" ? 80 : 40}"></div>`); }).join(""))}
      <p class="hint">${L("registerNote")}</p><div class="form-end">${submit("register", "checking")}</div></form>`
    : section(L("register"), row(L("putFile"), `<span class="mono">${esc(folder)}</span>`));
  return head + section(L("current"), cur ? row(`${esc(cur.model_name)} ${esc(cur.model_version)}`, detail(cur), badge(L("nowUsing"))) : row(L("none"), L("noModel")))
    + form + (m.models.length ? section(L("history"), m.models.map(x => row(`${esc(x.model_name)} ${esc(x.model_version)}`, detail(x))).join("")) : "");
}
const PAGES = { dashboard: dashboardPage, users: usersPage, audit: auditPage, exp: exportPage, model: modelPage };
const navItem = tab => `<button type="button" class="nav-item" data-act="tab" data-v="${tab}" ${adm.tab === tab ? 'aria-current="page"' : ""}>${I(tab)}<span>${L(tab)}</span></button>`;
function adminScreen() {
  const account = `<div class="account"><p class="group">${esc(user.full_name)}</p>${btn("signout", L("signout"), undefined, "nav-item plain")}</div>`;
  return `${titlebar()}<div class="panel settings">
    <div class="narrow-bar"><button type="button" class="menu-trigger" data-act="menu" aria-expanded="${UI.menu}" aria-controls="nav">${I(adm.tab)}<span>${L(adm.tab)}</span>${I("chev")}</button></div>
    <nav class="rail${UI.menu ? " open" : ""}" id="nav">${TABS.map(navItem).join("")}${account}</nav>
    <main class="screen"><div class="page" data-page="${adm.tab}">${alertBox(adm.error)}${PAGES[adm.tab]()}</div></main></div>`;
}

/* ---------- render (keeps typed values, focus and scroll) ---------- */
const SCREENS = { loading: loadingScreen, setup: setupScreen, login: loginScreen, lock: lockScreen, io: ioScreen, admin: adminScreen };
/* put a typed value back; a select only takes it if that option still exists */
function restore(e, v) { if (e.tagName !== "SELECT" || [...e.options].some(o => o.value === v)) e.value = v; }
const snapshot = root => ({ values: [...root.querySelectorAll("input[id],select[id]")].filter(e => e.type !== "checkbox").map(e => [e.id, e.value]),
  checks: [...root.querySelectorAll("input[type=checkbox][id]")].map(e => [e.id, e.checked]) });
let shown = "";
function render() {
  const key = UI.screen + (adm ? "/" + adm.tab : ""), same = shown === key;
  const keep = same ? snapshot(app) : { values: [], checks: [] };
  const a = document.activeElement;
  const focus = a && app.contains(a) ? (a.id ? "#" + CSS.escape(a.id) : a.dataset.act ? `[data-act="${a.dataset.act}"]${a.dataset.v ? `[data-v="${CSS.escape(a.dataset.v)}"]` : ""}` : null) : null;
  const scroll = app.querySelector(".screen,.connect")?.scrollTop || 0;
  document.documentElement.dataset.theme = UI.theme; document.documentElement.lang = UI.lang;
  app.classList.toggle("noanim", same);        /* entrance motion only when the screen changes */
  const mark = same && app.querySelector(".wordmark");   /* keep it, so the mark does not replay */
  app.innerHTML = SCREENS[UI.screen]();
  if (mark) app.querySelector(".wordmark")?.replaceWith(mark);
  shown = key;
  for (const [id, v] of keep.values) { const e = document.getElementById(id); if (e && app.contains(e)) restore(e, v); }
  for (const [id, v] of keep.checks) { const e = document.getElementById(id); if (e) e.checked = v; }
  const q = document.getElementById("logq"); if (q) q.value = adm.q;
  if (same) { const s = app.querySelector(".screen,.connect"); if (s) s.scrollTop = scroll; }
  if (focus && (same || focus.includes('"tab"'))) app.querySelector(focus)?.focus({ preventScroll: true });
}

/* ---------- dialogs: crates/opencode-ui/src/widgets.rs dialog_card ---------- */
let dialog = null;
function openDialog(d) { dialog = d; drawDialog(); if (!dlg.open) dlg.showModal(); dlg.querySelector("input")?.focus(); }
function drawDialog() {
  if (!dialog) return;
  const keep = snapshot(dlg);
  dlg.innerHTML = `<div class="dhead"><h2 id="dlg-title">${dialog.title()}</h2>${iconBtn("closedlg", "close", L("close"))}</div><div class="dbody">${dialog.body()}</div>`;
  for (const [id, v] of keep.values) { const e = dlg.querySelector("#" + CSS.escape(id)); if (e) restore(e, v); }
}
function closeDialog() { dialog = null; if (dlg.open) dlg.close(); dlg.innerHTML = ""; }
dlg.addEventListener("close", () => { if (!dlg.open) { dialog = null; dlg.innerHTML = ""; } });
const redraw = () => { render(); drawDialog(); };
const save = label => `<div class="form-end"><button class="btn contrast"><span>${L(label)}</span></button></div>`;
function addDialog() {
  const d = { error: "" };
  d.title = () => L("addUser");
  d.body = () => `<form data-form="adduser" class="form" novalidate>${field("nn", L("fullName"))}${field("nu", L("user"), "text", "", 'autocapitalize="none"')}${field("np", L("pass"), "password")}<p class="hint">${L("min8")}</p>
    ${field("nd", L("designation"))}${field("ns", L("station"))}${field("ni", L("district"))}${field("nt", L("lockMin"), "number", "30", 'min="1" max="480"')}${alertBox(d.error)}${save("addUser")}</form>`;
  openDialog(d);
}
function passwordDialog(id) {
  const u = adm.users.find(x => x.user_id === id);
  const d = { id, error: "" };
  d.title = () => `${L("setPw")}: ${esc(u.username)}`;
  d.body = () => `<form data-form="pw" class="form" novalidate>${field("rp", L("newPw"), "password")}<p class="hint">${L("min8")}</p>${alertBox(d.error)}${save("save")}</form>`;
  openDialog(d);
}

/* ---------- data loading ---------- */
async function boot() {
  UI.screen = "loading"; UI.error = ""; render();
  try { const s = await api("/api/state"); UI.screen = s.needs_setup ? "setup" : "login"; }
  catch (e) { UI.error = errText(e); }
  render();
}
async function enter() {
  lastInput = lastTouch = Date.now();
  UI.error = ""; UI.busy = false; UI.menu = false;
  if (user.role === "ADMIN") { adm = freshAdm(); UI.screen = "admin"; await loadTab("dashboard"); }
  else { UI.screen = "io"; render(); }
}
function admError(e) { if (e.status === -1 || !adm) return; adm.error = errText(e); UI.busy = false; render(); }
const SOURCES = { dashboard: ["overview", "/api/admin/overview"], users: ["users", "/api/admin/users"], audit: ["audit", "/api/admin/audit"], exp: ["cases", "/api/admin/cases"], model: ["models", "/api/admin/models"] };
async function loadTab(tab) {
  const [key, path] = SOURCES[tab];
  Object.assign(adm, { tab, [key]: null, error: "", notice: "", confirm: null, exported: null, q: "" }); UI.menu = false; render();
  try { const data = await api(path); if (!adm || adm.tab !== tab) return; adm[key] = data; render(); app.querySelector(".page")?.classList.add("enter"); }
  catch (e) { admError(e); }
}

/* ---------- events ---------- */
const val = id => document.getElementById(id)?.value ?? "";
function signOut() {
  if (token) api("/api/auth/logout", { method: "POST" }).catch(() => {});
  token = null; user = null; adm = null; closeDialog(); UI.screen = "login"; UI.error = ""; UI.busy = false; render();
}
async function onClick(b) {
  const a = b.dataset.act, v = b.dataset.v;
  if (a === "lang") { UI.lang = v; redraw(); }
  else if (a === "theme") { UI.theme = UI.theme === "dark" ? "light" : "dark"; redraw(); }
  else if (a === "peek") { const i = document.getElementById(v), showing = i.type === "password"; i.type = showing ? "text" : "password"; b.innerHTML = I(showing ? "eyeOff" : "eye"); }
  else if (a === "retry") boot();
  else if (a === "lock") lock("manual");
  else if (a === "signout") signOut();
  else if (a === "closedlg") closeDialog();
  else if (a === "menu") { UI.menu = !UI.menu; render(); }
  else if (a === "tab") loadTab(v);
  else if (a === "add") addDialog();
  else if (a === "pw") passwordDialog(+v);
  else if (a === "toggle") {
    const u = adm.users.find(x => x.user_id === +v);
    if (u.is_active && adm.confirm !== u.user_id) { adm.confirm = u.user_id; return render(); }
    try { await api(`/api/admin/users/${v}/active`, { body: { active: !u.is_active } }); adm.confirm = null; adm.users = await api("/api/admin/users"); render(); } catch (e) { admError(e); }
  }
  else if (a === "auditx") { try { download((await api("/api/admin/audit/export", { body: { format: v } })).ticket); adm.audit = await api("/api/admin/audit"); render(); } catch (e) { admError(e); } }
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (b && !b.disabled) return onClick(b);
  if (UI.menu && !e.target.closest("#nav")) { UI.menu = false; render(); }
});
document.addEventListener("input", e => { if (e.target.id === "logq") { adm.q = e.target.value; document.getElementById("logs").innerHTML = auditRows(); } });
addEventListener("keydown", e => { if (e.key === "Escape" && UI.menu && !dlg.open) { UI.menu = false; render(); app.querySelector('[data-act="menu"]')?.focus(); } });

document.addEventListener("submit", async e => {
  e.preventDefault();
  const form = e.target.dataset.form;
  if (UI.busy) return;
  if (form === "setup") {
    const fn = val("fn").trim(), un = val("un").trim(), p1 = val("p1");
    if (!fn || !un || p1.length < 8) { UI.error = "short"; return render(); }
    if (p1 !== val("p2")) { UI.error = "mismatch"; return render(); }
    UI.busy = true; UI.error = ""; render();
    try { await api("/api/setup", { body: { full_name: fn, username: un, password: p1 } }); }
    catch (err) { UI.busy = false; if (err.status === 403) return boot(); UI.error = err.status === 0 ? "errNet" : "errGen"; return render(); }
    /* sign straight in; if that fails the account still exists, so offer the sign-in screen */
    try { const r = await api("/api/login", { body: { username: un, password: p1 } }); token = r.token; user = r.user; await enter(); }
    catch { UI.busy = false; boot(); }
  } else if (form === "login" || form === "unlock") {
    const username = form === "unlock" ? user.username : val("un").trim(), password = val("pw");
    const wrong = form === "unlock" ? "wrongPw" : "wrong";
    if (!username || !password) { UI.error = wrong; return render(); }
    UI.busy = true; UI.error = ""; render();
    try { const r = await api("/api/login", { body: { username, password } }); token = r.token; user = r.user; await enter(); }
    catch (err) { UI.busy = false; UI.error = err.status === 401 || err.status === 422 ? wrong : "errNet"; render(); const p = document.getElementById("pw"); if (p) { p.value = ""; p.focus(); } }
  } else if (form === "adduser") {
    const d = dialog;
    const body = { full_name: val("nn").trim(), username: val("nu").trim(), password: val("np"), role: "IO", designation: val("nd"), station: val("ns"), district: val("ni"), inactivity_timeout_min: +val("nt") || 30 };
    if (!body.full_name || !body.username || body.password.length < 8 || body.inactivity_timeout_min < 1 || body.inactivity_timeout_min > 480) { d.error = L("short"); return drawDialog(); }
    try { await api("/api/admin/users", { body }); closeDialog(); adm.error = ""; adm.users = await api("/api/admin/users"); render(); }
    catch (err) { if (err.status !== -1) { d.error = errText(err); drawDialog(); } }
  } else if (form === "pw") {
    const d = dialog;
    if (val("rp").length < 8) { d.error = L("min8"); return drawDialog(); }
    try { await api(`/api/admin/users/${d.id}/password`, { body: { password: val("rp") } }); closeDialog(); adm.notice = L("pwDone"); render(); }
    catch (err) { if (err.status !== -1) { d.error = errText(err); drawDialog(); } }
  } else if (form === "anon") {
    const body = { case_id: +val("ec"), format: val("ef"), include_chat: document.getElementById("ich").checked };
    UI.busy = true; adm.error = ""; adm.exported = null; render();
    try { const r = await api("/api/admin/export", { body }); UI.busy = false; adm.exported = r; render(); download(r.ticket); }
    catch (err) { admError(err); }
  } else if (form === "model") {
    const body = { file: val("mf"), name: val("mn").trim(), version: val("mv").trim(), quantization: val("mq").trim() };
    if (!body.name || !body.version) { adm.error = L("errFill"); return render(); }
    UI.busy = true; adm.error = ""; render();
    try { await api("/api/admin/models", { body }); UI.busy = false; adm.models = await api("/api/admin/models"); render(); }
    catch (err) { admError(err); }
  }
});
boot();
