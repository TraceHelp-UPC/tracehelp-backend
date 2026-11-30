# US08 · Configuración de reglas de negocio y SLA — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US08 Configuración de Reglas de Negocio (EP02) |
| Tareas | **T66 backend (reglas, SLA, migración 0015)**, T67 UI (panel derecho de D-04, turno 2), T68 BDD (turno 3) |
| Contextos | IAM (dueño de la configuración) y Helpdesk (consume SLA, asignación, inactividad y cierre) |
| Migración | **0015** `iam_workspace_settings`: columnas de reglas + `rules_updated_at/by` (revisa 0014) |

## 1. Alcance

El Líder de TI configura, por workspace, las políticas que adaptan el procesamiento de incidentes:

| Regla | Campo | Rango | Default | La usa |
|---|---|---|---|---|
| SLA de resolución CRITICAL | `sla_hours.CRITICAL` | 1–720 h | 4 | Bandeja (D07), métricas (TS05) |
| SLA HIGH | `sla_hours.HIGH` | 1–720 h | 8 | ídem |
| SLA MEDIUM | `sla_hours.MEDIUM` | 1–720 h | 24 | ídem |
| SLA LOW | `sla_hours.LOW` | 1–720 h | 72 | ídem |
| Asignación automática por carga | `auto_assignment_enabled` | bool | true | US16 / T72 |
| Inactividad antes de liberar | `inactivity_release_minutes` | 5–1440 min | 30 | US16 / T73 |
| Cierre automático de resueltos | `auto_close_resolved_hours` | 1–720 h | 72 | US18 / T88 |

Coherencia: `CRITICAL ≤ HIGH ≤ MEDIUM ≤ LOW` (US08 escenario 2: una regla con parámetros inválidos se rechaza).

## 2. Decisiones

| Id | Decisión |
|---|---|
| D07 | La bandeja (`GET /tickets/queue`, todas las pestañas) se ordena por **vencimiento SLA**: `due_at = created_at + horas SLA de la prioridad`, ascendente; desempata prioridad, antigüedad y número. Un HIGH registrado hace 6 h (vence en 2 h) va antes que un CRITICAL de hace 1 h (vence en 3 h). |
| T66-1 | Las reglas viven en el agregado `WorkspaceSettings` de IAM, igual que RAG (US07): columnas nullable, `None` = hereda el default de `app/core/config.py` (variables `SLA_*_HOURS`, `AUTO_ASSIGNMENT_ENABLED`, `INACTIVITY_RELEASE_MINUTES`, `AUTO_CLOSE_RESOLVED_HOURS`, validadas al arrancar). |
| T66-2 | Metadatos propios `rules_updated_at/by`: guardar reglas no altera el "última modificación" del panel RAG y viceversa. |
| T66-3 | `PUT` es reemplazo completo (todos los campos obligatorios, sin campos extra). Sin cambios efectivos → 200 sin auditar. Con cambios → `ConfigurationChanged` con `section="business_rules"` y `{campo: {old, new}}`. |
| T66-4 | Caché en memoria compartida con RAG (TTL 60 s) invalidada **después** del commit (D26). Si la lectura falla, Helpdesk usa los defaults (nunca se cae la bandeja ni un job). |
| T66-5 | Estado SLA: activo → `ON_TRACK`, `AT_RISK` (≥ 75 % del plazo consumido) o `BREACHED`; resuelto/cerrado → `MET` o `MISSED` según `resolved_at`. El reloj corre desde `created_at` y usa la prioridad actual. |
| T66-6 | IAM no importa Helpdesk: las prioridades se nombran por su texto. Helpdesk lee las reglas por el puerto ACL `IBusinessRulesProvider` (`IamBusinessRulesProvider`), que también usarán T72, T73 y T88. |

## 3. Modelo y persistencia

- `app/iam/domain/business_rules.py`: `BusinessRules` (value object completo y coherente), rangos y `RULE_FIELDS`.
- `WorkspaceSettings`: 7 campos nullable + `rules_updated_at`, `rules_updated_by`; `effective_rules()`,
  `update_rules()`, `is_rules_default`.
- Migración 0015: columnas `SMALLINT`/`BOOLEAN` nullable, FK `rules_updated_by → iam_users (SET NULL)` y CHECK
  `sla_hours_range`, `sla_hours_by_priority`, `inactivity_release_minutes_range`, `auto_close_resolved_hours_range`.
