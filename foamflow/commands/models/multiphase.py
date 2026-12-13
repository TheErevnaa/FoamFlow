# -*- coding: utf-8 -*-
"""Multiphase models (work package S1-1): the dialog
``foamflow/view/setup/models/multiphase_dialog.py``.

``models.multiphase.save``          the dialog's OK, in one transaction: the
                                    solver family, population balance, the
                                    interactions of the selected model (drift
                                    flux or Euler-Euler), surface tension,
                                    cavitation and the relocated fvModel groups
``models.multiphase.add_pair``      the Add Pair button: a pair whose continuous
                                    phase may be any phase (GG-659)
``models.multiphase.ensure_interactions``
                                    the backfill of the region's phase-interaction
                                    elements the dialog runs when it opens

The settings are one ``values`` object (``VALUES_DOC``). A part left out is
not written; inside a part, a key left out (or null) is a control the page
does not show, and its leaf is left as stored.
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from ..errors import FieldError, NotFound, ValidationFailed

NS = 'xmlns="https://foamflow.org"'
FV_XPATH = '/models/fvModels'
#: the relocated fvModel editors' commands the OK runs inside its transaction
EDITOR_OPS = ('models.fvmodels.save', 'models.fvmodels.raw.save', 'models.fvmodels.per_phase_sources.save')
#: FA-RL7-7 region switches: tag, default
RL7_REGION = (('heatTransferFrames', True), ('heatFramesResidualAlpha', True),
              ('thermoTransportSingleFrame', False))

VALUES_DOC = (
    '{model, family, region?, populationBalance, perPhaseTransport, '
    'pbe {name, nGroups, sizingType, minDiameter, maxDiameter, continuousPhase, shapeModel, fractalDf, '
    'fractalAlphaC, coalescenceModel, coalescenceCoeffs, breakupModel, binaryCoeffs, unaryKeep, unaryModel, '
    'unaryCoeffs, daughterModel, daughterCoeffs, sourceUpdateInterval, nCorrectors?, tolerance?, scale?, solveOnFinalIterOnly?, initDefault, '
    'initialDistribution {phase, Q, points}?}, cavitationCoeffStyle, '
    'drift? {relativeVelocityModel, relativeVelocityCoeffs, mixtureViscosityModel, mixtureViscosityCoeffs, '
    'alphaMax, packingDispersionModel, packingCoeffs}, '
    'euler? {blending {chosen, model, minFull, minPartial, hyperbolicScale, segFull, segPartial, perPhase '
    '[[phase, full, partial]], segName, referencePhase, interfaceCompression, phaseOrder, isothermal, '
    'dragBlending, segM, segN, heatBlending, heatFull, heatPartial}, removedPairs [[continuous, dispersed]], '
    'primary {diameterModel, diameter, residualAlpha, momentumTransportModel, prt, transport}, phases [{mid, '
    'diameterModel, diameter, residualAlpha, momentumTransportModel, prt, stationary, alphaMax}], heat '
    '[{continuous, dispersed, model, residualAlpha, bothWays, perSide, coeffs}], frames {rows [{continuous, '
    'dispersed, ownModel, factor, correlation, also, tree}], region {tag: bool}}}, '
    '(every coefficient object may also be [[name, value], ...] in page order), '
    'surfaces [{mid1, mid2, model, constant, liquid, function {type, constant, default, table [[t, v]], '
    'coefficients}}], '
    'cavitation {model, pSat, liquid, vapour, coeffs}, editors [{op, params}]}')


# ---------------------------------------------------------------------------- values
def _refuse(field, message, code=None, cause=None, **extra):
    if code is None:       # FF-0741: the published code; the family's word stays as the reason
        code, extra = 'schema_refused', {'reason': 'value_refused', **extra}
    raise ValidationFailed(message, errors=[FieldError(field, code, message, **extra)], cause=cause)


def check_values(values) -> dict:
    if not isinstance(values, dict):
        _refuse('values', 'an object is required', 'wrong_type', reason='type_refused')
    for key in ('model', 'family'):
        if not isinstance(values.get(key), str):
            _refuse(key, 'a string is required', 'wrong_type', reason='type_refused')
    for op in values.get('editors') or ():
        if not isinstance(op, dict) or op.get('op') not in EDITOR_OPS:
            _refuse('editors', 'one of ' + ', '.join(EDITOR_OPS) + ' is required', 'not_a_choice', reason='value_refused')
    return values


def _region(db, requested=None) -> str:
    """The dialog's region: the first region ('' is the single-region name)."""
    if requested is not None:
        if requested not in db.getRegions():
            raise NotFound(f'no region {requested!r}', field='region')
        return requested
    regions = db.getRegions()
    return regions[0] if regions else ''


def _phase_mids(db, rname):
    from foamflow.coredb.region_db import RegionDB
    if not db.getRegions():
        return '', []
    try:
        primary = RegionDB.getMaterial(rname)
    except Exception:  # noqa: BLE001 - the dialog's _phaseMids
        primary = ''
    try:
        secondaries = RegionDB.getSecondaryMaterials(rname)
    except Exception:  # noqa: BLE001
        secondaries = []
    return primary, secondaries


# ---------------------------------------------------------------------------- leaf helpers
def _pairs(entries):
    """[[name, value], ...] in the order the page shows them (new elements are
    added in this order), or an object."""
    if isinstance(entries, dict):
        return list(entries.items())
    return [tuple(e) for e in entries or ()]


def _set_or_add(db, parent, tag, text):
    """Create ``tag`` under ``parent`` when missing, then set it."""
    xp = f'{parent}/{tag}'
    if not db.exists(xp):
        db.addElementFromString(parent, f'<{tag} {NS}/>')
    db.setValue(xp, text)


def _set_or_remove(db, parent, tag, text):
    """``text``: create and set; blank: remove the leaf (v13 default)."""
    xp = f'{parent}/{tag}'
    if text:
        _set_or_add(db, parent, tag, text)
    elif db.exists(xp):
        db.removeElement(xp)


def _set_db_value(db, parent, tag, value):
    """euler_pair_dialog.set_db_value: set, or add the element with its value."""
    target = f'{parent}/{tag}'
    if db.exists(target):
        db.setValue(target, str(value))
    else:
        db.addElementFromString(parent, f'<{tag} {NS}>{value}</{tag}>')


