"""Generación segura de CSV para exportaciones (US21 T97, US23 T108).

Excel, LibreOffice y Google Sheets ejecutan como fórmula cualquier celda que empiece con ``=``, ``+``, ``-``, ``@``,
tabulación o retorno de carro (CSV/formula injection, OWASP). Un título de ticket como ``=HYPERLINK(...)`` podría
abrir un enlace o filtrar datos al abrir el archivo. Por eso toda celda de texto pasa por ``sanitize_cell``, que
antepone un apóstrofo: la hoja de cálculo la muestra como texto literal.

Los números, booleanos y fechas no se alteran (un número negativo sigue siendo un número). El archivo se escribe
en UTF-8 con BOM para que Excel en español abra bien las tildes y la ñ.
"""
import csv
import io
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
UTF8_BOM = "﻿"


def sanitize_cell(value: Any) -> str | int | float:
    """Convierte un valor a celda CSV segura.

    - None -> cadena vacía.
    - int/float/Decimal (no bool) -> se conserva el número.
    - bool -> "true"/"false".
    - datetime/date -> ISO 8601.
    - Enum -> su valor.
    - Cualquier otro texto que empiece con un prefijo de fórmula -> se antepone un apóstrofo.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        value = value.value
    text = str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def build_csv(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes:
    """Arma el archivo CSV completo (encabezado + filas saneadas) en UTF-8 con BOM."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow([sanitize_cell(c) for c in columns])
    for row in rows:
        writer.writerow([sanitize_cell(cell) for cell in row])
    return (UTF8_BOM + buffer.getvalue()).encode("utf-8")
