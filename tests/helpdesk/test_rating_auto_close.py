"""Pruebas de la confirmación, calificación 1-5 y cierre automático de tickets (US18, T88, migración 0017)."""
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text

from app.helpdesk.application.auto_close_service import AutoCloseService
from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.events import TicketAutoClosed, TicketRated, TicketStatusChanged
from app.helpdesk.domain.exceptions import (
    InvalidTicketDataError,
    InvalidTicketStateTransitionError,
    TicketStatusChangeForbiddenError,
)
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.domain.value_objects import SatisfactionRating
from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.resolved_ticket_reader import SqlAlchemyResolvedTicketReader
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel
from app.shared.infrastructure.event_bus import event_bus
from tests.conftest import FAKE_HASH

S = TicketStatus
NOW = datetime.now(UTC)


def _resolved_ticket(priority=TicketPriority.MEDIUM) -> Ticket:
    ticket = Ticket.register(
        workspace_id=uuid.uuid4(), reporter_id=uuid.uuid4(), title="VPN", description="x", impact_level=ImpactLevel.LOW
    )
    ticket.pull_events()
    ticket.status, ticket.priority, ticket.resolved_at = S.RESOLVED, priority, NOW
    return ticket


# --- Dominio (unitarias) ------------------------------------------------------------------------------------


@pytest.mark.parametrize("stars", [0, 6, True, "5", 3.5])
def test_satisfaction_rating_rejects_invalid_stars(stars):
    with pytest.raises(InvalidTicketDataError):
        SatisfactionRating(stars=stars)


def test_satisfaction_rating_cleans_comment_and_limits_length():
    assert SatisfactionRating(stars=4, comment="  ok  ").comment == "ok"
    assert SatisfactionRating(stars=4, comment="   ").comment is None
    with pytest.raises(InvalidTicketDataError):
        SatisfactionRating(stars=4, comment="x" * 1001)
    assert SatisfactionRating(stars=2).problem_persists and not SatisfactionRating(stars=3).problem_persists


def test_good_rating_closes_the_ticket():
    ticket = _resolved_ticket()
    entry = ticket.rate(reporter_id=ticket.reporter_id, rating=SatisfactionRating(stars=4, comment="Gracias"))
    assert ticket.status is S.CLOSED and ticket.closed_at is not None
    assert entry.outcome is S.CLOSED and entry.resolved_at == NOW and ticket.latest_rating == entry
    changed, rated = ticket.pull_events()
    assert isinstance(changed, TicketStatusChanged) and changed.changed_by == ticket.reporter_id
    assert isinstance(rated, TicketRated) and rated.stars == 4 and rated.has_comment and rated.outcome == "CLOSED"


@pytest.mark.parametrize(("before", "after"), [(TicketPriority.LOW, TicketPriority.HIGH), (TicketPriority.CRITICAL, TicketPriority.CRITICAL)])
def test_bad_rating_reopens_with_at_least_high_priority(before, after):
    ticket = _resolved_ticket(before)
    ticket.rate(reporter_id=ticket.reporter_id, rating=SatisfactionRating(stars=1))
    assert ticket.status is S.REOPENED and ticket.resolved_at is None and ticket.priority is after
    assert "el problema persiste" in ticket.status_history[-1].reason


def test_rate_guards_reporter_and_status():
    ticket = _resolved_ticket()
    with pytest.raises(TicketStatusChangeForbiddenError):
        ticket.rate(reporter_id=uuid.uuid4(), rating=SatisfactionRating(stars=5))
    ticket.status = S.CLOSED
    with pytest.raises(InvalidTicketStateTransitionError):
        ticket.rate(reporter_id=ticket.reporter_id, rating=SatisfactionRating(stars=5))


def test_auto_close_only_from_resolved():
    ticket = _resolved_ticket()
    ticket.auto_close(hours_without_confirmation=80, threshold_hours=72)
    changed, closed = ticket.pull_events()
    assert changed.changed_by is None and isinstance(closed, TicketAutoClosed) and closed.threshold_hours == 72
    with pytest.raises(InvalidTicketStateTransitionError):
        ticket.auto_close(hours_without_confirmation=1, threshold_hours=72)


# --- Integración --------------------------------------------------------------------------------------------


