"""Pruebas de la detección de brechas de conocimiento (US22, T100, migración 0016)."""
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text

from app.analytics.domain.audit_entry import AuditEntry
from app.analytics.domain.exceptions import InvalidKnowledgeGapStatusError
from app.analytics.domain.knowledge_gap import (
    KnowledgeGap,
    KnowledgeGapDomainService,
    KnowledgeGapStatus,
    LowConfidenceAlert,
    keyword_for,
    normalize,
)
from app.analytics.infrastructure.persistence.audit_log_repository import SqlAlchemyAuditLogRepository
from app.helpdesk.domain.enums import ImpactLevel, TicketCategory
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.domain.enums import RoleName
from app.iam.infrastructure.persistence.models import UserModel
from tests.conftest import FAKE_HASH

GAPS = "/api/v1/analytics/knowledge-gaps"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def _alert(title, module=None, category="Red/VPN", score=0.4, days_ago=1, ticket_id=None):
    return LowConfidenceAlert(
        ticket_id=ticket_id or uuid.uuid4(),
        ticket_code="TK-0001",
        title=title,
        category=category,
        affected_module=module,
        best_score=score,
        occurred_at=NOW - timedelta(days=days_ago),
    )


# --- Dominio (unitarias) ------------------------------------------------------------------------------------


def test_normalize_and_keyword_prefer_module_then_first_meaningful_title_word():
    assert normalize("  Conexión   VPN ") == "conexion vpn"
    assert keyword_for("VPN Corporativa", "Error 809") == "vpn corporativa"
    assert keyword_for(None, "No puedo conectar a la VPN desde casa") == "vpn"
    assert keyword_for("", "Error 0x800 en Outlook") == "0x800"
    assert keyword_for(None, "No funciona el sistema") is None


def test_group_counts_topics_marks_candidates_and_dedupes_tickets():
    repeated = uuid.uuid4()
    alerts = [
        _alert("Error 809", "VPN corporativa", score=0.30, ticket_id=repeated),
        _alert("Error 809 otra vez", "VPN corporativa", score=0.50, ticket_id=repeated),  # mismo ticket
        _alert("Túnel cae", "vpn corporativa", score=0.45),
        _alert("Sin VPN", "VPN Corporativa", score=0.40),
        _alert("Outlook no sincroniza", None, category="Correo", score=0.2),
    ]
    groups = KnowledgeGapDomainService(min_occurrences=3).group(alerts)

    vpn, mail = groups
    assert vpn.topic_key == "red/vpn|vpn corporativa" and vpn.occurrences == 3 and vpn.is_candidate
    assert vpn.label == "Red/VPN · VPN corporativa"
    assert vpn.min_best_score == 0.30 and vpn.avg_best_score == pytest.approx(0.3833, abs=1e-4)
    assert len(vpn.sample()) == 3 and vpn.sample()[0]["occurred_at"] >= vpn.sample()[-1]["occurred_at"]
    assert mail.topic_key == "correo|outlook" and not mail.is_candidate


def test_knowledge_gap_apply_analysis_detects_once_goes_stale_and_reopens():
    service = KnowledgeGapDomainService(min_occurrences=2)
    [group] = service.group([_alert("a", "VPN"), _alert("b", "VPN")])
    gap = KnowledgeGap(workspace_id=uuid.uuid4(), topic_key=group.topic_key, category="Red/VPN", keyword="vpn", label="x")

    assert gap.apply_analysis(group, NOW) is True
    assert gap.apply_analysis(group, NOW) is False  # ya era candidato

    gap.change_status(KnowledgeGapStatus.DOCUMENTED, changed_by=uuid.uuid4(), note=" Manual v3 ", now=NOW)
    assert gap.status_note == "Manual v3"
    assert gap.apply_analysis(group, NOW + timedelta(hours=1)) is False  # alertas anteriores al cambio
    assert gap.status is KnowledgeGapStatus.DOCUMENTED

    [newer] = service.group([_alert("c", "VPN", days_ago=-1), _alert("d", "VPN")])
    assert gap.apply_analysis(newer, NOW + timedelta(days=2)) is True
    assert gap.status is KnowledgeGapStatus.OPEN and gap.status_changed_by is None

    gap.apply_analysis(None, NOW + timedelta(days=40))
    assert gap.occurrences == 0 and not gap.is_candidate and gap.sample_tickets == []


