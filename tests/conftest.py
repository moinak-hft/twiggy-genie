"""A real, isolated HTTP server shared by both regression suites."""

import socket
import threading
import time

import httpx
import pytest
import uvicorn

from twiggy.app import create_app


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    app = create_app(f"sqlite:///{path}")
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
