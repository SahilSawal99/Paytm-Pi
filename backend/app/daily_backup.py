"""Back up once a day, copy the files elsewhere and remove old ones.

Runs in the server's backup container: python -m app.daily_backup
"""

import argparse
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.backup import BACKUPS, BackupError, save_backup
from app.core.config import BackupSettings, Settings, get_settings

EVERY = timedelta(hours=24)
RETRY_AFTER = timedelta(hours=1)
# Touched when everything has worked, including the copy.
LAST_SUCCESS = ".last-success"


def daily_backups(settings: Settings, folder: Path) -> list[tuple[datetime, Path]]:
    """Newest first. Leaves out the ones made just before a restore."""
    name = re.compile(re.escape(settings.postgres_db) + r"-(\d{8}T\d{6}Z)\.dump")
    found = [
        (datetime.strptime(match[1], "%Y%m%dT%H%M%S%z"), file)
        for file in folder.glob("*.dump")
        if (match := name.fullmatch(file.name))
    ]
    return sorted(found, reverse=True)


def back_up(settings: Settings, backup: BackupSettings, folder: Path = BACKUPS) -> datetime:
    """Do whatever is due, and return when the next one is."""
    backups = daily_backups(settings, folder)
    # After a failed copy, only the copy is tried again.
    if not backups or datetime.now(UTC) - backups[0][0] >= EVERY:
        file = save_backup(settings, folder=folder)
        log(f"Saved and checked {file.name} ({file.stat().st_size / 1_000_000:,.1f} MB)")
        backups = daily_backups(settings, folder)
    if backup.backup_bucket:
        copy_elsewhere(folder, backup.backup_bucket)
        log("Copied to the other storage")
    # The newest always stays, however old it is.
    for made_at, file in backups[1:]:
        if datetime.now(UTC) - made_at > timedelta(days=backup.backup_days):
            file.unlink()
            log(f"Removed {file.name}")
    (folder / LAST_SUCCESS).touch(mode=0o600)
    return backups[0][0] + EVERY


def copy_elsewhere(folder: Path, bucket: str) -> None:
    """Copy every file that isn't there yet. Never deletes anything there."""
    # Where "elsewhere" is, and its password, come from RCLONE_CONFIG_ELSEWHERE_... variables.
    command = ["rclone", "copy", str(folder), f"elsewhere:{bucket}", "--include=*.dump"]
    try:
        result = subprocess.run(  # noqa: S603
            [*command, "--contimeout=15s", "--timeout=60s"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise BackupError("The rclone command wasn't found. Is it installed?") from None
    if result.returncode != 0:
        reason = result.stderr.strip().rpartition("\n")[2]
        raise BackupError(f"Copying to the other storage failed: {reason}")


def is_healthy(folder: Path = BACKUPS) -> bool:
    try:
        age = time.time() - (folder / LAST_SUCCESS).stat().st_mtime
    except FileNotFoundError:
        return False
    return age < (EVERY + 2 * RETRY_AFTER).total_seconds()


def log(message: str) -> None:
    print(f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC  {message}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.daily_backup")
    parser.add_argument("--check", action="store_true", help="fail if the last one is too old")
    if parser.parse_args().check:
        sys.exit(0 if is_healthy() else "No complete backup in the last 26 hours.")

    settings, backup = get_settings(), BackupSettings()
    if not backup.backup_bucket:
        log("BACKUP_BUCKET is empty, so backups stay on this computer only")
    while True:
        try:
            next_at = back_up(settings, backup)
        except BackupError as error:
            next_at = datetime.now(UTC) + RETRY_AFTER
            log(f"FAILED, trying again in an hour. {error}")
        time.sleep(max((next_at - datetime.now(UTC)).total_seconds(), 1))


if __name__ == "__main__":
    main()
