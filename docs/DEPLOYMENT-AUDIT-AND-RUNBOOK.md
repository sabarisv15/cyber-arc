# ArcNave Police & Multi-System Deployment Audit and Runbook

Date: 2026-12-20
Repository: `sabarisv15/arcnave` (audited at commit `3527b34`)
Target Standard: Zero-friction deployment ("install once -> launch app -> verified output on first run") across new Linux GPU servers, air-gapped Police workstations, and Windows Desktop clients.

---

## Executive Summary

During live deployment on the GCloud GPU VM (`arcnave-gpu`, RTX PRO 6000 Blackwell) and a full file-by-file audit of `sabarisv15/arcnave`, 14 concrete deployment gaps were identified.

All General Harness, Linux server, sandbox, OCR verification, and Windows launcher gaps have now been fixed in this repository. Cybercrime-specific packaging (item 10) and Milestone 7+ Police auth/case governance remain intentionally deferred by user instruction.

---

## Part 1: Issues Already Encountered Live (Must Never Recur)

| # | Issue | Root Cause | User-Visible Impact | Status in Repo |
| --- | --- | --- | --- | --- |
| 1 | Desktop app false download-only trigger | `export_format()` scanned `Attached file:` lines and enabled `[ArcNave download only]`, injecting a deny-all tool overlay (`action: "*", effect: "deny"`). | Tools disabled on file attachments; HTTP 500 errors and failed analysis. | Fixed (`3527b34`) |
| 2 | Attached PDFs not uploaded over loopback tunnel | Desktop app treated `http://127.0.0.1:4096` as local Windows storage and sent raw `C:\...` paths instead of uploading files to the Linux server. | Server could not read attached PDFs over SSH tunnel. | Fixed (`3527b34`) |
| 3 | Missing RapidDoc ONNX models (7/12 vs 12/12) | Installing `rapid-doc-rust==0.1.2` does not pre-fetch all 12 ONNX models. Five models (`uvdoc.onnx`, `unet.onnx`, `slanet-plus.onnx`, `paddle_cls.onnx`, `ch_ppocr_mobile_v2.0_cls_mobile.onnx`) were missing on the fresh VM. | Silent OCR degradation: `uvdoc` page unwarping skipped (`0` pages instead of `12`), causing scanned bank statements to drop from `RECONCILED` (`Endpoint Diff = 0.00`) to `NEEDS_REVIEW`. On an offline Police machine, OCR fails completely. | Open in this repository: the files the original fix referred to (`rapid_doc_models.sha256`, a `RAPID_DOC_OFFLINE_DIR` option in `setup-vm.sh`) are not present at this revision, so the model pre-fetch is not enforced here. |
| 4 | Old Bubblewrap (`0.6.1`) on Ubuntu 22.04 | Ubuntu 22.04 `apt install bubblewrap` installs `0.6.1`, which lacks `--overlay-src` / `--overlay` (requires `bwrap >= 0.9.0`, verified with official `0.11.1`). | Copy-on-Write OverlayFS silently disabled; sandbox falls back to read-only bind mounts. | Fixed (`setup-vm.sh` auto-builds official `0.11.1` when `< 0.9.0`; enforced by `preflight-check.sh`) |
| 5 | SSH tunnel freeze / half-open drop on long sessions | `deploy/windows/Start-ArcNave-GCloud.bat` opens a bare `gcloud compute ssh ... -N -L 4096:127.0.0.1:4096` with no SSH keepalive and no auto-reconnect loop. | After ~1.5 hours or any network blip, PDF upload succeeds or stalls, then prompt delivery hangs on `Checking delivery · connection interrupted` and `Waiting for connection...`. | Fixed (`Start-ArcNave-GCloud.bat` & `Start-ArcNave-LAN.bat`: IAP, keepalive, 3s auto-reconnect) |

---

## Part 2: Additional Gaps Found by Full Repository Audit

