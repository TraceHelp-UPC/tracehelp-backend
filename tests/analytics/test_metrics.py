"""Pruebas del endpoint de métricas consolidadas (TS05, US20, T103)."""
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from app.analytics.domain.exceptions import InvalidDateRangeError
from app.analytics.domain.metrics import (
    NO_DATA_MESSAGE,
    DateRange,
    PerformanceMetricsCalculator,
    RoiAssumptions,
    TicketFact,
)
from app.helpdesk.domain.enums import ImpactLevel, SupportTier, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel, WorkspaceModel
from tests.conftest import FAKE_HASH

URL = "/api/v1/analytics/metrics"
DAY1 = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)
SLA = {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72}


# --- Dominio (unitarias) ------------------------------------------------------------------------------------


def test_date_range_validates_order_and_length_and_defaults_to_30_days():
    with pytest.raises(InvalidDateRangeError, match="posterior"):
        DateRange(date(2026, 11, 10), date(2026, 11, 1))
    with pytest.raises(InvalidDateRangeError, match="366"):
        DateRange(date(2025, 1, 1), date(2026, 1, 2))
    today = date(2026, 11, 27)
    default = DateRange.resolve(None, None, today=today)
    assert (default.start, default.end, default.days) == (date(2026, 10, 29), today, 30)
    assert DateRange.resolve(date(2026, 11, 1), None, today=today).end == date(2026, 11, 27)
    assert DateRange.resolve(None, date(2026, 11, 5), today=today).start == date(2026, 10, 7)
    period = DateRange(date(2026, 11, 1), date(2026, 11, 1))
    assert period.contains(datetime(2026, 11, 1, 23, 59, tzinfo=UTC))
    assert not period.contains(datetime(2026, 11, 2, 0, 0, tzinfo=UTC))


def _fact(hours_to_resolve=None, *, priority="MEDIUM", tier="TIER_L1", escalated=False, reopened=False, status=None, dept="Finanzas", created=DAY1):
    resolved = created + timedelta(hours=hours_to_resolve) if hours_to_resolve is not None else None
    return TicketFact(
        id=uuid.uuid4(), created_at=created, resolved_at=resolved,
        status=status or ("CLOSED" if resolved else "ASSIGNED_L1"), priority=priority, category="Red/VPN",
        department=dept, current_tier=tier, escalated=escalated, reopened=reopened,
    )


def test_calculator_computes_every_kpi():
    period = DateRange(date(2026, 11, 1), date(2026, 11, 30))
    facts = [
        _fact(4),  # L1 en primer contacto, dentro de SLA
        _fact(10, priority="HIGH", tier="TIER_L2", escalated=True),  # escalado y fuera de SLA (8 h)
        _fact(1, priority="LOW", tier="SELF_SERVICE"),  # desviado por autoservicio
        _fact(None, priority="CRITICAL", reopened=True),  # sigue abierto y fue reabierto
        _fact(2, created=datetime(2026, 9, 1, tzinfo=UTC)),  # fuera del periodo
    ]
    m = PerformanceMetricsCalculator(SLA, RoiAssumptions()).compute(period, facts, [5, 2])
    assert (m.total_tickets, m.resolved_tickets, m.open_tickets) == (4, 3, 1)
    assert m.mttr_hours == 5.0
    assert (m.deflection_rate, m.fcr_rate, m.escalation_rate, m.reopen_rate) == (33.3, 50.0, 25.0, 25.0)
    assert m.sla_compliance_rate == 66.7
    assert (m.csat_average, m.csat_responses, m.satisfaction_rate) == (3.5, 2, 50.0)
    assert (m.roi.deflected_tickets, m.roi.estimated_savings, m.roi.hours_saved) == (1, 20.0, 0.3)
    assert m.by_priority == {"MEDIUM": 1, "HIGH": 1, "LOW": 1, "CRITICAL": 1}
    assert len(m.trend) == 30 and m.trend[9] == {"date": "2026-11-10", "created": 4, "resolved": 3}
    assert m.has_data and m.message is None


def test_calculator_without_data_reports_message_and_null_rates():
    m = PerformanceMetricsCalculator(SLA).compute(DateRange(date(2026, 1, 1), date(2026, 1, 7)), [], [])
    assert not m.has_data and m.message == NO_DATA_MESSAGE
    assert m.mttr_hours is None and m.fcr_rate is None and m.csat_average is None


# --- API (integración) ---------------------------------------------------------------------------------------


