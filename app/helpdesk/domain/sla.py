"""Política de SLA de resolución del ticket (US08, T66, D07).

El plazo corre desde el registro del ticket (``created_at``) y depende de su prioridad actual. La bandeja se ordena
por vencimiento (D07): primero el que vence antes, aunque tenga menor prioridad que otro registrado hace poco.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.helpdesk.domain.enums import TicketPriority, TicketStatus

SLA_AT_RISK_RATIO = 0.75  # mismo valor que app.iam.domain.business_rules (se expone en GET /config/business-rules)
DEFAULT_SLA_HOURS = {
    TicketPriority.CRITICAL: 4,
    TicketPriority.HIGH: 8,
    TicketPriority.MEDIUM: 24,
    TicketPriority.LOW: 72,
}


class SlaStatus(StrEnum):
    ON_TRACK = "ON_TRACK"  # activo y con menos del 75 % del plazo consumido
    AT_RISK = "AT_RISK"  # activo y con el 75 % o más del plazo consumido
    BREACHED = "BREACHED"  # activo y vencido
    MET = "MET"  # resuelto dentro del plazo
    MISSED = "MISSED"  # resuelto fuera del plazo


@dataclass(frozen=True)
class SlaEvaluation:
    hours: int
    due_at: datetime
    status: SlaStatus
    remaining_minutes: int | None  # negativo si ya venció; None si el ticket está resuelto o cerrado


@dataclass(frozen=True)
class SlaPolicy:
    hours_by_priority: dict[TicketPriority, int]

    @classmethod
    def default(cls) -> "SlaPolicy":
        return cls(dict(DEFAULT_SLA_HOURS))

    def hours_for(self, priority: TicketPriority) -> int:
        return self.hours_by_priority[TicketPriority(priority)]

    def evaluate(
        self,
        *,
        created_at: datetime,
        priority: TicketPriority,
        status: TicketStatus,
        resolved_at: datetime | None,
        now: datetime,
    ) -> SlaEvaluation:
        hours = self.hours_for(priority)
        due_at = created_at + timedelta(hours=hours)
        if status in (TicketStatus.RESOLVED, TicketStatus.CLOSED) and resolved_at is not None:
            return SlaEvaluation(hours, due_at, SlaStatus.MET if resolved_at <= due_at else SlaStatus.MISSED, None)
        if status is TicketStatus.CLOSED:
            # Cerrado sin fecha de resolución (datos legados): se evalúa contra la fecha actual
            return SlaEvaluation(hours, due_at, SlaStatus.MET if now <= due_at else SlaStatus.MISSED, None)
        remaining = int((due_at - now).total_seconds() // 60)
        if now > due_at:
            state = SlaStatus.BREACHED
        elif (now - created_at) >= timedelta(hours=hours * SLA_AT_RISK_RATIO):
            state = SlaStatus.AT_RISK
        else:
            state = SlaStatus.ON_TRACK
        return SlaEvaluation(hours, due_at, state, remaining)
