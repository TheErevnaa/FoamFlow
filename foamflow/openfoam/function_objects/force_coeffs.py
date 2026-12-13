#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.openfoam.function_objects.cadence import monitorCadence
from foamflow.openfoam.function_objects.monitor_options import applyForcesOptions


def defaultPitchAxis(dragDir, liftDir) -> list[float]:
    """The pitch axis implied by drag and lift: unit(dragDir ^ liftDir).

    OpenFOAM 13 forceCoeffs::read() looks `pitchAxis` up unconditionally
    (forceCoeffs.C), so a dict without it aborts the solver at start
    (GFX-006). A caller that has no explicit axis gets the right-handed axis
    normal to the drag/lift plane -- for drag x and lift y that is z.
    """
    d = [float(c) for c in dragDir]
    l = [float(c) for c in liftDir]
    axis = [d[1] * l[2] - d[2] * l[1], d[2] * l[0] - d[0] * l[2], d[0] * l[1] - d[1] * l[0]]
    norm = sum(c * c for c in axis) ** 0.5
    if norm < 1e-12:
        raise ValueError(f'forceCoeffs: dragDir {dragDir} and liftDir {liftDir} are parallel, '
                         'so no pitch axis follows from them; give the pitch axis explicitly')
    return [c / norm for c in axis]


def resolvePitchAxis(pitchAxis, dragDir, liftDir) -> list[float]:
    """The pitch axis to emit: `pitchAxis` (normalised), or the default when it is None.

    DF-23 (owner yes 2026-12-07; rework 2026-12-09): OpenFOAM 13 has no default
    pitch axis (forceCoeffs.C:167-168), so a given axis is never replaced. A zero
    one is refused (ValueError with the reason, :func:`pitchAxisRefusal`); one in
    the drag/lift plane is written as given, as v13 accepts it. None stays for
    the callers that state no axis on purpose (the Results force report's blank
    = drag x lift, which the report states as the axis it used).
    """
    if pitchAxis is None:
        return defaultPitchAxis(dragDir, liftDir)
    if refusal := pitchAxisRefusal(pitchAxis, dragDir, liftDir):
        raise ValueError(refusal)
    a = [float(c) for c in pitchAxis]
    norm = sum(c * c for c in a) ** 0.5
    return [c / norm for c in a]


def _foForceCoeffsBase(boundaries: [str],
                      aRef: float,
                      lRef: float,
                      magUInf: float,
                      rhoInf: float,
                      dragDir: [float, float, float],
                      liftDir: [float, float, float],
                      cofr: [float, float, float],
                      pRef: float,
                      rname: str,
                      pitchAxis=None,
                      rho: str | None = None):
    # v13 forceCoeffs reads liftDir, dragDir, pitchAxis, magUInf, lRef and Aref;
    # it has no `coefficients` entry (that is the ESI/OpenFOAM.com form).
    # `rho rhoInf` is how forcesBase is told the pressure is kinematic: any
    # other name is looked up as a field and aborts "Could not find rho" on an
    # incompressibleFluid case, which has none.
    # rho=None resolves from the loaded case (FU-012): `rhoInf` on a
    # kinematic-pressure module, `rho` elsewhere and when no case is loaded.
    if rho is None:
        from foamflow.openfoam.function_objects.case_density import forcesRhoEntries
        rho = forcesRhoEntries(rhoInf=rhoInf)['rho']
    data = {
        'type': 'forceCoeffs',

        'patches': boundaries,
        'rho': rho,
        'Aref': aRef,
        'lRef': lRef,
        'magUInf': magUInf,
        'rhoInf': rhoInf,
        'dragDir': dragDir,
        'liftDir': liftDir,
        'pitchAxis': resolvePitchAxis(pitchAxis, dragDir, liftDir),
        'CofR': cofr,

        'log': 'false',
    }

    if pRef is not None:
        data['pRef'] = pRef

    if rname:
        data['region'] = rname

    return data


def foForceCoeffsReport(boundaries: [str],
                        aRef: float,
                        lRef: float,
                        magUInf: float,
                        rhoInf: float,
                        dragDir: [float, float, float],
                        liftDir: [float, float, float],
                        cofr: [float, float, float],
                        pRef: float,
                        rname: str,
                        pitchAxis=None,
                        rho: str | None = None):
    data = _foForceCoeffsBase(boundaries, aRef, lRef, magUInf, rhoInf, dragDir, liftDir, cofr, pRef, rname,
                              pitchAxis=pitchAxis, rho=rho)

    data.update({
        'executeControl': 'onEnd',

        'writeControl': 'onEnd',
    })

    return data


