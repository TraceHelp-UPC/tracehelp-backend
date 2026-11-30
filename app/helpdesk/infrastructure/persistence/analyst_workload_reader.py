"""Carga de trabajo de los analistas L1 disponibles (US16, T72). Lee iam_users y helpdesk_tickets con SQL."""
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.helpdesk.application.ports import IAnalystWorkloadReader
from app.helpdesk.domain.workload_assignment import AnalystWorkload
from app.iam.domain.enums import RoleName
from app.iam.domain.permissions import Permission, RolePermission

_L1_ROLES = [role.value for role in RoleName if RolePermission.for_role(role).allows(Permission.TICKETS_ATTEND_L1)]

_WORKLOADS = text(
    """
    SELECT u.id, u.full_name, count(t.id) AS active_tickets
    FROM iam_users u
    LEFT JOIN helpdesk_tickets t
      ON t.assigned_analyst_id = u.id AND t.status IN ('ASSIGNED_L1', 'REOPENED')
    WHERE u.workspace_id = :ws AND u.status = 'ACTIVE' AND u.availability_status = 'AVAILABLE'
      AND u.role = ANY(:roles)
    GROUP BY u.id, u.full_name
    """
)


class SqlAlchemyAnalystWorkloadReader(IAnalystWorkloadReader):
    def __init__(self, session: Session) -> None:
        self._session = session

    def available_l1_workloads(self, workspace_id: uuid.UUID) -> list[AnalystWorkload]:
        rows = self._session.execute(_WORKLOADS, {"ws": workspace_id, "roles": _L1_ROLES}).all()
        return [AnalystWorkload(analyst_id=r.id, full_name=r.full_name, active_tickets=int(r.active_tickets)) for r in rows]

    def lock_workspace_assignment(self, workspace_id: uuid.UUID) -> None:
        self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('auto_assignment:' || :ws))"), {"ws": str(workspace_id)}
        )
