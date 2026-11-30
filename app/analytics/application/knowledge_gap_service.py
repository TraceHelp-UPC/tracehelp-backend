"""Casos de uso de brechas de conocimiento (US22, T100): análisis periódico, consulta y cambio de estado."""
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.analytics.application.ports import ILowConfidenceAlertReader
from app.analytics.domain.events import KnowledgeGapDetected
from app.analytics.domain.exceptions import KnowledgeGapNotFoundError
from app.analytics.domain.knowledge_gap import KnowledgeGap, KnowledgeGapDomainService, KnowledgeGapStatus
from app.analytics.domain.repositories import IKnowledgeGapRepository
from app.shared.domain.pagination import Page, PageRequest

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KnowledgeGapAnalysis:
    """Resultado de un análisis: cuántas alertas se agruparon y cuántos temas quedaron como candidatos."""

    workspace_id: uuid.UUID
    analyzed_at: datetime
    window_days: int
    min_occurrences: int
    similarity_threshold: float
    total_alerts: int
    topics: int
    candidates: int
    new_candidates: int


@dataclass(frozen=True)
class KnowledgeGapListing:
    page: Page[KnowledgeGap]
    analyzed_at: datetime | None
    window_days: int
    min_occurrences: int
    similarity_threshold: float
    names: dict[uuid.UUID, str]


class KnowledgeGapService:
    def __init__(
        self,
        session: Session,
        gaps: IKnowledgeGapRepository,
        alerts: ILowConfidenceAlertReader,
        *,
        window_days: int = 30,
        min_occurrences: int = 3,
        events: Any | None = None,
        user_names: Callable[[set[uuid.UUID]], dict[uuid.UUID, str]] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._gaps = gaps
        self._alerts = alerts
        self._window_days = window_days
        self._min = min_occurrences
        self._events = events
        self._user_names = user_names or (lambda _: {})
        self._clock = clock or (lambda: datetime.now(UTC))

    def analyze(self, workspace_id: uuid.UUID) -> KnowledgeGapAnalysis:
        """Agrupa las alertas de la ventana por tema y actualiza analytics_knowledge_gaps (US22 esc. 1 y 3).

        Hace commit y luego publica KnowledgeGapDetected por cada tema que pasó a ser candidato.
        """
        now = self._clock()
        alerts = self._alerts.alerts_since(workspace_id, now - timedelta(days=self._window_days))
        groups = KnowledgeGapDomainService(self._min).group(alerts)
        existing = {gap.topic_key: gap for gap in self._gaps.list_for_workspace(workspace_id)}
        detected: list[KnowledgeGap] = []

        for group in groups:
            gap = existing.pop(group.topic_key, None) or KnowledgeGap(
                workspace_id=workspace_id,
                topic_key=group.topic_key,
                category=group.category,
                keyword=group.keyword,
                label=group.label,
            )
            if gap.apply_analysis(group, now):
                detected.append(gap)
            self._gaps.save(gap)
        for stale in existing.values():  # temas sin alertas recientes: se conservan con 0 ocurrencias
            stale.apply_analysis(None, now)
            self._gaps.save(stale)
        self._session.commit()

        if self._events is not None:
            for gap in detected:
                self._events.publish(
                    KnowledgeGapDetected(
                        workspace_id=workspace_id,
                        gap_id=gap.id,
                        topic_key=gap.topic_key,
                        label=gap.label,
                        occurrences=gap.occurrences,
                        avg_best_score=gap.avg_best_score,
                    )
                )
        return KnowledgeGapAnalysis(
            workspace_id=workspace_id,
            analyzed_at=now,
            window_days=self._window_days,
            min_occurrences=self._min,
            similarity_threshold=self._alerts.similarity_threshold(workspace_id),
            total_alerts=sum(g.occurrences for g in groups),
            topics=len(groups),
            candidates=sum(1 for g in groups if g.is_candidate),
            new_candidates=len(detected),
        )

    def analyze_all(self) -> list[KnowledgeGapAnalysis]:
        """Job periódico knowledge_gap_analysis: un workspace que falla no detiene a los demás."""
        results = []
        for workspace_id in self._alerts.active_workspace_ids():
            try:
                results.append(self.analyze(workspace_id))
            except Exception:  # noqa: BLE001
                self._session.rollback()
                logger.exception("Falló el análisis de brechas del workspace %s", workspace_id)
        return results

    def search(
        self,
        workspace_id: uuid.UUID,
        *,
        status: KnowledgeGapStatus | None,
        only_candidates: bool,
        include_inactive: bool,
        page: PageRequest,
    ) -> KnowledgeGapListing:
        items, total = self._gaps.search(
            workspace_id,
            status=status.value if status else None,
            only_candidates=only_candidates,
            include_inactive=include_inactive,
            offset=page.offset,
            limit=page.size,
        )
        page.ensure_in_range(total)
        all_gaps = self._gaps.list_for_workspace(workspace_id) if items else []
        analyzed = max((g.analyzed_at for g in all_gaps if g.analyzed_at), default=None)
        ids = {g.status_changed_by for g in items if g.status_changed_by}
        return KnowledgeGapListing(
            page=Page(items=items, page=page.page, size=page.size, total=total),
            analyzed_at=analyzed,
            window_days=self._window_days,
            min_occurrences=self._min,
            similarity_threshold=self._alerts.similarity_threshold(workspace_id),
            names=self._user_names(ids) if ids else {},
        )

    def change_status(
        self, workspace_id: uuid.UUID, gap_id: uuid.UUID, status: KnowledgeGapStatus, *, changed_by: uuid.UUID,
        note: str | None,
    ) -> KnowledgeGap:
        gap = self._gaps.find_by_id(workspace_id, gap_id)
        if gap is None:
            raise KnowledgeGapNotFoundError("La brecha de conocimiento no existe.")
        gap.change_status(status, changed_by=changed_by, note=note, now=self._clock())
        self._gaps.save(gap)
        self._session.commit()
        return gap

    def display_names(self, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        return self._user_names(user_ids) if user_ids else {}
