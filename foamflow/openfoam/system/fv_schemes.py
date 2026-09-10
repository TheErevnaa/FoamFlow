#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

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
        is_film = ModelsDB.isFilmModelOn() and self._rname == film_params.get('filmRegionName', 'film')
        if is_film:
            self._generateFilmSchemes()
        else:
            phase = MaterialDB.getPhase(self._mid)
            if phase == Phase.SOLID:
                if is_structural_solid():
                    self._generateStructuralSolid()
                else:
                    self._generateSolid()
            elif is_density_based():
                self._generateShockFluid()
            else:  # fluid
                self._generateFluid()

        # Applied here, not inside _generateFluid, so the user's Advanced
        # Schemes table reaches every region type and every scheme family.
        self._applySchemeOverrides()
        # Overrides can introduce div(phid,p) after _generateFluid has built
        # its base dictionary, so mirror only after the final authored table is
        # known.
        if isinstance(self._data.get('divSchemes'), dict):
            _mirrorPhidPressureSchemes(self._data['divSchemes'], True)
        self._pruneDefaultCoveredEntries()

        return self

    def _generateFilmSchemes(self):
        ddt = 'Euler' if GeneralDB.isTimeTransient() else 'steadyState'
        self._data = {
            'ddtSchemes': {
                'default': ddt
            },
            'gradSchemes': {
                'default': 'Gauss linear'
            },
            'divSchemes': {
                'default': 'Gauss linear',
                'div(phi,delta)': 'Gauss upwind',
                'div(phi,U)': 'Gauss linearUpwind grad(U)'
            },
            'laplacianSchemes': {
                'default': 'Gauss linear corrected'
            },
            'interpolationSchemes': {
                'default': 'linear'
            },
            'snGradSchemes': {
                'default': 'corrected'
            }
        }
        
        is_thermal = (ModelsDB.getFilmModel() == FilmModel.THERMAL)
        if is_thermal:
            self._data['divSchemes']['div(phi,T)'] = 'Gauss linearUpwind grad(T)'
            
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
            'ddtSchemes': {
                'default': 'Euler' if GeneralDB.isTimeTransient() else 'steadyState'
            },
            'gradSchemes': {
                'default': 'leastSquares',
            },
            'd2dt2Schemes': {
                'default': 'Euler',    # Only for transient structural dynamics
            },
            'divSchemes': {
                'default': 'none',
                'div(sigmaD)': 'Gauss linear',
            },
            'laplacianSchemes': {
                'default': 'none',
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
            'ddtSchemes': self._constructDdtSchemes(),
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
            self._generateRotatingZoneMultiphaseEuler()
            return

        gradSchemes = self._writer.grad_schemes(self._db)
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
            self._data['wallDist'] = {'method': 'meshWave'}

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
        except Exception:
            logger.debug('turbulence model probe failed; keeping wallDist',
                         exc_info=True)
            return True

    def _is_rotating_zone_multiphase_euler(self) -> bool:
        try:
            if self._db.getValue('/models/multiphaseModels/model') != 'eulerEuler':
                return False
            from foamflow.coredb.cell_zone_db import ZoneType, CellZoneDB
            for czid in self._db.getCellZonesByType(self._rname, ZoneType.MRF.value):
                if self._db.getValue(CellZoneDB.getXPath(czid) + '/name') == 'rotatingZone':
                    return True
        except Exception:
            logger.debug('rotatingZone multiphaseEuler scheme probe failed', exc_info=True)
        return False

    def _generateRotatingZoneMultiphaseEuler(self):
        self._data = {
            'ddtSchemes': {
                'default': 'Euler'
            },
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
                'div(alphaRhoPhi,K)': 'Gauss limitedLinear 1',
                'div(alphaRhoPhi,(p|rho))': 'Gauss limitedLinear 1',
                'turbulence': 'Gauss limitedLinear 1',
                'div(alphaRhoPhi,k)': '$turbulence',
                'div(alphaRhoPhi,omega)': '$turbulence',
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
            'divSchemes': {
                'default': 'none',
                'div(phi,U)': 'Gauss vanLeerV',
                'div(phi,e)': 'Gauss vanLeer',
                'div(phi,K)': 'Gauss vanLeer',
                'div(phi,k)': 'Gauss vanLeer',
                'div(phi,epsilon)': 'Gauss vanLeer',
                'div(phi,omega)': 'Gauss vanLeer',
            },
            'laplacianSchemes': {
                'default': 'Gauss linear corrected'
            },
            'interpolationSchemes': {
                'default': 'linear',
                'reconstruct(rho)': 'vanLeer',
                'reconstruct(U)': 'vanLeerV',
                'reconstruct(T)': 'vanLeer',
            },
            'snGradSchemes': {
                'default': 'corrected'
            },
            'wallDist': {
                'method': 'meshWave'
            }
        }

    def _constructDdtSchemes(self):
        time = self._db.getValue('/numericalConditions/discretizationSchemes/time')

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
            if allRoundSolver():  # this solver is able to solve both steady and transient
                ddtSchemes = {
                    'default': 'localEuler'
                }
            else:
                ddtSchemes = {
                    'default': 'steadyState'
                }

        return ddtSchemes



    def _constructDivSchemes(self):
        energyModel = self._db.getValue('/models/energyModels')
        multiphaseModel = self._db.getValue('/models/multiphaseModels/model')
        speciesModel = self._db.getValue('/models/speciesModels')

        momentum = self._db.getValue('/numericalConditions/discretizationSchemes/momentum')
        energy = self._db.getValue('/numericalConditions/discretizationSchemes/energy')
        turbulentKineticEnergy = self._db.getValue('/numericalConditions/discretizationSchemes/turbulentKineticEnergy')
        volumeFraction = self._db.getValue('/numericalConditions/discretizationSchemes/volumeFraction')

        # prepend 'bounded' prefix for steady-only solvers
        if not GeneralDB.isTimeTransient() and not allRoundSolver():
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
        elif turbulentKineticEnergy == 'vanLeer':
            divSchemes.update({
                'div(phi,k)':        f'{bounded}Gauss vanLeer',
                'div(rhoPhi,k)':     f'{bounded}Gauss vanLeer',
                'div(phi,epsilon)':  f'{bounded}Gauss vanLeer',
                'div(rhoPhi,epsilon)': f'{bounded}Gauss vanLeer',
                'div(phi,omega)':    f'{bounded}Gauss vanLeer',
                'div(rhoPhi,omega)':   f'{bounded}Gauss vanLeer',
                'div(phi,nuTilda)':  f'{bounded}Gauss vanLeer',
                'div(rhoPhi,nuTilda)': f'{bounded}Gauss vanLeer',
                'div(phi,gammaInt)': f'{bounded}Gauss vanLeer',
                'div(rhoPhi,gammaInt)': f'{bounded}Gauss vanLeer',
                'div(phi,ReThetat)': f'{bounded}Gauss vanLeer',
                'div(rhoPhi,ReThetat)': f'{bounded}Gauss vanLeer',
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
            elif energy == 'vanLeer':
                divSchemes.update({
                    'div(phi,h)': f'{bounded}Gauss vanLeer',
                    'div(rhoPhi,h)': f'{bounded}Gauss vanLeer',
                    'div(phiNeg,h)': f'{bounded}Gauss vanLeer',
                    'div(phiPos,h)': f'{bounded}Gauss vanLeer',
                    'div(phi,e)': f'{bounded}Gauss vanLeer',
                    'div(rhoPhi,e)': f'{bounded}Gauss vanLeer',
                    'div(phiNeg,e)': f'{bounded}Gauss vanLeer',
                    'div(phiPos,e)': f'{bounded}Gauss vanLeer',
                    'div(phi,K)': f'{bounded}Gauss vanLeer',
                    'div(rhoPhi,K)': f'{bounded}Gauss vanLeer',
                    'div(phiNeg,K)': f'{bounded}Gauss vanLeer',
                    'div(phiPos,K)': f'{bounded}Gauss vanLeer'
                })

            # compressibleVoF convects energy with the PHASE flux: the solver
            # looks up div(alphaRhoPhi,e) / div(alphaRhoPhi,T) (and div(phi,p)
            # for the pressure-work term). Without these entries the energy
            # equation silently falls back to `default Gauss linear` —
            # unbounded central differencing — and the first pressure wave
            # drives T negative (depthCharge2D/3D, angledDuct). Mirror the
            # user-selected energy scheme onto the phase-flux names.
            from foamflow.openfoam.solver import findSolver
            _cmd = findSolver()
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
                        divSchemes['div(phi,U)'] = 'Gauss upwind'
                        divSchemes['div(rhoPhi,U)'] = 'Gauss upwind'
                        divSchemes['div(phi,e)'] = 'Gauss limitedLinear 1'
                        divSchemes['div(phi,K)'] = 'Gauss limitedLinear 1'
                        break
            except Exception:
                import logging
                logging.getLogger(__name__).exception(
                    'Failed to determine transonic div schemes; skipping.')

        if multiphaseModel != 'off':
            cAlpha = self._db.getValue(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH
                + '/multiphase/phaseInterfaceCompressionFactor')
            from foamflow.coredb.region_db import RegionDB
            secondaries = RegionDB.getSecondaryMaterials(self._rname)
            if multiphaseModel in ('volumeOfFluid', 'compressibleVoF'):
                is_multiphase_vof = len(secondaries) > 1 and multiphaseModel == 'volumeOfFluid'
                if is_multiphase_vof:
                    divSchemes['div(phi,alpha)'] = 'Gauss vanLeer'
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
                speciesDivSchemes = f'{bounded}Gauss linearUpwind momentumReconGrad'

            for specie in MaterialDB.getSpecies(self._mid).values():
                divSchemes[f'div(phi,{specie})'] = speciesDivSchemes

        # Euler-Euler specific divergence schemes
        if multiphaseModel == 'eulerEuler':
            from foamflow.coredb.region_db import RegionDB
            secondaries = RegionDB.getSecondaryMaterials(self._rname)
            primary_mid = RegionDB.getMaterial(self._rname)
            all_mids = [primary_mid] + list(secondaries)
            for mid in all_mids:
                pname = MaterialDB.getOpenfoamName(mid)
                divSchemes[f'div(alphaRhoPhi.{pname},U.{pname})'] = (
                    'Gauss linearUpwind grad(U)')
                
                # Also add phase energy divergence schemes if energy is enabled
                if energyModel != 'off':
                    e_scheme = 'Gauss upwind'
                    divSchemes[f'div(alphaRhoPhi.{pname},h.{pname})'] = e_scheme
                    divSchemes[f'div(alphaRhoPhi.{pname},he.{pname})'] = e_scheme
                    divSchemes[f'div(alphaRhoPhi.{pname},e.{pname})'] = e_scheme
                    divSchemes[f'div(alphaRhoPhi.{pname},K.{pname})'] = e_scheme

                # Also add phase turbulence divergence schemes
                t_scheme = 'Gauss upwind'
                divSchemes[f'div(alphaRhoPhi.{pname},k.{pname})'] = t_scheme
                divSchemes[f'div(alphaRhoPhi.{pname},epsilon.{pname})'] = t_scheme
                divSchemes[f'div(alphaRhoPhi.{pname},omega.{pname})'] = t_scheme
                divSchemes[f'div(alphaRhoPhi.{pname},nuTilda.{pname})'] = t_scheme

            # IATE interfacial-area transport (bubbleColumnIATE:
            # div(phi.air,kappai.air) Gauss vanLeer)
            for pname in RegionDB.eulerIATEPhases(self._rname):
                divSchemes[f'div(phi.{pname},kappai.{pname})'] = 'Gauss vanLeer'

            # Phase-fraction convection — every multiphaseEuler tutorial ships
            # bounded vanLeer for these; without them a stiff case (packed
            # bed) drives a moving-phase fraction to 0 and the phase-sum
            # normalisation divides by zero.
            divSchemes['div(phi,alpha)'] = 'Gauss vanLeer'
            divSchemes['div(phir,alpha,alpha)'] = 'Gauss vanLeer'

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
    })

    # Only these two families transport turbulence on the mass flux. Measured
    # over all 279 OpenFOAM 13 tutorial fvSchemes files: div(rhoPhi,k|epsilon|
    # omega) occurs 16 times and every occurrence is incompressibleDriftFlux
    # (dahl, mixerVessel2DMRF, tank3D) or compressibleVoF (ballValve, damBreak,
    # throttle, angledDuct). incompressibleVoF uses div(phi,k) -- momentum rides
    # rhoPhi, turbulence rides phi.
    _RHOPHI_TURBULENCE_MODELS = frozenset({'driftFlux', 'compressibleVoF'})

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
        except Exception:
            logger.debug('turbulence field probe failed; keeping the full '
                         'div-scheme package', exc_info=True)
            return None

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
        rhoPhiTurbulence = multiphaseModel in self._RHOPHI_TURBULENCE_MODELS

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
        except Exception:
            logger.debug('user-scalar probe failed; keeping div(phi,scalar)',
                         exc_info=True)

        # Species enthalpy flux: only meaningful with a species/reaction model.
        if speciesModel == 'off' and not ModelsDB.isSpeciesModelOn():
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
            authored = {(self._OVERRIDE_FAMILIES.get(o['family']), o['key'])
                        for o in NumericalDB.iterSchemeOverrides(self._db)}
        except Exception:
            logger.debug('scheme overrides unavailable; pruning nothing', exc_info=True)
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
            key = override['key']
            scheme = override['scheme']
            if section is None or not key or not scheme:
                continue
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
