#!/usr/bin/env python3
"""
Suite A: FR-4.3 Officer Report Template & Multi-Format Export Proof
Generates and validates 4 submission-ready TN Police Cyber Crime Wing artifacts:
  1. Bilingual Tamil/English Investigation Report PDF (via cyber-harness render_tamil_pdf.py)
  2. Bilingual Tamil/English Investigation Report DOCX (via python-docx + LibreOffice visual render)
  3. Multi-sheet Investigation Workbook XLSX (via openpyxl + cyber-harness recalc.py formula check)
  4. Officer Bank Freeze / Sec 94 & 106 BNSS Nodal Officer Email Draft (.eml + .md)

All statutory citations are pulled LIVE from cyber-harness/skills/indian-legal-core/data/legal.db.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pymupdf

HARNESS_ROOT = Path("/home/user/workspace/cyber-harness")
LEGAL_LOOKUP = HARNESS_ROOT / "skills/indian-legal-core/scripts/legal_lookup.py"
RENDER_TAMIL_PDF = HARNESS_ROOT / "skills/pdf/scripts/render_tamil_pdf.py"
XLSX_RECALC = HARNESS_ROOT / "skills/xlsx/scripts/recalc.py"

PROOF_DIR = HARNESS_ROOT / "benchmarks/non_ocr_proofs"
ARTIFACT_DIR = PROOF_DIR / "suite_a_artifacts"
SANDBOX_DIR = Path("/tmp/cyberarc_non_ocr_sandbox/suite_a")
RENDER_DIR = SANDBOX_DIR / "renders"

ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
RENDER_DIR.mkdir(parents=True, exist_ok=True)

CASE_META = {
    "crime_no": "Cr.No. 142/2026",
    "ncrp_ack": "33102260048192",
    "police_station_en": "Cyber Crime Police Station, Chennai City",
    "police_station_ta": "சைபர் குற்றக் காவல் நிலையம், சென்னை மாநகரம்",
    "header_ta": "தமிழ்நாடு காவல்துறை — சைபர் குற்றப் பிரிவு",
    "header_en": "TAMIL NADU POLICE — CYBER CRIME WING",
    "date_registered": "2026-12-18",
    "report_date": "2026-12-26",
    "io_name": "Thiru R. Senthilkumar, Inspector of Police",
    "io_email": "sho.ccps.chennai@tnpolice.gov.in",
    "complainant": "Thiru K. Aravindhan (Age 44, Adyar, Chennai)",
    "offence_summary": "Online Stock Trading App & Mule-Account UPI/RTGS Investment Fraud",
    "total_fraud_inr": 1850000.00,
    "frozen_inr": 1120000.00,
    "siphoned_inr": 730000.00,
}

SUSPECT_TRAIL = [
    {
        "layer": "Layer 1 (Direct Receipt)",
        "suspect_alias": "M/s Apex Quant Traders (Shell Proprietorship)",
        "account_no": "50200091847210",
        "ifsc": "HDFC0001842",
        "bank": "HDFC Bank, Bengaluru",
        "utr": "HDFCR520261215884102",
        "tx_date": "2026-12-15 11:14",
        "amount_in": 1000000.00,
        "amount_frozen": 420000.00,
        "amount_out": 580000.00,
        "linked_mobile": "9840912345",
        "status": "Debit Freeze Applied (Sec 106 BNSS)",
    },
    {
        "layer": "Layer 1 (Direct Receipt)",
        "suspect_alias": "V. Karthikeyan (Mule Account)",
        "account_no": "391044821903",
        "ifsc": "SBIN0011720",
        "bank": "State Bank of India, Coimbatore",
        "utr": "SBINR520261216991244",
        "tx_date": "2026-12-16 14:42",
        "amount_in": 850000.00,
        "amount_frozen": 700000.00,
        "amount_out": 150000.00,
        "linked_mobile": "9789445512",
        "status": "Lien Marked & Frozen (Sec 106 BNSS)",
    },
    {
        "layer": "Layer 2 (Pass-Through)",
        "suspect_alias": "S. Mohammed Irfan (Crypto P2P Off-Ramp)",
        "account_no": "921010045829112",
        "ifsc": "UTIB0000419",
        "bank": "Axis Bank, Madurai",
        "utr": "UTIBH26350481920",
        "tx_date": "2026-12-15 11:29",
        "amount_in": 580000.00,
        "amount_frozen": 0.00,
        "amount_out": 580000.00,
        "linked_mobile": "9003218874",
        "status": "Cash/P2P Withdrawn — Sec 94 BNSS KYC Issued",
    },
    {
        "layer": "Layer 2 (ATM Cash-Out)",
        "suspect_alias": "Unidentified ATM Handler (CCTV Requested)",
        "account_no": "00481050082194",
        "ifsc": "ICIC0000048",
        "bank": "ICICI Bank, Salem",
        "utr": "ICICH26351290411",
        "tx_date": "2026-12-16 15:08",
        "amount_in": 150000.00,
        "amount_frozen": 0.00,
        "amount_out": 150000.00,
        "linked_mobile": "9443109821",
        "status": "ATM Withdrawal at Salem — CCTV & CDR Awaited",
    },
]

BANK_LEDGER_ROWS = [
    ("2026-12-15", "RTGS Outward — Victim to HDFC 50200091847210", "HDFCR520261215884102", 1000000.00, 0.00, "Layer 1 Inflow"),
    ("2026-12-15", "IMPS Outward — HDFC to Axis 921010045829112 (Siphoned)", "UTIBH26350481920", 0.00, 580000.00, "Layer 2 Siphoned"),
    ("2026-12-16", "RTGS Outward — Victim to SBI 391044821903", "SBINR520261216991244", 850000.00, 0.00, "Layer 1 Inflow"),
    ("2026-12-16", "IMPS Outward — SBI to ICICI 00481050082194 (ATM Cash-Out)", "ICICH26351290411", 0.00, 150000.00, "Layer 2 Siphoned"),
    ("2026-12-18", "Sec 106 BNSS Debit Freeze — HDFC 50200091847210", "NCRP-FRZ-884102", 0.00, 420000.00, "Frozen Recovery"),
    ("2026-12-18", "Sec 106 BNSS Debit Freeze — SBI 391044821903", "NCRP-FRZ-991244", 0.00, 700000.00, "Frozen Recovery"),
]

NEXT_STEPS = [
    "Serve Section 94 BNSS requisition to Axis Bank and ICICI Bank Nodal Officers for KYC, account opening forms, device fingerprints, and login IP logs.",
    "Obtain ATM CCTV footage (Salem Junction ATM ID S1IC00482, window 2026-12-16 15:00-15:45 IST) under Section 94 BNSS.",
    "Collect CAF, CDR, and Tower Dump records for suspect numbers 9840912345, 9789445512, 9003218874, and 9443109821.",
    "File Magistrate intimation under Section 106(3) BNSS regarding the Rs. 11,20,000.00 frozen across HDFC and SBI accounts.",
    "Coordinate with I4C / NCRP portal for interstate mule-network linkage across Karnataka and Tamil Nadu.",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_live_citations() -> tuple[list[dict], float]:
    t0 = time.perf_counter()
    targets = [
        ("BNS", "318"),
        ("BNS", "319"),
        ("IT_ACT", "66C"),
        ("IT_ACT", "66D"),
        ("BNSS", "94"),
        ("BNSS", "106"),
    ]
    citations = []
    for act, sec in targets:
        proc = subprocess.run(
            [sys.executable, str(LEGAL_LOOKUP), "section", act, sec],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        # Clean concise statutory excerpt (first sentence / subsection)
        raw_text = re.sub(r"\s+", " ", data.get("text", "")).strip()
        excerpt = raw_text[:280].rsplit(" ", 1)[0] + "..." if len(raw_text) > 280 else raw_text
        citations.append({
            "act_code": data["act_code"],
            "section_number": data["section_number"],
            "section_title": data["section_title"],
            "chapter_title": data.get("chapter_title", ""),
            "excerpt": excerpt,
        })
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return citations, elapsed_ms


def build_report_html(citations: list[dict]) -> str:
    cit_rows = "\n".join(
        f"<tr><td><b>{c['act_code']} Sec. {c['section_number']}</b></td>"
        f"<td>{c['section_title']}</td>"
        f"<td style='font-size:8.5pt'>{c['excerpt']}</td></tr>"
        for c in citations
    )
    trail_rows = "\n".join(
        f"<tr><td>{r['layer']}</td><td>{r['suspect_alias']}<br><small>Mob: {r['linked_mobile']}</small></td>"
        f"<td>{r['bank']}<br><small>A/c: {r['account_no']} ({r['ifsc']})</small></td>"
        f"<td>{r['tx_date']}<br><small>{r['utr']}</small></td>"
        f"<td style='text-align:right'>Rs. {r['amount_in']:,.2f}</td>"
        f"<td style='text-align:right'>Rs. {r['amount_frozen']:,.2f}</td>"
        f"<td>{r['status']}</td></tr>"
        for r in SUSPECT_TRAIL
    )
    steps_li = "\n".join(f"<li>{s}</li>" for s in NEXT_STEPS)

    variance = CASE_META["total_fraud_inr"] - (CASE_META["frozen_inr"] + CASE_META["siphoned_inr"])
    assert abs(variance) < 1e-9, f"Non-zero variance: {variance}"

    return f"""<!DOCTYPE html>
