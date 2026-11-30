# US25 · Atención de tickets escalados por el Especialista L2 — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US25 Atención de Tickets Escalados por Especialista L2 (EP04) |
| Tareas | **T82 backend (cola L2, reclamo, resolve-escalated, permiso `tickets:attend_l1`)**, T83 UI (turno 2), T84 BDD (turno 3) |
| Depende de | US17 / T79 (escalamiento y devolución, columnas `escalated_group`, `assigned_specialist_id`, `specialist_claimed_at` de la migración 0012) |
| Migración | Ninguna |

## 1. Alcance

El especialista L2 consulta los tickets escalados a su grupo, **toma** uno (reclamo individual), lo atiende con el
contexto de triaje que dejó el L1 (snapshot interno de US17) y lo **resuelve** registrando la solución, que se notifica
al colaborador. También puede **liberarlo** o **devolverlo a L1** (US17).

## 2. Decisiones (D20 y derivadas)

| Id | Decisión |
|---|---|
| D20-1 | Guardas para operar un ticket `ESCALATED_L2`, en este orden: (1) permiso `tickets:resolve_escalated` → 403; (2) `escalated_group` es null o igual al grupo del especialista → 403; (3) `assigned_specialist_id` es null o igual al actor → **409 `ticket-claimed-by-another-specialist`**. Se aplican en claim, release, resolve-escalated, return-to-l1, `PATCH /status` y la aprobación HITL (`stage_resolution`). |
| D20-2 | "Mi cola" separa niveles: L1 = `ASSIGNED_L1`/`REOPENED` con `assigned_analyst_id = yo`; L2 = `ESCALATED_L2` con `assigned_specialist_id = yo`. Un escalado **sale de Mi cola del L1** aunque conserve `assigned_analyst_id` (se usa para devolverlo). |
| D20-3 | Pestaña `escalated`: un especialista ve solo su grupo y los escalados sin grupo. El L1 sigue viendo todos (seguimiento). |
| D20-4 | Nuevo permiso **`tickets:attend_l1`** (solo `ANALYST_L1`). Exigido para tomar de la cola L1 (`PENDING_ASSIGNMENT → ASSIGNED_L1`, `REOPENED → ASSIGNED_L1`), para `POST /assign` y para ser destinatario de una asignación (también la automática de US16). El L2 conserva `tickets:manage` (ve la bandeja, escribe mensajes y notas internas). |
| D20-5 | Claim y release son **idempotentes** (200 sin evento si no hay cambio). Release deja el ticket en `ESCALATED_L2`. |
| D20-6 | Resolver sin haber tomado el ticket está permitido si nadie más lo tiene: queda registrado el especialista que resolvió (`assigned_specialist_id`). |
| D08 | `ESCALATED_L2 → RESOLVED` hecho por una persona emite `EscalatedTicketResolved` (además de `TicketStatusChanged`), tanto por `resolve-escalated` como por `PATCH /status`. La notificación al colaborador la genera ese evento (US19 omite el `TicketStatusChanged` equivalente para no duplicar). |
| T82-1 | `MessagePosted` incluye `assigned_specialist_id`: si el colaborador escribe en un escalado tomado, se notifica al especialista (US19 §2.2). |

## 3. Modelo

Sin columnas nuevas. Agregado `Ticket`:

- `claim_escalated(specialist_id) -> bool` → `TicketClaimedBySpecialist`.
- `release_claim(specialist_id) -> bool` → `TicketClaimReleased`.
- `resolve_escalated(specialist_id, solution)` → comentario **visible** (no nota interna) + `RESOLVED` +
  `TicketStatusChanged` + `EscalatedTicketResolved`. Solución de 1 a 4 000 caracteres (la API exige mínimo 5).
- `ensure_claimable_by(specialist_id)` (guarda 3, lanza `TicketClaimedByAnotherSpecialistError`).

Auditoría: `TicketClaimedBySpecialist`, `TicketClaimReleased` y `EscalatedTicketResolved` con
`actor_id` = especialista y `detail = {"escalated_group": ...}`.

## 4. API

