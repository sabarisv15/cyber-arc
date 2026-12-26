#!/usr/bin/env python3
"""
Universal Offline Cybercrime Record Scanner & Parser (FR-3, FR-4.1, FR-5, Section 16).

Supports:
  - Read-only folder scanning with raw-byte SHA-256 hashing (FR-3.1..3.5, FR-4.1..4.2)
  - Universal header-row scoring (handles arbitrary metadata lines above headers)
  - Tabular formats: CSV, TSV (UTF-16/UTF-8-BOM/UTF-8/CP1252/Latin-1, >128KB cells, quote-aware delimiter detection),
    XLSX (openpyxl read_only + reset_dimensions + password detection), XLS (xlrd + HTML-as-XLS fallback), ODS (native stdlib ZIP/XML)
  - Archives: ZIP (Zip-Slip protected, 500MB cap, archive.zip::inner_file provenance)
  - Documents: DOCX, PPTX (nested & header/footer tables), legacy DOC/PPT (via isolated soffice)
  - PDFs: Digital & scanned Bank Statements (via extract_pdf.py + verify_ledger.py), PDF CDR/IPDR/CAF/NCRP tables & text
  - Media: Standalone images (JPG/PNG/TIF/WEBP) EXIF/GPS metadata + optional OCR
  - Cybercrime Records: CDR, IPDR, CAF, Bank Statements, Cell Tower Master, 1930/NCRP Money-Trail,
    WhatsApp/Telegram Chat Exports (.txt/.json), Phishing Emails (.eml)
  - Full row/page traceability (FR-5.5) & zero silent drops with rejected-row reasons (FR-5.6)
  - Fast bulk SQLite storage (WAL, busy_timeout, foreign_keys, REAL numeric bank columns, imei_tac14, cell_cgi)

Zero network calls. Pure offline Python.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import email
import email.policy
import email.utils
import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Allow >128KB CSV cells without crashing
try:
    csv.field_size_limit(min(sys.maxsize, 100 * 1024 * 1024))
except OverflowError:
    csv.field_size_limit(10 * 1024 * 1024)

IST_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))
MAX_ZIP_EXTRACT_BYTES = 500 * 1024 * 1024  # 500 MB safety cap


class PasswordProtectedError(Exception):
    """Raised when an Excel/Office file is encrypted and cannot be opened without a password."""


# ---------------------------------------------------------------------------
# PostgreSQL-compatible DDL (SQLite local runtime; drops cleanly onto Postgres)
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS source_files (
    file_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name      TEXT NOT NULL,
    file_path      TEXT NOT NULL,
    size_bytes     INTEGER NOT NULL,
    sha256         TEXT NOT NULL,
    file_type      TEXT NOT NULL,
    record_type    TEXT NOT NULL,
    status         TEXT NOT NULL,
    header_row     INTEGER,
    rows_read      INTEGER DEFAULT 0,
    rows_loaded    INTEGER DEFAULT 0,
    rows_rejected  INTEGER DEFAULT 0,
    warnings_json  TEXT,
    metadata_json  TEXT,
    ingested_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cdr_records (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id            INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file        TEXT NOT NULL,
    sheet_name         TEXT,
    source_row         INTEGER NOT NULL,
    calling_raw        TEXT,
    calling_norm       TEXT,
    called_raw         TEXT,
    called_norm        TEXT,
    call_datetime      TEXT,
    duration_sec       INTEGER,
    call_type          TEXT,
    service_type       TEXT,
    imei               TEXT,
    imei_tac14         TEXT,
    imsi               TEXT,
    cell_id            TEXT,
    cell_cgi           TEXT,
    last_cell_id       TEXT,
    tower_location     TEXT,
    call_forwarding_no TEXT,
    roaming            TEXT,
    extra_json         TEXT
);

CREATE TABLE IF NOT EXISTS ipdr_records (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id            INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file        TEXT NOT NULL,
    sheet_name         TEXT,
    source_row         INTEGER NOT NULL,
    msisdn_raw         TEXT,
    msisdn_norm        TEXT,
    user_id            TEXT,
    source_ip          TEXT,
    source_port        TEXT,
    public_ip          TEXT,
    public_port        TEXT,
    dest_ip            TEXT,
    dest_port          TEXT,
    nat_type           TEXT,
    session_start      TEXT,
    session_end        TEXT,
    data_volume_bytes  INTEGER,
    imei               TEXT,
    imei_tac14         TEXT,
    imsi               TEXT,
    cell_id            TEXT,
    cell_cgi           TEXT,
    domain             TEXT,
    extra_json         TEXT
);

CREATE TABLE IF NOT EXISTS caf_records (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id             INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file         TEXT NOT NULL,
    sheet_name          TEXT,
    source_row_or_page  INTEGER NOT NULL,
    mobile_raw          TEXT,
    mobile_norm         TEXT,
    subscriber_name     TEXT,
    father_spouse_name  TEXT,
    dob                 TEXT,
    address             TEXT,
    id_type             TEXT,
    id_number           TEXT,
    sim_iccid           TEXT,
    imei_at_activation  TEXT,
    imei_tac14          TEXT,
    activation_date     TEXT,
    operator            TEXT,
    circle              TEXT,
    extra_json          TEXT
);

CREATE TABLE IF NOT EXISTS bank_transactions (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id               INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file           TEXT NOT NULL,
    sheet_name            TEXT,
    source_row_or_page    INTEGER NOT NULL,
    account_no            TEXT,
    account_role          TEXT,
    bank_ifsc             TEXT,
    txn_datetime          TEXT,
    narration             TEXT,
    debit                 REAL,
    credit                REAL,
    amount                REAL,
    txn_type              TEXT,
    balance               REAL,
    mode                  TEXT,
    counterparty_account  TEXT,
    utr_ref               TEXT,
    kyc_mobile_norm       TEXT,
    sms_alert_mobile_norm TEXT,
    repaired              INTEGER DEFAULT 0,
    extra_json            TEXT
);

CREATE TABLE IF NOT EXISTS cell_towers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id     INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file TEXT NOT NULL,
    sheet_name  TEXT,
    source_row  INTEGER NOT NULL,
    cell_id     TEXT,
    cell_cgi    TEXT,
    lat         REAL,
    lon         REAL,
    address     TEXT,
    azimuth     TEXT,
    operator    TEXT,
    extra_json  TEXT
);

CREATE TABLE IF NOT EXISTS ncrp_trail (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id             INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file         TEXT NOT NULL,
    sheet_name          TEXT,
    source_row          INTEGER NOT NULL,
    ack_no              TEXT,
    layer               TEXT,
    txn_datetime        TEXT,
    remitter_bank       TEXT,
    remitter_account    TEXT,
    beneficiary_bank    TEXT,
    beneficiary_account TEXT,
    txn_id              TEXT,
    txn_amount          REAL,
    disputed_amount     REAL,
    hold_amount         REAL,
    action_taken        TEXT,
    ifsc                TEXT,
    extra_json          TEXT
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id      INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file  TEXT NOT NULL,
    source_row   INTEGER NOT NULL,
    platform     TEXT NOT NULL,
    chat_name    TEXT,
    msg_datetime TEXT,
    sender       TEXT,
    message_text TEXT,
    media_ref    TEXT,
    extra_json   TEXT
);

CREATE TABLE IF NOT EXISTS email_records (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id           INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file       TEXT NOT NULL,
    msg_date          TEXT,
    from_addr         TEXT,
    to_addr           TEXT,
    reply_to          TEXT,
    return_path       TEXT,
    subject           TEXT,
    received_ips_json TEXT,
    auth_results      TEXT,
    spf_status        TEXT,
    dkim_status       TEXT,
    dmarc_status      TEXT,
    urls_json         TEXT,
    attachments_json  TEXT,
    body_preview      TEXT,
    extra_json        TEXT
);

CREATE TABLE IF NOT EXISTS evidence_media (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id          INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file      TEXT NOT NULL,
    media_type       TEXT,
    width            INTEGER,
    height           INTEGER,
    camera_make      TEXT,
    camera_model     TEXT,
    capture_datetime TEXT,
    gps_lat          REAL,
    gps_lon          REAL,
    exif_json        TEXT,
    ocr_text         TEXT
);

CREATE TABLE IF NOT EXISTS evidence_documents (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id         INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file     TEXT NOT NULL,
    doc_type        TEXT,
    section_or_page TEXT,
    text_content    TEXT,
    tables_count    INTEGER DEFAULT 0,
    extra_json      TEXT
);

CREATE TABLE IF NOT EXISTS rejected_rows (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id     INTEGER NOT NULL REFERENCES source_files(file_id),
    source_file TEXT NOT NULL,
    sheet_name  TEXT,
    source_row  INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    raw_preview TEXT
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_cdr_calling  ON cdr_records(calling_norm);
CREATE INDEX IF NOT EXISTS idx_cdr_called   ON cdr_records(called_norm);
CREATE INDEX IF NOT EXISTS idx_cdr_imei     ON cdr_records(imei);
CREATE INDEX IF NOT EXISTS idx_cdr_imei14   ON cdr_records(imei_tac14);
CREATE INDEX IF NOT EXISTS idx_cdr_cgi      ON cdr_records(cell_cgi);
CREATE INDEX IF NOT EXISTS idx_cdr_dt       ON cdr_records(call_datetime);
CREATE INDEX IF NOT EXISTS idx_ipdr_msisdn  ON ipdr_records(msisdn_norm);
CREATE INDEX IF NOT EXISTS idx_ipdr_pubip   ON ipdr_records(public_ip);
CREATE INDEX IF NOT EXISTS idx_ipdr_srcip   ON ipdr_records(source_ip);
CREATE INDEX IF NOT EXISTS idx_ipdr_imei14  ON ipdr_records(imei_tac14);
CREATE INDEX IF NOT EXISTS idx_ipdr_cgi     ON ipdr_records(cell_cgi);
CREATE INDEX IF NOT EXISTS idx_ipdr_start   ON ipdr_records(session_start);
CREATE INDEX IF NOT EXISTS idx_caf_mobile   ON caf_records(mobile_norm);
CREATE INDEX IF NOT EXISTS idx_caf_imei     ON caf_records(imei_at_activation);
CREATE INDEX IF NOT EXISTS idx_caf_imei14   ON caf_records(imei_tac14);
CREATE INDEX IF NOT EXISTS idx_bank_acct    ON bank_transactions(account_no);
CREATE INDEX IF NOT EXISTS idx_bank_cp      ON bank_transactions(counterparty_account);
CREATE INDEX IF NOT EXISTS idx_bank_dt      ON bank_transactions(txn_datetime);
CREATE INDEX IF NOT EXISTS idx_bank_kyc     ON bank_transactions(kyc_mobile_norm);
CREATE INDEX IF NOT EXISTS idx_bank_sms     ON bank_transactions(sms_alert_mobile_norm);
CREATE INDEX IF NOT EXISTS idx_towers_cgi   ON cell_towers(cell_cgi);
CREATE INDEX IF NOT EXISTS idx_ncrp_ack     ON ncrp_trail(ack_no);
CREATE INDEX IF NOT EXISTS idx_ncrp_ben     ON ncrp_trail(beneficiary_account);
CREATE INDEX IF NOT EXISTS idx_chat_dt      ON chat_messages(msg_datetime);
CREATE INDEX IF NOT EXISTS idx_email_from   ON email_records(from_addr);
"""


FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS evidence_documents_fts USING fts5(
    source_file,
    doc_type,
    section_or_page,
    text_content,
    content='evidence_documents',
    content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS evidence_documents_ai AFTER INSERT ON evidence_documents BEGIN
    INSERT INTO evidence_documents_fts(rowid, source_file, doc_type, section_or_page, text_content)
    VALUES (new.id, new.source_file, new.doc_type, new.section_or_page, new.text_content);
END;
CREATE TRIGGER IF NOT EXISTS evidence_documents_ad AFTER DELETE ON evidence_documents BEGIN
    INSERT INTO evidence_documents_fts(evidence_documents_fts, rowid, source_file, doc_type, section_or_page, text_content)
    VALUES ('delete', old.id, old.source_file, old.doc_type, old.section_or_page, old.text_content);
END;
CREATE TRIGGER IF NOT EXISTS evidence_documents_au AFTER UPDATE ON evidence_documents BEGIN
    INSERT INTO evidence_documents_fts(evidence_documents_fts, rowid, source_file, doc_type, section_or_page, text_content)
    VALUES ('delete', old.id, old.source_file, old.doc_type, old.section_or_page, old.text_content);
    INSERT INTO evidence_documents_fts(rowid, source_file, doc_type, section_or_page, text_content)
    VALUES (new.id, new.source_file, new.doc_type, new.section_or_page, new.text_content);
END;
"""


def _ensure_fts(con: Any) -> None:
    """Create SQLite FTS5 full-text search index on evidence_documents if supported."""
    if getattr(con, "backend", "sqlite") == "postgresql":
        return
    try:
        con.executescript(FTS_SQL)
    except sqlite3.OperationalError:
        pass


def _open_db(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA busy_timeout = 10000;")
    con.execute("PRAGMA journal_mode = WAL;")
    con.execute("PRAGMA foreign_keys = ON;")
    con.execute("PRAGMA synchronous = NORMAL;")
    return con


# ---------------------------------------------------------------------------
# Canonical Column Synonym Dictionaries (DoT Official + Indian Operators/Banks)
# ---------------------------------------------------------------------------
def _norm_col(name: Any) -> str:
    s = str(name or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


CDR_SYNONYMS: Dict[str, List[str]] = {
    "calling": [
        "target a party number", "target a party", "a party number", "a party",
        "calling number", "calling no", "calling party", "calling party no",
        "callg party no", "callg party", "caller", "calling", "caller number",
        "caller phone id", "msisdn a", "a number", "from number", "source",
        "clng", "originating number", "subscriber number",
    ],
    "called": [
        "b party number", "b party", "called number", "called no",
        "called party", "called party no", "calld party no", "calld party",
        "callee", "receiver", "receiver number", "receiver phone id",
        "msisdn b", "b number", "to number", "target", "cled", "terminating number",
    ],
    "call_datetime": [
        "call datetime ist", "call datetime", "call start time", "start time",
        "init time", "timestamp", "date time", "datetime", "call timestamp",
        "event time", "tme",
    ],
    "call_date": [
        "call date", "start date", "date", "txn date",
    ],
    "call_time": [
        "call initiation time", "call time", "time", "ctt", "start time ist",
    ],
    "duration": [
        "call duration", "call duration second", "call duration in seconds",
        "duration sec", "duration seconds", "duration in sec", "duration in seconds",
        "duration s", "dur sec", "dur s", "dur secs", "call dur", "call dur sec",
        "duration", "bill duration", "billsec", "conversation duration", "dur", "talk time",
    ],
    "call_type": [
        "call type", "call direction", "direction", "type", "typ",
    ],
    "service_type": [
        "service type", "network type", "network", "bearer",
    ],
    "imei": [
        "imei", "imei esn", "esn or imei no", "imei no", "imei number", "device imei", "imeisv",
    ],
    "imsi": [
        "imsi", "imsi min", "min or imsi no", "imsi no", "imsi number",
    ],
    "cell_id": [
        "first cell global id", "first cell id", "cell id", "cellid",
        "caller tower id", "tower id", "cell tower", "cgi", "cgi id", "first cgi",
    ],
    "mcc": ["mcc", "mobile country code"],
    "mnc": ["mnc", "mobile network code"],
    "lac": ["lac", "tac", "location area code", "first lac"],
    "ci": ["ci", "eci", "cell identity", "first ci"],
    "last_cell_id": [
        "last cell global id", "last cell id", "receiver tower id", "last cgi",
    ],
    "tower_location": [
        "first bts location", "bts address", "tower location", "bts location",
        "location", "site address", "tower", "area",
    ],
    "call_forwarding_no": [
        "call forwarding number", "call forwarding", "forwarded number", "fcled", "fwd",
    ],
    "roaming": [
        "roaming network circle", "roaming circle", "roaming details",
        "roaming", "is roaming",
    ],
}

IPDR_SYNONYMS: Dict[str, List[str]] = {
    "msisdn": [
        "msisdn", "mobile", "mobile no", "mobile number", "landline msisdn",
        "contact no", "mdn", "subscriber number", "account no",
    ],
    "user_id": [
        "user id", "username", "subscriber id", "login id", "aaa user",
    ],
    "source_ip": [
        "source ip", "source ip address", "src ip", "private ip", "client ip",
        "ip address assigned", "ip", "ip address",
    ],
    "source_port": [
        "source port", "src port", "private port", "client port",
        "source port of the public ip address",
    ],
    "public_ip": [
        "public ip", "translated ip", "translated ip address", "nat ip",
        "post nat source address", "nat source ip", "translated source address",
    ],
    "public_port": [
        "public port", "translated port", "nat port", "post nat source port",
        "translated source port", "nat source port",
    ],
    "dest_ip": [
        "destination ip", "destination ip address", "dest ip", "dst ip", "server ip",
    ],
    "dest_port": [
        "destination port", "dest port", "dst port", "server port",
    ],
    "nat_type": [
        "nat type", "static dynamic ip address allocation", "allocation type", "protocol",
    ],
    "session_start": [
        "session start", "start time", "flow start time", "login datetime ist",
        "ist start time", "ist start time of public ip allocation", "timestamp",
        "start datetime", "login time",
    ],
    "session_start_date": [
        "start date", "start date of ip address allocation", "start date of public ip allocation",
    ],
    "session_end": [
        "session end", "end time", "flow end time", "ist end time",
        "ist end time of public ip allocation", "end datetime",
    ],
    "session_end_date": [
        "end date", "end date of ip address allocation", "end date of public ip allocation",
    ],
    "data_volume": [
        "data volume", "data volume bytes", "bytes", "total bytes", "volume",
        "bytes in", "bytes out", "data volume mb", "upload download",
    ],
    "imei": [
        "imei", "source mac address imei", "source mac id address", "mac address", "device id", "imeisv",
    ],
    "imsi": ["imsi"],
    "cell_id": ["cell id", "first cell id", "cgi id", "cgi"],
    "mcc": ["mcc"],
    "mnc": ["mnc"],
    "lac": ["lac", "tac"],
    "ci": ["ci", "eci"],
    "domain": ["domain", "hostname", "fqdn", "url", "event", "application", "apn"],
}

CAF_SYNONYMS: Dict[str, List[str]] = {
    "mobile": [
        "mobile no", "mobile number", "msisdn", "phone number", "phone no",
        "telephone no", "connection no", "subscriber mobile",
    ],
    "subscriber_name": [
        "subscriber name", "customer name", "name", "full name", "applicant name",
    ],
    "father_spouse_name": [
        "father spouse name", "father name", "spouse name", "father husband name",
        "guardian name", "s o d o w o",
    ],
    "dob": ["dob", "date of birth", "birth date"],
    "address": [
        "address", "local address", "permanent address", "residential address",
        "subscriber address", "customer address",
    ],
    "id_type": ["id type", "poi type", "proof of identity", "document type", "kyc id type"],
    "id_number": ["id number", "id no", "poi number", "document number", "aadhaar", "pan"],
    "sim_iccid": ["sim iccid", "iccid", "sim no", "sim number", "sim serial"],
    "imei_at_activation": ["imei at activation", "activation imei", "imei", "handset imei"],
    "activation_date": ["activation date", "date of activation", "act date", "activated on"],
    "operator": ["operator", "tsp", "service provider", "telecom operator"],
    "circle": ["circle", "lsa", "telecom circle", "state"],
}

BANK_SYNONYMS: Dict[str, List[str]] = {
    "account_no": [
        "account no", "account number", "acct no", "a c no", "sender account id",
        "account id",
    ],
    "account_role": ["account role", "role"],
    "bank_ifsc": ["bank ifsc", "ifsc", "ifsc code", "branch code"],
    "txn_datetime": [
        "txn datetime ist", "txn datetime", "txn date", "transaction date",
        "value date", "date", "tran date", "posting date", "timestamp",
    ],
    "narration": [
        "narration", "particulars", "description", "transaction details",
        "remarks", "details", "transaction remarks", "channel",
    ],
    "debit": [
        "debit", "withdrawal", "withdrawal amt", "withdrawal amount", "dr",
        "debit amount", "paid out", "debit inr",
    ],
    "credit": [
        "credit", "deposit", "deposit amt", "deposit amount", "cr",
        "credit amount", "paid in", "credit inr",
    ],
    "amount": [
        "amount", "amount inr", "txn amount", "transaction amount", "amt",
    ],
    "txn_type": [
        "txn type", "transaction type", "dr cr", "cr dr", "type", "d c",
    ],
    "balance": [
        "balance", "closing balance", "running balance", "available balance",
        "balance inr", "bal",
    ],
    "mode": ["mode", "payment mode", "channel", "instrument type"],
    "counterparty_account": [
        "counterparty account", "counterparty", "beneficiary account",
        "receiver account id", "to account", "payee account", "contra account",
    ],
    "utr_ref": [
        "utr ref", "utr", "chq ref no", "ref no", "reference", "reference no",
        "cheque no", "upi ref", "transaction id", "txn id", "rrn",
    ],
    "kyc_mobile": ["kyc mobile", "registered mobile", "kyc phone"],
    "sms_alert_mobile": ["sms alert mobile", "alert mobile", "sms mobile"],
}

CELL_TOWER_SYNONYMS: Dict[str, List[str]] = {
    "cell_id": ["cell id", "cellid", "cgi", "cgi id", "cell global id", "tower id", "site id"],
    "mcc": ["mcc"],
    "mnc": ["mnc"],
    "lac": ["lac", "tac"],
    "ci": ["ci", "eci"],
    "lat": ["latitude", "lat", "bts lat", "tower lat"],
    "lon": ["longitude", "lon", "long", "lng", "bts lon", "tower lon"],
    "address": ["address", "bts address", "site address", "tower address", "location", "site name"],
    "azimuth": ["azimuth", "bearing", "orientation", "sector angle"],
    "operator": ["operator", "tsp", "service provider"],
}

NCRP_TRAIL_SYNONYMS: Dict[str, List[str]] = {
    "ack_no": [
        "acknowledgement no", "acknowledgement number", "ack no", "ack number",
        "complaint id", "ncrp id", "ncrp ack no", "1930 ack no",
    ],
    "layer": ["layer", "hop", "level", "trail layer"],
    "txn_datetime": ["transaction date", "txn date", "date time", "txn datetime", "date"],
    "remitter_bank": ["remitter bank", "from bank", "source bank", "complainant bank"],
    "remitter_account": ["remitter account", "from account", "source account", "complainant account"],
    "beneficiary_bank": ["bank name", "beneficiary bank", "bank fi", "to bank", "receiving bank", "bank or wallet"],
    "beneficiary_account": [
        "beneficiary account", "account no", "account number", "to account",
        "suspect account", "alleged account", "wallet id",
    ],
    "txn_id": ["transaction id", "txn id", "utr", "utr no", "rrn", "reference no"],
    "txn_amount": ["transaction amount", "txn amount", "amount", "transferred amount"],
    "disputed_amount": ["disputed amount", "fraud amount", "cheated amount", "dispute amount"],
    "hold_amount": [
        "put on hold", "amount put on hold", "hold amount", "lien amount",
        "freeze amount", "frozen amount", "amount frozen", "lien",
    ],
    "action_taken": ["action taken", "freeze", "status", "remark", "remarks", "action"],
    "ifsc": ["ifsc", "ifsc code", "bank ifsc"],
}

RECORD_SCHEMAS = {
    "CDR": CDR_SYNONYMS,
    "IPDR": IPDR_SYNONYMS,
    "CAF": CAF_SYNONYMS,
    "BANK_STATEMENT": BANK_SYNONYMS,
    "CELL_TOWER": CELL_TOWER_SYNONYMS,
    "NCRP_TRAIL": NCRP_TRAIL_SYNONYMS,
}

# Distinguishing signature fields per record type (prevent cross-type confusion)
SIGNATURE_FIELDS = {
    "CDR": {"calling", "called", "duration", "imei", "imsi", "cell_id", "tower_location", "call_type"},
    "IPDR": {"source_ip", "public_ip", "dest_ip", "source_port", "public_port", "nat_type", "domain"},
    "CAF": {"subscriber_name", "father_spouse_name", "dob", "address", "sim_iccid", "activation_date", "id_type", "id_number"},
    "BANK_STATEMENT": {"narration", "debit", "credit", "balance", "utr_ref", "counterparty_account", "amount", "bank_ifsc"},
    "CELL_TOWER": {"lat", "lon", "azimuth", "cell_id"},
    "NCRP_TRAIL": {"ack_no", "layer", "disputed_amount", "hold_amount", "action_taken"},
}

SUPPORTED_TABULAR_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".ods"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
DOC_EXTS = {".docx", ".pptx", ".doc", ".ppt"}
TEXT_EXTS = {".txt", ".log", ".json"}
ARCHIVE_EXTS = {".zip"}
EMAIL_EXTS = {".eml"}


# ---------------------------------------------------------------------------
# Normalization Helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sci_or_float_to_int_str(val: Any) -> Optional[str]:
    """Losslessly convert Excel float / scientific notation integers (e.g. 3.56938E+14, 9.1984E+11) to digit strings."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val != val:  # NaN
            return None
        try:
            d = Decimal(str(val))
            if d == d.to_integral_value():
                return f"{int(d)}"
        except Exception:
            pass
        return str(val)
    s = str(val).strip()
    if re.fullmatch(r"[+-]?\d+\.0+", s):
        return s.split(".")[0].lstrip("+")
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?[eE][+-]?\d+", s):
        try:
            d = Decimal(s)
            if d == d.to_integral_value():
                return f"{int(d)}"
        except Exception:
            pass
    return None


def norm_phone(val: Any) -> Optional[str]:
    if val is None:
        return None
    sci = _sci_or_float_to_int_str(val)
    s = sci if sci is not None else str(val).strip()
    if not s or s.lower() in {"none", "null", "nan", "na", "n/a", "-", "::"}:
        return None
    digits = re.sub(r"\D", "", s)
    # Only normalize pure phone-like strings (avoid stripping hex hashes or PHONE_01476 IDs)
    if re.fullmatch(r"[\+\-\s\(\)\d]+", s) and digits:
        if len(digits) == 14 and digits.startswith("0091"):
            return digits[4:]
        if len(digits) == 12 and digits.startswith("91"):
            return digits[2:]
        if len(digits) == 11 and digits.startswith("0"):
            return digits[1:]
        return digits
    return s


def norm_digits(val: Any) -> Optional[str]:
    if val is None:
        return None
    sci = _sci_or_float_to_int_str(val)
    if sci is not None:
        return sci
    s = str(val).strip()
    if not s or s.lower() in {"none", "null", "nan", "na", "-"}:
        return None
    # Strip spaces/hyphens on pure numeric IDs (e.g. 356938-11-234567-8, 1234 5678 9012)
    if re.fullmatch(r"[\d\s\-]+", s):
        cleaned = re.sub(r"[\s\-]+", "", s)
        if cleaned:
            return cleaned
    return s


def norm_imei_tac14(val: Any) -> Optional[str]:
    """Extract canonical 14-digit TAC+SNR prefix from valid 14-16 digit IMEI/IMEISV."""
    d = norm_digits(val)
    if not d:
        return None
    if d.isdigit() and 14 <= len(d) <= 16:
        return d[:14]
    return None


def norm_ip(val: Any) -> Optional[str]:
    """Canonicalize IPv4 and IPv6 addresses via stdlib ipaddress."""
    s = clean_str(val)
    if not s:
        return None
    cand = s.strip("[]")
    if "%" in cand:
        cand = cand.split("%", 1)[0]
    try:
        return str(ipaddress.ip_address(cand))
    except ValueError:
        return s


def _parse_int_or_hex(token: str) -> Optional[str]:
    t = token.strip()
    if not t:
        return None
    if t.lower().startswith("0x"):
        try:
            return str(int(t, 16))
        except ValueError:
            return t
    if t.isdigit():
        return str(int(t))
    if re.fullmatch(r"[0-9a-fA-F]+", t) and any(c in "abcdefABCDEF" for c in t):
        try:
            return str(int(t, 16))
        except ValueError:
            return t
    return t


def norm_cell_cgi(
    cell_id: Any = None,
    mcc: Any = None,
    mnc: Any = None,
    lac: Any = None,
    ci: Any = None,
) -> Optional[str]:
    """Normalize Cell Global Identity into canonical MCC-MNC-LAC-CI (or LAC-CI)."""
    if lac is not None and ci is not None:
        lac_n = _parse_int_or_hex(str(lac))
        ci_n = _parse_int_or_hex(str(ci))
        if lac_n and ci_n:
            if mcc is not None and mnc is not None:
                mcc_s = re.sub(r"\D", "", str(mcc))
                mnc_s = re.sub(r"\D", "", str(mnc))
                if mcc_s and mnc_s:
                    return f"{mcc_s}-{mnc_s}-{lac_n}-{ci_n}"
            return f"{lac_n}-{ci_n}"

    s = clean_str(cell_id)
    if not s:
        return None
    parts = [p for p in re.split(r"[\-:/\s_]+", s) if p]
    if len(parts) == 4:
        mcc_s = parts[0]
        mnc_s = parts[1]
        lac_n = _parse_int_or_hex(parts[2]) or parts[2]
        ci_n = _parse_int_or_hex(parts[3]) or parts[3]
        return f"{mcc_s}-{mnc_s}-{lac_n}-{ci_n}"
    if len(parts) == 3 and parts[0].isdigit() and len(parts[0]) in (5, 6):
        # e.g. 40440-1234-56789 -> 404-40-1234-56789
        mcc_s, mnc_s = parts[0][:3], parts[0][3:]
        lac_n = _parse_int_or_hex(parts[1]) or parts[1]
        ci_n = _parse_int_or_hex(parts[2]) or parts[2]
        return f"{mcc_s}-{mnc_s}-{lac_n}-{ci_n}"
    if len(parts) == 2:
        lac_n = _parse_int_or_hex(parts[0]) or parts[0]
        ci_n = _parse_int_or_hex(parts[1]) or parts[1]
        return f"{lac_n}-{ci_n}"
    return s


def clean_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in {"none", "null", "nan"}:
        return None
    return s


def parse_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        try:
            return int(round(val))
        except Exception:
            return None
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in {"none", "null", "nan", "-", "na"}:
        return None
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", s)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def parse_duration_sec(val: Any) -> Optional[int]:
    """Parse telecom duration in seconds from int/float, HH:MM:SS, MM:SS, Excel time, or unit text."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, dt.time):
        return val.hour * 3600 + val.minute * 60 + val.second
    if isinstance(val, (int, float)):
        try:
            if val != val:
                return None
            return int(round(val))
        except Exception:
            return None
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in {"none", "null", "nan", "-", "na"}:
        return None
    m_hms = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})(?:\.\d+)?", s)
    if m_hms:
        return int(m_hms.group(1)) * 3600 + int(m_hms.group(2)) * 60 + int(m_hms.group(3))
    m_ms = re.fullmatch(r"(\d+):(\d{1,2})(?:\.\d+)?", s)
    if m_ms:
        return int(m_ms.group(1)) * 60 + int(m_ms.group(2))
    m_unit = re.fullmatch(
        r"(?:(\d+)\s*h(?:r|rs|our|ours)?)?\s*(?:(\d+)\s*m(?:in|ins|inute|inutes)?)?\s*(?:(\d+(?:\.\d+)?)\s*s(?:ec|ecs|econd|econds)?)?",
        s,
        re.IGNORECASE,
    )
    if m_unit and any(m_unit.groups()):
        h = int(m_unit.group(1) or 0)
        mn = int(m_unit.group(2) or 0)
        sc = int(round(float(m_unit.group(3) or 0)))
        return h * 3600 + mn * 60 + sc
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def parse_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if val == val else None
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in {"none", "null", "nan", "-", "na"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_decimal_with_drcr(val: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """Parse monetary value with accounting parentheses, Indian commas, and optional Cr/Dr suffix."""
    if val is None:
        return None, None
    if isinstance(val, bool):
        return None, None
    if isinstance(val, (int, float)):
        if val != val:
            return None, None
        try:
            return Decimal(str(val)).quantize(Decimal("0.01")), None
        except Exception:
            return None, None
    s = str(val).strip()
    if not s or s.lower() in {"none", "null", "nan", "-", "--", "na", "nil"}:
        return None, None

    drcr: Optional[str] = None
    if re.search(r"(?i)(?:\bcr\.?\b|cr$)", s):
        drcr = "CREDIT"
    elif re.search(r"(?i)(?:\bdr\.?\b|dr$)", s):
        drcr = "DEBIT"

    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    s = re.sub(r"(?i)\b(inr|rs\.?|dr\.?|cr\.?)\b", "", s)
    s = re.sub(r"(?i)(dr|cr)$", "", s.strip())
    s = s.replace("₹", "").replace(",", "").replace(" ", "").strip()
    if not s or s in {"-", "."}:
        return None, drcr
    try:
        d = Decimal(s)
        if neg:
            d = -abs(d)
        return d.quantize(Decimal("0.01")), drcr
    except InvalidOperation:
        return None, drcr


def parse_decimal(val: Any) -> Optional[Decimal]:
    d, _ = parse_decimal_with_drcr(val)
    return d


def _pad_time(t_str: str) -> Optional[str]:
    """Parse 24-hour or 12-hour AM/PM time strings to canonical HH:MM:SS."""
    t_str = t_str.strip()
    if not t_str or t_str.lower() in {"::", "-", "none", "null"}:
        return None
    m = re.match(r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.\d+)?\s*(am|pm|a\.m\.|p\.m\.)?$", t_str, re.IGNORECASE)
    if not m:
        # Try extracting time substring with AM/PM inside a larger string
        m = re.search(r"(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?(?:\.\d+)?\s*(am|pm)\b", t_str, re.IGNORECASE)
    if m:
        hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        ampm = (m.group(4) or "").replace(".", "").lower()
        if ampm:
            if not (1 <= hh <= 12 and 0 <= mm <= 59 and 0 <= ss <= 59):
                return None
            if ampm == "pm" and hh != 12:
                hh += 12
            elif ampm == "am" and hh == 12:
                hh = 0
            return f"{hh:02d}:{mm:02d}:{ss:02d}"
        if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
            return f"{hh:02d}:{mm:02d}:{ss:02d}"
    return None


def infer_date_order(sample_values: Sequence[Any]) -> str:
    """Scan sample dates in a column to infer MDY vs DMY (default Indian DMY when ambiguous)."""
    dmy_votes = 0
    mdy_votes = 0
    for val in sample_values[:150]:
        if val is None or isinstance(val, (dt.datetime, dt.date)):
            continue
        s = str(val).strip()
        m = re.match(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", s)
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12 and b <= 12:
            dmy_votes += 1
        elif b > 12 and a <= 12:
            mdy_votes += 1
    return "MDY" if mdy_votes > dmy_votes else "DMY"


def _apply_tz_to_ist(d_part: str, t_part: str, tz_str: str) -> str:
    """Convert YYYY-MM-DD HH:MM:SS + tz_str (Z, UTC, GMT, +HH:MM, -HHMM) to IST."""
    base = dt.datetime.strptime(f"{d_part} {t_part}", "%Y-%m-%d %H:%M:%S")
    tz_clean = tz_str.strip().upper()
    if tz_clean in {"Z", "UTC", "GMT"}:
        src_tz = dt.timezone.utc
    else:
        m = re.match(r"^([+-])(\d{2}):?(\d{2})$", tz_clean)
        if not m:
            return f"{d_part} {t_part}"
        sign = 1 if m.group(1) == "+" else -1
        src_tz = dt.timezone(sign * dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
    return base.replace(tzinfo=src_tz).astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M:%S")


def parse_datetime_ist(date_val: Any, time_val: Any = None, date_order: str = "DMY") -> Optional[str]:
    """Normalize diverse date/datetime + optional time values to IST ISO YYYY-MM-DD[ HH:MM:SS]."""
    d_part: Optional[str] = None
    t_part: Optional[str] = None
    tz_part: Optional[str] = None

    if isinstance(date_val, dt.datetime):
        if date_val.tzinfo is not None:
            return date_val.astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M:%S")
        d_part = date_val.strftime("%Y-%m-%d")
        if time_val is None and (date_val.hour or date_val.minute or date_val.second):
            t_part = date_val.strftime("%H:%M:%S")
    elif isinstance(date_val, dt.date):
        d_part = date_val.strftime("%Y-%m-%d")
    elif date_val is not None:
        sci = _sci_or_float_to_int_str(date_val)
        s = sci if (sci is not None and len(sci) in (10, 13)) else str(date_val).strip()
        if not s or s.lower() in {"none", "null", "nan", "-"}:
            return None
        # Epoch seconds (10 digits) or milliseconds (13 digits)
        if re.fullmatch(r"\d{13}", s):
            try:
                return dt.datetime.fromtimestamp(int(s) / 1000.0, IST_TZ).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
        if re.fullmatch(r"\d{10}", s):
            try:
                return dt.datetime.fromtimestamp(int(s), IST_TZ).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
        # Fast ISO path: YYYY[-/]MM[-/]DD[T ]HH:MM:SS[.fff][ AM/PM][Z|+/-HH:MM|UTC]
        m_iso = re.match(
            r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})"
            r"(?:[T\s]+(\d{1,2}:\d{1,2}(?::\d{1,2})?(?:\.\d+)?(?:\s*(?:am|pm|a\.m\.|p\.m\.))?))?"
            r"\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?",
            s,
            re.IGNORECASE,
        )
        if m_iso:
            yr_i, mo_i, dy_i = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            try:
                dt.date(yr_i, mo_i, dy_i)
            except ValueError:
                return None
            d_part = f"{yr_i:04d}-{mo_i:02d}-{dy_i:02d}"
            if m_iso.group(4):
                t_part = _pad_time(m_iso.group(4))
                if t_part is None:
                    return None
            if m_iso.group(5):
                tz_part = m_iso.group(5)
        else:
            # Split two OCR-concatenated DD/MM/YY dates without whitespace (e.g., "07/04/2507/04/25" -> "07/04/25")
            m_concat = re.match(
                r"^(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2})(?=\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}(?:\b|$))",
                s,
            )
            dmy_target = m_concat.group(1) if m_concat else s
            # DD/MM/YYYY or MM/DD/YYYY with optional time + AM/PM + TZ
            m_dmy = re.match(
                r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})"
                r"(?:[T,\s]+(\d{1,2}:\d{1,2}(?::\d{1,2})?(?:\.\d+)?(?:\s*(?:am|pm|a\.m\.|p\.m\.))?))?"
                r"\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?",
                dmy_target,
                re.IGNORECASE,
            )
            if m_dmy:
                p1, p2, yr = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
                if yr < 100:
                    yr += 2000 if yr < 70 else 1900
                if yr < 1970 or yr > 2100:
                    return None
                if date_order == "MDY":
                    mon, day = p1, p2
                    if mon > 12 and day <= 12:
                        day, mon = mon, day
                else:
                    day, mon = p1, p2
                    if mon > 12 and day <= 12:
                        day, mon = mon, day
                try:
                    dt.date(yr, mon, day)
                except ValueError:
                    return None
                d_part = f"{yr:04d}-{mon:02d}-{day:02d}"
                if m_dmy.group(4):
                    t_part = _pad_time(m_dmy.group(4))
                    if t_part is None:
                        return None
                if m_dmy.group(5):
                    tz_part = m_dmy.group(5)
            else:
                for fmt in (
                    "%d-%b-%Y %I:%M:%S %p", "%d-%b-%Y %I:%M %p", "%d-%b-%Y %H:%M:%S",
                    "%d %b %Y %I:%M:%S %p", "%d %b %Y %H:%M:%S",
                    "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %b %y", "%b %d, %Y", "%Y/%m/%d",
                ):
                    try:
                        parsed = dt.datetime.strptime(s[:26].strip(), fmt)
                        d_part = parsed.strftime("%Y-%m-%d")
                        if "%H" in fmt or "%I" in fmt:
                            t_part = parsed.strftime("%H:%M:%S")
                        break
                    except ValueError:
                        continue

    if time_val is not None:
        if isinstance(time_val, dt.time):
            t_part = time_val.strftime("%H:%M:%S")
        elif isinstance(time_val, dt.datetime):
            t_part = time_val.strftime("%H:%M:%S")
        else:
            ts_str = str(time_val).strip()
            tp = _pad_time(ts_str)
            if tp:
                t_part = tp
            m_tz = re.search(r"(Z|UTC|GMT|[+-]\d{2}:?\d{2})$", ts_str, re.IGNORECASE)
            if m_tz:
                tz_part = m_tz.group(1)

    if d_part and t_part:
        if tz_part:
            return _apply_tz_to_ist(d_part, t_part, tz_part)
        return f"{d_part} {t_part}"
    return d_part


def extract_bank_mode_and_ref(narration: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract payment mode (UPI/IMPS/NEFT/RTGS/ATM/...), NPCI/RBI UTR/RRN, and counterparty hint from narration."""
    if not narration:
        return None, None, None
    up = narration.upper()
    mode = None
    for m in ("UPI", "FTIMPS", "IMPS", "NEFT", "RTGS", "ATM", "POS", "NACH", "ECS", "CHEQUE", "CHQ", "CASH", "INB", "MB"):
        if re.search(rf"\b{m}\b", up) or f"{m}/" in up or f"{m}-" in up:
            if m == "CHQ":
                mode = "CHEQUE"
            elif m == "FTIMPS":
                mode = "IMPS"
            else:
                mode = m
            break
    utr = None
    # NPCI IMPS/UPI 12-digit RRN & RBI NEFT/RTGS 16-22 char UTR inside slash/hyphen bank narrations
    # e.g., IMPS/CR/631614209812/..., FTIMPS/IFO/510116913067/..., UPI/DR/510116913067/..., NEFT/HDFC123456789012/...
    m_slash = re.search(
        r"(?:FTIMPS|IMPS|UPI|NEFT|RTGS|NACH)[/\-](?:[A-Z0-9]{1,8}[/\-])?(\d{12,18}|[A-Z]{4}[A-Z0-9]{12,18})",
        up,
    )
    if m_slash:
        utr = m_slash.group(1)
    if not utr:
        m_lbl = re.search(r"\b(?:UTR|RRN|REF(?:\s*NO\.?)?)[:/\-\s#]+([A-Z0-9]{10,22})\b", up)
        if m_lbl:
            utr = m_lbl.group(1)
    if not utr:
        m_utr = re.search(r"\b((?:FTIMPS|IMPS|UPI|NEFT|RTGS|UTR|REF|RRN)[A-Z0-9\-]{6,28})\b", up)
        if m_utr:
            utr = m_utr.group(1)
    if not utr and mode in {"NEFT", "RTGS"}:
        m_rbi = re.search(r"\b([A-Z]{4}[A-Z0-9]\d{11,17})\b", up)
        if m_rbi:
            utr = m_rbi.group(1)
    if not utr and mode in {"IMPS", "UPI"}:
        m_rrn = re.search(r"(?<!\d)(\d{12})(?!\d)", up)
        if m_rrn:
            utr = m_rrn.group(1)
    cp = None
    m_upi = re.search(r"([a-zA-Z0-9._\-]+@[a-zA-Z0-9._\-]+)", narration)
    if m_upi:
        cp = m_upi.group(1)
    else:
        m_acct = re.search(r"IMPS/P2A/(\d{9,18})", up)
        if m_acct:
            cp = m_acct.group(1)
    return mode, utr, cp


# ---------------------------------------------------------------------------
# Universal Tabular File Readers (CSV / TSV / XLSX / XLS / HTML-XLS / ODS)
# ---------------------------------------------------------------------------
def _count_delim_outside_quotes(line: str, delim: str) -> int:
    in_q = False
    cnt = 0
    for ch in line:
        if ch == '"':
            in_q = not in_q
        elif ch == delim and not in_q:
            cnt += 1
    return cnt


def _detect_csv_encoding_and_delimiter(path: Path) -> Tuple[str, str]:
    raw = path.read_bytes()[:65536]
    encoding = "utf-8-sig"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        encoding = "utf-16"
        sample = raw.decode("utf-16", errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
        sample = raw.decode("utf-8-sig", errors="replace")
    elif b"\x00" in raw[:200]:
        # BOM-less UTF-16 heuristic
        even_nulls = sum(1 for i in range(0, min(len(raw), 200), 2) if raw[i] == 0)
        odd_nulls = sum(1 for i in range(1, min(len(raw), 200), 2) if raw[i] == 0)
        encoding = "utf-16-le" if odd_nulls > even_nulls else "utf-16-be"
        sample = raw.decode(encoding, errors="replace")
    else:
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                sample = raw.decode(enc)
                encoding = enc
                break
            except UnicodeDecodeError:
                continue
        else:
            sample = raw.decode("latin-1", errors="replace")
            encoding = "latin-1"

    lines = [ln for ln in sample.splitlines()[:25] if ln.strip()]
    best_delim = ","
    best_score = -1.0
    for delim in (",", "\t", "|", ";"):
        counts = [_count_delim_outside_quotes(ln, delim) for ln in lines]
        pos = [c for c in counts if c > 0]
        if not pos:
            continue
        # Favor delimiters that appear consistently across lines with low variance
        mean_c = sum(pos) / len(pos)
        var = sum((c - mean_c) ** 2 for c in pos) / len(pos)
        consistency = len(pos) / max(len(lines), 1)
        score = (len(pos) * 10.0 + sum(pos)) * consistency / (1.0 + var)
        if score > best_score:
            best_score = score
            best_delim = delim

    # csv.Sniffer fallback if no clear winner
    if best_score <= 0 and lines:
        try:
            dialect = csv.Sniffer().sniff("\n".join(lines[:10]), delimiters=",\t|;")
            best_delim = dialect.delimiter
        except Exception:
            pass
    return encoding, best_delim


class _SimpleHTMLTableParser(HTMLParser):
    """Stdlib HTML table extractor fallback when BeautifulSoup is unavailable."""
    def __init__(self) -> None:
        super().__init__()
        self.tables: List[List[List[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cur_table: List[List[str]] = []
        self._cur_row: List[str] = []
        self._cur_cell: List[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        t = tag.lower()
        if t == "table":
            self._in_table = True
            self._cur_table = []
        elif t == "tr" and self._in_table:
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._cur_row.append("".join(self._cur_cell).strip())
        elif t == "tr" and self._in_row:
            self._in_row = False
            if self._cur_row:
                self._cur_table.append(self._cur_row)
        elif t == "table" and self._in_table:
            self._in_table = False
            if self._cur_table:
                self.tables.append(self._cur_table)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cur_cell.append(data)


def _is_html_fake_xls(path: Path) -> bool:
    head = path.read_bytes()[:2048].lstrip().lower()
    return any(tok in head for tok in (b"<html", b"<table", b"<!doctype", b"<meta", b"<tr"))


def _iter_html_tables(path: Path) -> Iterable[Tuple[str, Iterable[Tuple[int, List[Any]]]]]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    tables: List[List[List[str]]] = []
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text, "html.parser")
        for tbl in soup.find_all("table"):
            rows = []
            for tr in tbl.find_all("tr"):
                cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
                if cells:
                    rows.append(cells)
            if rows:
                tables.append(rows)
    except Exception:
        parser = _SimpleHTMLTableParser()
        parser.feed(text)
        tables = parser.tables

    for idx, tbl in enumerate(tables, 1):
        def _rows(t=tbl):
            for rno, r in enumerate(t, 1):
                yield rno, r
        yield f"HTML_Table_{idx}", _rows()


def _iter_ods_sheets(path: Path) -> Iterable[Tuple[str, Iterable[Tuple[int, List[Any]]]]]:
    """Native stdlib ODS reader via zipfile + xml.etree.ElementTree (zero external dependencies)."""
    NS_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    NS_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    NS_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"

    with zipfile.ZipFile(path, "r") as zf:
        if "content.xml" not in zf.namelist():
            return
        xml_bytes = zf.read("content.xml")

    root = ET.fromstring(xml_bytes)
    sheets: List[Tuple[str, List[List[str]]]] = []
    for table in root.iter(f"{NS_TABLE}table"):
        name = table.attrib.get(f"{NS_TABLE}name") or f"Sheet_{len(sheets) + 1}"
        rows_out: List[List[str]] = []
        for tr in table.findall(f"{NS_TABLE}table-row"):
            row_repeat = int(tr.attrib.get(f"{NS_TABLE}number-rows-repeated", "1"))
            cells: List[str] = []
            for tc in tr.findall(f"{NS_TABLE}table-cell"):
                col_repeat = int(tc.attrib.get(f"{NS_TABLE}number-columns-repeated", "1"))
                # Prefer office:value for numeric/date cells when text is empty, else join text:p
                p_texts = ["".join(p.itertext()) for p in tc.findall(f"{NS_TEXT}p")]
                val = "\n".join(p_texts).strip()
                if not val:
                    val = tc.attrib.get(f"{NS_OFFICE}value", "") or tc.attrib.get(f"{NS_OFFICE}date-value", "")
                # Cap huge trailing empty repeated columns
                if not val and col_repeat > 50:
                    continue
                cells.extend([val] * min(col_repeat, 200))
            while cells and cells[-1] == "":
                cells.pop()
            if not cells and row_repeat > 10:
                continue
            for _ in range(min(row_repeat, 500)):
                rows_out.append(list(cells))
        sheets.append((name, rows_out))

    for name, rows in sheets:
        def _ods_rows(rlist=rows):
            for rno, r in enumerate(rlist, 1):
                yield rno, r
        yield name, _ods_rows()


def _is_ole2_encrypted_xlsx(path: Path) -> bool:
    """Detect password-protected XLSX (stored as OLE2 compound file with EncryptedPackage)."""
    head = path.read_bytes()[:8]
    return head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _decrypt_office_file(path: Path, password: Optional[str]) -> io.BytesIO:
    if not password:
        raise PasswordProtectedError(f"{path.name} is password-protected; supply --password to decrypt")
    try:
        import msoffcrypto  # type: ignore
    except ImportError as exc:
        raise PasswordProtectedError(
            f"{path.name} is password-protected and msoffcrypto-tool is not installed"
        ) from exc
    buf = io.BytesIO()
    with open(path, "rb") as f:
        of = msoffcrypto.OfficeFile(f)
        of.load_key(password=password)
        of.decrypt(buf)
    buf.seek(0)
    return buf


def iter_tabular_sheets(
    path: Path,
    password: Optional[str] = None,
) -> Iterable[Tuple[str, Iterable[Tuple[int, List[Any]]]]]:
    """Yield (sheet_name, iterable of (1-based row_no, cells)) for CSV/TSV/XLSX/XLS/HTML-XLS/ODS."""
    ext = path.suffix.lower()
    if ext in {".csv", ".tsv"}:
        enc, delim = _detect_csv_encoding_and_delimiter(path)
        if ext == ".tsv":
            delim = "\t"
        def _csv_rows():
            with open(path, "r", encoding=enc, errors="replace", newline="") as f:
                reader = csv.reader(f, delimiter=delim)
                for rno, row in enumerate(reader, 1):
                    yield rno, row
        yield "CSV", _csv_rows()
    elif ext == ".xlsx":
        import openpyxl
        src: Any = path
        if _is_ole2_encrypted_xlsx(path):
            src = _decrypt_office_file(path, password)
        wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                # Official openpyxl fix for portal exports missing <dimension> tags
                ws.reset_dimensions()
                def _xlsx_rows(sheet=ws):
                    for rno, row in enumerate(sheet.iter_rows(values_only=True), 1):
                        yield rno, list(row)
                yield name, _xlsx_rows()
        finally:
            wb.close()
    elif ext == ".xls":
        if _is_html_fake_xls(path):
            yield from _iter_html_tables(path)
            return
        import xlrd
        try:
            wb = xlrd.open_workbook(str(path))
        except xlrd.biffh.XLRDError as e:
            if "encrypted" in str(e).lower():
                dec_buf = _decrypt_office_file(path, password)
                wb = xlrd.open_workbook(file_contents=dec_buf.read())
            else:
                raise
        for name in wb.sheet_names():
            sh = wb.sheet_by_name(name)
            def _xls_rows(sheet=sh, datemode=wb.datemode):
                for ridx in range(sheet.nrows):
                    vals = []
                    for cidx in range(sheet.ncols):
                        cell = sheet.cell(ridx, cidx)
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            try:
                                vals.append(xlrd.xldate_as_datetime(cell.value, datemode))
                            except Exception:
                                vals.append(cell.value)
                        else:
                            vals.append(cell.value)
                    yield ridx + 1, vals
            yield name, _xls_rows()
    elif ext == ".ods":
        yield from _iter_ods_sheets(path)


def _peek_first_rows(path: Path, max_rows: int = 35, password: Optional[str] = None) -> List[Tuple[int, List[Any]]]:
    rows: List[Tuple[int, List[Any]]] = []
    for _, row_iter in iter_tabular_sheets(path, password=password):
        for rno, row in row_iter:
            rows.append((rno, row))
            if len(rows) >= max_rows:
                break
        if rows:
            break
    return rows


# ---------------------------------------------------------------------------
# Universal Header-Row Scoring & Record-Type Classifier
# ---------------------------------------------------------------------------
def _map_row_to_schema(row: Sequence[Any], schema: Dict[str, List[str]]) -> Tuple[Dict[str, int], int]:
    """Match a candidate header row against a record schema's synonyms."""
    mapping: Dict[str, int] = {}
    score = 0
    for idx, cell in enumerate(row):
        norm = _norm_col(cell)
        if not norm or len(norm) > 64:
            continue
        best_field = None
        best_pts = 0
        for field, syns in schema.items():
            if field in mapping:
                continue
            for syn in syns:
                if norm == syn:
                    pts = 4
                elif len(syn) >= 4 and (syn in norm or norm in syn):
                    pts = 2
                else:
                    pts = 0
                if pts > best_pts:
                    best_pts = pts
                    best_field = field
        if best_field and best_pts > 0:
            mapping[best_field] = idx
            score += best_pts
    return mapping, score


def detect_header_and_type(
    sample_rows: List[Tuple[int, List[Any]]],
    forced_type: Optional[str] = None,
) -> Tuple[str, Optional[int], Dict[str, int]]:
    """
    Score first ~35 rows across CDR, IPDR, CAF, BANK_STATEMENT, CELL_TOWER, and NCRP_TRAIL schemas.
    Returns (record_type, 1-based header_row_no, col_map).
    """
    candidate_types = [forced_type] if forced_type in RECORD_SCHEMAS else list(RECORD_SCHEMAS.keys())
    best_type = "OTHER"
    best_rno: Optional[int] = None
    best_map: Dict[str, int] = {}
    best_score = 0

    for rno, row in sample_rows:
        non_empty = [c for c in row if c is not None and str(c).strip() != ""]
        if len(non_empty) < 3:
            continue
        for rtype in candidate_types:
            col_map, raw_score = _map_row_to_schema(row, RECORD_SCHEMAS[rtype])
            sig_hits = len(set(col_map.keys()) & SIGNATURE_FIELDS[rtype])
            if len(col_map) < 2 or sig_hits < 1:
                continue
            total_score = raw_score + sig_hits * 2

            if rtype == "CDR" and not (
                ("calling" in col_map and "called" in col_map)
                or (("calling" in col_map or "called" in col_map) and ({"duration", "imei", "cell_id"} & set(col_map)))
            ):
                continue
            if rtype == "IPDR" and not ({"source_ip", "public_ip", "dest_ip"} & set(col_map)):
                continue
            if rtype == "CAF" and not (
                "mobile" in col_map and len({"subscriber_name", "address", "dob", "sim_iccid", "id_number", "activation_date", "father_spouse_name"} & set(col_map)) >= 2
            ):
                continue
            if rtype == "BANK_STATEMENT" and not (
                ({"debit", "credit", "amount"} & set(col_map))
                and ({"narration", "balance", "account_no", "counterparty_account", "utr_ref"} & set(col_map))
            ):
                continue
            if rtype == "CELL_TOWER" and not (
                ("lat" in col_map and "lon" in col_map)
                and ({"cell_id", "ci", "lac"} & set(col_map))
            ):
                continue
            if rtype == "NCRP_TRAIL":
                ncrp_sigs = len({"ack_no", "layer", "disputed_amount", "hold_amount", "action_taken"} & set(col_map))
                if ncrp_sigs < 2:
                    continue
                total_score += 6  # Prefer NCRP_TRAIL over generic BANK_STATEMENT when NCRP signature columns match

            if total_score > best_score:
                best_score = total_score
                best_type = rtype
                best_rno = rno
                best_map = col_map

    return best_type, best_rno, best_map


# ---------------------------------------------------------------------------
# PDF Inspection, CAF Text-Layer PDF & Digital/Scanned PDF Table Parser
# ---------------------------------------------------------------------------
def inspect_pdf(path: Path) -> Tuple[str, str, str]:
    """Return (file_type: NATIVE_PDF|SCANNED_PDF|UNSUPPORTED, record_type, note).
    Inspects ALL pages (fast PyMuPDF text check, pdfplumber fallback) so mixed PDFs
    containing digital cover pages plus scanned interior/trailing pages are ALWAYS flagged
    as requiring explicit IO OCR confirmation (FR-6.2).
    """
    try:
        page_texts: List[str] = []
        scanned_pages: List[int] = []
        try:
            import fitz  # PyMuPDF: fast full-document text + raster coverage check (<15ms even for 100+ pages)
            doc = fitz.open(str(path))
            try:
                for i, p in enumerate(doc):
                    txt = (p.get_text("text") or "").strip()
                    page_texts.append(txt)
                    rect = p.rect
                    page_area = max(float(rect.width * rect.height), 1.0)
                    img_area = 0.0
                    try:
                        for info in p.get_image_info(xrefs=True) or []:
                            bbox = info.get("bbox")
                            if bbox:
                                ir = fitz.Rect(bbox) & rect
                                if not ir.is_empty:
                                    img_area += float(ir.width * ir.height)
                    except Exception:
                        pass
                    img_cov = min(1.0, img_area / page_area)
                    readable_chars = len(re.findall(r"[A-Za-z0-9\u0B80-\u0BFF]", txt))
                    bad_chars = sum(
                        1 for ch in txt
                        if ch == "\ufffd" or (0xE000 <= ord(ch) <= 0xF8FF) or (ord(ch) < 32 and ch not in "\n\r\t")
                    )
                    gibberish_ratio = (bad_chars / max(len(txt), 1)) if txt else 0.0
                    _iso_or_dmy = r"\b(?:\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{4}[-/]\d{1,2}[-/]\d{1,2})\b"
                    has_native_ledger_rows = (
                        len(re.findall(_iso_or_dmy, txt)) >= 3
                        and len(re.findall(r"\b\d[\d,]*\.\d{2}\b", txt)) >= 3
                    )
                    # Exact shared classification rules with extract_pdf.py:
                    # Native digital pages with background watermarks/images AND >=3 ledger date+amount rows stay NATIVE_PDF;
                    # scanned/stamped/garbled raster pages route to OCR.
                    if (
                        readable_chars < 30
                        or (
                            img_cov >= 0.50
                            and (
                                gibberish_ratio > 0.25
                                or (
                                    not has_native_ledger_rows
                                    and (
                                        readable_chars < 650
                                        or (img_cov >= 0.65 and len(re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", txt)) < 3)
                                    )
                                )
                            )
                        )
                    ):
                        scanned_pages.append(i + 1)
            finally:
                doc.close()
        except Exception:
            import pdfplumber
            with pdfplumber.open(str(path)) as pdf:
                for i, p in enumerate(pdf.pages):
                    txt = (p.extract_text() or "").strip()
                    page_texts.append(txt)
                    if len(txt) < 30:
                        scanned_pages.append(i + 1)

        n_pages = len(page_texts)
        if n_pages == 0:
            return "UNSUPPORTED", "OTHER", "Empty PDF (0 pages)"
        sample_text = "\n".join(t for t in page_texts[:5] if t)
        low = sample_text.lower()

        # Classify record type from selectable text (if any) + filename fallback
        caf_hits = sum(1 for k in ("customer application form", "subscriber name", "iccid", "sim number", "father", "activation date", "circle", "imei") if k in low)
        bank_hits = sum(1 for k in ("statement of account", "account statement", "opening balance", "closing balance", "withdrawal", "deposit", "debit", "credit", "ifsc", "narration") if k in low)
        cdr_hits = sum(1 for k in ("call detail record", "a-party", "b-party", "calling number", "called number", "cell id", "duration") if k in low)
        ipdr_hits = sum(1 for k in ("ipdr", "public ip", "source ip", "translated ip", "source port", "session start", "cgnat") if k in low)
        ncrp_hits = sum(1 for k in ("acknowledgement no", "disputed amount", "put on hold", "layer", "1930", "ncrp") if k in low)

        if ncrp_hits >= 3:
            rtype = "NCRP_TRAIL"
        elif ipdr_hits >= 3:
            rtype = "IPDR"
        elif caf_hits >= 3 and caf_hits >= bank_hits:
            rtype = "CAF"
        elif bank_hits >= 2:
            rtype = "BANK_STATEMENT"
        elif cdr_hits >= 2:
            rtype = "CDR"
        else:
            fn = path.name.lower()
            if any(k in fn for k in ("caf", "kyc", "subscriber")):
                rtype = "CAF"
            elif any(k in fn for k in ("cdr", "call")):
                rtype = "CDR"
            elif any(k in fn for k in ("ipdr", "nat", "cgnat")):
                rtype = "IPDR"
            elif any(k in fn for k in ("bank", "stmt", "statement", "ledger", "kvb", "hdfc", "sbi", "icici", "axis", "fed")):
                rtype = "BANK_STATEMENT"
            else:
                rtype = "OTHER"

        if scanned_pages:
            if len(scanned_pages) == n_pages:
                return "SCANNED_PDF", rtype, f"{n_pages} scanned page(s), needs OCR"
            return "SCANNED_PDF", rtype, f"Mixed PDF: {len(scanned_pages)}/{n_pages} scanned page(s), needs OCR (FR-6.2)"
        return "NATIVE_PDF", rtype, f"{n_pages} text page(s)"
    except Exception as e:
        return "UNSUPPORTED", "OTHER", f"Unreadable PDF: {e}"


CAF_PDF_PATTERNS: Dict[str, List[str]] = {
    "mobile": [r"(?:mobile\s*(?:no|number)|msisdn|telephone\s*no)\s*[:\-]\s*([+\d\-\s]{10,16})"],
    "subscriber_name": [r"(?:subscriber\s*name|customer\s*name|applicant\s*name|name)\s*[:\-]\s*([^\n\r|]{2,80})"],
    "father_spouse_name": [r"(?:father(?:'s)?|spouse|husband|father\s*/\s*spouse)\s*(?:name)?\s*[:\-]\s*([^\n\r|]{2,80})"],
    "dob": [r"(?:date\s*of\s*birth|d\.?o\.?b\.?)\s*[:\-]\s*([0-9A-Za-z/\-\s]{6,20})"],
    "address": [r"(?:permanent\s*address|local\s*address|residential\s*address|address)\s*[:\-]\s*([^\n\r]{5,180})"],
    "id_type": [r"(?:id\s*type|poi\s*type|proof\s*of\s*identity|document\s*type)\s*[:\-]\s*([^\n\r|]{2,40})"],
    "id_number": [r"(?:id\s*(?:no|number)|poi\s*(?:no|number)|document\s*(?:no|number)|aadhaar\s*no)\s*[:\-]\s*([A-Za-z0-9X\-\s]{4,30})"],
    "sim_iccid": [r"(?:sim\s*/?\s*iccid|iccid|sim\s*(?:no|number))\s*[:\-]\s*([A-Za-z0-9]{10,25})"],
    "imei_at_activation": [r"(?:imei\s*(?:at\s*activation)?|handset\s*imei)\s*[:\-]\s*(\d{14,17})"],
    "activation_date": [r"(?:activation\s*date|date\s*of\s*activation)\s*[:\-]\s*([0-9A-Za-z/\-\s]{6,20})"],
    "operator": [r"(?:operator|service\s*provider|tsp)\s*[:\-]\s*([^\n\r|]{2,40})"],
    "circle": [r"(?:circle|telecom\s*circle|lsa)\s*[:\-]\s*([^\n\r|]{2,40})"],
}


def _extract_caf_from_text(text: str, page_no: int) -> Optional[Dict[str, Any]]:
    rec: Dict[str, Any] = {"source_page": page_no}
    for field, pats in CAF_PDF_PATTERNS.items():
        for pat in pats:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                rec[field] = m.group(1).strip()
                break
    if rec.get("mobile") or rec.get("subscriber_name"):
        return rec
    return None


def parse_caf_text_pdf(
    path: Path,
    allow_ocr: bool = False,
    *,
    con: Any = None,
    file_id: Optional[int] = None,
    display_name: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    import pdfplumber
    records, rejected = [], []
    is_pg = con is not None and getattr(con, "backend", "") == "postgresql"
    with pdfplumber.open(str(path)) as pdf:
        raw_page_texts = [(pno, page.extract_text() or "") for pno, page in enumerate(pdf.pages, 1)]

    # Universal parallel OCR for multi-page scanned PDFs (official Tesseract OMP_THREAD_LIMIT=1 guidance)
    ocr_results: Dict[int, Tuple[str, Optional[float], str, str]] = {}
    scanned_pnos = [pno for pno, txt in raw_page_texts if not txt.strip() and allow_ocr]
    if len(scanned_pnos) >= 2:
        from concurrent.futures import ThreadPoolExecutor
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        max_w = _ocr_worker_count(len(scanned_pnos))
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            futs = {pool.submit(_ocr_pdf_page_auto, path, pno - 1, None): pno for pno in scanned_pnos}
            for fut, pno in futs.items():
                try:
                    ocr_results[pno] = fut.result()
                except Exception:
                    ocr_results[pno] = ("", None, "en", "error")
    elif len(scanned_pnos) == 1:
        pno = scanned_pnos[0]
        ocr_results[pno] = _ocr_pdf_page_auto(path, pno - 1, ocr_lang=None)

    for pno, text in raw_page_texts:
        if not text.strip() and allow_ocr:
            text, p_conf, p_lang, p_engine = ocr_results.get(pno, ("", None, "en", "error"))
            if is_pg and file_id is not None:
                needs_rev = bool(p_conf is None or p_conf < _ocr_conf_threshold())
                with con._con.cursor() as pg_cur:
                    pg_cur.execute(
                        """
                        INSERT INTO public.ocr_pages
                            (case_id, file_id, source_file, page_number, extract_label, ocr_engine,
                             languages, confidence_score, needs_review, extracted_text)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (file_id, page_number)
                        DO UPDATE SET ocr_engine = EXCLUDED.ocr_engine,
                                      languages = EXCLUDED.languages,
                                      confidence_score = EXCLUDED.confidence_score,
                                      needs_review = EXCLUDED.needs_review,
                                      extracted_text = EXCLUDED.extracted_text
                        """,
                        (
                            con.case_id,
                            file_id,
                            display_name or path.name,
                            pno,
                            "processed extract (OCR)",
                            p_engine,
                            p_lang,
                            p_conf,
                            needs_rev,
                            text or "",
                        ),
                    )
                con.commit()
        if not text.strip():
            rejected.append({"row": pno, "reason": "Empty text layer on CAF PDF page", "preview": ""})
            continue
        rec = _extract_caf_from_text(text, pno)
        if rec:
            records.append(rec)
        else:
            rejected.append({"row": pno, "reason": "No CAF subscriber fields detected on page", "preview": text[:120]})
    return records, rejected


_CACHED_OCR_LANG: Optional[str] = None
_CACHED_TESS_LANGS: Optional[set] = None
_CACHED_RAPIDOCR_ENGINE: Any = None
_RAPIDOCR_INIT_FAILED: bool = False


def _ocr_worker_count(n_items: int) -> int:
    """Compute bounded parallel worker count for multi-page/multi-file OCR."""
    env_w = os.environ.get("CYBERARC_OCR_WORKERS", "").strip()
    if env_w.isdigit() and int(env_w) >= 1:
        return max(1, min(int(env_w), n_items))
    cpus = os.cpu_count() or 2
    default_w = max(1, min(8, cpus // 2 if cpus >= 4 else cpus))
    return max(1, min(default_w, n_items))


def _installed_tesseract_langs() -> set:
    global _CACHED_TESS_LANGS
    if _CACHED_TESS_LANGS is not None:
        return _CACHED_TESS_LANGS
    langs: set = set()
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    try:
        import pytesseract  # type: ignore
        langs.update(pytesseract.get_languages(config="") or [])
    except Exception:
        pass
    # pytesseract.get_languages() strips subdirectory scripts like 'script/Tamil'; read CLI directly too.
    try:
        import subprocess
        out = subprocess.check_output(["tesseract", "--list-langs"], stderr=subprocess.STDOUT, text=True, timeout=5)
        for ln in out.splitlines():
            s = ln.strip()
            if s and not s.lower().startswith("list of available"):
                langs.add(s)
    except Exception:
        pass
    _CACHED_TESS_LANGS = langs
    return _CACHED_TESS_LANGS


def _preferred_tamil_tess_lang(avail: set) -> Optional[str]:
    """Official tessdata_best priority: script/Tamil (single bilingual Tamil+English model) > tam+eng > tam."""
    if "script/Tamil" in avail:
        return "script/Tamil"
    if "tam" in avail and "eng" in avail:
        return "tam+eng"
    if "tam" in avail:
        return "tam"
    return None


def _resolve_ocr_lang(explicit_lang: Optional[str] = None) -> str:
    """Resolve Tesseract language string using installed traineddata."""
    global _CACHED_OCR_LANG
    if explicit_lang and explicit_lang.lower() != "auto":
        return explicit_lang
    if _CACHED_OCR_LANG is not None:
        return _CACHED_OCR_LANG
    avail = _installed_tesseract_langs()
    tam_lang = _preferred_tamil_tess_lang(avail)
    if tam_lang:
        _CACHED_OCR_LANG = tam_lang
    elif "eng" in avail:
        _CACHED_OCR_LANG = "eng"
    else:
        _CACHED_OCR_LANG = "eng"
    return _CACHED_OCR_LANG


def _get_rapidocr_engine() -> Any:
    """Lazy-cached RapidOCR (PP-OCRv6 medium with fallback to default) with bounded ONNX threads."""
    global _CACHED_RAPIDOCR_ENGINE, _RAPIDOCR_INIT_FAILED
    if _CACHED_RAPIDOCR_ENGINE is not None:
        return _CACHED_RAPIDOCR_ENGINE
    if _RAPIDOCR_INIT_FAILED:
        return None
    try:
        from rapidocr import ModelType, OCRVersion, RapidOCR  # type: ignore
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        n_threads = min(2, max(1, os.cpu_count() or 2))
        try:
            _CACHED_RAPIDOCR_ENGINE = RapidOCR(params={
                "Global.text_score": 0.3,
                "Det.ocr_version": OCRVersion.PPOCRV6,
                "Det.model_type": ModelType.MEDIUM,
                "Cls.ocr_version": OCRVersion.PPOCRV5,
                "Cls.model_type": ModelType.MOBILE,
                "Rec.ocr_version": OCRVersion.PPOCRV6,
                "Rec.model_type": ModelType.MEDIUM,
                "EngineConfig.onnxruntime.intra_op_num_threads": n_threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            })
        except Exception:
            _CACHED_RAPIDOCR_ENGINE = RapidOCR(params={
                "Global.text_score": 0.3,
                "Det.model_type": ModelType.MEDIUM,
                "Rec.model_type": ModelType.MEDIUM,
                "EngineConfig.onnxruntime.intra_op_num_threads": n_threads,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            })
        return _CACHED_RAPIDOCR_ENGINE
    except Exception:
        _RAPIDOCR_INIT_FAILED = True
        return None


_PR_UVDOC_SESSION: Any = None
_PR_UVDOC_INP: Optional[str] = None
_PR_UVDOC_CHECKED = False


def _maybe_uvdoc_unwarp_pil(img: Any) -> Any:
    """Apply cached official UVDoc (uvdoc.onnx) ONLY on genuinely curved/tilted camera paper photos.

    Skips compact crops, flat scans, and dark-mode UI screenshots so crisp flat images are never blurred.
    """
    global _PR_UVDOC_SESSION, _PR_UVDOC_INP, _PR_UVDOC_CHECKED
    try:
        w, h = img.size
        if min(w, h) < 400:
            return img
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        from PIL import Image

        rgb = np.asarray(img.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        m = max(h, w)
        small = (
            cv2.resize(bgr, (max(1, int(w * 1000 / m)), max(1, int(h * 1000 / m))), interpolation=cv2.INTER_AREA)
            if m > 1000
            else bgr
        )
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        sh, sw = gray.shape
        rim = max(4, int(0.03 * min(sh, sw)))
        border_px = np.concatenate([
            gray[:rim, :].ravel(),
            gray[-rim:, :].ravel(),
            gray[:, :rim].ravel(),
            gray[:, -rim:].ravel(),
        ])
        center_med = float(np.median(gray[rim:-rim, rim:-rim]))
        needs_unwarp = False

        # 1. Dark camera background framing bright photographed paper
        if center_med >= 175.0:
            border_dark_frac = float(np.mean(border_px < min(155.0, center_med - 40.0)))
            if border_dark_frac > 0.20:
                needs_unwarp = True

        # 2. Strong illumination gradient across bright paper
        if not needs_unwarp and center_med >= 150.0:
            q1 = float(np.median(gray[: sh // 2, : sw // 2]))
            q2 = float(np.median(gray[: sh // 2, sw // 2 :]))
            q3 = float(np.median(gray[sh // 2 :, : sw // 2]))
            q4 = float(np.median(gray[sh // 2 :, sw // 2 :]))
            if (max(q1, q2, q3, q4) - min(q1, q2, q3, q4)) > 22.0:
                needs_unwarp = True

        # 3. Noticeable camera skew (>1.5 deg) on bright document pages
        if not needs_unwarp and center_med >= 150.0:
            edges = cv2.Canny(gray, 50, 150)
            lines = cv2.HoughLinesP(
                edges, 1, np.pi / 180.0, threshold=80, minLineLength=max(40, sw // 6), maxLineGap=10
            )
            if lines is not None and len(lines) >= 6:
                angles = []
                for ln in lines[:80]:
                    x1, y1, x2, y2 = ln.reshape(-1)[:4]
                    ang = abs(float(np.degrees(np.arctan2(y2 - y1, x2 - x1))))
                    if ang > 45:
                        ang = abs(90.0 - ang)
                    angles.append(ang)
                if angles and float(np.median(angles)) > 1.5:
                    needs_unwarp = True

        if not needs_unwarp:
            return img

        if not _PR_UVDOC_CHECKED:
            _PR_UVDOC_CHECKED = True
            cache_root = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
            for cand in (
                cache_root / "rapid_doc" / "models" / "uvdoc.onnx",
                Path.home() / ".cache" / "rapid_doc" / "models" / "uvdoc.onnx",
            ):
                if cand.is_file() and cand.stat().st_size > 100_000:
                    try:
                        import onnxruntime as ort  # type: ignore
                        so = ort.SessionOptions()
                        so.intra_op_num_threads = min(2, max(1, os.cpu_count() or 2))
                        so.inter_op_num_threads = 1
                        _PR_UVDOC_SESSION = ort.InferenceSession(
                            str(cand), sess_options=so, providers=["CPUExecutionProvider"]
                        )
                        _PR_UVDOC_INP = _PR_UVDOC_SESSION.get_inputs()[0].name
                    except Exception:
                        _PR_UVDOC_SESSION = None
                    break

        if _PR_UVDOC_SESSION is None or not _PR_UVDOC_INP:
            return img

        x = (bgr.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
        out = _PR_UVDOC_SESSION.run(None, {_PR_UVDOC_INP: x})[0]
        unwarped_bgr = np.clip(out[0].transpose(1, 2, 0) * 255.0, 0, 255).astype(np.uint8)
        return Image.fromarray(cv2.cvtColor(unwarped_bgr, cv2.COLOR_BGR2RGB))
    except Exception:
        return img


_PR_ORI_SESSION: Any = None
_PR_ORI_CHECKED = False


def _detect_neural_rotation_cw(img: Any) -> Optional[int]:
    """Use official RapidDoc/PaddleOCR PP-LCNet_x1_0_doc_ori (rapid_orientation.onnx) when cached.

    Returns CW degrees (0/90/180/270) needed to restore upright, or None if unavailable.
    """
    global _PR_ORI_SESSION, _PR_ORI_CHECKED
    w, h = img.size
    # Skip document-page orientation classifier on compact single/two-line strip crops
    if min(w, h) < 120:
        return 0
    if not _PR_ORI_CHECKED:
        _PR_ORI_CHECKED = True
        for cand in (
            Path.home() / ".cache" / "rapid_doc" / "models" / "rapid_orientation.onnx",
            Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "rapid_doc" / "models" / "rapid_orientation.onnx",
        ):
            if cand.is_file() and cand.stat().st_size > 100_000:
                try:
                    import onnxruntime as ort  # type: ignore

                    so = ort.SessionOptions()
                    so.intra_op_num_threads = 2
                    so.inter_op_num_threads = 1
                    _PR_ORI_SESSION = ort.InferenceSession(
                        str(cand), sess_options=so, providers=["CPUExecutionProvider"]
                    )
                    break
                except Exception:
                    _PR_ORI_SESSION = None
    if _PR_ORI_SESSION is None:
        return None
    try:
        import numpy as np  # type: ignore
        from PIL import Image

        im224 = img.convert("RGB").resize((224, 224), Image.Resampling.BILINEAR)
        arr = np.asarray(im224, dtype=np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        arr = ((arr - mean) / std).transpose(2, 0, 1)[None, ...]
        inp = _PR_ORI_SESSION.get_inputs()[0].name
        out = _PR_ORI_SESSION.run(None, {inp: arr})[0][0]
        if float(np.min(out)) < 0.0 or float(np.max(out)) > 1.01:
            ex = np.exp(out - np.max(out))
            probs = ex / np.sum(ex)
        else:
            probs = out
        idx = int(np.argmax(probs))
        pred_cw = (0, 90, 180, 270)[idx]
        if pred_cw in (90, 180, 270) and float(probs[idx]) >= 0.75:
            return (360 - pred_cw) % 360
        return 0
    except Exception:
        return None


def _prepare_compact_crop(img: Any, *, upscale_strips: bool = False) -> Any:
    """Official Tesseract ImproveQuality preprocessing for compact/cropped images:
    - Upscale low-height text strips (h < 96, w > h * 2) via Lanczos to ~96px for optimal LSTM x-height.
    - Add a clean 16px edge-matched border on compact crops (min(w, h) < 220) to prevent edge glyph clipping.
    """
    import numpy as np  # type: ignore
    from PIL import Image, ImageOps

    out = img.convert("RGB") if img.mode != "RGB" else img
    w, h = out.size
    if upscale_strips and h < 96 and w > h * 2.0:
        scale = min(3.0, 96.0 / float(max(1, h)))
        out = out.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        w, h = out.size
    if min(w, h) < 220:
        arr = np.asarray(out)
        edges = np.vstack([arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]])
        bg = tuple(int(v) for v in np.median(edges, axis=0))
        out = ImageOps.expand(out, border=16, fill=bg)
    return out


import threading

_PSI_SESSION: Any = None
_PSI_CFG: Optional[Dict[str, Any]] = None
_PSI_CHECKED = False
_PSI_LOCK = threading.Lock()


def _find_page_script_id_model() -> Optional[Tuple[Path, Path]]:
    """Locate official davanstrien/page-script-id ONNX model + config.json (Apache-2.0, 10.1 MB)."""
    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    dirs = [
        cache_root / "rapid_doc" / "models" / "page_script_id",
        Path.home() / ".cache" / "rapid_doc" / "models" / "page_script_id",
    ]
    for d in dirs:
        mp = d / "model.onnx"
        cp = d / "config.json"
        if mp.is_file() and mp.stat().st_size > 1_000_000 and cp.is_file():
            return mp, cp
    return None


def _detect_page_scripts_pil(img: Any) -> Optional[Dict[str, float]]:
    """Run official davanstrien/page-script-id ONNX classifier on a PIL Image (33 ms/page CPU).

    Follows official config.json + example.py preprocessing verbatim:
    - Greyscale; pad wide/compact crops onto a white square (--pad) before bilinear 640x640 resize.
    - Returns dict mapping ISO-15924 script code ('Taml', 'Latn', ...) -> calibrated probability.
    """
    global _PSI_SESSION, _PSI_CFG, _PSI_CHECKED
    if not _PSI_CHECKED:
        with _PSI_LOCK:
            if not _PSI_CHECKED:
                _PSI_CHECKED = True
                found = _find_page_script_id_model()
                if found is not None:
                    try:
                        import onnxruntime as ort  # type: ignore

                        mp, cp = found
                        cfg_all = json.loads(cp.read_text(encoding="utf-8"))
                        _PSI_CFG = cfg_all.get("inference") or {}
                        so = ort.SessionOptions()
                        so.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))
                        so.inter_op_num_threads = 1
                        _PSI_SESSION = ort.InferenceSession(
                            str(mp), sess_options=so, providers=["CPUExecutionProvider"]
                        )
                    except Exception:
                        _PSI_SESSION = None
                        _PSI_CFG = None
    if _PSI_SESSION is None or not _PSI_CFG:
        return None
    try:
        import numpy as np  # type: ignore
        from PIL import Image

        pil_g = img.convert("L")
        w, h = pil_g.size
        size = int(_PSI_CFG.get("input_size", 640))
        if (max(w, h) / max(1, min(w, h)) > 1.8) or (min(w, h) < 350):
            s = max(w, h)
            canvas = Image.new("L", (s, s), 255)
            canvas.paste(pil_g, ((s - w) // 2, (s - h) // 2))
            pil_g = canvas
        pil_g = pil_g.resize((size, size), Image.Resampling.BILINEAR)
        x = np.asarray(pil_g, dtype=np.float32)[None]
        out_name = str(_PSI_CFG.get("onnx_output_name", "probabilities"))
        in_name = str(_PSI_CFG.get("onnx_input_name", "grey"))
        probs = _PSI_SESSION.run([out_name], {in_name: x})[0][0]
        scripts = list(_PSI_CFG.get("scripts") or [])
        return {scripts[i]: float(probs[i]) for i in range(min(len(scripts), len(probs)))}
    except Exception:
        return None


def _doxapy_wolf_binarize_pil(pil_img: Any) -> Any:
    """Adaptive Wolf binarization via DoxaPy (C++ SIMD) for faded/shadowed low-confidence scans."""
    try:
        import doxapy  # type: ignore
        import numpy as np  # type: ignore
        from PIL import Image

        gray = np.array(pil_img.convert("L"), dtype=np.uint8, copy=True)
        h, w = gray.shape[:2]
        if min(h, w) < 20:
            return None
        win = int(min(75, max(15, (min(h, w) // 4) | 1)))
        binary = doxapy.to_binary(doxapy.Binarization.Algorithms.WOLF, gray, {"window": win, "k": 0.2})
        return Image.fromarray(np.asarray(binary, dtype=np.uint8))
    except Exception:
        return None


def _detect_osd_script_and_rotation(img: Any) -> Tuple[str, float, int, float]:
    """Run official Tesseract --psm 0 OSD (image_to_osd) with timeout to detect script and rotation.
    Returns (script_name, script_conf, rotate_deg, orientation_conf)."""
    avail = _installed_tesseract_langs()
    if "osd" not in avail:
        return "", 0.0, 0, 0.0
    try:
        import pytesseract  # type: ignore
        from PIL import Image
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        w, h = img.size
        # Official Tesseract docs: OSD needs multi-line text; skip OSD on tiny single-line crops
        if min(w, h) < 90:
            return "", 0.0, 0, 0.0
        max_side = max(w, h)
        probe = img
        if max_side > 1600:
            scale = 1600.0 / max_side
            probe = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
        osd = pytesseract.image_to_osd(probe, output_type=pytesseract.Output.DICT, timeout=10)
        script = str(osd.get("script") or "").strip()
        script_conf = float(osd.get("script_conf") or 0.0)
        rotate = int(osd.get("rotate") or 0)
        orient_conf = float(osd.get("orientation_conf") or 0.0)
        return script, script_conf, rotate, orient_conf
    except Exception:
        return "", 0.0, 0, 0.0


def _reconstruct_text_from_tess_data(data: Dict[str, Any]) -> Tuple[str, Optional[float]]:
    """Single-pass reconstruction of lines + mean confidence from pytesseract.image_to_data."""
    import unicodedata

    texts = data.get("text") or []
    confs_raw = data.get("conf") or []
    blocks = data.get("block_num") or []
    pars = data.get("par_num") or []
    lines = data.get("line_num") or []

    confs: List[float] = []
    line_groups: Dict[Tuple[int, int, int], List[str]] = {}
    line_order: List[Tuple[int, int, int]] = []
    for i in range(len(texts)):
        word = str(texts[i] or "").strip()
        c_raw = confs_raw[i] if i < len(confs_raw) else -1
        try:
            c_val = float(c_raw)
        except Exception:
            c_val = -1.0
        if word:
            if c_val >= 0.0:
                confs.append(c_val)
            key = (
                int(blocks[i]) if i < len(blocks) else 0,
                int(pars[i]) if i < len(pars) else 0,
                int(lines[i]) if i < len(lines) else 0,
            )
            if key not in line_groups:
                line_groups[key] = []
                line_order.append(key)
            line_groups[key].append(word)

    out_lines: List[str] = []
    prev_bp: Optional[Tuple[int, int]] = None
    for key in line_order:
        bp = (key[0], key[1])
        if prev_bp is not None and bp != prev_bp:
            out_lines.append("")
        out_lines.append(" ".join(line_groups[key]))
        prev_bp = bp

    text = unicodedata.normalize("NFC", "\n".join(out_lines))
    text = text.replace("\u200c", "").replace("\u200d", "")
    conf_val = round(sum(confs) / len(confs), 2) if confs else None
    return text, conf_val


def _run_tesseract_pil(
    oriented: Any,
    lang: str,
    *,
    timeout: float = 30.0,
    psm: Optional[int] = None,
) -> Tuple[str, Optional[float]]:
    """Single-pass Tesseract OCR via image_to_data with OMP_THREAD_LIMIT=1 and mandatory timeout."""
    import pytesseract  # type: ignore

    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    w, h = oriented.size
    eff_psm = psm
    if eff_psm is None:
        # Official Tesseract ImproveQuality guidance: compact single-line/strip crops use --psm 6
        eff_psm = 6 if (h < 140 and w > h * 2.5) else 3
    img_tess = _prepare_compact_crop(oriented, upscale_strips=True)
    cfg = f"--oem 1 --psm {eff_psm}"
    try:
        data = pytesseract.image_to_data(
            img_tess,
            lang=lang,
            config=cfg,
            output_type=pytesseract.Output.DICT,
            timeout=timeout,
        )
        text, conf_val = _reconstruct_text_from_tess_data(data)
        if not text.strip() and eff_psm == 3:
            data2 = pytesseract.image_to_data(
                img_tess,
                lang=lang,
                config="--oem 1 --psm 6",
                output_type=pytesseract.Output.DICT,
                timeout=timeout,
            )
            text, conf_val = _reconstruct_text_from_tess_data(data2)
            eff_psm = 6

        # Adaptive binarization retry on low-confidence/shadowed/faded scans:
        # 1) DoxaPy Wolf (C++ SIMD, preserves faded ink where Sauvola collapses to 0 words)
        # 2) Official Tesseract 5.5 Sauvola (-c thresholding_method=2) if still low confidence
        if (not text.strip()) or (conf_val is not None and conf_val < 72.0):
            wolf_img = _doxapy_wolf_binarize_pil(img_tess)
            if wolf_img is not None:
                try:
                    data_w = pytesseract.image_to_data(
                        wolf_img,
                        lang=lang,
                        config=f"--oem 1 --psm {eff_psm}",
                        output_type=pytesseract.Output.DICT,
                        timeout=timeout,
                    )
                    txt_w, conf_w = _reconstruct_text_from_tess_data(data_w)
                    if txt_w.strip():
                        if (not text.strip()) or (
                            conf_w is not None and (conf_val is None or conf_w > conf_val + 1.0)
                        ):
                            text, conf_val = txt_w, conf_w
                except Exception:
                    pass
        if (not text.strip()) or (conf_val is not None and conf_val < 72.0):
            try:
                data_s = pytesseract.image_to_data(
                    img_tess,
                    lang=lang,
                    config=f"--oem 1 --psm {eff_psm} -c thresholding_method=2",
                    output_type=pytesseract.Output.DICT,
                    timeout=timeout,
                )
                txt_s, conf_s = _reconstruct_text_from_tess_data(data_s)
                if txt_s.strip():
                    if (not text.strip()) or (
                        conf_s is not None and (conf_val is None or conf_s > conf_val + 1.0)
                    ):
                        text, conf_val = txt_s, conf_s
            except Exception:
                pass
        return text, conf_val
    except Exception:
        return "", None


def _looks_like_clean_latin_text(text: str, conf: Optional[float]) -> bool:
    """Universal check: True when RapidOCR output is high-confidence readable Latin/numeric prose."""
    if not text or not text.strip():
        return False
    if conf is not None and conf < 78.0:
        return False
    tokens = [tok for tok in re.split(r"\s+", text.strip()) if tok]
    if not tokens:
        return False
    # Count normal alphabetic/numeric words (>=2 chars, mostly ASCII letters/digits/basic punct)
    normal_words = 0
    for tok in tokens:
        cleaned = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9]+$", "", tok)
        if len(cleaned) >= 2 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9'&.,:/%-]*", cleaned):
            # Reject runs of random mixed symbols/caps like "J|e|L" or "1l0O"
            if re.search(r"[A-Za-z]{2,}", cleaned) or re.fullmatch(r"\d+(?:[.,:/%-]\d+)*", cleaned):
                normal_words += 1
    ratio = normal_words / max(1, len(tokens))
    # Short text needs high cleanliness; full pages need >=65% normal Latin/numeric words
    return ratio >= 0.72 if len(tokens) < 12 else ratio >= 0.65


def _has_genuine_tamil_text(text: str, conf: Optional[float]) -> bool:
    """Universal script check: True when Tamil OCR produced genuine Tamil Unicode words."""
    if not text or not text.strip():
        return False
    non_space = re.sub(r"\s+", "", text)
    if not non_space:
        return False
    tamil_chars = re.findall(r"[\u0B80-\u0BFF]", non_space)
    tamil_words = re.findall(r"[\u0B80-\u0BFF]{2,}", text)
    if len(tamil_chars) < 3 or len(tamil_words) < 1:
        return False
    tamil_ratio = len(tamil_chars) / max(1, len(non_space))
    if tamil_ratio >= 0.20:
        return True
    if len(tamil_words) >= 2 and (conf is None or conf >= 45.0):
        return True
    return False


def _vlm_fallback_ocr_pil(
    oriented: Any,
    ocr_lang: Optional[str] = None,
) -> Tuple[str, Optional[float]]:
    """Optional universal low-confidence Vision LLM fallback (e.g. local Muse Glimmer 1.5 Q8_0).

    Activates ONLY when CYBERARC_VLM_FALLBACK_URL is explicitly configured and reachable.
    """
    vlm_url = os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip()
    if not vlm_url:
        return "", None
    try:
        import base64
        import io
        import urllib.request
        import unicodedata
        from PIL import Image

        img_send = oriented.convert("RGB") if oriented.mode != "RGB" else oriented
        w, h = img_send.size
        max_side = int(os.environ.get("CYBERARC_VLM_MAX_DIM", "2048") or "2048")
        if max(w, h) > max_side:
            sc = max_side / float(max(w, h))
            img_send = img_send.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img_send.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        model = os.environ.get("CYBERARC_VLM_FALLBACK_MODEL", "muse-glimmer-1.5").strip()
        api_key = os.environ.get("CYBERARC_VLM_FALLBACK_KEY", "arcnave-local").strip()
        timeout_s = float(os.environ.get("CYBERARC_VLM_TIMEOUT", "90") or "90")

        prompt = (
            "Transcribe every readable word, number, table, and equation in this document image faithfully "
            "in its exact original language (English, Tamil, or mixed) and natural reading order. "
            "Preserve exact Tamil spelling and vowel signs. Use LaTeX ($...$) for math equations "
            "and Markdown tables for tables. Omit decorative blank fill-in lines or repeating underscores. "
            "Output ONLY the transcribed text with no commentary, code fences, or preamble."
        )
        payload = {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 4096,
            "reasoning_effort": "low",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            vlm_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        if not choices:
            return "", None
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        if content.startswith("```") and content.endswith("```"):
            inner_lines = content.splitlines()
            if len(inner_lines) >= 3:
                content = "\n".join(inner_lines[1:-1]).strip()
        if not content:
            return "", None
        content = unicodedata.normalize("NFC", content).replace("\u200c", "").replace("\u200d", "")
        content = re.sub(r"(?m)^\s*_{6,}\s*$", "", content)
        content = re.sub(r"\n{3,}", "\n\n", content).strip()
        return content, 88.0
    except Exception:
        return "", None


def _run_rapidocr_pil(oriented: Any) -> Tuple[str, Optional[float]]:
    """Run RapidOCR (PP-OCRv6 medium) on an oriented Pillow Image and assemble reading-order text lines."""
    engine = _get_rapidocr_engine()
    if engine is None:
        return "", None
    import numpy as np
    from PIL import Image
    import unicodedata

    img_in = _prepare_compact_crop(oriented, upscale_strips=False)
    w, h = img_in.size
    if max(w, h) > 2200:
        scale = 2200.0 / max(w, h)
        img_in = img_in.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    arr = np.array(img_in)
    res = engine(arr)
    boxes = getattr(res, "boxes", None)
    txts = getattr(res, "txts", None)
    scores = getattr(res, "scores", None)
    if boxes is None or txts is None or len(txts) == 0:
        return "", None

    items = []
    confs: List[float] = []
    heights: List[float] = []
    for idx in range(len(txts)):
        t = str(txts[idx] or "").strip()
        if not t:
            continue
        sc = float(scores[idx]) if scores is not None and idx < len(scores) else 0.85
        pts = boxes[idx]
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        bh = max(4.0, y1 - y0)
        heights.append(bh)
        confs.append(sc * 100.0)
        items.append((0.5 * (y0 + y1), x0, y0, y1, bh, t))

    if not items:
        return "", None

    heights_sorted = sorted(heights)
    med_h = heights_sorted[len(heights_sorted) // 2]
    y_tol = max(8.0, 0.55 * med_h)

    # Group into horizontal reading lines via Y-center band clustering
    items.sort(key=lambda it: (it[0], it[1]))
    lines: List[List[Tuple[float, float, float, float, float, str]]] = []
    line_y: List[float] = []
    for it in items:
        yc = it[0]
        placed = False
        if lines and abs(yc - line_y[-1]) <= y_tol:
            lines[-1].append(it)
            line_y[-1] = sum(x[0] for x in lines[-1]) / len(lines[-1])
            placed = True
        if not placed:
            lines.append([it])
            line_y.append(yc)

    out_lines: List[str] = []
    for ln in lines:
        ln.sort(key=lambda it: it[1])
        out_lines.append(" ".join(it[5] for it in ln))

    text = unicodedata.normalize("NFC", "\n".join(out_lines))
    mean_conf = round(sum(confs) / len(confs), 2) if confs else None
    return text, mean_conf


def _ocr_conf_threshold() -> float:
    """FR-6.4 configurable OCR review confidence threshold (0-100, default 70.0)."""
    raw = os.environ.get("CYBERARC_OCR_CONF_THRESHOLD", "70.0").strip()
    try:
        val = float(raw)
        if 0.0 <= val <= 100.0:
            return val
    except ValueError:
        pass
    return 70.0


_PR_PVL_HEALTH_CACHE: Dict[str, bool] = {}
_PR_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")


def _pr_paddleocr_vl_service_url() -> str:
    url = os.environ.get("CYBERARC_PADDLEOCRVL_SERVICE_URL", "").strip().rstrip("/")
    if not url:
        return ""
    if url in _PR_PVL_HEALTH_CACHE:
        return url if _PR_PVL_HEALTH_CACHE[url] else ""
    try:
        import urllib.request

        req = urllib.request.Request(f"{url}/health", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            ok = (resp.status == 200)
    except Exception:
        ok = False
    _PR_PVL_HEALTH_CACHE[url] = ok
    return url if ok else ""


def _pr_text_has_vlm_degeneration(txt: str) -> bool:
    """Universal VLM repetition / counting-loop / collapse guard (HTML-table safe)."""
    s = (txt or "").strip()
    if len(s) < 2:
        return True
    s_no_tags = re.sub(r"<[^>]+>", " ", s)
    s_clean = re.sub(r"[|\-=_~*.\u2026\s]{6,}", " ", s_no_tags)
    if len(s_clean.strip()) < 2:
        return False
    if re.search(r"([^\s|\-=_~*.\u2026<>].{3,40}?)\1{5,}", s_clean, flags=re.S):
        return True
    for m_run in re.finditer(r"(?:\b\d{1,4}\b[\s,;:/|-]+){24,}\b\d{1,4}\b", s_no_tags):
        nums = [int(x) for x in re.findall(r"\d+", m_run.group(0))]
        inc = 1
        for i in range(1, len(nums)):
            if nums[i] == nums[i - 1] + 1:
                inc += 1
                if inc >= 25:
                    return True
            else:
                inc = 1
    words = s_clean.split()
    if len(words) >= 30:
        shingles = [tuple(words[i : i + 3]) for i in range(len(words) - 2)]
        if shingles and (len(set(shingles)) / float(len(shingles))) < 0.28:
            return True
    return False


_PR_UNEXPECTED_SCRIPTS: Tuple[Tuple[str, str, re.Pattern[str]], ...] = (
    ("Thai", "Thai", re.compile(r"[\u0E00-\u0E7F]")),
    ("Mlym", "Malayalam", re.compile(r"[\u0D00-\u0D7F]")),
    ("Knda", "Kannada", re.compile(r"[\u0C80-\u0CFF]")),
    ("Telu", "Telugu", re.compile(r"[\u0C00-\u0C7F]")),
    ("Sinh", "Sinhala", re.compile(r"[\u0D80-\u0DFF]")),
    ("Mymr", "Myanmar", re.compile(r"[\u1000-\u109F]")),
    ("Khmr", "Khmer", re.compile(r"[\u1780-\u17FF]")),
    ("Laoo", "Lao", re.compile(r"[\u0E80-\u0EFF]")),
    ("Tibt", "Tibetan", re.compile(r"[\u0F00-\u0FFF]")),
    ("Hani", "CJK", re.compile(r"[\u4E00-\u9FFF]")),
    ("Hang", "Hangul", re.compile(r"[\uAC00-\uD7AF]")),
    ("Cyrl", "Cyrillic", re.compile(r"[\u0400-\u04FF]")),
    ("Arab", "Arabic", re.compile(r"[\u0600-\u06FF]")),
    ("Deva", "Devanagari", re.compile(r"[\u0900-\u097F]")),
)
_PR_IMPOSSIBLE_TAMIL_NUM_RE = re.compile(r"[\u0BE6-\u0BFA][\u0BBE-\u0BCD]")
_PR_TAMIL_ARCHAIC_NUM_RE = re.compile(r"[\u0BE6-\u0BFA]")


def _pr_has_unexpected_script_hallucination(
    txt: str,
    psi_probs: Optional[Dict[str, float]],
    script: str,
) -> bool:
    """Universal cross-script hallucination detector backed by official page-script-id probabilities.

    Flags output when a compact VLM hallucinates characters from a script NOT supported by the image's
    visual script probabilities (e.g. Thai or Malayalam glyphs emitted on a Tamil/Latin image), or when
    mathematically impossible Tamil Unicode combinations or runaway archaic Tamil numeral symbols appear.
    """
    if not txt:
        return False
    if len(_PR_IMPOSSIBLE_TAMIL_NUM_RE.findall(txt)) >= 2:
        return True
    archaic_hits = len(_PR_TAMIL_ARCHAIC_NUM_RE.findall(txt))
    if archaic_hits >= 4:
        ta_total = max(1, len(_PR_TAMIL_RE.findall(txt)))
        if (archaic_hits / float(ta_total)) >= 0.25:
            return True
    ns_chars = len(re.sub(r"\s+", "", txt))
    if ns_chars < 4:
        return False
    # Check foreign-script contamination only when image is likely Tamil/Latin or classifier is active
    p_taml = float((psi_probs or {}).get("Taml", 0.0))
    p_latn = float((psi_probs or {}).get("Latn", 0.0))
    expect_ta_or_la = (script in ("Tamil", "Latin")) or (p_taml >= 0.18) or (p_latn >= 0.30)
    if not expect_ta_or_la and psi_probs is None:
        return False
    for code, _name, pat in _PR_UNEXPECTED_SCRIPTS:
        # Never flag a script that page-script-id actually detected (official >= 0.50 presence threshold)
        if psi_probs is not None and float(psi_probs.get(code, 0.0)) >= 0.50:
            continue
        hits = len(pat.findall(txt))
        if hits >= 3 and (hits / float(ns_chars)) >= 0.04:
            return True
    return False


def _pr_paddleocr_vl_predict_pil(
    img: Any,
    use_layout_detection: bool = True,
    use_layout_deform: bool = True,
    use_ocr_for_image_block: Any = "auto",
    timeout_s: float = 90.0,
) -> str:
    """Call local offline PaddleOCR-VL-1.8 HTTP service on a Pillow Image."""
    svc_url = _pr_paddleocr_vl_service_url()
    if not svc_url:
        return ""
    import base64
    import io
    import unicodedata
    import urllib.request

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    payload = {
        "image_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
        "use_layout_detection": bool(use_layout_detection),
        "use_layout_deform": bool(use_layout_deform),
        "use_ocr_for_image_block": (
            "auto"
            if isinstance(use_ocr_for_image_block, str) and use_ocr_for_image_block.strip().lower() == "auto"
            else bool(use_ocr_for_image_block)
        ),
    }
    req = urllib.request.Request(
        f"{svc_url}/predict",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if not body.get("ok"):
        raise RuntimeError(body.get("error") or "PaddleOCR-VL service error")
    pages = body.get("pages") or []
    raw_md = str(pages[0].get("markdown") or "") if pages else ""
    raw_md = re.sub(r"<div[^>]*>\s*<img\b[^>]*>\s*</div>", "", raw_md, flags=re.I | re.S)
    raw_md = re.sub(r"<img\b[^>]*>", "", raw_md, flags=re.I)
    # Strip presentational <div> wrappers around plain text while keeping real <table> blocks intact
    if "<table" not in raw_md.lower():
        raw_md = re.sub(r"</?div\b[^>]*>", "", raw_md, flags=re.I)
    raw_md = re.sub(r"\n{3,}", "\n\n", raw_md)
    return unicodedata.normalize("NFC", raw_md).strip()


def _ocr_pil_image_auto(
    img: Any, ocr_lang: Optional[str] = None
) -> Tuple[str, Optional[float], str, str]:
    """Universal script-aware OCR on a Pillow Image, returning (text, mean_conf_0_100, lang_used, engine_used).

    Tier-2 Primary Engine: Official PaddleOCR-VL-1.8 (when CYBERARC_PADDLEOCRVL_SERVICE_URL is active),
    with universal degeneration / Tamil script-drop cross-check via Tesseract script/Tamil or RapidOCR
    and optional local Vision LLM fallback (CYBERARC_VLM_FALLBACK_URL, e.g. Muse Glimmer 1.5 Q8_0).
    Dormant CPU Fallback: RapidOCR PP-OCRv6 medium + Tesseract tessdata_best script/Tamil.
    """
    from PIL import ImageOps

    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    oriented = ImageOps.exif_transpose(img)
    if oriented.mode not in ("RGB", "L"):
        oriented = oriented.convert("RGB")

    # Explicit language override -> honor directly with Tesseract
    if ocr_lang and ocr_lang.strip().lower() != "auto":
        txt, conf = _run_tesseract_pil(oriented, ocr_lang.strip())
        return txt, conf, ocr_lang.strip(), "tesseract"

    # Primary orientation via PP-LCNet neural classifier (rapid_orientation.onnx); fallback to Tesseract OSD (>= 5.0)
    neural_rot = _detect_neural_rotation_cw(oriented)
    if neural_rot in (90, 180, 270):
        oriented = oriented.rotate(-neural_rot, expand=True)

    # Primary script identification via official davanstrien/page-script-id ONNX (multi-label 21 scripts, 33 ms).
    # Avoids Tesseract OSD's 1.8s latency and ~45% error rate on Indic/compact pages; falls back to OSD if unavailable.
    script = ""
    _script_conf = 0.0
    psi_probs = _detect_page_scripts_pil(oriented)
    if psi_probs is not None:
        p_taml = float(psi_probs.get("Taml", 0.0))
        p_latn = float(psi_probs.get("Latn", 0.0))
        if p_taml >= 0.50:
            script = "Tamil"
            _script_conf = p_taml * 10.0
        elif p_latn >= 0.7038 and p_taml < 0.15:
            script = "Latin"
            _script_conf = p_latn * 10.0
        else:
            script = ""
            _script_conf = 0.0
        if neural_rot is None:
            _s_osd, _sc_osd, rotate_deg, orient_conf = _detect_osd_script_and_rotation(oriented)
            if rotate_deg in (90, 180, 270) and orient_conf >= 5.0:
                oriented = oriented.rotate(-rotate_deg, expand=True)
    else:
        script, _script_conf, rotate_deg, orient_conf = _detect_osd_script_and_rotation(oriented)
        if neural_rot is None and rotate_deg in (90, 180, 270) and orient_conf >= 5.0:
            oriented = oriented.rotate(-rotate_deg, expand=True)

    avail = _installed_tesseract_langs()
    tam_lang = _preferred_tamil_tess_lang(avail)

    # Tier-2 Primary Engine: Official PaddleOCR-VL-1.8 (109 languages incl. English & Tamil, native layout_deform)
    # Runs on crisp oriented image WITHOUT destructive UVDoc resampling.
    if _pr_paddleocr_vl_service_url():
        try:
            from PIL import Image as _PILImage

            ow, oh = oriented.size
            pvl_img = oriented
            # Official resolution preservation: cleanly 2x Lanczos upscale tiny low-res crops (<300px)
            # so small Indic/Latin glyphs remain legible to dynamic-resolution visual encoders.
            if min(ow, oh) < 300 and max(ow, oh) <= 2000:
                pvl_img = oriented.resize((ow * 2, oh * 2), _PILImage.Resampling.LANCZOS)
            use_layout = (min(ow, oh) >= 260)
            p_txt = _pr_paddleocr_vl_predict_pil(
                pvl_img,
                use_layout_detection=use_layout,
                use_layout_deform=True,
                use_ocr_for_image_block="auto",
            )
            if (not p_txt) and use_layout:
                p_txt = _pr_paddleocr_vl_predict_pil(
                    pvl_img,
                    use_layout_detection=False,
                    use_layout_deform=True,
                    use_ocr_for_image_block="auto",
                )

            degen = _pr_text_has_vlm_degeneration(p_txt)
            # Small-crop runaway hallucination check (e.g. single line crop producing >1500 chars)
            if min(ow, oh) < 180 and len(p_txt) > 1500:
                degen = True
            script_halluc = _pr_has_unexpected_script_hallucination(p_txt, psi_probs, script)
            vlm_ready = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())

            if script == "Tamil":
                ta_chars = len(_PR_TAMIL_RE.findall(p_txt))
                ns_chars = len(re.sub(r"\s+", "", p_txt))
                tamil_drop = (ns_chars == 0) or ((ta_chars / float(ns_chars)) < 0.15)
                if degen or tamil_drop or script_halluc:
                    if vlm_ready:
                        v_txt, v_conf = _vlm_fallback_ocr_pil(oriented, ocr_lang=tam_lang or "ta")
                        if v_txt.strip() and not _pr_text_has_vlm_degeneration(v_txt):
                            return v_txt, v_conf, tam_lang or "ta", "vlm_fallback"
                    if tam_lang:
                        t_txt, t_conf = _run_tesseract_pil(oriented, tam_lang, timeout=25.0)
                        if t_txt.strip() and not _pr_text_has_vlm_degeneration(t_txt):
                            return t_txt, t_conf, tam_lang, "tesseract_rescue"
                if p_txt.strip() and not degen and not script_halluc:
                    return p_txt, 92.0, "ta", "paddleocr_vl18"
            else:
                if degen or script_halluc:
                    if vlm_ready and script_halluc:
                        v_txt, v_conf = _vlm_fallback_ocr_pil(oriented, ocr_lang=tam_lang or "auto")
                        if v_txt.strip() and not _pr_text_has_vlm_degeneration(v_txt):
                            lang_tag = "ta" if len(_PR_TAMIL_RE.findall(v_txt)) >= 5 else "en"
                            return v_txt, v_conf, lang_tag, "vlm_fallback"
                    r_txt, r_conf = _run_rapidocr_pil(oriented)
                    if r_txt.strip():
                        return r_txt, r_conf, "en", "rapidocr_rescue"
                if p_txt.strip() and not degen and not script_halluc:
                    lang_tag = "ta" if len(_PR_TAMIL_RE.findall(p_txt)) >= 5 else "en"
                    return p_txt, 92.0, lang_tag, "paddleocr_vl18"
        except Exception:
            pass

    # Dormant CPU Fallback: apply cached UVDoc geometric unwarping ONLY on curved/tilted camera paper photos
    oriented = _maybe_uvdoc_unwarp_pil(oriented)

    chosen_txt, chosen_conf, chosen_lang, chosen_engine = "", None, "en", "rapidocr"

    if script == "Tamil" and tam_lang:
        chosen_txt, chosen_conf = _run_tesseract_pil(oriented, tam_lang)
        chosen_lang, chosen_engine = tam_lang, "tesseract"
    else:
        r_txt, r_conf = _run_rapidocr_pil(oriented)
        clean_latin = _looks_like_clean_latin_text(r_txt, r_conf)
        # Probe Tamil when OSD did not confidently confirm Latin (script != "Latin" or script_conf < 3.0),
        # OR Latin OCR looks noisy, OR Latin-only OCR returned sparse text on a sizable page,
        # OR RapidOCR confidence is below 88% without strong Latin OSD (bilingual Tamil+English pages
        # where English OCR reads headers/numbers while skipping or misreading the Tamil body).
        r_word_cnt = len(r_txt.split()) if r_txt else 0
        sparse_on_large_img = (r_word_cnt < 12 and min(oriented.size) >= 180)
        bilingual_uncertain = (r_conf is not None and r_conf < 88.0 and _script_conf < 6.0)
        should_probe_tamil = bool(tam_lang) and (
            (script != "Latin")
            or (_script_conf < 3.0)
            or (not clean_latin)
            or sparse_on_large_img
            or bilingual_uncertain
        )
        if should_probe_tamil and tam_lang:
            t_txt, t_conf = _run_tesseract_pil(oriented, tam_lang, timeout=25.0)
            if _has_genuine_tamil_text(t_txt, t_conf):
                chosen_txt, chosen_conf = t_txt, t_conf
                chosen_lang, chosen_engine = tam_lang, "tesseract"
            elif r_txt.strip():
                chosen_txt, chosen_conf = r_txt, r_conf
                chosen_lang, chosen_engine = "en", "rapidocr"
            elif t_txt.strip():
                chosen_txt, chosen_conf = t_txt, t_conf
                chosen_lang, chosen_engine = tam_lang, "tesseract"
        elif r_txt.strip():
            chosen_txt, chosen_conf = r_txt, r_conf
            chosen_lang, chosen_engine = "en", "rapidocr"

        if not chosen_txt.strip():
            fallback_lang = "eng" if "eng" in avail else _resolve_ocr_lang(None)
            chosen_txt, chosen_conf = _run_tesseract_pil(oriented, fallback_lang, timeout=25.0)
            chosen_lang, chosen_engine = fallback_lang, "tesseract"

    # Universal low-confidence Vision LLM fallback (only active when CYBERARC_VLM_FALLBACK_URL is set)
    base_vlm_thresh = float(os.environ.get("CYBERARC_VLM_CONF_THRESHOLD", "65.0") or "65.0")
    is_tamil_chosen = ("tamil" in chosen_lang.lower()) or (chosen_lang.lower().startswith("tam"))
    # Complex Indic vowel-sign scripts degrade noticeably below ~72% mean Tesseract confidence
    vlm_thresh = max(base_vlm_thresh, 72.0) if is_tamil_chosen else base_vlm_thresh
    if os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip():
        needs_vlm = (not chosen_txt.strip()) or (chosen_conf is not None and chosen_conf < vlm_thresh)
        if needs_vlm:
            v_txt, v_conf = _vlm_fallback_ocr_pil(oriented, ocr_lang=chosen_lang)
            if v_txt.strip():
                return v_txt, v_conf, chosen_lang, "vlm_fallback"

    return chosen_txt, chosen_conf, chosen_lang, chosen_engine


def _ocr_pil_image_with_confidence(
    img: Any, ocr_lang: Optional[str] = None
) -> Tuple[str, Optional[float], str]:
    """Run universal script-aware OCR on a Pillow Image, returning (text, mean_confidence_0_100, lang_used)."""
    text, conf_val, lang, _engine = _ocr_pil_image_auto(img, ocr_lang=ocr_lang)
    return text, conf_val, lang


def _ocr_pdf_page_auto(
    path: Path, page_idx: int, ocr_lang: Optional[str] = None
) -> Tuple[str, Optional[float], str, str]:
    """OCR one scanned PDF page at 300 DPI via pymupdf + script-aware OSD/RapidOCR/Tesseract routing.
    Returns (text, mean_confidence_0_100, lang_used, engine_used)."""
    import pymupdf  # type: ignore
    from PIL import Image

    doc = pymupdf.open(str(path))
    try:
        pix = doc[page_idx].get_pixmap(dpi=300)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        return _ocr_pil_image_auto(img, ocr_lang=ocr_lang)
    finally:
        doc.close()


def _ocr_pdf_page_with_confidence(
    path: Path, page_idx: int, ocr_lang: Optional[str] = None
) -> Tuple[str, Optional[float]]:
    """OCR one scanned PDF page at 300 DPI, returning (text, mean_confidence_0_100)."""
    text, conf_val, _lang, _engine = _ocr_pdf_page_auto(path, page_idx, ocr_lang=ocr_lang)
    return text, conf_val


def _ocr_pdf_page(path: Path, page_idx: int, ocr_lang: Optional[str] = None) -> str:
    """Fallback OCR for a single scanned PDF page using pymupdf (300 DPI per Tesseract docs) + pytesseract."""
    try:
        text, _ = _ocr_pdf_page_with_confidence(path, page_idx, ocr_lang=ocr_lang)
        return text
    except Exception:
        return ""


def _extract_pdf_tables_as_sheets(path: Path) -> List[Tuple[str, List[Tuple[int, List[Any]]]]]:
    """Extract tables from a digital PDF via pdfplumber as (sheet_name, [(row_no, cells)])."""
    import pdfplumber
    sheets: List[Tuple[str, List[Tuple[int, List[Any]]]]] = []
    with pdfplumber.open(str(path)) as pdf:
        all_rows: List[Tuple[int, List[Any]]] = []
        rno = 0
        for pno, page in enumerate(pdf.pages, 1):
            tables = page.extract_tables() or []
            for tbl in tables:
                for row in tbl:
                    rno += 1
                    cleaned = [(c.replace("\n", " ").strip() if isinstance(c, str) else c) for c in row]
                    all_rows.append((rno, cleaned))
        if all_rows:
            sheets.append(("PDF_Tables", all_rows))
    return sheets


# ---------------------------------------------------------------------------
# New Evidence Parsers: Chat (WhatsApp/Telegram), Email (.eml), Media EXIF, DOCX/PPTX, ZIP
# ---------------------------------------------------------------------------
_WA_PATTERNS = [
    # Android: 15/06/2025, 02:35 pm - Sender: Msg  OR  15/06/25, 14:35 - Sender: Msg
    re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:am|pm|AM|PM))?)\s*[-–]\s*([^:]{1,80}?):\s*(.*)$"),
    # iOS: [15/06/25, 2:35:10 PM] Sender: Msg
    re.compile(r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:am|pm|AM|PM))?)\]\s*([^:]{1,80}?):\s*(.*)$"),
]


def _detect_chat_file(path: Path) -> Optional[str]:
    ext = path.suffix.lower()
    if ext == ".txt":
        try:
            head = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()[:30]
            hits = sum(1 for ln in head if any(p.match(ln.strip()) for p in _WA_PATTERNS))
            if hits >= 2:
                return "WHATSAPP_CHAT"
        except Exception:
            return None
    elif ext == ".json":
        try:
            raw = path.read_text(encoding="utf-8-sig", errors="replace")[:50000]
            if '"messages"' in raw:
                data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
                if isinstance(data, dict) and isinstance(data.get("messages"), list):
                    return "TELEGRAM_CHAT"
        except Exception:
            return None
    return None


def _ingest_chat_file(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
    chat_kind: str,
) -> Tuple[int, int, int, List[str]]:
    batch: List[Tuple] = []
    warnings: List[str] = []
    if chat_kind == "WHATSAPP_CHAT":
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        date_samples = []
        for ln in lines[:100]:
            for pat in _WA_PATTERNS:
                m = pat.match(ln.strip())
                if m:
                    date_samples.append(m.group(1))
                    break
        d_order = infer_date_order(date_samples)
        cur_msg: Optional[List[Any]] = None
        for rno, raw_ln in enumerate(lines, 1):
            ln = raw_ln.strip()
            if not ln:
                continue
            matched = None
            for pat in _WA_PATTERNS:
                m = pat.match(ln)
                if m:
                    matched = m
                    break
            if matched:
                if cur_msg is not None:
                    batch.append(tuple(cur_msg))
                dt_iso = parse_datetime_ist(matched.group(1), matched.group(2), date_order=d_order)
                sender = matched.group(3).strip()
                body = matched.group(4).strip()
                media_ref = body if ("<Media omitted>" in body or "(file attached)" in body) else None
                cur_msg = [file_id, display_name, rno, "WhatsApp", path.stem, dt_iso, sender, body, media_ref, None]
            elif cur_msg is not None:
                cur_msg[7] = (cur_msg[7] + "\n" + ln).strip()
        if cur_msg is not None:
            batch.append(tuple(cur_msg))
    elif chat_kind == "TELEGRAM_CHAT":
        data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        chat_name = clean_str(data.get("name")) or path.stem
        for idx, msg in enumerate(data.get("messages", []), 1):
            if not isinstance(msg, dict):
                continue
            dt_iso = parse_datetime_ist(msg.get("date") or msg.get("date_unixtime"))
            sender = clean_str(msg.get("from") or msg.get("actor"))
            txt_field = msg.get("text", "")
            if isinstance(txt_field, list):
                parts = []
                for item in txt_field:
                    if isinstance(item, str):
                        parts.append(item)
                    elif isinstance(item, dict):
                        parts.append(str(item.get("text", "")))
                body = "".join(parts).strip()
            else:
                body = str(txt_field or "").strip()
            media_ref = clean_str(msg.get("file") or msg.get("photo"))
            batch.append((file_id, display_name, idx, "Telegram", chat_name, dt_iso, sender, body, media_ref, None))

    if batch:
        con.executemany(
            """INSERT INTO chat_messages
               (file_id,source_file,source_row,platform,chat_name,msg_datetime,sender,message_text,media_ref,extra_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            batch,
        )
    return len(batch), len(batch), 0, warnings


def _ingest_eml_file(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
) -> Tuple[int, int, int, List[str]]:
    raw = path.read_bytes()
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    from_addr = clean_str(msg.get("From"))
    to_addr = clean_str(msg.get("To"))
    reply_to = clean_str(msg.get("Reply-To"))
    return_path = clean_str(msg.get("Return-Path"))
    subject = clean_str(msg.get("Subject"))

    date_hdr = msg.get("Date")
    msg_date = None
    if date_hdr:
        try:
            parsed_dt = email.utils.parsedate_to_datetime(str(date_hdr))
            msg_date = parse_datetime_ist(parsed_dt)
        except Exception:
            msg_date = clean_str(date_hdr)

    # Extract IPv4 and IPv6 addresses from Received headers
    received_hdrs = msg.get_all("Received", []) or []
    rec_ips: List[str] = []
    ip_cand_re = re.compile(r"\[([0-9a-fA-F:\.]+)\]|\b((?:\d{1,3}\.){3}\d{1,3})\b")
    for hdr in received_hdrs:
        for m in ip_cand_re.finditer(str(hdr)):
            cand = m.group(1) or m.group(2)
            if cand:
                try:
                    ip_norm = str(ipaddress.ip_address(cand))
                    if ip_norm not in rec_ips:
                        rec_ips.append(ip_norm)
                except ValueError:
                    pass

    auth_hdrs = " ; ".join(str(h) for h in (msg.get_all("Authentication-Results", []) or []))
    def _auth_val(mech: str) -> Optional[str]:
        m = re.search(rf"\b{mech}\s*=\s*([a-zA-Z0-9_\-]+)", auth_hdrs, re.IGNORECASE)
        return m.group(1).lower() if m else None

    spf = _auth_val("spf")
    dkim = _auth_val("dkim")
    dmarc = _auth_val("dmarc")

    body_parts: List[str] = []
    attachments: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            fn = part.get_filename()
            if fn:
                attachments.append(fn)
            if disp == "attachment":
                continue
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                try:
                    payload = part.get_content()
                    if isinstance(payload, str):
                        body_parts.append(payload)
                except Exception:
                    pass
    else:
        try:
            payload = msg.get_content()
            if isinstance(payload, str):
                body_parts.append(payload)
        except Exception:
            pass

    full_body = "\n".join(body_parts)
    urls = sorted(set(re.findall(r"https?://[^\s<>\"'()]+", full_body)))[:100]
    body_preview = re.sub(r"\s+", " ", full_body).strip()[:1000]

    con.execute(
        """INSERT INTO email_records
           (file_id,source_file,msg_date,from_addr,to_addr,reply_to,return_path,subject,
            received_ips_json,auth_results,spf_status,dkim_status,dmarc_status,urls_json,
            attachments_json,body_preview,extra_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            file_id, display_name, msg_date, from_addr, to_addr, reply_to, return_path, subject,
            json.dumps(rec_ips), auth_hdrs or None, spf, dkim, dmarc,
            json.dumps(urls), json.dumps(attachments), body_preview or None, None,
        ),
    )
    return 1, 1, 0, []


def _dms_to_deg(dms: Any, ref: Optional[str]) -> Optional[float]:
    try:
        vals = [float(x) for x in dms]
        if len(vals) != 3:
            return None
        deg = vals[0] + vals[1] / 60.0 + vals[2] / 3600.0
        if ref and str(ref).upper() in ("S", "W"):
            deg = -abs(deg)
        return round(deg, 6)
    except Exception:
        return None


def _ingest_image_file(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
    allow_ocr: bool = False,
    *,
    existing_media_update: bool = False,
) -> Tuple[int, int, int, List[str]]:
    from PIL import ExifTags, Image
    warnings: List[str] = []
    with Image.open(path) as img:
        w, h = img.size
        media_type = img.format or path.suffix.lstrip(".").upper()
        exif_dict: Dict[str, Any] = {}
        gps_lat: Optional[float] = None
        gps_lon: Optional[float] = None
        camera_make: Optional[str] = None
        camera_model: Optional[str] = None
        capture_dt: Optional[str] = None

        exif = img.getexif()
        if exif:
            for tag_id, val in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                if tag_name == "Make":
                    camera_make = clean_str(val)
                elif tag_name == "Model":
                    camera_model = clean_str(val)
                elif tag_name in ("DateTimeOriginal", "DateTime") and not capture_dt:
                    s_dt = str(val).strip()
                    # EXIF format: YYYY:MM:DD HH:MM:SS
                    if re.match(r"^\d{4}:\d{2}:\d{2}", s_dt):
                        s_dt = s_dt[:10].replace(":", "-") + s_dt[10:]
                    capture_dt = parse_datetime_ist(s_dt) or s_dt
                exif_dict[str(tag_name)] = str(val)[:200]
            try:
                gps_ifd = exif.get_ifd(34853)
                if gps_ifd:
                    gps_named = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_ifd.items()}
                    if "GPSLatitude" in gps_named:
                        gps_lat = _dms_to_deg(gps_named["GPSLatitude"], gps_named.get("GPSLatitudeRef"))
                    if "GPSLongitude" in gps_named:
                        gps_lon = _dms_to_deg(gps_named["GPSLongitude"], gps_named.get("GPSLongitudeRef"))
            except Exception:
                pass

        ocr_text: Optional[str] = None
        ocr_conf: Optional[float] = None
        ocr_lang_used: Optional[str] = None
        ocr_engine_used: str = "tesseract"
        if allow_ocr:
            try:
                raw_txt, ocr_conf, ocr_lang_used, ocr_engine_used = _ocr_pil_image_auto(img, ocr_lang=None)
                ocr_text = raw_txt.strip() or None
            except Exception as e:
                warnings.append(f"Image OCR unavailable: {e}")
        else:
            warnings.append("Image OCR requires explicit IO OCR confirmation (FR-6.2); EXIF/metadata indexed only (status=pending_ocr)")

    if existing_media_update:
        con.execute(
            "UPDATE evidence_media SET ocr_text=? WHERE file_id=?",
            (ocr_text, file_id),
        )
    else:
        con.execute(
            """INSERT INTO evidence_media
               (file_id,source_file,media_type,width,height,camera_make,camera_model,
                capture_datetime,gps_lat,gps_lon,exif_json,ocr_text)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                file_id, display_name, media_type, w, h, camera_make, camera_model,
                capture_dt, gps_lat, gps_lon, json.dumps(exif_dict), ocr_text,
            ),
        )

    # FR-6.3, FR-6.4, FR-6.5: Store image OCR output in dedicated ocr_pages table
    # (labelled 'processed extract (OCR)', with confidence_score & needs_review flag)
    # and index non-empty OCR text in evidence_documents for English/Tamil full-text search.
    if allow_ocr:
        conf_threshold = _ocr_conf_threshold()
        needs_rev = bool(ocr_conf is None or ocr_conf < conf_threshold)
        _norm_lang = (ocr_lang_used or "en")
        if _norm_lang == "script/Tamil":
            _norm_lang = "tam+eng"
        if getattr(con, "backend", "") == "postgresql":
            with con._con.cursor() as pg_cur:
                pg_cur.execute(
                    """
                    INSERT INTO public.ocr_pages
                        (case_id, file_id, source_file, page_number, extract_label, ocr_engine,
                         languages, confidence_score, needs_review, extracted_text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (file_id, page_number)
                    DO UPDATE SET ocr_engine = EXCLUDED.ocr_engine,
                                  languages = EXCLUDED.languages,
                                  confidence_score = EXCLUDED.confidence_score,
                                  needs_review = EXCLUDED.needs_review,
                                  extracted_text = EXCLUDED.extracted_text
                    """,
                    (
                        con.case_id,
                        file_id,
                        display_name,
                        1,
                        "processed extract (OCR)",
                        ocr_engine_used,
                        _norm_lang,
                        ocr_conf,
                        needs_rev,
                        ocr_text or "",
                    ),
                )
            con.commit()
        if ocr_text:
            con.execute(
                "INSERT INTO evidence_documents (file_id,source_file,doc_type,section_or_page,text_content,tables_count) VALUES (?,?,?,?,?,?)",
                (file_id, display_name, "SCANNED_IMAGE_OCR", "processed extract (OCR) page 1", ocr_text[:200000], 0),
            )
    return 1, 1, 0, warnings


def _convert_legacy_office(path: Path, target_ext: str, workdir: Path) -> Optional[Path]:
    """Convert legacy .doc/.ppt to .docx/.pptx via isolated soffice."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None
    profile_dir = workdir / "lo_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    out_dir = workdir / "lo_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            soffice, "--headless",
            f"-env:UserInstallation=file://{profile_dir}",
            "--convert-to", target_ext.lstrip("."),
            "--outdir", str(out_dir),
            str(path),
        ],
        capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0:
        return None
    converted = out_dir / (path.stem + target_ext)
    return converted if converted.exists() else None


def _extract_docx_tables_recursive(tables: Sequence[Any], out: List[List[List[str]]]) -> None:
    for tbl in tables:
        rows_data: List[List[str]] = []
        for row in tbl.rows:
            cells_data: List[str] = []
            for cell in row.cells:
                cells_data.append(" ".join(p.text.strip() for p in cell.paragraphs if p.text.strip()))
                if cell.tables:
                    _extract_docx_tables_recursive(cell.tables, out)
            if any(cells_data):
                rows_data.append(cells_data)
        if rows_data:
            out.append(rows_data)


def _ingest_office_doc(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
    forced_type: Optional[str] = None,
) -> Tuple[int, int, int, List[str]]:
    ext = path.suffix.lower()
    warnings: List[str] = []
    with tempfile.TemporaryDirectory(prefix="office_doc_") as tmp:
        work_path = path
        if ext == ".doc":
            conv = _convert_legacy_office(path, ".docx", Path(tmp))
            if not conv:
                return 0, 0, 0, ["Failed to convert legacy .doc via soffice"]
            work_path = conv
            ext = ".docx"
        elif ext == ".ppt":
            conv = _convert_legacy_office(path, ".pptx", Path(tmp))
            if not conv:
                return 0, 0, 0, ["Failed to convert legacy .ppt via soffice"]
            work_path = conv
            ext = ".pptx"

        tables: List[List[List[str]]] = []
        doc_rows_loaded = 0

        if ext == ".docx":
            import docx  # type: ignore
            d = docx.Document(str(work_path))
            para_lines = [p.text.strip() for p in d.paragraphs if p.text.strip()]
            # Header & footer text + tables
            for sec in d.sections:
                for hf in (sec.header, sec.footer):
                    if hf:
                        for p in hf.paragraphs:
                            if p.text.strip():
                                para_lines.append(p.text.strip())
                        if hf.tables:
                            _extract_docx_tables_recursive(hf.tables, tables)
            _extract_docx_tables_recursive(d.tables, tables)
            full_text = "\n".join(para_lines)
            con.execute(
                """INSERT INTO evidence_documents
                   (file_id,source_file,doc_type,section_or_page,text_content,tables_count,extra_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (file_id, display_name, "DOCX", "Document", full_text[:200000], len(tables), None),
            )
            doc_rows_loaded += 1
        elif ext == ".pptx":
            from pptx import Presentation  # type: ignore
            prs = Presentation(str(work_path))
            for s_idx, slide in enumerate(prs.slides, 1):
                slide_lines: List[str] = []
                slide_tables = 0
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        txt = shape.text_frame.text.strip()
                        if txt:
                            slide_lines.append(txt)
                    if shape.has_table:
                        slide_tables += 1
                        tbl_rows = []
                        for r in shape.table.rows:
                            tbl_rows.append([c.text.strip() for c in r.cells])
                        if tbl_rows:
                            tables.append(tbl_rows)
                con.execute(
                    """INSERT INTO evidence_documents
                       (file_id,source_file,doc_type,section_or_page,text_content,tables_count,extra_json)
                       VALUES (?,?,?,?,?,?,?)""",
                    (file_id, display_name, "PPTX", f"Slide {s_idx}", "\n".join(slide_lines), slide_tables, None),
                )
                doc_rows_loaded += 1

        # Also ingest any structured CDR/IPDR/CAF/Bank/NCRP/CellTower tables inside DOCX/PPTX
        struct_read = 0
        struct_loaded = 0
        struct_rej = 0
        if tables:
            sheets = [
                (f"Table_{i}", [(rno, r) for rno, r in enumerate(t, 1)])
                for i, t in enumerate(tables, 1)
            ]
            sr, sl, sj, _, sw, _ = _ingest_sheet_stream(
                con, file_id, display_name, sheets, record_type="OTHER", forced_type=forced_type,
            )
            struct_read += sr
            struct_loaded += sl
            struct_rej += sj
            warnings.extend(sw)

        return doc_rows_loaded + struct_read, doc_rows_loaded + struct_loaded, struct_rej, warnings


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> Tuple[List[Tuple[str, Path]], List[str]]:
    """Extract ZIP archive safely with Zip-Slip protection and 500MB cap."""
    extracted: List[Tuple[str, Path]] = []
    warnings: List[str] = []
    dest_resolved = dest_dir.resolve()
    total_size = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            inner_name = info.filename
            if inner_name.startswith("__MACOSX/") or Path(inner_name).name.startswith("."):
                continue
            total_size += info.file_size
            if total_size > MAX_ZIP_EXTRACT_BYTES:
                warnings.append(f"ZIP extraction cap ({MAX_ZIP_EXTRACT_BYTES // (1024*1024)}MB) exceeded; remaining entries skipped")
                break
            target = (dest_resolved / inner_name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep):
                warnings.append(f"Blocked Zip-Slip path traversal entry: {inner_name}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append((f"{zip_path.name}::{inner_name}", target))
    return extracted, warnings


# ---------------------------------------------------------------------------
# Folder Scanner (FR-3.1, FR-3.2, FR-3.4, FR-3.5, FR-4.1, FR-4.2)
# ---------------------------------------------------------------------------
def _scan_single_file(
    p: Path,
    display_name: str,
    overrides: Dict[str, str],
    password: Optional[str] = None,
) -> Dict[str, Any]:
    ext = p.suffix.lower()
    size = p.stat().st_size
    digest = sha256_file(p)
    forced = overrides.get(display_name) or overrides.get(p.name) or overrides.get(str(p))
    entry: Dict[str, Any] = {
        "file_name": display_name,
        "file_path": str(p.resolve()),
        "size_bytes": size,
        "sha256": digest,
        "file_type": "UNSUPPORTED",
        "record_type": "OTHER",
        "status": "unsupported",
        "header_row": None,
        "note": "",
    }
    try:
        if ext in SUPPORTED_TABULAR_EXTS:
            entry["file_type"] = "HTML_XLS" if (ext == ".xls" and _is_html_fake_xls(p)) else ext.lstrip(".").upper()
            sample = _peek_first_rows(p, max_rows=35, password=password)
            rtype, hdr_row, col_map = detect_header_and_type(sample, forced_type=forced)
            entry["record_type"] = forced or rtype
            entry["header_row"] = hdr_row
            entry["mapped_columns"] = sorted(col_map.keys())
            if hdr_row is not None:
                entry["status"] = "ready"
            else:
                entry["status"] = "ready" if forced else "needs_classification"
                entry["note"] = "No standard CDR/IPDR/CAF/Bank/NCRP/CellTower header matched automatically"
        elif ext == ".pdf":
            ftype, rtype, note = inspect_pdf(p)
            entry["file_type"] = ftype
            entry["record_type"] = forced or rtype
            entry["status"] = "needs_ocr" if ftype == "SCANNED_PDF" else ("ready" if ftype == "NATIVE_PDF" else "unsupported")
            entry["note"] = note
        elif ext in IMAGE_EXTS:
            entry["file_type"] = "IMAGE"
            entry["record_type"] = forced or "MEDIA"
            entry["status"] = "needs_ocr"
            entry["note"] = "Image file (EXIF/GPS metadata ready; text extraction requires explicit IO OCR confirmation per FR-6.2)"
        elif ext in DOC_EXTS:
            entry["file_type"] = ext.lstrip(".").upper()
            entry["record_type"] = forced or "DOCUMENT"
            entry["status"] = "ready"
            entry["note"] = "Office document (text + embedded tables)"
        elif ext in EMAIL_EXTS:
            entry["file_type"] = "EML"
            entry["record_type"] = forced or "EMAIL"
            entry["status"] = "ready"
            entry["note"] = "Email message (.eml headers, Received IPs, auth, URLs)"
        elif ext in TEXT_EXTS:
            chat_kind = _detect_chat_file(p)
            entry["file_type"] = "TEXT"
            if chat_kind:
                entry["record_type"] = forced or chat_kind
                entry["status"] = "ready"
                entry["note"] = f"Detected {chat_kind} export"
            else:
                entry["record_type"] = forced or "DOCUMENT"
                entry["status"] = "ready"
                entry["note"] = "Plain text document / memo (full-text indexed)"
        else:
            entry["note"] = f"Unsupported file extension: {ext or '(none)'}"
    except PasswordProtectedError as pe:
        entry["file_type"] = ext.lstrip(".").upper()
        entry["status"] = "password_required"
        entry["note"] = str(pe)
    except Exception as e:
        entry["status"] = "unsupported"
        entry["note"] = f"Unreadable file: {e}"
    return entry


def scan_path(
    target: Path,
    overrides: Optional[Dict[str, str]] = None,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    overrides = overrides or {}
    files = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file() and not p.name.startswith("."))
    inventory: List[Dict[str, Any]] = []
    for p in files:
        if p.suffix.lower() in ARCHIVE_EXTS:
            try:
                with tempfile.TemporaryDirectory(prefix="zip_scan_") as ztmp:
                    inner_files, zwarns = _safe_extract_zip(p, Path(ztmp))
                    for disp, inner_p in inner_files:
                        ent = _scan_single_file(inner_p, disp, overrides, password=password)
                        ent["archive_path"] = str(p.resolve())
                        if zwarns:
                            ent["note"] = (ent.get("note", "") + " | " + "; ".join(zwarns)).strip(" |")
                        inventory.append(ent)
            except Exception as e:
                inventory.append({
                    "file_name": p.name,
                    "file_path": str(p.resolve()),
                    "size_bytes": p.stat().st_size,
                    "sha256": sha256_file(p),
                    "file_type": "ZIP",
                    "record_type": "OTHER",
                    "status": "unsupported",
                    "header_row": None,
                    "note": f"Unreadable ZIP: {e}",
                })
        else:
            inventory.append(_scan_single_file(p, p.name, overrides, password=password))

    return {
        "scanned_path": str(target.resolve()),
        "scanned_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "total_files": len(inventory),
        "inventory": inventory,
    }


# ---------------------------------------------------------------------------
# Record-Type Row Ingestors (Bulk-Batched for 100k+ Row Speed)
# ---------------------------------------------------------------------------
def _get(row: Sequence[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _verify_bank_balances(bal_seq: List[Tuple[Decimal, Decimal, Decimal]]) -> Tuple[int, int, str]:
    """
    Verify running balance in BOTH forward (oldest-first) and reverse (newest-first) order.
    Each tuple is (debit, credit, balance).
    Returns (checked_pairs, best_mismatches, order_label).
    """
    if len(bal_seq) < 2:
        return 0, 0, "forward"
    fwd_mis = 0
    rev_mis = 0
    n = len(bal_seq) - 1
    for i in range(n):
        d_prev, c_prev, b_prev = bal_seq[i]
        d_curr, c_curr, b_curr = bal_seq[i + 1]
        # Forward: b_prev + c_curr - d_curr == b_curr
        if abs((b_prev + c_curr - d_curr) - b_curr) > Decimal("0.02"):
            fwd_mis += 1
        # Reverse (newest-first, row i is newer than row i+1): b_curr + c_prev - d_prev == b_prev
        if abs((b_curr + c_prev - d_prev) - b_prev) > Decimal("0.02"):
            rev_mis += 1
    if rev_mis < fwd_mis:
        return n, rev_mis, "reverse"
    return n, fwd_mis, "forward"


def _extract_extra_json(
    row: Sequence[Any],
    unmapped_cols: Sequence[Tuple[int, str]],
    header_len: int,
) -> Optional[str]:
    """Preserve all non-empty unmapped columns in extra_json (SQLite JSON1 compatible)."""
    extras: Dict[str, str] = {}
    for idx, col_label in unmapped_cols:
        val = clean_str(_get(row, idx))
        if val is not None:
            extras[col_label] = val
    if len(row) > header_len:
        for idx in range(header_len, len(row)):
            val = clean_str(row[idx])
            if val is not None:
                extras[f"extra_col_{idx + 1}"] = val
    if not extras:
        return None
    return json.dumps(extras, ensure_ascii=False)


def _ingest_text_document(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
) -> Tuple[int, int, int, List[str]]:
    """Ingest unstructured plain text files (memos, CCTV notes, logs) into evidence_documents."""
    warnings: List[str] = []
    raw_bytes = path.read_bytes()
    text: Optional[str] = None
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw_bytes.decode("utf-16")
        except Exception:
            text = None
    if text is None:
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                text = raw_bytes.decode(enc)
                break
            except Exception:
                continue
    text = (text or "").strip()
    if not text:
        warnings.append("Text document is empty")
        return 0, 0, 0, warnings
    con.execute(
        """INSERT INTO evidence_documents
           (file_id,source_file,doc_type,section_or_page,text_content,tables_count,extra_json)
           VALUES (?,?,?,?,?,?,?)""",
        (file_id, display_name, "TEXT", "Full Document", text[:200000], 0, None),
    )
    if len(text) > 200000:
        warnings.append(f"Text document truncated at 200000 chars (original {len(text)} chars)")
    return 1, 1, 0, warnings


def _ingest_sheet_stream(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    sheets_iter: Iterable[Tuple[str, Iterable[Tuple[int, List[Any]]]]],
    record_type: str,
    forced_type: Optional[str],
) -> Tuple[int, int, int, Optional[int], List[str], List[str]]:
    rows_read = 0
    rows_loaded = 0
    rows_rejected = 0
    first_hdr_row: Optional[int] = None
    warnings: List[str] = []
    meta_lines: List[str] = []

    BATCH_SIZE = 10_000
    cdr_batch: List[Tuple] = []
    ipdr_batch: List[Tuple] = []
    caf_batch: List[Tuple] = []
    bank_batch: List[Tuple] = []
    tower_batch: List[Tuple] = []
    ncrp_batch: List[Tuple] = []
    rej_batch: List[Tuple] = []

    def _flush():
        if cdr_batch:
            con.executemany(
                """INSERT INTO cdr_records
                   (file_id,source_file,sheet_name,source_row,calling_raw,calling_norm,called_raw,called_norm,
                    call_datetime,duration_sec,call_type,service_type,imei,imei_tac14,imsi,cell_id,cell_cgi,
                    last_cell_id,tower_location,call_forwarding_no,roaming,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                cdr_batch,
            )
            cdr_batch.clear()
        if ipdr_batch:
            con.executemany(
                """INSERT INTO ipdr_records
                   (file_id,source_file,sheet_name,source_row,msisdn_raw,msisdn_norm,user_id,source_ip,source_port,
                    public_ip,public_port,dest_ip,dest_port,nat_type,session_start,session_end,
                    data_volume_bytes,imei,imei_tac14,imsi,cell_id,cell_cgi,domain,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ipdr_batch,
            )
            ipdr_batch.clear()
        if caf_batch:
            con.executemany(
                """INSERT INTO caf_records
                   (file_id,source_file,sheet_name,source_row_or_page,mobile_raw,mobile_norm,subscriber_name,
                    father_spouse_name,dob,address,id_type,id_number,sim_iccid,imei_at_activation,imei_tac14,
                    activation_date,operator,circle,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                caf_batch,
            )
            caf_batch.clear()
        if bank_batch:
            con.executemany(
                """INSERT INTO bank_transactions
                   (file_id,source_file,sheet_name,source_row_or_page,account_no,account_role,bank_ifsc,
                    txn_datetime,narration,debit,credit,amount,txn_type,balance,mode,counterparty_account,
                    utr_ref,kyc_mobile_norm,sms_alert_mobile_norm,repaired,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                bank_batch,
            )
            bank_batch.clear()
        if tower_batch:
            con.executemany(
                """INSERT INTO cell_towers
                   (file_id,source_file,sheet_name,source_row,cell_id,cell_cgi,lat,lon,address,azimuth,operator,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                tower_batch,
            )
            tower_batch.clear()
        if ncrp_batch:
            con.executemany(
                """INSERT INTO ncrp_trail
                   (file_id,source_file,sheet_name,source_row,ack_no,layer,txn_datetime,remitter_bank,
                    remitter_account,beneficiary_bank,beneficiary_account,txn_id,txn_amount,
                    disputed_amount,hold_amount,action_taken,ifsc,extra_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ncrp_batch,
            )
            ncrp_batch.clear()
        if rej_batch:
            con.executemany(
                """INSERT INTO rejected_rows (file_id,source_file,sheet_name,source_row,reason,raw_preview)
                   VALUES (?,?,?,?,?,?)""",
                rej_batch,
            )
            rej_batch.clear()

    fname = display_name
    for sheet_name, row_iter in sheets_iter:
        # Buffer up to 120 rows so header detection + column-wide date-order inference are both accurate
        head_buf: List[Tuple[int, List[Any]]] = []
        it = iter(row_iter)
        for _ in range(120):
            try:
                head_buf.append(next(it))
            except StopIteration:
                break
        if not head_buf:
            continue

        det_type, hdr_rno, col_map = detect_header_and_type(
            head_buf[:35],
            forced_type=forced_type or (record_type if record_type in RECORD_SCHEMAS else None),
        )
        if hdr_rno is None:
            if record_type in RECORD_SCHEMAS:
                warnings.append(f"Sheet '{sheet_name}': no matching {record_type} header found; skipped")
            continue
        if first_hdr_row is None:
            first_hdr_row = hdr_rno
        active_type = forced_type or (record_type if record_type in RECORD_SCHEMAS else det_type)

        # Capture metadata lines above header
        for rno, row in head_buf:
            if rno < hdr_rno:
                txt = " | ".join(str(c).strip() for c in row if c is not None and str(c).strip())
                if txt:
                    meta_lines.append(f"[{sheet_name} R{rno}] {txt[:200]}")

        header_cells = [row for rno, row in head_buf if rno == hdr_rno][0]
        header_sig = [_norm_col(c) for c in header_cells[:6]]
        mapped_indices = set(col_map.values())
        unmapped_cols: List[Tuple[int, str]] = [
            (idx, clean_str(h) or f"col_{idx + 1}")
            for idx, h in enumerate(header_cells)
            if idx not in mapped_indices
        ]
        header_len = len(header_cells)

        # Universal split-date/time disambiguation (DoT CDR/IPDR exports with separate Date + Start Time):
        # If both a date column and a datetime column matched (and no time column matched), check whether
        # the datetime column actually carries time-only values (e.g., "23:55:00" or Excel dt.time) and
        # re-classify it as the paired time column so date + time combine cleanly.
        def _looks_time_only(vals: List[Any]) -> bool:
            checked = 0
            time_hits = 0
            for v in vals:
                if v is None:
                    continue
                if isinstance(v, dt.time) and not isinstance(v, dt.datetime):
                    checked += 1
                    time_hits += 1
                    continue
                sv = str(v).strip()
                if not sv or sv.lower() in {"none", "null", "nan", "-"}:
                    continue
                checked += 1
                if re.fullmatch(r"\d{1,2}:\d{1,2}(?::\d{1,2})?(?:\.\d+)?(?:\s*(?:am|pm|a\.m\.|p\.m\.))?", sv, re.IGNORECASE):
                    time_hits += 1
                if checked >= 15:
                    break
            return checked > 0 and time_hits * 2 >= checked

        for _d_key, _dt_key, _t_key in (
            ("call_date", "call_datetime", "call_time"),
            ("session_start_date", "session_start", "session_start_time"),
        ):
            if _d_key in col_map and _dt_key in col_map and _t_key not in col_map:
                _samples = [_get(r, col_map[_dt_key]) for rn, r in head_buf if rn > hdr_rno]
                if _looks_time_only(_samples):
                    col_map[_t_key] = col_map.pop(_dt_key)

        # Column-wide date order inference on buffered data rows
        date_col_idx = next(
            (
                col_map[k]
                for k in (
                    "call_datetime",
                    "call_date",
                    "session_start_date",
                    "session_start",
                    "txn_datetime",
                    "activation_date",
                )
                if k in col_map
            ),
            None,
        )
        date_samples = [_get(r, date_col_idx) for rn, r in head_buf if rn > hdr_rno] if date_col_idx is not None else []
        date_order = infer_date_order(date_samples)

        def _data_stream():
            for rno, row in head_buf:
                if rno > hdr_rno:
                    yield rno, row
            for rno, row in it:
                yield rno, row

        bal_seq: List[Tuple[Decimal, Decimal, Decimal]] = []

        for rno, row in _data_stream():
            if not any(c is not None and str(c).strip() != "" for c in row):
                continue
            if [_norm_col(c) for c in row[:6]] == header_sig:
                continue
            first_txt = " ".join(str(c).strip().lower() for c in row[:4] if c is not None)
            if re.search(r"\b(grand\s*total|sub\s*total|closing\s*balance|opening\s*balance|end\s*of\s*statement)\b", first_txt):
                warnings.append(f"[{sheet_name} R{rno}] Skipped summary/footer row: {first_txt[:80]}")
                continue

            rows_read += 1

            if active_type == "CDR":
                c_raw = clean_str(_get(row, col_map.get("calling")))
                d_raw = clean_str(_get(row, col_map.get("called")))
                c_norm = norm_phone(c_raw)
                d_norm = norm_phone(d_raw)
                if not c_norm and not d_norm:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Missing both calling and called party", str(row[:8])[:220]))
                    continue
                if "call_datetime" in col_map:
                    raw_dt_val = _get(row, col_map["call_datetime"])
                    call_dt = parse_datetime_ist(raw_dt_val, _get(row, col_map.get("call_time")), date_order=date_order)
                else:
                    raw_dt_val = _get(row, col_map.get("call_date"))
                    call_dt = parse_datetime_ist(raw_dt_val, _get(row, col_map.get("call_time")), date_order=date_order)
                raw_dt_clean = clean_str(raw_dt_val)
                if raw_dt_clean and raw_dt_clean.lower() not in {"none", "null", "nan", "-"} and call_dt is None:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, f"Invalid or unparseable call date/time: {raw_dt_clean[:40]}", str(row[:8])[:220]))
                    continue
                dur = parse_duration_sec(_get(row, col_map.get("duration")))
                if dur is not None and dur < 0:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, f"Negative call duration: {dur}", str(row[:8])[:220]))
                    continue
                ctype = clean_str(_get(row, col_map.get("call_type")))
                stype = clean_str(_get(row, col_map.get("service_type")))
                imei = norm_digits(_get(row, col_map.get("imei")))
                if call_dt is None and dur is None and imei is None and ctype is None:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Non-record junk or footer row (missing timestamp, duration, IMEI, and call type)", str(row[:8])[:220]))
                    continue
                imei14 = norm_imei_tac14(imei)
                imsi = norm_digits(_get(row, col_map.get("imsi")))
                cell_id = clean_str(_get(row, col_map.get("cell_id")))
                cell_cgi = norm_cell_cgi(
                    cell_id,
                    _get(row, col_map.get("mcc")),
                    _get(row, col_map.get("mnc")),
                    _get(row, col_map.get("lac")),
                    _get(row, col_map.get("ci")),
                )
                last_cell = clean_str(_get(row, col_map.get("last_cell_id")))
                tower = clean_str(_get(row, col_map.get("tower_location")))
                fwd = norm_phone(_get(row, col_map.get("call_forwarding_no")))
                roam = clean_str(_get(row, col_map.get("roaming")))
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)
                cdr_batch.append((
                    file_id, fname, sheet_name, rno, c_raw, c_norm, d_raw, d_norm,
                    call_dt, dur, ctype, stype, imei, imei14, imsi, cell_id, cell_cgi,
                    last_cell, tower, fwd, roam, extra_j,
                ))
                rows_loaded += 1

            elif active_type == "IPDR":
                src_ip = norm_ip(_get(row, col_map.get("source_ip")))
                pub_ip = norm_ip(_get(row, col_map.get("public_ip")))
                dst_ip = norm_ip(_get(row, col_map.get("dest_ip")))
                if not (src_ip or pub_ip or dst_ip):
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Missing IP address fields", str(row[:8])[:220]))
                    continue
                m_raw = clean_str(_get(row, col_map.get("msisdn")))
                m_norm = norm_phone(m_raw)
                uid = clean_str(_get(row, col_map.get("user_id")))
                src_port = norm_digits(_get(row, col_map.get("source_port")))
                pub_port = norm_digits(_get(row, col_map.get("public_port")))
                dst_port = norm_digits(_get(row, col_map.get("dest_port")))
                nat_type = clean_str(_get(row, col_map.get("nat_type")))
                raw_s_start = _get(row, col_map.get("session_start_date")) or _get(row, col_map.get("session_start"))
                s_start = parse_datetime_ist(
                    raw_s_start,
                    _get(row, col_map.get("session_start")) if "session_start_date" in col_map else None,
                    date_order=date_order,
                )
                raw_s_clean = clean_str(raw_s_start)
                if raw_s_clean and raw_s_clean.lower() not in {"none", "null", "nan", "-"} and s_start is None:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, f"Invalid IPDR session_start date/time: {raw_s_clean[:40]}", str(row[:8])[:220]))
                    continue
                s_end = parse_datetime_ist(
                    _get(row, col_map.get("session_end_date")) or _get(row, col_map.get("session_end")),
                    _get(row, col_map.get("session_end")) if "session_end_date" in col_map else None,
                    date_order=date_order,
                )
                vol = parse_int(_get(row, col_map.get("data_volume")))
                if vol is not None and vol < 0:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, f"Negative IPDR data volume: {vol}", str(row[:8])[:220]))
                    continue
                imei = norm_digits(_get(row, col_map.get("imei")))
                imei14 = norm_imei_tac14(imei)
                imsi = norm_digits(_get(row, col_map.get("imsi")))
                cell_id = clean_str(_get(row, col_map.get("cell_id")))
                cell_cgi = norm_cell_cgi(
                    cell_id,
                    _get(row, col_map.get("mcc")),
                    _get(row, col_map.get("mnc")),
                    _get(row, col_map.get("lac")),
                    _get(row, col_map.get("ci")),
                )
                domain = clean_str(_get(row, col_map.get("domain")))
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)
                ipdr_batch.append((
                    file_id, fname, sheet_name, rno, m_raw, m_norm, uid,
                    src_ip, src_port, pub_ip, pub_port, dst_ip, dst_port, nat_type,
                    s_start, s_end, vol, imei, imei14, imsi, cell_id, cell_cgi, domain, extra_j,
                ))
                rows_loaded += 1

            elif active_type == "CAF":
                m_raw = clean_str(_get(row, col_map.get("mobile")))
                m_norm = norm_phone(m_raw)
                sub_name = clean_str(_get(row, col_map.get("subscriber_name")))
                if not m_norm and not sub_name:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Missing both mobile and subscriber name", str(row[:8])[:220]))
                    continue
                act_imei = norm_digits(_get(row, col_map.get("imei_at_activation")))
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)
                caf_batch.append((
                    file_id, fname, sheet_name, rno, m_raw, m_norm, sub_name,
                    clean_str(_get(row, col_map.get("father_spouse_name"))),
                    parse_datetime_ist(_get(row, col_map.get("dob")), date_order=date_order) or clean_str(_get(row, col_map.get("dob"))),
                    clean_str(_get(row, col_map.get("address"))),
                    clean_str(_get(row, col_map.get("id_type"))),
                    clean_str(_get(row, col_map.get("id_number"))),
                    norm_digits(_get(row, col_map.get("sim_iccid"))),
                    act_imei,
                    norm_imei_tac14(act_imei),
                    parse_datetime_ist(_get(row, col_map.get("activation_date")), date_order=date_order) or clean_str(_get(row, col_map.get("activation_date"))),
                    clean_str(_get(row, col_map.get("operator"))),
                    clean_str(_get(row, col_map.get("circle"))),
                    extra_j,
                ))
                rows_loaded += 1

            elif active_type == "BANK_STATEMENT":
                tx_dt = parse_datetime_ist(_get(row, col_map.get("txn_datetime")), date_order=date_order)
                narr = clean_str(_get(row, col_map.get("narration"))) or ""
                deb, deb_drcr = parse_decimal_with_drcr(_get(row, col_map.get("debit")))
                cred, cred_drcr = parse_decimal_with_drcr(_get(row, col_map.get("credit")))
                amt, amt_drcr = parse_decimal_with_drcr(_get(row, col_map.get("amount")))
                ttype = (clean_str(_get(row, col_map.get("txn_type"))) or "").upper()
                bal, _ = parse_decimal_with_drcr(_get(row, col_map.get("balance")))

                if not ttype and amt_drcr:
                    ttype = amt_drcr

                # Reconcile single-amount + Dr/Cr vs separate Debit/Credit columns
                if deb is None and cred is None and amt is not None:
                    if ttype in {"DEBIT", "DR", "D", "WITHDRAWAL"} or amt < 0:
                        deb = abs(amt)
                        amt = abs(amt)
                        ttype = "DEBIT"
                    elif ttype in {"CREDIT", "CR", "C", "DEPOSIT"}:
                        cred = abs(amt)
                        amt = abs(amt)
                        ttype = "CREDIT"
                    else:
                        deb = abs(amt)
                        amt = abs(amt)
                elif deb is not None and deb != 0 and (cred is None or cred == 0):
                    deb = abs(deb)
                    amt = deb
                    ttype = ttype or "DEBIT"
                elif cred is not None and cred != 0 and (deb is None or deb == 0):
                    cred = abs(cred)
                    amt = cred
                    ttype = ttype or "CREDIT"

                if deb is None and cred is None and amt is None:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Unparseable or missing transaction amount", str(row[:8])[:220]))
                    continue

                if bal is not None:
                    bal_seq.append((deb or Decimal("0.00"), cred or Decimal("0.00"), bal))

                mode_h, utr_h, cp_h = extract_bank_mode_and_ref(narr)
                ttype_mode = ttype if ttype in {"UPI", "IMPS", "NEFT", "RTGS", "ATM", "POS", "CASH", "CHEQUE", "WIRE", "WALLET", "CRYPTO"} else None
                mode = clean_str(_get(row, col_map.get("mode"))) or ttype_mode or mode_h
                utr = clean_str(_get(row, col_map.get("utr_ref"))) or utr_h
                cp = clean_str(_get(row, col_map.get("counterparty_account"))) or cp_h
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)

                bank_batch.append((
                    file_id, fname, sheet_name, rno,
                    norm_digits(_get(row, col_map.get("account_no"))),
                    clean_str(_get(row, col_map.get("account_role"))),
                    clean_str(_get(row, col_map.get("bank_ifsc"))),
                    tx_dt, narr,
                    float(deb) if deb is not None else None,
                    float(cred) if cred is not None else None,
                    float(amt) if amt is not None else None,
                    ttype or None,
                    float(bal) if bal is not None else None,
                    mode, cp, utr,
                    norm_phone(_get(row, col_map.get("kyc_mobile"))),
                    norm_phone(_get(row, col_map.get("sms_alert_mobile"))),
                    0, extra_j,
                ))
                rows_loaded += 1

            elif active_type == "CELL_TOWER":
                cid = clean_str(_get(row, col_map.get("cell_id")))
                cgi = norm_cell_cgi(
                    cid,
                    _get(row, col_map.get("mcc")),
                    _get(row, col_map.get("mnc")),
                    _get(row, col_map.get("lac")),
                    _get(row, col_map.get("ci")),
                )
                lat = parse_float(_get(row, col_map.get("lat")))
                lon = parse_float(_get(row, col_map.get("lon")))
                if not cgi and lat is None and lon is None:
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Missing cell CGI and coordinates", str(row[:8])[:220]))
                    continue
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)
                tower_batch.append((
                    file_id, fname, sheet_name, rno, cid, cgi, lat, lon,
                    clean_str(_get(row, col_map.get("address"))),
                    clean_str(_get(row, col_map.get("azimuth"))),
                    clean_str(_get(row, col_map.get("operator"))),
                    extra_j,
                ))
                rows_loaded += 1

            elif active_type == "NCRP_TRAIL":
                ack = clean_str(_get(row, col_map.get("ack_no")))
                ben_acct = norm_digits(_get(row, col_map.get("beneficiary_account")))
                txn_id = clean_str(_get(row, col_map.get("txn_id")))
                if not (ack or ben_acct or txn_id):
                    rows_rejected += 1
                    rej_batch.append((file_id, fname, sheet_name, rno, "Missing NCRP ack_no, account, and txn_id", str(row[:8])[:220]))
                    continue
                t_amt = parse_decimal(_get(row, col_map.get("txn_amount")))
                d_amt = parse_decimal(_get(row, col_map.get("disputed_amount")))
                h_amt = parse_decimal(_get(row, col_map.get("hold_amount")))
                extra_j = _extract_extra_json(row, unmapped_cols, header_len)
                ncrp_batch.append((
                    file_id, fname, sheet_name, rno,
                    ack,
                    clean_str(_get(row, col_map.get("layer"))),
                    parse_datetime_ist(_get(row, col_map.get("txn_datetime")), date_order=date_order),
                    clean_str(_get(row, col_map.get("remitter_bank"))),
                    norm_digits(_get(row, col_map.get("remitter_account"))),
                    clean_str(_get(row, col_map.get("beneficiary_bank"))),
                    ben_acct,
                    txn_id,
                    float(t_amt) if t_amt is not None else None,
                    float(d_amt) if d_amt is not None else None,
                    float(h_amt) if h_amt is not None else None,
                    clean_str(_get(row, col_map.get("action_taken"))),
                    clean_str(_get(row, col_map.get("ifsc"))),
                    extra_j,
                ))
                rows_loaded += 1

            if (len(cdr_batch) + len(ipdr_batch) + len(caf_batch) + len(bank_batch) + len(tower_batch) + len(ncrp_batch) + len(rej_batch)) >= BATCH_SIZE:
                _flush()

        if bal_seq:
            checked, mis, order_lbl = _verify_bank_balances(bal_seq)
            if checked > 0:
                if mis == 0:
                    order_note = " (reverse chronological order)" if order_lbl == "reverse" else ""
                    warnings.append(f"[{sheet_name}] Running balance verified exact across {checked} rows{order_note} (0 mismatches)")
                else:
                    warnings.append(f"[{sheet_name}] Running balance mismatch on {mis}/{checked} rows (best order: {order_lbl}; may contain multiple accounts)")

    _flush()
    return rows_read, rows_loaded, rows_rejected, first_hdr_row, warnings, meta_lines


def _ingest_tabular_file(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
    record_type: str,
    forced_type: Optional[str],
    password: Optional[str] = None,
) -> Tuple[int, int, int, Optional[int], List[str], List[str]]:
    return _ingest_sheet_stream(
        con,
        file_id,
        display_name,
        iter_tabular_sheets(path, password=password),
        record_type=record_type,
        forced_type=forced_type,
    )


def _ingest_bank_pdf(
    con: sqlite3.Connection,
    file_id: int,
    display_name: str,
    path: Path,
    allow_ocr: bool,
    sha256_hex: str = "",
) -> Tuple[int, int, int, List[str], Optional[Dict[str, Any]]]:
    """Route Bank PDFs to verified extract_pdf.py + verify_ledger.py without modifying original file."""
    _sibling_pdf_scripts = Path(__file__).resolve().parents[2] / "pdf" / "scripts"
    if (_sibling_pdf_scripts / "extract_pdf.py").exists() and (_sibling_pdf_scripts / "verify_ledger.py").exists():
        pdf_scripts = _sibling_pdf_scripts
    else:
        pdf_scripts = Path.home() / ".config" / "opencode" / "skills" / "pdf" / "scripts"
    extract_py = pdf_scripts / "extract_pdf.py"
    verify_py = pdf_scripts / "verify_ledger.py"
    warnings: List[str] = []

    if not extract_py.exists() or not verify_py.exists():
        # Fallback to direct pdfplumber table ingestion if helper scripts absent
        sheets = _extract_pdf_tables_as_sheets(path)
        if sheets:
            r_r, r_l, r_j, _, sw, _ = _ingest_sheet_stream(con, file_id, display_name, sheets, "BANK_STATEMENT", "BANK_STATEMENT")
            return r_r, r_l, r_j, sw, None
        return 0, 0, 0, ["PDF bank extraction scripts not found"], None

    ftype, _, _ = inspect_pdf(path)
    if ftype == "SCANNED_PDF" and not allow_ocr:
        return 0, 0, 0, ["Scanned PDF requires explicit IO OCR confirmation (FR-6.2); skipped"], None

    # Persist extracted artifacts in session-private /tmp (read-only evidence untouched)
    # so the universal session-sandbox plugin can auto-attach <=15 rendered pages visually.
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem).strip("_")[:48] or "pdf"
    tag = (sha256_hex[:8] if sha256_hex else f"f{file_id}")
    extract_root = Path(tempfile.gettempdir()) / "case_pdf_extracts"
    extract_root.mkdir(parents=True, exist_ok=True)
    out_dir = extract_root / f"{safe_stem}_{tag}"
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    extract_cmd = [sys.executable, str(extract_py), str(path), str(out_dir)]
    if not allow_ocr:
        extract_cmd.append("--no-ocr")
    proc1 = subprocess.run(extract_cmd, capture_output=True, text=True)
    tables_json = out_dir / "tables.json"
    if proc1.returncode != 0 or not tables_json.exists():
        return 0, 0, 0, [f"extract_pdf.py failed: {(proc1.stderr or proc1.stdout).strip()[:200]}"], None

    pdf_extract_info: Optional[Dict[str, Any]] = None
    meta_json = out_dir / "metadata.json"
    meta_obj: Dict[str, Any] = {}
    if meta_json.exists():
        try:
            meta_obj = json.loads(meta_json.read_text(encoding="utf-8"))
            n_pages = int(meta_obj.get("num_pages") or len(meta_obj.get("rendered_pages") or []))
            if n_pages > 0:
                pdf_extract_info = {"file": display_name, "pages": n_pages, "dir": str(out_dir)}
        except Exception:
            pdf_extract_info = None
            meta_obj = {}

    # FR-6.3, FR-6.4, FR-6.5: Persist per-page OCR extracts & confidence scores from
    # scanned PDF statements into public.ocr_pages (labelled 'processed extract (OCR)')
    # alongside the structured rows inserted into bank_transactions.
    if getattr(con, "backend", "") == "postgresql" and (
        ftype == "SCANNED_PDF" or int(meta_obj.get("ocr_pages") or 0) > 0
    ):
        pages_db_path = out_dir / "pages.db"
        if pages_db_path.exists():
            try:
                pstats = {
                    int(ps.get("page")): ps
                    for ps in (meta_obj.get("page_stats") or [])
                    if ps.get("page") is not None
                }
                ocr_engine_name = str(meta_obj.get("mode") or "uvdoc+rapiddoc")
                ocr_lang_val = str(meta_obj.get("lang") or "auto")
                conf_thr = _ocr_conf_threshold()
                pcon = sqlite3.connect(str(pages_db_path))
                try:
                    prows = pcon.execute("SELECT page, content FROM pages ORDER BY page ASC").fetchall()
                finally:
                    pcon.close()
                with con._con.cursor() as pg_cur:
                    for pno_raw, pcontent in prows:
                        pno = int(pno_raw)
                        ps = pstats.get(pno, {})
                        # In mixed digital+scanned PDFs, persist ONLY pages that actually underwent OCR
                        # (never tag native digital or digital_layout pages as 'processed extract (OCR)').
                        if str(ps.get("mode") or "").lower() in ("digital", "digital_layout"):
                            continue
                        raw_c = ps.get("confidence")
                        conf_100: Optional[float] = None
                        if raw_c is not None:
                            c_f = float(raw_c)
                            conf_100 = round(c_f * 100.0 if c_f <= 1.0 else c_f, 2)
                        needs_rev = bool(
                            ps.get("low_confidence")
                            or conf_100 is None
                            or conf_100 < conf_thr
                        )
                        pg_cur.execute(
                            """
                            INSERT INTO public.ocr_pages
                                (case_id, file_id, source_file, page_number, extract_label, ocr_engine,
                                 languages, confidence_score, needs_review, extracted_text)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (file_id, page_number)
                            DO UPDATE SET ocr_engine = EXCLUDED.ocr_engine,
                                          confidence_score = EXCLUDED.confidence_score,
                                          needs_review = EXCLUDED.needs_review,
                                          extracted_text = EXCLUDED.extracted_text
                            """,
                            (
                                con.case_id,
                                file_id,
                                display_name,
                                pno,
                                "processed extract (OCR)",
                                ocr_engine_name,
                                ocr_lang_val,
                                conf_100,
                                needs_rev,
                                str(pcontent or ""),
                            ),
                        )
                con.commit()
            except Exception as ocr_persist_exc:
                warnings.append(f"OCR page provenance save warning: {ocr_persist_exc}")

    proc2 = subprocess.run(
        [sys.executable, str(verify_py), str(tables_json)],
        capture_output=True, text=True,
    )
    verified_json = out_dir / "ledger_verified.json"
    if proc2.returncode != 0 or not verified_json.exists():
        return 0, 0, 0, [f"verify_ledger.py failed: {(proc2.stderr or proc2.stdout).strip()[:200]}"], pdf_extract_info

    raw_data = json.loads(verified_json.read_text(encoding="utf-8"))
    sections = raw_data if isinstance(raw_data, list) else raw_data.get("sections", [])

    # Load per-page extracted text from pages.db so we can extract the real numeric Account Number
    # and RBI 11-char IFSC for each statement section (instead of storing the bank heading string).
    pages_text_map: Dict[int, str] = {}
    pages_db_path_meta = out_dir / "pages.db"
    if pages_db_path_meta.exists():
        try:
            pcon_m = sqlite3.connect(str(pages_db_path_meta))
            try:
                for pno_raw, pcontent in pcon_m.execute("SELECT page, content FROM pages ORDER BY page ASC").fetchall():
                    pages_text_map[int(pno_raw)] = str(pcontent or "")
            finally:
                pcon_m.close()
        except Exception:
            pages_text_map = {}

    def _extract_section_acct_and_ifsc(sec_pages: List[int], sec_label: str) -> Tuple[Optional[str], Optional[str]]:
        # Slice ONLY the statement header BEFORE the transaction table header (Date/Particulars/Withdrawal/Debit)
        # so counterparty IFSCs or accounts inside transaction narrations never bleed into section metadata.
        first_page_txt = ""
        if sec_pages:
            first_p = min(int(p) for p in sec_pages if p)
            first_page_txt = pages_text_map.get(first_p, "")
        plain_full = re.sub(r"<[^>]+>", " ", first_page_txt)
        plain_full = re.sub(r"\s+", " ", plain_full)
        m_tbl_hdr = re.search(
            r"\b(?:Value\s*Date|Txn\s*Date|Tran(?:saction)?\s*Date|Particulars|Narration|Withdrawal|Chq\.?\s*/?\s*Ref)\b",
            plain_full,
            flags=re.IGNORECASE,
        )
        header_only = (sec_label + " " + (plain_full[: m_tbl_hdr.start()] if m_tbl_hdr else plain_full[:600])).strip()
        acct_val: Optional[str] = None
        for apat in (
            r"\bAccount\s*(?:No\.?|Numb[a-z0-9]{1,3}|#)\s*[:\-]?\s*([0-9][0-9\s\-]{7,22})",
            r"\bA\s*/\s*c\s*(?:No\.?|Numb[a-z0-9]{1,3})?\s*[:\-]?\s*([0-9][0-9\s\-]{7,22})",
            r"\bAcct\.?\s*(?:No\.?|Numb[a-z0-9]{1,3})?\s*[:\-]?\s*([0-9][0-9\s\-]{7,22})",
        ):
            ma = re.search(apat, header_only, flags=re.IGNORECASE)
            if ma:
                digits = re.sub(r"\D+", "", ma.group(1))
                if 8 <= len(digits) <= 20:
                    acct_val = digits
                    break
        ifsc_val: Optional[str] = None
        mi = re.search(r"\bIFSC\s*(?:Code)?\s*[:\-]?\s*([A-Z]{4}0[A-Z0-9]{6})\b", header_only, flags=re.IGNORECASE)
        if mi:
            ifsc_val = mi.group(1).upper()
        return acct_val, ifsc_val

    def _parse_iso_day(iso_str: Optional[str]) -> Optional[dt.date]:
        if not iso_str or len(iso_str) < 10:
            return None
        try:
            return dt.date.fromisoformat(iso_str[:10])
        except ValueError:
            return None

    rows_read = 0
    rows_loaded = 0
    rows_rejected = 0
    batch = []
    pages_needing_review: set = set()
    for s_idx, sec in enumerate(sections, 1):
        label = sec.get("label") or sec.get("bank_label") or f"Section_{s_idx}"
        status = sec.get("status", "UNKNOWN")
        diff = sec.get("endpoint_diff", sec.get("balance_diff", "N/A"))
        repaired_list = sec.get("repaired") or []
        repaired_cnt = int(sec.get("math_locked_ocr_repairs") or len(repaired_list))
        sec_pages = sec.get("pages") or []
        sec_acct, sec_ifsc = _extract_section_acct_and_ifsc(sec_pages, label)
        missing_date_cnt = 0
        date_anomaly_cnt = 0
        for rp in repaired_list:
            if isinstance(rp, dict) and rp.get("page"):
                pages_needing_review.add(int(rp["page"]))

        tx_list = sec.get("transactions") or []
        parsed_dts = [parse_datetime_ist(tx.get("date")) for tx in tx_list]
        parsed_days = [_parse_iso_day(d) for d in parsed_dts]

        for idx_tx, tx in enumerate(tx_list):
            rows_read += 1
            narr = tx.get("description") or ""
            mode, utr, cp = extract_bank_mode_and_ref(narr)
            tx_dt = parsed_dts[idx_tx]
            tx_day = parsed_days[idx_tx]
            tx_page = int(tx.get("page") or 0)
            date_anomaly_reasons: List[str] = []
            if not tx_dt:
                missing_date_cnt += 1
                if tx_page:
                    pages_needing_review.add(tx_page)
            elif tx_day is not None:
                # 1. Value-date contradiction check: compare first two dates in narration (Txn Date | Value Date)
                ndates = re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", narr[:56])
                if len(ndates) >= 2:
                    vd_iso = parse_datetime_ist(ndates[1])
                    vd_day = _parse_iso_day(vd_iso)
                    if vd_day is not None and abs((tx_day - vd_day).days) > 10:
                        date_anomaly_reasons.append(f"value_date_mismatch({tx_day}!={vd_day})")
                # 2. Multi-date merged OCR cell check (e.g., 3 dates collapsed into the leading date column)
                first_cell = narr.split("|", 1)[0]
                first_cell_dates = set(re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", first_cell))
                if len(first_cell_dates) >= 2:
                    date_anomaly_reasons.append(f"multi_date_merged_cell({len(first_cell_dates)}_dates)")
                # 3. Official NPCI IMPS RRN Julian-date cross-check (YDDDHHNNNNNN: 12-digit RRN encodes day-of-year)
                rrn_confirmed = False
                if mode == "IMPS" and utr and re.fullmatch(r"\d{12}", utr):
                    rrn_y = int(utr[0])
                    rrn_ddd = int(utr[1:4])
                    if rrn_y == (tx_day.year % 10) and 1 <= rrn_ddd <= 366:
                        try:
                            rrn_day = dt.date(tx_day.year, 1, 1) + dt.timedelta(days=rrn_ddd - 1)
                            if abs((tx_day - rrn_day).days) <= 2:
                                rrn_confirmed = True
                            elif abs((tx_day - rrn_day).days) > 7:
                                date_anomaly_reasons.append(f"imps_rrn_date_mismatch({tx_day}!=rrn:{rrn_day})")
                        except ValueError:
                            pass
                # 4. Rolling local-median chronological outlier check (10-neighbor window [idx-5..idx+5]
                #    resists multi-row OCR bursts without falsely flagging healthy neighbors!)
                if not rrn_confirmed:
                    nbr_days = sorted(
                        parsed_days[j]
                        for j in range(max(0, idx_tx - 5), min(len(parsed_days), idx_tx + 6))
                        if j != idx_tx and parsed_days[j] is not None
                    )
                    if len(nbr_days) >= 3:
                        med_day = nbr_days[len(nbr_days) // 2]
                        if abs((tx_day - med_day).days) > 35:
                            date_anomaly_reasons.append(f"out_of_sequence({tx_day} vs local_median={med_day})")
                if date_anomaly_reasons:
                    date_anomaly_cnt += 1
                    if tx_page:
                        pages_needing_review.add(tx_page)

            deb_v = parse_decimal(tx.get("debit"))
            cred_v = parse_decimal(tx.get("credit"))
            amt_v = parse_decimal(tx.get("amount"))
            bal_v = parse_decimal(tx.get("balance"))
            extra_obj: Dict[str, Any] = {
                "index": tx.get("index"),
                "section_label": label,
                "opening_balance": sec.get("opening_balance"),
                "closing_balance": sec.get("closing_balance"),
            }
            if date_anomaly_reasons:
                extra_obj["date_anomaly"] = True
                extra_obj["date_anomaly_reasons"] = date_anomaly_reasons
            batch.append((
                file_id, display_name, label, tx_page,
                sec_acct, None, sec_ifsc, tx_dt, narr,
                float(deb_v) if deb_v is not None else None,
                float(cred_v) if cred_v is not None else None,
                float(amt_v) if amt_v is not None else None,
                (tx.get("type") or "").upper() or None,
                float(bal_v) if bal_v is not None else None,
                mode, cp, utr, None, None,
                1 if tx.get("repaired") else 0,
                json.dumps(extra_obj),
            ))
            rows_loaded += 1
        # Check if any repaired rows occurred on a native digital (non-OCR) page -> flag for review
        digital_pages = {
            int(ps.get("page") or 0)
            for ps in (meta_obj.get("page_stats") or [])
            if isinstance(ps, dict) and str(ps.get("mode") or "").lower() in ("digital", "digital_layout")
        }
        all_digital_pdf = (
            str(meta_obj.get("mode") or "").lower() == "digital"
            or (ftype == "NATIVE_PDF" and int(meta_obj.get("ocr_pages") or 0) == 0)
        )
        skipped_ocr_pages = [int(p) for p in (meta_obj.get("skipped_ocr_pages") or []) if p]
        if skipped_ocr_pages:
            status = "NEEDS_REVIEW"
        tx_pages = {int(tx.get("page") or 0) for tx in tx_list if tx.get("page")}
        if repaired_cnt > 0 and (all_digital_pdf or (tx_pages and tx_pages.issubset(digital_pages))):
            status = "NEEDS_REVIEW"
            warn_parts = [f"PDF {label}: {status} ({sec.get('total_entries', 0)} entries, endpoint_diff={diff})", "native_digital_balance_repair_needs_review"]
        else:
            warn_parts = [f"PDF {label}: {status} ({sec.get('total_entries', 0)} entries, endpoint_diff={diff})"]
        if skipped_ocr_pages:
            warn_parts.append(f"ocr_pages_skipped_pending_io_confirmation={skipped_ocr_pages}")
        if repaired_cnt > 0:
            warn_parts.append(f"math_locked_ocr_repairs={repaired_cnt}")
        if missing_date_cnt > 0:
            warn_parts.append(f"missing_dates={missing_date_cnt}")
        if date_anomaly_cnt > 0:
            warn_parts.append(f"date_anomalies={date_anomaly_cnt}")
        # Check printed_summaries (verify_ledger.py) against BOTH verified debit AND credit sums (incl. 0.00 and ordered Debit/Credit)
        ver_deb = parse_decimal(sec.get("debit_sum"))
        ver_cred = parse_decimal(sec.get("credit_sum"))
        for es in (sec.get("printed_summaries") or sec.get("extra_summaries") or []):
            es_txt = str(es.get("text") or "")
            if not re.search(r"grand\s*total|total|summary", es_txt, re.IGNORECASE):
                continue
            raw_amts = es.get("amounts")
            if isinstance(raw_amts, list) and raw_amts:
                printed_amts = [parse_decimal(a) for a in raw_amts]
            else:
                printed_amts = [parse_decimal(m) for m in re.findall(r"\d[\d,]*\.\d{2}", es_txt)]
            printed_amts = [a for a in printed_amts if a is not None and a >= Decimal("0")]
            if printed_amts and ver_deb is not None and ver_cred is not None:
                if len(printed_amts) == 2:
                    if re.search(r"\bcredit\b.*\bdebit\b|\bdeposit\b.*\bwithdrawal\b", es_txt, re.IGNORECASE):
                        # Explicit credit-first column order: [Credit/Deposit, Debit/Withdrawal]
                        cred_ok = abs(printed_amts[0] - ver_cred) <= Decimal("0.01")
                        deb_ok = abs(printed_amts[1] - ver_deb) <= Decimal("0.01")
                    else:
                        # Standard Indian bank statement column order: [Debit/Withdrawal, Credit/Deposit]
                        deb_ok = abs(printed_amts[0] - ver_deb) <= Decimal("0.01")
                        cred_ok = abs(printed_amts[1] - ver_cred) <= Decimal("0.01")
                else:
                    deb_ok = any(abs(a - ver_deb) <= Decimal("0.01") for a in printed_amts)
                    cred_ok = any(abs(a - ver_cred) <= Decimal("0.01") for a in printed_amts)
                if not (deb_ok and cred_ok):
                    es_page = int(es.get("page") or 0)
                    if es_page:
                        pages_needing_review.add(es_page)
                    side_notes = []
                    if not deb_ok:
                        side_notes.append(f"verified_debit={ver_deb}")
                    if not cred_ok:
                        side_notes.append(f"verified_credit={ver_cred}")
                    warn_parts.append(
                        f"printed_summary_ocr_conflict(p{es_page}): {', '.join(side_notes)} vs printed={','.join(str(a) for a in printed_amts[:4])}"
                    )
        warnings.append(" | ".join(warn_parts))
        for ur in (sec.get("unresolved") or sec.get("unresolved_rows") or []):
            rows_read += 1
            rows_rejected += 1
            u_page = int(ur.get("page") or 0) if isinstance(ur, dict) else 0
            u_reason = str(ur.get("reason", "Unresolved ledger row")) if isinstance(ur, dict) else str(ur)[:160]
            con.execute(
                "INSERT INTO rejected_rows (file_id,source_file,sheet_name,source_row,reason,raw_preview) VALUES (?,?,?,?,?,?)",
                (file_id, display_name, label, u_page, u_reason, str(ur)[:220]),
            )
    if batch:
        con.executemany(
            """INSERT INTO bank_transactions
               (file_id,source_file,sheet_name,source_row_or_page,account_no,account_role,bank_ifsc,
                txn_datetime,narration,debit,credit,amount,txn_type,balance,mode,counterparty_account,
                utr_ref,kyc_mobile_norm,sms_alert_mobile_norm,repaired,extra_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            batch,
        )
    # Mark any scanned bank PDF page with math-repaired or missing-date rows as needs_review=true (FR-6.4)
    if pages_needing_review and getattr(con, "backend", "") == "postgresql":
        try:
            with con._con.cursor() as pg_cur:
                pg_cur.execute(
                    "UPDATE public.ocr_pages SET needs_review = TRUE WHERE file_id = %s AND page_number = ANY(%s)",
                    (file_id, sorted(pages_needing_review)),
                )
            con.commit()
        except Exception:
            pass
    skipped_ocr_pages_top = [int(p) for p in (meta_obj.get("skipped_ocr_pages") or []) if p]
    if skipped_ocr_pages_top:
        warnings.append(f"OCR pages skipped pending IO confirmation (FR-6.2): pages={skipped_ocr_pages_top}")
        if pdf_extract_info is not None:
            pdf_extract_info["skipped_ocr_pages"] = skipped_ocr_pages_top
    if rows_loaded == 0 and not warnings:
        warnings.append("no_bank_rows_extracted_check_for_scanned_or_stamped_pages")
    return rows_read, rows_loaded, rows_rejected, warnings, pdf_extract_info


def _ingest_single_item(
    con: Any,
    item: Dict[str, Any],
    fpath: Path,
    overrides: Dict[str, str],
    allow_ocr: bool,
    password: Optional[str],
    totals: Dict[str, int],
    summary_files: List[Dict[str, Any]],
    *,
    resume_from_page: int = 0,
    existing_file_id: Optional[int] = None,
    page_checkpoint_cb: Optional[Any] = None,
) -> Dict[str, Any]:
    fname = item["file_name"]
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    ftype = item["file_type"]
    rtype = item["record_type"]

    # Password-protected or unsupported files
    if item["status"] in {"unsupported", "password_required"} or (
        rtype == "OTHER" and ftype not in {"NATIVE_PDF", "SCANNED_PDF", "DOCX", "PPTX", "DOC", "PPT", "TEXT"}
    ):
        status_out = "password_required" if item["status"] == "password_required" else "skipped"
        cur = con.execute(
            """INSERT INTO source_files (file_name,file_path,size_bytes,sha256,file_type,record_type,status,warnings_json,ingested_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (fname, str(fpath), item["size_bytes"], item["sha256"], ftype, rtype, status_out, json.dumps([item.get("note") or "Unsupported or unclassified file"]), now_iso),
        )
        totals["files_skipped"] += 1
        entry = {"file_name": fname, "sha256": item["sha256"], "record_type": rtype, "status": status_out, "reason": item.get("note") or "Unsupported or unclassified", "file_id": cur.lastrowid}
        summary_files.append(entry)
        return entry

    pending_media_update = False
    if existing_file_id is not None:
        file_id = existing_file_id
        con.execute("UPDATE source_files SET status='processing' WHERE file_id=?", (file_id,))
    else:
        # Universal idempotent duplicate-ingestion guard (PostgreSQL & SQLite):
        # Skip files whose exact SHA-256 is already ingested in this case so repeated
        # runs never duplicate CDR/bank/CAF rows.
        dup_sha = item.get("sha256")
        if dup_sha:
            if getattr(con, "backend", "sqlite") == "postgresql":
                dup_row = con.execute(
                    "SELECT file_id, file_name, rows_loaded FROM public.source_files WHERE case_id=? AND sha256=? AND status='ingested' LIMIT 1",
                    (con.case_id, dup_sha),
                ).fetchone()
            else:
                dup_row = con.execute(
                    "SELECT file_id, file_name, rows_loaded FROM source_files WHERE sha256=? AND status='ingested' LIMIT 1",
                    (dup_sha,),
                ).fetchone()
            if dup_row:
                is_map = isinstance(dup_row, dict) or hasattr(dup_row, "keys")
                dup_file_id = int(dup_row["file_id"] if is_map else dup_row[0])
                dup_file_name = dup_row["file_name"] if is_map else dup_row[1]
                dup_rows_loaded = int((dup_row["rows_loaded"] if is_map else dup_row[2]) or 0)
                totals["files_skipped"] += 1
                totals["files_skipped_duplicate"] = totals.get("files_skipped_duplicate", 0) + 1
                entry = {
                    "file_id": dup_file_id,
                    "file_name": fname,
                    "sha256": dup_sha,
                    "file_type": ftype,
                    "record_type": rtype,
                    "status": "already_ingested",
                    "existing_file_name": dup_file_name,
                    "rows_loaded": 0,
                    "existing_rows_loaded": dup_rows_loaded,
                    "reason": "Identical SHA-256 already ingested in this case (skipped to prevent duplicate rows)",
                }
                summary_files.append(entry)
                return entry
        # Same-case OCR enrichment: if this file was previously recorded as 'pending_ocr'
        # (EXIF-only image or unconfirmed scanned PDF):
        # - when allow_ocr=True: promote the existing file_id cleanly (zero duplicate source_files/evidence_media rows)
        # - when allow_ocr=False: return idempotent pending_ocr entry without inserting a second row
        pending_media_update = False
        if dup_sha:
            if getattr(con, "backend", "sqlite") == "postgresql":
                pend_row = con.execute(
                    "SELECT file_id FROM public.source_files WHERE case_id=? AND sha256=? AND status='pending_ocr' LIMIT 1",
                    (con.case_id, dup_sha),
                ).fetchone()
            else:
                pend_row = con.execute(
                    "SELECT file_id FROM source_files WHERE sha256=? AND status='pending_ocr' LIMIT 1",
                    (dup_sha,),
                ).fetchone()
            if pend_row and not allow_ocr:
                is_map_p = isinstance(pend_row, dict) or hasattr(pend_row, "keys")
                pid = int(pend_row["file_id"] if is_map_p else pend_row[0])
                entry = {
                    "file_id": pid,
                    "file_name": fname,
                    "file_type": ftype,
                    "record_type": rtype,
                    "status": "pending_ocr",
                    "rows_read": 0,
                    "rows_loaded": 0,
                    "rows_rejected": 0,
                    "warnings": ["File already awaiting explicit IO OCR confirmation (--ocr)"],
                }
                summary_files.append(entry)
                return entry
            if pend_row and allow_ocr:
                is_map_p = isinstance(pend_row, dict) or hasattr(pend_row, "keys")
                file_id = int(pend_row["file_id"] if is_map_p else pend_row[0])
                con.execute("UPDATE source_files SET status='processing', ingested_at=? WHERE file_id=?", (now_iso, file_id))
                pending_media_update = (ftype == "IMAGE")
            else:
                cur = con.execute(
                    """INSERT INTO source_files (file_name,file_path,size_bytes,sha256,file_type,record_type,status,ingested_at)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (fname, str(fpath), item["size_bytes"], item["sha256"], ftype, rtype, "processing", now_iso),
                )
                file_id = cur.lastrowid
        else:
            cur = con.execute(
                """INSERT INTO source_files (file_name,file_path,size_bytes,sha256,file_type,record_type,status,ingested_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (fname, str(fpath), item["size_bytes"], item["sha256"], ftype, rtype, "processing", now_iso),
            )
            file_id = cur.lastrowid
    forced = overrides.get(fname) or overrides.get(fpath.name)

    try:
        r_read = r_load = r_rej = 0
        hdr_row: Optional[int] = None
        warns: List[str] = []
        meta: List[str] = []
        pdf_extract_info: Optional[Dict[str, Any]] = None

        if ftype in {"CSV", "TSV", "XLSX", "XLS", "HTML_XLS", "ODS"}:
            r_read, r_load, r_rej, hdr_row, warns, meta = _ingest_tabular_file(
                con, file_id, fname, fpath, rtype, forced_type=forced, password=password,
            )
        elif ftype in {"NATIVE_PDF", "SCANNED_PDF"} and rtype == "CAF":
            # Try table-based CAF first on native PDFs, then regex text/OCR CAF
            table_loaded = 0
            if ftype == "NATIVE_PDF":
                sheets = _extract_pdf_tables_as_sheets(fpath)
                if sheets:
                    tr, tl, tj, hdr_row, tw, tm = _ingest_sheet_stream(con, file_id, fname, sheets, "CAF", "CAF")
                    r_read += tr
                    r_load += tl
                    r_rej += tj
                    table_loaded = tl
                    warns.extend(tw)
                    meta.extend(tm)
            if table_loaded == 0:
                if ftype == "SCANNED_PDF" and not allow_ocr:
                    warns.append("Scanned CAF PDF requires OCR confirmation; skipped")
                else:
                    recs, rejs = parse_caf_text_pdf(
                        fpath, allow_ocr=allow_ocr, con=con, file_id=file_id, display_name=fname
                    )
                    r_read += len(recs) + len(rejs)
                    r_load += len(recs)
                    r_rej += len(rejs)
                    for rec in recs:
                        act_imei = norm_digits(rec.get("imei_at_activation"))
                        con.execute(
                            """INSERT INTO caf_records
                               (file_id,source_file,sheet_name,source_row_or_page,mobile_raw,mobile_norm,subscriber_name,
                                father_spouse_name,dob,address,id_type,id_number,sim_iccid,imei_at_activation,imei_tac14,
                                activation_date,operator,circle,extra_json)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                file_id, fname, "PDF", rec["source_page"], rec.get("mobile"), norm_phone(rec.get("mobile")),
                                rec.get("subscriber_name"), rec.get("father_spouse_name"),
                                parse_datetime_ist(rec.get("dob")) or rec.get("dob"),
                                rec.get("address"), rec.get("id_type"), rec.get("id_number"),
                                norm_digits(rec.get("sim_iccid")), act_imei, norm_imei_tac14(act_imei),
                                parse_datetime_ist(rec.get("activation_date")) or rec.get("activation_date"),
                                rec.get("operator"), rec.get("circle"), None,
                            ),
                        )
                    for rj in rejs:
                        con.execute(
                            "INSERT INTO rejected_rows (file_id,source_file,sheet_name,source_row,reason,raw_preview) VALUES (?,?,?,?,?,?)",
                            (file_id, fname, "PDF", rj["row"], rj["reason"], rj["preview"]),
                        )
        elif ftype in {"NATIVE_PDF", "SCANNED_PDF"} and rtype == "BANK_STATEMENT":
            r_read, r_load, r_rej, warns, pdf_extract_info = _ingest_bank_pdf(
                con, file_id, fname, fpath, allow_ocr=allow_ocr, sha256_hex=item["sha256"],
            )
        elif ftype in {"NATIVE_PDF", "SCANNED_PDF"} and rtype in {"CDR", "IPDR", "NCRP_TRAIL", "CELL_TOWER", "OTHER"}:
            if ftype == "NATIVE_PDF":
                sheets = _extract_pdf_tables_as_sheets(fpath)
                if sheets:
                    r_read, r_load, r_rej, hdr_row, warns, meta = _ingest_sheet_stream(
                        con, file_id, fname, sheets, rtype, forced_type=forced,
                    )
                if r_load == 0:
                    # Store raw text in evidence_documents as fallback
                    import pdfplumber
                    with pdfplumber.open(str(fpath)) as pdf:
                        full_txt = "\n\n".join((p.extract_text() or "") for p in pdf.pages)
                    if full_txt.strip():
                        con.execute(
                            "INSERT INTO evidence_documents (file_id,source_file,doc_type,section_or_page,text_content,tables_count) VALUES (?,?,?,?,?,?)",
                            (file_id, fname, "PDF", f"{len(pdf.pages)} pages", full_txt[:200000], 0),
                        )
                        r_read, r_load = 1, 1
            else:
                if not allow_ocr:
                    warns.append("Scanned PDF requires explicit IO OCR confirmation (FR-6.2); skipped")
                else:
                    # Page-by-page fault-isolated & resumable OCR (Section 16 Reliability + FR-6)
                    import pymupdf  # type: ignore
                    doc = pymupdf.open(str(fpath))
                    n_pages = len(doc)
                    doc.close()
                    start_idx = max(0, min(int(resume_from_page or 0), n_pages))
                    page_texts: List[str] = []
                    is_pg_con = getattr(con, "backend", "") == "postgresql"
                    for page_idx in range(start_idx, n_pages):
                        pno = page_idx + 1
                        try:
                            p_txt, p_conf, p_lang, p_engine = _ocr_pdf_page_auto(fpath, page_idx, ocr_lang=None)
                            if is_pg_con:
                                needs_rev = bool(p_conf is None or p_conf < _ocr_conf_threshold())
                                with con._con.cursor() as pg_cur:
                                    pg_cur.execute(
                                        """
                                        INSERT INTO public.ocr_pages
                                            (case_id, file_id, source_file, page_number, extract_label, ocr_engine,
                                             languages, confidence_score, needs_review, extracted_text)
                                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                        ON CONFLICT (file_id, page_number)
                                        DO UPDATE SET ocr_engine = EXCLUDED.ocr_engine,
                                                      languages = EXCLUDED.languages,
                                                      confidence_score = EXCLUDED.confidence_score,
                                                      needs_review = EXCLUDED.needs_review,
                                                      extracted_text = EXCLUDED.extracted_text
                                        """,
                                        (con.case_id, file_id, fname, pno, "processed extract (OCR)", p_engine, p_lang, p_conf, needs_rev, p_txt),
                                    )
                                con.commit()
                            if p_txt.strip():
                                page_texts.append(p_txt)
                            r_read += 1
                            r_load += 1
                        except Exception as page_exc:
                            # Section 16: failure of a single OCR page must NEVER halt the batch
                            r_read += 1
                            r_rej += 1
                            warns.append(f"OCR page {pno} failed: {page_exc}")
                            con.execute(
                                "INSERT INTO rejected_rows (file_id,source_file,sheet_name,source_row,reason,raw_preview) VALUES (?,?,?,?,?,?)",
                                (file_id, fname, "OCR", pno, f"OCR page error: {page_exc}", ""),
                            )
                            if is_pg_con:
                                con.commit()
                        if page_checkpoint_cb is not None:
                            page_checkpoint_cb(pno, n_pages, file_id)
                    if is_pg_con and start_idx > 0:
                        # Reassemble all previously checkpointed + newly OCR'd pages into evidence_documents
                        with con._con.cursor() as pg_cur:
                            pg_cur.execute(
                                "SELECT extracted_text FROM public.ocr_pages WHERE file_id = %s ORDER BY page_number ASC",
                                (file_id,),
                            )
                            page_texts = [str(r["extracted_text"] or "") for r in pg_cur.fetchall() if str(r["extracted_text"] or "").strip()]
                    joined = "\n\n".join(p for p in page_texts if p.strip())
                    if joined.strip():
                        con.execute(
                            "INSERT INTO evidence_documents (file_id,source_file,doc_type,section_or_page,text_content,tables_count) VALUES (?,?,?,?,?,?)",
                            (file_id, fname, "SCANNED_PDF_OCR", f"processed extract (OCR) ({n_pages} pages)", joined[:200000], 0),
                        )
                        # Post-OCR content re-classification for generic-filename scans (e.g. scan001.pdf):
                        # if OCR reveals bank statement or CAF evidence, promote record_type and parse structured rows!
                        if rtype == "OTHER" and not forced:
                            jlow = joined.lower()
                            post_bank_hits = sum(
                                1 for k in (
                                    "statement of account", "account statement", "opening balance",
                                    "closing balance", "withdrawal", "deposit", "debit", "credit",
                                    "ifsc", "narration", "particulars", "account number", "account no",
                                )
                                if k in jlow
                            )
                            post_caf_hits = sum(
                                1 for k in (
                                    "customer application form", "subscriber name", "iccid",
                                    "sim number", "activation date", "circle", "imei",
                                )
                                if k in jlow
                            )
                            if post_bank_hits >= 3 and post_bank_hits >= post_caf_hits:
                                rtype = "BANK_STATEMENT"
                                con.execute(
                                    "UPDATE source_files SET record_type = ? WHERE file_id = ?",
                                    (rtype, file_id),
                                )
                                b_read, b_load, b_rej, b_warns, pdf_extract_info = _ingest_bank_pdf(
                                    con, file_id, fname, fpath, allow_ocr=True, sha256_hex=item["sha256"],
                                )
                                r_read = max(r_read, b_read)
                                r_load = b_load
                                r_rej += b_rej
                                warns.extend(b_warns)
                                warns.append("post_ocr_reclassified_as_bank_statement")
                            elif post_caf_hits >= 3:
                                rtype = "CAF"
                                con.execute(
                                    "UPDATE source_files SET record_type = ? WHERE file_id = ?",
                                    (rtype, file_id),
                                )
                                recs, rejs = parse_caf_text_pdf(
                                    fpath, allow_ocr=True, con=con, file_id=file_id, display_name=fname,
                                )
                                for rec in recs:
                                    act_imei = norm_digits(rec.get("imei_at_activation"))
                                    con.execute(
                                        """INSERT INTO caf_records
                                           (file_id,source_file,sheet_name,source_row_or_page,mobile_raw,mobile_norm,subscriber_name,
                                            father_spouse_name,dob,address,id_type,id_number,activation_date,circle,operator,
                                            sim_iccid,imei_at_activation,extra_json)
                                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                        (
                                            file_id, fname, "PDF_OCR_CAF", rec.get("page", 1),
                                            rec.get("mobile_raw"), rec.get("mobile_norm"), rec.get("subscriber_name"),
                                            rec.get("father_spouse_name"), rec.get("dob"), rec.get("address"),
                                            rec.get("id_type"), rec.get("id_number"), rec.get("activation_date"),
                                            rec.get("circle"), rec.get("operator"), rec.get("sim_iccid"),
                                            act_imei, json.dumps({"source": "post_ocr_reclassified_caf"}),
                                        ),
                                    )
                                r_read = max(r_read, len(recs) + len(rejs))
                                r_load = max(r_load, len(recs))
                                r_rej += len(rejs)
                                warns.append("post_ocr_reclassified_as_caf")
        elif ftype == "IMAGE":
            r_read, r_load, r_rej, warns = _ingest_image_file(
                con, file_id, fname, fpath, allow_ocr=allow_ocr, existing_media_update=pending_media_update
            )
        elif ftype in {"DOCX", "PPTX", "DOC", "PPT"}:
            r_read, r_load, r_rej, warns = _ingest_office_doc(con, file_id, fname, fpath, forced_type=forced)
        elif ftype == "EML":
            r_read, r_load, r_rej, warns = _ingest_eml_file(con, file_id, fname, fpath)
        elif ftype == "TEXT" and rtype in {"WHATSAPP_CHAT", "TELEGRAM_CHAT"}:
            r_read, r_load, r_rej, warns = _ingest_chat_file(con, file_id, fname, fpath, rtype)
        elif ftype == "TEXT":
            r_read, r_load, r_rej, warns = _ingest_text_document(con, file_id, fname, fpath)
        else:
            warns = [f"No parser registered for {ftype}/{rtype}"]

        if (not allow_ocr and ftype in {"IMAGE", "SCANNED_PDF"}) or (
            isinstance(pdf_extract_info, dict) and bool(pdf_extract_info.get("skipped_ocr_pages"))
        ):
            status = "pending_ocr"
        else:
            status = "ingested" if r_load > 0 else "warning_empty"
        con.execute(
            """UPDATE source_files
               SET status=?, header_row=?, rows_read=?, rows_loaded=?, rows_rejected=?, warnings_json=?, metadata_json=?
               WHERE file_id=?""",
            (status, hdr_row, r_read, r_load, r_rej, json.dumps(warns), json.dumps(meta[:30]), file_id),
        )
        totals["files_processed"] += 1
        totals["rows_read"] += r_read
        totals["rows_loaded"] += r_load
        totals["rows_rejected"] += r_rej

        rej_sample = [
            {"row": r[0], "reason": r[1]}
            for r in con.execute("SELECT source_row, reason FROM rejected_rows WHERE file_id=? LIMIT 5", (file_id,)).fetchall()
        ]
        file_summary_entry: Dict[str, Any] = {
            "file_id": file_id,
            "file_name": fname,
            "sha256": item["sha256"],
            "file_type": ftype,
            "record_type": rtype,
            "status": status,
            "header_row": hdr_row,
            "rows_read": r_read,
            "rows_loaded": r_load,
            "rows_rejected": r_rej,
            "rejected_sample": rej_sample,
            "warnings": warns,
        }
        if pdf_extract_info:
            file_summary_entry["pdf_extract"] = pdf_extract_info
        summary_files.append(file_summary_entry)
        return file_summary_entry
    except PasswordProtectedError as pe:
        con.execute(
            "UPDATE source_files SET status='password_required', warnings_json=? WHERE file_id=?",
            (json.dumps([str(pe)]), file_id),
        )
        totals["files_skipped"] += 1
        entry = {"file_id": file_id, "file_name": fname, "sha256": item["sha256"], "record_type": rtype, "status": "password_required", "reason": str(pe)}
        summary_files.append(entry)
        return entry
    except Exception as e:
        try:
            con.execute(
                "UPDATE source_files SET status='error', warnings_json=? WHERE file_id=?",
                (json.dumps([f"Parser error: {e}"]), file_id),
            )
        except Exception:
            if hasattr(con, "rollback"):
                con.rollback()
        totals["files_skipped"] += 1
        entry = {"file_id": file_id, "file_name": fname, "sha256": item["sha256"], "record_type": rtype, "status": "error", "reason": str(e)}
        summary_files.append(entry)
        return entry


def _load_cyber_db_module():
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import cyber_db
    return cyber_db


def _should_use_postgres(db_arg: Optional[str], case_id: Optional[int], pg_dsn: Optional[str]) -> bool:
    if pg_dsn or case_id is not None:
        return True
    if db_arg and db_arg.strip() and db_arg.strip().lower().startswith(("postgresql://", "postgres://")):
        return True
    if db_arg and db_arg.strip() and db_arg.strip() != "__AUTO__":
        return False
    return bool(os.environ.get("CYBERARC_DATABASE_URL", "").strip() or os.environ.get("CYBERARC_CASE_ID", "").strip())


def ingest_records(
    target: Path,
    db_path: Optional[Path] = None,
    selected_files: Optional[List[str]] = None,
    overrides: Optional[Dict[str, str]] = None,
    allow_ocr: bool = False,
    password: Optional[str] = None,
    *,
    case_id: Optional[int] = None,
    pg_dsn: Optional[str] = None,
    crime_number: Optional[str] = None,
    username: Optional[str] = None,
    resume_job_id: Optional[int] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    overrides = overrides or {}
    sel_set = set(selected_files) if selected_files else None
    actor_user = username or os.environ.get("CYBERARC_USER", "io_default")

    use_pg = pg_dsn is not None or case_id is not None or db_path is None
    resolved_case_id: Optional[int] = case_id
    cdb = None

    if use_pg:
        cdb = _load_cyber_db_module()
        if resolved_case_id is None:
            env_cid = os.environ.get("CYBERARC_CASE_ID", "").strip()
            if env_cid.isdigit():
                resolved_case_id = int(env_cid)
            else:
                with cdb.connect_pg(pg_dsn) as raw_con:
                    resolved_case_id = cdb.ensure_default_case(
                        raw_con,
                        crime_number=crime_number or f"CASE-{target.name}",
                        evidence_folder=str(target if target.is_dir() else target.parent),
                        username=actor_user,
                    )
        con: Any = cdb.open_case_pg(resolved_case_id, pg_dsn, readonly_views=False)
    else:
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con = _open_db(db_path)
        con.executescript(SCHEMA_SQL)
        _ensure_fts(con)

    summary_files: List[Dict[str, Any]] = []
    totals = {"files_processed": 0, "files_skipped": 0, "rows_read": 0, "rows_loaded": 0, "rows_rejected": 0}
    job_id: Optional[int] = None
    job_summary: Optional[Dict[str, Any]] = None

    files = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file() and not p.name.startswith("."))

    if use_pg and cdb is not None and resolved_case_id is not None:
        # Section 16 Reliability: build persistent job manifest & checkpoint every file/page independently
        candidate_manifest: List[Dict[str, Any]] = []
        zip_temps: List[Any] = []
        try:
            for p in files:
                if p.suffix.lower() in ARCHIVE_EXTS:
                    try:
                        ztmp = tempfile.TemporaryDirectory(prefix="zip_ingest_")
                        zip_temps.append(ztmp)
                        inner_files, _ = _safe_extract_zip(p, Path(ztmp.name))
                        for disp, inner_p in inner_files:
                            if sel_set is not None and disp not in sel_set and p.name not in sel_set and inner_p.name not in sel_set:
                                continue
                            it = _scan_single_file(inner_p, disp, overrides, password=password)
                            candidate_manifest.append({
                                "file_name": disp,
                                "file_path": f"{p.resolve()}::{inner_p.name}",
                                "actual_path": inner_p,
                                "scan_item": it,
                                "sha256": it["sha256"],
                                "file_type": it.get("file_type", ""),
                                "record_type": it.get("record_type", ""),
                            })
                    except Exception as ze:
                        totals["files_skipped"] += 1
                        summary_files.append({"file_name": p.name, "sha256": sha256_file(p), "record_type": "OTHER", "status": "error", "reason": f"ZIP error: {ze}"})
                else:
                    if sel_set is not None and p.name not in sel_set and str(p) not in sel_set:
                        continue
                    it = _scan_single_file(p, p.name, overrides, password=password)
                    candidate_manifest.append({
                        "file_name": p.name,
                        "file_path": str(p.resolve()),
                        "actual_path": p,
                        "scan_item": it,
                        "sha256": it["sha256"],
                        "file_type": it.get("file_type", ""),
                        "record_type": it.get("record_type", ""),
                    })

            job_info = cdb.create_or_resume_ingestion_job(
                con._con,
                resolved_case_id,
                str(target.resolve()),
                candidate_manifest,
                resume_job_id=resume_job_id,
                username=actor_user,
                options={"allow_ocr": allow_ocr, "overrides": overrides},
            )
            job_id = int(job_info["job_id"])
            item_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {
                (r["file_path"], r["file_name"]): r for r in job_info["items"]
            }

            for cand in candidate_manifest:
                jitem = item_lookup.get((cand["file_path"], cand["file_name"]))
                if jitem and jitem["status"] in ("COMPLETED", "SKIPPED"):
                    # Already completed in an earlier run; skip cleanly on resume without duplicates
                    summary_files.append({
                        "file_name": cand["file_name"],
                        "sha256": cand["sha256"],
                        "record_type": cand["record_type"],
                        "status": "resumed_already_completed",
                        "source_file_id": jitem.get("source_file_id"),
                    })
                    continue

                item_id = int(jitem["item_id"]) if jitem else None
                resume_page = int(jitem.get("last_completed_page") or 0) if jitem else 0
                existing_fid = int(jitem["source_file_id"]) if (jitem and jitem.get("source_file_id")) else None
                if item_id is not None:
                    cdb.mark_job_item_running(con._con, item_id)

                def _on_page_done(pno: int, n_pages: int, fid: int, _iid: Optional[int] = item_id) -> None:
                    if _iid is not None:
                        cdb.update_job_item_page(con._con, _iid, pno, n_pages, source_file_id=fid)

                try:
                    entry = _ingest_single_item(
                        con,
                        cand["scan_item"],
                        cand["actual_path"],
                        overrides,
                        allow_ocr,
                        password,
                        totals,
                        summary_files,
                        resume_from_page=resume_page,
                        existing_file_id=existing_fid,
                        page_checkpoint_cb=_on_page_done,
                    )
                    con.commit()
                    if item_id is not None:
                        st = str(entry.get("status") or "")
                        reason_txt = str(entry.get("reason") or "")
                        if st in ("ingested", "warning_empty", "already_ingested"):
                            item_st = "COMPLETED"
                        elif st == "password_required" or (st == "skipped" and not reason_txt.lower().startswith("unreadable")):
                            item_st = "SKIPPED"
                        else:
                            item_st = "FAILED"
                        cdb.complete_job_item(
                            con._con,
                            item_id,
                            status=item_st,
                            rows_read=int(entry.get("rows_read") or 0),
                            rows_loaded=int(entry.get("rows_loaded") or 0),
                            rows_rejected=int(entry.get("rows_rejected") or 0),
                            source_file_id=entry.get("file_id"),
                            error_message=str(entry.get("reason") or ""),
                        )
                except Exception as file_exc:
                    # Section 16: isolate failure of a single file so the rest of the batch continues
                    con.rollback()
                    totals["files_skipped"] += 1
                    summary_files.append({
                        "file_name": cand["file_name"],
                        "sha256": cand["sha256"],
                        "record_type": cand["record_type"],
                        "status": "error",
                        "reason": str(file_exc),
                    })
                    if item_id is not None:
                        cdb.complete_job_item(
                            con._con,
                            item_id,
                            status="FAILED",
                            error_message=str(file_exc),
                        )

            job_summary = cdb.finalize_ingestion_job(con._con, job_id)
        finally:
            for ztmp in zip_temps:
                try:
                    ztmp.cleanup()
                except Exception:
                    pass
    else:
        for p in files:
            if p.suffix.lower() in ARCHIVE_EXTS:
                try:
                    with tempfile.TemporaryDirectory(prefix="zip_ingest_") as ztmp:
                        inner_files, _ = _safe_extract_zip(p, Path(ztmp))
                        for disp, inner_p in inner_files:
                            if sel_set is not None and disp not in sel_set and p.name not in sel_set and inner_p.name not in sel_set:
                                continue
                            item = _scan_single_file(inner_p, disp, overrides, password=password)
                            _ingest_single_item(con, item, inner_p, overrides, allow_ocr, password, totals, summary_files)
                except Exception as e:
                    totals["files_skipped"] += 1
                    summary_files.append({"file_name": p.name, "sha256": sha256_file(p), "record_type": "OTHER", "status": "error", "reason": f"ZIP error: {e}"})
            else:
                if sel_set is not None and p.name not in sel_set and str(p) not in sel_set:
                    continue
                item = _scan_single_file(p, p.name, overrides, password=password)
                _ingest_single_item(con, item, p, overrides, allow_ocr, password, totals, summary_files)

    if not use_pg:
        con.executescript(INDEX_SQL)
    else:
        con.append_audit(
            "parse",
            username=actor_user,
            source_file_ref=str(target.resolve()),
            details={
                "job_id": job_id,
                "resumed_job_id": resume_job_id,
                "job_status": job_summary.get("status") if job_summary else None,
                "files_processed": totals["files_processed"],
                "files_skipped": totals["files_skipped"],
                "rows_read": totals["rows_read"],
                "rows_loaded": totals["rows_loaded"],
                "rows_rejected": totals["rows_rejected"],
                "allow_ocr": allow_ocr,
            },
        )
    con.commit()
    if use_pg and totals["rows_loaded"] > 0:
        # Per PostgreSQL 18 Documentation (Section 14.4.8, Populating a Database):
        # refresh planner statistics immediately after bulk ingestion so the first
        # cold query uses accurate row estimates and indexes.
        try:
            raw_pg = getattr(con, "_con", None)
            if raw_pg is not None:
                with raw_pg.cursor() as acur:
                    acur.execute(
                        "ANALYZE public.source_files, public.cdr_records, public.bank_transactions, "
                        "public.caf_records, public.ipdr_records"
                    )
                raw_pg.commit()
        except Exception:
            pass
    con.close()

    elapsed = round(time.perf_counter() - t0, 3)
    out: Dict[str, Any] = {
        "backend": "postgresql" if use_pg else "sqlite",
        "elapsed_sec": elapsed,
        "totals": totals,
        "files": summary_files,
    }
    if use_pg:
        out["case_id"] = resolved_case_id
        out["job_id"] = job_id
        if job_summary:
            out["job_status"] = job_summary.get("status")
    else:
        assert db_path is not None
        out["db_path"] = str(db_path.resolve())
    return out


def _parse_overrides(raw: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not raw:
        return out
    for part in raw.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip().upper()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Universal Offline Cybercrime Record Scanner & Parser (PostgreSQL primary)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Read-only folder scan, SHA-256 hash & record-type inventory (no parsing)")
    p_scan.add_argument("target", help="Folder or file path to scan")
    p_scan.add_argument("--type-override", help="Comma-separated overrides e.g. file.csv=CDR,log.csv=IPDR")
    p_scan.add_argument("--password", default=None, help="Optional password for encrypted Excel files")
    p_scan.add_argument("--case-id", type=int, default=None, help="Optional PostgreSQL case_id for FR-13 audit logging")
    p_scan.add_argument("--pg-dsn", default=None, help="PostgreSQL DSN (defaults to CYBERARC_DATABASE_URL)")
    p_scan.add_argument("--user", default=None, help="IO username for audit log")

    p_ing = sub.add_parser("ingest", help="Parse confirmed files into local PostgreSQL case DB (or legacy SQLite via --db)")
    p_ing.add_argument("target", help="Folder or file path to ingest")
    p_ing.add_argument("--db", default="__AUTO__", help="Legacy SQLite DB path (omit to use PostgreSQL CYBERARC_DATABASE_URL)")
    p_ing.add_argument("--case-id", type=int, default=None, help="PostgreSQL case_id (defaults to CYBERARC_CASE_ID)")
    p_ing.add_argument("--crime-number", default=None, help="Crime number if auto-creating a case record")
    p_ing.add_argument("--pg-dsn", default=None, help="PostgreSQL DSN (defaults to CYBERARC_DATABASE_URL)")
    p_ing.add_argument("--user", default=None, help="IO username for ownership & audit log")
    p_ing.add_argument("--files", help="Comma-separated subset of file names to parse (FR-3.3)")
    p_ing.add_argument("--type-override", help="Comma-separated overrides e.g. file.csv=CDR,log.csv=IPDR")
    p_ing.add_argument("--no-pdf-ocr", action="store_true", help="Skip scanned PDFs unless OCR explicitly allowed")
    p_ing.add_argument("--ocr", action="store_true", help="Explicitly enable OCR for scanned PDFs and images")
    p_ing.add_argument("--ocr-lang", default="auto", help="Tesseract OCR language(s), e.g. tam+eng, eng, or auto (default: auto)")
    p_ing.add_argument("--password", default=None, help="Optional password for encrypted Excel files")
    p_ing.add_argument("--resume-job", type=int, default=None, help="Resume an interrupted/partial PostgreSQL ingestion job ID (Sec 16)")

    args = ap.parse_args()
    target = Path(args.target)
    if not target.exists():
        print(json.dumps({"error": f"Path not found: {target}"}))
        sys.exit(1)

    overrides = _parse_overrides(getattr(args, "type_override", None))
    if args.cmd == "scan":
        res = scan_path(target, overrides=overrides, password=args.password)
        # Log FR-13.1 file_scan audit event to PostgreSQL whenever configured
        if args.pg_dsn or args.case_id is not None or os.environ.get("CYBERARC_DATABASE_URL", "").strip():
            try:
                cdb = _load_cyber_db_module()
                cid = args.case_id
                if cid is None and os.environ.get("CYBERARC_CASE_ID", "").strip().isdigit():
                    cid = int(os.environ["CYBERARC_CASE_ID"].strip())
                with cdb.connect_pg(args.pg_dsn) as raw_con:
                    cdb.append_audit(
                        raw_con,
                        "file_scan",
                        username=args.user or os.environ.get("CYBERARC_USER", "io_default"),
                        role=os.environ.get("CYBERARC_ROLE", "IO"),
                        case_id=cid,
                        source_file_ref=str(target.resolve()),
                        details={"file_count": res.get("total_files", 0)},
                    )
                    raw_con.commit()
            except Exception:
                pass
        print(json.dumps(res, indent=2))
    elif args.cmd == "ingest":
        global _CACHED_OCR_LANG
        if getattr(args, "ocr_lang", "auto") != "auto":
            _CACHED_OCR_LANG = args.ocr_lang
        sel = [x.strip() for x in args.files.split(",") if x.strip()] if args.files else None
        # FR-6.2 fail-closed gate: OCR runs ONLY when explicitly confirmed via --ocr
        allow_ocr = bool(args.ocr) and not bool(args.no_pdf_ocr)
        use_pg = _should_use_postgres(args.db, args.case_id, args.pg_dsn)
        pg_dsn_val = args.pg_dsn
        if args.db and args.db.lower().startswith(("postgresql://", "postgres://")):
            pg_dsn_val = args.db
        res = ingest_records(
            target,
            None if use_pg else Path(args.db if args.db != "__AUTO__" else "case.db"),
            selected_files=sel,
            overrides=overrides,
            allow_ocr=allow_ocr,
            password=args.password,
            case_id=args.case_id,
            pg_dsn=pg_dsn_val if use_pg else None,
            crime_number=args.crime_number,
            username=args.user,
            resume_job_id=args.resume_job,
        )
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