def test_change_status_validates_note_length():
    gap = KnowledgeGap(workspace_id=uuid.uuid4(), topic_key="k", category="Otro", keyword=None, label="x")
    with pytest.raises(InvalidKnowledgeGapStatusError):
        gap.change_status(KnowledgeGapStatus.DISMISSED, changed_by=uuid.uuid4(), note="x" * 501, now=NOW)


# --- Integración --------------------------------------------------------------------------------------------


@pytest.fixture()
def gaps_setup(db_session, workspace_and_users, auth_headers):
    workspace, collaborator, analyst = workspace_and_users
    leader = UserModel(
        id=uuid.uuid4(), workspace_id=workspace.id, full_name="Roberto Pérez", email=f"{uuid.uuid4().hex[:8]}@gaps.pe",
        password_hash=FAKE_HASH, role=RoleName.IT_LEADER, department="TI",
    )
    db_session.add(leader)
    db_session.flush()
    tickets = SqlAlchemyTicketRepository(db_session)
    audit = SqlAlchemyAuditLogRepository(db_session)
    now = datetime.now(UTC)

    def alert(title, module, category, *, via="diagnosis", score=0.35, days_ago=1):
        ticket = Ticket.register(
            workspace_id=workspace.id, reporter_id=collaborator.id, title=title, description="Sin evidencia",
            impact_level=ImpactLevel.MEDIUM, affected_module=module,
        )
        ticket.category = category
        tickets.save(ticket)
        when = now - timedelta(days=days_ago)
        if via == "diagnosis":
            db_session.execute(
                text(
                    "INSERT INTO triage_diagnoses (workspace_id, ticket_id, outcome, confidence_level, best_score, "
                    "review_status, created_at, updated_at) VALUES (:ws, :t, 'INSUFFICIENT_EVIDENCE', 'LOW_CONFIDENCE', "
                    ":s, 'NOT_APPLICABLE', :c, :c)"
                ),
                {"ws": workspace.id, "t": ticket.id, "s": score, "c": when},
            )
        else:
            audit.append(
                AuditEntry.record(
                    workspace_id=workspace.id, event_type="LowConfidenceAlertRaised", actor_id=None,
                    entity_type="ticket", entity_id=ticket.id, ticket_id=ticket.id,
                    detail={"best_score": score, "similarity_threshold": 0.68, "fragments_retrieved": 3},
                    occurred_at=when,
                )
            )
        return ticket

    alert("VPN error 809", "VPN corporativa", TicketCategory.NETWORK_VPN)
    alert("VPN cae cada hora", "VPN corporativa", TicketCategory.NETWORK_VPN, via="audit", score=0.41)
    alert("Túnel VPN lento", "vpn corporativa", TicketCategory.NETWORK_VPN, score=0.50)
    alert("Outlook no sincroniza", None, TicketCategory.EMAIL, via="audit")
    alert("VPN de hace meses", "VPN corporativa", TicketCategory.NETWORK_VPN, days_ago=60)  # fuera de la ventana
    db_session.flush()
    return {
        "workspace": workspace,
        "alert": alert,
        "headers": {"leader": auth_headers(db_session, leader), "analyst": auth_headers(db_session, analyst)},
    }


def _events(db_session, workspace_id):
    return db_session.execute(
        text("SELECT detail FROM analytics_audit_log WHERE workspace_id = :ws AND event_type = 'KnowledgeGapDetected'"),
        {"ws": workspace_id},
    ).scalars().all()


