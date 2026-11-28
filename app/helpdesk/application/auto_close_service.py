"""Cierre automático de tickets resueltos sin confirmación del colaborador (US18 escenario 3, T88)."""
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.helpdesk.application.ports import HelpdeskRules, IBusinessRulesProvider, IResolvedTicketReader
from app.helpdesk.domain.repositories import ITicketRepository
from app.shared.infrastructure.event_bus import InMemoryEventBus

logger = logging.getLogger(__name__)

MIN_LOOKBACK_HOURS = 1  # mínimo permitido para auto_close_resolved_hours (US08)


@dataclass(frozen=True)
class AutoCloseSummary:
    checked: int
    closed: list[uuid.UUID]


class AutoCloseService:
    def __init__(
        self,
        session: Session,
        tickets: ITicketRepository,
        resolved: IResolvedTicketReader,
        rules: IBusinessRulesProvider,
        events: InMemoryEventBus,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._tickets = tickets
        self._resolved = resolved
        self._rules = rules
        self._events = events
        self._clock = clock or (lambda: datetime.now(UTC))

    def run(self) -> AutoCloseSummary:
        now = self._clock()
        candidates = self._resolved.resolved_before(now - timedelta(hours=MIN_LOOKBACK_HOURS))
        rules_cache: dict[uuid.UUID, HelpdeskRules] = {}
        closed: list[uuid.UUID] = []
        for candidate in candidates:
            rules = rules_cache.setdefault(candidate.workspace_id, self._rules.for_workspace(candidate.workspace_id))
            hours = int((now - candidate.resolved_at).total_seconds() // 3600)
            if hours < rules.auto_close_resolved_hours:
                continue
            try:
                if not self._resolved.lock_if_still_resolved(candidate.ticket_id):
                    self._session.commit()
                    continue
                ticket = self._tickets.find_by_id(candidate.ticket_id)
                ticket.auto_close(hours_without_confirmation=hours, threshold_hours=rules.auto_close_resolved_hours)
                self._tickets.save(ticket)
                self._session.commit()
                self._events.publish_all(ticket.pull_events())
                closed.append(ticket.id)
            except Exception:  # noqa: BLE001 - un ticket que falla no detiene el cierre de los demás
                self._session.rollback()
                logger.exception("No se pudo cerrar automáticamente el ticket %s", candidate.ticket_id)
        if closed:
            logger.info("Cerrados automáticamente: %d ticket(s)", len(closed))
        return AutoCloseSummary(checked=len(candidates), closed=closed)
