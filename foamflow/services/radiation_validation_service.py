#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.models_db import ModelsDB, RadiationModel
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.services.view_factor_preprocess_service import ViewFactorPreprocessService


class RadiationValidationService:
    """Validates the workspace radiation setup for conflicts and structural errors."""

    @classmethod
    def validate_setup(cls) -> list:
        """Run all validation rules and return a list of diagnostics.

        Each diagnostic is a dictionary:
        {
            'severity': 'error' | 'warning',
            'tab': 'Model' | 'View Factor' | 'Solar Load' | 'Boundaries',
            'message': str
        }
        """
        messages = []
        db = CoreDBReader()

        # 1. Energy Model Gate
        if ModelsDB.isRadiationModelOn() and not ModelsDB.isEnergyModelOn():
            messages.append({
                'severity': 'error',
                'tab': 'Model',
                'message': 'Radiation requires the Energy model to be enabled to evaluate temperature source terms.'
            })

        # 2. fvDOM wedge boundary check
        if ModelsDB.getRadiationModel() == RadiationModel.FVDOM:
            if cls._has_wedge_boundaries(db):
                messages.append({
                    'severity': 'error',
                    'tab': 'Model',
                    'message': 'fvDOM cannot be run on cases with wedge boundaries. Use P1 or viewFactor instead.'
                })

        # 3. viewFactor participating patch checks
        if ModelsDB.getRadiationModel() == RadiationModel.VIEW_FACTOR:
            vf_params = ModelsDB.getViewFactorParams()
            enabled_patches = vf_params.get('enabledPatches', '').split()
            if not enabled_patches:
                messages.append({
                    'severity': 'error',
                    'tab': 'View Factor',
                    'message': 'viewFactor radiation model is enabled, but no boundary patches are configured as participating.'
                })
            else:
                # Check for viewFactor precalculated files
                for rname in db.getRegions():
                    if not ViewFactorPreprocessService.validate_artifacts(rname):
                        messages.append({
                            'severity': 'warning',
                            'tab': 'View Factor',
                            'message': f'View factor matrix artifacts are missing for region "{rname}". Ensure preprocessing is run before solving.'
                        })

        # 4. Solar Load vs P1 check
        if ModelsDB.getSolarLoadEnabled():
            rad = ModelsDB.getRadiationModel()
            if rad == RadiationModel.P1:
                messages.append({
                    'severity': 'warning',
                    'tab': 'Solar Load',
                    'message': 'Solar Load mapped to the P1 radiation model is an approximation (optically thick assumption).'
                })
            elif rad == RadiationModel.OFF:
                messages.append({
                    'severity': 'error',
                    'tab': 'Solar Load',
                    'message': 'Solar Load cannot be enabled when the radiation model is Off.'
                })

            # 5. Solar source physical-range validation
            messages.extend(cls._validate_solar_source(ModelsDB.getSolarLoadParams()))

        return messages

    @classmethod
    def _validate_solar_source(cls, p: dict) -> list:
        """Range-check solar geographic and irradiance inputs."""
        msgs = []

        def _err(msg):
            msgs.append({'severity': 'error', 'tab': 'Solar Load', 'message': msg})

        lat = p.get('latitude', 0.0)
        lon = p.get('longitude', 0.0)
        tz = p.get('timezone', 0.0)
        if not -90.0 <= lat <= 90.0:
            _err(f'Solar latitude {lat} is out of range (expected -90 to 90 degrees).')
        if not -180.0 <= lon <= 180.0:
            _err(f'Solar longitude {lon} is out of range (expected -180 to 180 degrees).')
        if not -12.0 <= tz <= 14.0:
            _err(f'Solar timezone {tz} is out of range (expected -12 to 14 hours).')
        for key in ('DNI', 'DHI', 'GHI'):
            val = p.get(key, 0.0)
            if val < 0.0:
                _err(f'Solar irradiance {key} must be non-negative (got {val}).')
        albedo = p.get('albedo', 0.2)
        if not 0.0 <= albedo <= 1.0:
            _err(f'Solar ground albedo {albedo} is out of range (expected 0 to 1).')
        return msgs

    @classmethod
    def _has_wedge_boundaries(cls, db: CoreDBReader) -> bool:
        """Check if any region contains a boundary with wedge type."""
        for rname in db.getRegions():
            for bcid, name, ptype in db.getBoundaryConditions(rname):
                if ptype == 'wedge':
                    return True
        return False
