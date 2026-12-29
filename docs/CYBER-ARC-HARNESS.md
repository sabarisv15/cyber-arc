# Cyber-Arc Harness Architecture & Additions

This document records everything added and modified in **Cyber-Arc** relative to the upstream OpenCode V2 harness and the shared **ArcNave** General Harness base.

The ArcNave UI (`ui/`), core Windows bootstrapper architecture (`harness/windows/`), and Linux server deployment structure (`deploy/`) are shared from ArcNave, extended in Cyber-Arc with a dedicated local PostgreSQL database and cybercrime sandbox environment.

---

## 1. Local PostgreSQL Case, Auth & Audit Database (`harness/db/`)

| Component | Addition over Upstream OpenCode V2 & ArcNave General Base |
| --- | --- |
| `db/schema.sql` | Defines 25 PostgreSQL tables covering user authentication (`users`, `user_sessions`), local model registry (`model_registry`), case records (`cases`, `source_files`), resumable batch ingestion checkpoints (`ingestion_jobs`, `ingestion_job_items`), case-isolated forensic evidence tables (`cdr_records`, `ipdr_records`, `caf_records`, `bank_transactions`, `cell_towers`, `ncrp_trail`, `chat_messages`, `email_records`, `evidence_media`, `evidence_documents` with native GIN `tsvector` full-text index, `ocr_pages`, `rejected_rows`), reusable templates and versioned generated outputs (`document_templates` with managed storage path and detected placeholder metadata, `generated_documents` with automatic model version and SHA-256 recording), per-case persistent chat memory (`case_chat_sessions` with model version and SHA-256, `case_chat_messages`, `case_chat_summaries`), and a strictly append-only `audit_log` protected by both `REVOKE UPDATE, DELETE, TRUNCATE` and PostgreSQL `BEFORE UPDATE OR DELETE OR TRUNCATE` triggers. |
| `sandbox/init-postgres.sh` | Idempotent local PostgreSQL initializer that enforces loopback-only binding (`listen_addresses = '127.0.0.1'`), disables case-data SQL query logging (`log_statement = 'none'`), enables `scram-sha-256` authentication on loopback TCP and Unix sockets (supporting `--unshare-net` Bubblewrap sandboxes), provisions least-privilege `cyberarc_owner` and `cyberarc_app` roles, applies `db/schema.sql`, and writes runtime credentials to `~/.config/opencode/cyberarc-pg.env` (`chmod 600`). |

---

## 2. Configuration & Operating Rules (`harness/config/`)

| Component | Change / Addition over Upstream OpenCode V2 & ArcNave General Base |
| --- | --- |
| `AGENTS.md` | Adds cybercrime investigative workflow rules on top of universal verification rules: deterministic Python + PostgreSQL analysis for all CDR, IPDR, CAF, bank, and text records; read-only evidence handling; explicit separation of direct victim losses from multi-layer pass-through hops; Tamil/English bilingual support; and retrieval-first statutory verification against `legal.db`. |
| `commands/legal.md` | Adds the `/legal` slash command for direct offline lookup of Indian statutory sections and legal procedures from `legal.db`. |
| `opencode.muse15.jsonc` | Uses the shared ArcNave Meta Muse Glimmer 1.5 30B configuration (`1M` context, vision, speculative decoding, cross-session tool blocking, web/browser/MCP deny policies) and adds read-only `/workspace/evidence/*` permissions (`read` / `external_directory` allow, `edit` deny). |
| `opencode.jsonc` | Offline vLLM Gemma 4 31B IT profile with air-gapped policies and read-only `/workspace/evidence/*` permissions. |
| `opencode.adaption.example.jsonc` | Alternative API profile for testing with `/workspace/evidence/*` permissions. |

---

## 3. Plugins (`harness/plugins/`)

| Plugin | Origin | Role |
| --- | --- | --- |
| `session-sandbox/index.ts` | Extended from ArcNave | Isolates each chat session inside its own Bubblewrap Copy-on-Write OverlayFS workspace (`/tmp/opencode-sessions/<sessionID>/work` and private `/tmp`), forwards `CYBERARC_*` PostgreSQL environment variables, bind-mounts the local PostgreSQL Unix socket directory and separate versioned output directory inside the sandbox while keeping evidence folders read-only, auto-attaches visual pages for `<= 15`-page PDFs, enforces deterministic output hygiene, and cleans up session upload artifacts on deletion. |
| `cybercrime-guardrails/index.ts` | Added in Cyber-Arc | Writes tamper-evident SHA-256 prompt, tool-call, and session audit records (including active model version and model SHA-256 hash) directly to PostgreSQL `audit_log` (append-only) and persists per-case chat messages into `case_chat_messages` with strict cross-case session isolation. |

---

## 4. Skills (`harness/skills/` — 19 Total)

### A. 14 General Skills (Shared with ArcNave)
`analyze`, `audit-support`, `data-visualization`, `docx`, `explore-data`, `financial-statements`, `pdf` (including Tamil/English 300 DPI OCR, ReportLab long-string table wrapping, and `keepWithNext` / `KeepTogether` heading pagination), `pptx`, `reconciliation`, `sql-queries`, `statistical-analysis`, `validate-data`, `variance-analysis`, and `xlsx`.

