#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P4 VIEW-16: a cap on the face a plane clip cuts open.

The display clip (Display Filters › Clip, graphic editor › Filters › Clip)
cuts the surfaces a graphic draws, which leaves the model hollow.  With
``clip.cap`` on, the cut loops are filled:

* ``clip.capColor`` empty  -> the cap is appended to the clipped surface and is
  coloured by the graphic's field like the rest of it (the field is
  interpolated onto the cap);
* ``clip.capColor`` ``#rrggbb`` -> the cap is drawn as its own actor in that
  solid colour.

Pure VTK helpers (``capPolyData``, ``appendCap``) run in the display control's
worker thread; ``syncCapActor`` runs on the GUI thread after the pipeline;
``installCapControls`` / ``writeCapProps`` add the two controls to the clip
group of a ``FiltersPanel``.

R11.14 A2.4 P4: ``capPolyData`` and ``capSource`` live in
``foamflow.volume_ops._section``; the cap's source surface is the outer surface
of the cut pieces (FF-1115x: no processor-interface faces).
"""
from __future__ import annotations

import logging

from vtkmodules.vtkCommonDataModel import vtkPolyData
from vtkmodules.vtkFiltersCore import vtkAppendPolyData

from foamflow.base.graphic import props_xml as propsutil

logger = logging.getLogger(__name__)

CAP_KEY = 'clip.cap'
CAP_COLOR_KEY = 'clip.capColor'
DEFAULT_SOLID = '#b0b0b0'


# ---------------------------------------------------------------------- #
# settings
def capSettings(props) -> tuple[bool, str]:
    """(on, colour); colour '' = by field."""
    on = (propsutil.getStr(props, 'clip.shape', '') == 'plane'
          and propsutil.getBool(props, CAP_KEY))
    return on, propsutil.getStr(props, CAP_COLOR_KEY, '').strip()


def _hexToRgb(text: str):
    text = text.lstrip('#')
    if len(text) != 6:
        raise ValueError(f'not a #rrggbb colour: {text!r}')
    return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


# ---------------------------------------------------------------------- #
# geometry (worker thread)
# R11.14 A2.4 P4: the cut and the fill run in foamflow.volume_ops._section (where the
# volume is held); a volume or a composite is capped from its outer surface (FF-1115p).
from foamflow.volume_ops._section import _matchArrays, capPolyData, capSource  # noqa: E402,F401


def appendCap(tail, data, props, control=None):
    """Called by ``DisplayControl._computeFilteredDataSet`` right after the
    clip.  Returns the algorithm that replaces ``tail`` (cap by field), or
    None (cap off, or a solid cap kept on ``control._capData``)."""
    if control is not None:
        control._capData = None
    on, colour = capSettings(props)
    if not on or data is None:
        return None
    try:
        origin = propsutil.getFloats(props, 'clip.origin', (0, 0, 0))
        normal = propsutil.getFloats(props, 'clip.normal', (0, 0, 1))
        source = None if _serverHeld(data) else capSource(data)  # composite / unstructured -> outer surface (FF-1115p)
        cap = capPolyData(source, origin, normal) if source is not None else _serverCap(data, origin, normal)  # R11.14 win
    except Exception:
        logger.exception('section_cap: cap not built')
        from foamflow.view.results.graphics import results_notice
        results_notice.tellFromAnyThread('The section cap could not be built; the cut is shown open.')
        return None
    if cap.GetNumberOfCells() == 0:
        return None
    if colour:
        if control is not None:
            control._capData = cap
        return None
    append = vtkAppendPolyData()
    append.AddInputConnection(tail.GetOutputPort())
    append.AddInputData(cap)
    return append


# ---------------------------------------------------------------------- #
# solid cap actor (GUI thread)
def syncCapActor(control) -> None:
    """Create, update or remove the solid-colour cap actor of a control."""
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
    data = getattr(control, '_capData', None)
    actor = getattr(control, '_capActor', None)
    on, colour = capSettings(control.displayItem.properties)
    if data is None or not on or not colour:
        if actor is not None:
            control._removeActor(actor)
            control._capActor = None
        return
    try:
        rgb = _hexToRgb(colour)
    except ValueError:
        rgb = _hexToRgb(DEFAULT_SOLID)
    if actor is None:
        mapper = vtkPolyDataMapper()
        mapper.ScalarVisibilityOff()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.SetPickable(False)
        control._capActor = actor
        control._addActor(actor)
    actor.GetMapper().SetInputData(data)
    actor.GetProperty().SetColor(*rgb)
    actor.SetVisibility(bool(control.displayItem.visibility))


# ---------------------------------------------------------------------- #
# controls (FiltersPanel, embedded by the graphic editor)
def installCapControls(panel) -> None:
    """A "Cap the cut face" check box and a cap colour choice in the clip
    group, read from and written to the display item's properties."""
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout,
                                   QWidget)
    props = panel._item.properties
    tr = panel.tr
    panel._clipCap = QCheckBox(tr('Cap the cut face'))
    panel._clipCap.setObjectName('clipCap')
    panel._clipCap.setToolTip(tr('Fill the opening a plane clip leaves in the model'))
    panel._clipCap.setChecked(propsutil.getBool(props, CAP_KEY))

    colour = propsutil.getStr(props, CAP_COLOR_KEY, '').strip()
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    mode = QComboBox()
    mode.setObjectName('clipCapMode')
    mode.addItem(tr('By field'), 'field')
    mode.addItem(tr('Solid colour'), 'solid')
    mode.setCurrentIndex(1 if colour else 0)
    from foamflow.view.widgets.colour_field import ColourSwatch, hexFieldFor
    swatch = ColourSwatch('clipCapColor', colour or DEFAULT_SOLID, showText=False)
    swatch.setToolTip(tr('Cap colour'))
    swatch.setFixedWidth(48)
    panel._clipCapMode, panel._clipCapSwatch = mode, swatch
    panel._clipCapHex = colour or DEFAULT_SOLID

    def paint():
        swatch.showColor(QColor(panel._clipCapHex))
        swatch.setEnabled(mode.currentData() == 'solid')

    def pick(chosen):
        panel._clipCapHex = chosen.name()
        paint()

    swatch.colorChanged.connect(pick)
    mode.currentIndexChanged.connect(lambda _i: paint())
    paint()
    row.addWidget(mode, 1)
    row.addWidget(swatch)
    row.addWidget(hexFieldFor(swatch))
    panel._clipCapColour = holder

    def planeOnly(*_):                  # capSettings turns the cap on only for a plane clip
        plane = panel._clipShape.currentData() == 'plane'
        panel._clipCap.setEnabled(plane)
        holder.setEnabled(plane)
    panel._clipShape.currentIndexChanged.connect(planeOnly)
    planeOnly()

    form = panel._clipCrinkle.parentWidget().layout()
    try:
        r, _role = form.getWidgetPosition(panel._clipCrinkle)
        form.insertRow(r + 1, panel._clipCap)
        form.insertRow(r + 2, tr('Cap colour'), holder)
    except Exception:
        form.addRow(panel._clipCap)
        form.addRow(tr('Cap colour'), holder)


