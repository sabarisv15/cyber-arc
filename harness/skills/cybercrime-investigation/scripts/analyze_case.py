#!/usr/bin/env python3
"""
Deterministic Offline Cybercrime Case Analyzer (FR-8.1..8.6, FR-9.1..9.3).

Queries the local case SQLite DB created by parse_records.py using pure SQL and
exact Decimal arithmetic. Every finding carries exact paired (source_file, source_row_or_page)
provenance. Outputs indicator-only factual leads (never guilt conclusions).

Zero network calls. Pure offline Python.
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Deterministic Indian 4-letter IFSC Prefix -> Issuing Bank Name Map
IFSC_BANK_MAP: Dict[str, str] = {
    "SBIN": "State Bank of India",
    "HDFC": "HDFC Bank",
    "ICIC": "ICICI Bank",
    "UTIB": "Axis Bank",
    "KVBL": "Karur Vysya Bank",
    "FDRL": "Federal Bank",
    "CNRB": "Canara Bank",
    "BARB": "Bank of Baroda",
    "PUNB": "Punjab National Bank",
    "IOBA": "Indian Overseas Bank",
    "IDIB": "Indian Bank",
    "UBIN": "Union Bank of India",
    "KKBK": "Kotak Mahindra Bank",
    "YESB": "Yes Bank",
    "INDB": "IndusInd Bank",
    "BKID": "Bank of India",
    "CBIN": "Central Bank of India",
    "MAHB": "Bank of Maharashtra",
    "UCBA": "UCO Bank",
    "PSIB": "Punjab & Sind Bank",
    "PYTM": "Paytm Payments Bank",
    "AIRP": "Airtel Payments Bank",
    "IPOS": "India Post Payments Bank",
    "CIUB": "City Union Bank",
    "TMBL": "Tamilnad Mercantile Bank",
    "SIBL": "South Indian Bank",
    "KARB": "Karnataka Bank",
    "SCBL": "Standard Chartered Bank",
    "HSBC": "HSBC Bank",
    "CITI": "Citibank",
    "DBSS": "DBS Bank India",
    "IDFB": "IDFC FIRST Bank",
    "RBLB": "RBL Bank",
    "AUBL": "AU Small Finance Bank",
    "ESFB": "Equitas Small Finance Bank",
    "UJVN": "Ujjivan Small Finance Bank",
}


def _load_cyber_db_module():
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import cyber_db
    return cyber_db


def _open_db(
    db_path: Optional[Path] = None,
    *,
    case_id: Optional[int] = None,
    pg_dsn: Optional[str] = None,
) -> Any:
    use_pg = pg_dsn is not None or case_id is not None or db_path is None
    if use_pg:
        cdb = _load_cyber_db_module()
        cid = case_id
        if cid is None:
            env_cid = os.environ.get("CYBERARC_CASE_ID", "").strip()
            if env_cid.isdigit():
                cid = int(env_cid)
            else:
                raise ValueError("PostgreSQL analysis requires --case-id <N> or CYBERARC_CASE_ID env var.")
        return cdb.open_case_pg(cid, pg_dsn, readonly_views=True)
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA busy_timeout = 10000;")
    con.row_factory = sqlite3.Row
    return con


def _table_exists(con: Any, table: str) -> bool:
    if getattr(con, "backend", "sqlite") == "postgresql":
        return con.table_exists(table)
    row = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return row is not None


def _col_exists(con: Any, table: str, col: str) -> bool:
    if getattr(con, "backend", "sqlite") == "postgresql":
        return con.col_exists(table, col)
    if not _table_exists(con, table):
        return False
    cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}
    return col in cols


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    try:
        return Decimal(str(val)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return Decimal("0.00")


def _parse_iso(ts: Optional[str]) -> Optional[dt.datetime]:
    if not ts:
        return None
    s = ts.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _is_date_only(ts: Optional[str]) -> bool:
    """Return True if timestamp lacks a real time component (date-only or midnight placeholder T00:00:00 / 00:00:00)."""
    if not ts:
        return True
    s = ts.strip()
    if len(s) < 16:
        return True
    if s.endswith("T00:00:00") or s.endswith(" 00:00:00"):
        return True
    return False


def _paired_ref_sql(file_col: str = "source_file", row_col: str = "source_row") -> str:
    """Paired SQLite MIN expression so sample_file and sample_row ALWAYS come from the same row."""
    return f"MIN({file_col} || '||' || printf('%09d', COALESCE({row_col}, 0)))"


def _split_paired_ref(ref: Optional[str]) -> Tuple[Optional[str], Optional[int]]:
    if not ref or "||" not in ref:
        return None, None
    fname, rstr = ref.rsplit("||", 1)
    try:
        return fname, int(rstr)
    except ValueError:
        return fname, None


def _unpack_paired_row(row_dict: Dict[str, Any], ref_key: str = "paired_ref", file_out: str = "sample_file", row_out: str = "sample_row") -> Dict[str, Any]:
    ref = row_dict.pop(ref_key, None)
    sf, sr = _split_paired_ref(ref)
    row_dict[file_out] = sf
    row_dict[row_out] = sr
    return row_dict


def _fmt_citation(source_file: Optional[str], row_or_page: Any) -> str:
    if not source_file:
        return ""
    unit = "Page" if str(source_file).lower().endswith(".pdf") else "Row"
    if row_or_page is None or row_or_page == "":
        return f"[{source_file}]"
    return f"[{source_file}, {unit} {row_or_page}]"


def _extract_bank_name(
    account_no: Optional[str],
    source_file: Optional[str],
    bank_ifsc: Optional[str] = None,
) -> str:
    if bank_ifsc:
        prefix = re.sub(r"[^A-Za-z]", "", str(bank_ifsc).strip().upper())[:4]
        if prefix in IFSC_BANK_MAP:
            return f"{IFSC_BANK_MAP[prefix]} (IFSC: {str(bank_ifsc).strip().upper()})"
    low = (account_no or "").lower()
    if "bank" in low:
        return (account_no or "").split("|")[0].strip()
    return f"UNKNOWN (not present in {source_file or 'source file'} — do NOT attribute to another file's bank; verify via KYC/IFSC)"


def _norm_query(q: str) -> str:
    s = q.strip()
    # Try IPv4/IPv6 canonicalization first
    cand_ip = s.strip("[]")
    if "%" in cand_ip:
        cand_ip = cand_ip.split("%", 1)[0]
    try:
        return str(ipaddress.ip_address(cand_ip))
    except ValueError:
        pass

    # Pure numeric / phone / IMEI with optional +, -, spaces, parens
    if re.fullmatch(r"[\+\-\s\(\)\d]+", s):
        digits = re.sub(r"\D", "", s)
        if digits:
            if len(digits) == 14 and digits.startswith("0091"):
                return digits[4:]
            if len(digits) == 12 and digits.startswith("91"):
                return digits[2:]
            if len(digits) == 11 and digits.startswith("0"):
                return digits[1:]
            return digits
    return s


def _query_imei_tac14(q_norm: str) -> Optional[str]:
    if q_norm.isdigit() and 14 <= len(q_norm) <= 16:
        return q_norm[:14]
    return None


def _night_hours_list(night_start: int, night_end: int) -> List[str]:
    """Build list of 2-digit hour strings for [night_start..night_end] inclusive, supporting wrap-around."""
    s = int(night_start) % 24
    e = int(night_end) % 24
    hours: List[str] = []
    cur = s
    while True:
        hours.append(f"{cur:02d}")
        if cur == e:
            break
        cur = (cur + 1) % 24
        if len(hours) >= 24:
            break
    return hours


def _daily_first_last_for_number(con: sqlite3.Connection, num: str, limit_days: int = 60) -> List[Dict[str, Any]]:
    """FR-8.2: Compute First Call and Last Call of EACH day for a subscriber."""
    rows = con.execute(
        """SELECT substr(call_datetime, 1, 10) AS day,
                  call_datetime, calling_norm, called_norm, duration_sec, call_type,
                  cell_id, tower_location, source_file, source_row
           FROM cdr_records
           WHERE (calling_norm = ? OR called_norm = ?) AND call_datetime IS NOT NULL
           ORDER BY call_datetime ASC, id ASC""",
        (num, num),
    ).fetchall()
    by_day: Dict[str, List[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        by_day[r["day"]].append(r)

    out: List[Dict[str, Any]] = []
    for day in sorted(by_day.keys())[:limit_days]:
        day_rows = by_day[day]
        first = day_rows[0]
        last = day_rows[-1]
        out.append({
            "day": day,
            "total_calls": len(day_rows),
            "first_call": {
                "datetime": first["call_datetime"],
                "counterparty": first["called_norm"] if first["calling_norm"] == num else first["calling_norm"],
                "call_type": first["call_type"],
                "duration_sec": first["duration_sec"],
                "cell_id": first["cell_id"],
                "tower_location": first["tower_location"],
                "citation": _fmt_citation(first["source_file"], first["source_row"]),
            },
            "last_call": {
                "datetime": last["call_datetime"],
                "counterparty": last["called_norm"] if last["calling_norm"] == num else last["calling_norm"],
                "call_type": last["call_type"],
                "duration_sec": last["duration_sec"],
                "cell_id": last["cell_id"],
                "tower_location": last["tower_location"],
                "citation": _fmt_citation(last["source_file"], last["source_row"]),
            },
        })
    return out


# ---------------------------------------------------------------------------
# FR-8.2, FR-8.3, FR-8.4, FR-8.5, FR-9.1..9.3 Full Case Summary
# ---------------------------------------------------------------------------
def build_case_summary(
    db_path: Optional[Path] = None,
    top_n: int = 10,
    window_mins: int = 30,
    night_start: int = 0,
    night_end: int = 4,
    *,
    case_id: Optional[int] = None,
    pg_dsn: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    con = _open_db(db_path, case_id=case_id, pg_dsn=pg_dsn)

    has_cdr_tac14 = _col_exists(con, "cdr_records", "imei_tac14")
    has_ipdr_tac14 = _col_exists(con, "ipdr_records", "imei_tac14")
    has_caf_tac14 = _col_exists(con, "caf_records", "imei_tac14")
    has_cdr_cgi = _col_exists(con, "cdr_records", "cell_cgi")
    has_towers = _table_exists(con, "cell_towers")
    has_ncrp = _table_exists(con, "ncrp_trail")
    has_chats = _table_exists(con, "chat_messages")
    has_emails = _table_exists(con, "email_records")
    has_media = _table_exists(con, "evidence_media")
    has_docs = _table_exists(con, "evidence_documents")
    has_ocr_pages = _table_exists(con, "ocr_pages")

    cdr_imei_expr = "COALESCE(imei_tac14, imei)" if has_cdr_tac14 else "imei"
    caf_imei_expr = "COALESCE(c.imei_tac14, c.imei_at_activation)" if has_caf_tac14 else "c.imei_at_activation"
    cdr_r_imei_expr = "COALESCE(r.imei_tac14, r.imei)" if has_cdr_tac14 else "r.imei"

    # 1. Source File Inventory & Provenance
    files = [
        dict(r) for r in con.execute(
            "SELECT file_id,file_name,sha256,file_type,record_type,status,rows_read,rows_loaded,rows_rejected,warnings_json FROM source_files ORDER BY file_id"
        ).fetchall()
    ]
    for f in files:
        f["warnings"] = json.loads(f.pop("warnings_json") or "[]")

    counts: Dict[str, int] = {
        "cdr_records": con.execute("SELECT COUNT(*) FROM cdr_records").fetchone()[0],
        "ipdr_records": con.execute("SELECT COUNT(*) FROM ipdr_records").fetchone()[0],
        "caf_records": con.execute("SELECT COUNT(*) FROM caf_records").fetchone()[0],
        "bank_transactions": con.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0],
        "rejected_rows": con.execute("SELECT COUNT(*) FROM rejected_rows").fetchone()[0],
    }
    if has_towers:
        counts["cell_towers"] = con.execute("SELECT COUNT(*) FROM cell_towers").fetchone()[0]
    if has_ncrp:
        counts["ncrp_trail"] = con.execute("SELECT COUNT(*) FROM ncrp_trail").fetchone()[0]
    if has_chats:
        counts["chat_messages"] = con.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0]
    if has_emails:
        counts["email_records"] = con.execute("SELECT COUNT(*) FROM email_records").fetchone()[0]
    if has_media:
        counts["evidence_media"] = con.execute("SELECT COUNT(*) FROM evidence_media").fetchone()[0]
    if has_docs:
        counts["evidence_documents"] = con.execute("SELECT COUNT(*) FROM evidence_documents").fetchone()[0]
    if has_ocr_pages:
        counts["ocr_pages"] = con.execute("SELECT COUNT(*) FROM ocr_pages").fetchone()[0]

    # 2. CDR Analysis (FR-8.2 & FR-8.4)
    cdr_summary: Dict[str, Any] = {"total_records": counts["cdr_records"]}
    cdr_active_numbers: Set[str] = set()
    night_hours = _night_hours_list(night_start, night_end)
    night_ph = ",".join("?" for _ in night_hours)

    if counts["cdr_records"] > 0:
        row_span = con.execute(
            "SELECT MIN(call_datetime) AS first_dt, MAX(call_datetime) AS last_dt, SUM(COALESCE(duration_sec,0)) AS total_dur FROM cdr_records"
        ).fetchone()
        cdr_summary["date_range"] = {"first": row_span["first_dt"], "last": row_span["last_dt"]}
        cdr_summary["total_duration_sec"] = row_span["total_dur"]
        cdr_summary["unique_calling"] = con.execute("SELECT COUNT(DISTINCT calling_norm) FROM cdr_records WHERE calling_norm IS NOT NULL").fetchone()[0]
        cdr_summary["unique_called"] = con.execute("SELECT COUNT(DISTINCT called_norm) FROM cdr_records WHERE called_norm IS NOT NULL").fetchone()[0]

        # Top Contact Pairs (with paired first-occurrence provenance)
        top_pairs = con.execute(
            f"""SELECT calling_norm, called_norm, COUNT(*) AS call_count,
                       SUM(COALESCE(duration_sec,0)) AS total_duration_sec,
                       MIN(call_datetime) AS first_call, MAX(call_datetime) AS last_call,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM cdr_records
                WHERE calling_norm IS NOT NULL AND called_norm IS NOT NULL
                GROUP BY calling_norm, called_norm
                ORDER BY call_count DESC, total_duration_sec DESC
                LIMIT ?""",
            (top_n,),
        ).fetchall()
        cdr_summary["top_contact_pairs"] = [_unpack_paired_row(dict(r)) for r in top_pairs]

        # Top Active Numbers (with paired first-occurrence provenance)
        top_nums = con.execute(
            f"""SELECT num, COUNT(*) AS total_events,
                       SUM(CASE WHEN role='calling' THEN 1 ELSE 0 END) AS outgoing_or_calling,
                       SUM(CASE WHEN role='called' THEN 1 ELSE 0 END) AS incoming_or_called,
                       SUM(COALESCE(dur,0)) AS total_duration_sec,
                       {_paired_ref_sql("sfile", "srow")} AS paired_ref
                FROM (
                    SELECT calling_norm AS num, 'calling' AS role, duration_sec AS dur, source_file AS sfile, source_row AS srow FROM cdr_records WHERE calling_norm IS NOT NULL
                    UNION ALL
                    SELECT called_norm AS num, 'called' AS role, duration_sec AS dur, source_file AS sfile, source_row AS srow FROM cdr_records WHERE called_norm IS NOT NULL
                ) AS active_sub
                GROUP BY num
                ORDER BY total_events DESC
                LIMIT ?""",
            (top_n,),
        ).fetchall()
        cdr_summary["top_active_numbers"] = [_unpack_paired_row(dict(r)) for r in top_nums]
        cdr_active_numbers = {r["num"] for r in cdr_summary["top_active_numbers"]}

        # FR-8.2: Daily First Call & Last Call for top 3 active subscribers
        daily_fl: Dict[str, List[Dict[str, Any]]] = {}
        for item in cdr_summary["top_active_numbers"][:3]:
            daily_fl[item["num"]] = _daily_first_last_for_number(con, item["num"], limit_days=60)
        cdr_summary["daily_first_last_calls"] = daily_fl

        # Unique vs Repeat Contacts
        repeat_stats = con.execute(
            """SELECT
                 SUM(CASE WHEN cnt = 1 THEN 1 ELSE 0 END) AS single_contact_pairs,
                 SUM(CASE WHEN cnt > 1 THEN 1 ELSE 0 END) AS repeat_contact_pairs
               FROM (
                 SELECT calling_norm, called_norm, COUNT(*) AS cnt
                 FROM cdr_records
                 WHERE calling_norm IS NOT NULL AND called_norm IS NOT NULL
                 GROUP BY calling_norm, called_norm
               ) AS repeat_sub"""
        ).fetchone()
        cdr_summary["unique_vs_repeat_pairs"] = dict(repeat_stats)

        # Busiest Days & Spikes (with paired provenance)
        daily = con.execute(
            f"""SELECT substr(call_datetime,1,10) AS day, COUNT(*) AS calls,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM cdr_records WHERE call_datetime IS NOT NULL
                GROUP BY day ORDER BY calls DESC"""
        ).fetchall()
        daily_unpacked = [_unpack_paired_row(dict(r)) for r in daily]
        cdr_summary["busiest_days"] = daily_unpacked[:5]
        if len(daily_unpacked) >= 3:
            avg_daily = sum(r["calls"] for r in daily_unpacked) / len(daily_unpacked)
            spikes = [r for r in daily_unpacked if r["calls"] >= max(5, avg_daily * 2.0)]
            cdr_summary["activity_spikes"] = {"daily_mean": round(avg_daily, 2), "spike_days": spikes[:10]}
        else:
            cdr_summary["activity_spikes"] = {"daily_mean": daily_unpacked[0]["calls"] if daily_unpacked else 0, "spike_days": []}

        # Busiest Hours & Custom Night-Time Window (FR-8.2 & FR-8.4)
        hourly = con.execute(
            """SELECT substr(call_datetime,12,2) AS hour, COUNT(*) AS calls
               FROM cdr_records WHERE length(call_datetime) >= 13
               GROUP BY hour ORDER BY calls DESC"""
        ).fetchall()
        cdr_summary["busiest_hours"] = [dict(r) for r in hourly[:5]]
        night_cnt = con.execute(
            f"SELECT COUNT(*) FROM cdr_records WHERE length(call_datetime) >= 13 AND substr(call_datetime,12,2) IN ({night_ph})",
            night_hours,
        ).fetchone()[0]
        night_samples = [
            dict(r) for r in con.execute(
                f"""SELECT source_file, source_row, calling_norm, called_norm, call_datetime, duration_sec, call_type
                    FROM cdr_records
                    WHERE length(call_datetime) >= 13 AND substr(call_datetime,12,2) IN ({night_ph})
                    ORDER BY call_datetime LIMIT 25""",
                night_hours,
            ).fetchall()
        ]
        night_block = {
            "window_hours": f"{night_start:02d}:00-{night_end:02d}:59",
            "hours_included": night_hours,
            "count": night_cnt,
            "total_count": night_cnt,
            "sample_truncated": night_cnt > len(night_samples),
            "samples": night_samples,
        }
        cdr_summary["night_activity"] = night_block
        cdr_summary["night_activity_00_05"] = night_block  # Backwards compatibility

        # Call Forwarding Presence — exact total_count + capped 25 sample
        fwd_total = con.execute(
            "SELECT COUNT(*) FROM cdr_records WHERE call_forwarding_no IS NOT NULL AND call_forwarding_no != ''"
        ).fetchone()[0]
        fwd_rows = [
            dict(r) for r in con.execute(
                """SELECT source_file, source_row, calling_norm, called_norm, call_forwarding_no, call_datetime
                   FROM cdr_records WHERE call_forwarding_no IS NOT NULL AND call_forwarding_no != ''
                   ORDER BY call_datetime LIMIT 25"""
            ).fetchall()
        ]
        cdr_summary["call_forwarding_events"] = {
            "count": fwd_total,
            "total_count": fwd_total,
            "sample_truncated": fwd_total > len(fwd_rows),
            "samples": fwd_rows,
        }

        # Direction-aware IMEI owner expression
        imei_owner_sql = """CASE
            WHEN UPPER(COALESCE(call_type,'')) LIKE 'IN%'
              OR UPPER(COALESCE(call_type,'')) LIKE 'MT%'
              OR UPPER(COALESCE(call_type,'')) LIKE '%INCOMING%'
            THEN COALESCE(called_norm, calling_norm)
            ELSE COALESCE(calling_norm, called_norm)
        END"""

        # IMEI Sharing using canonical 14-digit TAC+SNR prefix (links 14/15/16-digit IMEIs)
        imei_multi_sim = con.execute(
            f"""SELECT {cdr_imei_expr} AS imei_tac14,
                       GROUP_CONCAT(DISTINCT imei) AS raw_imeis,
                       COUNT(DISTINCT {imei_owner_sql}) AS distinct_numbers,
                       GROUP_CONCAT(DISTINCT {imei_owner_sql}) AS numbers,
                       COUNT(*) AS events,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM cdr_records
                WHERE {cdr_imei_expr} IS NOT NULL AND {cdr_imei_expr} != ''
                  AND (calling_norm IS NOT NULL OR called_norm IS NOT NULL)
                GROUP BY {cdr_imei_expr}
                HAVING COUNT(DISTINCT {imei_owner_sql}) >= 2
                ORDER BY distinct_numbers DESC, events DESC
                LIMIT 25"""
        ).fetchall()
        cdr_summary["shared_imei_multi_sim"] = [_unpack_paired_row(dict(r)) for r in imei_multi_sim]

        # Handset Switching (Same subscriber using >= 2 distinct 14-digit TAC+SNR handsets)
        num_multi_imei = con.execute(
            f"""SELECT {imei_owner_sql} AS subscriber_norm,
                       COUNT(DISTINCT {cdr_imei_expr}) AS distinct_imeis,
                       GROUP_CONCAT(DISTINCT {cdr_imei_expr}) AS imeis,
                       COUNT(*) AS events,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM cdr_records
                WHERE {cdr_imei_expr} IS NOT NULL AND {cdr_imei_expr} != ''
                  AND (calling_norm IS NOT NULL OR called_norm IS NOT NULL)
                GROUP BY subscriber_norm
                HAVING COUNT(DISTINCT {cdr_imei_expr}) >= 2
                ORDER BY distinct_imeis DESC, events DESC
                LIMIT 25"""
        ).fetchall()
        cdr_summary["number_multiple_imeis"] = [_unpack_paired_row(dict(r)) for r in num_multi_imei]

        # Join Cell Tower Lat/Long if cell_towers master table is populated
        if has_towers and counts.get("cell_towers", 0) > 0 and has_cdr_cgi:
            tower_hits = con.execute(
                """SELECT r.cell_cgi, t.lat, t.lon, t.address, t.azimuth, COUNT(*) AS cdr_hits
                   FROM cdr_records r
                   JOIN cell_towers t ON r.cell_cgi = t.cell_cgi
                   WHERE r.cell_cgi IS NOT NULL
                   GROUP BY r.cell_cgi, t.lat, t.lon, t.address, t.azimuth
                   ORDER BY cdr_hits DESC LIMIT 20"""
            ).fetchall()
            cdr_summary["matched_cell_towers"] = [dict(r) for r in tower_hits]

    # 3. IPDR Analysis (FR-5.2, FR-9.1 CGNAT Pivot + Email IP Cross-Match)
    ipdr_summary: Dict[str, Any] = {"total_records": counts["ipdr_records"]}
    if counts["ipdr_records"] > 0:
        shared_ips = con.execute(
            f"""SELECT COALESCE(public_ip, source_ip) AS ip,
                       COUNT(DISTINCT COALESCE(msisdn_norm, user_id)) AS distinct_subscribers,
                       GROUP_CONCAT(DISTINCT COALESCE(msisdn_norm, user_id)) AS subscribers,
                       COUNT(*) AS sessions,
                       SUM(CASE WHEN public_port IS NOT NULL OR source_port IS NOT NULL THEN 1 ELSE 0 END) AS rows_with_port,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM ipdr_records
                WHERE COALESCE(public_ip, source_ip) IS NOT NULL
                GROUP BY ip
                HAVING COUNT(DISTINCT COALESCE(msisdn_norm, user_id)) >= 2
                ORDER BY distinct_subscribers DESC, sessions DESC
                LIMIT 25"""
        ).fetchall()
        ipdr_summary["shared_ip_indicators"] = [_unpack_paired_row(dict(r)) for r in shared_ips]
        port_present = con.execute("SELECT COUNT(*) FROM ipdr_records WHERE public_port IS NOT NULL OR source_port IS NOT NULL").fetchone()[0]
        ipdr_summary["cgnat_source_port_coverage"] = {
            "rows_with_port": port_present,
            "total_rows": counts["ipdr_records"],
            "cgnat_note": "Source/public port present for NAT disambiguation" if port_present > 0 else "No source/public port present; shared IP may be CGNAT and requires ISP NAT syslog with port before attributing to one subscriber",
        }
        top_domains = con.execute(
            """SELECT domain, COUNT(*) AS hits, COUNT(DISTINCT COALESCE(msisdn_norm, user_id)) AS subscribers
               FROM ipdr_records WHERE domain IS NOT NULL AND domain != ''
               GROUP BY domain ORDER BY hits DESC LIMIT 10"""
        ).fetchall()
        ipdr_summary["top_domains"] = [dict(r) for r in top_domains]

        # Cross-match IPDR IPs against Email Received IPs
        if has_emails and counts.get("email_records", 0) > 0:
            email_ip_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for er in con.execute("SELECT source_file, from_addr, subject, msg_date, received_ips_json FROM email_records").fetchall():
                for ip in json.loads(er["received_ips_json"] or "[]"):
                    email_ip_map[ip].append({
                        "email_file": er["source_file"], "from": er["from_addr"],
                        "subject": er["subject"], "date": er["msg_date"],
                    })
            if email_ip_map:
                ph = ",".join("?" for _ in email_ip_map)
                ips_list = list(email_ip_map.keys())
                matched_ipdr = con.execute(
                    f"""SELECT source_file, source_row, msisdn_norm, user_id, source_ip, public_ip, session_start
                        FROM ipdr_records
                        WHERE public_ip IN ({ph}) OR source_ip IN ({ph})
                        LIMIT 25""",
                    ips_list + ips_list,
                ).fetchall()
                ipdr_email_links = []
                for mr in matched_ipdr:
                    hit_ip = mr["public_ip"] if mr["public_ip"] in email_ip_map else mr["source_ip"]
                    ipdr_email_links.append({
                        "matched_ip": hit_ip,
                        "ipdr_subscriber": mr["msisdn_norm"] or mr["user_id"],
                        "ipdr_session_start": mr["session_start"],
                        "ipdr_source": _fmt_citation(mr["source_file"], mr["source_row"]),
                        "email_matches": email_ip_map.get(hit_ip, [])[:3],
                    })
                if ipdr_email_links:
                    ipdr_summary["ipdr_email_ip_matches"] = ipdr_email_links

    # 4. CAF Analysis & Missing-CAF / Duplicate-KYC / 14-digit IMEI Pivots (FR-5.3, FR-9.1)
    caf_summary: Dict[str, Any] = {"total_records": counts["caf_records"]}
    if counts["caf_records"] > 0:
        dup_id = con.execute(
            f"""SELECT id_type, id_number, COUNT(DISTINCT mobile_norm) AS mobile_count,
                       GROUP_CONCAT(DISTINCT mobile_norm) AS mobiles,
                       {_paired_ref_sql("source_file", "source_row_or_page")} AS paired_ref
                FROM caf_records WHERE id_number IS NOT NULL AND id_number != ''
                GROUP BY id_type, id_number HAVING COUNT(DISTINCT mobile_norm) >= 2 LIMIT 25"""
        ).fetchall()
        caf_summary["shared_kyc_id_numbers"] = [_unpack_paired_row(dict(r)) for r in dup_id]

        # Cross-check CAF IMEI vs CDR IMEI via 14-digit TAC+SNR prefix
        caf_cdr_imei_links = con.execute(
            f"""SELECT {caf_imei_expr} AS imei_tac14, c.mobile_norm AS caf_mobile, c.subscriber_name,
                       GROUP_CONCAT(DISTINCT r.calling_norm) AS cdr_calling_numbers,
                       c.source_file AS caf_file, c.source_row_or_page AS caf_row,
                       {_paired_ref_sql("r.source_file", "r.source_row")} AS cdr_paired_ref
                FROM caf_records c
                JOIN cdr_records r ON {caf_imei_expr} = {cdr_r_imei_expr}
                WHERE {caf_imei_expr} IS NOT NULL AND {caf_imei_expr} != ''
                  AND c.mobile_norm != r.calling_norm
                GROUP BY {caf_imei_expr}, c.mobile_norm, c.subscriber_name, c.source_file, c.source_row_or_page
                LIMIT 25"""
        ).fetchall()
        caf_summary["caf_imei_used_by_other_cdr_sim"] = [
            _unpack_paired_row(dict(r), ref_key="cdr_paired_ref", file_out="cdr_file", row_out="cdr_row")
            for r in caf_cdr_imei_links
        ]

        if _col_exists(con, "caf_records", "extra_json"):
            extra_caf_cnt = con.execute(
                "SELECT COUNT(*) FROM caf_records WHERE extra_json IS NOT NULL AND CAST(extra_json AS TEXT) NOT IN ('', '{}')"
            ).fetchone()[0]
            if extra_caf_cnt > 0:
                extra_caf_rows = con.execute(
                    """SELECT source_file, source_row_or_page, mobile_norm, subscriber_name, imei_at_activation, extra_json
                       FROM caf_records
                       WHERE extra_json IS NOT NULL AND CAST(extra_json AS TEXT) NOT IN ('', '{}')
                       LIMIT 25"""
                ).fetchall()
                parsed_extra_rows: List[Dict[str, Any]] = []
                for er in extra_caf_rows:
                    d_er = dict(er)
                    try:
                        d_er["extra_fields"] = json.loads(d_er.pop("extra_json"))
                    except Exception:
                        d_er["extra_fields"] = d_er.pop("extra_json")
                    d_er["citation"] = _fmt_citation(d_er.get("source_file"), d_er.get("source_row_or_page"))
                    parsed_extra_rows.append(d_er)
                caf_summary["records_with_extra_fields"] = {
                    "total_count": extra_caf_cnt,
                    "samples": parsed_extra_rows,
                }

    missing_caf_numbers: List[str] = []
    if cdr_active_numbers:
        caf_mobiles = {r[0] for r in con.execute("SELECT DISTINCT mobile_norm FROM caf_records WHERE mobile_norm IS NOT NULL").fetchall()}
        missing_caf_numbers = sorted(n for n in cdr_active_numbers if n not in caf_mobiles)[:15]
    caf_summary["top_cdr_numbers_missing_caf"] = missing_caf_numbers

    # 5. Bank Transaction Analysis (FR-8.5 & FR-9.1)
    bank_summary: Dict[str, Any] = {"total_records": counts["bank_transactions"]}
    rapid_sweeps_ts: List[Dict[str, Any]] = []
    rapid_sweeps_ts_total = 0
    rapid_sweeps_sd: List[Dict[str, Any]] = []
    rapid_sweeps_sd_total = 0
    round_transfers: List[Dict[str, Any]] = []
    round_transfers_total = 0
    mobile_mismatches: List[Dict[str, Any]] = []
    pass_through_ts: List[Dict[str, Any]] = []
    pass_through_ts_total = 0
    pass_through_sd: List[Dict[str, Any]] = []
    pass_through_sd_total = 0

    if counts["bank_transactions"] > 0:
        b_rows = con.execute(
            """SELECT id, source_file, sheet_name, source_row_or_page, account_no, account_role,
                      bank_ifsc, txn_datetime, narration, debit, credit, amount, txn_type, balance, mode,
                      counterparty_account, utr_ref, kyc_mobile_norm, sms_alert_mobile_norm
               FROM bank_transactions ORDER BY account_no, txn_datetime, id"""
        ).fetchall()

        total_debit = Decimal("0.00")
        total_credit = Decimal("0.00")
        mode_counts: Dict[str, int] = defaultdict(int)
        acct_totals: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {"count": 0, "debit": Decimal("0.00"), "credit": Decimal("0.00"), "sample_file": None, "sample_row": None, "bank_ifsc": None}
        )
        cp_totals: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {"count": 0, "total_amount": Decimal("0.00"), "sample_file": None, "sample_row": None}
        )
        by_acct: Dict[str, List[sqlite3.Row]] = defaultdict(list)
        # Strictly separated incoming credits vs outgoing debits for pass-through mule hops
        incoming_ts_by_acct: Dict[str, List[Tuple[dt.datetime, Decimal, sqlite3.Row, Optional[str]]]] = defaultdict(list)
        outgoing_ts_by_acct: Dict[str, List[Tuple[dt.datetime, Decimal, sqlite3.Row, Optional[str]]]] = defaultdict(list)
        incoming_sd_by_acct: Dict[str, List[Tuple[dt.date, Decimal, sqlite3.Row, Optional[str]]]] = defaultdict(list)
        outgoing_sd_by_acct: Dict[str, List[Tuple[dt.date, Decimal, sqlite3.Row, Optional[str]]]] = defaultdict(list)

        for r in b_rows:
            deb = _dec(r["debit"])
            cred = _dec(r["credit"])
            amt = _dec(r["amount"]) if r["amount"] not in (None, "") else max(deb, cred)
            ttype = (r["txn_type"] or "").upper()
            total_debit += deb
            total_credit += cred
            if r["mode"]:
                mode_counts[r["mode"]] += 1
            acct = r["account_no"] or r["sheet_name"] or "UNKNOWN"
            acct_totals[acct]["count"] += 1
            acct_totals[acct]["debit"] += deb
            acct_totals[acct]["credit"] += cred
            if acct_totals[acct]["sample_file"] is None:
                acct_totals[acct]["sample_file"] = r["source_file"]
                acct_totals[acct]["sample_row"] = r["source_row_or_page"]
            if r["bank_ifsc"] and not acct_totals[acct]["bank_ifsc"]:
                acct_totals[acct]["bank_ifsc"] = r["bank_ifsc"]
            by_acct[acct].append(r)

            cp = r["counterparty_account"]
            if cp:
                cp_totals[cp]["count"] += 1
                cp_totals[cp]["total_amount"] += amt
                if cp_totals[cp]["sample_file"] is None:
                    cp_totals[cp]["sample_file"] = r["source_file"]
                    cp_totals[cp]["sample_row"] = r["source_row_or_page"]

            # Round-amount indicator (>= 10,000 and exact multiple of 5,000) — exact total_count!
            if amt >= Decimal("10000.00") and (amt % Decimal("5000.00") == Decimal("0.00")):
                round_transfers_total += 1
                if len(round_transfers) < 25:
                    round_transfers.append({
                        "account_no": acct, "counterparty": cp, "amount": str(amt),
                        "txn_type": r["txn_type"], "txn_datetime": r["txn_datetime"], "mode": r["mode"],
                        "source_file": r["source_file"], "source_row_or_page": r["source_row_or_page"],
                        "citation": _fmt_citation(r["source_file"], r["source_row_or_page"]),
                    })

            # KYC vs SMS-alert mobile mismatch indicator (FR-9.1 Mule Pivot)
            kyc_m, sms_m = r["kyc_mobile_norm"], r["sms_alert_mobile_norm"]
            if kyc_m and sms_m and kyc_m != sms_m:
                mobile_mismatches.append({
                    "account_no": acct, "kyc_mobile": kyc_m, "sms_alert_mobile": sms_m,
                    "source_file": r["source_file"], "source_row_or_page": r["source_row_or_page"],
                    "citation": _fmt_citation(r["source_file"], r["source_row_or_page"]),
                })

            # Strictly classify incoming vs outgoing for pass-through mule hops & exclude date-only from minute-window
            dt_str = r["txn_datetime"] or ""
            ts = _parse_iso(dt_str)
            if ts and acct and amt > 0:
                date_only = _is_date_only(dt_str)
                is_credit_row = (cred > 0 and deb == 0) or (ttype == "CREDIT" and deb == 0)
                is_debit_row = (deb > 0 and cred == 0) or (ttype == "DEBIT" and cred == 0)

                if is_credit_row:
                    # Credit into acct — NEVER put a credit row into outgoing_by_acct!
                    if date_only:
                        incoming_sd_by_acct[acct].append((ts.date(), cred or amt, r, cp))
                    else:
                        incoming_ts_by_acct[acct].append((ts, cred or amt, r, cp))
                elif is_debit_row:
                    # Debit out of acct -> outgoing from acct, and if counterparty present, incoming to cp
                    if date_only:
                        outgoing_sd_by_acct[acct].append((ts.date(), deb or amt, r, cp))
                        if cp:
                            incoming_sd_by_acct[cp].append((ts.date(), deb or amt, r, acct))
                    else:
                        outgoing_ts_by_acct[acct].append((ts, deb or amt, r, cp))
                        if cp:
                            incoming_ts_by_acct[cp].append((ts, deb or amt, r, acct))

        # Rapid credit -> debit sweep within window_mins (timestamped) vs same-day (date-only separated!)
        for acct, txns in by_acct.items():
            recent_ts_credits: List[Tuple[dt.datetime, Decimal, sqlite3.Row]] = []
            recent_sd_credits: List[Tuple[dt.date, Decimal, sqlite3.Row]] = []
            for r in txns:
                dt_str = r["txn_datetime"] or ""
                ts = _parse_iso(dt_str)
                if not ts:
                    continue
                date_only = _is_date_only(dt_str)
                cred = _dec(r["credit"])
                deb = _dec(r["debit"])
                if not date_only:
                    if cred >= Decimal("1000.00"):
                        recent_ts_credits.append((ts, cred, r))
                    elif deb >= Decimal("1000.00") and recent_ts_credits:
                        for c_ts, c_amt, c_row in reversed(recent_ts_credits[-5:]):
                            if deb < (c_amt * Decimal("0.50")):
                                continue
                            delta_min = (ts - c_ts).total_seconds() / 60.0
                            if 0 <= delta_min <= window_mins:
                                rapid_sweeps_ts_total += 1
                                if len(rapid_sweeps_ts) < 25:
                                    rapid_sweeps_ts.append({
                                        "account_no": acct,
                                        "credit_amount": str(c_amt), "credit_dt": c_row["txn_datetime"],
                                        "credit_source": _fmt_citation(c_row["source_file"], c_row["source_row_or_page"]),
                                        "debit_amount": str(deb), "debit_dt": r["txn_datetime"],
                                        "debit_source": _fmt_citation(r["source_file"], r["source_row_or_page"]),
                                        "delta_minutes": round(delta_min, 2),
                                        "precision": "timestamp",
                                        "counterparty": r["counterparty_account"],
                                    })
                                break
                else:
                    if cred >= Decimal("1000.00"):
                        recent_sd_credits.append((ts.date(), cred, r))
                    elif deb >= Decimal("1000.00") and recent_sd_credits:
                        for c_d, c_amt, c_row in reversed(recent_sd_credits[-5:]):
                            if deb < (c_amt * Decimal("0.50")):
                                continue
                            if ts.date() == c_d:
                                rapid_sweeps_sd_total += 1
                                if len(rapid_sweeps_sd) < 25:
                                    rapid_sweeps_sd.append({
                                        "account_no": acct,
                                        "credit_amount": str(c_amt), "credit_dt": c_row["txn_datetime"],
                                        "credit_source": _fmt_citation(c_row["source_file"], c_row["source_row_or_page"]),
                                        "debit_amount": str(deb), "debit_dt": r["txn_datetime"],
                                        "debit_source": _fmt_citation(r["source_file"], r["source_row_or_page"]),
                                        "delta_minutes": None,
                                        "precision": "same_day_no_timestamp",
                                        "time_precision_note": "Statement has dates only (no timestamps) — same-day indicator only; do NOT describe as within minutes",
                                        "counterparty": r["counterparty_account"],
                                    })
                                break

        # Pass-through mule hops (timestamped minute-window ONLY; date-only routed separately!)
        for mid_acct, inc_list in incoming_ts_by_acct.items():
            out_list = outgoing_ts_by_acct.get(mid_acct)
            if not out_list:
                continue
            for i_ts, i_amt, i_row, from_acct in inc_list:
                if i_amt < Decimal("5000.00"):
                    continue
                for o_ts, o_amt, o_row, to_acct in out_list:
                    if o_row["id"] == i_row["id"]:
                        continue
                    delta_min = (o_ts - i_ts).total_seconds() / 60.0
                    if 0 <= delta_min <= window_mins and (i_amt * Decimal("0.50")) <= o_amt <= (i_amt * Decimal("1.10")):
                        pass_through_ts_total += 1
                        if len(pass_through_ts) < 25:
                            pass_through_ts.append({
                                "from_account": from_acct or i_row["account_no"],
                                "via_account": mid_acct,
                                "to_account": to_acct or o_row["counterparty_account"],
                                "in_amount": str(i_amt), "out_amount": str(o_amt),
                                "delta_minutes": round(delta_min, 2),
                                "precision": "timestamp",
                                "in_source": _fmt_citation(i_row["source_file"], i_row["source_row_or_page"]),
                                "out_source": _fmt_citation(o_row["source_file"], o_row["source_row_or_page"]),
                            })
                        break

        # Same-day (no-timestamp) pass-through hops separated cleanly
        for mid_acct, inc_list in incoming_sd_by_acct.items():
            out_list = outgoing_sd_by_acct.get(mid_acct)
            if not out_list:
                continue
            for i_d, i_amt, i_row, from_acct in inc_list:
                if i_amt < Decimal("5000.00"):
                    continue
                for o_d, o_amt, o_row, to_acct in out_list:
                    if o_row["id"] == i_row["id"]:
                        continue
                    if o_d == i_d and (i_amt * Decimal("0.50")) <= o_amt <= (i_amt * Decimal("1.10")):
                        pass_through_sd_total += 1
                        if len(pass_through_sd) < 25:
                            pass_through_sd.append({
                                "from_account": from_acct or i_row["account_no"],
                                "via_account": mid_acct,
                                "to_account": to_acct or o_row["counterparty_account"],
                                "in_amount": str(i_amt), "out_amount": str(o_amt),
                                "delta_minutes": None,
                                "precision": "same_day_no_timestamp",
                                "in_source": _fmt_citation(i_row["source_file"], i_row["source_row_or_page"]),
                                "out_source": _fmt_citation(o_row["source_file"], o_row["source_row_or_page"]),
                            })
                        break

        # Deduplicate mobile mismatches by (account_no, kyc, sms)
        seen_mm = set()
        uniq_mm = []
        for m in mobile_mismatches:
            k = (m["account_no"], m["kyc_mobile"], m["sms_alert_mobile"])
            if k not in seen_mm:
                seen_mm.add(k)
                uniq_mm.append(m)

        top_accts = sorted(acct_totals.items(), key=lambda kv: kv[1]["debit"] + kv[1]["credit"], reverse=True)[:top_n]
        top_cps = sorted(cp_totals.items(), key=lambda kv: kv[1]["total_amount"], reverse=True)[:top_n]

        bank_summary.update({
            "total_debit": str(total_debit),
            "total_credit": str(total_credit),
            "modes": dict(sorted(mode_counts.items(), key=lambda kv: kv[1], reverse=True)),
            "top_accounts": [
                {
                    "account_no": k,
                    "bank_ifsc": v["bank_ifsc"],
                    "bank_name": _extract_bank_name(k, v["sample_file"], bank_ifsc=v["bank_ifsc"]),
                    "txns": v["count"], "debit": str(v["debit"]), "credit": str(v["credit"]),
                    "sample_file": v["sample_file"], "sample_row_or_page": v["sample_row"],
                    "citation": _fmt_citation(v["sample_file"], v["sample_row"]),
                }
                for k, v in top_accts
            ],
            "top_counterparties": [
                {
                    "counterparty": k, "bank_name": _extract_bank_name(k, v["sample_file"]),
                    "txns": v["count"], "total_amount": str(v["total_amount"]),
                    "sample_file": v["sample_file"], "sample_row_or_page": v["sample_row"],
                    "citation": _fmt_citation(v["sample_file"], v["sample_row"]),
                }
                for k, v in top_cps
            ],
            "rapid_credit_debit_sweeps": {
                "count": rapid_sweeps_ts_total,
                "total_count": rapid_sweeps_ts_total,
                "window_mins": window_mins,
                "sample_truncated": rapid_sweeps_ts_total > len(rapid_sweeps_ts),
                "samples": rapid_sweeps_ts,
                "same_day_no_timestamp_count": rapid_sweeps_sd_total,
                "same_day_no_timestamp": rapid_sweeps_sd,
            },
            "pass_through_hops": {
                "count": pass_through_ts_total,
                "total_count": pass_through_ts_total,
                "window_mins": window_mins,
                "sample_truncated": pass_through_ts_total > len(pass_through_ts),
                "samples": pass_through_ts,
                "same_day_no_timestamp_count": pass_through_sd_total,
                "same_day_no_timestamp": pass_through_sd,
            },
            "round_amount_transfers": {
                "count": round_transfers_total,
                "total_count": round_transfers_total,
                "sample_truncated": round_transfers_total > len(round_transfers),
                "samples": round_transfers,
            },
            "kyc_vs_sms_mobile_mismatches": uniq_mm[:25],
        })

    # 6. Additional Evidence Summaries (when non-empty)
    additional_evidence: Dict[str, Any] = {}
    if has_ncrp and counts.get("ncrp_trail", 0) > 0:
        ncrp_agg = con.execute(
            """SELECT COUNT(*) AS rows, COUNT(DISTINCT ack_no) AS distinct_acks,
                      SUM(COALESCE(disputed_amount, 0)) AS total_disputed,
                      SUM(COALESCE(hold_amount, 0)) AS total_hold
               FROM ncrp_trail"""
        ).fetchone()
        ncrp_layers = [
            dict(r) for r in con.execute(
                "SELECT layer, COUNT(*) AS hops, SUM(COALESCE(txn_amount,0)) AS amount, SUM(COALESCE(hold_amount,0)) AS held FROM ncrp_trail GROUP BY layer ORDER BY layer"
            ).fetchall()
        ]
        additional_evidence["ncrp_trail"] = {
            "total_rows": ncrp_agg["rows"],
            "distinct_acknowledgements": ncrp_agg["distinct_acks"],
            "total_disputed_amount": round(ncrp_agg["total_disputed"] or 0.0, 2),
            "total_hold_amount": round(ncrp_agg["total_hold"] or 0.0, 2),
            "layers": ncrp_layers,
        }
    if has_chats and counts.get("chat_messages", 0) > 0:
        chat_agg = con.execute(
            "SELECT COUNT(*) AS msgs, COUNT(DISTINCT sender) AS senders, MIN(msg_datetime) AS first_msg, MAX(msg_datetime) AS last_msg FROM chat_messages"
        ).fetchone()
        top_senders = [
            dict(r) for r in con.execute(
                "SELECT platform, sender, COUNT(*) AS messages FROM chat_messages WHERE sender IS NOT NULL GROUP BY platform, sender ORDER BY messages DESC LIMIT 10"
            ).fetchall()
        ]
        additional_evidence["chat_messages"] = {
            "total_messages": chat_agg["msgs"],
            "distinct_senders": chat_agg["senders"],
            "date_range": {"first": chat_agg["first_msg"], "last": chat_agg["last_msg"]},
            "top_senders": top_senders,
        }
    if has_emails and counts.get("email_records", 0) > 0:
        emails = [
            {
                "source_file": r["source_file"], "date": r["msg_date"],
                "from": r["from_addr"], "to": r["to_addr"], "return_path": r["return_path"],
                "subject": r["subject"], "spf": r["spf_status"], "dkim": r["dkim_status"], "dmarc": r["dmarc_status"],
                "received_ips": json.loads(r["received_ips_json"] or "[]"),
                "urls_count": len(json.loads(r["urls_json"] or "[]")),
            }
            for r in con.execute("SELECT * FROM email_records LIMIT 25").fetchall()
        ]
        additional_evidence["email_records"] = {"total_emails": counts["email_records"], "samples": emails}
    if has_media and counts.get("evidence_media", 0) > 0:
        media_rows = [
            dict(r) for r in con.execute(
                "SELECT source_file, media_type, width, height, camera_make, camera_model, capture_datetime, gps_lat, gps_lon FROM evidence_media LIMIT 25"
            ).fetchall()
        ]
        additional_evidence["evidence_media"] = {"total_media": counts["evidence_media"], "samples": media_rows}
    if has_docs and counts.get("evidence_documents", 0) > 0:
        doc_rows = [
            dict(r) for r in con.execute(
                "SELECT source_file, doc_type, section_or_page, tables_count, length(text_content) AS text_chars FROM evidence_documents LIMIT 25"
            ).fetchall()
        ]
        additional_evidence["evidence_documents"] = {"total_sections": counts["evidence_documents"], "samples": doc_rows}
    ocr_review_pages = 0
    if has_ocr_pages and counts.get("ocr_pages", 0) > 0:
        ocr_stats = con.execute(
            "SELECT SUM(CASE WHEN needs_review THEN 1 ELSE 0 END) AS rev_cnt, "
            "AVG(confidence_score) AS avg_conf FROM ocr_pages"
        ).fetchone()
        ocr_review_pages = int((ocr_stats[0] if ocr_stats else 0) or 0)
        mean_conf_raw = (ocr_stats[1] if ocr_stats else None)
        ocr_rows = [
            dict(r) for r in con.execute(
                "SELECT source_file, page_number, extract_label, ocr_engine, languages, confidence_score, needs_review, length(COALESCE(extracted_text,'')) AS text_chars "
                "FROM ocr_pages ORDER BY source_file, page_number LIMIT 50"
            ).fetchall()
        ]
        additional_evidence["ocr_pages"] = {
            "total_pages": counts["ocr_pages"],
            "needs_review_count": ocr_review_pages,
            "mean_confidence": round(float(mean_conf_raw), 2) if mean_conf_raw is not None else None,
            "pages": ocr_rows,
        }

    # 7. Cross-Record Time-Window Correlation: CDR <-> Bank (FR-8.3)
    cross_corr, cross_corr_stats = _correlate_cdr_and_bank(
        con, window_mins=window_mins, limit=50, max_per_txn=3, return_stats=True
    )

    # 8. Deterministic Gaps & Investigative Leads (FR-9.2 & FR-9.3, Indicator-Only)
    gaps_and_leads: List[str] = []
    if counts["rejected_rows"] > 0:
        gaps_and_leads.append(f"{counts['rejected_rows']} row(s) rejected during parsing; review rejected_rows table before relying on totals.")
    if ocr_review_pages > 0:
        gaps_and_leads.append(f"{ocr_review_pages} OCR page(s) flagged for IO review (low OCR confidence, math-repaired ledger rows, date anomalies, or printed-summary conflicts; needs_review=true); verify processed extract (OCR) against original scanned file before citing (FR-6.4, FR-6.5).")
    if missing_caf_numbers:
        gaps_and_leads.append(f"CAF missing for {len(missing_caf_numbers)} top active CDR number(s) (e.g., {', '.join(missing_caf_numbers[:5])}); requisition subscriber CAF from TSP.")
    if cdr_summary.get("shared_imei_multi_sim"):
        gaps_and_leads.append(f"{len(cdr_summary['shared_imei_multi_sim'])} IMEI(s) observed across multiple SIM numbers; verify handset linkage and CAF activation IMEI.")
    if ipdr_summary.get("shared_ip_indicators") and ipdr_summary.get("cgnat_source_port_coverage", {}).get("rows_with_port", 0) == 0:
        gaps_and_leads.append("Shared IP detected without CGNAT source/public port; obtain ISP NAT syslog with port numbers before attributing IP to a single subscriber.")
    if rapid_sweeps_ts_total > 0 or rapid_sweeps_sd_total > 0:
        parts = []
        if rapid_sweeps_ts_total:
            parts.append(f"{rapid_sweeps_ts_total} timestamped sweep(s) within {window_mins} min")
        if rapid_sweeps_sd_total:
            parts.append(f"{rapid_sweeps_sd_total} same-day sweep(s) (statement has dates only, no exact time)")
        gaps_and_leads.append(f"{' and '.join(parts)}; examine beneficiary accounts and bank KYC/alert mobile details.")
    if pass_through_ts_total > 0:
        gaps_and_leads.append(f"{pass_through_ts_total} timestamped pass-through account hop indicator(s) (A->B->C within {window_mins} min); trace downstream receiving accounts.")
    if bank_summary.get("kyc_vs_sms_mobile_mismatches"):
        gaps_and_leads.append(f"{len(bank_summary['kyc_vs_sms_mobile_mismatches'])} account(s) show different KYC and SMS-alert mobile numbers; verify account control and mule-account indicators.")
    if cross_corr:
        linked_cnt = cross_corr_stats.get("total_linked", sum(1 for x in cross_corr if x.get("subscriber_linked")))
        total_corr_cnt = cross_corr_stats.get("total_matches", len(cross_corr))
        trunc_note = f" (showing balanced top {len(cross_corr)}; use correlate --limit to inspect more)" if cross_corr_stats.get("truncated") else ""
        gaps_and_leads.append(f"{total_corr_cnt} telecom call(s) occurred within +/-{window_mins} min of bank transactions ({linked_cnt} subscriber-linked){trunc_note}; inspect matched rows for coordination indicators.")
    unknown_bank_files = sorted({
        a["sample_file"] for a in bank_summary.get("top_accounts", [])
        if str(a.get("bank_name", "")).startswith("UNKNOWN") and a.get("sample_file")
    })
    if unknown_bank_files:
        gaps_and_leads.append(
            f"Bank name is UNKNOWN for accounts in {', '.join(unknown_bank_files)}; do NOT group these accounts under banks named in other files — verify issuing bank/branch via account master, IFSC, or NPCI."
        )

    con.close()
    result: Dict[str, Any] = {
        "backend": "postgresql" if case_id is not None else "sqlite",
        "case_id": case_id,
        "db_path": str(db_path.resolve()) if db_path is not None else f"postgresql://cyberarc/case/{case_id}",
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "note": "Indicator-only analytical summary derived strictly from ingested files (FR-8.6). Every finding requires IO corroboration.",
        "counts": counts,
        "source_files": files,
        "cdr_analysis": cdr_summary,
        "ipdr_analysis": ipdr_summary,
        "caf_analysis": caf_summary,
        "bank_analysis": bank_summary,
        "cdr_bank_time_correlations": cross_corr,
        "cdr_bank_correlation_stats": cross_corr_stats,
        "gaps_and_next_leads": gaps_and_leads,
    }
    if additional_evidence:
        result["additional_evidence"] = additional_evidence
    return result


def _balance_per_txn(matches: List[Dict[str, Any]], max_per_txn: int) -> List[Dict[str, Any]]:
    """
    Order correlation matches round-robin across distinct bank transactions so close-delta calls
    on one busy transaction cannot crowd out mid-window coordination calls on other transactions.
    """
    grouped: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = defaultdict(list)
    for m in matches:
        tkey = (m.get("bank_source"), m.get("bank_account"), m.get("bank_dt"), m.get("bank_amount"))
        grouped[tkey].append(m)
    ranked: List[Tuple[int, float, float, Dict[str, Any]]] = []
    for t_items in grouped.values():
        t_items.sort(key=lambda x: (abs(x["delta_minutes"] if x["delta_minutes"] is not None else 9999.0), -float(x["bank_amount"] or 0)))
        cap_items = t_items[:max_per_txn] if max_per_txn > 0 else t_items
        for rank_idx, item in enumerate(cap_items):
            ranked.append((
                rank_idx,
                abs(item["delta_minutes"] if item["delta_minutes"] is not None else 9999.0),
                -float(item["bank_amount"] or 0),
                item,
            ))
    ranked.sort(key=lambda tup: (tup[0], tup[1], tup[2]))
    return [tup[3] for tup in ranked]


def _correlate_cdr_and_bank_pg(
    con: Any,
    window_mins: int = 30,
    limit: int = 100,
    max_per_txn: int = 5,
    return_stats: bool = False,
) -> Any:
    """
    PostgreSQL 18 single-query indexed time-window correlation using multicolumn B-tree
    index idx_cdr_case_dt(case_id, call_datetime) and window-function balancing (FR-8.3, Sec 16).
    Eliminates N+1 per-transaction queries while preserving identical ranking & output schema.
    """
    empty_stats = {
        "window_mins": window_mins,
        "total_linked": 0,
        "total_unlinked": 0,
        "total_matches": 0,
        "returned": 0,
        "max_per_txn": max_per_txn,
        "truncated": False,
    }
    case_id = int(con.case_id)
    sql = """
        WITH caf AS MATERIALIZED (
            SELECT DISTINCT mobile_norm
            FROM public.caf_records
            WHERE case_id = %s AND mobile_norm IS NOT NULL AND mobile_norm <> ''
        ),
        bank_valid AS MATERIALIZED (
            SELECT
                b.id AS bank_id,
                COALESCE(b.amount, b.debit, b.credit) AS amt,
                b.kyc_mobile_norm,
                b.sms_alert_mobile_norm,
                to_char(
                    replace(substring(trim(b.txn_datetime), 1, 19), 'T', ' ')::timestamp
                    - make_interval(mins => %s),
                    'YYYY-MM-DD HH24:MI:SS'
                ) AS lo_dt,
                to_char(
                    replace(substring(trim(b.txn_datetime), 1, 19), 'T', ' ')::timestamp
                    + make_interval(mins => %s),
                    'YYYY-MM-DD HH24:MI:SS'
                ) AS hi_dt,
                replace(substring(trim(b.txn_datetime), 1, 19), 'T', ' ')::timestamp AS bank_ts
            FROM public.bank_transactions b
            WHERE b.case_id = %s
              AND b.txn_datetime IS NOT NULL
              AND length(trim(b.txn_datetime)) >= 16
              AND trim(b.txn_datetime) ~ '^\\d{4}-\\d{2}-\\d{2}[ T]\\d{2}:\\d{2}'
              AND trim(b.txn_datetime) NOT LIKE '%% 00:00:00'
              AND trim(b.txn_datetime) NOT LIKE '%%T00:00:00'
        ),
        narrow AS MATERIALIZED (
            SELECT
                b.bank_id,
                c.id AS cdr_id,
                b.amt AS bank_amount,
                ROUND(
                    EXTRACT(
                        EPOCH FROM (
                            replace(substring(c.call_datetime, 1, 19), 'T', ' ')::timestamp
                            - b.bank_ts
                        )
                    ) / 60.0,
                    2
                )::float8 AS delta_minutes,
                CASE
                    WHEN (c.calling_norm IS NOT NULL AND c.calling_norm IN (b.kyc_mobile_norm, b.sms_alert_mobile_norm))
                      OR (c.called_norm  IS NOT NULL AND c.called_norm  IN (b.kyc_mobile_norm, b.sms_alert_mobile_norm))
                    THEN 1
                    WHEN c1.mobile_norm IS NOT NULL OR c2.mobile_norm IS NOT NULL
                    THEN 2
                    ELSE 0
                END AS link_code
            FROM bank_valid b
            JOIN public.cdr_records c
              ON c.case_id = %s
             AND c.call_datetime BETWEEN b.lo_dt AND b.hi_dt
            LEFT JOIN caf c1 ON c1.mobile_norm = c.calling_norm
            LEFT JOIN caf c2 ON c2.mobile_norm = c.called_norm
            WHERE length(c.call_datetime) >= 16
              AND c.call_datetime ~ '^\\d{4}-\\d{2}-\\d{2}[ T]\\d{2}:\\d{2}'
              AND c.call_datetime NOT LIKE '%% 00:00:00'
              AND c.call_datetime NOT LIKE '%%T00:00:00'
        ),
        counts AS (
            SELECT
                COUNT(*) FILTER (WHERE link_code > 0) AS total_linked,
                COUNT(*) FILTER (WHERE link_code = 0) AS total_unlinked
            FROM narrow
        ),
        ranked AS (
            SELECT
                n.bank_id,
                n.cdr_id,
                n.bank_amount,
                n.delta_minutes,
                n.link_code,
                (n.link_code > 0) AS subscriber_linked,
                ROW_NUMBER() OVER (
                    PARTITION BY (n.link_code > 0), n.bank_id
                    ORDER BY ABS(n.delta_minutes) ASC, COALESCE(n.bank_amount, 0) DESC
                ) AS rn
            FROM narrow n
        ),
        selected AS (
            SELECT *
            FROM ranked
            WHERE (%s <= 0 OR rn <= %s)
            ORDER BY subscriber_linked DESC, rn ASC, ABS(delta_minutes) ASC, COALESCE(bank_amount, 0) DESC
            LIMIT %s
        )
        SELECT
            s.subscriber_linked,
            CASE s.link_code
                WHEN 1 THEN 'bank_kyc_or_sms_mobile'
                WHEN 2 THEN 'caf_subscriber_mobile'
                ELSE NULL
            END AS link_basis,
            b.account_no,
            b.bank_ifsc,
            b.source_file AS bank_source_file,
            b.source_row_or_page AS bank_row,
            b.counterparty_account,
            s.bank_amount,
            b.txn_datetime AS bank_dt,
            c.calling_norm,
            c.called_norm,
            c.call_datetime,
            c.duration_sec,
            c.source_file AS call_source_file,
            c.source_row AS call_row,
            s.delta_minutes,
            cnt.total_linked,
            cnt.total_unlinked
        FROM selected s
        JOIN public.bank_transactions b ON b.id = s.bank_id
        JOIN public.cdr_records c ON c.id = s.cdr_id
        CROSS JOIN counts cnt
        ORDER BY s.subscriber_linked DESC, s.rn ASC, ABS(s.delta_minutes) ASC, COALESCE(s.bank_amount, 0) DESC
    """
    pg_limit = limit if limit > 0 else None
    with con._con.cursor() as cur:
        cur.execute("SET LOCAL work_mem = '64MB'")
        cur.execute(sql, (case_id, window_mins, window_mins, case_id, case_id, max_per_txn, max_per_txn, pg_limit))
        rows = cur.fetchall()

    if not rows:
        return ([], empty_stats) if return_stats else []

    total_linked = int(rows[0]["total_linked"] or 0)
    total_unlinked = int(rows[0]["total_unlinked"] or 0)
    out: List[Dict[str, Any]] = []
    for r in rows:
        amt = float(r["bank_amount"]) if r["bank_amount"] is not None else None
        out.append({
            "subscriber_linked": bool(r["subscriber_linked"]),
            "link_basis": r["link_basis"],
            "bank_account": r["account_no"],
            "bank_name": _extract_bank_name(r["account_no"], r["bank_source_file"], bank_ifsc=r["bank_ifsc"]),
            "counterparty": r["counterparty_account"],
            "bank_amount": amt,
            "bank_dt": r["bank_dt"],
            "bank_source": _fmt_citation(r["bank_source_file"], r["bank_row"]),
            "calling": r["calling_norm"],
            "called": r["called_norm"],
            "call_dt": r["call_datetime"],
            "duration_sec": r["duration_sec"],
            "call_source": _fmt_citation(r["call_source_file"], r["call_row"]),
            "delta_minutes": float(r["delta_minutes"]) if r["delta_minutes"] is not None else None,
        })
    stats = {
        "window_mins": window_mins,
        "total_linked": total_linked,
        "total_unlinked": total_unlinked,
        "total_matches": total_linked + total_unlinked,
        "returned": len(out),
        "max_per_txn": max_per_txn,
        "truncated": len(out) < (total_linked + total_unlinked),
    }
    return (out, stats) if return_stats else out


def _correlate_cdr_and_bank(
    con: sqlite3.Connection,
    window_mins: int = 30,
    limit: int = 100,
    max_per_txn: int = 5,
    return_stats: bool = False,
) -> Any:
    """
    Find CDR calls occurring within +/- window_mins of timestamped bank transactions (FR-8.3).
    Scans ALL timestamped bank transactions, excludes date-only rows, ranks subscriber-linked
    correlations ahead of unlinked noise, and balances results per transaction so mid-window
    coordination calls (e.g. 5-25 min) are not crowded out by close-delta routine calls.
    """
    if getattr(con, "backend", "sqlite") == "postgresql":
        return _correlate_cdr_and_bank_pg(
            con,
            window_mins=window_mins,
            limit=limit,
            max_per_txn=max_per_txn,
            return_stats=return_stats,
        )
    empty_stats = {
        "window_mins": window_mins,
        "total_linked": 0,
        "total_unlinked": 0,
        "total_matches": 0,
        "returned": 0,
        "max_per_txn": max_per_txn,
        "truncated": False,
    }
    if con.execute("SELECT COUNT(*) FROM cdr_records WHERE length(call_datetime) >= 16").fetchone()[0] == 0:
        return ([], empty_stats) if return_stats else []
    if con.execute("SELECT COUNT(*) FROM bank_transactions WHERE length(txn_datetime) >= 16").fetchone()[0] == 0:
        return ([], empty_stats) if return_stats else []

    caf_mobiles = {
        r[0] for r in con.execute("SELECT DISTINCT mobile_norm FROM caf_records WHERE mobile_norm IS NOT NULL").fetchall()
    }

    txns = con.execute(
        """SELECT source_file, source_row_or_page, account_no, bank_ifsc, counterparty_account, txn_datetime,
                  COALESCE(amount, debit, credit) AS amt, txn_type, mode,
                  kyc_mobile_norm, sms_alert_mobile_norm
           FROM bank_transactions
           WHERE length(txn_datetime) >= 16
           ORDER BY CAST(COALESCE(amount, debit, credit, 0) AS REAL) DESC"""
    ).fetchall()

    linked_matches: List[Dict[str, Any]] = []
    unlinked_matches: List[Dict[str, Any]] = []
    delta = dt.timedelta(minutes=window_mins)

    for t in txns:
        dt_str = t["txn_datetime"] or ""
        if _is_date_only(dt_str):
            continue
        ts = _parse_iso(dt_str)
        if not ts:
            continue
        lo = (ts - delta).strftime("%Y-%m-%d %H:%M:%S")
        hi = (ts + delta).strftime("%Y-%m-%d %H:%M:%S")
        calls = con.execute(
            """SELECT source_file, source_row, calling_norm, called_norm, call_datetime, duration_sec, call_type
               FROM cdr_records
               WHERE call_datetime BETWEEN ? AND ?""",
            (lo, hi),
        ).fetchall()

        acct_mobiles = {m for m in (t["kyc_mobile_norm"], t["sms_alert_mobile_norm"]) if m}
        for c in calls:
            if _is_date_only(c["call_datetime"]):
                continue
            c_ts = _parse_iso(c["call_datetime"])
            d_min = round((c_ts - ts).total_seconds() / 60.0, 2) if c_ts else None
            c_nums = {n for n in (c["calling_norm"], c["called_norm"]) if n}

            link_basis = None
            if c_nums & acct_mobiles:
                link_basis = "bank_kyc_or_sms_mobile"
            elif c_nums & caf_mobiles:
                link_basis = "caf_subscriber_mobile"
            subscriber_linked = link_basis is not None

            corr_item: Dict[str, Any] = {
                "subscriber_linked": subscriber_linked,
                "link_basis": link_basis,
                "bank_account": t["account_no"],
                "bank_name": _extract_bank_name(t["account_no"], t["source_file"], bank_ifsc=t["bank_ifsc"]),
                "counterparty": t["counterparty_account"],
                "bank_amount": t["amt"],
                "bank_dt": t["txn_datetime"],
                "bank_source": _fmt_citation(t["source_file"], t["source_row_or_page"]),
                "calling": c["calling_norm"],
                "called": c["called_norm"],
                "call_dt": c["call_datetime"],
                "duration_sec": c["duration_sec"],
                "call_source": _fmt_citation(c["source_file"], c["source_row"]),
                "delta_minutes": d_min,
            }
            if subscriber_linked:
                linked_matches.append(corr_item)
            else:
                unlinked_matches.append(corr_item)

    total_linked = len(linked_matches)
    total_unlinked = len(unlinked_matches)
    balanced_linked = _balance_per_txn(linked_matches, max_per_txn=max_per_txn)
    balanced_unlinked = _balance_per_txn(unlinked_matches, max_per_txn=max_per_txn)
    combined = balanced_linked + balanced_unlinked
    out = combined[:limit] if limit > 0 else combined
    stats = {
        "window_mins": window_mins,
        "total_linked": total_linked,
        "total_unlinked": total_unlinked,
        "total_matches": total_linked + total_unlinked,
        "returned": len(out),
        "max_per_txn": max_per_txn,
        "truncated": len(out) < (total_linked + total_unlinked),
    }
    return (out, stats) if return_stats else out


def _search_evidence_documents(con: Any, query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Full-text search across evidence_documents (PostgreSQL GIN tsvector or SQLite FTS5)."""
    if not _table_exists(con, "evidence_documents"):
        return []
    q_clean = (query or "").strip()
    if not q_clean:
        return []
    if getattr(con, "backend", "sqlite") == "postgresql":
        rows = con.search_evidence_documents(q_clean, limit=limit)
        hits_pg: List[Dict[str, Any]] = []
        for r in rows:
            txt = r.get("text_content") or ""
            pos = txt.lower().find(q_clean.lower())
            if pos >= 0:
                lo = max(0, pos - 90)
                hi = min(len(txt), pos + len(q_clean) + 120)
                snip = ("... " if lo > 0 else "") + txt[lo:hi].replace("\n", " ") + (" ..." if hi < len(txt) else "")
            else:
                snip = txt[:200].replace("\n", " ")
            hits_pg.append({
                "source_file": r.get("source_file"),
                "doc_type": r.get("doc_type"),
                "section_or_page": r.get("section_or_page"),
                "snippet": snip,
                "citation": _fmt_citation(r.get("source_file"), r.get("section_or_page")),
            })
        return hits_pg
    has_fts = _table_exists(con, "evidence_documents_fts")
    hits: List[Dict[str, Any]] = []
    if has_fts:
        # Quote phrase safely per SQLite FTS5 syntax so hyphens/punctuation (e.g. TN-38-CQ-4419) work cleanly
        fts_phrase = '"' + q_clean.replace('"', '""') + '"'
        try:
            rows = con.execute(
                """SELECT d.source_file, d.doc_type, d.section_or_page,
                          snippet(evidence_documents_fts, 3, '[', ']', ' ... ', 24) AS snippet,
                          bm25(evidence_documents_fts) AS rank_score
                   FROM evidence_documents_fts
                   JOIN evidence_documents d ON d.id = evidence_documents_fts.rowid
                   WHERE evidence_documents_fts MATCH ?
                   ORDER BY rank_score
                   LIMIT ?""",
                (fts_phrase, limit),
            ).fetchall()
            for r in rows:
                d = dict(r)
                d["citation"] = _fmt_citation(d.get("source_file"), d.get("section_or_page"))
                hits.append(d)
        except sqlite3.OperationalError:
            hits = []
    if not hits:
        like_pat = f"%{q_clean.lower()}%"
        rows = con.execute(
            """SELECT source_file, doc_type, section_or_page, text_content
               FROM evidence_documents
               WHERE LOWER(COALESCE(text_content,'')) LIKE ? OR LOWER(COALESCE(source_file,'')) LIKE ?
               LIMIT ?""",
            (like_pat, like_pat, limit),
        ).fetchall()
        for r in rows:
            txt = r["text_content"] or ""
            pos = txt.lower().find(q_clean.lower())
            if pos >= 0:
                lo = max(0, pos - 90)
                hi = min(len(txt), pos + len(q_clean) + 120)
                snip = ("... " if lo > 0 else "") + txt[lo:hi].replace("\n", " ") + (" ..." if hi < len(txt) else "")
            else:
                snip = txt[:200].replace("\n", " ")
            hits.append({
                "source_file": r["source_file"],
                "doc_type": r["doc_type"],
                "section_or_page": r["section_or_page"],
                "snippet": snip,
                "citation": _fmt_citation(r["source_file"], r["section_or_page"]),
            })
    return hits


