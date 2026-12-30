from alembic import command
from app.core.config import Settings
from tests.conftest import alembic_config
from tests.databases import recreate_database


def test_migrations_match_models_and_are_reversible(settings: Settings) -> None:
    own = settings.model_copy(update={"postgres_db": "riskshield_test_migrations"})
    recreate_database(own)
    config = alembic_config(own)
    command.upgrade(config, "head")
    command.check(config)  # raises if a model change has no migration
    command.downgrade(config, "base")
    command.upgrade(config, "head")
