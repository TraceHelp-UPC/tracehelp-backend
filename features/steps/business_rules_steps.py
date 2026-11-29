"""Steps BDD para reglas de negocio y SLA por workspace (US08, T66/T68)."""
import json
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache
from app.iam.interfaces.rest.dependencies import get_token_provider

URL = "/api/v1/config/business-rules"


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() == "true"


@given("the workspace settings cache is cleared")
def step_clear_ws_cache(context):
    get_workspace_settings_cache().clear()


@given('a ticket "{title}" with priority "{priority}" created {hours_ago:g} hours ago in "{status}"')
def step_ticket_hours_ago(context, title: str, priority: str, hours_ago: float, status: str):
    if not hasattr(context, "sla_tickets"):
        context.sla_tickets = {}
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=title,
        description="Prueba SLA",
        impact_level=ImpactLevel.LOW,
    )
    ticket.status = TicketStatus(status)
    ticket.priority = TicketPriority(priority)
    ticket.created_at = datetime.now(UTC) - timedelta(hours=hours_ago)
    saved = SqlAlchemyTicketRepository(context.session).save(ticket)
    context.session.flush()
    context.sla_tickets[title] = saved


@when('the "{role}" requests the business rules configuration')
def step_get_business_rules(context, role: str):
    context.response = context.client.get(URL, headers=_headers(context, role))


@when("an unauthenticated client requests the business rules configuration")
def step_get_business_rules_unauth(context):
    context.response = context.client.get(URL)


@when('the "{role}" updates business rules with SLA {crit:d}, {high:d}, {med:d}, {low:d}, auto_assignment {auto}, inactivity {inact:d}, auto_close {close_h:d}')
def step_put_business_rules(context, role: str, crit: int, high: int, med: int, low: int, auto: str, inact: int, close_h: int):
    payload = {
        "sla_hours": {"CRITICAL": crit, "HIGH": high, "MEDIUM": med, "LOW": low},
        "auto_assignment_enabled": _parse_bool(auto),
        "inactivity_release_minutes": inact,
        "auto_close_resolved_hours": close_h,
    }
    context.response = context.client.put(URL, json=payload, headers=_headers(context, role))


@when("the \"{role}\" sends invalid business rules payload '{raw_json}'")
def step_put_invalid_business_rules(context, role: str, raw_json: str):
    payload = json.loads(raw_json)
    context.response = context.client.put(URL, json=payload, headers=_headers(context, role))


@then("the business rules are default with SLA hours CRITICAL {crit:d}, HIGH {high:d}, MEDIUM {med:d}, LOW {low:d}")
def step_assert_default_sla(context, crit: int, high: int, med: int, low: int):
    body = context.response.json()
    assert body["is_default"] is True, body
    assert body["updated_by"] is None, body
    assert body["sla_hours"] == {"CRITICAL": crit, "HIGH": high, "MEDIUM": med, "LOW": low}, body


@then("the business rules policies are auto_assignment {auto}, inactivity_release {inact:d}, auto_close {close_h:d}")
def step_assert_policies(context, auto: str, inact: int, close_h: int):
    body = context.response.json()
    assert body["auto_assignment_enabled"] is _parse_bool(auto), body
    assert body["inactivity_release_minutes"] == inact, body
    assert body["auto_close_resolved_hours"] == close_h, body


@then("the business rules limits include sla_at_risk_ratio {ratio:g}")
def step_assert_limits(context, ratio: float):
    limits = context.response.json()["limits"]
    assert limits["sla_at_risk_ratio"] == ratio, limits
    assert limits["sla_hours"] == {"min": 1, "max": 720}, limits


@then('the business rules response is non-default and updated by "{role}"')
def step_assert_updated_by(context, role: str):
    body = context.response.json()
    assert body["is_default"] is False, body
    assert body["updated_by"] == str(context.users[role].id), body
    assert body["updated_by_name"] == context.users[role].full_name, body


@then("the RAG configuration remains default with no updater")
def step_assert_rag_untouched(context):
    rag = context.client.get("/api/v1/config/rag", headers=_headers(context, "IT_LEADER")).json()
    assert rag["is_default"] is True, rag
    assert rag["updated_by"] is None, rag


@then('the business rules audit log has {count:d} "{event_type}" entry for section "{section}"')
def step_assert_rules_audit(context, count: int, event_type: str, section: str):
    rows = context.session.execute(
        text(
            "SELECT detail->>'section' AS section FROM analytics_audit_log "
            "WHERE workspace_id = :ws AND event_type = :ev AND detail->>'section' = :sec"
        ),
        {"ws": context.workspace.id, "ev": event_type, "sec": section},
    ).all()
    assert len(rows) == count, rows


@then('the SLA queue shows titles in order "{titles_csv}" with first SLA status "{sla_status}"')
def step_assert_sla_queue_status(context, titles_csv: str, sla_status: str):
    expected = [t.strip() for t in titles_csv.split(",")]
    items = context.response.json()["items"]
    assert [i["title"] for i in items] == expected, items
    assert items[0]["sla"]["status"] == sla_status, items[0]


@then('the SLA queue shows titles in order "{titles_csv}" with first SLA hours {hours:d}')
def step_assert_sla_queue_hours(context, titles_csv: str, hours: int):
    expected = [t.strip() for t in titles_csv.split(",")]
    items = context.response.json()["items"]
    assert [i["title"] for i in items] == expected, items
    assert items[0]["sla"]["hours"] == hours, items[0]


@then('the detail of "{title}" for "{role}" shows SLA hours {hours:d} and status "{sla_status}"')
def step_assert_detail_sla(context, title: str, role: str, hours: int, sla_status: str):
    ticket = context.sla_tickets[title]
    resp = context.client.get(f"/api/v1/tickets/{ticket.id}", headers=_headers(context, role))
    assert resp.status_code == 200, resp.text
    sla = resp.json()["sla"]
    assert sla["hours"] == hours and sla["status"] == sla_status, sla


@then('the validation errors include field "{field}"')
def step_assert_validation_field(context, field: str):
    errors = context.response.json().get("errors", [])
    assert field in {e["field"] for e in errors}, errors


@then('the OpenAPI path "{path}" supports GET and PUT')
def step_openapi_get_put(context, path: str):
    paths = context.response.json()["paths"]
    assert {"get", "put"} <= set(paths[path].keys()), paths[path].keys()
