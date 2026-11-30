"""Reglas de negocio configurables por workspace (US08, T66).

Agrupan las políticas que el Líder de TI ajusta en el panel D-04 (Políticas de SLA y Asignación):

- SLA de resolución en horas por prioridad (CRITICAL ≤ HIGH ≤ MEDIUM ≤ LOW). Lo usa la bandeja (orden D07).
- Asignación automática por carga de trabajo activada o no (US16, T72).
- Minutos de inactividad del analista antes de liberar un ticket ASSIGNED_L1 (US16, T73).
- Horas que un ticket RESOLVED espera la confirmación del colaborador antes de cerrarse solo (US18, T88).

IAM no conoce el enum de prioridades de Helpdesk: las prioridades se nombran con su valor de texto.
"""
from dataclasses import asdict, dataclass

from app.iam.domain.exceptions import InvalidWorkspaceSettingsError

MIN_SLA_HOURS, MAX_SLA_HOURS = 1, 720  # hasta 30 días
MIN_INACTIVITY_MINUTES, MAX_INACTIVITY_MINUTES = 5, 1440  # hasta 1 día
MIN_AUTO_CLOSE_HOURS, MAX_AUTO_CLOSE_HOURS = 1, 720
SLA_AT_RISK_RATIO = 0.75  # con el 75 % del plazo consumido el ticket pasa a AT_RISK

SLA_FIELDS = ("sla_critical_hours", "sla_high_hours", "sla_medium_hours", "sla_low_hours")
RULE_FIELDS = (*SLA_FIELDS, "auto_assignment_enabled", "inactivity_release_minutes", "auto_close_resolved_hours")
SLA_FIELD_BY_PRIORITY = {
    "CRITICAL": "sla_critical_hours",
    "HIGH": "sla_high_hours",
    "MEDIUM": "sla_medium_hours",
    "LOW": "sla_low_hours",
}
_RANGES = {
    **{name: (MIN_SLA_HOURS, MAX_SLA_HOURS) for name in SLA_FIELDS},
    "inactivity_release_minutes": (MIN_INACTIVITY_MINUTES, MAX_INACTIVITY_MINUTES),
    "auto_close_resolved_hours": (MIN_AUTO_CLOSE_HOURS, MAX_AUTO_CLOSE_HOURS),
}


def validate_rule_value(name: str, value: object) -> int | bool:
    """Valida un parámetro aislado (tipo y rango). La coherencia entre SLA la valida BusinessRules."""
    if name == "auto_assignment_enabled":
        if not isinstance(value, bool):
            raise InvalidWorkspaceSettingsError("auto_assignment_enabled debe ser verdadero o falso.")
        return value
    low, high = _RANGES[name]
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidWorkspaceSettingsError(f"{name} debe ser un número entero.")
    if not low <= value <= high:
        raise InvalidWorkspaceSettingsError(f"{name} debe estar entre {low} y {high}.")
    return value


@dataclass(frozen=True)
class BusinessRules:
    """Conjunto completo y coherente de reglas de negocio de un workspace."""

    sla_critical_hours: int
    sla_high_hours: int
    sla_medium_hours: int
    sla_low_hours: int
    auto_assignment_enabled: bool = True
    inactivity_release_minutes: int = 30
    auto_close_resolved_hours: int = 72

    def __post_init__(self) -> None:
        for name in RULE_FIELDS:
            validate_rule_value(name, getattr(self, name))
        ordered = [getattr(self, name) for name in SLA_FIELDS]
        if ordered != sorted(ordered):
            raise InvalidWorkspaceSettingsError(
                "Los SLA deben respetar la prioridad: CRITICAL ≤ HIGH ≤ MEDIUM ≤ LOW (en horas)."
            )

    def sla_hours_for(self, priority: str) -> int:
        """Horas de SLA de resolución para una prioridad (CRITICAL, HIGH, MEDIUM o LOW)."""
        return getattr(self, SLA_FIELD_BY_PRIORITY[str(priority)])

    @property
    def sla_hours_by_priority(self) -> dict[str, int]:
        return {priority: getattr(self, field) for priority, field in SLA_FIELD_BY_PRIORITY.items()}

    def as_dict(self) -> dict[str, int | bool]:
        return asdict(self)
