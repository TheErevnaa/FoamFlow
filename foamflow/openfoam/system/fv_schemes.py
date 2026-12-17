#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging; from foamflow.openfoam.generation_report import writer_fault

from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB, RadiationModel, FilmModel
from foamflow.coredb.region_db import RegionDB
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.numerical_db import NumericalDB
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver import (allRoundSolver, is_density_based,
                                     is_structural_solid)
from foamflow.openfoam.system.writers.base import DictWriter
from foamflow.openfoam.system.writers.fv_schemes_writers import V13FvSchemesWriter
from foamflow.base.material.material import Phase

logger = logging.getLogger(__name__)


def _mirrorPhidPressureSchemes(divSchemes, prgh: bool):
    """Mirror authored transonic pressure-flux schemes onto p_rgh.

    Foundation v13 asks for ``div(phid,p_rgh)`` when the same compressible
    module uses the buoyant pressure split. Imported/tutorial overrides often
    carry the plain-p spelling; retaining it alone makes the first pressure
    correction fatal even though the numerical choice is otherwise identical.
    """
    if not prgh:
        return divSchemes
    for flux in ('phid', 'phid_neg', 'phid_pos'):
        source = f'div({flux},p)'
        if source in divSchemes:
            divSchemes.setdefault(f'div({flux},p_rgh)', divSchemes[source])
    return divSchemes


