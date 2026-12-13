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
"""
from __future__ import annotations

import logging

from vtkmodules.vtkCommonDataModel import vtkPlane, vtkPolyData
from vtkmodules.vtkFiltersCore import (vtkAppendPolyData, vtkCellDataToPointData,
                                       vtkCleanPolyData, vtkCutter,
                                       vtkPointDataToCellData)
from vtkmodules.vtkFiltersGeneral import vtkContourTriangulator
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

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
def capPolyData(dataSet, origin, normal) -> vtkPolyData:
    """Filled polygons where the plane cuts ``dataSet``.

    Surfaces (polydata) are cut into loops which ``vtkContourTriangulator``
    fills; a volume is cut into its section face directly.  Every point and
    cell array of the input exists on the cap with the same name, so the cap
    can be appended to the clipped surface without losing a field."""
    plane = vtkPlane()
    plane.SetOrigin(*[float(v) for v in origin])
    plane.SetNormal(*[float(v) for v in normal])

    toPoints = vtkCellDataToPointData()
    toPoints.PassCellDataOff()
    toPoints.SetInputDataObject(dataSet)
    cutter = vtkCutter()
    cutter.SetCutFunction(plane)
    cutter.SetInputConnection(toPoints.GetOutputPort())
    cutter.Update()
    cut = cutter.GetOutput()
    if cut.GetNumberOfCells() == 0:
        return vtkPolyData()

    if cut.GetNumberOfPolys() == 0:          # a surface: fill the loops
        clean = vtkCleanPolyData()
        clean.SetInputData(cut)
        tri = vtkContourTriangulator()
        tri.SetInputConnection(clean.GetOutputPort())
        tri.Update()
        faces = tri.GetOutput()
    else:                                    # a volume: the cut is the face
        faces = cut
    if faces.GetNumberOfCells() == 0:
        return vtkPolyData()

    toCells = vtkPointDataToCellData()
    toCells.PassPointDataOn()
    toCells.SetInputData(faces)
    toCells.Update()
    out = vtkPolyData()
    out.DeepCopy(toCells.GetOutput())
    _matchArrays(out, dataSet)
    return out


def _matchArrays(cap, source) -> None:
    """Give the cap a cell array for every cell array of the source that it
    lacks (a point array of the same name is averaged onto cells already, so
    this only covers arrays the cutter could not interpolate)."""
    cells = cap.GetCellData()
    for i in range(source.GetCellData().GetNumberOfArrays()):
        arr = source.GetCellData().GetArray(i)
        if arr is None or cells.GetArray(arr.GetName()) is not None:
            continue
        filler = arr.NewInstance()
        filler.SetName(arr.GetName())
        filler.SetNumberOfComponents(arr.GetNumberOfComponents())
        filler.SetNumberOfTuples(cap.GetNumberOfCells())
        filler.Fill(0)
        cells.AddArray(filler)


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
        source = data
        if not isinstance(source, vtkPolyData):
            geo = vtkGeometryFilter()       # composite / unstructured -> surface
            geo.SetInputDataObject(data)
            geo.Update()
            source = geo.GetOutput()
        cap = capPolyData(source, origin, normal)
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
