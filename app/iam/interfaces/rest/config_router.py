"""Endpoints de configuración por workspace: parámetros RAG (US07, T63) y reglas de negocio (US08, T66).

Los GET exigen `analytics:read`; los PUT exigen `config:write`.
Siempre operan sobre el `workspace_id` del token autenticado.
"""
from fastapi import APIRouter, Depends

from app.iam.application.workspace_settings_service import (
    UpdateBusinessRulesCommand,
    UpdateRagSettingsCommand,
    WorkspaceSettingsService,
)
from app.iam.domain.business_rules import BusinessRules
from app.iam.domain.permissions import Permission
from app.iam.interfaces.rest.auth_dependencies import CurrentUser, require_permission
from app.iam.interfaces.rest.dependencies import get_workspace_settings_service
from app.iam.interfaces.rest.schemas import (
    BusinessRulesResponse,
    RagSettingsResponse,
    UpdateBusinessRulesRequest,
    UpdateRagSettingsRequest,
)

router = APIRouter(prefix="/config", tags=["Configuración"])

_PROBLEM = "application/problem+json"
_RAG_INSTANCE = "/api/v1/config/rag"


def _problem_example(
    type_slug: str,
    title: str,
    status_code: int,
    detail: str,
    *,
    errors: list[dict[str, str]] | None = None,
) -> dict:
    example: dict = {
        "type": f"urn:tracehelp:problems:{type_slug}",
        "title": title,
        "status": status_code,
        "detail": detail,
        "instance": _RAG_INSTANCE,
    }
    if errors is not None:
        example["errors"] = errors
    return {
        "description": title,
        "content": {_PROBLEM: {"example": example}},
    }


_RAG_RESPONSE_EXAMPLE = {
    "similarity_threshold": 0.72,
    "self_service_threshold": 0.85,
    "retrieval_top_k": 5,
    "strict_grounding": True,
    "is_default": False,
    "updated_at": "2026-11-20T15:15:03Z",
    "updated_by": "1a2b3c4d-0000-4000-8000-000000000004",
    "updated_by_name": "Roberto Pérez",
    "defaults": {
        "similarity_threshold": 0.68,
        "self_service_threshold": 0.80,
        "retrieval_top_k": 5,
        "strict_grounding": True,
    },
    "limits": {
        "similarity_threshold": {"min": 0.50, "max": 0.95, "step": 0.01, "warning_below": 0.65},
        "self_service_threshold": {"min": "similarity_threshold", "max": 0.99, "step": 0.01},
        "retrieval_top_k": {"min": 1, "max": 10},
    },
}

_UNAUTHORIZED = _problem_example("unauthorized", "No autenticado", 401, "Se requiere un token de acceso.")
_FORBIDDEN_READ = _problem_example(
    "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: analytics:read."
)
_FORBIDDEN_WRITE = _problem_example(
    "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: config:write."
)
_VALIDATION_ERROR = _problem_example(
    "validation-error",
    "Datos de entrada no válidos",
    422,
    "Hay datos no válidos en la solicitud. similarity_threshold: debe ser mayor o igual que 0.50.",
    errors=[
        {
            "field": "similarity_threshold",
            "message": "debe ser mayor o igual que 0.50",
            "type": "greater_than_equal",
        }
    ],
)


@router.get(
    "/rag",
    response_model=RagSettingsResponse,
    summary="Consultar parámetros RAG",
    description=(
        "Devuelve la configuración vigente del motor RAG para el workspace del usuario autenticado: "
        "umbral de fundamentación (`similarity_threshold`), umbral de autoservicio (`self_service_threshold`), "
        "cantidad máxima de fragmentos recuperados (`retrieval_top_k`) y modo de citas obligatorias (`strict_grounding`). "
        "Incluye `is_default`, metadatos de la última modificación, valores por defecto (`defaults`) y rangos "
        "permitidos (`limits`) para calibrar los controles del panel D-04. Requiere el permiso `analytics:read`."
    ),
    responses={
        200: {"content": {"application/json": {"example": _RAG_RESPONSE_EXAMPLE}}},
        401: _UNAUTHORIZED,
        403: _FORBIDDEN_READ,
    },
)
def get_rag_settings(
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: WorkspaceSettingsService = Depends(get_workspace_settings_service),
) -> RagSettingsResponse:
    return RagSettingsResponse.from_view(service.get_rag(current_user.workspace_id))


@router.put(
    "/rag",
    response_model=RagSettingsResponse,
    summary="Actualizar parámetros RAG",
    description=(
        "Reemplaza la configuración completa del motor RAG del workspace del líder de TI. Los 4 parámetros son "
        "obligatorios: `similarity_threshold` (0.50–0.95, máximo 2 decimales), `self_service_threshold` "
        "(mayor o igual que `similarity_threshold` y hasta 0.99, máximo 2 decimales), `retrieval_top_k` (1–10) "
        "y `strict_grounding` (booleano). Los cambios se aplican de inmediato a las siguientes inferencias de "
        "Smart Triage sin reiniciar el servidor y registran el evento `ConfigurationChanged` en la bitácora de "
        "auditoría con los valores anteriores y nuevos. Si no hay cambios efectivos, responde 200 sin modificar "
        "`updated_at` ni generar entrada de auditoría. Requiere el permiso `config:write`."
    ),
    responses={
        200: {"content": {"application/json": {"example": _RAG_RESPONSE_EXAMPLE}}},
        401: _UNAUTHORIZED,
        403: _FORBIDDEN_WRITE,
        422: _VALIDATION_ERROR,
    },
)
def update_rag_settings(
    body: UpdateRagSettingsRequest,
    current_user: CurrentUser = Depends(require_permission(Permission.CONFIG_WRITE)),
    service: WorkspaceSettingsService = Depends(get_workspace_settings_service),
) -> RagSettingsResponse:
    view = service.update_rag(
        UpdateRagSettingsCommand(
            workspace_id=current_user.workspace_id,
            changed_by=current_user.id,
            similarity_threshold=body.similarity_threshold,
            self_service_threshold=body.self_service_threshold,
            retrieval_top_k=body.retrieval_top_k,
            strict_grounding=body.strict_grounding,
        )
    )
    return RagSettingsResponse.from_view(view)


