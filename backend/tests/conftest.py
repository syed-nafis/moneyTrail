import os
import tempfile
from datetime import date

import pytest

# Logs go to pytest's capture (caplog), never to logs/hisab.log.
os.environ["HISAB_LOG_FILE"] = ""
os.environ["HISAB_LOG_PROPAGATE"] = "1"
# No outside AI service is ever called from tests; evidence files go to a throwaway folder.
os.environ["HISAB_LLM"] = "off"
for _key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "GEMINI_API_KEY", "SONIOX_API_KEY",
             "HISAB_LLM_PROVIDER", "HISAB_STT_PROVIDER"):
    os.environ.pop(_key, None)
os.environ["HISAB_STORAGE"] = tempfile.mkdtemp(prefix="hisab-test-storage-")

from hisab import db
from hisab.coa import create_organization

TEST_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://hisab@localhost:5433/hisab_test")


@pytest.fixture(scope="session")
def conn():
    c = db.connect(TEST_URL)
    c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    c.execute("DROP SEQUENCE IF EXISTS journal_number_seq")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def org(conn):
    return create_organization(conn, "Test Shop", today=date(2026, 11, 10))
