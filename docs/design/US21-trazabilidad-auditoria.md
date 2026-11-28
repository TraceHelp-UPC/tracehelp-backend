# US21 · Trazabilidad y auditoría inmutable — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US21 Consulta del Registro Inmutable de Trazabilidad y Auditoría (EP05) |
| Tareas | T94/T95 (TS06, hecho), T96 (integridad y trazabilidad, hecho), **T97 exportación CSV/PDF**, T98 (UI D-03, turno 2), T99 (BDD, turno 3) |
| Contexto | Analytics (`app/analytics`) |
| Migración | Ninguna para T97 (la cadena de hashes es la 0014) |

## 1. Alcance

T97 agrega la descarga de la bitácora en CSV y PDF con los **mismos filtros** que `GET /api/v1/audit/logs`, para que el
Líder de TI pueda entregar evidencia a auditoría interna o procesarla en herramientas externas.

## 2. Decisiones

| Id | Decisión |
|---|---|
| T97-1 | Un solo endpoint `GET /api/v1/audit/logs/export?format=csv\|pdf`. Reutiliza la dependencia `audit_log_filter` (mismas validaciones y 400 `invalid-date-range`). |
| T97-2 | Orden **cronológico ascendente** (`occurred_at ASC, seq ASC`): un auditor lee la historia de inicio a fin. El listado paginado sigue en orden descendente. |
| T97-3 | Sin registros → **404 `urn:tracehelp:problems:no-data`** (`NoDataError`). Nunca se genera un archivo vacío (US23 escenario 3 aplica igual aquí). |
| T97-4 | Límite: 10 000 filas en CSV y 2 000 en PDF. Si la consulta lo supera → **400 `export-too-large`** pidiendo acotar filtros. No se trunca en silencio. |
| T97-5 | El CSV pasa por `app/shared/infrastructure/csv_safety.py`: UTF-8 **con BOM** (Excel en español) y celdas que empiezan con `= + - @ \t \r` se prefijan con `'` (inyección de fórmulas, OWASP). |
| T97-6 | El PDF se genera con **ReportLab** (`PdfCsvReportExporter`, puerto `IReportExporter`). Texto escapado y limitado a Latin-1 (los caracteres fuera de rango se muestran como `?`). |
| T97-7 | Cada fila trae `hash_valid`: se recalcula el SHA-256 del registro. El encadenamiento se verifica por entrada con `GET /audit/logs/{id}/verify`. |
| T97-8 | Cada descarga se audita como **`ReportExported`** (`report`, `format`, `row_count`, `filters`), sin el contenido del archivo. |
| T97-9 | `as_base64=true` devuelve JSON (`file_name`, `media_type`, `size_bytes`, `content_base64`, `data_url`) para Appsmith, que no maneja bien respuestas binarias. Sin el parámetro la respuesta es el archivo (`Content-Disposition: attachment`). |

## 3. Componentes

| Capa | Archivo | Rol |
|---|---|---|
| Dominio | `analytics/domain/export_format.py` | `ExportFormat` (`csv`, `pdf`) y su media type |
| Dominio | `analytics/domain/exceptions.py` | `NoDataError` (404), `ExportTooLargeError` (400) |
| Dominio | `analytics/domain/events.py` | `ReportExported` |
| Aplicación | `analytics/application/reporting.py` | `ReportDocument`, `ReportTable`, `ExportedFile`, puerto `IReportExporter` |
| Aplicación | `AuditLogService.export()` | Arma el documento, valida límites, publica `ReportExported` |
| Infraestructura | `analytics/infrastructure/reporting/pdf_csv_report_exporter.py` | Adaptador CSV + ReportLab |
| Infraestructura | `SqlAlchemyAuditLogRepository.list_for_export()` | Consulta cronológica con total previo |
| Compartido | `shared/infrastructure/csv_safety.py` | `sanitize_cell`, `build_csv` (lo reutiliza US23) |

## 4. API

`GET /api/v1/audit/logs/export` — permiso `audit:read` (solo `IT_LEADER`).

