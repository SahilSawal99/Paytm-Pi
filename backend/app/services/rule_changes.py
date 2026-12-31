"""Changing rules, which only admins may do.

With RULE_APPROVALS, a change that affects payments counts only after another admin has approved it.
Until then it is kept apart from the rule, so the decisions know nothing of it.
"""

from collections import defaultdict
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import ColumnElement, Select, and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import AuditLog, Rule, RuleChange, RuleVersion, User
from app.models.enums import Role, RuleChangeStatus
from app.schemas.rules import (
    ChangeOptions,
    RuleChangeResponse,
    RuleCreate,
    RuleSnapshot,
    RuleStatusUpdate,
    RuleUpdate,
)
from app.services.admins import begin_change
from app.services.auth import PASSWORD_RESET, ROLE_CHANGED, STAFF_ADDED, STAFF_ENABLED
from app.services.rules import (
    RuleNameTakenError,
    add_rule,
    columns,
    get_rule,
    record,
    save_version,
    snapshot,
)

# After this, the effect on past payments that the change was judged by is out of date.
WAITS_FOR = timedelta(days=7)
# How long the approval mentions that one person may have used both accounts.
ACCESS_PERIOD = timedelta(days=30)
# How many a rule's page shows.
LATEST = 20

# The name and category only describe a rule.
_DECIDES = ("event_type", "condition", "outcome", "enabled")
_EXPIRED: ColumnElement[bool] = and_(
    RuleChange.status == RuleChangeStatus.WAITING,
    RuleChange.created_at <= func.now() - WAITS_FOR,
)
# What became of it. Nothing marks it when its time is up.
STATUS = case((_EXPIRED, RuleChangeStatus.EXPIRED.value), else_=RuleChange.status)
_OPEN = STATUS.in_([RuleChangeStatus.WAITING, RuleChangeStatus.UNAPPROVED])


class RuleOutdatedError(Exception):
    """Someone else saved the rule after this editor opened it."""


class ReasonMissingError(Exception):
    pass


class AlreadyWaitingError(Exception):
    """One change at a time, or approving one would undo the other."""


class ChangeNotFoundError(Exception):
    pass


class ChangeClosedError(Exception):
    def __init__(self, status: RuleChangeStatus) -> None:
        self.status = status


class OwnChangeError(Exception):
    pass


class SomeoneElsesChangeError(Exception):
    pass


class CountsAlreadyError(Exception):
    pass


async def create_rule(
    session: AsyncSession,
    request: Request,
    session_id: UUID,
    content: RuleCreate,
    *,
    approvals: bool,
) -> Rule:
    admin = await begin_change(session, session_id)
    # A rule that is off affects nothing, so it can be saved. Turning it on is what needs approval.
    first_off = approvals and content.enabled
    first = content.model_copy(update={"enabled": False, "reason": None}) if first_off else content
    rule = await add_rule(session, first, admin.id)
    reason = {"reason": first.reason} if first.reason else {}
    record(session, request, admin, "rule.created", rule, after=snapshot(rule), **reason)
    if first_off:
        wanted = snapshot(rule) | {"enabled": True}
        await _change(session, request, admin, rule, wanted, content, approvals=approvals)
    await session.commit()
    await session.refresh(rule)
    return rule


async def update_rule(
    session: AsyncSession,
    request: Request,
    session_id: UUID,
    rule_id: UUID,
    content: RuleUpdate,
    *,
    approvals: bool,
) -> tuple[Rule, bool]:
    """Returns whether the change waits for another admin."""
    admin = await begin_change(session, session_id)
    rule = await get_rule(session, rule_id, lock=True)
    if rule.version != content.version:
        raise RuleOutdatedError
    wanted = snapshot(rule) | columns(content)
    return await _save(session, request, admin, rule, wanted, content, approvals=approvals)


async def set_rule_enabled(
    session: AsyncSession,
    request: Request,
    session_id: UUID,
    rule_id: UUID,
    content: RuleStatusUpdate,
    *,
    approvals: bool,
) -> tuple[Rule, bool]:
    """Returns whether the change waits for another admin."""
    admin = await begin_change(session, session_id)
    rule = await get_rule(session, rule_id, lock=True)
    wanted = snapshot(rule) | {"enabled": content.enabled}
    return await _save(session, request, admin, rule, wanted, content, approvals=approvals)


