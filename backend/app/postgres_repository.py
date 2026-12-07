"""Durable repository used when DATABASE_URL is configured.

The in-memory repository remains the deterministic test adapter. This adapter
hydrates the same domain-shaped collections and flushes mutations transactionally
through SQLAlchemy, so the existing application services do not change behavior
when deployed with PostgreSQL.
"""
from uuid import UUID
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from .config import sqlalchemy_sync_url
from .domain import *
from .persistence import Base, RequestRow, AuditEventRow, DocumentRow, TaskRow, PropertyRow, UserRow, AIUsageRow, MessageRow, OrganizationRow
from .services import InMemoryRepository

class PostgresRepository(InMemoryRepository):
    def __init__(self, database_url: str):
        super().__init__()
        sync_url = sqlalchemy_sync_url(database_url)
        self.engine = create_engine(sync_url, pool_pre_ping=True)
        Base.metadata.create_all(self.engine)
        self._hydrate()

    def _hydrate(self):
        with Session(self.engine) as session:
            for row in session.scalars(select(RequestRow)): self.requests[row.id] = ResidentRequest.model_validate(row.__dict__ | {"_sa_instance_state": None})
            for row in session.scalars(select(DocumentRow)): self.documents[row.id] = Document.model_validate(row.__dict__ | {"_sa_instance_state": None})
            for row in session.scalars(select(TaskRow)): self.tasks[row.id] = MaintenanceTask.model_validate(row.__dict__ | {"_sa_instance_state": None})
            for row in session.scalars(select(PropertyRow)): self.properties[row.id] = Property.model_validate(row.__dict__ | {"_sa_instance_state": None})
            for row in session.scalars(select(UserRow)): self.users[row.id] = User.model_validate(row.__dict__ | {"_sa_instance_state": None})
            for row in session.scalars(select(AIUsageRow)): self.ai_usage.append(AIUsage.model_validate(row.__dict__ | {"_sa_instance_state": None}))
            for row in session.scalars(select(MessageRow)): self.messages[row.id] = Message(id=row.id, organization_id=row.organization_id, request_id=row.request_id, author_id=row.author_id, author_role=Role(row.author_role), body=row.body, created_at=row.created_at)
            for row in session.scalars(select(OrganizationRow)): self.organizations[row.id] = Organization(id=row.id, name=row.name, created_at=row.created_at)
            for row in session.scalars(select(AuditEventRow)):
                self.events.append(AuditEvent(id=row.id, organization_id=row.organization_id, actor_id=row.actor_id, action=row.action, entity_id=row.entity_id, metadata=row.metadata_json, created_at=row.created_at))

    def flush(self):
        with Session(self.engine) as session:
            for item in self.requests.values(): session.merge(RequestRow(**item.model_dump()))
            for item in self.documents.values(): session.merge(DocumentRow(**item.model_dump()))
            for item in self.tasks.values(): session.merge(TaskRow(**item.model_dump()))
            for item in self.properties.values(): session.merge(PropertyRow(**{**item.model_dump(), "resident_ids": [str(value) for value in item.resident_ids]}))
            for item in self.users.values(): session.merge(UserRow(**item.model_dump()))
            for item in self.ai_usage: session.merge(AIUsageRow(**item.model_dump()))
            for item in self.messages.values(): session.merge(MessageRow(id=item.id, organization_id=item.organization_id, request_id=item.request_id, author_id=item.author_id, author_role=item.author_role.value, body=item.body, created_at=item.created_at))
            for item in self.organizations.values(): session.merge(OrganizationRow(id=item.id, name=item.name, created_at=item.created_at))
            for item in self.events: session.merge(AuditEventRow(id=item.id, organization_id=item.organization_id, actor_id=item.actor_id, action=item.action, entity_id=item.entity_id, metadata_json=item.metadata, created_at=item.created_at))
            session.commit()

    def ping(self) -> None:
        """Verify the database connection used by readiness probes."""
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
