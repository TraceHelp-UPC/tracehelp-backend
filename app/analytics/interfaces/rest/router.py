"""Endpoints REST del Bounded Context Analytics.

Métricas, auditoría, trazabilidad, verificación de integridad, ROI y reportes.
Las rutas se montan bajo /api/v1 en app/main.py.
"""
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Response
from fastapi.responses import JSONResponse

from app.analytics.application.audit_log_service import MAX_AUDIT_EXPORT_ROWS, AuditLogService
from app.analytics.application.knowledge_gap_service import KnowledgeGapService
from app.analytics.application.metrics_service import MetricsService
from app.analytics.application.report_export_service import ReportExportService
from app.analytics.application.reporting import ExportedFile
from app.analytics.domain.export_format import ExportFormat
from app.analytics.domain.knowledge_gap import KnowledgeGapStatus
from app.analytics.domain.repositories import AuditLogFilter
from app.analytics.interfaces.rest.dependencies import (
    audit_log_filter,
    get_audit_log_service,
    get_knowledge_gap_service,
    get_metrics_service,
    get_report_export_service,
)
from app.analytics.interfaces.rest.schemas import (
    AuditIntegrityVerificationResponse,
    AuditLogPageResponse,
    ExportedFileResponse,
    KnowledgeGapAnalysisResponse,
    KnowledgeGapPageResponse,
    KnowledgeGapResponse,
    MetricsResponse,
    TicketAuditTraceResponse,
    UpdateKnowledgeGapRequest,
)
from app.iam.domain.permissions import Permission
from app.iam.interfaces.rest.auth_dependencies import CurrentUser, require_permission
from app.shared.domain.pagination import MAX_PAGE_SIZE, PageRequest

router = APIRouter(tags=["Analytics"])

CANONICAL_PATH = "/api/v1/audit/logs"

_EXAMPLE_ENTRY = {
    "id": "9e8d7c6b-5a49-4382-9170-6f5e4d3c2b1a",
    "seq": 104,
    "workspace_id": "0f0e0d0c-0000-4000-8000-00000000000a",
    "event_type": "AiResolutionReviewed",
    "actor_id": "1a2b3c4d-0000-4000-8000-000000000002",
    "actor_name": "Karim Ramírez",
    "entity_type": "triage_diagnosis",
    "entity_id": "2c3d4e5f-6a7b-4c8d-9e0f-1a2b3c4d5e6f",
    "ticket_id": "6f1c2a3b-8d4e-4f10-9a7b-2c3d4e5f6a7b",
    "detail": {
        "decision": "APPROVE",
        "previous_status": "PENDING_REVIEW",
        "ai_outcome": "GROUNDED",
        "resolves_ticket": True,
        "note": None,
    },
    "integrity_hash": "3f6a0c5e91b2d4f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5ce91b",
    "previous_hash": "8a4f12c90b7e99a0123456789abcdef0123456789abcdef0123456789abcdef0",
    "occurred_at": "2026-11-20T13:25:07.412Z",
}

_EXAMPLE_VERIFY = {
    "entry_id": "9e8d7c6b-5a49-4382-9170-6f5e4d3c2b1a",
    "seq": 104,
    "valid": True,
    "status": "VALID",
    "hash_valid": True,
    "chain_valid": True,
    "stored_hash": "3f6a0c5e91b2d4f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5ce91b",
    "computed_hash": "3f6a0c5e91b2d4f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5ce91b",
    "previous_entry_id": "7d6c5b4a-3210-4987-8654-3210fedcba98",
    "stored_previous_hash": "8a4f12c90b7e99a0123456789abcdef0123456789abcdef0123456789abcdef0",
    "expected_previous_hash": "8a4f12c90b7e99a0123456789abcdef0123456789abcdef0123456789abcdef0",
    "verified_at": "2026-11-20T15:40:00Z",
    "message": "Registro íntegro: el hash SHA-256 y el encadenamiento con el registro anterior coinciden.",
}