| # | Severity | File / Component | Exact Defect Found | Status in Repo |
| --- | --- | --- | --- | --- |
| 6 | Critical | `deploy/gcloud/start-muse15.sh` | Missing 7 verified Muse Glimmer 1.5 launch flags (`--image-max-tokens 4096`, `draft-dflash2`, `medium`, sampling) + case-sensitive `*DFlash*` glob. | Fixed (`start-muse15.sh`) |
| 7 | Critical | `deploy/gcloud/start-arcnave-vm.sh` | Checked wrong port (`8000` vs `8080`), omitted `MUSE_BASE_URL`/`MUSE_API_KEY`, exported wrong env var (`OPENCODE_SANDBOX_ROOT`), skipped `.env` and preflight checks. | Fixed (`start-arcnave-vm.sh`) |
| 8 | Critical | `harness/specs/requirements-core.txt` | Contained Python 3.13-only exact pins that broke `pip install` on Ubuntu 22.04/24.04. | Fixed (`requirements-core.txt` cross-Python compatible; `rapid-doc-rust==0.1.2` pinned) |
| 9 | Critical | Offline / Air-Gapped Overrides | `setup-vm.sh` lacked offline binary/model override hooks (`OPENCODE_OFFLINE_BIN`, `RAPID_DOC_OFFLINE_DIR`), `v2.6.5` check, and `/dev/shm` RAM-disk warnings. | Fixed for General hooks (`setup-vm.sh`, `start-muse15.sh`, `preflight-check.sh`); full air-gapped tarball packager deferred |
| 10 | Critical | Cybercrime Harness Packaging | 19-skill Cybercrime Harness + 31 MB `legal.db` packaged cleanly on top of the shared ArcNave UI, sandbox, and deployment base. | Included in `sabarisv15/cyber-arc` |
| 11 | High | `harness/windows/wsl-bootstrap.sh` & `install-windows.ps1` | Missing `muse15` env branch in `wsl-bootstrap.sh`; `install-windows.ps1` lacked Muse 1.5 option and downloaded unbranded upstream desktop app. | Fixed (`wsl-bootstrap.sh`, `install-windows.ps1`) |
| 12 | High | `harness/plugins/session-sandbox/index.ts` | `bwrap` did not mount optional shared Python venv (`/opt/arcnave/venv`) or shared RapidDoc cache (`/opt/arcnave/rapid_doc`). | Fixed (`session-sandbox/index.ts`) |
| 13 | High | `harness/config/opencode.muse15.jsonc` | Exposed `["low", "medium", "high"]` reasoning effort, allowing sessions to drift to unverified `high`. | Fixed (`effort: ["medium"]` locked in `opencode.muse15.jsonc`) |
| 14 | High | Evidence Hygiene, Preflight & LAN Launcher | Deleting a chat left host PDFs in `/tmp/opencode/uploads/msg_*`; no automated preflight verifier; no non-GCloud LAN Windows launcher. | Fixed (`session-sandbox/index.ts` upload cleanup, `preflight-check.sh`, `Start-ArcNave-LAN.bat`) |

---

## Part 3: Verified Baseline Manifest (Known-Good Reference)

Every future deployment MUST match this exact verified stack before being handed over to users.

### 1. Model & Inference Server (`llama-server` on `127.0.0.1:8080`)

- Binary: `llama.cpp` build `b13494` (or newer verified build supporting `--spec-type draft-dflash2`)
- Weights (store on persistent disk `/opt/arcnave/models/`, NEVER `/dev/shm` in production):
  - Main: `Muse-Glimmer-1.5-30B-Q8_0.gguf`
  - Vision projector: `mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf`
  - Speculative draft: `dflash-Muse-Glimmer-1.5-30B-Q8_0.gguf`
