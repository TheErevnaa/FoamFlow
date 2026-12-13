#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.commands.inputs import _steps
from foamflow.commands.numerics import scheme_rules as rules
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.numerical_db import NumericalDB

from foamflow.view.solution.panel_fit import autoSizeColumns

class SchemeOverridesDialog(QDialog):
    _families = {
        'div': 'div',
        'grad': 'grad',
        'laplacian': 'laplacian',
        'snGrad': 'snGrad',
        'interpolation': 'interpolation',
        'ddt': 'ddt',
        'd2dt2': 'd2dt2',  # GG-100: solidDisplacement / denseParticle d2dt2Schemes
        'wallDist': 'wallDist',  # GG-202: correctWalls / nRequired
        'fluxRequired': 'fluxRequired',  # BFS-085: fluxRequired { default no; p; }
    }
    # Per-family scheme suggestions. The combos stay editable, so these are a
    # shortlist of what the OpenFOAM 13 tutorials actually use, not a limit.
    _familySchemes = {
        'snGrad': [
            'corrected',
            'uncorrected',
            'orthogonal',
            'limited corrected 0.33',
            'limited corrected 0.5',
            'limited 0.5',
            # BFS-095: snGradSchemes/{faceCorrected,linearFit,quadraticFit,CentredFit}
            'faceCorrected',
            'linearFit 1',
            'quadraticFit 1',
        ],
        'interpolation': [
            'linear',
            'pointLinear',
            'midPoint',
            # BFS-094: schemes/{harmonic,reverseLinear,localMax,localMin,downwind}
            'harmonic',
            'reverseLinear',
            'downwind',
            'localMax',
            'localMin',
            'cubic',
        ],
        'ddt': [
            'Euler',
            'backward',
            'CrankNicolson 0.9',
            'steadyState',
            'localEuler',
            # BFS-091: Function1 coefficient used by the wave tutorials
            # (incompressibleVoF/wave/system/fvSchemes:19-25)
            'CrankNicolson ocCoeff { type scale; scale linearRamp; duration 1.0; value 0.9; }',
            # BFS-092: CoEulerDdtScheme.H, SLTSDdtScheme.H, bounded wrappers
            'CoEuler phi rho 0.5',
            'SLTS phi rho 0.5',
            'bounded Euler',
            'bounded backward',
            'bounded CrankNicolson 0.9',
        ],
        'd2dt2': [
            'Euler',
            'steadyState',
        ],
        'wallDist': [
            'meshWave',
            'Poisson',
            'true',
            'false',
            'advectionDiffusion',  # BFS-096: patchDistMethods/advectionDiffusion (v13 has no 'exact')
        ],
        # BFS-085: the scheme column is `no`/`yes` for `default`; a field name in
        # the Term column with the Scheme left empty writes a bare word (`p ;`).
        'fluxRequired': [
            'no',
            'yes',
            '',
        ],
    }
    _keys = {
        'div': [
            'default',
            'div(phi,U)',
            'div(rhoPhi,U)',
            'div(phi,h)',
            'div(phi,e)',
            'div(phi,K)',
            'div(phi,k)',
            'div(phi,epsilon)',
            'div(phi,omega)',
            'div(phi,scalar)',
            'div(phi,age)',
            'div(phi,alpha)',
        ],
        'grad': [
            'default',
            'momentumReconGrad',
            'energyReconGrad',
            'turbulenceReconGrad',
            'grad(U)',
            'grad(p)',
            'grad(p_rgh)',
            'limitedGrad',  # BFS-087: named gradient scheme used by `linearUpwind limitedGrad`
            'unlimited',
        ],
        'laplacian': [
            'default',
            'laplacian(nuEff,U)',
            'laplacian(alphaEff,h)',
            'laplacian(alphaEff,e)',
            'laplacian(rAU,p)',
            'laplacian(rAU,p_rgh)',
        ],
        # These three carry a single 'default' in practice; the combo stays
        # editable so a per-term entry can still be typed.
        'snGrad': [
            'default',
        ],
        'interpolation': [
            'default',
            'interpolate(U)',
            'interpolate(HbyA)',
        ],
        'ddt': [
            'default',
            'ddt(U)',
            'ddt(alpha)',
        ],
        'd2dt2': [
            'default',
        ],
        'wallDist': [
            'method',
            # FA-A73-4: no correctWalls; meshWavePatchDistMethod.C:54-55 reads
            # nCorrectors and minFaceFraction only.
            'nRequired',
        ],
        'fluxRequired': [
            'default',
            'p',
            'p_rgh',
        ],
    }
    _schemes = [
        'Gauss upwind',
        'Gauss linear',
        # 'Gauss linear corrected' and 'Gauss linear limited corrected 0.5' are laplacian forms: a div
        # entry reads only 'Gauss <interpolation>' and v13 ignores the rest (laplacian list only).
        'Gauss linearUpwind momentumReconGrad',
        'Gauss linearUpwind energyReconGrad',
        'Gauss linearUpwind turbulenceReconGrad',
        'Gauss limitedLinear 1',
        'Gauss vanLeer',
        'Gauss vanLeerV',
        'bounded Gauss upwind',
        'bounded Gauss vanLeer',
        'bounded Gauss vanLeerV',
        # cellLimited is a grad limiter (cellLimitedGrads.C:66-67), not a div scheme: grad list only.
        # BFS-086/088/089/090/094: v13 convection names the OpenFOAM 13 tutorials use
        # and the rest of the registered limited/blended family
        # (src/finiteVolume/interpolation/surfaceInterpolation/schemes/**).
        'Gauss linearUpwindV grad(U)',
        'bounded Gauss linearUpwindV grad(U)',
        'Gauss linearUpwind limitedGrad',
        'Gauss cellCoBlended 2 linearUpwind grad(U) 5 upwind',
        'Gauss interfaceCompression vanLeer 1',
        'Gauss PLIC interfaceCompression vanLeer 1',
        'Gauss PLICU interfaceCompression vanLeer 1',
        'Gauss MPLIC',
        'Gauss MPLICU',
        'Gauss noInterfaceCompression vanLeer',
        # FA-A73-13: the multivariate schemes read a {field scheme} table
        # (lockExchange fvSchemes:33-37); ".*" matches every field.
        'Gauss multivariateIndependent { ".*" upwind; }',
        'Gauss multivariateSelection { ".*" limitedLinear 1; }',
        'Gauss QUICK',
        'Gauss QUICKV',
        'Gauss SFCD',
        'Gauss MUSCL',
        'Gauss OSPRE',
        'Gauss UMIST',
        'Gauss SuperBee',
        'Gauss Minmod',
        'Gauss limitedCubic 1',
        'Gauss limitedLinear01 1',
        'Gauss downwind',
        'Gauss localMax',
        'Gauss localMin',
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Scheme Overrides'))   # GW.6 solution/10: like its sibling
        self.resize(760, 360)

        self.setObjectName('schemeOverridesDialog')

        self._table = QTableWidget(0, 3, self)
        self._table.setObjectName('schemeOverridesTable')
        self._table.setHorizontalHeaderLabels([
            self.tr('Family'),
            self.tr('Term'),
            self.tr('Scheme'),
        ])
        self._table.horizontalHeader().setStretchLastSection(True)
        _balanceSchemeColumns(self._table)   # UI-B-009 + GW.6 solution/10: Term stretches (module tail)

        addButton = QPushButton(self.tr('Add'), self)
        addButton.setObjectName('addSchemeOverride')
        removeButton = QPushButton(self.tr('Remove'), self)
        removeButton.setObjectName('removeSchemeOverride')
        addButton.clicked.connect(self._addEmptyRow)
        removeButton.clicked.connect(self._removeSelectedRows)

        actions = QHBoxLayout()
        actions.addWidget(addButton)
        actions.addWidget(removeButton)
        actions.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self._table)
        layout.addLayout(actions)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        db = coredb.CoreDB()
        for override in NumericalDB.iterSchemeOverrides(db):
            self._addRow(override['family'], override['key'], override['scheme'])

    def _addEmptyRow(self):
        self._addRow('div', '', '')

    def _addRow(self, family, key, scheme):
        row = self._table.rowCount()
        self._table.insertRow(row)

        familyCombo = QComboBox(self)
        # Row-indexed object names so a test/automation harness can drive the
        # table through the real controls rather than writing CoreDB directly.
        familyCombo.setObjectName(f'schemeOverrideFamily_{row}')
        for value, label in self._families.items():
            familyCombo.addItem(label, value)
        familyCombo.setCurrentIndex(max(0, familyCombo.findData(family)))
        familyCombo.currentIndexChanged.connect(
            lambda _idx, combo=familyCombo: self._refreshKeyCombo(self._rowOfFamilyCombo(combo)))
        self._table.setCellWidget(row, 0, familyCombo)

        keyCombo = QComboBox(self)
        keyCombo.setObjectName(f'schemeOverrideKey_{row}')
        keyCombo.setEditable(True)
        self._table.setCellWidget(row, 1, keyCombo)

        schemeCombo = QComboBox(self)
        schemeCombo.setObjectName(f'schemeOverrideScheme_{row}')
        schemeCombo.setEditable(True)
        self._table.setCellWidget(row, 2, schemeCombo)

        # Populate both combos from the family, then restore the stored text.
        self._refreshKeyCombo(row)
        keyCombo.setEditText(key)
        schemeCombo.setEditText(scheme)

    def _rowOfFamilyCombo(self, combo):
        """FA-A07-8: the row the combo sits in now (a row above may have been removed)."""
        for r in range(self._table.rowCount()):
            if self._table.cellWidget(r, 0) is combo:
                return r
        return -1

    def _refreshKeyCombo(self, row):
        familyCombo = self._table.cellWidget(row, 0)
        keyCombo = self._table.cellWidget(row, 1)
        schemeCombo = self._table.cellWidget(row, 2)
        if familyCombo is None or keyCombo is None:
            return
        family = familyCombo.currentData()

        current = keyCombo.currentText()
        keyCombo.clear()
        keyCombo.addItems(self._keys.get(family, []))
        keyCombo.setEditText(current)

        # snGrad/interpolation/ddt take a different vocabulary from the
        # div/grad/laplacian one -- offering 'Gauss upwind' as an snGrad scheme
        # would just invite an invalid entry.
        if schemeCombo is not None:
            currentScheme = schemeCombo.currentText()
            schemeCombo.clear()
            schemeCombo.addItems(self._familySchemes.get(family, self._schemes))
            schemeCombo.setEditText(currentScheme)

    def _removeSelectedRows(self):
        for row in sorted({index.row() for index in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)

    def accept(self):
        """OK. The table's rows go to numerics.scheme_overrides.set, run by the command session (VF1), which
        keeps, checks and stores them by scheme_rules: a row with no term is dropped, and so is a row with no
        scheme unless it is a bare word (BFS-085: `p ;` in fluxRequired; GAP-V01-81: cache bare words); the
        rows proposed are asked the two FF-0103 questions; then the old block goes and the new one is added.

        Rows keep their order, duplicates included; no kept row means the block is removed and none added.
        A refusal (the warning below) or a write error leaves the dialog open and the store as it was.
        """
        from foamflow.commands import CommandError, ValidationFailed
        from foamflow.commands.numerics import window_vf1 as route
        if not route.routed():          # no project open: there is no store to save to
            return
        # FF-0103. Asked with the rows this dialog is PROPOSING: they are not
        # in the database yet, and they are half of what v13 checks. The other
        # half is the sub-cycle count on the Numerical Conditions page, which
        # is why the message names both (the operation's unsupported_combination).
        try:
            route.call('numerics.scheme_overrides.set', {'rows': self._tableRows()})
        except ValidationFailed as e:
            if e.errors and e.errors[0].get('reason') == 'unsupported_combination':
                QMessageBox.warning(self, self.tr('Unsupported Combination'),
                                    e.errors[0]['message'])
                return
            # A store refusal comes back with the text the batch writer showed (window_vf1.writer_text).
            QMessageBox.critical(self, self.tr('Input Error'), route.writer_text(e))
            return
        except CommandError as e:
            QMessageBox.critical(self, self.tr('Input Error'), e.message)
            return
        super().accept()


    def _tableRows(self):
        """The table's rows as the dicts scheme_rules takes, in table order: the family the combo has
        chosen, and the term and scheme as the cells show them (the rules strip them and leave out the rows
        OK does not keep)."""
        return [{'family': self._table.cellWidget(row, 0).currentData(),
                 'key': self._table.cellWidget(row, 1).currentText(),
                 'scheme': self._table.cellWidget(row, 2).currentText()}
                for row in range(self._table.rowCount())]


# grad and laplacian rows once fell through to the div list, whose first entry
# (Gauss upwind) v13 cannot read in gradSchemes or laplacianSchemes: upwind
# interpolation needs a flux name, and a laplacian needs an snGrad. These are
# the v13 tutorials' own choices for each family.
SchemeOverridesDialog._familySchemes.update({
    'grad': [
        'Gauss linear',
        'cellLimited Gauss linear 1',
        'leastSquares',
        # BFS-087/093: gradSchemes/limitedGradSchemes/*, fourthGrad.
        'cellMDLimited Gauss linear 1',
        'faceLimited Gauss linear 1',
        'faceMDLimited Gauss linear 1',
        'cellLimited<cubic> 1.5 Gauss linear 1',
        'fourth',
    ],
    'laplacian': [
        'Gauss linear corrected',
        'Gauss linear uncorrected',
        'Gauss linear orthogonal',
        'Gauss linear limited corrected 0.33',
        'Gauss linear limited corrected 0.5',
    ],
})


# --- Step E, numerics (GAP-V01-15..66, GAP-V10-6..9) ------------------------
# The surfaceInterpolation scheme names OpenFOAM 13 registers, each with the
# keywords its constructor reads and ONLY for the field types it is registered
# for (src/finiteVolume/interpolation/surfaceInterpolation/{limitedSchemes,
# schemes,multivariateSchemes}). A div row is read through the flux constructor
# (gaussConvectionScheme), so a scheme there takes no flux name; an
# `interpolation` row is read through (mesh, Istream), so a scheme that reads
# a flux (every limited, upwind-fit, deferred, outlet/phaseStabilised scheme)
# takes `phi` right after its name.
#
# kind: any = registered for scalar, vector and the tensors; scalar / vector =
# registered for that type only (the `...01`, `limited...` forms are scalar,
# the `...V` forms and Phi are vector); multi = the multivariate table (the
# Yi_h / ft_b_ha_hau terms); euler = reads alpha.<phase>, multiphaseEuler only.
#   name, keywords after the name, kind, reads a flux in an interpolation row
_STEPE_SCHEMES = (
    ('Gamma', ' 1', 'any', True),            # GammaLimiter k in [0,1]: Gamma.H:62-72
    ('GammaV', ' 1', 'vector', True),        # Gamma.C: makeLimitedVSurfaceInterpolationScheme
    ('Gamma01', ' 1', 'scalar', True),       # Limited01Limiter<GammaLimiter>
    ('limitedGamma', ' 1 0 1', 'scalar', True),  # k, then LimitedLimiter lower upper
    ('MUSCL01', '', 'scalar', True),
    ('MUSCLV', '', 'vector', True),
    ('limitedMUSCL', ' 0 1', 'scalar', True),
    ('MinmodV', '', 'vector', True),
    ('OSPREV', '', 'vector', True),
    ('SFCDV', '', 'vector', True),
    ('SuperBeeV', '', 'vector', True),
    ('UMISTV', '', 'vector', True),
    ('limitedCubicV', ' 1', 'vector', True),
    ('limitedCubic01', ' 1', 'scalar', True),
    ('limitedLimitedCubic', ' 1 0 1', 'scalar', True),
    ('limitedLimitedLinear', ' 1 0 1', 'scalar', True),
    ('limitedVanLeer', ' 0 1', 'scalar', True),
    ('vanLeer01', '', 'scalar', True),
    ('filteredLinear', '', 'any', True),
    ('filteredLinear2', ' 0.5 0', 'any', True),   # k then l, both in [0,1]: filteredLinear2.H:80-101
    ('filteredLinear2V', ' 0.5 0', 'vector', True),
    ('filteredLinear3', ' 0.5', 'any', True),
    ('filteredLinear3V', ' 0.5', 'vector', True),
    ('Phi', ' 1', 'vector', True),                # PhiLimiter k in [0,1]: Phi.H:58-66
    ('blended', ' 0.5', 'any', True),             # blended.H: blendingFactor
    ('clippedLinear', ' 0.5', 'any', False),      # cellSizeRatio in (0,1]: clippedLinear.H:66-74
    ('linearFit', ' 1', 'any', False),            # linearLimitFactor in (0,3]: FitData.C:56
    ('quadraticFit', ' 1', 'any', False),
    ('biLinearFit', ' 1', 'any', False),
    ('quadraticLinearFit', ' 1', 'any', False),
    ('cubicUpwindFit', ' 1', 'any', True),        # UpwindFitScheme.H: flux, then the factor
    ('quadraticUpwindFit', ' 1', 'any', True),
    ('quadraticLinearUpwindFit', ' 1', 'any', True),
    ('linearPureUpwindFit', ' 1', 'any', True),   # PureUpwindFitScheme.H
    ('quadraticLinearPureUpwindFit', ' 1', 'any', True),
    ('skewCorrected', ' linear', 'any', False),   # skewCorrected.H: one inner scheme
    ('deferred', ' linear', 'any', True),         # deferred.H: upwind (reads the flux) + one scheme
    ('outletStabilised', ' linearUpwind grad(U)', 'any', True),  # outletStabilised.H
    ('phaseStabilised', ' linear', 'euler', True),  # phaseStabilisedTemplates.C:38 (alpha.<phase>)
)
# Names that nest other schemes carry their own form in a div row.
_STEPE_NESTED = (
    ('Gauss CoBlended 1 linear 10 upwind', 'any'),                 # Co1 s1 Co2 s2, 0 <= Co1 < Co2: CoBlended.H:120-132
    ('Gauss CoBlended 1 linearUpwind grad(U) 10 upwind', 'any'),
    ('Gauss fixedBlended 0.5 linear upwind', 'any'),               # factor in [0,1], two schemes: fixedBlended.H
    ('Gauss limiterBlended limitedLinear 1 linear upwind', 'any'),  # limited scheme, then two schemes
    ('Gauss limitWith linear limitedLinear 1', 'any'),             # scheme, then a limited scheme
)
# The multivariate table (Yi_h, ft_b_ha_hau): multivariateScheme.H, one entry
# per registered name; multivariateUpwind's TypeName is plain "upwind".
_STEPE_MULTI = (
    'Gauss Gamma 1',
    'Gauss MUSCL',
    'Gauss Minmod',
    'Gauss SuperBee',
    'Gauss limitedCubic 1',
    'Gauss limitedLimitedLinear 1 0 1',
    'Gauss limitedLinear01 1',
    'Gauss vanLeer',
)
_STEPE_MULTI_KEY_FIELDS = ('Yi_h', 'ft_b_ha_hau')


def _stepEInterpScheme(name, words, flux):
    return f'{name} phi{words}' if flux else f'{name}{words}'


# family -> {scheme text: {kinds}}. A text the shortlist already offers (Gauss
# MUSCL, Gauss limitedLinear01 1, ...) stays offered to every term as before.
SchemeOverridesDialog._gatedSchemes = {'div': {}, 'interpolation': {}}


def _stepEGate(family, text, kind):
    if text in SchemeOverridesDialog._familySchemes.get(family, SchemeOverridesDialog._schemes)             and text not in SchemeOverridesDialog._gatedSchemes[family]:
        return
    SchemeOverridesDialog._gatedSchemes[family].setdefault(text, set()).add(kind)


for _family in ('div', 'interpolation'):
    SchemeOverridesDialog._familySchemes.setdefault(_family, list(SchemeOverridesDialog._schemes))
for _name, _words, _kind, _flux in _STEPE_SCHEMES:
    _stepEGate('div', f'Gauss {_name}{_words}', _kind)
    if _kind != 'euler':  # RV-WR-2: phaseStabilised names phi.<phase>, see _stepEPhaseSchemes
        _stepEGate('interpolation', _stepEInterpScheme(_name, _words, _flux), _kind)
for _scheme, _kind in _STEPE_NESTED:
    _stepEGate('div', _scheme, _kind)
for _scheme in _STEPE_MULTI:
    _stepEGate('div', _scheme, 'multi')
for _family in ('div', 'interpolation'):
    _shortlist = SchemeOverridesDialog._familySchemes[_family]
    _shortlist.extend(s for s in SchemeOverridesDialog._gatedSchemes[_family] if s not in _shortlist)

# grad: gradSchemes/LeastSquaresGrad/LeastSquaresGrads.C:39-45 (stencil forms,
# no keywords) and cellLimited<Venkatakrishnan>, whose limiter reads nothing
# (VenkatakrishnanGradientLimiter.H:88) before `<inner grad> <k in 0..1>`
# (cellLimitedGrad.H:96-101); cellLimitedGrads.C:66-70 registers it for scalar
# and vector fields.
SchemeOverridesDialog._familySchemes['grad'].extend([
    'pointCellsLeastSquares',
    'edgeCellsLeastSquares',
    'cellLimited<Venkatakrishnan> Gauss linear 1',
])
# snGrad: phaseStabilisedSnGrad.C:34-38 reads one inner snGrad scheme and its
# correction looks up alpha.<group of the field> (:84-90). RV-WR-2: an ungrouped
# field (p_rgh, rho: multiphaseEuler cellPressureCorrector.C:119,191) has no
# alpha.<group>, so it is offered only on the per-phase snGrad(alpha.<phase>)
# keys (momentumTransferSystem.C:290), never on `default` (_stepEPhaseSchemes).
# wallDist: advectionDiffusionPatchDistMethod.C:59-72 reads epsilon (0.1),
# tolerance (1e-3) and maxIter (10) from advectionDiffusionCoeffs, and takes its
# first-guess `method` from the same sub-dictionary (patchDistMethod.C:59).
SchemeOverridesDialog._keys['wallDist'].append('advectionDiffusionCoeffs')
SchemeOverridesDialog._familySchemes['wallDist'].extend([
    '{ method meshWave; epsilon 0.1; tolerance 1e-3; maxIter 10; }',
    '{ method Poisson; epsilon 0.1; tolerance 1e-3; maxIter 10; }',
])


def _stepEFieldKind(family, key):
    """scalar / vector / multi for the field a term acts on, or None when the
    term does not say (a `default` row, a compound term)."""
    import re
    key = (key or '').strip()
    if family == 'div':
        m = re.fullmatch(r'div\(\s*[^,()]+,\s*([^()]+?)\s*\)', key)
        if not m:
            return None
        field = m.group(1)
        if field in _STEPE_MULTI_KEY_FIELDS:
            return 'multi'
        return 'vector' if re.fullmatch(r'U(\..+)?', field) else 'scalar'
    if family == 'interpolation':
        m = re.fullmatch(r'interpolate\(\s*([^()]+?)\s*\)', key)
        if m and (re.fullmatch(r'U(\..+)?', m.group(1)) or m.group(1) == 'HbyA'):
            return 'vector'
    return None


def _stepEEulerMovingPhases():
    """RV-WR-2: OpenFOAM names of the moving phases of a multiphaseEuler case;
    MovingPhaseModel.C:45 registers phi.<phase> for them only."""
    from types import SimpleNamespace
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
    from foamflow.openfoam.constant.phase_properties_euler import eulerPhaseOrder
    names = []
    try:
        db = coredb.CoreDB()
        for rname in db.getRegions():
            stationary = FvModelsConstant._stationary_phase_names(
                SimpleNamespace(_db=db, _rname=rname))
            for mid in eulerPhaseOrder(rname, db):
                name = MaterialDB.getOpenfoamName(mid)
                if name not in stationary and name not in names:
                    names.append(name)
    except (LookupError, AttributeError, ValueError, TypeError):
        return names
    return names


# RV-WR-2: the per-phase keys phaseStabilised runs on, and its form there.
# snGrad(alpha.<phase>): momentumTransferSystem.C:290 (alpha.<group> is the field
# itself, phaseStabilisedSnGrad.C:84-90). interpolate(alpha.<phase>):
# facePressureCorrector.C:56; the flux phi.<phase> carries the group the
# interpolation scheme reads alpha.<group> from (phaseStabilisedTemplates.C:31-38).
_STEPE_PHASE_KEYS = {'snGrad': 'snGrad(alpha.{})', 'interpolation': 'interpolate(alpha.{})'}
_STEPE_PHASE_SCHEMES = {'snGrad': 'phaseStabilised corrected',
                        'interpolation': 'phaseStabilised phi.{} linear'}


def _stepEPhaseKeys(family):
    form = _STEPE_PHASE_KEYS.get(family)
    if not form or not _stepEAllowed('euler', None):
        return []
    return [form.format(p) for p in _stepEEulerMovingPhases()]


def _stepEPhaseSchemes(family, key):
    import re
    form = _STEPE_PHASE_KEYS.get(family)
    if not form or not _stepEAllowed('euler', None):
        return []
    m = re.fullmatch(re.escape(form).replace(r'\{\}', '(.+)'), (key or '').strip())
    if not m or m.group(1) not in _stepEEulerMovingPhases():
        return []
    return [_STEPE_PHASE_SCHEMES[family].format(m.group(1))]


def _stepEAllowed(kind, fieldKind):
    if kind == 'euler':
        from foamflow.openfoam.feature_availability import FeatureAvailability
        return fieldKind != 'multi' and FeatureAvailability().supports_euler_phase_change()
    if kind == 'any':
        return fieldKind != 'multi'
    return kind == fieldKind


def _schemesFor(self, family, key):
    """The family's shortlist, minus the stepE names the term's field type (or
    the case's solver module) cannot take."""
    base = self._familySchemes.get(family, self._schemes)
    gated = self._gatedSchemes.get(family, {})
    fieldKind = _stepEFieldKind(family, key)
    return [s for s in base if s not in gated
            or any(_stepEAllowed(kind, fieldKind) for kind in gated[s])]         + _stepEPhaseSchemes(family, key)


def _refreshSchemeCombo(self, row):
    if row < 0:
        return
    familyCombo = self._table.cellWidget(row, 0)
    keyCombo = self._table.cellWidget(row, 1)
    schemeCombo = self._table.cellWidget(row, 2)
    if familyCombo is None or keyCombo is None or schemeCombo is None:
        return
    current = schemeCombo.currentText()
    schemeCombo.blockSignals(True)
    schemeCombo.clear()
    schemeCombo.addItems(self._schemesFor(familyCombo.currentData(), keyCombo.currentText()))
    schemeCombo.setEditText(current)
    schemeCombo.blockSignals(False)


def _rowOfKeyCombo(self, keyCombo):
    for row in range(self._table.rowCount()):
        if self._table.cellWidget(row, 1) is keyCombo:
            return row
    return -1


_refreshKeyCombo_before_stepE = SchemeOverridesDialog._refreshKeyCombo


def _refreshKeyCombo_stepE(self, row):
    _refreshKeyCombo_before_stepE(self, row)
    familyCombo = self._table.cellWidget(row, 0)
    keyCombo = self._table.cellWidget(row, 1)
    if familyCombo is not None and keyCombo is not None:  # RV-WR-2
        current = keyCombo.currentText()
        keyCombo.addItems([k for k in _stepEPhaseKeys(familyCombo.currentData())
                           if keyCombo.findText(k) < 0])
        keyCombo.setEditText(current)
    _refreshSchemeCombo(self, row)


_addRow_before_stepE = SchemeOverridesDialog._addRow


def _addRow_stepE(self, family, key, scheme):
    _addRow_before_stepE(self, family, key, scheme)
    row = self._table.rowCount() - 1
    keyCombo = self._table.cellWidget(row, 1)
    keyCombo.editTextChanged.connect(
        lambda _text, combo=keyCombo: _refreshSchemeCombo(self, _rowOfKeyCombo(self, combo)))
    _refreshSchemeCombo(self, row)


SchemeOverridesDialog._schemesFor = _schemesFor
SchemeOverridesDialog._refreshKeyCombo = _refreshKeyCombo_stepE
SchemeOverridesDialog._addRow = _addRow_stepE


# Step E (GAP-V01-19): Gauss cubic for convection and gradients. cubic.H:71-90 constructs from
# (mesh, Istream) and (mesh, faceFlux, Istream); boxTurb16 div(phi,U) and beamEndLoad grad/div default.
# Step E (GAP-V10-10): the XiFluid tutorial limiters as a multivariateSelection dictionary (the later
# pattern is looked up first, dictionary.C:180-200; XiFluid/kivaTest/system/fvSchemes:33-40) and the
# two multivariate keys v13 reads (XiFluid thermophysicalPredictor.C:360, multicomponentFluid div(phi,Yi_h)).
SchemeOverridesDialog._schemes.append('Gauss cubic')
SchemeOverridesDialog._schemes.append(
    'Gauss multivariateSelection { ".*" limitedLinear 1; "(ft|fu|egr|b)" limitedLinear01 1; }')
SchemeOverridesDialog._familySchemes['grad'].append('Gauss cubic')
# S12-D2: 'div' holds its own copy of _schemes (taken above, before these appends), so it gets both too.
SchemeOverridesDialog._familySchemes['div'].extend(SchemeOverridesDialog._schemes[-2:])
SchemeOverridesDialog._keys['div'].extend(['div(phi,ft_b_ha_hau)', 'div(phi,Yi_h)'])

# Step E (GAP-V01-81): fvSolution `cache { grad(U); }` (solution.C:47-50, found() at :216-225; `active`
# defaults to true). Bare-word rows like fluxRequired; written by fv_solution.py, not fvSchemes.
SchemeOverridesDialog._families['cache'] = 'cache (fvSolution)'
SchemeOverridesDialog._keys['cache'] = ['grad(U)', 'grad(p)', 'grad(p_rgh)', 'grad(k)', 'grad(epsilon)',
                                        'grad(omega)', 'active']
SchemeOverridesDialog._familySchemes['cache'] = ['', 'true', 'false']


# T9-W2 (v13 support table, kind scheme): the shortlist offers only the texts the OpenFOAM v13 support
# table accepts in the case's solver module (commands/numerics/v13_scheme_support.override_refusal, the
# rule numerics.scheme_overrides.set applies): e.g. no localEuler ddt where the module builds no rDeltaT.
_schemesFor_before_v13_table = SchemeOverridesDialog._schemesFor


def _schemesFor_v13(self, family, key):
    from foamflow.commands.numerics import v13_scheme_support as _v13
    return _v13.filter_override_schemes(family, _schemesFor_before_v13_table(self, family, key))


_schemesFor_v13.__wrapped__ = _schemesFor_before_v13_table
SchemeOverridesDialog._schemesFor = _schemesFor_v13




# T9-W2 (fault, interpolation shortlist; EOF so no line above moves). Two entries of the interpolation
# list were not valid as offered (OpenFOAM-13 tag 20260212):
# - bare `downwind`: its (mesh, Istream) constructor reads the flux name, word(is)
#   (src/finiteVolume/interpolation/surfaceInterpolation/schemes/downwind/downwind.H:83-95), so an
#   interpolationSchemes entry `downwind` alone stops at the first read. Offered as `downwind phi`, the
#   form the other flux-reading interpolation entries take (_stepEInterpScheme).
# - `harmonic`: registered for scalar fields only (harmonic.H:55-57 surfaceInterpolationScheme<scalar>;
#   harmonic.C:39-43 adds only the scalar constructors), so it is offered only on a scalar term, like
#   the other scalar-only interpolation schemes (_gatedSchemes kind 'scalar'); `default` and the vector
#   terms interpolate(U) / interpolate(HbyA) no longer offer it.
_interp = SchemeOverridesDialog._familySchemes['interpolation']
if 'downwind' in _interp:
    _interp[_interp.index('downwind')] = 'downwind phi'
SchemeOverridesDialog._gatedSchemes['interpolation'].setdefault('harmonic', set()).add('scalar')
del _interp


# ---- GW.6 (widget decision solution/10, 2026-12-07) ------------------------------------------------
# Titled 'Scheme Overrides' like 'Relaxation Factor Overrides' (the page button that opens it and the
# refusal texts naming that button keep 'Advanced Scheme Overrides'). An explanatory line with an
# example above the table, the Term column wider and Scheme narrower, an empty-state hint, Remove
# only while a row is selected. Code added at the module tail so no line the register cites moves.
def _balanceSchemeColumns(table):
    """Family and Scheme at fixed widths, Term takes the rest; no sideways bar (UI-B-009)."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QHeaderView
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
    table.setColumnWidth(0, 130)
    table.setColumnWidth(2, 230)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def _SchemeOverridesDialog_init_gw6(self, parent=None):
    _SchemeOverridesDialog_init_gw6.__wrapped__(self, parent)
    from PySide6.QtWidgets import QLabel
    from foamflow.view.solution.table_hints import bindRemoveButton, emptyHint
    note = QLabel(self.tr('Add custom fvSchemes entries by Family (e.g. divSchemes, gradSchemes), '
                          'Term (e.g. div(phi,U)) and Scheme.'), self)
    note.setObjectName('schemeOverridesNote')
    note.setWordWrap(True)
    self.layout().insertWidget(0, note)
    emptyHint(self._table, self.tr('No scheme overrides - press Add'))
    bindRemoveButton(self._table, self.findChild(QPushButton, 'removeSchemeOverride'))


def _installSchemeNote(cls):
    import functools
    functools.update_wrapper(_SchemeOverridesDialog_init_gw6, cls.__init__, assigned=(), updated=())
    cls.__init__ = _SchemeOverridesDialog_init_gw6


_installSchemeNote(SchemeOverridesDialog)
