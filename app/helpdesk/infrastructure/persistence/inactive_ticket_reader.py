"""Lectura de tickets ASSIGNED_L1 sin actividad del analista (US16, T73)."""
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.helpdesk.application.ports import IInactiveTicketReader, InactiveTicketCandidate

# Actividad = lo más reciente entre recibir el ticket (último paso a ASSIGNED_L1) y su último comentario en él.
# Sin historial (datos legados) se usa updated_at como momento de asignación.
_CANDIDATES = text(
    """
    SELECT id, workspace_id, assigned_analyst_id, last_activity_at FROM (
        SELECT t.id, t.workspace_id, t.assigned_analyst_id,
               GREATEST(
                   COALESCE(
                       (SELECT max(h.changed_at) FROM helpdesk_ticket_status_history h
                        WHERE h.ticket_id = t.id AND h.new_status = 'ASSIGNED_L1'),
                       t.updated_at
                   ),
                   COALESCE(
                       (SELECT max(c.created_at) FROM helpdesk_ticket_comments c
                        WHERE c.ticket_id = t.id AND c.author_id = t.assigned_analyst_id),
                       '-infinity'::timestamptz
                   )
               ) AS last_activity_at
        FROM helpdesk_tickets t
        WHERE t.status = 'ASSIGNED_L1' AND t.assigned_analyst_id IS NOT NULL
    ) activity
    WHERE last_activity_at <= :idle_since
    ORDER BY last_activity_at
    """
)
_LOCK = text(
    """
    SELECT 1 FROM helpdesk_tickets
    WHERE id = :t AND status = 'ASSIGNED_L1' AND assigned_analyst_id = :a
    FOR UPDATE SKIP LOCKED
    """
)


class SqlAlchemyInactiveTicketReader(IInactiveTicketReader):
    def __init__(self, session: Session) -> None:
        self._session = session

    def candidates(self, idle_since: datetime) -> list[InactiveTicketCandidate]:
        rows = self._session.execute(_CANDIDATES, {"idle_since": idle_since}).all()
        return [
            InactiveTicketCandidate(
                ticket_id=r.id, workspace_id=r.workspace_id, analyst_id=r.assigned_analyst_id,
                last_activity_at=r.last_activity_at,
            )
            for r in rows
        ]

    def lock_if_still_assigned(self, ticket_id: uuid.UUID, analyst_id: uuid.UUID) -> bool:
        return self._session.execute(_LOCK, {"t": ticket_id, "a": analyst_id}).first() is not None
