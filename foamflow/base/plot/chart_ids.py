# -*- coding: utf-8 -*-
"""Stable chart ids (FF-0259, owner's decision 2026-11-19).

Every chart has an id the person sees (the chart properties panel) and the API
uses to name it (``widgets.chart.*``, ``docks.charts.list``): ``chart-<n>``.

* An id is given once, when its chart is first created, from the project's
  counter; the counter only grows, so an id is never given again, also not
  after its chart was deleted.
* A chart is named by what it shows (its *key*): ``residuals``, a monitor
  (``monitor:<uuid>`` or ``monitor:<uuid>:<n>`` for a force monitor's three
  charts), a Results plot (``plot:<uuid>``). The same key answers the same id
  every time, also after the project is reopened.
* Stored with the project in the case database, in the free ``/reports``
  branch:

      <reports><charts><next>4</next>
        <chart><key>residuals</key><id>chart-1</id></chart> ...</charts></reports>

  A project saved before ids existed has no ``charts`` element: its charts are
  given ids the first time they are shown (then stored like any other).
* A chart with no key (none of the above) gets a fresh id of the project's
  counter when it is created; it is not stored by key (nothing else will show
  it again). Without an open project the ids come from a process counter
  (``chart-t<n>``) and are not stored.
* Loading a project (owner's decision Q3, 2026-11-19): the first time an id is
  asked for, every chart the project stores is given its id at once, in one
  fixed order (residuals; force, point, surface, volume monitors; Results plots;
  each in stored order). The project is NOT marked modified by this: the same
  ids come out on every load until the project is saved, and they are saved
  with the next save. An id given later (a chart created after the load) is an
  edit like any other and marks the project modified.
* Deleting a Results plot clears its entry (owner's decision Q4, 2026-11-19);
  the counter keeps its value, so the id is never given again.
"""
from __future__ import annotations

import itertools
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

CHARTS_XPATH = '/reports/charts'
PREFIX = 'chart-'
_lock = threading.Lock()
_transient = itertools.count(1)


def _db():
    from foamflow.coredb import coredb
    return coredb.CoreDB() if coredb.loaded() else None


def _read(db) -> tuple:
    """``(next, {key: id})`` stored in ``db`` (``(1, {})`` when nothing is)."""
    from foamflow.coredb.libdb import nsmap
    if not db.exists(CHARTS_XPATH):
        return 1, {}
    root = db.getElement(CHARTS_XPATH)
    try:
        nxt = int((root.findtext('next', namespaces=nsmap) or '1').strip())
    except ValueError:
        nxt = 1
    table = {}
    for e in root.findall('chart', namespaces=nsmap):
        key = (e.findtext('key', namespaces=nsmap) or '').strip()
        cid = (e.findtext('id', namespaces=nsmap) or '').strip()
        if key and cid:
            table[key] = cid
    # an id read from the file is never given again, whatever ``next`` says
    used = [int(c[len(PREFIX):]) for c in table.values() if c.startswith(PREFIX) and c[len(PREFIX):].isdigit()]
    return max([nxt, *(u + 1 for u in used)]), table


def _write(db, nxt: int, table: dict) -> None:
    from foamflow.coredb.libdb import E
    element = E('charts', E('next', str(nxt)),
                *(E('chart', E('key', key), E('id', cid)) for key, cid in sorted(table.items())))
    with db:
        if not db.exists('/reports'):
            db.addElement('/configuration', E('reports'))
        if db.exists(CHARTS_XPATH):
            db.removeElement(CHARTS_XPATH)
        db.addElement('/reports', element)


def stored() -> dict:
    """``{key: id}`` stored with the open project ({} without one)."""
    db = _db()
    return dict(_read(db)[1]) if db is not None else {}


def id_for(key: Optional[str] = None) -> str:
    """The id of the chart that shows ``key``: the stored one, or a new one of the
    project's counter (stored when ``key`` is given). Without a project: a
    process id ``chart-t<n>`` (not stored)."""
    db = _db()
    if db is None:
        return f'{PREFIX}t{next(_transient)}'
    with _lock:
        _assignOnLoad(db)
        nxt, table = _read(db)
        if key and key in table:
            return table[key]
        cid = f'{PREFIX}{nxt}'
        if key:
            table[key] = cid
        try:
            _write(db, nxt + 1, table)
        except Exception:                   # noqa: BLE001 - a chart is still drawn without its id stored
            logger.exception('charts: the id %s of %s was not stored', cid, key)
        return cid


def residuals_key() -> str:
    return 'residuals'


def monitor_key(uuid, index: Optional[int] = None) -> str:
    return f'monitor:{uuid}' if index is None else f'monitor:{uuid}:{index}'


def plot_key(uuid) -> str:
    return f'plot:{uuid}'


def _loadKeys(db) -> list:
    """The keys of every chart the project stores, in the one fixed order (Q3)."""
    from foamflow.coredb.libdb import nsmap
    keys = [residuals_key()]
    for xpath, charts in (('/monitors/forces/forceMonitor', 3), ('/monitors/points/pointMonitor', 0),
                          ('/monitors/surfaces/surfaceMonitor', 0), ('/monitors/volumes/volumeMonitor', 0),
                          ('/reports/plots/plot', -1)):
        if not db.exists(xpath):
            continue
        for e in db.getElements(xpath):
            uid = (e.findtext('uuid', namespaces=nsmap) or '').strip()
            if not uid:
                continue
            if charts < 0:
                keys.append(plot_key(uid))
            elif charts:
                keys += [monitor_key(uid, i) for i in range(1, charts + 1)]
            else:
                keys.append(monitor_key(uid))
    return keys


def _assignOnLoad(db) -> None:
    """Once per loaded project: give every stored chart its id, in the fixed order,
    without marking the project modified (Q3). Called under ``_lock``."""
    if getattr(db, '_chartIdsLoaded', False):
        return
    db._chartIdsLoaded = True
    nxt, table = _read(db)
    missing = [k for k in _loadKeys(db) if k not in table]
    if not missing:
        return
    for key in missing:
        table[key] = f'{PREFIX}{nxt}'
        nxt += 1
    count = db.configCount
    try:
        _write(db, nxt, table)
    except Exception:                       # noqa: BLE001 - the charts are still drawn; ids are given one by one
        logger.exception('charts: the ids of the loaded project were not stored')
    finally:
        db._configCount = count             # the load is not an edit: the project stays as it was


def forget(key: str) -> None:
    """Clear the stored entry of ``key`` (its chart's thing was deleted, Q4). The
    counter keeps its value, so the id is never given again."""
    db = _db()
    if db is None or not key:
        return
    with _lock:
        _assignOnLoad(db)
        nxt, table = _read(db)
        if table.pop(key, None) is not None:
            _write(db, nxt, table)


__all__ = ['CHARTS_XPATH', 'PREFIX', 'stored', 'id_for', 'forget', 'residuals_key', 'monitor_key', 'plot_key']
