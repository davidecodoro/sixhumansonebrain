"""
Test fixtures — generates a fresh in-memory DB before each test session.
"""

import pytest
import duckdb
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

TEST_DB = "data/test_churn.duckdb"


def pytest_configure(config):
    os.makedirs("data", exist_ok=True)


@pytest.fixture(scope="session", autouse=True)
def generate_test_db():
    from data.generate import generate
    generate(TEST_DB)
    yield
    # keep DB for inspection after test run


@pytest.fixture(scope="session")
def calc(generate_test_db):
    from metric_engine.calculator import ChurnCalculator
    c = ChurnCalculator(TEST_DB)
    yield c
    c.close()


@pytest.fixture(scope="session")
def db(generate_test_db):
    con = duckdb.connect(TEST_DB, read_only=True)
    yield con
    con.close()
