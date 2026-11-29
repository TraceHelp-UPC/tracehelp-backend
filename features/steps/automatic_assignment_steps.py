"""Steps BDD para asignación automática por carga y liberación por inactividad (US16, T72/T73/T75)."""
import uuid
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.helpdesk.application.inactivity_release_service import InactivityReleaseService
from app.helpdesk.domain.enums import ImpactLevel, TicketStatus
from app.helpdesk.domain.ticket import Ticket, TicketComment, TicketStatusChange
from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
from app.helpdesk.infrastructure.persistence.inactive_ticket_reader import SqlAlchemyInactiveTicketReader
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import AvailabilityStatus, RoleName, UserStatus
from app.iam.infrastructure.persistence.models import UserModel
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache
from app.iam.interfaces.rest.dependencies import get_token_provider
from app.shared.infrastructure.event_bus import event_bus

FAKE_HASH = "$2b$04$abcdefghijklmnopqrstuuJ8Pn6R6qVqzLqL7vR0Qe2b7r6P9q5Gm"


def _headers_for_user(context, user_model: UserModel) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(user_model.id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


def _ensure_store(context) -> None:
    if not hasattr(context, "named_analysts"):
        context.named_analysts = {}
    if not hasattr(context, "named_tickets"):
        context.named_tickets = {}


def _create_analyst(context, full_name: str, *, available: bool = True, active: bool = True, role: RoleName = RoleName.ANALYST_L1) -> UserModel:
    _ensure_store(context)
    user = UserModel(
        id=uuid.uuid4(),
        workspace_id=context.workspace.id,
        full_name=full_name,
        email=f"u-{uuid.uuid4().hex[:8]}@assign.pe",
        password_hash=FAKE_HASH,
        role=role,
        department="Mesa de Ayuda",
        availability_status=AvailabilityStatus.AVAILABLE if available else AvailabilityStatus.UNAVAILABLE,
        status=UserStatus.ACTIVE if active else UserStatus.INACTIVE,
    )
    context.session.add(user)
    context.session.flush()
    context.named_analysts[full_name] = user
    return user


def _create_load_tickets(context, analyst: UserModel, count: int) -> None:
    repo = SqlAlchemyTicketRepository(context.session)
    for i in range(count):
        t = Ticket.register(
            workspace_id=context.workspace.id,
            reporter_id=context.users["COLLABORATOR"].id,
            title=f"Carga {analyst.full_name} {i + 1}",
            description="Ticket de carga inicial",
            impact_level=ImpactLevel.LOW,
        )
        t.status = TicketStatus.ASSIGNED_L1
        t.assigned_analyst_id = analyst.id
        repo.save(t)
    context.session.flush()


@given('L1 analysts "{n1}" with {c1:d} active tickets, "{n2}" with {c2:d} active tickets, and "{n3}" with {c3:d} active tickets')
def step_three_analysts(context, n1: str, c1: int, n2: str, c2: int, n3: str, c3: int):
    # Dejar al ANALYST_L1 base del Background como UNAVAILABLE para controlar exactamente los candidatos
    context.users["ANALYST_L1"].availability_status = AvailabilityStatus.UNAVAILABLE
    context.session.flush()
    for name, cnt in ((n1, c1), (n2, c2), (n3, c3)):
        u = _create_analyst(context, name, available=True)
        _create_load_tickets(context, u, cnt)


@given('L1 analysts "{n1}" with {c1:d} active tickets and "{n2}" with {c2:d} active ticket')
@given('L1 analysts "{n1}" with {c1:d} active tickets and "{n2}" with {c2:d} active tickets')
def step_two_analysts(context, n1: str, c1: int, n2: str, c2: int):
    context.users["ANALYST_L1"].availability_status = AvailabilityStatus.UNAVAILABLE
    context.session.flush()
    for name, cnt in ((n1, c1), (n2, c2)):
        u = _create_analyst(context, name, available=True)
        _create_load_tickets(context, u, cnt)


@given("an available L2 specialist and an inactive L1 analyst exist in the workspace")
def step_non_candidates(context):
    _create_analyst(context, "Especialista L2 Extra", available=True, role=RoleName.SPECIALIST_L2)
    _create_analyst(context, "Analista L1 Inactivo", available=True, active=False, role=RoleName.ANALYST_L1)


@given('all L1 analysts in the workspace are "{availability}"')
def step_all_l1_availability(context, availability: str):
    _ensure_store(context)
    context.users["ANALYST_L1"].availability_status = AvailabilityStatus(availability)
    context.session.flush()


@given('L1 analyst "{name}" becomes "{availability}"')
def step_create_available_analyst(context, name: str, availability: str):
    _create_analyst(context, name, available=(availability == "AVAILABLE"))


@given('only L1 analyst "{name}" is "{availability}"')
def step_only_one_analyst(context, name: str, availability: str):
    context.users["ANALYST_L1"].availability_status = AvailabilityStatus.UNAVAILABLE
    context.session.flush()
    _create_analyst(context, name, available=(availability == "AVAILABLE"))


@given('a self-service proposed ticket "{title}" reported by "{role}"')
def step_ss_proposed_ticket(context, title: str, role: str):
    _ensure_store(context)
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users[role].id,
        title=title,
        description="Detalle del problema de prueba",
        impact_level=ImpactLevel.MEDIUM,
    )
    ticket.status = TicketStatus.SELF_SERVICE_PROPOSED
    saved = SqlAlchemyTicketRepository(context.session).save(ticket)
    context.session.flush()
    context.active_ticket_id = saved.id


