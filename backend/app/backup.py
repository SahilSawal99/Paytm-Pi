"""Save the database to a file: uv run python -m app.backup

Safe to run while the app is in use. The file goes in the backups folder and holds everything
except who is signed in. Put it back with app.restore.
"""

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from app.core.config import REPO_ROOT, Settings, get_settings

BACKUPS = REPO_ROOT / "backups"


class BackupError(Exception):
    """Explains in plain words what went wrong."""


class PostgresToolError(BackupError):
    """The tool itself refused, so Docker and the container are working."""


def save_backup(
    settings: Settings, database: str | None = None, folder: Path = BACKUPS, suffix: str = ""
) -> Path:
    """Write a new file that only this computer's user can read, and check it."""
    name = f"{settings.postgres_db}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}{suffix}.dump"
    file = folder / name
    # Has another name until it is complete and checked, so a broken file never looks like a backup.
    partial = folder / f"{name}.partial"
    if file.exists():
        raise BackupError(f"{file} already exists. Try again in a second.")
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        partial.touch(mode=0o600, exist_ok=False)
        with partial.open("wb") as output:
            run_postgres_tool(
                settings,
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                # Otherwise a restore would bring back sessions that have been signed out.
                "--exclude-table-data=staff_sessions",
                database or settings.postgres_db,
                output=output,
            )
        check_backup(settings, partial)
        partial.rename(file)
    except OSError as error:
        raise BackupError(f"Can't write to {folder}: {error.strerror}.") from error
    finally:
        partial.unlink(missing_ok=True)
    return file


def check_backup(settings: Settings, file: Path) -> None:
    """Read all of it, which finds missing and damaged parts, without touching a database."""
    try:
        with file.open("rb") as source:
            run_postgres_tool(settings, "pg_restore", "--file=/dev/null", source=source)
    except OSError as error:
        raise BackupError(f"Can't read {file}: {error.strerror}.") from error
    except PostgresToolError as error:
        raise BackupError(f"{file} is damaged, or isn't a backup. ({error})") from error


def run_postgres_tool(
    settings: Settings,
    *command: str,
    source: IO[bytes] | None = None,
    output: IO[bytes] | None = None,
) -> None:
    environment = {"PGUSER": settings.postgres_user}
    if settings.postgres_tools == "installed":
        environment |= {
            "PGHOST": settings.postgres_host,
            "PGPORT": str(settings.postgres_port),
            "PGPASSWORD": settings.postgres_password.get_secret_value(),
        }
        full_command = list(command)
    else:
        # In the database's own container the version always matches, and no password is needed.
        options = [f"--env={name}={value}" for name, value in environment.items()]
        full_command = ["docker", "compose", "exec", "-T", *options, "db", *command]
    try:
        result = subprocess.run(  # noqa: S603
            full_command,
            cwd=REPO_ROOT,
            env=os.environ | environment,
            stdin=source or subprocess.DEVNULL,
            stdout=output or subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError:
        raise BackupError(f"The {full_command[0]} command wasn't found. Is it installed?") from None
    if result.returncode != 0:
        # Only the first line, because later ones can quote customer data.
        reason = result.stderr.decode(errors="replace").strip().partition("\n")[0]
        if reason.startswith(f"{command[0]}: "):
            raise PostgresToolError(reason)
        raise BackupError(f"Couldn't run {command[0]}: {reason or 'no reason given'}")


def main() -> None:
    try:
        file = save_backup(get_settings())
    except BackupError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
    print(f"Saved and checked: {file} ({file.stat().st_size / 1_000_000:,.1f} MB)")


if __name__ == "__main__":
    main()
