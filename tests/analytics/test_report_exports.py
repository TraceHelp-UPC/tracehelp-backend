"""Pruebas de la exportación de reportes CSV de tickets y PDF de indicadores (US23, T108)."""
import base64
import csv
import io
from datetime import date

import pytest
from sqlalchemy import text

from app.analytics.application import report_export_service
from app.analytics.application.report_export_service import TICKET_CSV_COLUMNS, ReportExportService, _metric_tables
from app.analytics.domain.exceptions import InvalidReportFilterError
from app.analytics.domain.metrics import DateRange, PerformanceMetricsCalculator
from app.shared.infrastructure.csv_safety import UTF8_BOM
from tests.analytics.test_metrics import PERIOD, SLA, _fact, metrics_env  # noqa: F401 - fixture compartido

TICKETS = "/api/v1/analytics/exports/tickets.csv"
METRICS = "/api/v1/analytics/exports/metrics.pdf"


def _csv(content: bytes) -> list[dict]:
    decoded = content.decode("utf-8")
    assert decoded.startswith(UTF8_BOM)
    return list(csv.DictReader(io.StringIO(decoded.removeprefix(UTF8_BOM))))


def _exports(db_session, report):
    return db_session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE event_type = 'ReportExported' AND detail->>'report' = :r"),
        {"r": report},
    ).scalars().all()


# --- Unitarias ------------------------------------------------------------------------------------------------


def test_filters_are_validated_against_the_helpdesk_catalog():
    assert ReportExportService._check("priority", " HIGH ", report_export_service.TICKET_PRIORITIES) == "HIGH"
    assert ReportExportService._check("category", "", report_export_service.TICKET_CATEGORIES) is None
    with pytest.raises(InvalidReportFilterError, match="CRITICAL"):
        ReportExportService._check("priority", "URGENTE", report_export_service.TICKET_PRIORITIES)


def test_pdf_tables_group_the_trend_by_week():
    period = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    metrics = PerformanceMetricsCalculator(SLA).compute(period, [_fact(4), _fact(10, priority="HIGH")], [])
    tables = _metric_tables(metrics)
    assert [t.title for t in tables] == [
        "Tickets por categoría", "Tickets por prioridad", "Tickets por estado", "Tickets por departamento", "Evolución semanal",
    ]
    weekly = tables[-1].rows
    # 1 nov 2026 es domingo (semana del 26 oct) y el 30 es lunes (semana propia): 6 semanas
    assert len(weekly) == 6 and weekly[0][0] == "2026-10-26" and sum(r[1] for r in weekly) == 2
    assert tables[1].rows[0][2] == "50.0 %"


# --- tickets.csv ----------------------------------------------------------------------------------------------


def test_tickets_csv_has_detail_columns_sla_and_rating(api_client, db_session, metrics_env):
    response = api_client.get(TICKETS, params=PERIOD, headers=metrics_env["leader"])
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="tickets-' in response.headers["content-disposition"]
    rows = _csv(response.content)
    assert tuple(rows[0].keys()) == TICKET_CSV_COLUMNS
    assert len(rows) == 4 and [r["created_at"] for r in rows] == sorted(r["created_at"] for r in rows)
    by_priority = {r["priority"]: r for r in rows}
    assert by_priority["MEDIUM"]["resolution_hours"] == "4.0" and by_priority["MEDIUM"]["sla_met"] == "true"
    assert by_priority["HIGH"]["sla_met"] == "false" and by_priority["HIGH"]["rating_stars"] == "2"
    assert by_priority["CRITICAL"]["resolved_at"] == "" and by_priority["CRITICAL"]["assigned_analyst_name"] == "Karim"
    assert {r["department"] for r in rows} == {"Finanzas", "Ventas"}

    [detail] = _exports(db_session, "tickets")
    assert detail["format"] == "csv" and detail["row_count"] == 4 and detail["filters"]["start_date"] == "2026-11-01"


def test_tickets_csv_filters_and_neutralizes_formulas(api_client, db_session, metrics_env):
    db_session.execute(text("UPDATE helpdesk_tickets SET title = '=HYPERLINK(\"http://x\")' WHERE priority = 'HIGH'"))
    rows = _csv(api_client.get(TICKETS, params={**PERIOD, "priority": "HIGH"}, headers=metrics_env["leader"]).content)
    assert len(rows) == 1 and rows[0]["title"].startswith("'=HYPERLINK")
    dept = _csv(api_client.get(TICKETS, params={**PERIOD, "department": "ventas"}, headers=metrics_env["leader"]).content)
    assert {r["department"] for r in dept} == {"Ventas"}
    closed = _csv(api_client.get(TICKETS, params={**PERIOD, "status": "CLOSED", "category": None}, headers=metrics_env["leader"]).content)
    assert len(closed) == 3


def test_tickets_csv_errors(api_client, monkeypatch, metrics_env):
    leader = metrics_env["leader"]
    empty = api_client.get(TICKETS, params={"start_date": "2025-01-01", "end_date": "2025-01-31"}, headers=leader)
    assert empty.status_code == 404 and empty.json()["type"] == "urn:tracehelp:problems:no-data"
    bad = api_client.get(TICKETS, params={**PERIOD, "status": "PERDIDO"}, headers=leader)
    assert bad.status_code == 400 and bad.json()["type"] == "urn:tracehelp:problems:invalid-report-filter"
    inverted = api_client.get(TICKETS, params={"start_date": "2026-11-30", "end_date": "2026-11-01"}, headers=leader)
    assert inverted.status_code == 400
    assert api_client.get(TICKETS, headers=metrics_env["analyst"]).status_code == 403
    monkeypatch.setattr(report_export_service, "MAX_TICKET_EXPORT_ROWS", 2)
    too_many = api_client.get(TICKETS, params=PERIOD, headers=leader)
    assert too_many.status_code == 400 and too_many.json()["type"] == "urn:tracehelp:problems:export-too-large"


# --- metrics.pdf ----------------------------------------------------------------------------------------------


def test_metrics_pdf_and_base64_variant(api_client, db_session, metrics_env):
    response = api_client.get(METRICS, params=PERIOD, headers=metrics_env["leader"])
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF") and 'filename="metricas-' in response.headers["content-disposition"]

    as_json = api_client.get(METRICS, params={**PERIOD, "department": "Finanzas", "as_base64": "true"}, headers=metrics_env["leader"])
    body = as_json.json()
    assert body["file_name"].endswith(".pdf") and base64.b64decode(body["content_base64"]).startswith(b"%PDF")
    details = _exports(db_session, "metrics")
    assert len(details) == 2 and {d["filters"]["department"] for d in details} == {None, "Finanzas"}


def test_metrics_pdf_without_data_and_permissions(api_client, metrics_env):
    empty = api_client.get(METRICS, params={"start_date": "2025-01-01", "end_date": "2025-01-31"}, headers=metrics_env["leader"])
    assert empty.status_code == 404 and empty.json()["type"] == "urn:tracehelp:problems:no-data"
    assert api_client.get(METRICS, headers=metrics_env["analyst"]).status_code == 403
    assert api_client.get(METRICS).status_code == 401


def test_openapi_documents_export_routes(api_client):
    paths = api_client.get("/openapi.json").json()["paths"]
    assert "404" in paths["/api/v1/analytics/exports/tickets.csv"]["get"]["responses"]
    assert "404" in paths["/api/v1/analytics/exports/metrics.pdf"]["get"]["responses"]
