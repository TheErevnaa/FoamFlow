# -*- coding: utf-8 -*-
"""``/v1/events`` (WebSocket) and ``/v1/text`` (text by reading), an extension of ``routes_v1``.

Imported only when the local API is switched on (it loads fastapi).

The events socket
-----------------

``GET /v1/events[?since=<seq>][&topics=a,b]`` upgraded to a WebSocket. The
opening request carries ``Authorization: Bearer <session token>`` -- the same
gate as every other route (no token 401, the pairing token 403
``client_not_trusted``); a refusal is an HTTP answer with the usual envelope,
before any upgrade. The token is never taken from the query string (URLs end
up in logs).

Frames, server to client, JSON text:

* ``{"type": "hello", "seq", "oldest_seq", "queue_limit", "ping_interval_s", "since"?, "missed"?}``
* ``{"type": "event", "seq", "topic", "data", "time"}`` -- see ``events_hub``
* ``{"type": "dropped", "count", "first_seq", "last_seq", "total"}`` -- the drop policy
* ``{"type": "ping", "seq"}`` -- after ``ping_interval_s`` without a frame
* ``{"type": "pong"}`` -- the answer to a client text frame ``ping``
* ``{"type": "closing", "reason"}`` -- then a close frame (1001 at shutdown,
  4401 when the session ended: idle past the timeout, or closed)

``since=<seq>`` replays every held frame after ``seq`` before the live ones;
``missed`` in the hello says some were no longer held. ``topics`` keeps only
those topics. The client sends nothing but optional ``ping`` text frames.

FF-0865 (owner decision 2026-12-02): the server's own keepalive does not count
as activity for the session idle timeout (``session_valid(touch=False)``); a
client ``ping`` does. A watcher that is alive stays connected through a long
solver run; an abandoned socket expires and closes with the reason
``session idle <timeout> s or ended; repeat the handshake``.

Each socket has a receiver (watching for the client leaving) beside the
sender, so a socket never holds the server's shutdown (stack trial pitfall
P3); ``LocalApi.stop`` asks every socket to close first.

Text by reading
---------------

* ``GET /v1/text`` -- the text sources: the window's run progress text
  (``run.progress``, kept by the hub) and every registered operation flagged
  ``text_source=True`` (or, the older form, whose ``result`` is
  ``"text_lines"``): the seam for console and log readers.
* ``GET /v1/text/{source}?from_line=N&max_lines=M`` -- ``{lines, from_line,
  next_line, first_line, end_line, truncated}``. Line numbers are absolute:
  an event text counts from 1, an operation from 0 (its ``first_line``);
  without ``from_line`` the page starts at the source's own first line. To
  follow, ask again with ``from_line=next_line``.

An operation that is a text source takes the parameters ``from_line`` and
``max_lines`` (integers) and returns that same object; it runs on the GUI
thread like every other command.
"""
from __future__ import annotations

import asyncio
import json
import logging

# Module level on purpose (stack trial pitfall P2): with ``from __future__
# import annotations`` FastAPI resolves ``WebSocket`` from this module's globals.
from fastapi import Depends, Request, WebSocket
from starlette.websockets import WebSocketDisconnect, WebSocketState

from foamflow.core_utils import tasks

from . import envelope
from .events_hub import EventClient, EventHub
from .routes_v1 import ApiContext, ApiRefusal, _dumps, bearer, require_trusted_client, respond, run_command

logger = logging.getLogger(__name__)

TEXT_SOURCE_RESULT = 'text_lines'
MAX_TEXT_LINES = 5000
CLOSE_GOING_AWAY = 1001
CLOSE_SESSION_ENDED = 4401


def _int_param(value, name, negative=False):
    """A whole-number query parameter; *negative*: a value below 0 is allowed
    (``from_line`` counts back from the end, as the operation text sources do)."""
    if value is None or value == '':
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = None
    if number is None or (number < 0 and not negative):
        need = 'a whole number' if negative else 'a whole number >= 0'
        status, body = envelope.transport_error('bad_request', f'{name} must be {need}')
        raise ApiRefusal(status, body)
    return number


PAGE_PARAMS = ('from_line', 'max_lines')


def text_source_ops(ctx: ApiContext) -> list:
    """Registered operations that are text sources: ``text_source=True``, or
    (kept for operations registered before the flag) ``result == 'text_lines'``."""
    try:
        registry = ctx.runner.session().registry
        return sorted(op_id for op_id, op in registry.operations.items()
                      if getattr(op, 'text_source', False) or op.result == TEXT_SOURCE_RESULT)
    except Exception:                                        # noqa: BLE001
        return []


SESSION_ENDED = 'session idle'


def _session_ended_reason(ctx: ApiContext) -> str:
    """FF-0865: why the socket closes when its session is no longer valid, and what to do."""
    timeout = getattr(ctx.trust, 'idle_timeout', 0) if ctx.trust is not None else 0
    idle = f'{SESSION_ENDED} {timeout:g} s' if timeout and timeout > 0 else SESSION_ENDED
    return f'{idle} or ended; repeat the handshake'