### B. 5 Cybercrime & Indian Law Skills (Added in Cyber-Arc)

| Skill | Purpose & Bundled Assets |
| --- | --- |
| `cybercrime-investigation` | End-to-end deterministic forensic pipeline (`scripts/`): PostgreSQL case/auth/role/versioning/cross-case/audit/chat module (`cyber_db.py`) with `bcrypt` password hashing, backend IO vs Admin role separation, automatic active model version and weight-directory SHA-256 registration/auditing across every chat session and generated document, Administrator-only PII anonymisation export with deterministic salted pseudonymisation and zero-leak verification, reusable officer document template store and auto-placeholder filler (`{{key}}`, `<<key>>`, `[KEY]`, including split-run DOCX, companion PDF via LibreOffice/ReportLab, plain-text email drafts, mandatory disclaimer separation, and zero-unfilled-placeholder refusal gate), `COPY FROM STDIN` bulk ingestion, and `pg_temp` case-isolated views; SHA-256 file inventory, scan gate, and resumable fault-isolated PostgreSQL batch ingestion (`parse_records.py`) with per-file transaction commits, single-file failure isolation, page-by-page OCR confidence scoring and checkpointing (`ocr_pages` + `--resume-job`), supporting CDR, IPDR, CAF, bank statements, PDFs, scanned Tamil/English PDFs (300 DPI Tesseract `tam+eng`), spreadsheets, archives, emails, chats, and `.txt` field/CCTV memos with strict date/duration validation and extra-column JSONB preservation (`extra_json`); plus deterministic cross-source correlation (`analyze_case.py`) with case-isolated summaries, entity 360 profiling, cross-case phone/IMEI/bank/IP/name matching, native PostgreSQL GIN full-text search (English + Tamil), balanced per-transaction CDR-to-Bank time-window matching, and multi-hop money-trail tracing. |
| `indian-legal-core` | Bundles an offline 31 MB SQLite + FTS5 corpus (`data/legal.db`) covering 106 Indian Acts and Rules alongside `harness/skills/indian-legal-core/scripts/legal_lookup.py` (punctuation-safe FTS5 search, Tamil legal keyword translation, exact section lookup, and chronological BNS/BNSS/BSA vs IPC/CrPC/IEA enforceability + exact statutory-threshold verification rules). |
| `indian-criminal-law` | Structured legal reference for BNS 2023, BNSS 2023, BSA 2023, IPC 1860, CrPC 1973, and IEA 1872 covering offences, arrest/notice procedure, electronic evidence certification, and remand/bail workflows. |
| `indian-cyber-telecom-law` | Structured reference for the IT Act 2000, Intermediary Guidelines, CERT-In directions, Telecommunications Act / DoT subscriber rules, and DPDP Act compliance. |
| `indian-banking-finance-law` | Structured reference for PMLA 2002, BNSS property attachment / account freeze procedures, RBI/NPCI/UPI dispute guidelines, and NCRP 1930 workflows. |

---

## 5. Dedicated Cyber-Arc Sandbox & Dependencies (`harness/sandbox/`, `harness/specs/`, `harness/windows/`)

Built on the verified ArcNave Ubuntu + Bubblewrap + OCR + LibreOffice + OpenCode V2 sandbox environment with local PostgreSQL integrated directly:

- `specs/requirements-core.txt`: Adds `psycopg[binary]>=3.2.0` and `bcrypt>=4.1.0` alongside the shared document/OCR Python dependencies.
- `sandbox/Dockerfile`: Installs `postgresql` and `postgresql-client` inside the dedicated Cyber-Arc sandbox image and copies `db/schema.sql`, `sandbox/init-postgres.sh`, `config/commands/`, and `config/opencode.muse15.jsonc`.
- `sandbox/install.sh`: Installs `db/schema.sql` and `sandbox/init-postgres.sh` alongside `AGENTS.md`, `commands/`, `opencode.jsonc`, `plugins/`, and all 19 `skills/`, and initializes local PostgreSQL automatically.
- `sandbox/run-chat.sh`: Starts/verifies local loopback PostgreSQL, sources `~/.config/opencode/cyberarc-pg.env`, mounts the evidence folder strictly read-only at `/workspace/evidence`, mounts the PostgreSQL Unix socket and separate versioned output directory inside the Bubblewrap sandbox, and passes `CYBERARC_*` variables into the session.
- `sandbox/run-server.sh`: Starts/verifies local loopback PostgreSQL and exports `CYBERARC_*` connection variables before launching the multi-case OpenCode server.
- `windows/wsl-bootstrap.sh` and `deploy/gcloud/setup-vm.sh`: Install `postgresql` and `postgresql-client` and run `sandbox/init-postgres.sh` automatically during WSL2 and Linux VM setup.

---

## 6. Attribution

Cyber-Arc builds on MIT-licensed open-source software from **OpenCode** (Copyright © 2026 Anomaly). All upstream copyright and license notices are preserved in [`LICENSE`](../LICENSE) and [`ui/packages/desktop/THIRD_PARTY_NOTICES.md`](../ui/packages/desktop/THIRD_PARTY_NOTICES.md).
