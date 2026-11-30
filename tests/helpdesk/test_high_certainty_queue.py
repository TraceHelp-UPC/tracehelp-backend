"""Pruebas de la bandeja «Alta certeza, listos para aprobar» y del siguiente ticket (US28, T111)."""
import json

import pytest
from sqlalchemy import text

from app.helpdesk.domain.enums import ImpactLevel, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository

QUEUE = "/api/v1/tickets/queue"
S = TicketStatus
SOURCE = [{"reference": "F1", "document_title": "Manual VPN", "citation": "manual-vpn.pdf, pág. 4", "similarity": 0.9}]


@pytest.fixture()
def certainty(db_session, workspace_and_users, auth_headers):
    workspace, collaborator, analyst = workspace_and_users
    repo = SqlAlchemyTicketRepository(db_session)

    def ticket(title, *, status=S.PENDING_ASSIGNMENT, score=None, outcome="ANSWERED", review="PENDING_REVIEW", sources=SOURCE):
        t = Ticket.register(
            workspace_id=workspace.id, reporter_id=collaborator.id, title=title, description="x",
            impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        t.status = status
        t.assigned_analyst_id = analyst.id if status is S.ASSIGNED_L1 else None
        repo.save(t)
        if score is not None:
            db_session.execute(
                text(
                    "INSERT INTO triage_diagnoses (workspace_id, ticket_id, outcome, confidence_level, best_score, "
                    "review_status, sources) VALUES (:ws, :t, :o, :c, :s, :r, CAST(:src AS jsonb))"
                ),
                {
                    "ws": workspace.id, "t": t.id, "o": outcome, "s": score, "r": review, "src": json.dumps(sources),
                    "c": "GROUNDED" if outcome == "ANSWERED" else "LOW_CONFIDENCE",
                },
            )
        return t

    tickets = {
        "alta": ticket("Alta certeza", score=0.91),
        "media": ticket("Media certeza", status=S.ASSIGNED_L1, score=0.74),
        "baja": ticket("Sin evidencia", score=0.40, outcome="INSUFFICIENT_EVIDENCE", review="NOT_APPLICABLE", sources=[]),
        "aprobado": ticket("Ya aprobado", score=0.88, review="APPROVED"),
        "sin_cita": ticket("Sin cita", score=0.83, sources=[]),
        "sin_diag": ticket("Sin diagnóstico"),
    }
    db_session.flush()
    return {
        "tickets": tickets,
        "analyst": auth_headers(db_session, analyst),
        "collaborator": auth_headers(db_session, collaborator),
    }


def _titles(response):
    assert response.status_code == 200, response.text
    return [t["title"] for t in response.json()["items"]]


def test_ready_to_approve_tab_only_lists_cited_answers_pending_review(api_client, certainty):
    response = api_client.get(QUEUE, params={"scope": "all", "ready_to_approve": "true", "sort": "certainty"}, headers=certainty["analyst"])
    assert _titles(response) == ["Alta certeza", "Media certeza"]
    first = response.json()["items"][0]
    assert first["certainty_percent"] == 91 and first["ready_to_approve"] is True


def test_certainty_column_and_sort_put_unknown_certainty_last(api_client, certainty):
    response = api_client.get(QUEUE, params={"scope": "all", "sort": "certainty"}, headers=certainty["analyst"])
    assert _titles(response) == ["Alta certeza", "Ya aprobado", "Sin cita", "Media certeza", "Sin evidencia", "Sin diagnóstico"]
    by_title = {t["title"]: t for t in response.json()["items"]}
    assert by_title["Sin diagnóstico"]["certainty_percent"] is None
    assert by_title["Sin cita"]["ready_to_approve"] is False and by_title["Ya aprobado"]["ready_to_approve"] is False
    # Sin sort explícito se mantiene el orden por SLA (D07)
    default = api_client.get(QUEUE, params={"scope": "all"}, headers=certainty["analyst"])
    assert len(_titles(default)) == 6


def test_min_certainty_filters_by_percentage(api_client, certainty):
    response = api_client.get(
        QUEUE, params={"scope": "all", "ready_to_approve": "true", "min_certainty": 0.85}, headers=certainty["analyst"]
    )
    assert _titles(response) == ["Alta certeza"]


def test_next_ticket_skips_the_current_one_and_reports_remaining(api_client, certainty):
    params = {"scope": "all", "ready_to_approve": "true", "sort": "certainty"}
    first = api_client.get(f"{QUEUE}/next", params=params, headers=certainty["analyst"]).json()
    assert first["next"]["title"] == "Alta certeza" and first["remaining"] == 2

    after = api_client.get(
        f"{QUEUE}/next", params={**params, "after": str(certainty["tickets"]["alta"].id)}, headers=certainty["analyst"]
    ).json()
    assert after["next"]["title"] == "Media certeza" and after["remaining"] == 1

    none_left = api_client.get(f"{QUEUE}/next", params={**params, "min_certainty": 0.99}, headers=certainty["analyst"]).json()
    assert none_left == {"next": None, "remaining": 0}


def test_queue_validates_new_parameters_and_permissions(api_client, certainty):
    analyst = certainty["analyst"]
    assert api_client.get(QUEUE, params={"min_certainty": 1.5}, headers=analyst).status_code == 422
    assert api_client.get(QUEUE, params={"sort": "priority"}, headers=analyst).status_code == 422
    assert api_client.get(f"{QUEUE}/next", params={"after": "no-uuid"}, headers=analyst).status_code == 422
    assert api_client.get(f"{QUEUE}/next", headers=certainty["collaborator"]).status_code == 403
