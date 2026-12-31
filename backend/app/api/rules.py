from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from app.api.dependencies import CurrentAdmin, CurrentUser, SessionDep, SessionId, SettingsDep
from app.api.refusals import ADMIN_CHANGES, Refusals, explained
from app.models import Rule
from app.models.enums import RuleChangeStatus
from app.rules.conditions import Operator
from app.rules.fields import RULE_FIELDS
from app.schemas.rules import (
    RuleChangeRejection,
    RuleChangeResponse,
    RuleCreate,
    RuleFieldResponse,
    RuleFieldsResponse,
    RuleLimitsRequest,
    RuleLimitsResponse,
    RuleResponse,
    RuleStatusUpdate,
    RuleTestRequest,
    RuleTestResponse,
    RuleUpdate,
    RuleVersionResponse,
)
from app.services import rule_changes as changes
from app.services import rules as service
from app.services.rule_history import rule_history
from app.services.rule_limits import compare_limits
from app.services.rule_testing import run_rule_test
from app.services.time_limit import TooSlowError

router = APIRouter(tags=["rules"])


REFUSALS: Refusals = {
    **ADMIN_CHANGES,
    service.RuleNotFoundError: (404, "This rule doesn't exist."),
    service.RuleNameTakenError: (409, "Another rule already uses this name."),
    changes.RuleOutdatedError: (
        409,
        "This rule was changed after you opened it. Reload it and try again.",
    ),
    changes.ReasonMissingError: (
        422,
        "Say why you want this change. Another admin has to approve it.",
    ),
    changes.AlreadyWaitingError: (
        409,
        "Another change to this rule is waiting for approval. It has to be decided first.",
    ),
    changes.ChangeNotFoundError: (404, "This change doesn't exist."),
    changes.OwnChangeError: (403, "Another admin has to decide on your change."),
    changes.SomeoneElsesChangeError: (403, "Only the person who asked can withdraw this."),
    changes.CountsAlreadyError: (
        409,
        "This change counts already. To undo it, change the rule.",
    ),
}
CLOSED = {
    RuleChangeStatus.APPROVED: "This change was approved already.",
    RuleChangeStatus.REJECTED: "This change was rejected already.",
    RuleChangeStatus.WITHDRAWN: "The person who asked has withdrawn this change.",
    RuleChangeStatus.OUTDATED: "The rule was changed in the meantime, so this no longer fits.",
    RuleChangeStatus.LEFT: "The person who asked is no longer an admin.",
    RuleChangeStatus.EXPIRED: "This change waited for more than 7 days. Ask for it again.",
}


def _not_found() -> NoReturn:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "This rule doesn't exist.") from None


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        with explained(REFUSALS):
            yield
    except changes.ChangeClosedError as closed:
        raise HTTPException(status.HTTP_409_CONFLICT, CLOSED[closed.status]) from None


@router.get("/rule-fields")
async def rule_fields(
    user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> RuleFieldsResponse:
    """What the rule form can offer."""
    return RuleFieldsResponse(
        fields=[
            RuleFieldResponse(
                name=name,
                label=field.label,
                unit=field.unit,
                event_types=sorted(field.event_types),
            )
            for name, field in RULE_FIELDS.items()
        ],
        operators=list(Operator),
        approvals=settings.rule_approvals,
        other_admins=await changes.count_other_admins(session, user),
    )


@router.get("/rules", response_model=list[RuleResponse], response_model_exclude_none=True)
async def list_rules(user: CurrentUser, session: SessionDep) -> Sequence[Rule]:
    return (await session.scalars(select(Rule).order_by(Rule.name))).all()


@router.get("/rules/{rule_id}", response_model=RuleResponse, response_model_exclude_none=True)
async def get_rule(rule_id: UUID, user: CurrentUser, session: SessionDep) -> Rule:
    try:
        return await service.get_rule(session, rule_id)
    except service.RuleNotFoundError:
        _not_found()


@router.get("/rules/{rule_id}/versions")
async def list_rule_versions(
    rule_id: UUID, user: CurrentUser, session: SessionDep
) -> list[RuleVersionResponse]:
    """All versions of a rule, newest first, and how the payments they matched turned out."""
    try:
        return await rule_history(session, await service.get_rule(session, rule_id))
    except service.RuleNotFoundError:
        _not_found()
    except TooSlowError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "This took too long. Please try again later."
        ) from None


