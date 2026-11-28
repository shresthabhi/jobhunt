import os
import tempfile
from pathlib import Path

# Point every test at a throwaway SQLite DB before jobhunt modules are imported.
_tmp = Path(tempfile.mkdtemp(prefix="jobhunt-test-"))
os.environ["JOBHUNT_DATABASE_URL"] = f"sqlite:///{_tmp / 'test.db'}"
os.environ["JOBHUNT_DATA_DIR"] = str(_tmp / "data")

import pytest  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session", autouse=True)
def _migrated_db():
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", os.environ["JOBHUNT_DATABASE_URL"])
    command.upgrade(cfg, "head")
    yield
