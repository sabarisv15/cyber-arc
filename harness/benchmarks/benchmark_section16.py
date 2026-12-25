#!/usr/bin/env python3
"""
Cyber-Arc Section 16 Performance Benchmark (Repeatable, Offline, Synthetic Data)
================================================================================
Validates Section 16 Performance requirements from Agentic-AI-for-Cybercrime-Investigation.pdf:
  1. Parse & ingest a 100,000-row telecom CDR file into local PostgreSQL within a few minutes.
  2. Answer structured investigative queries within seconds under realistic case load
     (100,000 CDR rows + 5,000 Bank rows + 200 CAF rows + bilingual text memo + 2nd case).

All generated records are 100% synthetic (FR-15.7) using deterministic RNG seed 2026.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import platform
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
HARNESS_ROOT = SCRIPT_DIR.parent
SCRIPTS_DIR = HARNESS_ROOT / "skills" / "cybercrime-investigation" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import analyze_case  # noqa: E402
import cyber_db  # noqa: E402
import parse_records  # noqa: E402


def generate_synthetic_cdr(path: Path, total_rows: int = 100_000, malformed_rows: int = 500, seed: int = 2026) -> Dict[str, Any]:
    rng = random.Random(seed)
    phones = [f"9{rng.randint(100000000, 999999999)}" for _ in range(400)]
    hot_suspect = phones[0]
    victim = phones[1]
    imeis = [f"35{rng.randint(1000000000000, 9999999999999)}" for _ in range(250)]
    imsis = [f"40445{rng.randint(1000000000, 9999999999)}" for _ in range(400)]
    cells = [f"404-45-{100 + (i // 10)}-{200 + (i % 10)}" for i in range(40)]
    call_types = ["OUT", "IN", "SMS-OUT", "SMS-IN"]
    operators = ["Airtel", "Jio", "Vi", "BSNL"]
    base_dt = dt.datetime(2026, 2, 1, 0, 0, 0)

    valid_rows = total_rows - malformed_rows
    malformed_indices = set(rng.sample(range(total_rows), malformed_rows)) if malformed_rows > 0 else set()

    t0 = time.perf_counter()
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([
            "Calling Number", "Called Number", "Date", "Time", "Duration",
            "Call Type", "IMEI", "IMSI", "First Cell ID", "Last Cell ID",
            "Operator", "Circle",
        ])
        for idx in range(total_rows):
            if idx in malformed_indices:
                # Intentionally invalid date/duration to exercise FR-5.4 rejection logging
                w.writerow(["", "", "99/99/9999", "99:99:99", "-5", "OUT", "BADIMEI", "", "", "", "Airtel", "Tamil Nadu"])
                continue
            if idx % 25 == 0:
                a_idx = 0
                b_idx = rng.randint(1, 25)
            else:
                a_idx = rng.randint(0, 399)
                b_idx = rng.randint(0, 399)
                if b_idx == a_idx:
                    b_idx = (b_idx + 1) % 400
            a_num = phones[a_idx]
            b_num = phones[b_idx]
            # Mix realistic formatting (+91, 91, plain 10-digit)
            mod = idx % 10
            if mod == 0:
                a_num_fmt = f"+91-{a_num}"
            elif mod == 1:
                a_num_fmt = f"91{a_num}"
            else:
                a_num_fmt = a_num
            call_dt = base_dt + dt.timedelta(seconds=rng.randint(0, 30 * 86400 - 1))
            dur = rng.randint(0, 900) if (idx % 4 != 3) else 0
            c_type = call_types[idx % 4]
            imei = imeis[a_idx % 250]
            imsi = imsis[a_idx]
            c1 = cells[idx % 40]
            c2 = cells[(idx + 3) % 40]
            w.writerow([
                a_num_fmt,
                b_num,
                call_dt.strftime("%Y-%m-%d"),
                call_dt.strftime("%H:%M:%S"),
                dur,
                c_type,
                imei,
                imsi,
                c1,
                c2,
                operators[a_idx % 4],
                "Tamil Nadu",
            ])
    gen_sec = time.perf_counter() - t0
    return {
        "file_path": str(path),
        "file_size_mb": round(path.stat().st_size / (1024 * 1024), 2),
        "total_rows": total_rows,
        "expected_valid_rows": valid_rows,
        "expected_malformed_rows": malformed_rows,
        "generation_sec": round(gen_sec, 3),
        "hot_suspect_phone": hot_suspect,
        "victim_phone": victim,
        "shared_phones": phones[:5],
        "shared_imeis": imeis[:3],
    }


def generate_companion_files(ev_dir: Path, meta: Dict[str, Any], seed: int = 2026) -> Dict[str, Any]:
    rng = random.Random(seed + 1)
    phones = meta["shared_phones"] + [f"9{rng.randint(100000000, 999999999)}" for _ in range(195)]
    imeis = meta["shared_imeis"] + [f"35{rng.randint(1000000000000, 9999999999999)}" for _ in range(197)]

    # 1. CAF 200 rows
    caf_path = ev_dir / "caf_200.csv"
    with caf_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Mobile Number", "Subscriber Name", "Father Name", "DOB", "Address", "ID Type", "ID Number", "IMEI", "Operator", "Circle"])
        for i in range(200):
            w.writerow([
                phones[i],
                f"Synthetic Person {i+1:03d}",
                f"Guardian {i+1:03d}",
                f"198{i%10}-0{(i%9)+1}-1{(i%9)}",
                f"{10+i} Mount Road Chennai 600002",
                "Aadhaar",
                f"4000 5000 {1000+i}",
                imeis[i],
                "Airtel",
                "Tamil Nadu",
            ])

    # 2. Bank 5,000 rows
    bank_path = ev_dir / "bank_5k.csv"
    accounts = [f"50100999{i:06d}" for i in range(25)]
    base_dt = dt.datetime(2026, 2, 1, 9, 0, 0)
    balance = 1000000.0
    with bank_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Account No", "IFSC", "Txn Date", "Narration", "Debit", "Credit", "Balance", "UTR"])
        for i in range(5000):
            acct = accounts[i % 25]
            cp_acct = accounts[(i + 1) % 25]
            txn_dt = base_dt + dt.timedelta(minutes=i * 8)
            amt = float(rng.choice([5000, 10000, 25000, 49500, 99000, 150000]))
            if i % 2 == 0:
                debit, credit = 0.0, amt
                balance += amt
                narr = f"UPI/CR/{phones[i % 20]}@okbank/FROM {cp_acct}/REF {phones[0]}"
            else:
                debit, credit = amt, 0.0
                balance = max(0.0, balance - amt)
                narr = f"IMPS/DR/TO {cp_acct}/MULE LAYER {(i % 3) + 1}/MOB {phones[i % 10]}"
            w.writerow([
                acct,
                "HDFC0000123",
                txn_dt.strftime("%Y-%m-%d %H:%M:%S"),
                narr,
                f"{debit:.2f}",
                f"{credit:.2f}",
                f"{balance:.2f}",
                f"UTRBENCH{i:08d}",
            ])

    # 3. Bilingual English + Tamil investigation memo for GIN full-text search
    memo_path = ev_dir / "field_memo_bilingual.txt"
    memo_path.write_text(
        f"CYBER CRIME FIELD MEMO - SYNTHETIC BENCHMARK CASE\n"
        f"Suspect mobile {meta['hot_suspect_phone']} used mule account {accounts[0]} for digital arrest extortion.\n"
        f"தமிழ் குறிப்பு: சந்தேக நபர் செல்போன் எண் {meta['hot_suspect_phone']} மூலம் வங்கி கணக்கு {accounts[0]} இல் மோசடி பணப்பரிமாற்றம் நடைபெற்றது.\n"
        f"CCTV spotted white scooter TN01AB1234 near Anna Salai ATM at 02:15 AM.\n",
        encoding="utf-8",
    )

    return {
        "caf_rows": 200,
        "bank_rows": 5000,
        "primary_account": accounts[0],
        "memo_file": memo_path.name,
    }


def generate_case2_cdr(ev_dir: Path, meta: Dict[str, Any]) -> None:
    p = ev_dir / "case2_cdr.csv"
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Calling Number", "Called Number", "Date", "Time", "Duration", "Call Type", "IMEI"])
        for i in range(100):
            w.writerow([
                meta["shared_phones"][i % 5],
                f"98888{i:05d}",
                "2026-02-20",
                f"{(i % 24):02d}:15:00",
                120,
                "OUT",
                meta["shared_imeis"][i % 3],
            ])


def time_fn(label: str, fn) -> Dict[str, Any]:
    t0 = time.perf_counter()
    res = fn()
    dt_cold = time.perf_counter() - t0
    t1 = time.perf_counter()
    _ = fn()
    dt_warm = time.perf_counter() - t1
    return {
        "query": label,
        "cold_sec": round(dt_cold, 3),
        "cold_ms": round(dt_cold * 1000, 1),
        "warm_sec": round(dt_warm, 3),
        "warm_ms": round(dt_warm * 1000, 1),
        "result_meta": res,
    }


def run_benchmark(cdr_rows: int = 100_000, malformed_rows: int = 500, pg_dsn: str | None = None) -> Dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="cyberarc_sec16_bench_"))
    try:
        ev_cdr_only = tmp / "case1_cdr_only"
        ev_cdr_only.mkdir()
        ev_companion = tmp / "case1_companion"
        ev_companion.mkdir()
        ev_case2 = tmp / "case2_evidence"
        ev_case2.mkdir()
        out_root = tmp / "outputs"
        os.environ["CYBERARC_OUTPUT_ROOT"] = str(out_root)
        cyber_db.DEFAULT_OUTPUT_ROOT = out_root

        cdr_meta = generate_synthetic_cdr(ev_cdr_only / "cdr_100k.csv", total_rows=cdr_rows, malformed_rows=malformed_rows)
        comp_meta = generate_companion_files(ev_companion, cdr_meta)
        generate_case2_cdr(ev_case2, cdr_meta)

        with cyber_db.connect_pg(pg_dsn) as con:
            cyber_db.create_user(con, "bench_io", "BenchPass#2026", "IO", full_name="Inspector Benchmark", station="CCB Chennai", district="Chennai")
            c1 = cyber_db.create_case(con, "bench_io", "Cr.No. BENCH-100K/2026", str(ev_cdr_only), incident_date="2026-02-01", station="CCB Chennai", district="Chennai", description="Section 16 synthetic performance benchmark")
            cid1 = int(c1["case_id"])
            c2 = cyber_db.create_case(con, "bench_io", "Cr.No. BENCH-XC/2026", str(ev_case2), incident_date="2026-02-20", station="CCB Chennai", district="Chennai", description="Cross-case synthetic benchmark")
            cid2 = int(c2["case_id"])

        # === PHASE 1: Pure 100,000-row CDR Ingestion Timing ===
        t_ing0 = time.perf_counter()
        ing_cdr = parse_records.ingest_records(ev_cdr_only, None, allow_ocr=False, case_id=cid1, pg_dsn=pg_dsn, username="bench_io")
        t_ing_cdr = time.perf_counter() - t_ing0

        # Ingest companion CAF + 5,000 Bank + Bilingual Memo into Case 1, and 100-row CDR into Case 2
        t_comp0 = time.perf_counter()
        ing_comp = parse_records.ingest_records(ev_companion, None, allow_ocr=False, case_id=cid1, pg_dsn=pg_dsn, username="bench_io")
        t_ing_comp = time.perf_counter() - t_comp0
        _ = parse_records.ingest_records(ev_case2, None, allow_ocr=False, case_id=cid2, pg_dsn=pg_dsn, username="bench_io")

        # Verify actual PostgreSQL row counts + run ANALYZE so planner stats reflect 100k rows
        with cyber_db.connect_pg(pg_dsn) as con:
            with con.cursor() as cur:
                cur.execute("ANALYZE cdr_records, bank_transactions, caf_records, evidence_documents, rejected_rows")
                cur.execute("SELECT COUNT(*) AS cnt FROM cdr_records WHERE case_id = %s", (cid1,))
                db_cdr = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM rejected_rows WHERE case_id = %s", (cid1,))
                db_rej = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM bank_transactions WHERE case_id = %s", (cid1,))
                db_bank = int(cur.fetchone()["cnt"])
                cur.execute("SELECT COUNT(*) AS cnt FROM caf_records WHERE case_id = %s", (cid1,))
                db_caf = int(cur.fetchone()["cnt"])
            con.commit()

        # === PHASE 2: Structured Query Latency under 100k CDR + 5k Bank Load ===
        queries: List[Dict[str, Any]] = []

        queries.append(time_fn("1. Full Case Summary (100k CDR + 5k Bank + 200 CAF)", lambda: (
            lambda r: {"cdr_total": r.get("counts", {}).get("cdr_records"), "bank_total": r.get("counts", {}).get("bank_transactions"), "top_contacts": len(r.get("cdr", {}).get("top_contacts", []))}
        )(analyze_case.build_case_summary(None, top_n=10, window_mins=30, case_id=cid1, pg_dsn=pg_dsn))))

        queries.append(time_fn("2. Entity 360 Profile (Hot Suspect Mobile)", lambda: (
            lambda r: {"cdr_hits": r.get("cdr_summary", {}).get("total_calls"), "caf_hits": len(r.get("caf_records", [])), "bank_hits": len(r.get("bank_transactions", []))}
        )(analyze_case.build_entity_profile(None, cdr_meta["hot_suspect_phone"], limit=25, case_id=cid1, pg_dsn=pg_dsn))))

        def _run_correlate():
            con = analyze_case._open_db(None, case_id=cid1, pg_dsn=pg_dsn)
            try:
                rows, stats = analyze_case._correlate_cdr_and_bank(con, window_mins=30, limit=100, max_per_txn=5, return_stats=True)
                return {"matches": len(rows), "txns_matched": stats.get("distinct_txns_matched", 0)}
            finally:
                con.close()

        queries.append(time_fn("3. CDR <-> Bank 30-Min Window Correlation (100k x 5k)", _run_correlate))

        def _run_fts_en():
            con = analyze_case._open_db(None, case_id=cid1, pg_dsn=pg_dsn)
            try:
                rows = analyze_case._search_evidence_documents(con, "TN01AB1234", limit=20)
                return {"hits": len(rows)}
            finally:
                con.close()

        queries.append(time_fn("4. Full-Text Search (English Vehicle Reg, PG GIN)", _run_fts_en))

        def _run_fts_ta():
            con = analyze_case._open_db(None, case_id=cid1, pg_dsn=pg_dsn)
            try:
                rows = analyze_case._search_evidence_documents(con, "மோசடி", limit=20)
                return {"hits": len(rows)}
            finally:
                con.close()

        queries.append(time_fn("5. Full-Text Search (Tamil Keyword, PG GIN)", _run_fts_ta))

        def _run_cross_case():
            with cyber_db.connect_pg(pg_dsn) as con:
                xc = cyber_db.cross_case_match(con, owner_username="bench_io", case_id=cid1, limit=50)
                return {"linked_entities": len(xc.get("links", []))}

        queries.append(time_fn("6. Cross-Case Entity Matching (FR-2.4)", _run_cross_case))

        def _run_night_agg():
            with cyber_db.connect_pg(pg_dsn) as con:
                with con.cursor() as cur:
                    cur.execute(
                        """
                        SELECT calling_norm, COUNT(*) AS night_calls, COALESCE(SUM(duration_sec), 0) AS total_sec
                        FROM cdr_records
                        WHERE case_id = %s AND SUBSTRING(call_datetime FROM 12 FOR 2) IN ('00','01','02','03','04')
                        GROUP BY calling_norm
                        ORDER BY night_calls DESC
                        LIMIT 10
                        """,
                        (cid1,),
                    )
                    rows = cur.fetchall()
                    return {"top_night_callers": len(rows), "max_calls": int(rows[0]["night_calls"]) if rows else 0}

        queries.append(time_fn("7. Direct SQL Night-Call Aggregation (100k CDR)", _run_night_agg))

        cdr_rows_per_sec = round(cdr_rows / t_ing_cdr, 1) if t_ing_cdr > 0 else 0.0
        cdr_pass = t_ing_cdr <= 180.0
        max_warm_sec = max(q["warm_sec"] for q in queries)
        max_cold_sec = max(q["cold_sec"] for q in queries)
        query_pass = max_warm_sec <= 5.0

        return {
            "benchmark": "Cyber-Arc Section 16 Performance Benchmark",
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "environment": {
                "os": platform.platform(),
                "python": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "database": "PostgreSQL (local loopback)",
            },
            "phase1_cdr_100k_ingestion": {
                "cdr_file_rows": cdr_rows,
                "cdr_file_size_mb": cdr_meta["file_size_mb"],
                "db_cdr_inserted": db_cdr,
                "db_rejected_rows": db_rej,
                "elapsed_sec": round(t_ing_cdr, 3),
                "throughput_rows_per_sec": cdr_rows_per_sec,
                "job_status": ing_cdr.get("job_status"),
                "target": "<= 180s (a few minutes)",
                "passed": cdr_pass,
            },
            "companion_dataset": {
                "db_bank_inserted": db_bank,
                "db_caf_inserted": db_caf,
                "companion_ingest_sec": round(t_ing_comp, 3),
                "companion_job_status": ing_comp.get("job_status"),
            },
            "phase2_structured_queries": queries,
            "summary": {
                "cdr_100k_parse_sec": round(t_ing_cdr, 3),
                "max_query_cold_sec": max_cold_sec,
                "max_query_warm_sec": max_warm_sec,
                "overall_passed": bool(cdr_pass and query_pass),
            },
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Cyber-Arc Section 16 Performance Benchmark")
    ap.add_argument("--rows", type=int, default=100_000, help="CDR row count (default 100000)")
    ap.add_argument("--malformed", type=int, default=500, help="Malformed CDR rows (default 500)")
    ap.add_argument("--pg-dsn", default=None, help="Optional PostgreSQL DSN")
    ap.add_argument("--output-json", default=None, help="Optional path to write JSON results")
    args = ap.parse_args()

    res = run_benchmark(cdr_rows=args.rows, malformed_rows=args.malformed, pg_dsn=args.pg_dsn)
    out = json.dumps(res, indent=2, ensure_ascii=False)
    if args.output_json:
        Path(args.output_json).write_text(out + "\n", encoding="utf-8")
    print(out)
    return 0 if res["summary"]["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
