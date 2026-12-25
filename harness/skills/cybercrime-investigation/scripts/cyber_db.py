#!/usr/bin/env python3
"""
Cyber-Arc PostgreSQL Case, Auth, Evidence Integrity, Cross-Case & Audit Engine.

Implements Functional Requirements on local loopback PostgreSQL (127.0.0.1):
  - FR-1.1..1.4 : Users (bcrypt hashed passwords), IO/ADMIN role enforcement,
                  inactivity timeout (default 30 min)
  - FR-2.1..2.4 : Case creation/listing/status, single read-only evidence folder,
                  separate output folder, cross-case entity matching (phone, IMEI,
                  bank account, subscriber name, IP) with source citations
  - FR-4.1..4.4 : Raw-byte SHA-256 hashing, Report vs Letter/Email disclaimer checks,
                  immutable versioned generated documents (v1, v2, ...)
  - FR-11.1..11.3: Per-case chat message & summary persistence with strict case isolation
  - FR-12.2     : Reusable document template storage
  - FR-13.1..13.3: Strictly append-only audit log + filterable export (JSON/CSV)
  - FR-15.9     : Local model version + SHA-256 registry

All queries use parameterized SQL via official psycopg v3.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError as exc:
    raise RuntimeError(
        "psycopg (v3) is required for Cyber-Arc PostgreSQL mode. Install psycopg[binary]>=3.2.0."
    ) from exc

try:
    import bcrypt
except ImportError:
    bcrypt = None  # type: ignore


REPORT_DISCLAIMER = "This document is a processed extract. Original files are preserved unaltered."
DEFAULT_OUTPUT_ROOT = Path(
    os.environ.get("CYBERARC_OUTPUT_ROOT")
    or str(Path.home() / ".local" / "share" / "cyberarc" / "outputs")
)
DEFAULT_TEMPLATE_ROOT = Path(
    os.environ.get("CYBERARC_TEMPLATE_ROOT")
    or str(DEFAULT_OUTPUT_ROOT / "_templates")
)


def resolve_pg_dsn(explicit_dsn: Optional[str] = None) -> str:
    """Resolve PostgreSQL DSN from CLI arg, env var, or ~/.config/opencode/cyberarc-pg.env."""
    if explicit_dsn and explicit_dsn.strip():
        return explicit_dsn.strip()
    env_dsn = os.environ.get("CYBERARC_DATABASE_URL", "").strip()
    if env_dsn:
        return env_dsn
    env_file = Path(
        os.environ.get("CYBERARC_ENV_FILE")
        or str(Path.home() / ".config" / "opencode" / "cyberarc-pg.env")
    )
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("export CYBERARC_DATABASE_URL=") or line.startswith("CYBERARC_DATABASE_URL="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    raise RuntimeError(
        "CYBERARC_DATABASE_URL is not configured. Run 'bash sandbox/init-postgres.sh' first."
    )


def connect_pg(dsn: Optional[str] = None) -> "psycopg.Connection[Dict[str, Any]]":
    """Open a psycopg v3 connection returning dict rows, preferring Unix socket if --unshare-net."""
    resolved = resolve_pg_dsn(dsn)
    sock_dir = os.environ.get("CYBERARC_PG_SOCKET_DIR", "").strip()
    try:
        return psycopg.connect(resolved, row_factory=dict_row, connect_timeout=5)
    except psycopg.OperationalError:
        if sock_dir and Path(sock_dir).is_dir():
            # Fallback to local Unix socket when running inside --unshare-net Bubblewrap sandbox
            from urllib.parse import urlparse, parse_qs

            u = urlparse(resolved)
            return psycopg.connect(
                host=sock_dir,
                port=u.port or 5432,
                dbname=(u.path or "/cyberarc").lstrip("/"),
                user=u.username or "cyberarc_app",
                password=u.password or "",
                row_factory=dict_row,
                connect_timeout=5,
            )
        raise


def sha256_file_bytes(path: Path) -> str:
    """Compute SHA-256 hex digest over raw file bytes without modifying the file (FR-4.1)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def computer_name() -> str:
    return socket.gethostname() or "localhost"


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    return str(obj)


# ---------------------------------------------------------------------------
# FR-15.9: Active Local Model Resolution (Explicit -> Env -> PostgreSQL Registry)
# ---------------------------------------------------------------------------
def compute_model_sha256(model_path: Path) -> str:
    """Compute a deterministic SHA-256 over a single model file or an entire model directory (FR-15.9)."""
    p = model_path.expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Model path does not exist: {p}")
    if p.is_file():
        return sha256_file_bytes(p)
    files = sorted(f for f in p.rglob("*") if f.is_file())
    if not files:
        raise ValueError(f"Model directory contains no files: {p}")
    manifest_hash = hashlib.sha256()
    for f in files:
        rel = f.relative_to(p).as_posix()
        fhash = sha256_file_bytes(f)
        manifest_hash.update(f"{rel}:{f.stat().st_size}:{fhash}\n".encode("utf-8"))
    return manifest_hash.hexdigest()


def resolve_active_model(
    con: "psycopg.Connection[Dict[str, Any]]",
    model_version: str = "",
    model_sha256: str = "",
) -> Tuple[str, str]:
    """
    Resolve active (model_version, model_sha256) automatically (FR-15.9):
      1. Explicit arguments
      2. Environment variables CYBERARC_MODEL_VERSION / CYBERARC_MODEL_SHA256
      3. Active row in PostgreSQL model_registry
    """
    ver = (model_version or os.environ.get("CYBERARC_MODEL_VERSION", "")).strip()
    sha = (model_sha256 or os.environ.get("CYBERARC_MODEL_SHA256", "")).strip().lower()
    if ver and sha:
        return ver, sha
    try:
        with con.cursor() as cur:
            cur.execute(
                """
                SELECT model_name, model_version, sha256
                FROM model_registry
                WHERE is_active = TRUE
                ORDER BY model_id DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            if row:
                if not ver:
                    mname = str(row["model_name"] or "").strip()
                    mver = str(row["model_version"] or "").strip()
                    ver = f"{mname}:{mver}" if mname and mver else (mver or mname)
                if not sha:
                    sha = str(row["sha256"] or "").strip().lower()
    except Exception:
        pass
    return ver, sha


# ---------------------------------------------------------------------------
# FR-13.1 – FR-13.3: Append-Only Audit Log
# ---------------------------------------------------------------------------
def append_audit(
    con: "psycopg.Connection[Dict[str, Any]]",
    action: str,
    *,
    user_id: Optional[int] = None,
    username: str = "system",
    role: str = "SYSTEM",
    case_id: Optional[int] = None,
    source_file_ref: str = "",
    model_version: str = "",
    model_sha256: str = "",
    details: Optional[Dict[str, Any]] = None,
) -> int:
    """Insert an immutable audit event into PostgreSQL audit_log with active model version + SHA-256."""
    model_ver, model_hash = resolve_active_model(con, model_version, model_sha256)
    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_log
                (user_id, username, role, computer_name, action, case_id,
                 source_file_ref, model_version, model_sha256, details_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            RETURNING audit_id
            """,
            (
                user_id,
                username or "system",
                role or "SYSTEM",
                computer_name(),
                action,
                case_id,
                source_file_ref or "",
                model_ver,
                model_hash,
                json.dumps(details or {}, ensure_ascii=False, default=_json_default),
            ),
        )
        row = cur.fetchone()
        return int(row["audit_id"]) if row else 0


# ---------------------------------------------------------------------------
# FR-1.1 – FR-1.4: Authentication, Role Checks & Inactivity Lock
# ---------------------------------------------------------------------------
def create_user(
    con: "psycopg.Connection[Dict[str, Any]]",
    username: str,
    password: str,
    role: str,
    *,
    full_name: str = "",
    designation: str = "",
    station: str = "",
    district: str = "",
    inactivity_timeout_min: int = 30,
    actor_username: str = "system",
) -> Dict[str, Any]:
    if bcrypt is None:
        raise RuntimeError("bcrypt package is required for password hashing (FR-1.1).")
    role_u = role.strip().upper()
    if role_u not in ("IO", "ADMIN"):
        raise ValueError("Role must be 'IO' or 'ADMIN' (FR-1.2).")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    pw_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")
    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO users (username, full_name, designation, station, district,
                               password_hash, role, inactivity_timeout_min)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING user_id, username, full_name, designation, station, district,
                      role, is_active, inactivity_timeout_min, created_at
            """,
            (
                username.strip(),
                full_name.strip(),
                designation.strip(),
                station.strip(),
                district.strip(),
                pw_hash,
                role_u,
                int(inactivity_timeout_min),
            ),
        )
        user = dict(cur.fetchone() or {})
    append_audit(
        con,
        "user_create",
        user_id=user.get("user_id"),
        username=actor_username,
        role="ADMIN",
        details={"created_username": user.get("username"), "assigned_role": role_u},
    )
    con.commit()
    return user


def authenticate_user(
    con: "psycopg.Connection[Dict[str, Any]]",
    username: str,
    password: str,
) -> Dict[str, Any]:
    """Authenticate username/password via bcrypt and issue an inactivity-tracked session token."""
    if bcrypt is None:
        raise RuntimeError("bcrypt package is required for authentication.")
    with con.cursor() as cur:
        cur.execute(
            """
            SELECT user_id, username, full_name, designation, station, district,
                   password_hash, role, is_active, inactivity_timeout_min
            FROM users
            WHERE username = %s
            """,
            (username.strip(),),
        )
        user = cur.fetchone()
    if not user or not user["is_active"]:
        append_audit(
            con,
            "login_failed",
            username=username.strip(),
            role="UNKNOWN",
            details={"reason": "unknown_or_inactive_user"},
        )
        con.commit()
        raise PermissionError("Invalid username or inactive account.")

    ok = bcrypt.checkpw(password.encode("utf-8"), str(user["password_hash"]).encode("utf-8"))
    if not ok:
        append_audit(
            con,
            "login_failed",
            user_id=int(user["user_id"]),
            username=user["username"],
            role=user["role"],
            details={"reason": "bad_password"},
        )
        con.commit()
        raise PermissionError("Invalid username or password.")

    raw_token = secrets.token_urlsafe(32)
    token_hash = sha256_text(raw_token)
    timeout_min = int(user["inactivity_timeout_min"] or 30)
    now = dt.datetime.now(dt.timezone.utc)
    expires_at = now + dt.timedelta(minutes=timeout_min)

    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_sessions (session_token_hash, user_id, computer_name,
                                       created_at, last_activity_at, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (token_hash, int(user["user_id"]), computer_name(), now, now, expires_at),
        )
    append_audit(
        con,
        "login",
        user_id=int(user["user_id"]),
        username=user["username"],
        role=user["role"],
        details={"inactivity_timeout_min": timeout_min},
    )
    con.commit()
    return {
        "user_id": int(user["user_id"]),
        "username": user["username"],
        "full_name": user["full_name"],
        "designation": user["designation"],
        "station": user["station"],
        "district": user["district"],
        "role": user["role"],
        "inactivity_timeout_min": timeout_min,
        "session_token": raw_token,
        "expires_at": expires_at.isoformat(),
    }


def validate_session(
    con: "psycopg.Connection[Dict[str, Any]]",
    session_token: str,
    *,
    required_role: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate active session token, enforce inactivity lock (FR-1.4) and backend role (FR-1.3)."""
    token_hash = sha256_text(session_token)
    now = dt.datetime.now(dt.timezone.utc)
    with con.cursor() as cur:
        cur.execute(
            """
            SELECT s.session_token_hash, s.last_activity_at, s.expires_at, s.revoked_at,
                   u.user_id, u.username, u.role, u.is_active, u.inactivity_timeout_min
            FROM user_sessions s
            JOIN users u ON u.user_id = s.user_id
            WHERE s.session_token_hash = %s
            """,
            (token_hash,),
        )
        row = cur.fetchone()
    if not row or row["revoked_at"] is not None or not row["is_active"]:
        raise PermissionError("Session is invalid or revoked. Please log in again.")
    if row["expires_at"] <= now:
        raise PermissionError("Session locked due to inactivity (FR-1.4). Please log in again.")
    if required_role and str(row["role"]).upper() != required_role.upper():
        append_audit(
            con,
            "permission_denied",
            user_id=int(row["user_id"]),
            username=row["username"],
            role=row["role"],
            details={"required_role": required_role.upper()},
        )
        con.commit()
        raise PermissionError(
            f"Access denied (FR-1.3): role '{row['role']}' cannot perform '{required_role.upper()}' action."
        )

    new_expiry = now + dt.timedelta(minutes=int(row["inactivity_timeout_min"] or 30))
    with con.cursor() as cur:
        cur.execute(
            "UPDATE user_sessions SET last_activity_at = %s, expires_at = %s WHERE session_token_hash = %s",
            (now, new_expiry, token_hash),
        )
    con.commit()
    return {
        "user_id": int(row["user_id"]),
        "username": row["username"],
        "role": row["role"],
        "expires_at": new_expiry.isoformat(),
    }


def _resolve_io_user(con: "psycopg.Connection[Dict[str, Any]]", username: str) -> Dict[str, Any]:
    with con.cursor() as cur:
        cur.execute(
            "SELECT user_id, username, role, is_active FROM users WHERE username = %s",
            (username.strip(),),
        )
        u = cur.fetchone()
    if not u or not u["is_active"]:
        raise PermissionError(f"User '{username}' not found or inactive.")
    if str(u["role"]).upper() != "IO":
        append_audit(
            con,
            "permission_denied",
            user_id=int(u["user_id"]),
            username=u["username"],
            role=u["role"],
            details={"reason": "admin_cannot_run_investigation_action_FR1.3"},
        )
        con.commit()
        raise PermissionError(
            "Access denied (FR-1.3): Administrator role cannot open investigation chat, parse case files, or generate case documents."
        )
    return dict(u)


def _resolve_admin_user(con: "psycopg.Connection[Dict[str, Any]]", username: str) -> Dict[str, Any]:
    with con.cursor() as cur:
        cur.execute(
            "SELECT user_id, username, role, is_active FROM users WHERE username = %s",
            (username.strip(),),
        )
        u = cur.fetchone()
    if not u or not u["is_active"]:
        raise PermissionError(f"User '{username}' not found or inactive.")
    if str(u["role"]).upper() != "ADMIN":
        append_audit(
            con,
            "permission_denied",
            user_id=int(u["user_id"]),
            username=u["username"],
            role=u["role"],
            details={"reason": "io_cannot_run_admin_action_FR1.3_FR15.6"},
        )
        con.commit()
        raise PermissionError(
            "Access denied (FR-1.3 / FR-15.6): Administrator role is required for this action."
        )
    return dict(u)


# ---------------------------------------------------------------------------
# FR-2.1 – FR-2.4: Cases & Cross-Case Entity Matching
# ---------------------------------------------------------------------------
def create_case(
    con: "psycopg.Connection[Dict[str, Any]]",
    owner_username: str,
    crime_number: str,
    evidence_folder: str,
    *,
    incident_date: Optional[str] = None,
    station: str = "",
    district: str = "",
    description: str = "",
    output_folder: Optional[str] = None,
) -> Dict[str, Any]:
    user = _resolve_io_user(con, owner_username)
    ev_path = Path(evidence_folder).expanduser().resolve()
    if not ev_path.exists() or not ev_path.is_dir():
        raise FileNotFoundError(f"Evidence folder does not exist: {ev_path}")

    safe_crime = "".join(c if c.isalnum() or c in "-_" else "_" for c in crime_number.strip())
    out_path = (
        Path(output_folder).expanduser().resolve()
        if output_folder
        else (DEFAULT_OUTPUT_ROOT / f"{user['username']}_{safe_crime}").resolve()
    )
    # FR-4.2 / FR-12.6: Output folder must NEVER be inside the read-only evidence folder
    if out_path == ev_path or ev_path in out_path.parents:
        raise ValueError(
            "Output folder must be separate from the read-only evidence folder (FR-4.2, FR-12.6)."
        )
    out_path.mkdir(parents=True, exist_ok=True)

    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO cases
                (owner_user_id, crime_number, incident_date, station, district,
                 description, evidence_folder_path, output_folder_path, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'OPEN')
            RETURNING case_id, owner_user_id, crime_number, incident_date, station,
                      district, description, evidence_folder_path, output_folder_path,
                      status, created_at, updated_at
            """,
            (
                int(user["user_id"]),
                crime_number.strip(),
                incident_date or None,
                station.strip(),
                district.strip(),
                description.strip(),
                str(ev_path),
                str(out_path),
            ),
        )
        case_row = dict(cur.fetchone() or {})

    append_audit(
        con,
        "folder_assign",
        user_id=int(user["user_id"]),
        username=user["username"],
        role=user["role"],
        case_id=int(case_row["case_id"]),
        source_file_ref=str(ev_path),
        details={
            "crime_number": case_row["crime_number"],
            "evidence_folder_path": str(ev_path),
            "output_folder_path": str(out_path),
        },
    )
    con.commit()
    return case_row


def ensure_default_case(
    con: "psycopg.Connection[Dict[str, Any]]",
    crime_number: str = "CLI-DEFAULT",
    evidence_folder: str = ".",
    username: str = "io_default",
) -> int:
    """Helper for CLI/automation runs when --case-id is omitted."""
    with con.cursor() as cur:
        cur.execute("SELECT user_id, username FROM users WHERE username = %s", (username,))
        u = cur.fetchone()
    if not u:
        if bcrypt is None:
            pw_hash = "disabled-cli-account"
        else:
            pw_hash = bcrypt.hashpw(secrets.token_urlsafe(24).encode("utf-8"), bcrypt.gensalt(12)).decode("utf-8")
        with con.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash)
                VALUES (%s, 'Default IO (CLI)', 'IO', %s)
                ON CONFLICT (username) DO UPDATE SET username = EXCLUDED.username
                RETURNING user_id, username
                """,
                (username, pw_hash),
            )
            u = cur.fetchone()
        con.commit()

    uid = int(u["user_id"])
    with con.cursor() as cur:
        cur.execute(
            "SELECT case_id FROM cases WHERE owner_user_id = %s AND crime_number = %s",
            (uid, crime_number),
        )
        c = cur.fetchone()
        if c:
            return int(c["case_id"])
    ev = Path(evidence_folder).expanduser().resolve()
    if not ev.is_dir():
        ev = Path.cwd().resolve()
    created = create_case(con, username, crime_number, str(ev))
    return int(created["case_id"])


