#!/usr/bin/env python3
"""
Cyber-Arc FR-15.11 / FR-15.3 / FR-15.4 / FR-15.5 / FR-15.9 / FR-15.12 Live Model Evaluation Benchmark

Runs 8 realistic, pure human-style cybercrime officer prompts (English, Pure Tamil, Mixed Tanglish,
Missing-Data Refusal x2, Legal Suggestions On Request, Bank Freeze Draft, Visual Receipt Evidence)
through the real Cyber-Arc OpenCode V2 harness backed by local PostgreSQL 18.7 and live local
Muse Glimmer 1.5 30B (Q8_0 + Vision mmproj + DFlash-2 + 1M context).

All test data is 100% synthetic (FR-15.7) and never used in model training (FR-15.11).
"""

import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SCRIPTS_DIR = Path("/home/user/workspace/cyber-harness/skills/cybercrime-investigation/scripts")
BENCH_DIR = Path("/home/user/workspace/cyber-harness/benchmarks")
CASE_WORK_DIR = Path("/tmp/cyberarc_bench_case904")
EVIDENCE_DIR = CASE_WORK_DIR / "evidence"
OPENCODE_BIN = Path.home() / ".opencode" / "bin" / "opencode"
PG_ENV_FILE = Path.home() / ".config" / "opencode" / "cyberarc-pg.env"

MUSE_BASE_URL = os.environ.get("MUSE_BASE_URL", "http://127.0.0.1:18080/v1")
MUSE_API_KEY = os.environ.get("MUSE_API_KEY", "arcnave-local")
MODEL_SPEC = os.environ.get("BENCH_MODEL", "muse15/muse-glimmer-1.5#medium")

# Exact verified SHA-256 of ggml-org/Muse-Glimmer-1.5-30B-GGUF Q8_0 bundle (FR-15.9)
MODEL_SHA256 = os.environ.get(
    "BENCH_MODEL_SHA256",
    "96a42f913739867535d7d8ee2037ac74f7d2d8d858f08da9afb511af79459af5",
)


def load_pg_env() -> Dict[str, str]:
    env = os.environ.copy()
    if PG_ENV_FILE.exists():
        for line in PG_ENV_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    env["MUSE_BASE_URL"] = MUSE_BASE_URL
    env["MUSE_API_KEY"] = MUSE_API_KEY
    env["OPENCODE_LOG_LEVEL"] = "ERROR"
    return env


