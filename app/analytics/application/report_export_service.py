"""Exportación de reportes personalizados de soporte en CSV y PDF (US23, T108).

- ``tickets.csv``: detalle de los tickets registrados en el periodo, con filtros, para herramientas de BI (esc. 1).
- ``metrics.pdf``: informe ejecutivo con los indicadores del periodo, idénticos a ``GET /analytics/metrics`` (esc. 2).
- Sin registros: ``NoDataError`` (404 ``no-data``); nunca se genera un archivo vacío (esc. 3).

Cada descarga se registra en la bitácora como ``ReportExported`` (sin el contenido del archivo).
"""
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.analytics.application.metrics_service import MetricsService
from app.analytics.application.ports import IHelpdeskMetricsReader, TicketExportFilter
from app.analytics.application.reporting import ExportedFile, IReportExporter, ReportDocument, ReportTable
from app.analytics.domain.events import ReportExported
from app.analytics.domain.exceptions import ExportTooLargeError, InvalidReportFilterError, NoDataError
from app.analytics.domain.export_format import ExportFormat
from app.analytics.domain.metrics import DateRange, PerformanceMetrics

MAX_TICKET_EXPORT_ROWS = 20_000
# Lenguaje publicado de Helpdesk (TS04, US27): valores válidos de los filtros
TICKET_STATUSES = frozenset(
    {"OPEN", "SELF_SERVICE_PROPOSED", "PENDING_ASSIGNMENT", "ASSIGNED_L1", "ESCALATED_L2", "RESOLVED", "CLOSED", "REOPENED"}
)
TICKET_PRIORITIES = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})
TICKET_CATEGORIES = frozenset({"Red/VPN", "Correo", "Accesos", "Hardware", "Software", "Otro"})

TICKET_CSV_COLUMNS = (
    "code",
    "title",
    "status",
    "priority",
    "category",
    "impact_level",
    "current_tier",
    "department",
    "reporter_name",
    "assigned_analyst_name",
    "escalated_group",
    "created_at",
    "resolved_at",
    "closed_at",
    "resolution_hours",
    "sla_hours",
    "sla_met",
    "rating_stars",
)
NO_TICKETS = "No existen tickets para el periodo y filtros seleccionados; no se generó el archivo."


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f} %"


def _num(value: float | None, suffix: str = "") -> str:
    return "-" if value is None else f"{value:.2f}{suffix}"


class ReportExportService:
    def __init__(
        self,
        reader: IHelpdeskMetricsReader,
        metrics: MetricsService,
        exporter: IReportExporter,
        events: Any | None = None,
        clock=None,
    ) -> None:
        self._reader = reader
        self._metrics = metrics
        self._exporter = exporter
        self._events = events
        self._clock = clock or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------------------------------------ tickets.csv
    def export_tickets_csv(
        self,
        workspace_id: uuid.UUID,
        *,
        exported_by: uuid.UUID,
        start: date | None = None,
        end: date | None = None,
        department: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        category: str | None = None,
    ) -> ExportedFile:
        period = DateRange.resolve(start, end, today=self._clock().date())
        criteria = TicketExportFilter(
            period=period,
            department=(department or "").strip() or None,
            status=self._check("status", status, TICKET_STATUSES),
            priority=self._check("priority", priority, TICKET_PRIORITIES),
            category=self._check("category", category, TICKET_CATEGORIES),
        )
        rows, total = self._reader.ticket_export_rows(workspace_id, criteria, limit=MAX_TICKET_EXPORT_ROWS)
        if total == 0:
            raise NoDataError(NO_TICKETS)
        if total > MAX_TICKET_EXPORT_ROWS:
            raise ExportTooLargeError(
                f"La exportación admite hasta {MAX_TICKET_EXPORT_ROWS} tickets y la consulta tiene {total}. "
                "Acota el periodo o agrega filtros."
            )
        sla = self._reader.sla_hours(workspace_id)
        table_rows = []
        for r in rows:
            hours = (r.resolved_at - r.created_at).total_seconds() / 3600 if r.resolved_at else None
            sla_hours = sla.get(r.priority)
            table_rows.append(
                (
                    r.code, r.title, r.status, r.priority, r.category, r.impact_level, r.current_tier, r.department,
                    r.reporter_name, r.assigned_analyst_name, r.escalated_group, r.created_at, r.resolved_at,
                    r.closed_at, round(hours, 2) if hours is not None else None, sla_hours,
                    (hours <= sla_hours) if hours is not None and sla_hours is not None else None, r.rating_stars,
                )
            )
        document = ReportDocument(
            title="Tickets de soporte",
            file_stem="tickets",
            tables=(ReportTable(columns=TICKET_CSV_COLUMNS, rows=table_rows),),
        )
        exported = self._exporter.export(document, ExportFormat.CSV)
        self._audit(workspace_id, exported_by, "tickets", ExportFormat.CSV, total, period, criteria.as_dict())
        return exported

    # ------------------------------------------------------------------------------------------ metrics.pdf
    def export_metrics_pdf(
        self,
        workspace_id: uuid.UUID,
        *,
        exported_by: uuid.UUID,
        start: date | None = None,
        end: date | None = None,
        department: str | None = None,
    ) -> ExportedFile:
        view = self._metrics.metrics(workspace_id, start=start, end=end, department=department)
        m = view.metrics
        if not m.has_data:
            raise NoDataError("No existen indicadores para el periodo y filtros seleccionados; no se generó el archivo.")
        document = ReportDocument(
            title="Informe ejecutivo de soporte",
            subtitle="Indicadores de la mesa de ayuda (US20, US23)",
            file_stem="metricas",
            landscape=False,
            filters=(
                ("Periodo", f"{m.period.start.isoformat()} a {m.period.end.isoformat()} ({m.period.days} días)"),
                ("Departamento", m.department or "Todos"),
            ),
            summary=_summary(m),
            tables=_metric_tables(m),
            footnote=(
                "MTTR: promedio de horas entre el registro y la resolución. FCR: resueltos por soporte sin escalar ni "
                "reabrir. Deflexión: resueltos por autoservicio. SLA según las reglas de negocio del workspace (US08). "
                f"ROI estimado con {m.roi.assumptions.currency} {m.roi.assumptions.cost_per_l1_ticket:.2f} por ticket "
                f"L1, {m.roi.assumptions.cost_per_self_service_ticket:.2f} por autoservicio y "
                f"{m.roi.assumptions.minutes_per_ticket} minutos por ticket."
            ),
        )
        exported = self._exporter.export(document, ExportFormat.PDF)
        self._audit(
            workspace_id, exported_by, "metrics", ExportFormat.PDF, m.total_tickets, m.period,
            {"department": m.department},
        )
        return exported

    # ------------------------------------------------------------------------------------------ apoyo
    @staticmethod
    def _check(name: str, value: str | None, allowed: frozenset[str]) -> str | None:
        clean = (value or "").strip() or None
        if clean is not None and clean not in allowed:
            raise InvalidReportFilterError(f"{name} no válido: usa {', '.join(sorted(allowed))}.")
        return clean

    def _audit(self, workspace_id, exported_by, report, fmt, rows, period: DateRange, extra: dict) -> None:
        if self._events is None:
            return
        self._events.publish(
            ReportExported(
                workspace_id=workspace_id,
                exported_by=exported_by,
                report=report,
                format=fmt.value,
                row_count=rows,
                filters={"start_date": period.start.isoformat(), "end_date": period.end.isoformat(), **extra},
            )
        )


