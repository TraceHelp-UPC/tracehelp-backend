# US22 · Monitoreo de alucinaciones y brechas de conocimiento — contrato de diseño

| Campo | Valor |
|---|---|
| Historia | US22 Monitoreo de Alucinaciones y Nivel de Confianza (EP05) |
| Tareas | **T100 backend (detección de brechas, job, migración 0016)**, T101 UI (D-03 Pestaña 2, turno 2), T102 BDD (turno 3) |
| Contexto | Analytics (`app/analytics`) |
| Migración | **0016** `analytics_knowledge_gaps` (revisa 0015) |

## 1. Alcance

El Líder de TI ve qué **temas** generan consultas que el motor RAG no pudo fundamentar con los manuales, para decidir
qué documentación crear o actualizar.

- Escenario 1: se agrupan las consultas no resueltas por tema y se identifican los de mayor necesidad.
- Escenario 2: el nuevo umbral se aplica a futuros procesos RAG → ya cubierto por `PUT /config/rag` (US07, T63);
  el listado muestra el `similarity_threshold` vigente para enlazar al panel D-04.
- Escenario 3: el análisis periódico marca como **candidato** el tema con múltiples consultas no resueltas.

## 2. Decisiones

| Id | Decisión |
|---|---|
| T100-1 | **Alerta** = ticket con `LowConfidenceAlertRaised` en la bitácora **o** diagnóstico con `confidence_level = LOW_CONFIDENCE`. Una alerta por ticket (se toma el peor `best_score` y la fecha más reciente). Las búsquedas sin ticket no se agrupan. |
| T100-2 | **Tema** determinístico y sin IA: `categoría del ticket` + `palabra clave`. La palabra clave es el `affected_module` normalizado (minúsculas, sin tildes) o, si falta, el primer término significativo del asunto (se descartan artículos, verbos y palabras genéricas como "error", "problema", "no puedo"). `topic_key = "red/vpn\|vpn corporativa"`. |
| T100-3 | Ventana `KNOWLEDGE_GAP_WINDOW_DAYS = 30`; candidato con `KNOWLEDGE_GAP_MIN_OCCURRENCES = 3` alertas del mismo tema. |
| T100-4 | Job diario `knowledge_gap_analysis` (`JOB_KNOWLEDGE_GAP_ANALYSIS_INTERVAL_SECONDS = 86400`, nombre reservado en TS09) para todos los workspaces activos; también a demanda con `POST /analytics/knowledge-gaps/analyze`. Un workspace que falla no detiene a los demás. |
| T100-5 | Upsert por `(workspace_id, topic_key)`. Un tema sin alertas en la ventana queda con 0 ocurrencias y deja de ser candidato (no se borra: se conserva el historial y su estado). |
| T100-6 | Estados `OPEN` / `DOCUMENTED` / `DISMISSED` (`PATCH`, permiso `kb:write`). Si aparece una alerta posterior al cambio de estado, el siguiente análisis lo **reabre** (`OPEN`, nota "Reabierto…"). |
| T100-7 | Cada tema que pasa a candidato (o se reabre como candidato) registra **`KnowledgeGapDetected`** en la bitácora. Reanalizar sin cambios no audita de nuevo. |
| T100-8 | Muestra de hasta 5 tickets por tema (código, asunto, puntaje, fecha). Nunca la descripción del ticket. |

## 3. Modelo

`analytics_knowledge_gaps`: `id`, `workspace_id` (FK, CASCADE), `topic_key` (único por workspace), `category`,
`keyword`, `label`, `occurrences`, `avg_best_score`, `min_best_score`, `sample_tickets` (JSONB), `first_seen_at`,
`last_seen_at`, `is_candidate`, `status` (CHECK), `status_note`, `status_changed_at`, `status_changed_by` (FK SET NULL),
`analyzed_at`, `created_at`. Índice `(workspace_id, is_candidate, occurrences)`.

Dominio: `app/analytics/domain/knowledge_gap.py` (`KnowledgeGapDomainService`, `KnowledgeGap`, `TopicGroup`,
`LowConfidenceAlert`). Puerto ACL `ILowConfidenceAlertReader` → `SqlAlchemyLowConfidenceAlertReader`.

