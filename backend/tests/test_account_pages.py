"""The Accounts list, account page and money network."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Transfer
from tests.test_accounts import collect, judge, new_account, pay, review
from tests.test_dashboard_api import HELD_AMOUNT
from tests.test_payment_stops import allow, staff_stop

pytestmark = pytest.mark.usefixtures("seeded")


@pytest.fixture
def account() -> str:
    return new_account()


async def read(client: AsyncClient, path: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"/api/accounts{path}", params=params)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def age_transfers(app: FastAPI, account: str, days: float) -> None:
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Transfer)
            .where(or_(Transfer.payee_ref == account, Transfer.payer_ref == account))
            .values(moved_at=func.now() - timedelta(days=days))
        )


async def test_account_page_shows_the_last_24_hours_and_its_reviews(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    payer = new_account()
    await pay(client, payer, account, 20_000)
    await pay(client, payer, account, 20_000)
    await collect(client, account, 20_000)
    await pay(client, account, "payee_1", 47_999)

    figures = {
        "account_id": account,
        "verdict": None,
        "payments_stopped": False,
        "senders_24h": 2,
        "received_24h_paise": 60_000,
        "sent_24h_paise": 47_999,
        "passed_on_percent_24h": 79.9,
    }
    assert await read(analyst, f"/{account}") == {
        **figures,
        "reviews": [],
        "payment_stops": [],
    }

    mule = await review(analyst, account, "mule", "First")
    cleared = await review(analyst, account, "cleared", "Second")
    detail = await read(analyst, f"/{account}")
    assert detail["verdict"] == "cleared"
    assert detail["reviews"] == [cleared, mule]

    await judge(app, account, "cleared", expires_at=func.now() - timedelta(minutes=1))
    detail = await read(analyst, f"/{account}")
    assert (detail["verdict"], len(detail["reviews"])) == (None, 3)

    await age_transfers(app, account, 1.01)
    detail = await read(analyst, f"/{account}")
    assert (detail["senders_24h"], detail["received_24h_paise"]) == (0, 0)
    assert (detail["sent_24h_paise"], detail["passed_on_percent_24h"]) == (0, 0)


async def test_list_filters(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    """Four accounts that share the start of their ID, each in a different state."""
    busy, quiet, mule, cleared = (f"{account}_{name}" for name in ("busy", "quiet", "mule", "ok"))
    await collect(client, quiet, 90_000)
    await collect(client, busy, 100, 100)
    await pay(client, mule, "payee_1")
    await pay(client, cleared, "payee_1")
    await judge(app, mule, "cleared")
    await judge(app, mule, "mule")
    await judge(app, cleared, "cleared")
    await judge(app, quiet, "cleared", expires_at=func.now() - timedelta(days=1))

    async def ids(**params: Any) -> list[str]:
        items = (await read(analyst, "", **({"account": account} | params)))["items"]
        return [item["account_id"] for item in items]

    assert await ids() == [busy, quiet]  # the most senders first, not the most money
    assert await ids(show="mule") == [mule]
    assert await ids(show="cleared") == [cleared]
    assert await ids(show="all") == [busy, quiet, mule, cleared]
    assert await ids(show="all", account=account[1:]) == []
    assert await ids(show="all", account="cust%") == []  # typed characters are not wildcards

    # Whatever staff decided about the account itself, its payments can be stopped.
    for name in (quiet, mule):
        assert (await staff_stop(analyst, name)).status_code == 201
    assert await ids(show="stopped") == [quiet, mule]
    everyone = await read(analyst, "", account=account, show="all")
    assert [
        (item["account_id"], item["verdict"], item["payments_stopped"])
        for item in everyone["items"]
    ] == [
        (busy, None, False),
        (quiet, None, True),
        (mule, "mule", True),
        (cleared, "cleared", False),
    ]
    await allow(analyst, quiet)
    assert await ids(show="stopped") == [mule]

    page = await read(analyst, "", account=account, show="all", page=2, page_size=3)
    assert [item["account_id"] for item in page["items"]] == [cleared]
    assert (page["total"], page["page"], page["page_size"]) == (4, 2, 3)

    await age_transfers(app, busy, 2)
    assert await ids() == [quiet]


async def test_network_shows_both_sides(
    app: FastAPI, client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    small, large, receiver = new_account(), new_account(), new_account()
    await pay(client, small, account, 100)
    await pay(client, large, account, 300)
    await pay(client, large, account, 400)
    await pay(client, account, receiver, 500)
    await pay(client, account, small, 50)  # someone can be on both sides
    await judge(app, receiver, "mule")
    # Money that was stopped is not in the picture.
    await pay(client, new_account(), account, HELD_AMOUNT)

    network = await read(analyst, f"/{account}/network")

    def side(name: str) -> list[tuple[Any, ...]]:
        keys = ("account_id", "payments", "amount_paise", "verdict")
        return [tuple(link[key] for key in keys) for link in network[name]]

    assert side("senders") == [(large, 2, 700, None), (small, 1, 100, None)]
    assert side("receivers") == [(receiver, 1, 500, "mule"), (small, 1, 50, None)]
    assert (network["senders_total"], network["receivers_total"]) == (2, 2)

    await age_transfers(app, account, 3)
    for time_range, count in [("24h", 0), ("7d", 2), ("all", 2)]:
        network = await read(analyst, f"/{account}/network", range=time_range)
        assert len(network["senders"]) == network["senders_total"] == count


@pytest.mark.parametrize(
    ("senders", "receivers", "shown"),
    [(60, 0, (50, 0)), (60, 3, (47, 3)), (40, 40, (25, 25)), (10, 60, (10, 40))],
)
async def test_network_shows_at_most_50_accounts(
    app: FastAPI,
    client: AsyncClient,
    analyst: AsyncClient,
    account: str,
    senders: int,
    receivers: int,
    shown: tuple[int, int],
) -> None:
    await collect(client, account, *[100] * senders)
    # Straight into the table, because so many payments in a row would be blocked.
    decisions = [await pay(client, new_account(), new_account(), 100) for _ in range(receivers)]
    async with AsyncSession(app.state.engine) as session, session.begin():
        await session.execute(
            update(Transfer).where(Transfer.decision_id.in_(decisions)).values(payer_ref=account)
        )
    network = await read(analyst, f"/{account}/network")
    assert (len(network["senders"]), len(network["receivers"])) == shown
    assert (network["senders_total"], network["receivers_total"]) == (senders, receivers)


async def test_an_account_can_have_any_id_the_api_accepts(
    client: AsyncClient, analyst: AsyncClient
) -> None:
    account = f"upi:ravi.k-{uuid4()}@bank_1"
    await collect(client, account, 100)
    assert (await read(analyst, f"/{account}"))["account_id"] == account
    assert (await read(analyst, f"/{account}/network"))["senders_total"] == 1


async def test_reading_needs_a_session_and_a_known_account(
    client: AsyncClient, analyst: AsyncClient, account: str
) -> None:
    for path in ("", f"/{account}", f"/{account}/network"):
        assert (await client.get(f"/api/accounts{path}")).status_code == 401
    for path in (f"/{account}", f"/{account}/network"):
        assert (await analyst.get(f"/api/accounts{path}")).status_code == 404
    for query in ("?show=maybe", "?page=0", f"/{account}/network?range=1y", "/a%20b"):
        assert (await analyst.get(f"/api/accounts{query}")).status_code == 422
