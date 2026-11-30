"""Agregado Ticket y su entidad interna TicketComment."""
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.helpdesk.domain.enums import ImpactLevel, SupportTier, TicketCategory, TicketPriority, TicketStatus
from app.helpdesk.domain import state_machine
from app.helpdesk.domain.events import (
    EscalatedTicketResolved,
    TicketAutoClosed,
    TicketRated,
    MessagePosted,
    SelfServiceAccepted,
    SelfServiceRejected,
    TicketAssigned,
    TicketClaimedBySpecialist,
    TicketClaimReleased,
    TicketClassificationCorrected,
    TicketEscalated,
    TicketRegistered,
    TicketReleasedForInactivity,
    TicketReturnedToL1,
    TicketStatusChanged,
)
from app.helpdesk.domain.exceptions import (
    InvalidTicketDataError,
    InvalidTicketStateTransitionError,
    TicketClaimedByAnotherSpecialistError,
    TicketClosedError,
    TicketStatusChangeForbiddenError,
)
from app.helpdesk.domain.value_objects import SatisfactionRating, VisualEvidence
from app.shared.domain.aggregate_root import AggregateRoot
from app.shared.domain.specialist_group import SpecialistGroup

MAX_TITLE_LENGTH = 200
MAX_EVIDENCES = 5
MAX_REASON_LENGTH = 500
MAX_MESSAGE_LENGTH = 2000  # solo aplica a los mensajes de la conversación (US26), no a add_comment (HITL)
MAX_SOLUTION_LENGTH = 4000  # solución que registra el especialista L2 al resolver un escalado (US25, T82)

# Prioridad inicial según el impacto declarado; el triaje (US27) puede ajustarla después
PRIORITY_BY_IMPACT = {
    ImpactLevel.LOW: TicketPriority.LOW,
    ImpactLevel.MEDIUM: TicketPriority.MEDIUM,
    ImpactLevel.HIGH: TicketPriority.HIGH,
}


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class TicketComment:
    """Mensaje, respuesta validada o nota interna dentro del ticket."""

    author_id: uuid.UUID
    content: str
    is_ai_generated: bool = False
    is_internal_note: bool = False
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.content or not self.content.strip():
            raise InvalidTicketDataError("El comentario no puede estar vacío.")


@dataclass(frozen=True)
class TicketRating:
    """Calificación registrada en un ciclo de resolución del ticket (US18, T88). Puede haber una por ciclo."""

    rated_by: uuid.UUID
    stars: int
    comment: str | None
    outcome: TicketStatus  # CLOSED o REOPENED
    resolved_at: datetime | None
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: datetime = field(default_factory=_now)


@dataclass(frozen=True)
class TicketStatusChange:
    """Entrada del historial cronológico de cambios de estado de un ticket (US14, T45)."""

    previous_status: TicketStatus
    new_status: TicketStatus
    changed_by: uuid.UUID | None
    reason: str | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    changed_at: datetime = field(default_factory=_now)