_EXAMPLE_TRACE = {
    "ticket": {
        "id": "6f1c2a3b-8d4e-4f10-9a7b-2c3d4e5f6a7b",
        "code": "TK-0042",
        "title": "VPN corporativa devuelve error 809",
        "status": "RESOLVED",
        "priority": "HIGH",
        "category": "Red/VPN",
        "reporter_id": "1a2b3c4d-0000-4000-8000-000000000001",
        "reporter_name": "Carlos Mendoza",
        "assigned_analyst_id": "1a2b3c4d-0000-4000-8000-000000000002",
        "assigned_analyst_name": "Karim Ramírez",
        "created_at": "2026-11-20T13:10:00Z",
        "resolved_at": "2026-11-20T13:25:07Z",
    },
    "diagnosis": {
        "id": "2c3d4e5f-6a7b-4c8d-9e0f-1a2b3c4d5e6f",
        "outcome": "ANSWERED",
        "confidence_level": "GROUNDED",
        "best_score": 0.7842,
        "similarity_threshold": 0.68,
        "self_service_threshold": 0.80,
        "model": "gemini-2.5-flash-lite",
        "review_status": "APPROVED",
    },
    "sources": [
        {
            "reference": "F1",
            "chunk_id": "a1b2c3d4-0000-4000-8000-000000000011",
            "document_id": "d1e2f3a4-0000-4000-8000-000000000099",
            "document_title": "Manual VPN Corporativa v2",
            "citation": "manual-vpn.pdf, pág. 4, párr. 2",
            "similarity": 0.7842,
        }
    ],
    "authorizing_analyst": {
        "id": "1a2b3c4d-0000-4000-8000-000000000002",
        "name": "Karim Ramírez",
        "role": "ANALYST_L1",
        "decision": "APPROVE",
        "reviewed_at": "2026-11-20T13:25:07.412Z",
    },
    "events": [_EXAMPLE_ENTRY],
    "total_events": 1,
    "all_hashes_valid": True,
}


def _problem_example(
    type_slug: str, title: str, status: int, detail: str, *, instance: str = CANONICAL_PATH
) -> dict[str, Any]:
    return {
        "application/problem+json": {
            "example": {
                "type": f"urn:tracehelp:problems:{type_slug}",
                "title": title,
                "status": status,
                "detail": detail,
                "instance": instance,
            }
        }
    }


_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Página de entradas de la bitácora, las más recientes primero.",
        "content": {
            "application/json": {
                "example": {"items": [_EXAMPLE_ENTRY], "page": 1, "size": 20, "total": 1, "total_pages": 1}
            }
        },
    },
    400: {
        "description": "Paginación fuera de rango (invalid-page-request) o rango de fechas invertido (invalid-date-range).",
        "content": _problem_example(
            "invalid-page-request", "Solicitud no válida", 400, "El tamaño de página debe estar entre 1 y 100."
        ),
    },
    401: {
        "description": "Sin token o token inválido o vencido.",
        "content": _problem_example("unauthorized", "No autenticado", 401, "Token no válido o vencido."),
    },
    403: {
        "description": "El rol no tiene el permiso audit:read (solo Líder de TI).",
        "content": _problem_example(
            "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: audit:read."
        ),
    },
    422: {
        "description": "Parámetro con tipo inválido (UUID, fecha, page o size no numéricos).",
        "content": _problem_example(
            "validation-error", "Datos de entrada no válidos", 422, "Uno o más parámetros no son válidos."
        ),
    },
}

_VERIFY_INSTANCE = "/api/v1/audit/logs/9e8d7c6b-5a49-4382-9170-6f5e4d3c2b1a/verify"
_VERIFY_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Resultado de la verificación de integridad (`VALID`, `TAMPERED` o `CHAIN_BROKEN`).",
        "content": {"application/json": {"example": _EXAMPLE_VERIFY}},
    },
    401: {
        "description": "Sin token o token inválido o vencido.",
        "content": _problem_example(
            "unauthorized", "No autenticado", 401, "Token no válido o vencido.", instance=_VERIFY_INSTANCE
        ),
    },
    403: {
        "description": "El rol no tiene el permiso audit:read (solo Líder de TI).",
        "content": _problem_example(
            "forbidden",
            "Acceso denegado",
            403,
            "Tu rol no tiene el permiso requerido: audit:read.",
            instance=_VERIFY_INSTANCE,
        ),
    },
    404: {
        "description": "La entrada de auditoría no existe o pertenece a otro workspace.",
        "content": _problem_example(
            "audit-entry-not-found",
            "Recurso no encontrado",
            404,
            "La entrada de auditoría solicitada no existe.",
            instance=_VERIFY_INSTANCE,
        ),
    },
    422: {
        "description": "Identificador `entry_id` con formato UUID inválido.",
        "content": _problem_example(
            "validation-error",
            "Datos de entrada no válidos",
            422,
            "Hay datos no válidos en la solicitud. entry_id: no es un identificador válido.",
            instance="/api/v1/audit/logs/no-uuid/verify",
        ),
    },
}

