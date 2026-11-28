"""Historial de 72 tickets de demostración para el dashboard ejecutivo y las analíticas (T106, US20).

Los tickets se identifican con ``external_itsm_id = demo-seed-001 .. demo-seed-072``: volver a ejecutar el seed solo
crea los que falten (idempotente). Los datos son determinísticos (semilla fija) y relativos a la fecha en que se
ejecuta el seed, para que los últimos 30 días del dashboard siempre tengan información:

- ~30 % resueltos por autoservicio (deflexión y ROI), ~45 % resueltos por L1, ~12 % escalados a L2 y algunos
  reabiertos tras una calificación baja (FCR y reapertura); parte de los resueltos por L1 excede su SLA.
- Calificaciones 1–5 (CSAT) y cierres automáticos sin calificación (US18).
- Los 8 más recientes siguen activos (bandeja), con diagnósticos "listos para aprobar" (US28).
- Diagnósticos de baja confianza repetidos por tema (VPN, impresora) en los últimos 30 días (brechas, US22).

No se publican eventos ni se escribe en la bitácora: el seed no es una acción de un usuario (D15).
"""
import json
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.helpdesk.domain.enums import ImpactLevel, SupportTier, TicketCategory, TicketPriority, TicketStatus
from app.helpdesk.domain.ticket import Ticket, TicketComment, TicketRating, TicketStatusChange
from app.helpdesk.infrastructure.persistence.models import TicketModel
from app.helpdesk.infrastructure.persistence.ticket_repository import SqlAlchemyTicketRepository
from app.shared.domain.specialist_group import SpecialistGroup

TOTAL_TICKETS = 72
ACTIVE_TICKETS = 8
CODE_PREFIX = "demo-seed-"
S = TicketStatus
P = TicketPriority
SLA_HOURS = {P.CRITICAL: 4, P.HIGH: 8, P.MEDIUM: 24, P.LOW: 72}  # defaults de US08
_NAMESPACE = uuid.UUID("5f2d9a40-7c1e-4b6a-9d3e-0a1b2c3d4e5f")


@dataclass(frozen=True)
class Template:
    title: str
    description: str
    category: TicketCategory
    module: str
    priority: TicketPriority
    group: SpecialistGroup
    manual: str


TEMPLATES = [
    Template("VPN corporativa no conecta (error 809)", "Desde casa la VPN muestra el error 809.", TicketCategory.NETWORK_VPN, "VPN corporativa", P.HIGH, SpecialistGroup.REDES, "Manual de acceso remoto y VPN"),
    Template("Outlook no sincroniza el correo", "Los correos nuevos no llegan a Outlook desde la mañana.", TicketCategory.EMAIL, "Outlook", P.MEDIUM, SpecialistGroup.APLICACIONES, "Guía de cuentas de correo y colaboración"),
    Template("Contraseña de dominio bloqueada", "Tras varios intentos la cuenta quedó bloqueada.", TicketCategory.ACCESS, "Active Directory", P.HIGH, SpecialistGroup.SEGURIDAD, "Guía de cuentas de correo y colaboración"),
    Template("Impresora del piso 3 no imprime", "Los documentos quedan en cola y no salen.", TicketCategory.HARDWARE, "Impresora piso 3", P.LOW, SpecialistGroup.INFRAESTRUCTURA, "Manual de periféricos"),
    Template("ERP de ventas muestra error al facturar", "Al emitir la factura aparece un error de conexión.", TicketCategory.SOFTWARE, "ERP Ventas", P.CRITICAL, SpecialistGroup.APLICACIONES, "Manual de software e instalación"),
    Template("Teams sin audio en reuniones", "En las videollamadas nadie me escucha.", TicketCategory.SOFTWARE, "Microsoft Teams", P.MEDIUM, SpecialistGroup.APLICACIONES, "Manual de videoconferencia"),
    Template("Laptop muy lenta al iniciar", "El equipo tarda más de diez minutos en encender.", TicketCategory.HARDWARE, "Laptop", P.LOW, SpecialistGroup.INFRAESTRUCTURA, "Manual de equipos laptop y PC"),
    Template("Sin acceso a la carpeta compartida S:", "Windows indica que no tengo permisos.", TicketCategory.ACCESS, "Carpeta compartida", P.MEDIUM, SpecialistGroup.INFRAESTRUCTURA, "Manual de backup y OneDrive"),
    Template("Wi-Fi de la oficina se desconecta", "La red inalámbrica se cae cada pocos minutos.", TicketCategory.NETWORK_VPN, "Wi-Fi oficina", P.MEDIUM, SpecialistGroup.REDES, "Manual de red, Wi-Fi y DNS"),
    Template("Licencia de Office vencida", "Word indica que el producto no tiene licencia.", TicketCategory.SOFTWARE, "Microsoft Office", P.LOW, SpecialistGroup.APLICACIONES, "Manual de software e instalación"),
    Template("Correo sospechoso de phishing", "Recibí un correo que pide mi clave del banco.", TicketCategory.EMAIL, "Correo corporativo", P.HIGH, SpecialistGroup.SEGURIDAD, "Guía de seguridad y phishing"),
    Template("Monitor externo no da imagen", "El segundo monitor se queda en negro.", TicketCategory.HARDWARE, "Monitor", P.LOW, SpecialistGroup.INFRAESTRUCTURA, "Manual de periféricos"),
]
# Consultas sin evidencia en los manuales (US22): índice del ticket -> plantilla. Caen en los últimos ~30 días y se
# repiten por tema (4 de VPN y 3 de impresora), así la ventana por defecto del análisis muestra dos candidatos.
LOW_CONFIDENCE_PLAN = {48: 0, 49: 0, 55: 0, 57: 0, 56: 3, 58: 3, 59: 3}


