"""Liberación de tickets por inactividad del analista (US16 escenario 2, T73).

El job `release_inactive_tickets` busca tickets ASSIGNED_L1 cuya última actividad del analista asignado supera los
`inactivity_release_minutes` del workspace (US08) y los devuelve a PENDING_ASSIGNMENT. La asignación automática (T72)
los entrega después a otro analista disponible, nunca al mismo (previous_assignee_id).
"""
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.helpdesk.application.ports import HelpdeskRules, IBusinessRulesProvider, IInactiveTicketReader
from app.helpdesk.domain.repositories import ITicketRepository
from app.shared.infrastructure.event_bus import InMemoryEventBus

logger = logging.getLogger(__name__)

# Mínimo permitido para inactivity_release_minutes (US08): nada más reciente puede estar inactivo
MIN_LOOKBACK_MINUTES = 5


@dataclass(frozen=True)
class ReleaseSummary:
    checked: int
    released: list[uuid.UUID]
    skipped: int


class InactivityReleaseService:
    def __init__(
        self,
        session: Session,
        tickets: ITicketRepository,
        inactive: IInactiveTicketReader,
        rules: IBusinessRulesProvider,
        events: InMemoryEventBus,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._tickets = tickets
        self._inactive = inactive
        self._rules = rules
        self._events = events
        self._clock = clock or (lambda: datetime.now(UTC))

    def run(self) -> ReleaseSummary:
        now = self._clock()
        candidates = self._inactive.candidates(now - timedelta(minutes=MIN_LOOKBACK_MINUTES))
        rules_cache: dict[uuid.UUID, HelpdeskRules] = {}
        released: list[uuid.UUID] = []
        skipped = 0
        for candidate in candidates:
            rules = rules_cache.setdefault(candidate.workspace_id, self._rules.for_workspace(candidate.workspace_id))
            inactive_minutes = int((now - candidate.last_activity_at).total_seconds() // 60)
            if inactive_minutes < rules.inactivity_release_minutes:
                continue
            try:
                if self._release(candidate.ticket_id, candidate.analyst_id, inactive_minutes, rules.inactivity_release_minutes):
                    released.append(candidate.ticket_id)
                else:
                    skipped += 1
            except Exception:  # noqa: BLE001 - un ticket que falla no detiene la liberación de los demás
                self._session.rollback()
                skipped += 1
                logger.exception("No se pudo liberar por inactividad el ticket %s", candidate.ticket_id)
        if released:
            logger.info("Liberados por inactividad: %d ticket(s)", len(released))
        return ReleaseSummary(checked=len(candidates), released=released, skipped=skipped)

    def _release(self, ticket_id: uuid.UUID, analyst_id: uuid.UUID, inactive_minutes: int, threshold: int) -> bool:
        # Re-verifica dentro de la transacción: el analista pudo tomar acción o el ticket cambió de manos
        if not self._inactive.lock_if_still_assigned(ticket_id, analyst_id):
            self._session.commit()
            return False
        ticket = self._tickets.find_by_id(ticket_id)
        ticket.release_for_inactivity(inactive_minutes=inactive_minutes, threshold_minutes=threshold)
        self._tickets.save(ticket)
        self._session.commit()
        self._events.publish_all(ticket.pull_events())
        return True