# ---------------------------------------------------------------------------- the writer part
def _writer(db, values, rname):
    """The CoreDBWriter part of the OK (checked leaves, labelled errors)."""
    import yaml
    from foamflow.coredb.coredb_writer import CoreDBWriter
    from foamflow.coredb.region_db import RegionDB
    # MRMP / FF-0841: the model, family and switches live in the region's own multiphase element
    xpath = RegionDB.multiphaseXPath(rname)
    writer = CoreDBWriter()
    writer.append(xpath + '/model', values['model'], 'Multiphase Model')
    writer.append(xpath + '/solverFamily', values['family'], 'Solver Family')
    writer.append(xpath + '/populationBalanceEnabled',
                  'true' if values.get('populationBalance') else 'false', 'Population Balance')
    # minOccurs=0 and in no template: append it blind and the LookupError
    # inside updateInDB rolls the entire multiphase save back in silence.
    ppmt = xpath + '/perPhaseMomentumTransport'
    ppmtv = 'true' if values.get('perPhaseTransport') else 'false'
    if db.exists(ppmt):
        writer.append(ppmt, ppmtv, 'Per-phase Momentum Transport')
    elif ppmtv != 'false':
        writer.addElement(xpath, f'<perPhaseMomentumTransport {NS}>{ppmtv}</perPhaseMomentumTransport>')

    pbe = values.get('pbe')
    if pbe is not None:
        pbe_xpath = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        writer.append(pbe_xpath + '/name', pbe['name'], 'Population Balance Name')
        writer.append(pbe_xpath + '/nGroups', str(pbe['nGroups']), 'Number of Groups')
        writer.append(pbe_xpath + '/sizingType', pbe['sizingType'], 'Sizing Type')
        writer.append(pbe_xpath + '/minDiameter', pbe['minDiameter'], 'Minimum Diameter')
        writer.append(pbe_xpath + '/maxDiameter', pbe['maxDiameter'], 'Maximum Diameter')
        writer.append(pbe_xpath + '/continuousPhase', pbe.get('continuousPhase') or '', 'Continuous Phase')
        writer.append(pbe_xpath + '/shapeModel', pbe['shapeModel'], 'Shape Model')
        # AUD-011: the fractal Df / alphaC leaves (minOccurs=0, in no template).
        for leaf in ('fractalDf', 'fractalAlphaC'):
            text = (pbe.get(leaf) or '').strip()
            if db.exists(pbe_xpath + '/' + leaf):
                writer.removeElement(pbe_xpath + '/' + leaf)
            if text:
                writer.addElement(pbe_xpath, f'<{leaf} {NS}>{escape(text)}</{leaf}>')
        writer.append(pbe_xpath + '/coalescenceModel', pbe['coalescenceModel'], 'Coalescence Model')
        writer.append(pbe_xpath + '/breakupModel', pbe['breakupModel'], 'Breakup Model')
        # the selected coalescence / binary-breakup models as single-entry
        # stacks (coalescenceModels ( <model> {} )); 'none' clears the stack
        for tree_key, model, coeffs in (('coalescenceModelsTree', pbe['coalescenceModel'],
                                         pbe.get('coalescenceCoeffs') or {}),
                                        ('binaryBreakupModelsTree', pbe['breakupModel'],
                                         pbe.get('binaryCoeffs') or {})):
            entry = {'_model': model}
            entry.update(coeffs)
            body = yaml.safe_dump([entry]) if model and model != 'none' else ''
            writer.removeElement(pbe_xpath + '/' + tree_key)
            writer.addElement(pbe_xpath, f'<{tree_key} {NS}>{body}</{tree_key}>')
        # KPBE (MOD-024, MA-014): the non-binary breakup stack; a stack the
        # page cannot show is left alone
        unary = pbe.get('unaryModel')
        if not pbe.get('unaryKeep'):
            if db.exists(pbe_xpath + '/breakupModelsTree'):
                writer.removeElement(pbe_xpath + '/breakupModelsTree')
            if unary and unary != 'none':
                entry = {'_model': unary, 'daughterSizeDistributionModel': pbe.get('daughterModel')}
                entry.update(pbe.get('unaryCoeffs') or {})
                entry.update(pbe.get('daughterCoeffs') or {})
                writer.addElement(pbe_xpath, f'<breakupModelsTree {NS}>' + yaml.safe_dump([entry])
                                  + '</breakupModelsTree>')
        sui = str(pbe['sourceUpdateInterval'])
        if db.exists(pbe_xpath + '/sourceUpdateInterval'):
            writer.append(pbe_xpath + '/sourceUpdateInterval', sui, 'Source Update Interval')
        elif sui != '1':
            writer.addElement(pbe_xpath, f'<sourceUpdateInterval {NS}>{sui}</sourceUpdateInterval>')
        _pbe_solver_leaves(db, writer, pbe_xpath, pbe); writer.append(pbe_xpath + '/initDefaultPhaseDistribution', pbe['initDefault'],  # noqa: E702
                      'Initial Default Phase Distribution')
        # GG-789, GG-795: the initial size distribution, only when authored
        if db.exists(pbe_xpath + '/initialDistribution'):
            writer.removeElement(pbe_xpath + '/initialDistribution')
        dist = pbe.get('initialDistribution') or {}
        points = (dist.get('points') or '').strip()
        phase = dist.get('phase') or ''
        if points and phase:
            writer.addElement(pbe_xpath, f'<initialDistribution {NS}>'
                                         f'<phase>{escape(phase)}</phase>'
                                         f'<Q>{escape(dist.get("Q") or "3")}</Q>'
                                         f'<points>{escape(points)}</points></initialDistribution>')
    if 'cavitationCoeffStyle' in values:
        writer.append(FV_XPATH + '/cavitation/coeffStyle', values['cavitationCoeffStyle'],
                      'Cavitation fvModels Coefficients')
    return writer


