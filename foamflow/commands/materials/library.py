# -*- coding: utf-8 -*-
"""What the material library browser shows (S3-2 remainder):
``foamflow/view/setup/materials/material_library_browser.py``, embedded in the
Add Material dialog (its search box is the dialog's ``filter``).

* ``materials.library.search`` -- the filters (search text, phase, quality,
  precompiled only, suitable for the active solver, phase-change materials)
  and the tree they leave: the items, the groups in the tree's order with
  their counts, "x of y materials";
* ``materials.library.entry`` -- the Details tab of one entry: title line,
  constants, solid-liquid block, concentrations, every property with its
  usable models and the one Add to case uses, cautions, references;
* ``materials.library.plot`` -- the Plot tab: reference data, property and
  model choices, the data points, the model curve and the error line.

Reads only; no project needed. The label tables are mirrors of the browser's
(a test keeps them equal); the commands give the English texts.
"""
from __future__ import annotations

import math

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from .cards import FAMILY

BROWSER = 'foamflow.view.setup.materials.material_library_browser.MaterialLibraryBrowser'

# -- mirrors of material_library_browser.py (tests/test_app_cmd_s3_material_files_commands.py)
GROUP_MY_LIBRARY = 'My library'
AUTO_EXPAND_LIMIT = 80
PHASES = ('liquid', 'gas', 'supercritical', 'solid')
GRADE_FILTERS = (('Any grade', None), ('Reference', 'reference'), ('Good or better', 'good'),
                 ('Estimated or better', 'estimated'), ('Generic or better', 'generic'))
CATEGORY_LABELS = {'eos': 'density (equation of state)', 'thermo': 'heat capacity / enthalpy (thermo)',
                   'transport': 'viscosity and conductivity (transport)',
                   'liquid': 'liquidProperties (all properties)', 'saturation': 'saturation pressure',
                   'surfaceTension': 'surface tension', 'mechanical': 'mechanical (solidDisplacement)'}
CATEGORY_ORDER = ('eos', 'thermo', 'transport', 'liquid', 'saturation', 'surfaceTension', 'mechanical')
CATEGORY_GRADE_KEYS = {'eos': ('eos', 'rho'), 'thermo': ('thermo', 'cp'), 'transport': ('mu', 'kappa'),
                       'liquid': ('eos', 'mu', 'kappa', 'psat'), 'saturation': ('psat',),
                       'surfaceTension': ('sigma',), 'mechanical': ('E', 'mechanical')}
CONSTANT_LABELS = {'molWeight': 'Molar mass [kg/kmol]', 'Tc': 'Critical temperature [K]',
                   'pc': 'Critical pressure [Pa]', 'Tb': 'Normal boiling point [K]',
                   'Ttriple': 'Triple-point temperature [K]', 'ptriple': 'Triple-point pressure [Pa]',
                   'Tmin': 'Lowest temperature [K]', 'Tmax': 'Highest temperature [K]',
                   'rho': 'Density [kg/m³]', 'cp': 'Specific heat [J/(kg K)]',
                   'kappa': 'Thermal conductivity [W/(m K)]', 'omega': 'Acentric factor',
                   'Vc': 'Critical volume [m³/kmol]', 'Zc': 'Critical compressibility',
                   'hf298': 'Formation enthalpy at 298 K [J/kg]', 'emissivity': 'Emissivity',
                   'E': "Young's modulus [Pa]", 'nu': "Poisson's ratio", 'alphav': 'Thermal expansion [1/K]',
                   'Tmelt': 'Melting temperature [K]',
                   'pmax': 'Highest pressure [Pa]', 'pmin': 'Lowest pressure [Pa]',
                   'rhoc': 'Critical density [kg/m³]', 'kappa_Tref': 'Conductivity reference temperature [K]',
                   'TminPsat': 'Lowest saturation-pressure temperature [K]',
                   'xmin': 'Lowest composition fraction [-]', 'xmax': 'Highest composition fraction [-]',
                   'fractionBasis': 'Composition basis', 'referenceState': 'Reference state'}
TABULATED_FORMS = ('rhoTabulated', 'hTabulated', 'tabulated')
NO_DATA = 'none shipped (models only)'
NO_MODEL = '(no model)'


