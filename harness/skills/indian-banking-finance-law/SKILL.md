---
name: indian-banking-finance-law
description: Offline Indian banking, digital payments, and financial regulation law workflow covering Banking Regulation Act (BRA), RBI Act, Payment and Settlement Systems Act (PSSA for UPI/wallets), Negotiable Instruments Act (NIA), FEMA, SARFAESI, and IBC. Use ONLY when the user explicitly requests applicable banking or financial law provisions -- never invoke unprompted.
---

# Indian Banking, Digital Payments & Financial Law Workflow

Follow all mandatory guardrails in `indian-legal-core` (on-request only, advisory notice for Legal Cell verification, zero fabrication, and case-record citations).

## Scope: Key Statutes in Local `legal.db`
| Domain Need | Act Code | Offline CLI Commands |
|---|---|---|
| Digital Payments, UPI, Wallets & Payment Gateways | `PSSA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "payment" --act PSSA` |
| Commercial Bank Governance & RBI Directions | `BRA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section BRA 35A` |
| RBI Powers & NBFC Regulation | `RBI` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "non-banking" --act RBI` |
| Cross-Border / Forex Transfers | `FEMA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "foreign exchange" --act FEMA` |
| Cheque Dishonour & Negotiable Instruments | `NIA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section NIA 138` |
| Foreign Funding / NGO Flows | `FCRA` | `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "foreign contribution" --act FCRA` |
| Recovery / Insolvency Statutes | `SARFAESI`, `RDBA`, `IBC`, `CHIT` | Read `reference/recovery_routes.md` |

## Execution Workflow
1. **Identify Financial Channel & Supporting Case Evidence:**
   - UPI / wallet / payment aggregator fraud -> check `PSSA` (read `reference/banking_regulations.md`) alongside `BNS`/`IT_ACT`/`PMLA` if requested.
   - Bank compliance / freeze / RBI direction queries -> check `BRA` and `RBI` Act. Note that operational RBI master circulars/NPCI SOPs are subordinate to statutory Acts and are not in `legal.db` -- flag for Legal Cell verification.
   - Cross-border transfers -> check `FEMA` and `PMLA`.
   - Cheque dishonour or debt recovery -> check `NIA` Section 138 and `reference/recovery_routes.md`.
2. **Retrieve Verbatim Statutory Text Offline:**
   - Always run `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section` or `search` before citing any section.
3. **Present as Advisory with Case Citations:**
   - Tie every suggested statutory provision to concrete transaction records (bank statement file, row/page, date, amount, UPI ref) and mark explicitly as advisory for Legal Cell verification.
