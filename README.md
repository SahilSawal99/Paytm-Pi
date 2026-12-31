# RiskShield

[![Checks](https://github.com/SahilSawal99/Paytm-Pi/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/SahilSawal99/Paytm-Pi/actions/workflows/checks.yml)

A fraud decision platform. Send it a payment, login, signup or promo event and it answers
allow, challenge, hold or block, with reasons. Staff review stopped payments on a dashboard,
which also measures how much fraud was stopped and how much got through.

This is a learning project. All data is made up: never put real customer data in it.

## What you need

- Docker, running
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Node 24 or later
- Free ports: 3000, 5434, 6380 and 8000

## Set up once

From the repository root:

```bash
# Creates .env with random passwords. Does nothing if you already have one.
[ -f .env ] || perl -pe 's/=change-me/"=".substr(`openssl rand -hex 24`,0,48)/e' .env.example > .env
docker compose up -d --wait

cd backend
uv sync
uv run alembic upgrade head
uv run python -m app.seed

cd ../frontend
npm ci
```

The seed step adds one admin, one analyst, an API key, twelve rules and 200 made-up customers, each
with 15 payments from the past two months. All of these commands are safe to run again. Do that
after getting a newer version of the code, to update the packages and the database, and to add any
new starter rules.

## Start

Use two terminals, each starting from the repository root:

```bash
cd backend && uv run python -m app --reload
```

```bash
cd frontend && npm run dev
```

Your sign-in details are the `SEED_` lines in `.env`, until you change your password under
**Settings**:

```bash
grep SEED_ .env
```

Now open <http://localhost:3000>. After a restart of your computer, run
`docker compose up -d --wait` before these two.

## Try it

1. Sign in as the analyst and open **Transactions**.
2. In a third terminal, from the repository root, send about 50 seconds of traffic:

   ```bash
   uv run simulator/run.py
   ```

   Decisions appear on the page as they are made. At the end, the simulator reports how
   many attacks were caught and how much ordinary activity was stopped by mistake. The
   attacks include mule rings and emptied accounts. The ordinary activity includes busy shops and
   shared dinner bills, which look a little like mules and should not be stopped. It also includes
   rent deposits, which look just like an emptied account, so they are held by mistake.

   Some large payments get an extra check: two thefts and an honest customer's large purchase. One
   thief passes it, so that money goes. The other fails, tries smaller and smaller amounts, and is
   held in the end. There is also a thief with a new customer's stolen phone, whose payments no rule
   notices, until the customer stops them all.

   Two more thieves each use one device for several stolen accounts. Once the first victim reports
   it, every other account on that device needs an extra check. One thief fails them. The other
   passes, so only staff can stop that one, by marking the device.
3. Open **Results** and choose **Last 24 hours**. At the end of its run, the simulator reports which
   payments were fraud, as victims do in real life, and prints what that adds to this page. If you
   sent nothing else that day, the figures are the same. Longer periods include the made-up past
   payments, all of them genuine.
4. Under "What happened to fraud", choose **Allowed** or **Passed the extra check** to see fraud
   that got through.
5. Open **Cases**. Each customer has one line, whatever the number of payments. Choose one with
   several, such as "Hold × 3", and take the cases, so that colleagues see you are working on them.
   Compare each payment with what is usual for the customer, add a note, then approve or reject it.
   To reject [several at once](#decide-on-cases), tick them on the page of any of them. If "Several
   extra checks not passed" is among the reasons, there is a link to those checks.
   To see approved payments go out, add `--wait` when you start the simulator. It then keeps
   running, asks what you decided, and shows which payments it would send now.
6. Open **Accounts** and choose "Payments stopped" to find the customer with the stolen phone.
   Open the account to see their stop, and allow payments again.
7. Open **Devices**. The two at the top, with more than one victim, are the thieves'. Open one to see
   which accounts were used on it, and mark it. From then on, every payment from it is blocked.
8. To see alerts, run `cd backend && uv run python -m app.alerts` in a fourth terminal and open
   **Alerts**. Within a minute it finds that a customer stopped their payments, and usually that
   many payments were stopped too. It works [without Slack](#alerts).
9. Sign in as the admin to edit **Rules** and read the **Audit log**.

To judge the payments yourself, add `--no-reports`. Results then counts fraud that got through as
genuine until you mark it, and no rule notices the thieves' devices.

In the simulator, every second thief passes the extra check. In one of four large purchases the
customer doesn't answer in time, tries again and passes. Those shares are made up, so they can't
tell you how well extra checks work.

For more traffic: `uv run simulator/run.py --normal 1000 --attacks 24 --rate 25`. If you run
it again within half an hour, some ordinary customers may be stopped, because they were
attacked in the earlier run or their payments from both runs add up to too many. Within a day, a
thief who can't pass an extra check may pick the same customer again, and is then held right away.

The made-up customers' past payments slowly become too old. After about two months, run the seed
step again to add new ones. Otherwise the simulator's emptied accounts are no longer noticed. No
rule has checked the past payments, so tests of a rule leave them out.

| Page | What it's for |
| --- | --- |
| Overview | Total events, approval rate, blocked amount, open cases and how many customers they are from |
| Transactions | Every event, its decision and the reasons. Mark a payment as fraud or genuine |
| Cases | Customers with held and blocked payments to approve or reject, with the time left, who is working on them, notes, what is usual for the customer, what the payment system was told, and [AI summaries](#let-ai-summarise-cases) if you switch them on |
| Alerts | What needed someone's attention, and whether Slack got it |
| Accounts | Money in and out of each account, who it came from and went to, mule reviews, and stopping a customer's payments |
| Devices | Who used a device, which of their payments were fraud, and marking it as used for fraud |
| Rules | Admins create, edit and turn rules on or off. Everyone can read them, [test them](#test-a-rule-before-turning-it-on), [compare limits](#compare-limits) and see [what a change did](#see-what-a-change-really-did). With two admins, one can [approve the other's changes](#have-a-second-admin-approve-changes) |
| Results | Fraud stopped and missed, genuine payments stopped, how each rule did, decision time |
| Audit log | Sign-ins, exactly what changed in a rule, case, account and device actions, and verdicts. Admins only |

## Test a rule before turning it on

Open a rule, or start a new one, and choose **Run test**. RiskShield replays the rule on past
events and shows how many would match, which decisions would change, how many cases that adds,
and how much fraud and how many genuine payments it would have stopped. Nothing live changes.

To watch a rule on new traffic first, save it switched off and test it again later. Every
decision stores the facts the rules saw, so the result is what the rule would have decided.
Events from before RiskShield recorded a fact are left out of tests that use it, and the
result says how many. Payments stopped by the customer are left out too, because no rule
would have changed them.

Each test compares one rule with the decisions made at the time. It can't show how
customers or fraudsters would have reacted. An extra check counts as stopping a payment only if one
took place and wasn't passed.

### Compare limits

To find out whether a limit is too low or too high, choose **Compare limits** instead. RiskShield
replays the same events with up to six other limits in the place of one of the rule's numbers, and
shows them side by side. For example, "New device, large amount" on 965 made-up payments:

| At least | Fraud stopped | Genuine stopped | Cases |
| --- | --- | --- | --- |
| ₹5,000 | +47 (₹4,56,312) | +10 | +67 |
| ₹10,000 | +20 (₹3,16,236) | +4 | +34 |
| ₹15,000 | +12 (₹2,06,106) | No change | +19 |
| ₹20,000, the current limit | No change | No change | No change |

Each line is the difference from what really happened. There is no "best" limit in the table: how
many genuine payments and cases the extra fraud is worth is for people to decide.

- RiskShield fills in limits around the current one. Type others to compare those.
- If the rule has several numbers, choose which one to compare. The others stay as they are.
- Admins can choose **Use this limit** to put one in the form. It counts once the rule is saved.
- For rules that ask for an extra check, the table shows how many more payments would have got one.
  Nobody knows how a check that never took place would have ended.
- With fewer than 10 fraud payments in the period, the page says that the differences may be chance.
- Fraud that nobody reported counts as genuine.
- Rules for logins, signups and promos show how many events would match, and how many decisions
  would change.

Seven limits on 250,000 payments took less than a second on a laptop. Tests and comparisons that
take longer than 10 seconds are stopped, so that they don't slow down payment decisions for long.

### See what a change really did

Under **History**, a rule's page lists every version of the rule: what changed, who changed it and
when, how long it was on, and how many of the payments it matched were fraud or genuine. Turning a
rule on or off makes a new version too.

If a change turned out badly, admins can choose **Use this version** to put an earlier one in the
form. It counts once the rule is saved. That makes a new version, so nothing disappears from the
history. The rule keeps its name and its category, and stays on or off.

- The figures are only about payments that a version matched. For fraud that it missed, compare
  limits or open **Results**.
- Versions were on at different times, so a difference can come from the payments and not from the
  change.
- Payments count for the version that decided on them, even if their verdict came later.

### Have a second admin approve changes

One wrong limit can block thousands of genuine payments, and one stolen password could switch off the
rules that stop a thief. So RiskShield can wait for a second admin before a change to a rule counts.
This is off at first, because it needs at least two admins. To switch it on, add the second one under
**Settings**, put this in `.env`, and restart the API:

```
RULE_APPROVALS=true
```

1. An admin changes a rule, writes the reason and chooses **Ask for approval**. The rule keeps
   deciding as before. A new rule is saved, but stays off.
2. The other admins see a number beside **Rules** in the menu, and there is an [alert](#alerts).
3. One of them opens the rule. It shows who asked and why, what changes, and what that would have
   done to past payments. They approve it, or reject it with a reason.
4. Once approved, the change counts from the next event. The history and the audit log show who asked,
   who approved it, and why.

- Turning a rule on or off needs approval, and so does editing one that is on. Editing a rule that is
  off, or changing only a name or a category, doesn't.
- **In an emergency**, choose **Apply it now, without approval**. The change counts at once, but there
  is an alert, and the rule stays marked until another admin has approved the change. To undo it,
  change the rule again.
- Nobody can approve their own change. The server refuses it, and so does the database.
- A rule can have one waiting change. It ends after 7 days, when the rule is changed in another way,
  when the person who asked withdraws it, or when they are no longer an admin.
- An admin who adds a second account could approve their own changes with it. RiskShield can't prevent
  that, but it says so before and after an approval: if one of the two admins gave the other access in
  the last 30 days, or if the same admin gave it to both. So the first approvals by a new admin have
  this warning too.
- Adding staff, replacing API keys and everything else that admins do needs no approval.

## Ask for a decision yourself

From the repository root:

```bash
KEY=$(grep '^SEED_API_KEY=' .env | cut -d= -f2)
curl -s http://127.0.0.1:8000/v1/decisions \
  -H "X-API-Key: $KEY" \
  -H "Idempotency-Key: demo-1" \
  -H "Content-Type: application/json" \
  -d '{"type": "payment", "customer_id": "cust_demo", "device_id": "dev_demo",
       "amount_paise": 2500000, "payee_id": "payee_7",
       "occurred_at": "2026-12-30T10:00:00Z"}'
```

The answer is `hold`, because ₹25,000 from a brand-new device matches a rule. Run it
again and you get the same `decision_id`. Change the amount but keep the key and you
get HTTP 409.

`type` can also be `login` (with `success`), `signup` or `promo` (with `promo_code`).
Full API docs are at <http://127.0.0.1:8000/docs>.

## Say how an extra check ended

`challenge` means that your app should check that it's really the customer, with a code or a PIN for
example. Before you send the money, say how that went:

```bash
curl -s http://127.0.0.1:8000/v1/check-results \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"decision_id": "THE-DECISION-ID", "result": "passed"}'
```

The result is `passed`, `failed` or `no_answer`. Send the money only if the answer has
`"go_ahead": true`.

- It is `false` if the check wasn't passed, or if the customer has
  [stopped their payments](#stop-a-customers-payments) since. If you get no answer, send the same
  result again, and don't send the money until you have one.
- The first result is final. Sending it again gives the same answer, and another one gets HTTP 409.
  If the customer wants to try again, ask for a new decision with a new `Idempotency-Key`.
- Until you say how a check ended, the payment counts as sent. If it doesn't go ahead, it stops
  counting, for the payee too.
- A check that wasn't passed says nothing about who was paying. Honest people mistype codes too.
  So it isn't marked as fraud and opens no case.
- After a check that wasn't passed, all of the customer's payments need one for 24 hours, whatever
  the amount. After three, their payments are held and open a case. Passing a check starts the count
  again, and so does staff approving one of their held payments. Both are
  [starter rules](#starter-rules), so you can change them.
- So report it if the customer doesn't answer in time, too. Otherwise a thief can simply try a smaller
  amount.
- RiskShield can't see whether you really did the check. And a thief who has the customer's phone may
  pass it. A thief who starts with a small amount, or sends it before the first check has ended,
  isn't noticed either.
- Only payments have results, not logins, signups or promos.

A payment's page shows how its check ended, and **Transactions** can be filtered by it.

## Ask what staff decided

`hold` means that your app keeps the money and waits. Staff have 24 hours to approve or reject the
payment. RiskShield can [tell your app when to ask](#hear-when-staff-have-decided) what they decided,
or your app asks once a minute, for example:

```bash
curl -s http://127.0.0.1:8000/v1/staff-decisions \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"decision_id": "THE-DECISION-ID"}'
```

| `status` | What it means |
| --- | --- |
| `waiting` | Nobody has decided yet. Ask again later, until `decide_by` |
| `approved` | Send the money, but only if `go_ahead` is `true` |
| `rejected` | Don't send it |
| `expired` | Nobody decided in time. Don't send it |

Whatever the status, send the money only if the answer has `"go_ahead": true`, and only once for
each `decision_id`.

- For an approved payment, it is `false` if the customer has
  [stopped their payments](#stop-a-customers-payments) since, or if the payment was marked as fraud
  since.
- Every answer except `waiting` is final. Asking again gives the same one, whatever has happened in
  between, so it is safe to retry. If you get no answer, don't send the money until you have one.
- The case's page shows how much time is left, and then what your app was told and when. Staff who
  approved a payment by mistake can still mark it as fraud until your app asks.
- An approved payment counts as sent from the moment staff approve it. If it doesn't go ahead after
  all, it stops counting, for the payee too.
- An expired payment isn't marked as fraud or as genuine. Staff can still do that on its page. If
  the customer still wants to pay, ask for a new decision with a new `Idempotency-Key`.
- After `block`, the payment is over and there is nothing to ask. Its case only says whether it was
  fraud. If staff approve it, the customer can pay again, but the same rule may block that too.
- Change the 24 hours with `CASE_DECIDE_HOURS` in `.env`, then restart the API. Payments that are
  held already keep the time they had.
- RiskShield never moves money. It can't make your app wait or ask, and it can't call a payment back
  once you have a yes.

### Hear when staff have decided

With this, your app doesn't have to keep asking. Within seconds after staff decide, or after the
time runs out, RiskShield sends it a message that means "ask about this payment now".

To try it with a pretend payment system:

1. Make a secret, and put it in `.env` together with the address:

   ```bash
   echo "whsec_$(openssl rand -base64 32)"
   ```

   ```
   PAYMENT_SYSTEM_URL=http://127.0.0.1:9000
   PAYMENT_SYSTEM_SECRET=
   ```

2. Start the pretend payment system. It moves no money, and only shows what it would do:

   ```bash
   uv run simulator/payment_system.py
   ```

3. In another terminal, send a test message, then start the program that sends the real ones:

   ```bash
   cd backend
   uv run python -m app.messages --test
   uv run python -m app.messages
   ```

4. Approve or reject a held payment under **Cases**. The payment system shows it within seconds.

`uv run simulator/run.py --wait` can take its place. It listens at the same address, and also shows
the amount and the customer, because it made the payments.

This is what your app gets, with nothing else about the payment or the customer:

```
POST https://your-address
webhook-id: msg_019b...
webhook-timestamp: 1798700000
webhook-signature: v1,...

{"type":"staff_decision.ready","timestamp":"...","data":{"decision_id":"THE-DECISION-ID"}}
```

- **A message never allows a payment.** It doesn't say what staff decided, so your app always has to
  [ask](#ask-what-staff-decided). That way a false, late or repeated message can't release money.
- Check the signature before you use a message. It follows
  [Standard Webhooks](https://www.standardwebhooks.com/), which has libraries for many languages.
  `simulator/payment_system.py` shows how to do it without one.
- Answer with a status from 200 to 299 within 15 seconds. After anything else, including a redirect,
  RiskShield tries again for 24 hours: after 10 seconds, then a minute, then with longer and longer
  pauses of up to 4 hours.
- The same message can arrive twice, with the same `webhook-id`.
- If your app asks before the message is sent, no message comes.
- Still ask now and then, for example every hour. If this program is down, no message comes.
- Every API key's payments go to this one address.
- The address and the secret are only in `.env`, so nobody who signs in to the dashboard can see or
  change them. After a change, start the program again.

## Stop a customer's payments

A customer who suspects fraud can stop all of their outgoing payments at once. Their app asks for
it with the customer's ID, or staff choose **Stop payments** on the account's page:

```bash
curl -s http://127.0.0.1:8000/v1/payment-stops \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"customer_id": "cust_demo"}'
```

- Once RiskShield has answered, no later payment by that customer gets through, even one sent at
  the same moment. Each is blocked, whatever the rules say, and opens no case.
- Money coming in and logins still work. Payments that already went through can't be called back.
- A stop never ends by itself. Only staff can allow payments again, with a note on how they
  checked that it was really the customer. Otherwise a thief with the phone could do it.
- Payments that were already held can be rejected, but not approved until payments are allowed
  again. One that was approved just before doesn't go ahead either, unless your app has
  [had a yes](#ask-what-staff-decided) already. One that is waiting for its
  [extra check](#say-how-an-extra-check-ended) doesn't go ahead, even if the check is passed.
- Sending the request again while payments are stopped changes nothing. If it is sent after staff
  allowed payments again, they stop again.
- A blocked payment stays blocked when it is retried with the same `Idempotency-Key`. Once payments
  are allowed again, it needs a new key.
- The account's page shows every stop and who made it. What staff did is in the audit log too.
- Stopping doesn't say that earlier payments were fraud. The client or staff still do that.

This stops one customer's payments, not everyone's.

## Decide on cases

Every held or blocked payment has a case of its own. Staff handle a customer's cases together, so
under **Cases** each customer with open ones is a single line. The shortest time left comes first,
and customers with only blocked payments come last. Closed cases have a line for each payment.

- Approving a held payment lets it go ahead, as soon as the payment system
  [asks](#ask-what-staff-decided). Approving a blocked one only says that it was genuine.
- A held payment that nobody decides on within 24 hours expires. It can't be approved any more.
- The page of a case lists the customer's other open payments, and those that were decided or
  expired in the last 30 days. Tick the ones that were fraud to reject them together, up to 100 at
  once. Payments are approved one at a time, because each one sends money.
- Only the payments you ticked are rejected. One that comes in while you are deciding stays open. If
  a colleague has just decided on one of yours, it is left out, and the page says what they decided.
- A decision can't be undone, also not for several at once.
- Taking a case takes all of the customer's open cases, and those that come in while you have them.
  Only you can then approve or reject them. Colleagues can read them, add notes, or take them over,
  which the audit log shows. Cases that nobody has taken can be decided at once.
- They are free again when you give them back or decide on the last one, when your account is
  disabled, or after 2 hours without a note from you. Change the hours with `CASE_TAKE_HOURS` in
  `.env`, then restart the API.
- A note belongs to one payment, so it doesn't show on the customer's others.
- Cases are together by customer, not by thief. Someone who got into several accounts has a line for
  each of them. To see those together, look under [Devices](#devices-used-for-fraud).
- Claude can [summarise a customer's open payments](#let-ai-summarise-cases), if you switch that on.

## Let AI summarise cases

With this, staff can choose **Summarise** on the page of a case. Within seconds, Claude, an AI model
from Anthropic, describes the customer's open payments: what happened, what is unusual for this
customer, and what to check before deciding. Staff still decide.

It is off until you add a key, because every summary costs a little money. To try it for free, use a
pretend Claude, which only repeats some of the facts and shows you exactly what the real one would
get. Run each of these in its own terminal, from the repository root:

```bash
uv run simulator/pretend_claude.py
```

```bash
cd backend
CLAUDE_API_KEY=pretend CLAUDE_URL=http://127.0.0.1:9001 uv run python -m app.summaries
```

To use the real one:

1. Sign in to the [Claude Console](https://platform.claude.com/) and
   [buy credit](https://platform.claude.com/spending/billing). The smallest purchase is $5. It
   expires after a year and can't be refunded. Some Claude plans
   [include credit](https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage).
2. Set a monthly limit under [Spend limits](https://platform.claude.com/spending/spend-limits).
3. Under [API keys](https://platform.claude.com/keys/api-keys), choose **Create key**, and **Somewhere
   else** if it asks how you want to connect. For **Scope**, choose a workspace. A key for the whole
   organization doesn't work here.
4. Copy the key and put it in `.env`, with nothing around it:

   ```
   CLAUDE_API_KEY=
   ```

5. Write a summary of two made-up payments, which costs less than a cent, then start the program that
   writes the real ones:

   ```bash
   cd backend
   uv run python -m app.summaries --test
   uv run python -m app.summaries
   ```

- **What Claude gets:** amounts, the rules and their reasons, how far apart the payments were, and
  what was usual for the customer. People and devices are only called "the customer", "payee A" or
  "device A". It never gets their IDs, IP addresses, staff names or notes. The page shows staff who
  payee A is.
- Nothing is sent if an ID, an email address or a long number is in those facts after all. Someone may
  have typed one into the name of a rule. It also happens when an ID is only a short number, such as
  `45`, because that is part of ₹45,000 too. That customer then gets no summary.
- **A summary can be wrong.** It is thrown away if it has a number that isn't in the facts, mentions
  a payee or device that isn't there, or says to approve or reject. Claude then gets one more try. A
  wrong conclusion from the right numbers isn't noticed.
- It is about the customer's open payments, but no more than the 10 most urgent. Claude knows nothing
  except these facts, so it can't see your notes.
- All staff see the same summary. After a payment comes in or is decided, the page says that the
  summary is out of date, and staff can ask for a new one. The audit log shows who asked.
- **What it costs:** an estimated $0.35 to $0.70 for 1,000 summaries. This has only been tried with
  the pretend Claude so far, so look at what you really pay in the Console.
- There are at most 200 requests in any 24 hours, for all staff together. A summary takes one, or two
  if the first answer can't be used. Tests with `--test` aren't counted. Change the limit with
  `CLAUDE_REQUESTS_PER_DAY` in `.env`, and the model with `CLAUDE_MODEL`. Start the program again after
  a change, and use `--test` first, because not every model works.
- Anthropic says that it deletes what it gets
  [within 30 days](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data),
  with exceptions such as misuse, and that it doesn't
  [train its models](https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training)
  on it unless you agree.
- Anyone who has the key can spend your credit, so never share it. If it leaks, delete it in the
  Console and make another. Only this program uses it, not the API or the dashboard.
- Decisions about payments never wait for Claude. Without this program or a key, there is no button,
  and everything else works as before. If a summary can't be written, the page says why, and the
  program's log says more.

## Say how a payment turned out

A payment's verdict is fraud or genuine. It can come from three places, even days later:

- **The client**, by sending the `decision_id` it got with the decision. An API key can report only
  its own payments. Sending the same report again changes nothing.

  ```bash
  curl -s http://127.0.0.1:8000/v1/reports \
    -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
    -d '{"decision_id": "THE-DECISION-ID", "verdict": "fraud"}'
  ```

- **Staff**, with a note, on the payment's page.
- **A case**: rejecting it says fraud, and approving it says genuine. While a payment's case is
  open, staff decide it there. A case that expired says neither.

The latest verdict counts, and earlier ones are kept. Verdicts are for measuring RiskShield. They
don't close a case, mark an account or a device, or change a decision that was made. Only fraud has
other effects:

- It doesn't count as [usual](#unusual-payments) for that customer.
- It counts against [the device](#devices-used-for-fraud) when other customers use it.
- A payment that staff approved doesn't go ahead, unless your app has
  [had a yes](#ask-what-staff-decided) already.

**Results** and rule tests judge payments like this:

| Payment | Counts as |
| --- | --- |
| Has a verdict | What the verdict says |
| No verdict, and it went through | Genuine, because nobody reports a payment that was fine |
| No verdict, and it was stopped | Not judged yet, and left out of the percentages |
| Stopped by the customer | Not counted, whatever its verdict. Results shows these on a line of their own, with how much was fraud |

- Fraud counts as stopped if it was blocked, if it was held and didn't go ahead, or if the customer
  failed the [extra check](#say-how-an-extra-check-ended) or didn't answer. An extra check without a
  result counts as got through.
- Fraud that nobody reports counts as genuine, so the figures look better than the truth. Recent
  days look better too, until the reports come in.
- Money that a mule passes on is counted each time it moves.
- Only payments have verdicts, so the promo rule has no figures.

## Starter rules

| Rule | When | Decision |
| --- | --- | --- |
| New device, large amount | Device used under 24 hours by this customer, ₹20,000 or more | Hold |
| Repeated failed logins | 5 or more in 30 minutes, then a payment | Hold |
| Many accounts on one device | Promo used, 5 or more accounts in 24 hours | Block |
| High amount | ₹50,000 or more | Challenge |
| Too many payments | More than 10 in 10 minutes | Block |
| Money passed on quickly | Paid by 5 or more people and ₹25,000 or more in 24 hours, 80% or more passed on, not cleared by staff | Hold |
| Unusual amount to a new payee | ₹10,000 or more to new payees in 24 hours, at least 2 times the customer's largest payment in 90 days, with 5 or more earlier payments | Hold |
| Extra check not passed | The customer failed or didn't answer 1 or more in 24 hours, and hasn't passed one since | Challenge |
| Several extra checks not passed | The same with 3 or more | Hold |
| Confirmed mule | Staff marked the payer or the payee as a mule | Block |
| Recent fraud on this device | A payment from it by another customer in the last 30 days was fraud, and staff haven't cleared the device | Challenge |
| Device used for fraud | Staff marked the device as used for fraud | Block |

If several rules match, the strongest wins: block, hold, challenge, allow. Held and
blocked payments open a case, except those blocked by the customer's own stop.

## Unusual payments

For each payment, rules can check whether the payee is new to the customer, how much the customer
sent to new payees in 24 hours, including this payment, and how that compares with their largest
payment in the past 90 days.

- A payee is new until 24 hours after the first payment to them, or until staff approve a payment
  to them. Payments from the last 24 hours aren't used for comparing either. So a thief can't make
  a large payment look usual by sending small ones first.
- The amounts sent to all new payees are added up, so splitting the money doesn't help.
- Blocked payments don't count, and held ones only if staff approve them.
- Customers with fewer than 5 earlier payments have nothing to compare with, so only the other
  rules protect them.
- A thief can still send new payees almost ₹10,000 a day, or almost twice the customer's largest
  payment if that is more. A thief who waits 24 hours after a first small payment isn't noticed.
- Honest customers make large first payments too, such as a rent deposit. Those are held until
  staff approve them. The simulator has a few, but how many is made up, so it can't tell you how
  often this would happen to real customers.
- Payments marked as fraud don't count as usual. So once a theft is reported, it doesn't make the
  next one look normal. If they are marked as genuine later, they count again.
- Only the latest 1,000 payments are compared, to keep decisions fast for businesses.

A payment's page and its case show what was usual when it came in: how often the customer had paid
this payee, their largest payment, how this one compares, and how many payments they made. Payments
marked as fraud since then are taken into account, so this can differ from what the rules saw.

## Money through an account

A mule account takes in stolen money and quickly passes it on. For each payment, rules can
check how many people paid this customer in the last 24 hours, how much they received, and
what share of it they have passed on, including this payment.

- The same ID is the same account, whether it is a `customer_id` or a `payee_id`.
- Allowed and challenged payments count as money moved, unless a challenged one didn't go ahead
  after its extra check. Held ones count only once staff approve them, from that moment. Blocked
  ones never count.
- On an account's page, staff can mark it as a mule, or clear it for 30 days, with a note. The
  latest review counts, and every review is in the audit log.
- The graph shows up to 50 accounts, those with the largest amounts, and the table below it
  lists the same ones. On a phone there is only the table.
- The first part of the money gets through, because a hold starts only at 80%. A mule who waits
  longer than 24 hours isn't noticed.
- An honest person who collects ₹25,000 or more from 5 or more people, for a group trip for
  example, and passes on 80% of it is held too. Clearing the account prevents that for 30 days.
- RiskShield sees only the payments sent to it, so cash and other banks are invisible.

## Devices used for fraud

A thief often uses one phone or computer for several stolen accounts. For each payment, rules can
check whether staff marked the device as used for fraud, and how many other customers had a payment
from it in the last 30 days that turned out to be fraud.

- The device is the `device_id` that your app sends. A thief who changes it, or sends a made-up one,
  isn't noticed. RiskShield doesn't try to recognise a device in any other way.
- These rules don't notice the first theft on a device, or later ones until somebody says that one
  was fraud. That can be the client, or staff, also by rejecting its case.
- A customer's own fraud doesn't count against them. Otherwise victims would need an extra check for
  every payment from their own phone.
- On a device's page, staff can mark it, or clear it for 30 days, with a note. The latest review
  counts, and every review is in the audit log. While a device is cleared, both rules leave it alone,
  even if there is new fraud.
- A marked device is blocked for everyone who uses it, but only for payments. Logins, signups and
  promos still work, and so do payments by the same customers from another device.
- So before marking, look at who used it and since when. After a theft with the victim's own phone,
  it is their phone. You get a warning if somebody has used it for more than 30 days.
- Rejecting a case never marks the device by itself. It gives you a link to it.
- Families and shops share devices. After fraud against one of them, the others need an extra check
  for each payment until the device is cleared, or until 30 days have passed.

## Risk score

An experiment that isn't part of the app yet: a model that learns from past payments how risky a new
one looks. To train it on made-up payments and compare it with the rules:

```bash
cd backend
uv run python -m training
```

This takes about two minutes and uses a database of its own (`riskshield_test_training`), so it
doesn't touch your data. The result is in [docs/risk-score.md](docs/risk-score.md). To learn from the
same payments again, which takes seconds and gives the same result, add `--again`.

## Alerts

This looks for problems once a minute, for as long as it runs:

```bash
cd backend
uv run python -m app.alerts
```

| Alert | When | How often |
| --- | --- | --- |
| Many payments stopped | In 15 minutes, 10 or more customers had a payment held or blocked, and that share is at least 3 times the usual share of the last 7 days | At most once an hour |
| Kill switch used | A customer or staff stopped a customer's payments | At most once a minute, for all of them together |
| Rule change waiting | An admin asked for a change to a rule, and [another admin has to approve it](#have-a-second-admin-approve-changes) | At most once a minute, for all of them together |
| Rule changed without approval | An admin applied a change to a rule at once, and no other admin has approved it yet | At most once a minute, for all of them together |
| Cases waiting | A case has been open for more than 4 hours, even if someone has taken it. It says how many nobody has taken. Change the hours with `ALERT_CASE_HOURS` in `.env`, but keep them well below the 24 hours that a [held payment](#ask-what-staff-decided) waits | At most every 4 hours |

Each alert is on the **Alerts** page. To get them in a Slack channel too, make an address for the
channel. Slack's free plan is enough. If a button has another name by now, look at
[Slack's own steps](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/):

1. Open <https://api.slack.com/apps> and sign in to your workspace. Choose **Create New App**,
   **Pick features** and **Continue**. Name it "RiskShield" and choose the workspace.
2. Choose **Incoming Webhooks** and switch on **Activate Incoming Webhooks**.
3. Choose **Add New Webhook to Workspace**, then the channel, then **Authorize**. For a private
   channel, you have to be in it.
4. Copy the address and put it in `.env`, with nothing around it. It starts with
   `https://hooks.slack.com/`:

   ```
   SLACK_WEBHOOK_URL=
   ```

5. Send a test message, and start the program again so that it reads the new address:

   ```bash
   uv run python -m app.alerts --test
   ```

- Anyone who has the address can post to your channel, so never share it. If it leaks, remove it in
  Slack and make another. Slack also looks for leaked ones online and switches them off.
- Slack gets counts, names of rules and the last 4 characters of account IDs. It never gets full
  IDs, staff names, notes, reasons or amounts. Those are in RiskShield.
- An alert is saved first and then sent. While Slack can't be reached, it is tried again every minute
  for an hour. If the program is cut off while sending, that alert may arrive twice.
- Payments blocked by a customer's own stop don't count as stopped here, and one customer who
  keeps trying counts once.
- The links in the messages go to `http://localhost:3000`, so they work only on this computer. On a
  server they go to your domain.
- If RiskShield or this program is down, no alert comes. The Alerts page says so when the program
  isn't running.

## Back up and restore

A backup is one file with everything in the database: events, decisions, verdicts, cases, rules,
staff, account and device reviews, payment stops, alerts, AI summaries and the audit log. You can
make one while the app is running:

```bash
cd backend
uv run python -m app.backup
```

It goes in the `backups` folder, which Git ignores. To put one back, stop the API and the programs
for alerts, messages and summaries, then:

```bash
cd backend
uv run python -m app.restore ../backups/FILE.dump
```

You see what is in the backup and what is there now, and nothing changes until you type "yes".
The data from before is then saved as a backup too, so you can go back. A backup from an older
version of RiskShield is brought up to date.

- Restoring undoes everything since the backup, including rules that were changed, and accounts and
  devices that were marked. Check those afterwards.
- Who can get in stays as it is now: the staff, their roles and passwords, and the API keys. So
  nobody who was disabled, and no key that leaked, works again. The audit log is the one from the
  backup, so it doesn't show what changed since.
- With `--with-staff`, those come from the backup too. It always works that way when the database is
  gone or was set up again, so check **Settings** afterwards.
- Customers who stopped their payments since the backup can pay again. You are warned before you
  agree, and get a list of them afterwards, so you can stop their payments again. Customers whose
  payments were allowed again since the backup are stopped again, and aren't listed.
- RiskShield forgets what it told your payment system since the backup. If it is asked again about a
  payment that staff had approved by then, it can say yes again. So your payment system has to
  remember which payments it has sent, and never send one twice. About payments it held after the
  backup, RiskShield now answers 404: don't send those.
- Everyone has to sign in again.
- For up to 24 hours, PostgreSQL does the counting that Redis normally does.
- The file isn't encrypted. It holds customer activity and password hashes, so keep it private,
  and restore only files that you made yourself.
- `.env` isn't in the backup. Keep a copy of it somewhere safe.
- Backups are made only when you run the command, on this computer. Old ones are never deleted.
  A server makes them daily, as [docs/server.md](docs/server.md) explains.

## Good to know

- Approval rate is allowed payments ÷ all payments, at the moment of the decision.
  Approving a case later doesn't change it. Payments blocked by a customer's own stop count here
  as blocked.
- Five wrong passwords in a row lock an email for up to 15 minutes.
- Changing your password signs you out on your other devices. A new one needs at least 12
  characters. A wrong current password counts as a wrong sign-in.
- Under **Settings**, admins add people, change their role, reset their password, and disable or
  enable them. Nobody can do that to their own account, so there is always an admin left.
- Someone who is new, enabled again or whose password was reset gets a temporary password. The
  admin sees it once and passes it on, because RiskShield sends no emails. It works for 3 days and
  has to be replaced after signing in. The admin could sign in with it first, so the audit log
  shows who gave it, and every sign-in.
- People are disabled and never deleted, and their email can't be changed. So the audit log keeps
  saying who did what.
- Under **Settings**, admins also add, replace and switch off API keys, and see when each last sent
  an event. RiskShield shows a new key once and stores only a hash of it. Its name can't be changed.
- A new key takes over from the old one, so it can report on earlier payments. When you replace a
  key, choose whether the old one stops at once, because it may have leaked, or after 24 hours, so
  there is time to switch. You can't see which of the two a payment was sent with.
- Switching off a key also refuses customers who want to stop their payments through that system. If
  you switch it on again, it gets a new key.
- If nobody can sign in as an admin any more, run this in `backend`. It gives that person a
  temporary password: `uv run python -m app.reset_password EMAIL`
- A session lasts 8 hours. Signing out ends it on the server too, so a copied cookie stops
  working. Other devices stay signed in. Disabling a user ends their access at once.
- Each API key can ask for 100 decisions at once, then 100 per second. Over that, the answer is
  HTTP 429, with the seconds to wait in `Retry-After`. Nothing is saved, so send the same
  request again. Change the limit with `DECISIONS_PER_SECOND` in `.env`, then restart the API.
  Reports, check results and payment stops each have a separate limit of the same size. So reports
  never get a payment refused, and nothing else gets a check result or a stop refused.
- Changing a `SEED_` password or key in `.env` doesn't change one that already exists. Nor does
  Settings change `.env`: if you replace the key named `simulator`, put the new one there as
  `SEED_API_KEY`, or the simulator is refused.
- Counts such as "payments in 10 minutes" come from Redis. PostgreSQL takes over while
  Redis is down, and until Redis has a full window of data again.
- <http://127.0.0.1:8000/health> returns `ok`, `degraded` (Redis is down, decisions still
  work) or `unavailable` with HTTP 503 (PostgreSQL is down).

## Put it on a server

[docs/server.md](docs/server.md) explains how to run everything on one Linux server, with HTTPS,
daily backups, alerts, messages to your payment system, AI summaries and limits for each IP address.
To try that setup on your own computer, on spare ports and with made-up passwords:

```bash
uv run server/check/check.py
```

The limit on decisions is for each API key and each running copy of the API, so two copies allow
twice as much.

## Test

With Docker running. Tests use their own databases (`riskshield_test*`) and never
touch your data. They use the pretend Claude, so they cost nothing, even if you have added a key.

```bash
cd backend
uv run pytest
uv run ruff check --config pyproject.toml . ../simulator ../server
uv run mypy
```

```bash
cd frontend
npm run lint && npm run typecheck
npx playwright install chromium   # first time only
npm run test:e2e
```

GitHub runs all of this and the server check, on every upload to `main`, every proposed change and
every Monday. The results are under
[Actions](https://github.com/SahilSawal99/Paytm-Pi/actions/workflows/checks.yml), where **Run
workflow** starts them by hand. [checks.yml](.github/workflows/checks.yml) says what is run.

- It needs no secrets, and makes new passwords each time. Never add your own `.env`.
- The speed test below isn't part of it, because GitHub's computers vary in speed.
- The Monday run stops after 60 days without any activity. You can switch it on again under Actions.

## Speed

This measures how long a payment decision takes, in its own database with 250,000 made-up
payments, 50,000 of them to one busy shop today:

```bash
cd backend
uv run python -m tests.speed
```

Results on a laptop with other apps open. The target is 99% of decisions in under 50 ms.

| Payments | Half took under | 99% took under |
| --- | --- | --- |
| Ordinary, one at a time | 3.1 ms | 5.9 ms |
| Ordinary, 10 at once | 9.0 ms | 30.5 ms |
| Customers paying the busy shop | 3.0 ms | 4.6 ms |
| The busy shop paying a supplier | 15.2 ms | 19.1 ms |

These are the middle of three runs. The 99% figures depend on what else the computer is doing:
10 at once was between 26 and 33 ms, and takes longer while something else is busy, like a browser.
A payment by an account takes longer the more payments that account received in the last 24
hours, because they are added up each time.

The API keeps up to 20 database connections open. Requests beyond that wait for a free one.

## Folders

| Folder | Contents |
| --- | --- |
| `backend/app` | API, rule engine and database models |
| `backend/alembic` | Database migrations |
| `backend/training` | Trains the risk score. Not part of the app |
| `frontend` | Dashboard |
| `simulator` | Made-up traffic, a pretend payment system and a pretend Claude |
| `server` | The server's proxy rules, and a check of the whole server setup |
| `.github` | The checks that GitHub runs |
| `docs` | Tech stack notes, how to use a server, and how well the risk score works |

## Stop

Press Ctrl+C in each terminal, then run `docker compose down`. Your data is kept. Adding
`-v` deletes it, but not the files in `backups`.