<html lang="ta">
<head>
<meta charset="utf-8">
<title>{CASE_META['crime_no']} — Investigation Report</title>
<style>
@page {{ size: A4; margin: 12mm 12mm 12mm 12mm; }}
body {{
  font-family: "Noto Sans Tamil", "Noto Sans", "FreeSans", sans-serif;
  font-size: 9pt;
  line-height: 1.4;
  color: #1e293b;
}}
h2 {{
  font-size: 10.5pt;
  color: #0f2942;
  border-bottom: 1.2pt solid #0f2942;
  padding-bottom: 2pt;
  margin-top: 10pt;
  margin-bottom: 5pt;
  page-break-after: avoid;
}}
table.data {{
  width: 100%;
  border-collapse: collapse;
  margin: 4pt 0 8pt 0;
  font-size: 8pt;
}}
table.data th {{
  background-color: #e2e8f0;
  color: #0f2942;
  font-weight: bold;
  text-align: left;
  padding: 4pt 5pt;
  border: 0.6pt solid #94a3b8;
}}
table.data td {{
  padding: 3.5pt 5pt;
  border: 0.6pt solid #cbd5e1;
  vertical-align: top;
}}
tr {{ page-break-inside: avoid; }}
ol {{ margin: 4pt 0 8pt 16pt; padding: 0; font-size: 8.5pt; }}
li {{ margin-bottom: 3pt; }}
</style>
</head>
<body>
<table width="100%" cellspacing="0" cellpadding="10" style="background-color:#0f2942; color:#ffffff; border-collapse:collapse; margin-bottom:8pt;">
  <tr>
    <td style="background-color:#0f2942; color:#ffffff; border:none;">
      <div style="font-size:11.5pt; font-weight:bold;">{CASE_META['header_ta']}</div>
      <div style="font-size:10.5pt; font-weight:bold; margin-top:2pt;">{CASE_META['header_en']}</div>
      <div style="font-size:8.5pt; color:#cbd5e1; margin-top:2pt;">{CASE_META['police_station_ta']} | {CASE_META['police_station_en']}</div>
    </td>
  </tr>