async def _save(
    session: AsyncSession,
    request: Request,
    admin: User,
    rule: Rule,
    wanted: dict[str, Any],
    options: ChangeOptions,
    *,
    approvals: bool,
) -> tuple[Rule, bool]:
    if wanted == snapshot(rule):
        return rule, False
    waits = await _change(session, request, admin, rule, wanted, options, approvals=approvals)
    await session.commit()
    await session.refresh(rule)
    return rule, waits


async def _change(
    session: AsyncSession,
    request: Request,
    admin: User,
    rule: Rule,
    wanted: dict[str, Any],
    options: ChangeOptions,
    *,
    approvals: bool,
) -> bool:
    before = snapshot(rule)
    needs_approval = (
        approvals
        and (before["enabled"] or wanted["enabled"])
        and any(before[name] != wanted[name] for name in _DECIDES)
    )
    details: dict[str, Any] = {}
    if needs_approval:
        if not options.reason:
            raise ReasonMissingError
        change = RuleChange(
            rule_id=rule.id,
            rule_version=rule.version,
            snapshot=wanted,
            reason=options.reason,
            asked_by=admin.id,
            applied_first=options.apply_now,
        )
        if not options.apply_now:
            await _ask(session, request, admin, rule, change)
            return True
        change.status = RuleChangeStatus.UNAPPROVED
        change.applied_version = rule.version + 1
        session.add(change)
        details["without_approval"] = True

    if before["enabled"] == wanted["enabled"]:
        action = "rule.updated"
    else:
        action = "rule.enabled" if wanted["enabled"] else "rule.disabled"
    await _apply(
        session,
        request,
        rule,
        wanted,
        actor=admin,
        action=action,
        changed_by=admin.id,
        reason=options.reason,
        **details,
    )
    return False


async def _ask(
    session: AsyncSession, request: Request, admin: User, rule: Rule, change: RuleChange
) -> None:
    waiting = select(RuleChange.id).where(
        RuleChange.rule_id == rule.id, STATUS == RuleChangeStatus.WAITING
    )
    if await session.scalar(waiting):
        raise AlreadyWaitingError
    await _end_waiting(session, RuleChange.rule_id == rule.id, RuleChangeStatus.EXPIRED)
    # Better now than when someone tries to approve it.
    namesake = select(Rule.id).where(Rule.name == change.snapshot["name"], Rule.id != rule.id)
    if await session.scalar(namesake):
        raise RuleNameTakenError
    change.status = RuleChangeStatus.WAITING
    session.add(change)
    record(
        session,
        request,
        admin,
        "rule.asked",
        rule,
        before=snapshot(rule),
        after=change.snapshot,
        reason=change.reason,
    )


async def _apply(
    session: AsyncSession,
    request: Request,
    rule: Rule,
    wanted: dict[str, Any],
    *,
    actor: User,
    action: str,
    changed_by: UUID,
    reason: str | None,
    **details: Any,
) -> None:
    """Make a rule like the snapshot, as its next version. The caller must lock it, and commit.

    The actor is whoever makes it count, and changed_by whoever wanted it.
    """
    before = snapshot(rule)
    for column, value in wanted.items():
        setattr(rule, column, value)
    rule.version += 1
    rule.updated_at = func.now()
    await save_version(session, rule, changed_by, reason)
    # What waits was meant for the rule as it was.
    await _end_waiting(session, RuleChange.rule_id == rule.id, RuleChangeStatus.OUTDATED)
    if reason:
        details["reason"] = reason
    record(session, request, actor, action, rule, before=before, after=snapshot(rule), **details)


async def _end_waiting(
    session: AsyncSession, which: ColumnElement[bool], status: RuleChangeStatus
) -> None:
    """Those that had run out of time already ended then, and for that reason."""
    await session.execute(
        update(RuleChange)
        .where(which, RuleChange.status == RuleChangeStatus.WAITING)
        .values(
            status=case((_EXPIRED, RuleChangeStatus.EXPIRED.value), else_=status.value),
            closed_at=case((_EXPIRED, RuleChange.created_at + WAITS_FOR), else_=func.now()),
        )
        .execution_options(synchronize_session=False)
    )


