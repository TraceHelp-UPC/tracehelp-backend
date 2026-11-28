"""Pruebas de la exportación CSV/PDF de la bitácora de auditoría (US21, T97)."""
import base64
import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.analytics.application.audit_log_service import AUDIT_CSV_COLUMNS, MAX_AUDIT_EXPORT_ROWS, AuditLogService
from app.analytics.application.reporting import ReportDocument, ReportTable
from app.analytics.domain.audit_entry import AuditEntry
from app.analytics.domain.events import ReportExported
from app.analytics.domain.exceptions import ExportTooLargeError, NoDataError
from app.analytics.domain.export_format import ExportFormat
from app.analytics.domain.repositories import AuditLogFilter, IAuditLogRepository
from app.analytics.infrastructure.persistence.audit_log_repository import SqlAlchemyAuditLogRepository
from app.analytics.infrastructure.reporting.pdf_csv_report_exporter import PdfCsvReportExporter, format_pdf_value
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel, WorkspaceModel
from app.shared.infrastructure.csv_safety import UTF8_BOM, build_csv, sanitize_cell
from tests.conftest import FAKE_HASH

EXPORT_URL = "/api/v1/audit/logs/export"
START = datetime(2026, 11, 1, 8, 0, tzinfo=UTC)


def _read_csv(content: bytes) -> list[dict]:
    text_content = content.decode("utf-8")
    assert text_content.startswith(UTF8_BOM)
    return list(csv.DictReader(io.StringIO(text_content.removeprefix(UTF8_BOM))))


# --- csv_safety (unitarias) ---------------------------------------------------------------------------------


@pytest.mark.parametrize("payload", ["=1+1", "+SUM(A1)", "-2+3", "@cmd", "\tinyección", "\rretorno", '=HYPERLINK("x")'])
def test_sanitize_cell_neutralizes_formula_prefixes(payload):
    assert sanitize_cell(payload) == "'" + payload


def test_sanitize_cell_keeps_numbers_dates_and_plain_text():
    when = datetime(2026, 11, 20, 13, 0, tzinfo=UTC)
    assert sanitize_cell(-5) == -5
    assert sanitize_cell(3.5) == 3.5
    assert sanitize_cell(None) == ""
    assert sanitize_cell(True) == "true"
    assert sanitize_cell(when) == when.isoformat()
    assert sanitize_cell("VPN caída") == "VPN caída"
    assert sanitize_cell(ExportFormat.PDF) == "pdf"


def test_build_csv_writes_bom_header_and_quotes_commas():
    content = build_csv(("titulo", "total"), [("Hola, mundo", 2), ("=malicioso", -1)])
    rows = _read_csv(content)
    assert rows == [{"titulo": "Hola, mundo", "total": "2"}, {"titulo": "'=malicioso", "total": "-1"}]


# --- Adaptador PDF/CSV (unitarias) ------------------------------------------------------------------------


def test_pdf_exporter_builds_valid_pdf_with_markup_and_non_latin_text():
    document = ReportDocument(
        title="Reporte <b>de prueba</b>",
        file_stem="prueba",
        tables=(ReportTable(columns=("Texto", "Fecha"), rows=[("Flecha → y emoji 🚀 & <i>", START)], title="Tabla"),),
        filters=(("Desde", "2026-11-01"),),
        summary=(("Total", "1"),),
        footnote="Nota final",
    )
    exported = PdfCsvReportExporter().export(document, ExportFormat.PDF)
    assert exported.content.startswith(b"%PDF")
    assert exported.media_type == "application/pdf"
    assert exported.file_name.startswith("prueba-") and exported.file_name.endswith(".pdf")
    assert exported.data_url.startswith("data:application/pdf;base64,")


def test_pdf_exporter_handles_empty_tables_and_csv_uses_first_table():
    document = ReportDocument(title="Vacío", file_stem="vacio", tables=(ReportTable(columns=("a", "b"), rows=[]),))
    assert PdfCsvReportExporter().export(document, ExportFormat.PDF).content.startswith(b"%PDF")
    csv_file = PdfCsvReportExporter().export(document, ExportFormat.CSV)
    assert csv_file.media_type == "text/csv; charset=utf-8"
    assert csv_file.content.decode("utf-8") == UTF8_BOM + "a,b\r\n"


def test_format_pdf_value_is_human_readable():
    assert format_pdf_value(None) == "-"
    assert format_pdf_value(True) == "Sí"
    assert format_pdf_value(0.756) == "0.76"
    assert format_pdf_value(START) == "2026-11-01 08:00 UTC"


# --- Servicio (unitarias con repositorio en memoria) ---------------------------------------------------------


