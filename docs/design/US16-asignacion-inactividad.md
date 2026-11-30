# US16 · Asignación inteligente por carga e inactividad — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US16 Asignación Inteligente de Tickets (EP04) |
| Tareas | **T72 asignación automática por carga**, **T73 job de liberación por inactividad**, T75 BDD (turno 3) |
| Contexto | Helpdesk (lee reglas de IAM por el puerto `IBusinessRulesProvider`, US08) |
| Migración | Ninguna |

## 1. Alcance

- Escenario 1 (T72): al quedar un ticket en `PENDING_ASSIGNMENT`, el sistema lo asigna al analista L1 disponible con
  menor carga de trabajo.
- Escenario 2 (T73): si el analista asignado no registra actividad durante el tiempo configurado, el sistema libera el
  ticket y lo asigna a **otro** analista disponible.
- Escenario 3 (T72): sin analistas disponibles el ticket se mantiene en `PENDING_ASSIGNMENT`.

## 2. Decisiones

| Id | Decisión |
|---|---|
| T72-1 | Disparador: todo `TicketStatusChanged` con `new_status = PENDING_ASSIGNMENT` (triaje sin autoservicio, rechazo del autoservicio, `OPEN → PENDING` manual, liberación manual o por inactividad). Desde T88 también `REOPENED` **sin analista** (ticket resuelto por autoservicio y reabierto por mala calificación, US18). |
| T72-2 | Candidatos: usuarios del mismo workspace con `tickets:attend_l1` (hoy solo `ANALYST_L1`, D20), cuenta `ACTIVE` y disponibilidad `AVAILABLE`. **Carga** = tickets `ASSIGNED_L1` + `REOPENED` asignados. Gana la menor carga; empate por nombre y luego id (`WorkloadAssignmentDomainService`). |
| T72-3 | Quien acaba de soltar el ticket nunca lo recibe de vuelta: `TicketStatusChanged.previous_assignee_id` (nuevo campo, solo al pasar a `PENDING_ASSIGNMENT`). Si era el único disponible, el ticket queda pendiente. |
| T72-4 | Regla por workspace `auto_assignment_enabled` (US08, default `true`). Apagada → el ticket queda pendiente para que un analista lo tome a mano. |
| T72-5 | Cambio del **sistema** (`changed_by = null`, "Sistema" en el historial) con motivo "Asignación automática por carga de trabajo (N ticket(s) activo(s) del analista)". Emite `TicketStatusChanged` (notifica al colaborador "En atención") y **`TicketAssigned`** (`assigned_by = null`, `strategy = LOAD_BALANCED`, `active_tickets`). |
| T72-6 | Concurrencia: `pg_advisory_xact_lock(hashtext('auto_assignment:' \|\| workspace))` serializa las asignaciones de un workspace para que dos tickets simultáneos no lean la misma carga. |
| T72-7 | El manejador se suscribe a `DomainEvent` **después** de la auditoría: la bitácora registra primero el paso a pendiente y luego la asignación. Usa su propia sesión (`AutomaticAssignmentHandler._session_factory`, se reemplaza en pruebas como los demás manejadores). |
| T72-8 | La respuesta HTTP del comando original muestra el estado `PENDING_ASSIGNMENT` (lo que hizo el usuario); la asignación ocurre justo después y se ve al refrescar la bandeja o el detalle. |
| T73-1 | Job `release_inactive_tickets` (`JOB_RELEASE_INACTIVE_TICKETS_INTERVAL_SECONDS = 300`). Solo tickets **`ASSIGNED_L1`** (no `REOPENED`, `ESCALATED_L2` ni otros). |
| T73-2 | **Actividad** del analista sobre el ticket = el momento más reciente entre (a) el último cambio de estado a `ASSIGNED_L1` (cuándo lo recibió) y (b) su último comentario, mensaje o nota interna en el ticket. Los mensajes del colaborador **no** cuentan. |
| T73-3 | Inactivo si `ahora - actividad >= inactivity_release_minutes` del workspace (US08, default 30, rango 5–1440). |
| T73-4 | Liberación del sistema `ASSIGNED_L1 → PENDING_ASSIGNMENT` con motivo "Liberado por inactividad del analista (N min sin actividad)" y evento **`TicketReleasedForInactivity`** (auditado). Luego T72 lo asigna a otro analista disponible (T72-3). No se notifica al colaborador (regla existente de US19). |
| T73-5 | Cada ticket se libera en su propia transacción con `SELECT … FOR UPDATE SKIP LOCKED`: un ticket bloqueado por otra operación se reintenta en la siguiente corrida; un fallo no detiene a los demás. |

