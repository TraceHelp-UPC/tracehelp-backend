"""Steps BDD para detección y gestión de brechas de conocimiento (US22, T100/T102)."""
import contextlib
import uuid
from datetime import UTC, datetime, timedelta

from behave import given, then, when
from sqlalchemy import text

from app.analytics.domain.audit_entry import AuditEntry
from app.analytics.infrastructure.persistence.audit_log_repository import SqlAlchemyAuditLogRepository
from app.helpdesk.domain.enums import ImpactLevel, TicketCategory
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.interfaces.rest.dependencies import get_token_provider

GAPS_URL = "/api/v1/analytics/knowledge-gaps"


def _headers(context, role: str) -> dict[str, str]:
    user = SqlAlchemyUserRepository(context.session).find_by_id(context.users[role].id)
    token, _ = get_token_provider().issue_access_token(user)
    return {"Authorization": f"Bearer {token}"}


def _add_alert(context, *, title: str, module: str | None, category: TicketCategory, via: str, score: float, days_ago: int):
    tickets = SqlAlchemyTicketRepository(context.session)
    audit = SqlAlchemyAuditLogRepository(context.session)
    ticket = Ticket.register(
        workspace_id=context.workspace.id,
        reporter_id=context.users["COLLABORATOR"].id,
        title=title,
        description="Sin evidencia suficiente",
        impact_level=ImpactLevel.MEDIUM,
        affected_module=module,
    )
    ticket.category = category
    tickets.save(ticket)
    when_ts = datetime.now(UTC) - timedelta(days=days_ago)
    if via == "diagnosis":
        context.session.execute(
            text(
                "INSERT INTO triage_diagnoses (workspace_id, ticket_id, outcome, confidence_level, best_score, "
                "review_status, created_at, updated_at) VALUES (:ws, :t, 'INSUFFICIENT_EVIDENCE', 'LOW_CONFIDENCE', "
                ":s, 'NOT_APPLICABLE', :c, :c)"
            ),
            {"ws": context.workspace.id, "t": ticket.id, "s": score, "c": when_ts},
        )
    else:
        audit.append(
            AuditEntry.record(
                workspace_id=context.workspace.id,
                event_type="LowConfidenceAlertRaised",
                actor_id=None,
                entity_type="ticket",
                entity_id=ticket.id,
                ticket_id=ticket.id,
                detail={"best_score": score, "similarity_threshold": 0.68, "fragments_retrieved": 3},
                occurred_at=when_ts,
            )
        )
    context.session.flush()


@given('low-confidence alerts for topic "{module}" in "{category}" with {recent:d} recent tickets and {stale:d} stale ticket')
def step_seed_gap_topic(context, module: str, category: str, recent: int, stale: int):
    cat = TicketCategory(category)
    for i in range(recent):
        via = "audit" if i % 2 == 1 else "diagnosis"
        _add_alert(context, title=f"{module} falla {i + 1}", module=module, category=cat, via=via, score=0.35 + i * 0.05, days_ago=1)
    for j in range(stale):
        _add_alert(context, title=f"{module} antigua {j + 1}", module=module, category=cat, via="diagnosis", score=0.30, days_ago=60)


@given('1 low-confidence audit alert for "{title}" in "{category}"')
def step_seed_single_audit_alert(context, title: str, category: str):
    _add_alert(context, title=title, module=None, category=TicketCategory(category), via="audit", score=0.40, days_ago=1)


@when('a newer low-confidence alert "{title}" arrives for "{module}" in "{category}"')
def step_add_newer_alert(context, title: str, module: str, category: str):
    _add_alert(context, title=title, module=module, category=TicketCategory(category), via="diagnosis", score=0.38, days_ago=-1)


@when('the "{role}" triggers knowledge gap analysis')
def step_trigger_gap_analysis(context, role: str):
    context.response = context.client.post(f"{GAPS_URL}/analyze", headers=_headers(context, role))


@when('the "{role}" lists knowledge gaps')
def step_list_gaps_all(context, role: str):
    context.response = context.client.get(GAPS_URL, headers=_headers(context, role))


