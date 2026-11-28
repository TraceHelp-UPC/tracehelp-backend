# US18 · Cierre y evaluación de satisfacción del incidente — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US18 Cierre y Evaluación de Satisfacción del Incidente (EP04) |
| Tareas | **T88 backend (confirmación, calificación 1–5, cierre automático, migración 0017)**, T89 UI webportal (turno 3), T90 BDD (turno 3) |
| Contexto | Helpdesk |
| Migración | **0017** `helpdesk_ticket_ratings` (revisa 0016) |

## 1. Alcance

- Escenario 1: con el ticket `RESOLVED`, el colaborador registra una valoración válida → se guarda y el ticket se
  **cierra**.
- Escenario 2: 1 o 2 estrellas indican que el problema persiste → el ticket se **reabre con prioridad alta**.
- Escenario 3: sin confirmación durante el periodo configurado → el sistema lo **cierra por inactividad**.

## 2. Decisiones

| Id | Decisión |
|---|---|
| T88-1 | Un solo endpoint `POST /api/v1/tickets/{id}/rating` confirma y califica. 3–5 estrellas → `CLOSED`; 1–2 → `REOPENED`. El `PATCH /status` `RESOLVED → CLOSED/REOPENED` del colaborador se mantiene (sin calificación) por compatibilidad. |
| T88-2 | "Prioridad alta" = **al menos `HIGH`**: `LOW`/`MEDIUM` suben a `HIGH`; `HIGH`/`CRITICAL` se mantienen. |
| T88-3 | Una calificación por **ciclo de resolución** (`helpdesk_ticket_ratings`, guarda `resolved_at` del ciclo). Si el ticket se reabre y se vuelve a resolver, se puede calificar de nuevo. `latest_rating` en el detalle. |
| T88-4 | Solo califica quien reportó el ticket (403). Un usuario que no ve el ticket recibe 404 (mismas reglas que `PATCH /status`). |
| T88-5 | El reabierto vuelve al analista que lo atendió (aparece en su "Mi cola"). Si no tenía analista (p. ej. resuelto por autoservicio), la **asignación automática** de US16 lo toma (`REOPENED → ASSIGNED_L1`). |
| T88-6 | `TicketRated` se audita **sin el texto del comentario** (`stars`, `outcome`, `has_comment`), igual que los mensajes (D22). El comentario se guarda en la tabla y lo ven el colaborador y soporte en el detalle. |
| T88-7 | Job `auto_close_resolved_tickets` (`JOB_AUTO_CLOSE_RESOLVED_TICKETS_INTERVAL_SECONDS = 3600`): `RESOLVED` con `resolved_at` más antiguo que `auto_close_resolved_hours` del workspace (US08, default 72 h) → `CLOSED` por el **sistema** ("Cerrado automáticamente: sin confirmación del colaborador en N h"), evento `TicketAutoClosed` y notificación al colaborador (US19). `FOR UPDATE SKIP LOCKED` por ticket. |
| T88-8 | Los tickets cerrados automáticamente no tienen calificación (CSAT solo cuenta calificaciones reales, TS05). |

## 3. Modelo

- `SatisfactionRating` (value object): `stars` entero 1–5, `comment` ≤ 1 000 (se recorta; vacío = `null`),
  `problem_persists` (≤ 2).
- `Ticket.rate()`, `Ticket.auto_close()`, `Ticket.ratings`, `Ticket.latest_rating`, `Ticket.needs_assignment`.
- `helpdesk_ticket_ratings`: `id`, `ticket_id` (CASCADE), `workspace_id`, `rated_by`, `stars` (CHECK 1–5),
  `comment`, `outcome` (CHECK `CLOSED`/`REOPENED`), `resolved_at`, `created_at`; índices por ticket y por
  `(workspace_id, created_at)` (lo usa TS05 para CSAT).

## 4. API

`POST /api/v1/tickets/{ticket_id}/rating`

```json
{"stars": 2, "comment": "Sigue sin sincronizar"}
```

Respuesta 200:

```json
{
  "ticket": {"…TicketResponse…": "", "status": "REOPENED", "priority": "HIGH"},
  "rating": {"id": "…", "stars": 2, "comment": "Sigue sin sincronizar", "outcome": "REOPENED", "created_at": "…"}
}
```

Errores: 401; 403 `ticket-status-change-forbidden` (no es quien reportó); 404 `ticket-not-found`;
422 `invalid-ticket-state-transition` (no está `RESOLVED`) o `validation-error` (`stars` fuera de 1–5, no entero
estricto, comentario > 1 000, campos extra).

`GET /api/v1/tickets/{id}` agrega `latest_rating` (`TicketRatingResponse` o `null`).

## 5. Auditoría y notificaciones

- `TicketRated` → `actor_id` = colaborador, `detail = {stars, outcome, has_comment}`.
- `TicketAutoClosed` → `actor_id = null`, `detail = {hours_without_confirmation, threshold_hours}`.
- Calificar no notifica al colaborador (es su propia acción, regla de US19). El cierre automático sí ("Cerrado").

## 6. Configuración

`AUTO_CLOSE_RESOLVED_HOURS` (default de US08) y por workspace en `PUT /config/business-rules`;
`JOB_AUTO_CLOSE_RESOLVED_TICKETS_INTERVAL_SECONDS` (≤ 0 apaga el job).

## 7. Guía de interfaz (webportal · DetalleTicket W-05, T89)

1. Si `status == "RESOLVED"` y el usuario es quien reportó: mostrar la tarjeta **"¿Se resolvió tu problema?"** con
   la respuesta del soporte y un `Rating` de 5 estrellas + `TextArea` opcional "Comentario" (máx. 1 000).
   - Texto de ayuda: "1–2 estrellas reabren tu ticket para que lo revisemos con prioridad alta."
   - Botón **Enviar calificación** → `POST /tickets/{id}/rating`. Deshabilitado hasta elegir estrellas.
   - Respuesta `rating.outcome == "CLOSED"` → `showAlert("¡Gracias! Cerramos tu ticket.", "success")`;
     `"REOPENED"` → `showAlert("Reabrimos tu ticket con prioridad alta.", "info")`. Refrescar el detalle.
2. Si `latest_rating` no es `null` y el ticket está `CLOSED`: mostrar "Tu calificación: ★★★★☆" y el comentario.
3. Aviso de cierre automático en `RESOLVED`: "Si no confirmas, el ticket se cerrará automáticamente en
   {auto_close_resolved_hours} h" (el portal no tiene acceso a `GET /config/business-rules`, usar el texto
   genérico "en unos días" o el valor por defecto 72 h).
4. Errores: 422/403 → `showAlert(Api.data.detail, "error")`.

## 8. Pruebas

- `tests/helpdesk/test_rating_auto_close.py`: value object, `rate` (cierre, reapertura con prioridad, guardas),
  `auto_close`; API (cierre con auditoría sin comentario, reapertura al mismo analista, reabierto sin analista
  asignado por carga, validaciones 403/404/422, un registro por ciclo), job (umbral por workspace, historial
  "Sistema", auditoría y notificación, registro en el scheduler) y migración 0017.
- **Turno 3 (T90, Ario):** feature BDD de US18 con los 3 escenarios.
