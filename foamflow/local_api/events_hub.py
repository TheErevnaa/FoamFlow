# -*- coding: utf-8 -*-
"""The command layer's events, handed from the GUI thread to the event sockets.

``EventHub`` subscribes to ``foamflow.commands.events.publisher()`` (every
topic). Each event the window emits -- on the GUI thread -- becomes a frame::

    {"type": "event", "seq": <int>, "topic": "<topic>", "data": {...}, "time": <epoch s>}

``seq`` is the hub's own number: it starts at 1 for each start of the API and
rises by one per event, with no gaps. The hub keeps the last ``ring_size``
frames, so a client that reconnects with ``since=<last seq it saw>`` receives
what it missed, as long as it is still held.

Each open socket has its own bounded queue (``queue_limit`` frames) on the
server thread; the GUI thread never waits for a socket. Frames are handed over
with ``loop.call_soon_threadsafe``.

Drop policy: when a socket's queue is full, NEW frames for that socket are
dropped (the ones already queued are kept, so the order never changes). When
room returns, the socket first receives one notice::

    {"type": "dropped", "count": <n>, "first_seq": <a>, "last_seq": <b>, "total": <all dropped so far>}

then the frame that found room. ``first_seq``..``last_seq`` is one unbroken
range; a client may reconnect with ``since=<first_seq - 1>`` to fetch it from
the ring.

``TextLog`` keeps the text lines of ``run.progress`` events (the window's run
progress text) with absolute line numbers, for ``GET /v1/text/run.progress``.

Imports no web library and no Qt.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import threading
import time
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

RING_SIZE = 2000
QUEUE_LIMIT = 256
PING_INTERVAL_S = 15.0
TEXT_LINES = 5000
TEXT_TOPICS = {'run.progress': 'text'}       # topic -> the data key holding text


class TextLog:
    """Lines with absolute numbers (the first line ever kept is line 1)."""

    def __init__(self, limit: int = TEXT_LINES):
        self._lines = collections.deque(maxlen=limit)
        self._next = 1
        self._lock = threading.Lock()

    def append(self, text) -> None:
        if text is None:
            return
        with self._lock:
            for line in str(text).splitlines() or ['']:
                self._lines.append(line)
                self._next += 1

    def read(self, from_line: int = 1, max_lines: int = 1000) -> dict:
        """A negative *from_line* counts back from the end (-2: the last two
        lines), as the operation text sources do."""
        with self._lock:
            first = self._next - len(self._lines)
            asked = int(from_line)
            asked = self._next + asked if asked < 0 else asked
            start = max(asked, first)
            offset = start - first
            lines = list(self._lines)[offset:offset + max(0, int(max_lines))]
            return {'lines': lines, 'from_line': start, 'next_line': start + len(lines),
                    'first_line': first, 'end_line': self._next, 'truncated': asked < first}

    def size(self) -> int:
        with self._lock:
            return len(self._lines)


class EventClient:
    """One socket's queue. Lives on the server thread's loop; every method but
    ``__init__`` runs on that loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop, limit: int = QUEUE_LIMIT,
                 topics: Optional[Iterable[str]] = None):
        self.loop = loop
        self.limit = max(2, int(limit))
        self.topics = None if not topics else frozenset(topics)
        self.items: collections.deque = collections.deque()
        self.wake = asyncio.Event()
        self.closing: Optional[str] = None
        self._dropped: Optional[dict] = None
        self.dropped_total = 0

    def wants(self, frame: dict) -> bool:
        return self.topics is None or frame.get('topic') in self.topics

    def push(self, frame: dict) -> None:
        """A frame the client must get (hello, backlog, pong): no limit."""
        self.items.append(frame)
        self.wake.set()

    def offer(self, frame: dict) -> None:
        """A live event frame, under the drop policy."""
        if self.closing is not None or not self.wants(frame):
            return
        seq = frame.get('seq')
        if self._dropped is not None:
            if len(self.items) + 2 <= self.limit:
                self.items.append({'type': 'dropped', **self._dropped, 'total': self.dropped_total})
                self._dropped = None
                self.items.append(frame)
            else:
                self._dropped['count'] += 1
                self._dropped['last_seq'] = seq
                self.dropped_total += 1
        elif len(self.items) >= self.limit:
            self._dropped = {'count': 1, 'first_seq': seq, 'last_seq': seq}
            self.dropped_total += 1
        else:
            self.items.append(frame)
        self.wake.set()

    def close(self, reason: str) -> None:
        if self.closing is None:
            self.closing = reason
        self.wake.set()


