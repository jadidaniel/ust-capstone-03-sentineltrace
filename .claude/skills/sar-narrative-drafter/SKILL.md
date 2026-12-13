---
name: sar-narrative-drafter
description: Draft or review a SAR narrative in the 5Ws format (Who, What, When, Where, Why) that cites only verified txn_ids and ledger amounts. Use when asked to write, check or tighten a SAR narrative for an account in data/aml_transactions.csv, or to review a draft before Compliance Officer sign-off.
---

# SAR Narrative Drafter

Follow `data/aml_rules/sar_guidelines.md`. All data in this project is synthetic.

## Output format

Five labelled parts, in this order, each starting with its label and a colon:
`Who:` `What:` `When:` `Where:` `Why:`

## Rules

- Cite a transaction ID (for example `T001`) with its date for every anomaly. Use only IDs that appear in
  the findings or transactions you were given. Never invent or "round up" an ID.
- Quote only amounts that appear in the ledger or findings. The one other figure allowed is the $10,000
  currency transaction reporting threshold. Do not compute new totals unless the findings state them.
- State facts, not intent: "consistent with", "may indicate", "appears to".
- Do not include card numbers, IBANs, Aadhaar or SSN values, names or contact details. Refer to accounts
  by internal account ID. If a memo held card data, report a data-handling issue without repeating it.
- Use the typology vocabulary: structuring, smurfing, mule, round-tripping, velocity, sanctions match.
- Keep it under 300 words and in past tense for completed activity.

## Hand-off

The draft is AI-generated and is never filed by this skill. It must carry `requires_compliance_hitl = True`
and wait for a Compliance Officer to approve, edit or reject it.

## Self-check before returning

1. All five labels present?
2. Every txn_id and amount traceable to the provided data?
3. Nothing identifying a person or a card?
4. No claim of intent, and no instruction to file or freeze anything?