# ------------------------------------------------------------------ formatting (the browser's)
def _fmt(v) -> str:
    if isinstance(v, bool):
        return 'yes' if v else 'no'
    if isinstance(v, float):
        return f'{v:.6g}'
    if isinstance(v, dict):
        return ', '.join(f'{k}: {_fmt(x)}' for k, x in v.items())
    if isinstance(v, (list, tuple)):
        if len(v) > 6:
            return f'[{len(v)} values]'
        return ', '.join(_fmt(x) for x in v)
    return str(v)


def _fmt_range(r) -> str:
    if not r:
        return '—'
    lo, hi = r
    return f'{lo:.6g}' if lo == hi else f'{lo:.6g} – {hi:.6g}'


def _fmt_p(p) -> str:
    if p is None:
        return '—'
    if isinstance(p, str):
        return p
    if isinstance(p, (tuple, list)):
        return f'{p[0]:.4g} – {p[1]:.4g} Pa'
    return f'{p:.6g} Pa'


def _fmt_err(e) -> str:
    return '—' if e is None else f'{e * 100:.3g} %'


def _numbers(values) -> list:
    """Plain floats; a value that is not finite is null."""
    return [float(v) if math.isfinite(float(v)) else None for v in values]


# ------------------------------------------------------------------ the catalog
def _catalog():
    from foamflow.base.material.library import default_catalog
    return default_catalog()


def _item(key):
    if not (isinstance(key, (list, tuple)) and len(key) == 2 and all(isinstance(k, str) for k in key)):
        raise ValidationFailed(errors=[FieldError('key', 'wrong_type', '[source, id] of a library item')])
    catalog = _catalog()
    item = next((i for i in catalog.items() if tuple(i.key) == tuple(key)), None)
    if item is None:
        raise NotFound(f'no library item {list(key)}', field='key')
    return catalog, item


def _solver_family(given):
    if given is not None:
        return given or None
    try:
        from foamflow.openfoam.feature_availability import solver_family
        return solver_family()
    except Exception:                                   # noqa: BLE001 - no case open, as the browser
        return None


def _is_suitable(catalog, item, family, pc) -> bool:
    if catalog.suitable(item, family, precompiled_only=pc):
        return True
    return 'solid' in item.phases and catalog.suitable(item, 'solid', precompiled_only=pc)


def _group_of(item) -> str:
    from foamflow.base.material.library.entry import SOURCE_USER
    return GROUP_MY_LIBRARY if item.source == SOURCE_USER else item.group


def _leaf_label(item) -> str:
    from foamflow.base.material.library.entry import SOURCE_CLASSIC
    return item.name if item.name == item.id or item.source == SOURCE_CLASSIC else f'{item.name}  ·  {item.id}'


def search(text='', phase=None, min_grade=None, precompiled_only=False, suitable=False, pcm=False,
           solver_family=None, classic_keys=None) -> dict:
    """``applyFiltersNow`` and the tree ``_rebuildTree`` builds."""
    import logging
    from foamflow.base.material.library.entry import GROUPS, SOURCE_CLASSIC
    catalog = _catalog()
    text = (text or '').strip()
    family = _solver_family(solver_family) if suitable else None
    try:
        items = catalog.filter(text=text or None, phase=phase or None, min_grade=min_grade or None,
                               precompiled_only=bool(precompiled_only) and not family,
                               pcm=True if pcm else None)
        if family:
            items = [i for i in items if _is_suitable(catalog, i, family, bool(precompiled_only))]
        if classic_keys is not None:
            keys = {str(k) for k in classic_keys}
            items = [i for i in items if i.source != SOURCE_CLASSIC
                     or (i.id.split(':', 1)[1] if i.id.startswith('classic:') else i.id) in keys]
    except Exception:                                   # noqa: BLE001 - as the browser: never break
        logging.getLogger(__name__).warning('library filter failed', exc_info=True)
        items = []
    pools: dict = {}
    for it in items:
        pools.setdefault(_group_of(it), []).append(it)
    order = [g for g in GROUPS if g in pools] + [g for g in pools if g not in GROUPS and g != GROUP_MY_LIBRARY]
    order.append(GROUP_MY_LIBRARY)
    return {'items': [{'key': list(i.key), 'id': i.id, 'name': i.name, 'label': _leaf_label(i), 'source': i.source,
                       'source_label': i.source_label, 'group': _group_of(i), 'grade': i.grade or '',
                       'phases': list(i.phases), 'T_range': list(i.T_range) if i.T_range else None}
                      for g in order for i in pools.get(g, [])],
            'groups': [{'group': g, 'count': len(pools.get(g, []))} for g in order],
            'count': len(items), 'total': len(catalog),
            'expanded': bool(text) or len(items) <= AUTO_EXPAND_LIMIT,
            'solver_family': family}