# ----------------------------------------------------------------------------- reglas de negocio (US08, T66)
_RULES_INSTANCE = "/api/v1/config/business-rules"
_RULES_EXAMPLE = {
    "sla_hours": {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72},
    "auto_assignment_enabled": True,
    "inactivity_release_minutes": 30,
    "auto_close_resolved_hours": 72,
    "is_default": False,
    "updated_at": "2026-11-27T15:15:03Z",
    "updated_by": "1a2b3c4d-0000-4000-8000-000000000004",
    "updated_by_name": "Roberto Pérez",
    "defaults": {
        "sla_hours": {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72},
        "auto_assignment_enabled": True,
        "inactivity_release_minutes": 30,
        "auto_close_resolved_hours": 72,
    },
    "limits": {
        "sla_hours": {"min": 1, "max": 720},
        "sla_order": "CRITICAL <= HIGH <= MEDIUM <= LOW",
        "sla_at_risk_ratio": 0.75,
        "inactivity_release_minutes": {"min": 5, "max": 1440},
        "auto_close_resolved_hours": {"min": 1, "max": 720},
    },
}


def _rules_problem(type_slug: str, title: str, status_code: int, detail: str, errors=None) -> dict:
    example = _problem_example(type_slug, title, status_code, detail, errors=errors)
    example["content"][_PROBLEM]["example"]["instance"] = _RULES_INSTANCE
    return example


@router.get(
    "/business-rules",
    response_model=BusinessRulesResponse,
    summary="Consultar reglas de negocio",
    description=(
        "Devuelve las reglas de negocio vigentes del workspace: SLA de resolución en horas por prioridad, "
        "asignación automática por carga (US16), minutos de inactividad antes de liberar un ticket (US16) y horas "
        "para el cierre automático de tickets resueltos sin confirmar (US18). Incluye `is_default`, metadatos de la "
        "última modificación, `defaults` y `limits` para el panel D-04. Requiere `analytics:read`."
    ),
    responses={
        200: {"content": {"application/json": {"example": _RULES_EXAMPLE}}},
        401: _rules_problem("unauthorized", "No autenticado", 401, "Se requiere un token de acceso."),
        403: _rules_problem("forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: analytics:read."),
    },
)
def get_business_rules(
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: WorkspaceSettingsService = Depends(get_workspace_settings_service),
) -> BusinessRulesResponse:
    return BusinessRulesResponse.from_view(service.get_rules(current_user.workspace_id))


@router.put(
    "/business-rules",
    response_model=BusinessRulesResponse,
    summary="Actualizar reglas de negocio",
    description=(
        "Reemplaza todas las reglas de negocio del workspace (todos los campos son obligatorios). SLA en horas "
        "enteras de 1 a 720 y ordenados `CRITICAL <= HIGH <= MEDIUM <= LOW`; `inactivity_release_minutes` de 5 a "
        "1440; `auto_close_resolved_hours` de 1 a 720. Se aplican de inmediato a la bandeja (orden por vencimiento "
        "SLA), a la asignación automática y a los jobs periódicos, y registran `ConfigurationChanged` "
        "(`section=business_rules`) con valores anteriores y nuevos. Sin cambios efectivos responde 200 sin "
        "auditar. Requiere `config:write`."
    ),
    responses={
        200: {"content": {"application/json": {"example": _RULES_EXAMPLE}}},
        401: _rules_problem("unauthorized", "No autenticado", 401, "Se requiere un token de acceso."),
        403: _rules_problem("forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: config:write."),
        422: _rules_problem(
            "validation-error",
            "Datos de entrada no válidos",
            422,
            "Hay datos no válidos en la solicitud. sla_hours: los SLA deben cumplir CRITICAL <= HIGH <= MEDIUM <= LOW (en horas).",
            errors=[{"field": "sla_hours", "message": "los SLA deben cumplir CRITICAL <= HIGH <= MEDIUM <= LOW (en horas)", "type": "sla_order"}],
        ),
    },
)
def update_business_rules(
    body: UpdateBusinessRulesRequest,
    current_user: CurrentUser = Depends(require_permission(Permission.CONFIG_WRITE)),
    service: WorkspaceSettingsService = Depends(get_workspace_settings_service),
) -> BusinessRulesResponse:
    rules = BusinessRules(
        sla_critical_hours=body.sla_hours.CRITICAL,
        sla_high_hours=body.sla_hours.HIGH,
        sla_medium_hours=body.sla_hours.MEDIUM,
        sla_low_hours=body.sla_hours.LOW,
        auto_assignment_enabled=body.auto_assignment_enabled,
        inactivity_release_minutes=body.inactivity_release_minutes,
        auto_close_resolved_hours=body.auto_close_resolved_hours,
    )
    view = service.update_rules(
        UpdateBusinessRulesCommand(workspace_id=current_user.workspace_id, changed_by=current_user.id, rules=rules)
    )
    return BusinessRulesResponse.from_view(view)
