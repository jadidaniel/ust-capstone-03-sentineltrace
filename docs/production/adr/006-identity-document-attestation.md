# ADR-006: Identity documents verified by vendor attestation; no ID numbers stored

Status: Accepted · Date: 2026-12-16

## Context
The organisation's data-handling rule forbids requesting, storing, processing or showing government ID numbers: Aadhaar, PAN-card, passport, SSN and licence numbers. KYC still needs evidence that a customer's identity document was checked. The prototype handles this by taking the document type, issuing country, expiry and KYC status only, with no number field.

## Decision
- The application never collects, stores, logs, sends or displays an ID number.
- Document verification is done by an external KYC vendor. The vendor's signed webhook returns an **attestation**: `verified`, `failed` or `not_checked`, plus the vendor's reference ID and the date.
- The database holds the attestation fields only. Its schema has no column for an ID number, and a contract test fails if any endpoint or schema gains such a field.
- The intake form takes document type, issuing country and expiry date. Name and address fields refuse ID-shaped values without echoing them.
- Changing this rule needs a written exception from the organisation's administrators and a DPIA update.

## Consequences
- KYC depends on a vendor contract (PRD_v2 section 12, ROADMAP section 5).
- Officers see the vendor's result, not the document image or number.
- Duplicate-customer checks use the vendor reference, not the ID number.

## Alternatives considered
- **Store the ID number, encrypted:** rejected; it breaks the organisation's rule.
- **Store a hash of the ID number for matching:** rejected for the same reason; a hash of a government ID is still that ID's data.
- **Manual document check by officers with no record:** rejected; it leaves no evidence trail for audit.
