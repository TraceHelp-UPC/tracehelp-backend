"""Manejador que dispara la asignación automática cuando un ticket queda en PENDING_ASSIGNMENT (US16, T72).

Se suscribe a DomainEvent DESPUÉS de la auditoría y de las notificaciones, para que la bitácora registre primero el
paso a PENDING_ASSIGNMENT y luego la asignación. El analista que acaba de soltar el ticket (liberación manual o por
inactividad, T73) nunca lo recibe de vuelta (`previous_assignee_id`).
"""
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.helpdesk.application.automatic_assignment_service import AssignmentOutcome, AutomaticAssignmentService
from app.helpdesk.domain.enums import TicketStatus
from app.helpdesk.domain.events import TicketStatusChanged
from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
from app.helpdesk.infrastructure.persistence.analyst_workload_reader import SqlAlchemyAnalystWorkloadReader
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.shared.domain.aggregate_root import DomainEvent

logger = logging.getLogger(__name__)


class AutomaticAssignmentHandler:
    def __init__(
        self,
        session_factory: Callable[[], AbstractContextManager[Session]] = SessionLocal,
        events=None,
    ) -> None:
        self._session_factory = session_factory
        self._events = events

    def __call__(self, event: DomainEvent) -> AssignmentOutcome | None:
        if not isinstance(event, TicketStatusChanged) or event.new_status not in (
            TicketStatus.PENDING_ASSIGNMENT,
            TicketStatus.REOPENED,  # T88: un reabierto sin analista también se asigna (el servicio lo verifica)
        ):
            return None
        from app.shared.infrastructure.event_bus import event_bus

        exclude = (event.previous_assignee_id,) if event.previous_assignee_id else ()
        with self._session_factory() as session:
            service = AutomaticAssignmentService(
                session,
                SqlAlchemyTicketRepository(session),
                SqlAlchemyAnalystWorkloadReader(session),
                IamBusinessRulesProvider.for_session(session),
                self._events or event_bus,
            )
            return service.assign_if_pending(event.ticket_id, exclude=exclude)