def _summary(m: PerformanceMetrics) -> tuple[tuple[str, str], ...]:
    roi = m.roi
    return (
        ("Tickets registrados", str(m.total_tickets)),
        ("Tickets resueltos", str(m.resolved_tickets)),
        ("Tickets activos del periodo", str(m.open_tickets)),
        ("MTTR", _num(m.mttr_hours, " h")),
        ("FCR (primer contacto)", _pct(m.fcr_rate)),
        ("Tasa de deflexión", _pct(m.deflection_rate)),
        ("Cumplimiento de SLA", _pct(m.sla_compliance_rate)),
        ("Tasa de escalamiento", _pct(m.escalation_rate)),
        ("Tasa de reapertura", _pct(m.reopen_rate)),
        ("CSAT", f"{_num(m.csat_average)} de 5 ({m.csat_responses} respuestas, {_pct(m.satisfaction_rate)} satisfechos)"),
        (
            "Ahorro estimado (ROI)",
            f"{roi.assumptions.currency} {roi.estimated_savings:,.2f} · {roi.hours_saved} h liberadas · "
            f"{roi.deflected_tickets} tickets desviados",
        ),
    )


def _metric_tables(m: PerformanceMetrics) -> tuple[ReportTable, ...]:
    def counts(title: str, label: str, counter: dict[str, int]) -> ReportTable:
        total = sum(counter.values()) or 1
        return ReportTable(
            title=title,
            columns=(label, "Tickets", "%"),
            rows=[(k, v, f"{v * 100 / total:.1f} %") for k, v in counter.items()],
            pdf_widths=(3, 1, 1),
        )

    # Serie semanal para que el PDF sea legible aunque el periodo sea largo
    weeks: dict[str, list[int]] = {}
    for point in m.trend:
        day = date.fromisoformat(point["date"])
        week_start = (day - timedelta(days=day.weekday())).isoformat()
        acc = weeks.setdefault(week_start, [0, 0])
        acc[0] += point["created"]
        acc[1] += point["resolved"]
    return (
        counts("Tickets por categoría", "Categoría", m.by_category),
        counts("Tickets por prioridad", "Prioridad", m.by_priority),
        counts("Tickets por estado", "Estado", m.by_status),
        counts("Tickets por departamento", "Departamento", m.by_department),
        ReportTable(
            title="Evolución semanal",
            columns=("Semana (lunes)", "Registrados", "Resueltos"),
            rows=[(week, created, resolved) for week, (created, resolved) in weeks.items()],
            pdf_widths=(2, 1, 1),
        ),
    )
