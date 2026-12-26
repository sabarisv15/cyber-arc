# Cyber-Arc — Section 16 High-Scale CDR Ingestion, Query Latency, and Independent-Judge Verification Benchmark

**Document Purpose:** Supporting technical benchmark for TN Police Hackathon 2026 — Problem Statement 1 (Agentic AI for Cybercrime Investigation), covering **Section 16 (Performance)**, **FR-5.1 (CDR Parsing with Metadata Headers)**, **FR-5.5 (Row-Level Provenance)**, and **FR-5.6 (Rejected-Row Reporting)**.

**Benchmark Date:** December 26, 2026
**Database Engines Tested:** Local PostgreSQL 18.7 (primary production backend) and local SQLite (lightweight mode)
**Telecom Format Reference Standards:**
- Department of Telecommunications (DoT), Ministry of Communications, Government of India — Call Data Records (CDR) Format with 22 Fields: https://www.dot.gov.in/static/uploads/2025/07/769a0c2a15b6a8e0f90a61fab550fc88.pdf
- Department of Telecommunications (DoT), Government of India — Revised Guidelines for Other Service Providers (OSPs): https://www.dot.gov.in/static/uploads/2025/08/4e6e21029dc45f42b4e1e57e6300fa72.pdf

---

## 1. Executive Summary

Section 16 of the Problem Statement mandates that the system parse a **100,000-row (1 Lakh) CDR file within a few minutes** and answer **structured queries within seconds** under normal load, while **FR-5.1 / FR-5.5 / FR-5.6** require handling diverse telecom layouts, metadata headers above the column row, exact row-level provenance, and transparent rejection reporting without silently dropping malformed rows.

Cyber-Arc was stress-tested across **7 progressive scales from 1.05 Lakh (105,000) up to 50 Lakh (5,000,000) rows — 50x the mandatory requirement** — spanning Indian telecom CSV, tab-separated (TSV), and native Excel (`.xlsx`) layouts with operator metadata headers, mixed phone prefixes (`+91` / `91`), split date and time columns, and diverse duration representations (`seconds`, `MM:SS`, `HH:MM:SS`, and unit text such as `2m 10s`).

- **1.1 Lakh – 2.0 Lakh CSV CDR ingestion:** **5.75 – 9.88 seconds** (more than 20x faster than the multi-minute requirement)
- **1.05 Lakh native Excel (`.xlsx`) streaming ingestion:** **25.35 seconds** at **95.9 MB peak RAM**
- **10 Lakh (1 Million) PostgreSQL 18.7 ingestion:** **74.64 seconds** (~1.2 minutes) at **178.5 MB peak RAM**
- **50 Lakh (5 Million, 602.8 MB single file) PostgreSQL 18.7 ingestion:** **388.01 seconds** (~6.5 minutes) at **659.6 MB peak RAM** (~1% of a 64 GB desktop workstation)
- **Independent Data Accuracy Verdict:** **7 / 7 stages achieved 100.00% exact verification** across all three independent judges (**14/14 mathematical database invariants**, **50/50 row-by-row 8-field provenance audits**, and **100% analyzer JSON output verification**).

---

## 2. Independent 3-Judge Verification Protocol

To prove full data fidelity rather than simple row-count completion, every benchmark file is paired with an **independent pre-ingestion Ground-Truth Manifest** computed directly from the generated source file before the parser runs. After ingestion and query execution, three independent automated judges verify the output:

1. **Judge 1 — Database Mathematical & Integrity Invariants (14 Exact Checks per Stage):**
   - Exact loaded record count (`COUNT(*)`)
   - Exact total call duration checksum (`SUM(duration_sec)`) across all valid rows — any single misparsed `MM:SS`, `HH:MM:SS`, or unit duration breaks the checksum
   - Exact earliest (`MIN`) and latest (`MAX`) normalized IST timestamps (`YYYY-MM-DD HH:MM:SS`)
   - Zero `NULL` or empty normalized timestamps and zero `NULL` durations on valid records
   - Exact distinct counts for `IMEI`, `IMSI`, `Cell ID`, and `Tower Location`
   - Exact call count and exact cumulative talk duration for a planted target number (`9840999888`) across raw and `+91`/`91`-prefixed records
   - Exact rejected-row count AND exact sorted set of physical `source_row` line numbers across three distinct corruption classes (missing both parties, negative duration, and impossible calendar dates such as `32/13/2026`)
2. **Judge 2 — Forensic Row-Level Provenance Audit (50 Golden Spot Checks per Stage):**
   - Samples 50 records spanning the beginning, middle, and end of each file and checks exact physical `source_row` alignment plus bit-exact equality across all 8 core CDR fields (`calling_norm`, `called_norm`, `call_datetime`, `duration_sec`, `imei`, `imsi`, `cell_id`, `tower_location`).
3. **Judge 3 — Case Analyzer Output Audit:**
   - Executes the officer-facing structured analyzer (`summary` and `entity`) and verifies the returned JSON totals and target-number counts match the independent ground-truth manifest.

