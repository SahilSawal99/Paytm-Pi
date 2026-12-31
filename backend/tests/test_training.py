"""Training the risk score: the made-up payments, the comparison with the rules, and the report."""

import random
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pytest
import xgboost as xgb

import training.__main__ as training_command
import training.learn as learning
from app.rules.fields import RULE_FIELDS, FieldName
from training.collect import Payment, load, own_settings
from training.features import FEATURES, features
from training.learn import ROUNDS, divide, judge, limits, lowest_limit, scores, train
from training.traffic import HONEST, THEFTS, plan

TODAY = date(2026, 12, 30)


@pytest.fixture(scope="module")
def payments_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small part of a real run, in a database of its own."""
    path = tmp_path_factory.mktemp("training") / "payments.jsonl"
    settings = own_settings("riskshield_test_training_small", redis_number=10)
    training_command.make_payments(settings, path, scale=0.05)
    return path


@pytest.fixture(scope="module")
def payments(payments_file: Path) -> list[Payment]:
    return load(payments_file)


def test_nobody_is_in_two_stories() -> None:
    """Otherwise the model could be tested on someone it had learned about."""
    world, stories = plan(random.Random(3), 0.2)  # noqa: S311
    names = [{event.customer for event in story.events} for story in stories]
    assert sum(len(people) for people in names) == len(set.union(*names))
    devices = [{event.device for event in story.events} for story in stories]
    assert sum(len(phones) for phones in devices) == len(set.union(*devices))
    assert len({person.customer for person in world.people}) == len(world.people)


def test_thieves_and_honest_customers_overlap() -> None:
    """In the simulator, one number is enough to tell some thieves. Not here."""
    _, stories = plan(random.Random(3))  # noqa: S311
    amounts: dict[str, list[int]] = defaultdict(list)
    counts: dict[str, set[int]] = defaultdict(set)
    for story in stories:
        paid = [event.fields["amount_paise"] for event in story.events if event.type == "payment"]
        kind = story.attack or story.lookalike or ""
        amounts[kind] += paid
        counts[kind].add(len(paid))
        assert bool(story.attack) != bool(story.lookalike)
        assert paid
        assert min(paid) >= 100
    assert set(amounts) == {*HONEST, *THEFTS}
    for theft in THEFTS:
        assert len(set(amounts[theft])) > len(amounts[theft]) * 0.9
        for honest in ("New customer", "Large purchase", "Rent deposit"):
            assert min(amounts[theft]) < max(amounts[honest])
    assert min(counts["Rapid payments"]) < max(counts["Many small payments"])

    ends: dict[bool, Counter[tuple[str, ...]]] = {True: Counter(), False: Counter()}
    for story in stories:
        ends[story.attack is not None][story.ends] += 1
    assert ends[True][("failed",)] == ends[True][("passed",)]
    assert ends[False][("passed",)] == 9 * ends[False][("no_answer", "passed")]


def test_payments_go_through_the_real_rules(payments: list[Payment]) -> None:
    kinds = {payment.kind: payment.fraud for payment in payments}
    assert kinds == {**dict.fromkeys(HONEST, False), **dict.fromkeys(THEFTS, True)}
    assert {payment.outcome for payment in payments} == {"allow", "challenge", "hold", "block"}
    for payment in payments:
        assert set(payment.facts) == {str(name) for name in RULE_FIELDS}
        assert payment.facts["amount_paise"] == payment.amount_paise
        assert payment.went_ahead or payment.outcome != "allow"

    def some(kind: str, fact: FieldName, least: float) -> bool:
        return any(p.facts[fact] >= least for p in payments if p.kind == kind)

    # Earlier payments count too, both those from weeks ago and those from today.
    assert some("Ordinary day", FieldName.EARLIER_PAYMENTS_90D, 5)
    assert some("Shop", FieldName.SENDERS_24H, 4)
    assert some("Password guessing", FieldName.FAILED_LOGINS_30M, 3)
    assert some("Rapid payments", FieldName.PAYMENTS_10M, 5)
    assert some("Emptied account", FieldName.TIMES_LARGEST_PAYMENT_90D, 1)
    new_phones = [p.facts["device_age_hours"] for p in payments if p.kind == "New phone"]
    assert max(new_phones) < 1


def test_the_model_never_learns_who_anyone_is(payments: list[Payment]) -> None:
    # Only facts that rules see. A new fact has to be added here or to the model.
    assert set(RULE_FIELDS) - set(FEATURES) == {
        FieldName.PAYER_CLEARED,
        FieldName.CONFIRMED_MULE,
        FieldName.CHECKS_NOT_PASSED_24H,
        FieldName.FRAUD_DEVICE,
        FieldName.OTHERS_WITH_FRAUD_ON_DEVICE_30D,
    }
    assert set(FEATURES) < set(RULE_FIELDS)
    facts = payments[0].facts
    assert features(facts) == [facts[name] for name in FEATURES]
    # A payment from before one of the facts existed can't be scored.
    for name in FEATURES:
        with pytest.raises(KeyError):
            features({other: value for other, value in facts.items() if other != name})


def test_more_failed_logins_never_lower_a_score(payments: list[Payment]) -> None:
    model = train(payments)
    for name, direction in FEATURES.items():
        if not direction:
            continue
        for payment in payments[::50]:
            values = [payment.facts[name] * factor + step for factor, step in ((1, 0), (2, 1))]
            low, high = scores(
                model,
                [Payment(**{**vars(payment), "facts": payment.facts | {name: v}}) for v in values],
            )
            assert (high - low) * direction >= 0


def test_the_division_keeps_customers_apart(payments: list[Payment]) -> None:
    parts = divide(payments)
    assert len(parts) == ROUNDS
    assert sorted(map(repr, payments)) == sorted(repr(p) for part in parts for p in part)
    stories = [{payment.story for payment in part} for part in parts]
    assert sum(map(len, stories)) == len(set.union(*stories))
    # Each has as many stories of a kind as the others, or one more.
    for kind in ("Ordinary day", "New customer", "Stolen account"):
        sizes = [len({p.story for p in part if p.kind == kind}) for part in parts]
        assert max(sizes) - min(sizes) <= 1
    assert divide(payments) == parts


def test_a_limit_never_marks_too_many() -> None:
    assert lowest_limit([10, 50, 90, 70], 0) == 91
    assert lowest_limit([10, 50, 90, 70], 1) == 71
    assert lowest_limit([10, 50, 90, 70], 3) == 11
    # Two have the same score, so allowing one means marking neither.
    assert lowest_limit([10, 90, 90], 1) == 91
    assert lowest_limit([10, 90, 90], 2) == 11
    assert lowest_limit([10, 90], 2) == 0
    assert lowest_limit([], 0) == 0


def test_what_is_high_does_not_depend_on_the_test(payments: list[Payment]) -> None:
    known, limit, *others = divide(payments)
    model = train(known)
    high_from = {limits(model, limit, test)[1] for test in (known, limit, *others)}
    assert len(high_from) == 1
    honest = [payment for payment in limit if not payment.fraud]
    marked = [score for score in scores(model, honest) if score >= min(high_from)]
    assert len(marked) <= len(honest) / 200


def test_every_payment_is_judged_by_a_model_that_never_saw_its_customer(
    payments: list[Payment], monkeypatch: pytest.MonkeyPatch
) -> None:
    learned: list[list[Payment]] = []

    def spy(known: Sequence[Payment]) -> xgb.Booster:
        learned.append(list(known))
        return train(known)

    monkeypatch.setattr(learning, "train", spy)
    results = judge(payments)
    parts = divide(payments)

    assert [one.payment for one in results.judged] == [p for part in parts for p in part]
    trainings = iter(learned)
    for number, test in enumerate(parts):
        limit = parts[(number + 1) % ROUNDS]
        apart = {payment.story for payment in test + limit}
        known = next(trainings)
        assert not apart & {payment.story for payment in known}
        assert len(known) == len(payments) - len(test) - len(limit)
        # Then once more without each kind of theft in the test.
        thefts = {payment.kind for payment in test if payment.fraud}
        left_out = []
        for _ in thefts:
            blind = next(trainings)
            assert not apart & {payment.story for payment in blind}
            (kind,) = {p.kind for p in known} - {p.kind for p in blind}
            assert len(blind) == sum(p.kind != kind for p in known)
            left_out.append(kind)
        assert set(left_out) == thefts

        # The score may stop no more honest payments than the rules did.
        judged = [one for one in results.judged if one.payment in test]
        honest = [one for one in judged if not one.payment.fraud]
        assert sum(one.score for one in honest) <= sum(one.rules for one in honest)
        assert not any(one.unseen or one.unseen_high for one in honest)
    assert next(trainings, None) is None
    assert all(one.rules != one.payment.went_ahead for one in results.judged)
    assert sum(results.importance.values()) == pytest.approx(1)


def test_thefts_like_known_ones_are_found_and_random_ones_are_not(payments: list[Payment]) -> None:
    """If the comparison let the answers slip through, it would find the random ones too."""
    rng = random.Random(1)  # noqa: S311
    honest = [payment for payment in payments if payment.kind == "Ordinary day"]
    stories = {story: rng.random() < 0.3 for story in {payment.story for payment in honest}}

    def found(facts_of_fraud: dict[str, float]) -> float:
        changed = [
            Payment(
                facts=p.facts | (facts_of_fraud if stories[p.story] else {}),
                fraud=stories[p.story],
                kind="Theft" if stories[p.story] else "Ordinary day",
                story=p.story,
                amount_paise=p.amount_paise,
                outcome="hold" if index % 20 == 0 else "allow",
                went_ahead=index % 20 != 0,
            )
            for index, p in enumerate(honest)
        ]
        fraud = [one for one in judge(changed).judged if one.payment.fraud]
        return sum(one.score for one in fraud) / len(fraud)

    assert found({"failed_logins_30m": 9}) == 1
    assert found({}) < 0.25


def test_the_report_and_the_model(payments_file: Path, tmp_path: Path) -> None:
    model_file, report_file = tmp_path / "model.json", tmp_path / "report.md"
    results = training_command.learn(payments_file, model_file, report_file, TODAY)
    report = report_file.read_text()

    assert "on 30 December 2026." in report
    assert f"All {len(results.judged):,} payments here are made up" in report
    fraud = [one for one in results.judged if one.payment.fraud]
    honest = [one for one in results.judged if not one.payment.fraud]
    assert f"stopped {sum(one.rules for one in honest)} of {len(honest)} honest payments" in report
    for name, caught in (
        ("Rules", [one for one in fraud if one.rules]),
        ("Score", [one for one in fraud if one.score]),
        ("Score, for kinds of theft it had never seen", [one for one in fraud if one.unseen]),
    ):
        money = sum(one.payment.amount_paise for one in caught)
        all_money = sum(one.payment.amount_paise for one in fraud)
        assert (
            f"- {name}: {len(caught) / len(fraud):.0%} of the fraud payments, "
            f"with {money / all_money:.0%} of the money" in report
        )
    for kind in (*HONEST, *THEFTS):
        count = sum(one.payment.kind == kind for one in results.judged)
        assert f"| {kind} | {count} |" in report
    for name, field in RULE_FIELDS.items():
        assert (f"| {field.label} |" if name in FEATURES else f"- {field.label}\n") in report
    let_through = [one for one in fraud if not one.rules]
    more = sum(one.high for one in let_through)
    assert f"Of the {len(let_through)} fraud payments that the rules let through" in report
    assert f"it would stop {more} (" in report

    # The file is all that is needed to score a payment, with the limit that belongs to it.
    saved = xgb.Booster(model_file=model_file)
    assert saved.attributes() == {"high_from": str(results.high_from), "made_on": "2026-12-30"}
    some = [one.payment for one in results.judged[:100]]
    assert scores(saved, some) == scores(results.model, some)

    # The same payments give the same result.
    training_command.learn(payments_file, tmp_path / "2.json", tmp_path / "2.md", TODAY)
    assert (tmp_path / "2.md").read_text() == report
    assert (tmp_path / "2.json").read_bytes() == model_file.read_bytes()


def test_training_has_a_database_of_its_own() -> None:
    settings = own_settings()
    assert settings.postgres_db == "riskshield_test_training"
    assert settings.redis_url.endswith("/11")


def test_learning_again_needs_payments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(training_command, "PAYMENTS", tmp_path / "none.jsonl")
    monkeypatch.setattr(sys, "argv", ["training", "--again"])
    with pytest.raises(SystemExit, match="Run this without --again first"):
        training_command.main()
    assert capsys.readouterr().out == ""
