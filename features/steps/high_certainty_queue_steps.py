"""Steps BDD para bandeja de alta certeza y revisión en serie (US28, T111/T114)."""
import json

from behave import given, then, when
from sqlalchemy import text

from app.helpdesk.domain.enums import ImpactLevel, TicketStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.interfaces.rest.dependencies import get_token_provider

QUEUE_URL = "/api/v1/tickets/queue"
SOURCE = [{"reference": "F1", "document_title": "Manual VPN", "citation": "manual-vpn.pdf, pág. 4", "similarity": 0.9}]


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


@given("the high-certainty sample queue in the workspace")
def step_seed_high_certainty_queue(context):
    repo = SqlAlchemyTicketRepository(context.session)
    analyst_id = context.users["ANALYST_L1"].id
    collaborator_id = context.users["COLLABORATOR"].id

    def add(title, *, status=TicketStatus.PENDING_ASSIGNMENT, score=None, outcome="ANSWERED", review="PENDING_REVIEW", sources=SOURCE):
        t = Ticket.register(
            workspace_id=context.workspace.id,
            reporter_id=collaborator_id,
            title=title,
            description="Incidencia de prueba alta certeza",
            impact_level=ImpactLevel.MEDIUM,
        )
        t.pull_events()
        t.status = status
        t.assigned_analyst_id = analyst_id if status == TicketStatus.ASSIGNED_L1 else None
        repo.save(t)
        if score is not None:
            context.session.execute(
                text(
                    "INSERT INTO triage_diagnoses (workspace_id, ticket_id, outcome, confidence_level, best_score, "
                    "review_status, sources) VALUES (:ws, :t, :o, :c, :s, :r, CAST(:src AS jsonb))"
                ),
                {
                    "ws": context.workspace.id,
                    "t": t.id,
                    "o": outcome,
                    "c": "GROUNDED" if outcome == "ANSWERED" else "LOW_CONFIDENCE",
                    "s": score,
                    "r": review,
                    "src": json.dumps(sources),
                },
            )
        return t

    context.hc_tickets = {
        "Alta certeza": add("Alta certeza", score=0.91),
        "Media certeza": add("Media certeza", status=TicketStatus.ASSIGNED_L1, score=0.74),
        "Sin evidencia": add("Sin evidencia", score=0.40, outcome="INSUFFICIENT_EVIDENCE", review="NOT_APPLICABLE", sources=[]),
        "Ya aprobado": add("Ya aprobado", score=0.88, review="APPROVED"),
        "Sin cita": add("Sin cita", score=0.83, sources=[]),
        "Sin diagnóstico": add("Sin diagnóstico"),
    }
    context.session.flush()


@when('the "{role}" queries the certainty queue with "{query}"')
def step_query_certainty_queue(context, role: str, query: str):
    context.response = context.client.get(f"{QUEUE_URL}?{query}", headers=_headers(context, role))


@when('the "{role}" requests the next ready-to-approve ticket')
def step_get_next_ticket(context, role: str):
    context.response = context.client.get(
        f"{QUEUE_URL}/next",
        params={"scope": "all", "ready_to_approve": "true", "sort": "certainty"},
        headers=_headers(context, role),
    )


@when('the "{role}" requests the next ready-to-approve ticket after "{title}"')
def step_get_next_ticket_after(context, role: str, title: str):
    after_id = str(context.hc_tickets[title].id)
    context.response = context.client.get(
        f"{QUEUE_URL}/next",
        params={"scope": "all", "ready_to_approve": "true", "sort": "certainty", "after": after_id},
        headers=_headers(context, role),
    )


@when('the "{role}" requests the next ready-to-approve ticket with min_certainty {val:f}')
def step_get_next_ticket_min_cert(context, role: str, val: float):
    context.response = context.client.get(
        f"{QUEUE_URL}/next",
        params={"scope": "all", "ready_to_approve": "true", "sort": "certainty", "min_certainty": val},
        headers=_headers(context, role),
    )


@when('the "{role}" requests the next ready-to-approve ticket with invalid after "{raw}"')
def step_get_next_ticket_invalid_after(context, role: str, raw: str):
    context.response = context.client.get(
        f"{QUEUE_URL}/next",
        params={"after": raw},
        headers=_headers(context, role),
    )


@then('the certainty queue returns titles in order "{titles_csv}"')
def step_assert_certainty_titles(context, titles_csv: str):
    expected = [t.strip() for t in titles_csv.split(",")]
    actual = [t["title"] for t in context.response.json()["items"]]
    assert actual == expected, f"Expected {expected}, got {actual}"


@then("the first certainty item has certainty_percent {pct:d} and ready_to_approve {flag}")
def step_assert_first_certainty_item(context, pct: int, flag: str):
    first = context.response.json()["items"][0]
    assert first["certainty_percent"] == pct, first
    assert first["ready_to_approve"] is (flag.strip().lower() == "true"), first


@then('certainty item "{title}" has null certainty_percent')
def step_assert_null_certainty(context, title: str):
    by_title = {t["title"]: t for t in context.response.json()["items"]}
    assert by_title[title]["certainty_percent"] is None, by_title[title]


@then('certainty item "{t1}" and "{t2}" have ready_to_approve false')
def step_assert_not_ready(context, t1: str, t2: str):
    by_title = {t["title"]: t for t in context.response.json()["items"]}
    assert by_title[t1]["ready_to_approve"] is False, by_title[t1]
    assert by_title[t2]["ready_to_approve"] is False, by_title[t2]


@then("the certainty queue has {count:d} items")
def step_assert_certainty_count(context, count: int):
    items = context.response.json()["items"]
    assert len(items) == count, len(items)


@then('the next ticket response has title "{title}" and remaining {rem:d}')
def step_assert_next_ticket(context, title: str, rem: int):
    body = context.response.json()
    assert body["next"]["title"] == title and body["remaining"] == rem, body


@then("the next ticket response is empty with remaining {rem:d}")
def step_assert_next_empty(context, rem: int):
    assert context.response.json() == {"next": None, "remaining": rem}, context.response.json()
