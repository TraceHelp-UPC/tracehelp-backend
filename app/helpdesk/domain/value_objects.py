"""Value objects del contexto Helpdesk."""
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.helpdesk.domain.exceptions import InvalidTicketDataError, InvalidVisualEvidenceError

ALLOWED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg"})
MAX_EVIDENCE_BYTES = 10 * 1024 * 1024  # 10 MB


@dataclass(frozen=True)
class VisualEvidence:
    """Captura de pantalla del error adjunta al ticket (US10). Solo PNG/JPG de hasta 10 MB."""

    file_name: str
    mime_type: str
    content: bytes = field(repr=False)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    uploaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.mime_type not in ALLOWED_IMAGE_TYPES:
            raise InvalidVisualEvidenceError(
                f"Formato de imagen no permitido: {self.mime_type}. Solo se aceptan PNG o JPG."
            )
        if not self.content:
            raise InvalidVisualEvidenceError("La imagen adjunta está vacía.")
        if len(self.content) > MAX_EVIDENCE_BYTES:
            raise InvalidVisualEvidenceError("La imagen supera el tamaño máximo permitido de 10 MB.")
        if not self.file_name or not self.file_name.strip():
            raise InvalidVisualEvidenceError("La imagen debe tener un nombre de archivo.")

    @property
    def size_bytes(self) -> int:
        return len(self.content)


MIN_STARS, MAX_STARS = 1, 5
REOPEN_MAX_STARS = 2  # US18 escenario 2: 1 o 2 estrellas indican que el problema persiste
MAX_RATING_COMMENT_LENGTH = 1000


@dataclass(frozen=True)
class SatisfactionRating:
    """Calificación de 1 a 5 estrellas del colaborador al confirmar la solución (US18)."""

    stars: int
    comment: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.stars, bool) or not isinstance(self.stars, int) or not MIN_STARS <= self.stars <= MAX_STARS:
            raise InvalidTicketDataError(f"La calificación debe ser un número entero de {MIN_STARS} a {MAX_STARS} estrellas.")
        clean = (self.comment or "").strip() or None
        if clean and len(clean) > MAX_RATING_COMMENT_LENGTH:
            raise InvalidTicketDataError(f"El comentario no puede superar los {MAX_RATING_COMMENT_LENGTH} caracteres.")
        object.__setattr__(self, "comment", clean)

    @property
    def problem_persists(self) -> bool:
        return self.stars <= REOPEN_MAX_STARS
