#!/usr/bin/env python3
"""
Cyber-Arc Classic Real-Document Parsing, OCR & Multi-Table Integrity Benchmark (Production Suite)
Tests:
  1. Real uploaded 12-page scanned multi-bank statement PDF (kvbfedral.pdf):
     - Per-page OCR preservation (all 12 pages in ocr_pages, exact page citations 1..12)
     - 325/325 transactions with endpoint_diff = 0.00
     - Real numeric account numbers, RBI 11-char IFSC, NPCI/RBI UTR extraction, valid ISO dates
     - Transparent OCR repair & printed-summary mismatch warnings + needs_review flagging
  2. Real uploaded camera/scanned JPG images (1000281294.jpg, 1000288011.jpg)
  3. Real rendered Tamil + English FIR scan image (tamil_fir_scan_512.png) with tam+eng Tesseract OCR & Tamil GIN FTS
  4. Real rendered Scanned CAF PDF (scanned_caf_512.pdf) with OCR provenance in ocr_pages
  5. Real uploaded digital PDF (1040-SEM-03.pdf)
  6. FR-6.2 Fail-Closed Default OCR Gate (default ingest_records & CLI without --ocr -> 0 ocr_pages, status='pending_ocr')
     AND Same-Case OCR Promotion (re-ingest same case with allow_ocr=True -> promotes pending_ocr to ingested, 0 duplicates)
  7. Cross-Case Isolation (B1): Case 2 (0 OCR files) sees ocr_pages=0 and 0 false OCR alerts while Case 1 has 16 OCR pages
  8. Full 12-Table Cybercrime Evidence Suite (CDR CSV+XLSX, IPDR, CAF, Bank CSV+XLSX+PDF with preserved timestamps,
     Cell Towers, NCRP Trail, WhatsApp Chat, Phishing EML, Tamil+English FIR TXT, DOCX, Rejected Rows,
     Duplicate-Ingest Guard, Audit Log UPDATE/DELETE/TRUNCATE Immutability, GIN English+Tamil Search,
     CDR/IPDR/Bank/Entity-360 Analytics, and Hardened FR-15.6 Zero-Leak Export with Tamil + adversarial PII)
Outputs a PII-sanitized forensic JSON report for multi-model independent judging.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "skills" / "cybercrime-investigation" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import analyze_case  # noqa: E402
import cyber_db  # noqa: E402
import parse_records  # noqa: E402

REAL_FILES = {
    "kvbfedral_pdf": Path("~/.perplexity/attachments/ad1f71c1aa7546fea9d49d93d3500009/kvbfedral.pdf").expanduser(),
    "img_1": Path("~/.perplexity/attachments/3d01338ad53e4f738a0f8259eb023261/1000281294.jpg").expanduser(),
    "img_2": Path("~/.perplexity/attachments/c553ab1c91f348248eb4dd6e1c647a42/1000288011.jpg").expanduser(),
    "digital_pdf": Path("~/.perplexity/attachments/b184cb8ecd304bea9abd1790787e657c/1040-SEM-03.pdf").expanduser(),
}


def _sanitize_real_preview(text: str, source_file: str = "") -> str:
    """Retain only safe page/bank header metadata from real documents before writing repo JSON."""
    if not text:
        return text
    if source_file == "1040-SEM-03.pdf":
        # Mask student register numbers (10-14 digits) before saving public benchmark JSON
        return re.sub(r"\b\d{8,16}\b", "[MASKED_REGNO]", text)
    safe_lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("## Page") or s.startswith("[Page Header:"):
            s = re.sub(r"\b\d{6,18}\b", "[MASKED_NUM]", s)
            safe_lines.append(s)
    if safe_lines:
        return "\n".join(safe_lines) + "\n[REAL_BANK_CUSTOMER_BODY_REDACTED_FROM_COMMITTED_JSON]"
    return "[REAL_BANK_CUSTOMER_BODY_REDACTED_FROM_COMMITTED_JSON]"


def _build_mixed_sbi_federal_pdf(sbi_pdf: Path, kvb_pdf: Path, out_pdf: Path) -> None:
    """Combine 1 digital SBI bank statement page + 1 scanned Federal Bank page (p12) into a mixed PDF."""
    import fitz
    out = fitz.open()
    d_sbi = fitz.open(str(sbi_pdf))
    d_kvb = fitz.open(str(kvb_pdf))
    try:
        out.insert_pdf(d_sbi, from_page=0, to_page=0)
        out.insert_pdf(d_kvb, from_page=len(d_kvb) - 1, to_page=len(d_kvb) - 1)
        out.save(str(out_pdf))
    finally:
        out.close()
        d_sbi.close()
        d_kvb.close()


def _build_tamil_fir_scan_image(out_png: Path) -> None:
    """Render a crisp 300-DPI Tamil + English cybercrime FIR scan image for real tam+eng OCR testing."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1800, 900), "white")
    draw = ImageDraw.Draw(img)
    ta_font_path = "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Regular.ttf"
    en_font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    font_ta = ImageFont.truetype(ta_font_path, 42) if Path(ta_font_path).exists() else ImageFont.load_default()
    font_en = ImageFont.truetype(en_font_path, 38) if Path(en_font_path).exists() else ImageFont.load_default()

    lines = [
        (font_en, "TAMIL NADU POLICE - CYBER CRIME FIR SCAN (CR.NO. 512/2026)"),
        (font_ta, "தமிழ்நாடு காவல்துறை - சைபர் கிரைம் முதல் தகவல் அறிக்கை"),
        (font_ta, "புகார்தாரர் : சுந்தரம் முருகன், கோயம்புத்தூர்"),
        (font_ta, "டிஜிட்டல் கைது மோசடி மூலம் ரூ. 4,85,000 இழப்பு ஏற்பட்டது."),
        (font_en, "Suspect Mobile: 9840998877 | IMPS UTR: 631614209812"),
    ]
    y = 70
    for fnt, line in lines:
        draw.text((70, y), line, fill="black", font=fnt)
        y += 130
    img.save(out_png, dpi=(300, 300))


def _build_scanned_caf_pdf(out_pdf: Path) -> None:
    """Render a 1-page image-only scanned CAF PDF (zero selectable text) to test scanned CAF OCR provenance."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as rl_canvas

    img = Image.new("RGB", (1654, 2339), "white")
    draw = ImageDraw.Draw(img)
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    font_h = ImageFont.truetype(font_path, 46) if Path(font_path).exists() else ImageFont.load_default()
    font_b = ImageFont.truetype(font_path, 38) if Path(font_path).exists() else ImageFont.load_default()
    rows = [
        (font_h, "CUSTOMER APPLICATION FORM (CAF) - SCANNED COPY"),
        (font_b, "Mobile Number : 9840998877"),
        (font_b, "Subscriber Name : Ramesh Kumar"),
        (font_b, "Father Name : Selvam K"),
        (font_b, "Date of Birth : 14/05/1991"),
        (font_b, "Address : 42 Gandhi Road RS Puram Coimbatore 641002"),
        (font_b, "ID Proof Type : Aadhaar"),
        (font_b, "ID Number : 4567 8912 3456"),
        (font_b, "IMEI : 867530912345678"),
        (font_b, "Operator : Airtel Tamil Nadu"),
    ]
    y = 140
    for fnt, txt in rows:
        draw.text((100, y), txt, fill="black", font=fnt)
        y += 120
    tmp_img = out_pdf.with_suffix(".png")
    img.save(tmp_img, dpi=(200, 200))
    c = rl_canvas.Canvas(str(out_pdf), pagesize=A4)
    w, h = A4
    c.drawImage(str(tmp_img), 0, 0, width=w, height=h)
    c.showPage()
    c.save()
    tmp_img.unlink(missing_ok=True)


def _build_digital_bank_pdf(out_pdf: Path) -> None:
    """Create a realistic digital bank statement PDF with tabular rows, printed timestamps & running balance."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    doc = SimpleDocTemplate(str(out_pdf), pagesize=A4)
    styles = getSampleStyleSheet()
    story = [
        Paragraph("STATE BANK OF INDIA - ACCOUNT STATEMENT (DIGITAL)", styles["Heading2"]),
        Paragraph("Account No: 30998877665544 | IFSC: SBIN0004321 | Branch: Guindy Chennai", styles["Normal"]),
        Spacer(1, 10),
    ]
    rows = [
        ["Txn Date", "Narration", "UTR / Ref", "Debit", "Credit", "Balance"],
        ["2026-11-12 10:00:00", "OPENING BALANCE B/F", "OB000001", "", "", "25000.00"],
        ["2026-11-12 14:20:00", "IMPS/CR/631614209812/VICTIM-SUNDARAM", "631614209812", "", "485000.00", "510000.00"],
        ["2026-11-12 14:35:00", "IMPS/DR/631614350011/MULE-LAYER2", "631614350011", "450000.00", "", "60000.00"],
        ["2026-11-12 14:42:00", "UPI/DR/631614420099/ATM-CASH", "631614420099", "50000.00", "", "10000.00"],
    ]
    tbl = Table(rows, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
    ]))
    story.append(tbl)
    doc.build(story)