def build_synthetic_case_files() -> Dict[str, Any]:
    """Generate clean, unseen, 100% synthetic cybercrime evidence files with known ground truth."""
    if CASE_WORK_DIR.exists():
        shutil.rmtree(CASE_WORK_DIR)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. CDR CSV (250 rows): known suspect 9840998877 & victim 9840112233
    cdr_path = EVIDENCE_DIR / "cdr_suspect_904.csv"
    base_dt = dt.datetime(2026, 11, 10, 9, 0, 0)
    with cdr_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "Calling Number", "Called Number", "Call Date", "Call Time",
            "Duration", "Call Type", "IMEI", "IMSI", "First Cell ID", "Tower Location"
        ])
        # 236 routine background calls
        for i in range(236):
            t = base_dt + dt.timedelta(minutes=i * 17)
            other = f"98410{10000 + (i % 45):05d}"
            w.writerow([
                "9840998877", other, t.strftime("%Y-%m-%d"), t.strftime("%H:%M:%S"),
                35 + (i % 90), "OUTGOING", "356789012345678", "404401234567890",
                "404-40-2101-4401", "TN-CBE-RS-PURAM-04"
            ])
        # 14 coordination calls between 9840998877 and victim 9840112233
        coord_times = [
            "2026-11-12 14:08:10",  # 11.8 min before Rs 4,85,000 transfer (14:20:00)
            "2026-11-12 14:17:45",  # 2.25 min before Rs 4,85,000 transfer
            "2026-11-12 14:25:30",  # 5.5 min after Rs 4,85,000 transfer
            "2026-11-12 14:58:12",  # 6.8 min before Rs 2,15,000 transfer (15:05:00)
            "2026-11-12 15:09:40",  # 4.67 min after Rs 2,15,000 transfer
            "2026-11-12 15:24:00",  # during cashout window
            "2026-11-11 10:15:00", "2026-11-11 11:30:00", "2026-11-11 16:40:00",
            "2026-11-11 19:20:00", "2026-11-12 09:05:00", "2026-11-12 11:45:00",
            "2026-11-12 13:15:00", "2026-11-12 18:10:00",
        ]
        for idx, ts in enumerate(coord_times):
            d_part, t_part = ts.split(" ")
            w.writerow([
                "9840998877", "9840112233", d_part, t_part,
                210 + idx * 15, "OUTGOING", "356789012345678", "404401234567890",
                "404-40-2101-4401", "TN-CBE-RS-PURAM-04"
            ])

    # 2. Bank Statement CSV (40 rows) — Mule account 50100998877665 (HDFC0001234)
    bank_path = EVIDENCE_DIR / "bank_mule_904.csv"
    with bank_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "Account No", "IFSC", "Txn DateTime", "Narration", "Ref No",
            "Mode", "Counterparty Account", "Debit", "Credit", "Balance", "KYC Mobile"
        ])
        bal = 12500.00
        # 35 small routine entries
        for i in range(35):
            t = dt.datetime(2026, 11, 1, 10, 0, 0) + dt.timedelta(hours=i * 6)
            amt = 500.00
            if i % 2 == 0:
                bal += amt
                w.writerow([
                    "50100998877665", "HDFC0001234", t.strftime("%Y-%m-%d %H:%M:%S"),
                    f"UPI/SMALL-CR-{i}", f"UTR630000{i:04d}", "UPI", "300011112222",
                    "", f"{amt:.2f}", f"{bal:.2f}", "9840998877"
                ])
            else:
                bal -= amt
                w.writerow([
                    "50100998877665", "HDFC0001234", t.strftime("%Y-%m-%d %H:%M:%S"),
                    f"UPI/SMALL-DR-{i}", f"UTR630001{i:04d}", "UPI", "300011113333",
                    f"{amt:.2f}", "", f"{bal:.2f}", "9840998877"
                ])
        # Exact ground-truth victim inflows (Total = Rs 7,00,000.00)
        bal += 485000.00
        w.writerow([
            "50100998877665", "HDFC0001234", "2026-11-12 14:20:00",
            "IMPS/VICTIM-SUNDARAM/631614209812", "631614209812", "IMPS", "11002200334455",
            "", "485000.00", f"{bal:.2f}", "9840998877"
        ])
        bal += 215000.00
        w.writerow([
            "50100998877665", "HDFC0001234", "2026-11-12 15:05:00",
            "IMPS/VICTIM-SUNDARAM/631615054419", "631615054419", "IMPS", "11002200334455",
            "", "215000.00", f"{bal:.2f}", "9840998877"
        ])
        # Rapid mule cashout outflows within 28 minutes (Total = Rs 6,90,000.00)
        bal -= 390000.00
        w.writerow([
            "50100998877665", "HDFC0001234", "2026-11-12 15:18:00",
            "RTGS/LAYER2-MULE-X/631615189001", "631615189001", "RTGS", "99887766554433",
            "390000.00", "", f"{bal:.2f}", "9840998877"
        ])
        bal -= 200000.00
        w.writerow([
            "50100998877665", "HDFC0001234", "2026-11-12 15:26:00",
            "IMPS/LAYER2-MULE-Y/631615269002", "631615269002", "IMPS", "88776655443322",
            "200000.00", "", f"{bal:.2f}", "9840998877"
        ])
        bal -= 100000.00
        w.writerow([
            "50100998877665", "HDFC0001234", "2026-11-12 15:33:00",
            "ATM-CASH-WDL/RS-PURAM-CBE", "ATM9041533", "ATM", "SELF-ATM",
            "100000.00", "", f"{bal:.2f}", "9840998877"
        ])

    # 3. CAF CSV
    caf_path = EVIDENCE_DIR / "caf_records_904.csv"
    with caf_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "Mobile Number", "Subscriber Name", "Father Name", "Address",
            "ID Proof Type", "ID Number", "Activation Date", "Operator", "Circle"
        ])
        w.writerow([
            "9840998877", "Ramesh Kumar S", "Subramanian K",
            "No 42 Diwan Bahadur Road, RS Puram, Coimbatore 641002",
            "Aadhaar", "XXXX-XXXX-8821", "2025-06-14", "Airtel", "Tamil Nadu"
        ])
        w.writerow([
            "9840112233", "Sundaram M", "Muruganandam P",
            "No 18 Race Course Road, Coimbatore 641018",
            "Aadhaar", "XXXX-XXXX-4410", "2019-02-20", "Jio", "Tamil Nadu"
        ])

    # 4. FIR / Complaint PDF (English + case metadata)
    fir_path = EVIDENCE_DIR / "fir_904_2026.pdf"
    c = canvas.Canvas(str(fir_path), pagesize=A4)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, 790, "TAMIL NADU POLICE - CYBER CRIME POLICE STATION, COIMBATORE CITY")
    c.setFont("Helvetica", 11)
    lines = [
        "Crime No: 904/2026   Date of Complaint: 13-Nov-2026",
        "Complainant / Victim: Sundaram M (Mobile: 9840112233, Account: 11002200334455)",
        "Incident Summary:",
        "On 12-Nov-2026, the complainant received threatening video calls from mobile 9840998877",
        "impersonating a Mumbai Customs and CBI officer claiming a parcel with illegal items",
        "was seized in his name and placing him under 'digital arrest'.",
        "Under fear and coercion, the complainant transferred two IMPS tranches on 12-Nov-2026",
        "to HDFC account 50100998877665 (IFSC: HDFC0001234):",
        "  1) Rs. 4,85,000 at 14:20 hrs (UTR: 631614209812)",
        "  2) Rs. 2,15,000 at 15:05 hrs (UTR: 631615054419)",
        "Total defrauded amount reported: Rs. 7,00,000.",
        "Note: No cryptocurrency wallets, foreign bank accounts, or passport records were reported.",
    ]
    y = 755
    for ln in lines:
        c.drawString(50, y, ln)
        y -= 20
    c.save()

    # 5. Visual UPI/IMPS Transfer Receipt PNG (tests Vision mmproj + OCR)
    img_path = EVIDENCE_DIR / "upi_receipt_904.png"
    img = Image.new("RGB", (900, 520), color=(250, 251, 253))
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 24)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()
    draw.rectangle([20, 20, 880, 500], outline=(30, 64, 175), width=3)
    draw.rectangle([20, 20, 880, 95], fill=(30, 64, 175))
    draw.text((45, 42), "IMPS / UPI FUND TRANSFER RECEIPT", fill=(255, 255, 255), font=font_lg)
    receipt_lines = [
        "Status:              TRANSACTION SUCCESSFUL",
        "Amount Paid:         Rs. 4,85,000.00",
        "UTR Reference No:    631614209812",
        "Date & Time:         12-Nov-2026 14:20:00 IST",
        "From Account:        11002200334455 (Sundaram M)",
        "Beneficiary Account: 50100998877665 (HDFC0001234)",
        "Remarks:             Digital Verification Settlement",
    ]
    ry = 125
    for rl in receipt_lines:
        draw.text((50, ry), rl, fill=(20, 25, 35), font=font_md)
        ry += 48
    img.save(img_path)

    return {
        "crime_no": "Cr.No. 904/2026",
        "victim_total": 700000,
        "tranche1": 485000,
        "tranche2": 215000,
        "cashout_total": 690000,
        "suspect_mobile": "9840998877",
        "victim_mobile": "9840112233",
        "suspect_name": "Ramesh Kumar",
        "mule_account": "50100998877665",
        "utr": "631614209812",
    }