_TRACE_INSTANCE = "/api/v1/audit/tickets/6f1c2a3b-8d4e-4f10-9a7b-2c3d4e5f6a7b/trace"
_TRACE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Trazabilidad completa del ticket: resumen, diagnóstico, fuentes consultadas, analista autorizador y eventos cronológicos.",
        "content": {"application/json": {"example": _EXAMPLE_TRACE}},
    },
    401: {
        "description": "Sin token o token inválido o vencido.",
        "content": _problem_example(
            "unauthorized", "No autenticado", 401, "Token no válido o vencido.", instance=_TRACE_INSTANCE
        ),
    },
    403: {
        "description": "El rol no tiene el permiso audit:read (solo Líder de TI).",
        "content": _problem_example(
            "forbidden",
            "Acceso denegado",
            403,
            "Tu rol no tiene el permiso requerido: audit:read.",
            instance=_TRACE_INSTANCE,
        ),
    },
    404: {
        "description": "El ticket no existe o pertenece a otro workspace.",
        "content": _problem_example(
            "ticket-not-found",
            "Recurso no encontrado",
            404,
            "El ticket solicitado no existe.",
            instance=_TRACE_INSTANCE,
        ),
    },
    422: {
        "description": "Identificador `ticket_id` con formato UUID inválido.",
        "content": _problem_example(
            "validation-error",
            "Datos de entrada no válidos",
            422,
            "Hay datos no válidos en la solicitud. ticket_id: no es un identificador válido.",
            instance="/api/v1/audit/tickets/no-uuid/trace",
        ),
    },
}

_DESCRIPTION = (
    "Lista las entradas de la bitácora de auditoría del workspace del token, de la más reciente a la más antigua. "
    "Filtros combinables: fechas (`from_date`/`to_date`, inclusivas; sin zona horaria se toman como UTC), `ticket_id`, "
    "`event_type` (coincidencia exacta) y `actor_id` (validador u otro actor). "
    f"`page` empieza en 1 y `size` va de 1 a {MAX_PAGE_SIZE}; fuera de rango responde 400. Requiere `audit:read`."
)


def _query(criteria: AuditLogFilter, page: int, size: int, service: AuditLogService) -> AuditLogPageResponse:
    # InvalidPageRequestError llega al manejador global (type invalid-page-request)
    return AuditLogPageResponse.from_page(service.query(criteria, PageRequest(page=page, size=size)))


@router.get(
    "/audit/logs",
    response_model=AuditLogPageResponse,
    summary="Consultar la bitácora de auditoría",
    description=_DESCRIPTION,
    responses=_RESPONSES,
)
def get_audit_logs(
    page: int = Query(1, description="Número de página (empieza en 1)."),
    size: int = Query(20, description=f"Entradas por página (1 a {MAX_PAGE_SIZE})."),
    criteria: AuditLogFilter = Depends(audit_log_filter),
    service: AuditLogService = Depends(get_audit_log_service),
) -> AuditLogPageResponse:
    return _query(criteria, page, size, service)


@router.get(
    "/audit-log",
    response_model=AuditLogPageResponse,
    deprecated=True,
    summary="(Obsoleto) Usa GET /api/v1/audit/logs",
    description="Alias obsoleto de `GET /api/v1/audit/logs`: responde lo mismo y agrega los encabezados "
    "`Deprecation` y `Link` (`successor-version`).\n\n" + _DESCRIPTION,
    responses=_RESPONSES,
)
def get_audit_log_deprecated(
    response: Response,
    page: int = Query(1, description="Número de página (empieza en 1)."),
    size: int = Query(20, description=f"Entradas por página (1 a {MAX_PAGE_SIZE})."),
    criteria: AuditLogFilter = Depends(audit_log_filter),
    service: AuditLogService = Depends(get_audit_log_service),
) -> AuditLogPageResponse:
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = f'<{CANONICAL_PATH}>; rel="successor-version"'
    return _query(criteria, page, size, service)


