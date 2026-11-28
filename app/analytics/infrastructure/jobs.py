"""Jobs periódicos del contexto Analytics que registra el scheduler (T60)."""
import logging

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def knowledge_gap_analysis() -> None:
    """Job `knowledge_gap_analysis` (US22, T100): recalcula las brechas de conocimiento de cada workspace activo."""
    from app.analytics.application.knowledge_gap_service import KnowledgeGapService
    from app.analytics.infrastructure.persistence.knowledge_gap_repository import SqlAlchemyKnowledgeGapRepository
    from app.analytics.infrastructure.persistence.low_confidence_alert_reader import SqlAlchemyLowConfidenceAlertReader
    from app.core.database import SessionLocal
    from app.shared.infrastructure.event_bus import event_bus

    settings = get_settings()
    with SessionLocal() as session:
        results = KnowledgeGapService(
            session,
            SqlAlchemyKnowledgeGapRepository(session),
            SqlAlchemyLowConfidenceAlertReader(session),
            window_days=settings.knowledge_gap_window_days,
            min_occurrences=settings.knowledge_gap_min_occurrences,
            events=event_bus,
        ).analyze_all()
    logger.info(
        "Brechas de conocimiento: %d workspace(s), %d candidato(s) nuevo(s)",
        len(results),
        sum(r.new_candidates for r in results),
    )