</table>

<h2>1. Case Metadata / வழக்கு விவரங்கள்</h2>
<table class="data" border="1" cellspacing="0" cellpadding="4">
  <tr>
    <td style="width:22%;background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Crime Number / குற்ற எண்</td><td style="width:28%;"><b>{CASE_META['crime_no']}</b></td>
    <td style="width:20%;background-color:#f1f5f9;font-weight:bold;color:#0f2942;">NCRP Ack. No.</td><td style="width:30%;">{CASE_META['ncrp_ack']}</td>
  </tr>
  <tr>
    <td style="background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Date Registered</td><td>{CASE_META['date_registered']}</td>
    <td style="background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Report Date</td><td>{CASE_META['report_date']}</td>
  </tr>
  <tr>
    <td style="background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Complainant / புகார்தாரர்</td><td>{CASE_META['complainant']}</td>
    <td style="background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Investigating Officer</td><td>{CASE_META['io_name']}</td>
  </tr>
  <tr>
    <td style="background-color:#f1f5f9;font-weight:bold;color:#0f2942;">Nature of Offence</td><td colspan="3">{CASE_META['offence_summary']}</td>
  </tr>
</table>

<h2>2. Applicable Statutory Provisions (Live from Offline legal.db)</h2>
<table class="data" border="1" cellspacing="0" cellpadding="4">
  <thead>
    <tr><th style="width:16%">Statute &amp; Section</th><th style="width:24%">Statutory Title</th><th>Verified Statutory Text (Excerpt)</th></tr>
  </thead>
  <tbody>
    {cit_rows}
  </tbody>
</table>

<h2>3. Suspect Money Trail &amp; Mule Account Matrix</h2>
<table class="data" border="1" cellspacing="0" cellpadding="4">
  <thead>
    <tr>
      <th style="width:12%">Layer</th>
      <th style="width:17%">Beneficiary / Suspect</th>
      <th style="width:21%">Bank &amp; Account</th>
      <th style="width:18%">Date &amp; UTR</th>
      <th style="width:10%;text-align:right">Inflow</th>
      <th style="width:10%;text-align:right">Frozen</th>
      <th style="width:12%">Action Status</th>
    </tr>
  </thead>
  <tbody>
    {trail_rows}
  </tbody>
</table>

<h2>4. Financial Reconciliation Summary (Exact Zero-Variance Check)</h2>
<table class="data" border="1" cellspacing="0" cellpadding="4">
  <thead>
    <tr><th>Reconciliation Line Item</th><th style="width:22%;text-align:right">Amount (INR)</th><th style="width:28%">Verification Basis</th></tr>
  </thead>
  <tbody>
    <tr><td>Total Victim Fraud Loss (Layer 1 Direct Outflows)</td><td style="text-align:right">Rs. {CASE_META['total_fraud_inr']:,.2f}</td><td>2 Verified RTGS UTRs</td></tr>
    <tr><td>Less: Amount Frozen / Lien Marked (Sec 106 BNSS)</td><td style="text-align:right">Rs. {CASE_META['frozen_inr']:,.2f}</td><td>HDFC Rs. 4,20,000 + SBI Rs. 7,00,000</td></tr>
    <tr><td>Less: Amount Siphoned to Layer 2 (P2P / ATM Cash-Out)</td><td style="text-align:right">Rs. {CASE_META['siphoned_inr']:,.2f}</td><td>Axis Rs. 5,80,000 + ICICI Rs. 1,50,000</td></tr>
    <tr>
      <td style="background-color:#ecfdf5;color:#065f46;font-weight:bold;">Unreconciled Balance / Variance (Loss - Frozen - Siphoned)</td>
      <td style="background-color:#ecfdf5;color:#065f46;font-weight:bold;text-align:right;">Rs. {variance:,.2f}</td>
      <td style="background-color:#ecfdf5;color:#065f46;font-weight:bold;">EXACT RECONCILIATION PASS</td>
    </tr>
  </tbody>
</table>

<h2>5. Next Investigative Steps / அடுத்தகட்ட விசாரணை நடவடிக்கைகள்</h2>
<ol>
  {steps_li}
</ol>

<table width="100%" cellspacing="0" cellpadding="4" style="margin-top:10pt; border-top:0.8pt solid #94a3b8; font-size:8pt; color:#475569;">
  <tr>
    <td>Generated offline by Cyber-Arc FR-4.3 Officer Export Engine</td>
    <td style="text-align:right;">Signature of IO: {CASE_META['io_name']}</td>
  </tr>
