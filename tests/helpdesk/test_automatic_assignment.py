"""Pruebas de la asignación automática por carga de trabajo (US16 escenarios 1 y 3, T72)."""
import uuid

import pytest
from sqlalchemy import text

from app.helpdesk.domain.enums import ImpactLevel, TicketStatus
from app.helpdesk.domain.events import TicketAssigned, TicketStatusChanged
from app.helpdesk.domain.exceptions import InvalidTicketStateTransitionError
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.domain.workload_assignment import AnalystWorkload, WorkloadAssignmentDomainService
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import AvailabilityStatus, RoleName, UserStatus
from app.iam.infrastructure.persistence.models import UserModel, WorkspaceModel
from tests.conftest import FAKE_HASH, set_auto_assignment

S = TicketStatus


# --- Dominio (unitarias) ------------------------------------------------------------------------------------


def _w(name, load):
    return AnalystWorkload(analyst_id=uuid.uuid4(), full_name=name, active_tickets=load)


def test_choose_least_loaded_with_stable_tiebreak_and_exclusion():
    ana, bruno, carla = _w("Ana", 2), _w("bruno", 1), _w("Carla", 1)
    assert WorkloadAssignmentDomainService.choose([ana, carla, bruno]) == bruno  # empate de carga: por nombre
    assert WorkloadAssignmentDomainService.choose([ana, carla, bruno], exclude=[bruno.analyst_id]) == carla
    assert WorkloadAssignmentDomainService.choose([]) is None
    assert WorkloadAssignmentDomainService.choose([ana], exclude=[ana.analyst_id]) is None


def test_assign_automatically_is_a_system_change_with_load_in_reason():
    ticket = Ticket.register(
        workspace_id=uuid.uuid4(), reporter_id=uuid.uuid4(), title="VPN", description="x", impact_level=ImpactLevel.LOW
    )
    ticket.pull_events()
    with pytest.raises(InvalidTicketStateTransitionError):
        ticket.assign_automatically(analyst_id=uuid.uuid4(), active_tickets=0)

    ticket.status = S.PENDING_ASSIGNMENT
    analyst = uuid.uuid4()
    ticket.assign_automatically(analyst_id=analyst, active_tickets=3)
    changed, assigned = ticket.pull_events()
    assert isinstance(changed, TicketStatusChanged) and changed.changed_by is None
    assert isinstance(assigned, TicketAssigned) and assigned.analyst_id == analyst and assigned.active_tickets == 3
    assert ticket.status is S.ASSIGNED_L1 and ticket.assigned_analyst_id == analyst
    assert "3 ticket(s) activo(s)" in ticket.status_history[-1].reason


def test_release_to_pending_reports_previous_assignee():
    ticket = Ticket.register(
        workspace_id=uuid.uuid4(), reporter_id=uuid.uuid4(), title="VPN", description="x", impact_level=ImpactLevel.LOW
    )
    analyst = uuid.uuid4()
    ticket.status, ticket.assigned_analyst_id = S.ASSIGNED_L1, analyst
    ticket.pull_events()
    ticket.change_status(S.PENDING_ASSIGNMENT, changed_by=analyst)
    [event] = ticket.pull_events()
    assert event.previous_assignee_id == analyst


# --- Integración --------------------------------------------------------------------------------------------