@pytest.fixture()
def rating_env(db_session, workspace_and_users, auth_headers):
    workspace, collaborator, analyst = workspace_and_users
    repo = SqlAlchemyTicketRepository(db_session)

    def ticket(status=S.RESOLVED, *, analyst_assigned=True, resolved_hours_ago=1, priority=TicketPriority.MEDIUM):
        t = Ticket.register(
            workspace_id=workspace.id, reporter_id=collaborator.id, title="Outlook no sincroniza",
            description="Error 0x800", impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        t.status, t.priority = status, priority
        t.assigned_analyst_id = analyst.id if analyst_assigned else None
        t.resolved_at = NOW - timedelta(hours=resolved_hours_ago) if status is S.RESOLVED else None
        return repo.save(t)

    return {
        "workspace": workspace,
        "collaborator": collaborator,
        "analyst": analyst,
        "ticket": ticket,
        "headers": {"collaborator": auth_headers(db_session, collaborator), "analyst": auth_headers(db_session, analyst)},
    }


def _rate(api_client, env, ticket, body, who="collaborator"):
    return api_client.post(f"/api/v1/tickets/{ticket.id}/rating", json=body, headers=env["headers"][who])


def test_collaborator_rates_and_closes_with_audit_without_comment_text(api_client, db_session, rating_env):
    ticket = rating_env["ticket"]()
    response = _rate(api_client, rating_env, ticket, {"stars": 5, "comment": "Mi clave es Secreta123"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticket"]["status"] == "CLOSED" and body["ticket"]["closed_at"] is not None
    assert body["rating"]["stars"] == 5 and body["rating"]["outcome"] == "CLOSED"

    detail = api_client.get(f"/api/v1/tickets/{ticket.id}", headers=rating_env["headers"]["collaborator"]).json()
    assert detail["latest_rating"]["comment"] == "Mi clave es Secreta123"

    audit = db_session.execute(
        text("SELECT actor_id, detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = 'TicketRated'"),
        {"t": ticket.id},
    ).one()
    assert audit.actor_id == rating_env["collaborator"].id
    assert audit.detail == {"stars": 5, "outcome": "CLOSED", "has_comment": True}
    assert "Secreta123" not in str(audit.detail)


def test_low_rating_reopens_for_the_same_analyst_with_high_priority(api_client, db_session, rating_env):
    ticket = rating_env["ticket"](priority=TicketPriority.LOW)
    body = _rate(api_client, rating_env, ticket, {"stars": 2}).json()
    assert body["ticket"]["status"] == "REOPENED" and body["ticket"]["priority"] == "HIGH"
    assert body["ticket"]["assigned_analyst_id"] == str(rating_env["analyst"].id)
    mine = api_client.get("/api/v1/tickets/queue?scope=mine", headers=rating_env["headers"]["analyst"]).json()
    assert str(ticket.id) in {t["id"] for t in mine["items"]}


def test_reopened_ticket_without_analyst_is_assigned_by_load(api_client, db_session, rating_env):
    ticket = rating_env["ticket"](analyst_assigned=False)  # p. ej. resuelto por autoservicio
    assert _rate(api_client, rating_env, ticket, {"stars": 1}).status_code == 200
    model = db_session.get(TicketModel, ticket.id)
    db_session.refresh(model)
    assert model.status is S.ASSIGNED_L1 and model.assigned_analyst_id == rating_env["analyst"].id


def test_rating_validations_and_permissions(api_client, rating_env):
    resolved = rating_env["ticket"]()
    assert _rate(api_client, rating_env, resolved, {"stars": 5}, who="analyst").status_code == 403
    assert _rate(api_client, rating_env, resolved, {"stars": 6}).status_code == 422
    assert _rate(api_client, rating_env, resolved, {"stars": "5"}).status_code == 422
    assert _rate(api_client, rating_env, resolved, {"stars": 4, "comment": "x" * 1001}).status_code == 422
    assigned = rating_env["ticket"](S.ASSIGNED_L1)
    not_resolved = _rate(api_client, rating_env, assigned, {"stars": 4})
    assert not_resolved.status_code == 422
    assert not_resolved.json()["type"] == "urn:tracehelp:problems:invalid-ticket-state-transition"
    missing = api_client.post(f"/api/v1/tickets/{uuid.uuid4()}/rating", json={"stars": 4}, headers=rating_env["headers"]["collaborator"])
    assert missing.status_code == 404


def test_each_resolution_cycle_keeps_its_rating(api_client, db_session, rating_env):
    ticket = rating_env["ticket"]()
    _rate(api_client, rating_env, ticket, {"stars": 1})
    model = db_session.get(TicketModel, ticket.id)
    db_session.refresh(model)
    model.status, model.resolved_at = S.RESOLVED, NOW
    db_session.flush()
    _rate(api_client, rating_env, ticket, {"stars": 4})
    stars = db_session.execute(
        text("SELECT stars, outcome FROM helpdesk_ticket_ratings WHERE ticket_id = :t ORDER BY created_at"),
        {"t": ticket.id},
    ).all()
    assert [(r.stars, r.outcome) for r in stars] == [(1, "REOPENED"), (4, "CLOSED")]


def _auto_close(db_session):
    return AutoCloseService(
        db_session,
        SqlAlchemyTicketRepository(db_session),
        SqlAlchemyResolvedTicketReader(db_session),
        IamBusinessRulesProvider.for_session(db_session),
        event_bus,
    ).run()


def test_auto_close_job_closes_only_after_the_workspace_threshold(api_client, db_session, rating_env, fake_email_sender):
    old = rating_env["ticket"](resolved_hours_ago=80)
    recent = rating_env["ticket"](resolved_hours_ago=10)
    summary = _auto_close(db_session)
    assert old.id in summary.closed and recent.id not in summary.closed

    closed = db_session.get(TicketModel, old.id)
    db_session.refresh(closed)
    assert closed.status is S.CLOSED and closed.closed_at is not None
    history = api_client.get(f"/api/v1/tickets/{old.id}/history", headers=rating_env["headers"]["collaborator"]).json()
    assert history["items"][-1]["changed_by_name"] == "Sistema"
    assert history["items"][-1]["reason"] == "Cerrado automáticamente: sin confirmación del colaborador en 72 h"
    audit = db_session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = 'TicketAutoClosed'"),
        {"t": old.id},
    ).scalar_one()
    assert audit == {"hours_without_confirmation": 80, "threshold_hours": 72}
    inbox = api_client.get("/api/v1/notifications", headers=rating_env["headers"]["collaborator"]).json()
    assert any(n["title"].endswith("Cerrado") for n in inbox["items"])

    # Con un plazo de 6 h por workspace, el de hace 10 h también se cierra
    from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache

    db_session.execute(
        text("INSERT INTO iam_workspace_settings (workspace_id, auto_close_resolved_hours) VALUES (:ws, 6)"),
        {"ws": rating_env["workspace"].id},
    )
    get_workspace_settings_cache().invalidate(rating_env["workspace"].id)  # PUT /config/business-rules lo hace solo
    assert recent.id in _auto_close(db_session).closed


def test_scheduled_auto_close_job(api_client, monkeypatch, db_session, rating_env):
    from app.core import database
    from app.helpdesk.infrastructure import jobs

    old = rating_env["ticket"](resolved_hours_ago=100)
    monkeypatch.setattr(database, "SessionLocal", lambda: contextlib.nullcontext(db_session))
    jobs.auto_close_resolved_tickets()
    model = db_session.get(TicketModel, old.id)
    db_session.refresh(model)
    assert model.status is S.CLOSED


def test_migration_0017_creates_ratings_table(db_session):
    inspector = inspect(db_session.connection())
    assert "helpdesk_ticket_ratings" in inspector.get_table_names()
    checks = {c["name"] for c in inspector.get_check_constraints("helpdesk_ticket_ratings")}
    assert {"ck_helpdesk_ticket_ratings_stars_range", "ck_helpdesk_ticket_ratings_outcome"} <= checks


def test_leader_cannot_rate_a_ticket_they_cannot_see(db_session, rating_env, auth_headers, api_client):
    leader = UserModel(
        id=uuid.uuid4(), workspace_id=rating_env["workspace"].id, full_name="Líder", email=f"{uuid.uuid4().hex[:8]}@r.pe",
        password_hash=FAKE_HASH, role=RoleName.IT_LEADER, department="TI",
    )
    db_session.add(leader)
    db_session.flush()
    ticket = rating_env["ticket"]()
    # El líder no es soporte ni el reportante: el ticket no le es visible
    response = api_client.post(f"/api/v1/tickets/{ticket.id}/rating", json={"stars": 5}, headers=auth_headers(db_session, leader))
    assert response.status_code == 404
