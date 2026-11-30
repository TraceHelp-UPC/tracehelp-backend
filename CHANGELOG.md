# Changelog

Todos los cambios relevantes de `tracehelp-backend` se documentan en este archivo siguiendo [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [Semantic Versioning](https://semver.org/lang/es/).

## [2.0.0] - Sprint 2

### Added
- **IAM y Administración:**
  - Gestión de usuarios y grupos de especialidad L2 (`GET/POST /api/v1/users`, `PATCH /api/v1/users/{user_id}`, US09).
  - Configuración por workspace de parámetros RAG (`GET/PUT /api/v1/config/rag`, US07) y reglas de negocio/SLA (`GET/PUT /api/v1/config/business-rules`, US08).
  - Preferencias de notificación por usuario (`GET/PATCH /api/v1/users/me/notification-preferences`, US19).
- **Helpdesk:**
  - Flujo de autoservicio del colaborador (`POST /api/v1/tickets/{ticket_id}/self-service/accept` y `reject`, US12).
  - Asignación automática balanceada y liberación por inactividad (US16).
  - Escalamiento a L2 y devolución a L1 (`escalate`, `return-to-l1`, US17), más bandeja de especialistas L2 (`claim`, `DELETE claim`, `resolve-escalated`, US25).
  - Hilo de conversación por ticket (`GET/POST /api/v1/tickets/{ticket_id}/messages`, US26).
  - Calificación de 1–5 estrellas con cierre o reapertura automática (`POST /api/v1/tickets/{ticket_id}/rating`, US18).
  - Notificaciones in-app y correo (`GET /api/v1/notifications`, `PATCH /api/v1/notifications/{notification_id}/read`, US19).
- **Smart Triage / Cola de alta certeza:**
  - Cola de alta certeza y revisión en serie (`ready_to_approve`, `GET /api/v1/tickets/queue/next`, US28).
- **Analytics y Auditoría:**
  - Encadenamiento criptográfico SHA-256 en `analytics_audit_log` y exportación CSV/PDF (`GET /api/v1/audit/logs/export`, US21).
  - Detección y gestión de brechas de conocimiento (`knowledge-gaps`, `analyze`, `PATCH`, US22).
  - Tablero ejecutivo de métricas y ROI (`GET /api/v1/analytics/metrics`, US20/TS05).
  - Exportación CSV de tickets y reporte ejecutivo PDF (`GET /api/v1/analytics/exports/tickets.csv`, `metrics.pdf`, US23).
- **Infraestructura y Operación:**
  - Migraciones Alembic `0009` a `0017`.
  - Scheduler asíncrono (`shared_scheduler_jobs` con `SKIP LOCKED`) y jobs `heartbeat`, `release_inactive_tickets`, `auto_close_resolved_tickets` y `knowledge_gap_analysis` (TS09).
  - Script de datos históricos demo (`app/scripts/seed_demo_data.py`, T106) y smoke E2E (`app/scripts/smoke_e2e.py`, T115).
  - 9 suites BDD nuevas en `features/` (604 escenarios totales, 0 `@wip`).

### Changed
- Calibración de umbrales por defecto de grounding (`SIMILARITY_THRESHOLD=0.68`, `SELF_SERVICE_THRESHOLD=0.80`) y actualización del docstring de `app/smart_triage/domain/grounding.py`.

## [1.0.0] - Sprint 1

### Added
- Monolito modular inicial en FastAPI con 5 Bounded Contexts (`iam`, `helpdesk`, `knowledge`, `smart_triage`, `analytics`), PostgreSQL 16 + `pgvector` y migraciones `0001`–`0008`.
- Autenticación JWT + RBAC, manejo uniforme de errores RFC 7807, anonimización PII con sello HMAC, ingesta de manuales con `gemini-embedding-001`, triaje inteligente con Tesseract OCR + Gemini y bitácora de auditoría.