</table>
</body>
</html>
"""


def generate_pdf(citations: list[dict]) -> dict:
    t0 = time.perf_counter()
    html_path = SANDBOX_DIR / "report.html"
    pdf_path = ARTIFACT_DIR / "TN_Police_Case_Report_CrNo_142_2026.pdf"
    html_path.write_text(build_report_html(citations), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(RENDER_TAMIL_PDF), str(html_path), str(pdf_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    doc = pymupdf.open(str(pdf_path))
    page_count = len(doc)
    extracted_text = "\n".join(page.get_text("text", sort=True) for page in doc)
    rendered_pngs = []
    for idx, page in enumerate(doc, start=1):
        pix = page.get_pixmap(dpi=150)
        png_path = RENDER_DIR / f"pdf_page_{idx}.png"
        pix.save(str(png_path))
        rendered_pngs.append(str(png_path))
    doc.close()

    has_tamil = any("\u0b80" <= ch <= "\u0bff" for ch in extracted_text)
    has_zero_balance = bool(re.search(r"Rs\.\s*0\.00", extracted_text)) and "EXACT RECONCILIATION PASS" in extracted_text
    return {
        "status": "pass" if (page_count >= 1 and has_tamil and has_zero_balance) else "fail",
        "path": str(pdf_path),
        "size_bytes": pdf_path.stat().st_size,
        "sha256": sha256_file(pdf_path),
        "page_count": page_count,
        "has_tamil_unicode": has_tamil,
        "has_zero_variance_check": has_zero_balance,
        "rendered_pngs": rendered_pngs,
        "elapsed_ms": elapsed_ms,
        "renderer_stdout": proc.stdout.strip(),
    }


def _set_cell_shading(cell, fill_hex: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    tcPr.append(shd)


def _set_table_borders(table, color: str = "94A3B8") -> None:
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        f'</w:tblBorders>'
    )
    tblPr.append(borders)
    for row in table.rows:
        trPr = row._tr.get_or_add_trPr()
        trPr.append(OxmlElement("w:cantSplit"))


def generate_docx(citations: list[dict]) -> dict:
    t0 = time.perf_counter()
    docx_path = ARTIFACT_DIR / "TN_Police_Case_Report_CrNo_142_2026.docx"
    doc = docx.Document()

    for section in doc.sections:
        section.page_width = Inches(8.27)
        section.page_height = Inches(11.69)
        section.top_margin = Inches(0.45)
        section.bottom_margin = Inches(0.45)
        section.left_margin = Inches(0.5)
        section.right_margin = Inches(0.5)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Noto Sans Tamil"
    normal_style.font.size = Pt(9.5)

    # Header banner table
    banner = doc.add_table(rows=1, cols=1)
    banner.alignment = WD_TABLE_ALIGNMENT.CENTER
    c0 = banner.cell(0, 0)
    _set_cell_shading(c0, "0F2942")
    p = c0.paragraphs[0]
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    r1 = p.add_run(CASE_META["header_ta"] + "\n")
    r1.bold = True
    r1.font.name = "Noto Sans Tamil"
    r1.font.size = Pt(12)
    r1.font.color.rgb = RGBColor(255, 255, 255)
    r2 = p.add_run(CASE_META["header_en"] + "\n")
    r2.bold = True
    r2.font.name = "Noto Sans Tamil"
    r2.font.size = Pt(11)
    r2.font.color.rgb = RGBColor(255, 255, 255)
    r3 = p.add_run(f"{CASE_META['police_station_ta']} | {CASE_META['police_station_en']}")
    r3.font.name = "Noto Sans Tamil"
    r3.font.size = Pt(8.5)
    r3.font.color.rgb = RGBColor(203, 213, 225)

    def add_heading(text: str):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.keep_with_next = True
        run = p.add_run(text)
        run.bold = True
        run.font.name = "Noto Sans Tamil"
        run.font.size = Pt(10.5)
        run.font.color.rgb = RGBColor(15, 41, 66)

    # 1. Case Metadata
    add_heading("1. Case Metadata / வழக்கு விவரங்கள்")
    meta_tbl = doc.add_table(rows=4, cols=4)
    _set_table_borders(meta_tbl)
    meta_rows = [
        ("Crime Number / குற்ற எண்", CASE_META["crime_no"], "NCRP Ack. No.", CASE_META["ncrp_ack"]),
        ("Date Registered", CASE_META["date_registered"], "Report Date", CASE_META["report_date"]),
        ("Complainant", CASE_META["complainant"], "Investigating Officer", CASE_META["io_name"]),
        ("Nature of Offence", CASE_META["offence_summary"], "Total Fraud Loss", f"Rs. {CASE_META['total_fraud_inr']:,.2f}"),
    ]
    for r_idx, row_vals in enumerate(meta_rows):
        for c_idx, val in enumerate(row_vals):
            cell = meta_tbl.cell(r_idx, c_idx)
            if c_idx in (0, 2):
                _set_cell_shading(cell, "F1F5F9")
            run = cell.paragraphs[0].add_run(val)
            run.font.name = "Noto Sans Tamil"
            run.font.size = Pt(8.5)
            if c_idx in (0, 2) or (r_idx == 0 and c_idx == 1):
                run.bold = True

    # 2. Statutory Citations
    add_heading("2. Applicable Statutory Provisions (Live from Offline legal.db)")
    cit_tbl = doc.add_table(rows=1 + len(citations), cols=3)
    _set_table_borders(cit_tbl)
    headers = ["Statute & Section", "Statutory Title", "Verified Statutory Excerpt"]
    for idx, h in enumerate(headers):
        cell = cit_tbl.cell(0, idx)
        _set_cell_shading(cell, "E2E8F0")
        run = cell.paragraphs[0].add_run(h)
        run.bold = True
        run.font.name = "Noto Sans Tamil"
        run.font.size = Pt(8.5)
    for r_idx, c in enumerate(citations, start=1):
        vals = [f"{c['act_code']} Sec. {c['section_number']}", c["section_title"], c["excerpt"]]
        for c_idx, val in enumerate(vals):
            run = cit_tbl.cell(r_idx, c_idx).paragraphs[0].add_run(val)
            run.font.name = "Noto Sans Tamil"
            run.font.size = Pt(8.0)
            if c_idx == 0:
                run.bold = True

    # 3. Suspect Trail
    add_heading("3. Suspect Money Trail & Mule Account Matrix")
    trail_tbl = doc.add_table(rows=1 + len(SUSPECT_TRAIL), cols=6)
    _set_table_borders(trail_tbl)
    t_headers = ["Layer", "Suspect / Beneficiary", "Bank & Account", "Date & UTR", "Inflow (INR)", "Status"]
    for idx, h in enumerate(t_headers):
        cell = trail_tbl.cell(0, idx)
        _set_cell_shading(cell, "E2E8F0")
        run = cell.paragraphs[0].add_run(h)
        run.bold = True
        run.font.name = "Noto Sans Tamil"
        run.font.size = Pt(8.0)
    for r_idx, r in enumerate(SUSPECT_TRAIL, start=1):
        vals = [
            r["layer"],
            f"{r['suspect_alias']} ({r['linked_mobile']})",
            f"{r['bank']} | A/c {r['account_no']} ({r['ifsc']})",
            f"{r['tx_date']} | {r['utr']}",
            f"Rs. {r['amount_in']:,.2f}",
            r["status"],
        ]
        for c_idx, val in enumerate(vals):
            run = trail_tbl.cell(r_idx, c_idx).paragraphs[0].add_run(val)
            run.font.name = "Noto Sans Tamil"
            run.font.size = Pt(7.8)

    # 4. Money Reconciliation
    add_heading("4. Financial Reconciliation Summary (Exact Zero-Variance Check)")
    variance = CASE_META["total_fraud_inr"] - (CASE_META["frozen_inr"] + CASE_META["siphoned_inr"])
    rec_tbl = doc.add_table(rows=5, cols=3)
    _set_table_borders(rec_tbl)
    for idx, h in enumerate(["Line Item", "Amount (INR)", "Verification Basis"]):
        cell = rec_tbl.cell(0, idx)
        _set_cell_shading(cell, "E2E8F0")
        run = cell.paragraphs[0].add_run(h)
        run.bold = True
        run.font.name = "Noto Sans Tamil"
        run.font.size = Pt(8.5)
    rec_rows = [
        ("Total Victim Fraud Loss (Layer 1 Outflows)", f"Rs. {CASE_META['total_fraud_inr']:,.2f}", "2 Verified RTGS UTRs"),
        ("Less: Frozen / Lien Marked (Sec 106 BNSS)", f"Rs. {CASE_META['frozen_inr']:,.2f}", "HDFC + SBI Freeze Orders"),
        ("Less: Siphoned to Layer 2 (P2P / ATM)", f"Rs. {CASE_META['siphoned_inr']:,.2f}", "Axis + ICICI Layer 2"),
        ("Unreconciled Variance (Loss - Frozen - Siphoned)", f"Rs. {variance:,.2f}", "EXACT RECONCILIATION PASS"),
    ]
    for r_idx, row_vals in enumerate(rec_rows, start=1):
        for c_idx, val in enumerate(row_vals):
            cell = rec_tbl.cell(r_idx, c_idx)
            if r_idx == 4:
                _set_cell_shading(cell, "ECFDF5")
            run = cell.paragraphs[0].add_run(val)
            run.font.name = "Noto Sans Tamil"
            run.font.size = Pt(8.5)
            if r_idx == 4:
                run.bold = True

    # 5. Next Investigative Steps
    add_heading("5. Next Investigative Steps / அடுத்தகட்ட விசாரணை நடவடிக்கைகள்")
    for idx, step in enumerate(NEXT_STEPS, start=1):
        p = doc.add_paragraph(f"{idx}. {step}")
        p.paragraph_format.space_after = Pt(2)
        for run in p.runs:
            run.font.name = "Noto Sans Tamil"
            run.font.size = Pt(8.5)

    doc.save(str(docx_path))
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    # Convert DOCX to PDF via isolated headless LibreOffice for visual inspection
    lo_profile = SANDBOX_DIR / "lo_docx_profile"
    lo_out = SANDBOX_DIR / "docx_pdf"
    lo_out.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "soffice",
            f"-env:UserInstallation=file://{lo_profile}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(lo_out),
            str(docx_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    converted_pdf = lo_out / (docx_path.stem + ".pdf")
    pdoc = pymupdf.open(str(converted_pdf))
    page_count = len(pdoc)
    rendered_pngs = []
    for idx, page in enumerate(pdoc, start=1):
        pix = page.get_pixmap(dpi=150)
        png_path = RENDER_DIR / f"docx_page_{idx}.png"
        pix.save(str(png_path))
        rendered_pngs.append(str(png_path))
    pdoc.close()

    return {
        "status": "pass" if (docx_path.stat().st_size > 5000 and page_count >= 1) else "fail",
        "path": str(docx_path),
        "size_bytes": docx_path.stat().st_size,
        "sha256": sha256_file(docx_path),
        "tables_count": len(doc.tables),
        "rendered_page_count": page_count,
        "rendered_pngs": rendered_pngs,
        "elapsed_ms": elapsed_ms,
    }


def generate_xlsx(citations: list[dict]) -> dict:
    t0 = time.perf_counter()
    xlsx_path = ARTIFACT_DIR / "TN_Police_Case_Workbook_CrNo_142_2026.xlsx"
    wb = openpyxl.Workbook()

    navy_fill = PatternFill("solid", fgColor="0F2942")
    sub_fill = PatternFill("solid", fgColor="E2E8F0")
    green_fill = PatternFill("solid", fgColor="ECFDF5")
    white_bold = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    hdr_bold = Font(name="Calibri", size=10, bold=True, color="0F2942")
    total_bold = Font(name="Calibri", size=10, bold=True, color="065F46")
    thin = Side(style="thin", color="94A3B8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Sheet 1: Case Summary
    ws1 = wb.active
    ws1.title = "Case Summary"
    ws1.merge_cells("A1:D1")
    ws1["A1"] = f"{CASE_META['header_en']} — {CASE_META['crime_no']} Investigation Workbook"
    ws1["A1"].fill = navy_fill
    ws1["A1"].font = white_bold
    ws1["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[1].height = 24

    summary_rows = [
        ("Crime Number", CASE_META["crime_no"], "NCRP Ack. No.", CASE_META["ncrp_ack"]),
        ("Police Station", CASE_META["police_station_en"], "Investigating Officer", CASE_META["io_name"]),
        ("Complainant", CASE_META["complainant"], "Report Date", CASE_META["report_date"]),
        ("Total Victim Loss (INR)", "='Bank Reconciliation'!D10", "Total Frozen (INR)", "='Bank Reconciliation'!F11"),
        ("Total Siphoned (INR)", "='Bank Reconciliation'!F12", "Reconciliation Variance (INR)", "='Bank Reconciliation'!F13"),
    ]
    for r_i, row_vals in enumerate(summary_rows, start=3):
        for c_i, val in enumerate(row_vals, start=1):
            cell = ws1.cell(r_i, c_i, val)
            cell.border = border
            if c_i in (1, 3):
                cell.fill = sub_fill
                cell.font = hdr_bold
            elif isinstance(val, str) and val.startswith("="):
                cell.number_format = "#,##0.00"
                cell.font = total_bold if r_i == 7 and c_i == 4 else Font(name="Calibri", size=10, bold=True)

    ws1["A9"] = "Live Statutory Citations (legal.db)"
    ws1["A9"].font = hdr_bold
    for idx, h in enumerate(["Act Code", "Section", "Title", "Verified Excerpt"], start=1):
        c = ws1.cell(10, idx, h)
        c.fill = sub_fill
        c.font = hdr_bold
        c.border = border
    for r_i, cit in enumerate(citations, start=11):
        for c_i, val in enumerate([cit["act_code"], cit["section_number"], cit["section_title"], cit["excerpt"]], start=1):
            cell = ws1.cell(r_i, c_i, val)
            cell.border = border
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    for col, w in [("A", 26), ("B", 34), ("C", 28), ("D", 54)]:
        ws1.column_dimensions[col].width = w

    # Sheet 2: Suspect Timeline
    ws2 = wb.create_sheet("Suspect Timeline")
    headers2 = ["Layer", "Suspect / Beneficiary", "Account No.", "IFSC", "Bank", "UTR Ref", "Tx Timestamp", "Amount In (INR)", "Frozen (INR)", "Outflow (INR)", "Mobile", "Status"]
    for c_i, h in enumerate(headers2, start=1):
        c = ws2.cell(1, c_i, h)
        c.fill = navy_fill
        c.font = white_bold
        c.border = border
    for r_i, r in enumerate(SUSPECT_TRAIL, start=2):
        vals = [r["layer"], r["suspect_alias"], r["account_no"], r["ifsc"], r["bank"], r["utr"], r["tx_date"], r["amount_in"], r["amount_frozen"], r["amount_out"], r["linked_mobile"], r["status"]]
        for c_i, val in enumerate(vals, start=1):
            c = ws2.cell(r_i, c_i, val)
            c.border = border
            if c_i in (8, 9, 10):
                c.number_format = "#,##0.00"
    tot_r = 2 + len(SUSPECT_TRAIL)
    ws2.cell(tot_r, 1, "TOTAL").font = total_bold
    for col_idx, col_ltr in [(8, "H"), (9, "I"), (10, "J")]:
        c = ws2.cell(tot_r, col_idx, f"=SUM({col_ltr}2:{col_ltr}{tot_r-1})")
        c.number_format = "#,##0.00"
        c.font = total_bold
        c.fill = green_fill
        c.border = border
    for idx, w in enumerate([22, 30, 18, 14, 24, 22, 18, 16, 16, 16, 14, 32], start=1):
        ws2.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    # Sheet 3: Bank Reconciliation
    ws3 = wb.create_sheet("Bank Reconciliation")
    ws3.merge_cells("A1:G1")
    ws3["A1"] = f"Bank Trail Ledger & Zero-Variance Reconciliation — {CASE_META['crime_no']}"
    ws3["A1"].fill = navy_fill
    ws3["A1"].font = white_bold
    headers3 = ["Date", "Particulars", "UTR / Freeze Ref", "Inflow / Loss (INR)", "Outflow / Recovery (INR)", "Category", "Running Unaccounted Balance (INR)"]
    for c_i, h in enumerate(headers3, start=1):
        c = ws3.cell(3, c_i, h)
        c.fill = sub_fill
        c.font = hdr_bold
        c.border = border

    for idx, (dt, desc, utr, inflow, outflow, cat) in enumerate(BANK_LEDGER_ROWS, start=4):
        ws3.cell(idx, 1, dt).border = border
        ws3.cell(idx, 2, desc).border = border
        ws3.cell(idx, 3, utr).border = border
        c_in = ws3.cell(idx, 4, inflow)
        c_in.number_format = "#,##0.00"
        c_in.border = border
        c_out = ws3.cell(idx, 5, outflow)
        c_out.number_format = "#,##0.00"
        c_out.border = border
        ws3.cell(idx, 6, cat).border = border
        bal_formula = f"=D{idx}-E{idx}" if idx == 4 else f"=G{idx-1}+D{idx}-E{idx}"
        c_bal = ws3.cell(idx, 7, bal_formula)
        c_bal.number_format = "#,##0.00"
        c_bal.border = border

    # Row 10: Totals
    ws3.cell(10, 2, "TOTAL LEDGER FLOWS").font = hdr_bold
    ws3.cell(10, 4, "=SUM(D4:D9)").number_format = "#,##0.00"
    ws3.cell(10, 5, "=SUM(E4:E9)").number_format = "#,##0.00"
    ws3.cell(10, 7, "=D10-E10").number_format = "#,##0.00"
    for c_i in (2, 4, 5, 7):
        ws3.cell(10, c_i).font = hdr_bold
        ws3.cell(10, c_i).fill = sub_fill
        ws3.cell(10, c_i).border = border

    # Rows 11-13: Category Breakdown & Exact Zero-Variance Check
    ws3.cell(11, 2, "Total Frozen / Lien Marked (Sec 106 BNSS)").border = border
    ws3.cell(11, 6, '=SUMIF(F4:F9,"Frozen Recovery",E4:E9)').number_format = "#,##0.00"
    ws3.cell(11, 6).border = border

    ws3.cell(12, 2, "Total Siphoned to Layer 2 (P2P / ATM)").border = border
    ws3.cell(12, 6, '=SUMIF(F4:F9,"Layer 2 Siphoned",E4:E9)').number_format = "#,##0.00"
    ws3.cell(12, 6).border = border

    ws3.cell(13, 2, "EXACT RECONCILIATION VARIANCE (Loss - Frozen - Siphoned)").font = total_bold
    ws3.cell(13, 2).fill = green_fill
    ws3.cell(13, 2).border = border
    c_var = ws3.cell(13, 6, "=D10-F11-F12")
    c_var.number_format = "#,##0.00"
    c_var.font = total_bold
    c_var.fill = green_fill
    c_var.border = border

    for idx, w in enumerate([14, 48, 24, 20, 22, 20, 28], start=1):
        ws3.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    wb.save(str(xlsx_path))

    # Run harness recalc.py (LibreOffice formula recalculation & error audit)
    recalc_proc = subprocess.run(
        [sys.executable, str(XLSX_RECALC), str(xlsx_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    recalc_res = json.loads(recalc_proc.stdout)

    # Read back calculated values using openpyxl data_only=True
    wb_val = openpyxl.load_workbook(str(xlsx_path), data_only=True)
    ws3_val = wb_val["Bank Reconciliation"]
    total_loss_val = ws3_val["D10"].value
    total_frozen_val = ws3_val["F11"].value
    total_siphoned_val = ws3_val["F12"].value
    variance_val = ws3_val["F13"].value
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    passed = (
        recalc_res.get("status") == "success"
        and recalc_res.get("total_errors", 1) == 0
        and total_loss_val == 1850000.0
        and total_frozen_val == 1120000.0
        and total_siphoned_val == 730000.0
        and variance_val == 0.0
    )
    return {
        "status": "pass" if passed else "fail",
        "path": str(xlsx_path),
        "size_bytes": xlsx_path.stat().st_size,
        "sha256": sha256_file(xlsx_path),
        "sheets": wb_val.sheetnames,
        "recalc_result": recalc_res,
        "verified_values": {
            "total_loss_inr": total_loss_val,
            "total_frozen_inr": total_frozen_val,
            "total_siphoned_inr": total_siphoned_val,
            "reconciliation_variance_inr": variance_val,
        },
        "elapsed_ms": elapsed_ms,
    }


def generate_email_and_md(citations: list[dict]) -> dict:
    t0 = time.perf_counter()
    md_path = ARTIFACT_DIR / "TN_Police_Bank_Freeze_Notice_CrNo_142_2026.md"
    eml_path = ARTIFACT_DIR / "TN_Police_Bank_Freeze_Notice_CrNo_142_2026.eml"

    sec94 = next(c for c in citations if c["act_code"] == "BNSS" and c["section_number"] == "94")
    sec106 = next(c for c in citations if c["act_code"] == "BNSS" and c["section_number"] == "106")

    subject = (
        f"URGENT: Notice under Sec. 94 & Sec. 106 BNSS — Debit Freeze & KYC Requisition | "
        f"{CASE_META['crime_no']} (NCRP Ack. {CASE_META['ncrp_ack']})"
    )
    body = f"""From: {CASE_META['io_name']}, {CASE_META['police_station_en']}
