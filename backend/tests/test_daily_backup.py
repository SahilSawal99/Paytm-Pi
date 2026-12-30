"""What the daily job decides. Real backups are in test_backup.py, copies in server/check."""

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app import daily_backup
from app.backup import BackupError
from app.core.config import BackupSettings, Settings
from app.daily_backup import LAST_SUCCESS, back_up, daily_backups, is_healthy

NO_COPIES = BackupSettings(backup_days=14, backup_bucket="")
COPIES = BackupSettings(backup_days=14, backup_bucket="backups")


@pytest.fixture(autouse=True)
def saved(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Backups made during the test, which are empty files."""
    files: list[Path] = []

    def save(settings: Settings, folder: Path) -> Path:
        files.append(add(settings, folder, timedelta(0)))
        return files[-1]

    monkeypatch.setattr(daily_backup, "save_backup", save)
    return files


def add(settings: Settings, folder: Path, age: timedelta, suffix: str = "") -> Path:
    made_at = datetime.now(UTC) - age
    file = folder / f"{settings.postgres_db}-{made_at:%Y%m%dT%H%M%SZ}{suffix}.dump"
    file.touch()
    return file


def test_the_first_backup_is_made_at_once_and_the_next_a_day_later(
    settings: Settings, tmp_path: Path, saved: list[Path]
) -> None:
    assert not is_healthy(tmp_path)
    next_at = back_up(settings, NO_COPIES, tmp_path)
    assert len(saved) == 1
    assert timedelta(hours=23, minutes=59) < next_at - datetime.now(UTC) <= timedelta(hours=24)
    assert is_healthy(tmp_path)

    # Restarting the container doesn't make another one.
    assert back_up(settings, NO_COPIES, tmp_path) == next_at
    assert len(saved) == 1


def test_a_backup_is_made_when_the_last_one_is_a_day_old(
    settings: Settings, tmp_path: Path, saved: list[Path]
) -> None:
    add(settings, tmp_path, timedelta(hours=24))
    back_up(settings, NO_COPIES, tmp_path)
    assert len(saved) == 1


def test_old_backups_are_removed_but_others_are_kept(settings: Settings, tmp_path: Path) -> None:
    old = add(settings, tmp_path, timedelta(days=15))
    recent = add(settings, tmp_path, timedelta(days=13))
    before_restore = add(settings, tmp_path, timedelta(days=90), "-before-restore")
    someone_elses = tmp_path / "other-20200101T000000Z.dump"
    someone_elses.touch()
    back_up(settings, NO_COPIES, tmp_path)
    assert not old.exists()
    assert recent.exists() and before_restore.exists() and someone_elses.exists()


def test_nothing_is_removed_when_the_new_backup_fails(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: Any, **__: Any) -> Path:
        raise BackupError("No space left on device")

    monkeypatch.setattr(daily_backup, "save_backup", fail)
    old = [add(settings, tmp_path, timedelta(days=days)) for days in (20, 30)]
    with pytest.raises(BackupError):
        back_up(settings, NO_COPIES, tmp_path)
    assert [file for _, file in daily_backups(settings, tmp_path)] == old
    assert not is_healthy(tmp_path)


def test_after_a_failed_copy_only_the_copy_is_tried_again(
    settings: Settings, tmp_path: Path, saved: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A stand-in for rclone that fails until a file called "online" exists.
    tool = tmp_path / "bin" / "rclone"
    tool.parent.mkdir()
    tool.write_text(f'#!/bin/sh\necho "secret-free reason" >&2\ntest -e "{tmp_path}/online"\n')
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}:{os.environ['PATH']}")

    for _ in range(2):
        with pytest.raises(BackupError, match="failed: secret-free reason"):
            back_up(settings, COPIES, tmp_path)
    assert len(saved) == 1
    assert not is_healthy(tmp_path)

    (tmp_path / "online").touch()
    back_up(settings, COPIES, tmp_path)
    assert len(saved) == 1
    assert is_healthy(tmp_path)


def test_an_old_success_is_not_healthy(tmp_path: Path) -> None:
    marker = tmp_path / LAST_SUCCESS
    marker.touch()
    for hours, healthy in [(25, True), (27, False)]:
        os.utime(marker, (time.time(), time.time() - hours * 3600))
        assert is_healthy(tmp_path) is healthy
