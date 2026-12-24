"""Thin HTTP layer over the ArcNave harness. No business logic is reimplemented here.

Auth: the session token travels in the X-Session-Token header and is kept only in
page memory by the browser (no cookie, no localStorage), so it works inside the
opaque-origin preview iframe. The role is always read from the server session.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import secrets
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CYBERARC_WEB_DATA") or ROOT / "data").resolve()
os.environ.setdefault("CYBERARC_ENV_FILE", str(DATA / "pg.env"))
os.environ.setdefault("CYBERARC_OUTPUT_ROOT", str(DATA / "outputs"))
sys.path[:0] = [str(ROOT / "vendor" / "scripts"), str(ROOT / "backend")]

import psycopg
from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import analyze_case
import cyber_db as cdb
import cyber_ext as ext
import parse_records

log = logging.getLogger("cyberarc.web")
SAMPLES = ROOT / "sample-evidence"
UPLOADS = DATA / "uploads"
EXPORTS = DATA / "exports"
MODELS = DATA / "models"
for d in (UPLOADS, EXPORTS, MODELS):
    d.mkdir(parents=True, exist_ok=True)


def db():
    return cdb.connect_pg()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
# No cookies are used, so a wildcard origin cannot ride on anyone's login.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ---- errors ---------------------------------------------------------------
def _err(status, message):
    return JSONResponse({"detail": message}, status_code=status)


@app.exception_handler(PermissionError)
async def _perm(_: Request, e: PermissionError):
    return _err(403, str(e))


@app.exception_handler(LookupError)
async def _missing(_: Request, e: LookupError):
    return _err(404, str(e))


@app.exception_handler(ValueError)
async def _bad(_: Request, e: ValueError):
    return _err(400, str(e))


@app.exception_handler(FileNotFoundError)
async def _nofile(_: Request, e: FileNotFoundError):
    return _err(404, "A required file was not found.")


@app.exception_handler(psycopg.errors.UniqueViolation)
async def _dup(_: Request, e):
    return _err(409, "That already exists.")


@app.exception_handler(psycopg.DataError)
async def _data(_: Request, e):
    return _err(400, "A value has the wrong format.")


# ---- authentication -------------------------------------------------------
def guard(role: str | None, *, passive: bool = False):
    """Server-side role + inactivity check. passive=True never extends the session."""
    def dep(x_session_token: str | None = Header(default=None)):
        if not x_session_token:
            raise HTTPException(401, "Not signed in.")
        with db() as con:
            try:
                if passive:
                    user = ext.peek_session(con, x_session_token, role)
                else:
                    user = cdb.validate_session(con, x_session_token, required_role=role)
            except PermissionError as e:
                if str(e).startswith("Access denied"):
                    raise HTTPException(403, str(e))
                raise HTTPException(401, str(e))
        user["token"] = x_session_token
        return user
    dep.required_role = role
    return dep


IO = guard("IO")
ADMIN = guard("ADMIN")
ANY = guard(None)
public = APIRouter(prefix="/api")
auth = APIRouter(prefix="/api/auth")
io_api = APIRouter(prefix="/api/io", dependencies=[Depends(IO)])
io_poll = APIRouter(prefix="/api/io-status", dependencies=[Depends(guard("IO", passive=True))])
admin_api = APIRouter(prefix="/api/admin", dependencies=[Depends(ADMIN)])


class Setup(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=8, max_length=72)


class Login(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=72)


def _public_user(u):
    return {k: u[k] for k in ("user_id", "username", "full_name", "designation", "station", "district",
                              "role", "inactivity_timeout_min")}


@public.get("/state")
def state():
    with db() as con:
        return {"needs_setup": not ext.has_users(con)}


@public.post("/setup")
def setup(body: Setup):
    if not body.username.strip() or not body.full_name.strip():
        raise ValueError("Fill every field.")
    with db() as con:
        ext.bootstrap_admin(con, body.username.strip(), body.password, body.full_name)
    return {"ok": True}


@public.post("/login")
def login(body: Login):
    with db() as con:
        try:
            s = cdb.authenticate_user(con, body.username, body.password)
        except PermissionError:
            # One message for unknown, disabled and wrong password.
            raise HTTPException(401, "wrong_credentials")
    return {"token": s["session_token"], "user": _public_user(s)}


@auth.get("/me")
def me(user=Depends(guard(None, passive=True))):
    with db() as con:
        return {"user": _public_user(ext.get_user(con, user["user_id"])), "expires_at": user["expires_at"]}


@auth.post("/touch")
def touch(user=Depends(ANY)):
    return {"expires_at": user["expires_at"]}


@auth.post("/logout")
def logout(user=Depends(guard(None, passive=True))):
    with db() as con:
        ext.revoke_session(con, user["token"], user, "logout")
    return {"ok": True}


@auth.post("/lock")
def lock(user=Depends(guard(None, passive=True))):
    with db() as con:
        ext.revoke_session(con, user["token"], user, "screen_lock")
    return {"ok": True}


# ---- one-time download links ----------------------------------------------
TICKETS: dict[str, tuple[float, str, Path]] = {}


def ticket_for(user, path: Path, name: str = "") -> str:
    now = time.time()
    for k in [k for k, v in TICKETS.items() if v[0] < now]:
        TICKETS.pop(k, None)
    t = secrets.token_urlsafe(24)
    TICKETS[t] = (now + 60, user["token"], path, name or path.name)
    return t


@public.get("/download/{ticket}")
def download(ticket: str):
    item = TICKETS.pop(ticket, None)
    if not item or item[0] < time.time() or not item[2].is_file():
        raise HTTPException(404, "This download link has expired.")
    with db() as con:
        ext.peek_session(con, item[1])  # signed out or locked since the link was made
    return FileResponse(item[2], filename=item[3], media_type="application/octet-stream")


# ---- IO: cases and evidence -----------------------------------------------
def _owned(case_id: int, user):
    with db() as con:
        return ext.get_owned_case(con, case_id, user)


def _case_view(case):
    folder = Path(case["evidence_folder_path"])
    label = folder.name if folder.parent == SAMPLES else "Uploaded files"
    out = {k: case[k] for k in ("case_id", "crime_number", "incident_date", "station", "district",
                                "description", "status", "created_at")}
    out["evidence_label"] = label
    return out


class NewCase(BaseModel):
    crime_number: str = Field(min_length=1, max_length=80)
    incident_date: dt.date | None = None
    station: str = Field(default="", max_length=120)
    district: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    sample: str = ""
    upload_id: str = ""


@io_api.get("/cases")
def cases(user=Depends(IO)):
    with db() as con:
        return [_case_view(c) for c in ext.list_cases(con, user["user_id"])]


@io_api.get("/sample-folders")
def sample_folders():
    return [{"name": p.name, "files": sum(1 for f in p.iterdir() if f.is_file())}
            for p in sorted(SAMPLES.iterdir()) if p.is_dir()]


@io_api.post("/uploads")
def upload(files: list[UploadFile] = File(...), user=Depends(IO)):
    upload_id = uuid.uuid4().hex
    dest = UPLOADS / str(user["user_id"]) / upload_id
    dest.mkdir(parents=True)
    total = 0
    try:
        for f in files[:50]:
            name = Path(f.filename or "file").name.lstrip(".").replace(",", "_").replace("=", "_") or "file"
            target = dest / name
            n = 1
            while target.exists():
                target = dest / f"{Path(name).stem}_{n}{Path(name).suffix}"
                n += 1
            data = f.file.read(9 * 1024 * 1024 + 1)
            total += len(data)
            if total > 9 * 1024 * 1024:
                raise ValueError("Upload is larger than 9 MB.")
            target.write_bytes(data)
            target.chmod(0o444)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return {"upload_id": upload_id, "files": len(files)}


@io_api.post("/cases")
def new_case(body: NewCase, user=Depends(IO)):
    if body.sample:
        folder = SAMPLES / Path(body.sample).name
    elif re.fullmatch(r"[0-9a-f]{32}", body.upload_id):
        folder = UPLOADS / str(user["user_id"]) / body.upload_id
    else:
        raise ValueError("Choose an evidence folder or upload files.")
    if not body.crime_number.strip():
        raise ValueError("Enter a crime number.")
    with db() as con:
        case = cdb.create_case(
            con, user["username"], body.crime_number, str(folder),
            incident_date=body.incident_date.isoformat() if body.incident_date else None,
            station=body.station, district=body.district, description=body.description)
    return _case_view(case)


def _inventory(case, user):
    """Automatic scan: read-only, hashes every file, parses nothing."""
    folder = Path(case["evidence_folder_path"])
    result = parse_records.scan_path(folder)
    with db() as con:
        parsed = ext.list_source_files(con, case["case_id"])
    done = {(p["file_name"], p["sha256"]): p for p in parsed}
    items = []
    for f in result["inventory"]:
        row = done.get((f["file_name"], f["sha256"]))
        items.append({
            "name": f["file_name"], "size": f["size_bytes"], "sha256": f["sha256"], "file_type": f["file_type"],
            "record_type": f["record_type"], "status": f["status"], "note": f["note"],
            "parsed": {k: row[k] for k in ("file_id", "record_type", "status", "rows_loaded", "rows_rejected",
                                           "warnings_json")} if row else None,
        })
    return items


@io_api.get("/cases/{case_id}")
def case_detail(case_id: int, user=Depends(IO)):
    case = _owned(case_id, user)
    files = _inventory(case, user)
    with db() as con:
        return {"case": _case_view(case), "files": files, "documents": ext.list_documents(con, case_id),
                "sessions": ext.list_chat_sessions(con, case_id), "parsing": case_id in PARSING}


@io_api.post("/cases/{case_id}/scan")
def scan(case_id: int, user=Depends(IO)):
    case = _owned(case_id, user)
    files = _inventory(case, user)
    with db() as con:
        cdb.append_audit(con, "file_scan", user_id=user["user_id"], username=user["username"], role="IO",
                         case_id=case_id, source_file_ref=case["evidence_folder_path"],
                         details={"file_count": len(files)})
    return files


# ---- IO: parsing ----------------------------------------------------------
TABULAR_TYPES = ["CDR", "IPDR", "CAF", "BANK_STATEMENT", "CELL_TOWER", "NCRP_TRAIL"]
PDF_TYPES = TABULAR_TYPES + ["OTHER"]
PARSING: set[int] = set()
RESULTS: dict[int, dict] = {}
PARSE_LOCK = threading.Lock()


class PickedFile(BaseModel):
    name: str
    record_type: str = ""


class Parse(BaseModel):
    files: list[PickedFile] = Field(min_length=1)
    ocr: bool = False


def _run_parse(case, user, names, overrides, ocr):
    try:
        out = parse_records.ingest_records(
            Path(case["evidence_folder_path"]), None, selected_files=names, overrides=overrides,
            allow_ocr=ocr, case_id=case["case_id"], username=user["username"])
        RESULTS[case["case_id"]] = {"ok": True, "totals": out["totals"],
                                    "files": [{k: f.get(k) for k in ("file_name", "status", "reason", "warnings")}
                                              for f in out["files"]]}
    except Exception as e:  # reported to the officer, never swallowed
        log.exception("parse failed")
        RESULTS[case["case_id"]] = {"ok": False, "error": str(e)}
    finally:
        PARSING.discard(case["case_id"])


@io_api.post("/cases/{case_id}/parse")
def parse(case_id: int, body: Parse, user=Depends(IO)):
    case = _owned(case_id, user)
    inventory = {f["name"]: f for f in _inventory(case, user)}
    names, overrides = [], {}
    for picked in body.files:
        f = inventory.get(picked.name)
        if not f:
            raise ValueError(f"Unknown file: {picked.name}")
        if f["parsed"] and f["parsed"]["rows_loaded"]:
            raise ValueError(f"Already parsed: {picked.name}")
        if f["status"] in ("unsupported", "password_required"):
            raise ValueError(f"This file cannot be parsed: {picked.name}")
        if f["status"] == "needs_ocr" and not body.ocr:
            raise ValueError(f"OCR has not been confirmed for {picked.name}")
        wanted = picked.record_type.upper()
        if wanted and wanted != f["record_type"]:
            allowed = PDF_TYPES if f["file_type"].endswith("PDF") else (
                TABULAR_TYPES if f["file_type"] in ("CSV", "TSV", "XLSX", "XLS", "HTML_XLS", "ODS") else [])
            if wanted not in allowed:
                raise ValueError(f"Record type {wanted} does not apply to {picked.name}")
            overrides[picked.name] = wanted
        elif f["status"] == "needs_classification":
            raise ValueError(f"Choose a record type for {picked.name}")
        names.append(picked.name)
    with PARSE_LOCK:
        if case_id in PARSING:
            raise ValueError("Parsing is already running for this case.")
        PARSING.add(case_id)
        RESULTS.pop(case_id, None)
    with db() as con:
        cdb.append_audit(con, "parse_confirmed", user_id=user["user_id"], username=user["username"], role="IO",
                         case_id=case_id, details={"files": names, "type_corrections": overrides, "ocr": body.ocr})
    threading.Thread(target=_run_parse, args=(case, user, names, overrides, body.ocr), daemon=True).start()
    return {"started": True, "total": len(names)}


@io_poll.get("/cases/{case_id}/parse")
def parse_status(case_id: int, x_session_token: str = Header()):
    with db() as con:
        user = ext.peek_session(con, x_session_token, "IO")
        ext.get_owned_case(con, case_id, user)
        running = case_id in PARSING
        job = ext.latest_job(con, case_id)
    return {"running": running, "result": RESULTS.get(case_id),
            "items": job["items"] if job else []}


@io_api.get("/cases/{case_id}/files/{file_id}")
def rows(case_id: int, file_id: int, user=Depends(IO)):
    _owned(case_id, user)
    with db() as con:
        return ext.file_rows(con, case_id, file_id)


@io_api.get("/cases/{case_id}/analysis")
def analysis(case_id: int, user=Depends(IO)):
    _owned(case_id, user)
    result = analyze_case.build_case_summary(None, case_id=case_id)
    with db() as con:
        cdb.append_audit(con, "analysis_summary", user_id=user["user_id"], username=user["username"],
                         role="IO", case_id=case_id)
    return result


# ---- IO: chat (stored; no model is connected) ------------------------------
class Message(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


SESSION_ID = re.compile(r"web-[0-9a-f-]{36}")


@io_api.get("/cases/{case_id}/chat/{session_id}")
def history(case_id: int, session_id: str, user=Depends(IO)):
    _owned(case_id, user)
    with db() as con:
        all_messages = cdb.get_case_chat_history(con, case_id, limit=100000)["messages"]
    return {"model_connected": False,
            "messages": [m for m in all_messages if m["opencode_session_id"] == session_id]}


@io_api.post("/cases/{case_id}/chat/{session_id}")
def send(case_id: int, session_id: str, body: Message, user=Depends(IO)):
    _owned(case_id, user)
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("Bad session id.")
    if not body.content.strip():
        raise ValueError("Message is empty.")
    with db() as con:
        msg = cdb.save_chat_message(con, case_id, session_id, "user", body.content.strip(), username=user["username"])
    return {"model_connected": False, "message": msg}


# ---- IO: documents ---------------------------------------------------------
class Render(BaseModel):
    template_id: int
    title: str = Field(default="", max_length=100)
    format: str = "docx"
    fields: dict[str, str] = {}


@io_api.get("/templates")
def templates():
    with db() as con:
        return [{k: t[k] for k in ("template_id", "name", "doc_type", "language")} for t in cdb.list_templates(con)]


@io_api.post("/cases/{case_id}/documents/check")
def check(case_id: int, body: Render, user=Depends(IO)):
    _owned(case_id, user)
    with db() as con:
        r = cdb.inspect_template_for_case(con, body.template_id, case_id, user_fields=body.fields)
    return {k: r[k] for k in ("ready", "missing_fields", "doc_type", "language")}


@io_api.post("/cases/{case_id}/documents")
def generate(case_id: int, body: Render, user=Depends(IO)):
    _owned(case_id, user)
    with db() as con:
        tpl = cdb.get_template(con, template_id=body.template_id)
        fmt = "txt" if tpl["doc_type"] == "EMAIL_DRAFT" else body.format
        if fmt not in ("docx", "pdf", "txt") or (fmt == "txt" and tpl["doc_type"] != "EMAIL_DRAFT"):
            raise ValueError("Format must be docx or pdf.")
        r = cdb.render_template_for_case(con, body.template_id, case_id, body.title.strip() or tpl["name"],
                                         username=user["username"], user_fields=body.fields, formats=[fmt])
        if r["status"] != "generated":
            return {"status": r["status"], "missing_fields": r["missing_fields"]}
        return {"status": "generated", "documents": ext.list_documents(con, case_id)}


@io_api.post("/cases/{case_id}/documents/{doc_id}/ticket")
def doc_ticket(case_id: int, doc_id: int, user=Depends(IO)):
    _owned(case_id, user)
    with db() as con:
        doc = ext.get_document(con, case_id, doc_id)
    path = Path(doc["file_path"])
    # The stored name replaces Tamil vowel signs with "_", so name the download from the title.
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", doc["title"]).strip(" .")[:80] or "document"
    return {"ticket": ticket_for(user, path, f"{title} v{doc['version']}{path.suffix}")}


# ---- Admin ------------------------------------------------------------------
class NewUser(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=8, max_length=72)
    role: str
    designation: str = Field(default="", max_length=120)
    station: str = Field(default="", max_length=120)
    district: str = Field(default="", max_length=120)
    inactivity_timeout_min: int = Field(default=30, ge=1, le=480)


class Active(BaseModel):
    active: bool


class Password(BaseModel):
    password: str = Field(min_length=8, max_length=72)


class Export(BaseModel):
    case_id: int
    format: str = "json"
    include_chat: bool = False


class AuditExport(BaseModel):
    format: str = "csv"


class Model(BaseModel):
    file: str
    name: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=40)
    quantization: str = Field(default="", max_length=40)


@admin_api.get("/overview")
def overview():
    """Counts only: the Administrator never receives case content here."""
    with db() as con:
        return ext.admin_overview(con)


@admin_api.get("/users")
def users():
    with db() as con:
        return ext.list_users(con)


@admin_api.post("/users")
def add_user(body: NewUser, user=Depends(ADMIN)):
    if not body.username.strip() or not body.full_name.strip():
        raise ValueError("Fill every field.")
    if body.role != "IO":  # the single Administrator is made at setup
        raise ValueError("Only Investigating Officer accounts can be added.")
    data = body.model_dump()
    with db() as con:
        cdb.create_user(con, data.pop("username"), data.pop("password"), data.pop("role"),
                        actor_username=user["username"], **data)
    return {"ok": True}


@admin_api.post("/users/{user_id}/active")
def set_active(user_id: int, body: Active, user=Depends(ADMIN)):
    with db() as con:
        ext.set_user_active(con, user, user_id, body.active)
    return {"ok": True}


@admin_api.post("/users/{user_id}/password")
def set_password(user_id: int, body: Password, user=Depends(ADMIN)):
    with db() as con:
        ext.reset_password(con, user, user_id, body.password)
    return {"ok": True}


@admin_api.get("/audit")
def audit():
    with db() as con:
        return cdb.query_audit_log(con, limit=500)


@admin_api.post("/audit/export")
def audit_export(body: AuditExport, user=Depends(ADMIN)):
    if body.format not in ("csv", "json"):
        raise ValueError("Format must be csv or json.")
    with db() as con:
        text = ext.export_audit(con, user, body.format)
    path = EXPORTS / f"audit_{dt.datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(2)}.{body.format}"
    path.write_text(text, encoding="utf-8-sig" if body.format == "csv" else "utf-8")
    return {"file": path.name, "ticket": ticket_for(user, path)}


@admin_api.get("/cases")
def all_cases():
    with db() as con:
        return ext.list_all_cases(con)


@admin_api.post("/export")
def anonymised_export(body: Export, user=Depends(ADMIN)):
    if body.format not in ("json", "jsonl"):
        raise ValueError("Format must be json or jsonl.")
    path = EXPORTS / f"anon_case{body.case_id}_{dt.datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(2)}.{body.format}"
    with db() as con:
        try:
            r = cdb.anonymize_case_export(con, user["username"], body.case_id, path,
                                          fmt=body.format, include_chat=body.include_chat)
        except RuntimeError as e:  # zero-leak safety abort
            raise ValueError(str(e))
    return {"file": path.name, "total_rows": r["total_rows"], "sha256": r["export_sha256"],
            "redactions": r["redaction_counts"], "ticket": ticket_for(user, path)}


@admin_api.get("/models")
def models():
    with db() as con:
        rows_ = cdb.list_models(con)
    return {"models": rows_, "files": sorted(p.name for p in MODELS.iterdir() if p.is_file()),
            "folder": str(MODELS)}


@admin_api.post("/models")
def add_model(body: Model, user=Depends(ADMIN)):
    path = MODELS / Path(body.file).name
    if not path.is_file():
        raise ValueError("Model file not found in the model folder.")
    with db() as con:
        r = cdb.register_model(con, body.name, body.version, model_path=path, quantization=body.quantization,
                               registered_by=user["username"])
        con.commit()
    return r


for router in (public, auth, io_api, io_poll, admin_api):
    app.include_router(router)


# ---- templates shipped with the web demo -----------------------------------
def seed_templates():
    with db() as con:
        if cdb.list_templates(con):
            return
        for file, name, doc_type, lang in (
            ("investigation_report.md", "Investigation report (sample)", "REPORT", "en"),
            ("investigation_report_ta.md", "விசாரணை அறிக்கை (மாதிரி)", "REPORT", "ta"),
            ("bank_letter.md", "Letter to bank (sample)", "LETTER", "en"),
            ("telecom_email.txt", "E-mail to telecom operator (sample)", "EMAIL_DRAFT", "en"),
        ):
            cdb.save_template(con, name, doc_type, ROOT / "templates" / file, language=lang, uploaded_by="system")


if os.environ.get("SEED_SAMPLE_TEMPLATES") == "1":  # tests only; a new install starts empty
    seed_templates()
app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