# ------------------------------------------------------------------ one entry (the Details tab)
def _load(catalog, item):
    from foamflow.base.material.library import LibraryDataError
    try:
        return catalog.load_entry(item)
    except (LibraryDataError, KeyError, OSError, ValueError) as exc:
        raise ValidationFailed(f'This entry cannot be read: {exc}',
                               errors=[FieldError('key', 'schema_refused', f'This entry cannot be read: {exc}',
                                                  cause=exc)], reason='unreadable')


def _fraction(entry, fraction):
    fractions = list(entry.fractions)
    if fraction is None:
        return fractions[0] if fractions else None
    if not fractions or not any(abs(float(fraction) - x) <= 1e-12 for x in fractions):
        raise ValidationFailed(errors=[FieldError('fraction', 'not_a_choice', f'one of {fractions}')])
    return next(x for x in fractions if abs(float(fraction) - x) <= 1e-12)


def _window(window):
    if window is None:
        return None
    if not (isinstance(window, (list, tuple)) and len(window) == 2
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in window)):
        raise ValidationFailed(errors=[FieldError('window', 'wrong_type', '[T min, T max] in K, or null')])
    return float(window[0]), float(window[1])


def _pick_key(phase, category) -> str:
    return f'{phase or ""}/{category}'


def _groups(entry, fraction) -> dict:
    """``_modelGroups``."""
    groups: dict = {}
    for m in entry.models(fraction=fraction):
        if fraction is not None and m.fraction not in (None, fraction):
            continue
        groups.setdefault((m.phase, m.category), []).append(m)
    phase_rank = {p: i for i, p in enumerate(('liquid', 'gas', 'supercritical', 'solid', None))}
    cat_rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    return dict(sorted(groups.items(), key=lambda kv: (phase_rank.get(kv[0][0], 9), cat_rank.get(kv[0][1], 9))))


def _chosen(entry, fraction, window, picks) -> tuple:
    """``_fillModels``'s choice per property: ({(phase, category): model}, groups)."""
    import logging
    groups = _groups(entry, fraction)
    chosen = {}
    for (phase, category), models in groups.items():
        choice = None
        try:
            choice = entry.best_model(category, phase, fraction=fraction, T_window=window)
        except Exception:                               # noqa: BLE001 - as the browser
            logging.getLogger(__name__).debug('best_model failed', exc_info=True)
        pick = choice.model if choice is not None else models[0]
        if pick.form in TABULATED_FORMS:
            alt = [m for m in models if m.form not in TABULATED_FORMS]
            if alt:
                pick = min(alt, key=lambda m: (not m.precompiled, m.meets_tolerance is not True,
                                               m.max_rel_err if m.max_rel_err is not None else 9e9))
        user = (picks or {}).get(_pick_key(phase, category))
        mine = next((m for m in models if m.key == user and m.usable
                     and (window is None or m.covers(*window))), None)
        chosen[(phase, category)] = mine or pick
    return chosen, groups


def _check_picks(entry, picks):
    if picks is None:
        return {}
    if not isinstance(picks, dict):
        raise ValidationFailed(errors=[FieldError('picks', 'wrong_type', '{"<phase>/<category>": model key}')])
    errors = []
    for k, key in picks.items():
        model = entry.model(key) if isinstance(key, str) else None
        if model is None or not model.usable or _pick_key(model.phase, model.category) != k:
            errors.append(FieldError(f'picks.{k}', 'not_a_choice', f'{key!r} is not a usable model of {k}'))
    if errors:
        raise ValidationFailed(errors=errors)
    return dict(picks)


def _no_models_text(entry) -> str:
    if entry.category == 'fluid/humid-air':
        return 'No fitted models: humid air is built at add time from its (p, T, RH) grid.'
    if entry.category == 'fluid/generic':
        return 'No models: generic handbook constants only (rho, cp, kappa).'
    return 'No usable models.'


