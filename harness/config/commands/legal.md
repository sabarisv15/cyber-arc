---
description: Verify applicable Indian criminal, cyber, telecom, and banking law sections against offline legal.db
---

Load the relevant offline Indian legal skills (`indian-criminal-law`, `indian-cyber-telecom-law`, or `indian-banking-finance-law`) and verify EVERY applicable statutory section by running `python3 ~/.config/opencode/skills/indian-legal-core/scripts/legal_lookup.py` against offline `legal.db` before answering. If the request also mentions any specific mobile number, bank account, IMEI, or IP address, run `analyze_case.py entity` on `/tmp/case.db` for each identifier first. Link verified sections to case facts and mark all legal suggestions as advisory for Legal Cell verification.

$ARGUMENTS