_EXPORT_INSTANCE = "/api/v1/audit/logs/export"
_EXPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "Archivo CSV o PDF (attachment). Con `as_base64=true` devuelve JSON con el archivo en Base64.",
        "content": {
            "text/csv": {"schema": {"type": "string", "format": "binary"}},
            "application/pdf": {"schema": {"type": "string", "format": "binary"}},
            "application/json": {
                "example": {
                    "file_name": "bitacora-auditoria-20261127-153000.csv",
                    "media_type": "text/csv; charset=utf-8",
                    "size_bytes": 18342,
                    "content_base64": "77u/c2VxLG9jY3VycmVkX2F0LC4uLg==",
                    "data_url": "data:text/csv;base64,77u/c2VxLG9jY3VycmVkX2F0LC4uLg==",
                }
            },
        },
    },
    400: {
        "description": "Rango de fechas invertido (invalid-date-range) o demasiados registros (export-too-large).",
        "content": _problem_example(
            "export-too-large",
            "Solicitud no válida",
            400,
            "La exportación PDF admite hasta 2000 registros y la consulta tiene 3120. Acota el rango de fechas o agrega filtros.",
            instance=_EXPORT_INSTANCE,
        ),
    },
    401: {
        "description": "Sin token o token inválido o vencido.",
        "content": _problem_example("unauthorized", "No autenticado", 401, "Token no válido o vencido.", instance=_EXPORT_INSTANCE),
    },
    403: {
        "description": "El rol no tiene el permiso audit:read (solo Líder de TI).",
        "content": _problem_example(
            "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: audit:read.", instance=_EXPORT_INSTANCE
        ),
    },
    404: {
        "description": "Los filtros no devuelven registros: no se genera un archivo vacío (no-data).",
        "content": _problem_example(
            "no-data",
            "Recurso no encontrado",
            404,
            "No hay registros de auditoría para los filtros seleccionados; no se generó el archivo.",
            instance=_EXPORT_INSTANCE,
        ),
    },
    422: {
        "description": "Formato no soportado o parámetro con tipo inválido.",
        "content": _problem_example(
            "validation-error",
            "Datos de entrada no válidos",
            422,
            "Hay datos no válidos en la solicitud. format: valor no permitido; usa 'csv' o 'pdf'.",
            instance=_EXPORT_INSTANCE,
        ),
    },
}


def file_response(exported: ExportedFile, as_base64: bool) -> Response:
    """Devuelve el archivo como descarga binaria o, para Appsmith, como JSON con Base64 (US21, US23)."""
    if as_base64:
        return JSONResponse(content=ExportedFileResponse.from_file(exported).model_dump())
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.file_name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/audit/logs/export",
    summary="Exportar la bitácora de auditoría (CSV o PDF)",
    description=(
        "Descarga las entradas de la bitácora del workspace con los mismos filtros que `GET /api/v1/audit/logs` "
        "(`from_date`, `to_date`, `ticket_id`, `event_type`, `actor_id`), en orden cronológico ascendente. "
        "El CSV (UTF-8 con BOM, protegido contra inyección de fórmulas) trae todas las columnas, incluido "
        "`detail` en JSON y `hash_valid`; el PDF trae un resumen legible por fila. Límite: "
        f"{MAX_AUDIT_EXPORT_ROWS[ExportFormat.CSV]} filas en CSV y {MAX_AUDIT_EXPORT_ROWS[ExportFormat.PDF]} en PDF. "
        "Sin resultados responde 404 `no-data`. Cada descarga queda registrada como `ReportExported`. "
        "Requiere `audit:read`."
    ),
    response_class=Response,
    responses=_EXPORT_RESPONSES,
)
def export_audit_logs(
    fmt: ExportFormat = Query(ExportFormat.CSV, alias="format", description="Formato del archivo: csv o pdf."),
    as_base64: bool = Query(False, description="true devuelve JSON con el archivo en Base64 (para Appsmith)."),
    criteria: AuditLogFilter = Depends(audit_log_filter),
    current_user: CurrentUser = Depends(require_permission(Permission.AUDIT_READ)),
    service: AuditLogService = Depends(get_audit_log_service),
) -> Response:
    exported = service.export(criteria, fmt, exported_by=current_user.id)
    return file_response(exported, as_base64)