| Método y ruta | Permiso | Cuerpo | Respuesta |
|---|---|---|---|
| `POST /api/v1/tickets/{id}/claim` | `tickets:resolve_escalated` | — | 200 `TicketResponse` |
| `DELETE /api/v1/tickets/{id}/claim` | `tickets:resolve_escalated` | — | 200 `TicketResponse` |
| `POST /api/v1/tickets/{id}/resolve-escalated` | `tickets:resolve_escalated` | `{"solution": "5..4000"}` | 200 `TicketResponse` (`RESOLVED`) |
| `GET /api/v1/tickets/queue?scope=escalated\|mine` | `tickets:manage` | — | `TicketPageResponse` |

Errores comunes (RFC 7807): 401; 403 `ticket-status-change-forbidden` (rol o grupo); 404 `ticket-not-found`;
409 `ticket-claimed-by-another-specialist`; 422 `invalid-ticket-state-transition` (no está en `ESCALATED_L2`) o
`validation-error` (cuerpo); 400 `invalid-ticket-data` (solución vacía tras limpiar espacios).

`TicketSummaryResponse` agrega `escalated_group`, `assigned_specialist_id`, `assigned_specialist_name` y
`specialist_claimed_at`; `TicketDetailResponse` agrega `assigned_specialist_name`.

## 5. Impacto en pruebas existentes

- `features/helpdesk/analyst_queue.feature` (escenario *My queue only shows…*): "Base de datos lenta"
  (`ESCALATED_L2`) ya no aparece en Mi cola del L1 (D20-2).
- `tests/helpdesk/test_ticket_query_api.py::test_my_queue_lists_only_my_active_tickets_by_priority`: mismo ajuste y
  verificación de Mi cola del especialista tras `claim`.

## 6. Guía de interfaz (T83 · Mesa de ayuda y Espacio HITL, dashboard)

Con el usuario `SPECIALIST_L2` (`appsmith.store.user.role`):

1. **Pestaña "Escalados"** → `GET /tickets/queue?scope=escalated`. Columnas: Código, Asunto, Prioridad, Grupo
   (`escalated_group`), Tomado por (`assigned_specialist_name` o "Libre"), Escalado hace (`updated_at`).
   Botón por fila según el reclamo:
   - `assigned_specialist_id == null` → **Tomar**: `POST /tickets/{id}/claim`, luego abrir el ticket.
   - `assigned_specialist_id == appsmith.store.user.id` → **Abrir** (modo edición).
   - otro especialista → **Ver** (modo lectura, acciones deshabilitadas).
2. **Pestaña "Mi cola"** del especialista → `GET /tickets/queue?scope=mine` (sus escalados tomados).
3. **Detalle (Espacio HITL)**: mostrar arriba la **nota interna de escalamiento** (primer comentario
   `is_internal_note=true` que empieza con `[ESCALAMIENTO A L2`), luego la conversación. Acciones del especialista
   (solo si el ticket es suyo o está libre):
   - **Resolver** → modal con `TextArea` "Solución aplicada" (mín. 5, máx. 4 000) → `POST /resolve-escalated`.
   - **Devolver a L1** → modal "Información requerida" → `POST /return-to-l1` (US17).
   - **Liberar** → `DELETE /tickets/{id}/claim`.
   - Ocultar al especialista los botones "Atender"/"Asignar" de la cola L1 (no tiene `tickets:attend_l1`).
4. Errores: 409 → `showAlert(Api.data.detail, "warning")` y refrescar la tabla; 403/422 → `showAlert(..., "error")`.
5. Tras cualquier acción, refrescar `Escalados` y `Mi cola`.

## 7. Pruebas

- `tests/helpdesk/test_l2_claim_api.py`: permisos, dominio (claim/release/resolve, idempotencia, 409, eventos) e
  integración (auditoría, guardas 403/404/409/422, resolve con notificación y solución visible, pestaña escalated por
  grupo, L2 sin acceso a la cola L1, notificación de mensajes al especialista, OpenAPI).
- **Turno 3 (T84, Ario):** feature BDD de US25 con los 3 escenarios de la historia + reclamo concurrente (409).
