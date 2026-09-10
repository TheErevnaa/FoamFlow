import logging

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.species_combustion_model_db import (
    SpeciesCombustionModelDB,
    V13_XI_MODELS, V13_SU_MODELS, V13_XIEQ_MODELS, V13_LAMINAR_FLAME_SPEEDS,
    LEGACY_XI_MODELS, LEGACY_FLAME_SPEEDS, LEGACY_SU_AS_XIEQ,
    normaliseTypeName as _normalise,
)
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile
from foamflow.openfoam.backend import get_backend, OpenFoamBackend

logger = logging.getLogger(__name__)


class CombustionPropertiesXi(DictionaryFile):
    """constant/combustionProperties for XiFluid (b-Xi model)."""

    def __init__(self, rname: str):
        super().__init__(FileSystem.caseRoot(),
                         self.constantLocation(rname),
                         'combustionProperties')
        self._rname = rname
        self._db = CoreDB()

    def _optional(self, xpath: str, default):
        """Read a leaf a project saved before v53 may not carry.

        getValue raises LookupError on an element the document predates, which
        would abort the whole dictionary build rather than fall back.
        """
        try:
            if not self._db.exists(xpath):
                return default
            value = self._db.getValue(xpath)
        except (LookupError, ValueError, TypeError):
            return default
        return default if value in (None, '') else value

    def build(self):
        if self._data is not None:
            return self

        xpath = SpeciesCombustionModelDB.PREMIXED_XI_XPATH

        fuel = self._db.getValue(xpath + '/fuel') or 'Propane'
        equivalenceRatio = float(self._db.getValue(xpath + '/equivalenceRatio') or 1.0)
        flameSpeedCorrelation = self._db.getValue(xpath + '/flameSpeedCorrelation') or 'constant'
        xiModel = self._db.getValue(xpath + '/xiModel') or 'equilibrium'
        suModel = self._db.getValue(xpath + '/suModel') or 'unstrained'
        xiCoeff = float(self._db.getValue(xpath + '/xiCoeff') or 0.62)
        xiShapeCoeff = float(self._db.getValue(xpath + '/xiShapeCoeff') or 1.0)
        uPrimeCoeff = float(self._db.getValue(xpath + '/uPrimeCoeff') or 1.0)

        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13

        if is_v13:
            # A pre-v53 suModel held the XiEq correlation, not a SuModel. Let it
            # supply xiEqModel when that leaf is absent, so an unmigrated
            # configuration keeps producing the dictionary it produced before.
            storedXiEq = (self._db.getValue(xpath + '/xiEqModel')
                          if self._db.exists(xpath + '/xiEqModel') else '') or ''
            if not storedXiEq:
                storedXiEq = LEGACY_SU_AS_XIEQ.get(suModel, 'constant')
            if suModel not in V13_SU_MODELS:
                suModel = 'unstrained'
            xiModel = _normalise(xiModel, V13_XI_MODELS, LEGACY_XI_MODELS,
                                 'equilibrium', 'Xi model')
            xiEqModel = _normalise(storedXiEq, V13_XIEQ_MODELS,
                                   LEGACY_FLAME_SPEEDS, 'constant',
                                   'Xi equilibrium model')
            flameSpeedCorrelation = _normalise(
                flameSpeedCorrelation, V13_LAMINAR_FLAME_SPEEDS,
                LEGACY_FLAME_SPEEDS, 'constant', 'Flame speed correlation')

            # Every model name below is a v13 runtime-selection TypeName written
            # through unchanged. The GUI used to offer names from OpenFOAM v8
            # (XiModel algebraic/fixed) and names v13 never had at all
            # (laminarFlameSpeed GuldersEGR); those were either passed through to
            # a solver that could not construct them, or -- worse -- quietly
            # replaced with 'constant'. The dialogs now offer only the four
            # tables' real contents, so no translation happens here.
            #   SuModel            unstrained linearEquilibrium transport
            #                      uniformConstant
            #   laminarFlameSpeed  Gulder RaviPetersen constant
            #   XiModel            equilibrium transport uniformConstant
            #   XiEqModel          Gulder constant
            unstrained_lfs = {
                'model': flameSpeedCorrelation,
                'equivalenceRatio': equivalenceRatio,
            }

            if flameSpeedCorrelation == 'constant':
                su_val = float(self._db.getValue(xpath + '/constantSu'))
                unstrained_lfs['Su'] = f'{su_val} [0 1 -1 0 0 0 0]'
            elif flameSpeedCorrelation == 'Gulder':
                unstrained_lfs['fuel'] = fuel
                unstrained_lfs[fuel] = {
                    'W': float(self._db.getValue(xpath + '/gulders/W')) if self._db.exists(xpath + '/gulders/W') else 0.446,
                    'eta': float(self._db.getValue(xpath + '/gulders/eta')) if self._db.exists(xpath + '/gulders/eta') else 0.12,
                    'xi': float(self._db.getValue(xpath + '/gulders/xi')) if self._db.exists(xpath + '/gulders/xi') else 4.95,
                    'alpha': float(self._db.getValue(xpath + '/gulders/alpha')) if self._db.exists(xpath + '/gulders/alpha') else 1.77,
                    'beta': float(self._db.getValue(xpath + '/gulders/beta')) if self._db.exists(xpath + '/gulders/beta') else -0.2,
                    'f': 2.3,
                }
            elif flameSpeedCorrelation == 'RaviPetersen':
                # RaviPetersen is a tabulated polynomial fit: pPoints, EqRPoints,
                # alpha, beta, TRef, with alpha/beta shaped
                # (EqRPoints-1) x pPoints (RaviPetersen.C:55-68). There is no
                # published default and no v13 tutorial to copy, so the block is
                # authored verbatim in the dialog and passed straight through --
                # laminarFlameSpeedNew.C reads it from <model>Coeffs.
                unstrained_lfs['fuel'] = fuel
                unstrained_lfs['RaviPetersenCoeffs'] = self._raviPetersenCoeffs(xpath)

            laminar_flame_speed = {'model': suModel}
            if suModel in ('unstrained', 'linearEquilibrium', 'transport'):
                # These three derive Su from an unstrained correlation
                # (unstrained.C:47-56; the other two inherit it).
                laminar_flame_speed['unstrainedLaminarFlameSpeed'] = unstrained_lfs
            if suModel in ('linearEquilibrium', 'transport'):
                # Mandatory extinction strain rate for the strained variants.
                laminar_flame_speed['sigmaExt'] = \
                    float(self._db.getValue(xpath + '/sigmaExt')) if self._db.exists(xpath + '/sigmaExt') else 100.0
            elif suModel == 'uniformConstant':
                su_val = float(self._db.getValue(xpath + '/constantSu'))
                laminar_flame_speed['Su'] = f'{su_val} [0 1 -1 0 0 0 0]'

            flame_wrinkling = {
                'model': xiModel,
                'profile': {
                    'model': 'linear'
                }
            }

            if xiModel == 'uniformConstant':
                # Xi held at a fixed value (uniformConstant.C:63-66); no
                # equilibrium correlation or generation rate is consulted.
                flame_wrinkling['Xi'] = xiCoeff
            else:
                flame_wrinkling['equilibrium'] = {
                    'model': xiEqModel,
                }
                if xiEqModel == 'instability':
                    # A wrapper. instability.C:40-44 reads XiEqIn (dimless) and
                    # lambdaIn (a LENGTH) then calls XiEqModel::New on its own
                    # dict, and XiEqModelNew.C:38 resolves that through
                    # subDict("equilibrium") -- so the inner correlation is a
                    # NESTED equilibrium block, not a sibling keyword. A flat
                    # `model instability;` is "keyword equilibrium is undefined".
                    inner = _normalise(
                        self._optional(xpath + '/xiEqInstabilityInner', 'Gulder'),
                        tuple(m for m in V13_XIEQ_MODELS if m != 'instability'),
                        LEGACY_FLAME_SPEEDS, 'Gulder', 'instability inner XiEq')
                    flame_wrinkling['equilibrium']['XiEqIn'] = float(
                        self._optional(xpath + '/xiEqIn', 2.5))
                    flame_wrinkling['equilibrium']['lambdaIn'] = float(
                        self._optional(xpath + '/lambdaIn', 0.05))
                    innerBlock = {'model': inner}
                    if inner == 'constant':
                        innerBlock['XiEq'] = xiCoeff
                    else:
                        innerBlock['SuMin'] = float(
                            self._optional(xpath + '/suMin', 0.001))
                    flame_wrinkling['equilibrium']['equilibrium'] = innerBlock
                elif xiEqModel == 'constant':
                    flame_wrinkling['equilibrium']['XiEq'] = xiCoeff
                elif xiEqModel == 'Gulder':
                    # Gulder XiEq divides by (Su + SuMin). Without SuMin (defaults 0)
                    # AND with Su auto-initialised to 0 at solver construction, that is
                    # 0/0 -> FPE crash. SuMin is a small laminar-flame-speed floor.
                    flame_wrinkling['equilibrium']['SuMin'] = \
                        float(self._db.getValue(xpath + '/suMin')) if self._db.exists(xpath + '/suMin') else 0.001

                # equilibrium also carries a generationRate submodel in the v13
                # reference (engine2Valve2D flameWrinkling { model equilibrium;
                # ... generationRate { model KTS; } }).
                flame_wrinkling['generationRate'] = {
                    'model': 'KTS',
                }

            self._data = {
                'laminarFlameSpeed': laminar_flame_speed,
                'flameWrinkling': flame_wrinkling,
            }
            self._data['ignitionSites'] = self._buildIgnitionSites(xpath)
        else:
            self._data = {
                'combustionModel': 'Xi',
                'laminarFlameSpeedCorrelation': flameSpeedCorrelation,
                'fuel': fuel,
                'equivalenceRatio': equivalenceRatio,
                'XiModel': xiModel,
                'SuModel': suModel,
                'XiCoeff': xiCoeff,
                'XiShapeCoeff': xiShapeCoeff,
                'uPrimeCoeff': uPrimeCoeff,
            }
            self._data['ignitionSites'] = self._buildIgnitionSites(xpath)

            if flameSpeedCorrelation == 'Gulders':
                self._data['GuldersCoeffs'] = {
                    'W': float(self._db.getValue(xpath + '/gulders/W')),
                    'eta': float(self._db.getValue(xpath + '/gulders/eta')),
                    'xi': float(self._db.getValue(xpath + '/gulders/xi')),
                    'alpha': float(self._db.getValue(xpath + '/gulders/alpha')),
                    'beta': float(self._db.getValue(xpath + '/gulders/beta')),
                }
            elif flameSpeedCorrelation == 'constant':
                self._data['Su'] = float(self._db.getValue(xpath + '/constantSu'))

        return self

    def _raviPetersenCoeffs(self, xpath: str) -> dict:
        """The verbatim RaviPetersenCoeffs block authored in the dialog.

        Emitted as-is. If it is empty the solver stops at
        "keyword pPoints is undefined", naming exactly what is missing -- which
        is the honest outcome, and better than substituting a different
        correlation. The dialog refuses to save an empty block, so reaching here
        empty means the project predates that check.
        """
        raw = (self._db.getValue(xpath + '/raviPetersenCoeffs')
               if self._db.exists(xpath + '/raviPetersenCoeffs') else '') or ''
        if not raw.strip():
            return {}
        from foamflow.openfoam.constant.radiation_properties import _parse_raw_foam_dict
        return _parse_raw_foam_dict(raw)

    def _buildIgnitionSites(self, xpath: str) -> list[dict]:
        # Delegate to the DB reader, which reads ignition-site children directly
        # off the element objects. Positional-predicate getValue() is unreliable
        # for this skip-validation wildcard container (see SpeciesCombustionModelDB).
        return SpeciesCombustionModelDB.getIgnitionSites(db=self._db)
