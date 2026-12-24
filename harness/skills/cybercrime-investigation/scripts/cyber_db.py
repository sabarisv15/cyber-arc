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
import sys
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
    """Insert an immutable audit event into PostgreSQL audit_log."""
    model_ver = model_version or os.environ.get("CYBERARC_MODEL_VERSION", "")
    model_hash = model_sha256 or os.environ.get("CYBERARC_MODEL_SHA256", "")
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

    # Inspect text-based files for FR-4.3 compliance
    disclaimer_included = False
    ext = source_path.suffix.lstrip(".").lower() or "bin"
    if ext in ("md", "txt", "html", "csv", "json"):
        txt = source_path.read_text(encoding="utf-8", errors="ignore")
        disclaimer_included = REPORT_DISCLAIMER in txt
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

    with con.cursor() as cur:
        cur.execute(
            """
            INSERT INTO generated_documents
                (case_id, doc_type, title, version, file_format, file_path, sha256,
                 source_file_ids, disclaimer_included, generated_by,
                 generated_by_username, model_version)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            RETURNING doc_id, case_id, doc_type, title, version, file_format,
                      file_path, sha256, disclaimer_included, created_at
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
                model_version or os.environ.get("CYBERARC_MODEL_VERSION", ""),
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
        model_version=model_version,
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
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Persist a chat message strictly scoped to one case_id (FR-11.1..11.3)."""
    with con.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE username = %s", (username,))
        u = cur.fetchone()
        uid = int(u["user_id"]) if u else None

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
            cur.execute(
                """
                INSERT INTO case_chat_sessions (opencode_session_id, case_id, user_id, title)
                VALUES (%s, %s, %s, %s)
                """,
                (opencode_session_id, case_id, uid, f"Case {case_id} session"),
            )
        else:
            cur.execute(
                "UPDATE case_chat_sessions SET updated_at = NOW() WHERE opencode_session_id = %s",
                (opencode_session_id,),
            )

        cur.execute(
            """
            INSERT INTO case_chat_messages
                (opencode_session_id, case_id, role, content, content_sha256,
                 model_version, metadata_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
            RETURNING message_id, case_id, opencode_session_id, role, content_sha256, created_at
            """,
            (
                opencode_session_id,
                case_id,
                role.strip().lower(),
                content,
                sha256_text(content),
                model_version or os.environ.get("CYBERARC_MODEL_VERSION", ""),
                json.dumps(metadata or {}, ensure_ascii=False, default=_json_default),
            ),
        )
        msg = dict(cur.fetchone() or {})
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
# FR-12.2: Document Templates & FR-15.9: Model Registry
# ---------------------------------------------------------------------------
def save_template(
    con: "psycopg.Connection[Dict[str, Any]]",
    name: str,
    doc_type: str,
    file_path: Path,
    *,
    language: str = "en",
    uploaded_by: str = "io_default",
) -> Dict[str, Any]:
    dtype = doc_type.strip().upper()
    if dtype not in ("REPORT", "LETTER", "EMAIL_DRAFT"):
        raise ValueError("doc_type must be REPORT, LETTER, or EMAIL_DRAFT.")
    digest = sha256_file_bytes(file_path)
    ext = file_path.suffix.lstrip(".").lower() or "txt"
    content_text = (
        file_path.read_text(encoding="utf-8", errors="ignore")
        if ext in ("md", "txt", "html", "json")
        else ""
    )
    with con.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE username = %s", (uploaded_by,))
        u = cur.fetchone()
        cur.execute(
            """
            INSERT INTO document_templates
                (name, doc_type, language, file_format, content_text, file_path, sha256, uploaded_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (name, doc_type, language)
            DO UPDATE SET file_format = EXCLUDED.file_format,
                          content_text = EXCLUDED.content_text,
                          file_path = EXCLUDED.file_path,
                          sha256 = EXCLUDED.sha256,
                          is_active = TRUE
            RETURNING template_id, name, doc_type, language, file_format, sha256, created_at
            """,
            (
                name.strip(),
                dtype,
                language.strip().lower(),
                ext,
                content_text,
                str(file_path.resolve()),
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
        details={"template_id": row["template_id"], "name": name.strip(), "sha256": digest},
    )
    con.commit()
    return row


def register_model(
    con: "psycopg.Connection[Dict[str, Any]]",
    model_name: str,
    model_version: str,
    sha256_hex: str,
    *,
    quantization: str = "",
    registered_by: str = "admin",
) -> Dict[str, Any]:
    with con.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE username = %s", (registered_by,))
        u = cur.fetchone()
        cur.execute(
            """
            INSERT INTO model_registry (model_name, model_version, quantization, sha256, registered_by)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (model_name, model_version, sha256)
            DO UPDATE SET is_active = TRUE
            RETURNING model_id, model_name, model_version, quantization, sha256, registered_at
            """,
            (
                model_name.strip(),
                model_version.strip(),
                quantization.strip(),
                sha256_hex.strip().lower(),
                int(u["user_id"]) if u else None,
            ),
        )
        row = dict(cur.fetchone() or {})
    append_audit(
        con,
        "model_register",
        user_id=int(u["user_id"]) if u else None,
        username=registered_by,
        role="ADMIN",
        model_version=model_version.strip(),
        model_sha256=sha256_hex.strip().lower(),
        details={"model_name": model_name.strip(), "quantization": quantization.strip()},
    )
    con.commit()
    return row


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
            ret_col = "file_id" if table == "source_files" else ("id" if table in CASE_SCOPED_TABLES else None)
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

    # template-save
    p_ts = sub.add_parser("template-save", help="Store reusable document template (FR-12.2)")
    p_ts.add_argument("--name", required=True)
    p_ts.add_argument("--doc-type", required=True, choices=["REPORT", "LETTER", "EMAIL_DRAFT"])
    p_ts.add_argument("--file", required=True)
    p_ts.add_argument("--language", default="en")
    p_ts.add_argument("--user", default="io_default")

    # model-register
    p_mr = sub.add_parser("model-register", help="Register local LLM model version + SHA-256 (FR-15.9)")
    p_mr.add_argument("--name", required=True)
    p_mr.add_argument("--version", required=True)
    p_mr.add_argument("--sha256", required=True)
    p_mr.add_argument("--quantization", default="")
    p_mr.add_argument("--user", default="admin")

    # chat-save
    p_cs = sub.add_parser("chat-save", help="Persist a per-case chat message (FR-11.1..11.3)")
    p_cs.add_argument("--case-id", type=int, required=True)
    p_cs.add_argument("--session-id", required=True)
    p_cs.add_argument("--role", required=True, choices=["user", "assistant", "system", "tool"])
    p_cs.add_argument("--content", required=True)
    p_cs.add_argument("--user", default="io_default")
    p_cs.add_argument("--model-version", default="")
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
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "template-save":
            res = save_template(
                con, args.name, args.doc_type, Path(args.file),
                language=args.language, uploaded_by=args.user,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "model-register":
            res = register_model(
                con, args.name, args.version, args.sha256,
                quantization=args.quantization, registered_by=args.user,
            )
            print(json.dumps(res, indent=2, default=_json_default))
        elif args.cmd == "chat-save":
            res = save_chat_message(
                con, args.case_id, args.session_id, args.role, args.content,
                username=args.user, model_version=args.model_version,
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