# ---------------------------------------------------------------------------- interactions
def _write_drift(db, base, drift):
    db.setValue(base + '/driftFlux/relativeVelocityModel', drift['relativeVelocityModel'])
    rv = _pairs(drift.get('relativeVelocityCoeffs'))
    if rv and not db.exists(base + '/driftFlux/relativeVelocityCoeffs'):
        db.addElementFromString(base + '/driftFlux', f'<relativeVelocityCoeffs {NS}/>')
    for name, val in rv:
        _set_db_value(db, base + '/driftFlux', name, val)
        _set_db_value(db, base + '/driftFlux/relativeVelocityCoeffs', name, val)
    # GG-163: mixture viscosity model and the current model's coefficients
    mv = drift.get('mixtureViscosityModel') or 'slurry'
    _set_db_value(db, base + '/driftFlux', 'mixtureViscosityModel', mv)
    mvxp = base + '/driftFlux/mixtureViscosityCoeffs'
    if db.exists(mvxp):
        db.removeElement(mvxp)
    # the dialog sends the boxes of the current model; a blank box is not written
    mvc = {n: (v or '').strip() for n, v in _pairs(drift.get('mixtureViscosityCoeffs'))}
    mvc = {n: v for n, v in mvc.items() if v}
    if mvc:
        db.addElementFromString(base + '/driftFlux', f'<mixtureViscosityCoeffs {NS}/>')
        for n, v in mvc.items():
            _set_db_value(db, mvxp, n, v)
    amv = (drift.get('alphaMax') or '').strip()
    if amv:
        _set_db_value(db, base + '/driftFlux', 'alphaMax', amv)
    elif db.exists(base + '/driftFlux/alphaMax'):
        db.removeElement(base + '/driftFlux/alphaMax')
    _set_db_value(db, base + '/driftFlux', 'packingDispersionModel', drift['packingDispersionModel'])
    pk = _pairs(drift.get('packingCoeffs'))
    if pk:
        if not db.exists(base + '/driftFlux/packingDispersionCoeffs'):
            db.addElementFromString(base + '/driftFlux', f'<packingDispersionCoeffs {NS}/>')
        for name, val in pk:
            _set_db_value(db, base + '/driftFlux/packingDispersionCoeffs', name, val)


def _write_blending(db, base, blending, primary, secondaries):
    """The Euler-Euler blending row (_writeBlendingProfile)."""
    from foamflow.coredb.material_db import MaterialDB
    euler = base + '/eulerEuler'
    bxp = euler + '/blending'
    if blending.get('chosen'):   # FF-0086: a changed (or chosen) model is a choice
        _set_or_add(db, bxp, 'modelChosen', 'true')
        db.setValue(bxp + '/model', blending['model'])
    db.setValue(bxp + '/minFullyContinuousAlpha', blending['minFull'])
    db.setValue(bxp + '/minPartlyContinuousAlpha', blending['minPartial'])
    _set_or_remove(db, bxp, 'hyperbolicTransitionScale', (blending.get('hyperbolicScale') or '').strip())
    for tag, key in (('segregatedMinFullyContinuousAlpha', 'segFull'),
                     ('segregatedMinPartlyContinuousAlpha', 'segPartial')):
        _set_or_remove(db, bxp, tag, (blending.get(key) or '').strip())
    # GG-345: per-phase thresholds from the Euler phase table
    for phase, full, partial in blending.get('perPhase') or ():
        for tag, text in (('blendingFull', full), ('blendingPartial', partial)):
            if text is not None:   # null: the cell holds no box
                _set_or_remove(db, bxp, f'{tag}.{phase}', text.strip())
    name = (blending.get('segName') or '').strip()   # GG-565..567
    _set_or_remove(db, bxp, 'segregatedName', name if name != 'segregated' else '')
    ref = blending.get('referencePhase') or ''
    rxp = euler + '/referencePhase'
    if ref:
        if not db.exists(rxp):
            db.addElementFromString(euler, f'<referencePhase {NS}/>')
        if ref == '-':   # GG-122: "not written" = an empty element
            db.getElement(rxp).text = None
        else:
            db.setValue(rxp, ref)
    elif db.exists(rxp):
        db.removeElement(rxp)
    _set_or_remove(db, euler, 'interfaceCompression', (blending.get('interfaceCompression') or '').strip())
    # GG-266: phaseOrder only when it differs from the primary-first default
    order = list(blending.get('phaseOrder') or [])
    default = [MaterialDB.getOpenfoamName(m) for m in [primary, *secondaries] if m]
    _set_or_remove(db, euler, 'phaseOrder', ' '.join(order) if order and order != default else '')
    _set_or_add(db, euler, 'isothermal', 'true' if blending.get('isothermal') else 'false')
    _set_or_add(db, euler, 'dragBlending', blending['dragBlending'])
    for tag, key in (('segregatedM', 'segM'), ('segregatedN', 'segN')):
        _set_or_remove(db, euler, tag, (blending.get(key) or '').strip())
    _set_or_add(db, euler, 'heatBlending', blending['heatBlending'])
    for tag, key in (('heatBlendingMinFullyContinuousAlpha', 'heatFull'),
                     ('heatBlendingMinPartlyContinuousAlpha', 'heatPartial')):
        _set_or_remove(db, euler, tag, (blending.get(key) or '').strip())


def _write_primary(db, euler, prim):
    """The continuous phase (phase table row 0) on dedicated elements."""
    from foamflow.openfoam.constant.phase_transport_options import primaryKey
    if prim.get('diameterModel') is not None:
        _set_or_add(db, euler, 'primaryDiameterModel', prim['diameterModel'])
    if prim.get('diameter') is not None:
        _set_or_add(db, euler, 'primaryDiameter', prim['diameter'])
    if prim.get('residualAlpha') is not None:
        _set_or_remove(db, euler, 'primaryResidualAlpha', prim['residualAlpha'].strip())
    if prim.get('momentumTransportModel') is not None:
        _set_or_add(db, euler, 'primaryMomentumTransportModel', prim['momentumTransportModel'])
    if prim.get('prt') is not None:
        _set_or_add(db, euler, 'primaryThermoTransportPrt', prim['prt'].strip())
    for key, value in _pairs(prim.get('transport')):
        tag = primaryKey(key)
        xp = euler + '/' + tag
        if value:
            if db.exists(xp):
                db.setValue(xp, value)
            else:
                db.addElementFromString(euler, f'<{tag} {NS}>{value}</{tag}>')
        elif db.exists(xp):
            db.removeElement(xp)


def _write_phase(db, base, primary, phase):
    """A dispersed phase's row of the phase table, on its pair with the primary."""
    xpath = base + f'/eulerEuler/pairs/pair[continuous="{primary}"][dispersed="{phase["mid"]}"]'
    model = phase.get('diameterModel')
    d_model = model if model is not None else 'constant'
    if model is not None:
        db.setValue(xpath + '/diameterModel', d_model)
    if phase.get('diameter') is not None:
        if d_model == 'isothermal':   # the diameter field carries d0
            _set_or_add(db, xpath, 'isothermalD0', phase['diameter'])
        elif d_model == 'velocityGroup':   # the sizeGroups dSph list
            _set_or_add(db, xpath, 'sizeGroups', phase['diameter'])
        else:
            db.setValue(xpath + '/diameter', phase['diameter'])
    if phase.get('residualAlpha') is not None:
        db.setValue(xpath + '/residualAlpha', phase['residualAlpha'])
    # FF-0112: a disabled turbulence combo (kinetic theory) keeps the stored model
    if phase.get('momentumTransportModel') is not None:
        _set_or_add(db, xpath, 'momentumTransportModel', phase['momentumTransportModel'])
    if phase.get('prt') is not None:
        _set_or_add(db, xpath, 'thermoTransportPrt', phase['prt'].strip())
    if phase.get('stationary') is not None:   # GG-306..308, GG-342..345
        _set_or_remove(db, xpath, 'stationaryPhase', 'true' if phase['stationary'] else '')
    if phase.get('alphaMax') is not None:   # GG-790
        _set_or_remove(db, xpath, 'alphaMax', phase['alphaMax'].strip())


