"""Contrato de persistencia de la bitácora de auditoría (US15, T36; US21, T96)."""
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.analytics.domain.audit_entry import AuditEntry


@dataclass(frozen=True)
class AuditLogFilter:
    workspace_id: uuid.UUID
    event_type: str | None = None
    ticket_id: uuid.UUID | None = None
    actor_id: uuid.UUID | None = None
    from_date: datetime | None = None
    to_date: datetime | None = None


class IAuditLogRepository(ABC):
    @abstractmethod
    def append(self, entry: AuditEntry) -> AuditEntry:
        """Inserta una nueva entrada encadenada en la bitácora (append-only)."""

    @abstractmethod
    def query(self, criteria: AuditLogFilter, *, offset: int = 0, limit: int = 20) -> tuple[list[AuditEntry], int]:
        """Devuelve las entradas que cumplen los filtros (más recientes primero) y el total."""

    def list_for_export(self, criteria: AuditLogFilter, *, limit: int) -> tuple[list[AuditEntry], int]:
        """Entradas que cumplen los filtros en orden cronológico ascendente (occurred_at, seq) y el total.

        Si el total supera `limit` devuelve ([], total) sin leer filas, para rechazar exportaciones demasiado
        grandes (US21, T97). No es abstracto para no obligar a los dobles de prueba previos a implementarlo.
        """
        raise NotImplementedError

    @abstractmethod
    def find_by_id(self, workspace_id: uuid.UUID, entry_id: uuid.UUID) -> AuditEntry | None:
        """Busca una entrada de bitácora por id acotada al workspace."""

    @abstractmethod
    def find_previous(self, workspace_id: uuid.UUID, seq: int) -> AuditEntry | None:
        """Devuelve el predecesor inmediato (mayor seq < seq dado) en el mismo workspace."""

    @abstractmethod
    def list_for_ticket(self, workspace_id: uuid.UUID, ticket_id: uuid.UUID) -> list[AuditEntry]:
        """Devuelve todas las entradas de auditoría de un ticket en orden cronológico ascendente (occurred_at, seq)."""
