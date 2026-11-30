"""Steps BDD para exportación de reportes CSV de tickets y PDF de indicadores (US23, T108/T110)."""
import base64
import csv
import io
from urllib.parse import parse_qsl

from behave import given, then, when
from sqlalchemy import text

from app.analytics.application import report_export_service
from app.analytics.application.report_export_service import TICKET_CSV_COLUMNS
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.interfaces.rest.dependencies import get_token_provider
from app.shared.infrastructure.csv_safety import UTF8_BOM

TICKETS_CSV_URL = "/api/v1/analytics/exports/tickets.csv"
METRICS_PDF_URL = "/api/v1/analytics/exports/metrics.pdf"


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


def _read_csv(content: bytes) -> list[dict]:
    decoded = content.decode("utf-8")
    assert decoded.startswith(UTF8_BOM), "El CSV debe comenzar con UTF-8 BOM"
    return list(csv.DictReader(io.StringIO(decoded.removeprefix(UTF8_BOM))))


@given('the HIGH priority metrics ticket has formula title "{title}"')
def step_set_formula_title(context, title: str):
    context.session.execute(
        text("UPDATE helpdesk_tickets SET title = :t WHERE workspace_id = :ws AND priority = 'HIGH'"),
        {"t": title, "ws": context.workspace.id},
    )
    context.session.flush()


@when('the "{role}" exports tickets CSV from "{start}" to "{end}"')
def step_export_tickets_csv(context, role: str, start: str, end: str):
    context.response = context.client.get(
        TICKETS_CSV_URL,
        params={"start_date": start, "end_date": end},
        headers=_headers(context, role),
    )


@when('the "{role}" exports filtered tickets CSV from "{start}" to "{end}" with "{query}"')
def step_export_tickets_csv_filtered(context, role: str, start: str, end: str, query: str):
    params = {"start_date": start, "end_date": end}
    for k, v in parse_qsl(query, keep_blank_values=True):
        params[k] = v
    context.response = context.client.get(TICKETS_CSV_URL, params=params, headers=_headers(context, role))


@when('the "{role}" exports tickets CSV from "{start}" to "{end}" with ticket row cap {cap:d}')
def step_export_tickets_csv_capped(context, role: str, start: str, end: str, cap: int):
    prev = report_export_service.MAX_TICKET_EXPORT_ROWS
    report_export_service.MAX_TICKET_EXPORT_ROWS = cap
    try:
        context.response = context.client.get(
            TICKETS_CSV_URL,
            params={"start_date": start, "end_date": end},
            headers=_headers(context, role),
        )
    finally:
        report_export_service.MAX_TICKET_EXPORT_ROWS = prev


@when('the "{role}" exports metrics PDF from "{start}" to "{end}"')
def step_export_metrics_pdf(context, role: str, start: str, end: str):
    context.response = context.client.get(
        METRICS_PDF_URL,
        params={"start_date": start, "end_date": end},
        headers=_headers(context, role),
    )


@when('the "{role}" exports metrics PDF as Base64 from "{start}" to "{end}" for department "{dept}"')
def step_export_metrics_pdf_base64(context, role: str, start: str, end: str, dept: str):
    context.response = context.client.get(
        METRICS_PDF_URL,
        params={"start_date": start, "end_date": end, "department": dept, "as_base64": "true"},
        headers=_headers(context, role),
    )


@when("an unauthenticated client exports metrics PDF")
def step_export_metrics_pdf_unauth(context):
    context.response = context.client.get(METRICS_PDF_URL)


@then("the tickets CSV attachment has {expected:d} chronological rows with exact schema, SLA, and ratings")
def step_assert_tickets_csv_schema(context, expected: int):
    assert context.response.headers["content-type"].startswith("text/csv")
    assert 'filename="tickets-' in context.response.headers["content-disposition"]
    rows = _read_csv(context.response.content)
    assert len(rows) == expected, rows
    assert tuple(rows[0].keys()) == TICKET_CSV_COLUMNS
    assert [r["created_at"] for r in rows] == sorted(r["created_at"] for r in rows)
    by_p = {r["priority"]: r for r in rows}
    assert by_p["MEDIUM"]["resolution_hours"] == "4.0" and by_p["MEDIUM"]["sla_met"] == "true", by_p["MEDIUM"]
    assert by_p["HIGH"]["sla_met"] == "false" and by_p["HIGH"]["rating_stars"] == "2", by_p["HIGH"]
    assert by_p["CRITICAL"]["resolved_at"] == "", by_p["CRITICAL"]


@then('the export audit log records report "{report}", format "{fmt}" and row_count {row_count:d}')
def step_assert_report_export_audit(context, report: str, fmt: str, row_count: int):
    row = context.session.execute(
        text(
            "SELECT detail FROM analytics_audit_log "
            "WHERE workspace_id = :ws AND event_type = 'ReportExported' AND detail->>'report' = :r "
            "ORDER BY seq DESC LIMIT 1"
        ),
        {"ws": context.workspace.id, "r": report},
    ).scalar_one()
    assert row["format"] == fmt and row["row_count"] == row_count, row


@then('the filtered tickets CSV has {count:d} row starting with "{prefix}" and no description column')
def step_assert_filtered_formula_csv(context, count: int, prefix: str):
    rows = _read_csv(context.response.content)
    assert len(rows) == count, rows
    assert rows[0]["title"].startswith(prefix), rows[0]
    assert "description" not in rows[0]


@then('all exported tickets CSV rows belong to department "{dept}"')
def step_assert_csv_dept(context, dept: str):
    rows = _read_csv(context.response.content)
    assert rows and {r["department"] for r in rows} == {dept}, rows


@then('the report response is a valid PDF attachment named "{prefix}"')
def step_assert_report_pdf_attachment(context, prefix: str):
    assert context.response.headers["content-type"] == "application/pdf"
    assert f'filename="{prefix}' in context.response.headers["content-disposition"]
    assert context.response.content.startswith(b"%PDF")


@then("the Base64 PDF response decodes to a valid PDF document")
def step_assert_base64_pdf(context):
    body = context.response.json()
    assert body["file_name"].endswith(".pdf"), body
    decoded = base64.b64decode(body["content_base64"])
    assert decoded.startswith(b"%PDF")


@then('the workspace has {count:d} "{report}" ReportExported audit entries')
def step_assert_report_audit_count(context, count: int, report: str):
    actual = context.session.scalar(
        text(
            "SELECT count(*) FROM analytics_audit_log "
            "WHERE workspace_id = :ws AND event_type = 'ReportExported' AND detail->>'report' = :r"
        ),
        {"ws": context.workspace.id, "r": report},
    )
    assert actual == count, actual


@then('the OpenAPI GET "{path}" documents response "{code}"')
def step_assert_openapi_get_resp(context, path: str, code: str):
    op = context.response.json()["paths"][path]["get"]
    assert code in op["responses"], op["responses"].keys()