def _user(db_session, workspace_id, role, name, *, available=True, active=True):
    user = UserModel(
        id=uuid.uuid4(), workspace_id=workspace_id, full_name=name, email=f"{uuid.uuid4().hex[:8]}@assign.pe",
        password_hash=FAKE_HASH, role=role, department="Mesa de Ayuda",
        availability_status=AvailabilityStatus.AVAILABLE if available else AvailabilityStatus.UNAVAILABLE,
        status=UserStatus.ACTIVE if active else UserStatus.INACTIVE,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture()
def team(db_session, auth_headers):
    workspace = WorkspaceModel(id=uuid.uuid4(), name="Empresa Carga", subdomain=f"carga-{uuid.uuid4().hex[:6]}")
    db_session.add(workspace)
    db_session.flush()
    users = {
        "collaborator": _user(db_session, workspace.id, RoleName.COLLABORATOR, "Carlos Mendoza"),
        "busy": _user(db_session, workspace.id, RoleName.ANALYST_L1, "Ana Ocupada"),
        "free": _user(db_session, workspace.id, RoleName.ANALYST_L1, "Zoe Libre"),
    }
    repo = SqlAlchemyTicketRepository(db_session)

    def ticket(status=S.SELF_SERVICE_PROPOSED, assigned=None, title="VPN error 809"):
        t = Ticket.register(
            workspace_id=workspace.id, reporter_id=users["collaborator"].id, title=title,
            description="No conecta", impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        t.status = status
        t.assigned_analyst_id = users[assigned].id if assigned else None
        return repo.save(t)

    # "busy" ya atiende 2 tickets; "free" ninguno
    ticket(S.ASSIGNED_L1, "busy", "Activo 1")
    ticket(S.REOPENED, "busy", "Activo 2")
    return {"workspace": workspace, "users": users, "ticket": ticket, "headers": lambda k: auth_headers(db_session, users[k])}


def _reject(api_client, team, ticket):
    response = api_client.post(f"/api/v1/tickets/{ticket.id}/self-service/reject", json={}, headers=team["headers"]("collaborator"))
    assert response.status_code == 200, response.text
    return response


def _state(db_session, ticket_id):
    model = db_session.get(TicketModel, ticket_id)
    db_session.refresh(model)
    return model.status, model.assigned_analyst_id


def test_pending_ticket_goes_to_the_least_loaded_available_analyst(api_client, db_session, team, fake_email_sender):
    ticket = team["ticket"]()
    _reject(api_client, team, ticket)

    assert _state(db_session, ticket.id) == (S.ASSIGNED_L1, team["users"]["free"].id)
    history = api_client.get(f"/api/v1/tickets/{ticket.id}/history", headers=team["headers"]("free")).json()["items"]
    assert [h["new_status"] for h in history][-2:] == ["PENDING_ASSIGNMENT", "ASSIGNED_L1"]
    assert history[-1]["changed_by_name"] == "Sistema" and "0 ticket(s) activo(s)" in history[-1]["reason"]

    rows = db_session.execute(
        text("SELECT event_type, detail FROM analytics_audit_log WHERE ticket_id = :t ORDER BY seq"), {"t": ticket.id}
    ).all()
    steps = [(r.event_type, r.detail.get("new_status")) for r in rows]
    # La bitácora registra primero el paso a pendiente y luego la asignación del sistema
    assert steps.index(("TicketStatusChanged", "PENDING_ASSIGNMENT")) < steps.index(("TicketStatusChanged", "ASSIGNED_L1"))
    assert steps.index(("TicketStatusChanged", "ASSIGNED_L1")) < steps.index(("TicketAssigned", "ASSIGNED_L1"))
    assigned = next(r.detail for r in rows if r.event_type == "TicketAssigned")
    assert assigned["analyst_id"] == str(team["users"]["free"].id)
    assert assigned["strategy"] == "LOAD_BALANCED" and assigned["active_tickets"] == 0

    # Se reparte: el siguiente va a quien tenga menos carga en ese momento (ambos con 1 vs 2 -> "free" de nuevo)
    second = team["ticket"](title="Outlook")
    _reject(api_client, team, second)
    assert _state(db_session, second.id)[1] == team["users"]["free"].id
    third = team["ticket"](title="Impresora")
    _reject(api_client, team, third)
    assert _state(db_session, third.id)[1] in {team["users"]["free"].id, team["users"]["busy"].id}


def test_ticket_stays_pending_without_available_l1_analysts(api_client, db_session, team):
    for key in ("busy", "free"):
        team["users"][key].availability_status = AvailabilityStatus.UNAVAILABLE
    # Un especialista L2 disponible y un L1 inactivo nunca reciben tickets de la cola L1
    _user(db_session, team["workspace"].id, RoleName.SPECIALIST_L2, "Sergio L2")
    _user(db_session, team["workspace"].id, RoleName.ANALYST_L1, "Iván Inactivo", active=False)
    db_session.flush()
    ticket = team["ticket"]()
    _reject(api_client, team, ticket)
    assert _state(db_session, ticket.id) == (S.PENDING_ASSIGNMENT, None)


def test_rule_disabled_keeps_ticket_pending(api_client, db_session, team):
    set_auto_assignment(db_session, team["workspace"].id, False)
    ticket = team["ticket"]()
    _reject(api_client, team, ticket)
    assert _state(db_session, ticket.id) == (S.PENDING_ASSIGNMENT, None)


def test_manual_release_never_returns_ticket_to_the_same_analyst(api_client, db_session, team):
    ticket = team["ticket"](S.ASSIGNED_L1, "free")
    released = api_client.patch(
        f"/api/v1/tickets/{ticket.id}/status", json={"status": "PENDING_ASSIGNMENT"}, headers=team["headers"]("free")
    )
    assert released.status_code == 200
    assert _state(db_session, ticket.id) == (S.ASSIGNED_L1, team["users"]["busy"].id)

    team["users"]["free"].availability_status = AvailabilityStatus.UNAVAILABLE
    db_session.flush()
    lonely = team["ticket"](S.ASSIGNED_L1, "busy", title="Solo uno disponible")
    api_client.patch(f"/api/v1/tickets/{lonely.id}/status", json={"status": "PENDING_ASSIGNMENT"}, headers=team["headers"]("busy"))
    assert _state(db_session, lonely.id) == (S.PENDING_ASSIGNMENT, None)


def test_analysts_from_other_workspaces_are_never_chosen(api_client, db_session, team):
    for key in ("busy", "free"):
        team["users"][key].availability_status = AvailabilityStatus.UNAVAILABLE
    other = WorkspaceModel(id=uuid.uuid4(), name="Otra", subdomain=f"otra-{uuid.uuid4().hex[:6]}")
    db_session.add(other)
    db_session.flush()
    _user(db_session, other.id, RoleName.ANALYST_L1, "Analista Ajena")
    ticket = team["ticket"]()
    _reject(api_client, team, ticket)
    assert _state(db_session, ticket.id) == (S.PENDING_ASSIGNMENT, None)


def test_collaborator_is_notified_when_the_system_assigns_the_ticket(api_client, team, fake_email_sender):
    ticket = team["ticket"]()
    _reject(api_client, team, ticket)
    inbox = api_client.get("/api/v1/notifications", headers=team["headers"]("collaborator")).json()
    assert any(n["title"].endswith("En atención") for n in inbox["items"]), inbox["items"]