def _phase_change(entry):
    from foamflow.base.material.library import phase_change as PC
    sl = PC.solid_liquid(entry)
    if sl is None:
        return None
    rows = []
    for prop, label, unit in (('Tsolidus', 'Solidus temperature', 'K'),
                              ('Tliquidus', 'Liquidus temperature', 'K'),
                              ('latentHeatFusion', 'Latent heat of fusion', 'J/kg')):
        v = getattr(sl, prop)
        if v is None:
            continue
        rows.append({'property': prop, 'label': label, 'value': _fmt(v), 'unit': unit,
                     'quality': str(sl.quality.get(prop, '')),
                     'references': ', '.join(sl.references.get(prop) or []) or 'no citation'})
    notes = []
    if sl.isothermal:
        notes.append('Isothermal melting: the solidus and liquidus coincide.')
    if not sl.complete:
        notes.append('The block is incomplete: it cannot be used in a solidification / melting region.')
    return {'rows': rows, 'notes': notes + [str(c) for c in sl.cautions], 'complete': bool(sl.complete)}


def _model_row(m, chosen_key) -> dict:
    from foamflow.base.material.library import addcase as _ac
    err = _fmt_err(m.max_rel_err)
    pe = m.property_errors()
    if pe and len(pe) > 1:
        err = ', '.join(f'{k} {_fmt_err(v)}' for k, v in pe.items())
    build = 'precompiled' if m.precompiled else 'needs compiler'
    if m.not_in_v13:
        build = 'not in v13'
    tol = '' if m.meets_tolerance is None else ('within 0.5 %' if m.meets_tolerance else 'outside 0.5 %')
    use = _ac.form_use(m.form)
    why = _ac.NOT_OFFERED_WHY.get(m.form, '')
    return {'key': m.key, 'form': m.form, 'T_range': _fmt_range(m.T_range), 'p': _fmt_p(m.p), 'max_error': err,
            'build': build, 'tolerance': tol, 'chosen': m.key == chosen_key, 'v13_name': m.v13_name,
            'add_to_case': use + (f' ({why})' if use == _ac.NOT_OFFERED_USE and why else ''),
            'notes': [str(n) for n in m.notes]}


def entry(key, fraction=None, window=None, picks=None) -> dict:
    import html
    from foamflow.base.material.library.entry import LAYER_LABEL
    catalog, item = _item(key)
    e = _load(catalog, item)
    fraction = _fraction(e, fraction)
    window = _window(window)
    picks = _check_picks(e, picks)
    chosen, groups = _chosen(e, fraction, window, picks)
    pgrades = e.property_grades or {}
    bits = [e.id, e.source_label, e.group, ', '.join(e.phases)]
    if e.formula_plain:
        bits.append(e.formula_plain)
    if e.cas:
        bits.append(f'CAS {e.cas}')
    properties = []
    for (phase, category), models in groups.items():
        pick = chosen[(phase, category)]
        grades = [f'{k}: {pgrades[k]}' for k in CATEGORY_GRADE_KEYS.get(category, ()) if pgrades.get(k)]
        ordered = sorted(models, key=lambda m: (m.key != pick.key, not m.precompiled,
                                                m.max_rel_err if m.max_rel_err is not None else 9e9))
        properties.append({'phase': phase, 'category': category, 'pick_key': _pick_key(phase, category),
                           'label': f'{(phase or "").capitalize()} · {CATEGORY_LABELS.get(category, category)}'
                           .lstrip(' ·'),
                           'quality': ', '.join(grades) or e.grade, 'chosen': pick.key,
                           'models': [_model_row(m, pick.key) for m in ordered]})
    constants = [{'key': k, 'label': CONSTANT_LABELS.get(k, k), 'value': _fmt(v)}
                 for k, v in e.constants.items()
                 if not (v is None or k in ('Tfreeze',) or (isinstance(v, (dict, list)) and not v))]
    cautions = [str(c) for c in e.cautions]
    if e.category == 'solid/layer' and not any(LAYER_LABEL in c for c in cautions):
        cautions.append(LAYER_LABEL)
    if chosen and any(m.needs_compiler for m in chosen.values()):
        cautions.append('a chosen model needs a compiled thermophysical combination (foamCompile) before the '
                        'solver can use it')
    references = [{'role': r.role, 'citation': r.citation, 'doi': r.doi or None} for r in e.references]
    references += [{'role': role, 'citation': note, 'doi': None} for role, note in e.reference_notes.items()]
    src = e.source_info or {}
    if not references and src.get('tool'):
        references.append({'role': '', 'citation': str(src.get('tool')), 'doi': None})
    return {'key': list(item.key), 'name': e.name, 'title': html.escape(e.name),
            'subtitle': '  ·  '.join(b for b in bits if b), 'grade': e.grade,
            'constants': constants, 'phase_change': _phase_change(e),
            'fractions': [{'value': x, 'label': f'x = {x:g} {e.fraction_basis or ""}'.strip()} for x in e.fractions],
            'fraction': fraction, 'properties': properties,
            'no_models': None if groups else _no_models_text(e),
            'cautions': cautions, 'references': references,
            'chosen': {_pick_key(p, c): m.key for (p, c), m in chosen.items()}}


