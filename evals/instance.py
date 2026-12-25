"""Run the actual application on an ephemeral loopback port for tests or evals."""

import socket
import threading
import time
from contextlib import contextmanager

import httpx
import uvicorn

from twiggy.app import create_app


@contextmanager
def running_server(server_url):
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
            if not runner.started:
                raise RuntimeError("Local application did not start")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=100
            ) as client:
                yield client
        finally:
            runner.should_exit = True
            thread.join(timeout=10)
