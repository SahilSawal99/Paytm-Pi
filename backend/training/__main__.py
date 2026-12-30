"""Trains the model that scores payments, and reports how well it does.

    uv run python -m training           makes up new payments first
    uv run python -m training --again   learns from the last ones again

The payments go through the real decisions in a database of their own, so your data isn't touched.
"""

import argparse
import random
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from app.core.config import REPO_ROOT, Settings
from training.collect import collect, load, own_settings, save
from training.learn import Results, judge
from training.report import in_short, write
from training.traffic import plan

PAYMENTS = REPO_ROOT / "backend" / "training" / "payments.jsonl"
MODEL = REPO_ROOT / "backend" / "training" / "model.json"
REPORT = REPO_ROOT / "docs" / "risk-score.md"


def make_payments(settings: Settings, path: Path, scale: float = 1) -> None:
    world, stories = plan(random.Random(1), scale)  # noqa: S311  # made-up traffic, not a secret
    save(collect(settings, world, stories), path)


def learn(payments: Path, model_path: Path, report_path: Path, today: date) -> Results:
    results = judge(load(payments))
    # Kept in the same file, because the limit is meaningless for any other model.
    results.model.set_attr(high_from=str(results.high_from), made_on=today.isoformat())
    results.model.save_model(model_path)
    report_path.write_text(write(results, today))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the model that scores payments.")
    parser.add_argument(
        "--again", action="store_true", help="learn from the last made-up payments again"
    )
    if not parser.parse_args().again:
        print(
            "Making up payments and sending them through the rules. This takes about two minutes."
        )
        make_payments(own_settings(), PAYMENTS)
    elif not PAYMENTS.exists():
        sys.exit("There are no payments yet. Run this without --again first.")
    results = learn(PAYMENTS, MODEL, REPORT, datetime.now(UTC).date())
    print("\n".join(in_short(results)))
    print(f"\nThe whole report is in {REPORT.relative_to(REPO_ROOT)}.")


if __name__ == "__main__":
    main()