class Ticket(AggregateRoot):
    """Agregado raíz del ciclo de vida del incidente."""

    def __init__(
        self,
        *,
        id: uuid.UUID,
        workspace_id: uuid.UUID,
        reporter_id: uuid.UUID,
        title: str,
        description: str,
        affected_module: str | None,
        impact_level: ImpactLevel,
        status: TicketStatus,
        priority: TicketPriority,
        current_tier: SupportTier,
        category: TicketCategory | None = None,
        number: int | None = None,
        assigned_analyst_id: uuid.UUID | None = None,
        escalated_group: SpecialistGroup | None = None,
        escalated_at: datetime | None = None,
        assigned_specialist_id: uuid.UUID | None = None,
        specialist_claimed_at: datetime | None = None,
        evidences: list[VisualEvidence] | None = None,
        comments: list[TicketComment] | None = None,
        status_history: list[TicketStatusChange] | None = None,
        ratings: list[TicketRating] | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        resolved_at: datetime | None = None,
        closed_at: datetime | None = None,
    ) -> None:
        super().__init__()
        self.id = id
        self.workspace_id = workspace_id
        self.reporter_id = reporter_id
        self.title = title
        self.description = description
        self.affected_module = affected_module
        self.impact_level = impact_level
        self.status = status
        self.priority = priority
        self.current_tier = current_tier
        self.category = category
        self.number = number
        self.assigned_analyst_id = assigned_analyst_id
        self.escalated_group = escalated_group
        self.escalated_at = escalated_at
        self.assigned_specialist_id = assigned_specialist_id
        self.specialist_claimed_at = specialist_claimed_at
        self.evidences = list(evidences or [])
        self.comments = list(comments or [])
        self.status_history = list(status_history or [])
        self.ratings = list(ratings or [])
        self.created_at = created_at or _now()
        self.updated_at = updated_at or self.created_at
        self.resolved_at = resolved_at
        self.closed_at = closed_at

    # ------------------------------------------------------------------ fábrica
    @classmethod
    def register(
        cls,
        *,
        workspace_id: uuid.UUID,
        reporter_id: uuid.UUID,
        title: str,
        description: str,
        impact_level: ImpactLevel,
        affected_module: str | None = None,
        evidences: list[VisualEvidence] | None = None,
    ) -> "Ticket":
        """Registra un nuevo incidente (US10) y emite TicketRegistered."""
        title = (title or "").strip()
        description = (description or "").strip()
        if not title:
            raise InvalidTicketDataError("El título del incidente es obligatorio.")
        if len(title) > MAX_TITLE_LENGTH:
            raise InvalidTicketDataError(f"El título no puede superar los {MAX_TITLE_LENGTH} caracteres.")
        if not description:
            raise InvalidTicketDataError("La descripción del incidente es obligatoria.")
        evidences = list(evidences or [])
        if len(evidences) > MAX_EVIDENCES:
            raise InvalidTicketDataError(f"Se permiten como máximo {MAX_EVIDENCES} capturas por ticket.")

        ticket = cls(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            reporter_id=reporter_id,
            title=title,
            description=description,
            affected_module=(affected_module or "").strip() or None,
            impact_level=impact_level,
            status=TicketStatus.OPEN,
            priority=PRIORITY_BY_IMPACT[impact_level],
            current_tier=SupportTier.SELF_SERVICE,
            evidences=evidences,
        )
        ticket.record_event(
            TicketRegistered(
                ticket_id=ticket.id,
                workspace_id=workspace_id,
                reporter_id=reporter_id,
                has_evidence=bool(evidences),
            )
        )
        return ticket

    # ------------------------------------------------------------------ comportamiento
    @property
    def code(self) -> str | None:
        """Código público del ticket, por ejemplo TK-0001. Se asigna al guardarlo."""
        return f"TK-{self.number:04d}" if self.number is not None else None

    @property
    def has_evidence(self) -> bool:
        return bool(self.evidences)

    def add_comment(
        self,
        *,
        author_id: uuid.UUID,
        content: str,
        is_internal_note: bool = False,
        is_ai_generated: bool = False,
    ) -> TicketComment:
        comment = TicketComment(
            author_id=author_id,
            content=content.strip(),
            is_internal_note=is_internal_note,
            is_ai_generated=is_ai_generated,
        )
        self.comments.append(comment)
        self.updated_at = _now()
        return comment

    def post_message(
        self,
        *,
        author_id: uuid.UUID,
        content: str,
        is_internal_note: bool = False,
        author_is_reporter: bool = False,
    ) -> TicketComment:
        """Registra un mensaje o nota interna de la conversación del ticket (US26) y emite MessagePosted.

        No se admite en un ticket RESOLVED ni CLOSED (enmienda D30): en ambos casos se lanza TicketClosedError
        (HTTP 409). Para volver a escribir en un ticket resuelto, el colaborador debe reabrirlo (REOPENED).
        El límite de MAX_MESSAGE_LENGTH aplica solo aquí: la respuesta validada del HITL se guarda con
        add_comment y puede ser más larga. El permiso para marcar una nota interna es una regla de
        autorización y lo valida la capa de aplicación.
        """
        code = f" {self.code}" if self.code else ""
        if self.status is TicketStatus.CLOSED:
            raise TicketClosedError(f"El ticket{code} está cerrado y ya no admite mensajes.")
        if self.status is TicketStatus.RESOLVED:
            raise TicketClosedError(
                f"El ticket{code} está resuelto y no admite mensajes; reábrelo si necesitas continuar la conversación."
            )
        text = (content or "").strip()
        if not text:
            raise InvalidTicketDataError("El mensaje no puede estar vacío.")
        if len(text) > MAX_MESSAGE_LENGTH:
            raise InvalidTicketDataError(f"El mensaje no puede superar los {MAX_MESSAGE_LENGTH} caracteres.")

        comment = self.add_comment(
            author_id=author_id, content=text, is_internal_note=is_internal_note, is_ai_generated=False
        )
        # El evento no lleva el texto: lo consumen la auditoría y las notificaciones (D22)
        self.record_event(
            MessagePosted(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                message_id=comment.id,
                ticket_code=self.code or "",
                author_id=author_id,
                reporter_id=self.reporter_id,
                assigned_analyst_id=self.assigned_analyst_id,
                author_is_reporter=author_is_reporter,
                is_internal_note=is_internal_note,
                ticket_status=self.status.value,
                content_length=len(text),
                assigned_specialist_id=self.assigned_specialist_id,
            )
        )
        return comment

    def change_status(
        self,
        target: TicketStatus,
        *,
        changed_by: uuid.UUID | None = None,
        reason: str | None = None,
        assignee_id: uuid.UUID | None = None,
    ) -> None:
        """Cambia el estado respetando la máquina de estados (TS04) y emite TicketStatusChanged.

        changed_by es None cuando el cambio lo hace el sistema (por ejemplo, el triaje automático).
        assignee_id solo se usa al pasar a ASSIGNED_L1; si no se indica, se conserva el analista ya asignado.
        """
        state_machine.ensure_transition(self.status, target)
        reason = (reason or "").strip() or None
        if reason and len(reason) > MAX_REASON_LENGTH:
            raise InvalidTicketDataError(f"El motivo no puede superar los {MAX_REASON_LENGTH} caracteres.")

        previous_assignee = self.assigned_analyst_id
        if target is TicketStatus.ASSIGNED_L1:
            if assignee_id is not None:
                self.assigned_analyst_id = assignee_id
            elif self.assigned_analyst_id is None:
                raise InvalidTicketDataError("Para pasar el ticket a ASSIGNED_L1 se necesita un analista asignado.")
        elif target is TicketStatus.PENDING_ASSIGNMENT:
            self.assigned_analyst_id = None  # vuelve a la cola sin responsable

        now = _now()
        if target is TicketStatus.RESOLVED:
            self.resolved_at = now
        elif target is TicketStatus.CLOSED:
            self.closed_at = now
        elif target is TicketStatus.REOPENED:
            self.resolved_at = None

        previous = self.status
        resolves_escalated = previous is TicketStatus.ESCALATED_L2 and target is TicketStatus.RESOLVED
        if resolves_escalated and changed_by is not None and self.assigned_specialist_id is None:
            # Queda registrado qué especialista resolvió, aunque no hubiera tomado el ticket antes (US25, D20)
            self.assigned_specialist_id = changed_by
            self.specialist_claimed_at = now
        self.status = target
        self.current_tier = state_machine.TIER_BY_STATUS.get(target, self.current_tier)
        self.updated_at = now
        self.status_history.append(
            TicketStatusChange(
                previous_status=previous,
                new_status=target,
                changed_by=changed_by,
                reason=reason,
                changed_at=now,
            )
        )
        self.record_event(
            TicketStatusChanged(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                reporter_id=self.reporter_id,
                previous_status=previous.value,
                new_status=target.value,
                changed_by=changed_by,
                reason=reason,
                previous_assignee_id=previous_assignee if target is TicketStatus.PENDING_ASSIGNMENT else None,
            )
        )
        if resolves_escalated and changed_by is not None:
            # Lo consume la notificación al colaborador (US19) en lugar de TicketStatusChanged (US25, D08)
            self.record_event(
                EscalatedTicketResolved(
                    ticket_id=self.id,
                    workspace_id=self.workspace_id,
                    reporter_id=self.reporter_id,
                    resolved_by=changed_by,
                    escalated_group=self.escalated_group.value if self.escalated_group else None,
                )
            )

    @property
    def needs_assignment(self) -> bool:
        """Ticket sin responsable que la asignación automática puede tomar (PENDING_ASSIGNMENT o REOPENED sin analista)."""
        return self.status is TicketStatus.PENDING_ASSIGNMENT or (
            self.status is TicketStatus.REOPENED and self.assigned_analyst_id is None
        )

    @property
    def latest_rating(self) -> TicketRating | None:
        return max(self.ratings, key=lambda r: r.created_at) if self.ratings else None

    def rate(self, *, reporter_id: uuid.UUID, rating: SatisfactionRating) -> TicketRating:
        """El colaborador confirma la solución y califica la atención de 1 a 5 estrellas (US18, T88).

        3 a 5 estrellas: el ticket se cierra (CLOSED). 1 o 2 estrellas: el problema persiste y se reabre
        (REOPENED) con prioridad al menos HIGH (escenario 2). Emite TicketStatusChanged y TicketRated.
        """
        if reporter_id != self.reporter_id:
            raise TicketStatusChangeForbiddenError("Solo el colaborador que reportó el incidente puede calificar la atención.")
        if self.status is not TicketStatus.RESOLVED:
            raise InvalidTicketStateTransitionError(
                f"Solo se puede calificar un ticket RESOLVED (estado actual: {self.status.value})."
            )
        resolved_at = self.resolved_at
        if rating.problem_persists:
            outcome = TicketStatus.REOPENED
            if self.priority in (TicketPriority.LOW, TicketPriority.MEDIUM):
                self.priority = TicketPriority.HIGH
            reason = f"Reabierto por el colaborador: calificó con {rating.stars} estrella(s), el problema persiste"
        else:
            outcome = TicketStatus.CLOSED
            reason = f"Solución confirmada por el colaborador con {rating.stars} estrella(s)"
        self.change_status(outcome, changed_by=reporter_id, reason=reason)
        entry = TicketRating(
            rated_by=reporter_id, stars=rating.stars, comment=rating.comment, outcome=outcome, resolved_at=resolved_at
        )
        self.ratings.append(entry)
        self.record_event(
            TicketRated(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                reporter_id=reporter_id,
                rating_id=entry.id,
                stars=rating.stars,
                outcome=outcome.value,
                has_comment=rating.comment is not None,
                assigned_analyst_id=self.assigned_analyst_id,
            )
        )
        return entry

    def auto_close(self, *, hours_without_confirmation: int, threshold_hours: int) -> None:
        """Cierre del sistema de un ticket RESOLVED sin confirmación (US18 escenario 3, T88)."""
        if self.status is not TicketStatus.RESOLVED:
            raise InvalidTicketStateTransitionError(
                f"Solo se cierran automáticamente tickets RESOLVED (estado actual: {self.status.value})."
            )
        self.change_status(
            TicketStatus.CLOSED,
            changed_by=None,
            reason=f"Cerrado automáticamente: sin confirmación del colaborador en {threshold_hours} h",
        )
        self.record_event(
            TicketAutoClosed(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                reporter_id=self.reporter_id,
                hours_without_confirmation=hours_without_confirmation,
                threshold_hours=threshold_hours,
            )
        )

    def assign_automatically(self, *, analyst_id: uuid.UUID, active_tickets: int) -> None:
        """Asignación automática por carga de trabajo (US16 escenario 1, T72): PENDING_ASSIGNMENT -> ASSIGNED_L1.

        También toma un ticket REOPENED sin analista (p. ej. resuelto por autoservicio y reabierto, T88).
        La hace el sistema (changed_by=None). Emite TicketStatusChanged y TicketAssigned.
        """
        if not self.needs_assignment:
            raise InvalidTicketStateTransitionError(
                f"Solo se asignan automáticamente tickets sin responsable en PENDING_ASSIGNMENT o REOPENED "
                f"(estado actual: {self.status.value})."
            )
        previous_status = self.status
        self.change_status(
            TicketStatus.ASSIGNED_L1,
            changed_by=None,
            reason=f"Asignación automática por carga de trabajo ({active_tickets} ticket(s) activo(s) del analista)",
            assignee_id=analyst_id,
        )
        self.record_event(
            TicketAssigned(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                analyst_id=analyst_id,
                assigned_by=None,
                previous_status=previous_status.value,
                new_status=TicketStatus.ASSIGNED_L1.value,
                active_tickets=active_tickets,
            )
        )

    def release_for_inactivity(self, *, inactive_minutes: int, threshold_minutes: int) -> None:
        """El sistema libera un ticket ASSIGNED_L1 sin actividad del analista (US16 escenario 2, T73).

        Vuelve a PENDING_ASSIGNMENT (TicketStatusChanged con previous_assignee_id) para que la asignación automática
        lo entregue a otro analista, y emite TicketReleasedForInactivity.
        """
        if self.status is not TicketStatus.ASSIGNED_L1 or self.assigned_analyst_id is None:
            raise InvalidTicketStateTransitionError(
                f"Solo se liberan por inactividad tickets ASSIGNED_L1 con analista (estado actual: {self.status.value})."
            )
        analyst_id = self.assigned_analyst_id
        self.change_status(
            TicketStatus.PENDING_ASSIGNMENT,
            changed_by=None,
            reason=f"Liberado por inactividad del analista ({inactive_minutes} min sin actividad)",
        )
        self.record_event(
            TicketReleasedForInactivity(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                previous_analyst_id=analyst_id,
                inactive_minutes=inactive_minutes,
                threshold_minutes=threshold_minutes,
            )
        )

    # ------------------------------------------------------------------ atención L2 (US25, T82)
    def ensure_claimable_by(self, specialist_id: uuid.UUID) -> None:
        """Guarda 3 de D20: nadie más tiene el ticket tomado. Lanza 409 si lo tiene otro especialista."""
        if self.assigned_specialist_id is not None and self.assigned_specialist_id != specialist_id:
            code = f" {self.code}" if self.code else ""
            raise TicketClaimedByAnotherSpecialistError(
                f"El ticket{code} ya lo tomó otro especialista; ábrelo en modo lectura o pide que lo libere."
            )

    def _ensure_escalated(self, action: str) -> None:
        if self.status is not TicketStatus.ESCALATED_L2:
            raise InvalidTicketStateTransitionError(
                f"Solo se puede {action} un ticket en estado ESCALATED_L2 (estado actual: {self.status.value})."
            )

    def claim_escalated(self, *, specialist_id: uuid.UUID) -> bool:
        """El especialista toma el ticket escalado. Idempotente: si ya es suyo no cambia nada y devuelve False."""
        self._ensure_escalated("tomar")
        self.ensure_claimable_by(specialist_id)
        if self.assigned_specialist_id == specialist_id:
            return False
        now = _now()
        self.assigned_specialist_id = specialist_id
        self.specialist_claimed_at = now
        self.updated_at = now
        self.record_event(
            TicketClaimedBySpecialist(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                specialist_id=specialist_id,
                escalated_group=self.escalated_group.value if self.escalated_group else None,
            )
        )
        return True

    def release_claim(self, *, specialist_id: uuid.UUID) -> bool:
        """El especialista libera el ticket escalado. Idempotente: sin reclamo no cambia nada y devuelve False."""
        self._ensure_escalated("liberar")
        self.ensure_claimable_by(specialist_id)
        if self.assigned_specialist_id is None:
            return False
        self.assigned_specialist_id = None
        self.specialist_claimed_at = None
        self.updated_at = _now()
        self.record_event(
            TicketClaimReleased(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                specialist_id=specialist_id,
                escalated_group=self.escalated_group.value if self.escalated_group else None,
            )
        )
        return True

    def resolve_escalated(self, *, specialist_id: uuid.UUID, solution: str) -> TicketComment:
        """Registra la solución del especialista como respuesta visible y pasa el ticket a RESOLVED (US25 escenario 2).

        Emite TicketStatusChanged y EscalatedTicketResolved (este último notifica al colaborador).
        """
        self._ensure_escalated("resolver como especialista")
        self.ensure_claimable_by(specialist_id)
        text = (solution or "").strip()
        if not text:
            raise InvalidTicketDataError("Describe la solución aplicada para resolver el ticket.")
        if len(text) > MAX_SOLUTION_LENGTH:
            raise InvalidTicketDataError(f"La solución no puede superar los {MAX_SOLUTION_LENGTH} caracteres.")
        comment = self.add_comment(author_id=specialist_id, content=text, is_internal_note=False)
        self.change_status(
            TicketStatus.RESOLVED, changed_by=specialist_id, reason="Resuelto por el especialista de Nivel 2"
        )
        return comment

    def apply_triage_classification(
        self,
        *,
        suggested_category: TicketCategory | None = None,
        suggested_priority: TicketPriority | None = None,
    ) -> None:
        """Aplica la categoría y prioridad sugeridas por el triaje automático (US27, T41)."""
        if suggested_category is not None:
            self.category = suggested_category
        if suggested_priority is not None:
            self.priority = suggested_priority
        self.updated_at = _now()

    def correct_classification(
        self,
        *,
        corrected_by: uuid.UUID,
        category: TicketCategory | None = None,
        priority: TicketPriority | None = None,
        reason: str | None = None,
    ) -> None:
        """Establece o corrige la clasificación del ticket por un analista y emite TicketClassificationCorrected (T42)."""
        if category is None and priority is None:
            raise InvalidTicketDataError("Indica la categoría o la prioridad a corregir.")
        clean_reason = (reason or "").strip() or None
        if clean_reason and len(clean_reason) > MAX_REASON_LENGTH:
            raise InvalidTicketDataError(f"El motivo no puede superar los {MAX_REASON_LENGTH} caracteres.")

        prev_category = self.category.value if self.category else None
        prev_priority = self.priority.value

        if category is not None:
            self.category = category
        if priority is not None:
            self.priority = priority
        self.updated_at = _now()

        self.record_event(
            TicketClassificationCorrected(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                corrected_by=corrected_by,
                previous_category=prev_category,
                new_category=self.category.value if self.category else None,
                previous_priority=prev_priority,
                new_priority=self.priority.value,
                reason=clean_reason,
            )
        )

    def escalate(
        self,
        *,
        escalated_by: uuid.UUID,
        specialist_group: SpecialistGroup,
        reason: str,
        context_snapshot: str,
        has_triage_snapshot: bool,
    ) -> TicketComment:
        """Escala el ticket de ASSIGNED_L1 a ESCALATED_L2 con snapshot de contexto como nota interna (US17, D09/D20/D30).

        Conserva assigned_analyst_id (L1 de origen), limpia cualquier reclamo L2 previo y registra
        TicketStatusChanged + TicketEscalated. Usa add_comment (no post_message) para evitar el tope de
        2 000 caracteres y no emitir MessagePosted.
        """
        state_machine.ensure_transition(self.status, TicketStatus.ESCALATED_L2)
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise InvalidTicketDataError("El motivo del escalamiento es obligatorio.")
        if len(clean_reason) > MAX_REASON_LENGTH:
            raise InvalidTicketDataError(f"El motivo no puede superar los {MAX_REASON_LENGTH} caracteres.")
        clean_snapshot = (context_snapshot or "").strip()
        if not clean_snapshot:
            raise InvalidTicketDataError("El snapshot de contexto no puede estar vacío.")

        self.change_status(TicketStatus.ESCALATED_L2, changed_by=escalated_by, reason=clean_reason)
        self.escalated_group = specialist_group
        self.escalated_at = self.updated_at
        self.assigned_specialist_id = None
        self.specialist_claimed_at = None

        comment = self.add_comment(
            author_id=escalated_by,
            content=clean_snapshot,
            is_internal_note=True,
            is_ai_generated=False,
        )
        self.record_event(
            TicketEscalated(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                escalated_by=escalated_by,
                specialist_group=specialist_group.value,
                assigned_analyst_id=self.assigned_analyst_id,
                has_triage_snapshot=has_triage_snapshot,
                reason=clean_reason,
            )
        )
        return comment

    def return_to_l1(
        self,
        *,
        returned_by: uuid.UUID,
        requested_info: str,
        internal_note: str,
    ) -> TicketComment:
        """Devuelve un ticket ESCALATED_L2 al analista L1 original solicitando información adicional (US17, D09/D20/D30).

        Limpia el reclamo L2, conserva escalated_group y escalated_at (para historial y FCR en T103),
        conserva assigned_analyst_id y guarda la solicitud como nota interna vía add_comment.
        """
        state_machine.ensure_transition(self.status, TicketStatus.ASSIGNED_L1)
        if self.status is not TicketStatus.ESCALATED_L2:
            raise InvalidTicketStateTransitionError(
                f"Solo se pueden devolver a Nivel 1 los tickets en estado ESCALATED_L2 (estado actual: {self.status.value})."
            )
        if self.assigned_analyst_id is None:
            raise InvalidTicketDataError("El ticket no tiene un analista L1 original asignado para devolverlo.")

        clean_info = (requested_info or "").strip()
        if not clean_info:
            raise InvalidTicketDataError(
                "Debes indicar la información adicional requerida para devolver el ticket a Nivel 1."
            )
        if len(clean_info) > MAX_MESSAGE_LENGTH:
            raise InvalidTicketDataError(
                f"La información solicitada no puede superar los {MAX_MESSAGE_LENGTH} caracteres."
            )
        clean_note = (internal_note or "").strip()
        if not clean_note:
            raise InvalidTicketDataError("La nota interna de devolución no puede estar vacía.")

        history_reason = clean_info[:MAX_REASON_LENGTH]
        self.change_status(TicketStatus.ASSIGNED_L1, changed_by=returned_by, reason=history_reason)
        self.assigned_specialist_id = None
        self.specialist_claimed_at = None

        comment = self.add_comment(
            author_id=returned_by,
            content=clean_note,
            is_internal_note=True,
            is_ai_generated=False,
        )
        self.record_event(
            TicketReturnedToL1(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                returned_by=returned_by,
                assigned_analyst_id=self.assigned_analyst_id,
                escalated_group=self.escalated_group.value if self.escalated_group else None,
                reason=clean_info,
            )
        )
        return comment

    def accept_self_service(self, *, reporter_id: uuid.UUID) -> None:
        """El colaborador confirma que la recomendación de autoservicio resolvió el incidente (US12, T76)."""
        if reporter_id != self.reporter_id:
            raise TicketStatusChangeForbiddenError(
                "Solo el colaborador que reportó el incidente puede responder a la recomendación de autoservicio."
            )
        if self.status is not TicketStatus.SELF_SERVICE_PROPOSED:
            raise InvalidTicketStateTransitionError(
                f"El ticket debe estar en SELF_SERVICE_PROPOSED para aceptar el autoservicio "
                f"(estado actual: {self.status.value})."
            )
        self.current_tier = SupportTier.SELF_SERVICE
        self.change_status(
            TicketStatus.RESOLVED,
            changed_by=reporter_id,
            reason="Solución de autoservicio confirmada por el colaborador",
        )
        self.record_event(
            SelfServiceAccepted(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                reporter_id=reporter_id,
            )
        )

    def reject_self_service(self, *, reporter_id: uuid.UUID, reason: str | None = None) -> None:
        """El colaborador rechaza la recomendación de autoservicio y deriva el caso a soporte L1 (US12, T76)."""
        if reporter_id != self.reporter_id:
            raise TicketStatusChangeForbiddenError(
                "Solo el colaborador que reportó el incidente puede responder a la recomendación de autoservicio."
            )
        if self.status is not TicketStatus.SELF_SERVICE_PROPOSED:
            raise InvalidTicketStateTransitionError(
                f"El ticket debe estar en SELF_SERVICE_PROPOSED para rechazar el autoservicio "
                f"(estado actual: {self.status.value})."
            )
        clean_reason = (reason or "").strip() or None
        if clean_reason and len(clean_reason) > MAX_REASON_LENGTH:
            raise InvalidTicketDataError(f"El motivo no puede superar los {MAX_REASON_LENGTH} caracteres.")
        status_reason = (
            clean_reason or "El colaborador indicó que la recomendación de autoservicio no resolvió el incidente"
        )
        self.change_status(
            TicketStatus.PENDING_ASSIGNMENT,
            changed_by=reporter_id,
            reason=status_reason,
        )
        self.record_event(
            SelfServiceRejected(
                ticket_id=self.id,
                workspace_id=self.workspace_id,
                reporter_id=reporter_id,
                reason=clean_reason,
            )
        )
