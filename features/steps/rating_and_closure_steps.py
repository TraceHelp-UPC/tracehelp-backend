"""Steps BDD para confirmación, calificación 1-5 estrellas y cierre automático (US18, T88/T90)."""
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.helpdesk.application.auto_close_service import AutoCloseService
from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.resolved_ticket_reader import SqlAlchemyResolvedTicketReader
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache
from app.iam.interfaces.rest.dependencies import get_token_provider
from app.shared.infrastructure.event_bus import event_bus


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


def _create_resolved(context, *, title: str, priority: str, assigned_role: str | None, hours_ago: int) -> Ticket:
    if not hasattr(context, "rating_tickets"):
        context.rating_tickets = {}
    t = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=title,
        description="Incidente resuelto para calificar",
        impact_level=ImpactLevel.MEDIUM,
    )
    t.pull_events()
    t.status = TicketStatus.RESOLVED
    t.priority = TicketPriority(priority)
    t.assigned_analyst_id = context.users[assigned_role].id if assigned_role else None
    t.resolved_at = datetime.now(UTC) - timedelta(hours=hours_ago)
    saved = SqlAlchemyTicketRepository(context.session).save(t)
    context.session.flush()
    context.rated_ticket_id = saved.id
    context.rating_tickets[title] = saved.id
    return saved


@given('a resolved ticket with priority "{priority}" assigned to "{role}" {hours_ago:d} hour ago')
@given('a resolved ticket with priority "{priority}" assigned to "{role}" {hours_ago:d} hours ago')
def step_resolved_with_analyst(context, priority: str, role: str, hours_ago: int):
    _create_resolved(context, title="Outlook no sincroniza", priority=priority, assigned_role=role, hours_ago=hours_ago)


@given('a resolved ticket with priority "{priority}" without analyst {hours_ago:d} hour ago')
@given('a resolved ticket with priority "{priority}" without analyst {hours_ago:d} hours ago')
def step_resolved_without_analyst(context, priority: str, hours_ago: int):
    _create_resolved(context, title="Autoservicio resuelto", priority=priority, assigned_role=None, hours_ago=hours_ago)


@given('a resolved ticket "{title}" with priority "{priority}" assigned to "{role}" {hours_ago:d} hours ago')
def step_named_resolved(context, title: str, priority: str, role: str, hours_ago: int):
    _create_resolved(context, title=title, priority=priority, assigned_role=role, hours_ago=hours_ago)


@given("the workspace auto-close threshold is set to {hours:d} hours")
def step_set_auto_close_hours(context, hours: int):
    context.session.execute(
        text(
            "INSERT INTO iam_workspace_settings (workspace_id, auto_close_resolved_hours) VALUES (:ws, :h) "
            "ON CONFLICT (workspace_id) DO UPDATE SET auto_close_resolved_hours = :h"
        ),
        {"ws": context.workspace.id, "h": hours},
    )
    context.session.flush()
    get_workspace_settings_cache().invalidate(context.workspace.id)


@when('the "{role}" rates the ticket with {stars:d} stars and comment "{comment}"')
def step_rate_with_comment(context, role: str, stars: int, comment: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.rated_ticket_id}/rating",
        json={"stars": stars, "comment": comment},
        headers=_headers(context, role),
    )


@when('the "{role}" rates the ticket with {stars:d} stars')
def step_rate_without_comment(context, role: str, stars: int):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.rated_ticket_id}/rating",
        json={"stars": stars},
        headers=_headers(context, role),
    )


@when('the "{role}" rates the ticket with string stars "{raw}"')
def step_rate_string_stars(context, role: str, raw: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.rated_ticket_id}/rating",
        json={"stars": raw},
        headers=_headers(context, role),
    )


@when('the "{role}" rates the ticket with {stars:d} stars and a {length:d}-character comment')
def step_rate_long_comment(context, role: str, stars: int, length: int):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.rated_ticket_id}/rating",
        json={"stars": stars, "comment": "x" * length},
        headers=_headers(context, role),
    )


@when('the "{role}" rates the status-setup ticket with {stars:d} stars')
def step_rate_status_ticket(context, role: str, stars: int):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.ticket_id}/rating",
        json={"stars": stars},
        headers=_headers(context, role),
    )