def writeCapProps(panel, props) -> None:
    if getattr(panel, '_clipCap', None) is None:
        return
    # an untouched panel gives back exactly the keys it was opened with
    on = panel._clipCap.isChecked()
    if on or CAP_KEY in props:
        props[CAP_KEY] = 'true' if on else 'false'
    colour = panel._clipCapHex if panel._clipCapMode.currentData() == 'solid' else ''
    if colour or CAP_COLOR_KEY in props:
        props[CAP_COLOR_KEY] = colour


# ==== R11.14 win tail block: no volume surfaced on the window worker for a cap ======================
# Appended so no register-cited line moves.  A clipped display item whose data holds volume cells of a
# volume the data server holds is capped there (``section.cap``); everything else as before.
def _holdsVolume(data) -> bool:
    """``data`` has volume cells (a non-polydata leaf): its cap would surface the volume."""
    if data is None or isinstance(data, vtkPolyData):
        return False
    if data.IsA('vtkCompositeDataSet'):
        iterator = data.NewIterator()
        iterator.InitTraversal()
        while not iterator.IsDoneWithTraversal():
            leaf = iterator.GetCurrentDataObject()
            if leaf is not None and not leaf.IsA('vtkPolyData'):
                return True
            iterator.GoToNextItem()
        return False
    return True


def _remoteRef(data):
    """The ref of ``data``'s volume when the data server holds it, else None."""
    from foamflow.volume_ops import client
    ref = client.refOf(data)
    if ref is None:
        return None
    isRemote = getattr(client, 'isRemote', None)
    if isRemote is not None:
        return ref if isRemote(ref) else None
    with client._lock:
        return ref if ref.key in client._remote else None


def _serverHeld(data) -> bool:
    return _holdsVolume(data) and _remoteRef(data) is not None


def _serverCap(data, origin, normal):
    """The cap made in the data server (``section.cap``).  Runs on the display
    control's worker: ``requestBlocking`` waits there for the answer."""
    from foamflow import volume_ops
    result = volume_ops.requestBlocking('section.cap', {'origin': [float(v) for v in origin],
                                                        'normal': [float(v) for v in normal]}, _remoteRef(data))
    return result.value if result.value is not None else vtkPolyData()
# ==== end of the R11.14 win tail block ==============================================================