def _write_heat(db, base, row):
    """A heat-transfer pair row (constant/heatTransfer)."""
    xpath = (base + f'/eulerEuler/pairs/pair[continuous="{row["continuous"]}"]'
                    f'[dispersed="{row["dispersed"]}"]')
    # a pair authored outside the dispersed-in-primary set is seeded without
    # the heat elements
    for tag in ('heatTransferModel', 'heatTransferResidualAlpha'):
        if not db.exists(xpath + '/' + tag):
            db.addElementFromString(xpath, f'<{tag} {NS}/>')
    db.setValue(xpath + '/heatTransferModel', row['model'])
    db.setValue(xpath + '/heatTransferResidualAlpha', (row.get('residualAlpha') or '').strip())
    both = bool(row.get('bothWays'))
    if both or db.exists(xpath + '/heatTransferBothWays'):
        _set_or_add(db, xpath, 'heatTransferBothWays', 'true' if both else 'false')
    _set_or_remove(db, xpath, 'heatPerSide', 'true' if row.get('perSide') else '')   # GG-729
    for name, text in _pairs(row.get('coeffs')):   # FA-A19-2
        _set_or_remove(db, xpath, 'heatTransfer_' + name, (text or '').strip())


def _write_frames(db, base, frames, removed):
    """FA-RL7-7: the heat-frame models per pair and the region switches."""
    euler = base + '/eulerEuler'
    if not db.exists(euler):
        return
    for row in frames.get('rows') or ():
        if (str(row['continuous']), str(row['dispersed'])) in removed:
            continue
        xp = euler + f'/pairs/pair[continuous="{row["continuous"]}"][dispersed="{row["dispersed"]}"]'
        if not db.exists(xp):
            continue
        model = row.get('ownModel')
        _set_or_remove(db, xp, 'heatOwnFrameModel', '' if model == 'spherical' else model)
        _set_or_remove(db, xp, 'heatOwnFrameFactor',
                       (row.get('factor') or '').strip() if model == 'nonSpherical' else '')
        _set_or_remove(db, xp, 'heatCorrelationModel', row.get('correlation') or '')
        _set_or_remove(db, xp, 'heatAlsoDispersedIn', ' '.join((row.get('also') or '').split()))
        _set_or_remove(db, xp, 'heatTree', (row.get('tree') or '').strip())
    region = frames.get('region') or {}
    for tag, default in RL7_REGION:
        if tag in region:
            checked = bool(region[tag])
            _set_or_remove(db, euler, tag, '' if checked == default else ('true' if checked else 'false'))


def _write_euler(db, base, euler, primary, secondaries):
    _write_blending(db, base, euler['blending'], primary, secondaries)
    removed = {(str(c), str(d)) for c, d in euler.get('removedPairs') or ()}
    for c_mid, d_mid in sorted(removed):   # LWB-093: never a primary pair
        if c_mid == str(primary):
            continue
        xp = base + f'/eulerEuler/pairs/pair[continuous="{c_mid}"][dispersed="{d_mid}"]'
        if db.exists(xp):
            db.removeElement(xp)
    if euler.get('primary') is not None:
        _write_primary(db, base + '/eulerEuler', euler['primary'])
    for phase in euler.get('phases') or ():
        _write_phase(db, base, primary, phase)
    for row in euler.get('heat') or ():
        if (str(row['continuous']), str(row['dispersed'])) not in removed:
            _write_heat(db, base, row)
    return removed


def _write_surface(db, rname, row):
    from foamflow.base.base import BatchableNumber, Function1ScalarRow
    from foamflow.base.constants import Function1Type
    from foamflow.coredb.surface_tension_db import SurfaceTensionDB
    mid1, mid2 = row['mid1'], row['mid2']
    SurfaceTensionDB.setModel(db, rname, mid1, mid2, row['model'])
    SurfaceTensionDB.setConstant(db, rname, mid1, mid2, row['constant'])
    SurfaceTensionDB.setLiquidPhase(db, rname, mid1, mid2, row['liquid'] if row.get('liquid') not in (None, '') else _missing_surface_liquid(row))  # T8-S5 A2
    fn = SurfaceTensionDB.getTemperatureDependent(rname, mid1, mid2, db)
    data = row.get('function')
    if data is not None:   # what Function1ScalarWidget.updateData sets on the stored function
        fn.type = Function1Type(data['type'])
        if fn.type == Function1Type.CONSTANT:
            fn.constant = BatchableNumber(data.get('constant') or '', data.get('default'))
        elif fn.type in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
            fn.coefficients = data.get('coefficients') or {}
        else:
            fn.table = [Function1ScalarRow(t=t, v=v) for t, v in data.get('table') or []]
    SurfaceTensionDB.setTemperatureDependent(db, rname, mid1, mid2, fn)


def _write_cavitation(db, rname, cav):
    from foamflow.coredb.region_db import RegionDB
    xfer = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
    cav_base = xfer + '/cavitation'
    if not db.exists(cav_base + '/model'):
        return
    model = cav['model']
    db.setValue(cav_base + '/model', model)
    db.setValue(cav_base + '/vaporizationPressure', cav['pSat'])
    if cav.get('liquid'):
        db.setValue(xfer + '/from', cav['liquid'])
    if cav.get('vapour'):
        db.setValue(xfer + '/to', cav['vapour'])
    for name, val in _pairs(cav.get('coeffs')):   # schema children exist with defaults
        if db.exists(f'{cav_base}/{model}/{name}'):
            db.setValue(f'{cav_base}/{model}/{name}', val)