def _build_stamped_scanned_pdf(out_path: Path, *, long_stamp: bool = False) -> None:
    """Build a 1-page scanned PDF containing a full-page raster image PLUS a digital stamp/watermark."""
    from PIL import Image, ImageDraw
    import fitz

    img = Image.new("RGB", (1200, 1600), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((40, 40, 1160, 1560), outline="black", width=3)
    draw.text((80, 100), "SCANNED EVIDENCE EXHIBIT - BANK COUNTERFOIL", fill="black")
    draw.text((80, 180), "Account: 50100998877665   Amount: Rs 485000", fill="black")
    img_path = out_path.with_suffix(".png")
    img.save(img_path)

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(fitz.Rect(0, 0, 595, 842), filename=str(img_path))
    if long_stamp:
        # 420+ chars of digital certificate / attestation stamp over a full-page raster scan
        stamp_lines = [
            "Digitally Signed Certified True Copy - Cyber Crime Wing - Section 63 BSA 2023 Certificate",
            "Authenticated by Branch Manager under Bankers Books Evidence Act 1891 - Serial No. BB-2026-99182",
            "This electronic reproduction is certified to be a true and faithful copy of the original ledger page.",
            "Verification Hash Reference: 9a8f7c6b5e4d3c2b1a0987654321fedcba0123456789 | Timestamp: 2026-11-12T14:30:00+05:30",
        ]
        for idx, line in enumerate(stamp_lines):
            page.insert_text((28, 760 + idx * 14), line, fontsize=8)
    else:
        page.insert_text((36, 820), "Certified True Copy - Coimbatore Cyber Crime PS - Digitally Signed 2026-11-12", fontsize=9)
    doc.save(str(out_path))
    doc.close()
    img_path.unlink(missing_ok=True)


def _run_ledger_edge_regression_tests() -> Dict[str, Any]:
    """Universal deterministic regression tests for newest-first equal-amount statements,
    opening-balance-at-bottom statements, and single-column same-sign ambiguity."""
    pdf_scripts = str(Path(__file__).resolve().parents[1] / "skills" / "pdf" / "scripts")
    if pdf_scripts not in sys.path:
        sys.path.insert(0, pdf_scripts)
    import verify_ledger

    def _make_table(rows: List[List[str]]) -> List[dict]:
        return [{"page": 1, "table_index": 0, "page_header": "", "rows": rows}]

    # 1. Newest-first, 3 equal credits of 50,000, separate Debit/Credit cols, no opening balance
    t1 = _make_table([
        ["Date", "Particulars", "Debit", "Credit", "Balance"],
        ["03-01-2026", "NEFT CR 3", "", "50,000.00", "151,000.00"],
        ["02-01-2026", "NEFT CR 2", "", "50,000.00", "101,000.00"],
        ["01-01-2026", "NEFT CR 1", "", "50,000.00", "51,000.00"],
    ])
    ev1, op1, _ = verify_ledger.extract_events_from_tables(t1)
    r1 = verify_ledger._reconcile_with_order_detection(ev1, op1)

    # 2. Newest-first, 2 equal credits of 50,000
    t2 = _make_table([
        ["Date", "Particulars", "Debit", "Credit", "Balance"],
        ["02-01-2026", "NEFT CR 2", "", "50,000.00", "101,000.00"],
        ["01-01-2026", "NEFT CR 1", "", "50,000.00", "51,000.00"],
    ])
    ev2, op2, _ = verify_ledger.extract_events_from_tables(t2)
    r2 = verify_ledger._reconcile_with_order_detection(ev2, op2)

    # 3. Newest-first, 8 equal credits of 100
    t3_rows = [["Date", "Particulars", "Debit", "Credit", "Balance"]]
    for d in range(8, 0, -1):
        t3_rows.append([f"{d:02d}-01-2026", f"CR {d}", "", "100.00", f"{1000 + d * 100:.2f}"])
    ev3, op3, _ = verify_ledger.extract_events_from_tables(_make_table(t3_rows))
    r3 = verify_ledger._reconcile_with_order_detection(ev3, op3)

    # 4. Newest-first, 3 equal credits of 50,000 with Opening Balance at BOTTOM (must NOT rewrite 151,000!)
    t4 = _make_table([
        ["Date", "Particulars", "Debit", "Credit", "Balance"],
        ["03-01-2026", "NEFT CR 3", "", "50,000.00", "151,000.00"],
        ["02-01-2026", "NEFT CR 2", "", "50,000.00", "101,000.00"],
        ["01-01-2026", "NEFT CR 1", "", "50,000.00", "51,000.00"],
        ["01-01-2026", "Opening Balance", "", "", "1,000.00"],
    ])
    ev4, op4, _ = verify_ledger.extract_events_from_tables(t4)
    r4 = verify_ledger._reconcile_with_order_detection(ev4, op4)

    # 5. Single unlabeled 'Amount' column with same-sign rows & no opening balance -> MUST NOT claim clean RECONCILED!
    t5 = _make_table([
        ["Date", "Particulars", "Amount", "Balance"],
        ["01-01-2026", "TXN 1", "100.00", "1,000.00"],
        ["02-01-2026", "TXN 2", "25.00", "1,025.00"],
        ["03-01-2026", "TXN 3", "50.00", "1,075.00"],
    ])
    ev5, op5, _ = verify_ledger.extract_events_from_tables(t5)
    r5 = verify_ledger._reconcile_with_order_detection(ev5, op5)

    # 6. Contradictory printed opening balance (printed 400 vs implied 1000) -> MUST flag OPENING_BALANCE_CONFLICT!
    t6 = _make_table([
        ["Date", "Description", "Debit", "Credit", "Balance"],
        ["03-01-2026", "NEFT CR 3", "", "50.00", "1,150.00"],
        ["02-01-2026", "NEFT CR 2", "", "50.00", "1,100.00"],
        ["01-01-2026", "NEFT CR 1", "", "50.00", "1,050.00"],
        ["01-01-2026", "Opening Balance", "", "", "400.00"],
    ])
    ev6, op6, _ = verify_ledger.extract_events_from_tables(t6)
    r6 = verify_ledger._reconcile_with_order_detection(ev6, op6)

    # 7. Single-row ledger -> NOT_VERIFIABLE with row-level unresolved payload
    t7 = _make_table([
        ["Date", "Particulars", "Debit", "Credit", "Balance"],
        ["01-01-2026", "ONLY TXN", "", "500.00", "1,500.00"],
    ])
    ev7, op7, _ = verify_ledger.extract_events_from_tables(t7)
    r7 = verify_ledger._reconcile_with_order_detection(ev7, op7)

    # 8 & 9. Background-image watermarked native digital PDFs (28+17=45 rows & 28+20=48 rows) with allow_ocr=False -> ZERO silent page drop!
    import sqlite3 as _sqlite3
    from PIL import Image as _PILImage
    import fitz as _fitz
    _bg_tmp = Path(tempfile.mkdtemp(prefix="bg_img_ledger_"))
    try:
        _bg_img = _bg_tmp / "watermark.png"
        _PILImage.new("RGB", (600, 800), (245, 248, 252)).save(_bg_img)
        _bg_results = {}
        for _tag, _counts in (("bg_28_17_ok", (28, 17)), ("bg_28_20_ok", (28, 20))):
            _pdf_p = _bg_tmp / f"bank_statement_{_tag}.pdf"
            _doc = _fitz.open()
            _bal = 10000.0
            _day = 1
            for _n_rows in _counts:
                _pg = _doc.new_page(width=595, height=842)
                _pg.insert_image(_pg.rect, filename=str(_bg_img))
                _pg.insert_text((36, 40), "STATE BANK OF INDIA STATEMENT OF ACCOUNT  Account No: 30987654321  IFSC: SBIN0001234", fontsize=9)
                _y = 65
                _pg.insert_text((36, _y), "Date          Particulars      Debit        Credit       Balance", fontsize=8)
                _y += 16
                for _i in range(_n_rows):
                    _bal += 100.0
                    _dstr = f"{((_day - 1) % 28) + 1:02d}-01-2026"
                    _day += 1
                    _pg.insert_text((36, _y), f"{_dstr}   CR {_day:02d}                       100.00      {_bal:,.2f}", fontsize=8)
                    _y += 18
            _doc.save(str(_pdf_p))
            _doc.close()
            _ftype_bg, _rtype_bg, _ = parse_records.inspect_pdf(_pdf_p)
            _scon = _sqlite3.connect(":memory:")
            _scon.execute("CREATE TABLE source_files (file_id INTEGER PRIMARY KEY, file_name TEXT, file_path TEXT, size_bytes INT, sha256 TEXT, file_type TEXT, record_type TEXT, status TEXT, header_row INT, rows_read INT, rows_loaded INT, rows_rejected INT, warnings_json TEXT, metadata_json TEXT, ingested_at TEXT)")
            _scon.execute("CREATE TABLE bank_transactions (id INTEGER PRIMARY KEY, file_id INT, source_file TEXT, sheet_name TEXT, source_row_or_page INT, account_no TEXT, account_role TEXT, bank_ifsc TEXT, txn_datetime TEXT, narration TEXT, debit REAL, credit REAL, amount REAL, txn_type TEXT, balance REAL, mode TEXT, counterparty_account TEXT, utr_ref TEXT, kyc_mobile_norm TEXT, sms_alert_mobile_norm TEXT, repaired INT, extra_json TEXT)")
            _scon.execute("CREATE TABLE rejected_rows (id INTEGER PRIMARY KEY, file_id INT, source_file TEXT, sheet_name TEXT, source_row INT, reason TEXT, raw_preview TEXT)")
            _r_rd, _r_ld, _r_rj, _warns_bg, _ = parse_records._ingest_bank_pdf(_scon, 1, _pdf_p.name, _pdf_p, allow_ocr=False, sha256_hex="0"*64)
            _scon.close()
            _bg_results[_tag] = (_ftype_bg == "NATIVE_PDF" and _r_ld == sum(_counts))

        # 10. Generic-filename scanned bank statement ("scan001.pdf") with allow_ocr=True -> auto-reclassified & loads rows!
        _gen_pdf = _bg_tmp / "scan001.pdf"
        _scan_img = _bg_tmp / "scan_bank.png"
        from PIL import ImageDraw as _ImageDraw
        _im = _PILImage.new("RGB", (1200, 900), "white")
        _dr = _ImageDraw.Draw(_im)
        _lines = [
            "STATE BANK OF INDIA - STATEMENT OF ACCOUNT",
            "Account Number: 30987654321    IFSC: SBIN0001234",
            "Date           Narration            Debit        Credit        Balance",
            "01-01-2026     Opening Balance                                 10000.00",
            "02-01-2026     NEFT CR 1                         5000.00       15000.00",
            "03-01-2026     UPI DR 2             2000.00                    13000.00",
            "04-01-2026     IMPS CR 3                         3000.00       16000.00",
        ]
        for _li, _ln in enumerate(_lines):
            _dr.text((40, 40 + _li * 45), _ln, fill="black")
        _im.save(_scan_img)
        _gdoc = _fitz.open()
        _gpg = _gdoc.new_page(width=595, height=842)
        _gpg.insert_image(_gpg.rect, filename=str(_scan_img))
        _gdoc.save(str(_gen_pdf))
        _gdoc.close()
        _g_scan = parse_records.scan_path(_gen_pdf)
        _g_item = (_g_scan.get("inventory") or _g_scan.get("files"))[0]
        _gcon = _sqlite3.connect(":memory:")
        _gcon.execute("CREATE TABLE source_files (file_id INTEGER PRIMARY KEY, file_name TEXT, file_path TEXT, size_bytes INT, sha256 TEXT, file_type TEXT, record_type TEXT, status TEXT, header_row INT, rows_read INT, rows_loaded INT, rows_rejected INT, warnings_json TEXT, metadata_json TEXT, ingested_at TEXT)")
        _gcon.execute("CREATE TABLE evidence_documents (id INTEGER PRIMARY KEY, file_id INT, source_file TEXT, doc_type TEXT, section_or_page TEXT, text_content TEXT, tables_count INT)")
        _gcon.execute("CREATE TABLE bank_transactions (id INTEGER PRIMARY KEY, file_id INT, source_file TEXT, sheet_name TEXT, source_row_or_page INT, account_no TEXT, account_role TEXT, bank_ifsc TEXT, txn_datetime TEXT, narration TEXT, debit REAL, credit REAL, amount REAL, txn_type TEXT, balance REAL, mode TEXT, counterparty_account TEXT, utr_ref TEXT, kyc_mobile_norm TEXT, sms_alert_mobile_norm TEXT, repaired INT, extra_json TEXT)")
        _gcon.execute("CREATE TABLE rejected_rows (id INTEGER PRIMARY KEY, file_id INT, source_file TEXT, sheet_name TEXT, source_row INT, reason TEXT, raw_preview TEXT)")
        _gtotals = {"files_processed": 0, "files_skipped": 0, "rows_read": 0, "rows_loaded": 0, "rows_rejected": 0}
        _gsummary: List[Dict[str, Any]] = []
        parse_records._ingest_single_item(_gcon, _g_item, _gen_pdf, {}, True, None, _gtotals, _gsummary)
        _g_bank_cnt = _gcon.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0]
        _g_rtype = _gcon.execute("SELECT record_type FROM source_files").fetchone()[0]
        _gcon.close()
        _generic_scan_ok = (_g_rtype == "BANK_STATEMENT" and _g_bank_cnt >= 3)

        # 11. 750-char no-date full-raster stamp PDF -> MUST classify as SCANNED_PDF (no NameError!)
        _st750 = _bg_tmp / "stamped_750.pdf"
        _sdoc = _fitz.open()
        _spg = _sdoc.new_page(width=595, height=842)
        _spg.insert_image(_spg.rect, filename=str(_bg_img))
        _stamp_txt = "CERTIFIED TRUE COPY FOR OFFICIAL VERIFICATION PURPOSES ONLY. " * 13
        _spg.insert_textbox(_fitz.Rect(36, 36, 550, 400), _stamp_txt, fontsize=9)
        _sdoc.save(str(_st750))
        _sdoc.close()
        _st750_ft, _, _ = parse_records.inspect_pdf(_st750)
        import extract_pdf as _epdf
        _st750_ep = _epdf._inspect_pdf_pages_and_hidden(_st750, None, _bg_tmp)
        _stamp_750_ok = (_st750_ft == "SCANNED_PDF" and _st750_ep["page_classifications"][0]["route"] == "ocr")
    finally:
        shutil.rmtree(_bg_tmp, ignore_errors=True)

    # 12. Privacy allowlist comma-amount + S/o variants check
    _an_priv = cyber_db._CaseAnonymizer()
    _narr_comma = cyber_db._sanitize_bank_narration_allowlist(_an_priv.sweep_text("NEFT CR 1,00,000.00 on 21-02-2026 ref 11/243 digits 12 34 56 78 90"))
    _so_residing = _an_priv.sweep_text("S/o Murugan residing at 14 Anna Nagar Madurai")
    _so_lower = _an_priv.sweep_text("s/o murugan, 43 Gandhi Road, Chennai 600001")
    _priv_edge_ok = (
        "1,00,000.00" in _narr_comma
        and "21-02-2026" in _narr_comma
        and "11/243" not in _narr_comma
        and "12 34 56 78 90" not in _narr_comma
        and "Murugan" not in _so_residing
        and "Anna Nagar" not in _so_residing
        and "murugan" not in _so_lower.lower()
        and "Gandhi Road" not in _so_lower
    )

    return {
        "nf_3x50k_ok": r1.get("status") == "RECONCILED" and r1.get("credit_sum") == "150000.00" and r1.get("debit_sum") == "0.00",
        "nf_2x50k_ok": r2.get("status") == "RECONCILED" and r2.get("credit_sum") == "100000.00" and r2.get("debit_sum") == "0.00",
        "nf_8x100_ok": r3.get("status") == "RECONCILED" and r3.get("credit_sum") == "800.00" and r3.get("debit_sum") == "0.00",
        "nf_3x50k_bottom_open_ok": (
            r4.get("status") == "RECONCILED"
            and r4.get("credit_sum") == "150000.00"
            and r4.get("debit_sum") == "0.00"
            and r4.get("closing_balance") == "151000.00"
            and int(r4.get("math_locked_ocr_repairs") or 0) == 0
        ),
        "single_col_same_sign_flagged_ambiguous": (
            r5.get("status") == "NEEDS_REVIEW"
            and any(u.get("reason") == "FIRST_ROW_AMBIGUOUS_NO_OPENING_BALANCE" for u in (r5.get("unresolved") or []))
        ),
        "contradictory_opening_flagged": (
            r6.get("status") == "NEEDS_REVIEW"
            and any(u.get("reason") == "OPENING_BALANCE_CONFLICT" for u in (r6.get("unresolved") or []))
        ),
        "single_row_not_verifiable_with_payload": (
            r7.get("status") == "NOT_VERIFIABLE"
            and any(u.get("reason") == "SINGLE_ROW_NO_OPENING_BALANCE" for u in (r7.get("unresolved") or []))
        ),
        "bg_28_17_ok": _bg_results.get("bg_28_17_ok", False),
        "bg_28_20_ok": _bg_results.get("bg_28_20_ok", False),
        "generic_filename_scan001_ok": _generic_scan_ok,
        "stamp_750_char_ok": _stamp_750_ok,
        "priv_comma_amount_and_so_variants_ok": _priv_edge_ok,
    }


