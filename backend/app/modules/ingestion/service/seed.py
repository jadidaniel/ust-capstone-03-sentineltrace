"""Seed the ledger from the synthetic file ``data/aml_transactions.csv`` (S1.1 exit check).

Idempotent: a second run finds every row already loaded (counted as duplicates). Synthetic data
only. Used by tests and by an operator through ``IngestionFacade.load_file``.
"""

import uuid
from pathlib import Path

from app.modules.ingestion.schemas import BatchOut, Principal
from app.modules.ingestion.service.facade import IngestionFacade

SEED_FILE_NAME = "aml_transactions.csv"


def seed_from_csv(
    facade: IngestionFacade, *, tenant_id: uuid.UUID, actor_id: uuid.UUID, path: Path
) -> BatchOut:
    principal = Principal(user_id=actor_id, tenant_id=tenant_id, roles=frozenset({"admin"}))
    return facade.load_file(
        principal, content=path.read_bytes(), source=path.name, file_format="csv"
    )
