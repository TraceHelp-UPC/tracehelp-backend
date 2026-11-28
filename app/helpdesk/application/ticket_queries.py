"""Contratos del lado de lectura de Helpdesk (TS08): filtros, resúmenes y puertos de consulta.

Las consultas no cargan el agregado completo: leen solo las columnas que necesitan las bandejas
(W-04 Mis tickets, W-06 Mesa de ayuda), sin el contenido binario de las capturas.
"""
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.helpdesk.domain.enums import TicketPriority, TicketStatus
from app.shared.domain.pagination import Page, PageRequest
from app.shared.domain.specialist_group import SpecialistGroup

S = TicketStatus

# Estados en los que el ticket todavía necesita trabajo de soporte
ACTIVE_STATUSES = frozenset(
    {S.OPEN, S.SELF_SERVICE_PROPOSED, S.PENDING_ASSIGNMENT, S.ASSIGNED_L1, S.ESCALATED_L2, S.REOPENED}
)


class QueueScope(StrEnum):
    """Pestañas de la bandeja del analista (W-06)."""

    MINE = "mine"  # Mi cola: L1 = mis ASSIGNED_L1/REOPENED; L2 = los escalados que tomé (D20)
    UNASSIGNED = "unassigned"  # Pendientes de asignación
    ESCALATED = "escalated"  # Escalados a Nivel 2 (un especialista solo ve su grupo y los sin grupo)
    ALL = "all"  # Todos los activos del workspace

# Estados de "Mi cola" por nivel (D20): el L1 deja de ver como suyo un ticket escalado a L2
MINE_L1_STATUSES = frozenset({S.ASSIGNED_L1, S.REOPENED})
MINE_L2_STATUSES = frozenset({S.ESCALATED_L2})


SCOPE_STATUSES: dict[QueueScope, frozenset[TicketStatus]] = {
    QueueScope.MINE: frozenset({S.ASSIGNED_L1, S.ESCALATED_L2, S.REOPENED}),
    QueueScope.UNASSIGNED: frozenset({S.PENDING_ASSIGNMENT}),
    QueueScope.ESCALATED: frozenset({S.ESCALATED_L2}),
    QueueScope.ALL: ACTIVE_STATUSES,
}


class QueueSort(StrEnum):
    """Orden que el cliente puede pedir para la bandeja (W-06)."""

    SLA = "sla"
    CERTAINTY = "certainty"


class TicketOrder(StrEnum):
    SLA = "sla"  # vencimiento SLA más próximo primero (D07, US08): orden de atención de la bandeja
    CERTAINTY = "certainty"  # mayor certeza del diagnóstico primero y luego SLA (US28, T111)
    PRIORITY = "priority"  # prioridad (CRITICAL primero) y luego el más antiguo (sin reglas SLA disponibles)
    RECENT = "recent"  # el más reciente primero: historial del colaborador


@dataclass(frozen=True)
class TicketSearchCriteria:
    workspace_id: uuid.UUID
    statuses: frozenset[TicketStatus] | None = None
    priorities: frozenset[TicketPriority] | None = None
    reporter_id: uuid.UUID | None = None
    assigned_analyst_id: uuid.UUID | None = None
    # "Mi cola" (D20): ASSIGNED_L1/REOPENED asignados a este usuario o ESCALATED_L2 tomados por él
    mine_of: uuid.UUID | None = None
    # Pestaña de escalados para un especialista: su grupo o los escalados sin grupo
    escalated_group: SpecialistGroup | None = None
    search: str | None = None
    order: TicketOrder = TicketOrder.RECENT
    # Horas SLA por prioridad (valor de texto -> horas) para ordenar por vencimiento (TicketOrder.SLA)
    sla_hours: tuple[tuple[str, int], ...] | None = None
    # Bandeja de alta certeza (US28, T111): diagnóstico ANSWERED, con cita y pendiente de revisión HITL
    ready_to_approve: bool = False
    min_certainty: float | None = None  # 0.0 a 1.0 sobre best_score del diagnóstico
    exclude_ticket_id: uuid.UUID | None = None  # "siguiente": excluye el ticket recién atendido


@dataclass(frozen=True)
class TicketSummary:
    id: uuid.UUID
    number: int
    title: str
    status: TicketStatus
    priority: TicketPriority
    impact_level: str
    current_tier: str
    affected_module: str | None
    reporter_id: uuid.UUID
    assigned_analyst_id: uuid.UUID | None
    evidence_count: int
    created_at: datetime
    updated_at: datetime
    category: str | None = None
    resolved_at: datetime | None = None
    escalated_group: str | None = None
    assigned_specialist_id: uuid.UUID | None = None
    specialist_claimed_at: datetime | None = None
    certainty_score: float | None = None  # best_score del diagnóstico de triaje (US28)
    ready_to_approve: bool = False  # diagnóstico ANSWERED con cita pendiente de aprobación HITL (US28)

    @property
    def code(self) -> str:
        return f"TK-{self.number:04d}"


@dataclass(frozen=True)
class EvidenceFile:
    id: uuid.UUID
    file_name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True)
class MessageView:
    """Mensaje del hilo del ticket tal como se lee de la base (US26)."""

    id: uuid.UUID
    ticket_id: uuid.UUID
    author_id: uuid.UUID
    content: str
    is_internal_note: bool
    is_ai_generated: bool
    created_at: datetime


class ITicketReadModel(ABC):
    @abstractmethod
    def search(self, criteria: TicketSearchCriteria, page: PageRequest) -> Page[TicketSummary]:
        """Devuelve la página pedida y el total de tickets que cumplen los filtros."""

    @abstractmethod
    def messages(self, ticket_id: uuid.UUID, include_internal: bool, page: PageRequest) -> Page[MessageView]:
        """Mensajes del ticket en orden cronológico ascendente. Sin include_internal, las notas internas se
        excluyen en SQL, así que tampoco cuentan en el total."""

    @abstractmethod
    def get_evidence(self, ticket_id: uuid.UUID, evidence_id: uuid.UUID) -> EvidenceFile | None:
        """Contenido de una captura del ticket, o None si no existe."""


class IUserDirectory(ABC):
    """Nombres visibles y grupo especialista de los usuarios (los provee IAM)."""

    @abstractmethod
    def display_names(self, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        """Nombre completo por id; los ids desconocidos no aparecen en el resultado."""

    @abstractmethod
    def specialist_group(self, user_id: uuid.UUID) -> SpecialistGroup | None:
        """Grupo especialista L2 del usuario, o None si no tiene grupo o no existe."""
