"""Pruebas de la cola del Especialista L2: tomar, liberar y resolver escalados (US25, T82, D20)."""
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.helpdesk.application.status_change_policy import RULES
from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.events import (
    EscalatedTicketResolved,
    TicketClaimedBySpecialist,
    TicketClaimReleased,
    TicketStatusChanged,
)
from app.helpdesk.domain.exceptions import (
    InvalidTicketDataError,
    InvalidTicketStateTransitionError,
    TicketClaimedByAnotherSpecialistError,
)
from app.helpdesk.domain.ticket import MAX_SOLUTION_LENGTH, Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.domain.permissions import Permission, RolePermission
from app.iam.infrastructure.persistence.models import UserModel
from app.shared.domain.specialist_group import SpecialistGroup
from tests.conftest import FAKE_HASH

S = TicketStatus


def _escalated_ticket(group: SpecialistGroup | None = SpecialistGroup.REDES) -> Ticket:
    ticket = Ticket.register(
        workspace_id=uuid.uuid4(),
        reporter_id=uuid.uuid4(),
        title="Firewall bloquea VPN",
        description="Error 809",
        impact_level=ImpactLevel.HIGH,
    )
    ticket.number = 7
    ticket.pull_events()
    ticket.status = S.ESCALATED_L2
    ticket.assigned_analyst_id = uuid.uuid4()
    ticket.escalated_group = group
    return ticket


# --- Dominio y política (unitarias) ---------------------------------------------------------------------------


def test_attend_l1_permission_belongs_only_to_analyst_l1():
    assert RolePermission.for_role(RoleName.ANALYST_L1).allows(Permission.TICKETS_ATTEND_L1)
    for role in (RoleName.SPECIALIST_L2, RoleName.COLLABORATOR, RoleName.IT_LEADER):
        assert not RolePermission.for_role(role).allows(Permission.TICKETS_ATTEND_L1)
    assert RULES[(S.PENDING_ASSIGNMENT, S.ASSIGNED_L1)] is Permission.TICKETS_ATTEND_L1
    assert RULES[(S.REOPENED, S.ASSIGNED_L1)] is Permission.TICKETS_ATTEND_L1


def test_claim_is_idempotent_and_blocks_other_specialists():
    ticket = _escalated_ticket()
    first, second = uuid.uuid4(), uuid.uuid4()

    assert ticket.claim_escalated(specialist_id=first) is True
    [event] = ticket.pull_events()
    assert isinstance(event, TicketClaimedBySpecialist) and event.escalated_group == "REDES"
    assert ticket.assigned_specialist_id == first and ticket.specialist_claimed_at is not None

    assert ticket.claim_escalated(specialist_id=first) is False
    assert ticket.pull_events() == []

    with pytest.raises(TicketClaimedByAnotherSpecialistError, match="TK-0007"):
        ticket.claim_escalated(specialist_id=second)
    with pytest.raises(TicketClaimedByAnotherSpecialistError):
        ticket.release_claim(specialist_id=second)


def test_release_clears_claim_and_is_idempotent():
    ticket = _escalated_ticket()
    specialist = uuid.uuid4()
    assert ticket.release_claim(specialist_id=specialist) is False
    ticket.claim_escalated(specialist_id=specialist)
    ticket.pull_events()
    assert ticket.release_claim(specialist_id=specialist) is True
    assert isinstance(ticket.pull_events()[0], TicketClaimReleased)
    assert ticket.assigned_specialist_id is None and ticket.specialist_claimed_at is None


def test_claim_requires_escalated_status():
    ticket = _escalated_ticket()
    ticket.status = S.ASSIGNED_L1
    with pytest.raises(InvalidTicketStateTransitionError, match="ESCALATED_L2"):
        ticket.claim_escalated(specialist_id=uuid.uuid4())


