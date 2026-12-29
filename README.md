<p align="center">
  <picture>
    <source srcset=".github/assets/logo-dark.svg" media="(prefers-color-scheme: dark)">
    <source srcset=".github/assets/logo-light.svg" media="(prefers-color-scheme: light)">
    <img src=".github/assets/logo-light.svg" alt="Cyber-Arc logo" width="350">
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
    |       +-- Per-Case Bubblewrap Sandbox (read-only evidence, isolated /tmp/case.db)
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
bash harness/sandbox/run-server.sh
```

### Deployment Targets

| Target | Entry Point | Notes |
| --- | --- | --- |
| Offline Single-PC Workstation | [`docs/FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md`](docs/FR-15.12-OFFLINE-SINGLE-PC-DEPLOYMENT-GUIDE.md) | Zero-internet local deployment and hardware sizing reference |
| Windows Unified Installer (`.exe`) | [`deploy/windows/Build-ArcNave-Desktop.ps1`](deploy/windows/Build-ArcNave-Desktop.ps1) | Single installer bundling `ArcNave.exe` + `harness\` + `sandbox\` (`sabarisv15/arcsand`) |
| macOS Unified Bundle (`.dmg`) | [`.github/workflows/build-macos-desktop.yml`](.github/workflows/build-macos-desktop.yml) | Apple Silicon `.dmg` bundling `ArcNave.app` + `harness/` + `sandbox/` |
| Departmental Linux GPU Server | [`deploy/gcloud/README.md`](deploy/gcloud/README.md) | Local/private server setup, systemd units, and preflight checks |
| Standalone Sandbox Platform | [`sabarisv15/arcsand`](https://github.com/sabarisv15/arcsand) | Separate reusable repo (`arcsand-cyber` template) bundled automatically at build time |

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
| [Deployment Audit & Runbook](docs/DEPLOYMENT-AUDIT-AND-RUNBOOK.md) | Preflight verification, hardening checks, and operational procedures. |

## Repository layout

```text
ui/                  Offline-first shared ArcNave Desktop UI (packages/desktop + runtime/fonts + Lucide license)
harness/             Cyber-Arc Investigation Harness (19 skills, plugins, sandbox, offline legal DB)
  config/            Agent instructions (AGENTS.md), /legal command, and provider config templates
  db/                Local case database schema and initialization assets
  plugins/           session-sandbox (Bubblewrap isolation) and cybercrime-guardrails (SHA-256 audit)
  sandbox/           Installers, single-case/multi-case launchers, Postgres init, and Ubuntu Dockerfile
  skills/            19 skills (5 cybercrime & Indian law + 14 general document/finance/data skills)
  benchmarks/        Reproducible forensic and document-intelligence evaluation scripts
deploy/              Single source of truth for Windows unified (.exe/.zip), Linux/GCloud, and preflight scripts
scripts/             Integrity verifier (`verify-cyber-arc.sh`) and locale brand normalizer (`brand-locales.py`)
docs/                Harness architecture, offline deployment guide, benchmarks, and runbook
.github/workflows/   Fast integrity CI (`verify.yml`), manual Windows/macOS unified builds, and upstream merge check
```

## License

Cyber-Arc is distributed under the [MIT License](LICENSE). Third-party open-source licenses and upstream attributions are preserved in [`LICENSE`](LICENSE) and [`ui/packages/desktop/THIRD_PARTY_NOTICES.md`](ui/packages/desktop/THIRD_PARTY_NOTICES.md).