To: The Nodal Officer, Law Enforcement Agency Desk (HDFC Bank / SBI / Axis Bank / ICICI Bank)
Date: {CASE_META['report_date']}
Subject: {subject}

Sir / Madam,

1. Case Reference:
   - Police Station : {CASE_META['police_station_en']} ({CASE_META['police_station_ta']})
   - Crime Number   : {CASE_META['crime_no']} (Registered on {CASE_META['date_registered']})
   - NCRP Ack. No.  : {CASE_META['ncrp_ack']}
   - Offences       : BNS Sec. 318, 319 r/w IT Act 2000 Sec. 66C, 66D
   - Total Defrauded: Rs. {CASE_META['total_fraud_inr']:,.2f}

2. Statutory Authority (Verified from Offline Indian Legal Database):
   - {sec94['act_code']} Section {sec94['section_number']} ({sec94['section_title']}): {sec94['excerpt']}
   - {sec106['act_code']} Section {sec106['section_number']} ({sec106['section_title']}): {sec106['excerpt']}

3. Requisition for Immediate Debit Freeze & Document Production:
   In exercise of powers conferred under Section 106 BNSS and Section 94 BNSS, you are hereby directed to:
   (a) Maintain immediate Debit Freeze / Lien on the following Layer-1 beneficiary accounts:
       - HDFC Bank A/c 50200091847210 (IFSC: HDFC0001842) | UTR: HDFCR520261215884102 | Frozen: Rs. 4,20,000.00
       - SBI A/c 391044821903 (IFSC: SBIN0011720) | UTR: SBINR520261216991244 | Frozen: Rs. 7,00,000.00
   (b) Furnish certified KYC documents, Account Opening Form (AOF), complete statement of account from 2026-12-01 to 2026-12-26, registered mobile/email, and net-banking/UPI login IP logs for Layer-2 pass-through accounts:
       - Axis Bank A/c 921010045829112 (IFSC: UTIB0000419) | UTR: UTIBH26350481920 | Inflow: Rs. 5,80,000.00
       - ICICI Bank A/c 00481050082194 (IFSC: ICIC0000048) | UTR: ICICH26351290411 | Inflow: Rs. 1,50,000.00
   (c) Preserve and furnish ATM CCTV footage for Salem Junction ATM (2026-12-16, 15:00-15:45 IST).

