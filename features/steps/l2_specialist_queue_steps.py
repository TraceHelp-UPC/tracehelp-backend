"""Steps BDD para la cola del especialista L2, reclamo atómico y resolución (US25, T82/T84)."""
import uuid
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.interfaces.rest.dependencies import get_token_provider
from app.shared.domain.specialist_group import SpecialistGroup

FAKE_HASH = "$2b$04$abcdefghijklmnopqrstuuJ8Pn6R6qVqzLqL7vR0Qe2b7r6P9q5Gm"


def _headers(context, alias: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[alias].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


@given('a second specialist "{alias}" in group "{group_name}"')
def step_second_specialist(context, alias: str, group_name: str):
    group = SpecialistGroup(group_name)
    user = UserModel(
        id=uuid.uuid4(),
        workspace_id=context.workspace.id,
        full_name=f"Segundo Especialista {group.value}",
        email=f"l2-sec-{uuid.uuid4().hex[:6]}@demo.pe",
        password_hash=FAKE_HASH,
        role=RoleName.SPECIALIST_L2,
        department="TI",
        specialist_group=group,
    )
    context.session.add(user)
    context.session.flush()
    context.users[alias] = user


def _create_escalated(context, *, title: str, group: SpecialistGroup | None, claimed_by: str | None) -> Ticket:
    if not hasattr(context, "_esc_seq"):
        context._esc_seq = 0
    context._esc_seq += 1
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=title,
        description=f"Detalle de {title}",
        impact_level=ImpactLevel.HIGH,
    )
    ticket.status = TicketStatus.ESCALATED_L2
    ticket.priority = TicketPriority.HIGH
    ticket.assigned_analyst_id = context.users["ANALYST_L1"].id
    ticket.escalated_group = group
    ticket.escalated_at = datetime.now(UTC) + timedelta(minutes=context._esc_seq)
    if claimed_by:
        ticket.assigned_specialist_id = context.users[claimed_by].id
        ticket.specialist_claimed_at = datetime.now(UTC)
    saved = SqlAlchemyTicketRepository(context.session).save(ticket)
    context.session.flush()
    return saved


@given('an escalated L2 ticket "{title}" for group "{group_name}" claimed by none')
def step_escalated_group_unclaimed(context, title: str, group_name: str):
    _create_escalated(context, title=title, group=SpecialistGroup(group_name), claimed_by=None)


@given('an escalated L2 ticket "{title}" for group "{group_name}" claimed by "{alias}"')
def step_escalated_group_claimed(context, title: str, group_name: str, alias: str):
    _create_escalated(context, title=title, group=SpecialistGroup(group_name), claimed_by=alias)


@given('an escalated L2 ticket "{title}" without group claimed by none')
def step_escalated_ungrouped(context, title: str):
    _create_escalated(context, title=title, group=None, claimed_by=None)


@given('a second ticket in status "{status}"')
def step_second_ticket_in_status(context, status: str):
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title="Ticket pendiente L1",
        description="Incidente para validar permiso attend_l1",
        impact_level=ImpactLevel.MEDIUM,
    )
    ticket.status = TicketStatus(status)
    saved = SqlAlchemyTicketRepository(context.session).save(ticket)
    context.session.flush()
    context.second_ticket_id = saved.id


@when('the "{alias}" claims the escalated ticket')
def step_claim_escalated(context, alias: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.ticket_id}/claim",
        headers=_headers(context, alias),
    )


@when('the "{alias}" claims a nonexistent escalated ticket')
def step_claim_nonexistent(context, alias: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{uuid.uuid4()}/claim",
        headers=_headers(context, alias),
    )


@when('the "{alias}" releases the escalated ticket claim')
def step_release_claim(context, alias: str):
    context.response = context.client.delete(
        f"/api/v1/tickets/{context.ticket_id}/claim",
        headers=_headers(context, alias),
    )


@when('the "{alias}" resolves the escalated ticket with solution "{solution}"')
def step_resolve_escalated(context, alias: str, solution: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.ticket_id}/resolve-escalated",
        json={"solution": solution},
        headers=_headers(context, alias),
    )


@when('the "{alias}" tries to attend the L1 pending ticket via status PATCH')
def step_l2_tries_attend_l1(context, alias: str):
    context.response = context.client.patch(
        f"/api/v1/tickets/{context.second_ticket_id}/status",
        json={"status": "ASSIGNED_L1"},
        headers=_headers(context, alias),
    )


@when('the "{alias}" tries to assign the L1 pending ticket to "{target_alias}"')
def step_assign_to_l2(context, alias: str, target_alias: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.second_ticket_id}/assign",
        json={"analyst_id": str(context.users[target_alias].id)},
        headers=_headers(context, alias),
    )


@then('the L2 queue contains titles in order "{titles_csv}"')
def step_l2_queue_order(context, titles_csv: str):
    expected = [t.strip() for t in titles_csv.split(",")]
    actual = [item["title"] for item in context.response.json()["items"]]
    assert actual == expected, f"Expected {expected}, got {actual}"


@then('the L2 queue does not contain title "{title}"')
def step_l2_queue_excludes(context, title: str):
    titles = [item["title"] for item in context.response.json()["items"]]
    assert title not in titles, titles


@then("the L2 queue total is {total:d}")
def step_l2_queue_total(context, total: int):
    body = context.response.json()
    assert body["total"] == total, body


@then('the ticket assigned_specialist_id matches "{alias}"')
def step_assert_assigned_specialist(context, alias: str):
    assert context.response.json()["assigned_specialist_id"] == str(context.users[alias].id)


@then("the ticket has no assigned specialist")
def step_assert_no_specialist(context):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.ticket_id)
    assert model.assigned_specialist_id is None


@then('the ticket audit log has {count:d} "{event_type}" event acted by "{alias}"')
def step_assert_ticket_audit_count(context, count: int, event_type: str, alias: str):
    rows = context.session.execute(
        text("SELECT actor_id FROM analytics_audit_log WHERE ticket_id = :t AND event_type = :e"),
        {"t": context.ticket_id, "e": event_type},
    ).all()
    assert len(rows) == count, rows
    assert all(r.actor_id == context.users[alias].id for r in rows), rows


@then('the ticket detail for "{alias}" shows visible solution "{solution}"')
def step_assert_visible_solution(context, alias: str, solution: str):
    resp = context.client.get(f"/api/v1/tickets/{context.ticket_id}", headers=_headers(context, alias))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["comments"][-1]["content"] == solution, body["comments"]
    assert body["comments"][-1]["is_internal_note"] is False


@then('the "{alias}" receives an "{notif_type}" notification')
def step_assert_user_notif(context, alias: str, notif_type: str):
    resp = context.client.get("/api/v1/notifications", headers=_headers(context, alias))
    assert resp.status_code == 200, resp.text
    types = [n["type"] for n in resp.json()["items"]]
    assert notif_type in types, types


@then('the OpenAPI path "{path}" allows methods "{methods_csv}"')
def step_openapi_methods_subset(context, path: str, methods_csv: str):
    paths = context.response.json()["paths"]
    assert path in paths, f"Missing path {path}"
    expected = {m.strip().lower() for m in methods_csv.split(",")}
    assert expected <= set(paths[path].keys()), paths[path].keys()


@then('the OpenAPI operation POST "{path}" documents response "{code}"')
def step_openapi_post_response(context, path: str, code: str):
    op = context.response.json()["paths"][path]["post"]
    assert code in op["responses"], op["responses"].keys()