async def approve(
    session: AsyncSession, request: Request, session_id: UUID, change_id: UUID
) -> None:
    """A change that waited counts from now on. One that counts already is no longer marked."""
    admin, rule, change, asked_by = await _begin_with(session, session_id, change_id)
    if change.asked_by == admin.id:
        raise OwnChangeError
    if change.status == RuleChangeStatus.UNAPPROVED:
        await _decide(session, admin, change, RuleChangeStatus.APPROVED)
        details = {"checked_version": change.applied_version, "asked_by": asked_by}
        record(session, request, admin, "rule.looked_at", rule, **details)
    else:
        version = rule.version + 1
        await _decide(session, admin, change, RuleChangeStatus.APPROVED, applied_version=version)
        await _apply(
            session,
            request,
            rule,
            change.snapshot,
            actor=admin,
            action="rule.approved",
            changed_by=change.asked_by,
            reason=change.reason,
            asked_by=asked_by,
        )
    await session.commit()


async def reject(
    session: AsyncSession, request: Request, session_id: UUID, change_id: UUID, reason: str
) -> None:
    admin, rule, change, asked_by = await _begin_with(session, session_id, change_id, waiting=True)
    if change.asked_by == admin.id:
        raise OwnChangeError
    await _decide(session, admin, change, RuleChangeStatus.REJECTED, note=reason)
    record(session, request, admin, "rule.rejected", rule, reason=reason, asked_by=asked_by)
    await session.commit()


async def withdraw(
    session: AsyncSession, request: Request, session_id: UUID, change_id: UUID
) -> None:
    admin, rule, change, _ = await _begin_with(session, session_id, change_id, waiting=True)
    if change.asked_by != admin.id:
        raise SomeoneElsesChangeError
    change.status = RuleChangeStatus.WITHDRAWN
    change.closed_at = func.now()
    record(session, request, admin, "rule.withdrawn", rule)
    await session.commit()


async def end_for(session: AsyncSession, person_id: UUID) -> None:
    """They are no longer an admin, so nobody can approve what they asked for."""
    await _end_waiting(session, RuleChange.asked_by == person_id, RuleChangeStatus.LEFT)


async def open_changes(session: AsyncSession, user: User) -> list[RuleChangeResponse]:
    """Of all rules: what waits, and what counts without approval. Oldest first."""
    return await _list(session, user, select(RuleChange.id).where(_OPEN), RuleChange.id)


async def changes_of(session: AsyncSession, user: User, rule: Rule) -> list[RuleChangeResponse]:
    """The latest of one rule. Those that are still open come first."""
    order = (_OPEN.desc(), RuleChange.id.desc())
    latest = select(RuleChange.id).where(RuleChange.rule_id == rule.id)
    return await _list(session, user, latest.order_by(*order).limit(LATEST), *order)


async def count_other_admins(session: AsyncSession, user: User) -> int:
    others = select(func.count()).where(User.role == Role.ADMIN, User.is_active, User.id != user.id)
    return await session.scalar(others) or 0


async def _begin_with(
    session: AsyncSession, session_id: UUID, change_id: UUID, *, waiting: bool = False
) -> tuple[User, Rule, RuleChange, str]:
    """The admin, the rule, the change, and the email of the person who asked for it."""
    admin = await begin_change(session, session_id)
    rule_id = await session.scalar(select(RuleChange.rule_id).where(RuleChange.id == change_id))
    if rule_id is None:
        raise ChangeNotFoundError
    # From here on, nobody else can change the rule or close this.
    rule = await get_rule(session, rule_id, lock=True)
    found = select(RuleChange, STATUS, User.email).join(User, User.id == RuleChange.asked_by)
    change, status, asked_by = (
        await session.execute(found.where(RuleChange.id == change_id))
    ).one()
    if status == RuleChangeStatus.WAITING and change.rule_version != rule.version:
        status = RuleChangeStatus.OUTDATED
    if waiting and status == RuleChangeStatus.UNAPPROVED:
        raise CountsAlreadyError
    if status not in {RuleChangeStatus.WAITING, RuleChangeStatus.UNAPPROVED}:
        raise ChangeClosedError(RuleChangeStatus(status))
    return admin, rule, change, asked_by