@when('the "{role}" lists knowledge gaps with filters "{query}"')
def step_list_gaps(context, role: str, query: str):
    url = f"{GAPS_URL}?{query}" if query else GAPS_URL
    context.response = context.client.get(url, headers=_headers(context, role))


@when("an unauthenticated client lists knowledge gaps")
def step_list_gaps_unauth(context):
    context.response = context.client.get(GAPS_URL)


@when('the "{role}" updates the first knowledge gap to status "{status}" with note "{note}"')
def step_update_first_gap(context, role: str, status: str, note: str):
    listing = context.client.get(GAPS_URL, headers=_headers(context, role)).json()
    gap_id = listing["items"][0]["id"]
    context.response = context.client.patch(
        f"{GAPS_URL}/{gap_id}",
        json={"status": status, "note": note},
        headers=_headers(context, role),
    )


@when('the "{role}" updates a nonexistent knowledge gap to status "{status}"')
def step_update_missing_gap(context, role: str, status: str):
    context.response = context.client.patch(
        f"{GAPS_URL}/{uuid.uuid4()}",
        json={"status": status},
        headers=_headers(context, role),
    )


@when("the scheduled knowledge gap analysis job runs")
def step_run_gap_job(context):
    from app.analytics.infrastructure import jobs
    from app.core import database

    orig = database.SessionLocal
    database.SessionLocal = lambda: contextlib.nullcontext(context.session)
    try:
        jobs.knowledge_gap_analysis()
    finally:
        database.SessionLocal = orig


@then("the gap analysis summary reports {alerts:d} alerts, {topics:d} topics, {cands:d} candidates, {new_cands:d} new_candidates and similarity_threshold {sim:f}")
def step_assert_gap_summary(context, alerts: int, topics: int, cands: int, new_cands: int, sim: float):
    body = context.response.json()
    assert (body["total_alerts"], body["topics"], body["candidates"], body["new_candidates"]) == (alerts, topics, cands, new_cands), body
    assert body["similarity_threshold"] == sim, body


@then("the gap analysis summary reports {new_cands:d} new_candidates")
def step_assert_new_cands(context, new_cands: int):
    assert context.response.json()["new_candidates"] == new_cands, context.response.json()


@then('the workspace has {count:d} "{event_type}" audit event for topic "{topic_key}"')
def step_assert_gap_audit(context, count: int, event_type: str, topic_key: str):
    rows = context.session.execute(
        text(
            "SELECT detail FROM analytics_audit_log "
            "WHERE workspace_id = :ws AND event_type = :ev AND detail->>'topic_key' = :tk"
        ),
        {"ws": context.workspace.id, "ev": event_type, "tk": topic_key},
    ).scalars().all()
    assert len(rows) == count, rows


@then('the knowledge gap listing has {total:d} topics with candidate "{label}" and {samples:d} sample tickets')
def step_assert_gap_listing_candidate(context, total: int, label: str, samples: int):
    body = context.response.json()
    assert body["total"] == total, body
    first = body["items"][0]
    assert first["is_candidate"] is True and first["label"] == label and first["status"] == "OPEN", first
    assert len(first["sample_tickets"]) == samples, first


@then("the knowledge gap listing has {total:d} topics")
def step_assert_gap_listing_total(context, total: int):
    assert context.response.json()["total"] == total, context.response.json()


@then('the updated knowledge gap has status "{status}" and changer "{role}"')
def step_assert_updated_gap(context, status: str, role: str):
    body = context.response.json()
    assert body["status"] == status, body
    assert body["status_changed_by_name"] == context.users[role].full_name, body


@then('the first listed knowledge gap has occurrences {occ:d} and note starting with "{prefix}"')
def step_assert_first_gap_reopened(context, occ: int, prefix: str):
    first = context.response.json()["items"][0]
    assert first["occurrences"] == occ, first
    assert (first["status_note"] or "").startswith(prefix), first


@then("the database holds {count:d} candidate knowledge gap for the workspace")
def step_assert_db_candidates(context, count: int):
    actual = context.session.scalar(
        text("SELECT count(*) FROM analytics_knowledge_gaps WHERE workspace_id = :ws AND is_candidate"),
        {"ws": context.workspace.id},
    )
    assert actual == count, actual
