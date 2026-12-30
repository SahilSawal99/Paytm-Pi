from ipaddress import ip_address
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def client_ip(request: Request) -> str | None:
    """The caller's address, as reported by the proxy. Useful as a hint, not as proof."""
    try:
        return str(ip_address(request.client.host)) if request.client else None
    except ValueError:
        return None


def record(
    session: AsyncSession,
    request: Request | None,
    action: str,
    *,
    actor_id: UUID | None = None,
    target_type: str | None = None,
    target_id: UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an entry to the current transaction, so it is saved with the change it describes.

    There is no request if it was done with a command.
    """
    session.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            details=details or {},
            ip=client_ip(request) if request else None,
        )
    )
