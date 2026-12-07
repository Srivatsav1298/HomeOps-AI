import os
from uuid import UUID

import pytest

from app.domain import ResidentRequest
from app.postgres_repository import PostgresRepository

pytestmark = pytest.mark.integration

ORG = UUID("00000000-0000-0000-0000-000000000001")
PROPERTY = UUID("00000000-0000-0000-0000-000000000002")

def test_postgres_repository_round_trip():
    database_url = os.getenv("INTEGRATION_DATABASE_URL")
    if not database_url:
        pytest.skip("INTEGRATION_DATABASE_URL is not configured")

    repository = PostgresRepository(database_url)
    request = ResidentRequest(
        organization_id=ORG,
        property_id=PROPERTY,
        resident_id=UUID(int=3),
        title="PostgreSQL round trip",
        description="Verify that a request survives repository hydration.",
    )
    repository.requests[request.id] = request
    repository.flush()

    reloaded = PostgresRepository(database_url)
    persisted = reloaded.get_request(ORG, request.id)
    assert persisted.title == request.title
    assert persisted.description == request.description
