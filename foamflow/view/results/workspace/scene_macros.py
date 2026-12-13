#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 SCN-16: record and replay a picture-making session (a macro).

The Screenshot tab gains a "Macros" group.  "● Record" starts a recording;
while it runs, these actions on the Scenes page are kept as steps:

* applying a saved scene              ``{'op': 'scene', 'uuid', 'name'}``
* saving a screenshot                 ``{'op': 'screenshot', 'options'}``
  (scale, transparency, DPI ... as set then; the file is numbered anew)
* adding the view to / clearing / saving the composed image
                                      ``montageAdd`` / ``montageClear`` /
                                      ``{'op': 'montageSave', 'columns', 'captions'}``
* exporting the 3D scene              ``{'op': 'export3d', 'format'}``

Pressing it again asks for a name and saves the macro with the project in
``<case>/results/media/.scene_macros.json`` (a dot file the media gallery
skips, like the Images page's own store).  "▶ Play" replays the chosen macro
step by step, letting the view settle after each scene.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from foamflow.commands.results_graphics import client as _gclient

logger = logging.getLogger(__name__)

STORE_NAME = '.scene_macros.json'
SHOT_OPTION_KEYS = ('scale', 'transparent', 'whitePaper', 'quality', 'dpi', 'samples',
                    'includeLegend', 'includeAnnotations')
SETTLE_MS = 600          # after a scene: its graphics load and draw


# ---------------------------------------------------------------------- #
# store
def storePath(page) -> Path | None:
    folder = page._defaultShotFolder() or page._shotFolder.text().strip()
    return Path(folder) / STORE_NAME if folder else None


def loadMacros(path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return []
    macros = data.get('macros', []) if isinstance(data, dict) else []
    return [m for m in macros if isinstance(m, dict) and m.get('name')
            and isinstance(m.get('steps'), list)]


def saveMacros(path, macros) -> None:
    path = Path(path)
    # results.scenes.macros_save: the folder made, the file replaced atomically
    _gclient.macros_save(path, macros)


# ---------------------------------------------------------------------- #
# recording
class Recorder:
    def __init__(self, page):
        self._page = page
        self.steps = None            # None = not recording

    def isRecording(self) -> bool:
        return self.steps is not None

    def start(self) -> None:
        self.steps = []

    def stop(self) -> list:
        steps, self.steps = self.steps or [], None
        return steps

    def add(self, op: str, **kw) -> None:
        if self.steps is not None and not getattr(self._page, '_macroPlaying', False):
            self.steps.append(dict(op=op, **kw))
            if getattr(self._page, '_macroStatus', None) is not None:
                _syncStatus(self._page)


def _wrapApplyScene(page, recorder) -> None:
    original = page.applyScene          # the card buttons look it up at click time

    def applyScene(scene):
        result = original(scene)
        recorder.add('scene', uuid=str(scene.uuid), name=getattr(scene, 'name', ''))
        return result
    page.applyScene = applyScene
    page._macroApplyScene = original


def _shotOptions(page) -> dict:
    options = page.shotOptions()
    return {k: options[k] for k in SHOT_OPTION_KEYS if k in options}


def _connect(page, recorder, host) -> None:
    from PySide6.QtWidgets import QPushButton

    def on(name, fn):
        button = host.findChild(QPushButton, name)
        if button is not None:
            button.clicked.connect(lambda _c=False: fn())
    on('results.shot.save', lambda: recorder.add('screenshot', options=_shotOptions(page)))
    on('results.montage.add', lambda: recorder.add('montageAdd'))
    on('results.montage.clear', lambda: recorder.add('montageClear'))
    on('results.montage.save', lambda: recorder.add(
        'montageSave', columns=page._montageColumns.value(),
        captions=page._montageCaptions.isChecked()))
    on('results.export3d.save', lambda: recorder.add(
        'export3d', format=page._export3dFormat.currentData()))


# ---------------------------------------------------------------------- #
# playback
def _settle(ms: int) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    # A zero-ms timer still lets one pass of queued events run, without a bare
    # processEvents() call (the product has exactly one, tests/test_the_logs_nobody_read.py).
    loop = QEventLoop()
    QTimer.singleShot(max(ms, 0), loop.quit)
    loop.exec()


def play(page, steps, settle=None) -> list:
    """Replay ``steps``; returns [(op, result)].  Unknown or failing steps are
    reported and skipped."""
    from . import scene_export3d, scene_montage
    from .scenes_page import loadScenes
    settle = SETTLE_MS if settle is None else settle
    done = []
    page._macroPlaying = True
    try:
        for step in steps:
            op = step.get('op')
            try:
                if op == 'scene':
                    scene = next((s for s in loadScenes() if str(s.uuid) == step.get('uuid')), None)
                    if scene is None:
                        raise LookupError(f"scene {step.get('name') or step.get('uuid')} is gone")
                    result = page._macroApplyScene(scene)
                    _settle(settle)
                elif op == 'screenshot':
                    result = _screenshot(page, step.get('options') or {})
                elif op == 'montageAdd':
                    result = scene_montage.addCurrentView(page)
                elif op == 'montageClear':
                    result = scene_montage.clearTiles(page)
                elif op == 'montageSave':
                    page._montageColumns.setValue(int(step.get('columns', 2)))
                    page._montageCaptions.setChecked(bool(step.get('captions', True)))
                    result = scene_montage.saveMontage(page)
                elif op == 'export3d':
                    combo = page._export3dFormat
                    combo.setCurrentIndex(max(0, combo.findData(step.get('format', 'gltf'))))
                    result = scene_export3d.exportFromPage(page)
                else:
                    raise ValueError(f'unknown step {op!r}')
            except Exception as exc:                    # noqa: BLE001
                logger.warning('macro step %s skipped: %s', op, exc)
                result = exc
            done.append((op, result))
    finally:
        page._macroPlaying = False
    return done


def _screenshot(page, options: dict):
    old = page.shotOptions()
    widgets = {'scale': page._shotScale, 'dpi': page._shotDpi, 'quality': page._shotQuality,
               'samples': page._shotSamples}
    checks = {'transparent': page._shotTransparent, 'whitePaper': page._shotWhite,
              'includeLegend': page._shotLegend, 'includeAnnotations': page._shotAnnotations}
    try:
        for k, w in widgets.items():
            if k in options:
                w.setValue(options[k])
        for k, w in checks.items():
            if k in options:
                w.setChecked(bool(options[k]))
        return page.saveShot()
    finally:
        for k, w in widgets.items():
            w.setValue(old[k])
        for k, w in checks.items():
            w.setChecked(bool(old[k]))


# ---------------------------------------------------------------------- #
# Screenshot tab group
def install(page, outer) -> None:
    from foamflow.view.widgets.narrow_widgets import wrapRow
    from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel
    recorder = Recorder(page)
    page._macroRecorder = recorder
    page._macroPlaying = False
    _wrapApplyScene(page, recorder)
    _connect(page, recorder, outer.parentWidget() or page)
    box = QGroupBox(page.tr('Macros'))
    box.setObjectName('results.macro.group')
    box.setToolTip(page.tr('Record scenes, screenshots, composed images and 3D exports, '
                           'then replay them in one click'))
    form = QFormLayout(box)
    page._macroList = QComboBox()
    page._macroList.setObjectName('results.macro.list')
    form.addRow(page.tr('Macro'), page._macroList)
    page._macroStatus = QLabel()
    page._macroStatus.setObjectName('results.macro.status')
    page._macroStatus.setProperty('muted', True)
    page._macroStatus.setWordWrap(True)
    form.addRow(page.tr('Steps'), page._macroStatus)
    page._macroRecord = page._button('results.macro.record', page.tr('● Record'),
                                     lambda: toggleRecord(page))
    page._macroRecord.setCheckable(True)
    page._macroPlay = page._button('results.macro.play', page.tr('▶ Play'),
                                   lambda: playSelected(page))
    page._macroDelete = page._button('results.macro.delete', page.tr('Delete'),
                                     lambda: deleteSelected(page))
    form.addRow(wrapRow([page._macroRecord, page._macroPlay, page._macroDelete]))
    page._macroList.currentIndexChanged.connect(lambda _i: _syncStatus(page))
    outer.insertWidget(max(0, outer.count() - 1), box)    # above the stretch
    page._macroBox = box
    reload(page)


def reload(page, select: str = '') -> None:
    path = storePath(page)
    page._macros = loadMacros(path) if path is not None else []
    current = select or page._macroList.currentText()
    page._macroList.blockSignals(True)
    page._macroList.clear()
    for m in page._macros:
        page._macroList.addItem(m['name'])
    index = page._macroList.findText(current)
    page._macroList.setCurrentIndex(index if index >= 0 else 0)
    page._macroList.blockSignals(False)
    _syncStatus(page)


def _selected(page):
    i = page._macroList.currentIndex()
    return page._macros[i] if 0 <= i < len(page._macros) else None


def _describe(steps) -> str:
    names = {'scene': lambda s: f"scene {s.get('name') or ''}".strip(),
             'screenshot': lambda s: 'screenshot', 'montageAdd': lambda s: 'add view',
             'montageClear': lambda s: 'clear views', 'montageSave': lambda s: 'save composed',
             'export3d': lambda s: f"3D {s.get('format', '')}".strip()}
    return ' → '.join(names.get(s.get('op'), lambda s: str(s.get('op')))(s) for s in steps)


def _syncStatus(page) -> None:
    rec = page._macroRecorder
    if rec.isRecording():
        page._macroStatus.setText(page.tr('Recording: {0} step(s) — {1}').format(
            len(rec.steps), _describe(rec.steps)))
    else:
        macro = _selected(page)
        page._macroStatus.setText(_describe(macro['steps']) if macro else
                                  page.tr('Nothing recorded yet'))
    page._macroPlay.setEnabled(_selected(page) is not None and not rec.isRecording())
    page._macroDelete.setEnabled(_selected(page) is not None and not rec.isRecording())
    page._macroRecord.setText(page.tr('■ Stop') if rec.isRecording() else page.tr('● Record'))


def _askName(page, default: str) -> str:
    from PySide6.QtWidgets import QInputDialog
    name, ok = QInputDialog.getText(page, page.tr('Save macro'), page.tr('Name'), text=default)
    return name.strip() if ok else ''


def toggleRecord(page) -> None:
    rec = page._macroRecorder
    if not rec.isRecording():
        rec.start()
        page._macroRecord.setChecked(True)
        _syncStatus(page)
        return
    steps = rec.stop()
    page._macroRecord.setChecked(False)
    path = storePath(page)
    name = _askName(page, f'macro {len(page._macros) + 1}') if steps and path else ''
    if name:
        macros = [m for m in page._macros if m['name'] != name] + [{'name': name, 'steps': steps}]
        saveMacros(path, macros)
        reload(page, select=name)
    _syncStatus(page)


def playSelected(page) -> list:
    macro = _selected(page)
    if macro is None:
        return []
    done = play(page, macro['steps'])
    failed = sum(isinstance(r, Exception) for _op, r in done)
    page._macroStatus.setText(page.tr('Played {0} step(s){1}').format(
        len(done), page.tr(', {0} skipped').format(failed) if failed else ''))
    return done


def deleteSelected(page) -> None:
    macro = _selected(page)
    path = storePath(page)
    if macro is None or path is None:
        return
    saveMacros(path, [m for m in page._macros if m['name'] != macro['name']])
    reload(page)


def refreshStatus(page) -> None:
    """Called after recorded actions so the step list stays current."""
    if getattr(page, '_macroRecorder', None) is not None:
        _syncStatus(page)
