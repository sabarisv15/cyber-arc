# Cyber-Arc Harness Architecture & Additions

This document records everything added and modified in **Cyber-Arc** relative to the upstream OpenCode V2 harness and the shared **ArcNave** General Harness base.

The base ArcNave UI shell (`ui/`), per-session Bubblewrap sandbox plugin (`harness/plugins/session-sandbox/`), Windows bootstrap scripts (`harness/windows/`), dependency specs (`harness/specs/`), and deployment stack (`deploy/`) are shared directly from ArcNave. Cyber-Arc adds one self-contained built-in UI plugin (`ui/packages/desktop/plugins/cyber-case/`) for the right sidebar while keeping the left case/session sidebar and all core Rust files untouched.

---

## 1. Configuration & Operating Rules (`harness/config/`)

| Component | Change / Addition over Upstream OpenCode V2 & ArcNave General Base |
| --- | --- |
| `AGENTS.md` | Adds cybercrime investigative workflow rules on top of universal verification rules: deterministic Python/SQLite analysis for all CDR, IPDR, CAF, bank, and text records; read-only evidence handling; explicit separation of direct victim losses from multi-layer pass-through hops; Tamil/English bilingual support; and retrieval-first statutory verification against `legal.db`. |
| `commands/legal.md` | Adds the `/legal` slash command for direct offline lookup of Indian statutory sections and legal procedures from `legal.db`. |
| `opencode.muse15.jsonc` | Uses the shared ArcNave Meta Muse Glimmer 1.5 30B configuration (`1M` context, vision, speculative decoding, cross-session tool blocking, web/browser/MCP deny policies) and adds read-only `/workspace/evidence/*` permissions (`read` / `external_directory` allow, `edit` deny). |
| `opencode.jsonc` | Offline vLLM Gemma 4 31B IT profile with air-gapped policies and read-only `/workspace/evidence/*` permissions. |
| `opencode.adaption.example.jsonc` | Alternative API profile for testing with `/workspace/evidence/*` permissions. |

---

## 2. Plugins (`harness/plugins/`)

| Plugin | Origin | Role |
| --- | --- | --- |
| `session-sandbox/index.ts` | Shared with ArcNave | Isolates each chat session inside its own Bubblewrap Copy-on-Write OverlayFS workspace (`/tmp/opencode-sessions/<sessionID>/work` and private `/tmp`, isolating `/tmp/case.db` per case), auto-attaches visual pages for `<= 15`-page PDFs, enforces deterministic output hygiene, and cleans up session upload artifacts on deletion. |
| `cybercrime-guardrails/index.ts` | Added in Cyber-Arc | Appends tamper-evident SHA-256 hash records of prompts and session metadata to `OPENCODE_AUDIT_LOG` (`/tmp/opencode_audit.jsonl` by default) for chain-of-custody traceability. |

---

## 3. Skills (`harness/skills/` — 19 Total)

### A. 14 General Skills (Shared with ArcNave)
`analyze`, `audit-support`, `data-visualization`, `docx`, `explore-data`, `financial-statements`, `pdf` (including Tamil/English 300 DPI OCR, ReportLab long-string table wrapping, and `keepWithNext` / `KeepTogether` heading pagination), `pptx`, `reconciliation`, `sql-queries`, `statistical-analysis`, `validate-data`, `variance-analysis`, and `xlsx`.

### B. 5 Cybercrime & Indian Law Skills (Added in Cyber-Arc)

| Skill | Purpose & Bundled Assets |
| --- | --- |
| `cybercrime-investigation` | End-to-end deterministic forensic pipeline (`scripts/`): SHA-256 file inventory, scan gate, and unified SQLite + FTS5 case database ingestion (`parse_records.py`) supporting CDR, IPDR, CAF, bank statements, PDFs, scanned Tamil/English PDFs (300 DPI Tesseract `tam+eng`), spreadsheets, archives, emails, chats, and `.txt` field/CCTV memos with strict date/duration validation and extra-column JSON preservation (`extra_json`), plus deterministic cross-source correlation (`analyze_case.py`) with balanced per-transaction CDR-to-Bank time-window matching, IMEI/handset swaps, shared IP/tower links, and multi-hop money-trail tracing. |
| `indian-legal-core` | Bundles an offline 31 MB SQLite + FTS5 corpus (`data/legal.db`) covering 106 Indian Acts and Rules alongside `scripts/legal_lookup.py` (punctuation-safe FTS5 search, Tamil legal keyword translation, exact section lookup, and chronological BNS/BNSS/BSA vs IPC/CrPC/IEA enforceability + exact statutory-threshold verification rules). |
| `indian-criminal-law` | Structured legal reference for BNS 2023, BNSS 2023, BSA 2023, IPC 1860, CrPC 1973, and IEA 1872 covering offences, arrest/notice procedure, electronic evidence certification, and remand/bail workflows. |
| `indian-cyber-telecom-law` | Structured reference for the IT Act 2000, Intermediary Guidelines, CERT-In directions, Telecommunications Act / DoT subscriber rules, and DPDP Act compliance. |
| `indian-banking-finance-law` | Structured reference for PMLA 2002, BNSS property attachment / account freeze procedures, RBI/NPCI/UPI dispute guidelines, and NCRP 1930 workflows. |

