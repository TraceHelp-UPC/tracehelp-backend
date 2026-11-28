"""Esquemas Pydantic de respuesta para el contexto Analytics (US15, T36; US21, T96)."""
import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.analytics.application.audit_log_service import (
    AuditLogItemView,
    AuthorizingAnalystView,
    TicketAuditTraceView,
)
from app.analytics.application.ports import DiagnosisTraceSummary, TicketTraceSummary, TraceSourceItem
from app.analytics.domain.audit_entry import AuditIntegrityReport
from app.analytics.domain.knowledge_gap import KnowledgeGapStatus
from app.shared.domain.pagination import Page


class AuditLogEntryResponse(BaseModel):
    id: uuid.UUID
    seq: int | None = None
    workspace_id: uuid.UUID
    event_type: str
    actor_id: uuid.UUID | None
    actor_name: str
    entity_type: str
    entity_id: uuid.UUID | None
    ticket_id: uuid.UUID | None
    detail: dict[str, Any]
    integrity_hash: str
    previous_hash: str | None = None
    occurred_at: datetime

    @classmethod
    def from_view(cls, item: AuditLogItemView) -> "AuditLogEntryResponse":
        return cls(
            id=item.id,
            seq=item.seq,
            workspace_id=item.workspace_id,
            event_type=item.event_type,
            actor_id=item.actor_id,
            actor_name=item.actor_name,
            entity_type=item.entity_type,
            entity_id=item.entity_id,
            ticket_id=item.ticket_id,
            detail=item.detail,
            integrity_hash=item.integrity_hash,
            previous_hash=item.previous_hash,
            occurred_at=item.occurred_at,
        )


class AuditLogPageResponse(BaseModel):
    items: list[AuditLogEntryResponse]
    page: int
    size: int
    total: int
    total_pages: int

    @classmethod
    def from_page(cls, page: Page[AuditLogItemView]) -> "AuditLogPageResponse":
        return cls(
            items=[AuditLogEntryResponse.from_view(i) for i in page.items],
            page=page.page,
            size=page.size,
            total=page.total,
            total_pages=page.total_pages,
        )


class AuditIntegrityVerificationResponse(BaseModel):
    entry_id: uuid.UUID
    seq: int | None
    valid: bool
    status: str
    hash_valid: bool
    chain_valid: bool
    stored_hash: str
    computed_hash: str
    previous_entry_id: uuid.UUID | None
    stored_previous_hash: str | None
    expected_previous_hash: str | None
    verified_at: datetime
    message: str

    @classmethod
    def from_report(cls, report: AuditIntegrityReport) -> "AuditIntegrityVerificationResponse":
        return cls(
            entry_id=report.entry_id,
            seq=report.seq,
            valid=report.valid,
            status=report.status.value,
            hash_valid=report.hash_valid,
            chain_valid=report.chain_valid,
            stored_hash=report.stored_hash,
            computed_hash=report.computed_hash,
            previous_entry_id=report.previous_entry_id,
            stored_previous_hash=report.stored_previous_hash,
            expected_previous_hash=report.expected_previous_hash,
            verified_at=report.verified_at,
            message=report.message,
        )