@dataclass(frozen=True)
class DemoPeople:
    workspace_id: uuid.UUID
    collaborators: list[uuid.UUID]
    analysts: list[uuid.UUID]
    specialist: uuid.UUID | None


def seed_ticket_history(session: Session, people: DemoPeople, *, now: datetime | None = None) -> int:
    """Crea los tickets demo-seed-NNN que falten. Devuelve cuántos creó. No hace commit."""
    now = now or datetime.now(UTC)
    existing = set(
        session.scalars(
            select(TicketModel.external_itsm_id).where(
                TicketModel.workspace_id == people.workspace_id, TicketModel.external_itsm_id.like(f"{CODE_PREFIX}%")
            )
        )
    )
    repo = SqlAlchemyTicketRepository(session)
    rng = random.Random(2026)
    created = 0
    for index in range(TOTAL_TICKETS):
        spec = _build(index, rng, people, now)  # siempre se genera para mantener la secuencia determinística
        if spec["code"] in existing:
            continue
        repo.save(spec["ticket"])
        session.get(TicketModel, spec["ticket"].id).external_itsm_id = spec["code"]
        if spec["diagnosis"] is not None:
            _insert_diagnosis(session, people.workspace_id, spec["ticket"], spec["diagnosis"])
        created += 1
    session.flush()
    return created


