"""Trains the model, and compares it with the rules on customers it hasn't seen."""

import random
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
import xgboost as xgb

from training.collect import Payment
from training.features import FEATURES, features

# Chosen before seeing any result, and not adjusted to it. Otherwise the test would flatter it.
TREES = 150
SETTINGS = {
    "objective": "binary:logistic",
    "max_depth": 4,
    "eta": 0.1,
    # A pattern must hold for more than a few payments to count.
    "min_child_weight": 5,
    "monotone_constraints": tuple(int(direction) for direction in FEATURES.values()),
    "seed": 1,
    "nthread": 4,
}
# A score is high from the limit that this share of honest payments reach, at most.
HONEST_MARKED_HIGH = 1 / 200
# In each round, one fifth of the customers is the test, another decides from where a score is
# high, and the model learns from the rest. So every customer is tested once.
ROUNDS = 5


@dataclass(frozen=True)
class Judged:
    """What the rules and the models make of a payment that none of the models learned from."""

    payment: Payment
    # Held, blocked, or an extra check that wasn't passed.
    rules: bool
    # With no more honest payments marked than the rules stopped.
    score: bool
    # With the high limit.
    high: bool
    # The same two, by a model that never saw this kind of theft. No for honest payments.
    unseen: bool = False
    unseen_high: bool = False


@dataclass(frozen=True)
class Results:
    # From the first round.
    model: xgb.Booster
    high_from: int
    judged: list[Judged]
    # How much each fact moves the scores, as a share of all.
    importance: dict[str, float]


def divide(payments: Iterable[Payment]) -> list[list[Payment]]:
    """Fifths with as much of every kind. No customer is in more than one."""
    stories: dict[str, dict[int, list[Payment]]] = defaultdict(lambda: defaultdict(list))
    for payment in payments:
        stories[payment.kind][payment.story].append(payment)
    parts: list[list[Payment]] = [[] for _ in range(ROUNDS)]
    rng = random.Random(1)  # noqa: S311  # the same division every time
    for of_kind in stories.values():
        shuffled = list(of_kind.values())
        rng.shuffle(shuffled)
        for index, story in enumerate(shuffled):
            parts[index % ROUNDS].extend(story)
    return parts


def _matrix(payments: Sequence[Payment]) -> xgb.DMatrix:
    return xgb.DMatrix(
        np.array([features(payment.facts) for payment in payments], dtype=np.float32),
        label=np.array([payment.fraud for payment in payments], dtype=np.float32),
        feature_names=[str(name) for name in FEATURES],
    )


def train(payments: Sequence[Payment]) -> xgb.Booster:
    return xgb.train(SETTINGS, _matrix(payments), TREES)


def scores(model: xgb.Booster, payments: Sequence[Payment]) -> list[int]:
    """From 0 to 100, rounded down, just as staff will see them."""
    return [int(share * 100) for share in model.predict(_matrix(payments))]


def lowest_limit(honest_scores: Iterable[int], most: int) -> int:
    """The lowest score from which on there are at most this many honest payments."""
    highest_first = sorted(honest_scores, reverse=True)
    return highest_first[most] + 1 if most < len(highest_first) else 0


def limits(model: xgb.Booster, limit: list[Payment], test: list[Payment]) -> tuple[int, int]:
    """From which score on it marks as many honest payments as the rules, and which is high."""
    honest_limit = scores(model, [payment for payment in limit if not payment.fraud])
    honest_test = [payment for payment in test if not payment.fraud]
    stopped_by_rules = sum(not payment.went_ahead for payment in honest_test)
    return (
        lowest_limit(scores(model, honest_test), stopped_by_rules),
        lowest_limit(honest_limit, int(len(honest_limit) * HONEST_MARKED_HIGH)),
    )


def judge(payments: Iterable[Payment]) -> Results:
    parts = divide(payments)
    judged: list[Judged] = []
    models: list[tuple[xgb.Booster, int]] = []
    moved = np.zeros(len(FEATURES))
    for number, test in enumerate(parts):
        limit = parts[(number + 1) % ROUNDS]
        known = [p for part in parts if part is not test and part is not limit for p in part]
        model = train(known)
        same_from, high_from = limits(model, limit, test)
        models.append((model, high_from))
        moved += np.abs(model.predict(_matrix(test), pred_contribs=True)[:, :-1]).sum(axis=0)

        unseen: dict[int, tuple[bool, bool]] = {}
        for kind in {payment.kind for payment in test if payment.fraud}:
            blind = train([payment for payment in known if payment.kind != kind])
            blind_from, blind_high_from = limits(blind, limit, test)
            for index, score in enumerate(scores(blind, test)):
                if test[index].kind == kind:
                    unseen[index] = (score >= blind_from, score >= blind_high_from)
        judged += [
            Judged(
                payment,
                not payment.went_ahead,
                score >= same_from,
                score >= high_from,
                *unseen.get(index, ()),
            )
            for index, (payment, score) in enumerate(zip(test, scores(model, test), strict=True))
        ]
    shares = zip(FEATURES, moved / moved.sum(), strict=True)
    model, high_from = models[0]
    return Results(model, high_from, judged, {str(name): float(share) for name, share in shares})
