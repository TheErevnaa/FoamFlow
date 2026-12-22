#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Streamline integration, width and trace status (GH RS: S-P1, S-P2, S-P3).

Lengths scaled to the model (S-P1)
    A graphic's ``renderOptions['stream.units']`` says what its streamline
    numbers mean:

    'model'   (new graphics) step size in cell lengths, maximum length in model
              diagonals, width in pixels (lines) or the same number as a
              fraction of the model size (ribbons and tubes: 1 = 0.1 % of the
              model diagonal, about one pixel when the model fills the view).
    'metres'  (every graphic saved before) step size and maximum length in
              metres, ribbon width in metres, line width in pixels, as before.

    A stored graphic without the key is read as 'metres' (``markLegacy``, called
    by ``Graphic.fromElement``), so a saved project draws what it drew before.

Trace status (S-P3)
    ``traceStatus`` turns the tracer output into "N of M seeds traced" and the
    reasons the lines stopped (vtkStreamTracer's ReasonForTermination).

Qt-free; the tracer is configured through ``configure`` on whatever thread
runs the trace.
"""
from __future__ import annotations

from dataclasses import dataclass

UNITS_KEY = 'stream.units'
UNITS_MODEL = 'model'
UNITS_METRES = 'metres'

#: Defaults of a new graphic (model units) and of the old metre settings.
MODEL_DEFAULTS = {'stepSize': '0.5', 'maxSteps': 20000, 'maxLength': '4', 'lineWidth': '2'}
METRE_DEFAULTS = {'stepSize': '0.1', 'maxSteps': 2000, 'maxLength': '10.0', 'lineWidth': '0.01'}

#: Model units: one unit of width is this fraction of the model diagonal.
WIDTH_FRACTION = 0.001

# vtkStreamTracer constants (kept here so this module needs no VTK import)
LENGTH_UNIT = 1
CELL_LENGTH_UNIT = 2
RUNGE_KUTTA4 = 1
RUNGE_KUTTA45 = 2


def units(graphic) -> str:
    options = getattr(graphic, 'renderOptions', None) or {}
    value = options.get(UNITS_KEY, UNITS_MODEL)
    return UNITS_METRES if value == UNITS_METRES else UNITS_MODEL


def isModelScaled(graphic) -> bool:
    return units(graphic) == UNITS_MODEL


def markLegacy(renderOptions: dict) -> dict:
    """A stored graphic without the key keeps its metre values (S-P1)."""
    renderOptions.setdefault(UNITS_KEY, UNITS_METRES)
    return renderOptions


def markNew(renderOptions: dict) -> dict:
    renderOptions.setdefault(UNITS_KEY, UNITS_MODEL)
    return renderOptions


def defaultsFor(unitName: str) -> dict:
    return dict(MODEL_DEFAULTS if unitName == UNITS_MODEL else METRE_DEFAULTS)


def setUnits(graphic, unitName: str) -> None:
    """Switch a graphic's units and put the defaults of the new units in the
    step, maximum length, steps and width (a value in metres means nothing in
    cell lengths)."""
    if units(graphic) == unitName and UNITS_KEY in graphic.renderOptions:
        return
    graphic.renderOptions[UNITS_KEY] = unitName
    for attr, value in defaultsFor(unitName).items():
        setattr(graphic, attr, value)


def snapshot(graphic):
    """The streamline numbers of ``graphic`` as a plain object, read on the GUI
    thread and handed to the thread that traces."""
    from types import SimpleNamespace
    return SimpleNamespace(
        renderOptions={UNITS_KEY: units(graphic)},
        stepSize=getattr(graphic, 'stepSize', ''), maxSteps=getattr(graphic, 'maxSteps', 2000),
        maxLength=getattr(graphic, 'maxLength', ''), tolerance=getattr(graphic, 'tolerance', ''),
        accuracyControl=getattr(graphic, 'accuracyControl', False),
        lineWidth=getattr(graphic, 'lineWidth', ''))


def _float(text, default: float) -> float:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return default
    return value if value == value and value > 0 else default   # NaN / <= 0 -> default


@dataclass(frozen=True)
class Integration:
    stepUnit: int
    step: float
    minStep: float
    maxStep: float
    maxLength: float        # metres (vtkStreamTracer propagation is always a length)
    maxSteps: int
    tolerance: float


def integration(graphic, diagonal: float) -> Integration:
    """The tracer settings of ``graphic`` for a model of ``diagonal`` metres."""
    tolerance = _float(getattr(graphic, 'tolerance', '1e-6'), 1.0e-6)
    maxSteps = max(1, int(getattr(graphic, 'maxSteps', 2000) or 1))
    if isModelScaled(graphic):
        step = _float(graphic.stepSize, 0.5)
        lengths = _float(graphic.maxLength, 4.0)
        maxLength = lengths * diagonal if diagonal > 0 else lengths
        return Integration(CELL_LENGTH_UNIT, step, min(0.01, step), max(1.0, step),
                           maxLength, maxSteps, tolerance)
    step = _float(graphic.stepSize, 0.1)
    return Integration(LENGTH_UNIT, step, min(step * 0.1, 0.01), max(step * 10, 1.0),
                       _float(graphic.maxLength, 10.0), maxSteps, tolerance)


def configure(tracer, settings: Integration) -> None:
    tracer.SetIntegrationStepUnit(settings.stepUnit)
    tracer.SetInitialIntegrationStep(settings.step)
    tracer.SetMinimumIntegrationStep(settings.minStep)
    tracer.SetMaximumIntegrationStep(settings.maxStep)
    tracer.SetMaximumError(settings.tolerance)
    tracer.SetMaximumNumberOfSteps(settings.maxSteps)
    tracer.SetMaximumPropagation(settings.maxLength)


def defaultIntegrator(graphic) -> str:
    """The method when the item names none: RK45 for model units (the step
    adapts to the flow), the old accuracy-control rule otherwise."""
    if isModelScaled(graphic) or getattr(graphic, 'accuracyControl', False):
        return 'rk45'
    return 'rk4'


def linePixels(graphic) -> float:
    return _float(getattr(graphic, 'lineWidth', '1'), 1.0)


def ribbonWidth(graphic, diagonal: float) -> float:
    """The ribbon filter's width in metres: half the ribbon (RG-57: the full width went in, twice too wide)."""
    width = _float(getattr(graphic, 'lineWidth', '0.01'), 0.01)
    if isModelScaled(graphic) and diagonal > 0:
        return width * WIDTH_FRACTION * diagonal / 2
    return width / 2


def tubeRadius(graphic, props: dict, diagonal: float) -> float:
    """Tube radius in metres: a typed ``tube.radius`` wins; otherwise half
    the ribbon width."""
    typed = (props or {}).get('tube.radius')
    if typed not in (None, ''):
        return _float(typed, ribbonWidth(graphic, diagonal))
    if isModelScaled(graphic):
        return ribbonWidth(graphic, diagonal)
    return _float(getattr(graphic, 'lineWidth', '0.01'), 0.01) / 2


# ---- labels (one meaning per field, units shown) ----------------------------
def stepLabel(graphic) -> str:
    return 'Step size (cells)' if isModelScaled(graphic) else 'Step size (m)'


def maxLengthLabel(graphic) -> str:
    return 'Max length (× model size)' if isModelScaled(graphic) else 'Max length (m)'


def widthLabel(graphic, style: str = 'line') -> str:
    if isModelScaled(graphic) or style == 'line':
        return 'Width (px)'
    return 'Width (m)'


WIDTH_TIP_MODEL = ('Lines: pixels. Ribbons and tubes: the same number scaled to the model, '
                   'so they look about as wide as a line of that many pixels when the whole '
                   'model is in view.')
WIDTH_TIP_METRES = 'Lines: pixels. Ribbons: metres (this graphic uses metre lengths).'


def widthTip(graphic) -> str:
    return WIDTH_TIP_MODEL if isModelScaled(graphic) else WIDTH_TIP_METRES


# ---- trace status (S-P3) -----------------------------------------------------
REASONS = {
    1: 'left the domain',
    2: 'did not start',
    3: 'met an invalid value',
    4: 'reached the maximum length',
    5: 'reached the maximum number of steps',
    6: 'stopped where the flow is still',
}


@dataclass
class TraceStatus:
    seeds: int
    traced: int
    ends: dict          # reason text -> number of line ends
    text: str
    problem: bool       # worth telling the user without being asked
    kind: str = ''      # 'missingField' when nothing could be traced at all

    @property
    def empty(self) -> bool:
        return self.traced == 0


def missingFieldStatus(name: str) -> TraceStatus:
    return TraceStatus(0, 0, {}, f'No lines: the vector field "{name}" is not in the results '
                                 f'at this time. Choose another vector field.', True,
                       'missingField')


def withNotes(status: TraceStatus, notes) -> TraceStatus:
    """The status with the unsteady trace's notes appended (they explain an
    empty or shortened result)."""
    notes = [str(n) for n in notes or () if str(n).strip()]
    if not notes:
        return status
    text = status.text + ' ' + ' '.join(n[0].upper() + n[1:] + ('' if n.endswith('.') else '.')
                                        for n in notes)
    return TraceStatus(status.seeds, status.traced, status.ends, text, True, status.kind)


def traceStatus(output, seedCount: int) -> TraceStatus:
    """Seeds traced and why the lines stopped, from a vtkStreamTracer output."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy

    seedCount = int(seedCount or 0)
    cells = output.GetNumberOfCells() if output is not None else 0
    traced = 0
    ends: dict[str, int] = {}
    if cells:
        cellData = output.GetCellData()
        seedIds = cellData.GetArray('SeedIds')
        traced = (len(np.unique(vtk_to_numpy(seedIds))) if seedIds is not None
                  else cells)
        reasons = cellData.GetArray('ReasonForTermination')
        if reasons is not None:
            values, counts = np.unique(vtk_to_numpy(reasons), return_counts=True)
            for value, count in zip(values.tolist(), counts.tolist()):
                text = REASONS.get(int(value), 'stopped')
                ends[text] = ends.get(text, 0) + int(count)
    seedCount = max(seedCount, traced)

    if seedCount == 0:
        return TraceStatus(0, 0, {}, 'No lines: there are no seed points.', True)
    if traced == 0:
        return TraceStatus(seedCount, 0, {}, (
            f'No lines from {seedCount} seeds: no seed lies in moving flow. Seeds outside '
            f'the mesh, or on a wall where the velocity is zero, give no line.'), True)

    text = f'{traced} of {seedCount} seeds traced'
    missed = seedCount - traced
    if missed:
        text += f' ({missed} outside the mesh or where the velocity is zero)'
    if ends:
        parts = ', '.join(f'{count} {reason}'
                          for reason, count in sorted(ends.items(), key=lambda kv: -kv[1]))
        text += f'. Line ends: {parts}'
    text += '.'
    limited = ends.get(REASONS[4], 0) + ends.get(REASONS[5], 0)
    total = sum(ends.values()) or 1
    problem = bool(missed) or limited * 2 > total
    if limited * 2 > total:
        text += ' Raise Max length or Max steps for longer lines.'
    return TraceStatus(seedCount, traced, ends, text, problem)
