from collections.abc import Sequence
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select

from app.api.dependencies import CurrentAdmin, CurrentUser, SessionDep
from app.models import Rule
from app.rules.conditions import Operator
from app.rules.fields import RULE_FIELDS
from app.schemas.rules import (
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
from app.services import rules as service
from app.services.rule_history import rule_history
from app.services.rule_limits import compare_limits
from app.services.rule_testing import run_rule_test
from app.services.time_limit import TooSlowError

router = APIRouter(tags=["rules"])


def _not_found() -> NoReturn:
    raise HTTPException(status.HTTP_404_NOT_FOUND, "This rule doesn't exist.") from None


def _name_taken() -> NoReturn:
    raise HTTPException(status.HTTP_409_CONFLICT, "Another rule already uses this name.") from None


@router.get("/rule-fields")
async def rule_fields(user: CurrentUser) -> RuleFieldsResponse:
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


@router.post(
    "/rules",
    response_model=RuleResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
async def create_rule(
    body: RuleCreate, request: Request, admin: CurrentAdmin, session: SessionDep
) -> Rule:
    try:
        return await service.create_rule(session, request, admin, body)
    except service.RuleNameTakenError:
        _name_taken()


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
    rule_id: UUID, body: RuleUpdate, request: Request, admin: CurrentAdmin, session: SessionDep
) -> Rule:
    try:
        return await service.update_rule(session, request, admin, rule_id, body)
    except service.RuleNotFoundError:
        _not_found()
    except service.RuleNameTakenError:
        _name_taken()
    except service.RuleChangedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This rule was changed after you opened it. Reload it and try again.",
        ) from None


@router.patch(
    "/rules/{rule_id}/status", response_model=RuleResponse, response_model_exclude_none=True
)
async def set_rule_status(
    rule_id: UUID,
    body: RuleStatusUpdate,
    request: Request,
    admin: CurrentAdmin,
    session: SessionDep,
) -> Rule:
    try:
        return await service.set_rule_enabled(session, request, admin, rule_id, body.enabled)
    except service.RuleNotFoundError:
        _not_found()