@router.get(
    "/audit/logs/{entry_id}/verify",
    response_model=AuditIntegrityVerificationResponse,
    summary="Verificar integridad criptográfica de una entrada de auditoría",
    description=(
        "Recalcula el sello SHA-256 de la entrada de bitácora y comprueba su encadenamiento (`previous_hash`) "
        "con el registro predecesor del mismo workspace. Siempre devuelve 200 OK cuando la entrada existe, "
        "reportando `status` (`VALID`, `TAMPERED` o `CHAIN_BROKEN`). Requiere `audit:read`."
    ),
    responses=_VERIFY_RESPONSES,
)
def verify_audit_entry(
    entry_id: uuid.UUID = Path(..., description="Identificador UUID de la entrada de auditoría."),
    current_user: CurrentUser = Depends(require_permission(Permission.AUDIT_READ)),
    service: AuditLogService = Depends(get_audit_log_service),
) -> AuditIntegrityVerificationResponse:
    report = service.verify_entry(current_user.workspace_id, entry_id)
    return AuditIntegrityVerificationResponse.from_report(report)


@router.get(
    "/audit/tickets/{ticket_id}/trace",
    response_model=TicketAuditTraceResponse,
    summary="Consultar trazabilidad completa de un ticket",
    description=(
        "Devuelve el expediente de auditoría completo de un ticket del workspace: metadatos del ticket, "
        "diagnóstico RAG, fuentes técnicas consultadas, analista autorizador de la revisión HITL y la "
        "línea de tiempo cronológica ascendente de eventos de auditoría (`occurred_at ASC, seq ASC`) "
        "junto con la validación de hashes `all_hashes_valid`. Requiere `audit:read`."
    ),
    responses=_TRACE_RESPONSES,
)
def get_ticket_audit_trace(
    ticket_id: uuid.UUID = Path(..., description="Identificador UUID del ticket a auditar."),
    current_user: CurrentUser = Depends(require_permission(Permission.AUDIT_READ)),
    service: AuditLogService = Depends(get_audit_log_service),
) -> TicketAuditTraceResponse:
    view = service.ticket_trace(current_user.workspace_id, ticket_id)
    return TicketAuditTraceResponse.from_view(view)


# --- Brechas de conocimiento (US22, T100) ---------------------------------------------------------------------
_GAPS_INSTANCE = "/api/v1/analytics/knowledge-gaps"
_GAP_EXAMPLE = {
    "id": "5b8c1f0e-1234-4abc-9def-0123456789ab",
    "topic_key": "red/vpn|vpn corporativa",
    "label": "Red/VPN · VPN corporativa",
    "category": "Red/VPN",
    "keyword": "vpn corporativa",
    "occurrences": 4,
    "avg_best_score": 0.4213,
    "min_best_score": 0.3512,
    "is_candidate": True,
    "status": "OPEN",
    "status_note": None,
    "status_changed_at": None,
    "status_changed_by_name": None,
    "first_seen_at": "2026-11-03T14:10:00Z",
    "last_seen_at": "2026-11-26T09:42:00Z",
    "analyzed_at": "2026-11-27T03:00:00Z",
    "sample_tickets": [
        {
            "ticket_id": "6f1c2a3b-8d4e-4f10-9a7b-2c3d4e5f6a7b",
            "code": "TK-0042",
            "title": "VPN corporativa devuelve error 812",
            "best_score": 0.3512,
            "occurred_at": "2026-11-26T09:42:00Z",
        }
    ],
}
_GAPS_COMMON = {
    401: {"description": "Sin token o token inválido.", "content": _problem_example("unauthorized", "No autenticado", 401, "Token no válido o vencido.", instance=_GAPS_INSTANCE)},
}


