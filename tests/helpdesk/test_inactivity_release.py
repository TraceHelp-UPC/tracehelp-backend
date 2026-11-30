"""Pruebas del job de liberación por inactividad del analista (US16 escenario 2, T73)."""
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.analytics.application.audit_log_service import AuditEventHandler
from app.helpdesk.application.inactivity_release_service import InactivityReleaseService
from app.helpdesk.domain.enums import ImpactLevel, TicketStatus
from app.helpdesk.domain.events import TicketReleasedForInactivity, TicketStatusChanged
from app.helpdesk.domain.exceptions import InvalidTicketStateTransitionError
from app.helpdesk.domain.ticket import Ticket, TicketComment, TicketStatusChange
from app.helpdesk.infrastructure.automatic_assignment_handler import AutomaticAssignmentHandler
from app.helpdesk.infrastructure.iam_business_rules import IamBusinessRulesProvider
from app.helpdesk.infrastructure.persistence.inactive_ticket_reader import SqlAlchemyInactiveTicketReader
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import AvailabilityStatus, RoleName
from app.iam.infrastructure.persistence.models import UserModel, WorkspaceModel
from app.shared.domain.aggregate_root import DomainEvent
from app.shared.infrastructure.event_bus import InMemoryEventBus
from app.shared.infrastructure.pii_masker import RegexSpacyPiiMasker
from tests.conftest import FAKE_HASH

S = TicketStatus
NOW = datetime.now(UTC)


def test_release_for_inactivity_only_from_assigned_l1():
    ticket = Ticket.register(
        workspace_id=uuid.uuid4(), reporter_id=uuid.uuid4(), title="VPN", description="x", impact_level=ImpactLevel.LOW
    )
    with pytest.raises(InvalidTicketStateTransitionError):
        ticket.release_for_inactivity(inactive_minutes=40, threshold_minutes=30)
    analyst = uuid.uuid4()
    ticket.status, ticket.assigned_analyst_id = S.ASSIGNED_L1, analyst
    ticket.pull_events()
    ticket.release_for_inactivity(inactive_minutes=40, threshold_minutes=30)
    changed, released = ticket.pull_events()
    assert isinstance(changed, TicketStatusChanged) and changed.changed_by is None
    assert changed.previous_assignee_id == analyst and changed.reason.startswith("Liberado por inactividad del analista (40 min")
    assert isinstance(released, TicketReleasedForInactivity) and released.previous_analyst_id == analyst
    assert ticket.status is S.PENDING_ASSIGNMENT and ticket.assigned_analyst_id is None


@pytest.fixture()
def env(db_session):
    workspace = WorkspaceModel(id=uuid.uuid4(), name="Empresa Inactiva", subdomain=f"inact-{uuid.uuid4().hex[:6]}")
    db_session.add(workspace)
    db_session.flush()

    def user(role, name, available=True):
        model = UserModel(
            id=uuid.uuid4(), workspace_id=workspace.id, full_name=name, email=f"{uuid.uuid4().hex[:8]}@inact.pe",
            password_hash=FAKE_HASH, role=role, department="TI",
            availability_status=AvailabilityStatus.AVAILABLE if available else AvailabilityStatus.UNAVAILABLE,
        )
        db_session.add(model)
        db_session.flush()
        return model

    users = {
        "collaborator": user(RoleName.COLLABORATOR, "Carlos"),
        "idle": user(RoleName.ANALYST_L1, "Ana Inactiva"),
        "other": user(RoleName.ANALYST_L1, "Beto Disponible"),
    }
    repo = SqlAlchemyTicketRepository(db_session)

    def ticket(*, status=S.ASSIGNED_L1, assigned_minutes_ago=40, analyst_comment_ago=None, collaborator_comment_ago=None):
        t = Ticket.register(
            workspace_id=workspace.id, reporter_id=users["collaborator"].id, title="Outlook no abre",
            description="Error al abrir", impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        assigned_at = NOW - timedelta(minutes=assigned_minutes_ago)
        t.status, t.assigned_analyst_id, t.updated_at = status, users["idle"].id, assigned_at
        t.status_history.append(
            TicketStatusChange(S.PENDING_ASSIGNMENT, S.ASSIGNED_L1, users["idle"].id, changed_at=assigned_at)
        )
        if analyst_comment_ago is not None:
            t.comments.append(TicketComment(author_id=users["idle"].id, content="Revisando",
                                            created_at=NOW - timedelta(minutes=analyst_comment_ago)))
        if collaborator_comment_ago is not None:
            t.comments.append(TicketComment(author_id=users["collaborator"].id, content="¿Novedades?",
                                            created_at=NOW - timedelta(minutes=collaborator_comment_ago)))
        return repo.save(t)

    bus = InMemoryEventBus()
    session_factory = lambda: contextlib.nullcontext(db_session)  # noqa: E731
    masker = RegexSpacyPiiMasker("clave-de-pruebas-del-sello-pii-0123456789", spacy_model=None)
    bus.subscribe(DomainEvent, AuditEventHandler(session_factory=session_factory, masker=masker))
    bus.subscribe(DomainEvent, AutomaticAssignmentHandler(session_factory=session_factory, events=bus))

    def run():
        return InactivityReleaseService(
            db_session,
            repo,
            SqlAlchemyInactiveTicketReader(db_session),
            IamBusinessRulesProvider.for_session(db_session),
            bus,
            clock=lambda: NOW,
        ).run()

    return {"workspace": workspace, "users": users, "ticket": ticket, "run": run}


def _state(db_session, ticket_id):
    model = db_session.get(TicketModel, ticket_id)
    db_session.refresh(model)
    return model.status, model.assigned_analyst_id


def test_idle_ticket_is_released_and_reassigned_to_another_analyst(db_session, env):
    ticket = env["ticket"](assigned_minutes_ago=40, collaborator_comment_ago=2)  # el colaborador no cuenta
    summary = env["run"]()

    assert ticket.id in summary.released
    assert _state(db_session, ticket.id) == (S.ASSIGNED_L1, env["users"]["other"].id)
    reasons = db_session.execute(
        text("SELECT reason FROM helpdesk_ticket_status_history WHERE ticket_id = :t ORDER BY changed_at"),
        {"t": ticket.id},
    ).scalars().all()
    assert reasons[-2].startswith("Liberado por inactividad del analista (40 min")
    assert reasons[-1].startswith("Asignación automática por carga")
    detail = db_session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE ticket_id = :t AND event_type = 'TicketReleasedForInactivity'"),
        {"t": ticket.id},
    ).scalar_one()
    assert detail == {"previous_analyst_id": str(env["users"]["idle"].id), "inactive_minutes": 40, "threshold_minutes": 30}