def test_resolve_escalated_adds_visible_solution_and_emits_both_events():
    ticket = _escalated_ticket()
    specialist = uuid.uuid4()

    comment = ticket.resolve_escalated(specialist_id=specialist, solution="  Se abrió el puerto 1723  ")

    assert ticket.status is S.RESOLVED and ticket.resolved_at is not None
    assert comment.content == "Se abrió el puerto 1723" and comment.is_internal_note is False
    # Sin reclamo previo queda registrado quién lo resolvió
    assert ticket.assigned_specialist_id == specialist
    events = ticket.pull_events()
    assert [type(e) for e in events] == [TicketStatusChanged, EscalatedTicketResolved]
    assert events[1].resolved_by == specialist and events[1].escalated_group == "REDES"


@pytest.mark.parametrize("solution", ["", "   ", "x" * (MAX_SOLUTION_LENGTH + 1)])
def test_resolve_escalated_validates_solution(solution):
    with pytest.raises(InvalidTicketDataError):
        _escalated_ticket().resolve_escalated(specialist_id=uuid.uuid4(), solution=solution)


def test_status_change_from_escalated_to_resolved_also_emits_escalated_resolved():
    ticket = _escalated_ticket(group=None)
    actor = uuid.uuid4()
    ticket.change_status(S.RESOLVED, changed_by=actor)
    events = ticket.pull_events()
    assert isinstance(events[-1], EscalatedTicketResolved) and events[-1].escalated_group is None
    # El sistema (changed_by=None) no emite el evento de resolución del especialista
    system = _escalated_ticket()
    system.change_status(S.RESOLVED, changed_by=None)
    assert not any(isinstance(e, EscalatedTicketResolved) for e in system.pull_events())


# --- API (integración) ----------------------------------------------------------------------------------------


