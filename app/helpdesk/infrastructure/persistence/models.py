"""Modelos ORM del contexto Helpdesk (tablas helpdesk_*).

Sprint 2: escalamiento L2 en helpdesk_tickets (US17, 0012), notificaciones (US19, 0013) y calificaciones (US18, 0017).
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.core.database import Base
from app.helpdesk.domain.enums import ImpactLevel, SupportTier, TicketCategory, TicketPriority, TicketStatus
from app.shared.domain.specialist_group import SpecialistGroup


def _enum(enum_cls, name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=30,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda cls: [e.value for e in cls],
    )


class TicketModel(Base):
    __tablename__ = "helpdesk_tickets"
    __table_args__ = (
        Index("ix_helpdesk_tickets_workspace_id_status", "workspace_id", "status"),
        Index("ix_helpdesk_tickets_assigned_analyst_id", "assigned_analyst_id"),
        Index("ix_helpdesk_tickets_assigned_specialist_id", "assigned_specialist_id"),
        Index("ix_helpdesk_tickets_workspace_escalated_group", "workspace_id", "escalated_group"),
        Index("ix_helpdesk_tickets_reporter_id", "reporter_id"),
        Index("ix_helpdesk_tickets_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ticket_number: Mapped[int] = mapped_column(Integer, Identity(start=1), unique=True, nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_workspaces.id"), nullable=False)
    reporter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_users.id"), nullable=False)
    assigned_analyst_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam_users.id"), nullable=True)
    escalated_group: Mapped[SpecialistGroup | None] = mapped_column(
        _enum(SpecialistGroup, "escalated_group"), nullable=True
    )
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_specialist_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("iam_users.id", name="fk_helpdesk_tickets_assigned_specialist_id"), nullable=True
    )
    specialist_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    affected_module: Mapped[str | None] = mapped_column(String(100), nullable=True)
    impact_level: Mapped[ImpactLevel] = mapped_column(_enum(ImpactLevel, "impact_level"), nullable=False)
    status: Mapped[TicketStatus] = mapped_column(_enum(TicketStatus, "ticket_status"), nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(_enum(TicketPriority, "ticket_priority"), nullable=False)
    category: Mapped[TicketCategory | None] = mapped_column(_enum(TicketCategory, "ticket_category"), nullable=True)
    current_tier: Mapped[SupportTier] = mapped_column(_enum(SupportTier, "support_tier"), nullable=False)
    external_itsm_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    evidences: Mapped[list["TicketEvidenceModel"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="TicketEvidenceModel.uploaded_at", lazy="selectin"
    )
    comments: Mapped[list["TicketCommentModel"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="TicketCommentModel.created_at", lazy="selectin"
    )
    status_history: Mapped[list["TicketStatusHistoryModel"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketStatusHistoryModel.changed_at",
        lazy="selectin",
    )
    ratings: Mapped[list["TicketRatingModel"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketRatingModel.created_at",
        lazy="selectin",
    )


class TicketStatusHistoryModel(Base):
    __tablename__ = "helpdesk_ticket_status_history"
    __table_args__ = (Index("ix_helpdesk_ticket_status_history_ticket_changed", "ticket_id", "changed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"), nullable=False)
    previous_status: Mapped[TicketStatus] = mapped_column(_enum(TicketStatus, "ticket_status"), nullable=False)
    new_status: Mapped[TicketStatus] = mapped_column(_enum(TicketStatus, "ticket_status"), nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam_users.id"), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    ticket: Mapped[TicketModel] = relationship(back_populates="status_history")


class TicketRatingModel(Base):
    """Calificación de satisfacción por ciclo de resolución (US18, T88, migración 0017)."""

    __tablename__ = "helpdesk_ticket_ratings"
    __table_args__ = (
        CheckConstraint("stars BETWEEN 1 AND 5", name="stars_range"),
        CheckConstraint("outcome IN ('CLOSED','REOPENED')", name="outcome"),
        Index("ix_helpdesk_ticket_ratings_ticket_id", "ticket_id"),
        Index("ix_helpdesk_ticket_ratings_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_workspaces.id"), nullable=False)
    rated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_users.id"), nullable=False)
    stars: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comment: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    ticket: Mapped[TicketModel] = relationship(back_populates="ratings")


class TicketEvidenceModel(Base):
    __tablename__ = "helpdesk_ticket_evidences"
    __table_args__ = (Index("ix_helpdesk_ticket_evidences_ticket_id", "ticket_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(50), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_data: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    ticket: Mapped[TicketModel] = relationship(back_populates="evidences")


class TicketCommentModel(Base):
    __tablename__ = "helpdesk_ticket_comments"
    __table_args__ = (Index("ix_helpdesk_ticket_comments_ticket_id", "ticket_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"), nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_ai_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    is_internal_note: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    ticket: Mapped[TicketModel] = relationship(back_populates="comments")


class NotificationModel(Base):
    __tablename__ = "helpdesk_notifications"
    __table_args__ = (
        CheckConstraint(
            "type IN ('TICKET_STATUS_CHANGED','MESSAGE_POSTED','ESCALATED_TICKET_RESOLVED')",
            name="ck_helpdesk_notifications_type",
        ),
        Index("ix_helpdesk_notifications_recipient_created", "recipient_id", text("created_at DESC")),
        Index(
            "ix_helpdesk_notifications_recipient_unread",
            "recipient_id",
            postgresql_where=text("read_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_workspaces.id"), nullable=False)
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam_users.id", ondelete="CASCADE"), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("helpdesk_tickets.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