## 3. Componentes

| Capa | Archivo |
|---|---|
| Dominio | `helpdesk/domain/workload_assignment.py` (`AnalystWorkload`, `WorkloadAssignmentDomainService`) |
| Dominio | `Ticket.assign_automatically()`, `Ticket.release_for_inactivity()`; eventos `TicketAssigned`, `TicketReleasedForInactivity`; `TicketStatusChanged.previous_assignee_id` |
| Aplicación | `automatic_assignment_service.py` (`AutomaticAssignmentService`), `inactivity_release_service.py` |
| Puertos | `IAnalystWorkloadReader`, `IInactiveTicketReader`, `IBusinessRulesProvider` |
| Infraestructura | `analyst_workload_reader.py`, `inactive_ticket_reader.py`, `automatic_assignment_handler.py`, `helpdesk/infrastructure/jobs.py` |

## 4. API

Sin endpoints nuevos. Efectos visibles:

- `GET /tickets/{id}/history`: entradas del "Sistema" con los motivos de T72-5 y T73-4.
- `GET /audit/logs?event_type=TicketAssigned` / `TicketReleasedForInactivity`.
- `GET /config/business-rules`: `auto_assignment_enabled`, `inactivity_release_minutes` (US08).
- `/health` → `scheduler.jobs[]` incluye `release_inactive_tickets`.

## 5. Auditoría

- `TicketAssigned`: `actor_id = null`, `detail = {analyst_id, previous_status, new_status, strategy, active_tickets}`.
- `TicketReleasedForInactivity`: `actor_id = null`, `detail = {previous_analyst_id, inactive_minutes, threshold_minutes}`.

## 6. Guía de interfaz

No hay pantalla nueva. En la Mesa de ayuda (W-06) conviene refrescar la bandeja tras "Liberar" o tras rechazar un
autoservicio (la asignación es inmediata). El historial del ticket ya muestra "Sistema" como autor.

## 7. Ajuste de pruebas previas (T72)

Con analistas `AVAILABLE`, un ticket que pasa a `PENDING_ASSIGNMENT` ahora se asigna solo. Las pruebas del **flujo
manual** de TS04 (pasar a pendiente y luego "tomar") desactivan la regla del workspace:

- `tests/helpdesk/test_change_ticket_status_api.py`: el fixture `actors` llama a
  `set_auto_assignment(db_session, workspace.id, False)` (helper nuevo en `tests/conftest.py`).
- `features/helpdesk/ticket_status.feature`: Background con el paso nuevo
  `And automatic assignment is disabled in the workspace` (`features/steps/common_steps.py`).
- `tests/conftest.py` y `features/environment.py` reemplazan la sesión de `automatic_assignment_handler` igual que la
  de los demás manejadores.

Las demás suites no se ven afectadas (sus tickets no transitan a `PENDING_ASSIGNMENT` con analistas disponibles, o
ya esperan el resultado final). Al escribir nuevas pruebas: si el escenario necesita ver el ticket en
`PENDING_ASSIGNMENT`, desactivar la regla o dejar a los analistas `UNAVAILABLE`.

## 8. Pruebas

- `tests/helpdesk/test_automatic_assignment.py` (T72): elección por carga y desempate, evento del agregado,
  `previous_assignee_id`, menor carga, orden en la bitácora, sin disponibles (L2, inactivos y otros workspaces nunca
  cuentan), regla apagada, liberación manual sin devolución al mismo analista, notificación al colaborador.
- `tests/helpdesk/test_inactivity_release.py` (T73): cálculo de actividad, umbral por workspace, solo `ASSIGNED_L1`,
  reasignación a otro analista, auditoría y registro del job.
- **Turno 3 (T75, Ario):** feature BDD de US16 con los 3 escenarios.
