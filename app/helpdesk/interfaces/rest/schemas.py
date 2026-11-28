"""DTOs de respuesta del contexto Helpdesk."""
import base64
import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.helpdesk.application.notifications.notification_service import NotificationListing
from app.helpdesk.application.ports import SelfServiceRecommendation
from app.helpdesk.application.ticket_queries import EvidenceFile, MessageView, TicketSummary
from app.helpdesk.application.ticket_query_service import (
    MessageListing,
    TicketDetail,
    TicketListing,
    TicketStatusHistoryEntryView,
    TicketStatusHistoryView,
)
from app.helpdesk.domain.enums import TicketCategory, TicketPriority, TicketStatus
from app.helpdesk.domain.notification import Notification, NotificationType
from app.helpdesk.domain.sla import SlaEvaluation
from app.helpdesk.domain.ticket import MAX_MESSAGE_LENGTH, MAX_REASON_LENGTH, MAX_SOLUTION_LENGTH, Ticket, TicketRating
from app.helpdesk.domain.value_objects import MAX_RATING_COMMENT_LENGTH, MAX_STARS, MIN_STARS
from app.shared.domain.specialist_group import SpecialistGroup


class SlaResponse(BaseModel):
    """Estado del SLA de resolución del ticket (US08, T66)."""

    hours: int = Field(..., description="Horas de SLA de su prioridad", examples=[8])
    due_at: datetime = Field(..., description="Vencimiento: registro + horas SLA (UTC)")
    status: str = Field(..., description="ON_TRACK, AT_RISK, BREACHED, MET o MISSED", examples=["AT_RISK"])
    remaining_minutes: int | None = Field(
        None, description="Minutos restantes (negativo si venció); null si está resuelto o cerrado", examples=[95]
    )

    @classmethod
    def from_evaluation(cls, sla: SlaEvaluation | None) -> "SlaResponse | None":
        if sla is None:
            return None
        return cls(hours=sla.hours, due_at=sla.due_at, status=sla.status.value, remaining_minutes=sla.remaining_minutes)


class EvidenceResponse(BaseModel):
    id: uuid.UUID
    file_name: str
    mime_type: str
    size_bytes: int


class TicketResponse(BaseModel):
    id: uuid.UUID
    code: str
    title: str
    description: str
    affected_module: str | None
    impact_level: str
    status: str
    priority: str
    category: str | None = None
    current_tier: str
    reporter_id: uuid.UUID
    assigned_analyst_id: uuid.UUID | None
    escalated_group: str | None = None
    escalated_at: datetime | None = None
    assigned_specialist_id: uuid.UUID | None = None
    specialist_claimed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    evidences: list[EvidenceResponse]

    @classmethod
    def from_domain(cls, ticket: Ticket) -> "TicketResponse":
        return cls(
            id=ticket.id,
            code=ticket.code,
            title=ticket.title,
            description=ticket.description,
            affected_module=ticket.affected_module,
            impact_level=ticket.impact_level.value,
            status=ticket.status.value,
            priority=ticket.priority.value,
            category=ticket.category.value if ticket.category else None,
            current_tier=ticket.current_tier.value,
            reporter_id=ticket.reporter_id,
            assigned_analyst_id=ticket.assigned_analyst_id,
            escalated_group=ticket.escalated_group.value if ticket.escalated_group else None,
            escalated_at=ticket.escalated_at,
            assigned_specialist_id=ticket.assigned_specialist_id,
            specialist_claimed_at=ticket.specialist_claimed_at,
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
            resolved_at=ticket.resolved_at,
            closed_at=ticket.closed_at,
            evidences=[
                EvidenceResponse(id=e.id, file_name=e.file_name, mime_type=e.mime_type, size_bytes=e.size_bytes)
                for e in ticket.evidences
            ],
        )


class ChangeTicketStatusRequest(BaseModel):
    status: TicketStatus = Field(..., description="Nuevo estado del ticket", examples=["ASSIGNED_L1"])
    reason: str | None = Field(
        None, max_length=MAX_REASON_LENGTH, description="Motivo del cambio (opcional)", examples=["Tomo el ticket"]
    )


class CorrectTicketClassificationRequest(BaseModel):
    category: str | None = Field(
        None,
        description="Categoría técnica del catálogo: Red/VPN, Correo, Accesos, Hardware, Software u Otro",
        examples=["Red/VPN"],
    )
    priority: TicketPriority | None = Field(
        None, description="Prioridad del ticket: LOW, MEDIUM, HIGH o CRITICAL", examples=["HIGH"]
    )
    reason: str | None = Field(
        None, max_length=MAX_REASON_LENGTH, description="Motivo de la corrección", examples=["Falla de red corporativa"]
    )


