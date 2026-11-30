"""Smoke test end-to-end contra una instancia activa de TraceHelp API (T115).

Valida los flujos clave del Sprint 2 sobre un servidor en ejecución (local o producción):
1. Login de los 4 roles demo (COLLABORATOR, ANALYST_L1, SPECIALIST_L2, IT_LEADER) y /auth/me.
2. Métricas ejecutivas, reglas de negocio y análisis de brechas de conocimiento.
3. Exportaciones (audit CSV/PDF, tickets.csv, metrics.pdf y caso 404 sin datos).
4. Cola de alta certeza (`ready_to_approve=true` y `/tickets/queue/next`).
5. Ciclo de escalamiento L2 (`escalate` -> `claim` -> `resolve-escalated`).
6. Calificación de 1-5 estrellas (`rating`) sobre el ticket resuelto.

Uso:
    python -m app.scripts.smoke_e2e --base-url http://localhost:8000
"""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass

import httpx

DEMO_USERS = {
    "COLLABORATOR": "colaborador@demo.tracehelp.pe",
    "ANALYST_L1": "analista@demo.tracehelp.pe",
    "SPECIALIST_L2": "especialista@demo.tracehelp.pe",
    "IT_LEADER": "lider@demo.tracehelp.pe",
}


@dataclass
class SmokeContext:
    client: httpx.Client
    tokens: dict[str, str]

    def headers(self, role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[role]}"}


def _assert(cond: bool, message: str) -> None:
    if not cond:
        raise AssertionError(message)


def _login_all(client: httpx.Client, password: str) -> dict[str, str]:
    tokens: dict[str, str] = {}
    for role, email in DEMO_USERS.items():
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        _assert(resp.status_code == 200, f"Login {role} ({email}) falló: {resp.status_code} {resp.text}")
        token = resp.json().get("access_token")
        _assert(bool(token), f"Login {role} no devolvió access_token")
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        _assert(me.status_code == 200 and me.json().get("role") == role, f"/auth/me {role} falló: {me.text}")
        tokens[role] = token
    print("[OK] 1. Login y /auth/me de los 4 roles demo")
    return tokens


def _check_analytics_and_rules(ctx: SmokeContext) -> None:
    hdrs = ctx.headers("IT_LEADER")
    metrics = ctx.client.get("/api/v1/analytics/metrics", headers=hdrs)
    _assert(metrics.status_code == 200, f"GET /analytics/metrics: {metrics.status_code} {metrics.text}")
    _assert(metrics.json().get("has_data") is True, "metrics.has_data debe ser True")

    rules = ctx.client.get("/api/v1/config/business-rules", headers=hdrs)
    _assert(rules.status_code == 200, f"GET /config/business-rules: {rules.status_code} {rules.text}")
    _assert("sla_hours" in rules.json(), "business-rules no incluye sla_hours")

    gaps = ctx.client.post("/api/v1/analytics/knowledge-gaps/analyze", headers=hdrs)
    _assert(gaps.status_code == 200, f"POST /analytics/knowledge-gaps/analyze: {gaps.status_code} {gaps.text}")
    _assert("total_alerts" in gaps.json(), "knowledge-gaps/analyze no incluye total_alerts")
    print("[OK] 2. Métricas, reglas de negocio y análisis de brechas")


def _check_exports(ctx: SmokeContext) -> None:
    hdrs = ctx.headers("IT_LEADER")
    audit_csv = ctx.client.get("/api/v1/audit/logs/export?format=csv", headers=hdrs)
    _assert(audit_csv.status_code == 200 and len(audit_csv.content) > 0, f"audit CSV: {audit_csv.status_code}")

    audit_pdf = ctx.client.get("/api/v1/audit/logs/export?format=pdf", headers=hdrs)
    _assert(audit_pdf.status_code == 200 and audit_pdf.content.startswith(b"%PDF"), f"audit PDF: {audit_pdf.status_code}")

    tickets_csv = ctx.client.get("/api/v1/analytics/exports/tickets.csv", headers=hdrs)
    _assert(tickets_csv.status_code == 200 and len(tickets_csv.content) > 0, f"tickets.csv: {tickets_csv.status_code}")

    metrics_pdf = ctx.client.get("/api/v1/analytics/exports/metrics.pdf", headers=hdrs)
    _assert(
        metrics_pdf.status_code == 200 and metrics_pdf.content.startswith(b"%PDF"),
        f"metrics.pdf: {metrics_pdf.status_code}",
    )

    no_data = ctx.client.get(
        "/api/v1/analytics/exports/metrics.pdf?start_date=2099-01-01&end_date=2099-01-02",
        headers=hdrs,
    )
    _assert(no_data.status_code == 404, f"metrics.pdf sin datos debía devolver 404, devolvió {no_data.status_code}")
    print("[OK] 3. Exportaciones CSV/PDF y validación 404 sin datos")


