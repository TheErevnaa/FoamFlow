# -*- coding: utf-8 -*-
"""Rules of the Initialization page's read-outs (stream S4).

S4-unlisted:

* the Active Field Set summary (``solution/initialization/
  active_field_summary_widget.py``): the order of the resolved fields, the
  texts and tooltips of its header and table, which rows navigate;
* the initial-field diagnostics (``solution/initialization/
  init_diagnostics_panel.py``): the request for a region and speed threshold,
  the table of a result (cell texts with units, or why a value is unknown).

No widget here: texts are returned in English; the widgets show them.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- active field set
AUTHORING_DISPLAY: dict = {
    "user_authored":     "user-authored",
    "generated_default": "generated",
    "model_specific":    "model-specific",
    "dynamic_pattern":   "dynamic",
    "output_only":       "output-only",
    "deferred":          "curated ⏳",
    "curated":           "curated ⏳",
}

AUTHORING_TOOLTIPS: dict = {
    "user_authored":
        "You set the initial value for this field in the Initialization panel.",
    "generated_default":
        "This field is generated automatically from your solver settings "
        "(e.g. turbulent viscosity from k and ε).",
    "model_specific":
        "This field is required by the active physical model and is written "
        "with model-specific defaults.",
    "dynamic_pattern":
        "This field is generated dynamically from phase/species names in your "
        "material configuration.",
    "output_only":
        "This is a solver-generated or post-processing field (e.g. phi, Phi, "
        "mag(U)). It cannot be set by the user — OpenFOAM writes it.",
    "deferred":
        "This field is planned for a future workflow (e.g. flueGas for the "
        "stack-plume model). The writer exists in principle but is not yet "
        "fully wired for your current configuration.",
    "curated":
        "This field is curated — it is tracked in the field manifest and will "
        "be enabled when the corresponding workflow is available.",
}

# Per-field-name tooltip overrides (take precedence over authoring-mode tooltips).
# Used for fields where the authoring-mode tooltip would be ambiguous.
FIELD_NAME_TOOLTIPS: dict = {
    "T.solid":
        "Porous solid-matrix temperature (non-LTE model).\n\n"
        "This field is written when the porous non-local-thermal-equilibrium "
        "(non-LTE) model is enabled in the Porous Zone settings.  The phase "
        "name \"solid\" is a fixed OpenFOAM v13 convention referring to the "
        "porous solid matrix — it is NOT a user-defined material phase.\n\n"
        "This is distinct from T.air, T.water, etc., which are per-phase "
        "temperatures in compressible VoF cases.\n\n"
        "Reference: tutorials/fluid/blockedChannel/0/T.solid\n"
        "GUI gate (future sprint): Setup → Cell Zones → Porous Zone "
        "→ Thermal tab.",
}

NAVIGATE_HINT = "\n\nClick to navigate to the relevant GUI section."
NO_TARGET = "No navigation target."


def ordered_fields(fields) -> list:
    """Base fields first, then phase-qualified, output-only last; by
    category, then name."""
    return sorted(fields, key=lambda f: (2 if f.is_output_only else (1 if f.is_phase_qualified else 0),
                                         f.category, f.canonical_name))


def field_tooltip(f) -> str:
    tip = FIELD_NAME_TOOLTIPS.get(f.canonical_name, AUTHORING_TOOLTIPS.get(f.authoring_mode, ""))
    if f.is_output_only:
        tip = AUTHORING_TOOLTIPS["output_only"]
    if f.is_curated:
        tip = AUTHORING_TOOLTIPS["deferred"]
    if f.nav_hint:
        tip += NAVIGATE_HINT
    return tip


def field_row(f) -> dict:
    """One table row: the four cell texts, the field tooltip and the flags
    the row's style follows."""
    return {'field': f.canonical_name, 'category': f.category,
            'authoring': AUTHORING_DISPLAY.get(f.authoring_mode, f.authoring_mode),
            'authoring_mode': f.authoring_mode, 'panel': f.gui_panel or "—", 'tooltip': field_tooltip(f),
            'nav_hint': f.nav_hint, 'output_only': bool(f.is_output_only), 'curated': bool(f.is_curated),
            'phase_qualified': bool(f.is_phase_qualified), 'navigable': not (f.is_output_only or f.is_curated)}


