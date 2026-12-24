"""Drive the running web app in Chromium.
Usage: browser_test.py URL [SHOTDIR] [DATA_DIR]   (needs a fresh instance; DATA_DIR enables the direct database check)
localStorage, sessionStorage and cookies throw in every page, as in a locked-down preview frame."""
import functools, http.server, json, os, pathlib, re, sys, tempfile, threading, time
import requests
from playwright.sync_api import sync_playwright, expect

URL = sys.argv[1].rstrip("/")
OUT = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()); OUT.mkdir(parents=True, exist_ok=True)
DATA = pathlib.Path(sys.argv[3]) if len(sys.argv) > 3 else None
ADMIN, IO, PW = "admin.demo", "io.demo", "Demo-Pass-2026"
OLD = re.compile(r"cyber[- ]?arc", re.I)
NO_STORAGE = """for (const k of ['localStorage','sessionStorage']) Object.defineProperty(window, k, {get(){ throw new DOMException('blocked','SecurityError'); }});
Object.defineProperty(Document.prototype, 'cookie', {get(){ throw new DOMException('blocked','SecurityError'); }, set(){ throw new DOMException('blocked','SecurityError'); }});"""
results, errors, old_name = [], [], []

def check(name, ok, extra=""):
    results.append(bool(ok)); print("PASS" if ok else "FAIL", name, extra, flush=True)
def scan_name(page, where):
    text = page.evaluate("document.title + '\\n' + document.body.innerText + '\\n' + [...document.querySelectorAll('[aria-label],[title],[placeholder],option')].map(e => [e.ariaLabel, e.title, e.placeholder, e.textContent].join(' ')).join(' ')")
    if OLD.search(text): old_name.append(where)
