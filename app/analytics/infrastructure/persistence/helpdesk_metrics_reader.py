"""Adaptador ACL de solo lectura para los indicadores (TS05, US20, T103).

Consulta helpdesk_tickets, helpdesk_ticket_status_history, helpdesk_ticket_ratings e iam_users con SQL, sin importar
agregados de otros contextos. El departamento es el del colaborador que reportó el ticket.
"""
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.application.ports import IHelpdeskMetricsReader, TicketExportFilter, TicketExportRow
from app.analytics.domain.metrics import DateRange, TicketFact

_FACTS = """
    SELECT t.id, t.created_at, t.resolved_at, t.status, t.priority, t.category, u.department, t.current_tier,
           (t.escalated_at IS NOT NULL OR EXISTS (
               SELECT 1 FROM helpdesk_ticket_status_history h WHERE h.ticket_id = t.id AND h.new_status = 'ESCALATED_L2'
           )) AS escalated,
           EXISTS (
               SELECT 1 FROM helpdesk_ticket_status_history h WHERE h.ticket_id = t.id AND h.new_status = 'REOPENED'
           ) AS reopened
    FROM helpdesk_tickets t
    JOIN iam_users u ON u.id = t.reporter_id
    WHERE t.workspace_id = :ws
      AND ((t.created_at >= :start AND t.created_at < :end) OR (t.resolved_at >= :start AND t.resolved_at < :end))
"""
_RATINGS = """
    SELECT r.stars
    FROM helpdesk_ticket_ratings r
    JOIN helpdesk_tickets t ON t.id = r.ticket_id
    JOIN iam_users u ON u.id = t.reporter_id
    WHERE r.workspace_id = :ws AND r.created_at >= :start AND r.created_at < :end
"""
_DEPARTMENT = " AND lower(u.department) = lower(:dept)"
_EXPORT_FROM = """
    FROM helpdesk_tickets t
    JOIN iam_users u ON u.id = t.reporter_id
    LEFT JOIN iam_users a ON a.id = t.assigned_analyst_id
    WHERE t.workspace_id = :ws AND t.created_at >= :start AND t.created_at < :end
"""
_EXPORT_SELECT = """
    SELECT t.ticket_number, t.title, t.status, t.priority, t.category, t.impact_level, t.current_tier,
           u.department, u.full_name AS reporter_name, a.full_name AS analyst_name, t.escalated_group,
           t.created_at, t.resolved_at, t.closed_at,
           (SELECT r.stars FROM helpdesk_ticket_ratings r WHERE r.ticket_id = t.id
            ORDER BY r.created_at DESC LIMIT 1) AS rating_stars
"""


class SqlAlchemyHelpdeskMetricsReader(IHelpdeskMetricsReader):
    def __init__(self, session: Session, sla_hours_provider=None) -> None:
        self._session = session
        self._sla_hours_provider = sla_hours_provider

    def _params(self, workspace_id: uuid.UUID, period: DateRange, department: str | None) -> dict:
        params = {"ws": workspace_id, "start": period.starts_at, "end": period.ends_before}
        if department:
            params["dept"] = department
        return params

    def ticket_facts(self, workspace_id: uuid.UUID, period: DateRange, department: str | None) -> list[TicketFact]:
        sql = _FACTS + (_DEPARTMENT if department else "")
        rows = self._session.execute(text(sql), self._params(workspace_id, period, department)).all()
        return [
            TicketFact(
                id=r.id,
                created_at=r.created_at,
                resolved_at=r.resolved_at,
                status=str(r.status),
                priority=str(r.priority),
                category=r.category,
                department=r.department,
                current_tier=str(r.current_tier),
                escalated=bool(r.escalated),
                reopened=bool(r.reopened),
            )
            for r in rows
        ]

    def rating_stars(self, workspace_id: uuid.UUID, period: DateRange, department: str | None) -> list[int]:
        sql = _RATINGS + (_DEPARTMENT if department else "")
        return [int(s) for s in self._session.scalars(text(sql), self._params(workspace_id, period, department))]

    def departments(self, workspace_id: uuid.UUID) -> list[str]:
        return list(
            self._session.scalars(
                text(
                    "SELECT DISTINCT department FROM iam_users WHERE workspace_id = :ws AND role = 'COLLABORATOR' "
                    "AND department <> '' ORDER BY department"
                ),
                {"ws": workspace_id},
            )
        )

    def sla_hours(self, workspace_id: uuid.UUID) -> dict[str, int]:
        if self._sla_hours_provider is not None:
            return self._sla_hours_provider(workspace_id)
        from app.iam.application.workspace_settings_reader import WorkspaceSettingsReader
        from app.iam.infrastructure.persistence.workspace_settings_repository import SqlAlchemyWorkspaceSettingsRepository

        reader = WorkspaceSettingsReader(SqlAlchemyWorkspaceSettingsRepository(self._session))
        return reader.rules_for(workspace_id).sla_hours_by_priority

    def ticket_export_rows(
        self, workspace_id: uuid.UUID, criteria: TicketExportFilter, *, limit: int
    ) -> tuple[list[TicketExportRow], int]:
        params = self._params(workspace_id, criteria.period, criteria.department)
        where = _EXPORT_FROM + (_DEPARTMENT if criteria.department else "")
        for name in ("status", "priority", "category"):
            value = getattr(criteria, name)
            if value is not None:
                where += f" AND t.{name} = :{name}"
                params[name] = value
        total = int(self._session.scalar(text("SELECT count(*) " + where), params) or 0)
        if total == 0 or total > limit:
            return [], total
        rows = self._session.execute(text(_EXPORT_SELECT + where + " ORDER BY t.created_at, t.ticket_number"), params).all()
        return [
            TicketExportRow(
                code=f"TK-{int(r.ticket_number):04d}",
                title=r.title,
                status=str(r.status),
                priority=str(r.priority),
                category=r.category,
                impact_level=str(r.impact_level),
                current_tier=str(r.current_tier),
                department=r.department,
                reporter_name=r.reporter_name,
                assigned_analyst_name=r.analyst_name,
                escalated_group=r.escalated_group,
                created_at=r.created_at,
                resolved_at=r.resolved_at,
                closed_at=r.closed_at,
                rating_stars=int(r.rating_stars) if r.rating_stars is not None else None,
            )
            for r in rows
        ], total