def _write_interactions(db, values, rname):
    """_writeInteractionFields and its FA-RL7-7 tail."""
    from foamflow.coredb.region_db import RegionDB
    selected = values['model']
    if db.getRegions():
        primary, secondaries = _phase_mids(db, rname)
        RegionDB.ensurePhaseInteractionModels(db, rname, primary, secondaries)
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels'
        removed = set()
        if selected == 'driftFlux' and values.get('drift') is not None:
            _write_drift(db, base, values['drift'])
        elif selected == 'eulerEuler' and values.get('euler') is not None:
            removed = _write_euler(db, base, values['euler'], primary, secondaries)
        for row in values.get('surfaces') or ():
            _write_surface(db, rname, row)
        if values.get('cavitation') is not None:
            _write_cavitation(db, rname, values['cavitation'])
    if selected == 'eulerEuler' and values.get('euler') is not None:
        euler = values['euler']
        removed = {(str(c), str(d)) for c, d in euler.get('removedPairs') or ()}
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels'
        _write_frames(db, base, euler.get('frames') or {}, removed)


# ---------------------------------------------------------------------------- operations
def save(values: dict) -> dict:
    """The dialog's OK: the checked leaves, then the interactions, the relocated
    fvModel groups and the compressible switch, in one transaction. A leaf the
    store refuses names its label (``input_error``) and nothing is written."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import MultiphaseModel
    from ..session import session
    values = check_values(values)
    db = coredb.CoreDB()
    rname = _region(db, values.get('region'))
    writer = _writer(db, values, rname)
    if writer.write() > 0:
        message = writer.firstError().toMessage()
        _refuse('values', message, 'schema_refused', reason='input_error')
    _write_interactions(db, values, rname)
    editors = []
    for call in values.get('editors') or ():
        editors.append(session().call(call['op'], call.get('params') or {}))
    selected, family = values['model'], values['family']
    compressible = (selected in (MultiphaseModel.COMPRESSIBLE_VOF.value, MultiphaseModel.EULER_EULER.value)
                    or family in ('compressibleVoF', 'compressibleMultiphaseVoF'))
    if compressible and len(db.getRegions()) < 2:   # MRMP: multi-region = the region's family decides
        db.setValue('/general/flowType', 'compressible')
        db.setValue('/models/energyModels', 'on')
    return {'model': selected, 'family': family, 'region': rname, 'compressible': compressible,
            'editors': editors}


def add_pair(continuous: str, dispersed: str, region: str = None) -> dict:
    """Add Pair (GG-659): a pair whose continuous phase may be any phase,
    SchillerNaumann drag only; region_db backfills the structural fields.
    An existing pair is left as stored."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    if not continuous or not dispersed or str(continuous) == str(dispersed):
        _refuse('dispersed', 'two different phases are required')
    db = coredb.CoreDB()
    rname = _region(db, region)
    # FF-0868: the pair names phases by material id; anything else was put into the XPath and the XML unchecked
    primary, secondaries = _phase_mids(db, rname)
    phases = {str(m) for m in [primary, *secondaries] if m}
    for key, mid in (('continuous', continuous), ('dispersed', dispersed)):
        if str(mid) not in phases:
            _refuse(key, f'{mid!r} is not a phase of this region; give one of the phase material ids '
                         f'{sorted(phases)}')
    base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
    xp = base + f'/pair[continuous="{continuous}"][dispersed="{dispersed}"]'
    if db.exists(xp):
        return {'added': False}
    db.addElementFromString(base, (
        f'<pair {NS}>'
        f'<continuous>{continuous}</continuous><dispersed>{dispersed}</dispersed>'
        '<dragModel>SchillerNaumann</dragModel><dragResidualRe>1e-3</dragResidualRe>'
        '<liftModel>none</liftModel><virtualMassModel>none</virtualMassModel>'
        '</pair>'))
    return {'added': True}


def ensure_interactions(region: str = None) -> dict:
    """FA-A56-3: the backfill of the region's phase-interaction elements the
    dialog runs before it reads the pair and heat tables."""
    from foamflow.coredb import coredb
    from foamflow.coredb.region_db import RegionDB
    db = coredb.CoreDB()
    rname = _region(db, region)
    primary, secondaries = _phase_mids(db, rname)
    RegionDB.ensurePhaseInteractionModels(db, rname, primary, secondaries)
    return {'region': rname}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/multiphase_dialog.py MultiphaseModelDialog.'
    region = Param('region', 'string', required=False, nullable=True,
                   description='the region (left out: the first region, as the dialog)')
    return [
        Operation('models.multiphase.save', 'models', save,
                  (Param('values', 'object', description=VALUES_DOC),),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description='{model, family, region, compressible, editors}: the OK in one transaction (a leaf '
                              'the store refuses is input_error and nothing is written)',
                  writes=True, transaction='command', source=src + 'accept'),
        Operation('models.multiphase.add_pair', 'models', add_pair,
                  (Param('continuous', 'string', description='the continuous phase mid'),
                   Param('dispersed', 'string', description='the dispersed phase mid'), region),
                  result='object', errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description='{added}: a new Euler-Euler pair (SchillerNaumann drag); an existing pair is kept',
                  writes=True, transaction='command', source=src + '_onAddPair'),
        Operation('models.multiphase.ensure_interactions', 'models', ensure_interactions, (region,),
                  result='object', errors=('not_found', 'no_case', 'persistence_failed'),
                  description='{region}: the phase-interaction elements the phases need, backfilled',
                  writes=True, transaction='command', source=src + '_loadPairTable/_loadHeatTable'),
    ]


# local API review G-S1: a part of ``values`` that lacks a key its writer reads (pbe without
# 'name', a phase row without 'mid', ...) is the caller's input, not a failed write:
# validation_failed naming the key (it left as persistence_failed / KeyError), and
# a part of the wrong JSON type is wrong_type. Nothing is written either way.
_save_key_errors_persist = save


def save(values: dict) -> dict:  # noqa: F811
    try:
        return _save_key_errors_persist(values)
    except KeyError as ex:
        key = ex.args[0] if ex.args else ''
        message = f'values: the key {key!r} is required in the part that holds it (see VALUES_DOC)'
        raise ValidationFailed(message, errors=[FieldError(f'values.{key}', 'missing', message)]) from ex
    except TypeError as ex:
        message = f'values: a part has the wrong JSON type ({ex}); see VALUES_DOC'
        raise ValidationFailed(message, errors=[FieldError('values', 'wrong_type', message)]) from ex


save.__wrapped__ = _save_key_errors_persist


# T8-S2 / D8: a multiphase model is refused while radiation is on. The Radiation
# page refuses radiation on a multiphase case (models_radiation/radiation.py);
# this is the other order, which used to leave the "G.*" solver in fvSolution
# with no 0/G, no radiationProperties and no radiation fvModel -- a run without
# radiation that nothing reported. OpenFOAM 13 builds the radiation fvModel from
# the region's single "physicalProperties" thermo (radiation.C:64), which the
# multiphase modules do not register. End-of-file override (FF-H712).
_save_before_radiation_rule = save