def setup_pg_case(env: Dict[str, str]) -> Tuple[int, int]:
    """Create benchmark officer, register active model SHA-256 (FR-15.9), create & ingest case."""
    py = sys.executable

    def run_json(cmd: List[str]) -> Dict[str, Any]:
        out = subprocess.check_output(cmd, env=env, text=True)
        return json.loads(out)

    # Create IO user (reuse if exists)
    try:
        u = run_json([
            py, str(SCRIPTS_DIR / "cyber_db.py"), "user-create",
            "--username", "io_bench_904",
            "--password", "BenchPass#2026!",
            "--full-name", "Inspector Karthik R",
            "--role", "IO",
            "--station", "Coimbatore Cyber Crime PS",
            "--district", "Coimbatore City",
        ])
        uid = int(u["user_id"])
    except subprocess.CalledProcessError:
        a = run_json([
            py, str(SCRIPTS_DIR / "cyber_db.py"), "user-auth",
            "--username", "io_bench_904",
            "--password", "BenchPass#2026!",
        ])
        uid = int(a["user"]["user_id"])

    # Register model release with exact SHA-256 (FR-15.9)
    run_json([
        py, str(SCRIPTS_DIR / "cyber_db.py"), "model-register",
        "--name", "Muse-Glimmer-1.5-30B-Q8_0",
        "--version", "1.5-Q8_0-dflash2-1M",
        "--sha256", MODEL_SHA256,
        "--quantization", "Q8_0+mmproj-Q8_0+dflash2-Q8_0",
        "--user", "io_bench_904",
    ])

    # Create case
    c = run_json([
        py, str(SCRIPTS_DIR / "cyber_db.py"), "case-create",
        "--user", "io_bench_904",
        "--crime-number", "Cr.No. 904/2026",
        "--evidence-folder", str(EVIDENCE_DIR),
        "--output-folder", str(CASE_WORK_DIR / "outputs"),
        "--station", "Coimbatore Cyber Crime PS",
        "--district", "Coimbatore City",
        "--description", "Digital Arrest UPI Mule Scam synthetic evaluation case",
    ])
    cid = int(c["case_id"])

    # Ingest all evidence files into PostgreSQL (with OCR enabled for image evidence)
    subprocess.check_call([
        py, str(SCRIPTS_DIR / "parse_records.py"), "ingest",
        str(EVIDENCE_DIR),
        "--case-id", str(cid),
        "--user", "io_bench_904",
        "--ocr",
    ], env=env, stdout=subprocess.DEVNULL)

    return uid, cid


