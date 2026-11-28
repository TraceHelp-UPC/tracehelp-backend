"""Crea el workspace de demostración, un usuario por rol (T04) y el historial de 72 tickets (T106).

Es idempotente: si el workspace, algún usuario o algún ticket demo-seed-NNN ya existe, no lo duplica.

Uso:
    docker compose exec api python -m app.scripts.seed_demo_data
    docker compose exec api python -m app.scripts.seed_demo_data --password "OtraClave123"
    docker compose exec api python -m app.scripts.seed_demo_data --no-history   # solo workspace y usuarios
"""
import argparse
import uuid
from contextlib import nullcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.iam.domain.enums import RoleName
from app.iam.domain.user import User
from app.iam.domain.value_objects import EmailAddress, PlainPassword
from app.iam.infrastructure.persistence.models import WorkspaceModel
from app.iam.infrastructure.persistence.user_repository import SqlAlchemyUserRepository
from app.iam.infrastructure.security.bcrypt_password_hasher import BcryptPasswordHasher
from app.scripts.demo_ticket_history import DemoPeople, seed_ticket_history
from app.shared.domain.specialist_group import SpecialistGroup

WORKSPACE = {"name": "Empresa Demo S.A.C.", "subdomain": "demo"}
DEFAULT_PASSWORD = "TraceHelp2026"

USERS = [
    ("Carlos Mendoza", "colaborador@demo.tracehelp.pe", RoleName.COLLABORATOR, "Finanzas"),
    ("Karim Ramírez", "analista@demo.tracehelp.pe", RoleName.ANALYST_L1, "Mesa de Ayuda"),
    ("Carlos Reátegui", "especialista@demo.tracehelp.pe", RoleName.SPECIALIST_L2, "Infraestructura"),
    ("Roberto Pérez", "lider@demo.tracehelp.pe", RoleName.IT_LEADER, "Gerencia de TI"),
    # T106: más colaboradores (filtro por departamento del dashboard) y un segundo analista (asignación por carga)
    ("Lucía Torres", "colaborador.ventas@demo.tracehelp.pe", RoleName.COLLABORATOR, "Ventas"),
    ("Jorge Salas", "colaborador.operaciones@demo.tracehelp.pe", RoleName.COLLABORATOR, "Operaciones"),
    ("Mariana Quispe", "colaborador.rrhh@demo.tracehelp.pe", RoleName.COLLABORATOR, "Recursos Humanos"),
    ("Diego Paredes", "analista2@demo.tracehelp.pe", RoleName.ANALYST_L1, "Mesa de Ayuda"),
]

# Grupo del especialista demo (D15): paso idempotente que nunca pisa un grupo ya asignado
DEMO_SPECIALIST_EMAIL = "especialista@demo.tracehelp.pe"
DEMO_SPECIALIST_GROUP = SpecialistGroup.INFRAESTRUCTURA


def _assign_demo_specialist_group(users: SqlAlchemyUserRepository) -> None:
    """Si el especialista demo ya existía sin grupo, le asigna INFRAESTRUCTURA. Idempotente."""
    specialist = users.find_by_email(EmailAddress(DEMO_SPECIALIST_EMAIL))
    if specialist is None or specialist.role is not RoleName.SPECIALIST_L2 or specialist.specialist_group is not None:
        return
    specialist.assign_specialist_group(DEMO_SPECIALIST_GROUP)
    specialist.pull_events()  # el seed no es una acción del líder: no se audita
    users.save(specialist)
    print(f"Grupo asignado: {DEMO_SPECIALIST_EMAIL} -> {DEMO_SPECIALIST_GROUP.value}")


def _demo_people(users: SqlAlchemyUserRepository, workspace_id: uuid.UUID) -> DemoPeople:
    by_role: dict[RoleName, list[uuid.UUID]] = {}
    for _, email, role, _ in USERS:
        user = users.find_by_email(EmailAddress(email))
        if user is not None and user.workspace_id == workspace_id:
            by_role.setdefault(role, []).append(user.id)
    specialists = by_role.get(RoleName.SPECIALIST_L2, [])
    return DemoPeople(
        workspace_id=workspace_id,
        collaborators=by_role.get(RoleName.COLLABORATOR, []),
        analysts=by_role.get(RoleName.ANALYST_L1, []),
        specialist=specialists[0] if specialists else None,
    )


def seed(password: str, *, with_history: bool = True, session: Session | None = None) -> None:
    """Carga los datos demo. `session` permite reutilizar una sesión existente (pruebas); sin ella abre una propia."""
    hasher = BcryptPasswordHasher()
    plain = PlainPassword(password)
    with (nullcontext(session) if session is not None else SessionLocal()) as db:
        workspace = db.scalars(
            select(WorkspaceModel).where(WorkspaceModel.subdomain == WORKSPACE["subdomain"])
        ).one_or_none()
        if workspace is None:
            workspace = WorkspaceModel(id=uuid.uuid4(), **WORKSPACE)
            db.add(workspace)
            db.flush()
            print(f"Workspace creado: {workspace.name}")

        users = SqlAlchemyUserRepository(db)
        for full_name, email, role, department in USERS:
            address = EmailAddress(email)
            if users.exists_by_email(address):
                print(f"Ya existe: {email}")
                continue
            users.save(
                User.register(
                    workspace_id=workspace.id,
                    full_name=full_name,
                    email=address,
                    password_hash=hasher.hash(plain),
                    role=role,
                    department=department,
                    specialist_group=DEMO_SPECIALIST_GROUP if email == DEMO_SPECIALIST_EMAIL else None,
                )
            )
            print(f"Usuario creado: {email} ({role.value})")
        _assign_demo_specialist_group(users)

        if with_history:
            people = _demo_people(users, workspace.id)
            if people.collaborators and people.analysts:
                created = seed_ticket_history(db, people)
                print(f"Tickets históricos creados: {created} (demo-seed-001..072, ya existentes se omiten)")
            else:
                print("Se omite el historial: faltan colaboradores o analistas demo en el workspace.")
        db.commit()
    print(f"Listo. Contraseña de los usuarios nuevos: {password}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Carga datos de demostración de TraceHelp.")
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--no-history", action="store_true", help="No crea los 72 tickets históricos (T106).")
    args = parser.parse_args()
    seed(args.password, with_history=not args.no_history)
