"""What Claude gets for a summary, and what its answer has to pass.

Claude never gets an ID, an IP address, the name of anyone on the staff or their notes. Customers
and devices are only called "the customer", "payee A" or "device A". The names of rules are the only
text that someone typed, so nothing is sent if an ID turns up in it after all.
"""

import re
from collections.abc import Callable, Iterable
from datetime import timedelta
from decimal import Decimal
from string import ascii_uppercase
from typing import Annotated, NamedTuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import format_rupees
from app.models import Case, Customer, Device, Transfer
from app.models.enums import CaseStatus, Outcome
from app.rules.fields import RULE_FIELDS, FieldName, Number
from app.schemas.dashboard import TransactionDetail, UsualPayments
from app.services.accounts import payments_stopped
from app.services.case_status import current_status, is_open
from app.services.cases import CLOSED_AT, LATELY, URGENT_FIRST
from app.services.transactions import get_transaction

# The most urgent ones. More would cost more, and nobody reads a summary of fifty payments.
MOST_PAYMENTS = 10


OWN_ACCOUNT = "the customer's own account"

# Said in more words than on the page, where the labels and other facts make them clear.
CLEARER: dict[FieldName, Callable[[Number], str]] = {
    FieldName.NEW_PAYEE: lambda value: (
        "new payee, which means never paid before or first paid less than 24 hours ago"
        if value
        else "payee the customer has paid before"
    ),
    FieldName.TIMES_LARGEST_PAYMENT_90D: lambda value: (
        "everything sent to new payees in 24 hours, added up, is "
        + RULE_FIELDS[FieldName.TIMES_LARGEST_PAYMENT_90D].describe(value)
    ),
    FieldName.PAYER_CLEARED: lambda _: (
        "staff looked at money passing through the customer's account and found it honest"
    ),
}
# 0 only means that there was nothing to compare with, or that staff had no reason to look.
ONLY_IF_ANY = {FieldName.TIMES_LARGEST_PAYMENT_90D, FieldName.PAYER_CLEARED}

Part = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class SummaryText(BaseModel):
    """What Claude writes."""

    model_config = ConfigDict(extra="forbid")

    what_happened: Part
    unusual: Part
    check_first: Part


class CustomerFacts(NamedTuple):
    # The only part that Claude gets.
    text: str
    # All of the customer's open cases, also if there are too many to describe.
    case_ids: list[UUID]
    # Who "payee A" and "device A" are.
    names: dict[str, str]
    # What must not be in the text.
    private: frozenset[str]


async def collect_facts(session: AsyncSession, customer_id: UUID) -> CustomerFacts | None:
    """Nothing if the customer has no open cases."""
    open_cases = (
        await session.execute(
            select(Case.id, Case.decision_id)
            .where(Case.customer_id == customer_id, is_open())
            .order_by(*URGENT_FIRST)
        )
    ).all()
    if not open_cases:
        return None
    payments = [
        await get_transaction(session, decision_id) for _, decision_id in open_cases[:MOST_PAYMENTS]
    ]
    payments.sort(key=lambda payment: (payment.received_at, payment.decision_id))
    [customer_ref] = {payment.customer_id for payment in payments}
    payees = _letters("payee", (payment.payee_id for payment in payments), customer_ref)
    devices = _letters("device", (payment.device_id for payment in payments))

    lines = [_together(payments, len(open_cases))]
    for payee, name in payees.items():
        amounts = [payment.amount_paise or 0 for payment in payments if payment.payee_id == payee]
        if len(amounts) > 1 and len(payments) > len(amounts):
            lines.append(f"To {name}: {len(amounts)} payments, together {_rupees(amounts)}")
    lines.append(await _decided(session, customer_id))
    if await session.scalar(payments_stopped(customer_id)):
        lines.append("All payments by the customer are stopped now, until staff allow them again")
    text = ["<customer>", *lines, "</customer>"]
    before: TransactionDetail | None = None
    for payment in payments:
        text += [
            "<payment>",
            *_describe(payment, before, payees[payment.payee_id or ""], devices[payment.device_id]),
            "</payment>",
        ]
        before = payment

    rules = {reason.rule for payment in payments for reason in payment.reasons}
    private = {
        value
        for payment in payments
        for value in (
            payment.customer_id,
            payment.payee_id,
            payment.device_id,
            payment.ip,
            payment.idempotency_key,
        )
        if value
    }
    return CustomerFacts(
        text="\n".join(text),
        case_ids=[case_id for case_id, _ in open_cases],
        names={
            name: ref
            for refs in (payees, devices)
            for ref, name in refs.items()
            if name != OWN_ACCOUNT
        },
        private=frozenset(private | await _known_ids(session, rules)),
    )


