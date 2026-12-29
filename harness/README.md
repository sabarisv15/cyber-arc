# Cyber-Arc Cybercrime Investigation Harness & Per-Session Sandbox

Offline, air-gap-ready Tamil/English **Cyber-Arc** harness built on the ArcNave General Harness & per-session Bubblewrap sandbox base, adding deterministic cybercrime forensic ingestion/correlation, an offline 106-Act Indian Legal SQLite database (`legal.db`), a `/legal` bare-act lookup command, and tamper-evident SHA-256 prompt audit logging.

---

## Windows One-Click Setup (Sandbox + Cyber-Arc Harness + UI)

1. **Unzip** this bundle anywhere on Windows (for example `C:\ArcNave-Harness\`).
2. **Double-click `Install-ArcNave-Windows.bat`** — automatically sets up WSL2 Ubuntu, Bubblewrap per-session sandboxing, OCR (Tamil + English), PDF/LibreOffice/Python libraries, the ArcNave runtime engine, all 19 skills, `/legal` command, plugins, and Desktop / Start Menu shortcuts.
3. **Double-click `Start-ArcNave-UI.bat`** anytime to launch the sandboxed server and open the **ArcNave Web UI**.
4. **Stop anytime:** double-click `Stop-ArcNave-UI.bat`.

### Windows installer with the native desktop app

The single-file Windows installer (desktop UI + this harness + ArcSand) is built from the repository root with `deploy\windows\Build-ArcNave-Desktop.bat`; see `deploy/windows/README.txt`. It installs as its own product (**Cyber-Arc**, `CyberArc.exe`, `%LOCALAPPDATA%\Programs\Cyber-Arc`) and can sit next to an ArcNave installation. When `CyberArc.exe` is installed next to this harness, `Start-ArcNave-UI.bat` opens the native app and only falls back to the browser when it is absent.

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
│   │   ├── index.ts                       # Per-session Bubblewrap isolation & <=15p visual PDF auto-attach
│   │   └── arcsand.ts                     # ArcSand HTTP backend (Windows/macOS: commands run in a container)
│   └── cybercrime-guardrails/
│       └── index.ts                       # Tamper-evident SHA-256 prompt & context audit logger
├── sandbox/
│   ├── install.sh                         # One-command installer (--muse15 | --vllm | --adaption)
│   ├── install-opencode.sh                # Version-pinned, SHA-256 verified runtime CLI installer
│   ├── opencode-cli.sha256                # Pinned digests of the runtime CLI release assets
│   ├── init-postgres.sh                   # Local loopback PostgreSQL role, database & schema setup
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
├── tests/
│   └── arcsand-backend/                   # End-to-end test of the ArcSand backend (real CLI + real ArcSand)
└── windows/                               # Windows PowerShell scripts (WSL2 setup, start/stop; shared ArcNave base)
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

## Sandbox backends (who runs the assistant's shell commands)

`plugins/session-sandbox` picks one backend per command, in this order:

| # | Backend | When it is used | Where the command runs |
|---|---|---|---|
| 1 | **Bubblewrap** (`bwrap`) | Linux / WSL2 with Bubblewrap installed (`OPENCODE_SESSION_BWRAP=auto`, the default) | On the host, inside a per-session Bubblewrap namespace. Unchanged from earlier releases and always preferred when available. |
| 2 | **ArcSand** (HTTP, `arcsand.ts`) | `ARCSAND_URL` is set, or the host is Windows/macOS and `http://127.0.0.1:8085/healthz` answers | Inside an ArcSand sandbox (a Docker container on Windows/macOS). The host only starts a small client that forwards the request; the command text never reaches a host shell. |
| 3 | Legacy per-session folders | No Bubblewrap and no ArcSand | On the host, with a private working folder but **no isolation**. A warning is printed once. |

The Cyber-Arc desktop app sets `ARCSAND_URL=http://127.0.0.1:8085` automatically when it is installed with its `sandbox\` folder (see `deploy/windows/README.txt`), so on Windows and macOS backend 2 is the default.

**Fail-closed:** when `ARCSAND_URL` is set and ArcSand cannot be reached (not installed, stopped, wrong token), the command is refused with exit code 125 and the message `The command was not run on the host`. It is never run unsandboxed. Opt out explicitly with `ARCSAND_ALLOW_HOST_FALLBACK=1`. Without `ARCSAND_URL`, set `ARCSAND_REQUIRED=1` to refuse commands instead of using backend 3.

### How files move with the ArcSand backend

| Inside the sandbox | On the host | Direction |
|---|---|---|
| `/workspace/work` (working directory) | `<session root>/<session>/work` | both ways, before and after every command |
| `/tmp` | `<session root>/<session>/tmp` | both ways |
| `/workspace/input` (`$SESSION_INPUT_DIR`) | the project folder the chat was opened in | host to sandbox only; the project folder is never modified |
| `/home/user/.config/opencode/skills` | the harness `skills/` folder | host to sandbox only |

The read/write/edit tools accept the sandbox paths above and are redirected to the matching host files, so the assistant sees one consistent file tree.

### ArcSand settings

| Variable | Default | Meaning |
|---|---|---|
| `ARCSAND_URL` | unset (desktop bundle: `http://127.0.0.1:8085`) | ArcSand address. Setting it makes ArcSand mandatory (fail-closed). |
| `ARCSAND_API_TOKEN` | read from the ArcSand `.env` | Bearer token. Looked up in `ARCSAND_ENV_FILE`, `~/Library/Application Support/<Product>/sandbox/.env` (macOS), `<harness>/../sandbox/.env` and `%LOCALAPPDATA%\Programs\<Product>\sandbox\.env` (Windows). |
| `ARCSAND_TEMPLATE` | `arcsand-cyber:latest` | Sandbox template image; must be one ArcSand has loaded. |
| `ARCSAND_REQUIRED` | `0` | `1`: refuse commands when no sandbox backend is available. |
| `ARCSAND_ALLOW_HOST_FALLBACK` | `0` | `1`: allow unsandboxed host execution when `ARCSAND_URL` is set but unreachable. |
| `ARCSAND_COMMAND_TIMEOUT_SECS` | `3600` | Upper bound for one command. |
| `ARCSAND_SYNC_MAX_FILE_MB` / `ARCSAND_SYNC_MAX_TOTAL_MB` / `ARCSAND_SYNC_MAX_FILES` | `256` / `2048` / `20000` | Copy limits per direction. Larger files are skipped and named in a note on stderr. |
| `OPENCODE_SESSION_BWRAP` | `auto` | `0` disables Bubblewrap (forces backend 2 or 3 on Linux). |

### Known limits of the ArcSand backend

- Files deleted on the host are not deleted in the sandbox (and the reverse); only new and changed files are copied.
- A project folder that is the filesystem root or the home folder is not copied.
- The sandbox of a session is removed when the session is deleted through a running server; otherwise ArcSand's idle auto-suspend applies.
- The local PostgreSQL Unix socket and `cyberarc-pg.env` are bound into Bubblewrap sandboxes only. They are **not** forwarded into ArcSand containers, so the PostgreSQL-backed parts of `cybercrime-investigation` (`cyber_db.py`) need the Bubblewrap backend (Linux/WSL2) or a database reachable from inside the container. Only `CYBERARC_CASE_ID`, `CYBERARC_USER`, `CYBERARC_ROLE`, `CYBERARC_MODEL_VERSION` and `CYBERARC_MODEL_SHA256` are passed into ArcSand.
- Verified end to end on Linux against a real ArcSand server (`tests/arcsand-backend/run.sh`). The Windows and macOS code paths (PowerShell / `cmd.exe` launch line, Docker backend) are covered by unit checks and a PowerShell 7 launch test only; they have not been run on real Windows or macOS hosts.

### Testing the ArcSand backend

```bash
# Needs Linux, bubblewrap, python3 with the ArcSand dependencies, the pinned OpenCode CLI
OPENCODE_BIN=~/.opencode/bin/opencode ARCSAND_DIR=/path/to/arcsand bash tests/arcsand-backend/run.sh
```

---

## Runtime CLI supply chain

The OpenCode runtime is never installed by piping a script from the network into a shell. `sandbox/install-opencode.sh` downloads the release archive for the version pinned in `sandbox/opencode-cli.sha256`, verifies its SHA-256 against that file, and only then installs it (`--archive FILE` verifies and installs an offline copy). `sandbox/install.sh`, `sandbox/Dockerfile` and `windows/wsl-bootstrap.sh` all use it. `sandbox/opencode-cli.sha256` and `deploy/windows/cli-sha256.txt` are kept identical by `scripts/update-cli-pins.sh`.

---

## Ports

The harness server listens on **4096** everywhere (`sandbox/run-server.sh`, `windows/wsl-bootstrap.sh`, `windows/start-ui.ps1`, and the launchers in `deploy/windows/`). Override with `ARCNAVE_PORT` (preferred) or `OPENCODE_PORT`. ArcSand listens on `127.0.0.1:8085`.

---

## License & Attribution

Incorporates MIT-licensed open-source software from **OpenCode** (Copyright © 2026 Anomaly). See the repository root [`LICENSE`](../LICENSE).
