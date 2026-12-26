# Cyber-Arc: Offline Agentic AI for Cybercrime Investigation

**Submission Type:** Abstract  
**Event:** TN Police Hackathon 2026 — Problem Statement 1: Agentic AI for Cybercrime Investigation  
**Date:** December 27, 2026  

---

## Problem Statement and Solution

Investigating Officers (IOs) tackling cyber fraud receive Call Detail Records (CDR), IP Detail Records (IPDR), Customer Application Forms (CAF), and multi-bank statements across messy CSV, Excel, native PDF, and scanned Tamil or English documents. Manually cross-matching lakhs of call rows against bank transfers takes days—and one misread digit can derail a money trail. **Cyber-Arc** is a 100% offline desktop investigation assistant running locally on a single police workstation (**Rs. 4.36 Lakh** station hardware, Rs. 0 cloud/licence cost) ([Official PS1 Functional Requirements](https://drive.google.com/file/d/1eJ3ZKcKQb1h4aGBO0HQw7WHiK-sXV-LB/view), [Apple India](https://www.apple.com/in/shop/buy-mac/mac-studio/m5-max-chip-18-core-cpu-40-core-gpu-64gb-memory-1tb-storage)). The officer points Cyber-Arc at a read-only case folder, asks questions in Tamil, English, or mixed Tamil-English (Tanglish), and receives structured answers citing exact source files, pages, and row numbers.

---

## 1. Proof of Concept

Our central engineering proof is that an offline language model is safe for police work only when **the AI never calculates or invents a forensic number**. Deterministic Python parsers and local PostgreSQL 18.7 queries read records, prove bank arithmetic to **Rs. 0.00**, and preserve row-level lineage; the local AI model plans multi-step tool calls, synthesizes verifiable leads, drafts official notices, and explains findings in plain Tamil or English with mandatory citations. Every figure below was measured offline on our locked stack.

---

## 2. Methodology and Offline Pipeline

```
[1. Case Folder (Read-Only + SHA-256)] -> [2. Read & OCR (PyMuPDF + PaddleOCR-VL-1.8)]
   -> [3. Arithmetic Verifier (Rs. 0.00 Proof)] -> [4. Local PostgreSQL 18 + Append-Only Audit]
   -> [5. Local AI Agent (Muse Glimmer 1.5, 19 Skills)] -> [6. Cited Outputs (PDF/DOCX/Drafts)]
```

**Officer query example (Tanglish):** The IO asks: "Panam transfer aana nerathula indha number yaarukku call pannuchu?" (Whom did this number call when the money moved?) Cyber-Arc runs a deterministic SQL time-window join across 1 lakh CDR rows and 5,000 bank rows in **3.25 seconds**, returning every matching call and transfer with its exact source file and row for officer verification.

| Stage | Operational Action and Forensic Safeguard |
|---|---|
| **1. Preserve** | Computes SHA-256 hash of every raw file before reading; assigned evidence folders are opened read-only and never altered (FR-4.1, FR-4.2). |
| **2. Read & OCR** | Streams CDR (up to 50 lakh rows), IPDR, CAF, and bank files into PostgreSQL 18.7 with exact file, sheet, and row provenance; quarantines malformed rows with line numbers (FR-5.5, FR-5.6). Hybrid 3-tier document reader routes native PDFs to PyMuPDF 2.3 + pdfplumber (<1 s) and scans to local [PaddleOCR-VL-1.8](https://www.paddleocr.ai/main/en/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL-1.8.html) (Apache 2.0) with Tesseract/RapidOCR backup. |
| **3. Verify** | Recomputes every bank running balance from opening balance, debit, and credit. Any page failing Rs. 0.00 reconciliation escalates automatically to local Vision LLM ([Muse Glimmer 1.5](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B)) and flags unresolved pages for mandatory IO review (FR-6.4). |
| **4. Connect** | Executes deterministic Number 360 profiles, top contacts, night activity, spikes, call forwarding, call-to-bank time-window joins, rapid credit-then-debit pass-through detection, and cross-case shared-identifier alerts (FR-2.4, FR-8). |
| **5. Assist** | Local AI harness (19 specialized cybercrime skills + offline 31 MB legal.db) answers in Tamil/English/Tanglish, frames outputs as verifiable indicators (never verdicts of guilt), cites advisory BNS/IT Act sections when asked, and drafts PDF/DOCX reports and bank/telecom notices without auto-sending emails (FR-9 to FR-12). |
| **6. Record** | Writes every login, scan, parse, OCR run, query, document version, and export into an immutable append-only PostgreSQL audit log recording model version and SHA-256 hash (FR-13, FR-15.9). |

---

## 3. Key Innovations

- **Arithmetic Rs. 0.00 proof gate on OCR:** Every extracted bank row is checked against running balances—catching highlighter masks, degraded digits, or misread decimals automatically instead of trusting OCR confidence alone.
- **Zero-hallucination evidence discipline:** Counts, sums, and matches run inside SQL/Python; when case evidence lacks an answer, Cyber-Arc refuses cleanly (**100% refusal**, **0.0% fabricated facts**).
- **Native Tamil, English and Tanglish investigation:** Bilingual chat, **0.02 s** PostgreSQL GIN Tamil/English full-text search, and verified Tamil OCR on real court plaints and VAO/RI scans.
- **Case isolation with cross-case intelligence:** Per-case memory never leaks across investigations (FR-11.3), while shared phones, IMEIs, accounts, or IPs across cases trigger instant cited alerts (FR-2.4).

---

## 4. Cases Solved and End-to-End Speed: Manual Officer Effort vs Cyber-Arc

| Real Document / Investigation Workload Solved | Scale and Complexity | Manual IO Effort (Est.) | Cyber-Arc Measured Latency | Verified Accuracy and Proof |
|---|---|---|---|---|
| **Scanned Two-Bank Statement (KVB + Federal Bank, 12 pages)** | 2 banks in 1 degraded PDF, 325 total transactions (48 KVB + 277 Federal) | ~0.5 to 1 day | **50.77 s** (full OCR + ledger proof) | **325/325 rows reconciled to Rs. 0.00 diff** on both accounts; unresolved = 0 |
| **Photographed HDFC Bank Statement (5 mobile photos)** | Non-contiguous pages (31, 41, 47, 84, 85), dark marker masking 6 rows | ~3 to 4 hours | **13.84 s** (OCR + verification) | **64/64 rows exact to the paise** (Rs. 0.00 internal diff); missing page gaps flagged |
| **Real Tamil Civil Court Plaint & VAO/RI Certificates (2 scans)** | Camera-captured bilingual Tamil/English stamps, seals, and tables | ~2 to 3 hours per doc | **10.42 s – 13.98 s** per doc | Clean Tamil+EN Unicode extraction; instant **0.02 s** Tamil FTS indexing |
| **Dense Institutional & Native Digital PDFs (7 real Indian PDFs)** | 5 native multi-page docs + 2 dense tables (400 & 481 tables) | ~1 to 2 days | **0.32–0.65 s** (5 docs); **43.33 s / 85.56 s** (400–481 tables) | **11/11 real Indian PDFs PASS** (220.53 s total); zero OCR wasted on digital text |
| **UPI Payment Receipt Screenshot (Vision LLM extraction)** | Mobile screenshot containing UTR, amount, timestamp, payee | ~5 to 10 min | **11.85 s** (local Vision) | **100% field accuracy** (UTR, Rs. amount, timestamp, bank reference) |
| **Combined Cyber Fraud Case (1L CDR + 5k Bank + 200 CAF)** | Multi-operator CDR + bank transfers + subscriber records in PG 18.7 | ~2 to 4 days | Ingest: **7.87 s** CDR + **0.80 s** Bank/CAF; Queries: **0.02 s – 4.80 s** | Number 360 **0.18 s**, Cross-case **0.20 s**, CDR-Bank 30-min join **3.25 s**, Summary **4.80 s** |
| **Multi-Operator CDR Suite (Airtel, Jio, Vi, BSNL CSV/TSV & .xlsx)** | 1.05L .xlsx + 1.1L to 2.0L CSV/TSV with metadata headers & corrupt rows | ~1 to 2 days per batch | **5.75 s – 17.05 s** (CSV/TSV); **25.35 s** (.xlsx) | **<100 MB RAM**; 100% PASS across 3 independent judges; exact rejected line numbers |
| **50,00,000-Row CDR Stress Case (602.8 MB single file, 50x spec)** | 50 lakh rows with mixed timestamps & injected bad rows (PG 18.7) | Impossible in Excel / weeks | **6.5 min (388.01 s)** ingest; **58.8 s** full case summary | **659.6 MB peak RAM**; 7/7 stages (66.9L rows) **100% 3-judge PASS** (14/14 math, 50/50 rows) |
| **End-to-End Bilingual AI Harness Tasks (FR-15.11, 8 tasks)** | Tamil, Tanglish & English investigation, refusal & drafting prompts | ~30 to 60 min per task | **52 s avg/task** (64.5 tok/s, 999.5 prompt tok/s) | **7/8 PASS** saved baseline (**Tamil 2/2, Tanglish 1/1, English 4/5**); **0% hallucination** |

---

## 5. Parsing and OCR Pipeline vs Current Global and Indian Tech (8,270 Official Pages)

| Official Public Benchmark | Full Official Scope | Cyber-Arc Offline Score | How Cyber-Arc Competes Against Current Tech |
|---|---|---|---|
| **[OmniDocBench v1.5](https://github.com/opendatalab/OmniDocBench)** | 1,355 pages (official Docker, 0 errors) | **94.98** (page avg) / **93.45** (sample) | Text Edit **0.0359** (96.41% acc), Table TEDS **93.07%**, Formula CDM **95.45%** on a quantized 0.9B offline model. |
| **[OmniDocBench v1.6](https://github.com/opendatalab/OmniDocBench)** | 1,651 pages (official Docker, 0 errors) | **91.52** (page avg) / **90.31** (sample) | **#1 among Pipeline Tools** — beats MinerU-Pipeline (**86.47**) and Marker (**78.44**); beats cloud models **GPT-5.2 (86.59)**, **Mistral OCR (85.66)**, Qwen3-VL-235B (89.78), DeepSeek-OCR 2 (90.25); #28/46 overall. |
| **[olmOCR-Bench](https://github.com/allenai/olmocr/tree/main/olmocr/bench)** | 1,403 PDFs / 8,413 unit tests | **80.2% ± 1.0%** (95% CI: 79.3–81.3%) | **#4 / 15 on official README table** — beats standalone PaddleOCR-VL (**80.0%**), Marker 1.10.1 (**76.1%**), DeepSeek-OCR (**75.7%**), MinerU 2.5.4 (**75.2%**), and cloud **Mistral OCR API (72.0%)**. |
| **[Sarvam Indic OCR](https://huggingface.co/datasets/sarvamai/indic-ocr-bench)** | 599 pages (300 EN + 299 noisy TA) | **98.67% EN / 88.26% TA** char acc | Word acc: **95.62% EN / 73.39% TA** with zero LLM fallback — decisively beats **AWS Textract (10.47% TA word)** and Infinity-Parser2 Pro (60.12%), near Gemma 4 (74.20%), fully offline. |
| **[Tamil OCR Bench v1](https://huggingface.co/datasets/mvbalaji/tamil-ocr-benchmark)** | 300 images (100 EN, 100 TA, 100 adv.) | **99.82% EN / 99.80% TA** real printed | Word acc: **99.25% EN / 98.53% TA** on real printed pages; adversarial scrambled Tamil 17.95% char. |
| **[ParseBench-2](https://github.com/run-llama/ParseBench)** | 4,317 pages across all 13 subsets | **49.87%** next_score (Markdown) | High accuracy on **Formatting (82.03%)**, **Forms (78.66%**, Fillable **89.69%**), **Text (70.87%)**, and **Financial Tables (73.00%)**; Layout (0.00%) & Charts (0.61%) awaiting JSON bbox/chart schema adapter. |

---

## 6. Hardware Sizing (INR Lakhs) and Comparison with Other State Police Deployments

- **Recommended Station PC (Under Rs. 5 Lakhs):** **Apple Mac Studio M5 Max (64 GB Unified Memory, 1 TB SSD)** — **Rs. 4.36 Lakhs** (Rs. 4,35,900 [Apple India MRP](https://www.apple.com/in/shop/buy-mac/mac-studio/m5-max-chip-18-core-cpu-40-core-gpu-64gb-memory-1tb-storage); **~Rs. 4.56 Lakhs** complete with monitor and peripherals). Physical Mac Studio validation is scheduled pre-finale (live benchmarks verified on a 48 GB NVIDIA Blackwell GPU host at **43,382 MiB VRAM** and **64.5 tok/s**).
- **Windows / CUDA Station Alternative (Under Rs. 5 Lakhs):** Custom **3x NVIDIA RTX 5060 Ti 16 GB** tower (48 GB VRAM + 48 GB RAM) — **Rs. 4.91 Lakhs** tower-only. **Cyber HQ High-Throughput Tier:** Mac Studio M5 Ultra 96 GB — **Rs. 6.30 Lakhs**; **GeM Enterprise 48 GB Blackwell OEM PC** — **~Rs. 9.50 Lakhs**.

| State Police / Deployment | Architecture and Privacy | Publicly Reported Cost | AI / Forensic and Tamil Readiness |
|---|---|---|---|
| **Maharashtra Police — MahaCrimeOS (MARVEL + Microsoft)** ([Cyber Kendra](https://www.cyberkendra.com/2025/12/mahacrimeos-maharashtras-ai-cybercrime.html)) | Cloud-native on Microsoft Azure + OpenAI Service (evidence leaves station PC) | **Rs. 23.33 Crore** cabinet allocation (Rs. 2 Cr pilot) + recurring Azure/vendor fees ([AI Post India](https://aipost.in/news/state-government-ai-tenders-police-india/)) | No published offline OCR/hallucination benchmark or local data-residency audit ([AI Post India](https://aipost.in/news/state-government-ai-tenders-police-india/)). |
| **Punjab & West Bengal Police — GeM Forensic PCs** ([TenderDetail](https://www.tenderdetail.com/Indian-Tenders/TenderNotice/58531458/1d409b5039b8c1cfd8082dc382770e4b)) | Standalone Windows forensic workstation (no local agentic AI or Tamil OCR) | **~Rs. 14–15 Lakhs per PC** (Punjab 38 PCs = Rs. 5.32 Cr; Kolkata Q2 tender Rs. 15 L) | Standard disk/mobile extraction only; manual CDR and bank-statement matching. |
| **Kerala Police — Integrated Cyber Capability Centre** ([Kerala Police Tender](http://itj.dgciskol.gov.in/public/RmosuoQYFE4uJZPh28yZKue6K3mCHI9QuqxDZW4i.pdf)) | Central turnkey lab (25 forensic + 147 training PCs + rack servers, Aug 2026) | **Rs. 11.39 Crore** turnkey tender estimate | Tests hardware acceptance only; no AI accuracy or bias check in tender ([AI Post India](https://aipost.in/news/state-government-ai-tenders-police-india/)). |
| **Telangana Police (TGCSB) — Sentinel & AI Pilot** ([AI Post India](https://aipost.in/news/state-government-ai-tenders-police-india/)) | Rule-based investigation workflow + Panjagutta station pilot | Cost not publicly disclosed | Rule-based pipeline; no public accuracy or financial reconciliation metrics published. |
| **Delhi Police Crime Branch Lab / Proprietary Suites** ([Internet Freedom Foundation](https://internetfreedom.in/your-cloud-your-chats-even-your-tinder-what-the-home-minister-signed-off-on-before-cellebrite/)) | Central lab servers + licensed proprietary forensic software (e.g., Cellebrite) | **Rs. 4.98 Crore** lab award; **Rs. 6–7.5 Cr** per major proprietary suite tier | Central lab queue bottleneck; heavy recurring foreign licence cost. |
| **Cyber-Arc (Proposed for TN Police Stations)** | **100% offline single station PC**, loopback-only, zero cloud APIs, zero licence fee | **Rs. 4.36 Lakhs** (~Rs. 4.56L complete) or **Rs. 4.91L** CUDA — **3x cheaper than Rs. 14–15L GeM PCs** | **Verified:** Rs. 0.00 bank reconciliation, 50L CDR 100% 3-judge, #1 Pipeline Tools on OmniDocBench v1.6, native Tamil/EN/Tanglish. |

---

## 7. Agentic Harness Capabilities, Security and Court-Safe Governance

- **19 Cybercrime Domain Skills and Offline Legal DB:** Pre-packaged skills span CDR/IPDR/CAF ingestion, bank ledger reconciliation, UPI/mule-chain tracing, Tamil/English OCR, cross-case entity linking, and template-driven PDF/DOCX drafting backed by an offline **31 MB statutory SQLite database** (`legal.db`).
- **Forensic Integrity, Privacy and Recovery (23/23 Automated Checks PASS):** Read-only case folder handling with SHA-256 chain of custody, fail-closed OCR consent gate, append-only PostgreSQL audit triggers, crash-resume recovery (**60,000/60,000 rows, 0 duplicates**), verified zero outbound network connections during inference, and **NIST SP 800-122/188 anonymised export** achieving **0 residual PII leaks**.
- **Court-Safe Legal Framing (FR-9, FR-10, FR-12):** All findings are presented strictly as verifiable investigative indicators citing file and row—never conclusions of guilt. Statutory provisions (BNS/IT Act) are advisory only; OCR outputs carry "processed extract (OCR)" labels with page confidence flags; email drafts are never transmitted automatically.

---

## 8. Working Prototype vs Pre-Finale Milestones (29 January 2027)

| Requirement Area (FR-1 to FR-15) | Working and Verified Now | Still to Complete Before 29 Jan 2027 |
|---|---|---|
| **Login, Roles & Audit (FR-1, FR-13)** | Bcrypt password hashing, backend-enforced IO vs Admin RBAC, immutable append-only audit log; Admin screens built in trial web UI. | Bring Admin screens into desktop app; verify 30-minute in-app inactivity lock end-to-end. |
| **Case & Evidence Intake (FR-2 to FR-4)** | Case creation, read-only folder linking, file inventory scan, SHA-256 hashing, and cross-case shared-identifier alerts. | Final officer desktop UI polish and folder-rescan edge checks. |
| **Record Parsing & OCR (FR-5, FR-6)** | 1L to 50L CDR, IPDR, CAF, and multi-bank PDF/CSV/XLSX parsers; Tamil+EN PaddleOCR-VL-1.8; Rs. 0.00 balance gate; quarantined rejected rows. | Run formal known-answer IPDR/CAF micro-benchmark; assemble one combined demo case with all four record types + Tamil FIR. |
| **Chat, Analysis & Legal (FR-7 to FR-11)** | Full bilingual AI harness verified offline (7/8 FR-15.11 baseline: Tamil 2/2, Tanglish 1/1, EN 4/5), 100% refusal, 0% hallucination, case isolation. | Connect desktop UI case-chat panel directly to live case DB; save updated 8/8 FR-15.11 evaluation log. |
| **Document Generation (FR-12)** | Template-driven PDF/DOCX reports, bank freeze notices, telecom requests, and email drafts; prompts for missing fields; zero auto-send. | Validate reusable officer template library inside desktop app and attach dummy-data sample report & bank notice. |
| **Offline Packaging (FR-14, FR-15)** | Local PostgreSQL 18.7 + loopback-only local models; zero external network calls verified; NIST-aligned anonymised export. | Build single self-contained offline installer, validate full air-gapped run on 64 GB Mac Studio, finalize disk-encryption SOP. |

**Planned finale demonstration (network physically disconnected):** Link a read-only case folder, verify SHA-256 hashes, reconcile a scanned two-bank statement to **Rs. 0.00** live in under a minute, run one Tamil and one English investigative query opening the cited source rows, ask an out-of-scope question to prove honest refusal, export a versioned PDF/DOCX report with hashes and disclaimer, and inspect the append-only audit log as Administrator.

**Known limitations and compliance disclosures:** Heavily faded, torn, or handwritten scans can still misread characters, so OCR outputs are stored as "processed extract (OCR)" with confidence scores and mandatory IO review flags (FR-6.3, FR-6.4). Anonymised exports deterministically strip structured PII and omit raw OCR text, but unstructured free-text prose may still contain unlabelled names and therefore mandates Administrator human review before external release (FR-15.6). In compliance with FR-15.7/FR-15.8, real-document proofs used lawfully available files without exposing personal identifiers, development benchmarks ran on a dedicated rented GPU VM with zero external API calls during inference, and finale evaluation will run strictly on local station hardware.

---

## Expected Benefit to Tamil Nadu Police

Cyber-Arc turns days of manual CDR, IPDR, CAF, and bank-statement cross-checking into under two minutes of verified, cited local analysis on a **Rs. 4.36 Lakh** station computer—three times cheaper than conventional state forensic workstations, with zero cloud exposure, zero recurring vendor lock-in, and complete court-ready provenance.
