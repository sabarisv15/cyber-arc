# Cyber-Arc Cybercrime Investigation Harness & Per-Session Sandbox

Offline, air-gap-ready Tamil/English **Cyber-Arc** harness built on the ArcNave General Harness & per-session Bubblewrap sandbox base, adding deterministic cybercrime forensic ingestion/correlation, an offline 106-Act Indian Legal SQLite database (`legal.db`), a `/legal` bare-act lookup command, and tamper-evident SHA-256 prompt audit logging.

---

## Windows One-Click Setup (Sandbox + Cyber-Arc Harness + UI)

1. **Unzip** this bundle anywhere on Windows (for example `C:\ArcNave-Harness\`).
2. **Double-click `Install-ArcNave-Windows.bat`** — automatically sets up WSL2 Ubuntu, Bubblewrap per-session sandboxing, OCR (Tamil + English), PDF/LibreOffice/Python libraries, the ArcNave runtime engine, all 19 skills, `/legal` command, plugins, and Desktop / Start Menu shortcuts.
3. **Double-click `Start-ArcNave-UI.bat`** anytime to launch the sandboxed server and open the **ArcNave Web UI**.
4. **Stop anytime:** double-click `Stop-ArcNave-UI.bat`.

---

## Folder Structure

```text
harness/
├── Install-ArcNave-Windows.bat            # Windows double-click installer (shared ArcNave base)
├── Start-ArcNave-UI.bat                   # Windows double-click launcher (shared ArcNave base)
├── Stop-ArcNave-UI.bat                    # Stops the background sandboxed server
├── README.md                              # Setup, sandbox & capability guide
├── config/
│   ├── AGENTS.md                          # Cybercrime investigation & universal verification rules
│   ├── commands/
│   │   └── legal.md                       # /legal slash command backed by offline legal.db
│   ├── opencode.muse15.jsonc              # Meta Muse Glimmer 1.5 30B config (GCloud / local GPU)
│   ├── opencode.jsonc                     # Self-hosted offline vLLM Gemma 4 config
│   └── opencode.adaption.example.jsonc    # Alternative hosted API config
├── plugins/
│   ├── session-sandbox/
│   │   └── index.ts                       # Per-session Bubblewrap isolation & <=15p visual PDF auto-attach
│   └── cybercrime-guardrails/
│       └── index.ts                       # Tamper-evident SHA-256 prompt & context audit logger
├── sandbox/
│   ├── install.sh                         # One-command installer (--muse15 | --vllm | --adaption)
│   ├── run-chat.sh                        # Per-case fresh Bubblewrap launcher (read-only /workspace/evidence)
│   ├── run-server.sh                      # Multi-case server launcher with per-session isolation & audit log
│   └── Dockerfile                         # Reproducible air-gap-ready Ubuntu sandbox image
├── skills/                                # 19 skills (14 shared general + 5 cybercrime & Indian law)
│   ├── cybercrime-investigation/          # SHA-256 scan gate, CDR/IPDR/CAF/bank parsers & SQLite correlation
│   ├── indian-legal-core/                 # Offline 31 MB legal.db (106 Acts/Rules) + legal_lookup.py
│   ├── indian-criminal-law/               # BNS / BNSS / BSA / IPC / CrPC / IEA procedures
│   ├── indian-cyber-telecom-law/          # IT Act, DoT/Telecom rules, DPDP Act & intermediary compliance
│   ├── indian-banking-finance-law/        # PMLA, RBI/NPCI/UPI dispute & freeze procedures
│   └── ...                                # 14 general document, OCR, Office & analytics skills
├── specs/
│   ├── requirements-core.txt              # Pinned Python OCR/PDF/data dependencies
│   └── vllm-gemma4-serving.sh             # Local GPU model server reference script
└── windows/                               # Windows PowerShell & Inno Setup scripts (shared ArcNave base)
```

---

## Linux / macOS / WSL2 Installation

```bash
# Default GPU setup (Meta Muse Glimmer 1.5 30B via local llama-server)
bash sandbox/install.sh --muse15

# Offline self-hosted vLLM Gemma 4 31B
bash sandbox/install.sh --vllm

# Air-gapped machine (runtime already pre-installed)
bash sandbox/install.sh --muse15 --skip-opencode
```

## Running Isolated Cases

```bash
# Single-case isolated CLI / TUI sandbox (case folder mounted read-only at /workspace/evidence)
bash sandbox/run-chat.sh /path/to/case_folder

# Multi-case sandboxed server for ArcNave Web / Desktop UI
bash sandbox/run-server.sh /path/to/cases_root --host 127.0.0.1 --port 4096
```

## License & Attribution

Incorporates MIT-licensed open-source software from **OpenCode** (Copyright © 2026 Anomaly). See the repository root [`LICENSE`](../LICENSE).
