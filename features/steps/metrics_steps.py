"""Steps BDD para métricas consolidadas y dashboard ejecutivo (TS05, US20, T103/T104/T107)."""
import uuid
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.analytics.domain.metrics import NO_DATA_MESSAGE
from app.helpdesk.domain.enums import ImpactLevel, SupportTier, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.interfaces.rest.dependencies import get_token_provider

FAKE_HASH = "$2b$04$abcdefghijklmnopqrstuuJ8Pn6R6qVqzLqL7vR0Qe2b7r6P9q5Gm"
METRICS_URL = "/api/v1/analytics/metrics"
DAY1 = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


@given("the executive metrics sample dataset in the workspace")
def step_seed_metrics_dataset(context):
    ws_id = context.workspace.id

    def make_collab(dept: str, name: str) -> UserModel:
        u = UserModel(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            full_name=name,
            email=f"{dept.lower()}-{uuid.uuid4().hex[:6]}@met.pe",
            password_hash=FAKE_HASH,
            role=RoleName.COLLABORATOR,
            department=dept,
        )
        context.session.add(u)
        context.session.flush()
        return u

    finanzas = make_collab("Finanzas", "Fiorella")
    ventas = make_collab("Ventas", "Víctor")
    analyst_id = context.users["ANALYST_L1"].id
    repo = SqlAlchemyTicketRepository(context.session)

    def add_ticket(reporter: UserModel, priority: TicketPriority, created: datetime, hours: float | None = None, *, tier=SupportTier.TIER_L1, escalated: bool = False, stars: int | None = None):
        t = Ticket.register(
            workspace_id=ws_id,
            reporter_id=reporter.id,
            title="Incidente métricas",
            description="Prueba métricas",
            impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        t.priority = priority
        t.created_at = created
        t.current_tier = tier
        if hours is not None:
            t.status = TicketStatus.CLOSED
            t.resolved_at = created + timedelta(hours=hours)
        else:
            t.status = TicketStatus.ASSIGNED_L1
            t.assigned_analyst_id = analyst_id
        if escalated:
            t.escalated_at = created + timedelta(hours=1)
        repo.save(t)
        if stars is not None:
            context.session.execute(
                text(
                    "INSERT INTO helpdesk_ticket_ratings (ticket_id, workspace_id, rated_by, stars, outcome, created_at) "
                    "VALUES (:t, :ws, :u, :s, 'CLOSED', :c)"
                ),
                {"t": t.id, "ws": ws_id, "u": reporter.id, "s": stars, "c": t.resolved_at},
            )
        return t

    add_ticket(finanzas, TicketPriority.MEDIUM, DAY1, 4, stars=5)
    add_ticket(ventas, TicketPriority.HIGH, DAY1 + timedelta(days=1), 10, tier=SupportTier.TIER_L2, escalated=True, stars=2)
    add_ticket(finanzas, TicketPriority.LOW, DAY1 + timedelta(days=2), 1, tier=SupportTier.SELF_SERVICE)
    add_ticket(ventas, TicketPriority.CRITICAL, DAY1 + timedelta(days=3))
    add_ticket(finanzas, TicketPriority.MEDIUM, DAY1 - timedelta(days=60), 2)
    context.session.flush()


@when('the "{role}" requests metrics from "{start}" to "{end}"')
def step_get_metrics(context, role: str, start: str, end: str):
    context.response = context.client.get(
        METRICS_URL,
        params={"start_date": start, "end_date": end},
        headers=_headers(context, role),
    )


@when('the "{role}" requests department "{dept}" metrics from "{start}" to "{end}"')
def step_get_metrics_dept(context, role: str, start: str, end: str, dept: str):
    context.response = context.client.get(
        METRICS_URL,
        params={"start_date": start, "end_date": end, "department": dept},
        headers=_headers(context, role),
    )


@when("an unauthenticated client requests metrics")
def step_get_metrics_unauth(context):
    context.response = context.client.get(METRICS_URL)


@then("the metrics KPIs report total {total:d}, resolved {resolved:d}, open {open_t:d}, mttr {mttr:f}, deflection {defl:f}, fcr {fcr:f}, escalation {esc:f}, sla {sla:f}")
def step_assert_kpis(context, total: int, resolved: int, open_t: int, mttr: float, defl: float, fcr: float, esc: float, sla: float):
    body = context.response.json()
    assert body["has_data"] is True and body["message"] is None, body
    k = body["kpis"]
    assert (k["total_tickets"], k["resolved_tickets"], k["open_tickets"], k["mttr_hours"]) == (total, resolved, open_t, mttr), k
    assert (k["deflection_rate"], k["fcr_rate"], k["escalation_rate"], k["sla_compliance_rate"]) == (defl, fcr, esc, sla), k


@then("the metrics CSAT reports average {avg:f}, responses {resp:d}, satisfaction_rate {sat:f}")
def step_assert_csat(context, avg: float, resp: int, sat: float):
    k = context.response.json()["kpis"]
    assert (k["csat_average"], k["csat_responses"], k["satisfaction_rate"]) == (avg, resp, sat), k


@then('the metrics ROI reports deflected {defl:d}, hours_saved {hrs:f}, estimated_savings {sav:f} in "{currency}"')
def step_assert_roi(context, defl: int, hrs: float, sav: float, currency: str):
    roi = context.response.json()["roi"]
    assert (roi["deflected_tickets"], roi["hours_saved"], roi["estimated_savings"], roi["currency"]) == (defl, hrs, sav, currency), roi


@then('the metrics available_departments are "{depts_csv}" and trend has {days:d} days')
def step_assert_depts_and_trend(context, depts_csv: str, days: int):
    body = context.response.json()
    expected = [d.strip() for d in depts_csv.split(",")]
    assert body["available_departments"] == expected, body["available_departments"]
    assert len(body["trend"]) == days, len(body["trend"])


@then('the metrics department is "{dept}" with total {total:d}, resolved {resolved:d}, csat_average {csat:f} and deflection {defl:f}')
def step_assert_dept_metrics(context, dept: str, total: int, resolved: int, csat: float, defl: float):
    body = context.response.json()
    k = body["kpis"]
    assert body["department"] == dept, body
    assert (k["total_tickets"], k["resolved_tickets"], k["csat_average"], k["deflection_rate"]) == (total, resolved, csat, defl), k


@then("the metrics response reports has_data false with empty-period message and null mttr_hours")
def step_assert_empty_metrics(context):
    body = context.response.json()
    assert body["has_data"] is False and body["message"] == NO_DATA_MESSAGE, body
    assert body["kpis"]["mttr_hours"] is None, body