## 4. API

| Método y ruta | Permiso | Descripción |
|---|---|---|
| `GET /api/v1/analytics/knowledge-gaps` | `analytics:read` | Paginado. Filtros `status`, `only_candidates`, `include_inactive` (por defecto solo temas con ocurrencias > 0). Orden: candidatos, más ocurrencias, peor puntaje promedio. Metadatos: `analyzed_at`, `window_days`, `min_occurrences`, `similarity_threshold`. |
| `POST /api/v1/analytics/knowledge-gaps/analyze` | `analytics:read` | Ejecuta el análisis del workspace y devuelve `total_alerts`, `topics`, `candidates`, `new_candidates`. |
| `PATCH /api/v1/analytics/knowledge-gaps/{gap_id}` | `kb:write` | `{"status": "DOCUMENTED", "note": "Manual VPN v3"}`. 404 `knowledge-gap-not-found`; 422 estado inválido o nota > 500. |

Elemento del listado:

```json
{
  "id": "…", "topic_key": "red/vpn|vpn corporativa", "label": "Red/VPN · VPN corporativa",
  "category": "Red/VPN", "keyword": "vpn corporativa", "occurrences": 4,
  "avg_best_score": 0.42, "min_best_score": 0.35, "is_candidate": true,
  "status": "OPEN", "status_note": null, "status_changed_at": null, "status_changed_by_name": null,
  "first_seen_at": "…", "last_seen_at": "…", "analyzed_at": "…",
  "sample_tickets": [{"ticket_id": "…", "code": "TK-0042", "title": "VPN error 812", "best_score": 0.35, "occurred_at": "…"}]
}
```

## 5. Configuración

`.env`: `KNOWLEDGE_GAP_WINDOW_DAYS=30`, `KNOWLEDGE_GAP_MIN_OCCURRENCES=3`,
`JOB_KNOWLEDGE_GAP_ANALYSIS_INTERVAL_SECONDS=86400` (≤ 0 apaga el job).

## 6. Guía de interfaz (D-03 Auditoría y Brechas · Pestaña 2 Detección de brechas, T101)

1. **Cabecera**: "Último análisis: {analyzed_at}" (o "Aún no se ha ejecutado"), "Ventana: {window_days} días",
   "Candidato desde {min_occurrences} consultas", "Umbral RAG vigente: {similarity_threshold}" con enlace a D-04.
   Botón **Analizar ahora** → `POST /analytics/knowledge-gaps/analyze`; al terminar
   `showAlert("Se encontraron {candidates} temas candidatos ({new_candidates} nuevos)", "success")` y refrescar.
2. **Filtros**: `Select` Estado (Todos/OPEN/DOCUMENTED/DISMISSED), `Switch` "Solo candidatos".
3. **Tabla** (`GET /analytics/knowledge-gaps?page&size=20&...`): Tema (`label`), Consultas (`occurrences`),
   Similitud promedio (`avg_best_score` como %), Última consulta (`last_seen_at`), Estado (badge), Candidato (icono).
   Resaltar en ámbar las filas `is_candidate = true` con `status = OPEN`.
4. **Panel de detalle** de la fila seleccionada: lista `sample_tickets` (código + asunto + % similitud, con enlace al
   trace del ticket de la Pestaña 1) y botones **Marcar como documentado** / **Descartar** / **Reabrir** →
   `PATCH /analytics/knowledge-gaps/{id}` con `TextArea` de nota opcional (máx. 500).
5. Gráfico de barras opcional: top 5 temas por `occurrences`.

## 7. Pruebas

- `tests/analytics/test_knowledge_gaps.py`: normalización y palabra clave, agrupación (deduplicación, candidatos,
  orden, etiquetas), ciclo de vida del agregado (detección única, inactivo, reapertura), API (análisis, listado,
  filtros, auditoría única, `DOCUMENTED` y reapertura, permisos y validaciones), job del scheduler y migración 0016.
- `tests/test_health.py` y `tests/shared/test_scheduler_validation.py`: el job queda registrado por defecto.
- **Turno 3 (T102, Ario):** feature BDD de US22 (agrupación, candidato por repetición, umbral vigente).