@router.get("/rules/{rule_id}/changes")
async def list_changes_of_rule(
    rule_id: UUID, user: CurrentUser, session: SessionDep
) -> list[RuleChangeResponse]:
    """The latest changes that need or needed another admin. Those still open come first."""
    with _refusals():
        return await changes.changes_of(session, user, await service.get_rule(session, rule_id))


@router.get("/rule-changes")
async def list_open_changes(user: CurrentUser, session: SessionDep) -> list[RuleChangeResponse]:
    """What another admin still has to look at, for all rules."""
    return await changes.open_changes(session, user)


@router.post("/rule-changes/{change_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
async def approve_change(
    change_id: UUID,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> None:
    with _refusals():
        await changes.approve(session, request, session_id, change_id)


@router.post("/rule-changes/{change_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_change(
    change_id: UUID,
    body: RuleChangeRejection,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> None:
    with _refusals():
        await changes.reject(session, request, session_id, change_id, body.reason)


@router.post("/rule-changes/{change_id}/withdraw", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw_change(
    change_id: UUID,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
) -> None:
    with _refusals():
        await changes.withdraw(session, request, session_id, change_id)


@router.post(
    "/rules",
    response_model=RuleResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
async def create_rule(
    body: RuleCreate,
    request: Request,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
    settings: SettingsDep,
) -> Rule:
    """With approvals, a new rule is off until another admin has approved turning it on."""
    with _refusals():
        return await changes.create_rule(
            session, request, session_id, body, approvals=settings.rule_approvals
        )


@router.post("/rules/test")
async def test_rule(
    body: RuleTestRequest, user: CurrentUser, session: SessionDep
) -> RuleTestResponse:
    """Replay a draft or saved rule on past events. Changes nothing."""
    try:
        if body.rule_id:
            await service.get_rule(session, body.rule_id)
        return await run_rule_test(session, body)
    except service.RuleNotFoundError:
        _not_found()
    except TooSlowError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This test took too long. Please choose a shorter time range.",
        ) from None


@router.post("/rules/limits")
async def compare_rule_limits(
    body: RuleLimitsRequest, user: CurrentUser, session: SessionDep
) -> RuleLimitsResponse:
    """Replay a rule on past events with other limits in its place. Changes nothing."""
    try:
        if body.rule_id:
            await service.get_rule(session, body.rule_id)
        return await compare_limits(session, body)
    except service.RuleNotFoundError:
        _not_found()
    except TooSlowError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This comparison took too long. Please choose a shorter time range.",
        ) from None


@router.put("/rules/{rule_id}", response_model=RuleResponse, response_model_exclude_none=True)
async def update_rule(
    rule_id: UUID,
    body: RuleUpdate,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
    settings: SettingsDep,
) -> Rule:
    """HTTP 202 and the rule as it was, if the change waits for another admin."""
    with _refusals():
        rule, waits = await changes.update_rule(
            session, request, session_id, rule_id, body, approvals=settings.rule_approvals
        )
    if waits:
        response.status_code = status.HTTP_202_ACCEPTED
    return rule


@router.patch(
    "/rules/{rule_id}/status", response_model=RuleResponse, response_model_exclude_none=True
)
async def set_rule_status(
    rule_id: UUID,
    body: RuleStatusUpdate,
    request: Request,
    response: Response,
    admin: CurrentAdmin,
    session_id: SessionId,
    session: SessionDep,
    settings: SettingsDep,
) -> Rule:
    """HTTP 202 and the rule as it was, if the change waits for another admin."""
    with _refusals():
        rule, waits = await changes.set_rule_enabled(
            session, request, session_id, rule_id, body, approvals=settings.rule_approvals
        )
    if waits:
        response.status_code = status.HTTP_202_ACCEPTED
    return rule
