---
name: indian-criminal-law
description: "Offline Indian criminal law workflow covering BNS, BNSS, BSA (post-1 July 2024), IPC, CrPC, IEA (pre-1 July 2024), and special penal statutes including PMLA, POCSO, NDPS, UAPA, and PCA. Use ONLY when the user explicitly requests applicable criminal law provisions or IPC/BNS section mapping -- never invoke unprompted. ALWAYS prefer this skill over indian-legal-core whenever the user asks about cheating, fraud, IPC, BNS, CrPC, BNSS, IEA, or BSA criminal sections and electronic evidence."
---

# Indian Criminal Law & Sanhitas Transition Workflow

Follow all mandatory guardrails in `indian-legal-core` (on-request only, advisory notice for Legal Cell verification, zero fabrication, and case-record citations).

## Scope: Key Statutes in Local `legal.db`
| Domain Need | Act Codes | Offline CLI Commands |
|---|---|---|
| Substantive Offences | `BNS` (post-01/07/2024), `IPC` (pre-01/07/2024) | `section`, `convert`, `search` |
| Investigation, Summons, Seizure & Bail | `BNSS` (post-01/07/2024), `CRPC` (pre-01/07/2024) | `section`, `convert`, `search` |
| Electronic Evidence & Admissibility | `BSA` (post-01/07/2024), `IEA` (pre-01/07/2024) | `section`, `convert`, `search` |
| Money Laundering & Asset Tracing | `PMLA` | `section`, `search` |
| Special Penal Acts | `POCSO`, `NDPS`, `UAPA`, `PCA`, `SCST`, `ARMS`, `DPA` | `section`, `search` |

## 5-Step Execution Workflow
1. **Determine Date of Offence (Read `reference/date_rule.md`):**
   - Before 1 July 2024 -> `IPC` / `CRPC` / `IEA`.
   - On or after 1 July 2024 -> `BNS` / `BNSS` / `BSA`.
2. **Retrieve & Cross-Walk Sections Offline:**
   - Run `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py convert IPC 420` (or `CRPC 91`, `IEA 65B`) to get exact BNS/BNSS/BSA mappings and statutory text.
   - Run `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "<offence>" --act BNS` when searching by facts (e.g., cheating, personation, organised cybercrime under BNS Sec 111).
3. **Check Special Statute Overrides (Read `reference/special_statutes.md`):**
   - Verify whether `PMLA` (Sec 3, 4, 45) or another special statute overrides general `BNSS` provisions.
4. **Verify Electronic Evidence Rules:**
   - Retrieve `BSA` Section 61 and Section 63 (replaces `IEA` Section 65B) before referencing electronic-record certification requirements.
5. **Present as Advisory with Case Citations:**
   - Link each suggested section to specific case record facts (file, row/page) and mark clearly as advisory for Legal Cell verification.

## Critical Traps to Avoid
- Never apply `BNS` retrospectively to offences committed before 1 July 2024 (Article 20(1) Constitution of India).
- Special statutes (`PMLA`, `NDPS`, `POCSO`, `UAPA`) carry overriding non-obstante bail and procedural provisions.
- Electronic evidence certification under `BSA` Section 63 differs from legacy `IEA` Section 65B -- always retrieve the exact text.