---

## 3. Verified 1 Lakh to 50 Lakh CDR Benchmark Table

| Stage & Telecom Format Tested | Total Rows | File Size | Backend | Parse & Ingest Time | Peak RAM (RSS) | Full Case Summary Query | Single-Number 360° Query | Judge 1 (14 DB Checks) | Judge 2 (50-Row Provenance) | Judge 3 (Analyzer JSON) | Overall Verdict |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | :---: | :---: | :---: | :---: |
| **1. Airtel CSV** (6 metadata lines, `DD/MM/YYYY` + `HH:MM:SS`, 3 bad-row types) | 1,10,000 (1.1L) | 13.1 MB | SQLite | **5.75 s** | 72.4 MB | 1.47 s | 0.38 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **2. Jio CSV** (5 metadata lines, `+91`/`91` normalization, `MM:SS` duration) | 1,25,000 (1.25L) | 16.5 MB | SQLite | **6.19 s** | 74.4 MB | 1.59 s | 0.46 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **3. Vi Excel `.xlsx`** (4 metadata rows, streaming workbook, `HH:MM:SS` duration) | 1,05,000 (1.05L) | 6.0 MB | SQLite | **25.35 s** | 95.9 MB | 1.36 s | 0.36 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **4. BSNL Tab-Separated** (3 metadata lines, `DD-Mon-YYYY`, `Dur_Sec` header) | 1,50,000 (1.5L) | 18.1 MB | SQLite | **17.05 s** | 74.6 MB | 1.90 s | 0.44 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **5. Combined Police CSV** (7 metadata lines, `Start_Date` `YYYY/MM/DD` + `Start_Time`, `"2m 10s"` duration) | 2,00,000 (2.0L) | 24.5 MB | SQLite | **9.88 s** | 74.6 MB | 2.61 s | 0.56 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **6. Production PG 10 Lakh** (5 metadata lines, split date+time, `MM:SS` duration) | 10,00,000 (10L) | 121.6 MB | PostgreSQL 18.7 | **74.64 s** (~1.2 min) | 178.5 MB | 11.28 s | 2.72 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |
| **7. Production PG 50 Lakh** (6 metadata lines, split date+time, mixed `MM:SS` & sec) | 50,00,000 (50L) | 602.8 MB | PostgreSQL 18.7 | **388.01 s** (~6.5 min) | 659.6 MB | 58.78 s | 13.94 s | **14 / 14** | **50 / 50** | **PASS** | **PASS** |

Total volume verified across the 7 judged stages: **66,90,000 rows (6.69 Million records)** with **0 field mismatches**, **0 silently dropped records**, and **100.00% exact rejected-row physical line reporting**.

---

## 4. Additional High-Volume Scaling Reference Points

Measured on the same single-machine offline environment prior to the 50L run:

| Scale & Layout | File Size | Backend | Parse & Ingest Time | Peak RAM (RSS) | Summary Query | Single-Number Query | Result |
| --- | ---: | --- | ---: | ---: | ---: | ---: | :---: |
| **3 Lakh Excel `.xlsx`** (3,00,000 rows) | 17.5 MB | SQLite | **69.19 s** (~1.2 min) | 116.7 MB | 3.68 s | 0.79 s | **PASS** |
| **5 Lakh CSV** (5,00,000 rows) | 59.8 MB | SQLite | **23.32 s** | 95.9 MB | 6.53 s | 1.35 s | **PASS** |
| **20 Lakh Multi-File Case** (4 x 5L CSVs) | 239.1 MB | PostgreSQL 18.7 | **148.61 s** (~2.5 min) | 126.1 MB | 15.47 s | 5.33 s | **PASS** |
| **30 Lakh Single CSV** (30,00,000 rows) | 358.7 MB | PostgreSQL 18.7 | **222.31 s** (~3.7 min) | 415.5 MB | 39.38 s | 8.22 s | **PASS** |

---

## 5. Key Takeaways for Police Deployment

1. **Exceeds Mandatory Throughput by 20x–50x:** A 1-Lakh CDR file finishes parsing in **~5–6 seconds** (CSV) or **~25 seconds** (`.xlsx`), and even a **50-Lakh (602.8 MB) multi-month CDR dump** completes locally in **6.5 minutes** without external servers.
2. **Low-Memory Streaming Architecture:** Peak RSS stays under **100 MB** for 1L–2L files (including `.xlsx`) and reaches only **659.6 MB** at 50 Lakh rows, leaving abundant unified memory for the local AI model on a single officer workstation.
3. **Forensic Grade by Construction:** Every ingested record preserves its exact source file, sheet name, and physical row number (`FR-5.5`); malformed rows (missing parties, negative durations, invalid calendar dates) are quarantined in `rejected_rows` with exact line numbers and human-readable reasons (`FR-5.6`); and PostgreSQL foreign-key constraints enforce append-only immutability on `audit_log` (`FR-13.2`).