def _build(index: int, rng: random.Random, people: DemoPeople, now: datetime) -> dict:
    template = TEMPLATES[LOW_CONFIDENCE_PLAN.get(index, (index * 5) % len(TEMPLATES))]
    reporter = people.collaborators[index % len(people.collaborators)]
    analyst = people.analysts[index % len(people.analysts)]
    days_ago = 88 - index * 86 / (TOTAL_TICKETS - 1)
    created_at = (now - timedelta(days=days_ago)).replace(
        hour=8 + rng.randint(0, 9), minute=rng.randint(0, 59), second=0, microsecond=0
    )
    if created_at > now - timedelta(hours=2):
        created_at = now - timedelta(hours=2 + index % 5)
    roll = rng.random()
    sla = SLA_HOURS[template.priority]
    if index >= TOTAL_TICKETS - ACTIVE_TICKETS:
        kind = ("pending", "assigned", "assigned", "escalated", "pending", "assigned", "reopened", "awaiting")[
            index - (TOTAL_TICKETS - ACTIVE_TICKETS)
        ]
    elif index % 10 in (0, 1, 2):
        kind = "self_service"
    elif index % 10 == 3:
        kind = "escalated_resolved"
    elif index % 20 == 4:
        kind = "reopened_closed"
    else:
        kind = "l1"

    ticket = Ticket.register(
        workspace_id=people.workspace_id,
        reporter_id=reporter,
        title=template.title,
        description=template.description,
        impact_level=ImpactLevel.MEDIUM,
        affected_module=template.module,
    )
    ticket.pull_events()
    ticket.created_at = created_at
    ticket.category = template.category
    ticket.priority = template.priority
    history: list[tuple] = []
    comments: list[TicketComment] = []
    ratings: list[TicketRating] = []

    def step(prev, new, who, reason, at):
        history.append(TicketStatusChange(prev, new, who, reason, changed_at=at))

    def resolve(at, who, text_):
        comments.append(TicketComment(author_id=who, content=text_, created_at=at))
        ticket.resolved_at = at

    def close(at, stars, *, auto=False):
        if auto:
            step(S.RESOLVED, S.CLOSED, None, "Cerrado automáticamente: sin confirmación del colaborador en 72 h", at)
        else:
            step(S.RESOLVED, S.CLOSED, reporter, f"Solución confirmada por el colaborador con {stars} estrella(s)", at)
            ratings.append(TicketRating(reporter, stars, None, S.CLOSED, ticket.resolved_at, created_at=at))
        ticket.closed_at = at
        ticket.status = S.CLOSED

    t0 = created_at + timedelta(minutes=2)
    diagnosis = None
    solution = f"Se aplicó el procedimiento del {template.manual} y el colaborador confirmó el funcionamiento."
    if kind == "self_service":
        resolved = created_at + timedelta(hours=rng.uniform(0.1, 0.6))
        step(S.OPEN, S.SELF_SERVICE_PROPOSED, None, "Triaje automático: solución de autoservicio", t0)
        step(S.SELF_SERVICE_PROPOSED, S.RESOLVED, reporter, "Solución de autoservicio confirmada por el colaborador", resolved)
        ticket.resolved_at = resolved
        ticket.current_tier = SupportTier.SELF_SERVICE
        close(resolved + timedelta(minutes=30), rng.choice((4, 5, 5)))
        diagnosis = ("ANSWERED", "SELF_SERVICE", round(rng.uniform(0.82, 0.95), 4), "SELF_SERVICE_PROPOSED", template)
    else:
        step(S.OPEN, S.PENDING_ASSIGNMENT, None, "Triaje automático: requiere un analista", t0)
        step(S.PENDING_ASSIGNMENT, S.ASSIGNED_L1, None, "Asignación automática por carga de trabajo", t0 + timedelta(minutes=3))
        ticket.assigned_analyst_id = analyst
        ticket.current_tier = SupportTier.TIER_L1
        if index in LOW_CONFIDENCE_PLAN:
            diagnosis = ("INSUFFICIENT_EVIDENCE", "LOW_CONFIDENCE", round(rng.uniform(0.35, 0.55), 4), "NOT_APPLICABLE", template)

    if kind == "l1":
        hours = sla * (rng.uniform(1.1, 1.6) if roll < 0.15 else rng.uniform(0.1, 0.8))
        resolved = created_at + timedelta(hours=hours)
        step(S.ASSIGNED_L1, S.RESOLVED, analyst, "Respuesta manual del analista.", resolved)
        resolve(resolved, analyst, solution)
        if rng.random() < 0.3:
            close(resolved + timedelta(hours=72, minutes=5), None, auto=True)
        else:
            close(resolved + timedelta(hours=rng.uniform(1, 20)), rng.choice((3, 4, 4, 5, 5)))
    elif kind in ("escalated_resolved", "escalated"):
        escalated_at = created_at + timedelta(hours=rng.uniform(0.5, 1.5))
        step(S.ASSIGNED_L1, S.ESCALATED_L2, analyst, "Requiere revisión del equipo especialista", escalated_at)
        comments.append(
            TicketComment(author_id=analyst, content=f"[ESCALAMIENTO A L2 · {template.group.value}]", is_internal_note=True, created_at=escalated_at)
        )
        ticket.escalated_group, ticket.escalated_at = template.group, escalated_at
        ticket.current_tier = SupportTier.TIER_L2
        if kind == "escalated_resolved" and people.specialist is not None:
            resolved = created_at + timedelta(hours=sla * rng.uniform(0.6, 1.5))
            ticket.assigned_specialist_id, ticket.specialist_claimed_at = people.specialist, escalated_at + timedelta(minutes=20)
            step(S.ESCALATED_L2, S.RESOLVED, people.specialist, "Resuelto por el especialista de Nivel 2", resolved)
            resolve(resolved, people.specialist, solution)
            close(resolved + timedelta(hours=rng.uniform(1, 12)), rng.choice((3, 4, 5)))
        else:
            ticket.status = S.ESCALATED_L2
    elif kind == "reopened_closed":
        first = created_at + timedelta(hours=sla * 0.4)
        step(S.ASSIGNED_L1, S.RESOLVED, analyst, "Respuesta manual del analista.", first)
        reopened = first + timedelta(hours=3)
        step(S.RESOLVED, S.REOPENED, reporter, "Reabierto por el colaborador: calificó con 2 estrella(s), el problema persiste", reopened)
        ratings.append(TicketRating(reporter, 2, None, S.REOPENED, first, created_at=reopened))
        ticket.priority = P.HIGH if ticket.priority in (P.LOW, P.MEDIUM) else ticket.priority
        step(S.REOPENED, S.ASSIGNED_L1, analyst, "Retomado por el analista", reopened + timedelta(minutes=30))
        second = reopened + timedelta(hours=4)
        step(S.ASSIGNED_L1, S.RESOLVED, analyst, "Respuesta manual del analista.", second)
        resolve(second, analyst, solution)
        close(second + timedelta(hours=2), 4)
    elif kind in ("pending", "assigned"):
        if kind == "pending":
            history.pop()  # sigue esperando analista
            ticket.status, ticket.assigned_analyst_id = S.PENDING_ASSIGNMENT, None
        else:
            ticket.status = S.ASSIGNED_L1
        if diagnosis is None:
            diagnosis = ("ANSWERED", "GROUNDED", round(rng.uniform(0.72, 0.93), 4), "PENDING_REVIEW", template)
    elif kind == "reopened":
        resolved = created_at + timedelta(hours=2)
        step(S.ASSIGNED_L1, S.RESOLVED, analyst, "Respuesta manual del analista.", resolved)
        step(S.RESOLVED, S.REOPENED, reporter, "Reabierto por el colaborador: calificó con 1 estrella(s), el problema persiste", resolved + timedelta(hours=1))
        ratings.append(TicketRating(reporter, 1, None, S.REOPENED, resolved, created_at=resolved + timedelta(hours=1)))
        ticket.priority = P.HIGH if ticket.priority in (P.LOW, P.MEDIUM) else ticket.priority
        ticket.status = S.REOPENED
    elif kind == "awaiting":
        resolved = now - timedelta(hours=5)
        step(S.ASSIGNED_L1, S.RESOLVED, analyst, "Respuesta manual del analista.", resolved)
        resolve(resolved, analyst, solution)
        ticket.status = S.RESOLVED

    ticket.status_history = history
    ticket.comments = comments
    ticket.ratings = ratings
    ticket.updated_at = max([created_at] + [h.changed_at for h in history])
    return {"code": f"{CODE_PREFIX}{index + 1:03d}", "ticket": ticket, "diagnosis": diagnosis}


