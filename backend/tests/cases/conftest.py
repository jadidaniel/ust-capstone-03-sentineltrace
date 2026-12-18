"""Case test fixtures: the migrated SQLite schema from the persistence suite plus a world."""

import pytest
from sqlalchemy.orm import Session

from tests.cases.support import World, build_world
from tests.persistence.conftest import session, sqlite_engine  # noqa: F401


@pytest.fixture
def world(session: Session) -> World:  # noqa: F811
    return build_world(session)
