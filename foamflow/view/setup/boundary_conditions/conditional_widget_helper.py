#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.view.widgets.species_widget import SpeciesWidget
from foamflow.view.widgets.user_defined_scalars_widget import UserDefinedScalarsWidget
from foamflow.view.widgets.volume_fraction_widget import VolumeFractionWidget
from .turbulence_k_epsilon_widget import TurbulenceKEpsilonWidget
from .turbulence_k_omega_widget import TurbulenceKOmegaWidget
from .turbulence_LES_widget import TurbulenceLESWidget
from .turbulence_spalart_allmaras_widget import TurbulenceSpalartAllmarasWidget
from .temperature_widget import TemperatureWidget
from .inlet_pressure_widget import InletPressureWidget
from .patch_velocity_seed_widget import PatchVelocitySeedWidget


class EmptyWidget:
    def __init__(self):
        return

    def on(self):
        return False

    def appendToWriter(self, writer):
        return True

    def data(self):
        return None

    def validate(self):
        return True, ''

    def load(self):
        return


class ConditionalWidgetHelper:
    @classmethod
    def patchVelocitySeedWidget(cls, xpath, relativeXPath, layout) -> PatchVelocitySeedWidget:
        """Starting-velocity group for a condition that derives the patch."""
        widget = PatchVelocitySeedWidget(xpath, relativeXPath)
        layout.addWidget(widget)
        return widget

    @classmethod
    def inletPressureWidget(cls, xpath, relativeXPath, layout) -> InletPressureWidget:
        """Pressure treatment group for a flux-prescribed inlet."""
        widget = InletPressureWidget(xpath, relativeXPath)
        layout.addWidget(widget)
        return widget

    @classmethod
    def turbulenceWidget(cls, xpath, layout) -> TurbulenceKEpsilonWidget | TurbulenceKOmegaWidget | TurbulenceSpalartAllmarasWidget | TurbulenceLESWidget | EmptyWidget:
        rasModel = TurbulenceModelsDB.getRASModel()

        widget = None
        if rasModel == TurbulenceModel.K_EPSILON:
            widget = TurbulenceKEpsilonWidget(xpath)
        elif rasModel == TurbulenceModel.K_OMEGA or rasModel == TurbulenceModel.TRANSITION_SST:
            widget = TurbulenceKOmegaWidget(xpath)
        elif rasModel == TurbulenceModel.SPALART_ALLMARAS:
            widget = TurbulenceSpalartAllmarasWidget(xpath)
        elif TurbulenceModelsDB.isLESKEqnModel():
            widget = TurbulenceLESWidget(xpath)

        if widget:
            layout.addWidget(widget)
        else:
            widget = EmptyWidget()

        return widget

    @classmethod
    def temperatureWidget(cls, xpath, bcid, layout):
        widget = TemperatureWidget(xpath, bcid)
        if widget.on():
            layout.addWidget(widget)

        return widget

    @classmethod
    def volumeFractionWidget(cls, rname, layout):
        widget = VolumeFractionWidget(rname)
        if widget.on():
            layout.addWidget(widget)

        return widget

    @classmethod
    def userDefinedScalarsWidget(cls, rname, layout):
        widget = UserDefinedScalarsWidget(rname)
        if widget.on():
            layout.addWidget(widget)

        return widget

    @classmethod
    def speciesWidget(cls, mid, layout):
        widget = SpeciesWidget(mid)
        if widget.on():
            layout.addWidget(widget)

        # Per-phase mixture compositions (Euler multicomponent): one optional
        # group per secondary MIXTURE material of the region whose primary is
        # `mid`, so dispersed-phase inlet compositions are editable in the
        # same dialog. Persisted by SpeciesWidget.appendToWriter.
        widget._phaseWidgets = []
        try:
            from foamflow.coredb import coredb
            from foamflow.coredb.region_db import RegionDB
            from foamflow.coredb.material_db import MaterialDB
            from foamflow.base.material.material import MaterialType
            for rn in coredb.CoreDB().getRegions() or ['']:
                if str(RegionDB.getMaterial(rn)) != str(mid):
                    continue
                for smid in RegionDB.getSecondaryMaterials(rn):
                    if MaterialDB.getType(smid) == MaterialType.MIXTURE:
                        w = SpeciesWidget(smid, optional=True)
                        if w.on():
                            layout.addWidget(w)
                            widget._phaseWidgets.append(w)
                break
        except Exception as e:
            import logging
            logging.getLogger(__name__).debug(
                f'per-phase species widgets unavailable: {e}')

        return widget

    @staticmethod
    def validateWidgets(*widgets):
        for widget in widgets:
            validate = getattr(widget, 'validate', None)
            if validate is None:
                continue

            valid, message = validate()
            if not valid:
                return False, message

        return True, ''
