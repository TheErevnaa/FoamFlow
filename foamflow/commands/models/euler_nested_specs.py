# -*- coding: utf-8 -*-
# Copy of foamflow/view/setup/models/euler_nested_specs.py for the command layer
# (a command may not import foamflow.view). tests/test_app_cmd_s1c_euler_pair_proof.py
# checks that the two agree.
"""Nested (wrapper) interfacial-model specs for the Euler pair dialog.

Qt-free on purpose. Some v13 interfacial models are *wrappers*: their
constructor calls `<kind>Model::New(dict.subDict(...))` on an inner model, so
they cannot be authored as a flat `type + coefficients` entry the way the
options YAML describes every other model. They are authored through a
NestedModelForm instead and serialised to the pair's `<concept>Tree` option.

That made them invisible to the GUI-option reconciler, which reads the flat
YAML lists and so reported them as v13 capabilities the GUI cannot reach --
two false findings against models that were fully implemented. Keeping the
specs here, importable without a QApplication, lets the dialog and the
reconciler agree on one definition instead of drifting.
"""

# aspectRatioModel choices for the Tomiyama lift tree.
# v13's aspectRatioModel table is exactly: constant, Wellek, Tomiyama,
# VakhrushevEfremov. `TomiyamaKataokaZunSakaguchi` was offered here and is NOT
# one of them -- it is a *dragModel*, so selecting it aborted with
# `Unknown aspectRatioModel type TomiyamaKataokaZunSakaguchi`. The registered
# aspect-ratio name is plain `Tomiyama`, which is the class-name-vs-TypeName
# trap one level down, inside a nested spec where no reconciler axis looks.
_ASPECT_RATIO = {
    'allowed': ['constant', 'Wellek', 'Tomiyama', 'VakhrushevEfremov'],
    'default': 'constant',
    'models': {'constant': {'coefficients': {'E0': '1'}}, 'Wellek': {},
               'Tomiyama': {}, 'VakhrushevEfremov': {}},
}
# TomiyamaLift's constructor is
#     dispersedLiftModel(dict, interface),
#     aspectRatio_(aspectRatioModel::New(dict.subDict("aspectRatio"), interface))
# It reads no Cl at all -- the coefficient is COMPUTED from the aspect ratio and
# the Eotvos number. Offering a Cl field here told the user they were setting
# something v13 ignores.
_TOMIYAMA_SPEC = {'submodels': {'aspectRatio': _ASPECT_RATIO}}

# wallDamped wraps an inner lift model plus a wall-damping sub-model
# (Grossetete/bubblePipe).
LIFT_WALLDAMPED_SPEC = {
    'submodels': {
        'lift': {
            'allowed': ['Tomiyama', 'constantCoefficient'],
            'default': 'Tomiyama',
            'models': {'Tomiyama': _TOMIYAMA_SPEC,
                       'constantCoefficient': {'coefficients': {'Cl': '0.5'}}},
        },
        # v13 wallDampingModel.C:52-56: Cd required, zeroWallDist default 0,
        # zeroInNearWallCells default false (blank = not written). GG-845/846,
        # GG-955/956: wallBoiling* write zeroWallDist 0.0002; sine was missing.
        'wallDamping': {
            'allowed': ['cosine', 'linear', 'sine'],
            'default': 'cosine',
            'models': {m: {'coefficients': {'Cd': '1.0', 'zeroWallDist': '',
                                            'zeroInNearWallCells': ''}}
                       for m in ('cosine', 'linear', 'sine')},
        },
    },
}

# Aerosol drag (titaniaSynthesis): a timeScaleFiltered wrapper with a relaxation
# time and a nested aerosolDrag submodel.
DRAG_TIMESCALEFILTERED_SPEC = {
    'coefficients': {'minRelaxTime': '1e-4'},
    'submodels': {
        'dragModel': {
            'allowed': ['aerosolDrag', 'SchillerNaumann'],
            'default': 'aerosolDrag',
            # MA-028 / MOD-021: A1/A2/A3 (aerosolDrag.C:56-58), blank = v13 default.
            'models': {'aerosolDrag': {'coefficients': {
                           'sigma': '340e-12', 'A1': '', 'A2': '', 'A3': ''}},
                       'SchillerNaumann': {'coefficients': {}}},  # FA-RC2-7: no residualRe in v13 drag
        },
    },
}

# TomiyamaAnalytic drag: residualEo/residualE plus an aspectRatio sub-model
# (TomiyamaAnalytic.C:40-44). Written flat it aborts with "keyword aspectRatio
# is undefined", so it can only be offered through the nested form.
DRAG_TOMIYAMA_ANALYTIC_SPEC = {
    'coefficients': {'residualEo': '1e-3', 'residualE': '1e-3'},
    'submodels': {'aspectRatio': _ASPECT_RATIO},
}

