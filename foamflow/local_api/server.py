# -*- coding: utf-8 -*-
"""uvicorn in a thread of its own, on 127.0.0.1 only.

Imported only when the local API is switched on (it loads uvicorn and,
through ``routes_v1``, fastapi).

* The listening socket is made here, bound to ``127.0.0.1`` (never another
  address: ``HOST`` is a constant and ``bind_socket`` refuses anything else),
  with ``SO_EXCLUSIVEADDRUSE`` on Windows so no other program can bind the
  same port beside it. Port 0 asks the system for a free one.
* The thread runs ``asyncio.run(server.serve(...), loop_factory=...)``. The
  loop factory is required: the window's qasync loop installs its own
  event-loop policy, and a bare ``asyncio.run`` in this thread would make a
  second Qt loop and stop the application.
* Protocol classes are given to ``uvicorn.Config`` as classes, not names, so
  a frozen build sees the imports.
* ``log_config=None``: uvicorn's default logging set-up would close the
  application's own log handlers.
* Stop: ``should_exit``, join up to 3 s, then ``force_exit`` and join again.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import sys
import threading
import time
from typing import Optional

import uvicorn
import uvicorn.lifespan.off  # noqa: F401 - uvicorn loads it by name; imported so a frozen build has it
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol

from . import routes_v1

logger = logging.getLogger(__name__)

HOST = '127.0.0.1'
GRACE_S = 3.0
START_TIMEOUT_S = 15.0


def bind_socket(port: int = 0, host: str = HOST) -> socket.socket:
    """A listening TCP socket on 127.0.0.1. Any other address is refused."""
    if host != HOST:
        raise ValueError('the local API listens on 127.0.0.1 only')
    if not 0 <= int(port) <= 65535:
        raise ValueError(f'port {port} is out of range')
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((HOST, int(port)))
        sock.listen(64)
        sock.set_inheritable(False)
    except BaseException:
        sock.close()
        raise
    return sock


def _loop_factory():
    if sys.platform == 'win32':
        return asyncio.ProactorEventLoop
    return asyncio.SelectorEventLoop


class LocalApiServer:
    def __init__(self, ctx: routes_v1.ApiContext, *, port: int = 0, extensions: tuple = ()):
        self.ctx = ctx
        self._sock = bind_socket(port)
        self.port = self._sock.getsockname()[1]
        config = uvicorn.Config(
            routes_v1.build(ctx, extensions), host=HOST, port=self.port,
            http=H11Protocol, ws=WebSocketsSansIOProtocol, lifespan='off',
            log_config=None, log_level='warning', access_log=False,
            proxy_headers=False, server_header=False, date_header=False,
            limit_concurrency=64, timeout_keep_alive=5)
        self._server = uvicorn.Server(config)
        self._thread: Optional[threading.Thread] = None
        self.error: Optional[BaseException] = None

    @property
    def endpoint(self) -> str:
        return f'http://{HOST}:{self.port}'

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        try:
            asyncio.run(self._server.serve(sockets=[self._sock]), loop_factory=_loop_factory())
        except BaseException as error:               # noqa: BLE001 - reported by start()/stop()
            self.error = error

    def start(self) -> int:
        """Start the thread and wait until it serves. Returns the port."""
        self._thread = threading.Thread(target=self._run, name='foamflow-local-api', daemon=True)
        self._thread.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not self._server.started:
            if self.error is not None or not self._thread.is_alive():
                self._close_socket()
                raise RuntimeError(f'the local API server did not start: {self.error!r}')
            if time.monotonic() > deadline:
                self.stop()
                raise RuntimeError('the local API server did not start in time')
            time.sleep(0.005)
        return self.port

    def stop(self, timeout: float = 5.0) -> dict:
        """Called on the GUI thread. Returns what happened."""
        t0 = time.perf_counter()
        record = {'graceful': True}
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(GRACE_S)
            record['graceful'] = not self._thread.is_alive()
            if self._thread.is_alive():
                self._server.force_exit = True
                self._thread.join(timeout)
            record['thread_alive'] = self._thread.is_alive()
        self._close_socket()
        record['stop_ms'] = round((time.perf_counter() - t0) * 1000.0, 1)
        if self.error is not None:
            record['error'] = repr(self.error)
        return record

    def _close_socket(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


__all__ = ['LocalApiServer', 'bind_socket', 'HOST']
