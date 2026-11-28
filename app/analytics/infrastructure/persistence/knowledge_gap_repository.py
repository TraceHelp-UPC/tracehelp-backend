"""Implementación SQLAlchemy del repositorio de brechas de conocimiento (US22, T100). No hace commit."""
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.domain.knowledge_gap import KnowledgeGap, KnowledgeGapStatus
from app.analytics.domain.repositories import IKnowledgeGapRepository
from app.analytics.infrastructure.persistence.models import KnowledgeGapModel

_FIELDS = (
    "workspace_id", "topic_key", "category", "keyword", "label", "occurrences", "avg_best_score", "min_best_score",
    "sample_tickets", "first_seen_at", "last_seen_at", "is_candidate", "status_note", "status_changed_at",
    "status_changed_by", "analyzed_at",
)


class SqlAlchemyKnowledgeGapRepository(IKnowledgeGapRepository):
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_for_workspace(self, workspace_id: uuid.UUID) -> list[KnowledgeGap]:
        rows = self._session.scalars(
            select(KnowledgeGapModel).where(KnowledgeGapModel.workspace_id == workspace_id)
        ).all()
        return [self._to_domain(r) for r in rows]

    def find_by_id(self, workspace_id: uuid.UUID, gap_id: uuid.UUID) -> KnowledgeGap | None:
        row = self._session.scalars(
            select(KnowledgeGapModel).where(KnowledgeGapModel.workspace_id == workspace_id, KnowledgeGapModel.id == gap_id)
        ).one_or_none()
        return self._to_domain(row) if row is not None else None

    def save(self, gap: KnowledgeGap) -> KnowledgeGap:
        model = self._session.get(KnowledgeGapModel, gap.id)
        if model is None:
            model = KnowledgeGapModel(id=gap.id)
            self._session.add(model)
        for name in _FIELDS:
            setattr(model, name, getattr(gap, name))
        model.status = gap.status.value
        self._session.flush()
        return gap

    def search(self, workspace_id, *, status, only_candidates, include_inactive, offset, limit):
        stmt = select(KnowledgeGapModel).where(KnowledgeGapModel.workspace_id == workspace_id)
        if status:
            stmt = stmt.where(KnowledgeGapModel.status == status)
        if only_candidates:
            stmt = stmt.where(KnowledgeGapModel.is_candidate.is_(True))
        if not include_inactive:
            stmt = stmt.where(KnowledgeGapModel.occurrences > 0)
        total = int(self._session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = self._session.scalars(
            stmt.order_by(
                KnowledgeGapModel.is_candidate.desc(),
                KnowledgeGapModel.occurrences.desc(),
                KnowledgeGapModel.avg_best_score.asc().nulls_last(),
                KnowledgeGapModel.topic_key.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
        return [self._to_domain(r) for r in rows], total

    @staticmethod
    def _to_domain(model: KnowledgeGapModel) -> KnowledgeGap:
        return KnowledgeGap(
            id=model.id,
            status=KnowledgeGapStatus(model.status),
            sample_tickets=list(model.sample_tickets or []),
            **{name: getattr(model, name) for name in _FIELDS if name != "sample_tickets"},
        )
