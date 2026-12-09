"""Lab harness: run a FastAPI lab app on a real TCP port inside the test process.

Why not TestClient: the authorization comparator must send real HTTP with real
cookies over real sockets.  An in-process ASGI transport would prove nothing
about session isolation (a shared transport can silently reuse a cookie jar).

Why fixed ports: evidence records full URLs, and acceptance "reproducible"
compare hashes the evidence.  Random ports would make every run different.
The harness therefore *refuses* to start on an occupied port instead of
silently falling back (a silent fallback would produce evidence pointing at
someone else's service).
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any, Callable

import uvicorn


class LabPortError(RuntimeError):
    """Configured lab port is already in use; refuse to start."""


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def assert_port_free(host: str, port: int) -> None:
    if not port_is_free(host, port):
        raise LabPortError(
            f"lab port {host}:{port} is already in use; "
            "stop the other lab instance (or the service occupying it) first"
        )


class RunningLab:
    """A uvicorn server running in a daemon thread."""

    def __init__(self, app: Any, host: str, port: int) -> None:
        self.host = host
        self.port = port
        config = uvicorn.Config(
            app, host=host, port=port, log_level="warning", access_log=False
        )
        self.server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self, timeout: float = 15.0) -> "RunningLab":
        if self._thread.is_alive() or getattr(self.server, "started", False):
            return self  # idempotent: run_lab() already started it
        self._thread.start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if getattr(self.server, "started", False):
                return self
            if not self._thread.is_alive():
                raise RuntimeError(f"uvicorn thread died before serving {self.base_url}")
            time.sleep(0.02)
        raise TimeoutError(f"lab server did not start within {timeout}s: {self.base_url}")

    def stop(self, timeout: float = 10.0) -> None:
        self.server.should_exit = True
        self._thread.join(timeout=timeout)

    def __enter__(self) -> "RunningLab":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def run_lab(
    app_factory: Callable[[], Any],
    host: str,
    port: int,
    *,
    wait_path: str = "/health",
) -> RunningLab:
    """Start `app_factory()` on host:port after checking the port is free."""
    assert_port_free(host, port)
    lab = RunningLab(app_factory(), host, port)
    lab.start()
    return lab