class AssignTicketRequest(BaseModel):
    analyst_id: uuid.UUID | None = Field(
        None,
        description="ID del analista disponible a quien asignar el ticket (si se omite, se asigna al analista autenticado)",
    )
    reason: str | None = Field(
        None,
        max_length=MAX_REASON_LENGTH,
        description="Motivo de la asignación",
        examples=["Asignado a analista disponible"],
    )


class EscalateTicketRequest(BaseModel):
    """Solicitud para escalar un ticket ASSIGNED_L1 a un grupo especialista L2 (US17)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "specialist_group": "REDES",
                    "reason": "El error 809 persiste tras reiniciar el perfil VPN; requiere revisión de firewall corporativo.",
                }
            ]
        },
    )

    specialist_group: SpecialistGroup = Field(
        ...,
        description="Grupo especialista L2 destino: REDES, APLICACIONES, INFRAESTRUCTURA o SEGURIDAD",
        examples=["REDES"],
    )
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=5, max_length=MAX_REASON_LENGTH),
    ] = Field(
        ...,
        description=f"Motivo del escalamiento (5 a {MAX_REASON_LENGTH} caracteres, sin contar espacios extremos)",
        examples=["El error 809 persiste tras reiniciar el perfil VPN; requiere revisión de firewall corporativo."],
    )


class ReturnToL1Request(BaseModel):
    """Solicitud para devolver un ticket ESCALATED_L2 al analista L1 original (US17)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "requested_info": "Solicitar al colaborador la captura del comando ipconfig /all y confirmar si usa red doméstica o móvil.",
                }
            ]
        },
    )

    requested_info: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=5, max_length=MAX_MESSAGE_LENGTH),
    ] = Field(
        ...,
        description=f"Información adicional requerida al analista L1 (5 a {MAX_MESSAGE_LENGTH} caracteres)",
        examples=[
            "Solicitar al colaborador la captura del comando ipconfig /all y confirmar si usa red doméstica o móvil."
        ],
    )


