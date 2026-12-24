"""End-to-end API test. Run against a FRESH instance (see tests/run.sh)."""
import hashlib, json, pathlib, sys, time
import requests

B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    if not cond: fails.append(name)
def H(t): return {"X-Session-Token": t}
def digest(): return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "sample-evidence").rglob("*") if p.is_file()}
def post(u, t=None, **body): return requests.post(B + u, json=body, headers=H(t) if t else {})
def get(u, t=None): return requests.get(B + u, headers=H(t) if t else {})
def login(u, p):
    r = post("/api/login", username=u, password=p); return r.json().get("token"), r

before = digest()
PW = "Sample-pass-1"
check("fresh database", get("/api/state").json()["needs_setup"])
check("setup admin", post("/api/setup", full_name="S. Selvi", username="admin.selvi", password=PW).status_code == 200)
check("second setup refused", post("/api/setup", full_name="x", username="x2", password=PW).status_code == 403)
A, r = login("admin.selvi", PW); check("admin login", bool(A))
for u, p in (("admin.selvi", "nope-nope"), ("ghost", PW)):
    _, r = login(u, p); check(f"wrong credentials {u}", r.status_code == 401 and r.json()["detail"] == "wrong_credentials")
for u, n in (("io.meenakshi", "K. Meenakshi"), ("io.arul", "R. Arul")):
    check(f"admin creates {u}", post("/api/admin/users", A, username=u, password=PW, role="IO", full_name=n, designation="Inspector", station="Cyber Crime PS (sample)", district="Nilavur (fictional)").status_code == 200)
I, _ = login("io.meenakshi", PW); J, _ = login("io.arul", PW)
check("only officer accounts can be added", post("/api/admin/users", A, username="admin.two", password=PW, role="ADMIN", full_name="Second Admin").status_code == 400)
o = get("/api/admin/overview", A).json()
check("overview counts officers, no cases yet", o["officers_active"] == 2 and o["officers_disabled"] == 0 and o["cases"] == 0 and o["exports_made"] == 0 and o["model"] is None and o["audit_entries"] > 0, str(o))
check("overview refused to IO and anonymous", get("/api/admin/overview", I).status_code == 403 and get("/api/admin/overview").status_code == 401)

c = post("/api/io/cases", I, crime_number="DEMO-CR 14/2026", incident_date="2026-12-03", station="Cyber Crime PS (sample)", district="Nilavur (fictional)", description="Money taken through a fake KYC call.", sample="DEMO-CR-14-2026")
check("IO creates case", c.status_code == 200, c.text[:120]); cid = c.json()["case_id"]
d = get(f"/api/io/cases/{cid}", I).json()
check("auto scan lists 4 files, none parsed", len(d["files"]) == 4 and not any(f["parsed"] for f in d["files"]))
names = {f["name"]: f for f in d["files"]}
scan = "complaint_scan.pdf"
r = post(f"/api/io/cases/{cid}/parse", I, files=[{"name": scan}], ocr=False); check("scan needs OCR confirm", r.status_code == 400, r.text)
r = post(f"/api/io/cases/{cid}/parse", I, files=[{"name": n} for n in names], ocr=True); check("parse starts", r.status_code == 200, r.text)
for _ in range(60):
    s = get(f"/api/io-status/cases/{cid}/parse", I).json()
    if not s["running"]: break
    time.sleep(0.5)
print(json.dumps(s["result"])[:900])
check("parse ok", s["result"] and s["result"]["ok"])
d = get(f"/api/io/cases/{cid}", I).json()
for f in d["files"]:
    p = f["parsed"] or {}
    print("    ", f["name"], p.get("record_type"), p.get("status"), p.get("rows_loaded"), p.get("rows_rejected"))
    check(f"parsed {f['name']}", p.get("rows_loaded", 0) > 0)
    x = get(f"/api/io/cases/{cid}/files/{p['file_id']}", I).json()
    t = x["tables"][0]; print("       ", t["table"], t["locator"], t["rows"][0]["cite"], t["columns"][:6])
r = post(f"/api/io/cases/{cid}/parse", I, files=[{"name": "cdr_9000000412.csv"}]); check("re-parse refused", r.status_code == 400)
r = get(f"/api/io/cases/{cid}/analysis", I); check("analyze_case summary", r.status_code == 200, r.text[:100])
(ROOT / "tests" / "last_summary.json").write_text(json.dumps(r.json(), indent=1))