@given('an "{status}" ticket assigned to "{analyst_name}"')
def step_assigned_ticket(context, status: str, analyst_name: str):
    _ensure_store(context)
    analyst = context.named_analysts[analyst_name]
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title="Ticket para liberación",
        description="Incidente asignado",
        impact_level=ImpactLevel.MEDIUM,
    )
    ticket.status = TicketStatus(status)
    ticket.assigned_analyst_id = analyst.id
    saved = SqlAlchemyTicketRepository(context.session).save(ticket)
    context.session.flush()
    context.active_ticket_id = saved.id


@given('an "{status}" ticket assigned to "{analyst_name}" {assigned_min:d} minutes ago with a collaborator message {msg_min:d} minutes ago')
def step_stale_ticket_with_collab_msg(context, status: str, analyst_name: str, assigned_min: int, msg_min: int):
    _ensure_store(context)
    now = datetime.now(UTC)
    context.inactivity_now = now
    analyst = context.named_analysts[analyst_name]
    assigned_at = now - timedelta(minutes=assigned_min)
    t = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title="Ticket inactivo con msg colaborador",
        description="Sin respuesta del analista",
        impact_level=ImpactLevel.MEDIUM,
    )
    t.pull_events()
    t.status = TicketStatus(status)
    t.assigned_analyst_id = analyst.id
    t.updated_at = assigned_at
    t.status_history.append(
        TicketStatusChange(TicketStatus.PENDING_ASSIGNMENT, TicketStatus.ASSIGNED_L1, analyst.id, changed_at=assigned_at)
    )
    t.comments.append(
        TicketComment(
            author_id=context.users["COLLABORATOR"].id,
            content="¿Hay novedades?",
            created_at=now - timedelta(minutes=msg_min),
        )
    )
    saved = SqlAlchemyTicketRepository(context.session).save(t)
    context.session.flush()
    context.stale_ticket_id = saved.id


@given('an "{status}" ticket assigned to "{analyst_name}" {assigned_min:d} minutes ago with an analyst comment {msg_min:d} minutes ago')
def step_fresh_analyst_comment_ticket(context, status: str, analyst_name: str, assigned_min: int, msg_min: int):
    _ensure_store(context)
    now = getattr(context, "inactivity_now", datetime.now(UTC))
    analyst = context.named_analysts[analyst_name]
    assigned_at = now - timedelta(minutes=assigned_min)
    t = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title="Ticket con actividad reciente del analista",
        description="En análisis",
        impact_level=ImpactLevel.MEDIUM,
    )
    t.pull_events()
    t.status = TicketStatus(status)
    t.assigned_analyst_id = analyst.id
    t.updated_at = assigned_at
    t.status_history.append(
        TicketStatusChange(TicketStatus.PENDING_ASSIGNMENT, TicketStatus.ASSIGNED_L1, analyst.id, changed_at=assigned_at)
    )
    t.comments.append(
        TicketComment(
            author_id=analyst.id,
            content="Revisando logs",
            created_at=now - timedelta(minutes=msg_min),
        )
    )
    saved = SqlAlchemyTicketRepository(context.session).save(t)
    context.session.flush()
    context.recent_ticket_id = saved.id


