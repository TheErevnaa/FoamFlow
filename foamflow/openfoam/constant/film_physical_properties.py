# -*- coding: utf-8 -*-
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.openfoam.file_system import FileSystem
from foamflow_core.openfoam.dictionary.dictionary_file import DictionaryFile

class FilmPhysicalProperties(DictionaryFile):
    """constant/physicalProperties for v13 film region."""

    def __init__(self, rname: str):
        super().__init__(
            FileSystem.caseRoot(),
            self.constantLocation(rname),
            'physicalProperties'
        )
        self._rname = rname
        self._db = CoreDB()

    def build(self):
        if self._data is not None:
            return self

        mat = ModelsDB.getFilmMaterial()
        density = mat.get('density', 1000.0)
        surface_tension = mat.get('surfaceTension', 0.07)
        tt_type = mat.get('thermoType_type', 'heRhoThermo')
        tt_mixture = mat.get('thermoType_mixture', 'pureMixture')
        tt_properties = mat.get('thermoType_properties', 'liquid')
        tt_energy = mat.get('thermoType_energy', 'sensibleInternalEnergy')
        delta_wet = mat.get('deltaWet', 1e-8)
        # FA-RE-005: a value stored before the Film thermo combos lost their
        # non-v13 items maps to the v13 film thermo (tutorials multiRegion/film/*).
        tt_type = 'heRhoThermo'
        # DFX-E10: v13 registers the film rhoFluidThermo only as
        # heRhoThermo<pureMixture<liquid, e|h>> (basic/liquidThermo/liquidThermos.C),
        # so a mixture or `gas` stored before the combos lost those items is
        # written as the v13 film thermo.
        tt_mixture = 'pureMixture'
        tt_properties = 'liquid'
        tt_properties = {'liquidMultiphase': 'liquid', 'gasMultiphase': 'gas'}.get(tt_properties, tt_properties)
        tt_energy = {'absoluteInternalEnergy': 'sensibleInternalEnergy',
                     'absoluteEnthalpy': 'sensibleEnthalpy'}.get(tt_energy, tt_energy)

        species_str = mat.get('species', 'H2O')
        species_list = [s.strip() for s in species_str.replace(';', ' ').replace(',', ' ').split() if s.strip()]
        mixture_dict = {sp: None for sp in species_list}

        # DFX-E6: no viscosity is written here (FA-RE-007 below), so the stored
        # viscosity and its unit (FF-0094) are not converted: v13 film thermo takes
        # mu from the liquid species (liquid.C:74), never from a top-level entry.

        self._data = {
            'thermoType': {
                'type': tt_type,
                'mixture': tt_mixture,
                'properties': tt_properties,
                'energy': tt_energy,
            },
            'mixture': mixture_dict,
            'rho': density,
            'sigma': surface_tension,
            'deltaWet': delta_wet,
        }
        if mat.get('surfaceTensionModel', 'constant') == 'temperatureDependent':
            # MA-006: temperatureDependentSurfaceTension.C:56-64 reads `T`
            # (field name, default T) and the `sigma` Function1.
            sigma = {'type': 'temperatureDependent'}
            # FA-A40-11: the film registers its temperature as T, the
            # model's default (temperatureDependentSurfaceTension.C:56, :87
            # lookupObject), so no other name is written.
            sigma['sigma'] = ('constant', surface_tension)
            # DFX-E12: the user's sigma(T) table when stored (Function1 `sigma`
            # of T, temperatureDependentSurfaceTension.C:56-66); an old project
            # without one keeps the one-value constant above.
            f = ModelsDB.getFilmSurfaceTensionFunction()
            if f is not None and f.table:
                sigma['sigma'] = f.toOpenFOAM()
            self._data['sigma'] = sigma
        # WB-248: liquid thermo reads rho and mu from the species (every v13
        # film tutorial's physicalProperties has neither), so the dialog's
        # untouched defaults (1000, 1e-6) are not written. A value the user
        # changed is still emitted.
        # FA-RE-007: no v13 film thermo reads a top-level rho or mu (heRhoThermo
        # with `properties liquid` takes both from the liquid species), so they
        # are never written.
        del self._data['rho']
        if tt_properties == 'liquid':
            _genericFilmLiquid(self._data['mixture'], mat.get('materialID') or '')  # ML-6.6

        return self


def _genericFilmLiquid(mixture: dict, mid: str):
    """ML-6.6: write the film's chosen material as a generic v13 `type liquid`.

    The film physicalProperties is a liquidThermo (`properties liquid; mixture
    { H2O; }`), read through the same thermophysicalPropertiesSelector as the
    primary region (thermophysicalPropertiesSelector.C:47-60). When the Film
    dialog's preset material (materialID) carries stored liquidProperties
    Function1s, its species entry becomes `{ type liquid; ... }`: the entry named
    by the material's chemical formula or name, else the only species. Without
    the element the bare keyword stays, as before.
    """
    if not mid:
        return
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.liquid_properties import hasGenericLiquid
    db = CoreDBReader()
    try:
        path = MaterialDB.getXPath(mid)
        if not db.exists(path) or not hasGenericLiquid(db, path):
            return
    except (LookupError, TypeError, ValueError):
        return
    from foamflow.openfoam.constant.thermophysical_properties import genericLiquidMixture
    names = [n for n in (db.getValue(path + '/chemicalFormula') if db.exists(path + '/chemicalFormula') else '',
                         db.getValue(path + '/name')) if n and n in mixture]
    if not names and len(mixture) == 1:
        names = list(mixture)
    if names:
        (block,) = genericLiquidMixture(db, path, mid).values()
        mixture[names[0]] = block
