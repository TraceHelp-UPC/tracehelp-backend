"""Adaptador ACL de solo lectura para las alertas de baja confianza (US22, T100).

Une las entradas LowConfidenceAlertRaised de la bitácora con los diagnósticos LOW_CONFIDENCE de triage_diagnoses
(una alerta por ticket) y lee el asunto, la categoría y el módulo de helpdesk_tickets. No importa agregados de
otros contextos.
"""
import uuid
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.application.ports import ILowConfidenceAlertReader
from app.analytics.domain.knowledge_gap import LowConfidenceAlert

_ALERTS = text(
    """
    WITH alerts AS (
        SELECT a.ticket_id, a.occurred_at, CAST(a.detail->>'best_score' AS double precision) AS best_score
        FROM analytics_audit_log a
        WHERE a.workspace_id = :ws AND a.event_type = 'LowConfidenceAlertRaised'
          AND a.ticket_id IS NOT NULL AND a.occurred_at >= :since
        UNION ALL
        SELECT d.ticket_id, d.created_at, d.best_score
        FROM triage_diagnoses d
        WHERE d.workspace_id = :ws AND d.confidence_level = 'LOW_CONFIDENCE' AND d.created_at >= :since
    ),
    per_ticket AS (
        SELECT ticket_id, max(occurred_at) AS occurred_at, min(best_score) AS best_score
        FROM alerts GROUP BY ticket_id
    )
    SELECT t.id, t.ticket_number, t.title, t.category, t.affected_module, p.best_score, p.occurred_at
    FROM per_ticket p
    JOIN helpdesk_tickets t ON t.id = p.ticket_id AND t.workspace_id = :ws
    ORDER BY p.occurred_at
    """
)


class SqlAlchemyLowConfidenceAlertReader(ILowConfidenceAlertReader):
    def __init__(self, session: Session, similarity_threshold=None) -> None:
        self._session = session
        self._similarity_threshold = similarity_threshold

    def alerts_since(self, workspace_id: uuid.UUID, since: datetime) -> list[LowConfidenceAlert]:
        rows = self._session.execute(_ALERTS, {"ws": workspace_id, "since": since}).mappings().all()
        return [
            LowConfidenceAlert(
                ticket_id=row["id"],
                ticket_code=f"TK-{int(row['ticket_number']):04d}",
                title=row["title"],
                category=row["category"],
                affected_module=row["affected_module"],
                best_score=float(row["best_score"]) if row["best_score"] is not None else None,
                occurred_at=row["occurred_at"],
            )
            for row in rows
        ]

    def active_workspace_ids(self) -> list[uuid.UUID]:
        return list(self._session.scalars(text("SELECT id FROM iam_workspaces WHERE is_active ORDER BY created_at")))

    def similarity_threshold(self, workspace_id: uuid.UUID) -> float:
        if self._similarity_threshold is not None:
            return self._similarity_threshold(workspace_id)
        from app.iam.application.workspace_settings_reader import WorkspaceSettingsReader
        from app.iam.infrastructure.persistence.workspace_settings_repository import SqlAlchemyWorkspaceSettingsRepository

        reader = WorkspaceSettingsReader(SqlAlchemyWorkspaceSettingsRepository(self._session))
        return reader.rag_for(workspace_id).similarity_threshold
