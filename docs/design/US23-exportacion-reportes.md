# US23 · Exportación de reportes personalizados en PDF y CSV — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US23 Exportación de Reportes Personalizados de Soporte en PDF y CSV (EP05) |
| Tareas | **T108 backend (`tickets.csv` y `metrics.pdf`)**, T109 UI D-01 (turno 2), T110 BDD (turno 3) |
| Contexto | Analytics (reutiliza `PdfCsvReportExporter` y `csv_safety` de US21/T97 y el cálculo de TS05/T103) |
| Migración | Ninguna |

## 1. Criterios de aceptación

- Escenario 1: tickets que cumplen los filtros → **CSV** estructurado con los registros.
- Escenario 2: indicadores del periodo → **PDF** con los indicadores.
- Escenario 3: periodo sin registros → se informa que no hay datos (**404 `no-data`**, sin archivo vacío).

## 2. Decisiones

| Id | Decisión |
|---|---|
| T108-1 | Dos rutas con extensión explícita (`/analytics/exports/tickets.csv`, `/analytics/exports/metrics.pdf`), permiso `analytics:read`. |
| T108-2 | `tickets.csv`: tickets **registrados** en el periodo (`start_date`..`end_date`, por defecto 30 días, máx. 366), filtros `department`, `status`, `priority`, `category` (valores del catálogo de Helpdesk; otro valor → 400 `invalid-report-filter`). Orden por fecha de registro. Máx. 20 000 filas (400 `export-too-large`). |
| T108-3 | El CSV no incluye la descripción ni la conversación (pueden tener datos personales): solo asunto y datos estructurados. UTF-8 con BOM y celdas protegidas contra fórmulas (`csv_safety`). |
| T108-4 | `metrics.pdf` usa **exactamente** `MetricsService` (mismas cifras que D-01). Sin datos (`has_data = false`) → 404 `no-data`. La serie diaria se agrupa por semana (lunes) para que el PDF sea legible. |
| T108-5 | `as_base64=true` devuelve JSON (`file_name`, `media_type`, `size_bytes`, `content_base64`, `data_url`) para Appsmith (igual que T97). |
| T108-6 | Cada descarga registra `ReportExported` (`report = tickets` o `metrics`, `format`, `row_count`, `filters`). |

## 3. Columnas del CSV de tickets

`code, title, status, priority, category, impact_level, current_tier, department, reporter_name,
assigned_analyst_name, escalated_group, created_at, resolved_at, closed_at, resolution_hours, sla_hours, sla_met,
rating_stars`

- `resolution_hours`: horas entre registro y resolución (2 decimales; vacío si no se resolvió).
- `sla_hours` / `sla_met`: SLA de la prioridad según las reglas del workspace (US08) y si se cumplió.
- `rating_stars`: estrellas de la última calificación del colaborador (US18).

## 4. API

| Ruta | Parámetros | 200 | Errores |
|---|---|---|---|
| `GET /api/v1/analytics/exports/tickets.csv` | `start_date`, `end_date`, `department`, `status`, `priority`, `category`, `as_base64` | `text/csv` attachment `tickets-AAAAMMDD-HHMMSS.csv` | 400 `invalid-date-range` / `invalid-report-filter` / `export-too-large`; 401; 403; 404 `no-data`; 422 |
| `GET /api/v1/analytics/exports/metrics.pdf` | `start_date`, `end_date`, `department`, `as_base64` | `application/pdf` attachment `metricas-AAAAMMDD-HHMMSS.pdf` | 400 `invalid-date-range`; 401; 403; 404 `no-data`; 422 |

Contenido del PDF: título, periodo y departamento, **Indicadores** (volumen, resueltos, activos, MTTR, FCR,
deflexión, SLA, escalamiento, reapertura, CSAT, ROI), tablas por categoría, prioridad, estado y departamento con
porcentaje, evolución semanal y nota con las definiciones y supuestos de ROI.

## 5. Guía de interfaz (D-01 Dashboard ejecutivo · botones Exportar, T109)

1. Junto a los filtros de D-01, botones **Exportar CSV** y **Exportar PDF** que usan los mismos valores de periodo y
   departamento que `GetMetrics`.
2. CSV: `GET /analytics/exports/tickets.csv?start_date=…&end_date=…&department=…&as_base64=true`
   (opcional: `Select` de Estado/Prioridad/Categoría en un modal "Exportar tickets").
   PDF: `GET /analytics/exports/metrics.pdf?start_date=…&end_date=…&department=…&as_base64=true`.
3. En `onSuccess`: `download(ExportX.data.data_url, ExportX.data.file_name)`.
4. En `onError`: 404 → `showAlert(ExportX.data.detail, "info")` (no hay datos); 400 → `showAlert(…, "warning")`.
5. Deshabilitar el botón mientras `ExportX.isLoading` y si `GetMetrics.data.has_data == false` (no habrá datos).

## 6. Pruebas

- `tests/analytics/test_report_exports.py`: validación de filtros, agrupación semanal, CSV (columnas, orden, SLA,
  calificación, filtros, inyección de fórmulas, auditoría), errores 400/403/404, límite de filas, PDF y variante
  Base64 con auditoría, OpenAPI.
- **Turno 3 (T110, Ario):** feature BDD de US23 con los 3 escenarios.
