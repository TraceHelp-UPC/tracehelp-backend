# US28 · Bandeja de alta certeza y atención en serie — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US28 Mejoras de confianza y productividad (hallazgos de 7.3.3, Problemas #2 y #3) |
| Tareas | **T111 backend (bandeja alta certeza + `GET /tickets/queue/next`)**, T112 UI dashboard (turno 2), T113 landing (hecho), T114 pruebas (turno 3) |
| Contexto | Helpdesk (lee `triage_diagnoses` de Smart Triage en solo lectura) |
| Migración | Ninguna |

## 1. Origen

Evaluación heurística 7.3.3 con Andrea Azaña (analista de soporte):

- **Problema #2**: la Mesa de ayuda no ofrece un filtro rápido para los tickets de alta certeza listos para aprobar.
  Recomendación: pestaña «Alta certeza – listos para aprobar» con los tickets cuyo diagnóstico supera el umbral de
  D-04 y cita el manual, y el porcentaje de certeza como columna ordenable. Andrea aprobaría en un clic las
  respuestas con certeza superior al 85 % y cita exacta.
- **Problema #3**: no hay atajos de teclado para resolver en serie (A aprobar, E editar, L escalar, N siguiente).

## 2. Decisiones

| Id | Decisión |
|---|---|
| T111-1 | **Listo para aprobar** = el ticket tiene diagnóstico con `review_status = PENDING_REVIEW`, `outcome = ANSWERED` y al menos una fuente en `sources`. Por construcción del triaje (US11/US07), un `ANSWERED` ya superó el `similarity_threshold` de D-04 y, con `strict_grounding`, cita el manual. |
| T111-2 | **Certeza** = `best_score` del diagnóstico; la API la expone como `certainty_percent` (entero 0–100, `null` sin diagnóstico). |
| T111-3 | El umbral fino de Andrea (85 %) no es una regla fija: se pide con `min_certainty=0.85`. La UI lo ofrece como selector (Todas / ≥ 80 % / ≥ 85 % / ≥ 90 %). |
| T111-4 | `sort=certainty` ordena por certeza descendente (sin certeza al final) y desempata por SLA (D07). `sort=sla` (default) mantiene el orden por vencimiento. |
| T111-5 | `GET /tickets/queue/next` devuelve el **primer** ticket de la bandeja con los mismos filtros y orden, excluyendo `after` (el que se acaba de atender) y `remaining`. Tras aprobar, el ticket ya no está `PENDING_REVIEW`, así que la siguiente llamada nunca lo repite. |
| T111-6 | Helpdesk lee `triage_diagnoses` con una vista mínima (`sqlalchemy.table`) en el read model: no importa modelos de Smart Triage (misma regla ACL que `SqlAlchemyTriageContextReader`). |

## 3. API

### `GET /api/v1/tickets/queue` (parámetros nuevos)

| Parámetro | Tipo | Default | Descripción |
|---|---|---|---|
| `ready_to_approve` | bool | `false` | Solo «listos para aprobar» (T111-1) |
| `min_certainty` | float 0–1 | — | Certeza mínima (`best_score`) |
| `sort` | `sla` \| `certainty` | `sla` | Orden de la bandeja |

Cada elemento agrega `certainty_percent` (int o `null`) y `ready_to_approve` (bool).

### `GET /api/v1/tickets/queue/next` — `tickets:manage`

Parámetros: `after` (UUID opcional), `scope` (default `all`), `ready_to_approve`, `min_certainty`, `sort`,
`priority`. Respuesta:

```json
{"next": {"…TicketSummaryResponse…": ""}, "remaining": 3}
```

`{"next": null, "remaining": 0}` cuando ya no quedan tickets. Errores: 401, 403 (sin `tickets:manage`),
422 (`min_certainty` fuera de 0–1, `sort` desconocido, `after` no UUID).

## 4. Auditoría

Sin eventos nuevos: aprobar sigue siendo `POST /triage/diagnoses/{id}/review` (US15), que ya registra
`AiResolutionReviewed`.

## 5. Guía de interfaz (T112 · Mesa de ayuda W-06 y Espacio HITL W-07)

**Mesa de ayuda**

1. Nuevo filtro/pestaña **«Alta certeza, listos para aprobar»** →
   `GET /tickets/queue?scope=all&ready_to_approve=true&sort=certainty&min_certainty={{SelCertainty.selectedOptionValue}}`.
2. Columna **Certeza** = `certainty_percent` con color: verde ≥ 90 %, azul 70–89 %, ámbar < 70 % (paleta del
   Capítulo VI); celda vacía si `null`. Ordenable: al hacer clic usar `sort=certainty` (orden del servidor).
3. Icono "listo" (check) cuando `ready_to_approve = true`.

**Espacio HITL (detalle del diagnóstico)**

4. **Vista previa**: panel lateral con resumen, pasos y fuentes del diagnóstico (`GET /tickets/{ticket_id}/diagnosis`)
   para aprobar sin abrir otra página.
5. Botón **Aprobar y pasar al siguiente**: `POST /triage/diagnoses/{id}/review` con `decision=APPROVE`; si responde
   200 → `GET /tickets/queue/next?after={ticketId}&scope=all&ready_to_approve=true&sort=certainty` y abrir
   `next.id`; si `next` es `null`, `showAlert("No quedan tickets listos para aprobar", "success")` y volver a la
   Mesa de ayuda. Mostrar "Quedan {remaining}".
6. **Atajos de teclado** (Problema #3), activos cuando el foco no está en un campo de texto, mostrados como sugerencia
   junto a cada botón (`Aprobar (A)`, `Editar (E)`, `Escalar a L2 (L)`, `Siguiente (N)`):
   - `A` → Aprobar y pasar al siguiente · `E` → abrir edición · `L` → abrir drawer de escalamiento (US17) ·
   - `N` → `GET /tickets/queue/next?after=…` sin aprobar.
   - Orden de tabulación lógico en W-06 y W-07 (filtros → tabla → acciones).

## 6. Pruebas

- `tests/helpdesk/test_high_certainty_queue.py`: pestaña listos para aprobar (excluye aprobados, sin cita y sin
  evidencia), columna y orden por certeza con `null` al final, `min_certainty`, siguiente ticket con `after` y
  `remaining`, validaciones y permisos.
- **Turno 3 (T114, Ario):** escenarios BDD de US28 + `npx playwright test` en `tracehelp-landing`.
