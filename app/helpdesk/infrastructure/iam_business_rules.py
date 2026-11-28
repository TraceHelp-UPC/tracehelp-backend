"""Adaptador ACL que traduce las reglas de negocio de IAM al puerto IBusinessRulesProvider de Helpdesk (US08, T66)."""
import uuid

from sqlalchemy.orm import Session

from app.helpdesk.application.ports import HelpdeskRules, IBusinessRulesProvider
from app.helpdesk.domain.enums import TicketPriority
from app.helpdesk.domain.sla import SlaPolicy
from app.iam.application.workspace_settings_reader import WorkspaceSettingsReader
from app.iam.infrastructure.persistence.workspace_settings_repository import SqlAlchemyWorkspaceSettingsRepository


class IamBusinessRulesProvider(IBusinessRulesProvider):
    def __init__(self, reader: WorkspaceSettingsReader) -> None:
        self._reader = reader

    @classmethod
    def for_session(cls, session: Session) -> "IamBusinessRulesProvider":
        return cls(WorkspaceSettingsReader(SqlAlchemyWorkspaceSettingsRepository(session)))

    def for_workspace(self, workspace_id: uuid.UUID) -> HelpdeskRules:
        rules = self._reader.rules_for(workspace_id)
        return HelpdeskRules(
            sla=SlaPolicy({TicketPriority(p): hours for p, hours in rules.sla_hours_by_priority.items()}),
            auto_assignment_enabled=rules.auto_assignment_enabled,
            inactivity_release_minutes=rules.inactivity_release_minutes,
            auto_close_resolved_hours=rules.auto_close_resolved_hours,
        )
