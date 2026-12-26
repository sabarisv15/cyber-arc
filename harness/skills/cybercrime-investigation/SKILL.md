---
name: cybercrime-investigation
description: Universal offline parser and investigative analyzer for cybercrime case folders containing CDR, IPDR, CAF, Bank Statements, 1930/NCRP money trails, WhatsApp/Telegram chat exports, phishing EML files, and photo EXIF/GPS evidence across CSV, TSV, XLSX, XLS, ODS, XLSB, PDF, DOC/DOCX, PPT/PPTX, EML, TXT/JSON, image, and ZIP archives. Use whenever the user shares case files or asks to scan, parse, reconcile, profile a suspect/number/IMEI/account, correlate calls with bank transfers, or find missing investigative links.
---

# Cybercrime Case Investigation & Record Parsing Workflow

Use this skill for all telecom (CDR, IPDR, CAF), financial (Bank Statements, 1930/NCRP complaint/money-trail exports), digital communication (WhatsApp/Telegram chats, phishing `.eml` headers/body), and media (photo EXIF/GPS) investigative analysis across CSV, TSV, XLSX, XLS, ODS, XLSB, PDF (including PDF CDR/IPDR/CAF and bank statements), DOC/DOCX, PPT/PPTX, EML, TXT/JSON, images, and ZIP archives. Automatic normalization handles IPv6 addresses, 14/15-digit IMEI (`IMEI-14` prefix matching), and Cell-ID / CGI tower identifiers. Never eyeball raw CSV/Excel tables or perform mental arithmetic across rows. Always execute the deterministic local scripts below and report verified output with exact `(source_file, source_row_or_page)` citations.

## Bundled Offline Scripts

All scripts run 100% offline against the local loopback PostgreSQL database (`CYBERARC_DATABASE_URL` on `127.0.0.1:5432`) with zero external network calls and never modify source case files (read-only access + SHA-256 hashing + append-only PostgreSQL audit logging):

1. **PostgreSQL Case, Auth, Evidence Integrity & Audit Manager:**
   `~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py`
2. **Scanner & Universal Parser (PostgreSQL `COPY` bulk ingest):**
   `~/.config/opencode/skills/cybercrime-investigation/scripts/parse_records.py`
3. **Deterministic Case & Cross-Case Analyzer (case-isolated PostgreSQL queries):**
   `~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py`

## Mandatory Execution Order

### Step 1: Officer Confirmation Gate (Scan First vs Direct Ingest)
- **Check already-indexed PostgreSQL case first (avoid redundant re-ingestion):** When `$CYBERARC_CASE_ID` is already set in the environment and the officer asks an investigative question, first run `analyze_case.py summary --case-id "$CYBERARC_CASE_ID"` (or `entity` / `correlate` / `search-docs`) directly against PostgreSQL. If `source_files` is already populated for the current evidence files, do NOT re-run `parse_records.py ingest` (and note that `parse_records.py ingest` enforces SHA-256 idempotency and automatically skips files already ingested with `status='ingested'`).
- **Scan first (read-only, DO NOT parse yet):** Whenever the user says they uploaded/shared a new case folder or asks to check/inspect/scan the folder WITHOUT explicitly asking to parse or analyze the records right now:
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/parse_records.py scan "<folder_or_file>" --case-id "$CYBERARC_CASE_ID"
  ```
  Present a clear inventory table (`File Name`, `File Type`, `Detected Record Type`, `SHA-256`, `Status / OCR Flag`) and ask the officer to confirm which files to parse (and separately confirm OCR for any file flagged `needs_ocr`) before running `ingest`. Always include the `SHA-256` column in the scan table (mandatory for court chain-of-custody — never omit it).
- **Direct ingest (when the user explicitly asks to parse, analyze, profile, or investigate the files):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/parse_records.py ingest "<folder_or_file>" --case-id "$CYBERARC_CASE_ID"
  ```
  (If `CYBERARC_DATABASE_URL` is configured, omit `--db` to load straight into PostgreSQL via `COPY`; pass `--db /tmp/case.db` only for standalone legacy SQLite testing.)
  Optional flags:
  - `--files "file1.csv,file2.xlsx"` to parse only a user-selected subset.
  - `--type-override "log.csv=IPDR,cust.csv=CAF"` when a non-standard file needs manual record-type override.
  - `--ocr` only after explicit IO confirmation to run OCR on scanned PDFs and images (FR-6.2 fail-closed default: OCR is OFF unless `--ocr` is explicitly passed; `--no-pdf-ocr` remains supported for explicit override).