def save(values: dict) -> dict:  # noqa: F811
    from foamflow.coredb.models_db import ModelsDB, RadiationModel
    if isinstance(values, dict) and values.get('model', 'off') != 'off':
        try:
            radiation_on = ModelsDB.getRadiationModel() != RadiationModel.OFF
        except (LookupError, ValueError, TypeError):
            radiation_on = False
        if radiation_on:
            from ..errors import PreconditionFailed
            from foamflow.services.setup_api.rules import RADIATION_MULTIPHASE_MESSAGE
            raise PreconditionFailed('a multiphase model is not available while radiation is on: '
                                     + RADIATION_MULTIPHASE_MESSAGE, reason='radiation_on')
    return _save_before_radiation_rule(values)


save.__wrapped__ = _save_before_radiation_rule


# T8-S2 (owner decision 2026-11-23): a multiphase save that leaves a compressible VoF
# module with Energy off is refused with the module's reason, in the same transaction
# (the save itself turns Energy on when it picks a compressible family).
_save_before_energy_off_rule = save


def save(values: dict) -> dict:  # noqa: F811
    from .energy import energy_off_state, refuse_created_energy_off_state
    before = energy_off_state()
    out = _save_before_energy_off_rule(values)
    refuse_created_energy_off_state(before, 'this multiphase model')
    return out


save.__wrapped__ = _save_before_energy_off_rule


# T8-S4 (M1-M5): the multiphase combinations OpenFOAM 13 cannot run (multiphase_rules).
# - The family sets the flow type both ways: a compressible family already switched the
#   flow to compressible with energy on; an incompressible family (incompressibleVoF,
#   incompressibleMultiphaseVoF, incompressibleDriftFlux) now switches it to incompressible
#   with energy off, since its v13 module solves no energy and reads no thermo (M3a, M5).
# - A save that would introduce cavitation where v13 has no cavitation fvModel (drift flux,
#   VoF with 3+ phases: M1), drift flux with 3+ phases (M3b), a liquidProperties sigma
#   without a liquidThermo liquid (M2), or a pair sigma of 0 under a model that divides by
#   it (M4) is refused with the reason and what makes it accepted; nothing is written.
_save_before_rules = save


def save(values: dict) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    from . import multiphase_rules as rules
    db = coredb.CoreDB()
    before = rules.region_refusals(db) if db.getRegions() else []
    result = _save_before_rules(values)
    if (values.get('family') in rules.INCOMPRESSIBLE_FAMILIES and not result.get('compressible')
            and len(db.getRegions()) < 2):   # MRMP: never switch a multi-region case's flow / energy
        db.setValue('/general/flowType', 'incompressible')
        db.setValue('/models/energyModels', 'off')
    rules.refuse_new(before, rules.region_refusals(db) if db.getRegions() else [])
    return result


save.__wrapped__ = _save_before_rules


# ---- T8-S5 A2 (2026-11-23): a surfaces row without `liquid` names the field --------------------------
# The row's liquid phase was written as None and the store refused it, so the op answered
# persistence_failed with an xpath. The row documents `liquid` (module docstring), so a missing one is a
# validation refusal that names it. Appended so no cited line moves; the write path is unchanged.
def _missing_surface_liquid(row):
    field = 'values.surfaces[].liquid'
    message = (f"surface tension row {row.get('mid1')}/{row.get('mid2')}: 'liquid' is required "
               f"(the material id of the liquid phase of the pair, {row.get('mid1')} or {row.get('mid2')})")
    raise ValidationFailed(message, errors=[FieldError(field, 'missing', message)])


# T8-S6 follow-up: refuse at the point of choice. Species on, then a switch to an incompressible VoF
# family (incompressibleVoF, incompressibleMultiphaseVoF, incompressibleDriftFlux) wrote a case v13 cannot
# run (no species or mixture in those modules); Generate refuses it too (setup_api.rules
# models.species.module).
_save_before_species_refusal = save


def species_family_refusal(values) -> str:
    """Why ``values`` (the dialog's OK) is refused while species are on ('' when it is not)."""
    from foamflow.coredb.models_db import ModelsDB
    from .v13_species_support import species_reason  # T9-P: the v13 support table decides (species:on)
    family = (values or {}).get('family') if isinstance(values, dict) else None
    why = species_reason(family) if family and (values.get('model') or 'off') != 'off' else ''
    if not why:
        return ''
    try:
        if not ModelsDB.isSpeciesModelOn():
            return ''
    except LookupError:
        return ''
    return (f'{family} is not offered while species are on: {why} Accepted with the species workflow off '
            f'(Species & Combustion), or with a family the table accepts species in.')



def save(values: dict) -> dict:  # noqa: F811
    why = species_family_refusal(values)
    if why:
        _refuse('family', why, 'not_applicable')
    return _save_before_species_refusal(values)


save.__wrapped__ = _save_key_errors_persist


# T8-M (merge of S2 and S4): S2's energy-off check ran inside S4's family rule, so a switch to an
# incompressible family from a compressible, energy-off store was judged on the transient state (family
# written, flow still compressible, so compressibleVoF) before S4 set the flow incompressible, and was
# refused. The check now runs on the state S4 leaves: S4 wraps the chain below S2's check, and S2's check
# wraps S4. Both rules and the species refusal (outermost) are unchanged.
_save_s4_rules = _save_before_species_refusal


def _save_below_energy_check(values: dict) -> dict:
    return _save_before_energy_off_rule(values)   # looked up per call, as the other links are


_save_before_rules = _save_below_energy_check


def _save_energy_off_after_family(values: dict) -> dict:
    from .energy import energy_off_state, refuse_created_energy_off_state
    before = energy_off_state()
    out = _save_s4_rules(values)
    refuse_created_energy_off_state(before, 'this multiphase model')
    return out


_save_before_species_refusal = _save_energy_off_after_family


# ---- T9-P2b (owner, 2026-11-24): the per-phase Phase type of an Euler-Euler phase ------------------------
# euler.primary.phaseType and euler.phases[].phaseType: '' = automatic (the writer's rule before this control),
# or one of the seven OpenFOAM 13 types (phaseModels.C:51-247; the legacy alias multiComponentPhaseModel,
# phaseModels.C:191-199, is refused). Stored on eulerEuler/primaryPhaseType and on the phase's pair with the
# primary (phaseType); a stationary type also sets the pair's stationaryPhase element the other writers read,
# a moving one clears it. A choice OpenFOAM 13 cannot build is refused in the same transaction with the reason
# and what is accepted (euler_phase_type.py). Appended so no cited line moves.
VALUES_DOC = VALUES_DOC.replace('primary {diameterModel, ', 'primary {phaseType, diameterModel, ').replace(
    'phases [{mid, diameterModel, ', 'phases [{mid, phaseType, diameterModel, ')