@given('an "{status}" ticket assigned to "{analyst_name}" {assigned_min:d} minutes ago')
def step_status_ticket_minutes_ago(context, status: str, analyst_name: str, assigned_min: int):
    _ensure_store(context)
    now = getattr(context, "inactivity_now", datetime.now(UTC))
    context.inactivity_now = now
    analyst = context.named_analysts[analyst_name]
    assigned_at = now - timedelta(minutes=assigned_min)
    t = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=f"Ticket {status}",
        description="Detalle",
        impact_level=ImpactLevel.MEDIUM,
    )
    t.pull_events()
    t.status = TicketStatus(status)
    t.assigned_analyst_id = analyst.id
    t.updated_at = assigned_at
    saved = SqlAlchemyTicketRepository(context.session).save(t)
    context.session.flush()
    if status == "ESCALATED_L2":
        context.escalated_inact_ticket_id = saved.id


@given('an "{status}" ticket "{title}" assigned to "{analyst_name}" {assigned_min:d} minutes ago')
def step_named_ticket_minutes_ago(context, status: str, title: str, analyst_name: str, assigned_min: int):
    _ensure_store(context)
    now = getattr(context, "inactivity_now", datetime.now(UTC))
    context.inactivity_now = now
    analyst = context.named_analysts[analyst_name]
    assigned_at = now - timedelta(minutes=assigned_min)
    t = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=title,
        description="Detalle",
        impact_level=ImpactLevel.MEDIUM,
    )
    t.pull_events()
    t.status = TicketStatus(status)
    t.assigned_analyst_id = analyst.id
    t.updated_at = assigned_at
    t.status_history.append(
        TicketStatusChange(TicketStatus.PENDING_ASSIGNMENT, TicketStatus.ASSIGNED_L1, analyst.id, changed_at=assigned_at)
    )
    saved = SqlAlchemyTicketRepository(context.session).save(t)
    context.session.flush()
    context.named_tickets[title] = saved.id


@given("the workspace inactivity threshold is set to {minutes:d} minutes")
def step_set_inactivity_threshold(context, minutes: int):
    context.session.execute(
        text(
            "INSERT INTO iam_workspace_settings (workspace_id, inactivity_release_minutes) VALUES (:ws, :m) "
            "ON CONFLICT (workspace_id) DO UPDATE SET inactivity_release_minutes = :m"
        ),
        {"ws": context.workspace.id, "m": minutes},
    )
    context.session.flush()
    get_workspace_settings_cache().invalidate(context.workspace.id)


@given('analyst "{name}" is marked "{availability}"')
def step_mark_analyst_availability(context, name: str, availability: str):
    analyst = context.named_analysts[name]
    analyst.availability_status = AvailabilityStatus(availability)
    context.session.flush()


@when('the "{role}" rejects the self-service recommendation to trigger assignment')
def step_reject_ss_trigger(context, role: str):
    context.response = context.client.post(
        f"/api/v1/tickets/{context.active_ticket_id}/self-service/reject",
        json={},
        headers=_headers_for_user(context, context.users[role]),
    )


@when('analyst "{name}" manually releases the ticket to "{target_status}"')
def step_manual_release(context, name: str, target_status: str):
    analyst = context.named_analysts[name]
    context.response = context.client.patch(
        f"/api/v1/tickets/{context.active_ticket_id}/status",
        json={"status": target_status},
        headers=_headers_for_user(context, analyst),
    )


