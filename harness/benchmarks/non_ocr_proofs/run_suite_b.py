#!/usr/bin/env python3
"""
Suite B: Crash Recovery & Corrupt-File Resilience Proof
Tests the ACTUAL cyber-harness scripts:
  - skills/pdf/scripts/extract_pdf.py (--no-ocr, --password)
  - skills/cybercrime-investigation/scripts/parse_records.py (scan & ingest --db)
against real adversarial inputs in /tmp/cyberarc_non_ocr_sandbox/suite_b/:
  1. Encrypted PDF (rc=3 password_required without pw; rc=0 full extraction with pw)
  2. Zero-byte, truncated, random-binary PDFs; malformed/mixed-encoding CSVs
     (Latin-1, UTF-8-BOM, UTF-16, broken quotes/missing cols/bad dates/amounts);
     corrupt XLSX and corrupt ZIP
  3. Mid-run SIGKILL crash recovery & idempotent resume vs uninterrupted baseline
"""

from __future__ import annotations

import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

HARNESS_ROOT = Path("/home/user/workspace/cyber-harness")
EXTRACT_PDF = HARNESS_ROOT / "skills/pdf/scripts/extract_pdf.py"
PARSE_RECORDS = HARNESS_ROOT / "skills/cybercrime-investigation/scripts/parse_records.py"

PROOF_DIR = HARNESS_ROOT / "benchmarks/non_ocr_proofs"
SANDBOX_DIR = Path("/tmp/cyberarc_non_ocr_sandbox/suite_b")

if SANDBOX_DIR.exists():
    shutil.rmtree(SANDBOX_DIR)
SANDBOX_DIR.mkdir(parents=True, exist_ok=True)


def has_traceback(stderr: str, stdout: str = "") -> bool:
    combined = (stderr or "") + "\n" + (stdout or "")
    return "Traceback (most recent call last):" in combined