# ------------------------------------------------------------------ the Plot tab
def plot(key, fraction=None, window=None, picks=None, dataset=None, property=None, model=None) -> dict:
    import numpy as np
    from foamflow.base.material.library.evaluate import (PROPERTY_LABELS, curve_error, model_curves,
                                                         model_properties, reference_datasets)
    catalog, item = _item(key)
    e = _load(catalog, item)
    fraction = _fraction(e, fraction)
    window = _window(window)
    picks = _check_picks(e, picks)
    chosen, groups = _chosen(e, fraction, window, picks)

    data = reference_datasets(e)
    offered = [i for i, ds in enumerate(data)
               if not (fraction is not None and ds.fraction is not None and abs(ds.fraction - fraction) > 1e-9)]
    if dataset is None:
        dataset = offered[0] if offered else None
    elif dataset not in offered:
        raise ValidationFailed(errors=[FieldError('dataset', 'not_a_choice', f'one of {offered}')])
    ds = data[dataset] if dataset is not None else None

    candidates = [m for (phase, _c), models in groups.items()
                  if not (ds is not None and ds.phase and phase not in (None, ds.phase)) for m in models]
    props = [p for p in PROPERTY_LABELS if p in ds.fields] if ds is not None else []
    for m in candidates:
        for p in model_properties(m):
            if p not in props and p in PROPERTY_LABELS:
                props.append(p)
    props.sort(key=list(PROPERTY_LABELS).index)
    if property is None:
        property = props[0] if props else None
    elif property not in props:
        raise ValidationFailed(errors=[FieldError('property', 'not_a_choice', f'one of {props}')])

    models, default = [{'key': None, 'label': NO_MODEL, 'chosen': False}], None
    for m in candidates:
        if property not in model_properties(m):
            continue
        pick = chosen.get((m.phase, m.category))
        mine = pick is not None and pick.key == m.key
        models.append({'key': m.key, 'label': f'{m.phase + "." if m.phase else ""}{m.form}'
                       + ('  (chosen)' if mine else ''), 'chosen': mine})
        if mine and default is None:
            default = m.key
    keys = [x['key'] for x in models]
    if model is None:
        model = default
    elif model == '':
        model = None
    elif model not in keys:
        raise ValidationFailed(errors=[FieldError('model', 'not_a_choice', f'one of {keys}')])

    out = {'key': list(item.key), 'fraction': fraction,
           'datasets': [{'index': i, 'label': data[i].label} for i in offered] or [{'index': None, 'label': NO_DATA}],
           'dataset': dataset,
           'properties': [{'key': p, 'label': PROPERTY_LABELS[p][0], 'unit': PROPERTY_LABELS[p][1]} for p in props],
           'property': property, 'models': models, 'model': model,
           'data': None, 'curve': None, 'notes': [], 'error': ''}
    if property is None:
        return out
    T_plot = None
    if ds is not None and property in ds.fields:
        y = ds.fields[property]
        ok = np.isfinite(y) & np.isfinite(ds.T)
        if ok.any():
            out['data'] = {'name': 'library data', 'T': _numbers(ds.T[ok]), 'y': _numbers(y[ok])}
            T_plot = ds.T[ok]
    m = e.model(model) if model else None
    if m is None or not m.usable:
        if T_plot is None:
            out['error'] = 'No data to plot.'
        return out
    p = ds.p if ds is not None else None
    if m.T_range and m.T_range[1] > m.T_range[0]:
        lo, hi = m.T_range
    elif T_plot is not None:
        lo, hi = float(T_plot.min()), float(T_plot.max())
    else:
        lo, hi = 200.0, 400.0
    T = np.linspace(lo, hi, 300)
    y = model_curves(m, T, p=p, constants=e.constants).get(property)
    if y is not None and np.isfinite(y).any():
        out['curve'] = {'name': f'{m.form}', 'T': _numbers(T), 'y': _numbers(y)}
    texts = []
    if m.max_rel_err is not None:
        texts.append(f'library max error {_fmt_err(m.max_rel_err)}')
    if ds is not None and property in ds.fields:
        err = curve_error(m, property, ds.T, ds.fields[property], p=p, constants=e.constants)
        if err is not None:
            texts.append(f'against this curve: max {_fmt_err(err[0])}, rms {_fmt_err(err[1])} over {err[2]} points')
    if m.form == 'janaf' and ds is not None:
        texts.append('janaf is the ideal-gas cp0; the data are the real fluid at this pressure')
    if m.needs_compiler:
        texts.append('needs a compiled combination')
    out['notes'] = texts
    out['error'] = ' · '.join(texts)
    return out


