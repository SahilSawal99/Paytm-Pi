# /// script
# requires-python = ">=3.13"
# dependencies = ["httpx>=0.28", "trustme>=1.2"]
# ///
"""Try the whole server setup on your own computer: uv run server/check/check.py

Builds and starts everything in docker-compose.server.yml under another name, on ports 8080 and
8443, with made-up passwords. Your own data isn't touched, and everything is removed at the end.

    --keep    leave it running, to look around
"""

import argparse
import asyncio
import base64
import importlib.util
import json
import os
import random
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import httpx
import trustme

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "riskshield-server-check"
DOMAIN = "riskshield.test"
SITE = f"https://{DOMAIN}:8443"
ORIGIN = {"Origin": f"https://{DOMAIN}"}
APPLIED_AT_ONCE = "Exactly one paisa"
# Fails to sign in while claiming to have another address, then prints its real one.
SIGN_IN_FROM_INSIDE = f"""
process.env.NODE_TLS_REJECT_UNAUTHORIZED = "0";
fetch("https://{DOMAIN}/api/auth/login", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "X-Forwarded-For": "203.0.113.9" }},
  body: JSON.stringify({{ email: "visitor@example.com", password: "guess" }}),
}}).then(async (answer) => {{
  const {{ address }} = await require("node:dns/promises").lookup(require("node:os").hostname());
  console.log(answer.status === 401 ? address : `status ${{answer.status}}`);
}});
"""


