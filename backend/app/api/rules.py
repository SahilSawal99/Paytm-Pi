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
    RuleResponse,
    RuleStatusUpdate,
    RuleUpdate,
)
from app.services import rules as service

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
