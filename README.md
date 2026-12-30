<p align="center">
  <picture>
    <source srcset=".github/assets/logo-dark.png" media="(prefers-color-scheme: dark)">
    <source srcset=".github/assets/logo-light.png" media="(prefers-color-scheme: light)">
    <img src=".github/assets/logo-light.png" alt="arcnave: arc cyber" width="420">
  </picture>
</p>

<p align="center">
  Offline, air-gap-ready bilingual (Tamil &amp; English) AI assistant for cybercrime investigation.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-184785?style=flat-square" /></a>
  <img alt="Mode: 100% Offline Ready" src="https://img.shields.io/badge/Deployment-Air--Gapped%20%2F%20Offline-D97706?style=flat-square" />
  <img alt="Models: OpenAI-Compatible" src="https://img.shields.io/badge/Models-Any%20OpenAI--Compatible-0F172A?style=flat-square" />
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#model-configuration">Models</a> ·
  <a href="#investigation-capabilities">Capabilities</a> ·
  <a href="#documentation">Documentation</a>
</p>

---

**Cyber-Arc** is a unified, offline-first cybercrime investigation platform built on the shared **ArcNave UI** and **Arc Harness** sandbox architecture. It equips investigating officers with deterministic forensic parsing (CDR, IPDR, CAF, bank trails), bilingual Tamil/English OCR, an offline 106-Act Indian Legal database (`legal.db`), and tamper-evident SHA-256 audit trails.

Cyber-Arc is **model-agnostic** — deploy it with any local OpenAI-compatible LLM or Vision LLM server (`llama.cpp`, `vLLM`, `Ollama`) inside an air-gapped station PC or private departmental GPU server with zero outbound internet traffic.

## How it works

Each investigation case runs inside an isolated per-case sandbox. Evidence files are mounted read-only, parsed by deterministic Python forensic pipelines into a per-case database, cross-referenced against the offline Indian statutory corpus, and logged with SHA-256 integrity hashes.

```text
Investigating Officer (Desktop / Web UI — Tamil & English)
    |
    +-- Cyber-Arc Harness (19 skills, /legal command, SHA-256 guardrails)
    |       |
    |       +-- Per-Case Sandbox (read-only evidence, isolated /tmp/case.db):
    |       |     Linux / WSL2 ....... Bubblewrap namespace on the host
    |       |     Windows / macOS .... ArcSand container (Docker), reached over http://127.0.0.1:8085
    |       +-- Forensic & Legal Core (CDR/IPDR/Bank correlation + 106-Act offline legal.db)
    |       +-- 3-Tier OCR Pipeline (PyMuPDF -> PaddleOCR-VL-1.8 -> Local Vision LLM)
    |
    +-- Local OpenAI-Compatible Model Server (llama.cpp, vLLM, or Ollama on 127.0.0.1)
```

## Installation

### Windows (One-Click Station Setup)

```bat
REM 1. Clone or unzip the repository on the station PC
REM 2. Double-click harness\Install-ArcNave-Windows.bat
REM 3. Double-click harness\Start-ArcNave-UI.bat to start the local sandboxed server & UI
REM 4. Double-click harness\Stop-ArcNave-UI.bat to stop cleanly
```

### Linux / Air-Gapped Workstation

```bash
# Install the Cyber-Arc harness, 19 skills, /legal command, and Bubblewrap sandbox
bash harness/sandbox/install.sh

# Launch an isolated single-case session with read-only evidence mount
bash harness/sandbox/run-chat.sh

# Or start the multi-case local server with SHA-256 prompt audit logging
# (127.0.0.1:4096; override with ARCNAVE_PORT)
bash harness/sandbox/run-server.sh
```

`install.sh` installs the runtime CLI through `harness/sandbox/install-opencode.sh`: a fixed version whose SHA-256 is pinned in `harness/sandbox/opencode-cli.sha256`. Nothing is piped from the network into a shell.

### Deployment Targets