def test_analyze_groups_alerts_lists_candidates_and_audits_once(api_client, db_session, gaps_setup):
    headers = gaps_setup["headers"]["leader"]
    result = api_client.post(f"{GAPS}/analyze", headers=headers)
    assert result.status_code == 200, result.text
    body = result.json()
    assert (body["total_alerts"], body["topics"], body["candidates"], body["new_candidates"]) == (4, 2, 1, 1)
    assert body["window_days"] == 30 and body["min_occurrences"] == 3 and body["similarity_threshold"] == 0.68

    [detail] = _events(db_session, gaps_setup["workspace"].id)
    assert detail["topic_key"] == "red/vpn|vpn corporativa" and detail["occurrences"] == 3

    listing = api_client.get(GAPS, headers=headers).json()
    assert listing["total"] == 2 and listing["analyzed_at"] is not None
    first = listing["items"][0]
    assert first["is_candidate"] and first["label"] == "Red/VPN · VPN corporativa" and first["status"] == "OPEN"
    assert {s["title"] for s in first["sample_tickets"]} == {"VPN error 809", "VPN cae cada hora", "Túnel VPN lento"}
    assert first["min_best_score"] == pytest.approx(0.35)
    assert listing["items"][1]["label"] == "Correo · outlook"

    candidates = api_client.get(GAPS, params={"only_candidates": "true"}, headers=headers).json()
    assert candidates["total"] == 1

    # Reanalizar sin cambios no vuelve a auditar
    assert api_client.post(f"{GAPS}/analyze", headers=headers).json()["new_candidates"] == 0
    assert len(_events(db_session, gaps_setup["workspace"].id)) == 1


def test_documented_gap_reopens_when_new_alerts_arrive(api_client, db_session, gaps_setup):
    headers = gaps_setup["headers"]["leader"]
    api_client.post(f"{GAPS}/analyze", headers=headers)
    gap_id = api_client.get(GAPS, headers=headers).json()["items"][0]["id"]

    updated = api_client.patch(f"{GAPS}/{gap_id}", json={"status": "DOCUMENTED", "note": "Manual VPN v3"}, headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "DOCUMENTED" and updated.json()["status_changed_by_name"] == "Roberto Pérez"
    assert api_client.get(GAPS, params={"status": "OPEN"}, headers=headers).json()["total"] == 1

    gaps_setup["alert"]("VPN otra vez", "VPN corporativa", TicketCategory.NETWORK_VPN, days_ago=-1)
    api_client.post(f"{GAPS}/analyze", headers=headers)
    reopened = api_client.get(GAPS, params={"status": "OPEN"}, headers=headers).json()
    assert reopened["total"] == 2
    assert reopened["items"][0]["occurrences"] == 4 and reopened["items"][0]["status_note"].startswith("Reabierto")


def test_knowledge_gap_endpoints_validate_permissions_and_input(api_client, gaps_setup):
    leader, analyst = gaps_setup["headers"]["leader"], gaps_setup["headers"]["analyst"]
    assert api_client.get(GAPS, headers=analyst).status_code == 403
    assert api_client.post(f"{GAPS}/analyze", headers=analyst).status_code == 403
    missing = api_client.patch(f"{GAPS}/{uuid.uuid4()}", json={"status": "DISMISSED"}, headers=leader)
    assert missing.status_code == 404 and missing.json()["type"] == "urn:tracehelp:problems:knowledge-gap-not-found"
    assert api_client.patch(f"{GAPS}/{uuid.uuid4()}", json={"status": "CLOSED"}, headers=leader).status_code == 422
    assert api_client.get(GAPS, params={"size": 0}, headers=leader).status_code == 400


def test_scheduled_job_analyzes_every_active_workspace(monkeypatch, db_session, gaps_setup):
    from app.analytics.infrastructure import jobs
    from app.core import database

    monkeypatch.setattr(database, "SessionLocal", lambda: contextlib.nullcontext(db_session))
    jobs.knowledge_gap_analysis()
    count = db_session.scalar(
        text("SELECT count(*) FROM analytics_knowledge_gaps WHERE workspace_id = :ws AND is_candidate"),
        {"ws": gaps_setup["workspace"].id},
    )
    assert count == 1


def test_migration_0016_creates_table_with_unique_topic(db_session):
    inspector = inspect(db_session.connection())
    assert "analytics_knowledge_gaps" in inspector.get_table_names()
    uniques = {u["name"] for u in inspector.get_unique_constraints("analytics_knowledge_gaps")}
    assert "uq_analytics_knowledge_gaps_workspace_topic" in uniques