def foForceCoeffsMonitor(boundaries: [str],
                         aRef: float,
                         lRef: float,
                         magUInf: float,
                         rhoInf: float,
                         dragDir: [float, float, float],
                         liftDir: [float, float, float],
                         cofr: [float, float, float],
                         pRef: float,
                         rname: str,
                         interval: int,
                         pitchAxis=None,
                         rho: str | None = None,
                         writeControl: str = 'timeStep',
                         options: dict | None = None):
    data = _foForceCoeffsBase(boundaries, aRef, lRef, magUInf, rhoInf, dragDir, liftDir, cofr, pRef, rname,
                              pitchAxis=pitchAxis, rho=rho)
    data.update(monitorCadence(interval, writeControl, options))  # R2-fix3 T GG-688; MA-046
    applyForcesOptions(data, options)  # R2-fix5 GFOS MA-048

    return data


# --------------------------------------------------------------------------- DF-23 (GW.6 gap, owner yes 2026-12-07)
# The force monitor's pitch axis starts empty: OpenFOAM 13 forceCoeffs::read() looks `pitchAxis` up with no
# default (forceCoeffs.C:167) and divides it by its magnitude (forceCoeffs.C:168). Save refuses it empty or zero,
# with the reason and what is accepted; the case writer refuses the same instead of replacing it. Owner 2026-12-09:
# an axis in the drag/lift plane is accepted, as v13 accepts it. One rule for the dialog, the operations (commands/
# monitors/rules.py), the results API (services/results_api/monitors.py) and the writer (control_dict.py).
PITCH_AXIS_V13 = 'src/functionObjects/forces/forceCoeffs/forceCoeffs.C:167-168'
PITCH_AXIS_TOLERANCE = 1e-6  # |cos| of the angle to drag or lift under which an axis counts as normal to the plane


def _unitOrNone(v):
    v = [float(c) for c in v]
    n = sum(c * c for c in v) ** 0.5
    return None if n < 1e-12 else [c / n for c in v]


def _axisText(v) -> str:
    return '(' + ' '.join(axisComponentText(c) for c in v) + ')'


def axisComponentText(c) -> str:
    """A component as the dialog shows it: up to 12 significant digits, no '-0'."""
    text = f'{float(c):.12g}'
    return '0' if text in ('-0', '0') else text


def dragCrossLift(dragDir, liftDir) -> list[float]:
    """unit(dragDir ^ liftDir): the helper the force monitor offers (``Set drag x lift``); ValueError when
    drag and lift are parallel or zero (no axis follows from them)."""
    if _unitOrNone(dragDir) is None or _unitOrNone(liftDir) is None:
        raise ValueError('The drag and lift directions must not be zero; enter them first, then the pitch axis '
                         'follows from them as drag x lift.')
    return defaultPitchAxis(dragDir, liftDir)


def pitchAxisRefusal(pitchAxis, dragDir, liftDir) -> str | None:
    """Why `pitchAxis` cannot be written beside `dragDir` / `liftDir`, or None when it can.

    `pitchAxis` None (or three blanks) is empty, and a zero one cannot be normalised (forceCoeffs.C:167-168). Any
    other axis is written as given: v13 accepts one in the drag/lift plane (owner 2026-12-09; the v13 cylinder
    tutorial writes pitchAxis (0 1 0) beside liftDir (0 1 0)). The directions only shape the example in the text;
    they are the ones the user entered (in the angle-of-attack mode, the directions at AOA=0, AOS=0)."""
    if pitchAxis is None or all(str(c).strip() == '' for c in pitchAxis):
        return ('Pitch Axis is empty. OpenFOAM 13 forceCoeffs reads pitchAxis with no default '
                f'({PITCH_AXIS_V13}). Enter the axis the pitch moment Cm is taken about, '
                f'{_pitchAxisExample(dragDir, liftDir)}, or press "Set drag x lift".')
    if _unitOrNone(pitchAxis) is None:
        return ('Pitch Axis must not be zero: forceCoeffs divides it by its magnitude '
                f'({PITCH_AXIS_V13}). Enter the axis the pitch moment Cm is taken about, '
                f'{_pitchAxisExample(dragDir, liftDir)}.')
    return None


def _pitchAxisExample(dragDir, liftDir) -> str:
    """'e.g. (0 0 1) = drag x lift for drag (1 0 0) and lift (0 1 0)', with the given directions when they give
    an axis (the default directions otherwise)."""
    try:
        drag, lift = [float(c) for c in dragDir], [float(c) for c in liftDir]
        axis = dragCrossLift(drag, lift)
    except (TypeError, ValueError):
        drag, lift, axis = [1, 0, 0], [0, 1, 0], [0, 0, 1]
    return f'e.g. {_axisText(axis)} = drag x lift for drag {_axisText(drag)} and lift {_axisText(lift)}'