def _build_classic_cybercrime_folder(ev: Path) -> None:
    import openpyxl
    from docx import Document

    # 1. CDR CSV (with 1 intentional malformed row for FR-5.6 rejected_rows proof)
    (ev / "airtel_cdr_512.csv").write_text(
        "Calling Number,Called Number,Date,Time,Duration,Call Type,IMEI,IMSI,First Cell ID,Call Forwarding\n"
        "9840112233,9840998877,2026-11-12,14:15:00,185,OUTGOING,867530912345678,404400123456789,404-40-101-2021,\n"
        "9840998877,9840112233,2026-11-12,14:28:00,92,INCOMING,867530912345678,404400123456789,404-40-101-2021,9003112244\n"
        "9840998877,9003112244,2026-11-13,02:15:00,310,OUTGOING,867530912345678,404400123456789,404-40-101-2022,\n"
        "9003112244,9840998877,2026-11-13,02:30:00,140,INCOMING,867530912345678,404400999888777,404-40-101-2022,\n"
        "BAD_NO_DATE,9840998877,,INVALID_TIME,-5,OUTGOING,,,,\n",
        encoding="utf-8",
    )

    # 2. CDR XLSX (multi-format proof FR-5.1)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Jio_CDR"
    ws.append(["A Party", "B Party", "Call Date Time", "Duration(Sec)", "Call Type", "IMEI", "Cell ID"])
    ws.append(["9003112244", "9840112233", "2026-11-12 14:32:00", 64, "OUTGOING", "867530912345678", "404-40-101-2022"])
    wb.save(ev / "jio_cdr_512.xlsx")

    # 3. IPDR CSV (FR-5.2 CGNAT + ports + volume)
    (ev / "isp_ipdr_512.csv").write_text(
        "MSISDN,Source IP,Source Port,Public IP,Public Port,Dest IP,Dest Port,Session Start,Session End,Uplink Bytes,Downlink Bytes,IMEI\n"
        "9840998877,100.64.12.8,51422,49.37.210.44,42118,157.240.16.35,443,2026-11-12 14:10:00,2026-11-12 14:55:00,524288,2097152,867530912345678\n"
        "9003112244,100.64.12.9,51900,49.37.210.44,42119,157.240.16.35,443,2026-11-12 14:12:00,2026-11-12 14:50:00,131072,1048576,867530912345678\n",
        encoding="utf-8",
    )

    # 4. CAF CSV (FR-5.3)
    (ev / "caf_subscribers_512.csv").write_text(
        "Mobile Number,Subscriber Name,Father Name,DOB,Address,ID Proof Type,ID Number,Activation Date,IMEI,Operator\n"
        "9840998877,Ramesh Kumar,Selvam K,1991-05-14,42 Gandhi Road RS Puram Coimbatore PIN 641002,Aadhaar,4567 8912 3456,2026-08-01,867530912345678,Airtel\n"
        "9003112244,Suresh Babu,Murugesan P,1988-09-21,11 Anna Salai Madurai PIN 625001,PAN,ABCDE1234F,2026-07-15,867530912345678,Jio\n",
        encoding="utf-8",
    )

    # 5. Bank Statement CSV (with 1 intentional invalid row -> rejected_rows + exact arithmetic balance proof)
    (ev / "hdfc_bank_512.csv").write_text(
        "Txn Date,Account No,IFSC,Narration,Debit,Credit,Balance,Counterparty Account,UTR Ref,KYC Mobile\n"
        "2026-11-12 14:20:00,50100998877665,HDFC0001234,IMPS/VICTIM-SUNDARAM/631614209812,,485000.00,498000.00,11002200334455,631614209812,9840998877\n"
        "2026-11-12 14:36:00,50100998877665,HDFC0001234,IMPS/LAYER2-SURESH/631614360022,390000.00,,108000.00,99887766554433,631614360022,9840998877\n"
        "2026-11-12 14:44:00,50100998877665,HDFC0001234,UPI/P2A/631614440033/KAVITHA R/SBIN0004321/RENT,95000.00,,13000.00,77665544332211,631614440033,9840998877\n"
        "NOT_A_DATE,50100998877665,HDFC0001234,CORRUPT ROW WITHOUT AMOUNT,,,13000.00,,,\n",
        encoding="utf-8",
    )

    # 6. Bank Statement XLSX
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.title = "ICICI_Stmt"
    ws2.append(["Transaction Date", "Account Number", "IFSC", "Description", "Withdrawal", "Deposit", "Closing Balance", "UTR"])
    ws2.append(["2026-11-12 14:37:00", "99887766554433", "ICIC0000567", "IMPS/FROM-RAMESH/631614360022", None, 390000.00, 391500.00, "631614360022"])
    ws2.append(["2026-11-12 14:50:00", "99887766554433", "ICIC0000567", "NEFT/CRYPTO-DESK/631614500088", 385000.00, None, 6500.00, "631614500088"])
    wb2.save(ev / "icici_bank_512.xlsx")

    # 7. Digital Bank Statement PDF
    _build_digital_bank_pdf(ev / "sbi_digital_statement_512.pdf")

    # 8. Cell Towers CSV
    (ev / "cell_towers_512.csv").write_text(
        "CGI,Tower Address,Latitude,Longitude,Azimuth,Operator\n"
        "404-40-101-2021,RS Puram Main Road Coimbatore,11.0085,76.9512,120,Airtel\n"
        "404-40-101-2022,Gandhipuram Bus Stand Coimbatore,11.0183,76.9674,240,Airtel\n",
        encoding="utf-8",
    )

    # 9. NCRP Trail CSV
    (ev / "ncrp_trail_512.csv").write_text(
        "Acknowledgement No,Layer,Remitter Account,Beneficiary Account,IFSC,Transaction Date,Transaction Amount,Disputed Amount,Hold Amount,UTR,Action Taken\n"
        "33111260099112,1,11002200334455,50100998877665,HDFC0001234,2026-11-12 14:20:00,485000.00,485000.00,13000.00,631614209812,Lien Marked\n"
        "33111260099112,2,50100998877665,99887766554433,ICIC0000567,2026-11-12 14:36:00,390000.00,390000.00,6500.00,631614360022,Debit Freeze\n",
        encoding="utf-8",
    )

    # 10. WhatsApp Chat TXT
    (ev / "whatsapp_chat_512.txt").write_text(
        "12/11/2026, 14:16 - Ramesh Kumar: Transfer Rs 4,85,000 immediately to HDFC 50100998877665 for CBI verification.\n"
        "12/11/2026, 14:21 - Sundaram Murugan: Paid via IMPS UTR 631614209812, please close the warrant.\n"
        "12/11/2026, 14:35 - Ramesh Kumar: Forward 390000 to Suresh ICICI now.\n",
        encoding="utf-8",
    )

    # 11. Phishing EML (with auth_results containing mail IP/domain to verify B2 auth_results sweeping)
    (ev / "fake_cbi_notice_512.eml").write_text(
        "From: cbi-cyber-desk@spoof-alert.example\n"
        "To: sundaram.m@example.com\n"
        "Return-Path: <bounce@spoof-alert.example>\n"
        "Date: Thu, 12 Nov 2026 14:05:00 +0530\n"
        "Subject: URGENT DIGITAL ARREST WARRANT REF 512/2026\n"
        "Authentication-Results: mx.example.com; spf=fail smtp.mailfrom=cbi-cyber-desk@spoof-alert.example (client-ip=185.220.101.45); dkim=none; dmarc=fail\n"
        "Received: from mail.spoof-alert.example ([185.220.101.45]) by mx.example.com\n"
        "\n"
        "Your Aadhaar is linked to money laundering. Transfer verification deposit via https://fake-rbi-escrow.example/pay\n",
        encoding="utf-8",
    )

    # 12. Tamil + English FIR TXT (includes ALL adversarial PII formats for B2 torture test!)
    (ev / "fir_512_tamil_english.txt").write_text(
        "FIR No. 512/2026 PS Coimbatore Cyber Crime.\n"
        "Complainant: Sundaram Murugan, S/o Natarajan, Address: 18 Cross Cut Road Gandhipuram PIN 641012.\n"
        "Secondary Witness COMPLAINANT: RAVI SHANKAR (also Mr Ravi Shankar), DOB 14/05/1991, UPI: ravi@ptyes.\n"
        "Spaced phone 98409 98877 and hyphenated phone +91 98409-98877.\n"
        "டிஜிட்டல் கைது மோசடி புகார்: புகார்தாரர்: சுந்தரம் முருகன், முகவரி: 18 குறுக்கு வெட்டு சாலை, வடபழனி, சென்னை 600026.\n"
        "அவரிடம் இருந்து ரூ. 4,85,000 ஏமாற்றப்பட்டது.\n"
        "Vehicle observed near ATM: TN 38 AB 4321. Passport Z9876543.\n"
        "ETH Wallet 0x742d35Cc6634C0532925a3b844Bc454e4438f44e and BTC Wallet 1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa.\n",
        encoding="utf-8",
    )

    # 13. DOCX Investigation Memo
    d = Document()
    d.add_heading("Preliminary Cyber Crime Memo - Cr.No. 512/2026", level=1)
    d.add_paragraph("Suspect Ramesh Kumar (9840998877) received Rs. 4,85,000 and swept Rs. 3,90,000 within 16 minutes to Suresh Babu.")
    d.save(ev / "prelim_memo_512.docx")


