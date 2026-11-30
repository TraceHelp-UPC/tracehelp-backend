"""Consultas SQL de tickets para las bandejas (TS08).

Selecciona columnas sueltas en lugar de entidades: así no se cargan las relaciones (evidencias y comentarios)
ni el contenido binario de las capturas.
"""
import re
import uuid

from sqlalchemy import Select, and_, case, column, exists, false, func, or_, select, table
from sqlalchemy.orm import Session, undefer

from app.helpdesk.application.ticket_queries import (
    MINE_L1_STATUSES,
    MINE_L2_STATUSES,
    EvidenceFile,
    ITicketReadModel,
    MessageView,
    TicketOrder,
    TicketSearchCriteria,
    TicketSummary,
)
from app.helpdesk.domain.enums import TicketPriority
from app.helpdesk.infrastructure.persistence.models import TicketCommentModel, TicketEvidenceModel, TicketModel
from app.shared.domain.pagination import Page, PageRequest

_CODE = re.compile(r"^(?:tk-?)?0*(\d{1,9})$", re.I)

_PRIORITY_RANK = case(
    {
        TicketPriority.CRITICAL: 0,
        TicketPriority.HIGH: 1,
        TicketPriority.MEDIUM: 2,
        TicketPriority.LOW: 3,
    },
    value=TicketModel.priority,
    else_=4,
)


