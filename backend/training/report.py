"""Writes down how well the model did, for people who decide whether to use it."""

from collections.abc import Iterable
from datetime import date

from app.rules.fields import RULE_FIELDS
from training.features import FEATURES
from training.learn import HONEST_MARKED_HIGH, ROUNDS, Judged, Results

LEFT_OUT = [field.label for name, field in RULE_FIELDS.items() if name not in FEATURES]


def percent(part: float, whole: float) -> str:
    return f"{part / whole:.0%}" if whole else "none"


def rupees(judged: Iterable[Judged]) -> int:
    return sum(one.payment.amount_paise for one in judged)


def table(header: list[str], rows: Iterable[list[object]]) -> list[str]:
    lines: list[list[object]] = [[*header], ["---", *["---:"] * (len(header) - 1)], *rows]
    return [f"| {' | '.join(str(cell) for cell in line)} |" for line in lines]


def in_short(results: Results) -> list[str]:
    fraud = [one for one in results.judged if one.payment.fraud]
    honest = [one for one in results.judged if not one.payment.fraud]

    def line(name: str, caught: list[Judged]) -> str:
        return (
            f"- {name}: {percent(len(caught), len(fraud))} of the fraud payments, with "
            f"{percent(rupees(caught), rupees(fraud))} of the money"
        )

    return [
        f"The rules stopped {sum(one.rules for one in honest):,} of {len(honest):,} honest "
        "payments. With no more mistakes than that, this much fraud was caught:",
        "",
        line("Rules", [one for one in fraud if one.rules]),
        line("Score", [one for one in fraud if one.score]),
        line("Score, for kinds of theft it had never seen", [one for one in fraud if one.unseen]),
    ]


def write(results: Results, made_on: date) -> str:
    fraud = [one for one in results.judged if one.payment.fraud]
    honest = [one for one in results.judged if not one.payment.fraud]
    missed = [one for one in fraud if not one.rules]
    high_missed = [one for one in missed if one.high]
    unseen_missed = [one for one in missed if one.unseen_high]
    disturbed = [one for one in honest if one.high and not one.rules]

    def kinds(judged: list[Judged]) -> Iterable[tuple[str, list[Judged]]]:
        for name in dict.fromkeys(one.payment.kind for one in judged):
            yield name, [one for one in judged if one.payment.kind == name]

    lines = [
        "# How well the risk score works",
        "",
        f"Written by `uv run python -m training` on {made_on:%-d %B %Y}. Running it again replaces "
        "this page.",
        "",
        f"All {len(results.judged):,} payments here are made up, so this says nothing about real "
        f"ones. There were {ROUNDS} rounds, each with a new model and other customers to test it "
        "on. So every payment was judged once, by a model that hadn't seen its customer.",
        "",
        "## In short",
        "",
        *in_short(results),
        "",
        "Stopped or caught by the rules means held, blocked, or an extra check that wasn't passed.",
        "",
        "## Thefts",
        "",
        "How many payments were caught, with no more honest payments stopped than by the rules. "
        "For the last column, separate models were trained without that kind of theft.",
        "",
        *table(
            ["Kind", "Payments", "Rules", "Score", "Score, never seen"],
            [
                [
                    name,
                    len(ones),
                    percent(sum(one.rules for one in ones), len(ones)),
                    percent(sum(one.score for one in ones), len(ones)),
                    percent(sum(one.unseen for one in ones), len(ones)),
                ]
                for name, ones in kinds(fraud)
            ],
        ),
        "",
        "The last column is a hard test. The rules were written with most of these kinds in mind, "
        "but that model has never heard of the kind it is judged on.",
        "",
        "Every payment in a theft counts, also the small first try, and those that tricked people "
        "make to a mule. Some of them look like any other payment, so nothing can catch them all.",
        "",
        "## Honest customers",
        "",
        "How many of their payments were stopped by mistake.",
        "",
        *table(
            ["What they did", "Payments", "Rules", "Score"],
            [
                [name, len(ones), sum(one.rules for one in ones), sum(one.score for one in ones)]
                for name, ones in kinds(honest)
            ],
        ),
        "",
        "## Together with the rules",
        "",
        "A score is high from a limit that at most 1 in "
        f"{round(1 / HONEST_MARKED_HIGH)} honest payments reach. The limit was chosen with other "
        f"customers than the test, where {sum(one.high for one in honest) / len(honest):.1%} did. "
        "If payments with a high score were stopped as well:",
        "",
        f"- Of the {len(missed):,} fraud payments that the rules let through, it would stop "
        f"{len(high_missed):,} ({percent(len(high_missed), len(missed))}), with "
        f"{percent(rupees(high_missed), rupees(missed))} of the money.",
        "- For kinds of theft it had never seen, it would stop "
        f"{len(unseen_missed):,} ({percent(len(unseen_missed), len(missed))}), with "
        f"{percent(rupees(unseen_missed), rupees(missed))} of the money.",
        f"- It would also stop {len(disturbed):,} more honest payments, on top of the "
        f"{sum(one.rules for one in honest):,} that the rules stopped.",
        "",
        f"The saved model is the one from the first round. For that one, {results.high_from} of "
        "100 is high. A score isn't a chance of fraud. A score of 80 doesn't mean 80%, because "
        "there is far more fraud here than in real life.",
        "",
        "## What it looks at",
        "",
        "How much each fact moves the scores:",
        "",
        *table(
            ["Fact", "Share"],
            [
                [RULE_FIELDS[name].label, f"{results.importance[name]:.0%}"]
                for name in sorted(FEATURES, key=lambda name: -results.importance[name])
            ],
        ),
        "",
        "It never sees who the customer, payee or device is. Left out, because the made-up data "
        "can't teach anything real about them:",
        "",
        *(f"- {label}" for label in LEFT_OUT),
        "",
        "## What this can't tell",
        "",
        "- How well it would work on real payments. The thieves, the honest customers and the "
        "rules all have the same author.",
        "- How often each kind of theft happens. Those numbers are made up, and the totals depend "
        "on them.",
        "- What thieves would do next. If the score had stopped their first payment, the later "
        "ones would have been different.",
    ]
    return "\n".join(lines) + "\n"
