"""Telling the payment system that it can ask about a held payment now. app/messages.py does that.

A message only says which payment. What staff decided is the answer to the question, so a false,
late or repeated message can't release money. Without any message, asking works just the same.

Nothing stays locked while a message is sent, because the payment system may ask before it answers
the message, and asking locks the case.
"""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta
from typing import Any, NamedTuple
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Case, CaseMessage

# What the program calls itself in PostgreSQL.
PROGRAM = "riskshield messages"
# After that, the payment system has to find out by asking.
KEEP_TRYING = timedelta(hours=24)
# How long to wait after each try that failed. The last one repeats.
PAUSES = [
    timedelta(seconds=10),
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(minutes=30),
    timedelta(hours=1),
    timedelta(hours=2),
    timedelta(hours=4),
]
# Nobody else sends a message for this long after it was claimed. Longer than a try takes.
CLAIMED_FOR = timedelta(seconds=30)
AT_ONCE = 10
SECRET_PREFIX = "whsec_"  # noqa: S105


class Message(NamedTuple):
    case_id: UUID
    decision_id: UUID
    # When staff decided, or when the time ran out.
    decided_at: datetime
    # Including the one that is about to happen.
    tries: int


async def claim_messages(session: AsyncSession) -> list[Message]:
    """The next ones to send, oldest first. If this program runs twice, only one of them gets each.

    Leaves out payments that the payment system has asked about already.
    """
    now = func.now()
    decided_at = func.coalesce(Case.resolved_at, Case.decide_by)
    due = (
        select(Case.id, now + CLAIMED_FOR)
        .outerjoin(CaseMessage, CaseMessage.case_id == Case.id)
        .where(
            # As in the index on cases. A case that is still open has a decide_by in the future.
            Case.decide_by.is_not(None),
            Case.answered_at.is_(None),
            decided_at <= now,
            decided_at > now - KEEP_TRYING,
            CaseMessage.sent_at.is_(None),
            or_(CaseMessage.case_id.is_(None), CaseMessage.next_try_at <= now),
        )
        .order_by(decided_at, Case.id)
        .limit(AT_ONCE)
    )
    claim = insert(CaseMessage).from_select([CaseMessage.case_id, CaseMessage.next_try_at], due)
    claimed = (
        claim.on_conflict_do_update(
            index_elements=[CaseMessage.case_id],
            set_={"next_try_at": claim.excluded.next_try_at, "tries": CaseMessage.tries + 1},
            # Not if another program has claimed it since.
            where=CaseMessage.sent_at.is_(None) & (CaseMessage.next_try_at <= now),
        )
        .returning(CaseMessage.case_id, CaseMessage.tries)
        .cte("claimed")
    )
    rows = await session.execute(
        select(Case.id, Case.decision_id, decided_at, claimed.c.tries)
        .join(claimed, claimed.c.case_id == Case.id)
        .order_by(decided_at, Case.id)
    )
    return [Message(*row) for row in rows]


async def save_result(session: AsyncSession, message: Message, *, arrived: bool) -> None:
    pause = PAUSES[min(message.tries, len(PAUSES)) - 1]
    result: dict[str, Any] = (
        {"sent_at": func.now()} if arrived else {"next_try_at": func.now() + pause}
    )
    await session.execute(
        update(CaseMessage).where(CaseMessage.case_id == message.case_id).values(result)
    )


def body_of(kind: str, at: datetime, data: dict[str, str]) -> bytes:
    content = {"type": kind, "timestamp": at.isoformat(), "data": data}
    return json.dumps(content, separators=(",", ":")).encode()


def signed_headers(secret: str, message_id: str, seconds: int, body: bytes) -> dict[str, str]:
    """As in the Standard Webhooks specification, which has libraries for checking them."""
    key = base64.b64decode(secret.removeprefix(SECRET_PREFIX))
    signature = hmac.new(key, f"{message_id}.{seconds}.".encode() + body, hashlib.sha256).digest()
    return {
        "content-type": "application/json",
        "webhook-id": message_id,
        "webhook-timestamp": str(seconds),
        "webhook-signature": f"v1,{base64.b64encode(signature).decode()}",
    }