| Parámetro | Tipo | Default | Descripción |
|---|---|---|---|
| `format` | `csv` \| `pdf` | `csv` | Formato del archivo |
| `as_base64` | bool | `false` | `true` devuelve JSON con Base64 |
| `from_date`, `to_date` | ISO 8601 | — | Inclusivos; sin zona horaria se toman como UTC |
| `event_type` | string ≤ 80 | — | Coincidencia exacta |
| `ticket_id`, `actor_id` | UUID | — | Filtros exactos |

Respuestas: **200** archivo o JSON · **400** `invalid-date-range` / `export-too-large` · **401** · **403** `forbidden` ·
**404** `no-data` · **422** `validation-error` (formato o tipos inválidos).

Columnas del CSV (en este orden): `seq, occurred_at, event_type, actor_id, actor_name, entity_type, entity_id, ticket_id,
detail, integrity_hash, previous_hash, hash_valid`. `detail` es JSON compacto con llaves ordenadas; `hash_valid` es
`true`/`false`.

Columnas del PDF: Fecha (UTC), Seq, Evento, Actor, Entidad, Ticket (8 primeros caracteres del id), Hash SHA-256
(16 primeros caracteres), Íntegro (Sí/No). Cabecera con filtros aplicados y resumen "Registros exportados" y
"Sellos SHA-256 válidos: N de M".

Nombre de archivo: `bitacora-auditoria-AAAAMMDD-HHMMSS.{csv|pdf}` (UTC).

## 5. Auditoría y seguridad

- Requiere `audit:read`; el filtro siempre se acota al `workspace_id` del token.
- `ReportExported` queda en la misma cadena de hashes del workspace.
- El detalle exportado ya está anonimizado: los textos libres (`reason`, `note`) se enmascaran al auditarse (T36).

## 6. Guía de interfaz (D-03 Auditoría y Brechas · Pestaña 1 Bitácora, T98)

1. **Filtros** (fila superior): `DatePicker` Desde/Hasta, `Select` Tipo de evento (lista fija con los `event_type`
   más usados: `TicketRegistered`, `TicketStatusChanged`, `AiResolutionReviewed`, `TicketEscalated`,
   `ConfigurationChanged`, `ReportExported`…), `Input` Ticket (UUID) y `Select` Actor (de `GET /api/v1/users`).
2. **Tabla** con `GET /api/v1/audit/logs?page&size=20&...` (server-side pagination). Columnas: Fecha, Evento,
   Actor (`actor_name`), Entidad, Ticket, Hash (corto). Al seleccionar una fila:
   - Botón **Verificar integridad** → `GET /api/v1/audit/logs/{id}/verify`; badge verde `VALID`, rojo `TAMPERED`,
     ámbar `CHAIN_BROKEN`, con `message`.
   - Botón **Ver trazabilidad del ticket** (si `ticket_id`) → `GET /api/v1/audit/tickets/{ticket_id}/trace` en un
     modal: diagnóstico, fuentes (`sources`), analista autorizador y línea de tiempo.
3. **Exportar CSV / Exportar PDF**: llamar
   `GET /api/v1/audit/logs/export?format=csv&as_base64=true&<mismos filtros>` y luego
   `download(ExportAudit.data.data_url, ExportAudit.data.file_name)`.
   Si responde 404 mostrar `showAlert(ExportAudit.data.detail, "info")`; si 400 `showAlert(..., "warning")`.
4. Deshabilitar los botones de exportación mientras la consulta corre (`ExportAudit.isLoading`).

## 7. Pruebas

- `tests/analytics/test_audit_export.py`: `csv_safety`, adaptador PDF/CSV, servicio (sin datos, límite,
  `ReportExported`) e integración (CSV filtrado y ordenado, PDF, Base64, filas manipuladas, 404, 403/401/422/400,
  aislamiento por workspace, OpenAPI).
- **Turno 3 (T99, Ario):** escenarios BDD de exportación en `features/analytics/audit_integrity_and_trace.feature`
  (el comentario de la línea 7 ya los anticipa): CSV con filtros, PDF, `no-data`, `export-too-large` y permiso.
