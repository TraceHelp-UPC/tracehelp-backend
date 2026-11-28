"""Consulta de indicadores consolidados del dashboard ejecutivo (TS05, US20, T103)."""
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.analytics.application.ports import IHelpdeskMetricsReader
from app.analytics.domain.metrics import DateRange, PerformanceMetrics, PerformanceMetricsCalculator, RoiAssumptions

MAX_DEPARTMENT_LENGTH = 100


@dataclass(frozen=True)
class MetricsView:
    metrics: PerformanceMetrics
    available_departments: list[str]
    generated_at: datetime


class MetricsService:
    def __init__(
        self,
        reader: IHelpdeskMetricsReader,
        roi: RoiAssumptions | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._reader = reader
        self._roi = roi or RoiAssumptions()
        self._clock = clock or (lambda: datetime.now(UTC))

    def metrics(
        self,
        workspace_id: uuid.UUID,
        *,
        start: date | None = None,
        end: date | None = None,
        department: str | None = None,
    ) -> MetricsView:
        """Indicadores del periodo (por defecto, últimos 30 días). start > end lanza InvalidDateRangeError (400)."""
        now = self._clock()
        period = DateRange.resolve(start, end, today=now.date())
        dept = (department or "").strip()[:MAX_DEPARTMENT_LENGTH] or None
        calculator = PerformanceMetricsCalculator(self._reader.sla_hours(workspace_id), self._roi)
        metrics = calculator.compute(
            period,
            self._reader.ticket_facts(workspace_id, period, dept),
            self._reader.rating_stars(workspace_id, period, dept),
            department=dept,
        )
        return MetricsView(metrics=metrics, available_departments=self._reader.departments(workspace_id), generated_at=now)
