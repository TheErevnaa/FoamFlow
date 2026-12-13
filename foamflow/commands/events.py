# -*- coding: utf-8 -*-
"""A small widget-free event publisher.

    from foamflow.commands.events import publisher
    token = publisher().subscribe(callback, topics=('store.changed',))
    publisher().unsubscribe(token)

``callback(event)`` receives a plain dict ``{'topic', 'seq', 'data'}``. Events
are delivered synchronously on the thread that emits them (the GUI thread for
everything the session emits). A subscriber that raises is logged and skipped;
the others still receive the event. Subscribing or unsubscribing inside a
callback is safe.

Topics (``TOPICS``):

* ``operation.started`` / ``operation.finished`` -- every command the session
  runs (``data``: op, depth, and on finish ok, code, duration_ms);
* ``store.changed`` -- a command that writes committed;
* ``job.started`` / ``job.finished`` -- a long-running command;
* ``case.opened`` / ``case.closed`` / ``run.state`` / ``run.progress`` --
  forwarded from the workflow's own signals by :func:`bridge_workflow_signals`;
* ``mesh.changed`` -- the case's mesh changed: emitted by the session after an
  operation flagged ``changes_mesh`` succeeded (``data``: op, and job_id for a
  job), and by :func:`notify_mesh_changed` for a window path that changes the
  mesh without a command (``data``: source, and what the caller adds). A
  window showing the mesh reloads it on this topic.

No Qt is imported here.
"""
from __future__ import annotations

import itertools
import logging
import threading
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

TOPICS = ('operation.started', 'operation.finished', 'store.changed', 'job.started', 'job.finished',
          'case.opened', 'case.closed', 'run.state', 'run.progress',
          # the monitoring family (foamflow/commands/monitoring/growth.py): file growth, the end of a solve
          'monitoring.log.grew', 'monitoring.residuals.grew', 'monitoring.monitor.grew', 'run.solve_ended',
          'mesh.changed')


class Publisher:
    def __init__(self):
        self._subs: dict = {}
        self._tokens = itertools.count(1)
        self._seq = itertools.count(1)
        self._lock = threading.Lock()

    def subscribe(self, callback: Callable[[dict], None], topics: Optional[Iterable[str]] = None) -> int:
        """Register ``callback`` for ``topics`` (all topics when None); returns a token."""
        wanted = None if topics is None else frozenset(topics)
        with self._lock:
            token = next(self._tokens)
            self._subs[token] = (callback, wanted)
        return token

    def unsubscribe(self, token: int) -> bool:
        with self._lock:
            return self._subs.pop(token, None) is not None

    def emit(self, topic: str, **data) -> dict:
        event = {'topic': topic, 'seq': next(self._seq), 'data': data}
        with self._lock:
            subs = list(self._subs.items())
        for _token, (callback, wanted) in subs:
            if wanted is not None and topic not in wanted:
                continue
            try:
                callback(event)
            except Exception:                    # noqa: BLE001 - one subscriber never stops the others
                logger.exception('event subscriber failed on %s', topic)
        return event

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)


_publisher: Optional[Publisher] = None


def publisher() -> Publisher:
    global _publisher
    if _publisher is None:
        _publisher = Publisher()
    return _publisher


# (signal attribute on the workflow facade, topic, how the argument is named)
WORKFLOW_SIGNALS = (
    ('case_loaded', 'case.opened', 'name'),
    ('case_cleared', 'case.closed', None),
    ('run_state_changed', 'run.state', 'state'),
    ('progress', 'run.progress', 'text'),
)


def bridge_workflow_signals(facade, pub: Optional[Publisher] = None) -> list:
    """Forward the workflow facade's signals to ``pub``. ``facade`` is the
    already-made facade instance (this module never imports it). Returns
    ``[(signal, slot)]`` so the caller can disconnect."""
    pub = pub or publisher()
    links = []
    for attr, topic, arg in WORKFLOW_SIGNALS:
        signal = getattr(facade, attr, None)
        if signal is None:
            continue

        def slot(*args, _topic=topic, _arg=arg):
            data = {_arg: args[0]} if (_arg and args) else {}
            pub.emit(_topic, **data)

        signal.connect(slot)
        links.append((signal, slot))
    from .monitoring.growth import install_end_event; install_end_event(pub)  # noqa: E702 - run.solve_ended
    return links


def notify_mesh_changed(source: str = 'window', pub: Optional[Publisher] = None, **data) -> dict:
    """Emit ``mesh.changed`` for a mesh change made outside a command (the window's own import,
    transform or repair path). ``data`` is JSON-able (for example ``region``)."""
    return (pub or publisher()).emit('mesh.changed', source=source, **data)


__all__ = ['Publisher', 'publisher', 'TOPICS', 'WORKFLOW_SIGNALS', 'bridge_workflow_signals',
           'notify_mesh_changed']
