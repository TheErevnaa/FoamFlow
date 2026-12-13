import logging

from foamflow.coredb.coredb import requireResolved
from foamflow.coredb.coredb_reader import CoreDBReader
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
        # FF-0114. Was `CoreDB()`, the EDITABLE singleton, which hands
        # back the literal `$NAME` for a parameterised leaf; nineteen
        # reads below wrap the result in `float()`. `momentum_transport`
        # in this same package was already written this way.
        self._db = CoreDBReader()

    def _get(self, xpath: str):
        """Read a leaf, refusing a batch reference that was not resolved.

        FF-0114.  Every read in this writer goes through here so the refusal
        cannot be forgotten at one of nineteen call sites.  `self._db` is the
        READER, so an unparameterised project and a parameterised one now
        give the same kind of answer -- a number.
        """
        return requireResolved(self._db.getValue(xpath), xpath)

    def _optional(self, xpath: str, default):
        """Read a leaf a project saved before v53 may not carry.

        getValue raises LookupError on an element the document predates, which
        would abort the whole dictionary build rather than fall back.
        """
        try:
            if not self._db.exists(xpath):
                return default
            value = self._get(xpath)
        except (LookupError, ValueError, TypeError):
            return default
        return default if value in (None, '') else value

    def build(self):
        if self._data is not None:
            return self

        xpath = SpeciesCombustionModelDB.PREMIXED_XI_XPATH

        fuel = self._get(xpath + '/fuel') or 'Propane'
        equivalenceRatio = float(self._get(xpath + '/equivalenceRatio') or 1.0)
        flameSpeedCorrelation = self._get(xpath + '/flameSpeedCorrelation') or 'constant'
        xiModel = self._get(xpath + '/xiModel') or 'equilibrium'
        suModel = self._get(xpath + '/suModel') or 'unstrained'
        xiCoeff = float(self._get(xpath + '/xiCoeff') or 0.62)
        xiShapeCoeff = float(self._get(xpath + '/xiShapeCoeff') or 1.0)
        uPrimeCoeff = float(self._get(xpath + '/uPrimeCoeff') or 1.0)

        is_v13 = get_backend() == OpenFoamBackend.OPENFOAM_V13

        if is_v13:
            # A pre-v53 suModel held the XiEq correlation, not a SuModel. Let it
            # supply xiEqModel when that leaf is absent, so an unmigrated
            # configuration keeps producing the dictionary it produced before.
            storedXiEq = (self._get(xpath + '/xiEqModel')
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
                su_val = float(self._get(xpath + '/constantSu'))
                unstrained_lfs['Su'] = f'{su_val} [0 1 -1 0 0 0 0]'
            elif flameSpeedCorrelation == 'Gulder':
                unstrained_lfs['fuel'] = fuel
                unstrained_lfs[fuel] = {
                    'W': float(self._get(xpath + '/gulders/W')) if self._db.exists(xpath + '/gulders/W') else 0.446,
                    'eta': float(self._get(xpath + '/gulders/eta')) if self._db.exists(xpath + '/gulders/eta') else 0.12,
                    'xi': float(self._get(xpath + '/gulders/xi')) if self._db.exists(xpath + '/gulders/xi') else 4.95,
                    'alpha': float(self._get(xpath + '/gulders/alpha')) if self._db.exists(xpath + '/gulders/alpha') else 1.77,
                    'beta': float(self._get(xpath + '/gulders/beta')) if self._db.exists(xpath + '/gulders/beta') else -0.2,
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
                    float(self._get(xpath + '/sigmaExt')) if self._db.exists(xpath + '/sigmaExt') else 100.0
            elif suModel == 'uniformConstant':
                su_val = float(self._get(xpath + '/constantSu'))
                laminar_flame_speed['Su'] = f'{su_val} [0 1 -1 0 0 0 0]'

            # GG-213 / T9-R2 B: v13 reads profile.model with no default (XiProfileNew.C:36-38);
            # only transport and equilibrium build a profile (transport.C:70, equilibrium.C:63),
            # uniformConstant reads none. A blank is refused: no invented 'linear' fallback.
            flame_wrinkling = {'model': xiModel}
            profileModel = ''
            if xiModel in XI_MODELS_WITH_PROFILE:
                profileModel = self._optional(xpath + '/xiProfileModel', '')
                if profileModel not in XI_PROFILE_MODELS:
                    raise ValueError(xiProfileModelMessage(xiModel, profileModel))
                flame_wrinkling['profile'] = {'model': profileModel}
            # (XiShapeCoeff belongs to the profile dictionary, so only with a profile.)
            # FA-RD-12: linear/cubic read XiShapeCoeff from the profile dict
            # (linear.C:47, cubic.C:47; XiProfileNew.C:60 optionalSubDict),
            # default 1 (linear.C:62), so only a changed value is written.
            if profileModel in ('linear', 'cubic') and xiShapeCoeff != 1.0:
                flame_wrinkling['profile']['XiShapeCoeff'] = xiShapeCoeff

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
                        self._gulderXiEqCoeff(xpath, innerBlock)
                    flame_wrinkling['equilibrium']['equilibrium'] = innerBlock
                elif xiEqModel == 'constant':
                    flame_wrinkling['equilibrium']['XiEq'] = xiCoeff
                elif xiEqModel == 'Gulder':
                    # Gulder XiEq divides by (Su + SuMin). Without SuMin (defaults 0)
                    # AND with Su auto-initialised to 0 at solver construction, that is
                    # 0/0 -> FPE crash. SuMin is a small laminar-flame-speed floor.
                    flame_wrinkling['equilibrium']['SuMin'] = \
                        float(self._get(xpath + '/suMin')) if self._db.exists(xpath + '/suMin') else 0.001
                    self._gulderXiEqCoeff(xpath, flame_wrinkling['equilibrium'])

                # equilibrium also carries a generationRate submodel in the v13
                # reference (engine2Valve2D flameWrinkling { model equilibrium;
                # ... generationRate { model KTS; } }).
                flame_wrinkling['generationRate'] = self._generationRate(xpath)

            self._data = {
                'laminarFlameSpeed': laminar_flame_speed,
                'flameWrinkling': flame_wrinkling,
            }
            # FA-RD-9: XiFluid never reads ignitionSites (only legacy PDRFoam,
            # ignitionIO.C:42); ignition is the bXiIgnition fvModel.
        return self

    def _gulderXiEqCoeff(self, xpath: str, block: dict) -> None:
        """MOD-028: Gulder XiEqCoeff (Gulder.C:47,64; default 0.62).

        Written only when it differs from the v13 default, so an existing
        project's dictionary is unchanged.
        """
        if block.get('model') != 'Gulder':
            return
        coeff = float(self._optional(xpath + '/xiEqCoeff', 0.62))
        if coeff != 0.62:
            block['XiEqCoeff'] = coeff

    def _generationRate(self, xpath: str) -> dict:
        """flameWrinkling.generationRate (XiGModelNew.C:38).

        KTS reads Geta (KTS.C:35-41, default 0.28); `instability` reads the
        mandatory Gin and builds its inner model from a NESTED generationRate
        (instability_XiGModel.C:52-58). Geta is written only when not the v13
        default, so `{model KTS;}` stays byte-identical.
        """
        kts = {'model': 'KTS'}
        geta = float(self._optional(xpath + '/geta', 0.28))
        if geta != 0.28:
            kts['Geta'] = geta
        if self._optional(xpath + '/xiGModel', 'KTS') != 'instability':
            return kts
        return {
            'model': 'instability',
            'Gin': float(self._optional(xpath + '/gin', 1.0)),
            'generationRate': kts,
        }

    def _raviPetersenCoeffs(self, xpath: str) -> dict:
        """The verbatim RaviPetersenCoeffs block authored in the dialog.

        Emitted as-is. If it is empty the solver stops at
        "keyword pPoints is undefined", naming exactly what is missing -- which
        is the honest outcome, and better than substituting a different
        correlation. The dialog refuses to save an empty block, so reaching here
        empty means the project predates that check.
        """
        raw = (self._get(xpath + '/raviPetersenCoeffs')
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


# ------------------------------------------------------------------ T9-R2 B: the Xi profile model
# v13 XiFluid: the Xi models are equilibrium, transport and uniformConstant
# (equilibrium.C:37-38, transport.C:42-43, uniformConstant.C:35-36). Only transport
# (transport.C:70) and equilibrium (equilibrium.C:63) call XiProfile::New, which reads
# flameWrinkling.profile.model with lookup and no default (XiProfileNew.C:36-38); the
# profile models are cubic, linear and uniform (cubic.C:35-36, linear.C:35-36,
# uniform.C:35-36). uniformConstant reads no profile.
XI_MODELS_WITH_PROFILE = ('equilibrium', 'transport')
XI_PROFILE_MODELS = ('linear', 'cubic', 'uniform')


def xiProfileModelMessage(xiModel: str, profileModel: str) -> str:
    """The refusal of a missing or unknown Xi profile model, with what makes it accepted."""
    got = (f'is "{profileModel}", which OpenFOAM 13 does not offer' if profileModel
           else 'is not chosen')
    return (f'The Xi profile model {got}. With the Xi model {xiModel}, OpenFOAM 13 builds a flame-'
            f'wrinkling profile and reads its model with no default (XiProfileNew.C:36-38; '
            f'{"transport.C:70" if xiModel == "transport" else "equilibrium.C:63"}), so the run would '
            f'stop at "keyword model is undefined". To have it accepted, choose the Xi profile model '
            f'linear, cubic or uniform in Setup > Models > Species & Combustion (Premixed), or choose '
            f'the Xi model uniformConstant, which reads no profile.')


def xiProfileModelError(db=None) -> str:
    """'' unless the premixed (XiFluid) workflow uses a Xi model that reads a profile and the
    stored profile model is blank or not one v13 offers; then the refusal text."""
    if db is None:
        db = CoreDBReader()
    if SpeciesCombustionModelDB.getWorkflowType(db) != 'premixedXi':
        return ''
    # Read through the model DB (the one getter the dialog and the API load with), so this file
    # keeps its single read path `_get` (tests/test_the_writer_tree_reads_the_editable_singleton.py).
    params = SpeciesCombustionModelDB.getPremixedXiParams(db)
    xiModel = _normalise(params.get('xiModel') or 'equilibrium', V13_XI_MODELS, LEGACY_XI_MODELS,
                         'equilibrium', 'Xi model')
    if xiModel not in XI_MODELS_WITH_PROFILE:
        return ''
    profile = params.get('xiProfileModel') or ''
    return '' if profile in XI_PROFILE_MODELS else xiProfileModelMessage(xiModel, profile)