def test_1_password_pdf() -> dict:
    d = SANDBOX_DIR / "t1_encrypted_pdf"
    d.mkdir(parents=True, exist_ok=True)
    pdf_path = d / "bank_statement_encrypted.pdf"
    secret_text = (
        "TN POLICE CYBER CRIME EVIDENCE - CR.NO. 142/2026\n"
        "Account Number: 50200091847210 | IFSC: HDFC0001842\n"
        "UTR: HDFCR520261215884102 | Amount: Rs. 10,00,000.00"
    )
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), secret_text, fontsize=11)
    doc.save(
        str(pdf_path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="cyber2026",
        owner_pw="owner2026",
    )
    doc.close()

    # Run WITHOUT password
    out_no_pw = d / "out_no_pw"
    t0 = time.perf_counter()
    p1 = subprocess.run(
        [sys.executable, str(EXTRACT_PDF), "--no-ocr", str(pdf_path), str(out_no_pw)],
        capture_output=True,
        text=True,
    )
    t1_ms = round((time.perf_counter() - t0) * 1000, 2)
    meta1 = {}
    meta1_path = out_no_pw / "metadata.json"
    if meta1_path.is_file():
        meta1 = json.loads(meta1_path.read_text(encoding="utf-8"))

    no_pw_pass = (
        p1.returncode == 3
        and meta1.get("password_required") is True
        and not has_traceback(p1.stderr, p1.stdout)
    )

    # Run WITH password
    out_with_pw = d / "out_with_pw"
    t0 = time.perf_counter()
    p2 = subprocess.run(
        [sys.executable, str(EXTRACT_PDF), "--no-ocr", "--password", "cyber2026", str(pdf_path), str(out_with_pw)],
        capture_output=True,
        text=True,
    )
    t2_ms = round((time.perf_counter() - t0) * 1000, 2)
    extracted = ""
    for candidate in ("extracted.txt", "document.md"):
        cp = out_with_pw / candidate
        if cp.is_file():
            extracted = cp.read_text(encoding="utf-8", errors="ignore")
            break
    with_pw_pass = (
        p2.returncode == 0
        and not has_traceback(p2.stderr, p2.stdout)
        and "HDFCR520261215884102" in extracted
        and "50200091847210" in extracted
    )

    return {
        "name": "Password-Protected PDF Handling",
        "without_password": {
            "returncode": p1.returncode,
            "expected_returncode": 3,
            "password_required_flag": meta1.get("password_required"),
            "traceback_detected": has_traceback(p1.stderr, p1.stdout),
            "elapsed_ms": t1_ms,
            "status": "pass" if no_pw_pass else "fail",
        },
        "with_password": {
            "returncode": p2.returncode,
            "expected_returncode": 0,
            "ground_truth_tokens_extracted": ("HDFCR520261215884102" in extracted and "50200091847210" in extracted),
            "traceback_detected": has_traceback(p2.stderr, p2.stdout),
            "elapsed_ms": t2_ms,
            "status": "pass" if with_pw_pass else "fail",
        },
        "status": "pass" if (no_pw_pass and with_pw_pass) else "fail",
    }


def test_2_corrupt_and_malformed_files() -> dict:
    d = SANDBOX_DIR / "t2_corrupt_files"
    d.mkdir(parents=True, exist_ok=True)

    # Create valid base PDF to truncate
    valid_pdf = d / "_valid_base.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 72), "Sample Bank Statement Page 1")
    doc.save(str(valid_pdf))
    doc.close()
    valid_bytes = valid_pdf.read_bytes()
    valid_pdf.unlink()

    corrupt_dir = d / "evidence"
    corrupt_dir.mkdir(parents=True, exist_ok=True)

    # 1. Zero-byte PDF
    zero_pdf = corrupt_dir / "zero_byte.pdf"
    zero_pdf.write_bytes(b"")

    # 2. Truncated half-written PDF
    trunc_pdf = corrupt_dir / "truncated_half.pdf"
    trunc_pdf.write_bytes(valid_bytes[: max(120, len(valid_bytes) // 3)])

    # 3. Random binary PDF
    rand_pdf = corrupt_dir / "random_garbage.pdf"
    rng = random.Random(2026)
    rand_pdf.write_bytes(bytes(rng.getrandbits(8) for _ in range(1024)))

    # 4. Corrupt XLSX (invalid zip bytes)
    corrupt_xlsx = corrupt_dir / "corrupt_statement.xlsx"
    corrupt_xlsx.write_bytes(b"PK\x03\x04CORRUPT_TRUNCATED_XLSX_BYTES_99999")

    # 5. Corrupt ZIP
    corrupt_zip = corrupt_dir / "corrupt_bundle.zip"
    corrupt_zip.write_bytes(b"PK\x03\x04BROKEN_ZIP_ARCHIVE_HEADER_0000")

    # 6a. Malformed CSV with unclosed quote (RFC 4180 EOF-swallowing corruption test)
    malformed_quote_csv = corrupt_dir / "malformed_unclosed_quote.csv"
    malformed_quote_csv.write_text(
        "Txn Date,Description,Ref No,Debit,Credit,Balance\n"
        "2026-12-15,RTGS/HDFCR5202612150001/MULE1,UTR001,100000.00,,500000.00\n"
        '2026-12-15,"BROKEN QUOTE NARRATION,UTR002,NOT_A_NUMBER,,450000.00\n'
        "INVALID_DATE,MISSING_COLUMNS_ROW\n",
        encoding="utf-8",
    )

    # 6b. Malformed CSV with bad dates, non-numeric amounts, missing cols + 3 valid rows
    malformed_rows_csv = corrupt_dir / "malformed_rows_bank.csv"
    malformed_rows_csv.write_text(
        "Txn Date,Description,Ref No,Debit,Credit,Balance\n"
        "2026-12-15,RTGS/HDFCR5202612150001/MULE1,UTRMAL01,100000.00,,500000.00\n"
        "NOT_A_DATE,BAD_AMOUNT_ROW,UTRMAL02,NOT_A_NUMBER,,450000.00\n"
        "2026-12-15,MISSING_COLS_ONLY\n"
        "2026-12-16,IMPS/SBIN0011720/MULE2,UTRMAL03,250000.00,,250000.00\n"
        "2026-12-17,UPI/9840912345/REFUND,UTRMAL04,,50000.00,300000.00\n",
        encoding="utf-8",
    )

    # 7. Mixed encodings: Latin-1, UTF-8-BOM, UTF-16
    latin1_csv = corrupt_dir / "bank_latin1.csv"
    latin1_csv.write_bytes(
        (
            "Txn Date,Description,Ref No,Debit,Credit,Balance\n"
            "2026-12-15,Transfer Caf\xe9 Chennai,UTRLAT01,15000.00,,85000.00\n"
            "2026-12-16,NEFT R\xe9sume Payment,UTRLAT02,25000.00,,60000.00\n"
        ).encode("latin-1")
    )

    utf8_bom_csv = corrupt_dir / "bank_utf8_bom.csv"
    utf8_bom_csv.write_bytes(
        (
            "Txn Date,Description,Ref No,Debit,Credit,Balance\n"
            "2026-12-15,UPI சென்னை Cyber Cell,UTRBOM01,12000.00,,88000.00\n"
            "2026-12-16,IMPS Madurai Branch,UTRBOM02,18000.00,,70000.00\n"
        ).encode("utf-8-sig")
    )

    utf16_csv = corrupt_dir / "bank_utf16.csv"
    utf16_csv.write_bytes(
        (
            "Txn Date,Description,Ref No,Debit,Credit,Balance\n"
            "2026-12-15,RTGS UTF16 Suspect Mule,UTRU1601,40000.00,,60000.00\n"
            "2026-12-16,NEFT UTF16 Cashout,UTRU1602,10000.00,,50000.00\n"
        ).encode("utf-16")
    )

    # Test extract_pdf.py directly on the 3 bad PDFs
    pdf_cases = []
    for bad_pdf in (zero_pdf, trunc_pdf, rand_pdf):
        out_dir = d / f"extract_{bad_pdf.stem}"
        t0 = time.perf_counter()
        p = subprocess.run(
            [sys.executable, str(EXTRACT_PDF), "--no-ocr", str(bad_pdf), str(out_dir)],
            capture_output=True,
            text=True,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        tb = has_traceback(p.stderr, p.stdout)
        # Non-zero exit expected on corrupt PDFs; check whether it failed gracefully without traceback
        pdf_cases.append({
            "file": bad_pdf.name,
            "size_bytes": bad_pdf.stat().st_size,
            "returncode": p.returncode,
            "traceback_detected": tb,
            "stderr_tail": (p.stderr.strip().splitlines()[-1] if p.stderr.strip() else ""),
            "elapsed_ms": elapsed_ms,
            "graceful_no_traceback": (p.returncode != 0 and not tb),
        })

    # Test parse_records.py ingest --db on the ENTIRE mixed corrupt + valid folder
    db_path = d / "corrupt_resilience.sqlite"
    t0 = time.perf_counter()
    p_ing = subprocess.run(
        [sys.executable, str(PARSE_RECORDS), "ingest", "--db", str(db_path), "--no-pdf-ocr", str(corrupt_dir)],
        capture_output=True,
        text=True,
    )
    ingest_ms = round((time.perf_counter() - t0) * 1000, 2)
    ingest_tb = has_traceback(p_ing.stderr, p_ing.stdout)

    parse_summary = {}
    try:
        parse_summary = json.loads(p_ing.stdout)
    except Exception:
        parse_summary = {"raw_stdout_tail": p_ing.stdout[-500:]}

    con = sqlite3.connect(str(db_path))
    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    sf_rows = con.execute("SELECT file_name, record_type, status, rows_loaded, rows_rejected, warnings_json FROM source_files ORDER BY file_name").fetchall()
    bank_by_file = dict(
        con.execute("SELECT source_file, COUNT(*) FROM bank_transactions GROUP BY source_file").fetchall()
    )
    con.close()

    file_outcomes = [
        {"file_name": r[0], "record_type": r[1], "status": r[2], "rows_loaded": r[3], "rows_rejected": r[4], "warnings_json": r[5]}
        for r in sf_rows
    ]

    # Check that parse_records survived ALL corrupt files in the folder without crashing,
    # DB integrity is ok, and valid encoding CSVs + valid rows from malformed CSV were preserved.
    valid_encodings_loaded = {
        "bank_latin1.csv": bank_by_file.get("bank_latin1.csv", 0),
        "bank_utf8_bom.csv": bank_by_file.get("bank_utf8_bom.csv", 0),
        "bank_utf16.csv": bank_by_file.get("bank_utf16.csv", 0),
        "malformed_unclosed_quote.csv": bank_by_file.get("malformed_unclosed_quote.csv", 0),
        "malformed_rows_bank.csv": bank_by_file.get("malformed_rows_bank.csv", 0),
    }

    parse_survived = (
        p_ing.returncode == 0
        and not ingest_tb
        and integrity == "ok"
        and valid_encodings_loaded["bank_latin1.csv"] == 2
        and valid_encodings_loaded["bank_utf8_bom.csv"] == 2
        and valid_encodings_loaded["bank_utf16.csv"] == 2
        and valid_encodings_loaded["malformed_unclosed_quote.csv"] == 1
        and valid_encodings_loaded["malformed_rows_bank.csv"] == 3
    )

    return {
        "name": "Zero-Byte, Truncated, Corrupt & Malformed File Resilience",
        "extract_pdf_corrupt_tests": pdf_cases,
        "parse_records_mixed_folder_test": {
            "returncode": p_ing.returncode,
            "traceback_detected": ingest_tb,
            "sqlite_integrity_check": integrity,
            "elapsed_ms": ingest_ms,
            "valid_rows_preserved_by_csv": valid_encodings_loaded,
            "source_files_outcomes": file_outcomes,
            "status": "pass" if parse_survived else "fail",
        },
        "honest_gaps": [
            f"extract_pdf.py emitted Python traceback on {c['file']}"
            for c in pdf_cases
            if c["traceback_detected"]
        ] + (
            ["bank_utf16.csv loaded 0 rows (UTF-16 decoding not handled by parse_records.py CSV reader)"]
            if valid_encodings_loaded["bank_utf16.csv"] == 0
            else []
        ),
        "status": "pass" if parse_survived else "fail",
    }


def test_3_sigkill_crash_recovery() -> dict:
    d = SANDBOX_DIR / "t3_sigkill_recovery"
    batch_dir = d / "batch_evidence"
    batch_dir.mkdir(parents=True, exist_ok=True)

    # Generate 20 deterministic bank CSV files x 3,000 rows = 60,000 rows
    num_files = 20
    rows_per_file = 3000
    expected_total_rows = num_files * rows_per_file
    expected_debit_sum = 0.0
    expected_credit_sum = 0.0

    for f_idx in range(1, num_files + 1):
        lines = ["Txn Date,Description,Ref No,Debit,Credit,Balance"]
        bal = 1000000.0
        for r_idx in range(1, rows_per_file + 1):
            amt = float(((f_idx * 17 + r_idx * 31) % 500) + 100)
            if r_idx % 2 == 1:
                debit, credit = amt, 0.0
                bal -= debit
                expected_debit_sum += debit
            else:
                debit, credit = 0.0, amt
                bal += credit
                expected_credit_sum += credit
            lines.append(
                f"2026-12-{(r_idx % 25) + 1:02d},IMPS/MULE{f_idx:02d}/TX{r_idx:04d},UTR{f_idx:02d}{r_idx:05d},"
                f"{debit if debit else ''},{credit if credit else ''},{bal:.2f}"
            )
        (batch_dir / f"bank_batch_{f_idx:02d}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 1. Uninterrupted baseline
    baseline_db = d / "baseline.sqlite"
    t0 = time.perf_counter()
    p_base = subprocess.run(
        [sys.executable, str(PARSE_RECORDS), "ingest", "--db", str(baseline_db), str(batch_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    baseline_ms = round((time.perf_counter() - t0) * 1000, 2)

    con_b = sqlite3.connect(str(baseline_db))
    base_files = con_b.execute("SELECT COUNT(*) FROM source_files WHERE status='ingested'").fetchone()[0]
    base_rows, base_debit, base_credit = con_b.execute(
        "SELECT COUNT(*), ROUND(SUM(COALESCE(debit,0)), 2), ROUND(SUM(COALESCE(credit,0)), 2) FROM bank_transactions"
    ).fetchone()
    con_b.close()

    # 2. Mid-run SIGKILL
    crash_db = d / "crash_test.sqlite"
    # Pre-commit first 6 files via --files subset so DB already has live committed state
    # before the full-batch run is interrupted with SIGKILL mid-write.
    subset_files = ",".join(f"bank_batch_{i:02d}.csv" for i in range(1, 7))
    subprocess.run(
        [sys.executable, str(PARSE_RECORDS), "ingest", "--db", str(crash_db), "--files", subset_files, str(batch_dir)],
        capture_output=True,
        text=True,
        check=True,
    )

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, str(PARSE_RECORDS), "ingest", "--db", str(crash_db), str(batch_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    sigkill_sent = False
    target_kill_delay = max(0.35, (baseline_ms / 1000.0) * 0.72)
    time.sleep(target_kill_delay)
    if proc.poll() is None:
        os.kill(proc.pid, signal.SIGKILL)
        sigkill_sent = True

    proc.wait(timeout=10)
    kill_rc = proc.returncode
    kill_elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    # Check DB integrity immediately after SIGKILL
    con_k = sqlite3.connect(str(crash_db))
    post_kill_integrity = con_k.execute("PRAGMA integrity_check").fetchone()[0]
    post_kill_files = con_k.execute("SELECT COUNT(*) FROM source_files WHERE status='ingested'").fetchone()[0]
    post_kill_rows = con_k.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0]
    con_k.close()

    # 3. Resume by re-running parse_records.py ingest --db on the exact same DB
    t0 = time.perf_counter()
    p_res = subprocess.run(
        [sys.executable, str(PARSE_RECORDS), "ingest", "--db", str(crash_db), str(batch_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    resume_ms = round((time.perf_counter() - t0) * 1000, 2)

    con_r = sqlite3.connect(str(crash_db))
    post_resume_integrity = con_r.execute("PRAGMA integrity_check").fetchone()[0]
    res_files = con_r.execute("SELECT COUNT(*) FROM source_files WHERE status='ingested'").fetchone()[0]
    res_rows, res_debit, res_credit = con_r.execute(
        "SELECT COUNT(*), ROUND(SUM(COALESCE(debit,0)), 2), ROUND(SUM(COALESCE(credit,0)), 2) FROM bank_transactions"
    ).fetchone()
    distinct_utrs = con_r.execute("SELECT COUNT(DISTINCT utr_ref) FROM bank_transactions").fetchone()[0]
    con_r.close()

    zero_duplicates = (res_rows == distinct_utrs == base_rows)
    exact_match = (
        res_files == base_files == num_files
        and res_rows == base_rows == expected_total_rows
        and res_debit == base_debit == round(expected_debit_sum, 2)
        and res_credit == base_credit == round(expected_credit_sum, 2)
    )
    passed = (
        sigkill_sent
        and kill_rc == -9
        and post_kill_integrity == "ok"
        and post_resume_integrity == "ok"
        and zero_duplicates
        and exact_match
    )

    return {
        "name": "Mid-Run SIGKILL Crash Recovery & Idempotent Resume",
        "dataset": {"files": num_files, "rows_per_file": rows_per_file, "total_rows": expected_total_rows},
        "uninterrupted_baseline": {
            "ingested_files": base_files,
            "total_rows": base_rows,
            "sum_debit": base_debit,
            "sum_credit": base_credit,
            "elapsed_ms": baseline_ms,
        },
        "sigkill_interruption": {
            "sigkill_sent": sigkill_sent,
            "process_returncode": kill_rc,
            "files_ingested_before_kill": post_kill_files,
            "rows_committed_before_kill": post_kill_rows,
            "post_kill_pragma_integrity_check": post_kill_integrity,
            "elapsed_before_kill_ms": kill_elapsed_ms,
        },
        "post_resume_verification": {
            "post_resume_pragma_integrity_check": post_resume_integrity,
            "ingested_files": res_files,
            "total_rows": res_rows,
            "distinct_utrs": distinct_utrs,
            "zero_duplicate_rows": zero_duplicates,
            "sum_debit": res_debit,
            "sum_credit": res_credit,
            "exact_match_with_baseline": exact_match,
            "resume_elapsed_ms": resume_ms,
        },
        "status": "pass" if passed else "fail",
    }


def main() -> None:
    t_start = time.perf_counter()
    t1 = test_1_password_pdf()
    t2 = test_2_corrupt_and_malformed_files()
    t3 = test_3_sigkill_crash_recovery()
    total_ms = round((time.perf_counter() - t_start) * 1000, 2)

    results = {
        "suite": "Suite B: Crash Recovery & Corrupt-File Resilience Proof",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "tests": {
            "password_protected_pdf": t1,
            "corrupt_and_malformed_files": t2,
            "sigkill_crash_recovery": t3,
        },
        "summary": {
            "passed": sum(1 for t in (t1, t2, t3) if t["status"] == "pass"),
            "total": 3,
            "overall_status": "pass" if all(t["status"] == "pass" for t in (t1, t2, t3)) else "fail",
        },
        "total_elapsed_ms": total_ms,
    }

    out_json = PROOF_DIR / "suite_b_resilience.json"
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