def pitchAxisInFrame(pitchAxis, drag0, lift0, dragDir, liftDir) -> list[float]:
    """The emitted pitch axis for an axis given in the frame of `drag0` / `lift0` (the force monitor's
    directions at AOA=0, AOS=0) when the emitted directions are `dragDir` / `liftDir` (rotated by the angles):
    the axis turned with the directions (:func:`carryPitchAxis`), in or out of the drag/lift plane. The axis
    must pass :func:`pitchAxisRefusal` (not blank, not zero; ValueError otherwise)."""
    if refusal := pitchAxisRefusal(pitchAxis, drag0, lift0):
        raise ValueError(refusal)
    return carryPitchAxis(pitchAxis, drag0, lift0, dragDir, liftDir)
    # DF-23 rework (owner 2026-12-09): the in-plane refusal is gone; an axis normal to the plane still comes out
    # as unit(dragDir ^ liftDir) with its sense, exactly as before.


def monitorPitchAxis(monitor, dragDir, liftDir) -> list[float]:
    """The pitch axis the force monitor `monitor` (ForceMonitorConfiguration) writes beside the emitted
    `dragDir` / `liftDir`; ValueError naming the monitor when its stored axis is refused (DF-23)."""
    axis = monitor.pitchAxisDirection
    direction = monitor.forceDirection
    try:
        return pitchAxisInFrame(None if axis is None else axis.toFloatList(), direction.dragDirection.toFloatList(),
                                direction.liftDirection.toFloatList(), dragDir, liftDir)
    except ValueError as e:
        raise ValueError(f'Force monitor "{monitor.monitorBase.name}": {e} Set it in the force monitor dialog.') from e


# --------------------------------------------------------------------------- DF-23 rework (owner 2026-12-09)
def carryPitchAxis(pitchAxis, drag0, lift0, dragDir, liftDir) -> list[float]:
    """unit(`pitchAxis`) given in the frame of `drag0` / `lift0`, turned by the rotation that takes them to
    `dragDir` / `liftDir` (the angle-of-attack / sideslip rotation; none in the direct mode). An axis normal to
    the drag/lift plane comes out as unit(dragDir ^ liftDir) with its sense (as before the rework); one in or
    across the plane keeps its components along drag, lift and drag ^ lift, so v13's Cm is taken about the axis
    the user meant. ValueError for a zero axis or zero / parallel directions."""
    axis = _unitOrNone(pitchAxis)
    if axis is None:
        raise ValueError('pitch axis must not be zero')
    d0, l0, d, l_ = (_unitOrNone(v) for v in (drag0, lift0, dragDir, liftDir))
    if None in (d0, l0, d, l_):
        raise ValueError('the drag and lift directions must not be zero')
    n0, n = defaultPitchAxis(d0, l0), defaultPitchAxis(d, l_)

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))
    if all(abs(dot(axis, v)) <= PITCH_AXIS_TOLERANCE for v in (d0, l0)):
        return n if dot(axis, n0) > 0 else [-c for c in n]
    if all(abs(x - y) <= 1e-12 for x, y in zip(d + l_, d0 + l0)):
        return axis                                       # the same frame: the axis as entered
    import numpy
    c = numpy.linalg.solve(numpy.array([d0, l0, n0], dtype=float).T, numpy.array(axis, dtype=float))
    return _unitOrNone([float(c[0] * d[i] + c[1] * l_[i] + c[2] * n[i]) for i in range(3)])


def _rawVector(value):
    """A 3-vector of floats from a list/tuple or an OpenFOAM `(x y z)` string; None when it is not one."""
    if isinstance(value, str):
        value = value.strip().strip('()').split()
    try:
        out = [float(c) for c in value]
    except (TypeError, ValueError):
        return None
    return out if len(out) == 3 else None


def rawPitchAxisRefusal(fo: dict, name: str | None = None) -> str | None:
    """Why the raw forceCoeffs dict `fo` (a user / imported function object) cannot be written, or None.

    DF-23 extension (owner 2026-12-09): v13 forceCoeffs reads pitchAxis with no default (forceCoeffs.C:167) and
    divides it by its magnitude (:168); the writer no longer adds unit(dragDir ^ liftDir) to a dict without one,
    it refuses the dict as the case writer refuses a force monitor's blank axis. A pitchAxis that is not three
    numbers (a macro, an expression) is left to OpenFOAM."""
    label = f'forceCoeffs function object "{name}"' if name else 'A forceCoeffs function object'
    drag, lift = _rawVector(fo.get('dragDir', '')), _rawVector(fo.get('liftDir', ''))
    example = _pitchAxisExample(drag, lift) if drag and lift else _pitchAxisExample(None, None)
    if 'pitchAxis' not in fo:
        return (f'{label} has no pitchAxis. OpenFOAM 13 forceCoeffs reads pitchAxis with no default '
                f'({PITCH_AXIS_V13}), and FoamFlow writes none in its place. Add pitchAxis (x y z) to the '
                f'dictionary: the axis the pitch moment Cm is taken about, {example}.')
    axis = _rawVector(fo['pitchAxis'])
    if axis is not None and _unitOrNone(axis) is None:
        return (f'{label}: pitchAxis must not be zero: forceCoeffs divides it by its magnitude ({PITCH_AXIS_V13}). '
                f'Enter the axis the pitch moment Cm is taken about, {example}.')
    return None