# Vista mínima de triage_diagnoses (Smart Triage) sin importar su modelo: solo lectura (US28, T111)
_DIAGNOSES = table(
    "triage_diagnoses",
    column("ticket_id"),
    column("best_score"),
    column("review_status"),
    column("outcome"),
    column("sources"),
)
_CERTAINTY = (
    select(_DIAGNOSES.c.best_score)
    .where(_DIAGNOSES.c.ticket_id == TicketModel.id)
    .correlate(TicketModel)
    .limit(1)
    .scalar_subquery()
)
# "Listo para aprobar": la IA respondió con evidencia sobre el umbral de D-04, citó el manual y espera revisión HITL
_READY_TO_APPROVE = (
    exists()
    .where(
        _DIAGNOSES.c.ticket_id == TicketModel.id,
        _DIAGNOSES.c.review_status == "PENDING_REVIEW",
        _DIAGNOSES.c.outcome == "ANSWERED",
        func.jsonb_array_length(_DIAGNOSES.c.sources) > 0,
    )
    .correlate(TicketModel)
)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SqlAlchemyTicketReadModel(ITicketReadModel):
    def __init__(self, session: Session) -> None:
        self._session = session

    def search(self, criteria: TicketSearchCriteria, page: PageRequest) -> Page[TicketSummary]:
        conditions = self._conditions(criteria)
        total = self._session.scalar(select(func.count()).select_from(TicketModel).where(*conditions)) or 0

        evidence_count = (
            select(func.count(TicketEvidenceModel.id))
            .where(TicketEvidenceModel.ticket_id == TicketModel.id)
            .correlate(TicketModel)
            .scalar_subquery()
        )
        stmt: Select = select(
            TicketModel.id,
            TicketModel.ticket_number,
            TicketModel.title,
            TicketModel.status,
            TicketModel.priority,
            TicketModel.category,
            TicketModel.impact_level,
            TicketModel.current_tier,
            TicketModel.affected_module,
            TicketModel.reporter_id,
            TicketModel.assigned_analyst_id,
            TicketModel.escalated_group,
            TicketModel.assigned_specialist_id,
            TicketModel.specialist_claimed_at,
            _CERTAINTY.label("certainty_score"),
            _READY_TO_APPROVE.label("ready_to_approve"),
            evidence_count.label("evidence_count"),
            TicketModel.created_at,
            TicketModel.updated_at,
            TicketModel.resolved_at,
        ).where(*conditions)
        if criteria.order in (TicketOrder.SLA, TicketOrder.CERTAINTY) and criteria.sla_hours:
            # D07: vence antes, se atiende antes. due = created_at + horas SLA de su prioridad
            hours = dict(criteria.sla_hours)
            sla_hours = case(
                {TicketPriority(p): h for p, h in hours.items()}, value=TicketModel.priority, else_=max(hours.values())
            )
            due_at = TicketModel.created_at + func.make_interval(0, 0, 0, 0, sla_hours)
            sla_order = (due_at.asc(), _PRIORITY_RANK, TicketModel.created_at.asc(), TicketModel.ticket_number.asc())
            if criteria.order is TicketOrder.CERTAINTY:
                stmt = stmt.order_by(_CERTAINTY.desc().nulls_last(), *sla_order)
            else:
                stmt = stmt.order_by(*sla_order)
        elif criteria.order is TicketOrder.CERTAINTY:
            stmt = stmt.order_by(_CERTAINTY.desc().nulls_last(), _PRIORITY_RANK, TicketModel.created_at.asc())
        elif criteria.order in (TicketOrder.PRIORITY, TicketOrder.SLA):
            stmt = stmt.order_by(_PRIORITY_RANK, TicketModel.created_at.asc(), TicketModel.ticket_number.asc())
        else:
            stmt = stmt.order_by(TicketModel.created_at.desc(), TicketModel.ticket_number.desc())

        rows = self._session.execute(stmt.offset(page.offset).limit(page.size)).all()
        items = [
            TicketSummary(
                id=r.id,
                number=r.ticket_number,
                title=r.title,
                status=r.status,
                priority=r.priority,
                impact_level=r.impact_level.value,
                current_tier=r.current_tier.value,
                affected_module=r.affected_module,
                reporter_id=r.reporter_id,
                assigned_analyst_id=r.assigned_analyst_id,
                evidence_count=r.evidence_count,
                created_at=r.created_at,
                updated_at=r.updated_at,
                category=r.category.value if r.category else None,
                resolved_at=r.resolved_at,
                escalated_group=r.escalated_group.value if r.escalated_group else None,
                assigned_specialist_id=r.assigned_specialist_id,
                specialist_claimed_at=r.specialist_claimed_at,
                certainty_score=float(r.certainty_score) if r.certainty_score is not None else None,
                ready_to_approve=bool(r.ready_to_approve),
            )
            for r in rows
        ]
        return Page(items=items, page=page.page, size=page.size, total=total)

    def messages(self, ticket_id: uuid.UUID, include_internal: bool, page: PageRequest) -> Page[MessageView]:
        conditions = [TicketCommentModel.ticket_id == ticket_id]
        if not include_internal:
            conditions.append(TicketCommentModel.is_internal_note.is_(False))
        total = self._session.scalar(select(func.count()).select_from(TicketCommentModel).where(*conditions)) or 0
        page.ensure_in_range(total)
        rows = self._session.execute(
            select(
                TicketCommentModel.id,
                TicketCommentModel.ticket_id,
                TicketCommentModel.author_id,
                TicketCommentModel.content,
                TicketCommentModel.is_internal_note,
                TicketCommentModel.is_ai_generated,
                TicketCommentModel.created_at,
            )
            .where(*conditions)
            .order_by(TicketCommentModel.created_at.asc(), TicketCommentModel.id.asc())
            .offset(page.offset)
            .limit(page.size)
        ).all()
        items = [
            MessageView(
                id=r.id,
                ticket_id=r.ticket_id,
                author_id=r.author_id,
                content=r.content,
                is_internal_note=r.is_internal_note,
                is_ai_generated=r.is_ai_generated,
                created_at=r.created_at,
            )
            for r in rows
        ]
        return Page(items=items, page=page.page, size=page.size, total=total)

    def get_evidence(self, ticket_id: uuid.UUID, evidence_id: uuid.UUID) -> EvidenceFile | None:
        stmt = (
            select(TicketEvidenceModel)
            .where(TicketEvidenceModel.id == evidence_id, TicketEvidenceModel.ticket_id == ticket_id)
            .options(undefer(TicketEvidenceModel.file_data))
        )
        model = self._session.scalars(stmt).one_or_none()
        if model is None:
            return None
        return EvidenceFile(id=model.id, file_name=model.file_name, mime_type=model.mime_type, content=model.file_data)

    @staticmethod
    def _conditions(criteria: TicketSearchCriteria) -> list:
        conditions = [TicketModel.workspace_id == criteria.workspace_id]
        if criteria.statuses is not None:
            conditions.append(TicketModel.status.in_(criteria.statuses) if criteria.statuses else false())
        if criteria.priorities:
            conditions.append(TicketModel.priority.in_(criteria.priorities))
        if criteria.reporter_id is not None:
            conditions.append(TicketModel.reporter_id == criteria.reporter_id)
        if criteria.assigned_analyst_id is not None:
            conditions.append(TicketModel.assigned_analyst_id == criteria.assigned_analyst_id)
        if criteria.mine_of is not None:
            conditions.append(
                or_(
                    and_(
                        TicketModel.assigned_analyst_id == criteria.mine_of,
                        TicketModel.status.in_(MINE_L1_STATUSES),
                    ),
                    and_(
                        TicketModel.assigned_specialist_id == criteria.mine_of,
                        TicketModel.status.in_(MINE_L2_STATUSES),
                    ),
                )
            )
        if criteria.ready_to_approve:
            conditions.append(_READY_TO_APPROVE)
        if criteria.min_certainty is not None:
            conditions.append(_CERTAINTY >= criteria.min_certainty)
        if criteria.exclude_ticket_id is not None:
            conditions.append(TicketModel.id != criteria.exclude_ticket_id)
        if criteria.escalated_group is not None:
            conditions.append(
                or_(TicketModel.escalated_group == criteria.escalated_group, TicketModel.escalated_group.is_(None))
            )
        if criteria.search:
            text_match = TicketModel.title.ilike(f"%{_escape_like(criteria.search)}%", escape="\\")
            code = _CODE.match(criteria.search)
            conditions.append(or_(text_match, TicketModel.ticket_number == int(code.group(1))) if code else text_match)
        return conditions