class EventHub:
    def __init__(self, *, ring_size: int = RING_SIZE, queue_limit: int = QUEUE_LIMIT,
                 ping_interval: float = PING_INTERVAL_S, text_lines: int = TEXT_LINES):
        self.queue_limit = queue_limit
        self.ping_interval = float(ping_interval)
        self._ring: collections.deque = collections.deque(maxlen=ring_size)
        self._seq = 0
        self._clients: set = set()
        self._lock = threading.Lock()
        self._pub = None
        self._token = None
        self.texts = {topic: TextLog(text_lines) for topic in TEXT_TOPICS}
        self.counts = {'events': 0, 'sockets_opened': 0}

    # ------------------------------------------------------------------ the publisher
    def attach(self, pub=None) -> 'EventHub':
        """Subscribe to the command layer's publisher (every topic)."""
        if self._token is None:
            if pub is None:
                from foamflow.commands.events import publisher
                pub = publisher()
            self._pub = pub
            self._token = pub.subscribe(self.publish)
        return self

    def detach(self) -> None:
        if self._token is not None and self._pub is not None:
            self._pub.unsubscribe(self._token)
        self._token = None

    def publish(self, event: dict) -> dict:
        """Called on the GUI thread (the publisher's callback). Never blocks on a socket."""
        topic = str(event.get('topic'))
        data = event.get('data') or {}
        key = TEXT_TOPICS.get(topic)
        if key is not None and isinstance(data, dict) and key in data:
            self.texts[topic].append(data[key])
        with self._lock:
            self._seq += 1
            frame = {'type': 'event', 'seq': self._seq, 'topic': topic, 'data': data, 'time': time.time()}
            self._ring.append(frame)
            clients = list(self._clients)
            self.counts['events'] += 1
        for client in clients:
            self._hand(client, client.offer, frame)
        return frame

    @staticmethod
    def _hand(client: EventClient, fn, *args) -> None:
        try:
            client.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:                                 # the server loop has closed
            pass

    # ------------------------------------------------------------------ sockets
    def register(self, client: EventClient, since: Optional[int]) -> tuple:
        """Add ``client``; returns ``(hello, backlog)``. Under one lock with
        ``publish``, so the backlog and the live frames neither overlap nor
        leave a gap."""
        with self._lock:
            self._clients.add(client)
            self.counts['sockets_opened'] += 1
            oldest = self._ring[0]['seq'] if self._ring else self._seq + 1
            hello = {'type': 'hello', 'seq': self._seq, 'oldest_seq': oldest, 'queue_limit': client.limit,
                     'ping_interval_s': self.ping_interval}
            backlog = []
            if since is not None:
                backlog = [f for f in self._ring if f['seq'] > since and client.wants(f)]
                hello['since'] = since
                hello['missed'] = since + 1 < oldest and since < self._seq
        return hello, backlog

    def unregister(self, client: EventClient) -> None:
        with self._lock:
            self._clients.discard(client)

    def socket_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def close_all(self, reason: str = 'closed') -> int:
        """Ask every socket to close (from any thread)."""
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            self._hand(client, client.close, reason)
        return len(clients)

    def shutdown(self, reason: str = 'the window is closing') -> None:
        self.detach()
        self.close_all(reason)


__all__ = ['EventHub', 'EventClient', 'TextLog', 'TEXT_TOPICS', 'RING_SIZE', 'QUEUE_LIMIT', 'PING_INTERVAL_S']
