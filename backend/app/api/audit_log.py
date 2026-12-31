from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.api.dependencies import CurrentAdmin, SessionDep
from app.models import AuditLog, User
from app.schemas.common import Page, PageParams
from app.schemas.dashboard import AuditEntry

router = APIRouter(tags=["audit log"])


class AuditCategory(StrEnum):
    LOGIN = "login"
    RULE = "rule"
    CASE = "case"
    ACCOUNT = "account"
    DEVICE = "device"
    PAYMENT = "payment"
    PASSWORD = "password"  # noqa: S105
    STAFF = "staff"
    KEY = "key"


@router.get("/audit-log")
async def audit_log(
    admin: CurrentAdmin,
    session: SessionDep,
    page: Annotated[PageParams, Depends()],
    category: AuditCategory | None = None,
) -> Page[AuditEntry]:
    """Newest first."""
    query = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_id)
    if category == AuditCategory.LOGIN:
        query = query.where(AuditLog.action.startswith("login.") | (AuditLog.action == "logout"))
    elif category:
        query = query.where(AuditLog.action.startswith(f"{category}."))

    total = await session.scalar(query.with_only_columns(func.count(), maintain_column_froms=True))
    rows = await session.execute(
        query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset(page.offset)
        .limit(page.page_size)
    )
    return Page(
        items=[
            AuditEntry(
                id=entry.id,
                created_at=entry.created_at,
                actor=email,
                action=entry.action,
                target_type=entry.target_type,
                target_id=entry.target_id,
                details=entry.details,
                ip=str(entry.ip) if entry.ip else None,
            )
            for entry, email in rows
        ],
        total=total or 0,
        page=page.page,
        page_size=page.page_size,
    )
