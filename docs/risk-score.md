# How well the risk score works

Written by `uv run python -m training` on 30 December 2026. Running it again replaces this page.

All 19,937 payments here are made up, so this says nothing about real ones. There were 5 rounds, each with a new model and other customers to test it on. So every payment was judged once, by a model that hadn't seen its customer.

## In short

The rules stopped 405 of 16,574 honest payments. With no more mistakes than that, this much fraud was caught:

- Rules: 31% of the fraud payments, with 60% of the money
- Score: 56% of the fraud payments, with 69% of the money
- Score, for kinds of theft it had never seen: 29% of the fraud payments, with 47% of the money

Stopped or caught by the rules means held, blocked, or an extra check that wasn't passed.

## Thefts

How many payments were caught, with no more honest payments stopped than by the rules. For the last column, separate models were trained without that kind of theft.

| Kind | Payments | Rules | Score | Score, never seen |
| --- | ---: | ---: | ---: | ---: |
| Stolen account | 299 | 53% | 95% | 89% |
| Password guessing | 221 | 84% | 93% | 67% |
| Rapid payments | 1032 | 30% | 40% | 0% |
| Unusually large payment | 296 | 64% | 33% | 19% |
| Mule ring | 615 | 23% | 62% | 31% |
| Emptied account | 376 | 18% | 42% | 32% |
| Stolen phone | 524 | 0% | 64% | 36% |

The last column is a hard test. The rules were written with most of these kinds in mind, but that model has never heard of the kind it is judged on.

Every payment in a theft counts, also the small first try, and those that tricked people make to a mule. Some of them look like any other payment, so nothing can catch them all.

## Honest customers

How many of their payments were stopped by mistake.

| What they did | Payments | Rules | Score |
| --- | ---: | ---: | ---: |
| Ordinary day | 12137 | 2 | 46 |
| New customer | 1423 | 7 | 78 |
| New phone | 554 | 4 | 12 |
| Forgotten password | 309 | 164 | 5 |
| Many small payments | 1020 | 102 | 58 |
| Rent deposit | 134 | 27 | 72 |
| Large purchase | 142 | 79 | 96 |
| Shop | 419 | 12 | 6 |
| Shared bill | 436 | 8 | 22 |

## Together with the rules

A score is high from a limit that at most 1 in 200 honest payments reach. The limit was chosen with other customers than the test, where 0.5% did. If payments with a high score were stopped as well:

- Of the 2,313 fraud payments that the rules let through, it would stop 457 (20%), with 33% of the money.
- For kinds of theft it had never seen, it would stop 95 (4%), with 8% of the money.
- It would also stop 31 more honest payments, on top of the 405 that the rules stopped.

The saved model is the one from the first round. For that one, 89 of 100 is high. A score isn't a chance of fraud. A score of 80 doesn't mean 80%, because there is far more fraud here than in real life.

## What it looks at

How much each fact moves the scores:

| Fact | Share |
| --- | ---: |
| Payee is new to this customer | 31% |
| Payment amount | 24% |
| Sent to new payees in the last 24 hours | 14% |
| Customer's payments in 90 days, before the last 24 hours | 11% |
| Sent to new payees, compared with largest payment | 5% |
| Device age for this customer | 5% |
| Customer's payments in the last 10 minutes | 5% |
| People who paid this customer in the last 24 hours | 2% |
| Money this customer received in the last 24 hours | 2% |
| Customer's failed logins in the last 30 minutes | 2% |
| Accounts on this device in the last 24 hours | 0% |
| Share of received money passed on in the last 24 hours | 0% |

It never sees who the customer, payee or device is. Left out, because the made-up data can't teach anything real about them:

- Customer cleared by staff
- Payer or payee is a confirmed mule
- Customer's extra checks not passed in the last 24 hours

## What this can't tell

- How well it would work on real payments. The thieves, the honest customers and the rules all have the same author.
- How often each kind of theft happens. Those numbers are made up, and the totals depend on them.
- What thieves would do next. If the score had stopped their first payment, the later ones would have been different.