class ResolveEscalatedTicketRequest(BaseModel):
    """Solución que registra el especialista L2 al resolver un ticket escalado (US25, T82)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"solution": "Se habilitó el puerto 1723 en el firewall perimetral y se renovó el certificado VPN del usuario."}
            ]
        },
    )

    solution: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=MAX_SOLUTION_LENGTH)] = Field(
        ...,
        description=f"Solución aplicada (5 a {MAX_SOLUTION_LENGTH} caracteres). La ve el colaborador.",
    )


class TicketSummaryResponse(BaseModel):
    """Fila de las bandejas W-04 y W-06 (sin descripción ni capturas)."""

    id: uuid.UUID
    code: str = Field(..., examples=["TK-0042"])
    title: str
    status: str
    priority: str
    category: str | None = None
    impact_level: str
    current_tier: str
    affected_module: str | None
    reporter_id: uuid.UUID
    reporter_name: str | None
    assigned_analyst_id: uuid.UUID | None
    assigned_analyst_name: str | None
    escalated_group: str | None = Field(None, description="Grupo L2 al que se escaló (US17)")
    assigned_specialist_id: uuid.UUID | None = Field(None, description="Especialista L2 que tomó el ticket (US25)")
    assigned_specialist_name: str | None = None
    specialist_claimed_at: datetime | None = None
    evidence_count: int
    created_at: datetime
    updated_at: datetime
    sla: SlaResponse | None = Field(None, description="SLA de resolución; la bandeja se ordena por sla.due_at (D07)")
    certainty_percent: int | None = Field(
        None, description="Certeza del diagnóstico de la IA (best_score x 100); null si no hay diagnóstico (US28)",
        examples=[87],
    )
    ready_to_approve: bool = Field(
        False, description="true si la IA respondió con cita del manual y espera aprobación HITL (US28)"
    )

    @classmethod
    def from_summary(
        cls, t: TicketSummary, names: dict[uuid.UUID, str], sla: SlaEvaluation | None = None
    ) -> "TicketSummaryResponse":
        return cls(
            id=t.id,
            code=t.code,
            title=t.title,
            status=t.status.value,
            priority=t.priority.value,
            category=t.category,
            impact_level=t.impact_level,
            current_tier=t.current_tier,
            affected_module=t.affected_module,
            reporter_id=t.reporter_id,
            reporter_name=names.get(t.reporter_id),
            assigned_analyst_id=t.assigned_analyst_id,
            assigned_analyst_name=names.get(t.assigned_analyst_id) if t.assigned_analyst_id else None,
            escalated_group=t.escalated_group,
            assigned_specialist_id=t.assigned_specialist_id,
            assigned_specialist_name=names.get(t.assigned_specialist_id) if t.assigned_specialist_id else None,
            specialist_claimed_at=t.specialist_claimed_at,
            evidence_count=t.evidence_count,
            created_at=t.created_at,
            updated_at=t.updated_at,
            sla=SlaResponse.from_evaluation(sla),
            certainty_percent=round(t.certainty_score * 100) if t.certainty_score is not None else None,
            ready_to_approve=t.ready_to_approve,
        )


class TicketPageResponse(BaseModel):
    items: list[TicketSummaryResponse]
    page: int = Field(..., examples=[1])
    size: int = Field(..., examples=[20])
    total: int = Field(..., description="Total de tickets que cumplen los filtros", examples=[57])
    total_pages: int = Field(..., examples=[3])

    @classmethod
    def from_listing(cls, listing: TicketListing) -> "TicketPageResponse":
        page = listing.page
        return cls(
            items=[TicketSummaryResponse.from_summary(t, listing.names, listing.sla.get(t.id)) for t in page.items],
            page=page.page,
            size=page.size,
            total=page.total,
            total_pages=page.total_pages,
        )


class CommentResponse(BaseModel):
    id: uuid.UUID
    author_id: uuid.UUID
    author_name: str | None
    content: str
    is_ai_generated: bool
    is_internal_note: bool
    created_at: datetime


class SelfServiceSourceResponse(BaseModel):
    """Fuente citada en una recomendación de autoservicio, sin datos internos (US12)."""

    reference: str = Field(..., examples=["F1"])
    document_title: str = Field(..., examples=["Manual de Conectividad VPN"])
    citation: str = Field(..., examples=["guia-vpn.md, sección «Error 809», párr. 1"])


class SelfServiceRecommendationResponse(BaseModel):
    """Recomendación de autoservicio expuesta al colaborador cuando el ticket está en SELF_SERVICE_PROPOSED (US12)."""

    summary: str = Field(
        ..., examples=["El error 809 ocurre cuando el router doméstico bloquea el protocolo L2TP/IPsec."]
    )
    steps: list[str] = Field(
        ...,
        examples=[
            [
                "Abre Configuración de red y selecciona el perfil VPN corporativo.",
                "Cambia el tipo de protocolo a IKEv2 y guarda los cambios.",
            ]
        ],
    )
    match_percentage: int | None = Field(
        None, ge=0, le=100, description="Porcentaje redondeado de coincidencia (0–100)", examples=[89]
    )
    confidence_label: str = Field(..., examples=["Alta coincidencia"])
    sources: list[SelfServiceSourceResponse]

    @classmethod
    def from_recommendation(cls, rec: SelfServiceRecommendation) -> "SelfServiceRecommendationResponse":
        return cls(
            summary=rec.summary,
            steps=list(rec.steps),
            match_percentage=rec.match_percentage,
            confidence_label=rec.confidence_label,
            sources=[
                SelfServiceSourceResponse(
                    reference=s.reference,
                    document_title=s.document_title,
                    citation=s.citation,
                )
                for s in rec.sources
            ],
        )


class RejectSelfServiceRequest(BaseModel):
    """Motivo opcional del colaborador al rechazar una recomendación de autoservicio (US12)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [{"reason": "Seguí los pasos pero el error 809 continúa apareciendo."}],
        },
    )

    reason: Annotated[
        str | None,
        StringConstraints(strip_whitespace=True, max_length=MAX_REASON_LENGTH),
    ] = Field(
        None,
        description=f"Motivo opcional del rechazo (máximo {MAX_REASON_LENGTH} caracteres)",
    )


class TicketRatingResponse(BaseModel):
    """Calificación del colaborador (US18). El comentario solo lo ven el colaborador y el soporte del workspace."""

    id: uuid.UUID
    stars: int = Field(..., examples=[5])
    comment: str | None = Field(None, examples=["Muy rápida la atención"])
    outcome: str = Field(..., description="CLOSED (3-5 estrellas) o REOPENED (1-2 estrellas)", examples=["CLOSED"])
    created_at: datetime

    @classmethod
    def from_domain(cls, rating: TicketRating | None) -> "TicketRatingResponse | None":
        if rating is None:
            return None
        return cls(
            id=rating.id, stars=rating.stars, comment=rating.comment, outcome=rating.outcome.value,
            created_at=rating.created_at,
        )