@router.get(
    "/analytics/knowledge-gaps",
    response_model=KnowledgeGapPageResponse,
    summary="Brechas de conocimiento detectadas",
    description=(
        "Temas con consultas que el motor RAG no pudo fundamentar con los manuales (alertas de baja confianza), "
        "agrupados por categoría y módulo/palabra clave. Un tema es **candidato a nueva documentación** cuando se "
        "repite al menos `min_occurrences` veces en los últimos `window_days` días. Orden: candidatos primero, más "
        "ocurrencias y peor puntaje promedio. El análisis corre a diario (job `knowledge_gap_analysis`) o a demanda "
        "con `POST /analytics/knowledge-gaps/analyze`. Requiere `analytics:read`."
    ),
    responses={
        200: {"content": {"application/json": {"example": {"items": [_GAP_EXAMPLE], "page": 1, "size": 20, "total": 1, "total_pages": 1, "analyzed_at": "2026-11-27T03:00:00Z", "window_days": 30, "min_occurrences": 3, "similarity_threshold": 0.68}}}},
        **_GAPS_COMMON,
        403: {"description": "Requiere analytics:read.", "content": _problem_example("forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: analytics:read.", instance=_GAPS_INSTANCE)},
    },
)
def list_knowledge_gaps(
    status: KnowledgeGapStatus | None = Query(None, description="Filtra por estado: OPEN, DOCUMENTED o DISMISSED."),
    only_candidates: bool = Query(False, description="true: solo candidatos a nueva documentación."),
    include_inactive: bool = Query(False, description="true: incluye temas sin alertas en la ventana actual."),
    page: int = Query(1, description="Número de página (empieza en 1)."),
    size: int = Query(20, description=f"Temas por página (1 a {MAX_PAGE_SIZE})."),
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: KnowledgeGapService = Depends(get_knowledge_gap_service),
) -> KnowledgeGapPageResponse:
    listing = service.search(
        current_user.workspace_id,
        status=status,
        only_candidates=only_candidates,
        include_inactive=include_inactive,
        page=PageRequest(page=page, size=size),
    )
    return KnowledgeGapPageResponse.from_listing(listing)


@router.post(
    "/analytics/knowledge-gaps/analyze",
    response_model=KnowledgeGapAnalysisResponse,
    summary="Ejecutar ahora el análisis de brechas",
    description=(
        "Recalcula las brechas del workspace con las alertas de los últimos `window_days` días (mismo proceso que el "
        "job diario) y registra `KnowledgeGapDetected` por cada tema que pasa a ser candidato. Requiere `analytics:read`."
    ),
    responses={**_GAPS_COMMON, 403: {"description": "Requiere analytics:read."}},
)
def analyze_knowledge_gaps(
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: KnowledgeGapService = Depends(get_knowledge_gap_service),
) -> KnowledgeGapAnalysisResponse:
    return KnowledgeGapAnalysisResponse.from_analysis(service.analyze(current_user.workspace_id))


@router.patch(
    "/analytics/knowledge-gaps/{gap_id}",
    response_model=KnowledgeGapResponse,
    summary="Marcar una brecha como documentada, descartada o abierta",
    description=(
        "El líder indica que ya cargó o actualizó el manual (`DOCUMENTED`), que el tema no requiere manual "
        "(`DISMISSED`) o lo reabre (`OPEN`). Si después aparecen nuevas consultas sin evidencia del mismo tema, el "
        "siguiente análisis lo reabre automáticamente. Requiere `kb:write`."
    ),
    responses={
        **_GAPS_COMMON,
        403: {"description": "Requiere kb:write."},
        404: {"description": "La brecha no existe en el workspace.", "content": _problem_example("knowledge-gap-not-found", "Recurso no encontrado", 404, "La brecha de conocimiento no existe.", instance=_GAPS_INSTANCE + "/5b8c1f0e-1234-4abc-9def-0123456789ab")},
        422: {"description": "Estado no permitido o nota de más de 500 caracteres."},
    },
)
def update_knowledge_gap(
    body: UpdateKnowledgeGapRequest,
    gap_id: uuid.UUID = Path(..., description="Identificador de la brecha."),
    current_user: CurrentUser = Depends(require_permission(Permission.KB_WRITE)),
    service: KnowledgeGapService = Depends(get_knowledge_gap_service),
) -> KnowledgeGapResponse:
    gap = service.change_status(
        current_user.workspace_id, gap_id, body.status, changed_by=current_user.id, note=body.note
    )
    return KnowledgeGapResponse.from_domain(gap, service.display_names({current_user.id}))