# ---------------------------------------------------------------------------
# FR-8.1 Single-Entity 360-Degree Profile
# ---------------------------------------------------------------------------
def build_entity_profile(
    db_path: Optional[Path] = None,
    query: str = "",
    limit: int = 25,
    night_start: int = 0,
    night_end: int = 4,
    *,
    case_id: Optional[int] = None,
    pg_dsn: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    q_norm = _norm_query(query)
    q_tac14 = _query_imei_tac14(q_norm)
    con = _open_db(db_path, case_id=case_id, pg_dsn=pg_dsn)

    has_cdr_tac14 = _col_exists(con, "cdr_records", "imei_tac14")
    has_ipdr_tac14 = _col_exists(con, "ipdr_records", "imei_tac14")
    has_caf_tac14 = _col_exists(con, "caf_records", "imei_tac14")
    has_cdr_cgi = _col_exists(con, "cdr_records", "cell_cgi")
    has_towers = _table_exists(con, "cell_towers")
    has_ncrp = _table_exists(con, "ncrp_trail")

    has_caf_extra = _col_exists(con, "caf_records", "extra_json")
    q_like = f"%{query.strip().lower()}%"
    q_norm_like = f"%{q_norm.lower()}%" if q_norm else q_like
    q_tac14_like = f"%{q_tac14.lower()}%" if q_tac14 else q_norm_like

    if has_caf_tac14 and q_tac14:
        caf_extra_sel = ", extra_json" if has_caf_extra else ""
        caf_extra_where = " OR LOWER(COALESCE(CAST(extra_json AS TEXT),'')) LIKE ? OR LOWER(COALESCE(CAST(extra_json AS TEXT),'')) LIKE ?" if has_caf_extra else ""
        caf_params: Tuple[Any, ...] = (q_norm, q_norm, q_tac14, q_like) + ((q_norm_like, q_tac14_like) if has_caf_extra else ())
        caf = [dict(r) for r in con.execute(
            f"SELECT source_file, source_row_or_page, mobile_norm, subscriber_name, father_spouse_name, dob, address, id_type, id_number, sim_iccid, imei_at_activation, imei_tac14, activation_date, operator, circle{caf_extra_sel} FROM caf_records WHERE mobile_norm=? OR imei_at_activation=? OR imei_tac14=? OR LOWER(subscriber_name) LIKE ?{caf_extra_where}",
            caf_params,
        ).fetchall()]
    else:
        caf_extra_sel = ", extra_json" if has_caf_extra else ""
        caf_extra_where = " OR LOWER(COALESCE(CAST(extra_json AS TEXT),'')) LIKE ? OR LOWER(COALESCE(CAST(extra_json AS TEXT),'')) LIKE ?" if has_caf_extra else ""
        caf_params = (q_norm, q_norm, q_like) + ((q_like, q_norm_like) if has_caf_extra else ())
        caf = [dict(r) for r in con.execute(
            f"SELECT source_file, source_row_or_page, mobile_norm, subscriber_name, father_spouse_name, dob, address, id_type, id_number, sim_iccid, imei_at_activation, activation_date, operator, circle{caf_extra_sel} FROM caf_records WHERE mobile_norm=? OR imei_at_activation=? OR LOWER(subscriber_name) LIKE ?{caf_extra_where}",
            caf_params,
        ).fetchall()]
    for item in caf:
        raw_ex = item.pop("extra_json", None)
        if raw_ex:
            try:
                item["extra_fields"] = json.loads(raw_ex)
            except Exception:
                item["extra_fields"] = raw_ex

    if has_cdr_tac14 and q_tac14:
        cdr_where = "calling_norm=? OR called_norm=? OR imei=? OR imei_tac14=? OR call_forwarding_no=?"
        cdr_params: Tuple[Any, ...] = (q_norm, q_norm, q_norm, q_tac14, q_norm)
    else:
        cdr_where = "calling_norm=? OR called_norm=? OR imei=? OR call_forwarding_no=?"
        cdr_params = (q_norm, q_norm, q_norm, q_norm)

    cdr_cnt = con.execute(f"SELECT COUNT(*) FROM cdr_records WHERE {cdr_where}", cdr_params).fetchone()[0]

    cdr_top_contacts = [
        _unpack_paired_row(dict(r)) for r in con.execute(
            f"""SELECT CASE WHEN calling_norm=? THEN called_norm ELSE calling_norm END AS counterparty,
                       COUNT(*) AS calls, SUM(COALESCE(duration_sec,0)) AS total_duration_sec,
                       MIN(call_datetime) AS first_call, MAX(call_datetime) AS last_call,
                       {_paired_ref_sql("source_file", "source_row")} AS paired_ref
                FROM cdr_records
                WHERE calling_norm=? OR called_norm=?
                GROUP BY counterparty
                ORDER BY calls DESC, total_duration_sec DESC
                LIMIT ?""",
            (q_norm, q_norm, q_norm, limit),
        ).fetchall()
    ]

    cdr_imeis = [r[0] for r in con.execute(
        """SELECT DISTINCT imei FROM cdr_records
           WHERE imei IS NOT NULL AND imei != ''
             AND (CASE
                    WHEN UPPER(COALESCE(call_type,'')) LIKE 'IN%'
                      OR UPPER(COALESCE(call_type,'')) LIKE 'MT%'
                      OR UPPER(COALESCE(call_type,'')) LIKE '%INCOMING%'
                    THEN COALESCE(called_norm, calling_norm)
                    ELSE COALESCE(calling_norm, called_norm)
                  END) = ?""",
        (q_norm,),
    ).fetchall()]

    if has_towers and has_cdr_cgi:
        cdr_towers = [dict(r) for r in con.execute(
            f"""SELECT r.cell_id, r.cell_cgi, r.tower_location, t.lat, t.lon, t.address AS tower_master_address, COUNT(*) AS hits
                FROM cdr_records r
                LEFT JOIN cell_towers t ON r.cell_cgi = t.cell_cgi
                WHERE ({cdr_where.replace('calling_norm', 'r.calling_norm').replace('called_norm', 'r.called_norm').replace('imei', 'r.imei').replace('call_forwarding_no', 'r.call_forwarding_no')})
                  AND (r.cell_id IS NOT NULL OR r.tower_location IS NOT NULL)
                GROUP BY r.cell_id, r.cell_cgi, r.tower_location, t.lat, t.lon, t.address
                ORDER BY hits DESC LIMIT 10""",
            cdr_params,
        ).fetchall()]
    else:
        cdr_towers = [dict(r) for r in con.execute(
            f"""SELECT cell_id, tower_location, COUNT(*) AS hits
                FROM cdr_records
                WHERE ({cdr_where}) AND (cell_id IS NOT NULL OR tower_location IS NOT NULL)
                GROUP BY cell_id, tower_location ORDER BY hits DESC LIMIT 10""",
            cdr_params,
        ).fetchall()]

    # FR-8.2: Daily First/Last Call + Custom Night Window for queried entity
    daily_fl = _daily_first_last_for_number(con, q_norm, limit_days=60) if cdr_cnt > 0 else []
    night_hours = _night_hours_list(night_start, night_end)
    night_ph = ",".join("?" for _ in night_hours)
    ent_night_cnt = con.execute(
        f"SELECT COUNT(*) FROM cdr_records WHERE ({cdr_where}) AND length(call_datetime) >= 13 AND substr(call_datetime,12,2) IN ({night_ph})",
        cdr_params + tuple(night_hours),
    ).fetchone()[0]

    if has_ipdr_tac14 and q_tac14:
        ipdr = [dict(r) for r in con.execute(
            """SELECT source_file, source_row, msisdn_norm, user_id, source_ip, source_port, public_ip, public_port, dest_ip, session_start, session_end, domain
               FROM ipdr_records
               WHERE msisdn_norm=? OR source_ip=? OR public_ip=? OR dest_ip=? OR imei=? OR imei_tac14=?
               ORDER BY session_start LIMIT ?""",
            (q_norm, q_norm, q_norm, q_norm, q_norm, q_tac14, limit),
        ).fetchall()]
    else:
        ipdr = [dict(r) for r in con.execute(
            """SELECT source_file, source_row, msisdn_norm, user_id, source_ip, source_port, public_ip, public_port, dest_ip, session_start, session_end, domain
               FROM ipdr_records
               WHERE msisdn_norm=? OR source_ip=? OR public_ip=? OR dest_ip=? OR imei=?
               ORDER BY session_start LIMIT ?""",
            (q_norm, q_norm, q_norm, q_norm, q_norm, limit),
        ).fetchall()]

    bank = [dict(r) for r in con.execute(
        """SELECT source_file, source_row_or_page, account_no, bank_ifsc, counterparty_account, txn_datetime, debit, credit, amount, txn_type, balance, mode, utr_ref, narration
           FROM bank_transactions
           WHERE account_no=? OR counterparty_account=? OR kyc_mobile_norm=? OR sms_alert_mobile_norm=?
           ORDER BY txn_datetime LIMIT ?""",
        (q_norm, q_norm, q_norm, q_norm, limit),
    ).fetchall()]

    ncrp_hits: List[Dict[str, Any]] = []
    if has_ncrp:
        ncrp_hits = [dict(r) for r in con.execute(
            """SELECT source_file, source_row, ack_no, layer, txn_datetime, remitter_bank, remitter_account,
                      beneficiary_bank, beneficiary_account, txn_id, txn_amount, disputed_amount, hold_amount, action_taken, ifsc
               FROM ncrp_trail
               WHERE ack_no=? OR remitter_account=? OR beneficiary_account=? OR txn_id=?
               LIMIT ?""",
            (q_norm, q_norm, q_norm, q_norm, limit),
        ).fetchall()]

    for item in cdr_top_contacts:
        item["citation"] = _fmt_citation(item.get("sample_file"), item.get("sample_row"))
    for item in caf:
        item["citation"] = _fmt_citation(item.get("source_file"), item.get("source_row_or_page"))
    for item in ipdr:
        item["citation"] = _fmt_citation(item.get("source_file"), item.get("source_row"))
    for item in bank:
        item["citation"] = _fmt_citation(item.get("source_file"), item.get("source_row_or_page"))
        item["bank_name"] = _extract_bank_name(item.get("account_no"), item.get("source_file"), bank_ifsc=item.get("bank_ifsc"))

    doc_hits = _search_evidence_documents(con, query, limit=min(limit, 20))
    if not doc_hits and q_norm and q_norm != query.strip():
        doc_hits = _search_evidence_documents(con, q_norm, limit=min(limit, 20))

    con.close()
    res: Dict[str, Any] = {
        "query": query,
        "normalized_query": q_norm,
        "found_any_record": bool(caf or cdr_cnt or ipdr or bank or ncrp_hits or doc_hits),
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "caf_matches": caf,
        "cdr_total_events": cdr_cnt,
        "cdr_night_window": {"window_hours": f"{night_start:02d}:00-{night_end:02d}:59", "count": ent_night_cnt},
        "cdr_associated_imeis": cdr_imeis,
        "cdr_top_contacts": cdr_top_contacts,
        "cdr_top_towers": cdr_towers,
        "daily_first_last_calls": daily_fl,
        "ipdr_matches": ipdr,
        "bank_matches": bank,
    }
    if ncrp_hits:
        res["ncrp_matches"] = ncrp_hits
    if doc_hits:
        res["document_matches"] = doc_hits
    return res


def _add_db_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--db", default=None, help="Legacy SQLite DB path (omit to use PostgreSQL via --case-id / CYBERARC_DATABASE_URL)")
    p.add_argument("--case-id", type=int, default=None, help="PostgreSQL case_id (defaults to CYBERARC_CASE_ID)")
    p.add_argument("--pg-dsn", default=None, help="PostgreSQL DSN (defaults to CYBERARC_DATABASE_URL)")
    p.add_argument("--user", default=None, help="IO username for FR-13 audit logging")


def _resolve_target(args: argparse.Namespace) -> Tuple[Optional[Path], Optional[int], Optional[str]]:
    db_str = getattr(args, "db", None)
    case_id = getattr(args, "case_id", None)
    pg_dsn = getattr(args, "pg_dsn", None)
    if db_str and db_str.lower().startswith(("postgresql://", "postgres://")):
        pg_dsn = db_str
        db_str = None
    if db_str and case_id is None and pg_dsn is None:
        db_path = Path(db_str)
        if not db_path.exists():
            print(json.dumps({"error": f"Database not found: {db_path}"}))
            sys.exit(1)
        return db_path, None, None
    if case_id is None:
        env_cid = os.environ.get("CYBERARC_CASE_ID", "").strip()
        if env_cid.isdigit():
            case_id = int(env_cid)
    return None, case_id, pg_dsn


def _audit_pg_query(action: str, case_id: Optional[int], pg_dsn: Optional[str], user: Optional[str], details: Dict[str, Any]) -> None:
    try:
        cdb = _load_cyber_db_module()
        with cdb.connect_pg(pg_dsn) as raw_con:
            cdb.append_audit(
                raw_con,
                action,
                username=user or os.environ.get("CYBERARC_USER", "io_default"),
                role=os.environ.get("CYBERARC_ROLE", "IO"),
                case_id=case_id,
                details=details,
            )
            raw_con.commit()
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Deterministic Offline Cybercrime Case Analyzer (PostgreSQL primary)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sum = sub.add_parser("summary", help="Full structured case analysis with provenance (FR-8.2..8.6, FR-9.1..9.3)")
    _add_db_args(p_sum)
    p_sum.add_argument("--top", type=int, default=10, help="Top-N rows per ranking (default 10)")
    p_sum.add_argument("--window-mins", type=int, default=30, help="Time-window in minutes for sweeps & correlations (default 30)")
    p_sum.add_argument("--night-start", type=int, default=0, help="Night window start hour 0-23 (default 0)")
    p_sum.add_argument("--night-end", type=int, default=4, help="Night window end hour 0-23 inclusive (default 4)")

    p_ent = sub.add_parser("entity", help="Single-entity 360-degree profile across CDR/IPDR/CAF/Bank (FR-8.1)")
    _add_db_args(p_ent)
    p_ent.add_argument("--query", required=True, help="Mobile number, IMEI, IP, Account No, or Subscriber Name")
    p_ent.add_argument("--limit", type=int, default=25, help="Max sample rows per category")
    p_ent.add_argument("--night-start", type=int, default=0, help="Night window start hour 0-23 (default 0)")
    p_ent.add_argument("--night-end", type=int, default=4, help="Night window end hour 0-23 inclusive (default 4)")

    p_cor = sub.add_parser("correlate", help="Cross-record CDR <-> Bank timestamp correlations (FR-8.3)")
    _add_db_args(p_cor)
    p_cor.add_argument("--window-mins", type=int, default=30, help="Time window in minutes (default 30)")
    p_cor.add_argument("--limit", type=int, default=100, help="Max correlation rows (default 100)")
    p_cor.add_argument("--per-txn", type=int, default=5, help="Max calls per bank transaction for balanced coverage (default 5; 0 = unlimited)")

    p_doc = sub.add_parser("search-docs", help="Full-text search across ingested text memos, PDFs, and Office docs (PG GIN / SQLite FTS5)")
    _add_db_args(p_doc)
    p_doc.add_argument("--query", required=True, help="Keyword, vehicle reg, mobile, IMEI, or phrase to search")
    p_doc.add_argument("--limit", type=int, default=20, help="Max matching document sections (default 20)")

    p_xc = sub.add_parser("cross-case", help="Find common phone/IMEI/account/name/IP across cases owned by the IO (FR-2.4)")
    _add_db_args(p_xc)
    p_xc.add_argument("--query", default=None, help="Optional entity substring filter")
    p_xc.add_argument("--limit", type=int, default=100, help="Max cross-case entity groups")

    args = ap.parse_args()
    db_path, case_id, pg_dsn = _resolve_target(args)
    use_pg = db_path is None

    if args.cmd == "summary":
        res = build_case_summary(
            db_path, top_n=args.top, window_mins=args.window_mins,
            night_start=args.night_start, night_end=args.night_end,
            case_id=case_id, pg_dsn=pg_dsn,
        )
        if use_pg:
            res["backend"] = "postgresql"
            res["case_id"] = case_id
            _audit_pg_query("analysis_query", case_id, pg_dsn, args.user, {"cmd": "summary", "top": args.top})
        print(json.dumps(res, indent=2))
    elif args.cmd == "entity":
        res = build_entity_profile(
            db_path, args.query, limit=args.limit,
            night_start=args.night_start, night_end=args.night_end,
            case_id=case_id, pg_dsn=pg_dsn,
        )
        if use_pg:
            res["backend"] = "postgresql"
            res["case_id"] = case_id
            cdb = _load_cyber_db_module()
            with cdb.connect_pg(pg_dsn) as raw_con:
                res["cross_case_links"] = cdb.cross_case_match(
                    raw_con, owner_username=args.user, case_id=case_id, query=args.query, limit=25
                )
            _audit_pg_query("analysis_query", case_id, pg_dsn, args.user, {"cmd": "entity", "query": args.query})
        print(json.dumps(res, indent=2))
    elif args.cmd == "correlate":
        con = _open_db(db_path, case_id=case_id, pg_dsn=pg_dsn)
        res, corr_stats = _correlate_cdr_and_bank(
            con, window_mins=args.window_mins, limit=args.limit,
            max_per_txn=args.per_txn, return_stats=True,
        )
        con.close()
        if use_pg:
            _audit_pg_query("analysis_query", case_id, pg_dsn, args.user, {"cmd": "correlate", "window_mins": args.window_mins})
        print(json.dumps({"window_mins": args.window_mins, "stats": corr_stats, "matches": res}, indent=2))
    elif args.cmd == "search-docs":
        con = _open_db(db_path, case_id=case_id, pg_dsn=pg_dsn)
        doc_res = _search_evidence_documents(con, args.query, limit=args.limit)
        con.close()
        if use_pg:
            _audit_pg_query("analysis_query", case_id, pg_dsn, args.user, {"cmd": "search-docs", "query": args.query})
        print(json.dumps({"query": args.query, "total_matches": len(doc_res), "matches": doc_res}, indent=2))
    elif args.cmd == "cross-case":
        cdb = _load_cyber_db_module()
        with cdb.connect_pg(pg_dsn) as raw_con:
            xc_res = cdb.cross_case_match(
                raw_con, owner_username=args.user, case_id=case_id, query=args.query, limit=args.limit
            )
        print(json.dumps(xc_res, indent=2))


if __name__ == "__main__":
    main()
