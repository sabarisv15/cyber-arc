"""Functions the web app needs that the ArcNave harness does not have yet.

Everything here is new and meant to be ported into cyber_db.py. Nothing in
vendor/scripts is modified.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json

import bcrypt

import cyber_db as cdb


def _rows(con, sql, params=()):
    with con.cursor() as cur:
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def _one(con, sql, params=()):
    rows = _rows(con, sql, params)
    return rows[0] if rows else None


def has_users(con) -> bool:
    return _one(con, "SELECT EXISTS (SELECT 1 FROM users) AS e")["e"]


def bootstrap_admin(con, username, password, full_name):
    """Create the very first Administrator. Serialised so two browsers cannot both win."""
    with con.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('cyberarc_first_admin'))")
    if has_users(con):
        raise PermissionError("Setup is already complete.")
    # create_user commits, which also releases the advisory lock.
    return cdb.create_user(con, username, password, "ADMIN", full_name=full_name, actor_username=username)


def get_user(con, user_id):
    return _one(con, """SELECT user_id, username, full_name, designation, station, district, role,
                               is_active, inactivity_timeout_min FROM users WHERE user_id = %s""", (user_id,))


def list_users(con):
    return _rows(con, """SELECT user_id, username, full_name, designation, station, district, role,
                                is_active, inactivity_timeout_min, created_at FROM users ORDER BY user_id""")


def admin_overview(con):
    """Real counts for the Administrator's Dashboard. No case content."""
    users = _rows(con, """SELECT COUNT(*) FILTER (WHERE is_active) AS active,
                                 COUNT(*) FILTER (WHERE NOT is_active) AS disabled
                          FROM users WHERE role = 'IO'""")[0]
    log = _rows(con, """SELECT COUNT(*) AS entries, MAX(event_time) AS latest,
                               COUNT(*) FILTER (WHERE action = 'anonymized_export') AS exports
                        FROM audit_log""")[0]
    cases = _rows(con, "SELECT COUNT(*) AS n FROM cases")[0]["n"]
    model = _rows(con, """SELECT model_name AS name, model_version AS version FROM model_registry
                          WHERE is_active ORDER BY registered_at DESC LIMIT 1""")
    return {"officers_active": users["active"], "officers_disabled": users["disabled"],
            "audit_entries": log["entries"], "audit_latest": log["latest"],
            "exports_made": log["exports"], "cases": cases, "model": model[0] if model else None}


def set_user_active(con, actor, user_id, active: bool):
    """Disable or enable a user. Disabling also revokes every open session."""
    user = get_user(con, user_id)
    if not user:
        raise LookupError("User not found.")
    if user_id == actor["user_id"] and not active:
        raise ValueError("You cannot disable your own account.")
    with con.cursor() as cur:
        cur.execute("UPDATE users SET is_active = %s, updated_at = NOW() WHERE user_id = %s", (active, user_id))
        if not active:
            cur.execute("UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    cdb.append_audit(con, "user_enable" if active else "user_disable", user_id=actor["user_id"],
                     username=actor["username"], role="ADMIN", details={"target_username": user["username"]})
    con.commit()


def reset_password(con, actor, user_id, password: str):
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    user = get_user(con, user_id)
    if not user:
        raise LookupError("User not found.")
    pw = bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()
    with con.cursor() as cur:
        cur.execute("UPDATE users SET password_hash = %s, updated_at = NOW() WHERE user_id = %s", (pw, user_id))
        cur.execute("UPDATE user_sessions SET revoked_at = NOW() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    cdb.append_audit(con, "password_reset", user_id=actor["user_id"], username=actor["username"],
                     role="ADMIN", details={"target_username": user["username"]})
    con.commit()


def peek_session(con, token: str, required_role=None):
    """Same checks as validate_session but WITHOUT extending expiry (for background polling)."""
    row = _one(con, """SELECT s.expires_at, s.revoked_at, u.user_id, u.username, u.role, u.is_active
                       FROM user_sessions s JOIN users u ON u.user_id = s.user_id
                       WHERE s.session_token_hash = %s""", (cdb.sha256_text(token),))
    if not row or row["revoked_at"] is not None or not row["is_active"]:
        raise PermissionError("Session is invalid or revoked. Please log in again.")
    if row["expires_at"] <= dt.datetime.now(dt.timezone.utc):
        raise PermissionError("Session locked due to inactivity (FR-1.4). Please log in again.")
    if required_role and row["role"] != required_role:
        cdb.append_audit(con, "permission_denied", user_id=row["user_id"], username=row["username"],
                         role=row["role"], details={"required_role": required_role})
        con.commit()
        raise PermissionError(f"Access denied (FR-1.3): role '{row['role']}' cannot perform '{required_role}' action.")
    return {"user_id": row["user_id"], "username": row["username"], "role": row["role"],
            "expires_at": row["expires_at"].isoformat()}


def revoke_session(con, token: str, user, action: str = "logout"):
    with con.cursor() as cur:
        cur.execute("UPDATE user_sessions SET revoked_at = NOW() WHERE session_token_hash = %s AND revoked_at IS NULL",
                    (cdb.sha256_text(token),))
    cdb.append_audit(con, action, user_id=user["user_id"], username=user["username"], role=user["role"])
    con.commit()


_CASE_COLS = """case_id, crime_number, incident_date, station, district, description,
                evidence_folder_path, output_folder_path, status, created_at"""


def list_cases(con, owner_user_id):
    return _rows(con, f"SELECT {_CASE_COLS} FROM cases WHERE owner_user_id = %s ORDER BY case_id DESC", (owner_user_id,))