sid = "web-00000000-0000-0000-0000-000000000001"
check("save chat", post(f"/api/io/cases/{cid}/chat/{sid}", I, content="Which accounts received money?").status_code == 200)
h = get(f"/api/io/cases/{cid}/chat/{sid}", I).json()
check("restore chat, no AI reply", [m["role"] for m in h["messages"]] == ["user"] and h["model_connected"] is False)

tpls = get("/api/io/templates", I).json(); check("4 templates", len(tpls) == 4)
for t in tpls:
    r = post(f"/api/io/cases/{cid}/documents/check", I, template_id=t["template_id"]).json()
    fields = {m["label"]: "Sample value" for m in r["missing_fields"]}
    if fields:
        g = post(f"/api/io/cases/{cid}/documents", I, template_id=t["template_id"]).json()
        check(f"missing fields block {t['template_id']}", g["status"] == "missing_fields", ",".join(fields))
    for fmt in ("docx", "pdf") if t["template_id"] != 0 else ():
        g = post(f"/api/io/cases/{cid}/documents", I, template_id=t["template_id"], fields=fields, format=fmt)
        check(f"generate {t['doc_type']} {t['language']} {fmt}", g.status_code == 200 and g.json()["status"] == "generated", g.text[:150] if g.status_code != 200 else "")
        if t["doc_type"] == "EMAIL_DRAFT": break
docs = get(f"/api/io/cases/{cid}", I).json()["documents"]
for x in docs: print("    ", x["doc_type"], x["title"], "v", x["version"], x["file_format"], x["sha256"][:12])
tk = post(f"/api/io/cases/{cid}/documents/{docs[0]['doc_id']}/ticket", I).json()["ticket"]
r = get(f"/api/download/{tk}"); check("download hash matches", hashlib.sha256(r.content).hexdigest() == docs[0]["sha256"])
check("ticket single use", get(f"/api/download/{tk}").status_code == 404)

# ---- role checks on every protected route ----
import re
sys.path.insert(0, str(ROOT / "tests"))
routes = json.loads((ROOT / "tests" / "routes.json").read_text())
def call(m, path, t):
    path = path.replace("{case_id}", str(cid)).replace("{session_id}", sid).replace("{file_id}", "1").replace("{doc_id}", "1").replace("{user_id}", "2")
    return requests.request(m, B + path, headers=H(t) if t else {}, json={} if m == "POST" else None).status_code
io_routes = [r for r in routes if r[1].startswith("/api/io")]
ad_routes = [r for r in routes if r[1].startswith("/api/admin")]
bad = [(m, p, c_) for m, p in io_routes if (c_ := call(m, p, A)) != 403]; check(f"ADMIN gets 403 on all {len(io_routes)} IO routes", not bad, str(bad))
bad = [(m, p, c_) for m, p in ad_routes if (c_ := call(m, p, I)) != 403]; check(f"IO gets 403 on all {len(ad_routes)} admin routes", not bad, str(bad))
bad = [(m, p, c_) for m, p in io_routes + ad_routes if (c_ := call(m, p, None)) != 401]; check("no token gets 401 everywhere", not bad, str(bad))
check("forged role header ignored", requests.get(B + "/api/admin/users", headers={**H(I), "X-Role": "ADMIN"}).status_code == 403)

# ---- IO isolation ----
check("other IO sees no cases", get("/api/io/cases", J).json() == [])
paths = [("GET", ""), ("POST", "/scan"), ("GET", "/analysis"), ("GET", "/files/1"), ("GET", f"/chat/{sid}")]
res = [requests.request(m, f"{B}/api/io/cases/{cid}{p}", headers=H(J)).status_code for m, p in paths]
res.append(post(f"/api/io/cases/{cid}/chat/{sid}", J, content="x").status_code)
res.append(post(f"/api/io/cases/{cid}/parse", J, files=[{"name": "a"}]).status_code)
res.append(post(f"/api/io/cases/{cid}/documents", J, template_id=1).status_code)
res.append(post(f"/api/io/cases/{cid}/documents/{docs[0]['doc_id']}/ticket", J).status_code)
res.append(get(f"/api/io-status/cases/{cid}/parse", J).status_code)
check("other IO gets 404 on every case route", set(res) == {404}, str(res))
own = post("/api/io/cases", J, crime_number="DEMO-CR 09/2026", sample="DEMO-CR-09-2026").json()["case_id"]
check("other case's session id rejected", post(f"/api/io/cases/{own}/chat/{sid}", J, content="x").status_code == 403)
check("document id from another case hidden", post(f"/api/io/cases/{own}/documents/{docs[0]['doc_id']}/ticket", J).status_code == 404)

