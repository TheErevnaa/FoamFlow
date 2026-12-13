"""scalarTransport settings group for user-defined scalars (GG-333 / WB-115).

v13 scalarTransport reads (src/functionObjects/solvers/scalarTransport/scalarTransport.C):
  schemesField  default = field (:176); it names the `div(phi,<schemesField>)` scheme
                (:218), the equation relaxation factor (:222-224) and the linear solver
                (`sEqn.solve(schemesField_)`, :262/:292).
  nCorr         default 0 (:195-199); the loop is `i <= nCorr_` (:243).
FoamFlow's historical output is `schemesField scalar` and nCorr 0; that stays
the default. (FA-RE-012: scalarTransport reads no `tolerance`, :174-199; the
solver tolerance is the fvSolution entry.) Choosing "Field name" makes the FO
use the field's own div scheme, relaxation entry and solver, so fvSchemes,
fvSolution and controlDict change together.
"""
import logging; from foamflow.openfoam.generation_report import writer_fault

logger = logging.getLogger(__name__)

SCALAR_SCHEMES = 'scalar'
FIELD_SCHEMES = 'field'
_BASE = 'models/userDefinedScalars/scalar[@scalarID="{}"]/transport/'


def phase_of(db, sid) -> str:
    """FA-RP4-1 / GAP-V06-7: the phase a material-targeted user scalar lives in, else ''.

    Only on a multiphase run (FF-0209: `alpha.<material>` exists only there). OpenFOAM 13
    solves such a scalar with phaseScalarTransport, which takes the phase from the field
    name's group and is fatal without one (phaseScalarTransport.C:282-305).
    """
    try:
        xp = f'models/userDefinedScalars/scalar[@scalarID="{sid}"]/material'
        mid = str(db.getValue(xp) or '0').strip() if db.exists(xp) else '0'
        if mid in ('', '0'):
            return ''
        from foamflow.coredb.models_db import ModelsDB
        if not ModelsDB.anyMultiphaseRegion():
            return ''
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.getOpenfoamName(mid) or ''
    except Exception:
        logger.debug('user scalar phase unreadable: %s', sid, exc_info=True)
        return ''


def written_name(db, sid, name=None) -> str:
    """The field name the case writes: `<name>.<phase>` for a phase scalar, else the
    name as stored (the project keeps the name the user typed)."""
    if name is None:
        name = db.getValue(f'models/userDefinedScalars/scalar[@scalarID="{sid}"]/fieldName')
    phase = phase_of(db, sid)
    if phase and not str(name).endswith('.' + phase):
        return f'{name}.{phase}'
    return name


def written_scalars(db, rname=None) -> list:
    """[(scalarID, written field name)], all scalars or those of one region."""
    rows = db.getUserDefinedScalars() if rname is None else db.getUserDefinedScalarsInRegion(rname)
    return [(sid, written_name(db, sid, name)) for sid, name in rows]


def _read(db, sid, leaf):
    xp = _BASE.format(sid) + leaf
    try:
        if db.exists(xp):
            return str(db.getValue(xp) or '').strip()
    except Exception:
        logger.debug('scalar transport leaf unreadable: %s', xp, exc_info=True)
    return ''


def settings(db):
    """{fieldName: {'schemesField': 'scalar'|'field', 'nCorr': str}}."""
    out = {}
    try:
        scalars = list(db.getUserDefinedScalars())
    except Exception as exc:
        writer_fault('scalar_transport.settings', exc); return out
    for sid, name in scalars:
        if not name:
            continue
        mode = _read(db, sid, 'schemesField')
        # FA-RP4-1: keyed by the name the case writes; a phase scalar carries its phase
        out[written_name(db, sid, name)] = {
            'phase': phase_of(db, sid),
            'schemesField': FIELD_SCHEMES if mode == FIELD_SCHEMES else SCALAR_SCHEMES,
            'nCorr': _read(db, sid, 'nCorr'),
        }
    return out


def field_scheme_names(db):
    return [n for n, s in settings(db).items() if s['schemesField'] == FIELD_SCHEMES]


def apply_to_function_object(fo, db=None):
    """Overrides on a scalarTransport FO dict; a no-op for scalars left at the defaults."""
    try:
        if db is None:
            from foamflow.coredb import coredb
            db = coredb.CoreDB()
        cfg = settings(db).get(str(fo.get('field', '')))
    except Exception as exc:
        writer_fault('scalar_transport.apply_to_function_object', exc, dropped=True); logger.debug('scalarTransport settings skipped', exc_info=True)
        return fo
    if not cfg:
        return fo
    if cfg['schemesField'] == FIELD_SCHEMES:
        fo['schemesField'] = fo['field']
    if cfg['nCorr'].isdigit():
        fo['nCorrectors'] = str(int(cfg['nCorr']))
    return fo


def apply_to_div_schemes(db, div_schemes):
    """div(phi,<field>) for field-scheme scalars; drop div(phi,scalar) if none uses it."""
    cfg = settings(db)
    if not cfg:
        return div_schemes
    base = div_schemes.get('div(phi,scalar)')
    plain = False
    for name, s in cfg.items():
        # FA-RP4-1: phaseScalarTransport convects with alphaPhi.<phase>
        # (phaseScalarTransport.C:417: "div(" + alphaPhi.name() + "," + schemesField + ")")
        key = 'div({},{})'.format('alphaPhi.' + s['phase'] if s.get('phase') else 'phi',
                                  name if s['schemesField'] == FIELD_SCHEMES else 'scalar')
        if key == 'div(phi,scalar)':
            plain = True
        elif base is not None:
            div_schemes[key] = base
    if not plain:
        div_schemes.pop('div(phi,scalar)', None)
    return div_schemes


def apply_to_relaxation(db, relaxation):
    """Equation relaxation under the field name for field-scheme scalars."""
    eqs = relaxation.get('equations') if isinstance(relaxation, dict) else None
    cfg = settings(db)
    if not isinstance(eqs, dict) or not cfg:
        return relaxation
    for name, s in cfg.items():
        if s['schemesField'] != FIELD_SCHEMES:
            continue
        for suffix in ('', 'Final'):
            if f'scalar{suffix}' in eqs:
                eqs[f'{name}{suffix}'] = eqs[f'scalar{suffix}']
    if all(s['schemesField'] == FIELD_SCHEMES for s in cfg.values()):
        eqs.pop('scalar', None)
        eqs.pop('scalarFinal', None)
    return relaxation