class RateTicketRequest(BaseModel):
    """Confirmación y calificación de la solución por el colaborador (US18, T88)."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"stars": 5, "comment": "Funcionó, gracias"}]})

    stars: Annotated[int, Field(ge=MIN_STARS, le=MAX_STARS, strict=True)] = Field(
        ..., description="1 a 5 estrellas. 1 o 2 indican que el problema persiste y reabren el ticket."
    )
    comment: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=MAX_RATING_COMMENT_LENGTH)] = Field(
        None, description=f"Comentario opcional (máximo {MAX_RATING_COMMENT_LENGTH} caracteres)"
    )


class RateTicketResponse(BaseModel):
    ticket: TicketResponse
    rating: TicketRatingResponse


class TicketDetailResponse(TicketResponse):
    """Detalle del ticket (W-05 y W-07): datos completos, nombres y comentarios visibles para el usuario."""

    reporter_name: str | None
    assigned_analyst_name: str | None
    assigned_specialist_name: str | None = None
    sla: SlaResponse | None = None
    latest_rating: TicketRatingResponse | None = Field(
        None, description="Última calificación del colaborador (US18); null si aún no calificó"
    )
    comments: list[CommentResponse]
    self_service_recommendation: SelfServiceRecommendationResponse | None = Field(
        None,
        description=(
            "Recomendación de autoservicio disponible solo cuando el ticket está en SELF_SERVICE_PROPOSED "
            "con citas válidas; null en cualquier otro estado o ante baja confianza."
        ),
    )

    @classmethod
    def from_detail(cls, detail: TicketDetail) -> "TicketDetailResponse":
        ticket, names = detail.ticket, detail.names
        base = TicketResponse.from_domain(ticket).model_dump()
        comments = [
            CommentResponse(
                id=c.id,
                author_id=c.author_id,
                author_name=names.get(c.author_id),
                content=c.content,
                is_ai_generated=c.is_ai_generated,
                is_internal_note=c.is_internal_note,
                created_at=c.created_at,
            )
            for c in ticket.comments
            if detail.include_internal_notes or not c.is_internal_note
        ]
        recommendation = (
            SelfServiceRecommendationResponse.from_recommendation(detail.self_service_recommendation)
            if detail.self_service_recommendation is not None
            else None
        )
        return cls(
            **base,
            reporter_name=names.get(ticket.reporter_id),
            assigned_analyst_name=names.get(ticket.assigned_analyst_id) if ticket.assigned_analyst_id else None,
            assigned_specialist_name=(
                names.get(ticket.assigned_specialist_id) if ticket.assigned_specialist_id else None
            ),
            sla=SlaResponse.from_evaluation(detail.sla),
            latest_rating=TicketRatingResponse.from_domain(ticket.latest_rating),
            comments=comments,
            self_service_recommendation=recommendation,
        )


class EvidenceContentResponse(BaseModel):
    """Captura lista para mostrarse en un widget Image de Appsmith (src = data_url)."""

    id: uuid.UUID
    file_name: str
    mime_type: str
    size_bytes: int
    data_url: str = Field(..., description="data:<mime>;base64,<contenido>")

    @classmethod
    def from_file(cls, evidence: EvidenceFile) -> "EvidenceContentResponse":
        encoded = base64.b64encode(evidence.content).decode("ascii")
        return cls(
            id=evidence.id,
            file_name=evidence.file_name,
            mime_type=evidence.mime_type,
            size_bytes=len(evidence.content),
            data_url=f"data:{evidence.mime_type};base64,{encoded}",
        )


class TicketStatusHistoryEntryResponse(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    previous_status: str
    new_status: str
    changed_by: uuid.UUID | None
    changed_by_name: str
    reason: str | None
    changed_at: datetime

    @classmethod
    def from_view(cls, item: TicketStatusHistoryEntryView) -> "TicketStatusHistoryEntryResponse":
        return cls(
            id=item.id,
            ticket_id=item.ticket_id,
            previous_status=item.previous_status,
            new_status=item.new_status,
            changed_by=item.changed_by,
            changed_by_name=item.changed_by_name,
            reason=item.reason,
            changed_at=item.changed_at,
        )


class TicketStatusHistoryResponse(BaseModel):
    ticket_id: uuid.UUID
    items: list[TicketStatusHistoryEntryResponse]

    @classmethod
    def from_view(cls, view: TicketStatusHistoryView) -> "TicketStatusHistoryResponse":
        return cls(
            ticket_id=view.ticket_id,
            items=[TicketStatusHistoryEntryResponse.from_view(i) for i in view.items],
        )


class PostMessageRequest(BaseModel):
    """Mensaje nuevo en la conversación del ticket (US26)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"content": "Adjunto: el error aparece solo cuando estoy en la VPN.", "is_internal_note": False},
                {"content": "Revisar el perfil del usuario antes de escalar.", "is_internal_note": True},
            ]
        },
    )

    content: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_LENGTH),
    ] = Field(..., description=f"Texto del mensaje, de 1 a {MAX_MESSAGE_LENGTH} caracteres (sin contar los espacios de los extremos)")
    is_internal_note: bool = Field(
        False, description="true marca una nota interna visible solo para soporte; el colaborador recibe 403"
    )