async def _decide(
    session: AsyncSession,
    admin: User,
    change: RuleChange,
    status: RuleChangeStatus,
    **values: Any,
) -> None:
    # All at once, or the database would refuse it as half decided.
    maybe_one_person = await _one_person_check(session)
    values["maybe_one_person"] = maybe_one_person(change.asked_by, admin.id)
    values |= {"status": status, "decided_by": admin.id, "closed_at": func.now()}
    for column, value in values.items():
        setattr(change, column, value)


async def _one_person_check(session: AsyncSession) -> Callable[[UUID, UUID], bool]:
    """Returns whether one person may have used both of two accounts.

    Whoever gives out a temporary password could have signed in with it before its owner. So one
    admin may have, if they gave access to one or to both of them lately.
    """
    given = await session.execute(
        select(AuditLog.target_id, AuditLog.actor_id).where(
            AuditLog.created_at > func.now() - ACCESS_PERIOD,
            or_(
                AuditLog.action.in_([STAFF_ADDED, STAFF_ENABLED, PASSWORD_RESET]),
                and_(
                    AuditLog.action == ROLE_CHANGED, AuditLog.details["after"].astext == Role.ADMIN
                ),
            ),
        )
    )
    givers: defaultdict[UUID, set[UUID]] = defaultdict(set)
    for person, giver in given:
        if person and giver:  # nobody, if it was done with a command
            givers[person].add(giver)

    def may_be(person: UUID) -> set[UUID]:
        """Also whoever gave access to the one that gave access, and so on."""
        found, look_at = {person}, [person]
        while look_at:
            new = givers[look_at.pop()] - found
            found |= new
            look_at += new
        return found

    return lambda first, second: not may_be(first).isdisjoint(may_be(second))


async def _list(
    session: AsyncSession, user: User, wanted: Select[UUID], *order: Any
) -> list[RuleChangeResponse]:
    asker, decider = aliased(User), aliased(User)
    result = await session.execute(
        select(
            RuleChange,
            STATUS.label("status"),
            RuleVersion.snapshot.label("before"),
            asker.email.label("asked_by"),
            decider.email.label("decided_by"),
        )
        .join(
            RuleVersion,
            and_(
                RuleVersion.rule_id == RuleChange.rule_id,
                RuleVersion.version == RuleChange.rule_version,
            ),
        )
        .join(asker, asker.id == RuleChange.asked_by)
        .outerjoin(decider, decider.id == RuleChange.decided_by)
        .where(RuleChange.id.in_(wanted))
        .order_by(*order)
    )
    rows = result.all()
    # An admin who can still decide hears before that what the history would say about it.
    to_decide = {
        change.id
        for change, status, *_ in rows
        if user.role == Role.ADMIN
        and change.asked_by != user.id
        and status in {RuleChangeStatus.WAITING, RuleChangeStatus.UNAPPROVED}
    }
    maybe_one_person = await _one_person_check(session) if to_decide else None
    return [
        RuleChangeResponse(
            id=change.id,
            rule_id=change.rule_id,
            status=status,
            asked_by=asked_by,
            mine=change.asked_by == user.id,
            created_at=change.created_at,
            waits_until=(
                change.created_at + WAITS_FOR if status == RuleChangeStatus.WAITING else None
            ),
            reason=change.reason,
            before=RuleSnapshot.model_validate(before),
            after=RuleSnapshot.model_validate(change.snapshot),
            applied_version=change.applied_version,
            applied_first=change.applied_first,
            decided_by=decided_by,
            closed_at=(
                change.created_at + WAITS_FOR
                if status == RuleChangeStatus.EXPIRED
                else change.closed_at
            ),
            note=change.note,
            maybe_one_person=(
                maybe_one_person(change.asked_by, user.id)
                if maybe_one_person and change.id in to_decide
                else change.maybe_one_person
            ),
        )
        for change, status, before, asked_by, decided_by in rows
    ]
