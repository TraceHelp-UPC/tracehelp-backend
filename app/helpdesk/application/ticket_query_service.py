"""Casos de uso de consulta de tickets (TS08): bandeja del analista, historial y detalle."""
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.helpdesk.application.ports import (
    HelpdeskRules,
    IBusinessRulesProvider,
    ISelfServiceRecommendationReader,
    SelfServiceRecommendation,
)
from app.helpdesk.application.status_change_policy import Actor
from app.helpdesk.application.ticket_queries import (
    SCOPE_STATUSES,
    EvidenceFile,
    ITicketReadModel,
    IUserDirectory,
    MessageView,
    QueueScope,
    TicketOrder,
    TicketSearchCriteria,
    TicketSummary,
)
from app.helpdesk.domain.enums import TicketPriority, TicketStatus
from app.helpdesk.domain.exceptions import EvidenceNotFoundError, TicketAccessDeniedError, TicketNotFoundError
from app.helpdesk.domain.repositories import ITicketRepository
from app.helpdesk.domain.sla import SlaEvaluation
from app.helpdesk.domain.ticket import Ticket
from app.iam.domain.permissions import Permission
from app.shared.domain.pagination import Page, PageRequest

MAX_SEARCH_LENGTH = 100


@dataclass(frozen=True)
class TicketListing:
    """Una página de resúmenes con los nombres de solicitantes y responsables."""

    page: Page[TicketSummary]
    names: dict[uuid.UUID, str]
    sla: dict[uuid.UUID, SlaEvaluation] = field(default_factory=dict)


@dataclass(frozen=True)
class NextTicket:
    """Resultado de "Aprobar y pasar al siguiente" (US28, T111): el siguiente de la bandeja y cuántos quedan."""

    listing: TicketListing
    remaining: int


@dataclass(frozen=True)
class TicketDetail:
    ticket: Ticket
    names: dict[uuid.UUID, str]
    include_internal_notes: bool
    self_service_recommendation: SelfServiceRecommendation | None = None
    sla: SlaEvaluation | None = None


@dataclass(frozen=True)
class TicketStatusHistoryEntryView:
    id: uuid.UUID
    ticket_id: uuid.UUID
    previous_status: str
    new_status: str
    changed_by: uuid.UUID | None
    changed_by_name: str
    reason: str | None
    changed_at: object


@dataclass(frozen=True)
class TicketStatusHistoryView:
    ticket_id: uuid.UUID
    items: list[TicketStatusHistoryEntryView]


@dataclass(frozen=True)
class MessageListing:
    """Una página de mensajes del hilo con los nombres de los autores."""

    ticket_id: uuid.UUID
    reporter_id: uuid.UUID
    page: Page[MessageView]
    names: dict[uuid.UUID, str]


def _clean_search(search: str | None) -> str | None:
    search = (search or "").strip()
    return search[:MAX_SEARCH_LENGTH] or None