class TraceTicketResponse(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    status: str
    priority: str
    category: str | None
    reporter_id: uuid.UUID
    reporter_name: str
    assigned_analyst_id: uuid.UUID | None
    assigned_analyst_name: str | None
    created_at: datetime
    resolved_at: datetime | None

    @classmethod
    def from_summary(cls, summary: TicketTraceSummary) -> "TraceTicketResponse":
        return cls(
            id=summary.id,
            code=summary.code,
            title=summary.title,
            status=summary.status,
            priority=summary.priority,
            category=summary.category,
            reporter_id=summary.reporter_id,
            reporter_name=summary.reporter_name,
            assigned_analyst_id=summary.assigned_analyst_id,
            assigned_analyst_name=summary.assigned_analyst_name,
            created_at=summary.created_at,
            resolved_at=summary.resolved_at,
        )


class TraceDiagnosisResponse(BaseModel):
    id: uuid.UUID
    outcome: str
    confidence_level: str | None
    best_score: float | None
    similarity_threshold: float | None
    self_service_threshold: float | None
    model: str | None
    review_status: str

    @classmethod
    def from_summary(cls, summary: DiagnosisTraceSummary) -> "TraceDiagnosisResponse":
        return cls(
            id=summary.id,
            outcome=summary.outcome,
            confidence_level=summary.confidence_level,
            best_score=summary.best_score,
            similarity_threshold=summary.similarity_threshold,
            self_service_threshold=summary.self_service_threshold,
            model=summary.model,
            review_status=summary.review_status,
        )


class TraceSourceResponse(BaseModel):
    reference: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    citation: str
    similarity: float

    @classmethod
    def from_item(cls, item: TraceSourceItem) -> "TraceSourceResponse":
        return cls(
            reference=item.reference,
            chunk_id=item.chunk_id,
            document_id=item.document_id,
            document_title=item.document_title,
            citation=item.citation,
            similarity=item.similarity,
        )


class AuthorizingAnalystResponse(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    decision: str
    reviewed_at: datetime | None

    @classmethod
    def from_view(cls, view: AuthorizingAnalystView) -> "AuthorizingAnalystResponse":
        return cls(
            id=view.id,
            name=view.name,
            role=view.role,
            decision=view.decision,
            reviewed_at=view.reviewed_at,
        )


class TicketAuditTraceResponse(BaseModel):
    ticket: TraceTicketResponse
    diagnosis: TraceDiagnosisResponse | None
    sources: list[TraceSourceResponse]
    authorizing_analyst: AuthorizingAnalystResponse | None
    events: list[AuditLogEntryResponse]
    total_events: int
    all_hashes_valid: bool

    @classmethod
    def from_view(cls, view: TicketAuditTraceView) -> "TicketAuditTraceResponse":
        return cls(
            ticket=TraceTicketResponse.from_summary(view.ticket),
            diagnosis=TraceDiagnosisResponse.from_summary(view.diagnosis) if view.diagnosis else None,
            sources=[TraceSourceResponse.from_item(s) for s in view.sources],
            authorizing_analyst=(
                AuthorizingAnalystResponse.from_view(view.authorizing_analyst)
                if view.authorizing_analyst
                else None
            ),
            events=[AuditLogEntryResponse.from_view(e) for e in view.events],
            total_events=view.total_events,
            all_hashes_valid=view.all_hashes_valid,
        )


class ExportedFileResponse(BaseModel):
    """Archivo exportado en Base64 para clientes que no manejan descargas binarias (Appsmith, US21 T97, US23 T108).

    En Appsmith: `download(Api.data.data_url, Api.data.file_name)`.
    """

    file_name: str = Field(..., examples=["bitacora-auditoria-20261127-153000.csv"])
    media_type: str = Field(..., examples=["text/csv; charset=utf-8"])
    size_bytes: int = Field(..., examples=[18342])
    content_base64: str
    data_url: str = Field(..., description="data:<media>;base64,<contenido>, listo para download() de Appsmith")

    @classmethod
    def from_file(cls, exported) -> "ExportedFileResponse":
        return cls(
            file_name=exported.file_name,
            media_type=exported.media_type,
            size_bytes=exported.size_bytes,
            content_base64=exported.content_base64,
            data_url=exported.data_url,
        )


# ----------------------------------------------------------------------------- brechas de conocimiento (US22, T100)
class KnowledgeGapSampleTicket(BaseModel):
    ticket_id: uuid.UUID
    code: str = Field(..., examples=["TK-0042"])
    title: str
    best_score: float | None = Field(None, examples=[0.41])
    occurred_at: datetime


class KnowledgeGapResponse(BaseModel):
    id: uuid.UUID
    topic_key: str = Field(..., examples=["red/vpn|vpn corporativa"])
    label: str = Field(..., examples=["Red/VPN · VPN corporativa"])
    category: str = Field(..., examples=["Red/VPN"])
    keyword: str | None = Field(None, examples=["vpn corporativa"])
    occurrences: int = Field(..., description="Consultas sin evidencia en la ventana analizada", examples=[4])
    avg_best_score: float | None = Field(None, description="Similitud promedio de la mejor evidencia", examples=[0.42])
    min_best_score: float | None = None
    is_candidate: bool = Field(..., description="true si alcanza el mínimo de repeticiones: candidato a nuevo manual")
    status: str = Field(..., description="OPEN, DOCUMENTED o DISMISSED", examples=["OPEN"])
    status_note: str | None = None
    status_changed_at: datetime | None = None
    status_changed_by_name: str | None = None
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    analyzed_at: datetime | None = None
    sample_tickets: list[KnowledgeGapSampleTicket]

    @classmethod
    def from_domain(cls, gap, names: dict[uuid.UUID, str] | None = None) -> "KnowledgeGapResponse":
        names = names or {}
        return cls(
            id=gap.id,
            topic_key=gap.topic_key,
            label=gap.label,
            category=gap.category,
            keyword=gap.keyword,
            occurrences=gap.occurrences,
            avg_best_score=gap.avg_best_score,
            min_best_score=gap.min_best_score,
            is_candidate=gap.is_candidate,
            status=gap.status.value,
            status_note=gap.status_note,
            status_changed_at=gap.status_changed_at,
            status_changed_by_name=names.get(gap.status_changed_by) if gap.status_changed_by else None,
            first_seen_at=gap.first_seen_at,
            last_seen_at=gap.last_seen_at,
            analyzed_at=gap.analyzed_at,
            sample_tickets=[KnowledgeGapSampleTicket(**item) for item in gap.sample_tickets],
        )


class KnowledgeGapPageResponse(BaseModel):
    items: list[KnowledgeGapResponse]
    page: int
    size: int
    total: int
    total_pages: int
    analyzed_at: datetime | None = Field(None, description="Fecha del último análisis; null si nunca se ejecutó")
    window_days: int = Field(..., description="Días de alertas que se analizan", examples=[30])
    min_occurrences: int = Field(..., description="Repeticiones mínimas para ser candidato", examples=[3])
    similarity_threshold: float = Field(..., description="Umbral RAG vigente (se ajusta en D-04, US07)", examples=[0.68])

    @classmethod
    def from_listing(cls, listing) -> "KnowledgeGapPageResponse":
        page = listing.page
        return cls(
            items=[KnowledgeGapResponse.from_domain(g, listing.names) for g in page.items],
            page=page.page,
            size=page.size,
            total=page.total,
            total_pages=page.total_pages,
            analyzed_at=listing.analyzed_at,
            window_days=listing.window_days,
            min_occurrences=listing.min_occurrences,
            similarity_threshold=listing.similarity_threshold,
        )


class KnowledgeGapAnalysisResponse(BaseModel):
    analyzed_at: datetime
    window_days: int
    min_occurrences: int
    similarity_threshold: float
    total_alerts: int = Field(..., description="Tickets con alerta de baja confianza en la ventana")
    topics: int = Field(..., description="Temas distintos encontrados")
    candidates: int = Field(..., description="Temas candidatos a nueva documentación")
    new_candidates: int = Field(..., description="Candidatos que aparecieron en este análisis")

    @classmethod
    def from_analysis(cls, analysis) -> "KnowledgeGapAnalysisResponse":
        return cls(
            analyzed_at=analysis.analyzed_at,
            window_days=analysis.window_days,
            min_occurrences=analysis.min_occurrences,
            similarity_threshold=analysis.similarity_threshold,
            total_alerts=analysis.total_alerts,
            topics=analysis.topics,
            candidates=analysis.candidates,
            new_candidates=analysis.new_candidates,
        )


class UpdateKnowledgeGapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"status": "DOCUMENTED", "note": "Se cargó el manual VPN v3"}]})

    status: KnowledgeGapStatus = Field(..., description="OPEN, DOCUMENTED o DISMISSED")
    note: str | None = Field(None, max_length=500, description="Comentario opcional del líder")