def _user(db_session, workspace_id, role, name, group=None) -> UserModel:
    user = UserModel(
        id=uuid.uuid4(), workspace_id=workspace_id, full_name=name,
        email=f"{uuid.uuid4().hex[:8]}@l2.pe", password_hash=FAKE_HASH, role=role, department="TI",
        specialist_group=group,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture()
def l2(db_session, workspace_and_users, auth_headers):
    workspace, collaborator, analyst = workspace_and_users
    users = {
        "collaborator": collaborator,
        "analyst": analyst,
        "redes": _user(db_session, workspace.id, RoleName.SPECIALIST_L2, "Rosa Redes", SpecialistGroup.REDES),
        "redes2": _user(db_session, workspace.id, RoleName.SPECIALIST_L2, "Raúl Redes", SpecialistGroup.REDES),
        "seguridad": _user(db_session, workspace.id, RoleName.SPECIALIST_L2, "Sara Seguridad", SpecialistGroup.SEGURIDAD),
    }
    repo = SqlAlchemyTicketRepository(db_session)

    def make(status=S.ESCALATED_L2, group=SpecialistGroup.REDES, title="VPN error 809", claimed_by=None):
        ticket = Ticket.register(
            workspace_id=workspace.id, reporter_id=collaborator.id, title=title,
            description="Al conectar aparece el error 809", impact_level=ImpactLevel.HIGH,
        )
        ticket.pull_events()
        ticket.status = status
        ticket.priority = TicketPriority.HIGH
        ticket.assigned_analyst_id = analyst.id if status is not S.PENDING_ASSIGNMENT else None
        ticket.escalated_group = group if status is S.ESCALATED_L2 else None
        ticket.escalated_at = datetime.now(UTC) if status is S.ESCALATED_L2 else None
        if claimed_by:
            ticket.assigned_specialist_id = users[claimed_by].id
            ticket.specialist_claimed_at = datetime.now(UTC)
        return repo.save(ticket)

    return {
        "workspace": workspace,
        "users": users,
        "headers": {k: auth_headers(db_session, u) for k, u in users.items()},
        "make": make,
    }


def _audit(db_session, ticket_id, event_type):
    return db_session.execute(
        text("SELECT actor_id, detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = :e"),
        {"t": ticket_id, "e": event_type},
    ).all()


def test_specialist_claims_releases_and_audits(api_client, db_session, l2):
    ticket = l2["make"]()
    url = f"/api/v1/tickets/{ticket.id}/claim"

    claimed = api_client.post(url, headers=l2["headers"]["redes"])
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["assigned_specialist_id"] == str(l2["users"]["redes"].id)
    assert claimed.json()["specialist_claimed_at"] is not None
    # Idempotente: no duplica el evento
    assert api_client.post(url, headers=l2["headers"]["redes"]).status_code == 200
    [(actor, detail)] = _audit(db_session, ticket.id, "TicketClaimedBySpecialist")
    assert actor == l2["users"]["redes"].id and detail == {"escalated_group": "REDES"}

    released = api_client.delete(url, headers=l2["headers"]["redes"])
    assert released.status_code == 200 and released.json()["assigned_specialist_id"] is None
    assert released.json()["status"] == "ESCALATED_L2"
    assert len(_audit(db_session, ticket.id, "TicketClaimReleased")) == 1
    assert api_client.delete(url, headers=l2["headers"]["redes"]).status_code == 200  # idempotente


def test_claim_guards_return_403_404_409_and_422(api_client, l2):
    h = l2["headers"]
    ticket = l2["make"](claimed_by="redes")
    url = f"/api/v1/tickets/{ticket.id}/claim"

    conflict = api_client.post(url, headers=h["redes2"])
    assert conflict.status_code == 409
    assert conflict.json()["type"] == "urn:tracehelp:problems:ticket-claimed-by-another-specialist"
    assert api_client.delete(url, headers=h["redes2"]).status_code == 409
    assert api_client.post(url, headers=h["seguridad"]).status_code == 403  # otro grupo
    assert api_client.post(url, headers=h["analyst"]).status_code == 403  # sin tickets:resolve_escalated
    assert api_client.post(f"/api/v1/tickets/{uuid.uuid4()}/claim", headers=h["redes"]).status_code == 404
    not_escalated = l2["make"](status=S.ASSIGNED_L1)
    assert api_client.post(f"/api/v1/tickets/{not_escalated.id}/claim", headers=h["redes"]).status_code == 422


def test_claim_by_another_blocks_resolve_return_and_patch(api_client, l2):
    h = l2["headers"]
    ticket = l2["make"](claimed_by="redes")
    base = f"/api/v1/tickets/{ticket.id}"
    assert api_client.post(f"{base}/resolve-escalated", json={"solution": "Reinicio del túnel"}, headers=h["redes2"]).status_code == 409
    assert api_client.post(f"{base}/return-to-l1", json={"requested_info": "Captura de ipconfig"}, headers=h["redes2"]).status_code == 409
    assert api_client.patch(f"{base}/status", json={"status": "RESOLVED"}, headers=h["redes2"]).status_code == 409
    # Quien lo tomó sí puede devolverlo a L1
    back = api_client.post(f"{base}/return-to-l1", json={"requested_info": "Captura de ipconfig"}, headers=h["redes"])
    assert back.status_code == 200 and back.json()["assigned_specialist_id"] is None


def test_resolve_escalated_notifies_collaborator_and_shows_solution(api_client, db_session, l2, fake_email_sender):
    h = l2["headers"]
    ticket = l2["make"](claimed_by="redes")
    response = api_client.post(
        f"/api/v1/tickets/{ticket.id}/resolve-escalated",
        json={"solution": "Se habilitó el puerto 1723 en el firewall perimetral."},
        headers=h["redes"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "RESOLVED" and body["resolved_at"] is not None

    detail = api_client.get(f"/api/v1/tickets/{ticket.id}", headers=h["collaborator"]).json()
    assert detail["comments"][-1]["content"] == "Se habilitó el puerto 1723 en el firewall perimetral."
    assert detail["assigned_specialist_name"] == "Rosa Redes"

    notifications = api_client.get("/api/v1/notifications", headers=h["collaborator"]).json()
    assert [n["type"] for n in notifications["items"]] == ["ESCALATED_TICKET_RESOLVED"]
    [(actor, audit_detail)] = _audit(db_session, ticket.id, "EscalatedTicketResolved")
    assert actor == l2["users"]["redes"].id and audit_detail == {"escalated_group": "REDES"}


def test_resolve_escalated_validates_body_role_and_state(api_client, l2):
    h = l2["headers"]
    ticket = l2["make"]()
    url = f"/api/v1/tickets/{ticket.id}/resolve-escalated"
    assert api_client.post(url, json={"solution": "ok"}, headers=h["redes"]).status_code == 422  # < 5 caracteres
    assert api_client.post(url, json={}, headers=h["redes"]).status_code == 422
    assert api_client.post(url, json={"solution": "Solución larga"}, headers=h["analyst"]).status_code == 403
    assert api_client.post(url, json={"solution": "Solución larga"}, headers=h["collaborator"]).status_code == 403
    resolved = l2["make"](status=S.RESOLVED)
    assert api_client.post(
        f"/api/v1/tickets/{resolved.id}/resolve-escalated", json={"solution": "Solución larga"}, headers=h["redes"]
    ).status_code == 422


def test_escalated_tab_shows_only_the_specialist_group_and_ungrouped(api_client, l2):
    redes = l2["make"](title="Redes")
    sin_grupo = l2["make"](group=None, title="Sin grupo")
    l2["make"](group=SpecialistGroup.SEGURIDAD, title="Seguridad")

    as_redes = api_client.get("/api/v1/tickets/queue?scope=escalated", headers=l2["headers"]["redes"]).json()
    assert {t["id"] for t in as_redes["items"]} == {str(redes.id), str(sin_grupo.id)}
    assert {t["escalated_group"] for t in as_redes["items"]} == {"REDES", None}
    # El analista L1 sigue viendo todos los escalados del workspace (seguimiento)
    as_analyst = api_client.get("/api/v1/tickets/queue?scope=escalated", headers=l2["headers"]["analyst"]).json()
    assert as_analyst["total"] == 3


def test_specialists_do_not_take_or_receive_level_1_tickets(api_client, l2):
    h = l2["headers"]
    pending = l2["make"](status=S.PENDING_ASSIGNMENT, title="Pendiente L1")
    take = api_client.patch(f"/api/v1/tickets/{pending.id}/status", json={"status": "ASSIGNED_L1"}, headers=h["redes"])
    assert take.status_code == 403
    assert "tickets:attend_l1" in take.json()["detail"]
    assign_self = api_client.post(f"/api/v1/tickets/{pending.id}/assign", json={}, headers=h["redes"])
    assert assign_self.status_code == 403
    to_specialist = api_client.post(
        f"/api/v1/tickets/{pending.id}/assign", json={"analyst_id": str(l2["users"]["redes"].id)}, headers=h["analyst"]
    )
    assert to_specialist.status_code == 400
    assert to_specialist.json()["detail"] == "Solo se pueden asignar tickets a analistas de Nivel 1."


def test_collaborator_message_on_claimed_ticket_notifies_the_specialist(api_client, l2, fake_email_sender):
    h = l2["headers"]
    ticket = l2["make"](claimed_by="redes")
    sent = api_client.post(f"/api/v1/tickets/{ticket.id}/messages", json={"content": "Sigue fallando"}, headers=h["collaborator"])
    assert sent.status_code == 201, sent.text
    inbox = api_client.get("/api/v1/notifications", headers=h["redes"]).json()
    assert [n["type"] for n in inbox["items"]] == ["MESSAGE_POSTED"]


def test_openapi_documents_l2_endpoints(api_client):
    paths = api_client.get("/openapi.json").json()["paths"]
    assert {"post", "delete"} <= set(paths["/api/v1/tickets/{ticket_id}/claim"])
    assert "409" in paths["/api/v1/tickets/{ticket_id}/resolve-escalated"]["post"]["responses"]