def navigation(fields, canonical) -> tuple:
    """A click on ``canonical``: ``(field to navigate to, '')`` or, for an
    output-only or curated field, ``(None, the tooltip shown instead)``."""
    for f in fields:
        if f.canonical_name == canonical:
            if f.is_output_only or f.is_curated:
                return None, _status_text(f)   # FF-0355: the hover's text (field_tooltip), one text
            break
    return canonical, ''


def header(status) -> dict:
    """Title (and its tooltip), status badge and the count breakdown."""
    error = getattr(status, 'resolution_error', None)
    if error:
        # STB-09: the resolver failed; say so instead of "no fields resolved".
        title, tip = "Active Field Set — could not be resolved", error
    elif status.total == 0:
        title, tip = "Active Field Set — no fields resolved", ''
    else:
        title, tip = f"Active Field Set — {status.total} field{'s' if status.total != 1 else ''} resolved", ''
    return {'title': title, 'title_tooltip': tip, 'status': 'Error' if error else status.status_text,
            'badge': status.label}


EMPTY_HEADER = {'title': "Active Field Set — not yet configured", 'title_tooltip': '', 'status': '', 'badge': ''}


def resolve_active_fields(region=None):
    """``(resolved fields, status, region)`` of the open case as the
    Initialization page resolves them; ``None`` when the physics family has
    no adapter. ``region`` None: the first region."""
    from foamflow.openfoam.v13.active_field_resolver import ActiveFieldResolver
    from foamflow.openfoam.v13.adapters import get_adapter
    from foamflow.openfoam.v13.case_spec import CaseSpec
    spec = CaseSpec.from_db()
    adapter = get_adapter(spec.physics_family)
    if not adapter:
        return None
    if region is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        regions = CoreDBReader().getRegions()
        region = regions[0] if regions else ''
    resolver = ActiveFieldResolver(adapter, spec)
    return resolver.resolve(region), resolver.status_summary(region), region


def active_field_summary(region=None) -> dict:
    """What the Active Field Set summary shows, as a plain dict."""
    got = resolve_active_fields(region)
    if got is None:
        return dict(EMPTY_HEADER, region=region or '', configured=False, fields=[])
    fields, status, region = got
    return dict(header(status), region=region, configured=True, total=status.total,
                valid=bool(status.is_valid), fields=[field_row(f) for f in ordered_fields(fields)])


# --------------------------------------------------------------------------- initial field diagnostics
# compare() rows 0..7, in its order, and the InitDiagnostics field each shows.
FIXED_ROWS = ('speedP50', 'speedP95', 'speedP99', 'peakSpeed', 'volumeAbove', 'fractionAbove',
              'netFlux', 'courantMax')
FLUX_PREFIX = 'Flux through '


def _unitText(unit: str) -> str:
    from foamflow.services.initialization.init_diagnostics import COURANT_UNIT
    if unit == COURANT_UNIT:
        return '(dimensionless)'
    return unit if unit else '(unit unknown)'


def formatValue(value, unit: str, reason: str = '', estimate: bool = False) -> str:
    """The text of one cell: a number with its unit, or why it is unknown."""
    if value is None:
        return f'Not available: {reason}' if reason else 'Not available'
    text = f'{value:.4g} {_unitText(unit)}'
    return text + '  (estimate)' if estimate else text


def formatLocation(location) -> str:
    if location is None:
        return ''
    return '(' + ', '.join(f'{v:.4g}' for v in location) + ') m'


def _cells(result, attr):
    dv = getattr(result, attr)
    return formatValue(dv.value, dv.unit, dv.reason, dv.estimate), dv.reason