class _Repo(IAuditLogRepository):
    def __init__(self, entries):
        self.entries = entries

    def append(self, entry):  # pragma: no cover - no se usa
        raise NotImplementedError

    def query(self, criteria, *, offset=0, limit=20):  # pragma: no cover - no se usa
        raise NotImplementedError

    def list_for_export(self, criteria, *, limit):
        total = len(self.entries)
        return ([], total) if total == 0 or total > limit else (list(self.entries), total)

    def find_by_id(self, workspace_id, entry_id):  # pragma: no cover
        return None

    def find_previous(self, workspace_id, seq):  # pragma: no cover
        return None

    def list_for_ticket(self, workspace_id, ticket_id):  # pragma: no cover
        return []


class _Bus:
    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(event)


def _entry(workspace_id, actor_id=None, minutes=0):
    return AuditEntry.record(
        workspace_id=workspace_id,
        event_type="TicketRegistered",
        actor_id=actor_id,
        entity_type="ticket",
        detail={"has_evidence": False},
        occurred_at=START + timedelta(minutes=minutes),
    )


def test_service_export_raises_no_data_and_too_large():
    ws = uuid.uuid4()
    service = AuditLogService(repository=_Repo([]), exporter=PdfCsvReportExporter())
    with pytest.raises(NoDataError):
        service.export(AuditLogFilter(workspace_id=ws), ExportFormat.CSV, exported_by=uuid.uuid4())

    too_many = [_entry(ws, minutes=i) for i in range(MAX_AUDIT_EXPORT_ROWS[ExportFormat.PDF] + 1)]
    service = AuditLogService(repository=_Repo(too_many), exporter=PdfCsvReportExporter())
    with pytest.raises(ExportTooLargeError, match="2000"):
        service.export(AuditLogFilter(workspace_id=ws), ExportFormat.PDF, exported_by=uuid.uuid4())


def test_service_export_csv_has_all_columns_actor_names_and_publishes_report_exported():
    ws, actor, leader = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    bus = _Bus()
    service = AuditLogService(
        repository=_Repo([_entry(ws, actor, 0), _entry(ws, None, 1)]),
        user_names=lambda ids: {actor: "Karim Ramírez"},
        exporter=PdfCsvReportExporter(),
        events=bus,
    )
    exported = service.export(AuditLogFilter(workspace_id=ws, event_type="TicketRegistered"), ExportFormat.CSV, exported_by=leader)
    rows = _read_csv(exported.content)
    assert tuple(rows[0].keys()) == AUDIT_CSV_COLUMNS
    assert [r["actor_name"] for r in rows] == ["Karim Ramírez", "Sistema"]
    assert all(r["hash_valid"] == "true" for r in rows)
    assert rows[0]["detail"] == '{"has_evidence": false}'

    [event] = bus.events
    assert isinstance(event, ReportExported)
    assert (event.report, event.format, event.row_count, event.exported_by) == ("audit_log", "csv", 2, leader)
    assert event.filters["event_type"] == "TicketRegistered"


def test_service_export_requires_exporter():
    with pytest.raises(RuntimeError):
        AuditLogService(repository=_Repo([])).export(
            AuditLogFilter(workspace_id=uuid.uuid4()), ExportFormat.CSV, exported_by=uuid.uuid4()
        )


# --- API (integración) -------------------------------------------------------------------------------------


@pytest.fixture()
def export_setup(db_session, auth_headers):
    workspace = WorkspaceModel(id=uuid.uuid4(), name="Empresa Export", subdomain=f"exp-{uuid.uuid4().hex[:6]}")
    db_session.add(workspace)
    db_session.flush()

    def user(name, role):
        model = UserModel(
            id=uuid.uuid4(), workspace_id=workspace.id, full_name=name,
            email=f"{uuid.uuid4().hex[:8]}@export.pe", password_hash=FAKE_HASH, role=role, department="TI",
        )
        db_session.add(model)
        db_session.flush()
        return model

    leader = user("Líder Export", RoleName.IT_LEADER)
    analyst = user("=HYPERLINK(\"http://malo\")", RoleName.ANALYST_L1)
    repo = SqlAlchemyAuditLogRepository(db_session)
    for i in range(3):
        repo.append(_entry(workspace.id, analyst.id, i))
    repo.append(
        AuditEntry.record(
            workspace_id=workspace.id, event_type="UserAuthenticated", actor_id=leader.id, entity_type="user",
            occurred_at=START + timedelta(days=5),
        )
    )
    return {
        "workspace": workspace,
        "leader": leader,
        "analyst": analyst,
        "headers": {"leader": auth_headers(db_session, leader), "analyst": auth_headers(db_session, analyst)},
    }


