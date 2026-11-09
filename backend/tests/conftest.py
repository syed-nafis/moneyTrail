import os
from datetime import date

import pytest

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
    return create_organization(conn, "Green Grocery", today=date(2026, 11, 10))
