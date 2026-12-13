#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Swirling strength and helicity in the vortex graphic (P4 GFX-22).

The vortex graphic's Definition tab offers a third method, "Swirling strength
(λci)": an iso-surface of ``swirlingStrength`` (default 10 % of its maximum,
checked against its range), and a "Colour by" row: the graphic's own field, or
helicity / normalised helicity (the rotation sense of each core).  The fields
are written at the graphic's time by ``foamflow.base.render.vortex_measures``.

Stored: ``custom.vortex.method`` 'swirl', ``custom.vortex.colourBy`` ('' |
'helicity' | 'normalisedHelicity').  The headless re-apply (applyCustomKind)
reads both, so a reopened or API-edited graphic draws the same.

``install()`` (called once from graphic_custom) wraps scene_tools'
createVortexIsoSurface / _lambda2IsoValue, graphic_custom's vortex Definition
and its headless vortex path; Q and lambda2 are unchanged.
"""
from __future__ import annotations

from uuid import uuid4

METHOD = 'swirl'
COLOUR_KEY = 'custom.vortex.colourBy'
FIELD_BEFORE_KEY = 'custom.vortex.fieldBefore'   # the graphic field a measure colouring replaced
COLOUR_CHOICES = (('', 'The graphic field'), ('helicity', 'Helicity (U·ω)'),
                  ('normalisedHelicity', 'Normalised helicity (rotation sense)'))


def _fieldOf(codeName: str):
    from foamflow.base.constants import FieldCategory
    from foamflow.base.field import getFieldInstance
    return getFieldInstance(FieldCategory.COLLATERAL.value, codeName)


def _regions(graphic) -> list:
    """FA-RW2-12: the graphic's region, or every region of the case with U ('' = single region)."""
    from foamflow.base.render import vortex_measures as VM
    from foamflow.services.results import result_files
    region = str(getattr(graphic, 'region', '') or '')
    if region:
        return [region]
    regions = VM.velocity_regions(result_files.case_root(), graphic.time)
    if not regions:
        raise VM.VortexMeasureError(f'no region has a velocity field U at time {graphic.time}: swirl/helicity need U')
    return regions


async def _ensure(graphic) -> dict:
    from foamflow.base.render import vortex_measures as VM
    from foamflow.services.results import result_files
    from foamflow.commands.results_graphics import client as _gclient
    made = {}
    for region in _regions(graphic):  # FA-RW2-12: one foamPostProcess -region run per region
        one = await VM.ensure_measures(result_files.case_root(), graphic.time, region=region)
        made = {**one, 'written': made.get('written') or one.get('written')}
    if made.get('written'):
        _gclient.fields_announce([graphic.time], VM.SOURCE)
        await graphic.updatePolyMesh()
    return made


async def swirlIsoValue(graphic, value) -> str:
    """Make the fields at the graphic's time; a drawable swirl iso-value
    (raises ``vortex_measures.VortexMeasureError``)."""
    from foamflow.base.render import vortex_measures as VM
    from foamflow.services.results import result_files
    await _ensure(graphic)
    ranges = [VM.field_range(result_files.case_root(), graphic.time, VM.SWIRL, r) for r in _regions(graphic)]
    lo, hi = min(r[0] for r in ranges), max(r[1] for r in ranges)
    text = '' if value is None else str(value).strip()
    iso = float(text) if text else VM.default_iso(lo, hi)
    VM.check_iso(lo, hi, iso)
    return text or repr(iso)


async def createSwirlIsoSurface(graphic, value=None):
    from foamflow.base.constants import VectorComponent
    from foamflow.base.scaffold.iso_surface import IsoSurface
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    from foamflow.commands.results_graphics import client as _gclient
    isoValue = await swirlIsoValue(graphic, value)
    name = 'swirlingStrength-iso'
    if ScaffoldsDB().nameDuplicates(None, name):
        name = ScaffoldsDB()._getNewScaffoldName(name)
    scaffold = IsoSurface(uuid=uuid4(), name=name, field=_fieldOf('swirlingStrength'),
                          fieldComponent=VectorComponent.MAGNITUDE, isoValues=isoValue,
                          surfacePerValue=1, spacing='1')
    await _gclient.surface_add(scaffold)
    return scaffold


async def applyColourBy(graphic) -> bool:
    """Colour the vortex graphic by helicity / normalised helicity when chosen.
    True when the graphic's field was set."""
    choice = str(graphic.renderOptions.get(COLOUR_KEY, '') or '')
    before = graphic.renderOptions.get(FIELD_BEFORE_KEY, '')
    if choice not in ('helicity', 'normalisedHelicity'):
        if before:                       # "The graphic field" again: the original field returns
            from foamflow.base.field import getFieldInstance
            category, _slash, codeName = before.partition('/')
            original = getFieldInstance(category, codeName)
            graphic.renderOptions.pop(FIELD_BEFORE_KEY, None)
            if original is not None and graphic.field != original:
                graphic.field = original
                graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
                await graphic.updatePolyMesh()
        return False
    await _ensure(graphic)
    field = _fieldOf(choice)
    if not before and graphic.field.codeName not in ('helicity', 'normalisedHelicity'):
        graphic.renderOptions[FIELD_BEFORE_KEY] = f'{graphic.field.category.value}/{graphic.field.codeName}'
    if graphic.field != field:
        graphic.field = field
        graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
        await graphic.updatePolyMesh()
    return True