def test_leader_downloads_filtered_csv_in_chronological_order(api_client, db_session, export_setup):
    response = api_client.get(
        EXPORT_URL,
        params={"format": "csv", "event_type": "TicketRegistered", "to_date": "2026-11-02T00:00:00Z"},
        headers=export_setup["headers"]["leader"],
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="bitacora-auditoria-') and disposition.endswith('.csv"')

    rows = _read_csv(response.content)
    assert len(rows) == 3
    assert [int(r["seq"]) for r in rows] == sorted(int(r["seq"]) for r in rows)
    # El nombre con fórmula se neutraliza con apóstrofo (inyección CSV)
    assert all(r["actor_name"].startswith("'=HYPERLINK") for r in rows)
    assert all(r["hash_valid"] == "true" for r in rows)

    # La descarga queda en la bitácora sin el contenido del archivo
    exported = db_session.execute(
        text("SELECT actor_id, detail FROM analytics_audit_log WHERE workspace_id = :ws AND event_type = 'ReportExported'"),
        {"ws": export_setup["workspace"].id},
    ).one()
    assert exported.actor_id == export_setup["leader"].id
    assert exported.detail["report"] == "audit_log" and exported.detail["row_count"] == 3
    assert exported.detail["filters"]["event_type"] == "TicketRegistered"


def test_leader_downloads_pdf_and_base64_variant(api_client, export_setup):
    headers = export_setup["headers"]["leader"]
    pdf = api_client.get(EXPORT_URL, params={"format": "pdf"}, headers=headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    as_json = api_client.get(EXPORT_URL, params={"format": "csv", "as_base64": "true"}, headers=headers)
    assert as_json.status_code == 200, as_json.text
    body = as_json.json()
    assert body["file_name"].endswith(".csv")
    assert body["data_url"].startswith("data:text/csv;base64,")
    decoded = base64.b64decode(body["content_base64"])
    assert body["size_bytes"] == len(decoded)
    assert len(_read_csv(decoded)) >= 4


def test_export_marks_tampered_rows(api_client, db_session, export_setup):
    db_session.execute(
        text(
            "UPDATE analytics_audit_log SET detail = '{\"has_evidence\": true}'::jsonb "
            "WHERE workspace_id = :ws AND event_type = 'TicketRegistered'"
        ),
        {"ws": export_setup["workspace"].id},
    )
    response = api_client.get(
        EXPORT_URL, params={"event_type": "TicketRegistered"}, headers=export_setup["headers"]["leader"]
    )
    assert {r["hash_valid"] for r in _read_csv(response.content)} == {"false"}


def test_export_without_rows_returns_404_no_data(api_client, export_setup):
    response = api_client.get(
        EXPORT_URL, params={"from_date": "2030-01-01T00:00:00Z"}, headers=export_setup["headers"]["leader"]
    )
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"] == "urn:tracehelp:problems:no-data"
    assert "no se generó el archivo" in body["detail"]


def test_export_validates_permission_format_and_dates(api_client, export_setup):
    leader = export_setup["headers"]["leader"]
    assert api_client.get(EXPORT_URL, headers=export_setup["headers"]["analyst"]).status_code == 403
    assert api_client.get(EXPORT_URL).status_code == 401
    assert api_client.get(EXPORT_URL, params={"format": "xlsx"}, headers=leader).status_code == 422
    inverted = api_client.get(
        EXPORT_URL, params={"from_date": "2026-11-10", "to_date": "2026-11-01"}, headers=leader
    )
    assert inverted.status_code == 400
    assert inverted.json()["type"] == "urn:tracehelp:problems:invalid-date-range"


def test_export_is_isolated_by_workspace(api_client, db_session, export_setup):
    other = WorkspaceModel(id=uuid.uuid4(), name="Otra", subdomain=f"otra-{uuid.uuid4().hex[:6]}")
    db_session.add(other)
    db_session.flush()
    SqlAlchemyAuditLogRepository(db_session).append(_entry(other.id))
    response = api_client.get(EXPORT_URL, headers=export_setup["headers"]["leader"])
    assert response.status_code == 200
    assert len(_read_csv(response.content)) == 4


def test_export_too_large_is_400(api_client, monkeypatch, export_setup):
    monkeypatch.setitem(MAX_AUDIT_EXPORT_ROWS, ExportFormat.CSV, 2)
    response = api_client.get(EXPORT_URL, headers=export_setup["headers"]["leader"])
    assert response.status_code == 400
    assert response.json()["type"] == "urn:tracehelp:problems:export-too-large"


def test_openapi_documents_export_route(api_client):
    spec = api_client.get("/openapi.json").json()
    operation = spec["paths"]["/api/v1/audit/logs/export"]["get"]
    assert {"200", "400", "403", "404", "422"} <= set(operation["responses"])
    assert {p["name"] for p in operation["parameters"]} >= {"format", "as_base64", "from_date", "to_date", "event_type"}