def _fluxCell(result, patch):
    f = next((p for p in result.patchFluxes if p.patch == patch), None)
    if f is None:
        return 'Not available: no such patch in this field', ''
    return formatValue(f.flux, f.unit, f.reason), f.reason


def _locationCell(result, attr, known):
    loc = getattr(result, attr)
    if loc is None:
        return known, ''
    return formatLocation(loc), ''


def tableRows(result) -> list:
    """[(label, [cell text per column], [tooltip per column])] of a DiagnosticsResult."""
    results = [result.standard] + ([result.hybrid] if result.hybrid is not None else [])
    rows = []
    for i, row in enumerate(result.rows):
        label = row.label
        if i < len(FIXED_ROWS):
            attr = FIXED_ROWS[i]
            if attr == 'courantMax' and result.request.deltaT is not None:
                label += f' at Δt = {result.request.deltaT:g} s'
            cells = [_cells(r, attr) for r in results]
            rows.append((label, [c[0] for c in cells], [c[1] for c in cells]))
            if attr in ('peakSpeed', 'courantMax'):
                locAttr = 'peakLocation' if attr == 'peakSpeed' else 'courantLocation'
                locLabel = ('Peak speed location' if attr == 'peakSpeed'
                            else 'Maximum Courant number location')
                locs = [_locationCell(r, locAttr, c[0]) for r, c in zip(results, cells)]
                rows.append((locLabel, [c[0] for c in locs], [c[1] for c in cells]))
        else:
            patch = label[len(FLUX_PREFIX):] if label.startswith(FLUX_PREFIX) else label
            cells = [_fluxCell(r, patch) for r in results]
            rows.append((label, [c[0] for c in cells], [c[1] for c in cells]))
    return rows


def diagnostics_headers(result) -> list:
    """Quantity + Initial field, or Quantity + Standard + Hybrid."""
    if result.hybrid is not None:
        return ['Quantity', 'Standard', 'Hybrid']
    return ['Quantity', 'Initial field']


def diagnostics_status(result) -> str:
    request = result.request
    where = f' (region {request.region})' if request.region else ''
    return 'Initial field at time ' + request.timeName + where


def diagnostics_json(result) -> dict:
    """A DiagnosticsResult as the table the panel shows."""
    return {'status': diagnostics_status(result), 'headers': diagnostics_headers(result),
            'rows': [{'label': label, 'cells': list(cells), 'tooltips': list(tips)}
                     for label, cells, tips in tableRows(result)],
            'time': result.request.timeName, 'region': result.request.region,
            'speed_threshold': result.request.speedThreshold, 'hybrid': result.hybrid is not None}


def diagnostics_request(region: str, speed_threshold, hybrid=None):
    """The request for the initial field of ``region`` in the open case."""
    from foamflow.services.initialization.init_diagnostics_run import requestFromCase
    return requestFromCase(region, speed_threshold, hybrid)


def run_diagnostics(request, cancelled=lambda: False):
    """Compute the diagnostics of ``request`` (blocking; reads the case files)."""
    from foamflow.services.initialization.init_diagnostics_run import runDiagnostics
    return runDiagnostics(request, cancelled)


def parse_threshold(text: str, current: float) -> tuple:
    """The speed threshold typed: ``(value, rerun, text to show again or
    None)``; text that is not a number keeps ``current`` and the field shows
    it again."""
    try:
        value = float(text)
    except ValueError:
        return current, False, f'{current:g}'
    return value, value != current, None


# FF-0355 (2026-11-19): a click on an output-only or curated field showed the authoring mode's
# text while its hover tooltip (field_tooltip) showed the "deferred" one: two texts for one fact.
# Both now use this one text (field_tooltip's, without the navigate hint, which a field that
# cannot be navigated to does not get on click).
def _status_text(f) -> str:
    if f.is_curated:
        return AUTHORING_TOOLTIPS["deferred"]
    if f.is_output_only:
        return AUTHORING_TOOLTIPS["output_only"]
    return AUTHORING_TOOLTIPS.get(f.authoring_mode, NO_TARGET)