def _insert_diagnosis(session: Session, workspace_id: uuid.UUID, ticket: Ticket, diagnosis: tuple) -> None:
    outcome, confidence, score, review, template = diagnosis
    sources = []
    if outcome == "ANSWERED":
        sources = [
            {
                "reference": "F1",
                "chunk_id": str(uuid.uuid5(_NAMESPACE, f"chunk-{template.module}")),
                "document_id": str(uuid.uuid5(_NAMESPACE, f"doc-{template.manual}")),
                "document_title": template.manual,
                "citation": f"{template.manual}, sección «{template.module}», párr. 1",
                "similarity": score,
            }
        ]
    session.execute(
        text(
            "INSERT INTO triage_diagnoses (workspace_id, ticket_id, outcome, confidence_level, best_score, "
            "similarity_threshold, self_service_threshold, review_status, summary, sources, created_at, updated_at) "
            "VALUES (:ws, :t, :o, :c, :s, 0.68, 0.80, :r, :summary, CAST(:src AS jsonb), :at, :at)"
        ),
        {
            "ws": workspace_id,
            "t": ticket.id,
            "o": outcome,
            "c": confidence,
            "s": score,
            "r": review,
            "summary": f"Sigue el procedimiento del {template.manual}." if outcome == "ANSWERED" else None,
            "src": json.dumps(sources),
            "at": ticket.created_at + timedelta(minutes=1),
        },
    )