class TicketQueryService:
    def __init__(
        self,
        read_model: ITicketReadModel,
        tickets: ITicketRepository,
        users: IUserDirectory,
        self_service_reader: ISelfServiceRecommendationReader | None = None,
        rules: IBusinessRulesProvider | None = None,
        clock=None,
    ) -> None:
        self._read_model = read_model
        self._tickets = tickets
        self._users = users
        self._self_service_reader = self_service_reader
        self._rules = rules
        self._clock = clock or (lambda: datetime.now(UTC))

    def queue(
        self,
        actor: Actor,
        *,
        scope: QueueScope = QueueScope.MINE,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        search: str | None = None,
        page: PageRequest = PageRequest(),
        ready_to_approve: bool = False,
        min_certainty: float | None = None,
        order: TicketOrder = TicketOrder.SLA,
        exclude_ticket_id: uuid.UUID | None = None,
    ) -> TicketListing:
        """Bandeja del analista (W-06), ordenada por vencimiento SLA (D07) o por certeza (US28).

        Requiere tickets:manage (lo valida la API).

        D20: "mine" separa niveles (L1 = ASSIGNED_L1/REOPENED asignados; L2 = ESCALATED_L2 tomados) y
        "escalated" muestra a cada especialista solo su grupo y los escalados sin grupo.
        """
        statuses = SCOPE_STATUSES[scope]
        if status is not None:
            statuses = statuses & {status}  # un estado fuera de la pestaña da una lista vacía
        escalated_group = None
        if scope is QueueScope.ESCALATED and actor.can(Permission.TICKETS_RESOLVE_ESCALATED):
            escalated_group = self._users.specialist_group(actor.id)
        rules = self._rules_for(actor.workspace_id)
        criteria = TicketSearchCriteria(
            workspace_id=actor.workspace_id,
            statuses=statuses,
            priorities=frozenset({priority}) if priority else None,
            mine_of=actor.id if scope is QueueScope.MINE else None,
            escalated_group=escalated_group,
            search=_clean_search(search),
            order=order,
            sla_hours=tuple((p.value, h) for p, h in rules.sla.hours_by_priority.items()),
            ready_to_approve=ready_to_approve,
            min_certainty=min_certainty,
            exclude_ticket_id=exclude_ticket_id,
        )
        return self._listing(criteria, page, rules)

    def next_in_queue(self, actor: Actor, *, after: uuid.UUID | None, **filters) -> NextTicket:
        """Siguiente ticket de la bandeja con los mismos filtros y orden, sin el ticket `after` (US28, T111)."""
        listing = self.queue(actor, page=PageRequest(page=1, size=1), exclude_ticket_id=after, **filters)
        return NextTicket(listing=listing, remaining=listing.page.total)

    def my_history(
        self,
        actor: Actor,
        *,
        status: TicketStatus | None = None,
        search: str | None = None,
        page: PageRequest = PageRequest(),
    ) -> TicketListing:
        """Tickets que reportó el usuario (W-04), del más reciente al más antiguo."""
        criteria = TicketSearchCriteria(
            workspace_id=actor.workspace_id,
            statuses=frozenset({status}) if status else None,
            reporter_id=actor.id,
            search=_clean_search(search),
            order=TicketOrder.RECENT,
        )
        return self._listing(criteria, page, self._rules_for(actor.workspace_id))

    def detail(self, actor: Actor, ticket_id: uuid.UUID) -> TicketDetail:
        """Detalle del ticket (W-05 / W-07). Lo ve quien lo reportó o el equipo de soporte del mismo workspace."""
        ticket = self._visible_ticket(actor, ticket_id)
        ids = {ticket.reporter_id, *(c.author_id for c in ticket.comments)}
        if ticket.assigned_analyst_id:
            ids.add(ticket.assigned_analyst_id)
        if ticket.assigned_specialist_id:
            ids.add(ticket.assigned_specialist_id)
        recommendation = (
            self._self_service_reader.for_ticket(ticket.id)
            if ticket.status is TicketStatus.SELF_SERVICE_PROPOSED and self._self_service_reader is not None
            else None
        )
        sla = self._rules_for(ticket.workspace_id).sla.evaluate(
            created_at=ticket.created_at,
            priority=ticket.priority,
            status=ticket.status,
            resolved_at=ticket.resolved_at,
            now=self._clock(),
        )
        return TicketDetail(
            ticket=ticket,
            names=self._users.display_names(ids),
            include_internal_notes=actor.is_support_staff,
            self_service_recommendation=recommendation,
            sla=sla,
        )

    def evidence(self, actor: Actor, ticket_id: uuid.UUID, evidence_id: uuid.UUID) -> EvidenceFile:
        """Contenido de una captura, con las mismas reglas de acceso que el detalle."""
        self._visible_ticket(actor, ticket_id)
        evidence = self._read_model.get_evidence(ticket_id, evidence_id)
        if evidence is None:
            raise EvidenceNotFoundError("La captura no existe.")
        return evidence

    def history(self, actor: Actor, ticket_id: uuid.UUID) -> TicketStatusHistoryView:
        """Historial cronológico de cambios de estado del ticket (US14, T45)."""
        ticket = self._visible_ticket(actor, ticket_id)
        entries = sorted(ticket.status_history, key=lambda h: h.changed_at)
        actor_ids = {h.changed_by for h in entries if h.changed_by is not None}
        names = self._users.display_names(actor_ids) if actor_ids else {}
        items = [
            TicketStatusHistoryEntryView(
                id=h.id,
                ticket_id=ticket.id,
                previous_status=h.previous_status.value,
                new_status=h.new_status.value,
                changed_by=h.changed_by,
                changed_by_name=names.get(h.changed_by, "Usuario") if h.changed_by else "Sistema",
                reason=h.reason,
                changed_at=h.changed_at,
            )
            for h in entries
        ]
        return TicketStatusHistoryView(ticket_id=ticket.id, items=items)

    def messages(self, actor: Actor, ticket_id: uuid.UUID, page: PageRequest = PageRequest(size=50)) -> MessageListing:
        """Hilo de mensajes del ticket (US26), del más antiguo al más reciente.

        Misma visibilidad que el detalle. Las notas internas solo las ve el soporte y se filtran en SQL.
        """
        ticket = self._visible_ticket(actor, ticket_id)
        result = self._read_model.messages(ticket.id, actor.is_support_staff, page)
        names = self._users.display_names({m.author_id for m in result.items})
        return MessageListing(ticket_id=ticket.id, reporter_id=ticket.reporter_id, page=result, names=names)

    def _visible_ticket(self, actor: Actor, ticket_id: uuid.UUID) -> Ticket:
        ticket = self._tickets.find_by_id(ticket_id)
        if ticket is None or ticket.workspace_id != actor.workspace_id:
            raise TicketNotFoundError("El ticket no existe.")
        if not actor.is_support_staff and ticket.reporter_id != actor.id:
            raise TicketAccessDeniedError("No tienes acceso a este ticket: solo lo ven quien lo reportó y el equipo de soporte.")
        return ticket

    def _rules_for(self, workspace_id: uuid.UUID) -> HelpdeskRules:
        return self._rules.for_workspace(workspace_id) if self._rules is not None else HelpdeskRules()

    def _listing(self, criteria: TicketSearchCriteria, page: PageRequest, rules: HelpdeskRules) -> TicketListing:
        result = self._read_model.search(criteria, page)
        page.ensure_in_range(result.total)
        ids = {t.reporter_id for t in result.items} | {t.assigned_analyst_id for t in result.items if t.assigned_analyst_id}
        ids |= {t.assigned_specialist_id for t in result.items if t.assigned_specialist_id}
        now = self._clock()
        sla = {
            t.id: rules.sla.evaluate(
                created_at=t.created_at, priority=t.priority, status=t.status, resolved_at=t.resolved_at, now=now
            )
            for t in result.items
        }
        return TicketListing(page=result, names=self._users.display_names(ids), sla=sla)