def shot(page, name):
    page.wait_for_timeout(700); scan_name(page, name)
    page.screenshot(path=str(OUT / f"{name}.png"))
    wide = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect();
        return r.width && !e.closest('svg') && (r.right > innerWidth + 1 || r.left < -1); }).slice(0, 4).map(e => e.tagName + '.' + e.className)""")
    if wide: check(f"nothing off screen in {name}", False, str(wide))
def act(page, a, v=None):
    page.locator(f'[data-act="{a}"]' + (f'[data-v="{v}"]' if v is not None else "")).locator("visible=true").first.click()
def go(page, tab):
    if page.locator(".menu-trigger").is_visible(): act(page, "menu")
    act(page, "tab", tab); expect(page.locator(f'.page[data-page="{tab}"]')).to_be_visible(); expect(page.locator(".screen .spin")).to_have_count(0)
def submit(page, form):
    page.locator(f'form[data-form="{form}"] .btn.contrast').click()
def login(page, user, pw=PW):
    page.fill("#un", user); page.fill("#pw", pw); submit(page, "login")
def val(page, key):
    return page.locator(f'[data-value="{key}"]').inner_text().strip()
def token(user):
    return requests.post(URL + "/api/login", json={"username": user, "password": PW}).json()["token"]
def H(t): return {"X-Session-Token": t}

def db_counts():
    """The same figures read straight from PostgreSQL."""
    import psycopg
    env = (DATA / "pg.env").read_text()
    dsn = re.search(r"^(?:export )?CYBERARC_DATABASE_URL=['\"]?([^'\"\n]+)", env, re.M).group(1)
    q = lambda sql: con.execute(sql).fetchone()[0]
    with psycopg.connect(dsn) as con:
        model = con.execute("SELECT model_name || ' ' || model_version FROM model_registry WHERE is_active").fetchone()
        return {"io_active": q("SELECT count(*) FROM users WHERE role='IO' AND is_active"),
                "io_disabled": q("SELECT count(*) FROM users WHERE role='IO' AND NOT is_active"),
                "audit_entries": q("SELECT count(*) FROM audit_log"),
                "exports_made": q("SELECT count(*) FROM audit_log WHERE action='anonymized_export'"),
                "cases": q("SELECT count(*) FROM cases"), "model": model[0] if model else "None"}

def dashboard_matches(page, label):
    go(page, "dashboard")
    shown = {k: val(page, k) for k in ("io_active", "io_disabled", "audit_entries", "exports_made", "cases", "model")}
    if DATA:
        real = {k: str(v) for k, v in db_counts().items()}
    else:
        o = requests.get(URL + "/api/admin/overview", headers=H(token(ADMIN))).json()
        real = {"io_active": str(o["officers_active"]), "io_disabled": str(o["officers_disabled"]), "audit_entries": str(o["audit_entries"] - 1),
                "exports_made": str(o["exports_made"]), "cases": str(o["cases"]), "model": f'{o["model"]["name"]} {o["model"]["version"]}' if o["model"] else "None"}
    check(f"dashboard equals {'database' if DATA else 'API'} ({label})", shown == real, "" if shown == real else f"{shown} != {real}")
    return shown

with sync_playwright() as p:
    br = p.chromium.launch()
    def context(**kw):
        c = br.new_context(accept_downloads=True, **kw); c.add_init_script(NO_STORAGE)
        pg = c.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        return pg
    page = context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    page.goto(URL)

    # ---- setup ----
    expect(page.locator('form[data-form="setup"]')).to_be_visible()
    check("storage really throws", page.evaluate("(() => { try { localStorage; return false } catch { return true } })()"))
    check("page title is ArcNave", page.title() == "ArcNave")
    check("setup heading", page.locator("h1").inner_text() == "Create the administrator account")
    body = page.locator("body").inner_text()
    check("removed setup copy is gone", not any(s in body for s in ("first Administrator", "no accounts yet", "stays on this computer")))
    check("four fields and a Create button", page.locator(".field").count() == 4 and page.locator("form .btn.contrast").inner_text() == "Create")
    box = page.locator(".wm-mark img").bounding_box()
    check("native wordmark mark, uncropped 40 x 32.5", page.evaluate("(() => { const i = document.querySelector('.wm-mark img'); return i.complete && i.naturalWidth/i.naturalHeight })()") > 1.2 and abs(box["width"] - 40) < .1 and abs(box["height"] - 32.5) < .1 and page.locator(".wm-name").inner_text() == "arcnave", str(box))
    page.wait_for_timeout(2500); shot(page, "01-setup-dark")
    submit(page, "setup"); check("empty form error", page.locator(".alert").is_visible())
    page.fill("#fn", "Admin Demo"); page.fill("#un", ADMIN); page.fill("#p1", "short"); page.fill("#p2", "short"); submit(page, "setup")
    check("short password error", "at least 8" in page.locator(".alert").inner_text())
    page.fill("#p1", PW); page.fill("#p2", "something-else"); submit(page, "setup")
    check("mismatch error", "do not match" in page.locator(".alert").inner_text())
    check("typed name kept after error", page.input_value("#fn") == "Admin Demo")
    act(page, "lang", "ta"); shot(page, "02-setup-ta"); act(page, "theme"); shot(page, "03-setup-ta-light"); act(page, "theme"); act(page, "lang", "en")
    page.fill("#p2", PW); submit(page, "setup")

    # ---- create -> dashboard ----
    expect(page.locator('.page[data-page="dashboard"] [data-value="io_active"]')).to_be_visible()
    check("create goes straight to the Dashboard, signed in", page.locator('form[data-form="login"]').count() == 0 and page.locator("h1").inner_text() == "Dashboard")
    check("five nav items in order", page.locator("#nav .nav-item[data-v] span").all_inner_texts() == ["Dashboard", "User accounts", "Audit log", "Anonymised export", "Model update"])
    first = dashboard_matches(page, "new install")
    check("new install: zeros, None, real audit entries", first["io_active"] == first["io_disabled"] == first["exports_made"] == first["cases"] == "0" and first["model"] == "None" and int(first["audit_entries"]) > 0, str(first))
    check("no FR numbers or chat note on screen", not re.search(r"FR-\d|cannot open chat", page.locator("body").inner_text()))
    shot(page, "10-dashboard-dark")

    # ---- users ----
    go(page, "users"); shot(page, "11-users-empty-dark")
    act(page, "add"); expect(page.locator("#nn")).to_be_visible()
    check("add officer has no role choice", page.locator("#dlg select").count() == 0)
    for i, v in (("#nn", "Inspector Kavitha (Demo)"), ("#nu", IO), ("#np", PW), ("#nd", "Inspector"), ("#ns", "Demo Cyber Police Station"), ("#ni", "Demo District")): page.fill(i, v)
    shot(page, "12-add-officer-dark"); submit(page, "adduser")
    expect(page.locator(f'[data-user="{IO}"]')).to_be_visible()
    check("officer added: 0 -> 1", dashboard_matches(page, "after add")["io_active"] == "1")
    go(page, "users"); row = page.locator(f'[data-user="{IO}"]')
    row.locator('[data-act="toggle"]').click(); row.locator('[data-act="toggle"]').click()
    expect(row.locator(".badge")).to_have_text("Disabled"); shot(page, "13-users-disabled-dark")
    s = dashboard_matches(page, "disabled"); check("disable officer", s["io_active"] == "0" and s["io_disabled"] == "1")
    go(page, "users"); page.locator(f'[data-user="{IO}"] [data-act="toggle"]').click()
    expect(page.locator(f'[data-user="{IO}"] .badge')).to_have_count(0)
    s = dashboard_matches(page, "enabled"); check("enable officer", s["io_active"] == "1" and s["io_disabled"] == "0")
    go(page, "users"); page.locator(f'[data-user="{IO}"] [data-act="pw"]').click(); page.fill("#rp", PW); submit(page, "pw")
    expect(page.locator(".note")).to_be_visible(); check("change password", True); shot(page, "14-users-dark")

    # ---- audit ----
    go(page, "audit")
    check("audit view lists real entries", page.locator('#logs [data-action="user_create"]').count() >= 1)
    shot(page, "15-audit-dark")
    page.fill("#logq", "disable"); check("audit filter", page.locator("#logs .row").count() == page.locator('#logs [data-action="user_disable"]').count() == 1); page.fill("#logq", "")
    for fmt in ("csv", "json"):
        with page.expect_download() as dl: act(page, "auditx", fmt)
        data = pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig")
        check(f"audit {fmt} export downloads", "user_create" in data and dl.value.suggested_filename.endswith(fmt))

    # ---- export: empty, then with a case ----
    go(page, "exp"); check("export empty state", "no cases to export" in page.locator(".card").inner_text() and page.locator('form[data-form="anon"]').count() == 0)
    shot(page, "16-export-empty-dark")
    io_t = token(IO)
    r = requests.post(URL + "/api/io/cases", headers=H(io_t), json={"crime_number": "DEMO-CR 14/2026", "incident_date": "2026-12-02", "sample": "DEMO-CR-14-2026", "description": "Fictional complaint text"})
    check("officer creates a case (API)", r.status_code == 200, r.text[:100])
    check("IO gets 403 on admin overview", requests.get(URL + "/api/admin/overview", headers=H(io_t)).status_code == 403)
    check("overview refused without sign in", requests.get(URL + "/api/admin/overview").status_code == 401)
    go(page, "exp"); expect(page.locator("#ec")).to_be_visible(); page.check("#ich"); shot(page, "17-export-dark")
    with page.expect_download() as dl: submit(page, "anon")
    raw = pathlib.Path(dl.value.path()).read_bytes()
    expect(page.locator("[data-exported]")).to_be_visible()
    check("anonymised export downloads without the case number", raw and b"DEMO-CR 14" not in raw, f"{len(raw)} bytes")
    shot(page, "18-export-done-dark")
    check("admin pages carry no case content", "Fictional complaint" not in page.content())

    # ---- model ----
    go(page, "model"); check("model page empty state", "No model registered" in page.locator(".page").inner_text()); shot(page, "19-model-empty-dark")
    folder = pathlib.Path(requests.get(URL + "/api/admin/models", headers=H(token(ADMIN))).json()["folder"])
    (folder / "demo-placeholder.gguf").write_bytes(b"not a real model")
    go(page, "model"); expect(page.locator("#mf")).to_be_visible(); submit(page, "model"); check("model needs name and version", page.locator(".alert").is_visible())
    page.fill("#mn", "placeholder"); page.fill("#mv", "0.1"); submit(page, "model")
    expect(page.locator(".badge", has_text="Now in use")).to_be_visible()
    check("model registered with SHA-256", re.search(r"SHA-256 [0-9a-f]{64}", page.locator(".page").inner_text()))
    shot(page, "20-model-dark")
    s = dashboard_matches(page, "full"); check("dashboard shows export, case and model", s["exports_made"] == "1" and s["cases"] == "1" and s["model"] == "placeholder 0.1")

    # ---- light theme, Tamil ----
    act(page, "theme")
    for n, tab in enumerate(("dashboard", "users", "audit", "exp", "model")):
        go(page, tab); shot(page, f"3{n}-{tab}-light")
    go(page, "users"); act(page, "add"); shot(page, "35-add-officer-light"); page.keyboard.press("Escape")
    check("Escape closes the dialog", not page.locator("#dlg").is_visible())
    act(page, "lang", "ta")
    for n, tab in enumerate(("dashboard", "users", "audit", "exp", "model")):
        go(page, tab); shot(page, f"4{n}-{tab}-ta-light")
    act(page, "theme"); go(page, "dashboard"); shot(page, "45-dashboard-ta-dark")
    check("Tamil font in use", page.evaluate("document.fonts.check('13px \"Noto Tamil\"', 'அ')") and page.evaluate("[...document.fonts].some(f => f.family.includes('Noto Tamil') && f.status === 'loaded')"))
    act(page, "lang", "en")

    # ---- keyboard focus ----
    page.locator('#nav [data-v="users"]').focus(); page.keyboard.press("Enter"); expect(page.locator('.page[data-page="users"]')).to_be_visible()
    check("keyboard opens a page and keeps focus", page.evaluate("document.activeElement.dataset.v") == "users")
    page.keyboard.press("Tab"); check("visible focus ring", page.evaluate("getComputedStyle(document.activeElement).outlineStyle") == "solid")

    # ---- lock / unlock ----
    act(page, "lock"); expect(page.locator('form[data-form="unlock"]')).to_be_visible()
    check("no account data while locked", "Kavitha" not in page.content()); shot(page, "50-lock-dark")
    act(page, "theme"); shot(page, "51-lock-light")
    page.fill("#pw", "nope-nope"); submit(page, "unlock"); expect(page.locator(".alert")).to_be_visible(); check("wrong unlock password", True)
    page.fill("#pw", PW); submit(page, "unlock"); expect(page.locator('.page[data-page="dashboard"]')).to_be_visible(); check("unlock returns to Dashboard", True)
    act(page, "signout"); expect(page.locator('form[data-form="login"]')).to_be_visible(); shot(page, "52-login-light")
    act(page, "theme"); shot(page, "53-login-dark")
    login(page, ADMIN, "wrong-password"); expect(page.locator(".alert")).to_be_visible(); check("wrong password message", True)

    # ---- officer placeholder ----
    login(page, IO); expect(page.locator(".io h1")).to_have_text("Inspector Kavitha (Demo)")
    check("officer sees only wordmark, name, one line and Sign out", page.locator(".io").inner_text().split("\n") and page.locator(".rail, .screen, textarea, input, form").count() == 0
          and [x.strip() for x in page.locator(".io").inner_text().split("\n") if x.strip()] == ["arcnave", "Inspector Kavitha (Demo)", "The investigation workspace is not connected in this preview yet.", "Sign out"])
    shot(page, "60-io-dark"); act(page, "theme"); shot(page, "61-io-light")
    act(page, "lang", "ta"); shot(page, "62-io-ta-light"); act(page, "lang", "en")
    act(page, "lock"); page.fill("#pw", PW); submit(page, "unlock"); expect(page.locator(".io")).to_be_visible(); check("officer lock and unlock", True)

    # ---- 390px ----
    page.set_viewport_size({"width": 390, "height": 844}); shot(page, "70-m-io-light"); act(page, "signout"); shot(page, "71-m-login-light")
    login(page, ADMIN); expect(page.locator('.page[data-page="dashboard"]')).to_be_visible()
    check("narrow: rail replaced by page menu", not page.locator("#nav").is_visible() and page.locator(".menu-trigger").is_visible())
    shot(page, "72-m-dashboard-light"); act(page, "menu"); shot(page, "73-m-menu-light"); page.keyboard.press("Escape"); check("Escape closes menu", not page.locator("#nav").is_visible())
    for n, tab in enumerate(("users", "audit", "exp", "model")):
        go(page, tab); shot(page, f"74{n}-m-{tab}-light")
    act(page, "theme"); act(page, "lang", "ta"); go(page, "dashboard"); shot(page, "75-m-dashboard-ta-dark")
    go(page, "users"); shot(page, "76-m-users-ta-dark"); act(page, "add"); shot(page, "77-m-add-ta-dark"); act(page, "closedlg")
    act(page, "lock"); shot(page, "78-m-lock-ta-dark"); act(page, "signout"); act(page, "lang", "en")
    page.reload(); expect(page.locator('form[data-form="login"]')).to_be_visible(); check("reload returns to sign in", True)

    # ---- reduced motion ----
    rm = context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce", color_scheme="light")
    rm.goto(URL); expect(rm.locator(".wm-mark img")).to_be_visible(); rm.wait_for_timeout(300)
    check("reduced motion uses still.png and no reveal", rm.evaluate("document.querySelector('.wm-mark img').currentSrc.endsWith('/still.png') && getComputedStyle(document.querySelector('.wm-name')).animationName === 'none'"))

    # ---- sandboxed iframe on another origin ----
    tmp = pathlib.Path(tempfile.mkdtemp())
    (tmp / "host.html").write_text(f'<iframe sandbox="allow-scripts allow-forms allow-downloads" src="{URL}/" style="width:1200px;height:760px"></iframe>')
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp)); h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h); threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = br.new_page(viewport={"width": 1240, "height": 800}); host.on("pageerror", lambda e: errors.append(str(e)))
    host.goto(f"http://127.0.0.1:{srv.server_port}/host.html"); f = host.frame_locator("iframe")
    f.locator("#un").fill(ADMIN); f.locator("#pw").fill(PW); f.locator('form[data-form="login"] .btn.contrast').click()
    expect(f.locator('[data-value="io_active"]')).to_have_text("1", timeout=15000)
    check("works inside an opaque-origin sandboxed iframe", host.frames[1].evaluate("self.origin") == "null")

    # ---- idle lock (1 minute officer) ----
    r = requests.post(URL + "/api/admin/users", headers=H(token(ADMIN)), json={"username": "io.short", "password": PW, "role": "IO", "full_name": "Short Timeout (Demo)", "inactivity_timeout_min": 1})
    login(page, "io.short"); expect(page.locator(".io")).to_be_visible(); start = time.time()
    expect(page.locator('form[data-form="unlock"]')).to_be_visible(timeout=80000); took = time.time() - start
    check("screen locks after 1 idle minute", 50 < took < 75, f"{took:.0f}s")
    br.close()

bad = [e for e in errors if "401" not in e]     # wrong passwords are logged by the browser as 401
check("no console or script errors", not bad, str(bad[:5]))
check("old product name never on screen or in title", not old_name, str(old_name))
print(f"{sum(results)}/{len(results)} passed; screenshots in {OUT}")
sys.exit(0 if all(results) else 1)