# --- Métricas consolidadas (TS05, US20, T103) -----------------------------------------------------------------
_METRICS_INSTANCE = "/api/v1/analytics/metrics"
_METRICS_EXAMPLE = {
    "period": {"start_date": "2026-10-29", "end_date": "2026-11-27", "days": 30},
    "department": None,
    "has_data": True,
    "message": None,
    "kpis": {
        "total_tickets": 72, "resolved_tickets": 60, "open_tickets": 9, "mttr_hours": 6.4, "fcr_rate": 78.6,
        "deflection_rate": 30.0, "escalation_rate": 12.5, "reopen_rate": 4.2, "sla_compliance_rate": 88.3,
        "csat_average": 4.3, "csat_responses": 41, "satisfaction_rate": 82.9,
    },
    "roi": {
        "deflected_tickets": 18, "hours_saved": 6.0, "estimated_savings": 360.0, "currency": "USD",
        "assumptions": {"cost_per_l1_ticket": 22.0, "cost_per_self_service_ticket": 2.0, "minutes_per_ticket": 20},
    },
    "breakdown": {
        "by_status": [{"key": "CLOSED", "count": 50}],
        "by_priority": [{"key": "MEDIUM", "count": 30}],
        "by_category": [{"key": "Red/VPN", "count": 20}],
        "by_department": [{"key": "Finanzas", "count": 25}],
    },
    "trend": [{"date": "2026-11-27", "created": 3, "resolved": 2}],
    "available_departments": ["Finanzas", "Operaciones", "Ventas"],
    "generated_at": "2026-11-27T15:00:00Z",
}


@router.get(
    "/analytics/metrics",
    response_model=MetricsResponse,
    summary="Métricas consolidadas del dashboard ejecutivo",
    description=(
        "Calcula para el periodo (`start_date`..`end_date`, inclusivo, por defecto los últimos 30 días; máximo 366 "
        "días) el volumen, MTTR, FCR, tasa de deflexión, escalamiento, reapertura, cumplimiento de SLA (US08), CSAT "
        "(US18) y el ahorro estimado (ROI), más desgloses y la serie diaria. `department` filtra por el departamento "
        "del colaborador que reportó. Sin tickets en el periodo responde 200 con `has_data=false` y `message` "
        "(US20 escenario 3). Requiere `analytics:read` (TS05 escenario 3: 403)."
    ),
    responses={
        200: {"content": {"application/json": {"example": _METRICS_EXAMPLE}}},
        400: {
            "description": "La fecha inicial es posterior a la final o el periodo supera 366 días (invalid-date-range).",
            "content": _problem_example(
                "invalid-date-range", "Solicitud no válida", 400,
                "La fecha inicial no puede ser posterior a la fecha final.", instance=_METRICS_INSTANCE,
            ),
        },
        401: {"description": "Sin token o token inválido."},
        403: {
            "description": "El rol no tiene permisos ejecutivos (analytics:read).",
            "content": _problem_example(
                "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: analytics:read.",
                instance=_METRICS_INSTANCE,
            ),
        },
        422: {"description": "Fecha con formato inválido (usa AAAA-MM-DD)."},
    },
)
def get_metrics(
    start_date: date | None = Query(None, description="Fecha inicial inclusiva (AAAA-MM-DD, UTC)."),
    end_date: date | None = Query(None, description="Fecha final inclusiva (AAAA-MM-DD, UTC)."),
    department: str | None = Query(None, max_length=100, description="Departamento del colaborador que reportó."),
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: MetricsService = Depends(get_metrics_service),
) -> MetricsResponse:
    view = service.metrics(current_user.workspace_id, start=start_date, end=end_date, department=department)
    return MetricsResponse.from_view(view)


# --- Exportación de reportes personalizados (US23, T108) ------------------------------------------------------
def _export_responses(instance: str, media: str, detail_no_data: str) -> dict[int | str, dict[str, Any]]:
    return {
        200: {
            "description": "Archivo (attachment) o, con `as_base64=true`, JSON con el archivo en Base64.",
            "content": {media: {"schema": {"type": "string", "format": "binary"}}},
        },
        400: {
            "description": "Rango de fechas inválido, filtro fuera del catálogo o demasiadas filas.",
            "content": _problem_example(
                "invalid-date-range", "Solicitud no válida", 400,
                "La fecha inicial no puede ser posterior a la fecha final.", instance=instance,
            ),
        },
        401: {"description": "Sin token o token inválido."},
        403: {
            "description": "Requiere analytics:read (Líder de TI).",
            "content": _problem_example(
                "forbidden", "Acceso denegado", 403, "Tu rol no tiene el permiso requerido: analytics:read.",
                instance=instance,
            ),
        },
        404: {
            "description": "El periodo no tiene registros: no se genera un archivo vacío (US23 escenario 3).",
            "content": _problem_example("no-data", "Recurso no encontrado", 404, detail_no_data, instance=instance),
        },
        422: {"description": "Parámetro con formato inválido (fecha AAAA-MM-DD)."},
    }


