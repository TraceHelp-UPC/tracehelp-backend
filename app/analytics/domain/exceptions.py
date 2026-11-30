"""Excepciones del dominio de Analytics (TS06, US21)."""
from app.shared.domain.exceptions import DomainValidationError, ResourceNotFoundError


class InvalidDateRangeError(DomainValidationError):
    """La fecha inicial es posterior a la final (HTTP 400, type invalid-date-range)."""


class AuditEntryNotFoundError(ResourceNotFoundError):
    """La entrada de auditoría no existe o pertenece a otro workspace (HTTP 404, type audit-entry-not-found)."""


class TicketNotFoundError(ResourceNotFoundError):
    """El ticket no existe o pertenece a otro workspace (HTTP 404, type ticket-not-found)."""


class NoDataError(ResourceNotFoundError):
    """El periodo o los filtros pedidos no tienen registros para exportar (HTTP 404, type no-data; US21, US23)."""


class ExportTooLargeError(DomainValidationError):
    """La exportación supera el máximo de filas permitido; hay que acotar el rango o los filtros (HTTP 400)."""


class InvalidKnowledgeGapStatusError(DomainValidationError):
    """Estado o nota no válidos al actualizar una brecha de conocimiento (HTTP 400, US22)."""


class KnowledgeGapNotFoundError(ResourceNotFoundError):
    """La brecha no existe o pertenece a otro workspace (HTTP 404, US22)."""


class InvalidReportFilterError(DomainValidationError):
    """Filtro de exportación con un valor fuera del catálogo (HTTP 400, US23)."""
