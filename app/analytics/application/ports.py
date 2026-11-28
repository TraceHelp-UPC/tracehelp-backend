"""Puertos de lectura ACL del contexto Analytics hacia otros contextos (US21, T96).

Analytics nunca importa servicios ni agregados de Helpdesk, Smart Triage ni IAM;
las consultas transversales de solo lectura se declaran aquí y se adaptan en infrastructure/.
"""
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.analytics.domain.knowledge_gap import LowConfidenceAlert
from app.analytics.domain.metrics import DateRange, TicketFact


@dataclass(frozen=True)
class TicketTraceSummary:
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


@dataclass(frozen=True)
class DiagnosisTraceSummary:
    id: uuid.UUID
    outcome: str
    confidence_level: str | None
    best_score: float | None
    similarity_threshold: float | None
    self_service_threshold: float | None
    model: str | None
    review_status: str
    reviewed_by: uuid.UUID | None = None
    reviewed_at: datetime | None = None


@dataclass(frozen=True)
class TraceSourceItem:
    reference: str
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    citation: str
    similarity: float


@dataclass(frozen=True)
class UserIdentity:
    id: uuid.UUID
    full_name: str
    role: str


@dataclass(frozen=True)
class TicketTraceSnapshot:
    ticket: TicketTraceSummary
    diagnosis: DiagnosisTraceSummary | None
    sources: list[TraceSourceItem]


class ITicketTraceReader(ABC):
    """Puerto ACL de solo lectura para reconstruir la trazabilidad completa de un ticket."""

    @abstractmethod
    def get_ticket_trace_snapshot(
        self, workspace_id: uuid.UUID, ticket_id: uuid.UUID
    ) -> TicketTraceSnapshot | None:
        """Lee ticket, diagnóstico y fuentes consultadas acotados al workspace, o None si no existe."""

    @abstractmethod
    def get_users_by_ids(self, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, UserIdentity]:
        """Resuelve nombre completo y rol para un conjunto de identificadores de usuario."""


class ILowConfidenceAlertReader(ABC):
    """Puerto ACL de solo lectura: tickets que el motor RAG no pudo fundamentar (US22, T100).

    Fuentes: entradas LowConfidenceAlertRaised de la bitácora y diagnósticos con confidence_level LOW_CONFIDENCE.
    """

    @abstractmethod
    def alerts_since(self, workspace_id: uuid.UUID, since: datetime) -> list["LowConfidenceAlert"]:
        """Alertas con ticket asociado desde `since` (una por ticket)."""

    @abstractmethod
    def active_workspace_ids(self) -> list[uuid.UUID]:
        """Workspaces activos (el job periódico los analiza uno por uno)."""

    @abstractmethod
    def similarity_threshold(self, workspace_id: uuid.UUID) -> float:
        """Umbral de fundamentación vigente del workspace (US07), para mostrarlo junto al análisis."""


@dataclass(frozen=True)
class TicketExportFilter:
    """Filtros de la exportación de tickets (US23, T108). El periodo aplica a la fecha de registro."""

    period: DateRange
    department: str | None = None
    status: str | None = None
    priority: str | None = None
    category: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"department": self.department, "status": self.status, "priority": self.priority, "category": self.category}


@dataclass(frozen=True)
class TicketExportRow:
    code: str
    title: str
    status: str
    priority: str
    category: str | None
    impact_level: str
    current_tier: str
    department: str | None
    reporter_name: str | None
    assigned_analyst_name: str | None
    escalated_group: str | None
    created_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    rating_stars: int | None


class IHelpdeskMetricsReader(ABC):
    """Puerto ACL de solo lectura hacia Helpdesk e IAM para los indicadores (TS05, US20, T103)."""

    @abstractmethod
    def ticket_facts(self, workspace_id: uuid.UUID, period: "DateRange", department: str | None) -> list["TicketFact"]:
        """Tickets registrados o resueltos en el periodo (departamento = el del colaborador que reportó)."""

    @abstractmethod
    def rating_stars(self, workspace_id: uuid.UUID, period: "DateRange", department: str | None) -> list[int]:
        """Estrellas de las calificaciones registradas en el periodo (US18)."""

    def ticket_export_rows(
        self, workspace_id: uuid.UUID, criteria: TicketExportFilter, *, limit: int
    ) -> tuple[list[TicketExportRow], int]:
        """Tickets registrados en el periodo con los filtros, ordenados por fecha; ([], total) si total > limit (US23)."""
        raise NotImplementedError

    @abstractmethod
    def departments(self, workspace_id: uuid.UUID) -> list[str]:
        """Departamentos de los colaboradores del workspace (para el filtro del dashboard)."""

    @abstractmethod
    def sla_hours(self, workspace_id: uuid.UUID) -> dict[str, int]:
        """Horas de SLA por prioridad vigentes del workspace (US08)."""
