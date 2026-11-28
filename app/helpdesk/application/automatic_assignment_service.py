"""Asignación automática de tickets por carga de trabajo (US16 escenarios 1 y 3, T72).

Se dispara cuando un ticket llega a PENDING_ASSIGNMENT (triaje sin autoservicio, rechazo del autoservicio,
liberación manual o por inactividad). Si la regla `auto_assignment_enabled` del workspace está activa, el ticket pasa
a ASSIGNED_L1 con el analista L1 disponible de menor carga; si no hay ninguno, sigue en PENDING_ASSIGNMENT.
"""
import logging
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.helpdesk.application.ports import IAnalystWorkloadReader, IBusinessRulesProvider
from app.helpdesk.domain.enums import TicketStatus
from app.helpdesk.domain.repositories import ITicketRepository
from app.helpdesk.domain.workload_assignment import WorkloadAssignmentDomainService
from app.shared.infrastructure.event_bus import InMemoryEventBus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AssignmentOutcome:
    assigned: bool
    analyst_id: uuid.UUID | None = None
    reason: str = ""


class AutomaticAssignmentService:
    def __init__(
        self,
        session: Session,
        tickets: ITicketRepository,
        workloads: IAnalystWorkloadReader,
        rules: IBusinessRulesProvider,
        events: InMemoryEventBus,
    ) -> None:
        self._session = session
        self._tickets = tickets
        self._workloads = workloads
        self._rules = rules
        self._events = events

    def assign_if_pending(self, ticket_id: uuid.UUID, *, exclude: tuple[uuid.UUID, ...] = ()) -> AssignmentOutcome:
        ticket = self._tickets.find_by_id(ticket_id)
        if ticket is None or ticket.status is not TicketStatus.PENDING_ASSIGNMENT:
            return AssignmentOutcome(False, reason="not_pending")
        if not self._rules.for_workspace(ticket.workspace_id).auto_assignment_enabled:
            return AssignmentOutcome(False, reason="disabled")

        # Evita que dos asignaciones simultáneas del mismo workspace lean la misma carga
        self._workloads.lock_workspace_assignment(ticket.workspace_id)
        chosen = WorkloadAssignmentDomainService.choose(
            self._workloads.available_l1_workloads(ticket.workspace_id), exclude=exclude
        )
        if chosen is None:
            # US16 escenario 3: sin analistas disponibles el ticket sigue pendiente de asignación
            self._session.commit()  # libera el candado; no hay cambios pendientes
            logger.info("Sin analistas L1 disponibles: el ticket %s sigue en PENDING_ASSIGNMENT", ticket.code)
            return AssignmentOutcome(False, reason="no_available_analyst")

        ticket.assign_automatically(analyst_id=chosen.analyst_id, active_tickets=chosen.active_tickets)
        self._tickets.save(ticket)
        self._session.commit()
        self._events.publish_all(ticket.pull_events())
        logger.info("Ticket %s asignado automáticamente a %s", ticket.code, chosen.analyst_id)
        return AssignmentOutcome(True, analyst_id=chosen.analyst_id, reason="assigned")
