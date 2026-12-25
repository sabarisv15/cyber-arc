#!/usr/bin/env python3
"""
Universal offline running-balance ledger verifier for extracted bank / account statements.
Works on any digital or scanned PDF extracted via extract_pdf.py (tables.json + extracted.txt/document.md):
- Auto-segments multi-bank / multi-account PDFs using explicit Opening/Summary anchors and headers.
- Normalizes universal OCR split-decimal and colon-decimal artifacts without bank-specific rules.
- Parses universal monetary formats: Indian Lakh/Crore & Western commas, negative overdrafts
  (-5,000.00), accounting parentheses ((5,000.00)), inline Cr/Dr suffixes (45,200.00 Cr / 1,500.00 Dr),
  and whole-number integer amounts (5000, 1,25,000).
- Supports both separate Debit/Credit columns and single Amount + separate DR/CR (Type) column layouts.
- Extracts explicit Opening / Brought Forward balances from sibling extracted.txt/document.md headers
  when absent from table rows.
- Reconciles every transaction using exact Decimal running-balance arithmetic:
    B[i] = B[i-1] + Credit[i] - Debit[i]
  with automatic forward & reverse-order (newest-first) chronological detection,
  anchor-to-anchor balance-echo bridging, single-row amount-slip locking,
  discarded-footer bridge recovery, and endpoint tie-out.
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Matches signed/parenthesized/Cr-Dr decimal amounts (Indian or Western commas)
DEC_AMT_RE = re.compile(
    r"(?<![A-Za-z0-9/:-])"
    r"(?:"
    r"\(\s*(?:(?:₹|Rs\.?|INR)\s*)?\d{1,3}(?:,\d{2,3})*\.\d{2}\s*\)"
    r"|\(\s*(?:(?:₹|Rs\.?|INR)\s*)?\d+\.\d{2}\s*\)"
    r"|[+-]?\s*(?:(?:₹|Rs\.?|INR)\s*)?\d{1,3}(?:,\d{2,3})*\.\d{2}(?:\s*(?:CR|DR)\.?)?"
    r"|[+-]?\s*(?:(?:₹|Rs\.?|INR)\s*)?\d+\.\d{2}(?:\s*(?:CR|DR)\.?)?"
    r")"
    r"(?![A-Za-z0-9])",
    re.I,
)

# Standalone whole-number monetary cell (e.g. '5000', '1,25,000', '(5,000)', '-2500', '45200 Cr')
INT_CELL_RE = re.compile(
    r"^\s*"
    r"(?:"
    r"\(\s*(?:(?:₹|Rs\.?|INR)\s*)?(\d{1,3}(?:,\d{2,3})*|\d{1,9})\s*\)"
    r"|([+-]?)\s*(?:(?:₹|Rs\.?|INR)\s*)?(\d{1,3}(?:,\d{2,3})*|\d{1,9})(?:\s*(CR|DR)\.?)?"
    r")\s*$",
    re.I,
)

DATE_RE = re.compile(
    r"(?:"
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2}(?=\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b)"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"
    r"|\b\d{4}[/-]\d{1,2}[/-]\d{1,2}\b"
    r"|\b\d{1,2}[-\s](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[-\s]\d{2,4}\b"
    r")(?:\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:AM|PM))?)?",
    re.I,
)
OPENING_RE = re.compile(
    r"\b(?:opening\s+bal(?:ance)?|brought\s+forward|b\s*/\s*f|bal(?:ance)?\s+b\s*/\s*f)\b",
    re.I,
)
SUMMARY_RE = re.compile(
    r"\b(?:grand\s+total|total\s+credit|total\s+debit|closing\s+balance|net\s+available|statement\s+summary|end\s+of\s+statement)\b",
    re.I,
)
HEADER_WORDS = (
    "balance",
    "particular",
    "description",
    "narration",
    "value date",
    "txn date",
    "txn dt",
    "withdraw",
    "deposit",
    "debit",
    "credit",
    "amount",
    "dr/cr",
    "cr/dr",
)


def _parse_single_amount_token(tok: str) -> tuple[Decimal, str | None] | None:
    """
    Parse a single monetary token into (signed_decimal, cr_dr_flag).
    Parentheses or leading '-' produce a negative Decimal; trailing 'DR' marks cr_dr='DR'
    (and negative sign for balances), 'CR' marks cr_dr='CR'.
    """
    s = (tok or "").strip()
    if not s:
        return None
    neg = False
    cr_dr: str | None = None

    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()

    m_cd = re.search(r"\s*(cr|dr)\.?\s*$", s, re.I)
    if m_cd:
        cr_dr = m_cd.group(1).upper()
        s = s[: m_cd.start()].strip()

    s = re.sub(r"^(?:₹|rs\.?|inr)\s*", "", s, flags=re.I).strip()
    if s.startswith("-"):
        neg = True
        s = s[1:].strip()
    elif s.startswith("+"):
        s = s[1:].strip()

    s = s.replace(",", "").strip()
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    if neg:
        val = -abs(val)
    return val, cr_dr


def _apply_balance_sign(val: Decimal, cr_dr: str | None) -> Decimal:
    """For running balances, 'DR' denotes an overdraft/negative balance and 'CR' positive."""
    if cr_dr == "DR":
        return -abs(val)
    if cr_dr == "CR":
        return abs(val)
    return val


def normalize_row_cells(row: list) -> list[str]:
    """Rejoin universal OCR split-decimal cells (e.g. ['4200.', '00'] or ['835805', '25 CR']),
    fix '6:00' -> '6.00', and normalize OCR dot-for-comma thousands separators ('114.398.41' -> '114,398.41')."""
    cells = [str(c).strip() for c in row]
    out: list[str] = []
    i = 0
    while i < len(cells):
        # Universal OCR dot-for-comma thousands artifact (e.g., 114.398.41 or 1.125.000.00 -> 114,398.41)
        cur_fix = re.sub(
            r"(?<![0-9.])(\d{1,3}(?:\.\d{3})+)\.(\d{2})(?![0-9])",
            lambda m: m.group(1).replace(".", ",") + "." + m.group(2),
            cells[i],
        )
        cur_fix = re.sub(r"^([+-]?\d[\d,]*):(\d{2})$", r"\1.\2", cur_fix)
        if i + 1 < len(cells):
            nxt = cells[i + 1]
            m1 = re.fullmatch(r"([+-]?\d[\d,]*)\.", cur_fix)
            m2 = re.match(r"^(\d{2})(?:\s*(CR|DR))?$", nxt, re.I)
            if m1 and m2:
                suffix = f" {m2.group(2).upper()}" if m2.group(2) else ""
                out.append(f"{m1.group(1)}.{m2.group(1)}{suffix}")
                i += 2
                continue
            m1b = re.fullmatch(r"([+-]?\d[\d,]*)", cur_fix)
            if m1b and m2 and (m2.group(2) or nxt == "00"):
                suffix = f" {m2.group(2).upper()}" if m2.group(2) else ""
                out.append(f"{m1b.group(1)}.{m2.group(1)}{suffix}")
                i += 2
                continue
        out.append(cur_fix)
        i += 1
    return out


def extract_amount_tuples(text: str, allow_whole_cell_int: bool = False) -> list[tuple[Decimal, str | None]]:
    """Extract monetary (Decimal, cr_dr_or_None) tuples from text, optionally allowing standalone integer cells."""
    res: list[tuple[Decimal, str | None]] = []
    for m in DEC_AMT_RE.finditer(text or ""):
        parsed = _parse_single_amount_token(m.group(0))
        if parsed is not None:
            res.append(parsed)
    if res or not allow_whole_cell_int:
        return res

    # Fallback for whole-number monetary cells (e.g. '5000', '1,25,000', '(5000)', '-2500', '45200 Cr')
    s = (text or "").strip()
    if not s or DATE_RE.search(s):
        return res
    m_int = INT_CELL_RE.match(s)
    if m_int:
        parsed = _parse_single_amount_token(s)
        if parsed is not None:
            val, cr_dr = parsed
            # Avoid misclassifying bare 1-2 digit serial numbers or 4-digit years (1900..2100) unless formatted
            has_fmt = ("," in s) or ("(" in s) or ("-" in s) or (cr_dr is not None) or bool(re.search(r"₹|rs|inr", s, re.I))
            if not has_fmt and (abs(val) < 10 or (1900 <= abs(val) <= 2100)):
                return res
            res.append((val, cr_dr))
    return res


def extract_decimal_amounts(text: str) -> list[Decimal]:
    return [v for v, _ in extract_amount_tuples(text, allow_whole_cell_int=False)]


def _detect_table_column_roles(rows: list[list[str]]) -> dict[str, int]:
    """
    Detect optional column indices from a table's header row(s):
    supports single-amount + separate DR/CR (Type) column layouts as well as balance/debit/credit columns.
    """
    roles: dict[str, int] = {}
    for r in rows[:3]:
        lows = [re.sub(r"\s+", " ", str(c)).strip().lower() for c in r]
        if not any(any(w in cell for w in HEADER_WORDS) for cell in lows):
            continue
        for ci, cell in enumerate(lows):
            if not cell:
                continue
            if "balance" in cell or cell in ("bal", "bal."):
                roles["balance"] = ci
            elif re.search(r"\b(?:dr\s*/\s*cr|cr\s*/\s*dr|d\s*/\s*c|c\s*/\s*d|txn\s*type|type)\b", cell):
                roles["dr_cr"] = ci
            elif re.search(r"\b(?:amount|txn\s*amt|amt)\b", cell) and "balance" not in cell:
                roles["amount"] = ci
            elif re.search(r"\b(?:debit|withdraw|dr\.?)\b", cell) and "cr" not in cell:
                roles["debit"] = ci
            elif re.search(r"\b(?:credit|deposit|cr\.?)\b", cell) and "dr" not in cell:
                roles["credit"] = ci
        if roles:
            break
    return roles


def _extract_direction_hint(norm: list[str], roles: dict[str, int]) -> str | None:
    """
    Detect explicit 'debit' or 'credit' transaction-direction hint ONLY when a table
    uses a single-Amount + DR/CR layout (never from a separate Debit/Credit statement,
    and never from a Balance-Sign Cr/Dr column positioned to the right of Balance).
    """
    if "debit" in roles or "credit" in roles:
        return None
    bal_col = roles.get("balance")
    dr_cr_col = roles.get("dr_cr")
    if dr_cr_col is not None and dr_cr_col < len(norm):
        if bal_col is None or dr_cr_col < bal_col:
            v = norm[dr_cr_col].strip().lower()
            if v in ("dr", "dr.", "d", "debit", "deb", "withdrawal", "wd"):
                return "debit"
            if v in ("cr", "cr.", "c", "credit", "cred", "deposit", "dep"):
                return "credit"
    # Without explicit header roles, only accept a standalone DR/CR token if it appears
    # strictly BEFORE the last numeric (balance) cell in the row.
    if not roles:
        last_num_ci = -1
        for ci, c in enumerate(norm):
            if extract_amount_tuples(c, allow_whole_cell_int=True):
                last_num_ci = ci
        for ci, cell in enumerate(norm):
            if last_num_ci >= 0 and ci >= last_num_ci:
                break
            v = cell.strip().lower()
            if v in ("dr", "dr.", "debit"):
                return "debit"
            if v in ("cr", "cr.", "credit"):
                return "credit"
    return None


def classify_row(row: list, norm: list[str], allow_int: bool = False) -> str | None:
    joined = " ".join(str(c) for c in row)
    low = joined.lower()
    if SUMMARY_RE.search(joined):
        return "SUMMARY"
    if OPENING_RE.search(joined):
        return "OPENING"
    has_amt = any(extract_amount_tuples(c, allow_whole_cell_int=allow_int) for c in norm)
    if not has_amt:
        if any(w in low for w in HEADER_WORDS):
            return "HEADER"
        return "EMPTY"
    return None


def header_label(text: str) -> str:
    if not text:
        return "Unknown Section"
    parts = [p.strip() for p in text.split("|") if p.strip()]
    good = [p for p in parts if re.search(r"\bbank\b|statement|account", p, re.I) and not DATE_RE.search(p)]
    chosen = good[:2] if good else parts[:2]
    return " | ".join(chosen)[:110]


def header_tokens(text: str) -> set[str]:
    clean = re.sub(r"[^a-z]+", " ", (text or "").lower())
    stop = {
        "page", "of", "the", "ltd", "limited", "statement", "account", "branch",
        "www", "com", "co", "in", "bank", "your", "perfect", "banking", "partner",
    }
    return {w for w in clean.split() if len(w) >= 3 and w not in stop}


def is_ledger_table(table: dict) -> bool:
    rows = table.get("rows") or []
    if len(rows) < 2:
        return False
    roles = _detect_table_column_roles(rows)
    allow_int = bool(roles.get("balance") is not None or roles.get("amount") is not None)
    amt_rows = 0
    multi_amt_rows = 0
    summary_rows = 0
    for r in rows:
        norm = normalize_row_cells(r)
        kind = classify_row(r, norm, allow_int=allow_int)
        if kind == "SUMMARY":
            summary_rows += 1
            continue
        cell_amts = [t for c in norm for t in extract_amount_tuples(c, allow_whole_cell_int=allow_int)]
        if cell_amts:
            amt_rows += 1
        if len(cell_amts) >= 2:
            multi_amt_rows += 1
    if amt_rows == 0:
        return False
    if summary_rows >= amt_rows and multi_amt_rows == 0:
        return False
    if multi_amt_rows == 0 and amt_rows < 3:
        return False
    return True


def table_has_opening(table: dict) -> bool:
    for r in (table.get("rows") or [])[:5]:
        if OPENING_RE.search(" ".join(str(c) for c in r)):
            return True
    return False


def table_is_summary_only(table: dict) -> bool:
    rows = table.get("rows") or []
    joined = " ".join(" ".join(str(c) for c in r) for r in rows)
    return bool(SUMMARY_RE.search(joined)) and not is_ledger_table(table)


def _extract_opening_from_text(text_path: Path | None, pages: list[int]) -> Decimal | None:
    """Extract explicit Opening / Brought Forward balance from extracted.txt or document.md headers."""
    if text_path is None or not text_path.exists():
        return None
    raw = text_path.read_text(encoding="utf-8", errors="ignore")
    parts = re.split(r"^##\s+Page\s+(\d+)\s*$", raw, flags=re.M)
    page_bodies: dict[int, str] = {}
    if len(parts) >= 3:
        i = 1
        while i + 1 < len(parts):
            page_bodies[int(parts[i])] = parts[i + 1]
            i += 2
    else:
        page_bodies[0] = raw

    search_pages = pages[:2] if pages else list(page_bodies.keys())[:2]
    for pno in search_pages:
        body = page_bodies.get(pno) or page_bodies.get(0) or ""
        for line in body.splitlines():
            if OPENING_RE.search(line):
                tuples = extract_amount_tuples(line, allow_whole_cell_int=False)
                if not tuples:
                    # Try integer after Opening Balance label
                    m_i = re.search(
                        r"(?:opening\s+bal(?:ance)?|brought\s+forward|b\s*/\s*f)[^0-9(+-]{0,20}"
                        r"([+-]?\(?(?:(?:₹|Rs\.?|INR)\s*)?\d{1,3}(?:,\d{2,3})*(?:\.\d{2})?\)?(?:\s*(?:CR|DR)\.?)?)",
                        line,
                        re.I,
                    )
                    if m_i:
                        parsed = _parse_single_amount_token(m_i.group(1))
                        if parsed is not None:
                            tuples = [parsed]
                if tuples:
                    val, cr_dr = tuples[-1]
                    return _apply_balance_sign(val, cr_dr)
    return None


def extract_events_from_tables(section_tables: list[dict]) -> tuple[list[dict], Decimal | None, list[dict]]:
    events: list[dict] = []
    opening: Decimal | None = None
    summaries: list[dict] = []

    for t in section_tables:
        page = t.get("page", 0)
        rows = t.get("rows") or []
        roles = _detect_table_column_roles(rows)
        allow_int = bool(roles.get("balance") is not None or roles.get("amount") is not None)
        bal_col = roles.get("balance")
        amt_col = roles.get("amount")
        has_single_amt_drcr = ("amount" in roles and "dr_cr" in roles and "debit" not in roles and "credit" not in roles)

        for r_idx, r in enumerate(rows):
            norm = normalize_row_cells(r)
            kind = classify_row(r, norm, allow_int=allow_int)
            if kind in ("HEADER", "EMPTY"):
                continue
            if kind == "SUMMARY":
                amts = [v for c in norm for v, _ in extract_amount_tuples(c, allow_whole_cell_int=allow_int)]
                if amts or re.search(r"count", " ".join(norm), re.I):
                    summaries.append({
                        "page": page,
                        "table": t.get("table_index"),
                        "text": " | ".join(c for c in norm if c)[:160],
                        "amounts": [str(a) for a in amts],
                    })
                continue

            dir_hint = _extract_direction_hint(norm, roles)

            # Column-aware extraction when explicit single-amount + DR/CR + balance layout is present
            if has_single_amt_drcr and bal_col is not None and amt_col is not None and bal_col < len(norm) and amt_col < len(norm):
                b_tups = extract_amount_tuples(norm[bal_col], allow_whole_cell_int=True)
                a_tups = extract_amount_tuples(norm[amt_col], allow_whole_cell_int=True)
                if b_tups:
                    bal_val = _apply_balance_sign(*b_tups[-1])
                    if kind == "OPENING":
                        if opening is None:
                            opening = bal_val
                        continue
                    cand_amts = [abs(v) for v, _ in a_tups]
                    # Also check inline Cr/Dr on the amount token itself
                    if dir_hint is None and a_tups and a_tups[0][1]:
                        dir_hint = "debit" if a_tups[0][1] == "DR" else "credit"
                    events.append({
                        "page": page,
                        "table": t.get("table_index"),
                        "row": r_idx,
                        "amts": cand_amts,
                        "bal": bal_val,
                        "dir_hint": dir_hint,
                        "raw": r,
                    })
                    continue

            # Universal cell-scanning extraction (handles bordered, borderless, merged, and OCR tables)
            non_empty_cells: list[tuple[int, list[tuple[Decimal, str | None]]]] = []
            for ci, c in enumerate(norm):
                # Allow integer cells in dedicated monetary columns OR when the whole table is integer-based
                cell_allow_int = allow_int and (ci in (bal_col, amt_col, roles.get("debit"), roles.get("credit")) or ci >= max(0, len(norm) - 3))
                tups = extract_amount_tuples(c, allow_whole_cell_int=cell_allow_int)
                if tups:
                    non_empty_cells.append((ci, tups))

            if not non_empty_cells:
                continue

            # Explicit debit/credit column position hint (used ONLY when opening balance is missing for row 0)
            col_dir_hint: str | None = None
            deb_ci = roles.get("debit")
            cred_ci = roles.get("credit")
            if deb_ci is not None or cred_ci is not None:
                amt_cis = [ci for ci, _ in non_empty_cells[:-1]]
                in_deb = deb_ci is not None and deb_ci in amt_cis
                in_cred = cred_ci is not None and cred_ci in amt_cis
                if in_deb and not in_cred:
                    col_dir_hint = "debit"
                elif in_cred and not in_deb:
                    col_dir_hint = "credit"

            amt_col_idx = non_empty_cells[0][0] if len(non_empty_cells) == 2 else None
            bal_tups = non_empty_cells[-1][1]
            bals = [_apply_balance_sign(v, cd) for v, cd in bal_tups]
            other_tups = [tup for _, cell in non_empty_cells[:-1] for tup in cell]
            other = [abs(v) for v, _ in other_tups]
            if dir_hint is None and len(other_tups) == 1 and other_tups[0][1]:
                dir_hint = "debit" if other_tups[0][1] == "DR" else "credit"

            if kind == "OPENING":
                if opening is None:
                    opening = bals[0]
                if len(bals) > 1:
                    for bi in range(1, len(bals)):
                        cand = [other[bi - 1]] if (bi - 1) < len(other) else other
                        events.append({
                            "page": page,
                            "table": t.get("table_index"),
                            "row": r_idx,
                            "amts": cand,
                            "bal": bals[bi],
                            "dir_hint": dir_hint,
                            "col_dir_hint": col_dir_hint,
                            "amt_col_idx": amt_col_idx,
                            "raw": r,
                        })
                continue

            if len(bals) == 1:
                events.append({
                    "page": page,
                    "table": t.get("table_index"),
                    "row": r_idx,
                    "amts": other,
                    "bal": bals[0],
                    "dir_hint": dir_hint,
                    "col_dir_hint": col_dir_hint,
                    "amt_col_idx": amt_col_idx,
                    "raw": r,
                })
            elif len(bals) == 2 and not other:
                events.append({
                    "page": page,
                    "table": t.get("table_index"),
                    "row": r_idx,
                    "amts": [abs(bal_tups[0][0])],
                    "bal": bals[1],
                    "dir_hint": dir_hint,
                    "col_dir_hint": col_dir_hint,
                    "amt_col_idx": amt_col_idx,
                    "raw": r,
                })
            else:
                for bi, bval in enumerate(bals):
                    cand = [other[bi]] if bi < len(other) else other
                    events.append({
                        "page": page,
                        "table": t.get("table_index"),
                        "row": r_idx,
                        "amts": cand,
                        "bal": bval,
                        "dir_hint": dir_hint,
                        "col_dir_hint": col_dir_hint,
                        "amt_col_idx": amt_col_idx,
                        "raw": r,
                    })

        # Universal discarded-footer transaction check:
        # ONLY recover a genuine trailing transaction line (starts with a date, excludes statement/page header banners!)
        ph = (t.get("page_header") or "").strip()
        if ph and events:
            _HEADER_BANNER_RE = re.compile(
                r"\b(?:statement\s+of\s+account|account\s*(?:no|number)|opening\s+balance|"
                r"closing\s+balance|ifsc|branch|customer\s+id|period|total\s+debit|total\s+credit|page\s+\d)\b",
                re.IGNORECASE,
            )
            for ph_line in ph.splitlines():
                ph_line = ph_line.strip()
                if not ph_line or len(ph_line) > 200 or _HEADER_BANNER_RE.search(ph_line):
                    continue
                if not re.match(r"^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", ph_line):
                    continue
                ph_tups = extract_amount_tuples(ph_line, allow_whole_cell_int=False)
                if len(ph_tups) >= 2:
                    last_bal = events[-1]["bal"]
                    cand_amt = abs(ph_tups[-2][0])
                    cand_bal = _apply_balance_sign(*ph_tups[-1])
                    if abs(abs(cand_bal - last_bal) - cand_amt) <= Decimal("0.01") and cand_bal != last_bal:
                        events.append({
                            "page": page,
                            "table": t.get("table_index"),
                            "row": -1,
                            "amts": [cand_amt],
                            "bal": cand_bal,
                            "dir_hint": None,
                            "col_dir_hint": None,
                            "amt_col_idx": None,
                            "raw": [f"[footer-recovered] {ph_line[:120]}"],
                        })
                        break

    return events, opening, summaries


def _extract_row_meta(raw: list) -> tuple[str, str]:
    parts = [re.sub(r"\s+", " ", str(c)).strip() for c in (raw or []) if str(c).strip()]
    joined = " | ".join(parts)
    m = DATE_RE.search(joined)
    date_str = m.group(0) if m else ""
    return date_str, joined


def _parse_event_ymd(date_str: str) -> tuple[int, int, int] | None:
    """Parse DD-MM-YYYY / DD/MM/YYYY / YYYY-MM-DD / DD-Mon-YYYY into a comparable (Y, M, D) tuple."""
    if not date_str:
        return None
    s = date_str.strip()
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1990 <= y <= 2040 and 1 <= mo <= 12 and 1 <= d <= 31:
            return (y, mo, d)
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        if 1990 <= y <= 2040 and 1 <= mo <= 12 and 1 <= d <= 31:
            return (y, mo, d)
    months = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    m = re.match(r"^(\d{1,2})[-\s/]([A-Za-z]{3})[-\s/](\d{2,4})$", s)
    if m:
        d, mo_s, y = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        if y < 100:
            y += 2000
        mo = months.get(mo_s)
        if mo and 1990 <= y <= 2040 and 1 <= d <= 31:
            return (y, mo, d)
    return None


def _is_plausible_ocr_num_slip(ocr_val: Decimal, ver_val: Decimal) -> bool:
    """Return True iff ver_val is plausibly an OCR digit slip/drop/decimal-shift of ocr_val
    (uses exact digit-string edit distance, dropped-digit subsequence, or 10x/100x decimal shift —
    never blind relative-magnitude closeness that would conflate unrelated money figures)."""
    a = abs(ver_val)
    b = abs(ocr_val)
    if a == b:
        return True
    if a == 0 or b == 0:
        return False
    # Exact decimal-point shift (10x / 100x)
    for mult in (Decimal("10"), Decimal("100")):
        if abs(a - b * mult) <= Decimal("0.01") or abs(a * mult - b) <= Decimal("0.01"):
            return True
    # Digit-string edit distance OR dropped-digit subsequence (e.g. '106129' inside '106091129')
    s_ver = f"{a:.2f}".replace(".", "")
    s_ocr = f"{b:.2f}".replace(".", "")
    s_ocr_int = f"{b:.0f}" if b == b.to_integral_value() else s_ocr
    if len(s_ocr_int) >= 4 and len(s_ocr_int) < len(s_ver):
        it = iter(s_ver)
        if all(ch in it for ch in s_ocr_int):
            return True
    m_len, n_len = len(s_ver), len(s_ocr)
    dp = list(range(n_len + 1))
    for r_i, ch1 in enumerate(s_ver, 1):
        prev_d = dp[0]
        dp[0] = r_i
        for c_j, ch2 in enumerate(s_ocr, 1):
            tmp_d = dp[c_j]
            dp[c_j] = prev_d if ch1 == ch2 else 1 + min(prev_d, dp[c_j], dp[c_j - 1])
            prev_d = tmp_d
    return dp[n_len] <= max(2, max(m_len, n_len) // 3)


def _infer_disjoint_rel_col_roles(events: list[dict]) -> tuple[set[int], set[int]]:
    """Infer right-relative Debit vs Credit column offsets (len(raw) - amt_col_idx)
    from exact running-balance matches across the section. Requires TWO DISTINCT,
    DISJOINT columns so a single unlabeled Amount column can NEVER guess direction."""
    deb_rel: set[int] = set()
    cred_rel: set[int] = set()
    for j in range(1, len(events)):
        ej = events[j]
        ci = ej.get("amt_col_idx")
        raw_j = ej.get("raw") or []
        if ci is None or not raw_j:
            continue
        rel = len(raw_j) - int(ci)
        d_j = ej["bal"] - events[j - 1]["bal"]
        if d_j != 0 and any(a > 0 and abs(abs(d_j) - a) <= Decimal("0.01") for a in (ej.get("amts") or [])):
            if d_j < 0:
                deb_rel.add(rel)
            else:
                cred_rel.add(rel)
    if deb_rel and cred_rel and deb_rel.isdisjoint(cred_rel):
        return deb_rel, cred_rel
    return set(), set()


def reconcile_chain(events: list[dict], opening_balance: Decimal | None, max_bridge: int = 8) -> dict:
    """
    Universal running-balance verifier with exact Decimal arithmetic.
    Supports negative overdrafts, DR/CR direction hints, missing explicit opening balance,
    multi-row OCR balance-echo bridging, and single-row amount-slip locking.
    """
    if len(events) < 2:
        unres_one: list[dict] = []
        if len(events) == 1:
            ev0 = events[0]
            d0, desc0 = _extract_row_meta(ev0.get("raw") or [])
            unres_one.append({
                "page": ev0.get("page"),
                "date": d0,
                "description": desc0[:120],
                "reason": "SINGLE_ROW_NO_OPENING_BALANCE",
            })
        return {
            "status": "NOT_VERIFIABLE",
            "reason": "fewer than 2 monetary rows",
            "unresolved_count": len(unres_one),
            "unresolved": unres_one,
        }

    debits: list[Decimal] = []
    credits: list[Decimal] = []
    transactions: list[dict] = []
    repaired: list[dict] = []
    unresolved: list[dict] = []
    col_dir_matches = 0
    col_dir_contradictions = 0

    def _record_txn(ev_item: dict, is_debit: bool, abs_amt: Decimal, ver_bal: Decimal, was_repaired: bool) -> None:
        nonlocal col_dir_matches, col_dir_contradictions
        date_str, desc_str = _extract_row_meta(ev_item.get("raw") or [])
        amt_f = round(float(abs_amt), 2)
        col_h = ev_item.get("col_dir_hint")
        if col_h in ("debit", "credit"):
            if (col_h == "debit" and is_debit) or (col_h == "credit" and not is_debit):
                col_dir_matches += 1
            else:
                col_dir_contradictions += 1
        transactions.append({
            "index": len(transactions) + 1,
            "page": ev_item.get("page", 0),
            "table": ev_item.get("table", 0),
            "date": date_str,
            "type": "debit" if is_debit else "credit",
            "amount": amt_f,
            "debit": amt_f if is_debit else 0.0,
            "credit": 0.0 if is_debit else amt_f,
            "balance": round(float(ver_bal), 2),
            "description": desc_str,
            "repaired": was_repaired,
        })

    sec_deb_rel, sec_cred_rel = _infer_disjoint_rel_col_roles(events)

    def _ev_unambiguous_dir(ev_item: dict) -> str | None:
        h = ev_item.get("dir_hint") or ev_item.get("col_dir_hint")
        if h in ("debit", "credit"):
            return h
        ci = ev_item.get("amt_col_idx")
        raw_r = ev_item.get("raw") or []
        if ci is not None and raw_r and sec_deb_rel and sec_cred_rel:
            rel = len(raw_r) - int(ci)
            if rel in sec_deb_rel:
                return "debit"
            if rel in sec_cred_rel:
                return "credit"
        return None

    start_idx = 0
    if opening_balance is None:
        # Never silently drop row 0 when no printed Opening Balance exists!
        # Step 1: Determine row 0 direction via explicit DR/CR hint, header Debit/Credit column role,
        #         OR empirical disjoint two-column consensus across the section.
        ev0 = events[0]
        ev0_amts = [a for a in (ev0.get("amts") or []) if a > 0]
        ev0_dir = _ev_unambiguous_dir(ev0)

        if ev0_dir in ("debit", "credit") and len(ev0_amts) == 1:
            a0 = ev0_amts[0]
            inferred_open = (ev0["bal"] + a0) if ev0_dir == "debit" else (ev0["bal"] - a0)
            prev_bal = inferred_open
            opening_used = inferred_open
            start_idx = 0
        else:
            # Row 0 has no explicit opening-balance label and ambiguous direction:
            # anchor subsequent rows at ev0["bal"], AND surface ev0 as unresolved if it carries a monetary amount
            # so a real transaction is NEVER silently dropped while reporting RECONCILED.
            prev_bal = ev0["bal"]
            opening_used = prev_bal
            start_idx = 1
            if ev0_amts:
                unresolved.append({
                    "page": ev0.get("page", 0),
                    "row": ev0.get("row", 0),
                    "reason": "FIRST_ROW_AMBIGUOUS_NO_OPENING_BALANCE",
                    "raw": " | ".join(str(c) for c in (ev0.get("raw") or []) if str(c).strip())[:160],
                })
    else:
        prev_bal = opening_balance
        opening_used = opening_balance

    n = len(events)
    i = start_idx
    direct_matches = 0
    prev_bal_locked = True
    while i < n:
        ev = events[i]
        b = ev["bal"]
        cands = ev["amts"]
        hint = ev.get("dir_hint")
        delta = b - prev_bal

        # 1. Exact single-row running-balance match (respecting dir_hint when present)
        matched_amt = next((a for a in cands if a > 0 and abs(abs(delta) - a) <= Decimal("0.01")), None)
        if matched_amt is not None and delta != 0:
            is_debit = delta < 0
            # Only reject if dir_hint strictly contradicts the balance delta
            if hint is None or (hint == "debit" and is_debit) or (hint == "credit" and not is_debit):
                (debits if is_debit else credits).append(matched_amt)
                _record_txn(ev, is_debit, matched_amt, b, False)
                prev_bal = b
                prev_bal_locked = True
                direct_matches += 1
                i += 1
                continue

        # 2. Anchor-to-anchor multi-row balance-echo / missing-balance bridge
        bridged = False
        if prev_bal_locked:
            for k in range(2, min(max_bridge, n - i) + 1):
                window = events[i : i + k]
                if not window[-1]["amts"]:
                    continue
                target_bal = window[-1]["bal"]
                target_confirmed = (i + k == n)
                if not target_confirmed:
                    nxt = events[i + k]
                    nxt_d = nxt["bal"] - target_bal
                    target_confirmed = any(a > 0 and abs(abs(nxt_d) - a) <= Decimal("0.01") for a in nxt["amts"])
                if not target_confirmed:
                    continue

                choices_per_row = []
                for off, w in enumerate(window):
                    row_amts = w["amts"][:3] if w["amts"] else ([abs(w["bal"])] if off < k - 1 and w["bal"] != 0 else [])
                    w_hint = w.get("dir_hint")
                    signs = (-1,) if w_hint == "debit" else ((1,) if w_hint == "credit" else (-1, 1))
                    choices_per_row.append([(s * a, a) for a in row_amts if a > 0 for s in signs])
                if not all(choices_per_row):
                    continue
                sols = []
                for combo in itertools.product(*choices_per_row):
                    if abs((prev_bal + sum(x[0] for x in combo)) - target_bal) <= Decimal("0.01"):
                        sols.append(combo)
                        if len(sols) > 1:
                            break
                if len(sols) == 1:
                    sol = sols[0]
                    # Anti-hallucination guard: never allow a multi-row bridge to overwrite a cleanly
                    # printed OCR balance with an unrelated fabricated number (e.g. swapped rows).
                    # Only repair intermediate balances that were missing, echoed prev/target balance,
                    # or match a plausible OCR digit slip.
                    bridge_plausible = True
                    chk_b = prev_bal
                    for off, (signed_a, _abs_a) in enumerate(sol):
                        chk_b += signed_a
                        was_missing_bal = (not window[off]["amts"]) and (off < k - 1)
                        if not was_missing_bal and abs(chk_b - window[off]["bal"]) > Decimal("0.01"):
                            ocr_b = window[off]["bal"]
                            is_echo = (
                                abs(ocr_b - prev_bal) <= Decimal("0.01")
                                or abs(ocr_b - target_bal) <= Decimal("0.01")
                            )
                            is_split_frag = (
                                (abs(ocr_b) < Decimal("100") and ocr_b == ocr_b.to_integral_value())
                                or any(abs(a - chk_b) <= Decimal("0.01") for a in (window[off].get("amts") or []))
                            )
                            if not is_echo and not is_split_frag and not _is_plausible_ocr_num_slip(ocr_b, chk_b):
                                bridge_plausible = False
                                break
                    if not bridge_plausible:
                        continue
                    cur_b = prev_bal
                    for off, (signed_a, abs_a) in enumerate(sol):
                        cur_b += signed_a
                        is_debit = signed_a < 0
                        (debits if is_debit else credits).append(abs_a)
                        was_missing_bal = (not window[off]["amts"]) and (off < k - 1)
                        was_bal_repaired = was_missing_bal or abs(cur_b - window[off]["bal"]) > Decimal("0.01")
                        _record_txn(window[off], is_debit, abs_a, cur_b, was_bal_repaired)
                        if was_bal_repaired:
                            repaired.append({
                                "txn_index": i + off + 1,
                                "page": window[off]["page"],
                                "type": f"MISSING_BALANCE_BRIDGE(bridge={k})" if was_missing_bal else f"BALANCE_OCR_ECHO(bridge={k})",
                                "ocr_balance": "" if was_missing_bal else str(window[off]["bal"]),
                                "verified_balance": str(cur_b),
                                "verified_amount": str(signed_a),
                            })
                    prev_bal = target_bal
                    prev_bal_locked = True
                    i += k
                    bridged = True
                    break
        if bridged:
            continue

        # 3. Single-row amount OCR slip (ONLY when BOTH prev_bal and b are locked by adjacent verified rows
        #    AND the verified delta is plausibly an OCR slip of a printed candidate — never bridge unrelated
        #    bank sections by overwriting a cleanly printed amount like 10,000.00 with 834,105.25!)
        if prev_bal_locked and i + 1 < n and delta != 0:
            nxt = events[i + 1]
            nxt_d = nxt["bal"] - b
            if any(a2 > 0 and abs(abs(nxt_d) - a2) <= Decimal("0.01") for a2 in nxt["amts"]):
                abs_d = abs(delta)
                ev_dir_s3 = _ev_unambiguous_dir(ev)
                dir_ok = (
                    ev_dir_s3 is None
                    or (ev_dir_s3 == "debit" and delta < 0)
                    or (ev_dir_s3 == "credit" and delta > 0)
                )
                plausible_slip = (not cands) and dir_ok
                if not plausible_slip and dir_ok:
                    for ca in cands:
                        if ca <= 0:
                            continue
                        if _is_plausible_ocr_num_slip(ca, abs_d):
                            plausible_slip = True
                            break
                if plausible_slip:
                    is_debit = delta < 0
                    (debits if is_debit else credits).append(abs_d)
                    _record_txn(ev, is_debit, abs_d, b, True)
                    repaired.append({
                        "txn_index": i + 1,
                        "page": ev["page"],
                        "type": "AMOUNT_OCR_SLIP",
                        "ocr_amounts": [str(a) for a in cands],
                        "verified_amount": str(delta),
                        "balance_step": f"{prev_bal} -> {b}",
                    })
                    prev_bal = b
                    prev_bal_locked = True
                    i += 1
                    continue

        # 4. Page-boundary discontinuity (selected / non-consecutive excerpt pages) vs Unresolved
        b_confirmed_by_next = False
        if cands and i + 1 < n:
            nxt = events[i + 1]
            nxt_d = nxt["bal"] - b
            b_confirmed_by_next = any(a2 > 0 and abs(abs(nxt_d) - a2) <= Decimal("0.01") for a2 in nxt["amts"])

        crossed_page = (i > 0 and ev.get("page") is not None and events[i - 1].get("page") is not None and ev.get("page") != events[i - 1].get("page"))
        ev_amts_pos = [a for a in cands if a > 0]
        ev_dir_pb = _ev_unambiguous_dir(ev) if crossed_page and b_confirmed_by_next else None
        if crossed_page and b_confirmed_by_next and ev_dir_pb in ("debit", "credit") and len(ev_amts_pos) == 1:
            # Non-consecutive excerpt page break: explicitly disclose gap in unresolved (so status stays NEEDS_REVIEW),
            # while still recording this page's valid first transaction at its printed balance and chaining cleanly!
            unresolved.append({
                "reason": "PAGE_BREAK_BALANCE_GAP",
                "from_page": events[i - 1].get("page"),
                "to_page": ev.get("page"),
                "prev_page_closing_balance": str(prev_bal),
                "next_page_opening_inferred": str((b + ev_amts_pos[0]) if ev_dir_pb == "debit" else (b - ev_amts_pos[0])),
            })
            is_deb_pb = (ev_dir_pb == "debit")
            (debits if is_deb_pb else credits).append(ev_amts_pos[0])
            _record_txn(ev, is_deb_pb, ev_amts_pos[0], b, False)
            direct_matches += 1
            prev_bal = b
            prev_bal_locked = True
            i += 1
            continue

        unresolved.append({
            "txn_index": i + 1,
            "page": ev["page"],
            "table": ev["table"],
            "prev_balance": str(prev_bal),
            "ocr_balance": str(b),
            "ocr_amounts": [str(a) for a in cands],
            "raw_tail": [str(x) for x in ev["raw"][-5:]],
        })
        if b_confirmed_by_next:
            prev_bal = b
            prev_bal_locked = True
        else:
            if cands:
                prev_bal = b
            prev_bal_locked = False
        i += 1

    total_checked = len(debits) + len(credits) + len(unresolved)
    if direct_matches == 0 and total_checked > 0:
        return {"status": "NOT_VERIFIABLE", "reason": "no running-balance continuity detected"}

    if col_dir_contradictions > 0:
        unresolved.append({
            "reason": "COLUMN_DIRECTION_CONTRADICTION",
            "contradictions": col_dir_contradictions,
            "matches": col_dir_matches,
        })

    # Count chronological date regressions (used to break ties between oldest-first and newest-first order)
    date_order_violations = 0
    prev_ymd: tuple[int, int, int] | None = None
    for tx_item in transactions:
        ymd = _parse_event_ymd(str(tx_item.get("date") or ""))
        if ymd is not None:
            if prev_ymd is not None and ymd < prev_ymd:
                date_order_violations += 1
            prev_ymd = ymd

    debit_sum = sum(debits, Decimal("0.00"))
    credit_sum = sum(credits, Decimal("0.00"))
    endpoint_diff = (opening_used + credit_sum - debit_sum) - prev_bal
    status = "RECONCILED" if (len(unresolved) == 0 and abs(endpoint_diff) <= Decimal("0.01")) else "NEEDS_REVIEW"

    return {
        "status": status,
        "opening_balance": str(opening_used),
        "closing_balance": str(prev_bal),
        "debit_count": len(debits),
        "debit_sum": str(debit_sum),
        "credit_count": len(credits),
        "credit_sum": str(credit_sum),
        "total_entries": len(debits) + len(credits),
        "endpoint_diff": str(endpoint_diff),
        "direct_exact_matches": direct_matches,
        "math_locked_ocr_repairs": len(repaired),
        "col_dir_matches": col_dir_matches,
        "col_dir_contradictions": col_dir_contradictions,
        "date_order_violations": date_order_violations,
        "unresolved_count": len(unresolved),
        "transactions": transactions,
        "repaired": repaired,
        "unresolved": unresolved,
    }


def _reconcile_with_order_detection(events: list[dict], opening: Decimal | None) -> dict:
    """Evaluate BOTH forward (oldest-first) and reverse (newest-first) chronological orders,
    scoring by reconciliation status, Debit/Credit column consistency, chronological date order,
    minimal repairs, and exact matches so newest-first statements NEVER invert deposits/withdrawals."""
    fwd = reconcile_chain(events, opening)
    fwd["order"] = "oldest_first"
    fwd["chronological_order"] = "forward"

    if len(events) < 2:
        return fwd

    def _score(r: dict) -> tuple[int, int, int, int, int, int, int]:
        st = 2 if r.get("status") == "RECONCILED" else (1 if r.get("status") == "NEEDS_REVIEW" else 0)
        contra = int(r.get("col_dir_contradictions", 0))
        date_v = int(r.get("date_order_violations", 0))
        rep = int(r.get("math_locked_ocr_repairs", 0))
        direct = int(r.get("direct_exact_matches", 0))
        unres = int(r.get("unresolved_count", 999999))
        return (st, 1 if contra == 0 else 0, -contra, -date_v, -rep, direct, -unres)

    # Always test reverse order whenever forward has any contradiction, date regression, repair,
    # non-RECONCILED status, OR when column direction hints are absent (to detect ambiguous same-day ties).
    has_col_hints = any(ev.get("col_dir_hint") in ("debit", "credit") for ev in events)
    needs_reverse_check = (
        fwd.get("status") != "RECONCILED"
        or int(fwd.get("col_dir_contradictions", 0)) > 0
        or int(fwd.get("date_order_violations", 0)) > 0
        or int(fwd.get("math_locked_ocr_repairs", 0)) > 0
        or not has_col_hints
    )
    chosen = fwd
    if needs_reverse_check:
        rev_events = list(reversed(events))
        rev_candidates = [reconcile_chain(rev_events, None)]
        if opening is not None:
            rev_candidates.append(reconcile_chain(rev_events, opening))
        best_rev = max(rev_candidates, key=_score)
        best_rev["order"] = "newest_first"
        best_rev["chronological_order"] = "reverse_detected"
        s_fwd = _score(fwd)
        s_rev = _score(best_rev)
        if s_rev > s_fwd:
            chosen = best_rev
        elif (
            s_rev == s_fwd
            and fwd.get("status") == "RECONCILED"
            and best_rev.get("status") == "RECONCILED"
            and (fwd.get("debit_sum") != best_rev.get("debit_sum") or fwd.get("credit_sum") != best_rev.get("credit_sum"))
        ):
            # Forward and reverse orders reconcile identically with different debit/credit totals -> arithmetically ambiguous!
            chosen["status"] = "NEEDS_REVIEW"
            unres_amb = list(chosen.get("unresolved") or [])
            unres_amb.append({
                "page": events[0].get("page") if events else None,
                "reason": "ORDER_DIRECTION_AMBIGUOUS",
                "forward_totals": {"debit": fwd.get("debit_sum"), "credit": fwd.get("credit_sum")},
                "reverse_totals": {"debit": best_rev.get("debit_sum"), "credit": best_rev.get("credit_sum")},
            })
            chosen["unresolved"] = unres_amb
            chosen["unresolved_count"] = len(unres_amb)

    # Never silently override a contradictory printed opening balance: if a printed opening was supplied
    # and the selected chain's opening balance differs by > 0.01, force NEEDS_REVIEW with OPENING_BALANCE_CONFLICT.
    if opening is not None and chosen.get("opening_balance") is not None:
        try:
            sel_open = Decimal(str(chosen["opening_balance"]))
            if abs(sel_open - opening) > Decimal("0.01"):
                chosen["status"] = "NEEDS_REVIEW"
                unres_oc = list(chosen.get("unresolved") or [])
                unres_oc.append({
                    "page": events[0].get("page") if events else None,
                    "reason": "OPENING_BALANCE_CONFLICT",
                    "printed_opening": str(opening),
                    "inferred_opening": str(sel_open),
                })
                chosen["unresolved"] = unres_oc
                chosen["unresolved_count"] = len(unres_oc)
        except Exception:
            pass

    return chosen


def segment_tables(tables: list[dict]) -> list[dict]:
    sections: list[dict] = []
    cur: dict | None = None
    saw_summary_after_ledger = False

    for t in tables:
        if table_is_summary_only(t):
            if cur is not None:
                for r in t.get("rows") or []:
                    norm = normalize_row_cells(r)
                    txt = " | ".join(c for c in norm if c)
                    if txt:
                        cur["extra_summaries"].append({"page": t.get("page"), "table": t.get("table_index"), "text": txt[:180]})
                saw_summary_after_ledger = True
            continue

        if not is_ledger_table(t):
            continue

        starts_new = False
        if cur is None:
            starts_new = True
        elif saw_summary_after_ledger:
            starts_new = True
        elif table_has_opening(t) and cur["tables"]:
            starts_new = True
        else:
            prev_hdr = cur["page_header"] or ""
            new_hdr = t.get("page_header") or ""
            prev_toks = header_tokens(prev_hdr)
            new_toks = header_tokens(new_hdr)
            if prev_toks and new_toks and len(prev_toks & new_toks) == 0:
                prev_last = " ".join(str(c) for c in (cur["tables"][-1]["rows"][-1] if cur["tables"][-1].get("rows") else []))
                both_named_banks = bool(
                    re.search(r"\b(?:BANK|LTD|LIMITED|CO-OP|CREDIT\s+UNION)\b", prev_hdr, re.I)
                    and re.search(r"\b(?:BANK|LTD|LIMITED|CO-OP|CREDIT\s+UNION)\b", new_hdr, re.I)
                )
                if SUMMARY_RE.search(prev_last) or both_named_banks:
                    starts_new = True

        if starts_new:
            cur = {
                "section_index": len(sections) + 1,
                "label": header_label(t.get("page_header") or t.get("section_context") or ""),
                "page_header": t.get("page_header") or "",
                "pages": [],
                "table_indices": [],
                "tables": [],
                "extra_summaries": [],
            }
            sections.append(cur)
            saw_summary_after_ledger = False

        cur["tables"].append(t)
        cur["table_indices"].append(t.get("table_index"))
        if t.get("page") not in cur["pages"]:
            cur["pages"].append(t.get("page"))

    return sections


def verify_from_markdown_fallback(md_path: Path | None) -> list[dict]:
    if md_path is None or not md_path.exists():
        return []
    text = md_path.read_text(encoding="utf-8", errors="ignore")
    pages = re.split(r"^##\s+Page\s+(\d+)\s*$", text, flags=re.M)
    sections: list[dict] = []
    cur_events: list[dict] = []
    cur_opening: Decimal | None = None
    cur_label = "Document"
    cur_pages: list[int] = []

    def flush():
        nonlocal cur_events, cur_opening, cur_label, cur_pages
        if cur_events:
            res = _reconcile_with_order_detection(cur_events, cur_opening)
            sections.append({
                "section_index": len(sections) + 1,
                "label": cur_label,
                "pages": sorted(set(cur_pages)),
                "table_indices": [],
                "printed_summaries": [],
                **res,
            })
        cur_events = []
        cur_opening = None
        cur_pages = []

    i = 1
    while i + 1 < len(pages):
        pno = int(pages[i])
        body = pages[i + 1]
        i += 2
        for line in body.splitlines():
            line_s = line.strip()
            if not line_s:
                continue
            m_bank = re.search(r"Bank\s+Name\s*:\s*(.+)", line_s, re.I)
            if m_bank:
                if cur_events:
                    flush()
                cur_label = m_bank.group(1).strip()[:100]
                continue
            if OPENING_RE.search(line_s):
                tups = extract_amount_tuples(line_s, allow_whole_cell_int=False)
                if tups:
                    if cur_events:
                        flush()
                    cur_opening = _apply_balance_sign(*tups[-1])
                    cur_pages.append(pno)
                continue
            if SUMMARY_RE.search(line_s):
                continue
            if DATE_RE.search(line_s):
                tups = extract_amount_tuples(line_s, allow_whole_cell_int=False)
                if len(tups) >= 2:
                    cur_pages.append(pno)
                    cur_events.append({
                        "page": pno,
                        "table": 0,
                        "row": len(cur_events) + 1,
                        "amts": [abs(v) for v, _ in tups[:-1]],
                        "bal": _apply_balance_sign(*tups[-1]),
                        "dir_hint": None,
                        "raw": [line_s],
                    })
    flush()
    return sections


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Universal offline running-balance ledger verifier for bank/account statements."
    )
    parser.add_argument("target", help="Path to tables.json or extracted output directory")
    parser.add_argument(
        "--text",
        default=None,
        help="Optional path to extracted.txt or document.md for page-header Opening Balance extraction",
    )
    args = parser.parse_args()

    target = Path(args.target).resolve()
    if target.is_dir():
        tables_path = target / "tables.json"
        out_dir = target
    else:
        tables_path = target
        out_dir = target.parent

    if args.text:
        text_path: Path | None = Path(args.text).resolve()
    else:
        # Auto-locate sibling extracted.txt or document.md
        cand_txt = out_dir / "extracted.txt"
        cand_md = out_dir / "document.md"
        text_path = cand_txt if cand_txt.exists() else (cand_md if cand_md.exists() else None)

    if not tables_path.exists():
        print(f"Error: tables file not found: {tables_path}", file=sys.stderr)
        sys.exit(1)

    tables = json.loads(tables_path.read_text(encoding="utf-8"))
    results: list[dict[str, Any]] = []

    if tables:
        sections = segment_tables(tables)
        for sec in sections:
            events, opening, inline_summaries = extract_events_from_tables(sec["tables"])
            if opening is None and text_path is not None:
                opening = _extract_opening_from_text(text_path, sec["pages"])
            res = _reconcile_with_order_detection(events, opening)
            results.append({
                "section_index": sec["section_index"],
                "label": sec["label"],
                "pages": sec["pages"],
                "table_indices": sec["table_indices"],
                "printed_summaries": inline_summaries + sec["extra_summaries"],
                **res,
            })
    else:
        results = verify_from_markdown_fallback(text_path)

    out_json = out_dir / "ledger_verified.json"
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"LEDGER VERIFICATION COMPLETE | sections={len(results)} | json={out_json}")
    needs_review_secs = [r for r in results if r.get("status") == "NEEDS_REVIEW"]
    if needs_review_secs:
        print("================================================================================")
        print(f"WARNING: {len(needs_review_secs)} SECTION(S) HAVE STATUS=NEEDS_REVIEW (UNRESOLVED ROWS OR BALANCE DIFF).")
        print("MANDATORY DISCLOSURE: Do NOT present these counts as final/reconciled. You MUST")
        print("report the exact unresolved row count, page/index, and any Printed Summary conflict upfront.")
        print("================================================================================")
    print('JSON schema: list of section dicts with keys: "section_index", "label", "pages", "status", "chronological_order", "opening_balance", "closing_balance", "debit_count", "debit_sum", "credit_count", "credit_sum", "total_entries", "endpoint_diff", "transactions"')
    print('Transaction item keys: "index", "page", "date", "type" ("debit"|"credit"), "amount" (float), "debit" (float), "credit" (float), "balance" (float), "description" (str), "repaired" (bool)')
    for r in results:
        print(f"\n--- Section {r['section_index']}: {r['label']} ---")
        print(f"  Pages          : {r['pages']} | Tables: {r['table_indices']}")
        print(f"  Status         : {r['status']} (order={r.get('order', 'oldest_first')}, chronological_order={r.get('chronological_order', 'forward')})")
        if r["status"] == "NOT_VERIFIABLE":
            print(f"  Reason         : {r.get('reason', 'n/a')}")
            continue
        print(f"  Debits         : {r['debit_count']} | Sum = {r['debit_sum']}")
        print(f"  Credits        : {r['credit_count']} | Sum = {r['credit_sum']}")
        print(f"  Total Entries  : {r['total_entries']}")
        print(f"  Opening -> End : {r['opening_balance']} -> {r['closing_balance']} | Endpoint Diff = {r['endpoint_diff']}")
        print(f"  Audit          : direct_exact={r['direct_exact_matches']} | math_locked_ocr_repairs={r['math_locked_ocr_repairs']} | unresolved={r['unresolved_count']}")
        txns = r.get("transactions") or []
        debs = [t for t in txns if t["type"] == "debit"]
        creds = [t for t in txns if t["type"] == "credit"]
        visual_pages: set[int] = set()
        if debs:
            md = max(debs, key=lambda t: t["amount"])
            print(f"  Largest Debit  : {md['amount']:,.2f} on {md['date'] or 'n/a'} (p{md['page']})")
            if not md.get("date") and md.get("page"):
                visual_pages.add(int(md["page"]))
        if creds:
            mc = max(creds, key=lambda t: t["amount"])
            print(f"  Largest Credit : {mc['amount']:,.2f} on {mc['date'] or 'n/a'} (p{mc['page']})")
            if not mc.get("date") and mc.get("page"):
                visual_pages.add(int(mc["page"]))
        if r.get("printed_summaries"):
            print("  Printed Summary:")
            for s in r["printed_summaries"][:4]:
                print(f"    - p{s.get('page')}: {s.get('text')}")
        if r.get("unresolved"):
            print("  UNRESOLVED ROWS (manual check needed):")
            for u in r["unresolved"][:10]:
                print(f"    - {u}")
                if u.get("page"):
                    visual_pages.add(int(u["page"]))
        if visual_pages:
            vp_list = sorted(visual_pages)
            vp_csv = ",".join(str(p) for p in vp_list)
            vp_paths = [out_dir / "pages" / f"page_{p:02d}.jpg" for p in vp_list]
            existing_imgs = [str(p) for p in vp_paths if p.exists()]
            if existing_imgs:
                vp_target = ", ".join(existing_imgs)
                print(f"  Visual Check   : Open {vp_target} ONLY if needed to verify missing dates (n/a), garbled names, or unresolved rows (keep reconciled ledger_verified.json counts/sums as final authority).")
            else:
                vp_target = ", ".join(str(p) for p in vp_paths)
                print(f"  Visual Check   : Render/open {vp_target} (via render_pages.py --pages {vp_csv}) ONLY if needed to verify missing dates (n/a), garbled names, or unresolved rows (keep reconciled ledger_verified.json counts/sums as final authority).")

    reconciled = [r for r in results if r.get("status") == "RECONCILED" and r.get("transactions")]
    if len(reconciled) > 1:
        all_debs = [(t["amount"], t["date"], t["page"], r["label"]) for r in reconciled for t in r["transactions"] if t["type"] == "debit"]
        all_creds = [(t["amount"], t["date"], t["page"], r["label"]) for r in reconciled for t in r["transactions"] if t["type"] == "credit"]
        print("\n--- Cross-Section Verified Extremes (All Reconciled Accounts) ---")
        if all_debs:
            amt, dt, pg, lbl = max(all_debs, key=lambda x: x[0])
            print(f"  Overall Largest Debit  : {amt:,.2f} on {dt or 'n/a'} (p{pg}) | Account: {lbl}")
        if all_creds:
            amt, dt, pg, lbl = max(all_creds, key=lambda x: x[0])
            print(f"  Overall Largest Credit : {amt:,.2f} on {dt or 'n/a'} (p{pg}) | Account: {lbl}")


if __name__ == "__main__":
    main()