class MessageResponse(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    author_id: uuid.UUID
    author_name: str | None
    from_reporter: bool = Field(..., description="true si lo escribió quien reportó el ticket (para alinear burbujas)")
    content: str
    is_internal_note: bool
    is_ai_generated: bool
    created_at: datetime

    @classmethod
    def from_view(cls, m: MessageView, *, reporter_id: uuid.UUID, names: dict[uuid.UUID, str]) -> "MessageResponse":
        return cls(
            id=m.id,
            ticket_id=m.ticket_id,
            author_id=m.author_id,
            author_name=names.get(m.author_id),
            from_reporter=m.author_id == reporter_id,
            content=m.content,
            is_internal_note=m.is_internal_note,
            is_ai_generated=m.is_ai_generated,
            created_at=m.created_at,
        )


class MessagePageResponse(BaseModel):
    items: list[MessageResponse]
    page: int = Field(..., examples=[1])
    size: int = Field(..., examples=[50])
    total: int = Field(..., description="Mensajes visibles para el usuario (sin notas internas si no es soporte)", examples=[2])
    total_pages: int = Field(..., examples=[1])

    @classmethod
    def from_listing(cls, listing: MessageListing) -> "MessagePageResponse":
        page = listing.page
        return cls(
            items=[MessageResponse.from_view(m, reporter_id=listing.reporter_id, names=listing.names) for m in page.items],
            page=page.page,
            size=page.size,
            total=page.total,
            total_pages=page.total_pages,
        )


class NotificationResponse(BaseModel):
    id: uuid.UUID
    type: NotificationType
    ticket_id: uuid.UUID
    ticket_code: str = Field(..., examples=["TK-0042"])
    title: str = Field(..., examples=["TK-0042: tu ticket está Resuelto"])
    body: str = Field(
        ...,
        examples=["Tu ticket TK-0042 cambió de «En atención» a «Resuelto». Revisa la solución y confírmala."],
    )
    data: dict[str, Any]
    read: bool = Field(..., description="true si ya fue marcada como leída")
    read_at: datetime | None
    created_at: datetime

    @classmethod
    def from_domain(cls, notification: Notification) -> "NotificationResponse":
        return cls(
            id=notification.id,
            type=notification.type,
            ticket_id=notification.ticket_id,
            ticket_code=notification.ticket_code,
            title=notification.title,
            body=notification.body,
            data=dict(notification.data),
            read=notification.is_read,
            read_at=notification.read_at,
            created_at=notification.created_at,
        )


class NotificationPageResponse(BaseModel):
    items: list[NotificationResponse]
    page: int = Field(..., examples=[1])
    size: int = Field(..., examples=[20])
    total: int = Field(..., examples=[3])
    total_pages: int = Field(..., examples=[1])
    unread_count: int = Field(
        ..., description="Total global de notificaciones no leídas del usuario sin importar el filtro o página", examples=[2]
    )

    @classmethod
    def from_listing(cls, listing: NotificationListing) -> "NotificationPageResponse":
        page = listing.page
        return cls(
            items=[NotificationResponse.from_domain(n) for n in page.items],
            page=page.page,
            size=page.size,
            total=page.total,
            total_pages=page.total_pages,
            unread_count=listing.unread_count,
        )


class NextTicketResponse(BaseModel):
    """Siguiente ticket de la bandeja para "Aprobar y pasar al siguiente" (US28, T111)."""

    next: TicketSummaryResponse | None = Field(None, description="null cuando ya no quedan tickets con esos filtros")
    remaining: int = Field(..., description="Tickets que quedan en la bandeja con esos filtros (sin el actual)")

    @classmethod
    def from_next(cls, result) -> "NextTicketResponse":
        page = result.listing.page
        item = page.items[0] if page.items else None
        return cls(
            next=TicketSummaryResponse.from_summary(item, result.listing.names, result.listing.sla.get(item.id))
            if item
            else None,
            remaining=result.remaining,
        )
