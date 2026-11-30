"""Configuración central de la aplicación, leída desde variables de entorno (.env)."""
from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Aplicación
    app_name: str = "TraceHelp API"
    app_version: str = "2.0.0"
    environment: str = "development"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = ["*"]

    # Base de datos (PostgreSQL + pgvector)
    database_url: str = "postgresql+psycopg://tracehelp:tracehelp@localhost:5432/tracehelp"

    # Seguridad (JWT) - se usan en TS03
    jwt_secret_key: str = "dev-only-secret-cambiar-en-el-env-0123456789"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    # Inteligencia artificial (Google Gemini)
    gemini_api_key: str = ""
    llm_model: str = "gemini-3.5-flash-lite"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768

    # Ingesta de manuales en segundo plano (T23). Las pruebas lo desactivan para no lanzar hilos.
    ingestion_worker_enabled: bool = True
    ingestion_workers: int = 2

    # Triaje automático de tickets en segundo plano (T28). Las pruebas lo desactivan para no lanzar hilos.
    triage_worker_enabled: bool = True
    triage_workers: int = 1

    # Anonimización PII (T27): clave del sello HMAC y modelo de spaCy (vacío = solo expresiones regulares)
    pii_audit_secret: str = "dev-only-pii-secret-cambiar-en-el-env-0123456789"
    pii_spacy_model: str = "es_core_news_sm"

    # Recuperación y evaluación de evidencia (T30, calibrados en T33; sobrescribibles por workspace en T62).
    similarity_threshold: float = 0.68  # mínimo para usar un fragmento como fuente de la respuesta
    self_service_threshold: float = 0.80  # mínimo para proponer autoservicio al colaborador
    retrieval_top_k: int = 5  # fragmentos que se recuperan por consulta
    strict_grounding: bool = True  # exige al menos una cita válida para aceptar la respuesta de la IA

    # Reglas de negocio por defecto (US08, T66; sobrescribibles por workspace con PUT /config/business-rules)
    sla_critical_hours: int = 4
    sla_high_hours: int = 8
    sla_medium_hours: int = 24
    sla_low_hours: int = 72
    auto_assignment_enabled: bool = True  # US16, T72
    inactivity_release_minutes: int = 30  # US16, T73
    auto_close_resolved_hours: int = 72  # US18, T88

    # Supuestos del ROI estimado del dashboard (TS05/US20, T103); los mismos de la calculadora de la landing (US03)
    roi_cost_per_l1_ticket: float = 22.0
    roi_cost_per_self_service_ticket: float = 2.0
    roi_minutes_per_ticket: int = 20
    roi_currency: str = "USD"

    # Detección de brechas de conocimiento (US22, T100)
    knowledge_gap_window_days: int = 30  # ventana de alertas de baja confianza que se analiza
    knowledge_gap_min_occurrences: int = 3  # consultas sin evidencia del mismo tema para ser candidato

    # Scheduler de tareas periódicas (T60). Las pruebas lo desactivan. Un intervalo <= 0 apaga el job.
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30
    job_heartbeat_interval_seconds: int = 60
    job_release_inactive_tickets_interval_seconds: int = 300  # T73
    job_auto_close_resolved_tickets_interval_seconds: int = 3600  # T88
    job_knowledge_gap_analysis_interval_seconds: int = 86400  # T100

    # Notificaciones (US19, T91; D14: log por defecto o smtp; resend_api_key sin uso)
    resend_api_key: str = ""
    email_backend: str = "log"
    email_from: str = "TraceHelp <no-reply@example.com>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    portal_base_url: str = ""

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, value: str) -> str:
        """Neon y Render entregan URLs postgres:// o postgresql://; SQLAlchemy necesita el driver psycopg."""
        if value.startswith("postgres://"):
            value = "postgresql://" + value.removeprefix("postgres://")
        if value.startswith("postgresql://"):
            value = "postgresql+psycopg://" + value.removeprefix("postgresql://")
        return value

    @model_validator(mode="after")
    def validate_rag_defaults(self) -> "Settings":
        """Valida al arrancar que los valores RAG por defecto cumplan los rangos de US07 (T62)."""
        from app.iam.domain.exceptions import InvalidWorkspaceSettingsError
        from app.iam.domain.workspace_settings import RagSettings

        try:
            RagSettings(
                similarity_threshold=self.similarity_threshold,
                self_service_threshold=self.self_service_threshold,
                retrieval_top_k=self.retrieval_top_k,
                strict_grounding=self.strict_grounding,
            )
        except InvalidWorkspaceSettingsError as exc:
            raise ValueError(f"Configuración RAG por defecto no válida: {exc.detail}") from exc
        return self

    @model_validator(mode="after")
    def validate_business_rules_defaults(self) -> "Settings":
        """Valida al arrancar que las reglas de negocio por defecto sean coherentes (US08, T66)."""
        from app.iam.domain.business_rules import RULE_FIELDS, BusinessRules
        from app.iam.domain.exceptions import InvalidWorkspaceSettingsError

        try:
            BusinessRules(**{name: getattr(self, name) for name in RULE_FIELDS})
        except InvalidWorkspaceSettingsError as exc:
            raise ValueError(f"Reglas de negocio por defecto no válidas: {exc.detail}") from exc
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
