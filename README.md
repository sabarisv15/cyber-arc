# Cyber-Arc

Unified monorepo for **Cyber-Arc** — combining the ArcNave UI (Web & Windows Desktop), the shared per-session Bubblewrap sandbox & deployment stack from ArcNave, and the offline Tamil/English **Cybercrime Investigation Harness** (19 skills + offline 106-Act Indian Legal SQLite corpus `legal.db`).

## Repository Layout

```text
cyber-arc/
├── ui/                  # ArcNave UI (Desktop + Web, shared with ArcNave)
├── harness/             # Cyber-Arc Cybercrime Investigation Harness (19 skills, offline legal.db, guardrails & per-session sandbox)
├── docs/                # Architecture documentation and deployment runbook
└── deploy/              # Shared Linux GPU server, systemd, preflight & Windows deployment scripts
```

## Key Capabilities

- **Shared ArcNave UI + Cyber Desk Right-Sidebar Plugin:** Keeps the ArcNave Desktop/Web shell and left case/session sidebar untouched, adding the built-in animated `Cyber Desk` right-sidebar plugin (`ui/packages/desktop/plugins/cyber-case/`) for read-only evidence intake, CDR/Bank lead actions, on-demand `/legal` lookup, English/Tamil switching, document generation, and append-only audit export.
- **19 Specialized Skills (14 General + 5 Cybercrime & Indian Law):** Covers PDF visual+text auto-attach & Tamil/English OCR, spreadsheets, financial reconciliation, deterministic CDR/IPDR/CAF/bank forensic ingestion & correlation, and offline Indian statutory lookup.
- **Offline Indian Legal Corpus (`legal.db`):** Bundled 31 MB SQLite + FTS5 database across 106 Indian Acts/Rules (BNS, BNSS, BSA, IPC, CrPC, IEA, IT Act, PMLA, DPDP Act, RBI/SEBI/Telecom rules) with a `/legal` command and Tamil legal keyword support.
- **Tamper-Evident Audit Trail:** Per-case SHA-256 prompt and context audit logging (`plugins/cybercrime-guardrails`) alongside strict cross-session isolation so separate cases never share files, `/tmp/case.db`, or chat history.

## Quick Links

- **Cyber-Arc Harness Documentation:** [`docs/CYBER-ARC-HARNESS.md`](docs/CYBER-ARC-HARNESS.md)
- **Deployment Audit & Runbook:** [`docs/DEPLOYMENT-AUDIT-AND-RUNBOOK.md`](docs/DEPLOYMENT-AUDIT-AND-RUNBOOK.md)
- **Harness & Local Sandbox Setup:** [`harness/README.md`](harness/README.md)
- **GCloud / Linux GPU Deployment:** [`deploy/gcloud/README.md`](deploy/gcloud/README.md)
- **Windows Desktop Build:** [`ui/START-HERE.md`](ui/START-HERE.md)

## License & Attribution

Cyber-Arc incorporates MIT-licensed open-source software from **OpenCode** (Copyright © 2026 Anomaly). Full license texts and third-party notices are preserved in [`LICENSE`](LICENSE) and [`ui/packages/desktop/THIRD_PARTY_NOTICES.md`](ui/packages/desktop/THIRD_PARTY_NOTICES.md).
