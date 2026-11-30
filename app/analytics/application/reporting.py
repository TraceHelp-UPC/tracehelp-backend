"""Modelo de reporte neutro y puerto del exportador PDF/CSV (US21 T97, US23 T108).

Los servicios de aplicación arman un ``ReportDocument`` (texto y tablas ya formateadas) y el adaptador de
infraestructura (``PdfCsvReportExporter``) lo convierte en bytes. Así la capa de aplicación no depende de
ReportLab ni del módulo csv.
"""
import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.analytics.domain.export_format import ExportFormat


@dataclass(frozen=True)
class ReportTable:
    """Tabla del reporte. ``rows`` contiene valores crudos; el adaptador los sanea y formatea."""

    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]
    title: str | None = None
    # Anchos relativos opcionales para el PDF (misma longitud que columns)
    pdf_widths: tuple[float, ...] | None = None


@dataclass(frozen=True)
class ReportDocument:
    title: str
    file_stem: str  # nombre base del archivo, sin extensión ni fecha
    tables: tuple[ReportTable, ...]
    subtitle: str | None = None
    filters: tuple[tuple[str, str], ...] = ()  # se imprimen en la cabecera del PDF
    summary: tuple[tuple[str, str], ...] = ()  # KPIs destacados (solo PDF)
    footnote: str | None = None
    landscape: bool = True
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def file_name(self, fmt: ExportFormat) -> str:
        return f"{self.file_stem}-{self.generated_at.astimezone(UTC):%Y%m%d-%H%M%S}.{fmt.value}"


@dataclass(frozen=True)
class ExportedFile:
    file_name: str
    media_type: str
    content: bytes

    @property
    def size_bytes(self) -> int:
        return len(self.content)

    @property
    def content_base64(self) -> str:
        return base64.b64encode(self.content).decode("ascii")

    @property
    def data_url(self) -> str:
        media = self.media_type.split(";")[0]
        return f"data:{media};base64,{self.content_base64}"


class IReportExporter(ABC):
    """Puerto de salida que genera el binario del reporte (PdfCsvReportExporterAdapter del Capítulo V)."""

    @abstractmethod
    def export(self, document: ReportDocument, fmt: ExportFormat) -> ExportedFile:
        """CSV: exporta la primera tabla del documento. PDF: cabecera, filtros, KPIs y todas las tablas."""
