"""Selección del analista por carga de trabajo (US16, T72; WorkloadAssignmentDomainService del Capítulo V)."""
import uuid
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class AnalystWorkload:
    """Analista L1 disponible y la cantidad de tickets que atiende ahora (ASSIGNED_L1 + REOPENED)."""

    analyst_id: uuid.UUID
    full_name: str
    active_tickets: int


class WorkloadAssignmentDomainService:
    """Elige al analista con menos tickets activos. Desempate estable: nombre y luego id (resultado reproducible)."""

    @staticmethod
    def choose(candidates: Iterable[AnalystWorkload], *, exclude: Iterable[uuid.UUID] = ()) -> AnalystWorkload | None:
        excluded = set(exclude)
        eligible = [c for c in candidates if c.analyst_id not in excluded]
        if not eligible:
            return None
        return min(eligible, key=lambda c: (c.active_tickets, c.full_name.casefold(), str(c.analyst_id)))
