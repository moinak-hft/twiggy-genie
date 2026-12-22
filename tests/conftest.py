"""A real, isolated HTTP server shared by both regression suites."""

import os
import socket
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from sqlalchemy.schema import CreateSchema, DropSchema

from twiggy.app import create_app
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
    app = create_app(server_url)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        runner = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False)
        )
        thread = threading.Thread(
            target=runner.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(500):
                if runner.started:
                    break
                time.sleep(0.02)
            assert runner.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False
            ) as client:
                yield client
        finally:
            runner.should_exit = True
            thread.join(timeout=10)
