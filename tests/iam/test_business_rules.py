"""Pruebas de las reglas de negocio por workspace (US08, T66, migración 0015)."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.helpdesk.domain.enums import ImpactLevel, TicketPriority, TicketStatus
from app.helpdesk.domain.sla import SlaPolicy, SlaStatus
from app.helpdesk.domain.ticket import Ticket
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.iam.application.workspace_settings_reader import WorkspaceSettingsReader, default_business_rules
from app.iam.domain.business_rules import BusinessRules
from app.iam.domain.enums import RoleName
from app.iam.domain.events import ConfigurationChanged
from app.iam.domain.exceptions import InvalidWorkspaceSettingsError
from app.iam.domain.workspace_settings import WorkspaceSettings
from app.iam.infrastructure.persistence.models import UserModel
from app.iam.infrastructure.persistence.workspace_settings_cache import WorkspaceSettingsCache
from tests.conftest import FAKE_HASH

URL = "/api/v1/config/business-rules"
DEFAULTS = BusinessRules(sla_critical_hours=4, sla_high_hours=8, sla_medium_hours=24, sla_low_hours=72)
VALID_BODY = {
    "sla_hours": {"CRITICAL": 2, "HIGH": 6, "MEDIUM": 24, "LOW": 48},
    "auto_assignment_enabled": False,
    "inactivity_release_minutes": 45,
    "auto_close_resolved_hours": 48,
}


# --- Dominio (unitarias) ----------------------------------------------------------------------------------


def test_business_rules_validate_ranges_types_and_priority_order():
    assert DEFAULTS.sla_hours_for("HIGH") == 8
    assert DEFAULTS.sla_hours_by_priority == {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72}
    with pytest.raises(InvalidWorkspaceSettingsError, match="CRITICAL ≤ HIGH"):
        BusinessRules(sla_critical_hours=10, sla_high_hours=8, sla_medium_hours=24, sla_low_hours=72)
    with pytest.raises(InvalidWorkspaceSettingsError, match="entre 1 y 720"):
        BusinessRules(sla_critical_hours=0, sla_high_hours=8, sla_medium_hours=24, sla_low_hours=72)
    with pytest.raises(InvalidWorkspaceSettingsError, match="entero"):
        BusinessRules(sla_critical_hours=True, sla_high_hours=8, sla_medium_hours=24, sla_low_hours=72)
    with pytest.raises(InvalidWorkspaceSettingsError, match="entre 5 y 1440"):
        BusinessRules(4, 8, 24, 72, inactivity_release_minutes=2)
    with pytest.raises(InvalidWorkspaceSettingsError, match="verdadero o falso"):
        BusinessRules(4, 8, 24, 72, auto_assignment_enabled="sí")


def test_workspace_settings_update_rules_records_changes_only_when_effective():
    settings = WorkspaceSettings.empty(uuid.uuid4())
    leader = uuid.uuid4()
    assert settings.is_rules_default and settings.effective_rules(DEFAULTS) == DEFAULTS
    assert settings.update_rules(DEFAULTS, changed_by=leader, defaults=DEFAULTS) is False
    assert settings.pull_events() == []

    new = BusinessRules(2, 8, 24, 72, auto_assignment_enabled=False)
    assert settings.update_rules(new, changed_by=leader, defaults=DEFAULTS) is True
    [event] = settings.pull_events()
    assert isinstance(event, ConfigurationChanged) and event.section == "business_rules"
    assert event.changes == {
        "sla_critical_hours": {"old": 4, "new": 2},
        "auto_assignment_enabled": {"old": True, "new": False},
    }
    assert settings.rules_updated_by == leader and settings.rules_updated_at is not None
    # La configuración RAG no se toca
    assert settings.is_rag_default and settings.updated_by is None


def test_partial_row_inherits_defaults_and_rejects_out_of_range_values():
    partial = WorkspaceSettings(workspace_id=uuid.uuid4(), sla_low_hours=100)
    assert partial.effective_rules(DEFAULTS).sla_low_hours == 100
    assert partial.effective_rules(DEFAULTS).sla_critical_hours == 4
    # Si un cambio de defaults deja la fila incoherente, se usan los defaults en lugar de fallar
    assert WorkspaceSettings(workspace_id=uuid.uuid4(), sla_low_hours=2).effective_rules(DEFAULTS) == DEFAULTS
    with pytest.raises(InvalidWorkspaceSettingsError):
        WorkspaceSettings(workspace_id=uuid.uuid4(), inactivity_release_minutes=99999)


def test_cache_clone_keeps_rule_fields():
    cache = WorkspaceSettingsCache()
    ws = uuid.uuid4()
    cache.set(ws, WorkspaceSettings(workspace_id=ws, sla_high_hours=9, auto_assignment_enabled=False))
    cached = cache.get(ws)
    assert cached.sla_high_hours == 9 and cached.auto_assignment_enabled is False


def test_reader_falls_back_to_defaults_when_repository_fails():
    class Broken:
        def get(self, workspace_id):
            raise RuntimeError("base caída")

    reader = WorkspaceSettingsReader(Broken(), cache=WorkspaceSettingsCache())
    assert reader.rules_for(uuid.uuid4()) == default_business_rules()


# --- SLA (unitarias) --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "elapsed_h", "resolved_after_h", "expected"),
    [
        (TicketStatus.ASSIGNED_L1, 1, None, SlaStatus.ON_TRACK),
        (TicketStatus.ASSIGNED_L1, 6, None, SlaStatus.AT_RISK),  # 75 % de 8 h
        (TicketStatus.PENDING_ASSIGNMENT, 9, None, SlaStatus.BREACHED),
        (TicketStatus.RESOLVED, 20, 7, SlaStatus.MET),
        (TicketStatus.CLOSED, 20, 9, SlaStatus.MISSED),
    ],
)
def test_sla_policy_evaluates_each_state(status, elapsed_h, resolved_after_h, expected):
    created = datetime(2026, 11, 20, 8, 0, tzinfo=UTC)
    resolved = created + timedelta(hours=resolved_after_h) if resolved_after_h is not None else None
    result = SlaPolicy.default().evaluate(
        created_at=created, priority=TicketPriority.HIGH, status=status, resolved_at=resolved,
        now=created + timedelta(hours=elapsed_h),
    )
    assert result.status is expected
    assert result.due_at == created + timedelta(hours=8) and result.hours == 8
    if status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        assert result.remaining_minutes is None
    else:
        assert result.remaining_minutes == (8 - elapsed_h) * 60


# --- API e integración ---------------------------------------------------------------------------------------


def _user(db_session, workspace_id, role, name="Usuario"):
    user = UserModel(
        id=uuid.uuid4(), workspace_id=workspace_id, full_name=name, email=f"{uuid.uuid4().hex[:8]}@rules.pe",
        password_hash=FAKE_HASH, role=role, department="TI",
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture()
def rules_setup(db_session, workspace_and_users, auth_headers):
    from app.iam.infrastructure.persistence.workspace_settings_cache import get_workspace_settings_cache

    get_workspace_settings_cache().clear()
    workspace, collaborator, analyst = workspace_and_users
    leader = _user(db_session, workspace.id, RoleName.IT_LEADER, "Roberto Pérez")
    yield {
        "workspace": workspace,
        "collaborator": collaborator,
        "analyst": analyst,
        "leader": leader,
        "headers": {
            "leader": auth_headers(db_session, leader),
            "analyst": auth_headers(db_session, analyst),
        },
    }
    get_workspace_settings_cache().clear()


def test_get_returns_defaults_and_limits(api_client, rules_setup):
    body = api_client.get(URL, headers=rules_setup["headers"]["leader"]).json()
    assert body["is_default"] is True and body["updated_by"] is None
    assert body["sla_hours"] == {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72}
    assert body["auto_assignment_enabled"] is True
    assert body["inactivity_release_minutes"] == 30 and body["auto_close_resolved_hours"] == 72
    assert body["defaults"]["sla_hours"]["LOW"] == 72
    assert body["limits"]["sla_hours"] == {"min": 1, "max": 720}
    assert body["limits"]["sla_at_risk_ratio"] == 0.75


def test_put_saves_rules_audits_and_keeps_rag_untouched(api_client, db_session, rules_setup):
    headers = rules_setup["headers"]["leader"]
    response = api_client.put(URL, json=VALID_BODY, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sla_hours"] == VALID_BODY["sla_hours"] and body["auto_assignment_enabled"] is False
    assert body["is_default"] is False and body["updated_by_name"] == "Roberto Pérez"

    assert api_client.get(URL, headers=headers).json()["inactivity_release_minutes"] == 45
    rag = api_client.get("/api/v1/config/rag", headers=headers).json()
    assert rag["is_default"] is True and rag["updated_by"] is None

    [(section, changes)] = db_session.execute(
        text(
            "SELECT detail->>'section', detail->'changes' FROM analytics_audit_log "
            "WHERE workspace_id = :ws AND event_type = 'ConfigurationChanged'"
        ),
        {"ws": rules_setup["workspace"].id},
    ).all()
    assert section == "business_rules"
    assert changes["sla_critical_hours"] == {"old": 4, "new": 2}

    # Guardar lo mismo no audita de nuevo
    assert api_client.put(URL, json=VALID_BODY, headers=headers).status_code == 200
    count = db_session.scalar(
        text("SELECT count(*) FROM analytics_audit_log WHERE workspace_id = :ws AND event_type = 'ConfigurationChanged'"),
        {"ws": rules_setup["workspace"].id},
    )
    assert count == 1


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"sla_hours": {"CRITICAL": 10, "HIGH": 8, "MEDIUM": 24, "LOW": 72}}, "sla_hours"),
        ({"sla_hours": {"CRITICAL": 0, "HIGH": 8, "MEDIUM": 24, "LOW": 72}}, "sla_hours.CRITICAL"),
        ({"inactivity_release_minutes": 4}, "inactivity_release_minutes"),
        ({"auto_close_resolved_hours": 721}, "auto_close_resolved_hours"),
        ({"auto_assignment_enabled": "si"}, "auto_assignment_enabled"),
        ({"inactivity_release_minutes": 30.5}, "inactivity_release_minutes"),
        ({"extra": 1}, "extra"),
    ],
)
def test_put_rejects_invalid_rules_with_422(api_client, rules_setup, patch, field):
    response = api_client.put(URL, json={**VALID_BODY, **patch}, headers=rules_setup["headers"]["leader"])
    assert response.status_code == 422, response.text
    assert field in {e["field"] for e in response.json()["errors"]}


def test_rules_endpoints_require_permissions(api_client, rules_setup):
    analyst = rules_setup["headers"]["analyst"]
    assert api_client.get(URL, headers=analyst).status_code == 403
    assert api_client.put(URL, json=VALID_BODY, headers=analyst).status_code == 403
    assert api_client.get(URL).status_code == 401


def test_queue_uses_workspace_sla_for_order_and_exposes_sla(api_client, db_session, rules_setup):
    repo = SqlAlchemyTicketRepository(db_session)
    now = datetime.now(UTC)

    def ticket(title, priority, hours_ago):
        t = Ticket.register(
            workspace_id=rules_setup["workspace"].id, reporter_id=rules_setup["collaborator"].id, title=title,
            description="Prueba SLA", impact_level=ImpactLevel.LOW,
        )
        t.status, t.priority, t.created_at = TicketStatus.PENDING_ASSIGNMENT, priority, now - timedelta(hours=hours_ago)
        return repo.save(t)

    ticket("Crítico reciente", TicketPriority.CRITICAL, 0.5)  # vence en 3.5 h (default) o 0.5 h (CRITICAL=1)
    ticket("Bajo antiguo", TicketPriority.LOW, 70)  # vence en 2 h (default) o 26 h (LOW=96)

    queue_url = "/api/v1/tickets/queue?scope=unassigned"
    analyst = rules_setup["headers"]["analyst"]
    default_order = api_client.get(queue_url, headers=analyst).json()["items"]
    assert [t["title"] for t in default_order] == ["Bajo antiguo", "Crítico reciente"]
    assert default_order[0]["sla"]["status"] == "AT_RISK" and default_order[0]["sla"]["hours"] == 72

    body = {**VALID_BODY, "sla_hours": {"CRITICAL": 1, "HIGH": 8, "MEDIUM": 24, "LOW": 96}}
    assert api_client.put(URL, json=body, headers=rules_setup["headers"]["leader"]).status_code == 200
    custom = api_client.get(queue_url, headers=analyst).json()["items"]
    assert [t["title"] for t in custom] == ["Crítico reciente", "Bajo antiguo"]
    assert custom[0]["sla"]["hours"] == 1

    detail = api_client.get(f"/api/v1/tickets/{custom[1]['id']}", headers=analyst).json()
    assert detail["sla"]["hours"] == 96 and detail["sla"]["status"] == "ON_TRACK"  # 70 h de 96 h = 72.9 %


def test_migration_0015_adds_columns_and_db_constraints(db_session, rules_setup):
    columns = {c["name"] for c in inspect(db_session.connection()).get_columns("iam_workspace_settings")}
    assert {
        "sla_critical_hours", "sla_high_hours", "sla_medium_hours", "sla_low_hours", "auto_assignment_enabled",
        "inactivity_release_minutes", "auto_close_resolved_hours", "rules_updated_at", "rules_updated_by",
    } <= columns
    ws = rules_setup["workspace"].id
    for sql in (
        "INSERT INTO iam_workspace_settings (workspace_id, sla_critical_hours, sla_high_hours, sla_medium_hours, "
        "sla_low_hours) VALUES (:ws, 10, 8, 24, 72)",
        "INSERT INTO iam_workspace_settings (workspace_id, inactivity_release_minutes) VALUES (:ws, 2)",
        "INSERT INTO iam_workspace_settings (workspace_id, auto_close_resolved_hours) VALUES (:ws, 0)",
    ):
        nested = db_session.begin_nested()
        with pytest.raises(IntegrityError):
            db_session.execute(text(sql), {"ws": ws})
        nested.rollback()