def extend(app, ctx: ApiContext) -> None:
    if ctx.events is None:
        ctx.events = EventHub().attach()
    hub: EventHub = ctx.events

    async def _deny(websocket: WebSocket, refusal: ApiRefusal) -> None:
        response = respond(refusal.body, refusal.status, refusal.headers)
        try:
            await websocket.send_denial_response(response)
        except Exception:                                    # noqa: BLE001 - server without denial responses
            await websocket.close(code=4000 + refusal.status)

    @app.websocket('/v1/events')
    async def events(websocket: WebSocket):
        try:
            require_trusted_client(websocket)
            since = _int_param(websocket.query_params.get('since'), 'since')
        except ApiRefusal as refusal:
            await _deny(websocket, refusal)
            return
        topics = [t for t in (websocket.query_params.get('topics') or '').split(',') if t]
        session = bearer(websocket)
        await websocket.accept()
        client = EventClient(asyncio.get_running_loop(), hub.queue_limit, topics)
        hello, backlog = hub.register(client, since)
        client.push(hello)
        for frame in backlog:
            client.push(frame)
        try:
            await _serve(websocket, client, session)
        finally:
            hub.unregister(client)

    async def _receive(websocket: WebSocket, client: EventClient, session) -> None:
        while True:
            message = await websocket.receive()
            if message['type'] == 'websocket.disconnect':
                return
            if (message.get('text') or '').strip() == 'ping':
                if ctx.trust is not None:
                    ctx.trust.session_valid(session)         # FF-0865: a client ping is activity
                client.push({'type': 'pong'})

    async def _send(websocket: WebSocket, client: EventClient, session) -> None:
        while True:
            if not client.items and client.closing is None:
                client.wake.clear()
                try:
                    await asyncio.wait_for(client.wake.wait(), hub.ping_interval)
                except (TimeoutError, asyncio.TimeoutError):
                    # FF-0865: the server keepalive never refreshes the idle timeout.
                    if ctx.trust is None or not ctx.trust.session_valid(session, touch=False):
                        client.close(_session_ended_reason(ctx))
                    else:
                        client.push({'type': 'ping', 'seq': hub.latest_seq()})
            while client.items:
                await websocket.send_text(_dumps(client.items.popleft()).decode('utf-8'))
            if client.closing is not None:
                ended = client.closing.startswith(SESSION_ENDED) or client.closing.startswith('disconnected')
                await websocket.send_text(json.dumps({'type': 'closing', 'reason': client.closing}))
                await websocket.close(code=CLOSE_SESSION_ENDED if ended else CLOSE_GOING_AWAY,
                                      reason=client.closing[:120])
                return

    async def _serve(websocket: WebSocket, client: EventClient, session) -> None:
        # Held by the task registry; _serve awaits both and reads their errors itself.
        receiver = tasks.spawn(_receive(websocket, client, session), name='events socket receive', report=False)
        sender = tasks.spawn(_send(websocket, client, session), name='events socket send', report=False)
        try:
            done, pending = await asyncio.wait({receiver, sender}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in pending:
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
            for task in done:
                error = task.exception()
                if error is not None and not isinstance(error, (WebSocketDisconnect, RuntimeError, OSError)):
                    logger.debug('event socket ended: %s', type(error).__name__)
        finally:
            if websocket.application_state == WebSocketState.CONNECTED and \
                    websocket.client_state == WebSocketState.CONNECTED:
                try:
                    await websocket.close(code=CLOSE_GOING_AWAY)
                except Exception:                            # noqa: BLE001
                    pass

    # ------------------------------------------------------------------ text by reading
    @app.get('/v1/text', dependencies=[Depends(require_trusted_client)])
    async def text_sources():
        sources = [{'id': topic, 'kind': 'event_text', 'lines': log.size()} for topic, log in hub.texts.items()]
        sources += [{'id': op_id, 'kind': 'operation'} for op_id in text_source_ops(ctx)]
        return respond(envelope.ok('text', sources), 200)

    @app.get('/v1/text/{source}', dependencies=[Depends(require_trusted_client)])
    async def text_read(source: str, request: Request):
        from_line = _int_param(request.query_params.get('from_line'), 'from_line', negative=True)
        max_lines = _int_param(request.query_params.get('max_lines'), 'max_lines')
        page = {} if from_line is None else {'from_line': from_line}     # unset: each source's own first line
        # APP_FAULTS G-S6: the source's own parameters (console.log's stream) go to its operation
        own = {k: v for k, v in request.query_params.items() if k not in PAGE_PARAMS}
        max_lines = MAX_TEXT_LINES if max_lines is None else min(max_lines, MAX_TEXT_LINES)
        log = hub.texts.get(source)
        if log is not None:
            lines = log.read(page.get('from_line', 1), max_lines)
            return respond(envelope.ok(source, {'source': source, **lines}), 200)
        if source in text_source_ops(ctx):
            return await run_command(ctx, source, {**own, **page, 'max_lines': max_lines})
        body = envelope.error(source, 'not_found', f'no text source {source!r}', {'reason': 'unknown_text_source'})
        return respond(body, envelope.status_of(body))


__all__ = ['extend', 'TEXT_SOURCE_RESULT', 'text_source_ops']
