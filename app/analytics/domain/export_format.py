"""Formatos de exportación de reportes soportados (US21 T97, US23 T108)."""
from enum import StrEnum


class ExportFormat(StrEnum):
    CSV = "csv"
    PDF = "pdf"

    @property
    def media_type(self) -> str:
        return "text/csv; charset=utf-8" if self is ExportFormat.CSV else "application/pdf"