def _check_high_certainty_queue(ctx: SmokeContext) -> None:
    hdrs = ctx.headers("ANALYST_L1")
    ready = ctx.client.get("/api/v1/tickets/queue?ready_to_approve=true", headers=hdrs)
    _assert(ready.status_code == 200 and isinstance(ready.json().get("items"), list), f"ready_to_approve: {ready.text}")

    nxt = ctx.client.get("/api/v1/tickets/queue/next?ready_to_approve=true", headers=hdrs)
    _assert(nxt.status_code == 200 and "next" in nxt.json(), f"queue/next: {nxt.status_code} {nxt.text}")
    print("[OK] 4. Cola ready_to_approve y /tickets/queue/next")


def _ensure_assigned_l1(ctx: SmokeContext, ticket_id: str) -> None:
    collab_hdrs = ctx.headers("COLLABORATOR")
    analyst_hdrs = ctx.headers("ANALYST_L1")
    for _ in range(40):
        detail = ctx.client.get(f"/api/v1/tickets/{ticket_id}", headers=collab_hdrs)
        _assert(detail.status_code == 200, f"GET ticket {ticket_id}: {detail.status_code}")
        status_val = detail.json().get("status")
        if status_val == "ASSIGNED_L1":
            return
        if status_val in {"PENDING_ASSIGNMENT", "SELF_SERVICE_PROPOSED"}:
            take = ctx.client.post(
                f"/api/v1/tickets/{ticket_id}/status",
                headers=analyst_hdrs,
                json={"status": "ASSIGNED_L1", "reason": "Tomado para smoke E2E"},
            )
            if take.status_code == 200:
                return
        time.sleep(0.5)
    raise AssertionError(f"El ticket {ticket_id} no alcanzó ASSIGNED_L1 a tiempo")


def _check_escalated_and_rating(ctx: SmokeContext) -> None:
    created = ctx.client.post(
        "/api/v1/tickets",
        headers=ctx.headers("COLLABORATOR"),
        data={
            "title": "Smoke E2E: fallo de conectividad L2",
            "description": "Ticket temporal de verificación automática E2E para escalamiento L2 y calificación.",
            "impact_level": "LOW",
            "affected_module": "Redes",
        },
    )
    _assert(created.status_code == 201, f"POST /tickets: {created.status_code} {created.text}")
    ticket_id = created.json()["id"]

    _ensure_assigned_l1(ctx, ticket_id)

    escalated = ctx.client.post(
        f"/api/v1/tickets/{ticket_id}/escalate",
        headers=ctx.headers("ANALYST_L1"),
        json={"specialist_group": "INFRAESTRUCTURA", "reason": "Validación smoke E2E"},
    )
    _assert(escalated.status_code == 200 and escalated.json()["status"] == "ESCALATED_L2", f"escalate: {escalated.text}")

    claimed = ctx.client.post(f"/api/v1/tickets/{ticket_id}/claim", headers=ctx.headers("SPECIALIST_L2"))
    _assert(claimed.status_code == 200, f"claim: {claimed.status_code} {claimed.text}")

    resolved = ctx.client.post(
        f"/api/v1/tickets/{ticket_id}/resolve-escalated",
        headers=ctx.headers("SPECIALIST_L2"),
        json={"solution": "Resuelto por especialista L2 durante verificación smoke E2E."},
    )
    _assert(resolved.status_code == 200 and resolved.json()["status"] == "RESOLVED", f"resolve-escalated: {resolved.text}")
    print("[OK] 5. Flujo escalado -> claim -> resolve-escalated")

    rated = ctx.client.post(
        f"/api/v1/tickets/{ticket_id}/rating",
        headers=ctx.headers("COLLABORATOR"),
        json={"stars": 5, "comment": "Verificación smoke E2E exitosa."},
    )
    _assert(rated.status_code == 200 and rated.json()["ticket"]["status"] == "CLOSED", f"rating: {rated.text}")
    print("[OK] 6. Calificación 5 estrellas -> ticket CLOSED")


def run_smoke(base_url: str, password: str) -> None:
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=30.0) as client:
        health = client.get("/health")
        _assert(health.status_code == 200, f"GET /health falló: {health.status_code} {health.text}")
        tokens = _login_all(client, password)
        ctx = SmokeContext(client=client, tokens=tokens)
        _check_analytics_and_rules(ctx)
        _check_exports(ctx)
        _check_high_certainty_queue(ctx)
        _check_escalated_and_rating(ctx)
    print("\nSMOKE E2E PASSED (6/6 checks)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke E2E TraceHelp Sprint 2 (T115)")
    parser.add_argument("--base-url", default="http://localhost:8000", help="URL base de la API")
    parser.add_argument("--password", default="TraceHelp2026", help="Contraseña de los usuarios demo")
    args = parser.parse_args()
    try:
        run_smoke(args.base_url, args.password)
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
