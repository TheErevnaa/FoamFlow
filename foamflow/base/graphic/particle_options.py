#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Particle-track options of a DPM graphic: the persisted keys, their types,
defaults and exact stored spelling (Wave 4 GFX, API_CONTRACTS §3 seam
"ParticlesPanel option-persistence split").

``ParticlesPanel._saveOptions`` / ``inputProblems`` used to hold this inside
the dialog; they now delegate here so the results API writes and validates
the SAME ``Graphic.renderOptions['particles.*']`` keys, byte for byte, with
no QApplication.  Qt-free.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from foamflow.base.graphic.validation import Problem


@dataclass(frozen=True)
class ParticleOption:
    name: str          # API / control-map option name
    control: str       # the ParticlesPanel widget objectName
    key: str           # Graphic.renderOptions key
    type: str          # 'bool' | 'float' | 'int' | 'str' | 'bound'
    default: object
    choices: tuple = ()


PARTICLE_OPTIONS: tuple[ParticleOption, ...] = (
    ParticleOption('cloud', 'cloud', 'particles.cloud', 'str', ''),
    ParticleOption('show', 'showParticles', 'particles.show', 'bool', True),
    ParticleOption('spheres', 'asSpheres', 'particles.spheres', 'bool', True),
    ParticleOption('tracks', 'showTracks', 'particles.tracks', 'bool', False),
    ParticleOption('sizeByD', 'sizeByD', 'particles.sizeByD', 'bool', True),
    ParticleOption('sizeScale', 'sizeScale', 'particles.sizeScale', 'float', 1.0),
    ParticleOption('fixedSize', 'fixedSize', 'particles.fixedSize', 'float', 0.001),
    ParticleOption('colorBy', 'colorBy', 'particles.colorBy', 'str', 'd'),
    ParticleOption('filterField', 'filterField', 'particles.filterField', 'str', ''),
    ParticleOption('filterMin', 'filterMin', 'particles.filterMin', 'bound', ''),
    ParticleOption('filterMax', 'filterMax', 'particles.filterMax', 'bound', ''),
    ParticleOption('everyNth', 'everyNth', 'particles.everyNth', 'int', 1),
    ParticleOption('maxCount', 'maxCount', 'particles.maxCount', 'int', 50000),
    ParticleOption('trackStyle', 'trackStyle', 'particles.trackStyle', 'str', 'line',
                   ('line', 'tube')),
    ParticleOption('tubeRadius', 'tubeRadius', 'particles.tubeRadius', 'float', 0.002),
    ParticleOption('historyLength', 'historyLen', 'particles.historyLength', 'int', 0),
)
OPTIONS_BY_NAME = {o.name: o for o in PARTICLE_OPTIONS}


def formatOption(option: ParticleOption, value) -> str:
    """The stored string, exactly as ParticlesPanel wrote it before the split."""
    if option.type == 'bool':
        return 'true' if value else 'false'
    if option.type == 'float':
        return str(float(value))
    if option.type == 'int':
        return str(int(value))
    return str(value if value is not None else '').strip()


def readParticleOptions(props: dict) -> dict:
    """Typed values (defaults for missing/unparseable keys)."""
    out = {}
    for o in PARTICLE_OPTIONS:
        raw = props.get(o.key)
        if raw is None:
            out[o.name] = o.default
        elif o.type == 'bool':
            out[o.name] = str(raw).strip().lower() in ('true', '1', 'yes', 'on')
        elif o.type in ('float', 'int'):
            try:
                out[o.name] = float(raw) if o.type == 'float' else int(float(raw))
            except (TypeError, ValueError):
                out[o.name] = o.default
        else:
            out[o.name] = str(raw)
    return out


def writeParticleOptions(props: dict, values: dict) -> None:
    """Write every option named in ``values`` into ``props`` (in place)."""
    for name, value in values.items():
        option = OPTIONS_BY_NAME[name]
        props[option.key] = formatOption(option, value)


def particleOptionProblems(values: dict) -> list[Problem]:
    """The filter bounds must be empty or finite numbers with min <= max
    (B-20); trackStyle must be a listed style; counts/sizes in range."""
    problems: list[Problem] = []
    bounds = []
    for name, label in (('filterMin', 'Filter Min'), ('filterMax', 'Filter Max')):
        text = str(values.get(name, '') or '').strip()
        value = None
        if text:
            try:
                value = float(text)
                if not math.isfinite(value):
                    raise ValueError
            except ValueError:
                problems.append(Problem(f'graphic.renderOptions[particles.{name}]',
                                        'not_a_number',
                                        '{}: "{}" -- expected a number, or empty for no bound',
                                        (label, text)))
                value = None
        bounds.append(value)
    if None not in bounds and bounds[0] > bounds[1]:
        problems.append(Problem('graphic.renderOptions[particles.filterMax]', 'range_order',
                                'Filter: Min is greater than Max'))
    style = values.get('trackStyle')
    if style is not None and style not in OPTIONS_BY_NAME['trackStyle'].choices:
        problems.append(Problem('graphic.renderOptions[particles.trackStyle]', 'not_a_choice',
                                'Track style "{}" is not one of line, tube', (style,)))
    for name, low in (('everyNth', 1), ('maxCount', 1), ('historyLength', 0)):
        if name in values:
            v = values[name]
            if not isinstance(v, int) or isinstance(v, bool) or v < low:
                problems.append(Problem(f'graphic.renderOptions[particles.{name}]',
                                        'out_of_range', '{} must be at least {}', (name, low)))
    for name in ('sizeScale', 'fixedSize', 'tubeRadius'):
        if name in values:
            try:
                v = float(values[name])
            except (TypeError, ValueError):
                v = float('nan')
            if not math.isfinite(v) or v <= 0:
                problems.append(Problem(f'graphic.renderOptions[particles.{name}]',
                                        'not_positive', '{} should be greater than zero.',
                                        (name,)))
    return problems


# P4 gfxb GFX-44: show the cloud's injectors (foamflow.base.render.injectors).
PARTICLE_OPTIONS = PARTICLE_OPTIONS + (
    ParticleOption('injectors', 'showInjectors', 'particles.injectors', 'bool', False),)
OPTIONS_BY_NAME = {o.name: o for o in PARTICLE_OPTIONS}
