---
name: indian-legal-core
description: "Offline Indian statutory verification rules and SQLite FTS5 lookup CLI covering 106 Indian Acts/Rules (BNS, BNSS, BSA, IPC, CrPC, IEA, IT Act 2000, PMLA, Telecommunications Act 2023, DPDPA, BRA, PSSA, and subordinate Rules). Use ONLY when the user explicitly requests Indian legal provisions, acts, or sections -- never raise legal provisions unprompted. Use for general offline Indian statutory lookup rules and disclaimers when the request is not specifically about criminal (use indian-criminal-law), cyber/telecom (use indian-cyber-telecom-law), or banking/finance law (use indian-banking-finance-law)."
---

# Indian Legal Core -- Offline Statutory Verification Rules

## Mandatory Invocation & Advisory Guardrails (FR-10.1 & FR-10.2)
1. **On-Request Only:** Suggest or look up legal provisions ONLY when the investigator explicitly asks for applicable sections, acts, or legal guidance. Never raise legal provisions unprompted during routine data analysis or chat.
2. **Advisory Only:** Mark every legal suggestion explicitly as **Advisory -- subject to verification by the Legal Cell**, and cite the exact supporting case facts and source records (case number, file, row/page).
3. **Indicators, Not Conclusions of Guilt:** Frame every statutory mapping as potentially applicable provisions based on observed record indicators, never as conclusions of guilt.

## 1. Retrieval-First Rule (Zero Fabrication)
- Never guess or recall Indian statutory section numbers from model memory.
- Verify every cited section verbatim using the local offline CLI (no internet required):

```bash
# Exact section text
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section BNS 318
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py section IT_ACT 66D

# Bidirectional cross-walk (IPC<->BNS, CRPC<->BNSS, IEA<->BSA)
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py convert IPC 420
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py convert IEA 65B

# Full-text BM25 search across all 106 Acts/Rules or one Act (punctuation-safe FTS5 + Tamil keyword support)
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "cheating by personation" --act BNS
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "electronic record" --act BSA
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py search "மோசடி" --act BNS

# Act lookup & metadata
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py resolve "money laundering"
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py info PMLA
python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py list-sections IT_ACT
```

- **Punctuation-Safe FTS5 & Tamil Keyword Search:** `legal_lookup.py search` automatically sanitizes punctuation (`-`, `/`, `:`, quotes) so queries never fail with SQLite FTS5 syntax errors, and translates common Tamil legal keywords (e.g., மோசடி, ஆள்மாறாட்டம், பணமோசடி, மின்னணு ஆதாரம்) for seamless lookup across all 106 Indian Acts/Rules.
- If a section or operational circular (for example, ad-hoc DoT/TRAI operational circulars, State amendments, or notifications) is not present in `legal.db`, state clearly that it is absent from the local statutory corpus and must be verified by the Legal Cell from official notifications. Never fabricate text.
- **Exact Statutory Threshold Verification:** Whenever a procedural provision depends on a statutory punishment, monetary, or time threshold (such as arrest eligibility, remand ceiling, bail, or limitation), compare the exact operative phrasing retrieved from `legal.db` (`"may extend to N"` / `"not exceeding N"` = `<= N`, strictly distinct from `"more than N"` / `"exceeding N"` = `> N`) before selecting the sub-clause.

## 2. Chronological & Enforceability Gate
- **Check Date of Offence FIRST:**
  - Pre-1 July 2024: Substantive offence under `IPC`, procedure under `CRPC`, evidence under `IEA`.
  - On or after 1 July 2024: Substantive offence under `BNS`, procedure under `BNSS`, evidence under `BSA`.
- Check the `status` field (`current` vs `repealed`). If `repealed`, run `convert` and state both the applicable historical provision and the corresponding current provision where helpful.

## 3. Statutory Hierarchy & Lex Specialis
- **Constitution of India (`COI`)** overrides statutory enactments (including Article 20(1) protection against ex-post facto criminal laws).
- **Special Law Overrides General Law:** Special statutes (`PMLA`, `IT_ACT`, `NDPS`, `POCSO`, `UAPA`) contain overriding provisions that prevail over general `BNSS`/`CRPC` procedures.

## 4. Standard Output Format
When legal provisions are explicitly requested, structure the response cleanly:
1. **Supporting Case Facts:** Specific observed indicators and source record citations (case, file, row/page).
2. **Applicable Statutory Authority:** Exact Act name, year, section number, and title retrieved from `legal.db`.
3. **Verbatim Operative Text:** Direct quote or verified summary strictly anchored to retrieved text.
4. **Advisory Notice:** State explicitly: *"Advisory only -- subject to verification by the Legal Cell against official Gazette publications and applicable State amendments or subordinate rules."*