# ----------------------------------------------------------------------------- métricas (TS05, US20, T103)
class MetricsPeriodResponse(BaseModel):
    start_date: date
    end_date: date
    days: int


class MetricsKpisResponse(BaseModel):
    total_tickets: int = Field(..., description="Tickets registrados en el periodo")
    resolved_tickets: int = Field(..., description="Tickets resueltos en el periodo")
    open_tickets: int = Field(..., description="Tickets del periodo que siguen activos")
    mttr_hours: float | None = Field(None, description="Tiempo medio de resolución en horas")
    fcr_rate: float | None = Field(None, description="% resueltos por soporte sin escalar ni reabrir")
    deflection_rate: float | None = Field(None, description="% resueltos por autoservicio")
    escalation_rate: float | None = Field(None, description="% del volumen escalado a L2")
    reopen_rate: float | None = Field(None, description="% del volumen reabierto")
    sla_compliance_rate: float | None = Field(None, description="% resueltos dentro del SLA (US08)")
    csat_average: float | None = Field(None, description="Promedio de estrellas (1-5) de las calificaciones")
    csat_responses: int = Field(..., description="Calificaciones registradas en el periodo")
    satisfaction_rate: float | None = Field(None, description="% de calificaciones con 4 o 5 estrellas")


class RoiAssumptionsResponse(BaseModel):
    cost_per_l1_ticket: float
    cost_per_self_service_ticket: float
    minutes_per_ticket: int