class FvSchemes(DictionaryFile):
    def __init__(self, rname: str = ''):
        super().__init__(FileSystem.caseRoot(), self.systemLocation(rname), 'fvSchemes')

        self._rname = rname
        self._db = CoreDBReader()
        self._mid = RegionDB.getMaterial(self._rname)
        self._writer = DictWriter.for_backend(V13FvSchemesWriter)

    def build(self):
        if self._data is not None:
            return self

        film_params = ModelsDB.getFilmParams()
        is_film = ModelsDB.isFilmRegion(self._rname, film_params)  # WB-242: a standalone film case's one region is the film
        if is_film:
            self._generateFilmSchemes()
        else:
            phase = MaterialDB.getPhase(self._mid)
            # Case-wide, as FvSolution.build reads it: v13 needs d2dt2(rho,D) whatever the material phase.
            if is_structural_solid(self._rname):  # FF-0769: the region's module in a multi-region case
                self._generateStructuralSolid()
            elif phase == Phase.SOLID:
                self._generateSolid()
            elif is_density_based():
                self._generateShockFluid()
            else:  # fluid
                self._generateFluid()

        # Applied here, not inside _generateFluid, so the user's Advanced
        # Schemes table reaches every region type and every scheme family.
        self._applySchemeOverrides(); _applyRegionDdt(self)  # GG-208: a region's own ddt wins
        if self._data is not None and is_density_based() and not is_film:  # GG-070
            if _optionalScheme(self._db, 'fluxScheme') == 'Tadmor':  # Kurganov is v13's default
                self._data['fluxScheme'] = 'Tadmor'
        # Overrides can introduce div(phid,p) after _generateFluid has built
        # its base dictionary, so mirror only after the final authored table is
        # known.
        if isinstance(self._data.get('divSchemes'), dict):
            _mirrorPhidPressureSchemes(self._data['divSchemes'], True)
        self._pruneDefaultCoveredEntries()

        return self

    def _generateFilmSchemes(self):
        # FF-0130 declined: the film region keeps a fixed-step march whatever
        # the global time scheme says, and SAYS SO. Rule 6 forbids the silence,
        # not the fallback.
        #
        # Nothing reachable from here says the film module creates rDeltaT. The
        # v13 corpus has no film case using localEuler at all, and
        # isothermalFilm/rivuletPanel -- the only film case in it -- ships
        # `ddtSchemes { default Euler; }` with no maxCo/maxDeltaT/rDeltaT* in
        # its system/fvSolution. The LTS block this writer's fvSolution sibling
        # used to emit for the film region cited a FLUID tutorial
        # (multicomponentFluid/counterFlowFlame2DLTS) as its reference; it was
        # written by analogy and is gone with this change.
        #
        # Refusing the combination outright would be wrong: the selection is
        # ONE global leaf under /numericalConditions, and the primary fluid
        # region of the same case runs LTS legitimately. So the case keeps the
        # selection, this region declines it, and the user is told which.
        ddt = self._filmDdt = 'Euler' if GeneralDB.isTimeTransient() else 'steadyState'
        if _filmDeclinesLts(self._db):  # combo or override row (FF-0162 follow-up)
            # Imported here rather than at module scope: the notice queue lives
            # beside the boundary-condition writers, which import most of
            # coredb, and a system writer sits below them in the import order.
            from foamflow.openfoam.boundary_conditions.boundary_condition \
                import raiseFieldNotice
            raiseFieldNotice(
                f'"Local Euler (LTS)" was selected, but the film region '
                f'"{self._rname}" cannot run a local-time-stepping march: the '
                f'film module does not create the rDeltaT field that scheme '
                f'reads. Its ddtSchemes default has been written as "{ddt}". '
                f'Every other region in this case still uses Local Euler.')
        self._data = {
            'ddtSchemes': {
                'default': ddt
            },
            'gradSchemes': {
                'default': 'filmGauss linear'  # GG-248: v13 isothermalFilm/filmGaussGrad, as isothermalFilm/rivuletPanel
            },
            'divSchemes': {
                'default': 'none',  # WB-119: as every v13 film tutorial; the film solvers read only the three keys below
                'div(phid,alpha)': 'Gauss upwind', 'div(alphaRhoPhi,U)': 'Gauss upwind',  # isothermalFilm/correctAlpha.C:91, momentumPredictor.C:101
                'div(alphaRhoPhi,e)': 'Gauss upwind'  # film/thermophysicalPredictor.C:38 (he = e, sensibleInternalEnergy)
            },
            'laplacianSchemes': {
                'default': f'Gauss linear {_filmSnGrad(self)}'  # GG-249: the film region's own correction
            },
            'interpolationSchemes': {
                'default': 'linear'
            },
            'snGradSchemes': {
                'default': _filmSnGrad(self)  # GG-249
            }
        }
        
        from foamflow.openfoam.v13.film_laminar_models import div_schemes as _film_laminar_div  # GAP-V05-40..44
        self._data['divSchemes'].update(_film_laminar_div())
        is_thermal = (ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal:
            self._data['divSchemes'].setdefault('div(alphaRhoPhi,h)' if ModelsDB.getFilmMaterial().get('thermoType_energy') == 'sensibleEnthalpy' else 'div(alphaRhoPhi,e)', 'Gauss upwind')  # WB-119: the film solves he (e, or h for sensibleEnthalpy: T8-S5 F2); div(phi,T) was never read
            
        num = ModelsDB.getFilmNumerics()
        schemes_str = num.get('schemes', '')
        if schemes_str.strip():
            for entry in schemes_str.split(';'):
                entry = entry.strip()
                if not entry:
                    continue
                parts = entry.split(None, 1)
                if len(parts) != 2:
                    logger.warning(
                        "Ignoring malformed film scheme %r (expected '<key> <value>', "
                        "e.g. 'div(phi,T) Gauss linear')", entry)
                    continue
                key, val = parts
                # FA-RE-011: the Film rows store div(phi,<row>); v13 reads
                # div(phid,alpha), div(alphaRhoPhi,U), div(alphaRhoPhi,e).
                key = {'div(phi,delta)': 'div(phid,alpha)', 'div(phi,U)': 'div(alphaRhoPhi,U)',
                       'div(phi,T)': 'div(alphaRhoPhi,e)'}.get(key, key)
                val = val.replace('grad(delta)', 'grad(alpha)').replace('grad(T)', 'grad(e)')
                if key.startswith('div('):
                    self._data['divSchemes'][key] = val
                elif key.startswith('laplacian('):
                    self._data['laplacianSchemes'][key] = val
                elif key.startswith('grad('):
                    self._data['gradSchemes'][key] = val
                else:
                    logger.warning(
                        "Ignoring film scheme with unrecognized key %r (expected "
                        "div(...)/laplacian(...)/grad(...))", key)



    def _generateStructuralSolid(self):
        """fvSchemes for solidDisplacement — stress analysis."""
        self._data = {
            # FF-0130 declined: solidDisplacement has no flux and no Courant
            # number, its time derivative lives in d2dt2Schemes below, and no
            # part of this product has ever emitted an LTS control on this path
            # -- _generateStructuralSolution has no rDeltaT block where the
            # film and fluid writers both do. Unlike the film region,
            # is_structural_solid() is CASE-WIDE, so the choice can simply be
            # withdrawn: the page stops offering it (_setLocalEulerOffered) and
            # CaseGenerator._validate refuses a stored value, which is why
            # there is no notice here -- with the refusal in place a message
            # raised from this writer could never be reached.
            'ddtSchemes': {
                'default': 'Euler' if GeneralDB.isTimeTransient() else 'steadyState'
            },
            'gradSchemes': {
                'default': 'leastSquares',
            },
            'd2dt2Schemes': {
                'default': 'Euler' if GeneralDB.isTimeTransient() else 'steadyState',  # plateHole/beamEndLoad: steadyState
            },
            'divSchemes': {
                'default': 'none',
                'div(sigmaD)': 'Gauss linear',
            },
            'laplacianSchemes': {
                'default': _structuralLaplacianDefault(self._rname),
                'laplacian(DD,D)': 'Gauss linear corrected',
            },
            # (see _pruneDefaultCoveredEntries: the two explicit terms above are
            # needed only while the section default stays `none`)
            'interpolationSchemes': {
                'default': 'linear',
            },
            'snGradSchemes': {
                'default': 'none',
            },
        }

    def _generateSolid(self):
        self._data = {
            'ddtSchemes': _solidDdtSchemes(self, self._constructDdtSchemes()),
            'gradSchemes': {
                'default': 'Gauss linear'
            },
            'divSchemes': {
                'default': 'Gauss linear'
            },
            'laplacianSchemes': self._writer.laplacian_schemes(self._db),
            'interpolationSchemes': {
                'default': 'linear'
            },
            'snGradSchemes': {
                'default': 'corrected'
            }
        }

    def _generateFluid(self):
        if self._is_rotating_zone_multiphase_euler():
            self._generateRotatingZoneMultiphaseEuler(); _honourRotatingZoneCombos(self)  # FA-A23-4
            return

        gradSchemes = self._writer.grad_schemes(self._db)
        _limiter = _optionalScheme(self._db, 'gradientLimiter')
        if _limiter in ('cellLimited', 'cellMDLimited'):  # GG-132
            gradSchemes['default'] = f'{_limiter} Gauss linear 1'
        divSchemes = self._constructDivSchemes()
        laplacianSchemes = self._writer.laplacian_schemes(self._db)

        # Radiation laplacian for the P1 model. Listed ONLY when the section
        # default is `none`, where an unlisted term is a fatal — otherwise the
        # default already covers it, and stating `Gauss linear corrected` here
        # silently overrode the case's own choice of corrector (smallPoolFire3D
        # asks for `Gauss linear orthogonal` and got `corrected` on this one term).
        if (ModelsDB.isRadiationModelOn() and ModelsDB.getRadiationModel() == RadiationModel.P1
                and str(laplacianSchemes.get('default', '')).strip() == 'none'):
            laplacianSchemes['laplacian(gammaRad,G)'] = 'Gauss linear corrected'

        self._data = {
            'ddtSchemes': self._constructDdtSchemes(),
            'gradSchemes': gradSchemes,
            'divSchemes': divSchemes,
            'laplacianSchemes': laplacianSchemes,
            'interpolationSchemes': self._writer.interpolation_schemes(
                self._db, ModelsDB.isEnergyModelOn()),
            'snGradSchemes': {
                'default': 'corrected'
            },
        }

        # wallDist is only consulted by models that need a distance-to-wall
        # (SST blending functions, Spalart-Allmaras, DES, van Driest damping).
        # A laminar or inviscid case never reads it, and the tutorials reflect
        # that: 60 of the 279 v13 fvSchemes files carry the block. Emitting it
        # unconditionally put a spurious entry in every laminar case.
        if self._needsWallDistance():
            self._data['wallDist'] = _wallDistBlock(self)  # GG-315: + nRequired

    @staticmethod
    def _needsWallDistance() -> bool:
        """True unless the case is laminar/inviscid.

        Deliberately coarse. Some RAS models (standard k-epsilon with wall
        functions) do not strictly need a wall distance either, but omitting the
        block where it IS needed is a fatal, while leaving it in costs one
        cosmetic diff row. The laminar/inviscid case is the one that is both
        unambiguous and common in the VoF family.
        """
        try:
            from foamflow.coredb.turbulence_model_db import (TurbulenceModel,
                                                             TurbulenceModelsDB)
            return TurbulenceModelsDB.getModel() not in (
                TurbulenceModel.LAMINAR, TurbulenceModel.INVISCID)
        except Exception as exc:
            writer_fault('fv_schemes._needsWallDistance', exc); logger.debug('turbulence model probe failed; keeping wallDist',
                         exc_info=True)
            return True

    def _is_rotating_zone_multiphase_euler(self) -> bool:
        try:
            if not RegionDB.isEulerEulerRegion(self._rname, self._db):
                return False
            from foamflow.coredb.cell_zone_db import ZoneType, CellZoneDB
            for czid in self._db.getCellZonesByType(self._rname, ZoneType.MRF.value):
                if self._db.getValue(CellZoneDB.getXPath(czid) + '/name') == 'rotatingZone':
                    return True
        except Exception as exc:
            writer_fault('fv_schemes._is_rotating_zone_multiphase_euler', exc); logger.debug('rotatingZone multiphaseEuler scheme probe failed', exc_info=True)
        return False

    def _generateRotatingZoneMultiphaseEuler(self):
        self._data = {
            # FF-0130. This was a literal 'Euler' with no condition on it at
            # all, so it discarded the time selection three ways: localEuler,
            # secondOrderImplicit, and the steady case (for which
            # allRoundSolver() is true here, so the sibling path emits
            # localEuler). Every non-rotating multiphaseEuler case already
            # reaches _constructDdtSchemes() through _generateFluid, so this is
            # the family's own answer, not a new combination.
            'ddtSchemes': self._constructDdtSchemes(),
            'gradSchemes': {
                'default': 'Gauss linear',
                'limited': 'cellLimited Gauss linear 1',
                'grad(U)': '$limited',
                'grad(k)': '$limited',
                'grad(omega)': '$limited',
            },
            'divSchemes': {
                'default': 'none',
                'div(phi,alpha)': 'Gauss vanLeer',
                'div(alphaRhoPhi,U)': 'Gauss linearUpwind limited',
                'div(phi,U)': 'Gauss linearUpwind limited',
                'div(alphaRhoPhi,K)': 'Gauss limitedLinear 1', '"div\\(alphaRhoPhi,(h|e)\\)"': 'Gauss limitedLinear 1',  # FA-RG5-1
                'div(alphaRhoPhi,(p|rho))': 'Gauss limitedLinear 1',
                'turbulence': 'Gauss limitedLinear 1',
                'div(alphaRhoPhi,k)': '$turbulence',
                'div(alphaRhoPhi,omega)': '$turbulence', 'div(alphaRhoPhi,epsilon)': '$turbulence',  # FA-RG5-1
                'div((((alpha*rho)*nuEff)*dev2(T(grad(U)))))': 'Gauss linear',
            },
            'laplacianSchemes': {
                'default': 'Gauss linear corrected'
            },
            'interpolationSchemes': {
                'default': 'linear'
            },
            'snGradSchemes': {
                'default': 'corrected'
            },
            'wallDist': {
                'method': 'meshWave'
            },
        }

    def _generateShockFluid(self):
        """fvSchemes for shockFluid — KT/KNP central-upwind."""
        # Honor an explicit Local Time Stepping selection (time == 'localEuler')
        # even for a transient case: high-Mach/rarefied shockFluid runs
        # (e.g. biconic25-55Run35) are pseudo-transient LTS marches whose global
        # Courant number is >> 1, so a fixed-step Euler ddt FPEs. fvSolution
        # already emits the matching maxCo/maxDeltaT/rDeltaT LTS controls.
        try:
            _time = self._db.getValue('/numericalConditions/discretizationSchemes/time')
        except (LookupError, ValueError, TypeError):
            _time = ''
        if _time == 'localEuler':
            _ddt = {'default': 'localEuler'}
        else:
            _ddt = {'default': 'Euler' if GeneralDB.isTimeTransient() else 'localEuler'}
        self._data = {
            'ddtSchemes': _ddt,
            'gradSchemes': {
                'default': 'Gauss linear'
            },
            # WB-042: the div and reconstruct entries follow the Numerical
            # page (see _shockFluidDivSchemes / _shockFluidReconstruct at the
            # end of this module). shockFluid convects with fvc::div of the
            # assembled fluxes (v13 shockFluid momentumPredictor.C:52,
            # thermophysicalPredictor.C:56, correctDensity.C:38), so no
            # div(phi,U|e|K) is ever looked up and none is written; only the
            # turbulence div terms and the KT/KNP face reconstruction remain.
            # Tutorial reference: shockFluid/diffuserIntake (limitedLinear 1).
            'divSchemes': _shockFluidDivSchemes(self),
            'laplacianSchemes': {
                'default': 'Gauss linear corrected'
            },
            'interpolationSchemes': {
                'default': 'linear',
                # reconstruct(rho|U|T): Energy / Momentum combos; the page
                # default secondOrderUpwind keeps vanLeer / vanLeerV.
                **_shockFluidReconstruct(self),
            },
            'snGradSchemes': {
                'default': 'corrected'
            },
            'wallDist': {
                'method': 'meshWave'
            }
        }

    def _timeScheme(self):
        """The one global time-scheme leaf, read defensively.

        FF-0130: six generators decide a ddtSchemes default and three of them
        used to reach this leaf. The other three now either call
        _constructDdtSchemes() or read it through here to decline it by name.
        """
        try:
            return self._db.getValue(
                '/numericalConditions/discretizationSchemes/time')
        except (LookupError, ValueError, TypeError):
            logger.debug('time scheme lookup failed', exc_info=True)
            return ''

    def _constructDdtSchemes(self):
        time = self._timeScheme()

        ddtSchemes = {}
        # Local Time Stepping (LTS): a pseudo-transient march to steady state
        # using per-cell local time steps. Selected explicitly via the time
        # scheme (independent of the transient/steady flag), e.g.
        # multicomponentFluid/counterFlowFlame2DLTS. fvSolution supplies the
        # rDeltaT smoothing/damping controls.
        if time == 'localEuler':
            return {'default': 'localEuler'}
        if GeneralDB.isTimeTransient():
            if time == 'firstOrderImplicit':
                ddtSchemes = {
                    'default': 'Euler'
                }
            elif time == 'secondOrderImplicit':
                ddtSchemes = {
                    'default': 'backward'
                }
        else:
            if allRoundSolver(self._rname):  # this solver is able to solve both steady and transient
                ddtSchemes = {
                    'default': 'localEuler'
                }
            else:
                ddtSchemes = {
                    'default': 'steadyState'
                }

        return ddtSchemes



    def _constructDivSchemes(self):
        energyModel = 'on' if __import__('foamflow.openfoam.v13.solved_equations', fromlist=['x']).solves_energy(self._db) else 'off'  # T8-S2 D5: the module decides (fluid.C:56)
        multiphaseModel = _regionMultiphaseModel(self._rname, self._db)
        speciesModel = self._db.getValue('/models/speciesModels')

        momentum = self._db.getValue('/numericalConditions/discretizationSchemes/momentum')
        energy = self._db.getValue('/numericalConditions/discretizationSchemes/energy')
        turbulentKineticEnergy = self._db.getValue('/numericalConditions/discretizationSchemes/turbulentKineticEnergy')
        volumeFraction = self._db.getValue('/numericalConditions/discretizationSchemes/volumeFraction')

        # prepend 'bounded' prefix for steady-only solvers
        if not GeneralDB.isTimeTransient() and not allRoundSolver(self._rname):
            bounded = 'bounded '
        else:
            bounded = ''

        # psi coefficient of the TVD limitedLinear scheme (2026-06-12,
        # Tests 9/10: forwardStep needs limitedLinear 1 for energy/transonic
        # fluxes; buoyantCavity needs bounded limitedLinear 0.2 throughout).
        try:
            limitedLinearCoeff = self._db.getValue(
                '/numericalConditions/discretizationSchemes/limitedLinearCoefficient')
        except LookupError:
            limitedLinearCoeff = '1'
        if not limitedLinearCoeff:
            limitedLinearCoeff = '1'
        limitedLinear = f'Gauss limitedLinear {limitedLinearCoeff}'

        divSchemes = {
            'default': 'Gauss linear',
            #'default': 'none',
            'div(((rho*nuEff)*dev2(T(grad(U)))))': 'Gauss linear',
            'div(phi,Yi_h)': 'Gauss upwind',
            'div(phi,age)': 'bounded Gauss linearUpwind momentumReconGrad'
        }

        if momentum == 'firstOrderUpwind':
            divSchemes.update({
                'div(phi,U)': f'{bounded}Gauss upwind',
                'div(rhoPhi,U)': f'{bounded}Gauss upwind',
                'div(phiNeg,U)': f'{bounded}Gauss upwind',
                'div(phiPos,U)': f'{bounded}Gauss upwind'
            })
        elif momentum == 'secondOrderUpwind':
            divSchemes.update({
                'div(phi,U)': f'{bounded}Gauss linearUpwind momentumReconGrad',
                'div(rhoPhi,U)': f'{bounded}Gauss linearUpwind momentumReconGrad',
                'div(phiNeg,U)': f'{bounded}Gauss MinmodV',
                'div(phiPos,U)': f'{bounded}Gauss MinmodV'
            })
        elif momentum == 'limitedLinear':
            divSchemes.update({
                'div(phi,U)': f'{bounded}{limitedLinear}',
                'div(rhoPhi,U)': f'{bounded}{limitedLinear}',
                'div(phiNeg,U)': f'{bounded}{limitedLinear}',
                'div(phiPos,U)': f'{bounded}{limitedLinear}'
            })
        elif momentum in ('vanLeer', 'vanLeerV'):
            divSchemes.update({
                'div(phi,U)': f'{bounded}Gauss vanLeerV',
                'div(rhoPhi,U)': f'{bounded}Gauss vanLeerV',
                'div(phiNeg,U)': f'{bounded}Gauss vanLeerV',
                'div(phiPos,U)': f'{bounded}Gauss vanLeerV'
            })
        elif momentum in _MOMENTUM_TUTORIAL_SCHEMES:
            # GG-003/454 limitedLinearV, GG-029 LUST, GG-102 vanAlbadaV,
            # GG-030 the tutorial linearUpwind grad(U).
            _u = _MOMENTUM_TUTORIAL_SCHEMES[momentum].format(psi=limitedLinearCoeff)
            divSchemes.update({k: f'{bounded}{_u}' for k in (
                'div(phi,U)', 'div(rhoPhi,U)', 'div(phiNeg,U)', 'div(phiPos,U)')})

        if turbulentKineticEnergy == 'firstOrderUpwind':
            divSchemes.update({
                'div(phi,k)':        f'{bounded}Gauss upwind',
                'div(rhoPhi,k)':     f'{bounded}Gauss upwind',
                'div(phi,epsilon)':  f'{bounded}Gauss upwind',
                'div(rhoPhi,epsilon)': f'{bounded}Gauss upwind',
                'div(phi,omega)':    f'{bounded}Gauss upwind',
                'div(rhoPhi,omega)':   f'{bounded}Gauss upwind',
                'div(phi,nuTilda)':  f'{bounded}Gauss upwind',
                'div(rhoPhi,nuTilda)': f'{bounded}Gauss upwind',
                'div(phi,gammaInt)': f'{bounded}Gauss upwind',
                'div(rhoPhi,gammaInt)': f'{bounded}Gauss upwind',
                'div(phi,ReThetat)': f'{bounded}Gauss upwind',
                'div(rhoPhi,ReThetat)': f'{bounded}Gauss upwind',
            })
        elif turbulentKineticEnergy == 'secondOrderUpwind':
            divSchemes.update({
                'div(phi,k)':        f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,k)':     f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(phi,epsilon)':  f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,epsilon)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(phi,omega)':    f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,omega)':   f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(phi,nuTilda)':  f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,nuTilda)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(phi,gammaInt)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,gammaInt)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(phi,ReThetat)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
                'div(rhoPhi,ReThetat)': f'{bounded}Gauss linearUpwind turbulenceReconGrad',
            })
        elif turbulentKineticEnergy == 'limitedLinear':
            divSchemes.update({
                'div(phi,k)':        f'{bounded}{limitedLinear}',
                'div(rhoPhi,k)':     f'{bounded}{limitedLinear}',
                'div(phi,epsilon)':  f'{bounded}{limitedLinear}',
                'div(rhoPhi,epsilon)': f'{bounded}{limitedLinear}',
                'div(phi,omega)':    f'{bounded}{limitedLinear}',
                'div(rhoPhi,omega)':   f'{bounded}{limitedLinear}',
                'div(phi,nuTilda)':  f'{bounded}{limitedLinear}',
                'div(rhoPhi,nuTilda)': f'{bounded}{limitedLinear}',
                'div(phi,gammaInt)': f'{bounded}{limitedLinear}',
                'div(rhoPhi,gammaInt)': f'{bounded}{limitedLinear}',
                'div(phi,ReThetat)': f'{bounded}{limitedLinear}',
                'div(rhoPhi,ReThetat)': f'{bounded}{limitedLinear}',
            })
        elif turbulentKineticEnergy in ('vanLeer', 'vanAlbada'):  # GG-102 vanAlbada
            _t = f'{bounded}Gauss {turbulentKineticEnergy}'
            divSchemes.update({
                'div(phi,k)':        _t,
                'div(rhoPhi,k)':     _t,
                'div(phi,epsilon)':  _t,
                'div(rhoPhi,epsilon)': _t,
                'div(phi,omega)':    _t,
                'div(rhoPhi,omega)':   _t,
                'div(phi,nuTilda)':  _t,
                'div(rhoPhi,nuTilda)': _t,
                'div(phi,gammaInt)': _t,
                'div(rhoPhi,gammaInt)': _t,
                'div(phi,ReThetat)': _t,
                'div(rhoPhi,ReThetat)': _t,
            })

        if energyModel != 'off':
            # 'e' entries (sensibleInternalEnergy runs solve for e, not h)
            # were missing entirely — added 2026-06-12 (Test 9 forwardStep).
            if energy == 'firstOrderUpwind':
                divSchemes.update({
                    'div(phi,h)': f'{bounded}Gauss upwind',
                    'div(rhoPhi,h)': f'{bounded}Gauss upwind',
                    'div(phiNeg,h)': f'{bounded}Gauss upwind',
                    'div(phiPos,h)': f'{bounded}Gauss upwind',
                    'div(phi,e)': f'{bounded}Gauss upwind',
                    'div(rhoPhi,e)': f'{bounded}Gauss upwind',
                    'div(phiNeg,e)': f'{bounded}Gauss upwind',
                    'div(phiPos,e)': f'{bounded}Gauss upwind',
                    'div(phi,K)': f'{bounded}Gauss upwind',
                    'div(rhoPhi,K)': f'{bounded}Gauss upwind',
                    'div(phiNeg,K)': f'{bounded}Gauss upwind',
                    'div(phiPos,K)': f'{bounded}Gauss upwind'
                })
            elif energy == 'secondOrderUpwind':
                divSchemes.update({
                    'div(phi,h)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(rhoPhi,h)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(phiNeg,h)': f'{bounded}Gauss Minmod',
                    'div(phiPos,h)': f'{bounded}Gauss Minmod',
                    'div(phi,e)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(rhoPhi,e)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(phiNeg,e)': f'{bounded}Gauss Minmod',
                    'div(phiPos,e)': f'{bounded}Gauss Minmod',
                    'div(phi,K)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(rhoPhi,K)': f'{bounded}Gauss linearUpwind energyReconGrad',
                    'div(phiNeg,K)': f'{bounded}Gauss Minmod',
                    'div(phiPos,K)': f'{bounded}Gauss Minmod',
                    'div(phid_neg,p)': f'{bounded}Gauss Minmod',
                    'div(phid_pos,p)': f'{bounded}Gauss Minmod'
                })
            elif energy == 'limitedLinear':
                divSchemes.update({
                    'div(phi,h)': f'{bounded}{limitedLinear}',
                    'div(rhoPhi,h)': f'{bounded}{limitedLinear}',
                    'div(phiNeg,h)': f'{bounded}{limitedLinear}',
                    'div(phiPos,h)': f'{bounded}{limitedLinear}',
                    'div(phi,e)': f'{bounded}{limitedLinear}',
                    'div(rhoPhi,e)': f'{bounded}{limitedLinear}',
                    'div(phiNeg,e)': f'{bounded}{limitedLinear}',
                    'div(phiPos,e)': f'{bounded}{limitedLinear}',
                    'div(phi,K)': f'{bounded}{limitedLinear}',
                    'div(rhoPhi,K)': f'{bounded}{limitedLinear}',
                    'div(phiNeg,K)': f'{bounded}{limitedLinear}',
                    'div(phiPos,K)': f'{bounded}{limitedLinear}'
                })
            elif energy in ('vanLeer', 'vanAlbada'):  # GG-102 vanAlbada
                _e = f'{bounded}Gauss {energy}'
                divSchemes.update({
                    'div(phi,h)': _e,
                    'div(rhoPhi,h)': _e,
                    'div(phiNeg,h)': _e,
                    'div(phiPos,h)': _e,
                    'div(phi,e)': _e,
                    'div(rhoPhi,e)': _e,
                    'div(phiNeg,e)': _e,
                    'div(phiPos,e)': _e,
                    'div(phi,K)': _e,
                    'div(rhoPhi,K)': _e,
                    'div(phiNeg,K)': _e,
                    'div(phiPos,K)': _e
                })

            # compressibleVoF convects energy with the PHASE flux: the solver
            # looks up div(alphaRhoPhi,e) / div(alphaRhoPhi,T) (and div(phi,p)
            # for the pressure-work term). Without these entries the energy
            # equation silently falls back to `default Gauss linear` —
            # unbounded central differencing — and the first pressure wave
            # drives T negative (depthCharge2D/3D, angledDuct). Mirror the
            # user-selected energy scheme onto the phase-flux names.
            from foamflow.openfoam.solver import findSolver
            _cmd = findSolver(self._rname)
            if _cmd and _cmd.solver_module in ('compressibleVoF', 'compressibleMultiphaseVoF'):
                for _x in ('h', 'e', 'K'):
                    _s = divSchemes.get(f'div(phi,{_x})')
                    if _s:
                        divSchemes[f'div(alphaRhoPhi,{_x})'] = _s
                _se = divSchemes.get('div(phi,e)') or divSchemes.get('div(phi,h)')
                if _se:
                    divSchemes['div(alphaRhoPhi,T)'] = _se
                    divSchemes.setdefault('div(phi,p)', _se)

        # Transonic/supersonic pressure-flux schemes (2026-06-12, Test 9):
        # when the PIMPLE 'transonic yes;' path is active (compressible case
        # with supersonic in/outflow boundaries), the pressure equation needs
        # div(phid,p) and div(phi,(p|rho)) schemes (cf. tutorials/fluid/
        # forwardStep). Bounded TVD limitedLinear 1 matches the tutorial and
        # is unconditionally stable.
        if GeneralDB.isCompressible():
            try:
                from foamflow.services.boundary.boundary_service import BoundaryService
                from foamflow.coredb.boundary_db import BoundaryDB as _BDB, BoundaryType as _BT
                for _bm in BoundaryService.getBoundariesIn(self._rname):
                    _btype = _BDB.getBoundaryType(_bm.boundary.bcid)
                    if _btype in (_BT.SUPERSONIC_INFLOW, _BT.SUPERSONIC_OUTFLOW):
                        divSchemes['div(phid,p)'] = 'Gauss limitedLinear 1'
                        divSchemes['div(phi,(p|rho))'] = 'Gauss limitedLinear 1'
                        # A strong (Mach>1) shock diverges with the 2nd-order
                        # linearUpwind/reconGrad convection the default path uses
                        # (forwardStep: p -> 1e21 at step 1). Match the transonic
                        # tutorials: 1st-order upwind for U, bounded limitedLinear
                        # for energy/kinetic-energy convection.
                        if momentum == 'secondOrderUpwind': divSchemes['div(phi,U)'] = divSchemes['div(rhoPhi,U)'] = 'Gauss upwind'
                        if energy == 'secondOrderUpwind': divSchemes['div(phi,e)'] = divSchemes['div(phi,K)'] = limitedLinear
                        # FA-A23-6: only the default second-order linearUpwind/reconGrad is replaced; an
                        # explicit Momentum / Energy choice is kept (fvSchemes.C:131 reads it as given).
                        break
            except Exception:
                import logging
                logging.getLogger(__name__).exception(
                    'Failed to determine transonic div schemes; skipping.')
            if _optionalScheme(self._db, 'pressureFlux') == 'limitedLinear':  # GG-032
                divSchemes['div(phid,p)'] = limitedLinear

        if multiphaseModel != 'off':
            cAlpha = self._db.getValue(
                _mpNumerics(self._rname)
                + '/phaseInterfaceCompressionFactor')
            from foamflow.coredb.region_db import RegionDB
            secondaries = RegionDB.getSecondaryMaterials(self._rname)
            if multiphaseModel in ('volumeOfFluid', 'compressibleVoF'):
                is_multiphase_vof = __import__('foamflow.openfoam.solver', fromlist=['x']).vof_phase_count(self._rname) > 2  # T8-S2 D10: the phase count findSolver uses, every VoF model
                if is_multiphase_vof:
                    divSchemes['div(phi,alpha)'] = 'Gauss upwind' if volumeFraction == 'firstOrderUpwind' else 'Gauss vanLeer'  # FA-A23-4
                    divSchemes['div(phirb,alpha)'] = 'Gauss linear'
                else:
                    if volumeFraction == 'firstOrderUpwind':
                        divSchemes['div(phi,alpha)'] = (
                            f'Gauss interfaceCompression upwind {cAlpha}')
                    else:
                        divSchemes['div(phi,alpha)'] = (
                            f'Gauss interfaceCompression vanLeer {cAlpha}')
            elif multiphaseModel == 'driftFlux':
                if volumeFraction == 'firstOrderUpwind':
                    divSchemes['div(phi,alpha)'] = 'Gauss upwind'
                else:
                    divSchemes['div(phi,alpha)'] = 'Gauss vanLeer'

        scalarScheme = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/discretizationSchemes/scalar')
        if scalarScheme == 'firstOrderUpwind':
            divSchemes['div(phi,scalar)'] = f'{bounded}Gauss upwind'
            divSchemes['div(phi,age)'] = f'{bounded}Gauss upwind'
        elif scalarScheme == 'vanLeer':
            divSchemes['div(phi,scalar)'] = f'{bounded}Gauss vanLeer'
            divSchemes['div(phi,age)'] = f'{bounded}Gauss vanLeer'
        elif scalarScheme == 'limitedLinear':  # GG-031
            divSchemes['div(phi,scalar)'] = f'{bounded}{limitedLinear}'
            divSchemes['div(phi,age)'] = f'{bounded}{limitedLinear}'
        else:
            divSchemes['div(phi,scalar)'] = f'{bounded}Gauss linearUpwind momentumReconGrad'
            divSchemes['div(phi,age)'] = f'{bounded}Gauss linearUpwind momentumReconGrad'

        if ModelsDB.isSpeciesModelOn():
            speciesScheme = self._db.getValue(f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/discretizationSchemes/species')
            if speciesScheme == 'firstOrderUpwind':
                speciesDivSchemes = f'{bounded}Gauss upwind'
            elif speciesScheme == 'vanLeer':
                speciesDivSchemes = f'{bounded}Gauss vanLeer'
            else:
                speciesDivSchemes = self._speciesTvdScheme(speciesScheme, bounded, limitedLinear, divSchemes)

            # FF-0123: removed the inert per-specie div(phi,<specie>) keys.
            _speciesOnYiHOrSelection(self, speciesScheme, speciesDivSchemes, bounded, divSchemes)

        # Euler-Euler specific divergence schemes
        if multiphaseModel == 'eulerEuler':
            from foamflow.coredb.region_db import RegionDB
            # Phase transport on the GENERIC key, valued from the page (GG-779):
            # v13 lookupScheme retries a miss with the `.group` suffixes
            # filtered out (fvSchemes.C:251-271), so div(alphaRhoPhi,U) serves
            # every phase -- all 27 multiphaseEuler tutorials write it so. The
            # per-phase literals this replaced shadowed both the page and an
            # Advanced Schemes div(alphaRhoPhi,U) row. Turbulence keys the
            # model does not solve are pruned like their phi twins.
            for _x in ('U', 'h', 'e', 'K', 'k', 'epsilon', 'omega', 'nuTilda'):
                if _x in ('h', 'e', 'K') and energyModel == 'off':
                    continue
                _s = divSchemes.get(f'div(phi,{_x})')
                if _s:
                    divSchemes[f'div(alphaRhoPhi,{_x})'] = _s

            # IATE interfacial-area transport: kappai takes the case's scalar scheme, as the v13 tutorials do
            # (F5610 F10; Grossetete/wallBoilingIATE linearUpwind limited; helper at the end of this module)
            for pname in RegionDB.eulerIATEPhases(self._rname):
                divSchemes[f'div(phi.{pname},kappai.{pname})'] = _iateKappaiScheme(divSchemes)

            # AUD-129: size-group fractions f<i>.<phase> are convected with
            # alphaPhi; pipeBend and bubblePipe ship limitedLinear 1 for them.
            if _regionPbeOn(self._rname, self._db):
                                 # MRMP: the region's own population balance switch
                divSchemes[r'"div\(alphaPhi,f.*\)"'] = 'Gauss limitedLinear 1'

            # Phase-fraction convection — every multiphaseEuler tutorial ships
            # bounded vanLeer for these; without them a stiff case (packed
            # bed) drives a moving-phase fraction to 0 and the phase-sum
            # normalisation divides by zero.
            divSchemes['div(phi,alpha)'] = 'Gauss upwind' if volumeFraction == 'firstOrderUpwind' else 'Gauss vanLeer'  # FA-A23-4
            divSchemes['div(phir,alpha,alpha)'] = divSchemes['div(phi,alpha)']

        # Add radiation div scheme for fvDOM model
        if ModelsDB.isRadiationModelOn() and ModelsDB.getRadiationModel() == RadiationModel.FVDOM:
            divSchemes['div(Ji,Ii_h)'] = 'Gauss linearUpwind grad(Ii_h)'

        # Premixed Xi workflow divergence schemes overrides
        workflow = self._db.getValue('/models/speciesCombustionWorkflow/workflowType')
        if workflow == 'premixedXi':
            divSchemes['default'] = 'Gauss upwind'
            divSchemes['div(phiXi,Xi)'] = 'Gauss limitedLinear 1'
            divSchemes['div(phiSt,b)'] = 'Gauss limitedLinear01 1'
            divSchemes['div(U)'] = 'Gauss linear'
            divSchemes['div((Su*n))'] = 'Gauss linear'
            divSchemes['div((U+((Su*Xi)*n)))'] = 'Gauss linear'

        return self._pruneInactiveDivSchemes(
            divSchemes, multiphaseModel, speciesModel)

    # Fields that appear as div(<flux>,<field>) only when the turbulence model
    # actually transports them.
    _TURBULENCE_DIV_FIELDS = frozenset({
        'k', 'epsilon', 'omega', 'nuTilda', 'gammaInt', 'ReThetat',
        'R', 'v2', 'f', 'q', 'zeta', 'kl', 'kt', 'km', 'epsilonm',
        'flm', 'fmm',
    })

    # Only these two families transport turbulence on the mass flux. Measured
    # over all 279 OpenFOAM 13 tutorial fvSchemes files: div(rhoPhi,k|epsilon|
    # omega) occurs 16 times and every occurrence is incompressibleDriftFlux
    # (dahl, mixerVessel2DMRF, tank3D) or compressibleVoF (ballValve, damBreak,
    # throttle, angledDuct). incompressibleVoF uses div(phi,k) -- momentum rides
    # rhoPhi, turbulence rides phi.
    _RHOPHI_TURBULENCE_MODELS = frozenset({'driftFlux', 'compressibleVoF'})
    _RHOPHI_TURBULENCE_MODULES = frozenset({
        'compressibleVoF', 'compressibleMultiphaseVoF', 'incompressibleDriftFlux'})

    # MRMP: the module of THIS region (system/<region>/fvSchemes)
    def _solverModule(self) -> str:
        """The v13 solver module this case resolves to, '' when unknown."""
        try:
            from foamflow.openfoam.solver import findSolver
            return getattr(findSolver(self._rname), 'solver_module', '') or ''
        except Exception as exc:
            writer_fault('fv_schemes._solverModule', exc); logger.debug('solver module probe failed', exc_info=True)
            return ''

    # Momentum rides the MASS flux in the VoF/drift-flux families and the
    # volumetric flux everywhere else, and the two are mutually exclusive: of
    # the 279 v13 tutorial fvSchemes files, 52 use div(phi,U) and 52 use
    # div(rhoPhi,U), and NOT ONE contains both. div(rhoPhi,U) belongs to
    # incompressibleVoF (33), compressibleVoF (8), incompressibleMultiphaseVoF
    # (4), incompressibleDriftFlux (3) and compressibleMultiphaseVoF (1);
    # div(phi,U) to incompressibleFluid, fluid, multiphaseEuler, XiFluid,
    # multicomponentFluid and the rest.
    _RHOPHI_MOMENTUM_MODELS = frozenset({
        'volumeOfFluid', 'compressibleVoF', 'driftFlux',
    })

    def _activeTurbulenceFields(self):
        """Names of the turbulence fields this model actually solves.

        Returns None when the model cannot be determined, which keeps the old
        emit-everything behaviour -- pruning a field that IS transported would
        silently hand it the `default` scheme, so an unknown model must not
        prune.
        """
        try:
            from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
            from foamflow.openfoam.v13.turbulence_fields import get_turbulence_fields
            return set(get_turbulence_fields(
                TurbulenceModelsDB.getModelKey(),
                energy_on=ModelsDB.isEnergyModelOn()))
        except Exception as exc:
            writer_fault('fv_schemes._activeTurbulenceFields', exc); logger.debug('turbulence field probe failed; keeping the full '
                         'div-scheme package', exc_info=True)
            return None

    def _addPhaseTurbulenceDivSchemes(self, divSchemes):
        """MA-016: div(alphaPhi.<phase>,<field>.<phase>) with the scheme the
        region-wide field would get; nothing unless a phase carries its own model
        (incompressibleVoF only)."""
        try:
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.stress_model_db import StressModelDB
            from foamflow.openfoam.boundary_conditions.phase_turbulence_fields import PHASE_MODEL_FIELDS
            module = self._solverModule()
            # AUD-013: compressibleVoF builds phaseCompressible models per phase
            # (compressibleInterPhaseTransportModel.C), whose flux is
            # alphaRhoPhi.<phase>; the other mass-flux modules have no per-phase
            # model.
            compressible = module == 'compressibleVoF'
            if module not in ('incompressibleVoF', 'compressibleVoF'):  # FA-RG2-18: per-phase transport is VoF-only
                return
            flux = 'alphaRhoPhi' if compressible else 'alphaPhi'
            sources = ('rhoPhi', 'phi') if compressible else ('phi',)
            rname = self._rname or ''
            for mid in StressModelDB.phaseMaterials(rname):
                model = StressModelDB.effectivePhaseTurbulence(mid)
                if not model:
                    continue
                name = MaterialDB.getOpenfoamName(mid)
                for field in PHASE_MODEL_FIELDS[model]:
                    scheme = None
                    for src in sources:
                        scheme = divSchemes.get(f'div({src},{field})')
                        if scheme is not None:
                            break
                    if scheme is not None:
                        divSchemes[f'div({flux}.{name},{field}.{name})'] = scheme
        except (LookupError, AttributeError, ValueError, TypeError):
            logger.debug('per-phase turbulence div schemes skipped', exc_info=True)

    def _pruneInactiveDivSchemes(self, divSchemes, multiphaseModel, speciesModel):
        """Drop div entries for fields this case does not have.

        The writer builds a superset so that no term is ever missing. That is
        safe but it is not what the tutorials contain: a laminar damBreak was
        being handed schemes for k, epsilon, omega, nuTilda, gammaInt and
        ReThetat, for species it does not transport, and for two fluxes
        (`phiNeg`/`phiPos`) that do not appear anywhere in the OpenFOAM 13
        tutorial corpus. Certification compares the generated config against the
        tutorial, so unused entries are not free -- they are 20+ spurious
        differences per case.

        Removal is safe while `divSchemes['default']` remains a real scheme:
        anything wrongly pruned falls back to the default rather than fatalling.
        The gate is nonetheless kept conservative -- when the turbulence model
        cannot be resolved, nothing is pruned.
        """
        import re

        active = self._activeTurbulenceFields()
        # The page stores compressibleVoF as `volumeOfFluid` + a compressible
        # flow type; the registry resolves that to the compressibleVoF module,
        # whose momentum transport is built on rhoPhi (v13 compressibleVoF.C:
        # 111-116; compressibleMultiphaseVoF.C:84-88). Keyed on the raw string
        # alone, div(rhoPhi,k|epsilon|omega) was pruned (WB-075, GG-297).
        rhoPhiTurbulence = (multiphaseModel in self._RHOPHI_TURBULENCE_MODELS
                            or self._solverModule() in self._RHOPHI_TURBULENCE_MODULES)

        # MA-016: a VoF phase with its own RAS/LES model transports k/epsilon/omega
        # on the phase flux alphaPhi.<phase> (phaseIncompressible kEpsilon/kOmegaSST/
        # kEqn: fvm::div(alphaRhoPhi, field), alphaRhoPhi = alphaPhi.<phase>).
        self._addPhaseTurbulenceDivSchemes(divSchemes)

        # MOD-008: dynamicLagrangian transports flm and fmm like k
        # (dynamicLagrangian.C:186-217); give them k's scheme before pruning.
        if active is not None and 'flm' in active:
            for _flux in ('phi', 'rhoPhi'):
                _k = divSchemes.get(f'div({_flux},k)')
                if _k is not None:
                    divSchemes[f'div({_flux},flm)'] = _k
                    divSchemes[f'div({_flux},fmm)'] = _k

        # ReynoldsStress models (LRR, SSG, DeardorffDiffStress) transport R like k
        # (ReynoldsStress.C fvm::div(alphaRhoPhi, R); tutorial ductSecondaryFlow
        # sets `div(phi,R) $turbulence`).
        if active is not None and 'R' in active:
            for _flux in ('phi', 'rhoPhi'):
                _k = divSchemes.get(f'div({_flux},k)')
                if _k is not None:
                    divSchemes[f'div({_flux},R)'] = _k

        # FA-RG5-4: linearViscousStress builds the dev2 term with
        # fvc::dotInterpolate, never a div scheme (linearViscousStress.C:82,108).
        for key in [k for k in divSchemes if 'nuEff' in k and 'dev2' in k]:
            del divSchemes[key]

        for key in list(divSchemes):
            parsed = re.fullmatch(r'div\(([A-Za-z_][\w]*),([A-Za-z_][\w.]*)\)', key)
            if not parsed:
                continue
            flux, field = parsed.groups()

            # phiNeg/phiPos are density-based (Kurganov) split fluxes. v13's
            # shockFluid module builds its own fvSchemes and does not use them;
            # a grep over all 279 tutorial fvSchemes files finds zero uses.
            if flux in ('phiNeg', 'phiPos'):
                del divSchemes[key]
                continue
            # FA-RG3-12: no v13 source names phid_neg/phid_pos; energy is never
            # convected on rhoPhi, and only the compressible VoF modules read
            # div(rhoPhi,K) (compressibleVoF/thermophysicalPredictor.C:83).
            if (flux in ('phid_neg', 'phid_pos')
                    or (flux == 'rhoPhi' and field in ('h', 'e'))
                    or (flux == 'rhoPhi' and field == 'K'
                        and self._solverModule() not in (
                            'compressibleVoF', 'compressibleMultiphaseVoF'))):
                del divSchemes[key]
                continue

            if field in self._TURBULENCE_DIV_FIELDS:
                if active is not None and field not in active:
                    del divSchemes[key]
                elif flux == 'rhoPhi' and not rhoPhiTurbulence:
                    del divSchemes[key]

        # Momentum: keep the flux this family actually assembles, drop the twin.
        # Both were always emitted, so a VoF case carried a div(phi,U) the solver
        # never reads and a single-phase case a div(rhoPhi,U) it never reads.
        if multiphaseModel in self._RHOPHI_MOMENTUM_MODELS:
            divSchemes.pop('div(phi,U)', None)
        else:
            divSchemes.pop('div(rhoPhi,U)', None)

        # div(phi,scalar) exists for FoamFlow's user-defined scalar transport --
        # it appears in no OpenFOAM 13 tutorial, because none of them declares a
        # user scalar. Emit it only when the case actually has one.
        try:
            if not self._db.getUserDefinedScalars():
                divSchemes.pop('div(phi,scalar)', None)
            else:  # GG-333 / WB-115: schemesField <field> scalars
                from foamflow.openfoam.system.scalar_transport import apply_to_div_schemes
                apply_to_div_schemes(self._db, divSchemes)
        except Exception as exc:
            writer_fault('fv_schemes._pruneInactiveDivSchemes', exc); logger.debug('user-scalar probe failed; keeping div(phi,scalar)',
                         exc_info=True)

        # Species enthalpy flux: only meaningful with a species/reaction model.
        if speciesModel == 'off' and not ModelsDB.isSpeciesModelOn() and self._solverModule() != 'multicomponentFluid':  # T8-S5 P4: multicomponentFluid reads div(phi,Yi_h) for he even with no species (thermophysicalPredictor.C:32-41; a thermo cloud on a pure carrier)
            divSchemes.pop('div(phi,Yi_h)', None)

        # 'age' is a steady-state post-processing field -- getAvailableFields()
        # offers it only when the run is not transient.
        if GeneralDB.isTimeTransient():
            divSchemes.pop('div(phi,age)', None)

        return divSchemes

    # Override family -> the fvSchemes sub-dictionary it edits.
    _OVERRIDE_FAMILIES = {
        'grad': 'gradSchemes',
        'div': 'divSchemes',
        'laplacian': 'laplacianSchemes',
        'snGrad': 'snGradSchemes',
        'interpolation': 'interpolationSchemes',
        'ddt': 'ddtSchemes',
        'd2dt2': 'd2dt2Schemes',  # GG-100
        'wallDist': 'wallDist',  # GG-202: wallDist { correctWalls, nRequired }
        'fluxRequired': 'fluxRequired',  # BFS-085: fluxRequired { default no; p; }
    }

    # Terms the writer lists ONLY because the section default is `none`, where
    # an unlisted term is a fatal. Once the user's Advanced Schemes table gives
    # that section a real default, the default covers the term and the literal
    # here becomes an override the user never asked for: beamEndLoad asks for
    # `div default Gauss cubic` and `laplacian default Gauss linear uncorrected`
    # and was silently getting `Gauss linear` / `corrected` on these two terms.
    _DEFAULT_COVERED_ENTRIES = (
        ('divSchemes', 'div(sigmaD)'),
        ('laplacianSchemes', 'laplacian(DD,D)'),
    )

    def _pruneDefaultCoveredEntries(self):
        """Drop a writer-supplied term the section default already covers.

        Runs AFTER the overrides so it sees the default the user actually chose,
        and never touches a term the user set explicitly in the Advanced Schemes
        table — that is a deliberate per-term choice.
        """
        if not self._data:
            return
        try:
            authored = {(self._OVERRIDE_FAMILIES.get(o['family']), schemeKeyword(o['key']))
                        for o in NumericalDB.iterSchemeOverrides(self._db)}
        except Exception as exc:
            writer_fault('fv_schemes._pruneDefaultCoveredEntries', exc); logger.debug('scheme overrides unavailable; pruning nothing', exc_info=True)
            return
        for section, key in self._DEFAULT_COVERED_ENTRIES:
            block = self._data.get(section)
            if not isinstance(block, dict) or key not in block:
                continue
            if (section, key) in authored:
                continue
            if str(block.get('default', '')).strip() not in ('', 'none'):
                del block[key]

    def _applySchemeOverrides(self):
        """Let the user's Advanced Schemes table win over the computed package.

        Applied to the assembled `self._data`, from `build()`, rather than to
        three loose dicts inside `_generateFluid()`. Two things were wrong with
        the narrower version:

        * only grad/div/laplacian could be reached, so `snGradSchemes` and
          `interpolationSchemes` -- written as hardcoded literals in every
          `_generate*` method -- were unauthorable. A third of the
          incompressibleVoF tutorials disagree with the hardcoded
          `snGrad corrected`.
        * only the fluid path called it, so a solid, shockFluid, structural or
          film region silently ignored every override the user had typed in.

        Overrides are still applied last, so they beat the computed value
        (testSchemeOverridesWinLast).
        """
        if not self._data:
            return
        for override in NumericalDB.iterSchemeOverrides(self._db):
            section = self._OVERRIDE_FAMILIES.get(override['family'])
            key = schemeKeyword(override['key'])  # PF-16: a pattern is a quoted keyword
            scheme = override['scheme']
            if section == 'fluxRequired' and key and not scheme and key != 'default':
                # BFS-085: a bare word (`p ;`) names a field whose flux is required
                # (stackPlume/system/fvSchemes:66-70; gaussConvectionScheme.C:118).
                from PyFoam.Basics.DataStructures import Unparsed
                self._data.setdefault(section, {})[key] = Unparsed('')
                continue
            if section is None or not key or not scheme or _filmDropsRow(self, section, scheme):
                continue
            if section == 'wallDist' and key == 'correctWalls':
                continue  # FA-A73-4: unread (meshWavePatchDistMethod.C:54-55)
            # A family the current region does not otherwise write (e.g. ddt on
            # a path that omits it) is created rather than dropped -- the user
            # asked for it explicitly.
            #
            # A multivariate discretisation carries its per-variable schemes in
            # a sub-dictionary:
            #
            #   div(phi,ft_b_ha_hau) Gauss multivariateSelection
            #   { ft limitedLinear01 1; ... hau limitedLinear 1; };
            #
            # PyFoam would quote that whole string, producing an unreadable
            # entry, so hand it through verbatim at the I/O boundary. This is
            # the specification for the XiFluid and multicomponent tutorials --
            # without it the six per-variable schemes never reach the file.
            if isinstance(scheme, str) and '{' in scheme:
                from PyFoam.Basics.DataStructures import Unparsed
                scheme = Unparsed(scheme.strip().rstrip(';'))
            self._data.setdefault(section, {})[key] = scheme

    @staticmethod
    def _speciesTvdScheme(speciesScheme, bounded, limitedLinear, divSchemes):
        """The species scheme for the second-order/TVD branch (FF-0057).

        v13 multicomponentFluid reads ONE key for every Yi and for he,
        `div(phi,Yi_h)` (thermophysicalPredictor.C:32-41), through the
        MULTIVARIATE convection selector. Its table holds only `Gauss`
        (multivariateGaussConvectionSchemes.C:31), so a `bounded ` prefix
        there is a FatalIOError, while `limitedLinear` is a registered
        multivariate scheme (multivariateLimitedLinear.C:35). The seven
        reference flames write exactly `div(phi,Yi_h) Gauss limitedLinear 1`.

        So `limitedLinear` is written, bare of `bounded`, to the key v13 reads,
        with the page's own psi. The per-specie return value keeps the
        existing idiom of the sibling branches; secondOrderUpwind is left as
        it was, because `linearUpwind` is not a multivariate scheme in v13.
        """
        # FA-RP4-6: secondOrderUpwind (no multivariate linearUpwind) is written
        # as limitedLinear, the second-order multivariate scheme.
        if speciesScheme in ('limitedLinear', 'secondOrderUpwind'):
            divSchemes['div(phi,Yi_h)'] = limitedLinear
            return f'{bounded}{limitedLinear}'
        return f'{bounded}Gauss linearUpwind momentumReconGrad'

    @staticmethod
    def _speciesOnYiH(speciesDivSchemes, bounded, divSchemes):
        """Put the species choice on `div(phi,Yi_h)` (FF-0123).

        v13 multicomponentFluid looks up only `div(phi,Yi_h)` and applies it
        to every Yi; it never reads `div(phi,<specie>)`. That key is built by
        the multivariate selector: `Gauss` only, so no `bounded ` prefix, and
        only multivariate interpolation words (upwind, vanLeer, limitedLinear
        here; multivariateUpwind.C, multivariateVanLeer.C). `linearUpwind` has
        no multivariate form, so a stored secondOrderUpwind leaves the key at
        its literal `Gauss upwind` rather than writing what v13 cannot build.
        """
        scheme = speciesDivSchemes
        if bounded and scheme.startswith(bounded):
            scheme = scheme[len(bounded):]
        words = scheme.split()
        if len(words) >= 2 and words[0] == 'Gauss' \
                and words[1] in ('upwind', 'vanLeer', 'limitedLinear'):
            divSchemes['div(phi,Yi_h)'] = scheme


_MOMENTUM_TUTORIAL_SCHEMES = {
    'limitedLinearV': 'Gauss limitedLinearV {psi}',
    'LUST': 'Gauss LUST grad(U)',
    'vanAlbadaV': 'Gauss vanAlbadaV',
    'secondOrderUpwindGradU': 'Gauss linearUpwind grad(U)',
}


def _optionalScheme(db, leaf):
    """An optional discretizationSchemes leaf, or None when the case lacks it."""
    try:
        return db.getValue('/numericalConditions/discretizationSchemes/' + leaf)
    except (LookupError, ValueError, TypeError):
        return None


def _structuralLaplacianDefault(rname=None):
    """laplacianSchemes default for the solidDisplacement path.

    With thermalStress on, v13 solidDisplacement::thermophysicalPredictor()
    calls solid::thermophysicalPredictor(), whose energy equation carries the
    isotropic solid transport model's divq(e) =
    -fvc::laplacian(alpha*kappa, T) - fvm::laplacianCorrection(alpha*kappa/Cv, e)
    (src/ThermophysicalTransportModels/solid/isotropic/isotropic.C). The
    explicit laplacian needs a scheme the D-only `none` default never had.
    Both v13 solidDisplacement tutorials (plateHole, beamEndLoad) ship
    `default Gauss linear corrected`; that value is used when the T equation
    is solved, and the D-only `none` stays otherwise.
    """
    from foamflow.coredb.structural_db import StructuralDB
    return 'Gauss linear corrected' if StructuralDB.isThermalStressEnabled(rname) else 'none'


def _effectiveDdtDefault(db) -> str:
    """The ddt default fvSchemes ends up with, a Scheme Overrides row included."""
    from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
    return _effective_ddt_default(db)


def _isLocalEuler(scheme) -> bool:
    return str(scheme or '').split()[:1] == ['localEuler']


def _filmDeclinesLts(db) -> bool:
    """True when the film region is asked for local time stepping (FF-0162 follow-up).

    The decline read the time combo alone, so a Scheme Overrides `ddt` row of
    localEuler was neither declined nor announced, and _applySchemeOverrides
    then wrote it into the film region. v13's film module creates no rDeltaT
    ("request for volScalarField rDeltaT ... failed", test_22_rivuletPanel).
    """
    if _effectiveDdtDefault(db) == 'localEuler':
        return True
    try:
        return any(o['family'] == 'ddt' and _isLocalEuler(o['scheme'])
                   for o in NumericalDB.iterSchemeOverrides(db))
    except (LookupError, ValueError, TypeError, AttributeError):
        logger.debug('scheme overrides unreadable', exc_info=True)
        return False


def _filmDropsRow(schemes, section, scheme) -> bool:
    """A localEuler ddt row is not re-applied to the film region that declined it."""
    return (getattr(schemes, '_filmDdt', None) is not None
            and section == 'ddtSchemes' and _isLocalEuler(scheme))


def _solidDdtSchemes(schemes, ddtSchemes):
    """A solid region declines local time stepping (FF-0165).

    v13's `solid` module stops with "solid solver does not support LTS, use
    'steadyState' ddtScheme" on a localEuler ddt, and the selection is ONE
    global leaf (combo or a Scheme Overrides `ddt` row) that the fluid region of
    the same case honours. So the solid writes the film region's fixed-step
    default, a localEuler ddt row is not re-applied to it, and the user is told.
    """
    declined = _filmDeclinesLts(schemes._db)
    if not declined and ddtSchemes.get('default') != 'localEuler':
        return ddtSchemes
    ddt = schemes._filmDdt = 'Euler' if GeneralDB.isTimeTransient() else 'steadyState'
    if declined:
        from foamflow.openfoam.boundary_conditions.boundary_condition import raiseFieldNotice
        raiseFieldNotice(
            f'"Local Euler (LTS)" was selected, but the solid region '
            f'"{schemes._rname}" cannot run local time stepping: the solid '
            f'solver does not support LTS. Its ddtSchemes default has been '
            f'written as "{ddt}". Every fluid region in this case still uses '
            f'Local Euler.')
    return {'default': ddt}


# LWB-051 / WB-224 / GG-131. Improve Stability writes the laplacian default as
# `Gauss linear limited corrected <c>` but left snGradSchemes.default at
# `corrected`, so the face-normal gradients (wall shear, the pressure flux
# correction) stayed unlimited. Every v13 tutorial that limits the laplacian
# non-orthogonal correction limits snGrad with the same coefficient
# (propeller: `limited corrected 0.33` in both). The pair is kept consistent
# whenever snGrad is still the untouched `corrected`.
_LIMITED_LAPLACIAN = 'Gauss linear limited corrected '


def _pair_sngrad_with_laplacian(data, authored_sngrad_default=False):
    """Keep snGrad default in step with the laplacian default.

    GG-004/490: 51 `Gauss linear uncorrected` and 25 `Gauss linear orthogonal`
    v13 tutorials pair them with the same snGrad default (measured over
    /opt/openfoam13/tutorials fvSchemes). A snGrad row typed by the user wins.
    """
    if not isinstance(data, dict):
        return
    lap = str((data.get('laplacianSchemes') or {}).get('default', '')).strip()
    sn = data.get('snGradSchemes')
    if not isinstance(sn, dict) or authored_sngrad_default:
        return
    if str(sn.get('default', '')).strip() != 'corrected':
        return
    if lap.startswith(_LIMITED_LAPLACIAN):
        sn['default'] = 'limited corrected ' + lap[len(_LIMITED_LAPLACIAN):].strip()
    elif lap in ('Gauss linear uncorrected', 'Gauss linear orthogonal'):
        sn['default'] = lap.rsplit(' ', 1)[1]


_build_before_sngrad_pair = FvSchemes.build


def _build_sngrad_paired(self):
    result = _build_before_sngrad_pair(self)
    try:
        _authored = any(o['family'] == 'snGrad' and o['key'] == 'default'
                        for o in NumericalDB.iterSchemeOverrides(self._db))
        _pair_sngrad_with_laplacian(self._data, _authored)
    except Exception:
        import logging
        logging.getLogger(__name__).debug('snGrad pairing skipped', exc_info=True)
    return result


FvSchemes.build = _build_sngrad_paired


def _shockDiscretization(self, leaf: str) -> str:
    try:
        return self._db.getValue(
            f'/numericalConditions/discretizationSchemes/{leaf}') or ''
    except (LookupError, ValueError, TypeError):
        return ''


def _limitedLinearPsi(self) -> str:
    try:
        return self._db.getValue(
            '/numericalConditions/discretizationSchemes/limitedLinearCoefficient') or '1'
    except (LookupError, ValueError, TypeError):
        return '1'


def _shockFluidDivSchemes(self):
    """WB-042: shockFluid's convective terms are fvc::div of assembled
    surface fluxes (v13 shockFluid momentumPredictor.C:52,
    thermophysicalPredictor.C:56, correctDensity.C:38), so div(phi,U|e|K)
    is never looked up -- no shockFluid tutorial lists it. Turbulence does
    read div(phi,<field>); it follows the page's Turbulence combo
    (diffuserIntake: Gauss limitedLinear 1). FA-A23-5: secondOrderUpwind is
    written as linearUpwind grad(<field>); the gradient falls back to the
    gradSchemes default (linearUpwind.C:59-68, fvSchemes.C:429-432)."""
    leaf = _shockDiscretization(self, 'turbulentKineticEnergy')
    scheme = {
        'firstOrderUpwind': 'Gauss upwind',
        'limitedLinear': f'Gauss limitedLinear {_limitedLinearPsi(self)}',
        'vanLeer': 'Gauss vanLeer',
        'vanAlbada': 'Gauss vanAlbada',
    }.get(leaf, 'Gauss vanLeer')
    active = self._activeTurbulenceFields()
    div = {'default': 'none'}
    for field in ('k', 'epsilon', 'omega'):
        if active is None or field in active:
            div[f'div(phi,{field})'] = (f'Gauss linearUpwind grad({field})'
                                        if leaf == 'secondOrderUpwind' else scheme)
    return div


def _shockFluidReconstruct(self):
    """WB-042: the KT/KNP face reconstruction follows the page's Momentum
    (U) and Energy (rho, T) combos. FA-A23-5: the shockFluid page default is
    the tutorials' vanLeerV / vanLeer (NumericalDB.SHOCK_FLUID_SCHEME_DEFAULTS);
    secondOrderUpwind is written truthfully as linearUpwind grad(<field>)."""
    psi = _limitedLinearPsi(self)
    u = {
        'firstOrderUpwind': 'upwind',
        # T9 R1: limitedLinear and secondOrderUpwindGradU are not shockFluid momentum choices
        'limitedLinearV': f'limitedLinearV {psi}',
        'vanLeerV': 'vanLeerV',
        'vanAlbadaV': 'vanAlbadaV',
        'LUST': 'LUST grad(rhoU)',  # FA-A23-5: LUST.H:63-79, fvSchemes.C:429-432 default grad
        'secondOrderUpwind': 'linearUpwind grad(rhoU)',  # FA-A23-5: linearUpwind.C:59-68
    }.get(_shockDiscretization(self, 'momentum')) or _refuseShockMomentum(self)
    s = {
        'firstOrderUpwind': 'upwind',
        'limitedLinear': f'limitedLinear {psi}',
        'vanLeer': 'vanLeer',
        'vanAlbada': 'vanAlbada',
    }.get(_shockDiscretization(self, 'energy'), 'vanLeer')
    if _shockDiscretization(self, 'energy') == 'secondOrderUpwind':  # FA-A23-5: linearUpwind.C:59-68
        return {'reconstruct(rho)': 'linearUpwind grad(rho)', 'reconstruct(U)': u,
                'reconstruct(T)': 'linearUpwind grad(T)'}
    return {'reconstruct(rho)': s, 'reconstruct(U)': u, 'reconstruct(T)': s}


def _speciesOnYiHOrSelection(self, speciesScheme, speciesDivSchemes, bounded, divSchemes):
    """FF-0123 placement, plus the bounded 0-1 species scheme (GG-653).

    smallPoolFire2D/3D write `div(phi,Yi_h) Gauss multivariateSelection
    { <each specie> limitedLinear01 1; h limitedLinear 1; }`. v13 builds one
    multivariate scheme over every Yi AND he (multicomponentFluid
    thermophysicalPredictor.C:32-41) and multivariateSelectionScheme looks
    every one of those fields up in the sub-dictionary, so all species and
    the energy field are listed; an unread extra entry (h or e) is harmless.
    A bare `Gauss limitedLinear01` would clip he to [0,1] too.
    """
    self._speciesOnYiH(speciesDivSchemes, bounded, divSchemes)
    if speciesScheme != 'limitedLinear01':
        return
    names = list(MaterialDB.getSpecies(self._mid).values())
    if not names:
        return
    from PyFoam.Basics.DataStructures import Unparsed
    psi = _limitedLinearPsi(self)
    rows = ' '.join(f'{n} limitedLinear01 {psi};' for n in names)
    divSchemes['div(phi,Yi_h)'] = Unparsed(
        f'Gauss multivariateSelection {{ {rows} '
        f'h limitedLinear {psi}; e limitedLinear {psi}; }}')


def _wallDistBlock(self):
    """wallDist for a case that needs a wall distance (GG-315, GG-348).

    `nRequired yes` where a model asks for the wall-normal n: LRR, whose
    wallReflection defaults on (v13 LRR.C:104-111, n read at :292-294); the
    IDDES delta (IDDESDelta.C:50); a multiphaseEuler wall-boiling stack, the
    family behind every other v13 tutorial that sets it (wall models read n
    through wallDependentModel.C:53). Without it v13 only warns and
    recomputes (wallDist.C:173-186), so a missed probe costs one warning.
    """
    block = {'method': 'meshWave'}
    try:
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        need = (TurbulenceModelsDB.getModelKey() == 'LRR'
                or TurbulenceModelsDB.getDeltaModel() == 'IDDESDelta')
        if not need and RegionDB.isEulerEulerRegion(self._rname, self._db):
            settings = ModelsDB.getConstantFvModels(self._db) or {}
            need = bool((settings.get('wallBoilingModels') or '').strip())
    except Exception as exc:
        writer_fault('fv_schemes._wallDistBlock', exc); logger.debug('wallDist nRequired probe failed', exc_info=True)
        need = False
    if need:
        block['nRequired'] = 'yes'
    return block

def _applyRegionDdt(self):
    """GG-208: the region's own ddt default (region_numerics), after the case-wide
    Advanced Schemes rows, so reverseBurner's solid can be steadyState while its
    gas stays Euler (multiRegion/CHT/reverseBurner/system/{solid,gas}/fvSchemes).
    """
    from foamflow.openfoam.system.region_numerics import applyDdtScheme
    applyDdtScheme(self)

def _filmSnGrad(self):
    """GG-249: the film region's non-orthogonal correction (region_numerics),
    `corrected` -- what this writer always wrote -- unless the region chose
    `orthogonal` (flat-panel film tutorials) or `uncorrected` (curved ones).
    """
    from foamflow.openfoam.system.region_numerics import snGradScheme
    return snGradScheme(self._rname, self._db) or 'corrected'


# GAP-V02-10/11/16: absoluteEnthalpy / absoluteInternalEnergy solve the field ha / ea
# (absoluteEnthalpy.H:73-76, absoluteInternalEnergy.H:74-77): the energy convection schemes
# are written under that name too.
_build_before_absolute_energy = FvSchemes.build


def _build_absolute_energy_names(self):
    result = _build_before_absolute_energy(self)
    try:
        from foamflow.openfoam.v13 import absolute_energy as _ae
        _ae.rename_scheme_keys(self._data, _ae.energy_of(getattr(self, '_rname', '')))
    except Exception:
        import logging
        logging.getLogger(__name__).debug('absolute energy names skipped', exc_info=True)
    return result


FvSchemes.build = _build_absolute_energy_names


def _honourRotatingZoneCombos(gen):
    """FA-A23-4: the rotating-zone multiphaseEuler fvSchemes reads the Numerical
    Conditions combos (the multiphaseEuler equations read these names, so a
    written choice is honoured). Second order keeps the path's own second-order
    form, whose gradients (limited, grad(U)) this dictionary defines."""
    def leaf(name):
        try:
            return gen._db.getValue('/numericalConditions/discretizationSchemes/' + name)
        except (LookupError, ValueError, TypeError):
            return None
    psi = leaf('limitedLinearCoefficient') or '1'
    def pick(choice, second):
        if choice == 'firstOrderUpwind':
            return 'Gauss upwind'
        if choice == 'limitedLinear':
            return f'Gauss limitedLinear {psi}'
        if choice in ('vanLeer', 'vanAlbada'):
            return f'Gauss {choice}'
        return second
    div = gen._data['divSchemes']
    momentum = leaf('momentum')
    if momentum in ('vanLeer', 'vanLeerV'):
        u = 'Gauss vanLeerV'
    elif momentum in _MOMENTUM_TUTORIAL_SCHEMES:
        u = _MOMENTUM_TUTORIAL_SCHEMES[momentum].format(psi=psi)
    else:
        u = pick(momentum, div['div(phi,U)'])
    div['div(alphaRhoPhi,U)'] = div['div(phi,U)'] = u
    div['turbulence'] = pick(leaf('turbulentKineticEnergy'), div['turbulence'])
    energy = pick(leaf('energy'), div['div(alphaRhoPhi,K)'])
    div['div(alphaRhoPhi,K)'] = div['div(alphaRhoPhi,(p|rho))'] = energy
    div['div(phi,alpha)'] = 'Gauss upwind' if leaf('volumeFraction') == 'firstOrderUpwind' else 'Gauss vanLeer'
    limiter = leaf('gradientLimiter')
    if limiter in ('cellLimited', 'cellMDLimited'):
        gen._data['gradSchemes']['default'] = f'{limiter} Gauss linear 1'


# T8-S6 (A5-3, A6-1): the ddt default both fluid generators write is the one rule that
# fvSolution's LTS controls and solution block read (fv_solution_writers.base_ddt_default);
# the Scheme Overrides rows still apply after it (_applySchemeOverrides). shockFluid now
# writes the transient combo's scheme (backward was silently written as Euler, area 6
# s0-0006): v13 shockFluid builds its fvm::ddt terms through the ddtScheme table.
def _ddtFromRule(db) -> dict:
    from foamflow.openfoam.system.writers.fv_solution_writers import base_ddt_default
    word = base_ddt_default(db)
    return {'default': word} if word else {}


def _FvSchemes_constructDdtSchemes(self):
    try:
        return _ddtFromRule(self._db)
    except (AssertionError, LookupError, ValueError, TypeError, AttributeError):
        logger.debug('ddt rule unreadable; the generator decides', exc_info=True)
        return _FvSchemes_constructDdtSchemes.__wrapped__(self)


def _FvSchemes_generateShockFluid(self):
    _generateShockFluidBeforeRule(self)
    try:
        self._data['ddtSchemes'] = _ddtFromRule(self._db)
    except (AssertionError, LookupError, ValueError, TypeError, AttributeError):
        logger.debug('ddt rule unreadable; the shockFluid generator decides', exc_info=True)


_FvSchemes_constructDdtSchemes.__wrapped__ = FvSchemes._constructDdtSchemes
FvSchemes._constructDdtSchemes = _FvSchemes_constructDdtSchemes
_generateShockFluidBeforeRule = FvSchemes._generateShockFluid
_FvSchemes_generateShockFluid.__wrapped__ = _generateShockFluidBeforeRule
FvSchemes._generateShockFluid = _FvSchemes_generateShockFluid


def _refuseShockMomentum(self):
    """T9 R1: a shockFluid momentum scheme the page does not offer is refused, never translated."""
    value = _shockDiscretization(self, 'momentum')
    raise ValueError(
        f"shockFluid momentum scheme {value!r} is not offered: choose one of First Order Upwind, "
        f"linearUpwind, Limited Linear (Vector), van Leer (Vector), van Albada (Vector) or LUST "
        f"in Numerical Conditions.")


# T9-W2 (EOF override, no line above moves): one text and one decider for every shockFluid
# scheme leaf the writer above translates (momentum -> reconstruct(U), energy -> reconstruct(rho|T),
# turbulentKineticEnergy -> div(phi,k|epsilon|omega)). A stored value the writer has no form for
# is refused, at generation (here) and at save (commands/numerics/shock_scheme_rule.py, save rule
# U-SHOCK-SCHEME), never translated. OpenFOAM 13 has no default for these entries: shockFluid
# looks reconstruct(rho|U|T) up by name (shockFluid.H:184, interpolate(..., "reconstruct(...)"))
# and the interpolationSchemes default it then reads is the 'linear' this writer puts there
# (fvSchemes.C:111-127 adds one only when interpolationSchemes is absent), so the vanLeer /
# Gauss vanLeer the maps above fell back to for an unknown name was a FoamFlow invention.
SHOCK_SCHEME_WORDS = {
    'momentum': ('firstOrderUpwind', 'secondOrderUpwind', 'limitedLinearV', 'vanLeerV', 'vanAlbadaV', 'LUST'),
    'energy': ('firstOrderUpwind', 'secondOrderUpwind', 'limitedLinear', 'vanLeer', 'vanAlbada'),
    'turbulentKineticEnergy': ('firstOrderUpwind', 'secondOrderUpwind', 'limitedLinear', 'vanLeer', 'vanAlbada'),
}
_SHOCK_SCHEME_CHOICES = {
    'momentum': ('momentum', 'First Order Upwind, linearUpwind, Limited Linear (Vector), van Leer (Vector), '
                             'van Albada (Vector) or LUST'),
    'energy': ('energy', 'First Order Upwind, linearUpwind, Limited Linear, van Leer or van Albada'),
    'turbulentKineticEnergy': ('turbulence', 'First Order Upwind, linearUpwind, Limited Linear, van Leer or '
                                             'van Albada'),
}


def shockSchemeMessage(leaf: str, value: str) -> str:
    """The refusal text for shockFluid scheme leaf ``leaf`` holding ``value``; '' when written."""
    if value in SHOCK_SCHEME_WORDS[leaf]:
        return ''
    what, choices = _SHOCK_SCHEME_CHOICES[leaf]
    return (f"shockFluid {what} scheme {value!r} is not offered: choose one of {choices} "
            f"in Numerical Conditions.")


def shockSchemeRefusals(db) -> list:
    """One message per shockFluid scheme leaf of ``db`` the writer has no form for (density-based
    cases only; [] otherwise)."""
    try:
        from foamflow.openfoam.solver import is_density_based
        if not is_density_based():
            return []
    except Exception:                                    # noqa: BLE001 - no solver: nothing to judge
        return []
    holder = type('_ShockLeaves', (), {})()
    holder._db = db
    return [m for m in (shockSchemeMessage(leaf, _shockDiscretization(holder, leaf))
                        for leaf in SHOCK_SCHEME_WORDS) if m]


def _refuseShockMomentum(self):  # noqa: F811 -- T9-W2 end-of-file override
    """T9 R1: a shockFluid momentum scheme the page does not offer is refused, never translated."""
    raise ValueError(shockSchemeMessage('momentum', _shockDiscretization(self, 'momentum')) or
                     f"shockFluid momentum scheme {_shockDiscretization(self, 'momentum')!r} is not offered.")


def _refuseShockLeaf(self, leaf: str) -> None:
    message = shockSchemeMessage(leaf, _shockDiscretization(self, leaf))
    if message:
        raise ValueError(message)


_shockFluidDivSchemesBeforeRefusal = _shockFluidDivSchemes
_shockFluidReconstructBeforeRefusal = _shockFluidReconstruct


def _shockFluidDivSchemes(self):  # noqa: F811 -- T9-W2 end-of-file override
    _refuseShockLeaf(self, 'turbulentKineticEnergy')
    return _shockFluidDivSchemesBeforeRefusal(self)


def _shockFluidReconstruct(self):  # noqa: F811 -- T9-W2 end-of-file override
    _refuseShockLeaf(self, 'energy')
    return _shockFluidReconstructBeforeRefusal(self)


_shockFluidDivSchemes.__wrapped__ = _shockFluidDivSchemesBeforeRefusal
_shockFluidReconstruct.__wrapped__ = _shockFluidReconstructBeforeRefusal


# MRMP (FF-0841): system/<region>/fvSchemes follows the region's own multiphase model.
# Module-level helpers: _constructDivSchemes imports RegionDB locally further down, which
# makes the name local to the whole method.
def _regionMultiphaseModel(rname, db) -> str:
    return RegionDB.getMultiphaseModel(rname or '', db).value


def _regionPbeOn(rname, db) -> bool:
    return RegionDB.isPopulationBalanceOn(rname or '', db)


def _mpNumerics(rname) -> str:
    from foamflow.openfoam.system.fv_solution import _mpx
    return _mpx(rname)


# ---- FF-0769 (A2_NEEDS item 4): a structural region's own d2dt2 scheme ------------------------------------------
# /regions/region/structural/numerics/d2dt2Scheme (Euler | steadyState) is the d2dt2Schemes default of that region's
# system/<region>/fvSchemes in a multi-region case. It is the region's own choice, so it is applied after the case
# Advanced Schemes table (a case 'd2dt2' override still reaches every region that states none). Absent = unchanged.
# Appended so no register-cited line moves.
_buildWithoutRegionD2dt2 = FvSchemes.build


def _buildWithRegionD2dt2(self):
    if self._data is not None:
        return self
    _buildWithoutRegionD2dt2(self)
    rname = getattr(self, '_rname', None)
    if not rname or not isinstance(self._data, dict):
        return self
    try:
        if len(self._db.getRegions()) < 2 or not is_structural_solid(rname):
            return self
        from foamflow.coredb.structural_db import StructuralDB
        scheme = StructuralDB.regionNumerics(rname, self._db).get('d2dt2Scheme')
    except (LookupError, ValueError, TypeError, AttributeError):
        return self
    if scheme:
        block = self._data.get('d2dt2Schemes')
        block = dict(block) if isinstance(block, dict) else {}
        block['default'] = scheme
        self._data['d2dt2Schemes'] = block
    return self


_buildWithRegionD2dt2.__wrapped__ = _buildWithoutRegionD2dt2
FvSchemes.build = _buildWithRegionD2dt2


# ---- NEW-L11-2 (AB1.C2-FIX L11): the species term of a multicomponent Euler phase ----------------------------------
# v13 MulticomponentPhaseModel::YiEqn looks up "div(" + alphaRhoPhi.name() + ",Yi)" (MulticomponentPhaseModel.C:90);
# lookupScheme drops the .<phase> group on a miss (fvSchemes.C:251-271), so the generic div(alphaRhoPhi,Yi) serves every
# phase, as in every multicomponent multiphaseEuler tutorial (bubbleColumnEvaporating/system/fvSchemes:37
# "Gauss limitedLinear 1"; Grossetete/system/fvSchemes:38 "Gauss linearUpwind limited"). It is written when a phase of
# the region is WRITTEN multicomponent (phase_properties_euler.writtenPhaseIsMulticomponent, the predicate of
# phaseProperties and thermophysicalTransport), so a mixture phase with Automatic Phase type gets it too. Valued from the
# Numerical Conditions species row; a key already present (an Advanced Schemes row) is kept. Appended (FF-H712).
_buildWithoutEulerSpeciesDiv = FvSchemes.build


def _eulerSpeciesDivScheme(species_scheme) -> str:
    return {'firstOrderUpwind': 'Gauss upwind', 'vanLeer': 'Gauss vanLeer'}.get(
        (species_scheme or '').strip(), 'Gauss limitedLinear 1')


def _buildWithEulerSpeciesDiv(self):
    if self._data is not None:
        return self
    _buildWithoutEulerSpeciesDiv(self)
    div = self._data.get('divSchemes') if isinstance(self._data, dict) else None
    if not isinstance(div, dict) or self._solverModule() != 'multiphaseEuler':
        return self
    try:
        from foamflow.openfoam.constant.phase_properties_euler import writtenPhaseIsMulticomponent
        from foamflow.openfoam.v13.vof_clouds import vof_phases
        rname = self._rname or ''
        if not any(writtenPhaseIsMulticomponent(self._db, rname, n) for n, _p in vof_phases(rname)):
            return self
        xp = f'{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/discretizationSchemes/species'
        species = self._db.getValue(xp) if self._db.exists(xp) else ''
    except (LookupError, ValueError, TypeError, AttributeError):
        return self
    div.setdefault('div(alphaRhoPhi,Yi)', _eulerSpeciesDivScheme(species))
    return self


_buildWithEulerSpeciesDiv.__wrapped__ = _buildWithoutEulerSpeciesDiv
FvSchemes.build = _buildWithEulerSpeciesDiv


# ---- NEW-L11-3 (AB1.C2-FIX L11): every div key a multiphaseEuler region looks up --------------------------------
# Derived from the v13 multiphaseEuler sources; lookupScheme drops the .<phase> groups on a miss (fvSchemes.C:251-271),
# so each generic key serves every phase. Keys the eulerEuler block above already writes are kept:
#   div(alphaRhoPhi,U)  MovingPhaseModel.C:304,323        div(phi,U)  MovingPhaseModel.C:481
#   div(alphaRhoPhi,h|e) ThermalPhaseModel.C:134          div(alphaRhoPhi,K) ThermalPhaseModel.C:137
#   div(phi,alpha) phaseSystemSolve.C:443                 div(phir,alpha,alpha) phaseSystemSolve.C:484
#   div(phi,kappai) IATE.C:162      div(alphaPhi,f.*) populationBalanceModel.C:1407      Yi: NEW-L11-2 above.
# Added here, each only when the case reads it (setdefault: an Advanced Schemes row wins):
#   div(alphaRhoPhi,(p|rho))  energy on (div(alphaRhoPhi,K) written): the pressure work of a phase solving e (ThermalPhaseModel.C:146-156);
#       bubbleColumnEvaporating/system/fvSchemes:40 "Gauss limitedLinear 1", the scheme of its div(alphaRhoPhi,K) (:39).
#   div(alphaRhoPhi,<k|epsilon|omega|nuTilda>) for the fields a phase's OWN momentumTransport model convects (the eulerEuler
#       block copies only the region model's div(phi,<f>)); bubbleColumn/system/fvSchemes:43 "Gauss limitedLinear 1".
#   "div\(phim,(k|epsilon)m\)"  a mixtureKEpsilon phase (mixtureKEpsilon.C km/epsilonm equations);
#       bubbleColumn/system/fvSchemes:44 "Gauss limitedLinear 1".
#   div(alphaRhoPhi,Theta)  a kineticTheory phase (kineticTheoryModel.C:511); fluidisedBed/system/fvSchemes:41.
#   div(alphaRhoPhi,sigma) / div(alphaRhoPhi,lambdaThixotropic:lambda)  a laminar Maxwell/Giesekus/PTT or
#       lambdaThixotropic phase (Maxwell.C:381-385, lambdaThixotropic.C:227), the film writer's values.
#   "div\(alphaF.*Phi,kappa.*\)"  a fractal size-group shape (fractal.C:199); titaniaSynthesis/system/fvSchemes:44.
#   div(phid,p_rgh)  the transonic pressure equation (compressibilityEqns.C:76-89); fluid/cavity/system/fvSchemes:31.
# The divDevTau literal the tutorials carry (bubbleColumn ...dev2(T(grad(U)))) is never looked up in v13
# (linearViscousStress.C:82,108 dotInterpolate; kineticTheoryModel.C:395 divides a surface field); not written.
_EULER_PHASE_TURBULENCE_FIELDS = {
    'kEpsilon': ('k', 'epsilon'), 'RNGkEpsilon': ('k', 'epsilon'), 'realizableKE': ('k', 'epsilon'),
    'LaunderSharmaKE': ('k', 'epsilon'), 'continuousGasKEpsilon': ('k', 'epsilon'),
    'kOmega': ('k', 'omega'), 'kOmega2006': ('k', 'omega'), 'kOmegaSST': ('k', 'omega'),
    'kOmegaSSTSato': ('k', 'omega'), 'kOmegaSSTLM': ('k', 'omega'), 'SpalartAllmaras': ('nuTilda',),
    'kEqn': ('k',), 'dynamicKEqn': ('k',), 'NicenoKEqn': ('k',), 'continuousGasKEqn': ('k',),
}
_buildWithoutEulerPhaseDiv = FvSchemes.build


def _eulerPhaseModels(rname):
    """[(simulationType, model)] the per-phase momentumTransport writer writes for each phase of the region."""
    from foamflow.openfoam.constant.momentum_transport_phase import MomentumTransportPhase
    from foamflow.openfoam.v13.vof_clouds import vof_phases
    out = []
    for mid in [m[0] for m in MaterialDB.getMaterials()]:
        name = MaterialDB.getOpenfoamName(str(mid))
        if name not in [n for n, _p in vof_phases(rname)]:
            continue
        try:
            data = MomentumTransportPhase(rname, name, str(mid)).build()._data or {}
        except (LookupError, ValueError, TypeError, AttributeError):
            continue
        sim = str(data.get('simulationType', ''))
        block = data.get(sim) if isinstance(data.get(sim), dict) else {}
        out.append((sim, str(block.get('model', '') or '')))
    return out


def _buildWithEulerPhaseDiv(self):
    if self._data is not None:
        return self
    _buildWithoutEulerPhaseDiv(self)
    div = self._data.get('divSchemes') if isinstance(self._data, dict) else None
    if not isinstance(div, dict) or self._solverModule() != 'multiphaseEuler':
        return self
    rname = self._rname or ''
    ll = 'Gauss limitedLinear 1'
    try:
        if div.get('div(alphaRhoPhi,K)'):   # the eulerEuler block writes K only with energy on
            div.setdefault('div(alphaRhoPhi,(p|rho))', div['div(alphaRhoPhi,K)'])
        for sim, model in _eulerPhaseModels(rname):
            for field in _EULER_PHASE_TURBULENCE_FIELDS.get(model, ()):
                div.setdefault(f'div(alphaRhoPhi,{field})', div.get(f'div(phi,{field})') or ll)
            if model == 'mixtureKEpsilon':
                div.setdefault(r'"div\(phim,(k|epsilon)m\)"', div.get('div(phi,k)') or ll)
            elif model == 'kineticTheory':
                div.setdefault('div(alphaRhoPhi,Theta)', ll)
            elif sim == 'laminar' and model in ('Maxwell', 'Giesekus', 'PTT'):
                div.setdefault('div(alphaRhoPhi,sigma)', 'Gauss upwind')
            elif sim == 'laminar' and model == 'lambdaThixotropic':
                from foamflow.openfoam.v13.film_laminar_models import LAMBDA_FIELD
                div.setdefault(f'div(alphaRhoPhi,{LAMBDA_FIELD})', 'Gauss upwind')
        from foamflow.openfoam.constant.phase_properties_euler import PhasePropertiesEuler
        if "'fractal'" in repr(PhasePropertiesEuler(rname).build()._data):
            div.setdefault(r'"div\(alphaF.*Phi,kappa.*\)"', 'Gauss linearUpwind limited')
        from foamflow.openfoam.system.fv_solution import FvSolution
        if FvSolution(rname)._transonicPressure():
            div.setdefault('div(phid,p_rgh)', ll)
    except (LookupError, ValueError, TypeError, AttributeError) as exc:
        writer_fault('fv_schemes._buildWithEulerPhaseDiv', exc)
    return self


_buildWithEulerPhaseDiv.__wrapped__ = _buildWithoutEulerPhaseDiv
FvSchemes.build = _buildWithEulerPhaseDiv


# ---- PF-16 (GW.7): an override key that is a pattern ------------------------------------------------------------
# OpenFOAM 13 takes only a double-quoted keyword as a regular expression (keyType read from a string token); an
# unquoted  div\\(phim,(k|epsilon)m\\)  is a literal name nothing looks up, so the user's scheme was ignored
# (bubbleColumn) or `default none` stopped the run. The v13 fvSchemes files quote exactly the keys with an escaped
# parenthesis or `.*` and leave `div(phi,(p|rho))` bare: there the parentheses and the bar belong to the field name.
# dictionary::lookup takes a literal entry before any pattern, and the last of the patterns that match. The user's
# pattern therefore also takes the place of the built-in names it matches, and goes to the end of its section.
_PATTERN_MARKS = ('\\', '.*', '.+')


def schemeKeyword(key: str) -> str:
    """``key`` as the dictionary needs it: a pattern in double quotes, a literal name bare."""
    name = str(key or '').strip()
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        name = name[1:-1]
    return f'"{name}"' if any(m in name for m in _PATTERN_MARKS) else name


_buildBeforePatternKeys = FvSchemes.build


def _buildWithPatternKeys(self):
    if self._data is not None:
        return self
    _buildBeforePatternKeys(self)
    if not isinstance(self._data, dict):
        return self
    from foamflow.openfoam.system.fv_solution import _drop_shadowed_defaults
    users = [(self._OVERRIDE_FAMILIES.get(o['family']), schemeKeyword(o['key']))
             for o in NumericalDB.iterSchemeOverrides(self._db)]
    for section, key in users:
        block = self._data.get(section)
        if not key.startswith('"') or not isinstance(block, dict) or key not in block:
            continue
        _drop_shadowed_defaults(block, key, {k for s, k in users if s == section} | {'default'})
        block[key] = block.pop(key)
    return self


_buildWithPatternKeys.__wrapped__ = _buildBeforePatternKeys
FvSchemes.build = _buildWithPatternKeys


# ---- GW.7 PF-39: the non-orthogonal correction a solid or fluid region states itself -----------------------------
# Last of all, so it also reaches the snGrad default paired with the laplacian one (_build_sngrad_paired).
_buildBeforeRegionSnGrad = FvSchemes.build


def _buildWithRegionSnGrad(self):
    if self._data is not None:
        return self
    _buildBeforeRegionSnGrad(self)
    if isinstance(self._data, dict) and not ModelsDB.isFilmRegion(self._rname, ModelsDB.getFilmParams()):
        from foamflow.openfoam.system.region_numerics import applySnGradScheme
        applySnGradScheme(self, {(self._OVERRIDE_FAMILIES.get(o['family']), schemeKeyword(o['key']))
                                 for o in NumericalDB.iterSchemeOverrides(self._db)})
    return self


_buildWithRegionSnGrad.__wrapped__ = _buildBeforeRegionSnGrad
FvSchemes.build = _buildWithRegionSnGrad



# -- R11.19 r1119-g F10 (F5610), appended so that no cited line moves.
def _iateKappaiScheme(divSchemes: dict) -> str:
    """The div(phi,kappai) scheme: the case's scalar transport scheme, as the v13 IATE tutorials write it.

    Grossetete and wallBoilingIATE (system/fvSchemes:43, :42) give div(phi,kappai) the scheme of their
    div(alphaRhoPhi,K) (Gauss linearUpwind limited); bubbleColumnIATE keeps Gauss vanLeer, the fallback when
    the case has no scalar transport row. IATE.C:162-163 already subtracts Sp(div(phi)), so a 'bounded'
    prefix is dropped."""
    scheme = next((divSchemes[k] for k in ('div(alphaRhoPhi,K)', 'div(phi,k)', 'div(phi,epsilon)', 'div(phi,omega)')
                   if divSchemes.get(k)), 'Gauss vanLeer')
    return scheme[len('bounded '):] if scheme.startswith('bounded ') else scheme
