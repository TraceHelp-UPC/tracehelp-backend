"""Indicadores de desempeño de la mesa de ayuda (TS05, US20, T103; PerformanceMetricSnapshot del Capítulo V).

Definiciones (las mismas en el dashboard D-01 y en el PDF de US23):

- **Volumen**: tickets registrados en el periodo.
- **Resueltos**: tickets con ``resolved_at`` dentro del periodo (base de MTTR, FCR, deflexión y SLA).
- **MTTR** (horas): promedio de ``resolved_at - created_at`` de los resueltos.
- **Deflexión** (%): resueltos por autoservicio (``current_tier = SELF_SERVICE``) / resueltos.
- **FCR** (%): resueltos por soporte sin escalar a L2 y sin reapertura / resueltos por soporte (sin autoservicio).
- **Cumplimiento SLA** (%): resueltos dentro de su SLA (US08) / resueltos.
- **Escalamiento** (%): tickets del volumen que pasaron por L2 / volumen.
- **Reapertura** (%): tickets del volumen reabiertos al menos una vez / volumen.
- **CSAT**: promedio de estrellas de las calificaciones registradas en el periodo (US18) y % con 4–5 estrellas.
- **ROI estimado**: tickets desviados × (costo L1 − costo autoservicio) y horas liberadas = desviados × minutos
  por ticket / 60 (mismos supuestos que la calculadora de la landing, US03).

Las tasas se expresan en porcentaje (0–100, un decimal) y son ``None`` cuando su denominador es 0.
"""
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from app.analytics.domain.exceptions import InvalidDateRangeError

MAX_RANGE_DAYS = 366
DEFAULT_RANGE_DAYS = 30
SELF_SERVICE_TIER = "SELF_SERVICE"
ACTIVE_STATUSES = frozenset(
    {"OPEN", "SELF_SERVICE_PROPOSED", "PENDING_ASSIGNMENT", "ASSIGNED_L1", "ESCALATED_L2", "REOPENED"}
)
NO_DATA_MESSAGE = "No existen datos de tickets para el periodo y filtros seleccionados."