# concept -> [(combo label, the pseudo-model value that triggers nesting, spec)]
# A LIST, not a single entry: a concept can have more than one wrapper, and
# drag has two.
NESTED_MODELS = {
    # Tomiyama is a WRAPPER wherever it appears. It was registered here only as
    # an inner model of wallDamped, so choosing it at the top of the lift combo
    # emitted a flat block and v13 aborted with
    # `keyword aspectRatio is undefined`.
    'lift': [('Wall-damped', 'wallDamped', LIFT_WALLDAMPED_SPEC),
             ('Tomiyama', 'Tomiyama', _TOMIYAMA_SPEC)],
    'drag': [('Time-scale filtered', 'timeScaleFiltered',
              DRAG_TIMESCALEFILTERED_SPEC),
             ('Tomiyama (analytic)', 'TomiyamaAnalytic',
              DRAG_TOMIYAMA_ANALYTIC_SPEC)],
    # Lamb virtual mass computes its coefficient from an aspect-ratio model;
    # the constructor unconditionally reads subDict("aspectRatio").
    'virtual_mass': [('Lamb', 'Lamb',
                      {'submodels': {'aspectRatio': _ASPECT_RATIO}})],
}


def nested_spec(concept: str, model: str):
    """The spec for `model` under `concept`, or None if it is not nested."""
    for _label, wrapper, spec in NESTED_MODELS.get(concept, ()):
        if wrapper == model:
            return spec
    return None

# A nested sub-model slot is a different runtime-selection table from the one
# its parent belongs to, so its values must not be credited to the parent axis.
# aspectRatio is an aspectRatioModel; wallDamping is a wallDampingModel; only
# the 'lift'/'dragModel' slots select from the same table as their wrapper.
_SAME_TABLE_SLOTS = {'lift': 'lift', 'drag': 'dragModel'}


def nested_reachable(concept: str) -> list:
    """Type names of `concept`'s table reachable only through the nested form.

    Returns the wrapper itself plus any inner model chosen from the SAME
    runtime-selection table. Sub-models belonging to a different table
    (aspectRatio, wallDamping) are deliberately excluded -- crediting them to
    this axis would hide a genuine gap in whichever axis really owns them.
    """
    values = []
    slot = _SAME_TABLE_SLOTS.get(concept)
    for _label, wrapper, spec in NESTED_MODELS.get(concept, ()):
        if wrapper not in values:
            values.append(wrapper)
        inner = (spec.get('submodels') or {}).get(slot) or {}
        for name in inner.get('allowed', []):
            if name not in values:
                values.append(name)
    return values


# timeScaleFiltered takes any dispersedDragModel as its inner `dragModel`
# (v13 timeScaleFilteredDrag.C: dragModel::New(dict.subDict("dragModel"), ...)
# then a FatalError unless the result is a dispersedDragModel; minRelaxTime is
# read with no default). The inner list is the options file's drag list, so one
# list feeds the flat combo and the inner one: every v13 drag TypeName there,
# less `none` (not a type), AttouFerschneider and segregated (AttouFerschneider.H
# and segregated.H derive from dragModel, not dispersedDragModel), plus the
# TomiyamaAnalytic wrapper, which is a dispersedDragModel with its own nested
# spec. timeScaleFiltered itself is never offered inside itself.
_NOT_DISPERSED_DRAG = ('none', 'AttouFerschneider', 'segregated', 'timeScaleFiltered')


def _timescale_inner_drag() -> dict:
    from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
    flat = OpenFoamRuntimeModelRegistry.instance().get_models('drag')
    models = {name: {'coefficients': dict((info or {}).get('coefficients') or {})}
              for name, info in flat.items() if name not in _NOT_DISPERSED_DRAG}
    models['TomiyamaAnalytic'] = DRAG_TOMIYAMA_ANALYTIC_SPEC
    return {'allowed': list(models), 'default': 'aerosolDrag', 'models': models}


DRAG_TIMESCALEFILTERED_SPEC['submodels']['dragModel'] = _timescale_inner_drag()


# wallDamped takes any dispersedLiftModel as its `lift` sub-dictionary
# (v13 wallDampedLift.C:50-60: FatalError unless the sub-lift-model is for a
# dispersed configuration). From the options file's lift list: every entry less
# `none` (noLift derives from liftModel), plus the Tomiyama lift with its
# aspectRatio spec. wallDamped is never offered inside itself.
def _walldamped_inner_lift() -> dict:
    from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
    flat = OpenFoamRuntimeModelRegistry.instance().get_models('lift')
    models = {'Tomiyama': _TOMIYAMA_SPEC}
    models.update({name: {'coefficients': dict((info or {}).get('coefficients') or {})}
                   for name, info in flat.items() if name not in ('none', 'wallDamped', 'Tomiyama')})
    return {'allowed': list(models), 'default': 'Tomiyama', 'models': models}


LIFT_WALLDAMPED_SPEC['submodels']['lift'] = _walldamped_inner_lift()
