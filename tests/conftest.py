"""A real, isolated HTTP server shared by both regression suites."""

import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy.schema import CreateSchema, DropSchema

from evals.instance import running_server
from twiggy.store import Store


@contextmanager
def isolated_db(path):
    url = os.getenv("TWIGGY_TEST_DATABASE_URL")
    if not url:
        yield f"sqlite:///{path}"
        return
    engine = Store(url).engine
    assert engine.dialect.name == "postgresql" and engine.url.database.endswith("_test")
    schema = "suite_" + uuid4().hex
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    try:
        yield engine.url.update_query_dict(
            {"options": f"-csearch_path={schema}"}
        ).render_as_string(hide_password=False)
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def database_url(tmp_path):
    with isolated_db(tmp_path / "case.db") as url:
        yield url


@pytest.fixture(scope="module")
def server_url(tmp_path_factory):
    with isolated_db(tmp_path_factory.mktemp("db") / "test.db") as url:
        yield url


@pytest.fixture(scope="module")
def server(server_url):
    with running_server(server_url) as client:
        yield client
