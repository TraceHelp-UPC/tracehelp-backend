"""Lectura de tickets RESOLVED pendientes de confirmación para el cierre automático (US18, T88)."""
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.helpdesk.application.ports import IResolvedTicketReader, ResolvedTicketCandidate

_RESOLVED = text(
    """
    SELECT id, workspace_id, resolved_at FROM helpdesk_tickets
    WHERE status = 'RESOLVED' AND resolved_at IS NOT NULL AND resolved_at <= :cutoff
    ORDER BY resolved_at
    """
)
_LOCK = text("SELECT 1 FROM helpdesk_tickets WHERE id = :t AND status = 'RESOLVED' FOR UPDATE SKIP LOCKED")


class SqlAlchemyResolvedTicketReader(IResolvedTicketReader):
    def __init__(self, session: Session) -> None:
        self._session = session

    def resolved_before(self, cutoff: datetime) -> list[ResolvedTicketCandidate]:
        rows = self._session.execute(_RESOLVED, {"cutoff": cutoff}).all()
        return [ResolvedTicketCandidate(ticket_id=r.id, workspace_id=r.workspace_id, resolved_at=r.resolved_at) for r in rows]

    def lock_if_still_resolved(self, ticket_id: uuid.UUID) -> bool:
        return self._session.execute(_LOCK, {"t": ticket_id}).first() is not None