4. Compliance:
   Kindly send the compliance report and certified digital records with a Section 63 BSA (2023) certificate within 24 hours to {CASE_META['io_email']}.

Yours faithfully,
{CASE_META['io_name']}
{CASE_META['police_station_en']}
Tamil Nadu Police — Cyber Crime Wing
"""

    md_path.write_text(body, encoding="utf-8")

    msg = EmailMessage()
    msg["From"] = f"{CASE_META['io_name']} <{CASE_META['io_email']}>"
    msg["To"] = "lea.nodal@hdfcbank.example, nodal.lea@sbi.example, lea.desk@axisbank.example, lea.nodal@icicibank.example"
    msg["Subject"] = subject
    msg["Date"] = "Sat, 26 Dec 2026 17:45:00 +0530"
    msg["X-CyberArc-Case"] = CASE_META["crime_no"]
    msg["X-CyberArc-NCRP"] = CASE_META["ncrp_ack"]
    msg.set_content(body)
    eml_path.write_bytes(msg.as_bytes())

    # Validate zero unresolved placeholders
    placeholder_hits = re.findall(r"(\{\{.*?\}\}|\[TODO.*?\]|\bTBD\b|\bPLACEHOLDER\b)", body, flags=re.IGNORECASE)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    return {
        "status": "pass" if len(placeholder_hits) == 0 else "fail",
        "md_path": str(md_path),
        "eml_path": str(eml_path),
        "md_size_bytes": md_path.stat().st_size,
        "eml_size_bytes": eml_path.stat().st_size,
        "md_sha256": sha256_file(md_path),
        "eml_sha256": sha256_file(eml_path),
        "unresolved_placeholders": placeholder_hits,
        "elapsed_ms": elapsed_ms,
    }


def main() -> None:
    t_start = time.perf_counter()
    citations, legal_ms = fetch_live_citations()
    pdf_res = generate_pdf(citations)
    docx_res = generate_docx(citations)
    xlsx_res = generate_xlsx(citations)
    email_res = generate_email_and_md(citations)
    total_ms = round((time.perf_counter() - t_start) * 1000, 2)

    results = {
        "suite": "Suite A: FR-4.3 Officer Report Template & Multi-Format Export Proof",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "case_metadata": {
            "crime_no": CASE_META["crime_no"],
            "ncrp_ack": CASE_META["ncrp_ack"],
            "total_fraud_inr": CASE_META["total_fraud_inr"],
            "reconciliation_variance_inr": 0.0,
        },
        "live_legal_db_lookup": {
            "db_path": str(HARNESS_ROOT / "skills/indian-legal-core/data/legal.db"),
            "citations_retrieved": len(citations),
            "sections": [f"{c['act_code']} {c['section_number']}" for c in citations],
            "elapsed_ms": legal_ms,
            "status": "pass" if len(citations) == 6 else "fail",
        },
        "exports": {
            "pdf": pdf_res,
            "docx": docx_res,
            "xlsx": xlsx_res,
            "email_and_md": email_res,
        },
        "visual_inspection": {
            "status": "pending_manual_read_inspection",
            "pdf_pages": pdf_res["rendered_pngs"],
            "docx_pages": docx_res["rendered_pngs"],
        },
        "overall_status": "pass" if all(
            x["status"] == "pass" for x in (pdf_res, docx_res, xlsx_res, email_res)
        ) else "fail",
        "total_elapsed_ms": total_ms,
    }

    out_json = PROOF_DIR / "suite_a_fr43_export.json"
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
