from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import and_, bindparam, func, or_, select

from app.api.dependencies import SessionDep
from app.core.rate_limit import RateLimiter
from app.core.security import hash_api_key
from app.models import ApiKey
from app.models.enums import CaseStatus, StaffDecision
from app.schemas.decisions import (
    CheckReport,
    CheckReportResponse,
    DecisionRequest,
    DecisionResponse,
    PaymentReport,
    PaymentReportResponse,
    PaymentStopConfirmation,
    PaymentStopRequest,
    Reason,
    StaffDecisionRequest,
    StaffDecisionResponse,
)
from app.services.decisions import IdempotencyConflictError, decide
from app.services.extra_checks import NoExtraCheckError, OtherResultError, report_check
from app.services.held_payments import NotHeldError, ask_about_payment
from app.services.payment_reviews import NotAPaymentError, report_payment
from app.services.payment_stops import stop_for_client
from app.services.transactions import TransactionNotFoundError

router = APIRouter(prefix="/v1", tags=["decisions"])

ACTIVE_KEY = select(ApiKey.id).where(
    ApiKey.is_active,
    or_(
        ApiKey.key_hash == bindparam("hash"),
        # Replaced, with some time left to switch.
        and_(ApiKey.old_key_hash == bindparam("hash"), ApiKey.old_key_until > func.now()),
    ),
)

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def get_api_key_id(
    session: SessionDep,
    key: Annotated[str | None, Security(_api_key_header)],
) -> UUID:
    if key:
        key_id = await session.scalar(ACTIVE_KEY, {"hash": hash_api_key(key)})
        if key_id:
            return key_id
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "A valid X-API-Key header is required.")


ApiKeyId = Annotated[UUID, Depends(get_api_key_id)]


def _check_rate(limiter: RateLimiter, api_key_id: UUID) -> None:
    if wait := limiter.wait_seconds(api_key_id):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests with this API key. Please slow down and try again.",
            headers={"Retry-After": str(wait)},
        )


TOO_MANY = {"description": "Too many requests. Wait for the seconds in Retry-After"}
NOT_FOUND = {"description": "No decision with this ID was made for this API key"}


@router.post(
    "/decisions",
    responses={409: {"description": "Idempotency key reused"}, 429: TOO_MANY},
)
async def create_decision(
    body: DecisionRequest,
    request: Request,
    session: SessionDep,
    api_key_id: ApiKeyId,
    idempotency_key: Annotated[str, Header(pattern=r"^[\x21-\x7E]{1,255}$")],
) -> DecisionResponse:
    """Score an event. Send the same Idempotency-Key again to retry safely."""
    _check_rate(request.app.state.rate_limiter, api_key_id)
    try:
        decision = await decide(
            session,
            request.app.state.counters,
            api_key_id,
            idempotency_key,
            body,
            # Not with SettingsDep, which would switch threads for every payment.
            decide_hours=request.app.state.settings.case_decide_hours,
        )
    except IdempotencyConflictError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This Idempotency-Key was already used for a different request.",
        ) from None
    return DecisionResponse(
        decision_id=decision.id,
        outcome=decision.outcome,
        reasons=[Reason.model_validate(reason) for reason in decision.reasons],
    )


@router.post(
    "/check-results",
    responses={
        404: NOT_FOUND,
        409: {"description": "The check already ended with another result"},
        429: TOO_MANY,
    },
)
async def create_check_result(
    body: CheckReport, request: Request, session: SessionDep, api_key_id: ApiKeyId
) -> CheckReportResponse:
    """Say how the extra check ended for a payment that was challenged. Do this first, and send the
    money only if `go_ahead` is true.

    It is false if the check wasn't passed, or if the customer has stopped their payments since.
    Sending the same result again gives the same answer, so it is safe to retry. The result can't
    be changed. If the customer tries again, ask for a new decision.
    """
    _check_rate(request.app.state.check_limiter, api_key_id)
    try:
        check = await report_check(session, api_key_id, body.decision_id, body.result)
    except TransactionNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No decision with this ID was made for this API key."
        ) from None
    except NoExtraCheckError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only a payment that was challenged can have a check result.",
        ) from None
    except OtherResultError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This check already ended with another result. Ask for a new decision to try again.",
        ) from None
    return CheckReportResponse(
        decision_id=check.decision_id,
        result=check.result,
        go_ahead=check.went_ahead,
        reported_at=check.created_at,
    )


@router.post(
    "/staff-decisions",
    responses={404: NOT_FOUND, 429: TOO_MANY},
)
async def ask_staff_decision(
    body: StaffDecisionRequest, request: Request, session: SessionDep, api_key_id: ApiKeyId
) -> StaffDecisionResponse:
    """Ask what staff decided about a payment that was held. Send the money only if `go_ahead` is
    true, and only once.

    While the status is `waiting`, ask again later. Every other answer is final, and asking again
    gives the same one, so it is safe to retry. If nobody decides before `decide_by`, the status is
    `expired` and the payment can't go ahead any more.

    `go_ahead` can be false for an approved payment, if the customer has stopped their payments or
    it was marked as fraud since. Blocked payments never go ahead, so they have no answer here.
    """
    _check_rate(request.app.state.staff_decision_limiter, api_key_id)
    try:
        answer = await ask_about_payment(session, api_key_id, body.decision_id)
    except TransactionNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No decision with this ID was made for this API key."
        ) from None
    except NotHeldError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only a payment that was held waits for staff."
        ) from None
    return StaffDecisionResponse(
        decision_id=body.decision_id,
        status=StaffDecision.WAITING
        if answer.status == CaseStatus.OPEN
        else StaffDecision(answer.status),
        go_ahead=answer.go_ahead,
        decide_by=answer.decide_by,
    )


@router.post(
    "/reports",
    responses={404: NOT_FOUND, 429: TOO_MANY},
)
async def create_report(
    body: PaymentReport, request: Request, session: SessionDep, api_key_id: ApiKeyId
) -> PaymentReportResponse:
    """Say whether a payment turned out to be fraud or genuine, however long ago it was.

    Sending the same report again changes nothing, so it is safe to retry.
    """
    _check_rate(request.app.state.report_limiter, api_key_id)
    try:
        review = await report_payment(session, api_key_id, body.decision_id, body.verdict)
    except TransactionNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No decision with this ID was made for this API key."
        ) from None
    except NotAPaymentError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only payments can be reported."
        ) from None
    return PaymentReportResponse(
        decision_id=review.decision_id, verdict=review.verdict, reported_at=review.created_at
    )


@router.post("/payment-stops", responses={429: TOO_MANY})
async def stop_payments(
    body: PaymentStopRequest, request: Request, session: SessionDep, api_key_id: ApiKeyId
) -> PaymentStopConfirmation:
    """Block every payment a customer makes, because they suspect fraud.

    Once this answers, no later payment gets through, whichever API key sends it. Payments that
    already went through aren't called back. Only staff can allow payments again. Sending this
    again while payments are stopped changes nothing, so it is safe to retry.
    """
    _check_rate(request.app.state.stop_limiter, api_key_id)
    stop = await stop_for_client(session, api_key_id, body.customer_id)
    return PaymentStopConfirmation(customer_id=body.customer_id, stopped_at=stop.created_at)
