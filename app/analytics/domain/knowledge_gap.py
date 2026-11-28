"""Detección de brechas de conocimiento a partir de alertas de baja confianza del motor RAG (US22, T100).

Una *alerta* es un ticket cuyo triaje no encontró evidencia suficiente en los manuales (LowConfidenceAlertRaised o
diagnóstico LOW_CONFIDENCE). ``KnowledgeGapDomainService`` agrupa las alertas por **tema** (categoría técnica +
palabra clave del módulo afectado o del asunto) y marca como *candidato a nueva documentación* todo tema que se
repite al menos ``min_occurrences`` veces en la ventana analizada (US22 escenarios 1 y 3).

El tema se calcula de forma determinística y sin IA, para que el resultado sea reproducible y auditable.
"""
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.analytics.domain.exceptions import InvalidKnowledgeGapStatusError

MAX_SAMPLE_TICKETS = 5
MAX_KEYWORD_LENGTH = 60
NO_CATEGORY = "Otro"

# Palabras que no describen un tema técnico (artículos, verbos y términos genéricos de soporte)
STOPWORDS = frozenset(
    """
    a al algo ante como con contra cual cuando de del desde donde el ella en entre era es esta este esto hay la las
    le les lo los me mi mis muy nada ni no nos o otra otro para pero por porque que se sea ser si sin sobre su sus
    tambien te tengo tiene todo todos tu un una uno unos y ya yo
    abre abrir acceder acceso aparece aparecen ayuda carga cargar conecta conectar conexion da dar deja dejo
    entrar equipo error errores esta estan favor falla fallas fallo funciona funcionando hace hacer inicia iniciar
    lento lenta mensaje momento muestra necesito problema problemas puede pueden puedo responde sale salir sirve
    sistema solicito urgente usuario ver veo
    """.split()
)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#./-]{1,}")


class KnowledgeGapStatus(StrEnum):
    OPEN = "OPEN"  # pendiente de documentar
    DOCUMENTED = "DOCUMENTED"  # el líder indicó que ya cargó o actualizó el manual
    DISMISSED = "DISMISSED"  # el líder lo descartó (no requiere manual)


