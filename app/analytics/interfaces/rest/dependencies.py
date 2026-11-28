"""Inyección de dependencias para los endpoints de Analytics."""
import uuid
from datetime import UTC, datetime

from fastapi import Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.application.audit_log_service import AuditLogService
from app.analytics.application.knowledge_gap_service import KnowledgeGapService
from app.analytics.application.metrics_service import MetricsService
from app.analytics.application.report_export_service import ReportExportService
from app.analytics.domain.metrics import RoiAssumptions
from app.analytics.application.ports import ITicketTraceReader
from app.analytics.domain.exceptions import InvalidDateRangeError
from app.analytics.domain.repositories import AuditLogFilter
from app.analytics.infrastructure.persistence.audit_log_repository import SqlAlchemyAuditLogRepository
from app.analytics.infrastructure.persistence.helpdesk_metrics_reader import SqlAlchemyHelpdeskMetricsReader
from app.analytics.infrastructure.persistence.knowledge_gap_repository import SqlAlchemyKnowledgeGapRepository
from app.analytics.infrastructure.persistence.low_confidence_alert_reader import SqlAlchemyLowConfidenceAlertReader
from app.analytics.infrastructure.persistence.ticket_trace_reader import SqlAlchemyTicketTraceReader
from app.analytics.infrastructure.reporting.pdf_csv_report_exporter import PdfCsvReportExporter
from app.core.config import get_settings
from app.core.database import get_db
from app.iam.domain.permissions import Permission
from app.iam.infrastructure.persistence.models import UserModel
from app.iam.interfaces.rest.auth_dependencies import CurrentUser, require_permission
from app.shared.infrastructure.event_bus import InMemoryEventBus, get_event_bus


def _resolve_user_names(session: Session):
    def _lookup(user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not user_ids:
            return {}
        rows = session.execute(select(UserModel.id, UserModel.full_name).where(UserModel.id.in_(user_ids))).all()
        return {row.id: row.full_name for row in rows}

    return _lookup


def get_ticket_trace_reader(db: Session = Depends(get_db)) -> ITicketTraceReader:
    return SqlAlchemyTicketTraceReader(db)


def get_audit_log_service(
    db: Session = Depends(get_db),
    trace_reader: ITicketTraceReader = Depends(get_ticket_trace_reader),
    bus: InMemoryEventBus = Depends(get_event_bus),
) -> AuditLogService:
    return AuditLogService(
        repository=SqlAlchemyAuditLogRepository(db),
        user_names=_resolve_user_names(db),
        trace_reader=trace_reader,
        exporter=PdfCsvReportExporter(),
        events=bus,
    )


def _as_utc(value: datetime | None) -> datetime | None:
    """Las fechas sin zona horaria se interpretan como UTC antes de consultar."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def audit_log_filter(
    event_type: str | None = Query(
        None, max_length=80, description="Tipo de evento, coincidencia exacta (ej. AiResolutionReviewed)."
    ),
    ticket_id: uuid.UUID | None = Query(None, description="Solo las entradas de este ticket."),
    actor_id: uuid.UUID | None = Query(
        None, description="Solo las entradas cuyo actor es este usuario (validador, quien cambió el estado...)."
    ),
    from_date: datetime | None = Query(
        None, description="Fecha inicial inclusiva (ISO 8601). Sin zona horaria se toma como UTC."
    ),
    to_date: datetime | None = Query(
        None, description="Fecha final inclusiva (ISO 8601). Sin zona horaria se toma como UTC."
    ),
    current_user: CurrentUser = Depends(require_permission(Permission.AUDIT_READ)),
) -> AuditLogFilter:
    """Lee y valida los filtros de la bitácora. Lo reutilizan la consulta paginada y la exportación (T97)."""
    start, end = _as_utc(from_date), _as_utc(to_date)
    if start is not None and end is not None and start > end:
        raise InvalidDateRangeError("La fecha inicial no puede ser posterior a la fecha final.")
    return AuditLogFilter(
        workspace_id=current_user.workspace_id,
        event_type=event_type.strip() if event_type and event_type.strip() else None,
        ticket_id=ticket_id,
        actor_id=actor_id,
        from_date=start,
        to_date=end,
    )


def get_knowledge_gap_service(
    db: Session = Depends(get_db),
    bus: InMemoryEventBus = Depends(get_event_bus),
) -> KnowledgeGapService:
    settings = get_settings()
    return KnowledgeGapService(
        db,
        SqlAlchemyKnowledgeGapRepository(db),
        SqlAlchemyLowConfidenceAlertReader(db),
        window_days=settings.knowledge_gap_window_days,
        min_occurrences=settings.knowledge_gap_min_occurrences,
        events=bus,
        user_names=_resolve_user_names(db),
    )


def roi_assumptions() -> RoiAssumptions:
    settings = get_settings()
    return RoiAssumptions(
        cost_per_l1_ticket=settings.roi_cost_per_l1_ticket,
        cost_per_self_service_ticket=settings.roi_cost_per_self_service_ticket,
        minutes_per_ticket=settings.roi_minutes_per_ticket,
        currency=settings.roi_currency,
    )


def get_metrics_service(db: Session = Depends(get_db)) -> MetricsService:
    return MetricsService(SqlAlchemyHelpdeskMetricsReader(db), roi=roi_assumptions())


def get_report_export_service(
    db: Session = Depends(get_db),
    bus: InMemoryEventBus = Depends(get_event_bus),
) -> ReportExportService:
    reader = SqlAlchemyHelpdeskMetricsReader(db)
    return ReportExportService(
        reader,
        MetricsService(reader, roi=roi_assumptions()),
        PdfCsvReportExporter(),
        events=bus,
    )
