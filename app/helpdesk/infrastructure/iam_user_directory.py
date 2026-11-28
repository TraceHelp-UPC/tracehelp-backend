"""Adaptador que obtiene los nombres de usuario desde IAM para mostrarlos en las bandejas de Helpdesk.

Es el único punto de Helpdesk que lee datos de IAM; si IAM cambia su almacenamiento, solo cambia este archivo.
"""
import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.helpdesk.application.ports import (
    AnalystAssignmentCandidate,
    IAnalystAvailabilityReader,
    INotificationRecipients,
    NotificationRecipientProfile,
)
from app.helpdesk.application.ticket_queries import IUserDirectory
from app.iam.domain.enums import AvailabilityStatus, UserStatus
from app.iam.domain.permissions import Permission, RolePermission
from app.iam.domain.user import SUPPORT_ROLES
from app.iam.infrastructure.persistence.models import UserModel
from app.shared.domain.specialist_group import SpecialistGroup


class IamUserDirectory(IUserDirectory, IAnalystAvailabilityReader, INotificationRecipients):
    def __init__(self, session: Session) -> None:
        self._session = session

    def display_names(self, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        ids = {i for i in user_ids if i is not None}
        if not ids:
            return {}
        rows = self._session.execute(select(UserModel.id, UserModel.full_name).where(UserModel.id.in_(ids)))
        return {row.id: row.full_name for row in rows}

    def specialist_group(self, user_id: uuid.UUID) -> SpecialistGroup | None:
        return self._session.scalar(select(UserModel.specialist_group).where(UserModel.id == user_id))

    def get_candidate(self, analyst_id: uuid.UUID) -> AnalystAssignmentCandidate | None:
        model = self._session.get(UserModel, analyst_id)
        if model is None:
            return None
        return AnalystAssignmentCandidate(
            id=model.id,
            workspace_id=model.workspace_id,
            full_name=model.full_name,
            is_active=model.status is UserStatus.ACTIVE,
            is_support_staff=model.role in SUPPORT_ROLES,
            is_available=model.availability_status is AvailabilityStatus.AVAILABLE,
            can_attend_l1=RolePermission.for_role(model.role).allows(Permission.TICKETS_ATTEND_L1),
        )

    def notification_profile(self, user_id: uuid.UUID) -> NotificationRecipientProfile | None:
        model = self._session.get(UserModel, user_id)
        if model is None:
            return None
        return NotificationRecipientProfile(
            id=model.id,
            workspace_id=model.workspace_id,
            email=model.email,
            full_name=model.full_name,
            is_active=model.status is UserStatus.ACTIVE,
            notify_inapp=bool(model.notify_inapp),
            notify_email=bool(model.notify_email),
        )