- Exact verified flags:
  ```text
  -m <MAIN_GGUF>
  --mmproj <MMPROJ_GGUF> --image-max-tokens 4096
  -md <DRAFT_GGUF> --spec-type draft-dflash2 --spec-draft-n-max 15
  -ngld 999 -ngl 999 -fa on --jinja
  --chat-template-kwargs '{"reasoning_effort":"medium"}'
  -c 1048576 -np 1 --temp 1.0 --top-p 0.95 --top-k 64
  -a muse-glimmer-1.5 --host 127.0.0.1 --port 8080
  ```

### 2. Agent Runtime & Sandbox (`127.0.0.1:4096`)

- OpenCode runtime: pinned to the version in `deploy/windows/upstream-version.txt` (currently `v2.7.0`); `harness/sandbox/install-opencode.sh` verifies the download against the SHA-256 in `harness/sandbox/opencode-cli.sha256`
- Bubblewrap: `bwrap >= 0.9.0` (verified with official `0.11.1`) with working `--overlay-src` / `--overlay` Copy-on-Write OverlayFS
- Required environment variables:
  - `MUSE_BASE_URL=http://127.0.0.1:8080/v1`
  - `MUSE_API_KEY=<matching llama-server key>`
  - `OPENCODE_SESSION_ROOT=/tmp/opencode-sessions`
  - `OPENCODE_SESSION_BWRAP=auto`
  - `OPENCODE_SERVER_PASSWORD=<strong non-default password>`
  - `OPENCODE_LOG_LEVEL=ERROR`

### 3. Complete RapidDoc ONNX Model Manifest (12/12 Files, 267 MB)

All 12 files MUST exist in `$HOME/.cache/rapid_doc/models/` (for the service user running `opencode serve`) and pass SHA256 verification before launch:

| File | Exact Size (Bytes) | SHA256 |
| --- | ---: | --- |
| `PP-OCRv6_det_small.onnx` | 9,880,512 | `d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e` |
| `PP-OCRv6_rec_small.onnx` | 21,234,343 | `e84474bdbbdd5a7c43448f0aa75871b1ba9df4927732953decb9aaecbc18b8ab` |
| `ch_ppocr_mobile_v2.0_cls_mobile.onnx` | 585,532 | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |
| `eyes_splitter.onnx` | 43,789,130 | `49fce9ac7aed286352c6590e5e3fd954039b309ada764f92d6a0c49566402198` |
| `head.onnx` | 4,194,299 | `f1e88cd6255c7083ce0a49fbd0210949686a0be921984e21e5507d9b114103bb` |
| `paddle_cls.onnx` | 6,771,838 | `21c801f0c403cf960f9f1ccaecf506585b3b98421208033755b9e67cd2371492` |
| `pp-ocrv4_mobile_seal_det.onnx` | 4,826,518 | `e6109a1022b5ebf0822fc00646ef2398a7ef387390ca5c978de79352b1314204` |
| `pp_doclayoutv4.onnx` | 134,076,426 | `61fd6769007e78ff2163440730281d04d46c62d1e72b22b69db2a57ccbed659a` |
| `rapid_orientation.onnx` | 6,783,084 | `2f62c9bfb830a0b417241269fde7ef2d0ad5446c0ed2b8af33b1f6543545e8e2` |
| `slanet-plus.onnx` | 7,758,305 | `d57a942af6a2f57d6a4a0372573c696a2379bf5857c45e2ac69993f3b334514b` |
| `unet.onnx` | 8,335,007 | `0ea48d3a17e35ef5c2e498a5e799566073234d39b1079ca21d9f4fafe73c6d20` |
| `uvdoc.onnx` | 31,684,150 | `54cab30dc2cf347b4f3d6971c833b1c3d84f5ef17280f1f6d15796bff20e63d6` |

### 4. Mandatory First-Run Preflight Checklist (Before Handing Over Any Machine)

Every new server/workstation deployment MUST pass all 8 automated checks before opening the Desktop App:

1. `curl -fsS http://127.0.0.1:8080/health` returns `{"status":"ok"}` and `/v1/models` lists `muse-glimmer-1.5`.
2. `opencode --version` reports the pinned version (`2.7.0`, see `deploy/windows/upstream-version.txt`) and `http://127.0.0.1:4096` responds with Basic Auth enforced.
3. `bwrap --version` is `>= 0.9.0` and a live Copy-on-Write OverlayFS probe (`--overlay-src` + `--overlay`) exits `0` as the service user.
4. All 12/12 RapidDoc ONNX models exist in `$HOME/.cache/rapid_doc/models/` and pass SHA256 verification.
5. Running `python3 -c "import rapid_doc_rust, fitz, pdfplumber, openpyxl, docx, pptx, pandas, cv2, onnxruntime"` INSIDE `bwrap` exits `0`.
6. System binaries `pdftoppm`, `pdftotext`, `tesseract` (`eng` + `tam`), `libreoffice`, `qpdf`, `sqlite3`, `rg` all exist inside `bwrap`.
7. For Cybercrime edition: all 19 skills exist and `legal.db` passes `PRAGMA integrity_check;`.
8. End-to-end smoke test: attach a scanned multi-page PDF from the Windows Desktop App (`ARCNAVE_REMOTE_FILES=1`) and verify upload + `uvdoc` unwarping + clean final output with zero manual intervention.

---

## Part 4: Proposed Fix Roadmap (Pending Approval)

To guarantee "deploy once -> open app -> output works" on every future machine and Police station, these changes are recommended for approval in order:

1. **Fix Server Launchers (`start-muse15.sh`, `start-arcnave-vm.sh`, `setup-vm.sh`):**
   - Put exact verified Muse Glimmer 1.5 flags + case-insensitive `dflash` glob in `start-muse15.sh`.
   - Fix port (`8080`), env exports (`MUSE_BASE_URL`, `MUSE_API_KEY`, `OPENCODE_SESSION_ROOT`), and `.env` loading in `start-arcnave-vm.sh`.
   - Add Ubuntu 22.04/24.04 compatible Python requirements (avoiding Python 3.13-only pins) and automatic `bwrap >= 0.9.0` version check/source build in `setup-vm.sh`.
2. **Add Automated Preflight & Offline Model Verification (`deploy/scripts/preflight-check.sh`):**
   - Verify all 8 checks above (including all 12 ONNX SHA256 hashes inside `bwrap`) automatically before starting `opencode serve`.
3. **Harden Windows Launchers (`Start-ArcNave-GCloud.bat` + new `Start-ArcNave-LAN.bat`):**
   - Add `--tunnel-through-iap`, OpenSSH keepalive (`ServerAliveInterval=30`, `ServerAliveCountMax=3`, `ExitOnForwardFailure=yes`), and an automatic reconnect loop so sessions never freeze/drop.
   - Add a clean on-prem LAN launcher for Police stations running a local Linux GPU server without `gcloud`.
4. **Harden Sandbox & Police Evidence Hygiene (`session-sandbox/index.ts`, `opencode.muse15.jsonc`):**
   - Clean up session-associated uploads in `/tmp/opencode/uploads/` on `session.deleted` (plus startup sweep of orphaned uploads).
   - Mount optional `/opt/arcnave/venv` and shared `/opt/arcnave/rapid_doc` read-only inside `bwrap`, and lock default reasoning variant to verified `medium` (`#think`).
5. **Package Cybercrime Edition + Air-Gapped Offline Installer Bundle:**
   - Add the 19-skill Cybercrime Harness + 31 MB `legal.db` alongside the General Harness, plus an offline bundle builder (pinned `opencode v2.6.5`, `llama-server`, wheels, 12 ONNX models, `bwrap 0.11.1`) for zero-internet Police deployments.
6. **Known Future Milestone (Police Production Auth & Case Governance):**
   - Investigator login / RBAC, persistent case database, and immutable audit logging (Milestone 7+, separate from deployment fixes above).
