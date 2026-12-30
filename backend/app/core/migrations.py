from alembic.config import Config

from app.core.config import REPO_ROOT, Settings


def alembic_config(settings: Settings) -> Config:
    """For running migrations on the database in these settings."""
    config = Config(REPO_ROOT / "backend" / "alembic.ini")
    config.attributes["url"] = settings.database_url
    return config
