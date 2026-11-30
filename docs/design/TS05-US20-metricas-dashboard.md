# TS05 / US20 · Métricas consolidadas y dashboard ejecutivo — contrato de diseño

| Campo | Valor |
|---|---|
| Historias | TS05 Endpoint RESTful para Extracción de Métricas Consolidadas (EP06) · US20 Dashboard Ejecutivo de Tiempos de Resolución y MTTR (EP05) |
| Tareas | **T103 backend (`GET /api/v1/analytics/metrics`)**, T105 UI D-01 (turno 2), T104/T107 BDD (turno 3) |
| Contexto | Analytics (lee Helpdesk e IAM por el puerto ACL `IHelpdeskMetricsReader`) |
| Migración | Ninguna |

## 1. Criterios de aceptación cubiertos

- TS05-1: rango válido → **200** con las métricas. TS05-2: fecha inicial > final → **400** `invalid-date-range`.
  TS05-3: token sin permisos ejecutivos → **403** (`analytics:read`, solo `IT_LEADER`).
- US20-1: MTTR, FCR, tasa de deflexión, volumen y ahorro estimado (ROI) del periodo.
- US20-2: filtro por **departamento** (del colaborador que reportó).
- US20-3: periodo sin información → 200 con `has_data = false` y `message`.

## 2. Definiciones de los indicadores

| KPI | Definición |
|---|---|
| `total_tickets` (volumen) | Tickets **registrados** en el periodo |
| `resolved_tickets` | Tickets con `resolved_at` en el periodo (base de MTTR, FCR, deflexión y SLA) |
| `open_tickets` | Tickets del volumen que siguen activos |
| `mttr_hours` | Promedio de `resolved_at − created_at` de los resueltos (horas, 2 decimales) |
| `deflection_rate` | Resueltos por autoservicio (`current_tier = SELF_SERVICE`) / resueltos |
| `fcr_rate` | Resueltos por soporte **sin escalar a L2 y sin reapertura** / resueltos por soporte (sin autoservicio) |
| `escalation_rate` | Tickets del volumen que pasaron por L2 / volumen |
| `reopen_rate` | Tickets del volumen reabiertos al menos una vez / volumen |
| `sla_compliance_rate` | Resueltos con `resolved_at − created_at ≤ SLA(prioridad)` del workspace (US08) / resueltos |
| `csat_average` / `csat_responses` / `satisfaction_rate` | Promedio de estrellas, cantidad y % con 4–5 estrellas de las calificaciones registradas en el periodo (US18) |
| `roi.deflected_tickets` | = resueltos por autoservicio |
| `roi.estimated_savings` | desviados × (`cost_per_l1_ticket` − `cost_per_self_service_ticket`) |
| `roi.hours_saved` | desviados × `minutes_per_ticket` / 60 |

Tasas en % (0–100, un decimal); `null` si el denominador es 0. Supuestos de ROI = los de la calculadora de la landing
(US03, Capítulo V `RoiEstimation`): US$22 por ticket L1, US$2 por autoservicio, 20 minutos por ticket. Se configuran
con `ROI_COST_PER_L1_TICKET`, `ROI_COST_PER_SELF_SERVICE_TICKET`, `ROI_MINUTES_PER_TICKET`, `ROI_CURRENCY`.

## 3. Decisiones

| Id | Decisión |
|---|---|
| T103-1 | Fechas `start_date`/`end_date` (`AAAA-MM-DD`, UTC, inclusivas). Sin fechas: últimos 30 días hasta hoy; con una sola, se completa a 30 días. Máximo 366 días (400). |
| T103-2 | El cálculo vive en el dominio (`PerformanceMetricsCalculator`, `DateRange`) sobre hechos mínimos de tickets (sin textos libres); el adaptador SQL solo lee. Así el PDF de US23 usa exactamente las mismas cifras. |
| T103-3 | `department` compara sin distinguir mayúsculas contra `iam_users.department` del reportante. `available_departments` lista los departamentos de los colaboradores del workspace para llenar el filtro. |
| T103-4 | Sin tickets en el periodo → 200 + `has_data=false` + `message` (el dashboard muestra el estado vacío). Las exportaciones de US23, en cambio, responden 404 `no-data`. |

## 4. API

`GET /api/v1/analytics/metrics?start_date=2026-11-01&end_date=2026-11-30&department=Finanzas`

```json
{
  "period": {"start_date": "2026-11-01", "end_date": "2026-11-30", "days": 30},
  "department": "Finanzas",
  "has_data": true,
  "message": null,
  "kpis": {
    "total_tickets": 72, "resolved_tickets": 60, "open_tickets": 9, "mttr_hours": 6.4,
    "fcr_rate": 78.6, "deflection_rate": 30.0, "escalation_rate": 12.5, "reopen_rate": 4.2,
    "sla_compliance_rate": 88.3, "csat_average": 4.3, "csat_responses": 41, "satisfaction_rate": 82.9
  },
  "roi": {"deflected_tickets": 18, "hours_saved": 6.0, "estimated_savings": 360.0, "currency": "USD",
          "assumptions": {"cost_per_l1_ticket": 22.0, "cost_per_self_service_ticket": 2.0, "minutes_per_ticket": 20}},
  "breakdown": {"by_status": [{"key": "CLOSED", "count": 50}], "by_priority": [], "by_category": [], "by_department": []},
  "trend": [{"date": "2026-11-01", "created": 3, "resolved": 2}],
  "available_departments": ["Finanzas", "Operaciones", "Ventas"],
  "generated_at": "2026-11-27T15:00:00Z"
}
```

Errores: 400 `invalid-date-range` · 401 · 403 `forbidden` · 422 `validation-error` (formato de fecha).

## 5. Guía de interfaz (D-01 Dashboard ejecutivo, T105)

1. **Filtros** (barra superior): `DateRangePicker` Periodo (por defecto últimos 30 días) y `Select` Departamento
   (`Todos` + `GetMetrics.data.available_departments`). Al cambiar, ejecutar `GetMetrics`
   (`/analytics/metrics?start_date={{...}}&end_date={{...}}&department={{Sel.selectedOptionValue || ''}}`).
   Validar en cliente que inicio ≤ fin; si el servidor responde 400 mostrar `GetMetrics.data.detail`.
2. **Estado vacío**: si `has_data == false`, ocultar gráficos y mostrar `message`.
3. **Tarjetas KPI** (fila 1): Volumen (`total_tickets`), MTTR (`mttr_hours` h), FCR (%), Deflexión (%),
   Cumplimiento SLA (%), CSAT (`csat_average` ★ y `csat_responses` respuestas). Mostrar "—" cuando el valor es `null`.
4. **ROI** (tarjeta destacada): "Ahorro estimado {currency} {estimated_savings}" y "{hours_saved} h liberadas",
   con tooltip de `assumptions`.
5. **Gráficos**: línea de `trend` (creados vs resueltos por día); barras de `by_category` y `by_priority`; dona de
   `by_status`; barras de `by_department` (solo si no hay filtro de departamento).
6. **Exportar** (US23, T109): botones CSV y PDF con los mismos filtros (ver `US23-exportacion-reportes.md` §5).

## 6. Pruebas

- `tests/analytics/test_metrics.py`: `DateRange` (orden, máximo y defaults), cálculo de cada KPI con valores
  conocidos, periodo sin datos, API completa, filtro por departamento, validaciones 400/422 y permisos 401/403.
- **Turno 3 (T104 TS05, T107 US20, Ario):** escenarios BDD de ambos contratos.