def normalize(text: str | None) -> str:
    """Minúsculas, sin tildes y con espacios simples."""
    raw = unicodedata.normalize("NFKD", text or "")
    ascii_text = "".join(ch for ch in raw if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", ascii_text).strip()


def keyword_for(affected_module: str | None, title: str | None) -> str | None:
    """Palabra clave del tema: el módulo afectado normalizado o, si falta, el primer término significativo del asunto."""
    module = normalize(affected_module)
    if module:
        return module[:MAX_KEYWORD_LENGTH]
    for token in _TOKEN.findall(normalize(title)):
        token = token.strip("./-")
        if len(token) >= 3 and token not in STOPWORDS and not token.isdigit():
            return token[:MAX_KEYWORD_LENGTH]
    return None


@dataclass(frozen=True)
class LowConfidenceAlert:
    """Ticket que el motor RAG no pudo fundamentar con los manuales."""

    ticket_id: uuid.UUID
    ticket_code: str
    title: str
    category: str | None
    affected_module: str | None
    best_score: float | None
    occurred_at: datetime


@dataclass(frozen=True)
class TopicGroup:
    topic_key: str
    category: str
    keyword: str | None
    label: str
    alerts: tuple[LowConfidenceAlert, ...]
    is_candidate: bool

    @property
    def occurrences(self) -> int:
        return len(self.alerts)

    @property
    def avg_best_score(self) -> float | None:
        scores = [a.best_score for a in self.alerts if a.best_score is not None]
        return round(sum(scores) / len(scores), 4) if scores else None

    @property
    def min_best_score(self) -> float | None:
        scores = [a.best_score for a in self.alerts if a.best_score is not None]
        return round(min(scores), 4) if scores else None

    @property
    def first_seen_at(self) -> datetime:
        return min(a.occurred_at for a in self.alerts)

    @property
    def last_seen_at(self) -> datetime:
        return max(a.occurred_at for a in self.alerts)

    def sample(self) -> list[dict]:
        """Hasta 5 tickets, los más recientes primero, sin descripción (solo código, asunto y puntaje)."""
        recent = sorted(self.alerts, key=lambda a: a.occurred_at, reverse=True)[:MAX_SAMPLE_TICKETS]
        return [
            {
                "ticket_id": str(a.ticket_id),
                "code": a.ticket_code,
                "title": a.title,
                "best_score": a.best_score,
                "occurred_at": a.occurred_at.isoformat(),
            }
            for a in recent
        ]


class KnowledgeGapDomainService:
    """Agrupa alertas de baja confianza por tema e identifica candidatos a nueva documentación."""

    def __init__(self, min_occurrences: int = 3) -> None:
        if min_occurrences < 1:
            raise ValueError("min_occurrences debe ser 1 o mayor")
        self._min = min_occurrences

    def group(self, alerts: Iterable[LowConfidenceAlert]) -> list[TopicGroup]:
        buckets: dict[str, list[LowConfidenceAlert]] = {}
        meta: dict[str, tuple[str, str | None]] = {}
        seen: set[uuid.UUID] = set()
        for alert in alerts:
            if alert.ticket_id in seen:  # una alerta por ticket aunque haya varias fuentes
                continue
            seen.add(alert.ticket_id)
            category = alert.category or NO_CATEGORY
            keyword = keyword_for(alert.affected_module, alert.title)
            key = f"{normalize(category)}|{keyword or '-'}"
            buckets.setdefault(key, []).append(alert)
            meta[key] = (category, keyword)

        groups = [
            TopicGroup(
                topic_key=key,
                category=meta[key][0],
                keyword=meta[key][1],
                label=_label(meta[key][0], meta[key][1], items),
                alerts=tuple(items),
                is_candidate=len(items) >= self._min,
            )
            for key, items in buckets.items()
        ]
        # Más repetidos primero; a igual frecuencia, peor puntaje promedio primero
        return sorted(groups, key=lambda g: (-g.occurrences, g.avg_best_score if g.avg_best_score is not None else 1.0, g.topic_key))


def _label(category: str, keyword: str | None, alerts: list[LowConfidenceAlert]) -> str:
    if keyword is None:
        return f"{category} · sin tema identificado"
    # Usa la forma original más frecuente del módulo para la etiqueta (respeta mayúsculas del usuario)
    originals = Counter((a.affected_module or "").strip() for a in alerts if normalize(a.affected_module) == keyword)
    display = originals.most_common(1)[0][0] if originals else keyword
    return f"{category} · {display}"


@dataclass(eq=False)
class KnowledgeGap:
    """Tema con alertas de baja confianza registrado en analytics_knowledge_gaps."""

    workspace_id: uuid.UUID
    topic_key: str
    category: str
    keyword: str | None
    label: str
    occurrences: int = 0
    avg_best_score: float | None = None
    min_best_score: float | None = None
    sample_tickets: list[dict] = field(default_factory=list)
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    is_candidate: bool = False
    status: KnowledgeGapStatus = KnowledgeGapStatus.OPEN
    status_note: str | None = None
    status_changed_at: datetime | None = None
    status_changed_by: uuid.UUID | None = None
    analyzed_at: datetime | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)

    def apply_analysis(self, group: TopicGroup | None, analyzed_at: datetime) -> bool:
        """Actualiza el tema con el último análisis. Devuelve True si pasó a ser candidato en este análisis.

        Sin alertas en la ventana queda en 0 ocurrencias y deja de ser candidato (se conserva el historial).
        Un tema DOCUMENTED o DISMISSED vuelve a OPEN si aparece una alerta posterior a ese cambio de estado.
        """
        was_candidate = self.is_candidate
        self.analyzed_at = analyzed_at
        if group is None:
            self.occurrences, self.is_candidate = 0, False
            self.avg_best_score = self.min_best_score = None
            self.sample_tickets = []
            return False
        self.label = group.label
        self.occurrences = group.occurrences
        self.avg_best_score = group.avg_best_score
        self.min_best_score = group.min_best_score
        self.sample_tickets = group.sample()
        self.first_seen_at = min(filter(None, [self.first_seen_at, group.first_seen_at]))
        self.last_seen_at = group.last_seen_at
        self.is_candidate = group.is_candidate
        if (
            self.status is not KnowledgeGapStatus.OPEN
            and self.status_changed_at is not None
            and group.last_seen_at > self.status_changed_at
        ):
            self.status = KnowledgeGapStatus.OPEN
            self.status_note = "Reabierto: hubo nuevas consultas sin evidencia después del cambio de estado."
            self.status_changed_at = analyzed_at
            self.status_changed_by = None
            return self.is_candidate
        return self.is_candidate and not was_candidate

    def change_status(self, status: KnowledgeGapStatus, *, changed_by: uuid.UUID, note: str | None, now: datetime) -> None:
        if not isinstance(status, KnowledgeGapStatus):
            raise InvalidKnowledgeGapStatusError("Estado de brecha no válido.")
        clean = (note or "").strip() or None
        if clean and len(clean) > 500:
            raise InvalidKnowledgeGapStatusError("La nota no puede superar los 500 caracteres.")
        self.status = status
        self.status_note = clean
        self.status_changed_at = now
        self.status_changed_by = changed_by
