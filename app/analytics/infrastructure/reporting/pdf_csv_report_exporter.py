"""Adaptador PdfCsvReportExporter: genera reportes CSV (módulo csv + csv_safety) y PDF (ReportLab) (US21, US23).

El PDF usa las fuentes base de ReportLab (Helvetica, Latin-1): las tildes y la ñ se ven bien; cualquier carácter
fuera de Latin-1 (flechas, emojis) se reemplaza por "?" para que nunca aparezcan cuadros negros. Todo texto se
escapa antes de pasarlo a ``Paragraph`` (que interpreta un mini-HTML), así un título con ``<b>`` no altera el
formato.
"""
import io
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.analytics.application.reporting import ExportedFile, IReportExporter, ReportDocument, ReportTable
from app.analytics.domain.export_format import ExportFormat
from app.shared.infrastructure.csv_safety import build_csv

_BRAND = colors.HexColor("#1F3A5F")
_HEADER_BG = colors.HexColor("#E8EEF5")
_ZEBRA = colors.HexColor("#F7F9FC")
_GRID = colors.HexColor("#C9D3DF")
_MARGIN = 12 * mm


def _latin1(text: str) -> str:
    return text.encode("latin-1", errors="replace").decode("latin-1")


def format_pdf_value(value: Any) -> str:
    """Texto legible de una celda en el PDF."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if value.tzinfo else value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, Decimal):
        return f"{float(value):.2f}"
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


class PdfCsvReportExporter(IReportExporter):
    def export(self, document: ReportDocument, fmt: ExportFormat) -> ExportedFile:
        if fmt is ExportFormat.CSV:
            content = self._csv(document)
        else:
            content = self._pdf(document)
        return ExportedFile(file_name=document.file_name(fmt), media_type=fmt.media_type, content=content)

    # ------------------------------------------------------------------------------------------- CSV
    @staticmethod
    def _csv(document: ReportDocument) -> bytes:
        table = document.tables[0] if document.tables else ReportTable(columns=(), rows=[])
        return build_csv(table.columns, table.rows)

    # ------------------------------------------------------------------------------------------- PDF
    def _pdf(self, document: ReportDocument) -> bytes:
        buffer = io.BytesIO()
        pagesize = landscape(A4) if document.landscape else A4
        doc = SimpleDocTemplate(
            buffer,
            pagesize=pagesize,
            leftMargin=_MARGIN,
            rightMargin=_MARGIN,
            topMargin=_MARGIN,
            bottomMargin=_MARGIN + 4 * mm,
            title=_latin1(document.title),
            author="TraceHelp",
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle("THTitle", parent=styles["Title"], textColor=_BRAND, alignment=0, fontSize=17)
        sub_style = ParagraphStyle("THSub", parent=styles["Normal"], textColor=colors.HexColor("#4A5568"), fontSize=9)
        h2_style = ParagraphStyle("THH2", parent=styles["Heading2"], textColor=_BRAND, fontSize=12, spaceBefore=8)
        cell_style = ParagraphStyle("THCell", parent=styles["Normal"], fontSize=7.5, leading=9)
        head_style = ParagraphStyle("THHead", parent=cell_style, fontName="Helvetica-Bold")

        def para(text: Any, style: ParagraphStyle = cell_style) -> Paragraph:
            return Paragraph(escape(_latin1(format_pdf_value(text))), style)

        story: list = [para(document.title, title_style)]
        generated = document.generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        meta = f"Generado: {generated}"
        if document.subtitle:
            meta = f"{document.subtitle} · {meta}"
        story += [para(meta, sub_style), Spacer(1, 4 * mm)]

        available = pagesize[0] - 2 * _MARGIN
        if document.filters:
            rows = [[para(k, head_style), para(v)] for k, v in document.filters]
            story += [self._key_value_table(rows, available), Spacer(1, 3 * mm)]
        if document.summary:
            story.append(para("Indicadores", h2_style))
            rows = [[para(k, head_style), para(v)] for k, v in document.summary]
            story += [self._key_value_table(rows, available), Spacer(1, 3 * mm)]

        for table in document.tables:
            if table.title:
                story.append(para(table.title, h2_style))
            story.append(self._data_table(table, available, para, head_style))
            story.append(Spacer(1, 3 * mm))

        if document.footnote:
            story.append(para(document.footnote, sub_style))

        def _footer(canvas, doc_) -> None:
            canvas.saveState()
            canvas.setFont("Helvetica", 7.5)
            canvas.setFillColor(colors.HexColor("#718096"))
            canvas.drawString(_MARGIN, 7 * mm, _latin1(f"TraceHelp · {document.title}"))
            canvas.drawRightString(pagesize[0] - _MARGIN, 7 * mm, f"Página {doc_.page}")
            canvas.restoreState()

        doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
        return buffer.getvalue()

    @staticmethod
    def _key_value_table(rows: list, width: float) -> Table:
        table = Table(rows, colWidths=[width * 0.28, width * 0.72], hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), _HEADER_BG),
                    ("GRID", (0, 0), (-1, -1), 0.4, _GRID),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        return table

    @staticmethod
    def _data_table(table: ReportTable, width: float, para, head_style) -> Table:
        columns = table.columns or ("Sin columnas",)
        header = [para(c, head_style) for c in columns]
        body = [[para(cell) for cell in row] for row in table.rows] or [[para("Sin registros")] + [""] * (len(columns) - 1)]
        weights = table.pdf_widths or tuple(1.0 for _ in columns)
        total = sum(weights) or 1.0
        widths = [width * w / total for w in weights]
        data_table = LongTable([header, *body], colWidths=widths, repeatRows=1, hAlign="LEFT")
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), _HEADER_BG),
            ("GRID", (0, 0), (-1, -1), 0.3, _GRID),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        for index in range(1, len(body) + 1):
            if index % 2 == 0:
                style.append(("BACKGROUND", (0, index), (-1, index), _ZEBRA))
        data_table.setStyle(TableStyle(style))
        return data_table
