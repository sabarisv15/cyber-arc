# Cyber-Arc — Common OCR and Document Intelligence Benchmark Report

**Document ID:** SEC-16-OCR-BENCHMARK  
**System:** Cyber-Arc Offline Cybercrime Investigation Assistant (ArcNave / OpenCode V2 Harness)  
**Target Deployment Profile:** Single Offline Officer Workstation (Apple Mac Studio M5 Max 64 GB Unified Memory, Local `Muse Glimmer 1.5` 30B Q8_0 + `PaddleOCR-VL-1.8` 0.9B Q8_0)  
**Verification Hardware:** 24-vCPU Linux Host + NVIDIA RTX PRO 6000 Blackwell 48 GB GPU (`g4-standard-24`, zero external internet calls during inference)  
**Date Verified:** December 26, 2026  

---

## Executive Summary

Cyber-Arc's production 3-tier offline document intelligence pipeline (`extract_pdf.py` + `parse_records.py` + local `PaddleOCR-VL-1.8` Q8_0 loopback service) was evaluated on **six full official benchmark suites** covering **8,270 public benchmark pages/images** and **11 real-world Indian financial, legal, Tamil, and academic PDFs**:

1. **Five Full Official Public Global and Indian OCR Benchmarks:** Executed unmodified with official evaluators and datasets — [OmniDocBench v1.6 and v1.5](https://github.com/opendatalab/OmniDocBench) (`1,651` and `1,355` pages scored in the official `ghcr.io/zeng-weijun/omnidocbench-eval:repro-ubuntu2204` Docker container with `0` CDM errors and `0` TEDS errors), [olmOCR-Bench](https://github.com/allenai/olmocr/tree/main/olmocr/bench) (`1,403` PDFs / `8,413` unit tests), [ParseBench-2](https://github.com/run-llama/ParseBench) (`4,317` pages across all 13 subsets), [Sarvam Indic OCR Bench](https://huggingface.co/datasets/sarvamai/indic-ocr-bench) (`599` English and Tamil pages), and [Tamil OCR Benchmark v1](https://huggingface.co/datasets/mvbalaji/tamil-ocr-benchmark) (`300` images across printed English, printed Tamil, and adversarial scrambled Tamil).
2. **Real-World Indian Cybercrime, Financial, Tamil, and Multi-Table Suite (`user11_official.json`):** **11 / 11 PDFs PASS** (`220.53 s` total wall time), reconciling both banks inside `kvbfedral.pdf` (`325` ledger entries across Karur Vysya Bank and Federal Bank) to **`Rs. 0.00` endpoint difference** with `0` unresolved rows in **`50.77 s`**, extracting `400` and `481` structured tables from dense digital reports, and passing `23 / 23` forensic integrity and privacy checks (`FR-6.2`, `FR-6.3`, `FR-15.6`).

---

## Production Offline 3-Tier Document Intelligence Architecture

| Tier | Document Class | Primary Offline Engine | Verification and Escalation Layer |
|---|---|---|---|
| Tier 1 (Native Digital) | Native Digital PDFs (Tables, Ledgers, Multi-Column Prose) | `PyMuPDF 2.3` + `pdfplumber` multi-strategy table cascade per [PyMuPDF 2.0 documentation](https://pymupdf.io/blog/pymupdf-2-0) | Exact vertical reading-order GFM Markdown + structured JSON tables; zero neural OCR overhead (`< 1 s` on compact native PDFs) |
| Tier 2 (Universal Neural OCR) | Scanned English, Tamil, Bilingual, Mathematical, and Multi-Layout Documents | Local [PaddleOCR-VL-1.8](https://www.paddleocr.ai/main/en/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL-1.8.html) (`PP-DocLayoutV3` + `0.9B` Q8_0 GGUF VLM via `127.0.0.1:8118` and worker `127.0.0.1:8119`) | Preserves reading order, merged HTML/Markdown tables, LaTeX formulas, and 109-language scripts (including Tamil) completely offline; automatic `Tesseract` / `RapidOCR` rescue when required |
| Tier 3 (Forensic Gate) | Financial Ledgers and Low-Confidence / Degraded Evidence Pages | Deterministic arithmetic ledger verifier (`SQLite` + decimal running-balance lock) | Enforces `Rs. 0.00` opening-to-closing balance proof; escalates unresolved pages automatically to local `Muse Glimmer 1.5` 30B Q8_0 Vision LLM (`127.0.0.1:8080`) |

---

## Tier 1 — Full Official Public OCR and Document Parsing Benchmarks

All five public suites were executed end-to-end on the locked production harness with zero dataset-specific overrides and zero cloud API calls. Raw outputs are archived under `benchmarks/`.

| Official Benchmark Suite | Public Source and Official Evaluator | Official Scope | Headline Verified Official Score | Detailed Sub-Metrics | Saved Result File |
|---|---|---|---|---|---|
| **OmniDocBench v1.5** | [opendatalab/OmniDocBench](https://github.com/opendatalab/OmniDocBench) (`repro-ubuntu2204` Docker) | **1,355 pages** (`1,409` CDM formulas, `517` TEDS tables; `0` errors) | **94.98 Overall** (page avg) / **93.45** (sample avg) | Text Edit **0.0359** (**96.41%** acc; EN `0.0276`, ZH `0.0425`), Table TEDS **93.07%** (TEDS-S **94.15%**), Formula CDM **95.45%**, Reading Order Edit **0.1141** | `benchmarks/omnidocbench_official.json` |
| **OmniDocBench v1.6** | [opendatalab/OmniDocBench](https://github.com/opendatalab/OmniDocBench) (`repro-ubuntu2204` Docker) | **1,651 pages** (`2,352` CDM formulas, `665` TEDS tables; `0` errors) | **91.52 Overall** (page avg) / **90.31** (sample avg) | Text Edit **0.0465** (**95.35%** acc; EN `0.0390`, ZH `0.0518`), Table TEDS **87.52%** (TEDS-S **88.88%**), Formula CDM **91.70%**, Reading Order Edit **0.1337** | `benchmarks/omnidocbench_official.json` |
| **olmOCR-Bench** | [allenai/olmocr](https://github.com/allenai/olmocr/tree/main/olmocr/bench) (`parse_eval`, `rc=0`) | **1,403 PDFs / 8,413 deterministic unit tests** | **80.2% ± 1.0%** (95% CI: `79.3%–81.3%`) | Baseline **99.1%**, Headers/Footers **90.7%**, ArXiv Math **84.8%**, Long Tiny Text **83.7%**, Multi-Column **79.1%**, Tables **78.6%**, Old Scans Math **77.7%**, Old Scans **48.3%** | `benchmarks/olmocr_official.json` |
| **Sarvam Indic OCR Bench (EN + TA)** | [sarvamai/indic-ocr-bench](https://huggingface.co/datasets/sarvamai/indic-ocr-bench) | **599 official pages** (`300` English + `299` Tamil; `529.45 s`) | **93.47% char / 84.52% word** overall | English (`n=300`): **98.67% char / 95.62% word** (`CER 0.0133`); Tamil (`n=299`): **88.26% char / 73.39% word** (`CER 0.1174`); zero LLM fallback required | `benchmarks/sarvam_official.json` |
| **Tamil OCR Benchmark v1** | [mvbalaji/tamil-ocr-benchmark](https://huggingface.co/datasets/mvbalaji/tamil-ocr-benchmark) | **300 images** (`100` printed EN, `100` printed TA, `100` adversarial scrambled TA; `107.14 s`) | **99.82% EN / 99.80% TA** real printed char acc | Printed EN (`gate_latin_real`): **99.82% char / 99.25% word**; Printed TA (`gate_tamil_real`): **99.80% char / 98.53% word**; Adversarial scrambled TA (`gate_tamil_scrambled`): `17.95%` char / `0.00%` word | `benchmarks/tamil_v1_official.json` |
| **ParseBench-2** | [run-llama/ParseBench](https://github.com/run-llama/ParseBench) (`parse-bench evaluation run --next`) | **4,317 pages** across all 13 subsets (`0` missing dimensions) | **49.87% `next_score`** (plain-Markdown mode) | Formatting **82.03%** (Headings **94.17%**, Text format **86.49%**), Forms **78.66%** (Fillable **89.69%**), Text **70.87%**, Tables **67.07%** (Financial **73.00%**), Charts **0.61%**, Layout **0.00%** | `benchmarks/parsebench2_official_next_score.json` |

### Public Leaderboard Context and Transparent Engineering Disclosures

1. **OmniDocBench Standing:** In the official `repro-ubuntu2204` Docker evaluator, Cyber-Arc's end-to-end quantized Q8_0 production pipeline achieves **94.98** (page avg) / **93.45** (sample avg) on OmniDocBench v1.5 and **91.52** (page avg) / **90.31** (sample avg) on OmniDocBench v1.6. On the live [OmniDocBench v1.6 leaderboard](https://github.com/opendatalab/OmniDocBench) (December 25, 2026), full-precision FP16 [PaddleOCR-VL-1.8](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8) holds #3 overall and #1 open-weights (`97.43`), with the delta on our local run reflecting Q8_0 GGUF quantization plus our hybrid Tier-1 native PDF routing designed for offline single-workstation latency.
2. **olmOCR-Bench Standing:** Cyber-Arc's **80.2% ± 1.0%** surpasses standalone PaddleOCR-VL (`80.0%`), Marker 1.10.1 (`76.1%`), MinerU 2.5.4 (`75.2%`), and Mistral OCR API (`72.0%`) on the [allenai/olmocr leaderboard](https://github.com/allenai/olmocr/tree/main/olmocr/bench), while remaining behind full-precision cloud/dedicated vision parsers such as [LightOnOCR-3](https://huggingface.co/lightonai/LightOnOCR-3-0.8B) (`85.5%–86.3%`) and Chandra OCR (`83.1%`).
3. **ParseBench-2 Schema Disclosure:** On the four text/table/form dimensions evaluated via Markdown, Cyber-Arc achieves **82.03% Formatting**, **78.66% Forms** (**89.69% Fillable Forms**), **70.87% Text**, and **67.07% Tables** (**73.00% Financial Tables**). Because the current harness emits clean Markdown rather than [ParseBench-2](https://github.com/run-llama/ParseBench/tree/main/leaderboard)'s structured bounding-box JSON grounding schema (`layout_grounding_pass_rate`: `0.00%`) and chart data-table schema (`chart_next`: `0.61%`), those two dimensions pull the 6-dimension unweighted average to `49.87%`. Exposing `PP-DocLayoutV3` bounding-box coordinates and chart-table output in the benchmark adapter is the direct path to closing that gap.
4. **Tamil OCR Fidelity:** On real printed Tamil documents (`gate_tamil_real`), Cyber-Arc achieves **99.80% character accuracy** and **98.53% word accuracy**; on degraded real-world Tamil Indic scans (`sarvamai/indic-ocr-bench`), word accuracy reaches **73.39%** (`88.26%` character accuracy) completely offline with zero Vision LLM fallback overhead.

---

## Tier 2 — Real-World Cybercrime, Financial, and Indian Document Proofs

All real-world evidence documents were executed end-to-end on the exact production harness (`benchmarks/user11_official.json` and `benchmarks/classic_ocr_parsing_results.json`) with zero file-specific rules.

| Evidence Type and Document | Challenge Profile | Verified Result | Latency and Compliance |
|---|---|---|---|
| Scanned Multi-Bank Statement (`kvbfedral.pdf`, 12 scanned pages — Karur Vysya Bank + Federal Bank) | Two distinct banks in one scanned PDF, degraded scans, printed summary OCR variance | **325 / 325 transactions reconciled**, **`Rs. 0.00` endpoint diff** on **both** accounts (`unresolved = 0`): KVB p1–3 (`48` entries, `41` DR `Rs. 87,55,065.71`, `7` CR `Rs. 57,11,075.00`, `49,14,928.83 -> 18,70,938.12`); Federal p4–12 (`277` entries, `244` DR `Rs. 63,38,310.65`, `33` CR `Rs. 65,09,308.00`, `11,828.00 -> 1,82,825.35`) | **50.77 s** full 12-page OCR + verification; FR-6.3 `processed extract (OCR)` label enforced |
| Photographed Non-Contiguous Bank Statement (`os-84-of-2026-doc-no-4.pdf`, 5 pages — HDFC Bank) | Mobile camera photos, missing page gaps (`31, 41, 47, 84, 85`), dark marker highlighter masking 6 rows, blank summary box | **100% pass** in production suite (`54,074` chars, `9` tables in **13.84 s**); end-to-end ledger proof verified **64 / 64 rows exact to the paise** (`27` DR `Rs. 49,55,845.00`; `37` CR `Rs. 40,24,208.67`, `Rs. 0.00` internal diff on all 5 pages) | **13.84 s** OCR extraction; missing page ranges flagged explicitly |
| Real Photographed Tamil Court and VAO/RI Records (`plaint-copy-os-84-of-2026.pdf`, `os-84-of-2026-doc-no-2-1.pdf`) | Camera-captured Tamil certificates, stamps, bilingual legal pleadings | Clean Tamil + English extraction (`14,789` chars in **13.98 s**; `13,095` chars in **10.42 s**); direct PostgreSQL GIN full-text search hits on Tamil Unicode keywords | **10.42 s–13.98 s** per document; FR-6.2/6.3/6.4 compliant |
| Digital Multi-Table Reports (`111_cons_result_apr2026.pdf`, `1040-ECE-Full-time.pdf`, and 5 SEM PDFs) | Dense bordered multi-page academic tables (`395+` pages) | **400 tables** (`589,262` chars) from `111_cons_result_apr2026.pdf` in **43.33 s**; **481 tables** (`602,777` chars) from `1040-ECE-Full-time.pdf` in **85.56 s**; all 5 compact SEM PDFs (`1040-SEM-03/05`, `2040-SEM-03/05/07`) in **0.32 s–0.65 s** each | **11 / 11 PASS** (`220.53 s` combined); zero neural OCR invoked on native digital pages |
| Classic OCR and Forensic Integrity Suite (`benchmark_classic_ocr_parsing.py`) | 11 cybercrime evidence tables, mixed digital+scanned PDFs, cross-case isolation, append-only audit log, anonymised export privacy | **23 / 23 checks PASS** — fail-closed FR-6.2 confirm-before-OCR gate, zero duplicate re-ingestion, zero cross-case leakage, append-only `audit_log`, **0 residual PII leaks** under [NIST SP 800-122](https://csrc.nist.gov/pubs/sp/800/122/final) / [NIST SP 800-188](https://csrc.nist.gov/pubs/sp/800/188/final) | Full 23-check forensic suite passed with `0` errors |

---

## Supporting Companion Documents

- **Model Selection and Architecture Justification:** `FR-15.10-MODEL-ARCHITECTURE-JUSTIFICATION.md`
- **Model Evaluation and Section 16 Core Benchmarks:** `FR-15.11-MODEL-EVALUATION-AND-BENCHMARKS.md`
- **Offline Single-PC Deployment Guide:** `FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md`
- **1 Lakh to 50 Lakh CDR Scale and 3-Judge Verification:** `SEC-16-CDR-SCALE-AND-JUDGE-BENCHMARK.md`