# --------------------------------------------------------------------------- fx11 (guard C3, after the DF-23 rework)
# carryPitchAxis also refused a zero or parallel drag / lift pair: pitchAxisInFrame calls it from the case writer
# (control_dict.py _monitorPitchAxis), so a force monitor with its coefficients on and such a pair stopped Generate
# with "the drag and lift directions must not be zero" (no reason, nothing to enter) or the defaultPitchAxis text
# ("give the pitch axis explicitly", though the axis was given), while monitors.force.create / .edit stored it.
# forceFrameRefusal is the one rule: the force monitor save (commands/monitors/rules.py pitch_axis_refusal), the
# results API (services/results_api/monitors.py build_configuration) and carryPitchAxis below all apply it, so the
# save refuses what Generate refuses, with the same text. A zero direction is refused (v13 forceCoeffs.C:161-165
# divides dragDir and liftDir by their magnitudes). A parallel pair is refused only where FoamFlow turns the frame
# (angle of attack / sideslip: the turn is about drag x lift); in the direct mode v13 accepts it and the axis is
# written as entered. Appended so no line the register cites moves.
DRAG_DIR_V13 = 'src/functionObjects/forces/forceCoeffs/forceCoeffs.C:164-165'
LIFT_DIR_V13 = 'src/functionObjects/forces/forceCoeffs/forceCoeffs.C:161-162'


def _parallel(dragDir, liftDir) -> bool:
    d, l_ = _unitOrNone(dragDir), _unitOrNone(liftDir)
    cross = [d[1] * l_[2] - d[2] * l_[1], d[2] * l_[0] - d[0] * l_[2], d[0] * l_[1] - d[1] * l_[0]]
    return sum(c * c for c in cross) ** 0.5 < 1e-12


def forceFrameRefusal(dragDir, liftDir, turned: bool = False) -> tuple[str, str] | None:
    """(which, text) when the drag / lift pair cannot be written, or None. ``which`` is 'drag' or 'lift', the
    direction to change. A zero direction: OpenFOAM 13 forceCoeffs divides dragDir and liftDir by their magnitudes
    (forceCoeffs.C:161-165). ``turned`` (the angle-of-attack / sideslip mode): a parallel pair too, as the turn is
    about drag x lift."""
    for which, label, v, cite, example in (('drag', 'Drag Direction', dragDir, DRAG_DIR_V13, '(1 0 0)'),
                                           ('lift', 'Lift Direction', liftDir, LIFT_DIR_V13, '(0 1 0)')):
        if _unitOrNone(v) is None:
            return which, (f'{label} must not be zero: OpenFOAM 13 forceCoeffs divides it by its magnitude '
                           f'({cite}). Enter the direction the {which} coefficient is taken along, e.g. {example}.')
    if turned and _parallel(dragDir, liftDir):
        return 'lift', (f'Drag Direction {_axisText(dragDir)} and Lift Direction {_axisText(liftDir)} are parallel: '
                        'the angle of attack and sideslip turn the drag / lift frame about drag x lift, which needs '
                        'two independent directions. Enter a lift direction that is not parallel to the drag '
                        'direction, e.g. (0 1 0) for drag (1 0 0), or give the directions directly.')
    return None


_carryPitchAxisBeforeFx11 = carryPitchAxis


def carryPitchAxis(pitchAxis, drag0, lift0, dragDir, liftDir) -> list[float]:  # noqa: F811 -- fx11 override
    """:func:`_carryPitchAxisBeforeFx11` with the drag / lift pairs judged by :func:`forceFrameRefusal` first
    (ValueError with its text; a zero axis keeps its own text). With no turn (the emitted directions are the
    entered ones) a parallel pair writes the axis as entered: v13 forceCoeffs reads the three directions apart."""
    axis = _unitOrNone(pitchAxis)
    if axis is not None:
        d0, l0, d, l_ = (_unitOrNone(v) for v in (drag0, lift0, dragDir, liftDir))
        turned = None in (d0, l0, d, l_) or any(abs(x - y) > 1e-12 for x, y in zip(d + l_, d0 + l0))
        for pair in ((drag0, lift0), (dragDir, liftDir)):
            if found := forceFrameRefusal(*pair, turned=turned):
                raise ValueError(found[1])
        if not turned and _parallel(drag0, lift0):
            return axis
    return _carryPitchAxisBeforeFx11(pitchAxis, drag0, lift0, dragDir, liftDir)


carryPitchAxis.__wrapped__ = _carryPitchAxisBeforeFx11