@dataclass(frozen=True)
class DateRange:
    """Periodo de fechas inclusivo [start, end] en UTC (TS05 escenario 2: start > end es 400)."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise InvalidDateRangeError("La fecha inicial no puede ser posterior a la fecha final.")
        if (self.end - self.start).days + 1 > MAX_RANGE_DAYS:
            raise InvalidDateRangeError(f"El periodo no puede superar los {MAX_RANGE_DAYS} días.")

    @classmethod
    def resolve(cls, start: date | None, end: date | None, *, today: date | None = None) -> "DateRange":
        """Completa los extremos que falten: por defecto los últimos 30 días hasta hoy."""
        today = today or datetime.now(UTC).date()
        end = end or (today if start is None else min(today, start + timedelta(days=DEFAULT_RANGE_DAYS - 1)))
        start = start or end - timedelta(days=DEFAULT_RANGE_DAYS - 1)
        return cls(start, end)

    @property
    def starts_at(self) -> datetime:
        return datetime.combine(self.start, time.min, tzinfo=UTC)

    @property
    def ends_before(self) -> datetime:
        """Límite superior exclusivo (00:00 del día siguiente a `end`)."""
        return datetime.combine(self.end + timedelta(days=1), time.min, tzinfo=UTC)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def contains(self, moment: datetime | None) -> bool:
        return moment is not None and self.starts_at <= moment < self.ends_before

    def each_day(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range(self.days)]


@dataclass(frozen=True)
class TicketFact:
    """Datos mínimos de un ticket para calcular indicadores (sin textos libres)."""

    id: uuid.UUID
    created_at: datetime
    resolved_at: datetime | None
    status: str
    priority: str
    category: str | None
    department: str | None
    current_tier: str
    escalated: bool
    reopened: bool


@dataclass(frozen=True)
class RoiAssumptions:
    cost_per_l1_ticket: float = 22.0
    cost_per_self_service_ticket: float = 2.0
    minutes_per_ticket: int = 20
    currency: str = "USD"


@dataclass(frozen=True)
class RoiEstimate:
    deflected_tickets: int
    hours_saved: float
    estimated_savings: float
    assumptions: RoiAssumptions


@dataclass(frozen=True)
class PerformanceMetrics:
    period: DateRange
    department: str | None
    total_tickets: int
    resolved_tickets: int
    open_tickets: int
    mttr_hours: float | None
    fcr_rate: float | None
    deflection_rate: float | None
    escalation_rate: float | None
    reopen_rate: float | None
    sla_compliance_rate: float | None
    csat_average: float | None
    csat_responses: int
    satisfaction_rate: float | None
    roi: RoiEstimate
    by_status: dict[str, int] = field(default_factory=dict)
    by_priority: dict[str, int] = field(default_factory=dict)
    by_category: dict[str, int] = field(default_factory=dict)
    by_department: dict[str, int] = field(default_factory=dict)
    trend: list[dict] = field(default_factory=list)

    @property
    def has_data(self) -> bool:
        return self.total_tickets > 0 or self.resolved_tickets > 0

    @property
    def message(self) -> str | None:
        return None if self.has_data else NO_DATA_MESSAGE


def _rate(part: int, whole: int) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


class PerformanceMetricsCalculator:
    """Calcula los indicadores de un periodo a partir de hechos de tickets y calificaciones (servicio de dominio)."""

    def __init__(self, sla_hours: dict[str, int], roi: RoiAssumptions | None = None) -> None:
        self._sla_hours = sla_hours
        self._roi = roi or RoiAssumptions()

    def compute(
        self,
        period: DateRange,
        facts: list[TicketFact],
        ratings: list[int],
        *,
        department: str | None = None,
    ) -> PerformanceMetrics:
        created = [f for f in facts if period.contains(f.created_at)]
        resolved = [f for f in facts if period.contains(f.resolved_at)]
        deflected = [f for f in resolved if f.current_tier == SELF_SERVICE_TIER]
        by_support = [f for f in resolved if f.current_tier != SELF_SERVICE_TIER]
        first_contact = [f for f in by_support if not f.escalated and not f.reopened]
        within_sla = [
            f for f in resolved
            if _hours(f.resolved_at - f.created_at) <= self._sla_hours.get(f.priority, max(self._sla_hours.values()))
        ]
        mttr = (
            round(sum(_hours(f.resolved_at - f.created_at) for f in resolved) / len(resolved), 2) if resolved else None
        )
        satisfied = [s for s in ratings if s >= 4]

        roi = RoiEstimate(
            deflected_tickets=len(deflected),
            hours_saved=round(len(deflected) * self._roi.minutes_per_ticket / 60, 1),
            estimated_savings=round(
                len(deflected) * (self._roi.cost_per_l1_ticket - self._roi.cost_per_self_service_ticket), 2
            ),
            assumptions=self._roi,
        )
        created_by_day = Counter(f.created_at.astimezone(UTC).date() for f in created)
        resolved_by_day = Counter(f.resolved_at.astimezone(UTC).date() for f in resolved)
        trend = [
            {"date": day.isoformat(), "created": created_by_day.get(day, 0), "resolved": resolved_by_day.get(day, 0)}
            for day in period.each_day()
        ]
        return PerformanceMetrics(
            period=period,
            department=department,
            total_tickets=len(created),
            resolved_tickets=len(resolved),
            open_tickets=sum(1 for f in created if f.status in ACTIVE_STATUSES),
            mttr_hours=mttr,
            fcr_rate=_rate(len(first_contact), len(by_support)),
            deflection_rate=_rate(len(deflected), len(resolved)),
            escalation_rate=_rate(sum(1 for f in created if f.escalated), len(created)),
            reopen_rate=_rate(sum(1 for f in created if f.reopened), len(created)),
            sla_compliance_rate=_rate(len(within_sla), len(resolved)),
            csat_average=round(sum(ratings) / len(ratings), 2) if ratings else None,
            csat_responses=len(ratings),
            satisfaction_rate=_rate(len(satisfied), len(ratings)),
            roi=roi,
            by_status=dict(Counter(f.status for f in created).most_common()),
            by_priority=dict(Counter(f.priority for f in created).most_common()),
            by_category=dict(Counter(f.category or "Sin categoría" for f in created).most_common()),
            by_department=dict(Counter(f.department or "Sin departamento" for f in created).most_common()),
            trend=trend,
        )