_write_primary_before_t9_p2b = _write_primary
_write_phase_before_t9_p2b = _write_phase


def _write_primary(db, euler, prim):  # noqa: F811
    _write_primary_before_t9_p2b(db, euler, prim)
    if prim.get('phaseType') is not None:
        _set_or_remove(db, euler, 'primaryPhaseType', (prim['phaseType'] or '').strip())


def _write_phase(db, base, primary, phase):  # noqa: F811
    from foamflow.openfoam.constant.euler_phase_type import STATIONARY
    _write_phase_before_t9_p2b(db, base, primary, phase)
    chosen = phase.get('phaseType')
    if chosen is None:
        return
    chosen = (chosen or '').strip()
    xpath = base + f'/eulerEuler/pairs/pair[continuous="{primary}"][dispersed="{phase["mid"]}"]'
    _set_or_remove(db, xpath, 'phaseType', chosen)
    if chosen:
        _set_or_remove(db, xpath, 'stationaryPhase', 'true' if chosen in STATIONARY else '')


def _phase_type_value_refusal(values):
    from .euler_phase_type import value_refusal
    from foamflow.openfoam.constant.euler_phase_type import STATIONARY
    euler = values.get('euler') if isinstance(values, dict) else None
    if not isinstance(euler, dict):
        return
    prim = euler.get('primary')
    if isinstance(prim, dict):
        why = value_refusal(prim.get('phaseType'))
        if why:
            _refuse('values.euler.primary.phaseType', why)
    for phase in euler.get('phases') or ():
        if not isinstance(phase, dict):
            continue
        chosen = phase.get('phaseType')
        why = value_refusal(chosen)
        if why:
            _refuse('values.euler.phases[].phaseType', why)
        stationary = phase.get('stationary')
        if chosen and stationary is not None and bool(stationary) != (chosen in STATIONARY):
            _refuse('values.euler.phases[].phaseType',
                    f'phase {phase.get("mid")}: the Phase type {chosen} is '
                    f'{"" if chosen in STATIONARY else "not "}stationary and the Stationary box says '
                    f'{"yes" if stationary else "no"}. Accepted with: the box and the type agreeing (a stationary '
                    f'type with the box ticked), or the automatic type, which follows the box.')


_save_before_phase_type = save


def save(values: dict) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    from . import multiphase_rules as rules
    from .euler_phase_type import region_refusals
    _phase_type_value_refusal(values)
    db = coredb.CoreDB()
    before = region_refusals(db) if db.getRegions() else []
    result = _save_before_phase_type(values)
    rules.refuse_new(before, region_refusals(db) if db.getRegions() else [])
    return result


save.__wrapped__ = _save_before_phase_type


# T9-O2 (step O): models.multiphase.save refuses at save what the writers of phaseProperties, the interfacial transfers and the phase transport refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.multiphase.save', 'U-O2-PHASE-THERMO-TRANSPORT', 'U-O2-BLENDING-SCOPE',
                 'U-O2-PHASE-PROPERTIES-EULER')(save)


# ---- MRMP / FF-0841 (lane C): the region is required in a multi-region case ---------------------------
# The multiphase model is stored per region (regions/region/multiphase). foamMultiRun builds every region
# from its own module (OpenFOAM-13 regionSolvers.C:122-158), so in a multi-region case the op must know
# which region it edits: ``region`` left out there is refused (missing / required) instead of editing the
# first region in silence. A single-region case keeps its one region ('') as the default. A region that
# is not a fluid region (solid, film) runs no multiphase module: a model other than off is refused there.
# Appended so no cited line moves.
def _region(db, requested=None) -> str:  # noqa: F811
    regions = db.getRegions()
    if requested is not None:
        if requested not in regions:
            raise NotFound(f'no region {requested!r}', field='region')
        return requested
    if len(regions) > 1:
        message = ('region: required in a multi-region case (one of ' + ', '.join(repr(r) for r in regions)
                   + '); every region carries its own multiphase model')
        raise ValidationFailed(message, errors=[FieldError('region', 'missing', message, reason='required')])
    return regions[0] if regions else ''


def _fluid_region_refusal(db, rname, model) -> str:
    """'' or why ``model`` cannot be stored on ``rname`` (a solid or film region runs no multiphase module)."""
    if (model or 'off') == 'off' or len(db.getRegions()) < 2:
        return ''
    from foamflow.coredb.region_solver_rule import ROLE_FLUID, region_role
    role = region_role(rname, db)
    if role == ROLE_FLUID:
        return ''
    return (f'region {rname!r} is a {role} region: it runs the {role} module, which has no phases. A multiphase '
            f'model is accepted in a fluid region only; choose a fluid region, or Off for this one.')


_save_before_region_rule = save


def save(values: dict) -> dict:  # noqa: F811
    from foamflow.coredb import coredb
    if isinstance(values, dict):
        db = coredb.CoreDB()
        rname = _region(db, values.get('region'))
        why = _fluid_region_refusal(db, rname, values.get('model'))
        if why:
            raise ValidationFailed(why, errors=[FieldError('region', 'not_applicable', why)])
    return _save_before_region_rule(values)


save.__wrapped__ = _save_before_region_rule


# ---- FF-0879 (MRMP lane Z): a drift-flux mixture viscosity with a blank or partial coefficient set ----------
# OpenFOAM 13 reads every coefficient of plastic / BinghamPlastic / HerschelBulkley / Quemada with no default
# (mixtureViscosityModel.H:120-122), so the OK is refused in the same transaction with the missing keys and the
# v13 file (drift_flux.mixture_viscosity_refusal, the rule Generate asks too); nothing is written.
# Appended so no cited line moves.
_save_before_ff0879 = save


def save(values: dict) -> dict:  # noqa: F811
    out = _save_before_ff0879(values)
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.v13.adapters.drift_flux import mixture_viscosity_refusal
    rname = out.get('region', '') if isinstance(out, dict) else ''
    if RegionDB.isDriftFluxRegion(rname):
        why = mixture_viscosity_refusal(rname)
        if why:
            raise ValidationFailed(why, errors=[FieldError('values.drift.mixtureViscosityCoeffs', 'missing', why)])
    return out


save.__wrapped__ = _save_before_ff0879