# ------------------------------------------------------------------ operations
def operations() -> list:
    key = Param('key', 'array', description='[source, id] of a library item (materials.library.search)')
    fraction = Param('fraction', 'number', required=False, default=None, nullable=True,
                     description='the concentration of a solution (default: its first)')
    window = Param('window', 'array', required=False, default=None, nullable=True,
                   description='[T min, T max] K the default models are chosen over (Add to case), or null')
    picks = Param('picks', 'object', required=False, default=None, nullable=True,
                  description='{"<phase>/<category>": model key} checked by the user (kept while usable)')
    reads = dict(result='object', needs_case=False, reads=True)
    return [
        Operation('materials.library.search', FAMILY, search,
                  (Param('text', 'string', required=False, default='',
                         description='the search box: name, alias, formula or CAS'),
                   Param('phase', 'string', required=False, default=None, nullable=True,
                         choices=(None,) + PHASES, description='the Phase filter (a mixture locks its phase)'),
                   Param('min_grade', 'string', required=False, default=None, nullable=True,
                         choices=tuple(v for _t, v in GRADE_FILTERS), description='the Quality filter'),
                   Param('precompiled_only', 'boolean', required=False, default=False,
                         description='Precompiled models only'),
                   Param('suitable', 'boolean', required=False, default=False,
                         description='Suitable for the active solver'),
                   Param('pcm', 'boolean', required=False, default=False,
                         description='Phase-change materials (solidification / melting)'),
                   Param('solver_family', 'string', required=False, default=None, nullable=True,
                         description="the solver family Suitable uses (default: the open case's)"),
                   Param('classic_keys', 'array', required=False, default=None, nullable=True,
                         description='offer only these classic materials (materials.yaml keys); null for all')),
                  errors=('validation_failed',),
                  description='the library browser filters and the tree they leave: {items [{key, id, name, label, '
                              'source, source_label, group, grade, phases, T_range}], groups [{group, count}] in the '
                              "tree's order (My library last), count, total, expanded, solver_family}",
                  source=BROWSER + '.applyFiltersNow', **reads),
        Operation('materials.library.entry', FAMILY, entry, (key, fraction, window, picks),
                  errors=('validation_failed', 'not_found'),
                  description='the Details tab of a library item: {key, name, title, subtitle, grade, constants '
                              '[{key, label, value}], phase_change, fractions, fraction, properties [{phase, category, '
                              'pick_key, label, quality, chosen, models [...]}], no_models, cautions, references, '
                              'chosen {pick_key: model key}}', source=BROWSER + '._showItem', **reads),
        Operation('materials.library.plot', FAMILY, plot,
                  (key, fraction, window, picks,
                   Param('dataset', 'integer', required=False, default=None, nullable=True,
                         description='the Reference data (index of datasets; default the first offered)'),
                   Param('property', 'string', required=False, default=None, nullable=True,
                         description='the Property (default the first offered)'),
                   Param('model', 'string', required=False, default=None, nullable=True,
                         description='the Model key; "" for (no model); default the chosen one')),
                  errors=('validation_failed', 'not_found'),
                  description='the Plot tab of a library item: {datasets, dataset, properties, property, models, '
                              'model, data {name, T, y}, curve {name, T, y}, notes, error}',
                  source=BROWSER + '._drawPlot', **reads),
    ]
