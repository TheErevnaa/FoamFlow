#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary import SpecieValue, SpecieRatios
from foamflow.base.material.material import MaterialType
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import boolToDBText
from foamflow.coredb.material_db import MaterialDB


class SpeciesWidget(QGroupBox):
    def __init__(self, mid, optional=False):
        super().__init__()

        self._mid = mid

        self._on = False
        self._layout = None
        self._species = {}
        self._optional = optional

        self.setTitle(MaterialDB.getName(self._mid))
        self.setObjectName(f'species_{self._mid}')
        self.setCheckable(self._optional)
        self.setChecked(False)

        if MaterialDB.getType(self._mid) == MaterialType.MIXTURE:
            self._on = True
            self._layout = QFormLayout(self)
            for mid, name in MaterialDB.getSpecies(mid).items():
                editor = QLineEdit()
                # Named so the field is addressable — every other control in the
                # app carries an objectName, and these were the one composition
                # input that could not be reached by name. Specie names are
                # unique within a mixture, and the group box is itself named
                # species_<mid>, so a multi-mixture page stays unambiguous.
                editor.setObjectName(f'specie_{name}')
                self._layout.addRow(name, editor)
                self._species[mid] = (name, editor)

    def mid(self):
        return self._mid

    def species(self):
        return self._species.keys()

    def data(self):
        if not self._on:
            return None

        if self._optional and not self.isChecked():
            return None

        totalRatio = 0
        ratios = []
        for mid, row in self._species.items():
            fieldName, editor = row
            value = PFloat(editor.text(), self.tr('Speicie '+ fieldName))
            ratios.append(SpecieValue(mid, str(value)))
            totalRatio += float(value)

        if totalRatio == 0:
            raise ValueError(
                self.tr(
                    'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid)))

        return SpecieRatios(mid=self._mid,
                            ratios=ratios)

    def validate(self):
        if not self._on:
            return True, ''

        if self._optional and not self.isChecked():
            return True, ''

        totalRatio = 0
        try:
            for _, row in self._species.items():
                fieldName, editor = row
                value = PFloat(editor.text(), self.tr('Specie ' + fieldName))
                totalRatio += float(value)
        except ValueError as e:
            return False, str(e)

        if totalRatio == 0:
            return False, self.tr(
                'The sum of the composition ratios of the mixture "{}" is 0.').format(MaterialDB.getName(self._mid))

        return True, ''

    def on(self):
        return self._on

    def load(self, speciesXPath):
        if self._on:
            db = coredb.CoreDB()
            xpath = f'{speciesXPath}/mixture[mid="{self._mid}"]'
            if db.exists(xpath):
                if self._optional:
                    self.setChecked(db.getAttribute(xpath, 'disabled') == 'false')

                for mid in self._species:
                    _, editor = self._species[mid]
                    editor.setText(db.getValue(f'{xpath}/specie[mid="{mid}"]/value'))
            else:
                self.setChecked(False)
                for mid in self._species:
                    _, editor = self._species[mid]
                    editor.setText('0')

    async def appendToWriter(self, writer, speciesXPath):
        if self._on:
            xpath = f'{speciesXPath}/mixture[mid="{self._mid}"]'
            if self._optional:
                from foamflow.coredb import coredb
                if not coredb.CoreDB().exists(speciesXPath):
                    # Batched-creation context (Section CREATE): the section
                    # XML in this same writer batch already contains the
                    # mixture (disabled); flip the attribute via the writer so
                    # it applies after the element is created.
                    if self.isChecked():
                        writer.setAttribute(xpath, 'disabled', boolToDBText(False))
                        totalRatio = 0
                        for mid, row in self._species.items():
                            fieldName, editor = row
                            writer.append(f'{xpath}/specie[mid="{mid}"]/value',
                                          editor.text() or '0', fieldName)
                            try:
                                totalRatio += float(editor.text() or 0)
                            except ValueError:
                                return False
                    return True
                if not self.isChecked():
                    # Nothing to persist; disable in place when the optional
                    # mixture element exists (BC-species mixtures have no
                    # disabled attribute until one is set).
                    with coredb.CoreDB() as db:
                        if db.exists(xpath):
                            try:
                                db.setAttribute(xpath, 'disabled', boolToDBText(True))
                            except Exception as e:
                                import logging
                                logging.getLogger(__name__).debug(
                                    f'mixture disable attribute skipped: {e}')
                    return True
                # Create-on-save: the per-phase mixture element only exists
                # once the user opts in. The disabled attribute is set in
                # place — the schema does not declare it on BC mixtures, so a
                # CoreDBWriter.setAttribute would invalidate the whole batch.
                with coredb.CoreDB() as db:
                    if not db.exists(speciesXPath):
                        parent = speciesXPath.rsplit('/', 1)[0]
                        db.addElementFromString(
                            parent, '<species xmlns="https://foamflow.org"/>')
                    if not db.exists(xpath):
                        entries = ''.join(
                            f'<specie><mid>{smid}</mid><value>0</value></specie>'
                            for smid in self._species)
                        db.addElementFromString(
                            speciesXPath,
                            f'<mixture xmlns="https://foamflow.org">'
                            f'<mid>{self._mid}</mid>{entries}</mixture>')
                    try:
                        db.setAttribute(xpath, 'disabled', boolToDBText(False))
                    except Exception as e:
                        import logging
                        logging.getLogger(__name__).debug(
                            f'mixture enable attribute skipped: {e}')

            totalRatio = 0
            for mid, row in self._species.items():
                try:
                    fieldName, editor = row
                    writer.append(f'{xpath}/specie[mid="{mid}"]/value',
                                  editor.text(), fieldName)
                    totalRatio += float(editor.text())
                except ValueError:
                    await AsyncMessageBox().information(
                        self, self.tr('Input Error'), self.tr('{} must be a float').format(row[0]))
                    return False

            if totalRatio == 0:
                await AsyncMessageBox().information(
                    self, self.tr('Input Error'),
                    self.tr('The sum of the composition ratios of the mixture "{}" is 0.').format(
                        MaterialDB.getName(self._mid)))
                return False

        for phase_widget in getattr(self, '_phaseWidgets', []):
            if not await phase_widget.appendToWriter(writer, speciesXPath):
                return False

        return True
