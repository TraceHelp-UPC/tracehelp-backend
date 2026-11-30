"""Puertos que la capa de aplicación de Helpdesk necesita de la infraestructura."""
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from app.helpdesk.domain.sla import SlaPolicy
from app.helpdesk.domain.workload_assignment import AnalystWorkload


@dataclass(frozen=True)
class ProcessedImage:
    content: bytes
    mime_type: str
    file_name: str


class IImageProcessor(ABC):
    @abstractmethod
    def process(self, content: bytes, file_name: str) -> ProcessedImage:
        """Verifica que el archivo sea una imagen PNG/JPG real y la reduce para almacenarla."""


@dataclass(frozen=True)
class AnalystAssignmentCandidate:
    id: uuid.UUID
    workspace_id: uuid.UUID
    full_name: str
    is_active: bool
    is_support_staff: bool
    is_available: bool
    can_attend_l1: bool = True  # rol con tickets:attend_l1 (ANALYST_L1); los L2 no reciben tickets de la cola L1 (D20)


class IAnalystAvailabilityReader(ABC):
    """Puerto ACL hacia IAM para verificar si un analista existe y está disponible (US24, T47)."""

    @abstractmethod
    def get_candidate(self, analyst_id: uuid.UUID) -> AnalystAssignmentCandidate | None:
        """Devuelve los datos del candidato de asignación o None si no existe."""


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text_body: str


class IEmailSender(ABC):
    """Puerto de envío de correos para notificaciones (US19, T91, D14)."""

    @abstractmethod
    def send(self, message: EmailMessage) -> None:
        """Envía el correo de notificación."""


@dataclass(frozen=True)
class NotificationRecipientProfile:
    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    notify_inapp: bool
    notify_email: bool


class INotificationRecipients(ABC):
    """Puerto ACL hacia IAM para consultar el perfil y canales habilitados de un destinatario (US19, T91)."""

    @abstractmethod
    def notification_profile(self, user_id: uuid.UUID) -> NotificationRecipientProfile | None:
        """Devuelve el perfil y preferencias de notificación del usuario o None si no existe."""

    def profile(self, user_id: uuid.UUID) -> NotificationRecipientProfile | None:
        return self.notification_profile(user_id)


@dataclass(frozen=True)
class TriageContextSource:
    reference: str
    document_title: str
    citation: str
    similarity: float | None = None


@dataclass(frozen=True)
class TriageContextSnapshot:
    outcome: str
    confidence_level: str | None
    best_score: float | None
    summary: str | None
    steps: tuple[str, ...]
    suggested_category: str | None
    suggested_priority: str | None
    ocr_legible: bool | None
    ocr_error_codes: tuple[str, ...]
    ocr_masked_text: str | None
    sources: tuple[TriageContextSource, ...]


class ITriageContextReader(ABC):
    """Puerto ACL de solo lectura hacia triage_diagnoses para el snapshot de escalamiento (US17)."""

    @abstractmethod
    def for_ticket(self, ticket_id: uuid.UUID) -> TriageContextSnapshot | None:
        """Devuelve el contexto de triaje del ticket o None si todavía no existe diagnóstico."""


@dataclass(frozen=True)
class SelfServiceSource:
    reference: str
    document_title: str
    citation: str


@dataclass(frozen=True)
class SelfServiceRecommendation:
    summary: str
    steps: tuple[str, ...]
    match_percentage: int | None
    confidence_label: str
    sources: tuple[SelfServiceSource, ...]


class ISelfServiceRecommendationReader(ABC):
    """Puerto ACL de solo lectura hacia Smart Triage para exponer la propuesta de autoservicio (US12, T76)."""

    @abstractmethod
    def for_ticket(self, ticket_id: uuid.UUID) -> SelfServiceRecommendation | None:
        """Lee la recomendación de autoservicio desde triage_diagnoses solo si está en SELF_SERVICE_PROPOSED."""


@dataclass(frozen=True)
class HelpdeskRules:
    """Reglas de negocio del workspace que usa Helpdesk (US08, T66): SLA, asignación, inactividad y cierre."""

    sla: SlaPolicy = field(default_factory=SlaPolicy.default)
    auto_assignment_enabled: bool = True
    inactivity_release_minutes: int = 30
    auto_close_resolved_hours: int = 72


class IBusinessRulesProvider(ABC):
    """Puerto ACL hacia IAM: reglas de negocio vigentes de un workspace (US08, T66)."""

    @abstractmethod
    def for_workspace(self, workspace_id: uuid.UUID) -> HelpdeskRules:
        """Nunca falla: ante un error de lectura devuelve los valores por defecto."""


class IAnalystWorkloadReader(ABC):
    """Puerto de lectura: analistas L1 activos y AVAILABLE del workspace con su carga actual (US16, T72)."""

    @abstractmethod
    def available_l1_workloads(self, workspace_id: uuid.UUID) -> list["AnalystWorkload"]:
        """Analistas con tickets:attend_l1, cuenta ACTIVE y disponibilidad AVAILABLE."""

    @abstractmethod
    def lock_workspace_assignment(self, workspace_id: uuid.UUID) -> None:
        """Serializa las asignaciones automáticas del workspace hasta el fin de la transacción."""


@dataclass(frozen=True)
class InactiveTicketCandidate:
    ticket_id: uuid.UUID
    workspace_id: uuid.UUID
    analyst_id: uuid.UUID
    last_activity_at: "datetime"


class IInactiveTicketReader(ABC):
    """Puerto de lectura para el job de liberación por inactividad (US16, T73)."""

    @abstractmethod
    def candidates(self, idle_since: "datetime") -> list[InactiveTicketCandidate]:
        """Tickets ASSIGNED_L1 cuya última actividad del analista es anterior a `idle_since` (todos los workspaces)."""

    @abstractmethod
    def lock_if_still_assigned(self, ticket_id: uuid.UUID, analyst_id: uuid.UUID) -> bool:
        """Bloquea la fila (FOR UPDATE SKIP LOCKED) si sigue ASSIGNED_L1 con el mismo analista; False si no."""


@dataclass(frozen=True)
class ResolvedTicketCandidate:
    ticket_id: uuid.UUID
    workspace_id: uuid.UUID
    resolved_at: datetime


class IResolvedTicketReader(ABC):
    """Puerto de lectura para el job de cierre automático (US18, T88)."""

    @abstractmethod
    def resolved_before(self, cutoff: datetime) -> list[ResolvedTicketCandidate]:
        """Tickets RESOLVED con resolved_at anterior a `cutoff` (todos los workspaces)."""

    @abstractmethod
    def lock_if_still_resolved(self, ticket_id: uuid.UUID) -> bool:
        """Bloquea la fila (FOR UPDATE SKIP LOCKED) si sigue RESOLVED; False si cambió o está bloqueada."""