| Target | Entry Point | Notes |
| --- | --- | --- |
| Offline Single-PC Workstation | [`docs/FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md`](docs/FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md) | Zero-internet local deployment and hardware sizing reference |
| Windows Unified Installer (`.exe`) | [`deploy/windows/Build-ArcNave-Desktop.ps1`](deploy/windows/Build-ArcNave-Desktop.ps1) | Single installer: `CyberArc.exe` + `CyberArc-CLI.exe` (pinned runtime) + `harness\` + `sandbox\` (`sabarisv15/arcsand` at tag `v1.1.0`). Own installer identity (`deploy/windows/CyberArc.iss`), installs to `%LOCALAPPDATA%\Programs\Cyber-Arc` and can sit next to ArcNave. |
| macOS Unified Bundle (`.dmg`) | [`deploy/macos/build-dmg.sh`](deploy/macos/build-dmg.sh) | Apple Silicon `.dmg`: `Cyber-Arc.app` (bundle id `in.arcnave.cyber-arc`) with the runtime CLI, `harness/` and `sandbox/` inside `Contents/Resources/`, plus `Install-ArcSand.command`. Ad-hoc signed, not notarized. |
| Departmental Linux GPU Server | [`deploy/gcloud/README.md`](deploy/gcloud/README.md) | Local/private server setup, systemd units, and preflight checks |
| Standalone Sandbox Platform | [`sabarisv15/arcsand`](https://github.com/sabarisv15/arcsand) | Separate reusable repo (`arcsand-cyber` template) bundled automatically at build time |

### How the installed desktop app is wired

The desktop app starts the bundled runtime CLI itself and, when a `harness/` folder ships next to it (`{app}\harness` on Windows, `Contents/Resources/harness` on macOS), passes these to the runtime unless you already set them:

| Variable | Value | Effect |
| --- | --- | --- |
| `OPENCODE_CONFIG_DIR` / `OPENCODE_CONFIG` | `<bundle>/harness/config` and its `opencode.jsonc` | The Cyber-Arc harness config, `/legal`, both plugins and all 19 skills are loaded without any manual setup. |
| `ARCNAVE_HARNESS_DIR` | `<bundle>/harness` | Lets plugins find the bundle. |
| `ARCSAND_URL` | `http://127.0.0.1:8085` (only when `<bundle>/sandbox` exists) | Shell commands run inside an ArcSand container (`arcsand-cyber` template). If ArcSand is not running the command is refused, never run on the host. |

The bundled config still needs a model endpoint (`MUSE_BASE_URL` / `MUSE_API_KEY`, see below). Ports: the harness server uses **4096** everywhere (`ARCNAVE_PORT` or `OPENCODE_PORT` overrides it); ArcSand uses 8085. The local PostgreSQL socket is available to Bubblewrap sandboxes only, not inside ArcSand containers (see [`harness/README.md`](harness/README.md)). Details: [`deploy/windows/README.txt`](deploy/windows/README.txt), [`deploy/macos/README.txt`](deploy/macos/README.txt).

The UI source in `ui/` is byte-identical to ArcNave's. The Cyber-Arc name, bundle id and data folders are injected at build time (`ARCNAVE_PRODUCT_ID=in.arcnave.cyber-arc`, `ARCNAVE_APP_NAME=Cyber-Arc`) by the build scripts and workflows; `scripts/sync-ui.sh --from ../arcnave` copies a newer UI and `deploy/ui-tree.sha256` records its fingerprint.

### Building and verifying

```bash
# Everything CI checks: static release rules, PowerShell parsing, ui/ fingerprint and cargo check --locked
bash scripts/verify-cyber-arc.sh

# Windows (PowerShell, on Windows): unified installer. cargo --locked, pinned CLI digest, ArcSand v1.1.0
.\deploy\windows\Build-ArcNave-Desktop.ps1

# macOS (Apple Silicon)
bash deploy/macos/build-dmg.sh
```

| Guarantee | Where it is enforced |
| --- | --- |
| `Cargo.lock` is never rewritten by a build | `--locked` in both build scripts and in the verifier's compile gate |
| The runtime CLI is a fixed version with a pinned SHA-256 | `deploy/windows/cli-sha256.txt` = `harness/sandbox/opencode-cli.sha256`; refresh with `scripts/update-cli-pins.sh` |
| ArcSand is bundled from a release tag or full commit SHA, never a branch | `-ArcSandRef` / `ARCSAND_REF` (default `v1.1.0`); a local checkout only with `-ArcSandDir` / `ARCSAND_DIR` |
| GitHub Actions are pinned to commit SHAs | `.github/workflows/*.yml`, checked by `scripts/verify-deploy.py` |
| Cyber-Arc never shares an installer identity with ArcNave | `AppId=CyberArc.Desktop.Win64` in `deploy/windows/CyberArc.iss`, checked by `scripts/verify-deploy.py` |

## Model configuration

Cyber-Arc does **not** lock you into a single model. Point `harness/config/opencode.jsonc` (or your chosen profile in `harness/config/`) to any local or private OpenAI-compatible `/v1` inference server (`llama.cpp`, `vLLM`, `Ollama`, or a hosted API).

For bilingual Tamil/English scanned FIRs, bank statements, and KYC records, Cyber-Arc uses a verified 3-tier pipeline:

1. **Tier 1 (Digital Documents):** Deterministic extraction via PyMuPDF and pdfplumber.
2. **Tier 2 (Local OCR):** **PaddleOCR-VL-1.8** as the sole default offline OCR engine.
3. **Tier 3 (Vision Fallback):** Your configured local Vision-capable LLM endpoint for degraded scans, paired with Python running-balance reconciliation.

