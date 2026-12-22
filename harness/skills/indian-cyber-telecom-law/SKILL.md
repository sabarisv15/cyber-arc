---
name: indian-cyber-telecom-law
description: Offline Indian cybercrime, telecom, TRAI, and digital data protection law workflow covering Information Technology Act 2000 (IT_ACT), Telecommunications Act 2023 (TELECOM), TRAI Act 1997 (TRAI_ACT), TRAI TCCCPR 2018 (TRAI_TCCCPR), Telecom Cyber Security Rules 2024 (TELECOM_CYBER_RULES), Lawful Interception Rules 2024 (TELECOM_INTERCEPT_RULES), DPDPA 2023, and Aadhaar Act 2016. Use ONLY when the user explicitly requests applicable cyber, telecom, TRAI, or data law provisions -- never invoke unprompted.
---

# Indian Cyber, Telecom & Data Protection Law Workflow

Follow all mandatory guardrails in `indian-legal-core` (on-request only, advisory notice for Legal Cell verification, zero fabrication, and case-record citations).

## Scope: Key Statutes in Local `legal.db`
| Domain Need | Act Code | Common Cybercrime Lookup Examples |
|---|---|---|
| Computer Offences, Identity Theft, Impersonation, Intermediary Duties | `IT_ACT` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section IT_ACT 43`, `66`, `66C`, `66D`, `69`, `79` |
| Telecom Networks, SIM/User Identification & Lawful Interception | `TELECOM` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "interception" --act TELECOM` |
| TRAI Powers, Directions & Penalties for Contravention | `TRAI_ACT` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section TRAI_ACT 11`, `13`, `29`, `36` |
| TRAI UCC / Spam / Phishing SMS & Call Blocking, DLT & Disconnection | `TRAI_TCCCPR` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "unsolicited commercial communication" --act TRAI_TCCCPR` (`25`, `27`, `28`, `33`) |
| Telecom Cyber Security, Traffic Data, MNV Platform & IMEI Anti-Tampering | `TELECOM_CYBER_RULES` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section TELECOM_CYBER_RULES 3`, `4`, `7A`, `8` |
| Lawful Interception Procedures, Nodal Officers & Safeguards | `TELECOM_INTERCEPT_RULES` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section TELECOM_INTERCEPT_RULES 3`, `4`, `5` |
| Digital Personal Data Protection & Breach Duties | `DPDPA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section DPDPA 4` (read `reference/digital_data_protection.md`) |
| Aadhaar Identity & Biometric Misuse | `AADHAAR` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "identity" --act AADHAAR` |
| IP Infringement / Piracy | `COPYRIGHT`, `TRADEMARKS`, `PATENTS`, `DESIGNS`, `GI` | Read `reference/ipr_enforcement.md` |

## Corpus Boundary Notice (TRAI & DoT Circulars)
- Local `legal.db` contains the **Telecommunications Act, 2023 (`TELECOM`)**, **TRAI Act, 1997 (`TRAI_ACT`, consolidated Nov 2025)**, **TRAI TCCCPR, 2018 (`TRAI_TCCCPR`, consolidated May 2026)**, **Telecom Cyber Security Rules, 2024 (`TELECOM_CYBER_RULES`, amended Oct 2025)**, and **Lawful Interception of Messages Rules, 2024 (`TELECOM_INTERCEPT_RULES`, amended Sep 2025)** verbatim from official India Code / TRAI / DoT publications.
- Specific operational DoT license circulars (such as ad-hoc SIM cap / CAF KYC procedural instructions or CDR retention license amendments) are not stored verbatim in `legal.db`; when asked about such operational circulars, retrieve the binding parent provisions from `TELECOM`, `TRAI_ACT`, `TRAI_TCCCPR`, `TELECOM_CYBER_RULES`, and `TELECOM_INTERCEPT_RULES` and explicitly note that latest DoT/TRAI operational circulars should be verified by the Legal Cell.

## Execution Workflow
1. **Classify the Observed Indicator:**
   - Unauthorized access / data theft / phishing / impersonation -> query `IT_ACT` (and cross-check `BNS`/`IPC` cheating/personation provisions if offence date is known).
   - Telecom SIM misuse / interception / tower or operator duties -> query `TELECOM` + note TRAI circular verification boundary.
   - Personal data breach / consent violations -> query `DPDPA` (`reference/digital_data_protection.md`).
2. **Retrieve Exact Statutory Text Offline:**
   - Always run `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section` or `search` before quoting any section number or penalty.
3. **Present as Advisory with Case Citations:**
   - Anchor each suggested provision to specific case facts/records and mark explicitly as advisory for Legal Cell verification.
