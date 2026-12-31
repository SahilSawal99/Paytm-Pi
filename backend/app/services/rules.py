"""Saving rules and their versions."""

from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Rule, RuleVersion, User
from app.schemas.rules import RuleContent, RuleCreate
from app.services import audit


class RuleNotFoundError(Exception):
    pass


class RuleNameTakenError(Exception):
    pass


async def get_rule(session: AsyncSession, rule_id: UUID, *, lock: bool = False) -> Rule:
    rule = await session.get(Rule, rule_id, with_for_update=lock)
    if rule is None:
        raise RuleNotFoundError
    return rule


async def add_rule(session: AsyncSession, content: RuleCreate, changed_by: UUID | None) -> Rule:
    """Save a new rule and its first version. changed_by is None for seeded rules."""
    rule = Rule(**columns(content), enabled=content.enabled, version=1)
    session.add(rule)
    await save_version(session, rule, changed_by, content.reason)
    return rule


def snapshot(rule: Rule) -> dict[str, Any]:
    return {
        "name": rule.name,
        "category": rule.category,
        "event_type": rule.event_type,
        "condition": rule.condition,
        "outcome": rule.outcome,
        "enabled": rule.enabled,
    }


def columns(content: RuleContent) -> dict[str, Any]:
    return content.model_dump(
        mode="json",
        include={"name", "category", "event_type", "condition", "outcome"},
        exclude_none=True,
    )


async def save_version(
    session: AsyncSession, rule: Rule, changed_by: UUID | None, reason: str | None
) -> None:
    try:
        await session.flush()
    except IntegrityError as error:
        if "uq_rules_name" in str(error.orig):
            raise RuleNameTakenError from None
        raise
    session.add(
        RuleVersion(
            rule_id=rule.id,
            version=rule.version,
            snapshot=snapshot(rule),
            changed_by=changed_by,
            reason=reason,
        )
    )


def record(
    session: AsyncSession,
    request: Request,
    actor: User,
    action: str,
    rule: Rule,
    **details: Any,
) -> None:
    audit.record(
        session,
        request,
        action,
        actor_id=actor.id,
        target_type="rule",
        target_id=rule.id,
        details={"name": rule.name, "version": rule.version, **details},
    )