def _letters(kind: str, refs: Iterable[str | None], customer_ref: str = "") -> dict[str, str]:
    """What to call each of them, in the order in which they first appear."""
    names: dict[str, str] = {}
    letters = iter(ascii_uppercase)
    for ref in refs:
        if ref == customer_ref and ref:
            names[ref] = OWN_ACCOUNT
        elif ref and ref not in names:
            names[ref] = f"{kind} {next(letters)}"
    return names


def _together(payments: list[TransactionDetail], open_cases: int) -> str:
    held = sum(payment.outcome == Outcome.HOLD for payment in payments)
    parts = [
        f"{number} {kind}"
        for number, kind in (
            (held, "held, so the money waits for staff"),
            (len(payments) - held, "blocked, so the money didn't leave"),
        )
        if number
    ]
    total = _rupees(payment.amount_paise or 0 for payment in payments)
    together = "together " if len(payments) > 1 else ""
    listed = f"{_payments(len(payments))}, {together}{total}: {'; '.join(parts)}"
    if open_cases == len(payments):
        return f"Waiting for a decision by staff: {listed}"
    return (
        f"Waiting for a decision by staff: {open_cases} payments."
        f" These are the most urgent ones: {listed}"
    )


async def _decided(session: AsyncSession, customer_id: UUID) -> str:
    status = current_status()
    found = await session.execute(
        select(status, func.count())
        .where(Case.customer_id == customer_id, ~is_open(), CLOSED_AT > func.now() - LATELY)
        .group_by(status)
    )
    number: dict[str, int] = {row[0]: row[1] for row in found}
    lately = f"in the last {LATELY.days} days"
    if not number:
        return f"No other payments of the customer needed a decision by staff {lately}"
    parts = [
        f"{number[status]} {words}"
        for status, words in (
            (CaseStatus.APPROVED, "approved"),
            (CaseStatus.REJECTED, "rejected"),
            (CaseStatus.EXPIRED, "not decided in time"),
        )
        if status in number
    ]
    return f"Other payments of the customer that needed a decision {lately}: {', '.join(parts)}"


def _describe(
    payment: TransactionDetail, before: TransactionDetail | None, payee: str, device: str
) -> list[str]:
    outcome = "held" if payment.outcome == Outcome.HOLD else "blocked"
    lines = [f"{format_rupees(payment.amount_paise or 0)} to {payee} from {device}, {outcome}"]
    if before:
        lines.append(
            f"Came in {how_long(payment.received_at - before.received_at)} after the one above"
        )
    lines.append("Why it was stopped:")
    lines += [f"- {reason.rule} ({reason.message})" for reason in payment.reasons]
    facts = [
        CLEARER.get(fact.name, RULE_FIELDS[fact.name].describe)(fact.value)
        for fact in payment.facts
        # The amount is there already.
        if fact.name != FieldName.AMOUNT_PAISE and (fact.name not in ONLY_IF_ANY or fact.value)
    ]
    if facts:
        lines += ["What was known when it came in:", *(f"- {fact}" for fact in facts)]
    if payment.usual:
        lines += ["What was usual for the customer:", *_usual(payment, payment.usual, payee)]
    return lines


def _usual(payment: TransactionDetail, usual: UsualPayments, payee: str) -> list[str]:
    if usual.payments:
        lines = [f"- {_payments(usual.payments)} in 90 days, before the last 24 hours"]
    else:
        lines = ["- no payments in 90 days, before the last 24 hours"]
    if usual.largest_paise:
        times = usual.times_largest or 0
        this_one = f"{f'{times:,.1f}'.removesuffix('.0')} times that" if times >= 1 else "smaller"
        largest = format_rupees(usual.largest_paise)
        lines.append(f"- the largest of those was {largest}, and this one is {this_one}")
    if payee != OWN_ACCOUNT:
        lines.append(_paid_before(payment, usual, payee))
    return lines


def _paid_before(payment: TransactionDetail, usual: UsualPayments, payee: str) -> str:
    if not usual.payee_payments or not usual.payee_first_paid_at:
        return f"- never paid {payee} before"
    first = how_long(payment.received_at - usual.payee_first_paid_at)
    line = f"- paid {payee} before: {_payments(usual.payee_payments)}, the first {first} earlier"
    return f"{line}, and {usual.payee_fraud} marked as fraud" if usual.payee_fraud else line


def _payments(number: int) -> str:
    return f"{number:,} payment{'' if number == 1 else 's'}"