@when('the ticket is resolved again in DB and rated with {stars:d} stars by "{role}"')
def step_resolve_again_and_rate(context, stars: int, role: str):
    model = context.session.get(TicketModel, context.rated_ticket_id)
    model.status = TicketStatus.RESOLVED
    model.resolved_at = datetime.now(UTC)
    context.session.flush()
    context.response = context.client.post(
        f"/api/v1/tickets/{context.rated_ticket_id}/rating",
        json={"stars": stars},
        headers=_headers(context, role),
    )


@when("the auto-close resolved tickets job runs")
def step_run_auto_close_job(context):
    AutoCloseService(
        context.session,
        SqlAlchemyTicketRepository(context.session),
        SqlAlchemyResolvedTicketReader(context.session),
        IamBusinessRulesProvider.for_session(context.session),
        event_bus,
    ).run()


@then('the rated ticket has status "{status}" and latest_rating {stars:d} in detail with comment "{comment}"')
def step_assert_rated_closed_detail(context, status: str, stars: int, comment: str):
    body = context.response.json()
    assert body["ticket"]["status"] == status and body["ticket"]["closed_at"] is not None, body
    assert body["rating"]["stars"] == stars and body["rating"]["outcome"] == status, body
    detail = context.client.get(
        f"/api/v1/tickets/{context.rated_ticket_id}",
        headers=_headers(context, "COLLABORATOR"),
    ).json()
    assert detail["latest_rating"]["stars"] == stars
    assert detail["latest_rating"]["comment"] == comment


@then('the TicketRated audit entry omits "{secret}" and records outcome "{outcome}" and has_comment {has_comment}')
def step_assert_rated_audit(context, secret: str, outcome: str, has_comment: str):
    row = context.session.execute(
        text("SELECT actor_id, detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = 'TicketRated'"),
        {"t": context.rated_ticket_id},
    ).one()
    assert row.actor_id == context.users["COLLABORATOR"].id
    assert row.detail["outcome"] == outcome
    assert row.detail["has_comment"] is (has_comment.strip().lower() == "true")
    assert secret not in str(row.detail)


@then('the rated ticket has status "{status}", priority "{priority}" and remains assigned to "{role}"')
def step_assert_reopened(context, status: str, priority: str, role: str):
    body = context.response.json()["ticket"]
    assert body["status"] == status and body["priority"] == priority, body
    assert body["assigned_analyst_id"] == str(context.users[role].id), body


@then('the rated ticket is automatically assigned in DB to "{role}" with status "{status}"')
def step_assert_reopened_auto_assigned(context, role: str, status: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.rated_ticket_id)
    assert model.status.value == status and model.assigned_analyst_id == context.users[role].id


@then('the ticket has {count:d} rating records in order "{expected_csv}"')
def step_assert_rating_history(context, count: int, expected_csv: str):
    rows = context.session.execute(
        text("SELECT stars, outcome FROM helpdesk_ticket_ratings WHERE ticket_id = :t ORDER BY created_at"),
        {"t": context.rated_ticket_id},
    ).all()
    assert len(rows) == count, rows
    actual = ", ".join(f"{r.stars}:{r.outcome}" for r in rows)
    assert actual == expected_csv, f"Expected {expected_csv}, got {actual}"


@then('ticket "{title}" is auto-closed with System history, TicketAutoClosed audit, and "{notif_suffix}" notification')
def step_assert_auto_closed(context, title: str, notif_suffix: str):
    tid = context.rating_tickets[title]
    context.session.expire_all()
    model = context.session.get(TicketModel, tid)
    assert model.status == TicketStatus.CLOSED and model.closed_at is not None
    history = context.client.get(
        f"/api/v1/tickets/{tid}/history",
        headers=_headers(context, "COLLABORATOR"),
    ).json()
    assert history["items"][-1]["changed_by_name"] == "Sistema", history
    assert "Cerrado automáticamente" in history["items"][-1]["reason"]
    audit = context.session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = 'TicketAutoClosed'"),
        {"t": tid},
    ).scalar_one()
    assert audit["threshold_hours"] >= 1
    inbox = context.client.get("/api/v1/notifications", headers=_headers(context, "COLLABORATOR")).json()
    assert any(n["ticket_id"] == str(tid) and n["title"].endswith(notif_suffix) for n in inbox["items"]), inbox["items"]


@then('ticket "{title}" remains in status "{status}"')
def step_assert_ticket_remains_status(context, title: str, status: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.rating_tickets[title])
    assert model.status.value == status
