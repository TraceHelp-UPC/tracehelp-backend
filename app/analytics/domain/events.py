"""Eventos de dominio del contexto Analytics."""
import uuid
from dataclasses import dataclass, field

from app.shared.domain.aggregate_root import DomainEvent


@dataclass(frozen=True, kw_only=True)
class ReportExported(DomainEvent):
    """El Líder de TI descargó un reporte (US21 T97, US23 T108). Se audita sin el contenido del archivo."""

    workspace_id: uuid.UUID
    exported_by: uuid.UUID
    report: str  # "audit_log" | "tickets" | "metrics"
    format: str  # "csv" | "pdf"
    row_count: int
    filters: dict[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class KnowledgeGapDetected(DomainEvent):
    """Un tema alcanzó el mínimo de consultas sin evidencia y es candidato a nueva documentación (US22, T100)."""

    workspace_id: uuid.UUID
    gap_id: uuid.UUID
    topic_key: str
    label: str
    occurrences: int
    avg_best_score: float | None = None