## Investigation capabilities

Cyber-Arc bundles **19 specialized skills** (14 general document/data skills + 5 cybercrime & Indian law skills):

| Category | Skills & Components |
| --- | --- |
| Cybercrime Forensics | `cybercrime-investigation` — SHA-256 scan gate, deterministic CDR/IPDR/CAF/bank parsers, mule-chain correlation, and court-ready bilingual reporting |
| Offline Indian Law | `indian-legal-core`, `indian-criminal-law`, `indian-cyber-telecom-law`, `indian-banking-finance-law` — 31 MB SQLite + FTS5 corpus (`legal.db`) covering 106 Acts & Rules (BNS, BNSS, BSA, IPC, CrPC, IEA, IT Act, PMLA, DPDP Act, RBI/SEBI/Telecom rules) with `/legal` slash command |
| Documents & Finance | `pdf`, `docx`, `xlsx`, `pptx`, `financial-statements`, `reconciliation`, `variance-analysis`, `audit-support` |
| Data & Analytics | `analyze`, `explore-data`, `validate-data`, `statistical-analysis`, `sql-queries`, `data-visualization` |

Security and evidentiary controls:

- **Strict Case Isolation:** Separate cases never share `/tmp/case.db`, evidence directories, or chat history.
- **Tamper-Evident Audit Trail:** The `cybercrime-guardrails` plugin records per-case SHA-256 hashes of prompts and context events.
- **Deterministic Math & Parsing:** Financial reconciliation, transaction sums, and CDR/IPDR joins are computed in Python/SQLite with zero LLM arithmetic guessing.

## Documentation

| Guide | What you will learn |
| --- | --- |
| [Cyber-Arc Harness Guide](docs/CYBER-ARC-HARNESS.md) | Complete architecture of the 19 skills, offline `legal.db`, guardrails, and case workflows. |
| [Harness & Sandbox Setup](harness/README.md) | Windows one-click install, Linux Bubblewrap setup, `/legal` usage, and verification commands. |
| [Offline Single-PC Deployment](docs/FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md) | Air-gapped hardware sizing, local inference wiring, and zero-internet station setup. |
| [Model Architecture & Benchmarks](docs/FR-15.11-MODEL-EVALUATION-AND-BENCHMARKS.md) | Reference benchmark methodology, OCR evaluation, and CDR scale results. |
| [Windows Unified Installer Guide](deploy/windows/README.txt) | Running the bundled Cyber-Arc UI, harness, and local ArcSand sandbox on Windows. |
| [macOS Bundle Guide](deploy/macos/README.txt) | Installing Cyber-Arc.app and the ArcSand sandbox on Apple Silicon. |
| [Deployment Audit & Runbook](docs/DEPLOYMENT-AUDIT-AND-RUNBOOK.md) | Preflight verification, hardening checks, and operational procedures. |

## Repository layout

```text
ui/                  Offline-first shared ArcNave Desktop UI (packages/desktop + runtime/fonts + Lucide license)
harness/             Cyber-Arc Investigation Harness (19 skills, plugins, sandbox, offline legal DB)
  config/            Agent instructions (AGENTS.md), /legal command, and provider config templates
  db/                Local case database schema and initialization assets
  plugins/           session-sandbox (Bubblewrap on Linux/WSL2, ArcSand elsewhere) and cybercrime-guardrails (SHA-256 audit)
  sandbox/           Installers, single-case/multi-case launchers, Postgres init, and Ubuntu Dockerfile
  skills/            19 skills (5 cybercrime & Indian law + 14 general document/finance/data skills)
  benchmarks/        Reproducible forensic and document-intelligence evaluation scripts
  tests/             End-to-end test of the ArcSand sandbox backend (real runtime CLI + real ArcSand)
deploy/              Single source of truth for Windows unified (.exe/.zip), macOS (.dmg), Linux/GCloud, and preflight scripts
scripts/             Integrity verifier (`verify-cyber-arc.sh` + `verify-deploy.py`), `sync-ui.sh`, `update-cli-pins.sh`, `brand-locales.py`
docs/                Harness architecture, offline deployment guide, benchmarks, and runbook
.github/workflows/   Fast integrity CI (`verify.yml`), manual Windows/macOS unified builds, and upstream merge check
```

## License

Cyber-Arc is distributed under the [MIT License](LICENSE). Third-party open-source licenses and upstream attributions are preserved in [`LICENSE`](LICENSE) and [`ui/packages/desktop/THIRD_PARTY_NOTICES.md`](ui/packages/desktop/THIRD_PARTY_NOTICES.md).