@pytest.fixture()
def metrics_env(db_session, auth_headers):
    workspace = WorkspaceModel(id=uuid.uuid4(), name="Empresa Métricas", subdomain=f"met-{uuid.uuid4().hex[:6]}")
    db_session.add(workspace)
    db_session.flush()

    def user(role, dept, name):
        model = UserModel(
            id=uuid.uuid4(), workspace_id=workspace.id, full_name=name, email=f"{uuid.uuid4().hex[:8]}@met.pe",
            password_hash=FAKE_HASH, role=role, department=dept,
        )
        db_session.add(model)
        db_session.flush()
        return model

    finanzas = user(RoleName.COLLABORATOR, "Finanzas", "Fiorella")
    ventas = user(RoleName.COLLABORATOR, "Ventas", "Víctor")
    leader = user(RoleName.IT_LEADER, "Gerencia de TI", "Roberto")
    analyst = user(RoleName.ANALYST_L1, "Mesa de Ayuda", "Karim")
    repo = SqlAlchemyTicketRepository(db_session)

    def ticket(reporter, priority, created, hours=None, *, tier=SupportTier.TIER_L1, escalated=False, stars=None):
        t = Ticket.register(
            workspace_id=workspace.id, reporter_id=reporter.id, title="Incidente", description="x",
            impact_level=ImpactLevel.MEDIUM,
        )
        t.priority, t.created_at, t.current_tier = priority, created, tier
        if hours is not None:
            t.status, t.resolved_at = TicketStatus.CLOSED, created + timedelta(hours=hours)
        else:
            t.status, t.assigned_analyst_id = TicketStatus.ASSIGNED_L1, analyst.id
        if escalated:
            t.escalated_at = created + timedelta(hours=1)
        repo.save(t)
        if stars is not None:
            db_session.execute(
                text(
                    "INSERT INTO helpdesk_ticket_ratings (ticket_id, workspace_id, rated_by, stars, outcome, created_at) "
                    "VALUES (:t, :ws, :u, :s, 'CLOSED', :c)"
                ),
                {"t": t.id, "ws": workspace.id, "u": reporter.id, "s": stars, "c": t.resolved_at},
            )
        return t

    ticket(finanzas, TicketPriority.MEDIUM, DAY1, 4, stars=5)
    ticket(ventas, TicketPriority.HIGH, DAY1 + timedelta(days=1), 10, tier=SupportTier.TIER_L2, escalated=True, stars=2)
    ticket(finanzas, TicketPriority.LOW, DAY1 + timedelta(days=2), 1, tier=SupportTier.SELF_SERVICE)
    ticket(ventas, TicketPriority.CRITICAL, DAY1 + timedelta(days=3))
    ticket(finanzas, TicketPriority.MEDIUM, DAY1 - timedelta(days=60), 2)  # fuera del periodo
    db_session.flush()
    return {
        "leader": auth_headers(db_session, leader),
        "analyst": auth_headers(db_session, analyst),
    }


PERIOD = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


def test_leader_gets_consolidated_metrics(api_client, metrics_env):
    response = api_client.get(URL, params=PERIOD, headers=metrics_env["leader"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period"] == {"start_date": "2026-11-01", "end_date": "2026-11-30", "days": 30}
    assert body["has_data"] is True and body["message"] is None
    k = body["kpis"]
    assert (k["total_tickets"], k["resolved_tickets"], k["open_tickets"], k["mttr_hours"]) == (4, 3, 1, 5.0)
    assert (k["deflection_rate"], k["fcr_rate"], k["escalation_rate"], k["sla_compliance_rate"]) == (33.3, 50.0, 25.0, 66.7)
    assert (k["csat_average"], k["csat_responses"], k["satisfaction_rate"]) == (3.5, 2, 50.0)
    assert body["roi"] == {
        "deflected_tickets": 1, "hours_saved": 0.3, "estimated_savings": 20.0, "currency": "USD",
        "assumptions": {"cost_per_l1_ticket": 22.0, "cost_per_self_service_ticket": 2.0, "minutes_per_ticket": 20},
    }
    assert {i["key"]: i["count"] for i in body["breakdown"]["by_department"]} == {"Finanzas": 2, "Ventas": 2}
    assert len(body["trend"]) == 30
    assert body["available_departments"] == ["Finanzas", "Ventas"]


def test_department_filter_returns_only_its_indicators(api_client, metrics_env):
    body = api_client.get(URL, params={**PERIOD, "department": "finanzas"}, headers=metrics_env["leader"]).json()
    k = body["kpis"]
    assert body["department"] == "finanzas"
    assert (k["total_tickets"], k["resolved_tickets"], k["csat_average"], k["deflection_rate"]) == (2, 2, 5.0, 50.0)


def test_period_without_data_reports_it(api_client, metrics_env):
    body = api_client.get(URL, params={"start_date": "2025-01-01", "end_date": "2025-01-31"}, headers=metrics_env["leader"]).json()
    assert body["has_data"] is False and body["message"] == NO_DATA_MESSAGE
    assert body["kpis"]["mttr_hours"] is None


def test_metrics_validation_and_permissions(api_client, metrics_env):
    leader = metrics_env["leader"]
    inverted = api_client.get(URL, params={"start_date": "2026-11-30", "end_date": "2026-11-01"}, headers=leader)
    assert inverted.status_code == 400
    assert inverted.json()["type"] == "urn:tracehelp:problems:invalid-date-range"
    too_long = api_client.get(URL, params={"start_date": "2025-01-01", "end_date": "2026-11-01"}, headers=leader)
    assert too_long.status_code == 400
    assert api_client.get(URL, params={"start_date": "01/11/2026"}, headers=leader).status_code == 422
    assert api_client.get(URL, headers=metrics_env["analyst"]).status_code == 403
    assert api_client.get(URL).status_code == 401
    assert api_client.get(URL, headers=leader).status_code == 200  # sin fechas: últimos 30 días