Always report the import counts cleanly: files loaded, files skipped with reasons, rows loaded, and `rows_rejected` with reasons (never hide rejected or unparsed rows).

### Step 2: Run Deterministic Case Analysis
- **Full structured case analysis (CDR rankings, daily first/last call patterns, anomalies, IPDR/CGNAT pivots, CAF gaps, bank sweeps/hops, CDR<->Bank time-window correlation, missing links):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py summary --case-id "$CYBERARC_CASE_ID" --top 10 --window-mins 30 --night-start 0 --night-end 5
  ```
  Optional flags:
  - `--night-start <0-23>` and `--night-end <0-23>` to customize the night-time call window (defaults: `0` to `5`, i.e., `00:00–05:00`; also supports wrap-around windows such as `--night-start 22 --night-end 5`).
  - Automatically outputs FR-8.2 **daily first/last call** timestamps and contacts per day alongside top contacts, busiest days/hours, and night-time activity.
- **360-degree profile for a specific mobile number, IMEI, IP address, bank account, or subscriber name (includes FR-2.4 cross-case match across the IO's cases):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py entity --case-id "$CYBERARC_CASE_ID" --query "<identifier>"
  ```
  - **Mandatory DB Lookup Before Saying "Not Found":** Whenever the officer asks about ANY specific mobile number, bank account, IMEI, IP, or name, ALWAYS execute `analyze_case.py entity` for EVERY requested identifier before answering — never conclude an identifier is absent from memory or from a top-N summary alone.
- **Cross-case common entity search across the IO's cases (FR-2.4):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py cross-case --case-id "$CYBERARC_CASE_ID"
  ```
- **Focused CDR <-> Bank timestamp overlap check:**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py correlate --case-id "$CYBERARC_CASE_ID" --window-mins 30 --limit 100 --per-txn 5
  ```