@router.get(
    "/analytics/exports/tickets.csv",
    summary="Exportar tickets a CSV",
    description=(
        "Detalle de los tickets **registrados** en el periodo (`start_date`..`end_date`, por defecto últimos 30 días) "
        "con filtros opcionales `department`, `status`, `priority` y `category`, para herramientas de BI (US23 "
        "escenario 1). Columnas: código, asunto, estado, prioridad, categoría, impacto, nivel, departamento, "
        "colaborador, analista, grupo L2, fechas de registro/resolución/cierre, horas de resolución, SLA y si se "
        "cumplió, y estrellas de la última calificación. UTF-8 con BOM y protegido contra inyección de fórmulas. "
        "Máximo 20 000 filas. Sin tickets responde 404 `no-data`. Registra `ReportExported`. Requiere `analytics:read`."
    ),
    response_class=Response,
    responses=_export_responses(
        "/api/v1/analytics/exports/tickets.csv", "text/csv",
        "No existen tickets para el periodo y filtros seleccionados; no se generó el archivo.",
    ),
)
def export_tickets_csv(
    start_date: date | None = Query(None, description="Fecha inicial inclusiva (AAAA-MM-DD)."),
    end_date: date | None = Query(None, description="Fecha final inclusiva (AAAA-MM-DD)."),
    department: str | None = Query(None, max_length=100, description="Departamento del colaborador."),
    status: str | None = Query(None, max_length=30, description="Estado del ticket (p. ej. CLOSED)."),
    priority: str | None = Query(None, max_length=10, description="LOW, MEDIUM, HIGH o CRITICAL."),
    category: str | None = Query(None, max_length=30, description="Red/VPN, Correo, Accesos, Hardware, Software u Otro."),
    as_base64: bool = Query(False, description="true devuelve JSON con el archivo en Base64 (para Appsmith)."),
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: ReportExportService = Depends(get_report_export_service),
) -> Response:
    exported = service.export_tickets_csv(
        current_user.workspace_id,
        exported_by=current_user.id,
        start=start_date,
        end=end_date,
        department=department,
        status=status,
        priority=priority,
        category=category,
    )
    return file_response(exported, as_base64)


@router.get(
    "/analytics/exports/metrics.pdf",
    summary="Exportar el informe de indicadores a PDF",
    description=(
        "Informe ejecutivo con los mismos indicadores de `GET /analytics/metrics` para el periodo y departamento: "
        "resumen de KPIs (MTTR, FCR, deflexión, SLA, escalamiento, reapertura, CSAT y ROI), desgloses por categoría, "
        "prioridad, estado y departamento, y evolución semanal (US23 escenario 2). Sin datos responde 404 `no-data` "
        "(escenario 3). Registra `ReportExported`. Requiere `analytics:read`."
    ),
    response_class=Response,
    responses=_export_responses(
        "/api/v1/analytics/exports/metrics.pdf", "application/pdf",
        "No existen indicadores para el periodo y filtros seleccionados; no se generó el archivo.",
    ),
)
def export_metrics_pdf(
    start_date: date | None = Query(None, description="Fecha inicial inclusiva (AAAA-MM-DD)."),
    end_date: date | None = Query(None, description="Fecha final inclusiva (AAAA-MM-DD)."),
    department: str | None = Query(None, max_length=100, description="Departamento del colaborador."),
    as_base64: bool = Query(False, description="true devuelve JSON con el archivo en Base64 (para Appsmith)."),
    current_user: CurrentUser = Depends(require_permission(Permission.ANALYTICS_READ)),
    service: ReportExportService = Depends(get_report_export_service),
) -> Response:
    exported = service.export_metrics_pdf(
        current_user.workspace_id, exported_by=current_user.id, start=start_date, end=end_date, department=department
    )
    return file_response(exported, as_base64)