def _rupees(amounts: Iterable[int]) -> str:
    return format_rupees(sum(amounts))


def how_long(time: timedelta) -> str:
    minutes = int(time.total_seconds() // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 2 * 60:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    if minutes < 2 * 24 * 60:
        return f"{minutes // 60} hours"
    return f"{minutes // (24 * 60):,} days"


# The characters that an ID can have.
ID = re.compile(r"[A-Za-z0-9_.:@-]+")


async def _known_ids(session: AsyncSession, rules: Iterable[str]) -> set[str]:
    """Words in the names of rules that are the ID of anyone at all."""
    words = {
        part
        for rule in rules
        for word in ID.findall(rule)
        # Without the full stop at the end of a sentence, for example.
        for part in (word, word.strip(".:-"))
    }
    query = union(
        *(
            select(column).where(column.in_(words))
            for column in (Customer.external_ref, Device.external_ref, Transfer.payee_ref)
        )
    )
    return set(await session.scalars(query))


# --- Before it is sent ---

# An email address, or a phone or account number. Amounts have commas, so they aren't as long.
LOOKS_PRIVATE = re.compile(r"@|\d{9}")


def has_private_data(facts: CustomerFacts) -> bool:
    return bool(LOOKS_PRIVATE.search(facts.text)) or any(
        # Not inside of another word or number.
        re.search(rf"(?<![^\W_]){re.escape(value)}(?![^\W_])", facts.text, re.IGNORECASE)
        for value in facts.private
    )


# --- When the answer is there ---

NUMBER = re.compile(
    r"(₹|\brs\b\.?|\binr\b)?\s*"
    r"(\d+(?:,\d+)*(?:\.\d+)?)"
    r"(?:\s*(%|(?:percent|per cent|rupees?|k|hundred|thousand|lakhs?|crores?|million)\b))?",
    re.IGNORECASE,
)
WORDS = {
    word: number
    for number, word in enumerate(
        "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
        " sixteen seventeen eighteen nineteen twenty".split(),
        start=2,
    )
} | {"zero": 0, "twice": 2, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90}
WORD = re.compile(rf"\b({'|'.join(WORDS)})\b", re.IGNORECASE)
# These say how many too, but not exactly.
INEXACT = re.compile(
    r"\b(half|double[ds]?(?![ -]check)|triple[ds]?|dozens?|hundreds?|thousands?|lakhs?|crores?"
    r"|millions?)\b",
    re.IGNORECASE,
)
ADVICE = re.compile(
    r"\b(approve|approving|approval|reject|rejecting|rejection|recommend\w*)\b"
    r"|\b(?:be|get) (approved|rejected|released|refused)\b",
    re.IGNORECASE,
)
NAME = re.compile(r"\b([Pp]ayee|[Dd]evice) ([A-Z])\b")


def numbers_in(text: str) -> dict[tuple[str, Decimal], str]:
    """Each number with what it counts, such as rupees, and how it was written."""
    found = {}
    for match in NUMBER.finditer(text):
        before, digits, after = (part or "" for part in match.groups())
        unit = after.lower()
        if unit in {"%", "percent", "per cent"}:
            unit = "%"
        elif before or unit.startswith("rupee"):
            unit = "₹" if not unit or unit.startswith("rupee") else unit
        found[unit, Decimal(digits.replace(",", ""))] = match[0].strip()
    for match in WORD.finditer(text):
        found["", Decimal(WORDS[match[0].lower()])] = match[0]
    return found


def mistakes_in(answer: SummaryText, facts: CustomerFacts) -> list[str]:
    """What is wrong with it, in words that help to write a better one."""
    text = "\n".join((answer.what_happened, answer.unusual, answer.check_first))
    known, mistakes = numbers_in(facts.text), []
    inexact = {match[0].lower() for match in INEXACT.finditer(facts.text)}
    wrong = [written for number, written in numbers_in(text).items() if number not in known]
    wrong += [match[0] for match in INEXACT.finditer(text) if match[0].lower() not in inexact]
    if wrong:
        mistakes.append(f"These numbers aren't in the facts: {', '.join(dict.fromkeys(wrong))}.")
    if advice := [match[0] for match in ADVICE.finditer(text)]:
        mistakes.append(f"It tells staff what to decide: {', '.join(dict.fromkeys(advice))}.")
    names = {match[0][0].lower() + match[0][1:] for match in NAME.finditer(text)}
    if unknown := sorted(names - facts.names.keys()):
        mistakes.append(f"The facts don't mention {', '.join(unknown)}.")
    return mistakes
