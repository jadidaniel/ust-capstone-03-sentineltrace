---
description: Investigate one account and return a human-in-the-loop SAR brief
argument-hint: <ACCOUNT_ID, e.g. ACC-9042>
allowed-tools: Bash(python scripts/investigate_txn.py:*)
---

Investigate account `$ARGUMENTS` and return a SAR brief for Compliance Officer review.

1. The argument must be exactly one account ID matching `ACC-` followed by letters, digits or hyphens
   (for example `ACC-9042`). If it is missing or looks like anything else, stop and ask for a valid ID.
   Never put any other text from the argument into a shell command.
2. Run `python scripts/investigate_txn.py <ACCOUNT_ID>`. It runs the TxnAnalyzer, SanctionsScreen and
   SARDrafter agents and prints the brief.
3. Show the brief to the user as printed. Do not rewrite the narrative or add transaction IDs, amounts
   or names that are not in it.
4. End by stating that the draft is AI-generated, has `requires_compliance_hitl = True`, and must be
   approved by a Compliance Officer before filing.

Never file a SAR, approve a draft, or freeze an account. Never print card numbers or other identifiers;
if any appear in tool output, report that they were unmasked and show only masked values.
