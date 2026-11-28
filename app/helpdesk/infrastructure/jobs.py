"""Jobs periódicos del contexto Helpdesk que registra el scheduler (T60)."""
import logging

logger = logging.getLogger(__name__)


def release_inactive_tickets() -> None:
    """Job `release_inactive_tickets` (US16, T73): libera tickets ASSIGNED_L1 sin actividad del analista."""
    from app.core.database import SessionLocal
    from app.helpdesk.application.inactivity_release_service import InactivityReleaseService
    from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
    from app.helpdesk.infrastructure.persistence.inactive_ticket_reader import SqlAlchemyInactiveTicketReader
    from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
    from app.shared.infrastructure.event_bus import event_bus

    with SessionLocal() as session:
        InactivityReleaseService(
            session,
            SqlAlchemyTicketRepository(session),
            SqlAlchemyInactiveTicketReader(session),
            IamBusinessRulesProvider.for_session(session),
            event_bus,
        ).run()
