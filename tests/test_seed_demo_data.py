"""Pruebas del seed de demostración con 72 tickets históricos idempotentes (T106, US20)."""
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text

from app.analytics.application.knowledge_gap_service import KnowledgeGapService
from app.analytics.application.metrics_service import MetricsService
from app.analytics.infrastructure.persistence.helpdesk_metrics_reader import SqlAlchemyHelpdeskMetricsReader
from app.analytics.infrastructure.persistence.knowledge_gap_repository import SqlAlchemyKnowledgeGapRepository
from app.analytics.infrastructure.persistence.low_confidence_alert_reader import SqlAlchemyLowConfidenceAlertReader
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.iam.domain.value_objects import PasswordHash
from app.iam.infrastructure.persistence.models import UserModel, WorkspaceModel
from tests.conftest import FAKE_HASH
from app.scripts import seed_demo_data
from app.scripts.demo_ticket_history import CODE_PREFIX, TOTAL_TICKETS


@pytest.fixture()
def seeded(db_session, monkeypatch):
    # bcrypt real es lento: un hash barato basta para las pruebas
    monkeypatch.setattr(seed_demo_data.BcryptPasswordHasher, "hash", lambda self, plain: PasswordHash(FAKE_HASH))
    seed_demo_data.seed("TraceHelp2026", session=db_session)
    workspace = db_session.scalars(select(WorkspaceModel).where(WorkspaceModel.subdomain == "demo")).one()
    return workspace


def _count(db_session, workspace_id) -> int:
    return db_session.scalar(
        select(func.count()).select_from(TicketModel).where(
            TicketModel.workspace_id == workspace_id, TicketModel.external_itsm_id.like(f"{CODE_PREFIX}%")
        )
    )


def test_seed_creates_72_coded_tickets_and_is_idempotent(db_session, seeded, capsys):
    assert _count(db_session, seeded.id) == TOTAL_TICKETS
    codes = set(db_session.scalars(select(TicketModel.external_itsm_id).where(TicketModel.workspace_id == seeded.id)))
    assert {f"demo-seed-{i:03d}" for i in range(1, 73)} <= codes

    seed_demo_data.seed("TraceHelp2026", session=db_session)
    assert _count(db_session, seeded.id) == TOTAL_TICKETS
    assert "Tickets históricos creados: 0" in capsys.readouterr().out
    emails = db_session.scalars(select(UserModel.email).where(UserModel.workspace_id == seeded.id)).all()
    assert len(emails) == len(set(emails)) == len(seed_demo_data.USERS)


def test_seed_covers_every_lifecycle_needed_by_the_dashboard(db_session, seeded):
    rows = db_session.execute(
        text(
            "SELECT status, current_tier, count(*) AS n FROM helpdesk_tickets WHERE workspace_id = :ws "
            "GROUP BY status, current_tier"
        ),
        {"ws": seeded.id},
    ).all()
    by = {(r.status, r.current_tier): r.n for r in rows}
    assert by.get(("CLOSED", "SELF_SERVICE"), 0) >= 15
    assert by.get(("CLOSED", "TIER_L2"), 0) >= 3
    assert sum(n for (status, _), n in by.items() if status in ("PENDING_ASSIGNMENT", "ASSIGNED_L1", "ESCALATED_L2", "REOPENED")) == 7
    assert by.get(("RESOLVED", "TIER_L1"), 0) == 1

    # El último cambio del historial coincide con el estado de cada ticket
    mismatched = db_session.scalar(
        text(
            """
            SELECT count(*) FROM helpdesk_tickets t
            WHERE t.workspace_id = :ws AND t.status <> (
                SELECT h.new_status FROM helpdesk_ticket_status_history h
                WHERE h.ticket_id = t.id ORDER BY h.changed_at DESC LIMIT 1
            )
            """
        ),
        {"ws": seeded.id},
    )
    assert mismatched == 0
    reopened = db_session.scalar(
        text("SELECT count(*) FROM helpdesk_ticket_ratings WHERE workspace_id = :ws AND outcome = 'REOPENED'"),
        {"ws": seeded.id},
    )
    assert reopened >= 2


def test_seed_feeds_metrics_knowledge_gaps_and_ready_to_approve(db_session, seeded):
    view = MetricsService(SqlAlchemyHelpdeskMetricsReader(db_session)).metrics(seeded.id)
    m = view.metrics
    assert m.has_data and m.total_tickets >= 20
    assert m.deflection_rate and m.csat_average and m.sla_compliance_rate is not None
    assert m.roi.estimated_savings > 0
    assert set(view.available_departments) == {"Finanzas", "Ventas", "Operaciones", "Recursos Humanos"}

    analysis = KnowledgeGapService(
        db_session, SqlAlchemyKnowledgeGapRepository(db_session), SqlAlchemyLowConfidenceAlertReader(db_session),
    ).analyze(seeded.id)  # ventana por defecto de 30 días: la demo muestra los temas VPN e impresora
    assert (analysis.total_alerts, analysis.candidates) == (7, 2)

    ready = db_session.scalar(
        text(
            "SELECT count(*) FROM triage_diagnoses d JOIN helpdesk_tickets t ON t.id = d.ticket_id "
            "WHERE t.workspace_id = :ws AND d.review_status = 'PENDING_REVIEW' AND d.outcome = 'ANSWERED' "
            "AND t.status IN ('PENDING_ASSIGNMENT', 'ASSIGNED_L1')"
        ),
        {"ws": seeded.id},
    )
    assert ready >= 1


def test_history_is_relative_to_the_seed_date(db_session, seeded):
    newest = db_session.scalar(
        select(func.max(TicketModel.created_at)).where(TicketModel.workspace_id == seeded.id)
    )
    oldest = db_session.scalar(
        select(func.min(TicketModel.created_at)).where(TicketModel.workspace_id == seeded.id)
    )
    now = datetime.now(UTC)
    assert (now - newest).days <= 3 and 80 <= (now - oldest).days <= 90