def test_recent_analyst_activity_keeps_the_ticket(db_session, env):
    commented = env["ticket"](assigned_minutes_ago=120, analyst_comment_ago=10)
    fresh = env["ticket"](assigned_minutes_ago=10)
    summary = env["run"]()
    assert summary.released == []
    assert _state(db_session, commented.id)[0] is S.ASSIGNED_L1
    assert _state(db_session, fresh.id)[0] is S.ASSIGNED_L1


def test_workspace_threshold_and_status_scope(db_session, env):
    db_session.execute(
        text("INSERT INTO iam_workspace_settings (workspace_id, inactivity_release_minutes) VALUES (:ws, 60)"),
        {"ws": env["workspace"].id},
    )
    under_threshold = env["ticket"](assigned_minutes_ago=45)
    reopened = env["ticket"](status=S.REOPENED, assigned_minutes_ago=600)
    escalated = env["ticket"](status=S.ESCALATED_L2, assigned_minutes_ago=600)
    over_threshold = env["ticket"](assigned_minutes_ago=61)

    summary = env["run"]()
    assert summary.released == [over_threshold.id]
    assert _state(db_session, under_threshold.id)[0] is S.ASSIGNED_L1
    assert _state(db_session, reopened.id)[0] is S.REOPENED
    assert _state(db_session, escalated.id)[0] is S.ESCALATED_L2


def test_ticket_stays_pending_when_only_the_idle_analyst_is_available(db_session, env):
    env["users"]["other"].availability_status = AvailabilityStatus.UNAVAILABLE
    db_session.flush()
    ticket = env["ticket"]()
    env["run"]()
    assert _state(db_session, ticket.id) == (S.PENDING_ASSIGNMENT, None)


def test_lock_rechecks_that_the_ticket_did_not_change_hands(db_session, env):
    ticket = env["ticket"]()
    reader = SqlAlchemyInactiveTicketReader(db_session)
    assert reader.lock_if_still_assigned(ticket.id, env["users"]["idle"].id) is True
    assert reader.lock_if_still_assigned(ticket.id, env["users"]["other"].id) is False


def test_scheduled_job_releases_with_the_global_bus(api_client, monkeypatch, db_session, env):
    from app.core import database
    from app.helpdesk.infrastructure import jobs

    ticket = env["ticket"]()
    monkeypatch.setattr(database, "SessionLocal", lambda: contextlib.nullcontext(db_session))
    jobs.release_inactive_tickets()
    assert _state(db_session, ticket.id) == (S.ASSIGNED_L1, env["users"]["other"].id)
