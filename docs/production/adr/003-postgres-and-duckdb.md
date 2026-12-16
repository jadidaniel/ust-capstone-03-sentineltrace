# ADR-003: PostgreSQL as system of record; DuckDB for analytics

Status: Accepted · Date: 2026-12-16

## Context
Cases, drafts, approvals, screening dispositions, KYC records and the audit chain all need transactions, constraints, row-level security and point-in-time recovery. The prototype keeps them in memory, and DuckDB is a file-based analytics engine that does not suit multi-user transactional writes. The capstone also used SQLite for a masked mirror for the MCP server; that mirror is a development tool and does not carry into production.

## Decision
- **PostgreSQL 16 or later** is the system of record. Row-level security keys every row to a tenant. Check constraints back the HITL flag and four-eyes rules.
- **DuckDB** runs batch feature computation over Parquet snapshots in the object store. Its output becomes findings in PostgreSQL. It holds no system-of-record data.
- The SQLite mirror and the MCP development servers stay in the developer tooling only.

## Consequences
- Migrations, backups and PITR are standard PostgreSQL operations.
- Batch analytics is reproducible from stored snapshots (rule version plus snapshot ID on each finding).
- Two data engines to operate, with clear roles.

## Alternatives considered
- **DuckDB for everything:** weak for concurrent writers and tenant-level security.
- **A document store:** weaker constraints for the HITL and four-eyes rules, which need to hold in the database.