def docker(*command: str) -> list[str]:
    result = subprocess.run(  # noqa: S603
        ["docker", *command],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


class Server:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.settings = self._write_settings()
        self.environment = {
            name: value for name, value in os.environ.items() if name not in self.settings
        }

    def _write_settings(self) -> dict[str, str]:
        """The server's template with every value filled in, as docs/server.md describes."""
        settings = {}
        for line in (ROOT / ".env.server.example").read_text().splitlines():
            if line and not line.startswith("#"):
                name, _, value = line.partition("=")
                settings[name] = secrets.token_hex(24) if value == "change-me" else value
        del settings["COMPOSE_FILE"]
        webhook = f"/services/{secrets.token_hex(12)}"
        settings |= {
            "DOMAIN": DOMAIN,
            "ACME_SERVER": "https://pebble:14000/dir",
            "CASE_TAKE_HOURS": "3",
            "CASE_DECIDE_HOURS": "30",
            "RULE_APPROVALS": "true",
            "CHECK_FOLDER": str(self.folder),
            "SLACK_WEBHOOK_URL": f"https://hooks.slack.com{webhook}",
            "WEBHOOK_PATH": webhook,
            "PAYMENT_SYSTEM_URL": "https://pay.example.com/riskshield",
            "CLAUDE_API_KEY": secrets.token_hex(16),
            "PAYMENT_SYSTEM_SECRET": f"whsec_{base64.b64encode(secrets.token_bytes(32)).decode()}",
            "BACKUP_FOLDER": str(self.folder / "backups"),
            "BACKUP_BUCKET": "riskshield",
            "BACKUP_ENDPOINT": "http://storage:9000",
            "BACKUP_PROVIDER": "Rclone",
            "BACKUP_ACCESS_KEY": secrets.token_hex(8),
            "BACKUP_SECRET_KEY": secrets.token_hex(16),
        }
        lines = [f"{name}={value}\n" for name, value in settings.items()]
        (self.folder / "env").write_text("".join(lines))
        return settings

    def compose(self, *command: str, check: bool = True, quiet: bool = True) -> str:
        result = subprocess.run(  # noqa: S603
            [
                *("docker", "compose", "--project-name", PROJECT),
                *("--env-file", str(self.folder / "env")),
                *("--file", "docker-compose.server.yml"),
                *("--file", "server/check/docker-compose.yml"),
                *command,
            ],
            cwd=ROOT,
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if quiet else None,
            stderr=subprocess.PIPE if quiet else None,
            text=True,
            check=False,
        )
        if check and result.returncode != 0:
            raise RuntimeError(f"{' '.join(command)} failed\n{result.stdout}\n{result.stderr}")
        return (result.stdout or "") + (result.stderr or "")

    def sql(self, query: str) -> str:
        user, database = self.settings["POSTGRES_USER"], self.settings["POSTGRES_DB"]
        command = ["psql", "-U", user, "-d", database, "-Atc", query]
        return self.compose("exec", "-T", "db", *command).strip()

    def containers(self) -> list[dict[str, Any]]:
        lines = self.compose("ps", "--format", "json").splitlines()
        return [json.loads(line) for line in lines if line.startswith("{")]


class Report:
    def __init__(self) -> None:
        self.failed = 0

    def __call__(self, what: str, ok: object, found: object = "") -> None:
        self.failed += not ok
        print(f"{'ok    ' if ok else 'FAILED'}  {what}{'' if ok else f'  (found: {found})'}")


def pretend_the_domain_is_here() -> None:
    real = socket.getaddrinfo

    def look_up(host: Any, *args: Any, **kwargs: Any) -> Any:
        return real("127.0.0.1" if host in (DOMAIN, DOMAIN.encode()) else host, *args, **kwargs)

    socket.getaddrinfo = look_up


def trust_only_the_test_authority() -> ssl.SSLContext:
    """So a self-made certificate would be refused, as it is by a browser."""
    # Pebble's own address uses a certificate for "localhost" that nothing trusts.
    answer = httpx.get("https://localhost:15000/roots/0", verify=False)  # noqa: S501
    return ssl.create_default_context(cadata=answer.text)


def load_simulator() -> ModuleType:
    sys.path.append(str(ROOT / "simulator"))
    spec = importlib.util.spec_from_file_location("simulator_run", ROOT / "simulator" / "run.py")
    if not spec or not spec.loader:
        raise RuntimeError("The simulator is missing.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def wait_for_certificate(client: httpx.AsyncClient) -> bool:
    for _ in range(60):
        try:
            return (await client.get("/health")).status_code == 200
        except httpx.TransportError:
            await asyncio.sleep(0.5)
    return False


async def sign_in(client: httpx.AsyncClient, server: Server) -> httpx.Response:
    body = {
        "email": server.settings["SEED_ADMIN_EMAIL"],
        "password": server.settings["SEED_ADMIN_PASSWORD"],
    }
    return await client.post("/api/auth/login", json=body, headers=ORIGIN)


def decision(customer: str) -> dict[str, Any]:
    return {
        "type": "login",
        "success": True,
        "customer_id": customer,
        "device_id": f"dev_{customer}",
        "occurred_at": "2026-01-01T00:00:00Z",
    }


async def check_front_door(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    plain = await client.get(f"http://{DOMAIN}:8080/login")
    location = plain.headers.get("location", "")
    report("http goes to https", plain.is_redirect and location.startswith("https://"), location)
    report("the certificate is trusted for this address", await wait_for_certificate(client))

    page = await client.get("/login")
    report("the dashboard opens", page.status_code == 200, page.status_code)
    report("browsers are told to always use https", "strict-transport-security" in page.headers)
    # The page starts as a loading screen, which then moves on.
    signed_out = (await client.get("/")).text
    moves_on = "NEXT_REDIRECT;replace;/login" in signed_out and "Sign out" not in signed_out
    report("signed-out visitors only get sent to the sign-in page", moves_on)
    for path in ("/docs", "/openapi.json"):
        status = (await client.get(path)).status_code
        report(f"{path} isn't public", status in (307, 404), status)

    published = [
        (container["Service"], port["PublishedPort"])
        for container in server.containers()
        for port in container["Publishers"] or []
        if port["PublishedPort"]
    ]
    services = {service for service, _ in published} - {"pebble"}
    report("only the proxy can be reached from outside", services == {"proxy"}, published)
    users = {
        name: server.compose("exec", "-T", name, "id", "-u").strip()
        for name in ("api", "web", "alerts", "messages", "summaries", "backup")
    }
    report("our code doesn't run as root", "0" not in users.values(), users)


async def check_sign_in(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    answer = await sign_in(client, server)
    report("the admin can sign in", answer.status_code == 200, answer.text)
    cookie = answer.headers.get("set-cookie", "").lower()
    report("the cookie is https-only", "secure" in cookie and "httponly" in cookie, cookie)
    home = await client.get("/")
    works = home.status_code == 200 and server.settings["SEED_ADMIN_EMAIL"] in home.text
    report("the dashboard shows who is signed in", works, home.status_code)

    # Docker on a Mac gives every visitor the same address, so sign in from a known container.
    visitor = server.compose(
        "exec", "-T", "web", "node", "--no-warnings", "-e", SIGN_IN_FROM_INSIDE
    ).strip()
    address = server.sql("SELECT host(ip) FROM audit_log ORDER BY created_at DESC LIMIT 1")
    report("the audit log has the visitor's real address", address == visitor, (address, visitor))
    other_site = await client.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
    report("other websites can't act for them", other_site.status_code == 403)

    analyst = server.settings["SEED_ANALYST_EMAIL"]
    told = server.compose("exec", "-T", "api", "python", "-m", "app.reset_password", analyst)
    found = re.search(r"^Temporary password for \S+: (\S+)$", told, re.MULTILINE)
    async with httpx.AsyncClient(
        base_url=SITE, verify=trust_only_the_test_authority(), timeout=30
    ) as other:
        body = {"email": analyst, "password": found[1] if found else "none"}
        answer = await other.post("/api/auth/login", json=body, headers=ORIGIN)
    works = answer.status_code == 200 and answer.json()["must_change_password"]
    report("a command gives someone a temporary password", works, answer.text)


async def check_api_keys(client: httpx.AsyncClient, report: Report) -> None:
    """With a key of its own. The admin is signed in."""

    async def works(key: str) -> bool:
        headers = {"X-API-Key": key, "Idempotency-Key": uuid4().hex}
        answer = await client.post("/v1/decisions", headers=headers, json=decision("cust_key"))
        return answer.status_code == 200

    added = await client.post("/api/api-keys", headers=ORIGIN, json={"name": "check"})
    old = added.json().get("key", "none")
    report("an admin can add an API key, which works at once", await works(old), added.text)
    [key] = [k for k in (await client.get("/api/api-keys")).json() if k["name"] == "check"]
    body = {"version": key["version"], "old_key_stops": "now"}
    answer = await client.post(f"/api/api-keys/{key['id']}/replace", headers=ORIGIN, json=body)
    new = answer.json().get("key", "none")
    report("a replaced key is refused at once", not await works(old) and await works(new))


async def check_rules(client: httpx.AsyncClient, report: Report) -> None:
    rule = (await client.get("/api/rules")).json()[0]
    path = f"/api/rules/{rule['id']}"
    off = {"enabled": False, "reason": "To try it out"}
    answer = await client.patch(f"{path}/status", json=off)
    same = (await client.get(path)).json() == rule
    works = answer.status_code == 202 and same
    report("a change to a rule waits for another admin, as the settings say", works, answer.text)
    [change] = (await client.get("/api/rule-changes")).json()
    await client.post(f"/api/rule-changes/{change['id']}/withdraw", headers=ORIGIN)
    # For check_alerts. No payment here is this small.
    at_once = {
        "name": APPLIED_AT_ONCE,
        "category": "transaction_fraud",
        "event_type": "payment",
        "condition": {"all": [{"field": "amount_paise", "op": "eq", "value": 1}]},
        "outcome": "challenge",
        "enabled": True,
        "reason": "An emergency",
        "apply_now": True,
    }
    answer = await client.post("/api/rules", headers=ORIGIN, json=at_once)
    works = answer.status_code == 201 and answer.json()["enabled"]
    report("in an emergency, a change counts at once", works, answer.text)


async def check_decisions(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    simulator = load_simulator()
    rng = random.Random(5)  # noqa: S311
    stories = simulator.plan(rng, normal=300, attacks=16)
    key = server.settings["SEED_API_KEY"]
    started = time.monotonic()
    await simulator.simulate(client, key, stories, rng, show=lambda _: None)
    seconds = time.monotonic() - started
    attacks = [story for story in stories if story.attack]
    ordinary = [story for story in stories if not story.attack]
    missed = [story.attack for story in attacks if not story.caught]
    passed = [story.attack for story in attacks if any(story.checks)]
    stopped = [story.lookalike for story in ordinary if story.disturbed]
    deposits = [story.lookalike for story in ordinary if story.lookalike == "Rent deposit"]
    works = len(passed) == 2 and missed == passed
    report("only the thieves who pass an extra check get through", works, (missed, passed))
    failed = [
        story.outcomes
        for story in attacks
        if story.attack == "Unusually large payment" and not any(story.checks)
    ]
    works = failed == [["challenge", "challenge", "challenge", "hold"]]
    report("the thief who fails is checked again, and then held", works, failed)
    report("no ordinary activity is stopped except rent deposits", stopped == deposits, stopped)

    await simulator.report(client, key, stories)
    expected = simulator.expected(stories)
    # Longer ago there are the made-up customers' past payments.
    results = (await client.get("/api/results?range=24h")).json()
    right = {
        "fraud_stopped": "Held or blocked",
        "fraud_stopped_by_check": simulator.FAILED_CHECK,
        "fraud_allowed": "Allowed",
        "fraud_passed_check": "Passed the extra check",
        "genuine": "Genuine payments",
        "stopped_by_customer": "Stopped by the customer",
    }
    found = {
        figure: (results[figure]["payments"], len(expected[line])) for figure, line in right.items()
    }
    matches = all(shown == true for shown, true in found.values())
    report("the Results page matches what the simulator knows", matches, found)

    several = [story for story in attacks if story.attack == simulator.SEVERAL_ACCOUNTS]
    await check_devices(client, key, simulator, several, report)

    timing = server.sql(
        "SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms)::numeric, 1),"
        " round(percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms)::numeric, 1)"
        " FROM decisions"
    ).split("|")
    print(f"        {sum(len(s.events) for s in stories)} requests in {seconds:.0f} seconds.")
    print(f"        Half took under {timing[0]} ms in the API, 99% under {timing[1]} ms.")


async def check_devices(
    client: httpx.AsyncClient, key: str, simulator: ModuleType, thefts: list[Any], report: Report
) -> None:
    """Two thieves each used one device for several stolen accounts. The admin is signed in."""
    accounts = {
        story.events[0].device: len({event.customer for event in story.events}) for story in thefts
    }
    listed = (await client.get("/api/devices?show=unreviewed")).json()["items"]
    found = {
        item["device_id"]: item["customers_with_fraud_30d"]
        for item in listed
        if item["customers_with_fraud_30d"] > 1
    }
    works = len(accounts) == 2 and found == accounts
    report("the devices of thieves are listed, with all their victims", works, (found, accounts))

    # The second thief passes every extra check.
    device = thefts[1].events[0].device
    body = {"verdict": "fraud", "note": "Used for several stolen accounts"}
    marked = await client.post(f"/api/devices/{device}/review", headers=ORIGIN, json=body)
    next_theft = simulator.payment("cust_next", device, 100)
    outcome = (await simulator.send(client, key, next_theft))["outcome"]
    works = marked.status_code == 201 and outcome == "block"
    report("a device that staff marked can't be used for payments", works, (marked.text, outcome))


async def check_alerts(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    """The simulator has just sent payments, some of them until the customer stopped them all."""

    def messages() -> list[str]:
        lines = server.compose("logs", "--no-log-prefix", "slack").splitlines()
        return [json.loads(line) for line in lines if line.startswith('"')]

    test = ["exec", "-T", "alerts", "python", "-m", "app.alerts", "--test"]
    told = server.compose(*test, check=False)
    arrived = [text for text in messages() if text.startswith("*Test message:*")]
    report("a test message reaches Slack", "Sent." in told and len(arrived) == 1, told)

    me = (await client.get("/api/auth/me")).json()["email"]
    # Taking a case takes all of its customer's, so these are of two customers.
    waiting = (await client.get("/api/cases/waiting?taken=nobody")).json()["items"][:2]
    taken = (await client.post(f"/api/cases/{waiting[0]['case_id']}/take", json={})).json()
    left = datetime.fromisoformat(taken["taken_until"]) - datetime.now(UTC)
    works = taken["taken_by"] == me and timedelta(hours=2.9) < left <= timedelta(hours=3)
    report("a case can be taken, for as long as the settings say", works, taken)
    ids = ", ".join(f"'{customer['case_id']}'" for customer in waiting)
    server.sql(f"UPDATE cases SET created_at = now() - interval '5 hours' WHERE id IN ({ids})")  # noqa: S608

    # It looks when it starts, and then every minute.
    server.compose("restart", "alerts")
    found: dict[str, Any] = {}
    alerts: dict[str, Any] = {}
    for _ in range(60):
        await asyncio.sleep(0.5)
        found = (await client.get("/api/alerts")).json()
        alerts = {item["kind"]: item for item in found["items"] if item["slack"] == "sent"}
        if {"kill_switch", "cases_waiting", "rule_applied"} <= alerts.keys():
            break
    alert = alerts.get("kill_switch")
    works = found["running"] and alert
    report("a used kill switch is noticed, and sent to Slack", works, found)
    sent = [text for text in messages() if text.startswith("*Kill switch used:*")]
    link = f"<https://{DOMAIN}/alerts|"
    works = len(sent) == 1 and alert and alert["message"] in sent[0] and link in sent[0]
    report("Slack got it once, with a link to the dashboard", works, sent)
    accounts = [account["account_id"] for account in alert["accounts"]] if alert else []
    hidden = accounts and not any(account in text for account in accounts for text in messages())
    report("Slack isn't told whose payments were stopped", hidden, accounts)
    sent = [text for text in messages() if text.startswith("*Cases waiting:*")]
    text = "2 cases have been open for more than 4 hours. Nobody has taken 1 of them."
    works = len(sent) == 1 and text in sent[0]
    report("Slack is told how many waiting cases nobody has taken", works, sent)
    sent = [text for text in messages() if text.startswith("*Rule changed without approval:*")]
    changes = alerts["rule_applied"]["rule_changes"] if "rule_applied" in alerts else []
    works = len(sent) == 1 and APPLIED_AT_ONCE in sent[0]
    works = works and [change["asked_by"] for change in changes] == [me]
    report("Slack is told which rule was changed without approval", works, (sent, changes))
    secret = (me, "An emergency")
    hidden = not any(word in text for word in secret for text in messages())
    report("Slack isn't told who did that and why, or who has the other cases", hidden)


async def check_held_payment(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    """The payment system asks by itself, and also when it is told that staff approved it."""

    def said() -> str:
        return server.compose("logs", "--no-log-prefix", "payments")

    test = ["exec", "-T", "messages", "python", "-m", "app.messages", "--test"]
    told = server.compose(*test, check=False)
    works = "accepted it" in told and "a message of the type test" in said()
    report("a test message reaches the payment system", works, (told, said()))

    key = {"X-API-Key": server.settings["SEED_API_KEY"]}

    async def hold(customer: str) -> tuple[str, str]:
        """The IDs of the decision and the case."""
        payment = {
            **decision(customer),
            "type": "payment",
            "amount_paise": 2_500_000,
            "payee_id": "payee_held",
        }
        del payment["success"]
        held = await client.post(
            "/v1/decisions", json=payment, headers=key | {"Idempotency-Key": uuid4().hex}
        )
        decision_id: str = held.json()["decision_id"]
        found = (await client.get(f"/api/transactions/{decision_id}")).json()
        return decision_id, found["case"]["id"]

    async def heard(lines: list[str]) -> bool:
        for _ in range(20):
            if all(line in said() for line in lines):
                break
            await asyncio.sleep(0.5)
        return all(said().count(line) == 1 for line in lines)

    decision_id, case_id = await hold("cust_held")
    question = {"decision_id": decision_id}
    before = (await client.post("/v1/staff-decisions", json=question, headers=key)).json()
    left = datetime.fromisoformat(before["decide_by"]) - datetime.now(UTC)
    works = before["status"] == "waiting" and not before["go_ahead"]
    works = works and timedelta(hours=29.9) < left <= timedelta(hours=30)
    report("a held payment waits, for as long as the settings say", works, before)

    await client.post(f"/api/cases/{case_id}/approve")
    works = await heard([f"{decision_id}: approved, so the money would be sent now"])
    report("it is told when staff approve it, asks, and hears yes", works, said())
    after = (await client.post("/v1/staff-decisions", json=question, headers=key)).json()
    works = after["status"] == "approved" and after["go_ahead"]
    report("asking again gives the same answer", works, after)

    several = [await hold("cust_several") for _ in range(3)]
    waiting = (await client.get("/api/cases/waiting?page_size=100")).json()["items"]
    lines = [line["held"] for line in waiting if line["customer_id"] == "cust_several"]
    chosen = {"case_ids": [case_id for _, case_id in several[:2]]}
    rejected = await client.post("/api/cases/reject", json=chosen)
    left = (await client.get(f"/api/cases/{several[2][1]}")).json()
    works = lines == [3] and rejected.is_success and left["open_cases"] == 1
    report("a customer's payments are one line, and two are rejected at once", works, rejected.text)
    works = await heard([f"{each}: rejected, so the money stays" for each, _ in several[:2]])
    report("the payment system is told about each of the two", works, said())


async def check_summaries(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    def got() -> str:
        """Everything that Claude was sent."""
        return server.compose("logs", "--no-log-prefix", "claude")

    test = ["exec", "-T", "summaries", "python", "-m", "app.summaries", "--test"]
    told = server.compose(*test, check=False)
    works = "What happened: This is only a pretend summary." in told
    report("a test summary comes from Claude", works, told)

    waiting = (await client.get("/api/cases/waiting?page_size=100")).json()["items"]
    case_id = next(each["case_id"] for each in waiting if each["customer_id"] == "cust_several")
    address = f"/api/cases/{case_id}/summary"
    asked = await client.post(address, json={})
    state: dict[str, Any] = {}
    for _ in range(40):
        state = (await client.get(address)).json()
        if state["summary"]:
            break
        await asyncio.sleep(0.5)
    summary = state["summary"] or {}
    works = asked.is_success and "1 payment, ₹25,000" in summary.get("what_happened", "")
    works = works and summary["names"]["payee A"] == "payee_held"
    report("staff ask for a summary of a customer's payments, and get it", works, (asked, state))
    ids = ("cust_several", "payee_held", server.settings["SEED_ADMIN_EMAIL"])
    works = "₹25,000 to payee A from device A" in got() and not any(each in got() for each in ids)
    report("Claude isn't told whose payments they are", works, got())
    logs = server.compose("logs", "api", "summaries", "claude")
    key = server.settings["CLAUDE_API_KEY"]
    in_api = server.compose("exec", "-T", "api", "env")
    report("only the program that asks Claude has the key", key not in logs + in_api)


async def flood(
    client: httpx.AsyncClient, times: int, path: str, headers: dict[str, str], body: Any
) -> Counter[int]:
    async def one() -> int:
        extra = {"Idempotency-Key": uuid4().hex}
        return (await client.post(path, json=body, headers=headers | extra)).status_code

    return Counter(await asyncio.gather(*(one() for _ in range(times))))


async def urgent_requests_until(
    done: asyncio.Task[Any], key: dict[str, str]
) -> tuple[Counter[int], Counter[int]]:
    """Stops and check results, while others flood the API.

    On a connection of its own, or each request would wait behind the flood's.
    """
    stops: Counter[int] = Counter()
    checks: Counter[int] = Counter()
    # No payment has this ID, and only the API itself can say so.
    result = {"decision_id": str(uuid4()), "result": "passed"}
    async with httpx.AsyncClient(
        base_url=SITE, verify=trust_only_the_test_authority(), timeout=30
    ) as client:
        while not done.done():
            stop = await client.post(
                "/v1/payment-stops", headers=key, json={"customer_id": "cust_stop"}
            )
            stops[stop.status_code] += 1
            check = await client.post("/v1/check-results", headers=key, json=result)
            checks[check.status_code] += 1
            await asyncio.sleep(0.03)
    return stops, checks


async def check_floods(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    key = {"X-API-Key": server.settings["SEED_API_KEY"]}
    await asyncio.sleep(2)  # The simulator may have just used up what the key is allowed.
    found = await flood(client, 90, "/v1/decisions", key, decision("cust_burst"))
    report("90 decisions at once are all answered", found == {200: 90}, found)

    for _ in range(3):
        started = time.monotonic()
        flooding = asyncio.create_task(
            flood(client, 1500, "/v1/decisions", {"X-API-Key": "wrong"}, decision("c"))
        )
        stops, checks = await urgent_requests_until(flooding, key)
        found = await flooding
        seconds = time.monotonic() - started
        print(f"        1,500 requests with a wrong key took {seconds:.1f} seconds.")
        # 200 at once and 200 a second. A busy computer may send too slowly to get over that.
        if 1500 > 200 * (seconds + 1):
            break
        await asyncio.sleep(2)
    # With a little room for timing.
    most = 200 * (seconds + 1) * 1.1
    expected = found.keys() == {401, 429} and found[401] <= most
    report("a flood with a wrong key is held to the limit", expected, (found, most))
    works = stops.keys() == {200} and stops[200] >= 10
    report("a customer's payments can be stopped during the flood", works, stops)
    works = checks.keys() == {404} and checks[404] >= 10
    report("results of extra checks get through during the flood", works, checks)

    wrong = {"email": "nobody@example.com", "password": "guess"}
    found = await flood(client, 60, "/api/auth/login", ORIGIN, wrong)
    report("a flood of sign-ins is cut off", found[429] >= 45, found)

    # The API refuses a short one with 422, so only the proxy can answer 429.
    short = {"current_password": "guess", "new_password": "short"}
    found = await flood(client, 60, "/api/auth/password", ORIGIN, short)
    report("a flood of password changes is cut off", found[429] >= 45, found)

    big = await client.post("/v1/decisions", headers=key, content=b"x" * 200_000)
    report("very large requests are refused", big.status_code == 413, big.status_code)

    await asyncio.sleep(2)
    health = await client.get("/health")
    report("everything still works afterwards", health.json().get("status") == "ok", health.text)


def check_backups(server: Server, report: Report) -> None:
    here, there = server.folder / "backups", server.folder / "storage" / "riskshield"
    contents = (
        "SELECT count(*), max(received_at), (SELECT count(*) FROM payment_reviews),"
        " (SELECT count(*) FROM payment_stops), (SELECT count(*) FROM extra_checks),"
        " (SELECT count(*) FROM device_reviews), (SELECT count(sent_at) FROM case_messages),"
        " (SELECT count(content) FROM ai_summaries)"
        " FROM events"
    )
    before = server.sql(contents)
    server.compose("exec", "-T", "backup", "python", "-m", "app.backup")
    newest = max(here.glob("*.dump"))
    # It looks for files to copy when it starts, and then once a day.
    server.compose("restart", "backup")
    for _ in range(60):
        if (there / newest.name).exists():
            break
        time.sleep(0.5)
    copied = (there / newest.name).exists() and (
        (there / newest.name).read_bytes() == newest.read_bytes()
    )
    report("the backup is copied to the other storage, byte for byte", copied)
    for _ in range(60):
        health = {c["Service"]: c["Health"] for c in server.containers()}
        if health["backup"] != "starting":
            break
        time.sleep(0.5)
    report("the backup job says it is healthy", health["backup"] == "healthy", health)

    server.sql("UPDATE users SET is_active = false WHERE role = 'analyst'")
    server.sql("UPDATE api_keys SET is_active = false WHERE name = 'check'")
    server.sql("DELETE FROM transfers; DELETE FROM case_notes; DELETE FROM case_messages")
    server.sql("DELETE FROM ai_summaries; DELETE FROM cases")
    server.sql("DELETE FROM payment_reviews; DELETE FROM payment_stops; DELETE FROM extra_checks")
    server.sql("DELETE FROM decisions; DELETE FROM events; DELETE FROM device_reviews")
    restore = ["run", "--rm", "-T", "backup", "python", "-m", "app.restore"]
    refused = server.compose(*restore, "--yes", f"/app/backups/{newest.name}", check=False)
    report("a restore is refused while the API runs", "Stop the API" in refused, refused)

    server.compose("stop", "api", "alerts", "messages", "summaries")
    # As on a new server, where only the copy elsewhere is left.
    newest.unlink()
    server.compose(
        *("run", "--rm", "-T", "backup", "rclone", "copy", "elsewhere:riskshield", "/app/backups")
    )
    server.compose(*restore, "--yes", f"/app/backups/{newest.name}")
    after = server.sql(contents)
    works = before == after
    report("everything that was lost is back, from events to summaries", works, (before, after))
    off = server.sql(
        "SELECT (SELECT string_agg(role, ',') FROM users WHERE NOT is_active),"
        " (SELECT string_agg(name, ',') FROM api_keys WHERE NOT is_active)"
    )
    report("people and keys that were switched off stay off", off == "analyst|check", off)
    server.compose("up", "--detach", "--wait", "--no-build")


async def check_restarts(client: httpx.AsyncClient, server: Server, report: Report) -> None:
    signed_in = await sign_in(client, server)
    report("staff can sign in after the restore", signed_in.status_code == 200, signed_in.text)

    [api] = [c["ID"] for c in server.containers() if c["Service"] == "api"]
    crash = "import os; os.kill(-1, 9)"
    server.compose("exec", "-T", "api", "python", "-c", crash, check=False)
    works = await wait_for_api(client)
    restarts = docker("inspect", "--format", "{{.RestartCount}}", api)
    report("the API comes back by itself after a crash", works and restarts == ["1"], restarts)

    before = server.sql("SELECT count(*) FROM events")
    server.compose("down")
    server.compose("up", "--detach", "--wait", "--no-build")
    after = server.sql("SELECT count(*) FROM events")
    report("the data is still there after everything restarts", before == after, (before, after))
    me = await client.get("/api/auth/me")
    report("staff are still signed in", me.status_code == 200, me.status_code)


async def wait_for_api(client: httpx.AsyncClient) -> bool:
    for _ in range(60):
        await asyncio.sleep(0.5)
        try:
            if (await client.get("/health")).status_code == 200:
                return True
        except httpx.TransportError:
            pass
    return False


def show_memory(server: Server) -> None:
    ids = [container["ID"] for container in server.containers()]
    print("\nMemory in use:")
    for line in sorted(docker("stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}", *ids)):
        name, used, *_ = line.split()
        print(f"  {name.removeprefix(PROJECT + '-').removesuffix('-1'):<10}{used:>12}")


async def run_checks(server: Server, report: Report) -> None:
    pretend_the_domain_is_here()
    limits = httpx.Limits(max_connections=50)
    async with httpx.AsyncClient(
        base_url=SITE, verify=trust_only_the_test_authority(), timeout=30, limits=limits
    ) as client:
        await check_front_door(client, server, report)
        await check_sign_in(client, server, report)
        await check_api_keys(client, report)
        await check_rules(client, report)
        await check_decisions(client, server, report)
        await check_alerts(client, server, report)
        await check_held_payment(client, server, report)
        await check_summaries(client, server, report)
        await check_floods(client, server, report)
        check_backups(server, report)
        show_memory(server)
    # Pebble makes a new authority each time it starts, so the last part can't check who signed.
    async with httpx.AsyncClient(base_url=SITE, verify=False, timeout=30) as client:  # noqa: S501
        await check_restarts(client, server, report)


def main() -> None:
    parser = argparse.ArgumentParser(description="Try the server setup on your own computer.")
    parser.add_argument("--keep", action="store_true", help="leave it running at the end")
    keep = parser.parse_args().keep

    folder = Path(tempfile.mkdtemp(prefix="riskshield-check-")).resolve()
    (folder / "backups").mkdir(mode=0o700)
    if sys.platform == "linux" and os.geteuid() == 0:
        # As docs/server.md says. On a Mac, Docker takes care of it.
        os.chown(folder / "backups", 1000, 1000)
    (folder / "storage" / "riskshield").mkdir(parents=True)
    (folder / "authority").mkdir()
    authority = trustme.CA()
    authority.cert_pem.write_to_path(folder / "authority" / "authority.pem")
    for name, address in (
        ("slack", "hooks.slack.com"),
        ("payments", "pay.example.com"),
        ("claude", "api.anthropic.com"),
    ):
        certificate = authority.issue_cert(address).private_key_and_cert_chain_pem
        certificate.write_to_path(folder / "authority" / f"{name}.pem")
    server, report = Server(folder), Report()
    print("Building. The first time takes a few minutes.")
    try:
        server.compose("build")
        server.compose("create", "pebble")
        server.compose("cp", "pebble:/test/certs/pebble.minica.pem", str(folder / "pebble.pem"))
        started = time.monotonic()
        server.compose("up", "--detach", "--wait")
        server.compose("run", "--rm", "-T", "seed")
        print(f"Started in {time.monotonic() - started:.0f} seconds.\n")
        asyncio.run(run_checks(server, report))
    except BaseException:
        print(server.compose("ps", "--all", check=False))
        print(server.compose("logs", "--tail", "15", check=False))
        raise
    finally:
        if keep:
            print(f"\nStill running at {SITE}. Settings: {folder / 'env'}")
        else:
            # The profile makes it remove the one-time "seed" step as well.
            server.compose(
                *("--profile", "setup", "down", "--volumes", "--rmi", "local"), check=False
            )
            shutil.rmtree(folder, ignore_errors=True)
    print(f"\n{f'{report.failed} FAILED' if report.failed else 'Everything works.'}")
    sys.exit(1 if report.failed else 0)


if __name__ == "__main__":
    main()