def list_all_cases(con):
    """For the Administrator's export picker: identifiers only, no case content."""
    return _rows(con, """SELECT c.case_id, c.crime_number, c.status, u.username AS officer
                         FROM cases c JOIN users u ON u.user_id = c.owner_user_id ORDER BY c.case_id DESC""")


def get_owned_case(con, case_id, user):
    """Case isolation between officers: a case is only visible to its owner."""
    row = _one(con, f"SELECT {_CASE_COLS} FROM cases WHERE case_id = %s AND owner_user_id = %s",
               (case_id, user["user_id"]))
    if not row:
        cdb.append_audit(con, "permission_denied", user_id=user["user_id"], username=user["username"],
                         role=user["role"], details={"reason": "case_not_owned", "requested_case_id": case_id})
        con.commit()
        raise LookupError("Case not found.")
    return row


def list_source_files(con, case_id):
    return _rows(con, """SELECT file_id, file_name, sha256, file_type, record_type, status, header_row,
                                rows_read, rows_loaded, rows_rejected, warnings_json, ingested_at
                         FROM source_files WHERE case_id = %s ORDER BY file_id""", (case_id,))


_ROW_TABLES = ("cdr_records", "ipdr_records", "caf_records", "bank_transactions", "cell_towers", "ncrp_trail",
               "chat_messages", "email_records", "evidence_documents", "ocr_pages", "evidence_media")
_HIDE = {"id", "case_id", "file_id", "source_file", "search_tsv", "imei_tac14", "cell_cgi", "file_path",
         "page_id", "doc_id", "media_id", "created_at"}
_LOCATORS = ("source_row", "source_row_or_page", "page_number", "section_or_page", "message_index", "line_number")


def file_rows(con, case_id, file_id, limit=200):
    """Parsed rows of one file, each with its row or page citation."""
    src = _one(con, "SELECT * FROM source_files WHERE case_id = %s AND file_id = %s", (case_id, file_id))
    if not src:
        raise LookupError("File not found in this case.")
    tables = []
    for table in _ROW_TABLES:
        rows = _rows(con, f"SELECT * FROM {table} WHERE case_id = %s AND file_id = %s ORDER BY 1 LIMIT %s",
                     (case_id, file_id, limit))
        if not rows:
            continue
        locator = next((c for c in _LOCATORS if c in rows[0]), None)
        cols = [c for c in rows[0] if c not in _HIDE and c != locator and not c.endswith("_raw")
                and any(r[c] not in (None, "") for r in rows)]
        total = _one(con, f"SELECT COUNT(*) AS n FROM {table} WHERE case_id = %s AND file_id = %s", (case_id, file_id))["n"]
        tables.append({"table": table, "total": total, "locator": locator, "columns": cols,
                       "rows": [{"cite": r.get(locator) if locator else None,
                                 "values": [r[c] for c in cols]} for r in rows]})
    rejected = _rows(con, """SELECT source_row, reason FROM rejected_rows WHERE case_id = %s AND file_id = %s
                             ORDER BY id LIMIT 50""", (case_id, file_id))
    return {"file": {k: src[k] for k in ("file_id", "file_name", "sha256", "record_type", "status",
                                         "rows_read", "rows_loaded", "rows_rejected")},
            "tables": tables, "rejected": rejected}


def latest_job(con, case_id):
    job = _one(con, "SELECT * FROM ingestion_jobs WHERE case_id = %s ORDER BY job_id DESC LIMIT 1", (case_id,))
    if job:
        job["items"] = _rows(con, """SELECT file_name, status, rows_loaded, last_completed_page, total_pages
                                     FROM ingestion_job_items WHERE job_id = %s ORDER BY item_id""", (job["job_id"],))
    return job


def list_documents(con, case_id):
    return _rows(con, """SELECT doc_id, doc_type, title, version, file_format, sha256, created_at
                         FROM generated_documents WHERE case_id = %s ORDER BY doc_id DESC""", (case_id,))


def get_document(con, case_id, doc_id):
    row = _one(con, "SELECT file_path, title, version FROM generated_documents WHERE case_id = %s AND doc_id = %s", (case_id, doc_id))
    if not row:
        raise LookupError("Document not found in this case.")
    return row


def list_chat_sessions(con, case_id):
    return _rows(con, """SELECT s.opencode_session_id AS session_id, s.updated_at,
                                (SELECT left(m.content, 80) FROM case_chat_messages m
                                  WHERE m.opencode_session_id = s.opencode_session_id ORDER BY m.message_id LIMIT 1) AS title
                         FROM case_chat_sessions s WHERE s.case_id = %s ORDER BY s.updated_at DESC""", (case_id,))


AUDIT_FIELDS = ["audit_id", "event_time", "username", "role", "computer_name", "action", "case_id",
                "source_file_ref", "model_version", "model_sha256", "details_json"]


def export_audit(con, actor, fmt: str) -> str:
    """Same columns as the CLI `audit-export` command, returned as text and itself audited."""
    rows = cdb.query_audit_log(con, limit=100000)
    if fmt == "json":
        text = json.dumps(rows, ensure_ascii=False, indent=2, default=str)
    else:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=AUDIT_FIELDS)
        w.writeheader()
        for r in rows:
            r = dict(r)
            r["details_json"] = json.dumps(r.get("details_json") or {}, ensure_ascii=False)
            r["event_time"] = r["event_time"].isoformat()
            # Neutralise spreadsheet formulas that could arrive via user-typed text.
            w.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in r.items()})
        text = buf.getvalue()
    cdb.append_audit(con, "audit_export", user_id=actor["user_id"], username=actor["username"], role="ADMIN",
                     details={"format": fmt, "entries": len(rows)})
    con.commit()
    return text