- `app/helpdesk/domain/sla.py`: `SlaPolicy`, `SlaStatus`, `SlaEvaluation`.

## 4. API

### `GET /api/v1/config/business-rules` — `analytics:read`

```json
{
  "sla_hours": {"CRITICAL": 4, "HIGH": 8, "MEDIUM": 24, "LOW": 72},
  "auto_assignment_enabled": true,
  "inactivity_release_minutes": 30,
  "auto_close_resolved_hours": 72,
  "is_default": true,
  "updated_at": null, "updated_by": null, "updated_by_name": null,
  "defaults": { "...mismos campos...": "" },
  "limits": {
    "sla_hours": {"min": 1, "max": 720},
    "sla_order": "CRITICAL <= HIGH <= MEDIUM <= LOW",
    "sla_at_risk_ratio": 0.75,
    "inactivity_release_minutes": {"min": 5, "max": 1440},
    "auto_close_resolved_hours": {"min": 1, "max": 720}
  }
}
```

### `PUT /api/v1/config/business-rules` — `config:write`

Cuerpo: `sla_hours` (4 enteros estrictos), `auto_assignment_enabled` (bool estricto), `inactivity_release_minutes`,
`auto_close_resolved_hours`. Respuesta igual al GET. Errores: 401, 403 `forbidden`, 422 `validation-error` con
`errors[].field` (`sla_hours` para el orden, `sla_hours.CRITICAL` para rangos, etc.).

### Bandeja y detalle (Helpdesk)

`TicketSummaryResponse.sla` y `TicketDetailResponse.sla`:
`{"hours": 8, "due_at": "2026-11-27T21:00:00Z", "status": "AT_RISK", "remaining_minutes": 95}`
(`remaining_minutes` negativo si venció; `null` si está resuelto o cerrado).

## 5. Impacto en pruebas existentes

- `features/helpdesk/analyst_queue.feature`, escenario de orden de la pestaña `unassigned`: nuevo orden por SLA
  (VPN error 809 → ERP caído → Outlook → Impresora), con el cálculo explicado en el comentario del escenario (D07).

## 6. Guía de interfaz (D-04 Parámetros RAG · panel derecho "Políticas de SLA y Asignación", T67)

1. Al abrir la página: `GET /config/business-rules` (`GetRules`). Usar `limits` para `min/max` de los inputs.
2. **SLA por prioridad**: 4 `NumberInput` (horas) con etiqueta y color de la prioridad. Validación en cliente:
   `CRITICAL <= HIGH <= MEDIUM <= LOW`; si no se cumple, deshabilitar Guardar y mostrar el texto de
   `limits.sla_order`. Mostrar debajo "Un ticket pasa a En riesgo al consumir el 75 % del plazo".
3. **Asignación**: `Switch` "Asignación automática por carga de trabajo" (`auto_assignment_enabled`) y
   `NumberInput` "Liberar tickets tras N minutos sin actividad del analista" (`inactivity_release_minutes`).
4. **Cierre**: `NumberInput` "Cerrar automáticamente los tickets resueltos tras N horas sin confirmación"
   (`auto_close_resolved_hours`).
5. Botones **Guardar** → `PUT /config/business-rules` con el cuerpo completo; **Restablecer valores por defecto**
   → llenar el formulario con `GetRules.data.defaults` (y luego Guardar).
6. Pie: "Última modificación: {updated_at} por {updated_by_name}" o "Usando valores por defecto" si `is_default`.
7. Errores 422: `showAlert(PutRules.data.detail, "error")`; 403 (rol sin `config:write`): formulario en solo
   lectura.
8. En la Mesa de ayuda (W-06), la columna **SLA** usa `sla.status` (verde ON_TRACK, ámbar AT_RISK, rojo BREACHED)
   y `sla.remaining_minutes` ("vence en 1 h 35 min" / "vencido hace 20 min"); la tabla ya llega ordenada.

## 7. Pruebas

- `tests/iam/test_business_rules.py`: value object, agregado (cambios efectivos, auditoría, aislamiento de RAG),
  caché, lector con fallback, evaluación SLA por estado, API (defaults, guardado, auditoría, 422 por campo,
  permisos), orden de la bandeja con SLA personalizados y restricciones de la migración 0015.
- **Turno 3 (T68, Ario):** feature BDD de US08 con los 3 escenarios de la historia y el orden SLA en la bandeja.
