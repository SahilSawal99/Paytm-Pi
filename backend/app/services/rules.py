from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Rule, RuleVersion, User
from app.schemas.rules import RuleContent, RuleCreate, RuleUpdate
from app.services import audit


class RuleNotFoundError(Exception):
    pass


class RuleNameTakenError(Exception):
    pass


class RuleChangedError(Exception):
    """Someone else saved the rule after this editor opened it."""


async def get_rule(session: AsyncSession, rule_id: UUID, *, lock: bool = False) -> Rule:
    rule = await session.get(Rule, rule_id, with_for_update=lock)
    if rule is None:
        raise RuleNotFoundError
    return rule


async def add_rule(session: AsyncSession, content: RuleCreate, changed_by: UUID | None) -> Rule:
    """Save a new rule and its first version. changed_by is None for seeded rules."""
    rule = Rule(**_columns(content), enabled=content.enabled, version=1)
    session.add(rule)
    await _save_version(session, rule, changed_by)
    return rule


async def create_rule(
    session: AsyncSession, request: Request, admin: User, content: RuleCreate
) -> Rule:
    rule = await add_rule(session, content, admin.id)
    _audit(session, request, admin, "rule.created", rule, {"after": snapshot(rule)})
    await session.commit()
    return rule


async def update_rule(
    session: AsyncSession, request: Request, admin: User, rule_id: UUID, content: RuleUpdate
) -> Rule:
    rule = await get_rule(session, rule_id, lock=True)
    if rule.version != content.version:
        raise RuleChangedError

    before = snapshot(rule)
    for column, value in _columns(content).items():
        setattr(rule, column, value)
    if snapshot(rule) != before:
        await _save_new_version(session, request, admin, rule, "rule.updated", before)
    return rule


async def set_rule_enabled(
    session: AsyncSession, request: Request, admin: User, rule_id: UUID, enabled: bool
) -> Rule:
    rule = await get_rule(session, rule_id, lock=True)
    if rule.enabled != enabled:
        before = snapshot(rule)
        rule.enabled = enabled
        action = "rule.enabled" if enabled else "rule.disabled"
        await _save_new_version(session, request, admin, rule, action, before)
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


def _columns(content: RuleContent) -> dict[str, Any]:
    return content.model_dump(
        mode="json",
        include={"name", "category", "event_type", "condition", "outcome"},
        exclude_none=True,
    )


async def _save_new_version(
    session: AsyncSession,
    request: Request,
    admin: User,
    rule: Rule,
    action: str,
    before: dict[str, Any],
) -> None:
    rule.version += 1
    rule.updated_at = func.now()
    await _save_version(session, rule, admin.id)
    _audit(session, request, admin, action, rule, {"before": before, "after": snapshot(rule)})
    await session.commit()
    await session.refresh(rule)


async def _save_version(session: AsyncSession, rule: Rule, changed_by: UUID | None) -> None:
    try:
        await session.flush()
    except IntegrityError as error:
        if "uq_rules_name" in str(error.orig):
            raise RuleNameTakenError from None
        raise
    session.add(
        RuleVersion(
            rule_id=rule.id, version=rule.version, snapshot=snapshot(rule), changed_by=changed_by
        )
    )


def _audit(
    session: AsyncSession,
    request: Request,
    admin: User,
    action: str,
    rule: Rule,
    changes: dict[str, Any],
) -> None:
    audit.record(
        session,
        request,
        action,
        actor_id=admin.id,
        target_type="rule",
        target_id=rule.id,
        details={"name": rule.name, "version": rule.version, **changes},
    )