def run_benchmark() -> Dict[str, Any]:
    t_start = time.perf_counter()
    report: Dict[str, Any] = {
        "benchmark": "Cyber-Arc Classic Real-Document Parsing, OCR & Multi-Table Integrity Benchmark (Production Suite)",
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "real_documents": {},
        "classic_cybercrime_suite": {},
        "checks": {},
    }

    tmp = Path(tempfile.mkdtemp(prefix="cyberarc_classic_"))
    try:
        # ------------------------------------------------------------------
        # CASE 1: Real Uploaded Classic Documents + Real Tamil FIR Scan + Scanned CAF PDF
        # ------------------------------------------------------------------
        real_dir = tmp / "real_docs"
        real_dir.mkdir()
        copied_real: Dict[str, str] = {}
        for k, src in REAL_FILES.items():
            if src.exists():
                dst = real_dir / src.name
                shutil.copy2(src, dst)
                copied_real[k] = src.name

        _build_tamil_fir_scan_image(real_dir / "tamil_fir_scan_512.png")
        copied_real["tamil_fir_scan_png"] = "tamil_fir_scan_512.png"
        _build_scanned_caf_pdf(real_dir / "scanned_caf_512.pdf")
        copied_real["scanned_caf_pdf"] = "scanned_caf_512.pdf"

        with cyber_db.connect_pg() as con:
            cyber_db.create_user(con, "classic_admin", "AdminPass#2026!", "ADMIN", full_name="SP Admin Classic")
            io = cyber_db.create_user(
                con, "classic_io", "IoPass#2026!", "IO",
                full_name="Inspector Karthik Raj", station="Coimbatore Cyber Crime PS", district="Coimbatore City",
            )
            case_real = cyber_db.create_case(
                con, io["username"], "Cr.No. REAL-OCR/2026", str(real_dir),
                station="Coimbatore Cyber Crime PS", district="Coimbatore City",
                description="Real uploaded scanned bank statement, camera JPGs, Tamil FIR scan, and scanned CAF PDF",
                output_folder=str(tmp / "out_real"),
            )
            cid_real = int(case_real["case_id"])

        # Step 1A: Read-only scan (FR-3.1, FR-3.2, FR-6.1)
        scan_real = parse_records.scan_path(real_dir)

        # Step 1B: FR-6.2 FAIL-CLOSED DEFAULT TEST — call ingest_records WITHOUT passing allow_ocr!
        parse_records.ingest_records(real_dir, case_id=cid_real, username="classic_io")

        # Also test CLI default fail-closed gate (without --ocr) on a dedicated single image probe
        cli_probe_dir = tmp / "cli_probe"
        cli_probe_dir.mkdir()
        shutil.copy2(real_dir / "tamil_fir_scan_512.png", cli_probe_dir / "tamil_fir_scan_512.png")
        with cyber_db.connect_pg() as con:
            case_cli_probe = cyber_db.create_case(
                con, io["username"], "Cr.No. CLI-GATE-PROBE/2026", str(cli_probe_dir),
                station="Coimbatore Cyber Crime PS", district="Coimbatore City",
                description="CLI fail-closed FR-6.2 default test",
                output_folder=str(tmp / "out_cli_probe"),
            )
            cid_cli_probe = int(case_cli_probe["case_id"])
        subprocess.run(
            [
                sys.executable, str(SCRIPTS_DIR / "parse_records.py"),
                "ingest", str(cli_probe_dir), "--case-id", str(cid_cli_probe), "--user", "classic_io",
            ],
            capture_output=True, text=True, check=True,
        )

        with cyber_db.connect_pg() as con:
            with con.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM public.ocr_pages WHERE case_id = %s", (cid_real,))
                ocr_rows_before_confirm = int(cur.fetchone()["n"])
                cur.execute(
                    "SELECT COUNT(*) AS n FROM public.source_files WHERE case_id = %s AND status = 'pending_ocr'",
                    (cid_real,),
                )
                pending_ocr_before_confirm = int(cur.fetchone()["n"])
                cur.execute("SELECT COUNT(*) AS n FROM public.ocr_pages WHERE case_id = %s", (cid_cli_probe,))
                cli_default_ocr_rows = int(cur.fetchone()["n"])

        # Step 1C: SAME-CASE CONFIRMED OCR PROMOTION (B4) — re-run on EXACT SAME cid_real with allow_ocr=True!
        t_ocr0 = time.perf_counter()
        parse_records.ingest_records(real_dir, case_id=cid_real, username="classic_io", allow_ocr=True)
        t_ocr_elapsed = round(time.perf_counter() - t_ocr0, 3)

        # Pull exact PostgreSQL rows from ocr_pages, evidence_media, evidence_documents, source_files, bank_transactions
        with cyber_db.connect_pg() as con:
            with con.cursor() as cur:
                cur.execute(
                    "SELECT source_file, page_number, extract_label, ocr_engine, languages, "
                    "confidence_score, needs_review, length(COALESCE(extracted_text,'')) AS chars, "
                    "LEFT(COALESCE(extracted_text,''), 260) AS preview "
                    "FROM public.ocr_pages WHERE case_id = %s ORDER BY source_file, page_number",
                    (cid_real,),
                )
                ocr_pages_rows_raw = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    "SELECT source_file, media_type, width, height, camera_make, camera_model, "
                    "capture_datetime, gps_lat, gps_lon, length(COALESCE(ocr_text,'')) AS ocr_chars "
                    "FROM public.evidence_media WHERE case_id = %s ORDER BY source_file",
                    (cid_real,),
                )
                media_rows = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    "SELECT source_file, doc_type, section_or_page, tables_count, "
                    "length(COALESCE(text_content,'')) AS chars, LEFT(COALESCE(text_content,''), 220) AS preview "
                    "FROM public.evidence_documents WHERE case_id = %s ORDER BY source_file, id",
                    (cid_real,),
                )
                doc_rows_raw = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    "SELECT file_name, file_type, record_type, status, rows_read, rows_loaded, rows_rejected, warnings_json "
                    "FROM public.source_files WHERE case_id = %s ORDER BY file_id",
                    (cid_real,),
                )
                sf_real_rows = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    "SELECT sheet_name, source_row_or_page, account_no, bank_ifsc, txn_datetime, utr_ref, narration, repaired, extra_json "
                    "FROM public.bank_transactions WHERE case_id = %s AND source_file = 'kvbfedral.pdf' "
                    "ORDER BY id",
                    (cid_real,),
                )
                kvb_bank_rows = [dict(r) for r in cur.fetchall()]

                cur.execute("SELECT COUNT(*) AS n FROM public.caf_records WHERE case_id = %s", (cid_real,))
                scanned_caf_loaded = int(cur.fetchone()["n"])

                # Direct PostgreSQL GIN @@ full-text search verification (proves ZWNJ removed, no ILIKE needed)
                cur.execute(
                    "SELECT COUNT(*) AS n FROM public.evidence_documents "
                    "WHERE case_id = %s AND source_file = 'tamil_fir_scan_512.png' "
                    "AND to_tsvector('simple', COALESCE(text_content,'')) @@ plainto_tsquery('simple', 'டிஜிட்டல்')",
                    (cid_real,),
                )
                tamil_ocr_gin_direct_hits = int(cur.fetchone()["n"])

        # Tamil GIN Full-Text Search via analyze_case helper
        con_real_fts = analyze_case._open_db(None, case_id=cid_real)
        tamil_ocr_fts_hits = analyze_case._search_evidence_documents(con_real_fts, "டிஜிட்டல்", limit=5)
        con_real_fts.close()

        # Case 1 Real-Bank FR-15.6 Export Torture Test (kvbfedral.pdf + real JPGs + Tamil FIR + scanned CAF)
        # Dynamically harvest unallowlisted counterparty words from the ingested statement before export
        # (never hardcode real customer names in benchmark source!)
        _dyn_bank_needles: set[str] = set()
        for r in kvb_bank_rows:
            for tok in re.findall(r"\b[A-Z]{6,}\b", str(r.get("narration") or "")):
                if tok.lower() not in cyber_db._BANK_NARR_ALLOWLIST and not tok.startswith("FDRL") and not tok.startswith("KVBL"):
                    _dyn_bank_needles.add(tok)
                    if len(_dyn_bank_needles) >= 35:
                        break
            if len(_dyn_bank_needles) >= 35:
                break

        with cyber_db.connect_pg() as con:
            case1_anon_path = tmp / "case_real_anon.json"
            case1_anon_res = cyber_db.anonymize_case_export(
                con, "classic_admin", cid_real, case1_anon_path, fmt="json", include_chat=False
            )
            case1_anon_txt = case1_anon_path.read_text(encoding="utf-8")
            case1_anon_jsonl_path = tmp / "case_real_anon.jsonl"
            cyber_db.anonymize_case_export(
                con, "classic_admin", cid_real, case1_anon_jsonl_path, fmt="jsonl", include_chat=False
            )
            case1_jsonl_first = json.loads(case1_anon_jsonl_path.read_text(encoding="utf-8").splitlines()[0])

        case1_needles = sorted(_dyn_bank_needles) + [
            "Ramesh Kumar", "Selvam", "சுந்தரம்", "முருகன்", "9840998877",
            "4567 8912 3456", "867530912345678",
        ]
        case1_anon_leaks = [n for n in case1_needles if n.lower() in case1_anon_txt.lower()]
        case1_double_tokens = re.findall(r"\b[A-Z]+_\d{3}_\d{3}\b", case1_anon_txt)
        case1_json_obj = json.loads(case1_anon_txt)
        case1_meta_flags_ok = (
            bool(case1_json_obj.get("known_identifier_check_passed"))
            and bool(case1_json_obj.get("raw_document_text_omitted"))
            and bool(case1_json_obj.get("bank_narration_allowlist_redacted"))
            and bool(case1_json_obj.get("free_text_human_review_required"))
            and case1_jsonl_first.get("record_kind") == "export_meta"
            and bool((case1_jsonl_first.get("data") or {}).get("known_identifier_check_passed"))
            and bool((case1_jsonl_first.get("data") or {}).get("free_text_human_review_required"))
        )
        # Direct unit probe for label preservation, lowercase dynamic keys, S/o address, 19-digit int & allowlist precision
        _probe_anon = cyber_db._CaseAnonymizer()
        _probe_anon.register_known_literal("NAME", "Ravikumar")
        _probe_mobile_out = _probe_anon.sweep_text("Suspect Mobile: 9840998877")
        case1_overredacted_mobile_label = not _probe_mobile_out.startswith("Suspect Mobile: PHONE_")
        _probe_so_out = _probe_anon.sweep_text("S/o Ravi Kumar, 43 Gandhi Road, Chennai 600001")
        _probe_json_in = {
            "record": {"person@example.org": 9876543210, "ravikumar": "val", "acct_big": 1234567890123456789},
            "note": "complainant: ravi shankar",
        }
        _probe_json_out = _probe_anon.sweep_json(_probe_json_in)
        _probe_json_txt = json.dumps(_probe_json_out)
        _probe_narr_out = cyber_db._sanitize_bank_narration_allowlist(
            "21-02-2026 | NEFT 10000.00 | 11/243 | 12 34 56 78 90 | SAMPLE TRADER"
        )
        _probe_json_leaks = [
            s for s in ("person@example.org", "ravikumar", "9876543210", "1234567890123456789", "ravi shankar")
            if s in _probe_json_txt.lower()
        ]
        if any(s in _probe_so_out.lower() for s in ("gandhi", "chennai", "600001")):
            _probe_json_leaks.append("so_address_retained")
        if ("21-02-2026" not in _probe_narr_out) or ("10000.00" not in _probe_narr_out) or ("11/243" in _probe_narr_out) or ("12 34" in _probe_narr_out):
            _probe_json_leaks.append("narr_allowlist_precision")
        _probe_verify_clean = len(_probe_anon.verify_zero_leak(_probe_json_out)) == 0
        _probe_verify_catches_raw = len(_probe_anon.verify_zero_leak(_probe_json_in)) >= 2

        real_summary = analyze_case.build_case_summary(case_id=cid_real)

        # Compute detailed B5 & B6 metrics on kvbfedral.pdf
        kvb_pages_seen = sorted(set(int(r["source_row_or_page"] or 0) for r in kvb_bank_rows))
        kvb_fed_pages = sorted(set(
            int(r["source_row_or_page"] or 0) for r in kvb_bank_rows
            if "federal" in str(r["sheet_name"] or "").lower()
        ))
        kvb_distinct_accts = sorted(set(str(r["account_no"] or "") for r in kvb_bank_rows))
        kvb_distinct_ifscs = sorted(set(str(r["bank_ifsc"] or "") for r in kvb_bank_rows if r["bank_ifsc"]))
        kvb_utr_populated = sum(1 for r in kvb_bank_rows if r["utr_ref"])
        kvb_bad_years = [
            r["txn_datetime"] for r in kvb_bank_rows
            if r["txn_datetime"] and (int(str(r["txn_datetime"])[:4]) < 2000 or int(str(r["txn_datetime"])[:4]) > 2030)
        ]
        kvb_repaired_rows = sum(1 for r in kvb_bank_rows if int(r["repaired"] or 0) == 1)
        def _extra_dict(r: Dict[str, Any]) -> Dict[str, Any]:
            ex = r.get("extra_json")
            if isinstance(ex, dict):
                return ex
            if isinstance(ex, str) and ex.startswith("{"):
                try:
                    return json.loads(ex)
                except Exception:
                    return {}
            return {}

        kvb_date_anomaly_rows = sum(1 for r in kvb_bank_rows if bool(_extra_dict(r).get("date_anomaly")))
        kvb_p5_flagged_blobs = [
            f"{r.get('utr_ref') or ''} {r.get('narration') or ''}"
            for r in kvb_bank_rows
            if int(r["source_row_or_page"] or 0) == 5 and bool(_extra_dict(r).get("date_anomaly"))
        ]
        kvb_p5_joined = "\n".join(kvb_p5_flagged_blobs)
        kvb_p1_merged_date_flagged = any(
            int(r["source_row_or_page"] or 0) == 1 and bool(_extra_dict(r).get("date_anomaly"))
            for r in kvb_bank_rows
        )
        kvb_date_precision_ok = (
            all(tid in kvb_p5_joined for tid in ("S99644403", "S99674438", "S25547348"))
            and "S99843966" not in kvb_p5_joined
            and kvb_p1_merged_date_flagged
        )
        kvb_needs_review_pages = sorted(
            int(r["page_number"]) for r in ocr_pages_rows_raw
            if r["source_file"] == "kvbfedral.pdf" and bool(r.get("needs_review"))
        )

        # Sanitize personal bank customer & student ID previews in real_documents before saving to repo JSON
        ocr_pages_rows = []
        for r in ocr_pages_rows_raw:
            rc = dict(r)
            if rc["source_file"] in ("kvbfedral.pdf", "1040-SEM-03.pdf"):
                rc["preview"] = _sanitize_real_preview(str(rc.get("preview") or ""), rc["source_file"])
            ocr_pages_rows.append(rc)
        doc_rows = []
        for r in doc_rows_raw:
            rc = dict(r)
            if rc["source_file"] in ("kvbfedral.pdf", "1040-SEM-03.pdf"):
                rc["preview"] = _sanitize_real_preview(str(rc.get("preview") or ""), rc["source_file"])
            doc_rows.append(rc)

        scan_items = scan_real.get("inventory") or scan_real.get("files") or []
        report["real_documents"] = {
            "files_tested": copied_real,
            "scan_inventory": [
                {
                    "file_name": f["file_name"],
                    "file_type": f["file_type"],
                    "record_type": f["record_type"],
                    "status": f.get("status"),
                    "needs_ocr": f.get("status") == "needs_ocr" or bool(f.get("needs_ocr")),
                    "sha256_prefix": (f.get("sha256") or "")[:16],
                }
                for f in scan_items
            ],
            "fr6_2_default_gate_ocr_rows": ocr_rows_before_confirm,
            "fr6_2_default_gate_pending_files": pending_ocr_before_confirm,
            "fr6_2_cli_default_gate_ocr_rows": cli_default_ocr_rows,
            "same_case_promotion_elapsed_sec": t_ocr_elapsed,
            "source_files": sf_real_rows,
            "ocr_pages_count": len(ocr_pages_rows),
            "ocr_pages": ocr_pages_rows,
            "evidence_media": media_rows,
            "evidence_documents": doc_rows,
            "scanned_caf_records_loaded": scanned_caf_loaded,
            "tamil_ocr_fts_hits": len(tamil_ocr_fts_hits),
            "tamil_ocr_gin_direct_hits": tamil_ocr_gin_direct_hits,
            "case1_real_bank_fr15_6": {
                "leak_check_passed": case1_anon_res.get("leak_check_passed"),
                "redaction_counts": case1_anon_res.get("redaction_counts"),
                "residual_leaks": case1_anon_leaks,
                "double_tokens": case1_double_tokens,
                "overredacted_mobile_label": case1_overredacted_mobile_label,
            },
            "kvbfedral_quality_metrics": {
                "total_rows": len(kvb_bank_rows),
                "pages_covered": kvb_pages_seen,
                "federal_bank_pages_covered": kvb_fed_pages,
                "distinct_account_nos_numeric": all(re.fullmatch(r"\d{8,20}", a) for a in kvb_distinct_accts if a),
                "distinct_account_nos_masked": [("*" * max(0, len(a) - 4) + a[-4:]) if a else None for a in kvb_distinct_accts],
                "distinct_ifscs": kvb_distinct_ifscs,
                "utr_populated_count": kvb_utr_populated,
                "bad_year_dates_count": len(kvb_bad_years),
                "repaired_rows_count": kvb_repaired_rows,
                "date_anomaly_rows_count": kvb_date_anomaly_rows,
                "needs_review_pages": kvb_needs_review_pages,
            },
            "case_summary_ocr_block": real_summary.get("additional_evidence", {}).get("ocr_pages"),
            "case_summary_gaps_and_next_leads": real_summary.get("gaps_and_next_leads"),
        }

        # ------------------------------------------------------------------
        # CASE 2: Full 12-Table Classic Cybercrime Investigation Suite (0 OCR files -> proves B1 isolation!)
        # ------------------------------------------------------------------
        cc_dir = tmp / "classic_cyber"
        cc_dir.mkdir()
        _build_classic_cybercrime_folder(cc_dir)

        with cyber_db.connect_pg() as con:
            case_cc = cyber_db.create_case(
                con, io["username"], "Cr.No. 512/2026", str(cc_dir),
                station="Coimbatore Cyber Crime PS", district="Coimbatore City",
                description="Digital arrest fraud by Complainant: Sundaram Murugan against Ramesh Kumar and Suresh Babu",
                output_folder=str(tmp / "out_cc"),
            )
            cid_cc = int(case_cc["case_id"])

        ing_cc_1 = parse_records.ingest_records(cc_dir, case_id=cid_cc, username="classic_io", allow_ocr=False)
        # Re-ingest identical folder to prove 0 duplicates
        ing_cc_2 = parse_records.ingest_records(cc_dir, case_id=cid_cc, username="classic_io", allow_ocr=False)

        all_tables = [
            "source_files", "cdr_records", "ipdr_records", "caf_records",
            "bank_transactions", "cell_towers", "ncrp_trail", "chat_messages",
            "email_records", "evidence_media", "evidence_documents", "ocr_pages",
            "rejected_rows",
        ]
        table_counts: Dict[str, int] = {}
        bank_rows_dump: List[Dict[str, Any]] = []
        rejected_dump: List[Dict[str, Any]] = []
        audit_guards = {"update_blocked": False, "delete_blocked": False, "truncate_blocked": False}

        with cyber_db.connect_pg() as con:
            with con.cursor() as cur:
                for tbl in all_tables:
                    cur.execute(f"SELECT COUNT(*) AS n FROM public.{tbl} WHERE case_id = %s", (cid_cc,))
                    table_counts[tbl] = int(cur.fetchone()["n"])

                cur.execute(
                    "SELECT source_file, source_row_or_page, txn_datetime, account_no, bank_ifsc, "
                    "debit, credit, balance, utr_ref, counterparty_account "
                    "FROM public.bank_transactions WHERE case_id = %s ORDER BY source_file, source_row_or_page",
                    (cid_cc,),
                )
                bank_rows_dump = [dict(r) for r in cur.fetchall()]

                cur.execute(
                    "SELECT source_file, sheet_name, source_row, reason, raw_preview "
                    "FROM public.rejected_rows WHERE case_id = %s ORDER BY id",
                    (cid_cc,),
                )
                rejected_dump = [dict(r) for r in cur.fetchall()]

                # Verify FR-13.2 audit_log append-only enforcement on ALL THREE via exact PostgreSQL SQLSTATE (42501 / P0001)
                for op_key, sql in [
                    ("update_blocked", "UPDATE public.audit_log SET action = 'TAMPERED' WHERE audit_id = -1"),
                    ("delete_blocked", "DELETE FROM public.audit_log WHERE audit_id = -1"),
                    ("truncate_blocked", "TRUNCATE public.audit_log"),
                ]:
                    try:
                        cur.execute(sql)
                        audit_guards[op_key] = False
                        con.rollback()
                    except Exception as exc:
                        con.rollback()
                        sqlstate = getattr(exc, "sqlstate", None)
                        audit_guards[op_key] = sqlstate in ("42501", "P0001")

        # Run full analysis, entity 360 (exact keyword query=!), GIN English & Tamil search, and FR-15.6 zero-leak export
        cc_summary = analyze_case.build_case_summary(case_id=cid_cc)
        cc_entity = analyze_case.build_entity_profile(query="9840998877", case_id=cid_cc)

        con_search = analyze_case._open_db(None, case_id=cid_cc)
        fts_en = analyze_case._search_evidence_documents(con_search, "TN 38 AB 4321", limit=5)
        fts_ta = analyze_case._search_evidence_documents(con_search, "டிஜிட்டல்", limit=5)
        con_search.close()

        # FR-15.6 export test with chat message
        with cyber_db.connect_pg() as con:
            cyber_db.save_chat_message(
                con, cid_cc, "classic_io", "assistant",
                "Inspector Karthik Raj verified fir_512_tamil_english.txt for Cr.No. 512/2026: "
                "Sundaram Murugan (புகார்தாரர்: சுந்தரம் முருகன்) sent Rs. 4,85,000 to Ramesh Kumar (98409 98877).",
            )
            anon_path = tmp / "case512_anon.json"
            anon_res = cyber_db.anonymize_case_export(con, "classic_admin", cid_cc, anon_path, fmt="json", include_chat=True)
            anon_txt = anon_path.read_text(encoding="utf-8")

        needles = [
            "Ramesh", "Suresh", "Sundaram", "Natarajan", "Karthik", "Coimbatore",
            "Ravi Shankar", "RAVI SHANKAR", "KAVITHA", "சுந்தரம்", "முருகன்", "வடபழனி", "சென்னை",
            "9840998877", "98409 98877", "98409-98877", "9003112244",
            "50100998877665", "631614209812", "HDFC0001234", "SBIN0004321",
            "4567 8912 3456", "ABCDE1234F", "Z9876543", "14/05/1991",
            "ravi@ptyes", "cbi-cyber-desk@spoof-alert.example", "185.220.101.45",
            "TN 38 AB 4321", "0x742d35Cc6634C0532925a3b844Bc454e4438f44e",
            "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
            "512/2026", "classic_io",
        ]
        anon_leaks = [n for n in needles if n.lower() in anon_txt.lower()]
        double_tokens = re.findall(r"\b[A-Z]+_\d{3}_\d{3}\b", anon_txt)

        # Deterministic Bank Running-Balance Arithmetic Proof on HDFC CSV + ICICI XLSX + SBI PDF
        def _check_running_balance(rows: List[Dict[str, Any]], file_key: str) -> Dict[str, Any]:
            sub = [r for r in rows if r["source_file"] == file_key]
            mismatches = []
            prev_bal = None
            for r in sub:
                deb = Decimal(str(r["debit"] or 0))
                crd = Decimal(str(r["credit"] or 0))
                bal = Decimal(str(r["balance"])) if r["balance"] is not None else None
                if prev_bal is not None and bal is not None:
                    expected = prev_bal - deb + crd
                    if abs(expected - bal) > Decimal("0.01"):
                        mismatches.append({"row": r["source_row_or_page"], "expected": str(expected), "actual": str(bal)})
                prev_bal = bal
            return {"file": file_key, "rows": len(sub), "mismatches": mismatches, "passed": len(sub) >= 2 and not mismatches}

        arith_checks = [
            _check_running_balance(bank_rows_dump, "hdfc_bank_512.csv"),
            _check_running_balance(bank_rows_dump, "icici_bank_512.xlsx"),
            _check_running_balance(bank_rows_dump, "sbi_digital_statement_512.pdf"),
        ]

        sbi_rows = [r for r in bank_rows_dump if r["source_file"] == "sbi_digital_statement_512.pdf"]
        sbi_has_real_acct = all(r["account_no"] == "30998877665544" for r in sbi_rows) and len(sbi_rows) == 3
        sbi_has_ifsc = all(r["bank_ifsc"] == "SBIN0004321" for r in sbi_rows)
        sbi_has_utr = all(bool(r["utr_ref"]) for r in sbi_rows)
        sbi_preserves_timestamps = all(
            bool(re.search(r"[T ]\d{2}:\d{2}:\d{2}", str(r["txn_datetime"] or ""))) for r in sbi_rows
        )

        # Case 2 (0 OCR files) B1 cross-case isolation assertions (exact key: gaps_and_next_leads!)
        cc_ocr_block = cc_summary.get("additional_evidence", {}).get("ocr_pages", {})
        cc_gaps = cc_summary.get("gaps_and_next_leads") or []
        cc_has_false_ocr_alert = any("ocr" in str(g).lower() for g in cc_gaps)

        cdr_a = cc_summary.get("cdr_analysis") or {}
        ipdr_a = cc_summary.get("ipdr_analysis") or {}
        bank_a = cc_summary.get("bank_analysis") or {}
        corr_list = cc_summary.get("cdr_bank_time_correlations") or []

        cdr_night_cnt = int((cdr_a.get("night_activity") or {}).get("count") or 0) if isinstance(cdr_a.get("night_activity"), dict) else int(cdr_a.get("night_activity") or 0)
        cdr_fwd_cnt = int((cdr_a.get("call_forwarding_events") or {}).get("count") or 0) if isinstance(cdr_a.get("call_forwarding_events"), dict) else len(cdr_a.get("call_forwarding_events") or [])
        rapid_sweeps_cnt = int((bank_a.get("rapid_credit_debit_sweeps") or {}).get("count") or 0) if isinstance(bank_a.get("rapid_credit_debit_sweeps"), dict) else len(bank_a.get("rapid_credit_debit_sweeps") or [])
        pass_through_cnt = int((bank_a.get("pass_through_hops") or {}).get("count") or 0) if isinstance(bank_a.get("pass_through_hops"), dict) else len(bank_a.get("pass_through_hops") or [])

        # ------------------------------------------------------------------
        # CASE 3: Mixed Digital+Scanned Bank PDF (FR-6.2 Gate + False-Reconciliation Guard!)
        # ------------------------------------------------------------------
        mixed_dir = tmp / "mixed_pdf_test"
        mixed_dir.mkdir()
        mixed_pdf_path = mixed_dir / "mixed_sbi_federal_statement.pdf"
        _build_mixed_sbi_federal_pdf(cc_dir / "sbi_digital_statement_512.pdf", real_dir / "kvbfedral.pdf", mixed_pdf_path)

        scan_mixed = parse_records.scan_path(mixed_dir)
        scan_mixed_items = scan_mixed.get("inventory") or scan_mixed.get("files") or []
        mixed_scan_needs_ocr = any(f["file_name"] == mixed_pdf_path.name and f.get("status") == "needs_ocr" for f in scan_mixed_items)

        with cyber_db.connect_pg() as con:
            case_mixed = cyber_db.create_case(
                con, io["username"], "Cr.No. MIXED-PDF/2026", str(mixed_dir),
                station="Coimbatore Cyber Crime PS", district="Coimbatore City",
                description="Mixed digital SBI + scanned Federal Bank PDF consent gate & false-reconciliation guard test",
                output_folder=str(tmp / "out_mixed"),
            )
            cid_mixed = int(case_mixed["case_id"])

        # Step 3A: Default ingest WITHOUT allow_ocr MUST do 0 OCR and mark pending_ocr
        parse_records.ingest_records(mixed_dir, case_id=cid_mixed, username="classic_io")
        with cyber_db.connect_pg() as con:
            with con.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS n FROM public.ocr_pages WHERE case_id = %s", (cid_mixed,))
                mixed_ocr_before = int(cur.fetchone()["n"])
                cur.execute("SELECT COUNT(*) AS n FROM public.bank_transactions WHERE case_id = %s", (cid_mixed,))
                mixed_bank_before = int(cur.fetchone()["n"])
                cur.execute("SELECT status FROM public.source_files WHERE case_id = %s", (cid_mixed,))
                mixed_status_before = (cur.fetchone() or {}).get("status")

        # Step 3B: Confirm OCR (allow_ocr=True) -> MUST NOT merge Federal Bank rows into SBI account 30998877665544,
        # MUST keep ALL 31 rows (3 SBI + 28 Federal p12 including row 0 S30373803), and write ONLY page 2 to ocr_pages!
        parse_records.ingest_records(mixed_dir, case_id=cid_mixed, username="classic_io", allow_ocr=True)
        with cyber_db.connect_pg() as con:
            with con.cursor() as cur:
                cur.execute(
                    "SELECT sheet_name, source_row_or_page, account_no, bank_ifsc, amount, credit, balance, utr_ref, narration, repaired "
                    "FROM public.bank_transactions WHERE case_id = %s ORDER BY id",
                    (cid_mixed,),
                )
                mixed_bank_after = [dict(r) for r in cur.fetchall()]
                cur.execute("SELECT page_number, confidence_score FROM public.ocr_pages WHERE case_id = %s ORDER BY page_number", (cid_mixed,))
                mixed_ocr_after_rows = [dict(r) for r in cur.fetchall()]
                cur.execute("SELECT warnings_json, rows_rejected FROM public.source_files WHERE case_id = %s", (cid_mixed,))
                mixed_sf_after = dict(cur.fetchone() or {})
            mixed_anon_path = tmp / "case_mixed_anon.json"
            cyber_db.anonymize_case_export(con, "classic_admin", cid_mixed, mixed_anon_path, fmt="json", include_chat=False)
            mixed_anon_txt = mixed_anon_path.read_text(encoding="utf-8")

        # Dynamically check that unallowlisted counterparty tokens from mixed PDF page 2 do NOT survive export
        _mixed_dyn_needles = sorted({
            tok for r in mixed_bank_after if int(r["source_row_or_page"] or 0) == 2
            for tok in re.findall(r"\b[A-Z]{6,}\b", str(r.get("narration") or ""))
            if tok.lower() not in cyber_db._BANK_NARR_ALLOWLIST
        })[:15]
        mixed_anon_leaks = [n for n in _mixed_dyn_needles if n.lower() in mixed_anon_txt.lower()]

        # Stamped/watermarked scanned PDF probes: BOTH short stamp (80 chars) AND long certificate stamp (420+ chars)
        stamped_pdf_path = tmp / "stamped_scan_probe.pdf"
        _build_stamped_scanned_pdf(stamped_pdf_path, long_stamp=False)
        stamped_file_type, _, _ = parse_records.inspect_pdf(stamped_pdf_path)
        long_stamped_pdf_path = tmp / "long_stamped_scan_probe.pdf"
        _build_stamped_scanned_pdf(long_stamped_pdf_path, long_stamp=True)
        long_stamped_file_type, _, _ = parse_records.inspect_pdf(long_stamped_pdf_path)
        stamped_pdf_detected_as_scan = stamped_file_type == "SCANNED_PDF" and long_stamped_file_type == "SCANNED_PDF"

        # Newest-first equal-amount & single-column same-sign ledger regression suite
        ledger_edge_suite = _run_ledger_edge_regression_tests()

        sbi_rows_in_mixed = [r for r in mixed_bank_after if r["account_no"] == "30998877665544"]
        fed_rows_in_mixed = [r for r in mixed_bank_after if int(r["source_row_or_page"] or 0) == 2]
        fed_first_row_preserved = any(
            "S30373803" in f"{r.get('utr_ref') or ''} {r.get('narration') or ''}"
            and Decimal(str(r.get("credit") or 0)) == Decimal("10000.00")
            for r in fed_rows_in_mixed
        )
        sbi_false_bridge_blocked = (
            len(sbi_rows_in_mixed) == 3
            and len(fed_rows_in_mixed) == 28
            and len(mixed_bank_after) == 31
            and fed_first_row_preserved
            and len(mixed_ocr_after_rows) == 1
            and int(mixed_ocr_after_rows[0]["page_number"]) == 2
            and all(int(r["source_row_or_page"] or 0) == 1 for r in sbi_rows_in_mixed)
            and all(int(r["repaired"] or 0) == 0 for r in sbi_rows_in_mixed)
        )

        report["mixed_pdf_guard"] = {
            "scan_marked_needs_ocr": mixed_scan_needs_ocr,
            "default_gate_ocr_rows": mixed_ocr_before,
            "default_gate_bank_rows": mixed_bank_before,
            "default_gate_status": mixed_status_before,
            "after_confirm_total_bank_rows": len(mixed_bank_after),
            "after_confirm_sbi_account_rows": len(sbi_rows_in_mixed),
            "after_confirm_federal_p12_rows": len(fed_rows_in_mixed),
            "after_confirm_federal_first_row_S30373803_preserved": fed_first_row_preserved,
            "after_confirm_ocr_pages_written": mixed_ocr_after_rows,
            "after_confirm_rows_rejected": int(mixed_sf_after.get("rows_rejected") or 0),
            "mixed_export_residual_leaks": mixed_anon_leaks,
            "stamped_pdf_detected_as_scan": stamped_pdf_detected_as_scan,
            "ledger_edge_regression_suite": ledger_edge_suite,
            "sbi_false_bridge_blocked": sbi_false_bridge_blocked,
        }

        report["classic_cybercrime_suite"] = {
            "run1_totals": ing_cc_1["totals"],
            "run2_duplicate_guard_totals": ing_cc_2["totals"],
            "table_counts": table_counts,
            "bank_rows": bank_rows_dump,
            "bank_arithmetic_reconciliation": arith_checks,
            "sbi_pdf_field_quality": {
                "account_no_exact": sbi_has_real_acct,
                "ifsc_exact": sbi_has_ifsc,
                "utr_extracted": sbi_has_utr,
                "timestamps_preserved": sbi_preserves_timestamps,
            },
            "rejected_rows": rejected_dump,
            "case2_ocr_isolation_block": cc_ocr_block,
            "case2_false_ocr_alert": cc_has_false_ocr_alert,
            "cdr_night_calls": cdr_night_cnt,
            "cdr_shared_imei_count": len(cdr_a.get("shared_imei_multi_sim") or []),
            "cdr_call_forwarding_count": cdr_fwd_cnt,
            "ipdr_shared_ip_count": len(ipdr_a.get("shared_ip_indicators") or []),
            "bank_rapid_sweeps_count": rapid_sweeps_cnt,
            "bank_pass_through_hops_count": pass_through_cnt,
            "cdr_bank_correlations_count": len(corr_list),
            "entity_360_found": cc_entity.get("found_any_record"),
            "entity_360_cdr_events": cc_entity.get("cdr_total_events"),
            "fts_english_hits": len(fts_en),
            "fts_tamil_hits": len(fts_ta),
            "audit_log_guards": audit_guards,
            "fr15_6_redaction_counts": anon_res.get("redaction_counts"),
            "fr15_6_leak_check_passed": anon_res.get("leak_check_passed"),
            "fr15_6_free_text_human_review_required": anon_res.get("free_text_human_review_required"),
            "fr15_6_residual_leaks": anon_leaks,
            "fr15_6_double_tokens": double_tokens,
        }

        # Aggregate strict production pass/fail assertions (covering ALL B1–B6 + Tamil OCR + Mixed PDF + Case 1 Export!)
        kvb_ocr_pages = [r for r in ocr_pages_rows if r["source_file"] == "kvbfedral.pdf"]
        img_ocr_pages = [r for r in ocr_pages_rows if r["source_file"].endswith((".jpg", ".png"))]
        caf_ocr_pages = [r for r in ocr_pages_rows if r["source_file"] == "scanned_caf_512.pdf"]
        ta_ocr_row = next((r for r in ocr_pages_rows if r["source_file"] == "tamil_fir_scan_512.png"), None)
        kvb_sf_row = next((r for r in sf_real_rows if r["file_name"] == "kvbfedral.pdf"), {})
        kvb_warns_txt = str(kvb_sf_row.get("warnings_json") or "")

        checks = {
            "scan_detects_all_ocr_files_as_needs_ocr": all(
                any(f["file_name"] == fn and f.get("status") == "needs_ocr" for f in scan_items)
                for fn in ("kvbfedral.pdf", "1000281294.jpg", "1000288011.jpg", "tamil_fir_scan_512.png", "scanned_caf_512.pdf")
            ),
            "b3_fr6_2_default_fail_closed_api": ocr_rows_before_confirm == 0 and pending_ocr_before_confirm == 5,
            "b3_fr6_2_default_fail_closed_cli": cli_default_ocr_rows == 0,
            "b3_mixed_pdf_fr6_2_gate_and_false_bridge_guard": (
                mixed_scan_needs_ocr
                and mixed_ocr_before == 0
                and mixed_bank_before == 0
                and mixed_status_before == "pending_ocr"
                and sbi_false_bridge_blocked
                and len(mixed_anon_leaks) == 0
                and stamped_pdf_detected_as_scan
                and all(ledger_edge_suite.values())
            ),
            "b4_same_case_promotion_zero_duplicate_files_or_media": (
                len(sf_real_rows) == 6
                and all(r["status"] == "ingested" for r in sf_real_rows)
                and len(media_rows) == 3
                and all(int(r["ocr_chars"] or 0) > 20 for r in media_rows)
            ),
            "b4_scanned_caf_pdf_writes_ocr_pages_and_caf_row": len(caf_ocr_pages) == 1 and scanned_caf_loaded == 1,
            "b5_kvbfedral_all_12_pages_full_text_in_ocr_pages": (
                len(kvb_ocr_pages) == 12 and all(int(r["chars"] or 0) >= 800 for r in kvb_ocr_pages)
            ),
            "b5_kvbfedral_multipage_bank_citations_exact": (
                all(p in kvb_fed_pages for p in (4, 5, 6, 7, 8, 9, 10, 11, 12))
            ),
            "kvbfedral_325_rows_reconciled_endpoint_diff_0_00": (
                len(kvb_bank_rows) == 325
                and kvb_warns_txt.count("endpoint_diff=0.00") == 2
            ),
            "b6_kvbfedral_numeric_account_ifsc_utr_valid_dates_and_warnings": (
                bool(kvb_distinct_accts)
                and all(re.fullmatch(r"\d{8,20}", a) for a in kvb_distinct_accts)
                and kvb_distinct_ifscs == ["FDRL0002101"]
                and kvb_utr_populated >= 100
                and len(kvb_bad_years) == 0
                and "math_locked_ocr_repairs=" in kvb_warns_txt
                and "printed_summary_ocr_conflict(p12)" in kvb_warns_txt
                and "date_anomalies=" in kvb_warns_txt
                and kvb_date_anomaly_rows >= 4
                and kvb_date_precision_ok
                and 12 in kvb_needs_review_pages
                and 5 in kvb_needs_review_pages
            ),
            "b6_sbi_digital_pdf_acct_ifsc_utr_timestamps": (
                sbi_has_real_acct and sbi_has_ifsc and sbi_has_utr and sbi_preserves_timestamps
            ),
            "real_tamil_ocr_extraction_and_direct_gin_fts": (
                ta_ocr_row is not None
                and "tam" in str(ta_ocr_row.get("languages") or "")
                and bool(re.search(r"[\u0B80-\u0BFF]", str(ta_ocr_row.get("preview") or "")))
                and len(tamil_ocr_fts_hits) >= 1
                and tamil_ocr_gin_direct_hits >= 1
            ),
            "real_images_saved_in_ocr_pages_and_documents": (
                len(img_ocr_pages) == 3
                and all(r["extract_label"] == "processed extract (OCR)" for r in img_ocr_pages)
                and sum(1 for r in doc_rows if r["doc_type"] == "SCANNED_IMAGE_OCR") == 3
            ),
            "real_digital_pdf_parsed_without_ocr": any(
                r["source_file"] == "1040-SEM-03.pdf" and r["doc_type"] == "PDF" for r in doc_rows
            ),
            "b1_cross_case_ocr_isolation_zero_leak": (
                int(cc_ocr_block.get("total_pages") or 0) == 0 and not cc_has_false_ocr_alert
            ),
            "all_11_evidence_tables_populated": all(table_counts[t] > 0 for t in [
                "source_files", "cdr_records", "ipdr_records", "caf_records", "bank_transactions",
                "cell_towers", "ncrp_trail", "chat_messages", "email_records", "evidence_documents", "rejected_rows",
            ]),
            "duplicate_ingest_guard_zero_dups": (
                ing_cc_2["totals"]["files_processed"] == 0
                and ing_cc_2["totals"].get("files_skipped_duplicate", 0) == 13
            ),
            "bank_arithmetic_all_3_formats_exact": all(c["passed"] for c in arith_checks),
            "analytics_and_entity_360_verified_non_null": (
                bool(cc_entity.get("found_any_record"))
                and int(cc_entity.get("cdr_total_events") or 0) >= 4
                and cdr_night_cnt >= 2
                and cdr_fwd_cnt >= 1
                and len(ipdr_a.get("shared_ip_indicators") or []) >= 1
                and len(corr_list) >= 1
                and rapid_sweeps_cnt >= 1
                and pass_through_cnt >= 1
            ),
            "fts_english_and_tamil_working": len(fts_en) >= 1 and len(fts_ta) >= 1,
            "audit_log_append_only_update_delete_truncate": all(audit_guards.values()),
            "b2_fr15_6_case2_zero_pii_leaks_and_no_double_tokens": (
                len(anon_leaks) == 0
                and len(double_tokens) == 0
                and bool(anon_res.get("leak_check_passed"))
                and bool(anon_res.get("free_text_human_review_required"))
            ),
            "b2_fr15_6_case1_real_bank_zero_leaks_zero_abort": (
                len(case1_anon_leaks) == 0
                and len(case1_double_tokens) == 0
                and not case1_overredacted_mobile_label
                and len(_probe_json_leaks) == 0
                and _probe_verify_clean
                and _probe_verify_catches_raw
                and case1_meta_flags_ok
                and bool(case1_anon_res.get("known_identifier_check_passed"))
                and bool(case1_anon_res.get("raw_document_text_omitted"))
                and bool(case1_anon_res.get("bank_narration_allowlist_redacted"))
            ),
        }
        report["checks"] = checks
        report["overall_passed"] = all(checks.values())
        report["total_elapsed_sec"] = round(time.perf_counter() - t_start, 3)
        return report
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    res = run_benchmark()
    out_path = Path(__file__).resolve().parent / "classic_ocr_parsing_results.json"
    out_path.write_text(json.dumps(res, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "overall_passed": res["overall_passed"],
        "passed_count": f"{sum(1 for v in res['checks'].values() if v)}/{len(res['checks'])}",
        "total_elapsed_sec": res["total_elapsed_sec"],
        "checks": res["checks"],
        "ocr_pages_count": res["real_documents"]["ocr_pages_count"],
        "kvbfedral_quality_metrics": res["real_documents"]["kvbfedral_quality_metrics"],
        "sbi_pdf_field_quality": res["classic_cybercrime_suite"]["sbi_pdf_field_quality"],
        "fr15_6_residual_leaks": res["classic_cybercrime_suite"]["fr15_6_residual_leaks"],
        "fr15_6_double_tokens": res["classic_cybercrime_suite"]["fr15_6_double_tokens"],
        "saved_to": str(out_path),
    }, indent=2, default=str, ensure_ascii=False))