---

## 4. Sandbox & Installer Hooks (`harness/sandbox/`)

Built directly on the shared ArcNave `sandbox/` scripts with four targeted additions for cybercrime investigations:

- `install.sh`: Copies `config/commands/` alongside `AGENTS.md`, `opencode.jsonc`, `plugins/`, and all 19 `skills/`.
- `run-chat.sh`: Mounts the input case directory read-only at `/workspace/evidence` (in addition to `/workspace/work/evidence` and `/workspace/input`) and passes `OPENCODE_AUDIT_LOG`, `MUSE_BASE_URL`, and `MUSE_API_KEY` into the sandbox.
- `run-server.sh`: Exports `OPENCODE_AUDIT_LOG` for multi-case server deployments.
- `Dockerfile`: Copies `config/commands/` and `config/opencode.muse15.jsonc` and sets `OPENCODE_AUDIT_LOG=/tmp/opencode_audit.jsonl`.

---

## 5. Built-In UI Right-Sidebar Plugin (`ui/packages/desktop/plugins/cyber-case/`)

Implemented as an official Tier 1 built-in plugin (Contract `1.22`), automatically embedded into both Windows Desktop and Web WASM builds by `apps/desktop/embed_plugins.rs` with zero changes to the left sidebar or core Rust code.

| Area | Addition in `cyber-case` |
| --- | --- |
| Case Pulse Header (`views/header.js`, `views/dialogs.js`) | Compact top strip with animated SVG shield (`icons/cyber-shield.svg`), clickable Crime No. / Station / District / Incident Date / Officer metadata editor, pulsing green read-only/offline indicator, instant `EN / தமிழ்` bilingual toggle (`i18n.js`), inactivity auto-lock & manual PIN screen lock, and animated indeterminate progress bar + shimmer status during scans or analysis. |
| Tab 1 — Evidence (`views/evidence.js`, `classify.js`) | Read-only folder scan excluding `output/` and `templates/`, animated readiness progress ring & odometer count, per-file subset checkboxes, 1-tap record-type reclassification chips (`CDR`, `IPDR`, `CAF`, `Bank`, `Chat/Email`, `Other`), scanned-document OCR flagging, click-to-preview, and bottom action rail (`Scan & SHA-256`, `Parse Selected`, `Local OCR`). |
| Tab 2 — Leads & Legal (`views/leads.js`) | Single-line entity profile lookup (phone, IMEI, account, UPI, IP), inline `±15m / ±30m / ±60m` `CDR × Bank` window switcher, four spring-animated investigation tiles (`CDR × Bank Correlation`, `Pattern & Financial Alerts`, `Cross-Case Link Check`, `What Next? & Case Brief`), and strictly on-demand `/legal` offline statutory lookup with Legal Cell verification notice. |
| Tab 3 — Outputs & Audit (`views/outputs.js`, `state.js`) | Four one-tap document generators (`Case Report PDF`, `Telecom Notice DOCX`, `Bank Freeze Letter DOCX`, `Email Draft TXT`), collapsible `Saved Templates` selector, separated `Generated Outputs` list (`output/`), and an append-only per-case audit trail (no edit or delete controls) with one-click JSONL export. |

---

## 6. Attribution

Cyber-Arc builds on MIT-licensed open-source software from **OpenCode** (Copyright © 2026 Anomaly). All upstream copyright and license notices are preserved in [`LICENSE`](../LICENSE) and [`ui/packages/desktop/THIRD_PARTY_NOTICES.md`](../ui/packages/desktop/THIRD_PARTY_NOTICES.md).