- **Full-text search across memos, scanned FIR OCR, PDFs & DOCX documents (PostgreSQL GIN `tsvector`):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/analyze_case.py search-docs --case-id "$CYBERARC_CASE_ID" --query "<VEHICLE_REG_OR_NAME_OR_IMEI>"
  ```
- **Register & version generated Reports / Letters / Email Drafts (FR-4.3, FR-4.4, FR-12.6):**
  ```bash
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py register-doc --case-id "$CYBERARC_CASE_ID" --doc-type REPORT --title "SP_Investigation_Report" --file "/tmp/report.pdf"
  ```
- **Reusable Officer Templates & Zero-Placeholder Auto-Fill (FR-12.2, FR-12.3, FR-12.4):**
  ```bash
  # Save an officer-supplied DOCX/TXT/MD template permanently for reuse
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py template-save --name "Airtel_Notice" --doc-type LETTER --file "/path/to/template.docx" --language en
  # List saved templates
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py template-list
  # Inspect auto-filled case values vs missing mandatory placeholders BEFORE generating
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py template-inspect --template-id 1 --case-id "$CYBERARC_CASE_ID" --target "<phone_or_account>"
  # Render filled DOCX+PDF (or plain TXT for EMAIL_DRAFT) and auto-register v1/v2 in the case output folder
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py template-render --template-id 1 --case-id "$CYBERARC_CASE_ID" --title "Airtel_Notice" --fields-json '{"nodal_officer":"Nodal Officer, Bharti Airtel"}'
  ```
- **Resumable Batch Ingestion Checkpoints (Section 16 Reliability):**
  ```bash
  # Resume an interrupted or partial batch job from its last checkpointed file / OCR page
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/parse_records.py ingest "<folder>" --case-id "$CYBERARC_CASE_ID" --resume-job <job_id>
  # Inspect batch job progress
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py job-status --job-id <job_id>
  ```
- **Administrator-Only PII Anonymised Export & Model SHA-256 Registry (FR-15.6, FR-15.9):**
  ```bash
  # Admin-only zero-leak verified PII anonymised export for model improvement
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py anonymize-export --admin "<admin_user>" --case-id "$CYBERARC_CASE_ID" --out "/tmp/case_anon.json"
  # Register active local model release (computes SHA-256 automatically from weight file or folder)
  python3 ~/.config/opencode/skills/cybercrime-investigation/scripts/cyber_db.py model-register --name "muse-glimmer-1.5" --version "30b-q8_0" --model-path "/path/to/model"
  ```
  Plain text investigative memos (`.txt`), scanned PDF OCR text, and Office documents are automatically indexed in `evidence_documents` + `evidence_documents_fts`, and unmapped extra telecom/bank CSV columns (such as `Device_Notes` or `Remarks`) are preserved in `extra_json` and surfaced in `summary` and `entity` queries.
- **Scanned Bilingual (Tamil + English) OCR Cross-Check:** `parse_records.py` runs Tesseract at 300 DPI with automatic `tam+eng` detection when Tamil traineddata is installed. Because Tesseract's multi-language mode can still introduce minor script noise on dense mixed-language scans, render and visually inspect the page image (using the `pdf` skill's `render_pages.py`) before quoting garbled Tamil narrative lines.
- **PDF Report SHA-256 Hash Table Wrapping:** When generating PDF investigative reports with ReportLab, always wrap 64-character SHA-256 hashes (and other long unbroken strings) in `Paragraph` objects using `fontName="Courier", fontSize=6.5, leading=8.5, wordWrap="CJK", splitLongWords=1` inside fixed `colWidths` columns (give the SHA-256 column at least `270pt` width on A4 so all 64 hex chars fit cleanly on a single line without orphan 2-char wraps, while `wordWrap="CJK"` prevents overflow on narrower tables).

## Indian Police Cybercrime Pivot Checklist (MHA / I4C / DoT SOP)

Verify and present every applicable pivot from the script JSON output with exact `(source_file, source_row_or_page)` provenance:

1. **SIM-Swap & Multi-SIM Handset Pivot:** Same IMEI used across multiple numbers, or same number across multiple IMEIs; cross-check CDR IMEI against CAF activation IMEI.
2. **Communication & Behavioral Indicators:** Top contacts (counts, duration, first/last call), busiest days/hours, night-time calls (`00:00–05:00`), call forwarding numbers, and sudden activity spikes.
3. **IPDR & CGNAT Disambiguation:** Shared public/source IPs across accounts/numbers. Explicitly check whether `source_port` / `public_port` is present — without port numbers, CGNAT IPs are shared by many subscribers and require ISP NAT syslog with port numbers before attribution.
4. **Financial Trail & Mule-Account Indicators:** Rapid credit-to-debit sweeps (`<= 30 min`), pass-through hops (`A -> B -> C`), round-amount transfers, and mismatch between bank KYC mobile and SMS-alert mobile.
5. **Cross-Record Timeline Correlation:** Calls/SMS or IPDR logins occurring within `±30 min` of high-value bank transfers.
6. **Evidence Gaps & Next Investigative Leads:** Active numbers missing CAF, downstream beneficiary accounts needing bank statements/KYC, missing CGNAT port logs, or rejected/unreadable rows.

## Strict Analytical & Formatting Guardrails

- **Mandatory Inline Evidence Citations:** Every single contact, count, busiest day, night call, bank account, amount, anomaly, and time correlation in your answer MUST include an inline proof citation copied verbatim from the script JSON (`citation`, `sample_file`/`sample_row_or_page`, `source_file`/`source_row_or_page`, `call_source`, `bank_source`, `credit_source`, `debit_source`) in the exact format `[file_name, Row N]` for CSV/Excel or `[file_name, Page N]` for PDFs (never write `Row N` for a `.pdf` file).
  - Example: `Top Contact Pair: 6653622663 -> 9828808678 (5 calls, 894s) [cdr_records.csv, Row 656]`
  - Example: `Top Debit Account: ACCOUNT_00478 (Rs. 4,32,927.24 across 30 txns) [bank_transactions.csv, Row 42]`
  - Example: `Same-Day Sweep: Federal Bank Rs. 24,000.00 on 2025-05-14 [kvbfedral.pdf, Page 4]`
- **Plain Formatting:** Always use plain ASCII arrows (`->`, `<->`, `+/-`), never LaTeX math symbols (`$\rightarrow$`, `$\leftrightarrow$`, `$\pm$`).
- **Indicator-Only Framing:** Never declare guilt, intent, conspiracy, or arrest recommendations. State factual observations only (e.g., `"indicator of potential mule-account pass-through requiring bank KYC verification"`).
- **Language Matching:** Reply in the officer's exact language (English, Tamil, or Tanglish) while preserving exact verified numbers, identifiers, and `[file_name, Row/Page N]` citations.
- **Follow-Up & Final Briefing Fidelity:** Even in multi-turn follow-up summaries or Tamil/English SP reports, carry forward every inline `[file_name, Row/Page N]` citation, every verified legal section from earlier turns (never drop sections like BNSS 94), exact IMEI-to-number ownership (never attribute one number's IMEI to another number), and exact time precision (never describe a `same_day_no_timestamp` date-only sweep as "within minutes" / "சில நிமிடங்களிலேயே").
- **No Cross-File Bank Name Assumption:** Never assign one file's bank name (e.g., from a PDF statement) to accounts coming from a different CSV/Excel file whose `bank_name_note` shows the bank name is absent — state clearly that the bank name must be verified from KYC/account master.
- **No Unprompted Legal Sections:** Do NOT add legal sections, IPC/BNS/IT Act citations, or statutory advice unless the user explicitly asks a legal question.
- **Mandatory Procedural Statutory Authority on Official Requisition / Freeze Notices (FR-12.4, BNSS 2023):** The rule against unprompted criminal offence sections does NOT apply to mandatory procedural requisition authority inside official police letters or Nodal Officer emails. Whenever the officer asks to draft a Bank Account Freeze / Lien / Debit-Freeze notice, KYC / Account Statement / IP-Log preservation notice, or TSP CDR/IPDR/CAF requisition email, ALWAYS cite the applicable procedural authority matching the incident date: **Section 94 of the Bharatiya Nagarik Suraksha Sanhita (BNSS), 2023** for compelling production/preservation of documents and electronic/digital records (KYC, statements, IP/login logs, CDR/IPDR) and **Section 106 BNSS, 2023** for police seizure/debit-freeze of suspected fraud proceeds (with mandatory forthwith Magistrate reporting under **Section 106(3) BNSS**) for incidents on or after 01-Jul-2024 — or **Section 91 CrPC, 1973** and **Section 102 CrPC, 1973** for incidents prior to 01-Jul-2024. (Reserve **Section 107 BNSS, 2023** strictly for court-ordered attachment/forfeiture/restoration applications approved by SP/CP, never as a unilateral police freeze authority.)
- **No Fabrication:** If a field, file, or record type (e.g., CAF or IPDR) is absent from the case folder, state plainly that it is not present in the uploaded records.
- **Report vs. Official Letter / Email Draft Rules (FR-4.3):** Every generated investigative report (e.g., SP Case Summary, Forensic Analysis Report — PDF, DOCX, or Markdown) MUST include: case number, generating officer/user, timestamp, every source file's name and SHA-256 hash (copied verbatim from `/tmp/case.db` `source_files` or `scan`), and the exact verbatim disclaimer `"This document is a processed extract. Original files are preserved unaltered."` Official letters (e.g., BNSS Sec 94 TSP/Bank notices) and email drafts MUST include case number, generating officer/user, and timestamp, and MUST NOT include source file names, SHA-256 hashes, or that processed-extract disclaimer.
- **Zero Unfilled Placeholders — Ask Officer First (FR-12.3):** Before generating any final investigative report, official notice/letter, or email draft, verify whether mandatory fields (case/crime number, police station, IO name/designation, recipient TSP/bank nodal officer details, response deadline) are present in the case records or conversation. If any mandatory field is missing, STOP and ask the officer to provide those missing mandatory fields FIRST before creating the final file — never invent fake values and never leave `[________]` placeholders in final documents unless the officer explicitly instructs you to produce a blank draft template right now.
