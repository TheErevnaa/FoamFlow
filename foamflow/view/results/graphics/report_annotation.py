# -*- coding: utf-8 -*-
"""P4 REP-20: scene annotation text bound to a live report value.

An annotation line (Scenes > Annotations, or the Annotations dialog) may hold
``{report:<definition name>}``; the scene shows the definition's last
computed value there (e.g. ``Δp = {report:dp-1}`` -> ``Δp = Δp = 12.5 Pa``).
The text with its token is what the graphic saves, so the binding is restored
on reopen; the value comes from the report definition's saved ``lastValue``,
and a Compute on the Quantities page (``notify``) updates every open scene
that shows it.

``install()`` wraps ``scene_tools.applyAnnotations`` (the one function that
builds the text actors, for the view, its restore and the dialog): after it
ran, each actor whose source line holds a token gets the expanded text.
"""
from __future__ import annotations

import json
import logging
import re
import weakref

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r'\{report:([^{}|]+?)\}')
NOT_COMPUTED = '(not computed yet)'
_values: dict = {}          # name -> last value text (this session's Computes)
_live: dict = {}            # id(sceneManager) -> (sceneManager ref, graphic ref)
_installed = {'done': False}


def token(name: str) -> str:
    return '{report:' + str(name) + '}'


def tokenRefusal(name: str) -> str:
    """Why ``name`` cannot be bound in an annotation ('' when it can)."""
    if not str(name or '').strip():
        return 'The report has no name.'
    if any(c in str(name) for c in '{}|'):
        return 'A report name with { } or | cannot be shown in an annotation; rename the report.'
    return ''


def _savedValue(name: str):
    try:
        from foamflow.base.report.report import ReportManager
        for d in ReportManager.getReportDefinitions():
            if d.name == name:
                return (d.options or {}).get('lastValue') or None
    except Exception:
        logger.debug('report annotation: definitions unavailable', exc_info=True)
    return None


def valueOf(name: str) -> str:
    name = str(name).strip()
    if name in _values:
        return _values[name]
    return _savedValue(name) or NOT_COMPUTED


def expand(text: str) -> str:
    return TOKEN_RE.sub(lambda m: valueOf(m.group(1)), str(text or ''))


def names(text: str) -> set:
    return {m.strip() for m in TOKEN_RE.findall(str(text or ''))}


def _texts(graphic) -> list:
    try:
        data = json.loads(graphic.renderOptions.get('annotations', '{}') or '{}')
    except (ValueError, AttributeError):
        return []
    items = data.get('texts', []) if isinstance(data, dict) else []
    return [i for i in items if isinstance(i, dict)]


def _ref(obj):
    try:
        return weakref.ref(obj)
    except TypeError:
        return lambda: obj


def bind(graphic, sceneManager) -> int:
    """Expand the tokens of ``graphic``'s annotation actors; returns how many
    actors are bound (and remembers the scene for ``notify``)."""
    actors = getattr(sceneManager, '_textAnnotations', {}) or {}
    bound = 0
    for i, item in enumerate(_texts(graphic)):
        text = str(item.get('text', ''))
        if not TOKEN_RE.search(text):
            continue
        actor = actors.get(f'text-{i}')
        if actor is not None:
            actor.SetInput(expand(text))
            bound += 1
    if bound:
        _live[id(sceneManager)] = (_ref(sceneManager), _ref(graphic))
    else:
        _live.pop(id(sceneManager), None)
    return bound


def _render(sceneManager) -> None:
    try:
        window = sceneManager.renderer().GetRenderWindow()
        if window is not None:
            window.Render()
    except Exception:
        logger.debug('report annotation: render skipped', exc_info=True)


def notify(name: str, value: str) -> int:
    """A report's value changed: re-expand every open scene that shows it."""
    _values[str(name).strip()] = str(value or '') or NOT_COMPUTED
    updated = 0
    for key, (smRef, gRef) in list(_live.items()):
        sceneManager, graphic = smRef(), gRef()
        if sceneManager is None or graphic is None:
            _live.pop(key, None)
            continue
        if any(str(name).strip() in names(i.get('text', '')) for i in _texts(graphic)):
            bind(graphic, sceneManager)
            _render(sceneManager)
            updated += 1
    return updated


def install() -> None:
    if _installed['done']:
        return
    from foamflow.view.results.graphics import scene_tools
    plain = scene_tools.applyAnnotations

    def applyAnnotations(graphic, sceneManager):
        plain(graphic, sceneManager)
        try:
            bind(graphic, sceneManager)
        except Exception:
            logger.debug('report annotation: not bound', exc_info=True)
    applyAnnotations.__doc__ = plain.__doc__
    applyAnnotations._reportBound = True
    scene_tools.applyAnnotations = applyAnnotations
    _installed['done'] = True


def addReportLine(view, name: str, corner: str = 'top-left', size: int = 16) -> str:
    """Add ``<name>: {report:<name>}`` to ``view``'s annotations (saved with the
    graphic); '' on success, else the reason."""
    reason = tokenRefusal(name)
    if reason:
        return reason
    graphic = getattr(view, '_graphic', None)
    if graphic is None or getattr(view, '_sceneManager', None) is None:
        return 'Open a graphic first: the value is shown in its scene.'
    install()
    from foamflow.view.results.graphics import scene_tools as st
    data = st.annotationData(graphic)
    texts = [t for t in data.get('texts', []) if isinstance(t, dict)]
    if any(token(name) in str(t.get('text', '')) for t in texts):
        return f'The scene already shows {name}.'
    texts.append({'text': f'{name}: {token(name)}', 'corner': corner, 'size': int(size)})
    data['texts'] = texts
    st.setAnnotationData(view, data)
    return ''