@when("the inactivity release job runs")
def step_run_inactivity_job(context):
    now = getattr(context, "inactivity_now", datetime.now(UTC))
    repo = SqlAlchemyTicketRepository(context.session)
    summary = InactivityReleaseService(
        context.session,
        repo,
        SqlAlchemyInactiveTicketReader(context.session),
        IamBusinessRulesProvider.for_session(context.session),
        event_bus,
        clock=lambda: now,
    ).run()
    context.inactivity_summary = summary


@then('the ticket is automatically assigned to analyst "{name}" in status "{status}"')
def step_assert_auto_assigned(context, name: str, status: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.active_ticket_id)
    assert model.status.value == status, model.status
    assert model.assigned_analyst_id == context.named_analysts[name].id, model.assigned_analyst_id


@then('the ticket remains in status "{status}" with no assigned analyst')
def step_assert_remains_pending(context, status: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.active_ticket_id)
    assert model.status.value == status, model.status
    assert model.assigned_analyst_id is None, model.assigned_analyst_id


@then('the ticket status history ends with system assignment containing "{fragment}"')
def step_assert_system_history(context, fragment: str):
    row = context.session.execute(
        text(
            "SELECT changed_by, reason FROM helpdesk_ticket_status_history "
            "WHERE ticket_id = :t ORDER BY changed_at DESC LIMIT 1"
        ),
        {"t": context.active_ticket_id},
    ).one()
    assert row.changed_by is None, row
    assert fragment in (row.reason or ""), row.reason


@then('the ticket audit log records "{event_type}" with strategy "{strategy}"')
def step_assert_ticket_assigned_audit(context, event_type: str, strategy: str):
    row = context.session.execute(
        text(
            "SELECT detail FROM analytics_audit_log "
            "WHERE ticket_id = :t AND event_type = :ev ORDER BY seq DESC LIMIT 1"
        ),
        {"t": context.active_ticket_id, "ev": event_type},
    ).one()
    assert row.detail["strategy"] == strategy, row.detail


@then('the "{role}" receives a notification whose title ends with "{suffix}"')
def step_assert_notif_suffix(context, role: str, suffix: str):
    resp = context.client.get("/api/v1/notifications", headers=_headers_for_user(context, context.users[role]))
    assert resp.status_code == 200, resp.text
    assert any(n["title"].endswith(suffix) for n in resp.json()["items"]), resp.json()["items"]


@then('the stale ticket is released and reassigned to "{name}"')
def step_assert_stale_reassigned(context, name: str):
    context.session.expire_all()
    assert context.stale_ticket_id in context.inactivity_summary.released
    model = context.session.get(TicketModel, context.stale_ticket_id)
    assert model.status == TicketStatus.ASSIGNED_L1
    assert model.assigned_analyst_id == context.named_analysts[name].id


@then('the ticket audit log records "{event_type}" for previous analyst "{name}"')
def step_assert_inactivity_audit(context, event_type: str, name: str):
    detail = context.session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = :ev"),
        {"t": context.stale_ticket_id, "ev": event_type},
    ).scalar_one()
    assert detail["previous_analyst_id"] == str(context.named_analysts[name].id), detail


@then("the recently commented ticket and escalated ticket keep their status")
def step_assert_untouched_tickets(context):
    context.session.expire_all()
    assert context.session.get(TicketModel, context.recent_ticket_id).status == TicketStatus.ASSIGNED_L1
    assert context.session.get(TicketModel, context.escalated_inact_ticket_id).status == TicketStatus.ESCALATED_L2


@then('ticket "{title}" remains "{status}" with "{name}"')
def step_assert_named_assigned(context, title: str, status: str, name: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.named_tickets[title])
    assert model.status.value == status
    assert model.assigned_analyst_id == context.named_analysts[name].id


@then('ticket "{title}" remains "{status}" with no assigned analyst')
def step_assert_named_pending(context, title: str, status: str):
    context.session.expire_all()
    model = context.session.get(TicketModel, context.named_tickets[title])
    assert model.status.value == status
    assert model.assigned_analyst_id is None