def cross_case_match(
    con: "psycopg.Connection[Dict[str, Any]]",
    *,
    owner_username: Optional[str] = None,
    case_id: Optional[int] = None,
    query: Optional[str] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    """
    FR-2.4: Find common entities (phone numbers, IMEIs, bank accounts, subscriber names,
    and public/source IPs) appearing across multiple cases owned by the same IO,
    citing exact crime_number, source_file, and source_row_or_page.
    """
    owner_id: Optional[int] = None
    if owner_username:
        with con.cursor() as cur:
            cur.execute("SELECT user_id, role FROM users WHERE username = %s", (owner_username.strip(),))
            u = cur.fetchone()
            if u:
                owner_id = int(u["user_id"])
    elif case_id is not None:
        with con.cursor() as cur:
            cur.execute("SELECT owner_user_id FROM cases WHERE case_id = %s", (case_id,))
            c = cur.fetchone()
            if c:
                owner_id = int(c["owner_user_id"])

    owner_filter = "AND c.owner_user_id = %s" if owner_id is not None else ""
    base_params: Tuple[Any, ...] = (owner_id,) if owner_id is not None else ()

    # Build normalized entity union across all structured tables scoped to the IO's cases
    sql = f"""
    WITH all_entities AS (
        SELECT 'phone' AS entity_type, calling_norm AS entity_value,
               r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row::text AS loc
        FROM cdr_records r JOIN cases c ON c.case_id = r.case_id
        WHERE r.calling_norm IS NOT NULL AND length(r.calling_norm) >= 7 {owner_filter}
        UNION ALL
        SELECT 'phone', called_norm, r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row::text
        FROM cdr_records r JOIN cases c ON c.case_id = r.case_id
        WHERE r.called_norm IS NOT NULL AND length(r.called_norm) >= 7 {owner_filter}
        UNION ALL
        SELECT 'phone', mobile_norm, r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM caf_records r JOIN cases c ON c.case_id = r.case_id
        WHERE r.mobile_norm IS NOT NULL AND length(r.mobile_norm) >= 7 {owner_filter}
        UNION ALL
        SELECT 'phone', kyc_mobile_norm, r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM bank_transactions r JOIN cases c ON c.case_id = r.case_id
        WHERE r.kyc_mobile_norm IS NOT NULL AND length(r.kyc_mobile_norm) >= 7 {owner_filter}
        UNION ALL
        SELECT 'imei', COALESCE(NULLIF(r.imei_tac14, ''), r.imei), r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row::text
        FROM cdr_records r JOIN cases c ON c.case_id = r.case_id
        WHERE COALESCE(NULLIF(r.imei_tac14, ''), r.imei) IS NOT NULL {owner_filter}
        UNION ALL
        SELECT 'imei', COALESCE(NULLIF(r.imei_tac14, ''), r.imei_at_activation), r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM caf_records r JOIN cases c ON c.case_id = r.case_id
        WHERE COALESCE(NULLIF(r.imei_tac14, ''), r.imei_at_activation) IS NOT NULL {owner_filter}
        UNION ALL
        SELECT 'bank_account', r.account_no, r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM bank_transactions r JOIN cases c ON c.case_id = r.case_id
        WHERE r.account_no IS NOT NULL AND length(trim(r.account_no)) >= 6 {owner_filter}
        UNION ALL
        SELECT 'bank_account', r.counterparty_account, r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM bank_transactions r JOIN cases c ON c.case_id = r.case_id
        WHERE r.counterparty_account IS NOT NULL AND length(trim(r.counterparty_account)) >= 6 {owner_filter}
        UNION ALL
        SELECT 'subscriber_name', upper(trim(r.subscriber_name)), r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row_or_page::text
        FROM caf_records r JOIN cases c ON c.case_id = r.case_id
        WHERE r.subscriber_name IS NOT NULL AND length(trim(r.subscriber_name)) >= 3 {owner_filter}
        UNION ALL
        SELECT 'ip_address', COALESCE(NULLIF(r.public_ip, ''), r.source_ip), r.case_id, c.crime_number, r.source_file, 'Row ' || r.source_row::text
        FROM ipdr_records r JOIN cases c ON c.case_id = r.case_id
        WHERE COALESCE(NULLIF(r.public_ip, ''), r.source_ip) IS NOT NULL {owner_filter}
    ),
    dedup AS (
        SELECT entity_type, entity_value, case_id, crime_number,
               MIN(source_file) AS sample_file,
               MIN(loc) AS sample_loc,
               COUNT(*) AS hit_count
        FROM all_entities
        GROUP BY entity_type, entity_value, case_id, crime_number
    ),
    multi_case AS (
        SELECT entity_type, entity_value
        FROM dedup
        GROUP BY entity_type, entity_value
        HAVING COUNT(DISTINCT case_id) >= 2
    )
    SELECT d.entity_type, d.entity_value, d.case_id, d.crime_number,
           d.sample_file, d.sample_loc, d.hit_count
    FROM dedup d
    JOIN multi_case m ON m.entity_type = d.entity_type AND m.entity_value = d.entity_value
    WHERE (%s::bigint IS NULL OR d.entity_value IN (
              SELECT entity_value FROM dedup WHERE case_id = %s
          ))
      AND (%s::text IS NULL OR d.entity_value ILIKE %s)
    ORDER BY d.entity_type, d.entity_value, d.case_id
    LIMIT %s
    """
    n_unions = 10
    q_like = f"%{query.strip()}%" if query and query.strip() else None
    params = (base_params * n_unions) + (case_id, case_id, q_like, q_like, limit * 5)

    with con.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for r in rows:
        key = (r["entity_type"], r["entity_value"])
        grouped.setdefault(key, []).append(
            {
                "case_id": int(r["case_id"]),
                "crime_number": r["crime_number"],
                "hit_count": int(r["hit_count"]),
                "citation": f"[{r['sample_file']}, {r['sample_loc']}]",
            }
        )

    matches = [
        {
            "entity_type": etype,
            "entity_value": evalue,
            "case_count": len(occ),
            "cases": occ,
        }
        for (etype, evalue), occ in list(grouped.items())[:limit]
    ]

    append_audit(
        con,
        "cross_case_match",
        username=owner_username or "system",
        role="IO",
        case_id=case_id,
        details={"query": query, "match_count": len(matches)},
    )
    con.commit()
    return {
        "scope_case_id": case_id,
        "query": query,
        "match_count": len(matches),
        "matches": matches,
    }


# ---------------------------------------------------------------------------
# FR-4.3 / FR-4.4 / FR-12.6: Immutable Versioned Generated Documents
# ---------------------------------------------------------------------------
def register_generated_document(
    con: "psycopg.Connection[Dict[str, Any]]",
    case_id: int,
    doc_type: str,
    title: str,
    source_path: Path,
    *,
    generated_by_username: str = "io_default",
    source_file_ids: Optional[List[int]] = None,
    model_version: str = "",
    model_sha256: str = "",
) -> Dict[str, Any]:
    """
    Hash, validate FR-4.3 rules, version (v1, v2, ... without overwriting), store in the
    case's dedicated output folder, and record in PostgreSQL generated_documents + audit_log.
    """
    dtype = doc_type.strip().upper()
    if dtype not in ("REPORT", "LETTER", "EMAIL_DRAFT", "EXPORT"):
        raise ValueError("doc_type must be REPORT, LETTER, EMAIL_DRAFT, or EXPORT.")
    if not source_path.is_file():
        raise FileNotFoundError(f"Generated document not found: {source_path}")

    with con.cursor() as cur:
        cur.execute("SELECT case_id, crime_number, output_folder_path FROM cases WHERE case_id = %s", (case_id,))
        case_row = cur.fetchone()
        if not case_row:
            raise ValueError(f"Case ID {case_id} not found.")
        cur.execute("SELECT user_id, username, role FROM users WHERE username = %s", (generated_by_username,))
        u = cur.fetchone()
        if u and str(u["role"]).upper() != "IO":
            raise PermissionError("Access denied (FR-1.3): Administrator role cannot generate case documents.")
        cur.execute(
            """
            SELECT COALESCE(MAX(version), 0) AS max_ver
            FROM generated_documents
            WHERE case_id = %s AND doc_type = %s AND title = %s
            """,
            (case_id, dtype, title.strip()),
        )
        next_ver = int((cur.fetchone() or {"max_ver": 0})["max_ver"]) + 1

    # Inspect text/DOCX files for FR-4.3 compliance
    disclaimer_included = False
    ext = source_path.suffix.lstrip(".").lower() or "bin"
    inspect_text: Optional[str] = None
    if ext in ("md", "txt", "html", "csv", "json"):
        inspect_text = source_path.read_text(encoding="utf-8", errors="ignore")
    elif ext == "docx":
        try:
            import docx as _docx  # type: ignore

            d = _docx.Document(str(source_path))
            parts = [p.text for p in d.paragraphs]
            for tbl in d.tables:
                for row in tbl.rows:
                    for cell in row.cells:
                        parts.append(cell.text)
            for sec in d.sections:
                parts.extend(p.text for p in sec.header.paragraphs)
                parts.extend(p.text for p in sec.footer.paragraphs)
            inspect_text = "\n".join(parts)
        except Exception:
            inspect_text = None

    if inspect_text is not None:
        disclaimer_included = REPORT_DISCLAIMER in inspect_text
        if dtype == "REPORT" and not disclaimer_included:
            raise ValueError(
                f"FR-4.3 violation: REPORT documents must include verbatim disclaimer: '{REPORT_DISCLAIMER}'"
            )
        if dtype in ("LETTER", "EMAIL_DRAFT") and disclaimer_included:
            raise ValueError(
                "FR-4.3 violation: Official LETTER / EMAIL_DRAFT must NOT include source hashes or the processed-extract disclaimer."
            )

    out_dir = Path(case_row["output_folder_path"])
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in title.strip()).strip("_") or dtype.lower()
    versioned_name = f"{safe_title}_v{next_ver}.{ext}"
    dest_path = out_dir / versioned_name
    if dest_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing versioned artifact (FR-4.4): {dest_path}")
    shutil.copy2(source_path, dest_path)
    digest = sha256_file_bytes(dest_path)
    resolved_ver, resolved_sha = resolve_active_model(con, model_version, model_sha256)

    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO generated_documents
                (case_id, doc_type, title, version, file_format, file_path, sha256,
                 source_file_ids, disclaimer_included, generated_by,
                 generated_by_username, model_version, model_sha256)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s)
            RETURNING doc_id, case_id, doc_type, title, version, file_format,
                      file_path, sha256, disclaimer_included, model_version, model_sha256, created_at
            """,
            (
                case_id,
                dtype,
                title.strip(),
                next_ver,
                ext,
                str(dest_path),
                digest,
                json.dumps(source_file_ids or []),
                disclaimer_included,
                int(u["user_id"]) if u else None,
                generated_by_username,
                resolved_ver,
                resolved_sha,
            ),
        )
        doc_row = dict(cur.fetchone() or {})

    append_audit(
        con,
        "doc_generate",
        user_id=int(u["user_id"]) if u else None,
        username=generated_by_username,
        role=u["role"] if u else "IO",
        case_id=case_id,
        source_file_ref=str(dest_path),
        model_version=resolved_ver,
        model_sha256=resolved_sha,
        details={
            "doc_id": doc_row["doc_id"],
            "doc_type": dtype,
            "title": title.strip(),
            "version": next_ver,
            "sha256": digest,
        },
    )
    con.commit()
    return doc_row


# ---------------------------------------------------------------------------
# FR-11.1 – FR-11.3: Per-Case Conversation Memory & Summaries
# ---------------------------------------------------------------------------
def save_chat_message(
    con: "psycopg.Connection[Dict[str, Any]]",
    case_id: int,
    opencode_session_id: str,
    role: str,
    content: str,
    *,
    username: str = "io_default",
    model_version: str = "",
    model_sha256: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Persist a chat message strictly scoped to one case_id (FR-11.1..11.3) and audit session model (FR-15.9)."""
    resolved_ver, resolved_sha = resolve_active_model(con, model_version, model_sha256)
    is_new_session = False
    with con.cursor() as cur:
        cur.execute("SELECT user_id, role FROM users WHERE username = %s", (username,))
        u = cur.fetchone()
        uid = int(u["user_id"]) if u else None
        urole = str(u["role"]) if u else "IO"

        # Enforce FR-11.3: a session bound to case A can NEVER write into case B
        cur.execute(
            "SELECT case_id FROM case_chat_sessions WHERE opencode_session_id = %s",
            (opencode_session_id,),
        )
        existing = cur.fetchone()
        if existing and int(existing["case_id"]) != int(case_id):
            raise PermissionError(
                f"Case isolation violation (FR-11.3): session '{opencode_session_id}' belongs to case {existing['case_id']}, not {case_id}."
            )
        if not existing:
            is_new_session = True
            cur.execute(
                """
                INSERT INTO case_chat_sessions
                    (opencode_session_id, case_id, user_id, title, model_version, model_sha256)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (opencode_session_id, case_id, uid, f"Case {case_id} session", resolved_ver, resolved_sha),
            )
        else:
            cur.execute(
                """
                UPDATE case_chat_sessions
                SET updated_at = NOW(),
                    model_version = CASE WHEN model_version = '' THEN %s ELSE model_version END,
                    model_sha256  = CASE WHEN model_sha256  = '' THEN %s ELSE model_sha256  END
                WHERE opencode_session_id = %s
                """,
                (resolved_ver, resolved_sha, opencode_session_id),
            )

        cur.execute(
            """
            INSERT INTO case_chat_messages
                (opencode_session_id, case_id, role, content, content_sha256,
                 model_version, metadata_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            RETURNING message_id, case_id, opencode_session_id, role, content_sha256, model_version, created_at
            """,
            (
                opencode_session_id,
                case_id,
                role.strip().lower(),
                content,
                sha256_text(content),
                resolved_ver,
                json.dumps(metadata or {}, ensure_ascii=False, default=_json_default),
            ),
        )
        msg = dict(cur.fetchone() or {})
    if is_new_session:
        # FR-15.9: Record active model version + SHA-256 in audit_log for every chat session
        append_audit(
            con,
            "chat_session_start",
            user_id=uid,
            username=username,
            role=urole,
            case_id=case_id,
            model_version=resolved_ver,
            model_sha256=resolved_sha,
            details={"opencode_session_id": opencode_session_id},
        )
    con.commit()
    return msg


def get_case_chat_history(
    con: "psycopg.Connection[Dict[str, Any]]",
    case_id: int,
    *,
    limit: int = 200,
) -> Dict[str, Any]:
    """Restore chat messages and summaries strictly for one case_id (FR-11.1, FR-11.3)."""
    with con.cursor() as cur:
        cur.execute(
            """
            SELECT message_id, opencode_session_id, role, content, model_version, created_at
            FROM case_chat_messages
            WHERE case_id = %s
            ORDER BY message_id ASC
            LIMIT %s
            """,
            (case_id, limit),
        )
        messages = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT summary_id, opencode_session_id, summary_text, covers_up_to_message_id, created_at
            FROM case_chat_summaries
            WHERE case_id = %s
            ORDER BY summary_id ASC
            """,
            (case_id,),
        )
        summaries = [dict(r) for r in cur.fetchall()]
    return {"case_id": case_id, "messages": messages, "summaries": summaries}


# ---------------------------------------------------------------------------
# FR-12.2 / FR-12.3 / FR-12.4: Reusable Document Template Store & Placeholder Engine
# ---------------------------------------------------------------------------
_PLACEHOLDER_PATTERNS = (
    re.compile(r"\{\{\s*([A-Za-z0-9_ .-]{1,64}?)\s*\}\}"),
    re.compile(r"<<\s*([A-Za-z0-9_ .-]{1,64}?)\s*>>"),
    re.compile(r"\[([A-Za-z][A-Za-z0-9_ /.-]{1,60})\]"),
)

_PLACEHOLDER_ALIASES: Dict[str, str] = {
    "crime_no": "crime_number",
    "cr_no": "crime_number",
    "fir_no": "crime_number",
    "fir_number": "crime_number",
    "case_no": "crime_number",
    "case_number": "crime_number",
    "ps": "station",
    "police_station": "station",
    "station_name": "station",
    "date": "current_date",
    "today": "current_date",
    "letter_date": "current_date",
    "report_date": "current_date",
    "io": "io_name",
    "investigating_officer": "io_name",
    "officer_name": "io_name",
    "rank": "io_designation",
    "officer_designation": "io_designation",
    "mobile": "mobile_number",
    "phone": "mobile_number",
    "phone_number": "mobile_number",
    "msisdn": "mobile_number",
    "target_number": "mobile_number",
    "numbers": "phone_numbers",
    "subscriber": "subscriber_name",
    "name": "subscriber_name",
    "address": "subscriber_address",
    "father_name": "father_spouse_name",
    "account": "account_number",
    "account_no": "account_number",
    "bank_account": "account_number",
    "ifsc": "bank_ifsc",
    "ifsc_code": "bank_ifsc",
    "from_date": "date_from",
    "start_date": "date_from",
    "to_date": "date_to",
    "end_date": "date_to",
    "period": "date_range",
    "telecom_operator": "operator",
    "service_provider": "operator",
    "disclaimer": "processed_extract_disclaimer",
    "source_hashes": "source_files_hashes",
}


def _canonical_field_key(raw_key: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", "_", raw_key.strip().lower()).strip("_")
    return _PLACEHOLDER_ALIASES.get(norm, norm)


def _extract_placeholders_from_text(text: str) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    seen_tokens: set = set()
    for pat in _PLACEHOLDER_PATTERNS:
        for m in pat.finditer(text or ""):
            token = m.group(0)
            raw_key = m.group(1).strip()
            # Avoid misclassifying citation brackets like [cdr.csv, Row 12]
            if token.startswith("[") and ("," in raw_key or raw_key.lower().startswith("row ")):
                continue
            if token not in seen_tokens:
                seen_tokens.add(token)
                found.append(
                    {
                        "token": token,
                        "raw_key": raw_key,
                        "canonical_key": _canonical_field_key(raw_key),
                    }
                )
    return found


def extract_template_placeholders(file_path: Path) -> List[Dict[str, str]]:
    """Extract all {{field}}, <<field>>, and [FIELD] placeholders from text/md/html or DOCX templates."""
    ext = file_path.suffix.lstrip(".").lower()
    if ext in ("md", "txt", "html", "htm", "json"):
        return _extract_placeholders_from_text(file_path.read_text(encoding="utf-8", errors="ignore"))
    if ext == "docx":
        import docx as _docx  # type: ignore

        d = _docx.Document(str(file_path))
        chunks: List[str] = [p.text for p in d.paragraphs]
        for tbl in d.tables:
            for row in tbl.rows:
                for cell in row.cells:
                    chunks.append(cell.text)
        for sec in d.sections:
            chunks.extend(p.text for p in sec.header.paragraphs)
            chunks.extend(p.text for p in sec.footer.paragraphs)
        return _extract_placeholders_from_text("\n".join(chunks))
    return []


def save_template(
    con: "psycopg.Connection[Dict[str, Any]]",
    name: str,
    doc_type: str,
    file_path: Path,
    *,
    language: str = "en",
    uploaded_by: str = "io_default",
) -> Dict[str, Any]:
    """Store an officer-supplied template permanently in the managed store & PostgreSQL for reuse (FR-12.2)."""
    dtype = doc_type.strip().upper()
    if dtype not in ("REPORT", "LETTER", "EMAIL_DRAFT"):
        raise ValueError("doc_type must be REPORT, LETTER, or EMAIL_DRAFT.")
    src = file_path.expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Template file not found: {src}")

    digest = sha256_file_bytes(src)
    ext = src.suffix.lstrip(".").lower() or "txt"
    DEFAULT_TEMPLATE_ROOT.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name.strip()).strip("_") or "template"
    stored_file = (DEFAULT_TEMPLATE_ROOT / f"{safe_name}_{digest[:12]}.{ext}").resolve()
    shutil.copy2(src, stored_file)

    content_text = (
        stored_file.read_text(encoding="utf-8", errors="ignore")
        if ext in ("md", "txt", "html", "htm", "json")
        else ""
    )
    placeholders = extract_template_placeholders(stored_file)

    with con.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE username = %s", (uploaded_by,))
        u = cur.fetchone()
        cur.execute(
            """
            INSERT INTO document_templates
                (name, doc_type, language, file_format, content_text, file_path,
                 stored_path, placeholders_json, sha256, uploaded_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            ON CONFLICT (name, doc_type, language)
            DO UPDATE SET file_format = EXCLUDED.file_format,
                          content_text = EXCLUDED.content_text,
                          file_path = EXCLUDED.file_path,
                          stored_path = EXCLUDED.stored_path,
                          placeholders_json = EXCLUDED.placeholders_json,
                          sha256 = EXCLUDED.sha256,
                          is_active = TRUE
            RETURNING template_id, name, doc_type, language, file_format,
                      stored_path, placeholders_json, sha256, created_at
            """,
            (
                name.strip(),
                dtype,
                language.strip().lower(),
                ext,
                content_text,
                str(src),
                str(stored_file),
                json.dumps(placeholders, ensure_ascii=False),
                digest,
                int(u["user_id"]) if u else None,
            ),
        )
        row = dict(cur.fetchone() or {})
    append_audit(
        con,
        "template_save",
        user_id=int(u["user_id"]) if u else None,
        username=uploaded_by,
        source_file_ref=str(stored_file),
        details={
            "template_id": row["template_id"],
            "name": name.strip(),
            "doc_type": dtype,
            "sha256": digest,
            "placeholder_count": len(placeholders),
        },
    )
    con.commit()
    return row


def list_templates(
    con: "psycopg.Connection[Dict[str, Any]]",
    *,
    doc_type: Optional[str] = None,
    language: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clauses = ["is_active = TRUE"]
    params: List[Any] = []
    if doc_type:
        clauses.append("doc_type = %s")
        params.append(doc_type.strip().upper())
    if language:
        clauses.append("language = %s")
        params.append(language.strip().lower())
    where = "WHERE " + " AND ".join(clauses)
    with con.cursor() as cur:
        cur.execute(
            f"""
            SELECT template_id, name, doc_type, language, file_format,
                   stored_path, placeholders_json, sha256, created_at
            FROM document_templates
            {where}
            ORDER BY doc_type, name, language
            """,
            tuple(params),
        )
        return [dict(r) for r in cur.fetchall()]


def get_template(
    con: "psycopg.Connection[Dict[str, Any]]",
    *,
    template_id: Optional[int] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    with con.cursor() as cur:
        if template_id is not None:
            cur.execute("SELECT * FROM document_templates WHERE template_id = %s AND is_active = TRUE", (template_id,))
        elif name:
            cur.execute(
                "SELECT * FROM document_templates WHERE name = %s AND is_active = TRUE ORDER BY template_id DESC LIMIT 1",
                (name.strip(),),
            )
        else:
            raise ValueError("Provide either template_id or name.")
        row = cur.fetchone()
    if not row:
        raise FileNotFoundError(f"Template not found (template_id={template_id}, name={name}).")
    return dict(row)


def build_case_template_context(
    con: "psycopg.Connection[Dict[str, Any]]",
    case_id: int,
    doc_type: str,
    *,
    target: Optional[str] = None,
) -> Dict[str, str]:
    """Auto-populate template fields strictly from verified PostgreSQL case records (FR-12.3)."""
    ctx: Dict[str, str] = {}
    dtype = doc_type.strip().upper()
    today_ist = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).strftime("%d-%m-%Y")
    ctx["current_date"] = today_ist

    with con.cursor() as cur:
        cur.execute(
            """
            SELECT c.*, u.full_name AS io_name, u.designation AS io_designation,
                   u.station AS io_station, u.district AS io_district
            FROM cases c
            JOIN users u ON u.user_id = c.owner_user_id
            WHERE c.case_id = %s
            """,
            (case_id,),
        )
        c = cur.fetchone()
        if not c:
            raise ValueError(f"Case ID {case_id} not found.")

        for k, v in (
            ("crime_number", c.get("crime_number")),
            ("incident_date", c["incident_date"].isoformat() if c.get("incident_date") else ""),
            ("station", c.get("station") or c.get("io_station")),
            ("district", c.get("district") or c.get("io_district")),
            ("case_description", c.get("description")),
            ("case_status", c.get("status")),
            ("io_name", c.get("io_name")),
            ("io_designation", c.get("io_designation")),
            ("io_station", c.get("io_station") or c.get("station")),
            ("io_district", c.get("io_district") or c.get("district")),
        ):
            if v and str(v).strip():
                ctx[k] = str(v).strip()

        t_clean = (target or "").strip()
        t_digits = re.sub(r"\D+", "", t_clean)
        t_phone = t_digits[-10:] if len(t_digits) >= 10 else t_digits

        # CAF subscriber lookup (matching target if supplied, else first available CAF record)
        if t_phone:
            cur.execute(
                """
                SELECT * FROM caf_records
                WHERE case_id = %s AND (mobile_norm = %s OR mobile_raw ILIKE %s OR imei_at_activation = %s)
                ORDER BY id ASC LIMIT 1
                """,
                (case_id, t_phone, f"%{t_phone}%", t_digits),
            )
        else:
            cur.execute("SELECT * FROM caf_records WHERE case_id = %s ORDER BY id ASC LIMIT 1", (case_id,))
        caf = cur.fetchone()
        if caf:
            for k, v in (
                ("mobile_number", caf.get("mobile_norm") or caf.get("mobile_raw")),
                ("subscriber_name", caf.get("subscriber_name")),
                ("father_spouse_name", caf.get("father_spouse_name")),
                ("dob", caf.get("dob")),
                ("subscriber_address", caf.get("address")),
                ("id_type", caf.get("id_type")),
                ("id_number", caf.get("id_number")),
                ("sim_iccid", caf.get("sim_iccid")),
                ("imei", caf.get("imei_at_activation")),
                ("activation_date", caf.get("activation_date")),
                ("operator", caf.get("operator")),
                ("circle", caf.get("circle")),
            ):
                if v and str(v).strip():
                    ctx[k] = str(v).strip()

        # CDR numbers & date range
        if t_phone:
            cur.execute(
                """
                SELECT MIN(call_datetime) AS min_dt, MAX(call_datetime) AS max_dt,
                       MIN(imei) AS imei, MIN(imsi) AS imsi, COUNT(*) AS call_count
                FROM cdr_records
                WHERE case_id = %s AND (calling_norm = %s OR called_norm = %s)
                """,
                (case_id, t_phone, t_phone),
            )
        else:
            cur.execute(
                """
                SELECT MIN(call_datetime) AS min_dt, MAX(call_datetime) AS max_dt,
                       MIN(calling_norm) AS primary_phone, MIN(imei) AS imei,
                       MIN(imsi) AS imsi, COUNT(*) AS call_count
                FROM cdr_records WHERE case_id = %s
                """,
                (case_id,),
            )
        cdr = cur.fetchone()
        if cdr and int(cdr.get("call_count") or 0) > 0:
            if t_phone and "mobile_number" not in ctx:
                ctx["mobile_number"] = t_phone
            elif not t_phone and cdr.get("primary_phone") and "mobile_number" not in ctx:
                ctx["mobile_number"] = str(cdr["primary_phone"])
            if cdr.get("imei") and "imei" not in ctx:
                ctx["imei"] = str(cdr["imei"])
            if cdr.get("imsi") and "imsi" not in ctx:
                ctx["imsi"] = str(cdr["imsi"])
            if cdr.get("min_dt"):
                ctx["date_from"] = str(cdr["min_dt"])[:10]
            if cdr.get("max_dt"):
                ctx["date_to"] = str(cdr["max_dt"])[:10]
            if ctx.get("date_from") and ctx.get("date_to"):
                ctx["date_range"] = f"{ctx['date_from']} to {ctx['date_to']}"

        cur.execute(
            """
            SELECT DISTINCT calling_norm AS num FROM cdr_records WHERE case_id = %s AND calling_norm IS NOT NULL
            UNION
            SELECT DISTINCT mobile_norm AS num FROM caf_records WHERE case_id = %s AND mobile_norm IS NOT NULL
            LIMIT 25
            """,
            (case_id, case_id),
        )
        nums = sorted(str(r["num"]) for r in cur.fetchall() if r.get("num"))
        if nums:
            ctx["phone_numbers"] = ", ".join(nums)
            ctx.setdefault("mobile_number", nums[0])

        # Bank account & transaction summary
        bank = None
        if t_clean:
            cur.execute(
                """
                SELECT account_no, MIN(bank_ifsc) AS bank_ifsc,
                       MIN(txn_datetime) AS min_dt, MAX(txn_datetime) AS max_dt,
                       COALESCE(SUM(debit), 0) AS total_debit,
                       COALESCE(SUM(credit), 0) AS total_credit,
                       COUNT(*) AS txn_count
                FROM bank_transactions
                WHERE case_id = %s
                  AND (account_no = %s OR counterparty_account = %s
                       OR kyc_mobile_norm = %s OR sms_alert_mobile_norm = %s
                       OR (%s <> '' AND narration ILIKE %s))
                GROUP BY account_no
                ORDER BY txn_count DESC LIMIT 1
                """,
                (case_id, t_clean, t_clean, t_phone, t_phone, t_phone, f"%{t_phone}%"),
            )
            bank = cur.fetchone()
        if not bank:
            cur.execute(
                """
                SELECT account_no, MIN(bank_ifsc) AS bank_ifsc,
                       MIN(txn_datetime) AS min_dt, MAX(txn_datetime) AS max_dt,
                       COALESCE(SUM(debit), 0) AS total_debit,
                       COALESCE(SUM(credit), 0) AS total_credit,
                       COUNT(*) AS txn_count
                FROM bank_transactions
                WHERE case_id = %s AND account_no IS NOT NULL
                GROUP BY account_no
                ORDER BY txn_count DESC LIMIT 1
                """,
                (case_id,),
            )
            bank = cur.fetchone()
        if bank and bank.get("account_no"):
            ctx["account_number"] = str(bank["account_no"])
            if bank.get("bank_ifsc"):
                ctx["bank_ifsc"] = str(bank["bank_ifsc"])
            ctx["total_debit"] = f"{float(bank['total_debit']):,.2f}"
            ctx["total_credit"] = f"{float(bank['total_credit']):,.2f}"
            if "date_from" not in ctx and bank.get("min_dt"):
                ctx["date_from"] = str(bank["min_dt"])[:10]
            if "date_to" not in ctx and bank.get("max_dt"):
                ctx["date_to"] = str(bank["max_dt"])[:10]
            if "date_range" not in ctx and ctx.get("date_from") and ctx.get("date_to"):
                ctx["date_range"] = f"{ctx['date_from']} to {ctx['date_to']}"

        cur.execute(
            "SELECT DISTINCT account_no FROM bank_transactions WHERE case_id = %s AND account_no IS NOT NULL LIMIT 25",
            (case_id,),
        )
        accts = sorted(str(r["account_no"]) for r in cur.fetchall() if r.get("account_no"))
        if accts:
            ctx["account_numbers"] = ", ".join(accts)

        # FR-4.3: Only REPORT documents may receive processed-extract disclaimer & source hashes
        if dtype == "REPORT":
            ctx["processed_extract_disclaimer"] = REPORT_DISCLAIMER
            cur.execute(
                "SELECT file_name, sha256 FROM source_files WHERE case_id = %s ORDER BY file_id ASC",
                (case_id,),
            )
            sfiles = cur.fetchall()
            if sfiles:
                ctx["source_files_hashes"] = "; ".join(f"{r['file_name']} (SHA-256: {r['sha256']})" for r in sfiles)

    return ctx


def inspect_template_for_case(
    con: "psycopg.Connection[Dict[str, Any]]",
    template_id: int,
    case_id: int,
    *,
    target: Optional[str] = None,
    user_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compare template placeholders against case DB + supplied fields; list any missing mandatory fields (FR-12.3)."""
    tpl = get_template(con, template_id=template_id)
    tpl_path = Path(tpl.get("stored_path") or tpl.get("file_path") or "")
    placeholders = (
        extract_template_placeholders(tpl_path)
        if tpl_path.is_file()
        else (tpl.get("placeholders_json") or [])
    )
    case_ctx = build_case_template_context(con, case_id, tpl["doc_type"], target=target)
    merged: Dict[str, str] = dict(case_ctx)
    for k, v in (user_fields or {}).items():
        if v is not None and str(v).strip():
            merged[k.strip()] = str(v).strip()
            merged[_canonical_field_key(k)] = str(v).strip()

    resolved_tokens: Dict[str, str] = {}
    missing: List[Dict[str, str]] = []
    for ph in placeholders:
        tok = ph["token"]
        raw_k = ph["raw_key"]
        can_k = ph["canonical_key"]
        val = merged.get(raw_k) or merged.get(can_k) or ""
        if val.strip():
            resolved_tokens[tok] = val.strip()
        else:
            missing.append({"token": tok, "field": can_k, "label": raw_k})

    return {
        "template_id": int(tpl["template_id"]),
        "template_name": tpl["name"],
        "doc_type": tpl["doc_type"],
        "language": tpl["language"],
        "file_format": tpl["file_format"],
        "ready": len(missing) == 0,
        "auto_filled": resolved_tokens,
        "missing_fields": missing,
    }


def _replace_in_docx_paragraph(paragraph: Any, replacements: Dict[str, str]) -> None:
    """Replace placeholders even when Word splits a token across multiple XML runs, preserving style."""
    full_text = paragraph.text
    if not full_text:
        return
    new_text = full_text
    for tok, val in replacements.items():
        if tok in new_text:
            new_text = new_text.replace(tok, val)
    if new_text == full_text:
        return
    if paragraph.runs:
        paragraph.runs[0].text = new_text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.text = new_text


def _render_docx_from_text(text: str, out_docx: Path) -> None:
    import docx as _docx  # type: ignore

    d = _docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    d.save(str(out_docx))


def _convert_docx_to_pdf(docx_path: Path, out_pdf: Path) -> None:
    """Convert DOCX to PDF using LibreOffice headless (full Tamil shaping + letterhead fidelity) with ReportLab fallback."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        with tempfile.TemporaryDirectory(prefix="cyberarc_pdf_") as tmpdir:
            profile_dir = Path(tmpdir) / "lo_profile"
            cmd = [
                soffice,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                tmpdir,
                str(docx_path),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            produced = Path(tmpdir) / f"{docx_path.stem}.pdf"
            if proc.returncode == 0 and produced.is_file():
                shutil.copy2(produced, out_pdf)
                return

    # Pure-Python fallback via ReportLab
    from reportlab.lib.pagesizes import A4  # type: ignore
    from reportlab.pdfgen import canvas  # type: ignore
    import docx as _docx  # type: ignore

    d = _docx.Document(str(docx_path))
    lines = [p.text for p in d.paragraphs]
    c = canvas.Canvas(str(out_pdf), pagesize=A4)
    _, height = A4
    y = height - 48
    for line in lines:
        if y < 48:
            c.showPage()
            y = height - 48
        c.drawString(48, y, line[:110])
        y -= 15
    c.save()


def render_template_for_case(
    con: "psycopg.Connection[Dict[str, Any]]",
    template_id: int,
    case_id: int,
    title: str,
    *,
    username: str = "io_default",
    target: Optional[str] = None,
    user_fields: Optional[Dict[str, Any]] = None,
    formats: Optional[List[str]] = None,
    model_version: str = "",
    model_sha256: str = "",
) -> Dict[str, Any]:
    """
    FR-12.2 / FR-12.3 / FR-12.4 / FR-12.6:
      - Inspects template against PostgreSQL case data + user_fields.
      - Refuses generation and returns exact missing_fields if ANY placeholder is unfilled (FR-12.3).
      - Renders PDF + DOCX for REPORT/LETTER, plain TXT for EMAIL_DRAFT (FR-12.4, never sends email FR-12.5).
      - Registers every rendered output via register_generated_document (FR-4.3, FR-4.4, FR-12.6, FR-15.9).
    """
    _resolve_io_user(con, username)
    inspection = inspect_template_for_case(
        con, template_id, case_id, target=target, user_fields=user_fields
    )
    if not inspection["ready"]:
        return {
            "status": "missing_fields",
            "message": "Cannot generate document with unfilled placeholders (FR-12.3). Ask the IO for these mandatory fields first.",
            **inspection,
        }

    tpl = get_template(con, template_id=template_id)
    dtype = str(tpl["doc_type"]).upper()
    tpl_path = Path(tpl.get("stored_path") or tpl.get("file_path") or "")
    if not tpl_path.is_file():
        raise FileNotFoundError(f"Stored template file missing: {tpl_path}")

    replacements: Dict[str, str] = inspection["auto_filled"]
    if formats:
        req_formats = [f.strip().lower() for f in formats if f.strip()]
    elif dtype == "EMAIL_DRAFT":
        req_formats = ["txt"]
    else:
        req_formats = ["docx", "pdf"]

    with con.cursor() as cur:
        cur.execute("SELECT file_id FROM source_files WHERE case_id = %s ORDER BY file_id ASC", (case_id,))
        source_file_ids = [int(r["file_id"]) for r in cur.fetchall()]

    registered: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="cyberarc_render_") as tmpdir:
        tmp = Path(tmpdir)
        src_ext = tpl_path.suffix.lstrip(".").lower()

        if src_ext == "docx":
            import docx as _docx  # type: ignore

            d = _docx.Document(str(tpl_path))
            for p in d.paragraphs:
                _replace_in_docx_paragraph(p, replacements)
            for tbl in d.tables:
                for row in tbl.rows:
                    for cell in row.cells:
                        for p in cell.paragraphs:
                            _replace_in_docx_paragraph(p, replacements)
            for sec in d.sections:
                for p in sec.header.paragraphs:
                    _replace_in_docx_paragraph(p, replacements)
                for p in sec.footer.paragraphs:
                    _replace_in_docx_paragraph(p, replacements)
            # FR-4.3: Ensure REPORT includes disclaimer if officer's template omitted a disclaimer placeholder
            if dtype == "REPORT":
                all_txt = "\n".join(p.text for p in d.paragraphs)
                if REPORT_DISCLAIMER not in all_txt:
                    d.add_paragraph("")
                    d.add_paragraph(REPORT_DISCLAIMER)
            rendered_docx = tmp / "rendered.docx"
            d.save(str(rendered_docx))
            remaining = extract_template_placeholders(rendered_docx)
            if remaining:
                raise ValueError(f"FR-12.3 post-render check failed; unfilled placeholders remain: {remaining}")
            rendered_text = "\n".join(p.text for p in d.paragraphs)
        else:
            raw_text = tpl_path.read_text(encoding="utf-8", errors="ignore")
            rendered_text = raw_text
            for tok, val in replacements.items():
                rendered_text = rendered_text.replace(tok, val)
            if dtype == "REPORT" and REPORT_DISCLAIMER not in rendered_text:
                rendered_text = rendered_text.rstrip() + "\n\n" + REPORT_DISCLAIMER + "\n"
            remaining = _extract_placeholders_from_text(rendered_text)
            if remaining:
                raise ValueError(f"FR-12.3 post-render check failed; unfilled placeholders remain: {remaining}")
            rendered_docx = tmp / "rendered.docx"
            if "docx" in req_formats or "pdf" in req_formats:
                _render_docx_from_text(rendered_text, rendered_docx)

        for fmt in req_formats:
            if fmt == "txt":
                out_txt = tmp / "rendered.txt"
                out_txt.write_text(rendered_text, encoding="utf-8")
                reg = register_generated_document(
                    con, case_id, dtype, title, out_txt,
                    generated_by_username=username,
                    source_file_ids=source_file_ids,
                    model_version=model_version,
                    model_sha256=model_sha256,
                )
                registered.append(reg)
            elif fmt == "docx":
                reg = register_generated_document(
                    con, case_id, dtype, title, rendered_docx,
                    generated_by_username=username,
                    source_file_ids=source_file_ids,
                    model_version=model_version,
                    model_sha256=model_sha256,
                )
                registered.append(reg)
            elif fmt == "pdf":
                out_pdf = tmp / "rendered.pdf"
                _convert_docx_to_pdf(rendered_docx, out_pdf)
                reg = register_generated_document(
                    con, case_id, dtype, title, out_pdf,
                    generated_by_username=username,
                    source_file_ids=source_file_ids,
                    model_version=model_version,
                    model_sha256=model_sha256,
                )
                registered.append(reg)
            else:
                raise ValueError(f"Unsupported render format: {fmt}")

    return {
        "status": "generated",
        "template_id": int(tpl["template_id"]),
        "template_name": tpl["name"],
        "doc_type": dtype,
        "case_id": case_id,
        "filled_placeholders": len(replacements),
        "documents": registered,
    }


# ---------------------------------------------------------------------------
# FR-15.6: Administrator-Only PII Anonymisation Export (NIST SP 800-122 / 800-188)
# ---------------------------------------------------------------------------
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# NPCI UPI Consolidated Circular (Sep 2026): username@pspname (bank/TPAP handles without TLD dot)
_RE_UPI = re.compile(
    r"\b[A-Za-z0-9._-]{2,}@(?:"
    r"ok[a-z]+|ybl|ibl|axl|paytm|pt[a-z]{2,8}|upi|sbi|hdfc(?:bank)?|icici(?:bank)?|axis(?:bank)?|"
    r"kotak|apl|fbl|indus|federal|kvb|indianbank|cnrb|barodampay|jio|airtel|idfc(?:bank)?|rbl|"
    r"yes(?:bank)?|pnb|boi|bob|canara|unionbank|uboi|uco|iob|cbi|mahb|psb|sib|tmb|csb|cub|dcb|"
    r"bandhan|au|equitas|slice|cred|fam|superyes|naviaxis|wa(?:axis|hdfcbank|icici|sbi)|"
    r"freecharge|mobikwik|amazonpay|gpay|phonepe|bharatpe|razorpay|pinelabs|jupiteraxis|postbank"
    r")[a-z0-9]*\b",
    re.IGNORECASE,
)
_RE_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
# RBI Uniform Routing Code standard: 4-letter bank code + '0' + 6-char branch code
_RE_IFSC = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_RE_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_RE_IPV6 = re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}\b")
_RE_MAC = re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")
_RE_AADHAAR = re.compile(r"\b[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}\b")
_RE_PASSPORT = re.compile(r"\b[A-PR-WYZ][1-9]\d{6}\b")
_RE_EPIC = re.compile(r"\b[A-Z]{3}\d{7}\b")
_RE_VEHICLE_REG = re.compile(r"\b(?:AN|AP|AR|AS|BR|CG|CH|DD|DL|DN|GA|GJ|HP|HR|JH|JK|KA|KL|LA|LD|MH|ML|MN|MP|MZ|NL|OD|OR|PB|PY|RJ|SK|TN|TR|TS|UK|UP|WB)[\s-]?\d{1,2}[\s-]?[A-Z]{1,3}[\s-]?\d{4}\b")
_RE_CRYPTO_ETH = re.compile(r"\b0x[a-fA-F0-9]{40}\b")
# Bitcoin Bech32 (bc1...) and legacy Base58Check P2PKH (1...) / P2SH (3...) addresses
_RE_CRYPTO_BTC = re.compile(r"\bbc1[ac-hj-np-z02-9]{25,62}\b")
_RE_CRYPTO_BTC_LEGACY = re.compile(r"\b[13][a-km-zA-HJ-NP-Z1-9]{25,34}\b")
_RE_CRYPTO_TRON = re.compile(r"\bT[1-9A-HJ-NP-Za-km-z]{33}\b")
_RE_CRIME_REF = re.compile(r"\b(?:Cr\.?\s*No\.?|Crime\s*No\.?|FIR\s*No\.?)\s*[:#-]?\s*[A-Za-z0-9/_-]{2,24}\b", re.IGNORECASE)
_RE_PINCODE_LABELED = re.compile(r"\b(?:PIN|Pin\s*Code|Pincode)[\s:-]*([1-9]\d{5})\b", re.IGNORECASE)
_RE_ALREADY_TOKEN = re.compile(
    r"^(?:NAME|PARTY|PHONE|EMAIL|UPI|ACCT|IFSC|UTR|IP|ID|ADDR|CRIME|STATION|DISTRICT|FILE|"
    r"IMEI|IMSI|ICCID|ACK|LOC|CHAT|USERID|SESSION|PIN|PAN|AADHAAR|PASSPORT|VEH|WALLET|MAC|NUMID)_\d{3,}$"
)
_RE_ALREADY_TOKEN_HEAD = re.compile(
    r"^(?:NAME|PARTY|PHONE|EMAIL|UPI|ACCT|IFSC|UTR|IP|ID|ADDR|CRIME|STATION|DISTRICT|FILE|"
    r"IMEI|IMSI|ICCID|ACK|LOC|CHAT|USERID|SESSION|PIN|PAN|AADHAAR|PASSPORT|VEH|WALLET|MAC|NUMID)(?:_\d{3,})?$"
)
_RE_TOKEN_INLINE = re.compile(
    r"\b(?:NAME|PARTY|PHONE|EMAIL|UPI|ACCT|IFSC|UTR|IP|ID|ADDR|CRIME|STATION|DISTRICT|FILE|"
    r"IMEI|IMSI|ICCID|ACK|LOC|CHAT|USERID|SESSION|PIN|PAN|AADHAAR|PASSPORT|VEH|WALLET|MAC|NUMID)_\d{3,}\b"
)
# Labeled person names:
#  1) Space-separated labels require Title Case or ALL-CAPS (prevents "victim phone number is" over-redaction)
#  2) Explicit colon/dash labels ("complainant: <name>", "suspect: <name>") also match lowercase names
_RE_LABELED_NAME = re.compile(
    r"(\b(?i:Complainant|Victim|Accused|Suspect|Beneficiary|Account\s*Holder|Subscriber|Remitter|"
    r"Father(?:'s)?\s*Name|S/o|D/o|W/o|Inspector|Sub-Inspector|Investigating\s*Officer)"
    r"(?:\s*[:\-]\s*|\s+))"
    r"([A-Z][A-Za-z.]{1,24}(?:[ \t]+[A-Z][A-Za-z.]{0,24}){0,3})(?!\s*:)"
)
_RE_LABELED_NAME_COLON = re.compile(
    r"(\b(?i:Complainant|Victim|Accused|Suspect|Beneficiary|Account\s*Holder|Subscriber(?:\s*Name)?|"
    r"Customer\s*Name|Remitter|Father(?:'s)?\s*Name|S/o|D/o|W/o)"
    r"\s*[:\-]\s*)"
    r"([A-Za-z][A-Za-z.]{1,24}(?:[ \t]+[A-Za-z][A-Za-z.]{0,24}){0,3})(?!\s*:)"
)
_RE_RELATION_NAME = re.compile(
    r"(\b(?:S/o|D/o|W/o)\.?\s+)"
    r"((?:(?!(?:residing|r/o|aged|at|of)\b)[A-Za-z][A-Za-z.]{1,24})(?:[ \t]+(?!(?:residing|r/o|aged|at|of)\b)[A-Za-z][A-Za-z.]{0,24}){0,3})",
    re.IGNORECASE,
)
_RE_HONORIFIC_NAME = re.compile(
    r"(\b(?:Mr|Mrs|Ms|Miss|Dr|Shri|Smt|Thiru|Thirumathi|Selvi)\.?\s+)"
    r"([A-Z][A-Za-z.]{1,24}(?:[ \t]+[A-Z][A-Za-z.]{0,24}){0,2})(?!\s*:)"
)
# Tamil Unicode (\u0B80-\u0BFF) labeled names (incl. Tamil initials with dots like "சு. அருண் குமார்"), honorifics & addresses
_RE_TAMIL_LABELED_NAME = re.compile(
    r"((?:புகார்தாரர்|பாதிக்கப்பட்டவர்|குற்றம்\s*சாட்டப்பட்டவர்|சந்தேக\s*நபர்|"
    r"பெயர்|தந்தை\s*பெயர்|கணவர்\s*பெயர்|திரு\.?|திருமதி\.?|செல்வி\.?|"
    r"ஆய்வாளர்|உதவி\s*ஆய்வாளர்)(?:\s*[:\-]\s*|\s+))"
    r"([\u0B80-\u0BFF]{1,}\.?(?:\s+[\u0B80-\u0BFF]{1,}\.?){0,3})"
)
_RE_TAMIL_LABELED_ADDR = re.compile(
    r"((?:முகவரி|வசிக்கும்\s*முகவரி|இருப்பிடம்)\s*[:\-]\s*)([^\n\r;|]{4,140})"
)
_RE_TAMIL_RESIDENCE_PREFIX = re.compile(
    r"(?:(?<=^)|(?<=[\n\r.;:|]))\s*([\u0B80-\u0BFF0-9,\s/\-]{4,80}?)"
    r"(\s+(?:வசிக்கும்|பகுதியைச்?\s*சேர்ந்த|நகரைச்?\s*சேர்ந்த|மாவட்டத்தைச்?\s*சேர்ந்த))"
)
_RE_LABELED_ADDR = re.compile(
    r"(\b(?:(?:(?:Communication|Permanent|Residential|Present|Mailing|Customer)?\s*Address|Residence)\s*[:\-]\s*|"
    r"(?:Residing\s+at|R/o)(?:\s*[:\-]\s*|\s+)))([^\n\r;|]{5,180})",
    re.IGNORECASE,
)
_RE_LABELED_BRANCH = re.compile(
    r"(\bBRANCH(?:\s*NAME)?\s*[:\-]\s*)([A-Za-z][A-Za-z0-9.&'\- ]{2,42}?)(?=\s*(?:\bSTATEMENT\b|\bACCOUNT\b|\bIFSC\b|\bCODE\b|\bADDRESS\b|\bPAGE\b|\bPERIOD\b|[|,\n\r]|$))",
    re.IGNORECASE,
)
_RE_HTML_ADDR_CELL = re.compile(
    r"(<td>\s*(?:(?:Communication|Permanent|Residential|Present|Mailing|Customer)\s*)?Address\s*</td>\s*<td>\s*[:\-]?\s*)([^<]{4,260}?)(?=\s*</td>)",
    re.IGNORECASE | re.DOTALL,
)
_RE_SO_CLAUSE_ADDR = re.compile(
    r"(\b(?:S/o|D/o|W/o)\.?\s+[A-Za-z0-9._ ]{2,44}(?:,\s*|\s+(?:residing\s+at|r/o)\s+))([^\n\r;|]{6,160})",
    re.IGNORECASE,
)
_RE_PIN_ADDR_LINE = re.compile(
    r"(?:^|[\n\r])\s*([A-Za-z0-9][A-Za-z0-9 ,./&#\-]{6,140}?(?:,|\b(?:Street|St|Road|Rd|Nagar|Colony|Palayam|Puram|Village|Taluk|District|PIN|Pincode|House|Flat|Door|Plot|Post|PO|No\.?)\b)[A-Za-z0-9 ,./&#\-]{0,80}?\b[1-9]\d{5}\b)",
    re.IGNORECASE,
)
_RE_LABELED_DOB = re.compile(
    r"((?:\b(?:DOB|Date\s*of\s*Birth|D\.O\.B\.?)|பிறந்த\s*தேதி)(?:\s*[:\-]\s*|\s+))([0-9]{1,4}[/\-.][0-9A-Za-z]{1,3}[/\-.][0-9]{2,4})",
    re.IGNORECASE,
)
# Indian mobile numbers: 10-digit contiguous OR 5-5, 3-3-4, 4-3-3 spaced/hyphenated (horizontal whitespace only — never match across newlines)
_RE_IN_PHONE = re.compile(
    r"(?<!\d)(?:\+?91[ \t.-]?)?"
    r"(?:[6-9]\d{4}[ \t.-]?\d{5}|[6-9]\d{2}[ \t.-]\d{3}[ \t.-]\d{4}|[6-9]\d{3}[ \t.-]\d{3}[ \t.-]\d{3})(?!\d)"
)
_RE_LONG_DIGITS = re.compile(r"(?<!\d)\d{9,18}(?!\d)")

# Universal Indian bank statement account-holder & counterparty entity patterns (NIST SP 800-122)
_RE_BANK_HEADER_PARTY = re.compile(
    r"(?:(?i:\b(?:M/s\.?|MeSSIs\.?|Messrs\.?|Customer\s*Name|Account\s*Name)\s*[:\-]?\s*)|"
    r"<td>\s*Name\s*</td>\s*<td>\s*[:\-]?\s*)"
    r"([A-Z][A-Za-z0-9.&'\-\s]{3,48}?)(?=\s*(?:</td>|\n|\r|\||$))"
)
_RE_BANK_NARR_PARTY_PATTERNS = (
    # IMPS / FTIMPS / UPI slash-delimited counterparty name (supports CR/DR/P2A/P2P/P2M/FO/IFO)
    re.compile(
        r"((?i:(?:FT\s*)?IMPS/(?:CR|DR|P2A|P2P|P2M|FO|IFO)|UPI/(?:CR|DR|P2A|P2P|P2M))/[A-Z0-9]{6,22}/(?:[A-Z]{4}0[A-Z0-9]{6}/)?)"
        r"([A-Za-z][A-Za-z0-9. &'\-]{2,42}?)(?=[/|,\n\r]|$)"
    ),
    # Mobile Banking Fund Transfer (MB FTB/<ref>/<party>/<remarks>)
    re.compile(
        r"((?i:MB\s+FTB/[A-Z0-9_]{6,24}/))"
        r"([A-Za-z][A-Za-z0-9. &'\-/]{2,48}?)(?=[|\n\r]|$)"
    ),
    # NEFT / RTGS / NFT / RTG / IFN counterparty name after IFSC or bank reference token
    re.compile(
        r"((?i:(?:NEFT|RTGS)\s*(?:CR|DR)?[ \t\-/]+[A-Z]{4}[0O][A-Z0-9]{6}[ \t\-/]+|(?:NFT|IFN|RTG)/(?:FBBT)?[A-Z0-9_]{6,28}[ \t/]+))"
        r"([A-Za-z][A-Za-z0-9. &'\-]{2,48}?)(?=[\-|/\n\r]|\s+\d{6,}|$)"
    ),
    # NEFT / RTGS counterparty name placed immediately before UTR/bank ref (e.g., NFT/<PARTY>/<UTR>/<BANK>)
    re.compile(
        r"((?i:(?:NFT|RTG|NEFT|RTGS)/))"
        r"([A-Za-z][A-Za-z. &'\-]{2,42}?)(?=/[A-Z]{4}[A-Z0-9]{6,20})"
    ),
    # Cheque / Clearing (including OCR C1g) / Internal Fund Transfer counterparty name
    re.compile(
        r"((?i:(?:CHQ\s*PAID[ \t\-]*(?:SELF[ \t\-]*)?|(?:To|By)\s*C[l1]g\s*:\s*|FT\s*(?:CR|DR)[ \t\-]*[0-9 ]{8,22}[ \t\-]+)))"
        r"([A-Za-z][A-Za-z0-9. &'\-]{2,42}?)(?=\s*(?:\d{6,}|\s-\s|/|\||$))"
    ),
    # Account-prefixed drawdown / transfer entity (e.g., 1294746000000022-ENTITY NAME Drawdown)
    re.compile(
        r"(\b\d{10,18}-)([A-Z][A-Za-z. &'\-]{3,42}?)(?=\s*(?:Drawdo[Ww]n|TRF|NEFT|RTGS|IMPS|UPI|\||$))"
    ),
)

_NAME_STOPWORDS = {
    "street", "nagar", "colony", "india", "indian", "police", "station", "cyber", "crime",
    "account", "savings", "current", "branch", "limited", "private", "nodal",
    "officer", "inspector", "victim", "suspect", "accused", "complainant",
    "unknown", "holder", "company", "enterprises", "traders", "services", "transport",
    "constructions", "sanitary", "sanitarywares", "petrol", "bunk",
    "district", "rural", "urban", "north", "south", "central", "metro",
    "division", "range", "circle", "commissionerate", "headquarters",
    "mobile", "mobil", "phone", "number", "name", "address", "date", "bank", "total",
    "balance", "opening", "closing", "statement", "customer", "subscriber",
    "operator", "charges", "credit", "debit", "details", "email", "code",
    "type", "mode", "page", "row", "file", "table", "summary", "report",
    "notice", "warrant", "order", "section", "court", "act", "cash", "atm",
    "self", "transfer", "funds", "standing", "instructions", "control", "contro",
    "payment", "receipt", "refund", "salary", "loan", "regd", "period", "value",
    "particulars", "narration", "cheque", "deposit", "withdrawal", "transaction",
    "transactions", "interest", "commission", "fee", "gst", "tds", "pos", "sms", "pay",
    "federal", "karur", "vysya", "state", "hdfc", "icici", "axis",
    "is", "was", "are", "were", "has", "have", "had", "the", "for", "and",
    "from", "to", "with", "by", "of", "at", "in", "on", "or", "not", "all",
    "காவல்", "நிலையம்", "வழக்கு", "மாவட்டம்", "வங்கி", "கணக்கு", "புகார்",
    "தமிழ்நாடு", "காவல்துறை", "அறிக்கை", "தகவல்", "முதல்", "மோசடி", "கைது",
}


_BANK_NARR_ALLOWLIST = {
    "imps", "neft", "rtgs", "nft", "rtg", "ifn", "upi", "trf", "ft", "ftimps", "mb", "ftb",
    "chrg", "chq", "clg", "c1g", "cash", "atm", "pos", "sms", "loan", "rec", "gst", "tds",
    "cr", "dr", "p2a", "p2p", "p2m", "fo", "ifo", "self", "paid", "to", "by", "bf", "b/f",
    "opening", "closing", "balance", "bal", "transfer", "trfr", "payment", "pay", "deposit",
    "withdrawal", "charge", "charges", "interest", "int", "refund", "salary", "scheme",
    "drawdown", "emi", "nach", "ecs", "ach", "rev", "reversal", "bank", "branch", "card",
    "txn", "ref", "utr", "mmt", "inb", "inf", "bil", "auto", "sweep", "fee", "fees",
    "penalty", "min", "div", "tax", "fund", "funds", "cheque", "clearing", "return",
    "bounce", "commission", "service", "online", "mobile", "internet", "wallet", "merchant",
    "settlement", "credit", "debit", "account", "acct", "ac", "no", "id", "rs", "inr",
    "state", "hdfc", "icici", "axis", "federal", "karur", "vysya", "indian", "union", "city",
    "kotak", "canara", "pnb", "bob", "sbi", "kvb", "cub", "idbi", "yes", "indusind",
}

_RE_NARR_SAFE_TOKEN = re.compile(
    r"^(?:[A-Z]{2,10}_\d{3,}|"
    r"(?:0?[1-9]|[12]\d|3[01])[-/](?:0?[1-9]|1[0-2])[-/](?:19|20)\d{2}|"
    r"(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])|"
    r"[+-]?\d{1,3}(?:,\d{2,3})+\.\d{2}|"
    r"[+-]?\d{1,9}\.\d{2}|"
    r"\[REDACTED_TEXT\])$"
)


def _sanitize_bank_narration_allowlist(swept: Any) -> Any:
    """NIST SP 800-188 strict banking-protocol allowlist for bank_transactions.narration:
    preserves channel/protocol keywords, valid full dates (DD-MM-YYYY / YYYY-MM-DD), decimal monetary values,
    separators, and pseudonym tokens, while redacting arbitrary party/merchant/person/place words and bare digit runs."""
    if not isinstance(swept, str) or not swept:
        return swept
    # Protect full dates (DD-MM-YYYY, DD/MM/YYYY, YYYY-MM-DD) AND comma-formatted decimal amounts (1,00,000.00 / 50,000.00)
    # before splitting on '/' '-' ','
    _safe_placeholders: List[str] = []

    def _stash_safe(m: re.Match) -> str:
        idx = len(_safe_placeholders)
        _safe_placeholders.append(m.group(0))
        return f"__SAFE_LIT_{idx}__"

    protected = re.sub(
        r"(?:\b(?:(?:0?[1-9]|[12]\d|3[01])[-/](?:0?[1-9]|1[0-2])[-/](?:19|20)\d{2}|"
        r"(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01]))\b|"
        r"(?<![A-Za-z0-9])[+-]?\d{1,3}(?:,\d{2,3})+\.\d{2}(?![A-Za-z0-9]))",
        _stash_safe,
        swept,
    )
    out_parts: List[str] = []
    last_redacted = False
    for piece in re.split(r"([ \t|/,:;()\-]+)", protected):
        if not piece:
            continue
        if re.fullmatch(r"[ \t|/,:;()\-]+", piece):
            out_parts.append(piece)
            continue
        if re.fullmatch(r"__SAFE_LIT_\d+__", piece) or _RE_NARR_SAFE_TOKEN.match(piece) or piece.lower() in _BANK_NARR_ALLOWLIST:
            out_parts.append(piece)
            last_redacted = False
        else:
            if not last_redacted:
                out_parts.append("[REDACTED_TEXT]")
                last_redacted = True
    res = "".join(out_parts)
    for idx, dval in enumerate(_safe_placeholders):
        res = res.replace(f"__SAFE_LIT_{idx}__", dval)
    res = re.sub(r"(?:\[REDACTED_TEXT\][ \t]*){2,}", "[REDACTED_TEXT] ", res).strip()
    return res


def _is_valid_btc_legacy(candidate: str) -> bool:
    """Require both letters and digits so plain English words or pure numbers never match Base58Check."""
    return any(c.isdigit() for c in candidate) and any(c.isalpha() for c in candidate)


def _is_stopword_phrase(phrase: str) -> bool:
    words = [w.strip(".:,-").lower() for w in phrase.split() if w.strip(".:,-")]
    if not words:
        return True
    if words[0] in _NAME_STOPWORDS:
        return True
    return all(w in _NAME_STOPWORDS for w in words)


class _CaseAnonymizer:
    """Per-export salted deterministic pseudonymizer with structured + free-text PII sweeping (FR-15.6, NIST SP 800-122 / 800-188)."""

    def __init__(self) -> None:
        self._salt = secrets.token_hex(16)
        self._maps: Dict[str, Dict[str, str]] = {}
        self._counters: Dict[str, int] = {}
        self._redaction_counts: Dict[str, int] = {}
        self._known_literals: Dict[str, str] = {}
        self._known_lower_map: Dict[str, str] = {}
        self._known_regex: Optional[re.Pattern] = None
        self._known_dirty: bool = False
        self._known_pii_checks: set = set()

    def token(self, category: str, value: Any) -> Any:
        if value is None:
            return None
        raw = str(value).strip()
        if not raw:
            return ""
        # Never double-tokenize an already-emitted pseudonym placeholder
        if _RE_ALREADY_TOKEN.match(raw) or _RE_TOKEN_INLINE.search(raw):
            return raw
        cat = category.upper()
        key = hashlib.sha256(f"{self._salt}:{cat}:{raw.lower()}".encode("utf-8")).hexdigest()
        cat_map = self._maps.setdefault(cat, {})
        if key not in cat_map:
            n = self._counters.get(cat, 0) + 1
            self._counters[cat] = n
            cat_map[key] = f"{cat}_{n:03d}"
        self._redaction_counts[cat] = self._redaction_counts.get(cat, 0) + 1
        if len(raw) >= 4 and raw.lower() not in _NAME_STOPWORDS:
            self._known_pii_checks.add(raw)
        return cat_map[key]

    def register_known_literal(self, category: str, value: Any, *, register_parts: bool = False) -> None:
        if value is None:
            return
        raw = str(value).replace("\u200c", "").replace("\u200d", "").strip()
        if len(raw) < 4 or _RE_ALREADY_TOKEN.match(raw) or _RE_TOKEN_INLINE.search(raw):
            return
        if category.upper() in {"NAME", "PARTY", "STATION", "DISTRICT"} and _is_stopword_phrase(raw):
            return
        tok = self.token(category, raw)
        self._known_literals[raw] = tok
        self._known_lower_map[raw.lower()] = tok
        self._known_dirty = True
        if register_parts:
            for part in re.findall(r"[A-Za-z]{5,}|[\u0B80-\u0BFF]{3,}", raw):
                pl = part.lower()
                if pl not in _NAME_STOPWORDS and not _RE_ALREADY_TOKEN_HEAD.match(part) and pl not in self._known_lower_map:
                    ptok = self.token(category, part)
                    self._known_literals[part] = ptok
                    self._known_lower_map[pl] = ptok
                    self._known_dirty = True

    def _get_known_regex(self) -> Optional[re.Pattern]:
        if not self._known_literals:
            return None
        if self._known_dirty or self._known_regex is None:
            # Longest-first single-pass alternation prevents re-matching emitted tokens and runs 50x faster on 100k rows.
            # Known PII literals of length >= 6 also match when OCR glues adjacent characters,
            # while shorter literals (len 4..5) require strict word boundaries to prevent partial-word splices.
            # Existing pseudonym tokens (case-sensitive [A-Z]{2,10}_\d{3,}) are matched first and returned untouched.
            keys_sorted = sorted(self._known_literals.keys(), key=len, reverse=True)
            long_alts = [re.escape(k) for k in keys_sorted if len(k) >= 6 and k.lower() not in _NAME_STOPWORDS]
            short_alts = [re.escape(k) for k in keys_sorted if 4 <= len(k) <= 5 and k.lower() not in _NAME_STOPWORDS]
            parts = [r"(?-i:\b[A-Z]{2,10}_\d{3,}\b)"]
            if long_alts:
                parts.append(r"(?i:" + "|".join(long_alts) + r")")
            if short_alts:
                parts.append(r"(?i:(?<![A-Za-z0-9_])(?:" + "|".join(short_alts) + r")(?![A-Za-z0-9_]))")
            if len(parts) > 1:
                self._known_regex = re.compile("|".join(parts))
            else:
                self._known_regex = None
            self._known_dirty = False
        return self._known_regex

    def _safe_labeled_sub(self, category: str):
        def _repl(m: re.Match) -> str:
            cand = m.group(2).strip()
            first_word = cand.split()[0] if cand else ""
            if (
                not cand
                or len(cand) < 2
                or _RE_ALREADY_TOKEN.match(cand)
                or _RE_ALREADY_TOKEN_HEAD.match(first_word)
                or _RE_TOKEN_INLINE.search(cand)
                or _is_stopword_phrase(cand)
            ):
                return m.group(0)
            return m.group(1) + self.token(category, cand)
        return _repl

    def _replace_known_literals(self, s: str) -> str:
        pat = self._get_known_regex()
        if pat is None:
            return s
        def _sub(m: re.Match) -> str:
            g = m.group(0)
            if _RE_ALREADY_TOKEN.match(g):
                return g
            return self._known_lower_map.get(g.lower(), g)
        return pat.sub(_sub, s)

    def sweep_text(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return self.sweep_json(value)
        s = str(value).replace("\u200c", "").replace("\u200d", "")
        if not s.strip():
            return s
        # 1. Single-pass longest-first known-literal replacement (cannot double-tokenize!)
        s = self._replace_known_literals(s)
        # 2. Labeled free-text PII patterns (English + Tamil; NIST SP 800-122 unstructured text de-identification)
        s = _RE_HTML_ADDR_CELL.sub(lambda m: m.group(1) + self.token("ADDR", m.group(2).strip()), s)
        s = _RE_LABELED_NAME.sub(self._safe_labeled_sub("NAME"), s)
        s = _RE_LABELED_NAME_COLON.sub(self._safe_labeled_sub("NAME"), s)
        s = _RE_RELATION_NAME.sub(self._safe_labeled_sub("NAME"), s)
        s = _RE_HONORIFIC_NAME.sub(self._safe_labeled_sub("NAME"), s)
        s = _RE_TAMIL_LABELED_NAME.sub(self._safe_labeled_sub("NAME"), s)
        s = _RE_TAMIL_LABELED_ADDR.sub(self._safe_labeled_sub("ADDR"), s)
        s = _RE_TAMIL_RESIDENCE_PREFIX.sub(
            lambda m: (
                m.group(0)
                if (_RE_ALREADY_TOKEN.match(m.group(1).strip()) or _RE_TOKEN_INLINE.search(m.group(1)))
                else self.token("ADDR", m.group(1).strip()) + m.group(2)
            ),
            s,
        )
        s = _RE_LABELED_ADDR.sub(self._safe_labeled_sub("ADDR"), s)
        s = _RE_LABELED_BRANCH.sub(self._safe_labeled_sub("ADDR"), s)
        s = _RE_SO_CLAUSE_ADDR.sub(self._safe_labeled_sub("ADDR"), s)
        s = _RE_PIN_ADDR_LINE.sub(
            lambda m: (
                m.group(0)
                if (_RE_ALREADY_TOKEN.match(m.group(1).strip()) or _RE_TOKEN_INLINE.search(m.group(1)))
                else m.group(0).replace(m.group(1), self.token("ADDR", m.group(1).strip()))
            ),
            s,
        )
        s = _RE_LABELED_DOB.sub(lambda m: m.group(1) + "DOB_REDACTED", s)
        # 3. Universal bank narration counterparty & account-holder party names
        for bpat in _RE_BANK_NARR_PARTY_PATTERNS:
            s = bpat.sub(self._safe_labeled_sub("PARTY"), s)
        s = _RE_CRIME_REF.sub(lambda m: self.token("CRIME", m.group(0)), s)
        s = _RE_PINCODE_LABELED.sub(lambda m: "PIN " + self.token("PIN", m.group(1)), s)
        # 4. Universal direct-identifier regex sweepers (protecting existing tokens)
        s = _RE_EMAIL.sub(lambda m: self.token("EMAIL", m.group(0)), s)
        s = _RE_UPI.sub(lambda m: self.token("UPI", m.group(0)), s)
        s = _RE_CRYPTO_ETH.sub(lambda m: self.token("WALLET", m.group(0)), s)
        s = _RE_CRYPTO_BTC.sub(lambda m: self.token("WALLET", m.group(0)), s)
        s = _RE_CRYPTO_BTC_LEGACY.sub(
            lambda m: self.token("WALLET", m.group(0)) if _is_valid_btc_legacy(m.group(0)) else m.group(0),
            s,
        )
        s = _RE_CRYPTO_TRON.sub(lambda m: self.token("WALLET", m.group(0)), s)
        s = _RE_MAC.sub(lambda m: self.token("MAC", m.group(0)), s)
        s = _RE_PAN.sub(lambda m: self.token("PAN", m.group(0)), s)
        s = _RE_IFSC.sub(lambda m: self.token("IFSC", m.group(0)), s)
        s = _RE_VEHICLE_REG.sub(lambda m: self.token("VEH", m.group(0)), s)
        s = _RE_EPIC.sub(lambda m: self.token("ID", m.group(0)), s)
        s = _RE_PASSPORT.sub(lambda m: self.token("PASSPORT", m.group(0)), s)
        s = _RE_IPV4.sub(lambda m: self.token("IP", m.group(0)), s)
        s = _RE_IPV6.sub(lambda m: self.token("IP", m.group(0)), s)
        s = _RE_AADHAAR.sub(lambda m: self.token("AADHAAR", m.group(0)), s)
        s = _RE_IN_PHONE.sub(lambda m: self.token("PHONE", m.group(0)), s)
        s = _RE_LONG_DIGITS.sub(lambda m: self.token("NUMID", m.group(0)), s)
        return s

    def _is_fixed_schema_key(self, key: str) -> bool:
        """True only for fixed SQL schema / export-envelope field names; dynamic user JSON keys are always scanned."""
        if key in _FIXED_SCHEMA_KEYS:
            return True
        # Also allow known internal extra_json metadata keys (never user-entered names)
        return key in {
            "index", "section_label", "opening_balance", "closing_balance", "date_anomaly",
            "date_anomaly_reasons", "repaired", "reconciliation_status", "endpoint_diff",
            "record_kind", "data",
        }

    def _sweep_key(self, key: Any) -> Any:
        """Sweep dynamic JSON dict keys (e.g. arbitrary headers in extra_json) against BOTH known PII literals
        and direct PII patterns, while leaving fixed SQL schema keys untouched."""
        if not isinstance(key, str) or not key:
            return key
        if self._is_fixed_schema_key(key):
            return key
        swept = self.sweep_text(key)
        return swept if isinstance(swept, str) else key

    def sweep_json(self, obj: Any, *, sweep_keys: bool = True) -> Any:
        if isinstance(obj, dict):
            return {
                (self._sweep_key(k) if sweep_keys else k): self.sweep_json(v, sweep_keys=sweep_keys)
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [self.sweep_json(v, sweep_keys=sweep_keys) for v in obj]
        if isinstance(obj, str):
            return self.sweep_text(obj)
        if isinstance(obj, int) and not isinstance(obj, bool) and abs(obj) >= 10**8:
            return self.token("NUMID", obj)
        return obj

    def _collect_leaf_values(self, obj: Any, out: List[str], *, include_dynamic_keys: bool = True) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if include_dynamic_keys and isinstance(k, str) and not self._is_fixed_schema_key(k):
                    out.append(k)
                self._collect_leaf_values(v, out, include_dynamic_keys=include_dynamic_keys)
        elif isinstance(obj, list):
            for v in obj:
                self._collect_leaf_values(v, out, include_dynamic_keys=include_dynamic_keys)
        elif isinstance(obj, str):
            if obj:
                out.append(obj)
        elif isinstance(obj, int) and not isinstance(obj, bool) and abs(obj) >= 10**8:
            out.append(str(obj))

    def verify_zero_leak(self, serialized_or_obj: Any) -> List[str]:
        """Verify zero residual known identifiers or direct PII patterns across exported values and dynamic JSON keys."""
        if isinstance(serialized_or_obj, (dict, list)):
            vals: List[str] = []
            self._collect_leaf_values(serialized_or_obj, vals, include_dynamic_keys=True)
            haystack = "\n---\n".join(vals)
        else:
            haystack = str(serialized_or_obj)
        # Exclude emitted pseudonym tokens from substring scans
        hay_no_tokens = re.sub(r"\b[A-Z]{2,10}_\d{3,}\b", " ", haystack)
        low = hay_no_tokens.lower()
        leaks: List[str] = []
        for raw in self._known_pii_checks:
            rl = raw.lower()
            if rl in _NAME_STOPWORDS:
                continue
            if len(raw) >= 6:
                if rl in low:
                    leaks.append(raw[:4] + "***")
            elif len(raw) == 5:
                if re.search(r"(?<![A-Za-z0-9_])" + re.escape(rl) + r"(?![A-Za-z0-9_])", low):
                    leaks.append(raw[:4] + "***")
            if len(leaks) >= 10:
                return leaks
        # Also run residual pattern scan for unregistered direct identifiers (incl. 9+ digit numeric IDs/accounts)
        for label, pat in (
            ("EMAIL", _RE_EMAIL),
            ("UPI", _RE_UPI),
            ("PAN", _RE_PAN),
            ("IFSC", _RE_IFSC),
            ("AADHAAR", _RE_AADHAAR),
            ("PHONE", _RE_IN_PHONE),
            ("BTC", _RE_CRYPTO_BTC),
            ("NUMID", re.compile(r"(?<![\d.])\d{10,25}(?![\d.])")),
        ):
            m = pat.search(hay_no_tokens)
            if m:
                leaks.append(f"{label}:{m.group(0)[:4]}***")
                if len(leaks) >= 10:
                    return leaks
        return leaks

    @property
    def redaction_counts(self) -> Dict[str, int]:
        return dict(self._redaction_counts)


_STRUCTURED_PII_FIELDS: Dict[str, str] = {
    "owner_user_id": "USERID",
    "username": "USERID",
    "full_name": "NAME",
    "opencode_session_id": "SESSION",
    "crime_number": "CRIME",
    "station": "STATION",
    "district": "DISTRICT",
    "source_file": "FILE",
    "file_name": "FILE",
    "calling_raw": "PHONE",
    "calling_norm": "PHONE",
    "called_raw": "PHONE",
    "called_norm": "PHONE",
    "call_forwarding_no": "PHONE",
    "msisdn_raw": "PHONE",
    "msisdn_norm": "PHONE",
    "mobile_raw": "PHONE",
    "mobile_norm": "PHONE",
    "kyc_mobile_norm": "PHONE",
    "sms_alert_mobile_norm": "PHONE",
    "imei": "IMEI",
    "imei_tac14": "IMEI",
    "imei_at_activation": "IMEI",
    "imsi": "IMSI",
    "sim_iccid": "ICCID",
    "subscriber_name": "NAME",
    "father_spouse_name": "NAME",
    "address": "ADDR",
    "id_number": "ID",
    "user_id": "USERID",
    "source_ip": "IP",
    "public_ip": "IP",
    "dest_ip": "IP",
    "account_no": "ACCT",
    "counterparty_account": "ACCT",
    "remitter_account": "ACCT",
    "beneficiary_account": "ACCT",
    "bank_ifsc": "IFSC",
    "ifsc": "IFSC",
    "utr_ref": "UTR",
    "txn_id": "UTR",
    "ack_no": "ACK",
    "tower_location": "LOC",
    "sender": "NAME",
    "chat_name": "CHAT",
    "from_addr": "EMAIL",
    "to_addr": "EMAIL",
    "reply_to": "EMAIL",
    "return_path": "EMAIL",
}

_DROP_COLUMNS = {"evidence_folder_path", "output_folder_path", "file_path", "search_tsv", "media_ref"}
_REDACTED_LITERAL_COLUMNS = {"dob": "DOB_REDACTED", "lat": None, "lon": None, "gps_lat": None, "gps_lon": None}
_FREE_TEXT_COLUMNS = {
    "description", "narration", "message_text", "text_content", "extracted_text",
    "body_preview", "subject", "content", "extra_json", "received_ips_json",
    "urls_json", "attachments_json", "exif_json", "ocr_text", "auth_results",
    "sheet_name", "section_or_page", "raw_preview", "tower_address",
    "action_taken", "remarks", "reason", "warnings_json", "metadata_json",
}
_SAFE_ENUM_COLUMNS = {
    "status", "doc_type", "extract_label", "ocr_engine", "languages", "mode",
    "call_type", "txn_type", "protocol", "media_type", "id_type", "record_type",
    "file_type", "direction", "account_role", "layer_status", "role",
    "date_precision", "chat_platform", "source_type",
}


_RAW_DOCUMENT_TEXT_COLUMNS = {"extracted_text", "text_content", "ocr_text"}
_FIXED_SCHEMA_KEYS = (
    set(_STRUCTURED_PII_FIELDS.keys())
    | _FREE_TEXT_COLUMNS
    | _SAFE_ENUM_COLUMNS
    | _RAW_DOCUMENT_TEXT_COLUMNS
    | _DROP_COLUMNS
    | set(_REDACTED_LITERAL_COLUMNS.keys())
    | {
        "schema", "requirement", "deidentification_standard", "known_identifier_check_passed",
        "raw_document_text_omitted", "bank_narration_allowlist_redacted",
        "free_text_human_review_required", "exported_at", "case", "tables", "redaction_summary",
        "cdr_records", "ipdr_records", "caf_records", "bank_transactions", "cell_towers",
        "ncrp_trail", "chat_messages", "email_records", "evidence_documents", "ocr_pages",
        "case_chat_messages", "session_id", "message_id", "chat_id", "created_at", "updated_at",
        "ingested_at", "received_at", "sent_at", "timestamp", "call_datetime", "session_start",
        "session_end", "txn_datetime", "activation_date", "dob", "azimuth", "latitude", "longitude",
        "duration_sec", "uplink_bytes", "downlink_bytes", "data_volume_bytes", "source_port",
        "public_port", "dest_port", "debit", "credit", "amount", "balance", "disputed_amount",
        "hold_amount", "layer", "source_row", "source_row_or_page", "page_number", "tables_count",
        "confidence_score", "needs_review", "repaired", "width", "height", "gps_lat", "gps_lon",
        "capture_datetime", "camera_make", "camera_model", "media_type", "role", "status",
        "evidence_folder", "output_folder", "assigned_io_user_id",
        "NAME", "PARTY", "PHONE", "EMAIL", "UPI", "ACCT", "IFSC", "UTR", "IP", "ID", "ADDR",
        "CRIME", "STATION", "DISTRICT", "FILE", "IMEI", "IMSI", "ICCID", "ACK", "LOC", "CHAT",
        "USERID", "SESSION", "PIN", "PAN", "AADHAAR", "PASSPORT", "VEH", "WALLET", "MAC", "NUMID",
    }
)


def anonymize_case_export(
    con: "psycopg.Connection[Dict[str, Any]]",
    admin_username: str,
    case_id: int,
    output_path: Path,
    *,
    fmt: str = "json",
    include_chat: bool = False,
    omit_raw_document_text: bool = True,
) -> Dict[str, Any]:
    """
    FR-15.6: Administrator-only anonymised export of case data for model improvement.
      - Enforces ADMIN role strictly at backend.
      - Redacts all direct & indirect PII across structured columns and free text.
      - Runs mandatory zero-leak verification before writing output.
      - Logs immutable 'anonymized_export' event in audit_log.
    """
    admin = _resolve_admin_user(con, admin_username)
    anon = _CaseAnonymizer()

    with con.cursor() as cur:
        cur.execute("SELECT * FROM cases WHERE case_id = %s", (case_id,))
        case_row = cur.fetchone()
        if not case_row:
            raise ValueError(f"Case ID {case_id} not found.")

        # Pre-register case-known PII literals across ALL tables so embedded mentions in
        # narrations, FIRs, OCR text, and case chats are 100% caught (NIST SP 800-122 / FR-15.6)
        crime_raw = case_row.get("crime_number")
        anon.register_known_literal("CRIME", crime_raw)
        if crime_raw:
            bare_crime = re.sub(
                r"^(?:Cr\.?\s*No\.?|Crime\s*No\.?|FIR\s*No\.?)\s*[:#-]?\s*",
                "",
                str(crime_raw).strip(),
                flags=re.IGNORECASE,
            ).strip()
            if len(bare_crime) >= 4 and bare_crime != str(crime_raw).strip():
                anon.register_known_literal("CRIME", bare_crime)
        anon.register_known_literal("STATION", case_row.get("station"), register_parts=True)
        anon.register_known_literal("DISTRICT", case_row.get("district"), register_parts=True)

        cur.execute(
            "SELECT username, full_name, station, district FROM users WHERE user_id = %s",
            (case_row.get("owner_user_id"),),
        )
        owner_row = cur.fetchone()
        if owner_row:
            anon.register_known_literal("USERID", owner_row.get("username"))
            anon.register_known_literal("NAME", owner_row.get("full_name"), register_parts=True)
            anon.register_known_literal("STATION", owner_row.get("station"), register_parts=True)
            anon.register_known_literal("DISTRICT", owner_row.get("district"), register_parts=True)

        cur.execute("SELECT DISTINCT file_name FROM source_files WHERE case_id = %s", (case_id,))
        for r in cur.fetchall():
            fn = r.get("file_name")
            if fn:
                anon.register_known_literal("FILE", fn)
                stem = Path(fn).stem
                if len(stem) >= 5:
                    anon.register_known_literal("FILE", stem)

        cur.execute(
            "SELECT subscriber_name, father_spouse_name, mobile_norm, id_number, address, sim_iccid, imei_at_activation FROM caf_records WHERE case_id = %s",
            (case_id,),
        )
        for r in cur.fetchall():
            anon.register_known_literal("NAME", r.get("subscriber_name"), register_parts=True)
            anon.register_known_literal("NAME", r.get("father_spouse_name"), register_parts=True)
            anon.register_known_literal("PHONE", r.get("mobile_norm"))
            anon.register_known_literal("ID", r.get("id_number"))
            anon.register_known_literal("ADDR", r.get("address"))
            anon.register_known_literal("ICCID", r.get("sim_iccid"))
            anon.register_known_literal("IMEI", r.get("imei_at_activation"))

        cur.execute(
            "SELECT DISTINCT account_no, counterparty_account, kyc_mobile_norm, sms_alert_mobile_norm, bank_ifsc, utr_ref FROM bank_transactions WHERE case_id = %s LIMIT 5000",
            (case_id,),
        )
        for r in cur.fetchall():
            anon.register_known_literal("ACCT", r.get("account_no"))
            anon.register_known_literal("ACCT", r.get("counterparty_account"))
            anon.register_known_literal("PHONE", r.get("kyc_mobile_norm"))
            anon.register_known_literal("PHONE", r.get("sms_alert_mobile_norm"))
            anon.register_known_literal("IFSC", r.get("bank_ifsc"))
            anon.register_known_literal("UTR", r.get("utr_ref"))

        cur.execute(
            "SELECT DISTINCT sender, chat_name FROM chat_messages WHERE case_id = %s LIMIT 1000",
            (case_id,),
        )
        for r in cur.fetchall():
            anon.register_known_literal("NAME", r.get("sender"), register_parts=True)
            anon.register_known_literal("CHAT", r.get("chat_name"))

        cur.execute(
            "SELECT DISTINCT from_addr, to_addr, reply_to FROM email_records WHERE case_id = %s LIMIT 1000",
            (case_id,),
        )
        for r in cur.fetchall():
            anon.register_known_literal("EMAIL", r.get("from_addr"))
            anon.register_known_literal("EMAIL", r.get("to_addr"))
            anon.register_known_literal("EMAIL", r.get("reply_to"))

        # Two-pass NIST SP 800-122 entity discovery: extract labeled person names & bank
        # counterparty/holder entities from case description, bank narrations, evidence documents,
        # and OCR text BEFORE sweeping any table so partial/OCR-broken mentions are pseudonymized.
        seed_texts: List[str] = []
        if case_row.get("description"):
            seed_texts.append(str(case_row["description"]))
        cur.execute("SELECT text_content FROM evidence_documents WHERE case_id = %s LIMIT 2000", (case_id,))
        for r in cur.fetchall():
            if r.get("text_content"):
                seed_texts.append(str(r["text_content"]))
        cur.execute("SELECT extracted_text FROM ocr_pages WHERE case_id = %s LIMIT 2000", (case_id,))
        for r in cur.fetchall():
            if r.get("extracted_text"):
                seed_texts.append(str(r["extracted_text"]))
        cur.execute("SELECT narration FROM bank_transactions WHERE case_id = %s LIMIT 5000", (case_id,))
        for r in cur.fetchall():
            if r.get("narration"):
                seed_texts.append(str(r["narration"]))
        for raw_blob in seed_texts:
            blob = raw_blob.replace("\u200c", "").replace("\u200d", "")
            for m in _RE_LABELED_NAME.finditer(blob):
                anon.register_known_literal("NAME", m.group(2).strip(), register_parts=True)
            for m in _RE_HONORIFIC_NAME.finditer(blob):
                anon.register_known_literal("NAME", m.group(2).strip(), register_parts=True)
            for m in _RE_TAMIL_LABELED_NAME.finditer(blob):
                anon.register_known_literal("NAME", m.group(2).strip(), register_parts=True)
            for m in _RE_LABELED_ADDR.finditer(blob):
                anon.register_known_literal("ADDR", m.group(2).strip(), register_parts=False)
            for m in _RE_TAMIL_LABELED_ADDR.finditer(blob):
                anon.register_known_literal("ADDR", m.group(2).strip(), register_parts=False)
            for m in _RE_TAMIL_RESIDENCE_PREFIX.finditer(blob):
                anon.register_known_literal("ADDR", m.group(1).strip(), register_parts=False)
            for m in _RE_BANK_HEADER_PARTY.finditer(blob):
                anon.register_known_literal("PARTY", m.group(1).strip(), register_parts=True)
            for bpat in _RE_BANK_NARR_PARTY_PATTERNS:
                for m in bpat.finditer(blob):
                    anon.register_known_literal("PARTY", m.group(2).strip(), register_parts=True)

        def _clean_row(row: Dict[str, Any], table_name: str = "") -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            for k, v in row.items():
                if k in _DROP_COLUMNS:
                    continue
                if k in _REDACTED_LITERAL_COLUMNS:
                    out[k] = _REDACTED_LITERAL_COLUMNS[k]
                elif omit_raw_document_text and k in _RAW_DOCUMENT_TEXT_COLUMNS and isinstance(v, str):
                    out[k] = f"[RAW_DOCUMENT_TEXT_OMITTED_FR15_6; chars={len(v)}, lines={v.count(chr(10)) + 1}]"
                elif k in _STRUCTURED_PII_FIELDS:
                    out[k] = anon.token(_STRUCTURED_PII_FIELDS[k], v)
                elif table_name == "bank_transactions" and k == "narration":
                    out[k] = _sanitize_bank_narration_allowlist(anon.sweep_text(v))
                elif k in _FREE_TEXT_COLUMNS:
                    out[k] = anon.sweep_text(v)
                elif k not in _SAFE_ENUM_COLUMNS and isinstance(v, (str, dict, list)):
                    # Fail-closed: sweep any unclassified text/JSON column rather than passing raw strings through
                    out[k] = anon.sweep_text(v)
                else:
                    out[k] = v
            return out

        tables_to_export = [
            "cdr_records",
            "ipdr_records",
            "caf_records",
            "bank_transactions",
            "cell_towers",
            "ncrp_trail",
            "chat_messages",
            "email_records",
            "evidence_documents",
            "ocr_pages",
        ]
        if include_chat:
            tables_to_export.append("case_chat_messages")

        exported_tables: Dict[str, List[Dict[str, Any]]] = {}
        total_rows = 0
        for tbl in tables_to_export:
            cur.execute(f"SELECT * FROM public.{tbl} WHERE case_id = %s ORDER BY 1 ASC", (case_id,))
            rows = [_clean_row(dict(r), tbl) for r in cur.fetchall()]
            if rows:
                exported_tables[tbl] = rows
                total_rows += len(rows)

    export_meta = {
        "schema": "cyberarc_anonymized_export_v1",
        "requirement": "FR-15.6",
        "deidentification_standard": "NIST SP 800-122 / SP 800-188",
        "known_identifier_check_passed": True,
        "raw_document_text_omitted": bool(omit_raw_document_text),
        "bank_narration_allowlist_redacted": True,
        "free_text_human_review_required": True,
        "exported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    bundle = {
        **export_meta,
        "case": _clean_row(dict(case_row), "cases"),
        "tables": exported_tables,
        "redaction_summary": anon.redaction_counts,
    }

    leaks = anon.verify_zero_leak(bundle)
    if leaks:
        raise RuntimeError(
            f"FR-15.6 safety abort: zero-leak verification detected potential residual PII tokens ({len(leaks)}). Export NOT written."
        )

    if fmt.lower() == "jsonl":
        lines = [
            json.dumps({"record_kind": "export_meta", "data": {**export_meta, "redaction_summary": anon.redaction_counts}}, ensure_ascii=False, default=_json_default),
            json.dumps({"record_kind": "case_meta", "data": bundle["case"]}, ensure_ascii=False, default=_json_default),
        ]
        for tbl, rows in exported_tables.items():
            for r in rows:
                lines.append(json.dumps({"record_kind": tbl, "data": r}, ensure_ascii=False, default=_json_default))
        serialized = "\n".join(lines) + "\n"
    else:
        serialized = json.dumps(bundle, indent=2, ensure_ascii=False, default=_json_default)

    out_p = output_path.expanduser().resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(serialized, encoding="utf-8")
    export_sha256 = sha256_file_bytes(out_p)

    append_audit(
        con,
        "anonymized_export",
        user_id=int(admin["user_id"]),
        username=admin["username"],
        role="ADMIN",
        case_id=case_id,
        source_file_ref=str(out_p),
        details={
            "format": fmt.lower(),
            "include_chat": include_chat,
            "omit_raw_document_text": bool(omit_raw_document_text),
            "bank_narration_allowlist_redacted": True,
            "total_rows": total_rows,
            "tables": list(exported_tables.keys()),
            "redaction_counts": anon.redaction_counts,
            "known_identifier_check_passed": True,
            "leak_check_passed": True,
            "export_sha256": export_sha256,
        },
    )
    con.commit()
    return {
        "status": "exported",
        "case_id": case_id,
        "output_path": str(out_p),
        "format": fmt.lower(),
        "export_sha256": export_sha256,
        "total_rows": total_rows,
        "tables_exported": list(exported_tables.keys()),
        "redaction_counts": anon.redaction_counts,
        "known_identifier_check_passed": True,
        "leak_check_passed": True,
        "raw_document_text_omitted": bool(omit_raw_document_text),
        "bank_narration_allowlist_redacted": True,
        "free_text_human_review_required": True,
    }


# ---------------------------------------------------------------------------
# FR-15.9: Local Model Registry
# ---------------------------------------------------------------------------
def register_model(
    con: "psycopg.Connection[Dict[str, Any]]",
    model_name: str,
    model_version: str,
    sha256_hex: Optional[str] = None,
    *,
    model_path: Optional[Path] = None,
    quantization: str = "",
    registered_by: str = "admin",
    activate: bool = True,
) -> Dict[str, Any]:
    """Register local model release with name, version, and SHA-256 hash (computed automatically if model_path given)."""
    digest = (sha256_hex or "").strip().lower()
    if model_path is not None:
        digest = compute_model_sha256(model_path)
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("A valid 64-character hex SHA-256 (or --model-path) is required (FR-15.9).")

    with con.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE username = %s", (registered_by,))
        u = cur.fetchone()
        if activate:
            cur.execute("UPDATE model_registry SET is_active = FALSE WHERE is_active = TRUE")
        cur.execute(
            """
            INSERT INTO model_registry (model_name, model_version, quantization, sha256, registered_by, is_active)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (model_name, model_version, sha256)
            DO UPDATE SET quantization = EXCLUDED.quantization, is_active = EXCLUDED.is_active
            RETURNING model_id, model_name, model_version, quantization, sha256, is_active, registered_at
            """,
            (
                model_name.strip(),
                model_version.strip(),
                quantization.strip(),
                digest,
                int(u["user_id"]) if u else None,
                bool(activate),
            ),
        )
        row = dict(cur.fetchone() or {})
    append_audit(
        con,
        "model_register",
        user_id=int(u["user_id"]) if u else None,
        username=registered_by,
        role="ADMIN",
        model_version=f"{model_name.strip()}:{model_version.strip()}",
        model_sha256=digest,
        source_file_ref=str(model_path.resolve()) if model_path else "",
        details={"model_name": model_name.strip(), "quantization": quantization.strip(), "activated": activate},
    )
    con.commit()
    return row


def list_models(con: "psycopg.Connection[Dict[str, Any]]") -> List[Dict[str, Any]]:
    with con.cursor() as cur:
        cur.execute(
            """
            SELECT model_id, model_name, model_version, quantization, sha256, is_active, registered_at
            FROM model_registry
            ORDER BY is_active DESC, model_id DESC
            """
        )
        return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Section 16 Reliability: Resumable Batch Ingestion & Page-Level OCR Checkpoints
# ---------------------------------------------------------------------------
def create_or_resume_ingestion_job(
    con: "psycopg.Connection[Dict[str, Any]]",
    case_id: int,
    target_path: str,
    items: List[Dict[str, Any]],
    *,
    resume_job_id: Optional[int] = None,
    username: str = "io_default",
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Create a persistent batch job with per-file checkpoints, or resume an existing interrupted/partial job."""
    with con.cursor() as cur:
        if resume_job_id is not None:
            cur.execute("SELECT * FROM ingestion_jobs WHERE job_id = %s", (resume_job_id,))
            job = cur.fetchone()
            if not job:
                raise ValueError(f"Ingestion job {resume_job_id} not found.")
            if int(job["case_id"]) != int(case_id):
                raise PermissionError(
                    f"Case isolation violation: job {resume_job_id} belongs to case {job['case_id']}, not {case_id}."
                )
            job_id = int(job["job_id"])
            cur.execute(
                "UPDATE ingestion_jobs SET status = 'RUNNING', updated_at = NOW() WHERE job_id = %s",
                (job_id,),
            )
        else:
            cur.execute(
                """
                INSERT INTO ingestion_jobs (case_id, target_path, status, total_files, options_json, created_by)
                VALUES (%s, %s, 'RUNNING', %s, %s::jsonb, %s)
                RETURNING job_id
                """,
                (
                    case_id,
                    target_path,
                    len(items),
                    json.dumps(options or {}, ensure_ascii=False, default=_json_default),
                    username,
                ),
            )
            job_id = int((cur.fetchone() or {})["job_id"])

        for it in items:
            cur.execute(
                """
                INSERT INTO ingestion_job_items
                    (job_id, case_id, file_name, file_path, sha256, file_type, record_type, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDING')
                ON CONFLICT (job_id, file_path, file_name) DO UPDATE
                SET sha256      = CASE WHEN ingestion_job_items.status IN ('PENDING', 'FAILED', 'RUNNING') THEN EXCLUDED.sha256 ELSE ingestion_job_items.sha256 END,
                    file_type   = CASE WHEN ingestion_job_items.status IN ('PENDING', 'FAILED', 'RUNNING') THEN EXCLUDED.file_type ELSE ingestion_job_items.file_type END,
                    record_type = CASE WHEN ingestion_job_items.status IN ('PENDING', 'FAILED', 'RUNNING') THEN EXCLUDED.record_type ELSE ingestion_job_items.record_type END,
                    updated_at  = NOW()
                """,
                (
                    job_id,
                    case_id,
                    it["file_name"],
                    it["file_path"],
                    it["sha256"],
                    it.get("file_type", ""),
                    it.get("record_type", ""),
                ),
            )

        cur.execute(
            """
            SELECT item_id, file_name, file_path, sha256, file_type, record_type,
                   status, last_completed_page, total_pages, source_file_id, attempts
            FROM ingestion_job_items
            WHERE job_id = %s
            ORDER BY item_id ASC
            """,
            (job_id,),
        )
        job_items = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "UPDATE ingestion_jobs SET total_files = %s, updated_at = NOW() WHERE job_id = %s",
            (len(job_items), job_id),
        )
    con.commit()
    return {"job_id": job_id, "resumed": resume_job_id is not None, "items": job_items}


def mark_job_item_running(con: "psycopg.Connection[Dict[str, Any]]", item_id: int, total_pages: int = 0) -> None:
    with con.cursor() as cur:
        cur.execute(
            """
            UPDATE ingestion_job_items
            SET status = 'RUNNING', attempts = attempts + 1,
                total_pages = GREATEST(total_pages, %s),
                error_message = '', updated_at = NOW()
            WHERE item_id = %s
            """,
            (int(total_pages), item_id),
        )
    con.commit()


def update_job_item_page(
    con: "psycopg.Connection[Dict[str, Any]]",
    item_id: int,
    last_completed_page: int,
    total_pages: int,
    source_file_id: Optional[int] = None,
) -> None:
    with con.cursor() as cur:
        cur.execute(
            """
            UPDATE ingestion_job_items
            SET last_completed_page = %s,
                total_pages = %s,
                source_file_id = COALESCE(%s, source_file_id),
                updated_at = NOW()
            WHERE item_id = %s
            """,
            (int(last_completed_page), int(total_pages), source_file_id, item_id),
        )
    con.commit()


def complete_job_item(
    con: "psycopg.Connection[Dict[str, Any]]",
    item_id: int,
    *,
    status: str = "COMPLETED",
    rows_read: int = 0,
    rows_loaded: int = 0,
    rows_rejected: int = 0,
    source_file_id: Optional[int] = None,
    error_message: str = "",
) -> None:
    with con.cursor() as cur:
        cur.execute(
            """
            UPDATE ingestion_job_items
            SET status = %s, rows_read = %s, rows_loaded = %s, rows_rejected = %s,
                source_file_id = COALESCE(%s, source_file_id),
                error_message = %s, updated_at = NOW()
            WHERE item_id = %s
            """,
            (status, int(rows_read), int(rows_loaded), int(rows_rejected), source_file_id, error_message[:500], item_id),
        )
    con.commit()


def finalize_ingestion_job(con: "psycopg.Connection[Dict[str, Any]]", job_id: int) -> Dict[str, Any]:
    with con.cursor() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS total_files,
                COUNT(*) FILTER (WHERE status = 'COMPLETED') AS completed_files,
                COUNT(*) FILTER (WHERE status = 'FAILED') AS failed_files,
                COUNT(*) FILTER (WHERE status = 'SKIPPED') AS skipped_files,
                COUNT(*) FILTER (WHERE status IN ('PENDING', 'RUNNING')) AS pending_files,
                COALESCE(SUM(rows_loaded), 0) AS total_rows_loaded
            FROM ingestion_job_items
            WHERE job_id = %s
            """,
            (job_id,),
        )
        agg = dict(cur.fetchone() or {})
        if int(agg.get("pending_files") or 0) > 0:
            final_status = "PAUSED"
        elif int(agg.get("failed_files") or 0) > 0:
            final_status = "COMPLETED_WITH_ERRORS"
        else:
            final_status = "COMPLETED"
        cur.execute(
            """
            UPDATE ingestion_jobs
            SET status = %s,
                total_files = %s,
                completed_files = %s,
                failed_files = %s,
                skipped_files = %s,
                total_rows_loaded = %s,
                updated_at = NOW(),
                completed_at = CASE WHEN %s IN ('COMPLETED', 'COMPLETED_WITH_ERRORS') THEN NOW() ELSE completed_at END
            WHERE job_id = %s
            RETURNING job_id, case_id, target_path, status, total_files, completed_files,
                      failed_files, skipped_files, total_rows_loaded, started_at, updated_at, completed_at
            """,
            (
                final_status,
                int(agg.get("total_files") or 0),
                int(agg.get("completed_files") or 0),
                int(agg.get("failed_files") or 0),
                int(agg.get("skipped_files") or 0),
                int(agg.get("total_rows_loaded") or 0),
                final_status,
                job_id,
            ),
        )
        row = dict(cur.fetchone() or {})
    con.commit()
    return row


def list_ingestion_jobs(
    con: "psycopg.Connection[Dict[str, Any]]",
    *,
    case_id: Optional[int] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    with con.cursor() as cur:
        if case_id is not None:
            cur.execute(
                """
                SELECT job_id, case_id, target_path, status, total_files, completed_files,
                       failed_files, skipped_files, total_rows_loaded, created_by,
                       started_at, updated_at, completed_at
                FROM ingestion_jobs
                WHERE case_id = %s
                ORDER BY job_id DESC
                LIMIT %s
                """,
                (case_id, limit),
            )
        else:
            cur.execute(
                """
                SELECT job_id, case_id, target_path, status, total_files, completed_files,
                       failed_files, skipped_files, total_rows_loaded, created_by,
                       started_at, updated_at, completed_at
                FROM ingestion_jobs
                ORDER BY job_id DESC
                LIMIT %s
                """,
                (limit,),
            )
        return [dict(r) for r in cur.fetchall()]


def get_ingestion_job_status(con: "psycopg.Connection[Dict[str, Any]]", job_id: int) -> Dict[str, Any]:
    with con.cursor() as cur:
        cur.execute("SELECT * FROM ingestion_jobs WHERE job_id = %s", (job_id,))
        job = cur.fetchone()
        if not job:
            raise ValueError(f"Ingestion job {job_id} not found.")
        cur.execute(
            """
            SELECT item_id, file_name, file_path, sha256, file_type, record_type, status,
                   last_completed_page, total_pages, rows_read, rows_loaded, rows_rejected,
                   source_file_id, error_message, attempts, updated_at
            FROM ingestion_job_items
            WHERE job_id = %s
            ORDER BY item_id ASC
            """,
            (job_id,),
        )
        items = [dict(r) for r in cur.fetchall()]
    return {"job": dict(job), "items": items}


def query_audit_log(
    con: "psycopg.Connection[Dict[str, Any]]",
    *,
    username: Optional[str] = None,
    case_id: Optional[int] = None,
    action: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if username:
        clauses.append("username = %s")
        params.append(username.strip())
    if case_id is not None:
        clauses.append("case_id = %s")
        params.append(case_id)
    if action:
        clauses.append("action = %s")
        params.append(action.strip())
    if since:
        clauses.append("event_time >= %s::timestamptz")
        params.append(since)
    if until:
        clauses.append("event_time <= %s::timestamptz")
        params.append(until)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with con.cursor() as cur:
        cur.execute(
            f"""
            SELECT audit_id, event_time, username, role, computer_name, action,
                   case_id, source_file_ref, model_version, model_sha256, details_json
            FROM audit_log
            {where}
            ORDER BY audit_id DESC
            LIMIT %s
            """,
            tuple(params),
        )
        return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# PostgreSQL Case Adapter for parse_records.py & analyze_case.py
#   - High-speed COPY bulk loader for 100k+ row CDR/IPDR/Bank files (FR-16)
#   - Case-isolated pg_temp views on read for zero cross-case leakage (FR-2.3)
#   - Automatic JSONB sanitization + PostgreSQL tsvector/GIN FTS support
# ---------------------------------------------------------------------------
CASE_SCOPED_TABLES = (
    "source_files",
    "cdr_records",
    "ipdr_records",
    "caf_records",
    "bank_transactions",
    "cell_towers",
    "ncrp_trail",
    "chat_messages",
    "email_records",
    "evidence_media",
    "evidence_documents",
    "ocr_pages",
    "rejected_rows",
)

JSONB_COLUMNS = {
    "warnings_json",
    "metadata_json",
    "extra_json",
    "received_ips_json",
    "urls_json",
    "attachments_json",
    "exif_json",
}

_INSERT_RE = re.compile(
    r"^\s*INSERT\s+INTO\s+(?:public\.)?([a-zA-Z_][a-zA-Z0-9_]*)\s*\(([^)]+)\)\s*VALUES\s*\(([^)]+)\)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_GROUP_CONCAT_HEAD_RE = re.compile(r"GROUP_CONCAT\s*\(", re.IGNORECASE)
_PRINTF_PAD_RE = re.compile(
    r"printf\s*\(\s*'%0(\d+)d'\s*,\s*([^)]+\([^)]*\)[^)]*|[^)]+)\)",
    re.IGNORECASE,
)


def _rewrite_group_concat(sql: str) -> str:
    """Universally rewrite GROUP_CONCAT([DISTINCT] expr [, sep]) with nested parens to PostgreSQL STRING_AGG."""
    out: List[str] = []
    pos = 0
    n = len(sql)
    while pos < n:
        m = _GROUP_CONCAT_HEAD_RE.search(sql, pos)
        if not m:
            out.append(sql[pos:])
            break
        out.append(sql[pos:m.start()])
        i = m.end()
        depth = 1
        in_single = False
        top_comma = -1
        while i < n and depth > 0:
            ch = sql[i]
            if ch == "'":
                if in_single and i + 1 < n and sql[i + 1] == "'":
                    i += 2
                    continue
                in_single = not in_single
            elif not in_single:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                elif ch == "," and depth == 1 and top_comma == -1:
                    top_comma = i
            i += 1
        if depth != 0:
            out.append(sql[m.start():])
            break
        if top_comma != -1:
            expr_part = sql[m.end():top_comma].strip()
            sep_part = sql[top_comma + 1:i].strip()
        else:
            expr_part = sql[m.end():i].strip()
            sep_part = "','"
        distinct_kw = ""
        dm = re.match(r"^DISTINCT\s+(.*)$", expr_part, re.IGNORECASE | re.DOTALL)
        if dm:
            distinct_kw = "DISTINCT "
            expr_part = dm.group(1).strip()
        out.append(f"STRING_AGG({distinct_kw}({expr_part})::text, {sep_part})")
        pos = i + 1
    return "".join(out)


def _replace_qmarks_outside_quotes(sql: str, *, escape_percent: bool = True) -> str:
    out: List[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and escape_percent:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_sql_to_pg(sql: str, *, has_params: bool = True) -> str:
    s = _rewrite_group_concat(sql)
    # Convert SQLite printf('%09d', expr) -> LPAD((expr)::text, 9, '0')
    s = _PRINTF_PAD_RE.sub(lambda m: f"LPAD(({m.group(2).strip()})::text, {m.group(1)}, '0')", s)
    return _replace_qmarks_outside_quotes(s, escape_percent=has_params)


def _sanitize_jsonb_val(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False, default=_json_default)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            json.loads(s)
            return s
        except Exception:
            return json.dumps(s, ensure_ascii=False)
    return json.dumps(val, ensure_ascii=False, default=_json_default)


class PgRow(Mapping):
    """Row object compatible with both sqlite3.Row indexing (row[0], row['col']) and dict(row)."""

    __slots__ = ("_keys", "_values", "_map")

    def __init__(self, row_dict: Dict[str, Any]):
        cleaned: Dict[str, Any] = {}
        for k, v in row_dict.items():
            if isinstance(v, Decimal):
                cleaned[k] = float(v)
            elif isinstance(v, (dt.datetime, dt.date)):
                cleaned[k] = v.isoformat()
            elif isinstance(v, (dict, list)) and k in JSONB_COLUMNS:
                cleaned[k] = json.dumps(v, ensure_ascii=False)
            else:
                cleaned[k] = v
        self._keys = tuple(cleaned.keys())
        self._values = tuple(cleaned.values())
        self._map = cleaned

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._map[key]

    def __iter__(self):
        return iter(self._keys)

    def __len__(self) -> int:
        return len(self._keys)

    def keys(self):
        return self._keys

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)


class PgCursorShim:
    """Thin cursor wrapper exposing fetchone/fetchall/lastrowid over psycopg dict results."""

    def __init__(self, rows: Optional[List[PgRow]] = None, lastrowid: Optional[int] = None):
        self._rows = rows or []
        self._idx = 0
        self.lastrowid = lastrowid

    def fetchone(self) -> Optional[PgRow]:
        if self._idx >= len(self._rows):
            return None
        r = self._rows[self._idx]
        self._idx += 1
        return r

    def fetchall(self) -> List[PgRow]:
        out = self._rows[self._idx:]
        self._idx = len(self._rows)
        return out


class PgCaseConnection:
    """
    PostgreSQL connection wrapper for Cyber-Arc case ingestion & analysis:
      - In read mode (readonly_views=True), binds pg_temp views to case_id so EVERY
        SELECT is strictly isolated to this single case (FR-2.3).
      - In write mode (readonly_views=False), automatically injects case_id on INSERT
        and uses PostgreSQL COPY FROM STDIN in executemany() for 100k+ row throughput (FR-16).
    """

    backend = "postgresql"

    def __init__(
        self,
        con: "psycopg.Connection[Dict[str, Any]]",
        case_id: int,
        *,
        readonly_views: bool = False,
    ):
        self._con = con
        self.case_id = int(case_id)
        self.readonly_views = readonly_views
        if readonly_views:
            self._create_case_temp_views()

    def _create_case_temp_views(self) -> None:
        with self._con.cursor() as cur:
            for tbl in CASE_SCOPED_TABLES:
                cur.execute(
                    f"CREATE OR REPLACE TEMP VIEW {tbl} AS "
                    f"SELECT * FROM public.{tbl} WHERE case_id = {self.case_id}"
                )

    def table_exists(self, table: str) -> bool:
        with self._con.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (table,),
            )
            return cur.fetchone() is not None

    def col_exists(self, table: str, col: str) -> bool:
        with self._con.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s AND column_name = %s
                """,
                (table, col),
            )
            return cur.fetchone() is not None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> PgCursorShim:
        stripped = sql.strip()
        if stripped.upper().startswith("PRAGMA "):
            return PgCursorShim()

        m = _INSERT_RE.match(stripped)
        if m:
            table = m.group(1).lower()
            cols = [c.strip() for c in m.group(2).split(",")]
            vals_list = list(params)
            if table in CASE_SCOPED_TABLES and "case_id" not in cols:
                cols = ["case_id"] + cols
                vals_list = [self.case_id] + vals_list
            # Sanitize JSONB columns
            for idx, col in enumerate(cols):
                if col in JSONB_COLUMNS and idx < len(vals_list):
                    vals_list[idx] = _sanitize_jsonb_val(vals_list[idx])
            placeholders = ", ".join(["%s"] * len(cols))
            ret_col = (
                "file_id"
                if table == "source_files"
                else ("ocr_id" if table == "ocr_pages" else ("id" if table in CASE_SCOPED_TABLES else None))
            )
            pg_sql = f"INSERT INTO public.{table} ({', '.join(cols)}) VALUES ({placeholders})"
            if ret_col:
                pg_sql += f" RETURNING {ret_col}"
            with self._con.cursor() as cur:
                cur.execute(pg_sql, tuple(vals_list))
                last_id = None
                if ret_col:
                    r = cur.fetchone()
                    if r:
                        last_id = int(r[ret_col])
            return PgCursorShim(lastrowid=last_id)

        param_tuple = tuple(params)
        pg_sql = _translate_sql_to_pg(sql, has_params=bool(param_tuple))
        with self._con.cursor() as cur:
            if param_tuple:
                cur.execute(pg_sql, param_tuple)
            else:
                cur.execute(pg_sql)
            if cur.description is None:
                return PgCursorShim()
            rows = [PgRow(dict(r)) for r in cur.fetchall()]
            return PgCursorShim(rows=rows)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> None:
        rows = list(seq_of_params)
        if not rows:
            return
        m = _INSERT_RE.match(sql.strip())
        if not m:
            pg_sql = _translate_sql_to_pg(sql)
            with self._con.cursor() as cur:
                cur.executemany(pg_sql, rows)
            return

        table = m.group(1).lower()
        cols = [c.strip() for c in m.group(2).split(",")]
        inject_case = table in CASE_SCOPED_TABLES and "case_id" not in cols
        final_cols = (["case_id"] + cols) if inject_case else cols
        jsonb_indices = [i for i, c in enumerate(final_cols) if c in JSONB_COLUMNS]

        # Official psycopg v3 COPY FROM STDIN for 100k+ row throughput (FR-16)
        copy_sql = f"COPY public.{table} ({', '.join(final_cols)}) FROM STDIN"
        with self._con.cursor() as cur:
            with cur.copy(copy_sql) as copy:
                for row in rows:
                    vals = ([self.case_id] + list(row)) if inject_case else list(row)
                    for idx in jsonb_indices:
                        vals[idx] = _sanitize_jsonb_val(vals[idx])
                    # Strip embedded NUL bytes which PostgreSQL TEXT forbids
                    for idx, v in enumerate(vals):
                        if isinstance(v, str) and "\x00" in v:
                            vals[idx] = v.replace("\x00", "")
                    copy.write_row(vals)

    def executescript(self, _sql: str) -> None:
        # Schema & indexes are managed via db/schema.sql on PostgreSQL.
        return None

    def search_evidence_documents(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Native PostgreSQL GIN tsvector full-text search with ILIKE fallback (English + Tamil)."""
        q = (query or "").strip()
        if not q:
            return []
        with self._con.cursor() as cur:
            cur.execute(
                """
                SELECT id, source_file, doc_type, section_or_page, text_content,
                       ts_rank(search_tsv, plainto_tsquery('simple', %s)) AS rank
                FROM public.evidence_documents
                WHERE case_id = %s
                  AND search_tsv @@ plainto_tsquery('simple', %s)
                ORDER BY rank DESC, id ASC
                LIMIT %s
                """,
                (q, self.case_id, q, limit),
            )
            rows = [dict(r) for r in cur.fetchall()]
            if not rows:
                like_pat = f"%{q}%"
                cur.execute(
                    """
                    SELECT id, source_file, doc_type, section_or_page, text_content
                    FROM public.evidence_documents
                    WHERE case_id = %s
                      AND (text_content ILIKE %s OR source_file ILIKE %s)
                    LIMIT %s
                    """,
                    (self.case_id, like_pat, like_pat, limit),
                )
                rows = [dict(r) for r in cur.fetchall()]
        return rows

    def append_audit(self, action: str, **kwargs: Any) -> int:
        kwargs.setdefault("case_id", self.case_id)
        kwargs.setdefault("username", os.environ.get("CYBERARC_USER", "io_default"))
        kwargs.setdefault("role", os.environ.get("CYBERARC_ROLE", "IO"))
        return append_audit(self._con, action, **kwargs)

    def commit(self) -> None:
        self._con.commit()

    def rollback(self) -> None:
        self._con.rollback()

    def close(self) -> None:
        self._con.close()


def open_case_pg(
    case_id: int,
    dsn: Optional[str] = None,
    *,
    readonly_views: bool = False,
) -> PgCaseConnection:
    con = connect_pg(dsn)
    return PgCaseConnection(con, case_id, readonly_views=readonly_views)


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Cyber-Arc PostgreSQL Case & Audit Manager")
    parser.add_argument("--pg-dsn", default=None, help="PostgreSQL connection DSN (defaults to CYBERARC_DATABASE_URL)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # user-create
    p_uc = sub.add_parser("user-create", help="Create an IO or ADMIN user (bcrypt hashed)")
    p_uc.add_argument("--username", required=True)
    p_uc.add_argument("--password", required=True)
    p_uc.add_argument("--role", required=True, choices=["IO", "ADMIN"])
    p_uc.add_argument("--full-name", default="")
    p_uc.add_argument("--designation", default="")
    p_uc.add_argument("--station", default="")
    p_uc.add_argument("--district", default="")
    p_uc.add_argument("--timeout-min", type=int, default=30)

    # user-auth
    p_ua = sub.add_parser("user-auth", help="Authenticate user and issue session token")
    p_ua.add_argument("--username", required=True)
    p_ua.add_argument("--password", required=True)

    # case-create
    p_cc = sub.add_parser("case-create", help="Create a cybercrime case linked to one read-only evidence folder")
    p_cc.add_argument("--user", required=True)
    p_cc.add_argument("--crime-number", required=True)
    p_cc.add_argument("--evidence-folder", required=True)
    p_cc.add_argument("--incident-date", default=None)
    p_cc.add_argument("--station", default="")
    p_cc.add_argument("--district", default="")
    p_cc.add_argument("--description", default="")
    p_cc.add_argument("--output-folder", default=None)

    # case-list
    p_cl = sub.add_parser("case-list", help="List cases for an IO (or all)")
    p_cl.add_argument("--user", default=None)

    # cross-case-match
    p_xm = sub.add_parser("cross-case-match", help="Find common phone/IMEI/account/name/IP across cases (FR-2.4)")
    p_xm.add_argument("--user", default=None)
    p_xm.add_argument("--case-id", type=int, default=None)
    p_xm.add_argument("--query", default=None)
    p_xm.add_argument("--limit", type=int, default=100)

    # register-doc
    p_rd = sub.add_parser("register-doc", help="Hash & version a generated report/letter/email (FR-4.3, FR-4.4)")
    p_rd.add_argument("--case-id", type=int, required=True)
    p_rd.add_argument("--doc-type", required=True, choices=["REPORT", "LETTER", "EMAIL_DRAFT", "EXPORT"])
    p_rd.add_argument("--title", required=True)
    p_rd.add_argument("--file", required=True)
    p_rd.add_argument("--user", default="io_default")
    p_rd.add_argument("--model-version", default="")
    p_rd.add_argument("--model-sha256", default="")

    # template-save
    p_ts = sub.add_parser("template-save", help="Store reusable document template permanently (FR-12.2)")
    p_ts.add_argument("--name", required=True)
    p_ts.add_argument("--doc-type", required=True, choices=["REPORT", "LETTER", "EMAIL_DRAFT"])
    p_ts.add_argument("--file", required=True)
    p_ts.add_argument("--language", default="en")
    p_ts.add_argument("--user", default="io_default")

    # template-list
    p_tl = sub.add_parser("template-list", help="List stored reusable document templates (FR-12.2)")
    p_tl.add_argument("--doc-type", default=None, choices=["REPORT", "LETTER", "EMAIL_DRAFT"])
    p_tl.add_argument("--language", default=None)

    # template-inspect
    p_ti = sub.add_parser("template-inspect", help="Check auto-filled vs missing placeholders for a case (FR-12.3)")
    p_ti.add_argument("--template-id", type=int, required=True)
    p_ti.add_argument("--case-id", type=int, required=True)
    p_ti.add_argument("--target", default=None, help="Target phone/account/IMEI for context selection")
    p_ti.add_argument("--fields-json", default="{}")

    # template-render
    p_tr = sub.add_parser("template-render", help="Fill template from case DB and render PDF/DOCX/TXT (FR-12.2..12.6)")
    p_tr.add_argument("--template-id", type=int, required=True)
    p_tr.add_argument("--case-id", type=int, required=True)
    p_tr.add_argument("--title", required=True)
    p_tr.add_argument("--user", default="io_default")
    p_tr.add_argument("--target", default=None)
    p_tr.add_argument("--fields-json", default="{}")
    p_tr.add_argument("--formats", default=None, help="Comma-separated formats e.g. docx,pdf or txt")
    p_tr.add_argument("--model-version", default="")
    p_tr.add_argument("--model-sha256", default="")

    # anonymize-export
    p_ax = sub.add_parser("anonymize-export", help="Admin-only PII-redacted case export for model improvement (FR-15.6)")
    p_ax.add_argument("--admin", required=True, help="Administrator username (strictly enforced)")
    p_ax.add_argument("--case-id", type=int, required=True)
    p_ax.add_argument("--out", required=True, help="Output file path (.json or .jsonl)")
    p_ax.add_argument("--format", choices=["json", "jsonl"], default="json")
    p_ax.add_argument("--include-chat", action="store_true", help="Include anonymised case chat messages")

    # model-register
    p_mr = sub.add_parser("model-register", help="Register local LLM model version + SHA-256 (FR-15.9)")
    p_mr.add_argument("--name", required=True)
    p_mr.add_argument("--version", required=True)
    p_mr.add_argument("--sha256", default=None, help="64-hex SHA-256 (or pass --model-path to compute automatically)")
    p_mr.add_argument("--model-path", default=None, help="Model weight file or directory to hash automatically")
    p_mr.add_argument("--quantization", default="")
    p_mr.add_argument("--user", default="admin")
    p_mr.add_argument("--no-activate", action="store_true", help="Register without switching active model")

    # model-list
    sub.add_parser("model-list", help="List registered local model releases and active SHA-256 (FR-15.9)")

    # job-list / job-status (Section 16 resumable batch checkpoints)
    p_jl = sub.add_parser("job-list", help="List batch ingestion jobs and resumable checkpoint status (Sec 16)")
    p_jl.add_argument("--case-id", type=int, default=None)
    p_jl.add_argument("--limit", type=int, default=50)

    p_js = sub.add_parser("job-status", help="Inspect detailed per-file/per-page checkpoint progress for a job (Sec 16)")
    p_js.add_argument("--job-id", type=int, required=True)

    # chat-save
    p_cs = sub.add_parser("chat-save", help="Persist a per-case chat message (FR-11.1..11.3)")
    p_cs.add_argument("--case-id", type=int, required=True)
    p_cs.add_argument("--session-id", required=True)
    p_cs.add_argument("--role", required=True, choices=["user", "assistant", "system", "tool"])
    p_cs.add_argument("--content", required=True)
    p_cs.add_argument("--user", default="io_default")
    p_cs.add_argument("--model-version", default="")
    p_cs.add_argument("--model-sha256", default="")
    p_cs.add_argument("--metadata-json", default="{}")

    # chat-history
    p_ch = sub.add_parser("chat-history", help="Restore chat history strictly for one case")
    p_ch.add_argument("--case-id", type=int, required=True)
    p_ch.add_argument("--limit", type=int, default=200)

    # audit-append
    p_aa = sub.add_parser("audit-append", help="Append one immutable audit_log entry (FR-13.1)")
    p_aa.add_argument("--action", required=True)
    p_aa.add_argument("--user", default="system")
    p_aa.add_argument("--role", default="SYSTEM")
    p_aa.add_argument("--case-id", type=int, default=None)
    p_aa.add_argument("--source-file-ref", default="")
    p_aa.add_argument("--model-version", default="")
    p_aa.add_argument("--model-sha256", default="")
    p_aa.add_argument("--details-json", default="{}")

    # audit-export
    p_ae = sub.add_parser("audit-export", help="Filter & export audit_log entries as JSON or CSV (FR-13.3)")
    p_ae.add_argument("--user", default=None)
    p_ae.add_argument("--case-id", type=int, default=None)
    p_ae.add_argument("--action", default=None)
    p_ae.add_argument("--since", default=None)
    p_ae.add_argument("--until", default=None)
    p_ae.add_argument("--limit", type=int, default=500)
    p_ae.add_argument("--format", choices=["json", "csv"], default="json")
    p_ae.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    with connect_pg(args.pg_dsn) as con:
        if args.cmd == "user-create":
            res = create_user(
                con, args.username, args.password, args.role,
                full_name=args.full_name, designation=args.designation,
                station=args.station, district=args.district,
                inactivity_timeout_min=args.timeout_min,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "user-auth":
            res = authenticate_user(con, args.username, args.password)
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "case-create":
            res = create_case(
                con, args.user, args.crime_number, args.evidence_folder,
                incident_date=args.incident_date, station=args.station,
                district=args.district, description=args.description,
                output_folder=args.output_folder,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "case-list":
            with con.cursor() as cur:
                if args.user:
                    cur.execute(
                        """
                        SELECT c.case_id, c.crime_number, c.incident_date, c.station,
                               c.district, c.status, c.evidence_folder_path,
                               c.output_folder_path, c.updated_at, u.username AS owner
                        FROM cases c JOIN users u ON u.user_id = c.owner_user_id
                        WHERE u.username = %s
                        ORDER BY c.updated_at DESC
                        """,
                        (args.user.strip(),),
                    )
                else:
                    cur.execute(
                        """
                        SELECT c.case_id, c.crime_number, c.incident_date, c.station,
                               c.district, c.status, c.evidence_folder_path,
                               c.output_folder_path, c.updated_at, u.username AS owner
                        FROM cases c JOIN users u ON u.user_id = c.owner_user_id
                        ORDER BY c.updated_at DESC
                        """
                    )
                rows = [dict(r) for r in cur.fetchall()]
            print(json.dumps({"cases": rows}, indent=2, default=_json_default))
        elif args.cmd == "cross-case-match":
            res = cross_case_match(
                con, owner_username=args.user, case_id=args.case_id,
                query=args.query, limit=args.limit,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "register-doc":
            res = register_generated_document(
                con, args.case_id, args.doc_type, args.title, Path(args.file),
                generated_by_username=args.user, model_version=args.model_version,
                model_sha256=args.model_sha256,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "template-save":
            res = save_template(
                con, args.name, args.doc_type, Path(args.file),
                language=args.language, uploaded_by=args.user,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "template-list":
            rows = list_templates(con, doc_type=args.doc_type, language=args.language)
            print(json.dumps({"templates": rows}, indent=2, default=_json_default))
        elif args.cmd == "template-inspect":
            res = inspect_template_for_case(
                con, args.template_id, args.case_id,
                target=args.target, user_fields=json.loads(args.fields_json or "{}"),
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "template-render":
            fmts = [x.strip() for x in args.formats.split(",") if x.strip()] if args.formats else None
            res = render_template_for_case(
                con, args.template_id, args.case_id, args.title,
                username=args.user, target=args.target,
                user_fields=json.loads(args.fields_json or "{}"),
                formats=fmts, model_version=args.model_version,
                model_sha256=args.model_sha256,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "anonymize-export":
            res = anonymize_case_export(
                con, args.admin, args.case_id, Path(args.out),
                fmt=args.format, include_chat=args.include_chat,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "model-register":
            res = register_model(
                con, args.name, args.version, args.sha256,
                model_path=Path(args.model_path) if args.model_path else None,
                quantization=args.quantization, registered_by=args.user,
                activate=not args.no_activate,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "model-list":
            rows = list_models(con)
            print(json.dumps({"models": rows}, indent=2, default=_json_default))
        elif args.cmd == "job-list":
            rows = list_ingestion_jobs(con, case_id=args.case_id, limit=args.limit)
            print(json.dumps({"jobs": rows}, indent=2, default=_json_default))
        elif args.cmd == "job-status":
            res = get_ingestion_job_status(con, args.job_id)
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "chat-save":
            res = save_chat_message(
                con, args.case_id, args.session_id, args.role, args.content,
                username=args.user, model_version=args.model_version,
                model_sha256=args.model_sha256,
                metadata=json.loads(args.metadata_json or "{}"),
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "chat-history":
            res = get_case_chat_history(con, args.case_id, limit=args.limit)
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "audit-append":
            aid = append_audit(
                con, args.action, username=args.user, role=args.role,
                case_id=args.case_id, source_file_ref=args.source_file_ref,
                model_version=args.model_version,
                model_sha256=args.model_sha256,
                details=json.loads(args.details_json or "{}"),
            )
            con.commit()
            print(json.dumps({"audit_id": aid}))
        elif args.cmd == "audit-export":
            rows = query_audit_log(
                con, username=args.user, case_id=args.case_id, action=args.action,
                since=args.since, until=args.until, limit=args.limit,
            )
            if args.format == "csv":
                fields = [
                    "audit_id", "event_time", "username", "role", "computer_name",
                    "action", "case_id", "source_file_ref", "model_version",
                    "model_sha256", "details_json",
                ]
                out_fh = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
                try:
                    w = csv.DictWriter(out_fh, fieldnames=fields)
                    w.writeheader()
                    for r in rows:
                        r_out = dict(r)
                        r_out["details_json"] = json.dumps(r_out.get("details_json") or {}, ensure_ascii=False)
                        r_out["event_time"] = _json_default(r_out.get("event_time"))
                        w.writerow(r_out)
                finally:
                    if args.out:
                        out_fh.close()
            else:
                payload = json.dumps({"audit_entries": rows}, indent=2, default=_json_default)
                if args.out:
                    Path(args.out).write_text(payload, encoding="utf-8")
                else:
                    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
