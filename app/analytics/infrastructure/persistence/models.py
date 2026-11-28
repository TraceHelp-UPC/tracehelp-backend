"""Modelos ORM del contexto Analytics (tablas analytics_*)."""
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AuditLogModel(Base):
    """Bitácora de auditoría inmutable encadenada por workspace (US15, T36; US21, T96)."""

    __tablename__ = "analytics_audit_log"
    __table_args__ = (
        Index("ix_analytics_audit_log_workspace_occurred", "workspace_id", "occurred_at"),
        Index("ix_analytics_audit_log_workspace_seq", "workspace_id", "seq"),
        Index("ix_analytics_audit_log_event_type", "event_type"),
        Index("ix_analytics_audit_log_ticket_id", "ticket_id"),
        Index("ix_analytics_audit_log_actor_id", "actor_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=False, start=1), unique=True, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_workspaces.id"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam_users.id"), nullable=True)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("helpdesk_tickets.id", ondelete="SET NULL"), nullable=True
    )
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    integrity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class KnowledgeGapModel(Base):
    """Temas con consultas sin evidencia suficiente en los manuales (US22, T100, migración 0016)."""

    __tablename__ = "analytics_knowledge_gaps"
    __table_args__ = (
        UniqueConstraint("workspace_id", "topic_key", name="uq_analytics_knowledge_gaps_workspace_topic"),
        CheckConstraint("status IN ('OPEN','DOCUMENTED','DISMISSED')", name="status"),
        CheckConstraint("occurrences >= 0", name="occurrences_non_negative"),
        Index("ix_analytics_knowledge_gaps_workspace_rank", "workspace_id", "is_candidate", "occurrences"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_workspaces.id", ondelete="CASCADE"), nullable=False)
    topic_key: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    keyword: Mapped[str | None] = mapped_column(String(80), nullable=True)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    avg_best_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_best_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_tickets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_candidate: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'OPEN'"))
    status_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_changed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("iam_users.id", ondelete="SET NULL"), nullable=True
    )
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