# --------------------------------------------------------------------------- #
# wrappers
# --------------------------------------------------------------------------- #
def _wrapSceneTools(scene_tools):
    create, isoValue = scene_tools.createVortexIsoSurface, scene_tools._lambda2IsoValue
    if getattr(create, '_gfx22', False):
        return

    async def createVortexIsoSurface(parent, graphic, kind: str = 'Q', value=None):
        if kind == METHOD:
            return await createSwirlIsoSurface(graphic, value)
        return await create(parent, graphic, kind, value)

    async def _lambda2IsoValue(graphic, value) -> str:
        if (getattr(graphic, 'renderOptions', None) or {}).get('custom.vortex.method') == METHOD:
            return await swirlIsoValue(graphic, value)
        return await isoValue(graphic, value)

    createVortexIsoSurface.__doc__ = create.__doc__
    createVortexIsoSurface._gfx22 = True
    scene_tools.createVortexIsoSurface = createVortexIsoSurface
    scene_tools._lambda2IsoValue = _lambda2IsoValue


def _wrapDefinition(gc):
    Definition = gc.Definition
    build, apply = Definition._build_vortex, Definition._apply_vortex

    def _build_vortex(self, f):
        build(self, f)
        from .graphic_editor_forms import combo
        method = self.widgets['method']
        method.addItem(self._editor.tr('Swirling strength (λci)'), METHOD)
        stored = self._graphic.renderOptions.get('custom.vortex.method', 'Q')
        if stored == METHOD:
            method.setCurrentIndex(method.findData(METHOD))
            self.widgets['value'].setPlaceholderText('10% of max')
        colour = combo('vortexColourBy', COLOUR_CHOICES,
                       self._graphic.renderOptions.get(COLOUR_KEY, ''), self._editor)
        colour.setToolTip(self._editor.tr(
            'Colour the vortex surfaces by helicity U·ω, or by its normalised form '
            '(+1 / -1: the core turns with / against the flow).'))
        f.row('Colour by', colour)
        self.widgets['colourBy'] = colour
        from .graphic_editor import _keep
        options = self._graphic.renderOptions
        apply_ = getattr(self._editor, '_apply', None)
        if apply_ is not None:      # the editor's own save stage writes the choice
            apply_.append(lambda: _keep(options, COLOUR_KEY, colour.currentData() or '', ''))
        label = f._labels.get('Field')
        texts = getattr(f, '_texts', [])
        for i, (widget, fn) in enumerate(texts):
            if widget is label:
                texts[i] = (widget, lambda fn=fn: (
                    'swirlingStrength = λci, the swirl frequency [1/s] (imaginary part of '
                    'the complex eigenvalues of grad U)' if method.currentData() == METHOD
                    else fn()))

    async def _apply_vortex(self):
        from .graphic_editor import _keep
        colour = self.widgets.get('colourBy')
        if colour is not None:
            _keep(self._graphic.renderOptions, COLOUR_KEY, colour.currentData() or '', '')
        ok = await apply(self)
        message = self._editor._message
        if self.widgets['method'].currentData() == METHOD and message.text().startswith('λ2: '):
            message.setText(self._editor.tr('Swirling strength: {}').format(message.text()[4:]))
        if not ok:
            return False
        try:
            await applyColourBy(self._graphic)
        except gc_errors() as exc:
            message.setText(self._editor.tr('Helicity: {}').format(exc))
            return False
        return True

    Definition._build_vortex = _build_vortex
    Definition._apply_vortex = _apply_vortex


def gc_errors():
    from foamflow.services.results.vortex_fields import Lambda2Error
    return (Lambda2Error,)


def _wrapHeadless(gc):
    base = gc._HEADLESS['vortex']

    async def _headless_vortex(graphic, scene, parent, lookupTable):
        ok = await base(graphic, scene, parent, lookupTable)
        await applyColourBy(graphic)
        return ok
    gc._HEADLESS['vortex'] = _headless_vortex
    gc._VORTEX_FIELDS[METHOD] = 'swirlingStrength'


_installed = False


def install(gc) -> None:
    global _installed
    if _installed:
        return
    _installed = True
    from foamflow.view.results.graphics import scene_tools
    _wrapSceneTools(scene_tools)
    _wrapDefinition(gc)
    _wrapHeadless(gc)