# ---- upload ----
r = requests.post(B + "/api/io/uploads", headers=H(J), files=[("files", ("../../evil.csv", b"alpha,beta,gamma\n1,2,3\n"))])
check("upload", r.status_code == 200)
u = post("/api/io/cases", J, crime_number="DEMO-UP 1/2026", upload_id=r.json()["upload_id"]).json()
x = get(f"/api/io/cases/{u['case_id']}", J).json()["files"]
check("uploaded file scanned, unclassified, name sanitised", x[0]["name"] == "evil.csv" and x[0]["status"] == "needs_classification", str(x[0]["status"]))
check("unclassified needs a type", post(f"/api/io/cases/{u['case_id']}/parse", J, files=[{"name": "evil.csv"}]).status_code == 400)
check("arbitrary path refused", post("/api/io/cases", J, crime_number="z", sample="../../etc").status_code != 200)

# ---- admin ----
r = post("/api/admin/export", A, case_id=cid, include_chat=True)
check("anonymised export", r.status_code == 200, r.text[:200])
if r.status_code == 200:
    body = get(f"/api/download/{r.json()['ticket']}").text
    leaks = [s for s in ("9000000412", "9000000777", "990000001234", "Test Subscriber", "Sample Street", "DEMO-CR 14/2026") if s in body]
    check("export has no sample identifiers", not leaks, str(leaks))
for f in ("csv", "json"):
    r = post("/api/admin/audit/export", A, format=f)
    check(f"audit export {f}", r.status_code == 200 and len(get(f"/api/download/{r.json()['ticket']}").content) > 500)
check("audit view", len(get("/api/admin/audit", A).json()) > 10)
data = pathlib.Path(get("/api/admin/models", A).json()["folder"])
(data / "sample-model-1.0.gguf").write_bytes(b"not a real model - fictional sample file\n")
r = post("/api/admin/models", A, file="sample-model-1.0.gguf", name="sample-model", version="1.0", quantization="Q4")
check("model registered with sha256", r.status_code == 200 and r.json()["sha256"] == hashlib.sha256((data / "sample-model-1.0.gguf").read_bytes()).hexdigest(), r.text[:100])
uid = {x["username"]: x["user_id"] for x in get("/api/admin/users", A).json()}
check("cannot disable self", post(f"/api/admin/users/{uid['admin.selvi']}/active", A, active=False).status_code == 400)
check("disable IO", post(f"/api/admin/users/{uid['io.arul']}/active", A, active=False).status_code == 200)
check("disabled IO's session dies", get("/api/io/cases", J).status_code == 401)
check("disabled IO cannot log in", login("io.arul", PW)[1].status_code == 401)
check("re-enable IO", post(f"/api/admin/users/{uid['io.arul']}/active", A, active=True).status_code == 200 and bool(login("io.arul", PW)[0]))
post("/api/auth/logout", I); check("logout revokes token", get("/api/io/cases", I).status_code == 401)

o = get("/api/admin/overview", A).json()
check("overview after export and model", o["exports_made"] == 1 and o["cases"] == 3 and o["model"] == {"name": "sample-model", "version": "1.0"}, str(o))
check("overview carries no case content", set(o) == {"officers_active", "officers_disabled", "audit_entries", "audit_latest", "exports_made", "cases", "model"})

# ---- inactivity, 1 minute timeout ----
if "--slow" in sys.argv:
    post("/api/admin/users", A, username="io.short", password=PW, role="IO", full_name="Short Timeout", inactivity_timeout_min=1)
    S, _ = login("io.short", PW); P, _ = login("io.short", PW)
    time.sleep(40); check("activity extends", get("/api/io/cases", S).status_code == 200)
    check("passive poll works before expiry", get("/api/auth/me", P).status_code == 200)
    time.sleep(30)
    check("active session still alive at 70s", get("/api/io/cases", S).status_code == 200)
    check("polled-only session expired at 70s", get("/api/io/cases", P).status_code == 401)
    time.sleep(62); r = get("/api/io/cases", S); check("idle session locked", r.status_code == 401, r.json()["detail"])

check("evidence SHA-256 unchanged", digest() == before, f"{len(before)} files")
print("\nFAILURES:", fails or "none")