# ---- AB1.C2-FIX L13 (NEW-L13-4, one code path for person and API): a blank continuous-phase Sct --------------
# The Multiphase dialog refused FickianEddyDiffusivity / nonUnityLewisEddyDiffusivity on the continuous phase
# with no Sct, but the operation wrote it (v13 then fails reading Sct: FickianEddyDiffusivity.C:52,
# nonUnityLewisEddyDiffusivity.C:58, no default). The operation now refuses with the same
# phase_transport_options.sctRefusal text the dialog shows, before anything is written. The rule reads the
# primary transport this save sends over the stored one, so a save that clears only Sct is refused too.
# Appended so no cited line moves.
def primary_sct_refusal(values) -> str:
    """The sctRefusal line for the continuous phase this save would leave, '' when none."""
    from foamflow.coredb import coredb
    from foamflow.openfoam.constant.phase_transport_options import eulerBase, primaryKey, sctRefusal
    euler = values.get('euler') if isinstance(values, dict) else None
    prim = euler.get('primary') if isinstance(euler, dict) else None
    if not isinstance(prim, dict) or prim.get('transport') is None:
        return ''
    given = {str(k): ('' if v is None else str(v)) for k, v in _pairs(prim.get('transport'))}
    db = coredb.CoreDB()
    base = eulerBase(_region(db, values.get('region')))

    def effective(key):
        if key in given:
            return given[key].strip()
        xp = base + '/' + primaryKey(key)
        return (db.getValue(xp) or '').strip() if db.exists(xp) else ''

    return sctRefusal(effective('thermoTransportTurbulentModel'), effective('thermoTransportSct'),
                      'continuous phase')


# The rule sits in check_values, the first step of the base save (before its writer), so the outer save chain
# and its pins stay as they are and the refusal still comes before anything is written.
_check_values_before_l13_primary_sct = check_values


def check_values(values) -> dict:  # noqa: F811
    _check_values_before_l13_primary_sct(values)     # returns `values` itself; the identity return below
    why = primary_sct_refusal(values)                 # keeps the params-bag deriver's op hop (_returns_param)
    if why:
        raise ValidationFailed(why, errors=[FieldError('values.euler.primary.transport.thermoTransportSct',
                                                       'missing', why)])
    return values


check_values.__wrapped__ = _check_values_before_l13_primary_sct


# ---- AB1.C2-FIX round 2 F2 ----------------------------------------------------------------------------------------
# NEW-L9-3 (owner yes 2026-12-06): Fourier / eddyDiffusivity are not offered on a multicomponent continuous phase
# (OpenFOAM 13 stops on them in the species equation; phase_transport_options.multicomponentRefusal). The OK, which
# saves the continuous phase's transport, refuses the model it leaves there -- sent now or already stored -- once
# this save's Phase type is in the store, with the reason and what is accepted; the command transaction keeps
# nothing. A dispersed phase's transport is the pair OK's (models.euler_pair.save); a save that makes a dispersed
# phase multicomponent under a stored Fourier is refused by U-O2-PHASE-THERMO-TRANSPORT (the writer's own text).
#
# Item 2 / C040 (owner 2026-12-06): a reactingPhaseModel phase with no combustion model is accepted (L1, 8e7fcc5c);
# the result now carries the notice the dialog shows: notices.no_combustion, one line per such phase
# (euler_phase_type.region_no_combustion_notices; v13 combustionModel::New selects noCombustion,
# combustionModelNew.C:50-61). Appended so no cited line moves.
def primary_multicomponent_transport_refusal(rname) -> tuple:
    """(field, text) for the continuous phase's stored transport model that stops v13 on it; ('', '') when none."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant.phase_transport_options import (multicomponentRefusal, phaseIsMulticomponent,
                                                                    phaseOption)
    primary = RegionDB.getMaterial(rname)
    for key in ('thermoTransportLaminarModel', 'thermoTransportTurbulentModel'):
        model = phaseOption(rname, primary, key)
        if multicomponentRefusal(model) and phaseIsMulticomponent(rname, primary):
            return (f'values.euler.primary.transport.{key}',
                    multicomponentRefusal(model, MaterialDB.getOpenfoamName(primary)))
    return '', ''


_save_before_c2f2_f2 = save


def save(values: dict) -> dict:  # noqa: F811
    out = _save_before_c2f2_f2(values)
    if not isinstance(out, dict) or out.get('model') != 'eulerEuler':
        return out
    rname = out.get('region', '')
    field, why = primary_multicomponent_transport_refusal(rname)
    if why:
        raise ValidationFailed(why, errors=[FieldError(field, 'not_applicable', why, reason='multicomponent_phase')],
                               reason='multicomponent_transport')
    from foamflow.coredb import coredb
    from .euler_phase_type import region_no_combustion_notices
    notes = region_no_combustion_notices(coredb.CoreDB(), rname)
    if notes:
        out = {**out, 'notices': {**(out.get('notices') or {}), 'no_combustion': notes}}
    return out


save.__wrapped__ = _save_before_c2f2_f2


# GW.7 PF-34: the population balance's solver controls (fvSolution, the block named like the balance). v13 reads
# nCorrectors and tolerance with no default (populationBalanceModel.C:1362-1368), scale (default true,
# velocityGroup.C:232) and solveOnFinalIterOnly (default false, populationBalanceModelI.H:86). A key left out keeps
# what is stored; a leaf is added only for a value other than the start value.
def _pbe_solver_text(key, value) -> str:
    field = f'values.pbe.{key}'
    if key in ('scale', 'solveOnFinalIterOnly'):
        if not isinstance(value, bool):
            _refuse(field, f'{key} must be true or false.', 'wrong_type')
        return 'true' if value else 'false'
    text = '' if isinstance(value, bool) else str(value).strip()
    if key == 'nCorrectors':
        if not text.isdigit():
            _refuse(field, 'Population balance: Correctors must be a whole number, 0 or more.', 'not_an_integer')
        return text
    import math
    try:
        ok = math.isfinite(float(text))
    except ValueError:
        ok = False
    if not ok:
        _refuse(field, 'Population balance: Tolerance must be a number.', 'not_a_number')
    return text


def _pbe_solver_leaves(db, writer, pbe_xpath, pbe):
    from foamflow.openfoam.system.fv_solution import PBE_SOLVER_DEFAULTS
    for key, default in PBE_SOLVER_DEFAULTS.items():
        if key not in pbe:
            continue
        text = _pbe_solver_text(key, pbe[key])
        if db.exists(f'{pbe_xpath}/{key}'):
            writer.append(f'{pbe_xpath}/{key}', text, f'Population Balance {key}')
        elif text != default:
            writer.addElement(pbe_xpath, f'<{key} {NS}>{text}</{key}>')