class RoiResponse(BaseModel):
    deflected_tickets: int
    hours_saved: float
    estimated_savings: float
    currency: str = Field(..., examples=["USD"])
    assumptions: RoiAssumptionsResponse


class BreakdownItem(BaseModel):
    key: str
    count: int


class MetricsBreakdownResponse(BaseModel):
    by_status: list[BreakdownItem]
    by_priority: list[BreakdownItem]
    by_category: list[BreakdownItem]
    by_department: list[BreakdownItem]


class TrendPoint(BaseModel):
    date: date
    created: int
    resolved: int


class MetricsResponse(BaseModel):
    """Indicadores consolidados del periodo para el Dashboard ejecutivo D-01 (TS05, US20)."""

    period: MetricsPeriodResponse
    department: str | None = None
    has_data: bool = Field(..., description="false si el periodo no tiene tickets (US20 escenario 3)")
    message: str | None = Field(None, description="Mensaje para mostrar cuando has_data es false")
    kpis: MetricsKpisResponse
    roi: RoiResponse
    breakdown: MetricsBreakdownResponse
    trend: list[TrendPoint]
    available_departments: list[str]
    generated_at: datetime

    @classmethod
    def from_view(cls, view) -> "MetricsResponse":
        m = view.metrics

        def items(counter: dict[str, int]) -> list[BreakdownItem]:
            return [BreakdownItem(key=k, count=v) for k, v in counter.items()]

        return cls(
            period=MetricsPeriodResponse(start_date=m.period.start, end_date=m.period.end, days=m.period.days),
            department=m.department,
            has_data=m.has_data,
            message=m.message,
            kpis=MetricsKpisResponse(
                total_tickets=m.total_tickets,
                resolved_tickets=m.resolved_tickets,
                open_tickets=m.open_tickets,
                mttr_hours=m.mttr_hours,
                fcr_rate=m.fcr_rate,
                deflection_rate=m.deflection_rate,
                escalation_rate=m.escalation_rate,
                reopen_rate=m.reopen_rate,
                sla_compliance_rate=m.sla_compliance_rate,
                csat_average=m.csat_average,
                csat_responses=m.csat_responses,
                satisfaction_rate=m.satisfaction_rate,
            ),
            roi=RoiResponse(
                deflected_tickets=m.roi.deflected_tickets,
                hours_saved=m.roi.hours_saved,
                estimated_savings=m.roi.estimated_savings,
                currency=m.roi.assumptions.currency,
                assumptions=RoiAssumptionsResponse(
                    cost_per_l1_ticket=m.roi.assumptions.cost_per_l1_ticket,
                    cost_per_self_service_ticket=m.roi.assumptions.cost_per_self_service_ticket,
                    minutes_per_ticket=m.roi.assumptions.minutes_per_ticket,
                ),
            ),
            breakdown=MetricsBreakdownResponse(
                by_status=items(m.by_status),
                by_priority=items(m.by_priority),
                by_category=items(m.by_category),
                by_department=items(m.by_department),
            ),
            trend=[TrendPoint(**point) for point in m.trend],
            available_departments=view.available_departments,
            generated_at=view.generated_at,
        )