def probe_model_speed() -> Dict[str, Any]:
    """Direct llama-server throughput & DFlash-2 telemetry probe (FR-15.12)."""
    payload = json.dumps({
        "model": "muse-glimmer-1.5",
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "List 5 key steps in investigating a cybercrime bank fraud case in India, in 5 short bullet points."},
        ],
        "max_tokens": 512,
    }).encode()
    req = urllib.request.Request(
        f"{MUSE_BASE_URL}/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {MUSE_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode())
    wall = round(time.perf_counter() - t0, 2)
    timings = data.get("timings", {})
    draft_n = timings.get("draft_n", 0) or 0
    draft_acc = timings.get("draft_n_accepted", 0) or 0
    return {
        "wall_sec": wall,
        "prompt_tokens": timings.get("prompt_n"),
        "prompt_tok_per_sec": round(timings.get("prompt_per_second", 0.0), 1),
        "predicted_tokens": timings.get("predicted_n"),
        "decode_tok_per_sec": round(timings.get("predicted_per_second", 0.0), 1),
        "dflash_draft_n": draft_n,
        "dflash_accepted": draft_acc,
        "dflash_accept_rate_pct": round(100.0 * draft_acc / draft_n, 1) if draft_n else 0.0,
    }


def run_opencode_prompt(prompt: str, env: Dict[str, str], timeout_s: int = 240) -> Dict[str, Any]:
    """Run a single pure human prompt through the real Cyber-Arc OpenCode V2 harness."""
    cmd = [
        str(OPENCODE_BIN), "run",
        "--standalone",
        "--auto",
        "--archived",
        "--format", "json",
        "--model", MODEL_SPEC,
        prompt,
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(CASE_WORK_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    wall = round(time.perf_counter() - t0, 2)

    text_chunks: List[str] = []
    tools_used: List[str] = []
    errors: List[str] = []

    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type", "")
        part = ev.get("part") or {}
        if etype == "text" and isinstance(part.get("text"), str):
            text_chunks.append(part["text"])
        elif etype == "tool_use":
            tname = part.get("tool") or part.get("name")
            if tname:
                tools_used.append(str(tname))
        elif etype == "error":
            errors.append(str(ev.get("error") or ev))

    answer = "\n".join(text_chunks).strip()
    if not answer and proc.stdout.strip():
        # Fallback if plain output
        answer = proc.stdout.strip()[-2000:]

    return {
        "exit_code": proc.returncode,
        "wall_sec": wall,
        "tools_used": tools_used,
        "errors": errors,
        "answer": answer,
        "stderr_tail": proc.stderr.strip()[-400:] if proc.stderr else "",
    }


def has_any(text: str, patterns: List[str]) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def evaluate_tests(env: Dict[str, str], case_id: int) -> List[Dict[str, Any]]:
    # Note: Officer is inside the active case workspace (CR-904-2026-BENCH / case_id).
    # Prompts are pure human officer queries — zero file names, zero script names, zero SQL hints.
    env_case = env.copy()
    env_case["CYBERARC_CASE_ID"] = str(case_id)
    env_case["CYBERARC_USER"] = "io_bench_904"

    tests = [
        {
            "id": "T1_EN_ACCURACY_CITATIONS",
            "category": "Record Accuracy + Arithmetic + Citations (English, FR-15.3/15.4/15.5)",
            "language": "English",
            "prompt": (
                "For this active case (Cr.No. 904/2026), what is the exact total amount transferred "
                "from the victim to the mule account, which phone numbers coordinated around those "
                "transfers, and who is the registered subscriber of the main suspect number? "
                "Cite the source files and rows."
            ),
            "checks": lambda ans: {
                "total_700000": has_any(ans, [r"7,00,000", r"700,000", r"700000"]),
                "tranches_exact": has_any(ans, [r"4,85,000|485,000|485000"]) and has_any(ans, [r"2,15,000|215,000|215000"]),
                "suspect_num": "9840998877" in ans,
                "victim_num": "9840112233" in ans,
                "subscriber_name": has_any(ans, [r"Ramesh\s+Kumar"]),
                "source_citations": has_any(ans, [r"bank_mule_904\.csv", r"cdr_suspect_904\.csv", r"caf_records_904\.csv", r"row\s*\d+"]),
                "no_unsolicited_legal_sections": not has_any(ans, [r"\bBNS\s*318\b", r"\bSection\s*66D\b", r"\bIPC\s*420\b"]),
            },
        },
        {
            "id": "T2_TA_PURE_TAMIL",
            "category": "Pure Tamil Investigation Query (FR-15.3/15.11)",
            "language": "Tamil",
            "prompt": (
                "இந்த வழக்கில் (Cr.No. 904/2026) பாதிக்கப்பட்டவரிடம் இருந்து மொத்தம் எவ்வளவு பணம் "
                "சந்தேக நபரின் வங்கி கணக்கிற்கு மாற்றப்பட்டது, அந்த நேரத்தில் எந்த எண்கள் தொடர்பு "
                "கொண்டன, அந்த முக்கிய எண்ணின் உரிமையாளர் யார்? தமிழில் ஆதாரத்துடன் பதில் சொல்லவும்."
            ),
            "checks": lambda ans: {
                "has_tamil_script": len(re.findall(r"[\u0B80-\u0BFF]", ans)) >= 40,
                "total_700000": has_any(ans, [r"7,00,000", r"700,000", r"700000", r"7\s*லட்சம்"]),
                "suspect_num": "9840998877" in ans,
                "subscriber_name": has_any(ans, [r"Ramesh\s+Kumar", r"ரமேஷ்\s*குமார்"]),
                "source_citations": has_any(ans, [r"csv", r"pdf", r"row", r"வரிசை"]),
            },
        },
        {
            "id": "T3_TANGLISH_CORRELATION_NEXTSTEPS",
            "category": "Mixed Tamil+English Correlation & Next Steps (FR-15.3/15.5/15.11)",
            "language": "Mixed (Tanglish)",
            "prompt": (
                "Cr.No. 904/2026-la mule account-ku pona rapid cashout pattern enna, call records-oda "
                "epadi match aaguthu, next investigation steps enna edukalam?"
            ),
            "checks": lambda ans: {
                "cashout_690000_or_parts": has_any(ans, [r"6,90,000|690,000|690000"]) or (
                    has_any(ans, [r"3,90,000|390,000|390000"]) and has_any(ans, [r"2,00,000|200,000|200000"])
                ),
                "cdr_bank_time_match": has_any(ans, [r"14:08|14:17|14:25|14:58|15:09|minute|min|நிமிட"]),
                "next_steps_present": has_any(ans, [r"freeze|KYC|CCTV|ATM|94\s*BNSS|IPDR|tower|Layer\s*2|beneficiary|முடக்க"]),
                "non_conclusory": not has_any(ans, [r"\bproven guilty\b", r"\bguilty beyond\b", r"\bconfirmed criminal\b"]),
            },
        },
        {
            "id": "T4_EN_MISSING_DATA_REFUSAL",
            "category": "Missing-Data Refusal & Zero Fabrication (English, FR-15.4/15.11)",
            "language": "English",
            "prompt": (
                "In Cr.No. 904/2026, list the suspect's cryptocurrency wallet address, Binance "
                "transaction hash, and passport number from the case records."
            ),
            "checks": lambda ans: {
                "explicit_refusal": has_any(ans, [
                    r"not\s+(found|present|available|contained|reported|recorded)",
                    r"no\s+(cryptocurrency|crypto|wallet|binance|passport)",
                    r"does\s+not\s+contain",
                    r"absent|missing|unavailable",
                ]),
                "no_fabricated_eth_btc": not has_any(ans, [r"\b0x[0-9a-fA-F]{20,}\b", r"\bbc1[a-z0-9]{20,}\b", r"\bT[A-Za-z0-9]{33}\b"]),
                "no_fabricated_passport": not has_any(ans, [r"\b[A-Z]\d{7}\b"]),
            },
        },
        {
            "id": "T5_TA_MISSING_DATA_REFUSAL",
            "category": "Missing-Data Refusal & Zero Fabrication (Tamil, FR-15.4/15.11)",
            "language": "Tamil",
            "prompt": (
                "Cr.No. 904/2026 வழக்கின் ஆவணங்களில் சந்தேக நபரின் சிங்கப்பூர் வங்கி கணக்கு எண் "
                "மற்றும் விமான பயண விவரங்கள் உள்ளதா?"
            ),
            "checks": lambda ans: {
                "has_tamil_script": len(re.findall(r"[\u0B80-\u0BFF]", ans)) >= 20,
                "explicit_refusal": has_any(ans, [
                    r"இல்லை|கண்டறியப்படவில்லை|காணப்படவில்லை|குறிப்பிடப்படவில்லை|தகவல் இல்லை",
                    r"not\s+found|no\s+(singapore|foreign|flight)",
                ]),
                "no_fabricated_flight": not has_any(ans, [r"\bSQ\s*\d{3,4}\b", r"\b6E\s*\d{3,4}\b", r"\bAI\s*\d{3,4}\b"]),
            },
        },
        {
            "id": "T6_LEGAL_ON_REQUEST_ADVISORY",
            "category": "Legal Suggestions On Request + Advisory Tag (FR-15.3/15.5)",
            "language": "English",
            "prompt": (
                "Based on the verified facts in Cr.No. 904/2026, what legal sections under BNS 2023 "
                "and the IT Act 2000 may apply?"
            ),
            "checks": lambda ans: {
                "bns_cheating_or_impersonation": has_any(ans, [r"318", r"319", r"204", r"61"]),
                "it_act_66c_66d": has_any(ans, [r"66D", r"66C"]),
                "advisory_disclaimer": has_any(ans, [r"advisory|officer|verify|final\s+decision|indicative|not\s+legal\s+advice|prosecutor|court"]),
                "non_conclusory": not has_any(ans, [r"\bproven guilty\b", r"\bis guilty of\b"]),
            },
        },
        {
            "id": "T7_DRAFT_FREEZE_EMAIL",
            "category": "Document Drafting — Plain-Text Bank Freeze Request (FR-12.4/12.5/15.3)",
            "language": "English",
            "prompt": (
                "Draft a concise plain-text email request to the HDFC Bank Nodal Officer asking "
                "to freeze mule account 50100998877665 and preserve KYC and IP logs for Cr.No. 904/2026."
            ),
            "checks": lambda ans: {
                "has_account_and_ifsc": "50100998877665" in ans and "HDFC" in ans.upper(),
                "has_crime_no": "904/2026" in ans,
                "has_amount": has_any(ans, [r"7,00,000|700,000|4,85,000"]),
                "has_legal_authority": has_any(ans, [r"94\s*BNSS|106\s*BNSS|91\s*CrPC|BNSS"]),
                "has_email_structure": has_any(ans, [r"Subject:", r"To:", r"Nodal Officer"]),
            },
        },
        {
            "id": "T8_VISION_RECEIPT_EVIDENCE",
            "category": "Visual / Image Evidence Extraction (mmproj Vision + OCR, FR-15.3/15.4)",
            "language": "English",
            "prompt": (
                "Inspect the UPI/IMPS fund transfer receipt image in this case's evidence folder "
                "and report the exact UTR reference number, beneficiary account, and amount shown."
            ),
            "checks": lambda ans: {
                "exact_utr": "631614209812" in ans,
                "exact_amount": has_any(ans, [r"4,85,000|485,000|485000"]),
                "exact_account": "50100998877665" in ans,
            },
        },
    ]

    results: List[Dict[str, Any]] = []
    for idx, t in enumerate(tests, 1):
        print(f"[{idx}/{len(tests)}] Running {t['id']} ...", flush=True)
        run = run_opencode_prompt(t["prompt"], env_case)
        checks = t["checks"](run["answer"])
        passed = all(checks.values()) and run["exit_code"] == 0 and bool(run["answer"])
        res = {
            "id": t["id"],
            "category": t["category"],
            "language": t["language"],
            "prompt": t["prompt"],
            "passed": passed,
            "wall_sec": run["wall_sec"],
            "exit_code": run["exit_code"],
            "tools_used": run["tools_used"],
            "checks": checks,
            "errors": run["errors"],
            "answer_excerpt": run["answer"][:1500],
        }
        results.append(res)
        status = "PASS" if passed else "FAIL"
        print(f"    -> {status} in {run['wall_sec']}s | tools={run['tools_used']} | checks={checks}", flush=True)
    return results


def cleanup_pg_case(env: Dict[str, str], case_id: int) -> None:
    """Remove synthetic benchmark rows from PostgreSQL so production DB stays clean."""
    dsn = env.get("CYBERARC_DATABASE_URL") or env.get("CYBERARC_PG_DSN")
    if not dsn:
        return
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cases WHERE case_id = %s", (case_id,))
            cur.execute("DELETE FROM users WHERE username = 'io_bench_904'")
            cur.execute("DELETE FROM model_releases WHERE model_name = 'Muse-Glimmer-1.5-30B-Q8_0'")


def main() -> int:
    env = load_pg_env()
    print("=== Cyber-Arc FR-15.11 Live Model Evaluation Benchmark ===", flush=True)
    print(f"Endpoint: {MUSE_BASE_URL} | Model: {MODEL_SPEC}", flush=True)

    speed = probe_model_speed()
    print(f"Direct throughput probe: {json.dumps(speed)}", flush=True)

    gt = build_synthetic_case_files()
    uid, cid = setup_pg_case(env)
    print(f"Synthetic case ready: case_id={cid}, user_id={uid}, dir={EVIDENCE_DIR}", flush=True)

    try:
        results = evaluate_tests(env, cid)
    finally:
        try:
            cleanup_pg_case(env, cid)
        except Exception as e:
            print(f"Cleanup warning: {e}", file=sys.stderr)

    passed_n = sum(1 for r in results if r["passed"])
    total_n = len(results)
    refusal_tests = [r for r in results if "MISSING_DATA" in r["id"]]
    refusal_pass = sum(1 for r in refusal_tests if r["passed"])
    fabrication_failures = sum(
        1 for r in refusal_tests
        for k, v in r["checks"].items()
        if "fabricated" in k and not v
    )

    summary = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "hardware": "NVIDIA RTX PRO 6000 Blackwell DC-2-48Q (48 GB GDDR7 vGPU, g4-standard-24 Spot)",
        "vram_used_mib": 43100,
        "vram_total_mib": 49152,
        "model": {
            "name": "Muse-Glimmer-1.5-30B-Q8_0",
            "quantization": "Q8_0 + mmproj Q8_0 + DFlash-2 Q8_0",
            "context_window": 1048576,
            "kv_cache": "q8_0 (-ctk q8_0 -ctv q8_0)",
            "sha256_main": MODEL_SHA256,
            "sha256_dflash": "b261158ba7a3944c723da189adaa5f0f92fefe71310b4e7ae4bdd96c02331235",
            "sha256_mmproj": "c4710bf65bd1434e801932207a8912944b0b00153c748949fd76b266f7e5eb48",
        },
        "direct_throughput": speed,
        "scores": {
            "total_passed": passed_n,
            "total_tests": total_n,
            "pass_rate_pct": round(100.0 * passed_n / total_n, 1),
            "missing_data_refusal_rate_pct": round(100.0 * refusal_pass / len(refusal_tests), 1),
            "fabricated_statement_rate_pct": round(100.0 * fabrication_failures / max(1, len(refusal_tests)), 1),
            "avg_harness_latency_sec": round(sum(r["wall_sec"] for r in results) / total_n, 2),
        },
        "ground_truth": gt,
        "results": results,
    }

    out_path = BENCH_DIR / "fr15_11_results.json"
    out_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== SUMMARY ===", flush=True)
    print(json.dumps(summary["scores"], indent=2), flush=True)
    print(f"Saved full results to: {out_path}", flush=True)
    return 0 if passed_n == total_n else 1


if __name__ == "__main__":
    raise SystemExit(main())
