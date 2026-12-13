# -*- coding: utf-8 -*-
"""The FoamMesh import summary (HO3 G9).

Shown once after a .foammesh import, and again from Mesh > FoamMesh Import Summary
(the summary is kept in case/constant/foamflow_import_summary.json). The data is
``foamflow.mesh.foammesh_import.buildSummary``'s; this dialog only lays it out, in
groups: the file (producer, route, FoamCAD), the mesh (counts, regions), what was
filled and what is left for the person, and what FoamMesh marked failed or unresolved.
Colours come from the theme (QSS roles and tones), nothing is hard-coded.
"""
from __future__ import annotations

from PySide6.QtCore import Qt; from foamflow.view.widgets.layout_items import layoutAt, widgetAt  # noqa: E702
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from foamflow.view.theming.live import setRole, setTone

OBJECT_NAME = 'foamMeshImportSummaryDialog'


def _label(text, role=None, tone=None, wrap=True) -> QLabel:
    label = QLabel(str(text))
    label.setWordWrap(wrap)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if role:
        setRole(label, role)
    if tone:
        setTone(label, tone)
    return label


def _table(headers, rows, name) -> QTableWidget:
    table = QTableWidget(len(rows), len(headers))
    table.setObjectName(name)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    table.setWordWrap(True)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.setItem(r, c, QTableWidgetItem('' if value is None else str(value)))
    header = table.horizontalHeader()
    for c in range(len(headers)):
        header.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch if c == len(headers) - 1
                                    else QHeaderView.ResizeMode.ResizeToContents)
    table.resizeRowsToContents()
    height = table.horizontalHeader().height() + sum(table.rowHeight(i) for i in range(len(rows))) + 4
    table.setFixedHeight(min(max(height, 48), 260))
    return table


def _group(title, name) -> tuple:
    box = QGroupBox(title)
    box.setObjectName(name)
    layout = QVBoxLayout(box)
    return box, layout


class FoamMeshSummaryDialog(QDialog):
    """Non-modal: the person can keep it open beside the pages it points to."""

    def __init__(self, parent, summary: dict):
        super().__init__(parent)
        self.setObjectName(OBJECT_NAME)
        self.setWindowTitle(self.tr('FoamMesh Import Summary'))
        self.setModal(False)
        self.resize(640, 720)
        self._summary = dict(summary or {})

        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        body = QWidget()
        self._body = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        self._addFile()
        self._addMesh()
        self._addFilled()
        self._addReimport()
        self._addLeft()
        self._addMarked()
        self._addNotes()
        self._body.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.close)
        buttons.accepted.connect(self.close)
        outer.addWidget(buttons)

    # -- the groups ---------------------------------------------------------
    def _addFile(self):
        s = self._summary
        box, layout = _group(self.tr('File'), 'summaryFile')
        form = QFormLayout()
        source = s.get('source') or {}
        producer = s.get('producer') or {}
        form.addRow(self.tr('File'), _label(source.get('file') or '-'))
        form.addRow(self.tr('Kept in the project as'), _label('case/' + str(source.get('kept') or '-')))
        form.addRow(self.tr('Producer'), _label(
            ' '.join(x for x in (producer.get('application'), producer.get('version')) if x) or '-'))
        if producer.get('exportedAt'):
            form.addRow(self.tr('Exported'), _label(producer['exportedAt']))
        form.addRow(self.tr('Route'), _label(s.get('route') or self.tr('not given')))
        if source.get('importedAt'):
            form.addRow(self.tr('Imported'), _label(source['importedAt']))
        fc = s.get('foamcad')
        if fc:
            form.addRow(self.tr('From FoamCAD'), _label(fc.get('name') or '-'))
            form.addRow(self.tr('FoamCAD revision'), _label(fc.get('revision') or '-'))
        else:
            form.addRow(self.tr('From FoamCAD'), _label(self.tr('no (the geometry did not come from a .foamcad)'),
                                                        role='muted'))
        layout.addLayout(form)
        self._body.addWidget(box)

    def _addMesh(self):
        s = self._summary
        box, layout = _group(self.tr('Mesh'), 'summaryMesh')
        mesh = s.get('mesh') or {}
        counts = mesh.get('counts')
        if counts:
            form = QFormLayout()
            names = {'cells': self.tr('Cells'), 'faces': self.tr('Faces'),
                     'internalFaces': self.tr('Internal faces'), 'points': self.tr('Points')}
            for key in ('cells', 'faces', 'internalFaces', 'points'):
                if counts.get(key) is not None:
                    form.addRow(names[key], _label(f'{counts[key]:,}' if isinstance(counts[key], int)
                                                   else counts[key]))
            if mesh.get('dimensionality'):
                form.addRow(self.tr('Dimensionality'), _label(mesh['dimensionality']))
            layout.addLayout(form)
        else:
            layout.addWidget(_label(self.tr('FoamMesh did not measure the mesh counts.'), role='muted'))
        regions = s.get('regions') or []
        if regions:
            layout.addWidget(_label(self.tr('Regions'), role='heading'))
            rows = [(r.get('name') or self.tr('(single region)'), r.get('fluidSolid'),
                     '' if r.get('cells') is None else r.get('cells')) for r in regions]
            layout.addWidget(_table([self.tr('Region'), self.tr('Fluid or solid'), self.tr('Cells')], rows,
                                    'summaryRegions'))
        self._body.addWidget(box)

    def _addFilled(self):
        box, layout = _group(self.tr('Filled from the file'), 'summaryFilled')
        filled = self._summary.get('filled') or []
        if filled:
            layout.addWidget(_table([self.tr('Page'), self.tr('Fields filled')],
                                    [(f.get('page'), f.get('count')) for f in filled], 'summaryFilledTable'))
            layout.addWidget(_label(self.tr('Every filled field is an ordinary field: change it if you wish.'),
                                    role='hint'))
        else:
            layout.addWidget(_label(self.tr('No field was filled from this file yet.'), role='muted'))
        self._body.addWidget(box)

    def _addReimport(self):
        """HO3 G7: after a re-import, what kept the person's value and what the new file changed."""
        report = self._summary.get('reimport')
        if not report:
            return
        box, layout = _group(self.tr('Re-import'), 'summaryReimport')
        layout.addWidget(_label(self.tr("Your settings followed FoamMesh's ids (boundaries by patchUuid, "
                                        'interfaces by relation, zones by region, kind and name).'), role='hint'))

        where = _reimportWhere

        kept = report.get('kept') or []
        layout.addWidget(_label(self.tr('Kept your value ({0})').format(len(kept)), role='heading'))
        if kept:
            layout.addWidget(_table([self.tr('Item'), self.tr('Field'), self.tr('Your value'), self.tr('The file gives')],
                                    [(where(e), e.get('field'), e.get('yours'), e.get('file')) for e in kept],
                                    'summaryReimportKept'))
            layout.addWidget(_label(self.tr("The reset arrow beside a field takes the file's value."), role='hint'))
        else:
            layout.addWidget(_label(self.tr('No value of yours differs from the new file.'), role='muted'))

        rows = [(self.tr('changed'), where(e), f"{e.get('field')}: {e.get('old')} -> {e.get('new')}")
                for e in report.get('updated') or []]
        rows += [(self.tr('renamed'), where(e), self.tr('was {0}; your settings kept').format(e.get('old')))
                 for e in report.get('renamed') or []]
        rows += [(self.tr('new'), where(e), self.tr('{0}, filled as on a first import').format(e.get('kind')))
                 for e in report.get('added') or []]
        rows += [(self.tr('removed'), where(e), str(e.get('kind'))) for e in report.get('removed') or []]
        layout.addWidget(_label(self.tr('Changed in the new file ({0})').format(len(rows)), role='heading'))
        if rows:
            layout.addWidget(_table([self.tr('What'), self.tr('Item'), self.tr('Details')], rows,
                                    'summaryReimportChanged'))
        else:
            layout.addWidget(_label(self.tr('Nothing.'), role='muted'))
        if not report.get('referencesKept', True):
            layout.addWidget(_label(self.tr('Monitors, user-defined scalars and particle tracking were reset, as on '
                                            'any new mesh: something they may name was removed.'), tone='warning'))
        self._body.addWidget(box)

    def _addLeft(self):
        box, layout = _group(self.tr('Left for you to enter'), 'summaryLeft')
        left = self._summary.get('leftForPerson') or []
        for item in left:
            layout.addWidget(_label('• ' + str(item)))
        if not left:
            layout.addWidget(_label(self.tr('Nothing.'), role='muted'))
        self._body.addWidget(box)

    def _addMarked(self):
        box, layout = _group(self.tr('Marked by FoamMesh'), 'summaryMarked')
        failed = self._summary.get('failed') or []
        unresolved = self._summary.get('unresolved') or []
        if not failed and not unresolved:
            layout.addWidget(_label(self.tr('FoamMesh marked nothing as failed or unresolved.'), tone='success'))
        if failed:
            layout.addWidget(_label(self.tr('Failed ({0}): these fill no field').format(len(failed)), tone='danger'))
            layout.addWidget(_table([self.tr('Item'), self.tr('FoamMesh\'s reason')],
                                    [(f.get('item'), f.get('reason')) for f in failed], 'summaryFailed'))
        if unresolved:
            layout.addWidget(_label(self.tr('Unresolved ({0})').format(len(unresolved)), tone='warning'))
            layout.addWidget(_table([self.tr('Item'), self.tr('FoamMesh\'s reason')],
                                    [(u.get('item'), u.get('reason')) for u in unresolved], 'summaryUnresolved'))
        self._body.addWidget(box)

    def _addNotes(self):
        notes = self._summary.get('notes') or []
        if not notes:
            return
        box, layout = _group(self.tr('Notes'), 'summaryNotes')
        for note in notes:
            row = QHBoxLayout()
            row.addWidget(_label('• ' + str(note), role='hint'))
            layout.addLayout(row)
        self._body.addWidget(box)

    def summary(self) -> dict:
        return dict(self._summary)


def _reimportWhere(e):
    """HO3 G7: region/name of a re-import report entry."""
    return f"{e.get('region')}/{e.get('name')}" if e.get('region') else str(e.get('name'))


# ------------------------------------------------- HO3 wave 3 lane W3A (G5 set-up fills; module tail)
# A "Set-up data" group after "Filled from the file": the rotating parts (zone, centre, axis; not
# switched on), the domain and the surfaces, as foammesh_import.buildSummary's ``setup`` gives them.
_addFilled_noSetup = FoamMeshSummaryDialog._addFilled


def _addFilled_with_setup(self):
    _addFilled_noSetup(self)
    setup = self._summary.get('setup')
    if not setup:
        return
    from foamflow.base.boundary import handoff_setup
    box, layout = _group(self.tr('Set-up data from the file'), 'summarySetup')
    parts = setup.get('rotatingParts') or []
    if parts:
        layout.addWidget(_label(self.tr('Rotating parts'), role='heading'))
        rows = [(p.get('name'), f'{p["region"]}:{p["zone"]}' if p.get('region') else p.get('zone'),
                 ' '.join(p.get('origin') or []), ' '.join(p.get('axis') or [])) for p in parts]
        layout.addWidget(_table([self.tr('Part'), self.tr('Cell zone'), self.tr('Centre'), self.tr('Axis')], rows,
                                'summaryRotatingParts'))
        layout.addWidget(_label(self.tr('No MRF zone and no motion is switched on: choose MRF or sliding mesh '
                                        'for each part and enter its speed.'), role='hint'))
    others = [line for line in handoff_setup.summaryLines({'domain': setup.get('domain'),
                                                           'surfaces': setup.get('surfaces')})]
    for line in others:
        layout.addWidget(_label(line))
    self._body.addWidget(box)


FoamMeshSummaryDialog._addFilled = _addFilled_with_setup


# ------------------------------------------------- HO3 wave 3 lane W3B (G9 for the W3B fills; module tail)
# A group "Jump surfaces, regions and datums" before the notes: each fan and porous-jump surface (its
# patches, whether it arrived coupled, the length from the file), each carried material (selected from
# FoamFlow's materials or not), the porous zones, the bodies offered as rigid-body inputs and the
# imported datums by name. Shown only when the file carries any of them.
_addNotes_noW3B = FoamMeshSummaryDialog._addNotes


def _FoamMeshSummaryDialog_addW3B(self):
    part = self._summary.get('w3b') or {}
    if not any(part.get(k) for k in ('jumpSurfaces', 'materials', 'porousZones', 'bodies', 'datums',
                                     'datumsSkipped')):
        return
    box, layout = _group(self.tr('Jump surfaces, regions and datums'), 'summaryW3B')
    jumps = part.get('jumpSurfaces') or []
    if jumps:
        layout.addWidget(_label(self.tr('Fan and porous-jump surfaces ({0})').format(len(jumps)), role='heading'))
        rows = []
        for j in jumps:
            kind = {'fan': self.tr('Fan'), 'porous': self.tr('Porous jump')}.get(j.get('kind'), self.tr('Jump'))
            if j.get('failed'):
                state = self.tr('not filled: {0}').format(j.get('reason') or self.tr('FoamMesh check failed'))
            elif j.get('paired'):
                state = self.tr('coupled; type set on both patches')
                if j.get('lengthFilled'):
                    state += self.tr('; length {0} from the file').format(j.get('thickness'))
            else:
                state = self.tr('not paired in the mesh')
            rows.append([j.get('name'), kind, ', '.join(j.get('patches') or []), state])
        layout.addWidget(_table([self.tr('Surface'), self.tr('Kind'), self.tr('Patches'), self.tr('Filled')], rows,
                                'summaryJumpSurfaces'))
        layout.addWidget(_label(self.tr('The pressure jump, fan curve or porous coefficients are yours to enter.'),
                                role='hint'))
    materials = part.get('materials') or []
    if materials:
        layout.addWidget(_label(self.tr('Materials named by the file'), role='heading'))
        rows = [[m.get('region') or 'region0', m.get('carried'),
                 self.tr('selected') if m.get('selected') else
                 self.tr("FoamFlow's materials have none of that name; the default stays")] for m in materials]
        layout.addWidget(_table([self.tr('Region'), self.tr('Material'), self.tr('In FoamFlow')], rows,
                                'summaryMaterials'))
    zones = part.get('porousZones') or []
    if zones:
        layout.addWidget(_label(self.tr('Porous zones: {0}. Choose Porous on Cell Zones and enter the '
                                        'coefficients.').format(', '.join(z['zone'] for z in zones))))
    bodies = part.get('bodies') or []
    if bodies:
        layout.addWidget(_label(self.tr('Bodies with mass, centre and inertia (offered in the rigid-body '
                                        'dialog): {0}').format(', '.join(b['name'] for b in bodies))))
    datums = part.get('datums') or []
    if datums:
        layout.addWidget(_label(self.tr('Imported datums ({0})').format(len(datums)), role='heading'))
        layout.addWidget(_table([self.tr('Name'), self.tr('Kind')], [[d['name'], d['kind']] for d in datums],
                                'summaryDatums'))
        layout.addWidget(_label(self.tr('Offered by name where a dialog takes a point, a plane or a coordinate '
                                        'system; nothing is created until you pick one.'), role='hint'))
    for d in part.get('datumsSkipped') or []:
        layout.addWidget(_label(self.tr('Datum not offered: {0}: {1}').format(d.get('name'), d.get('reason')),
                                tone='warning'))
    self._body.addWidget(box)


def _FoamMeshSummaryDialog_addNotes_W3B(self):
    try:
        _FoamMeshSummaryDialog_addW3B(self)
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        import logging
        logging.getLogger(__name__).warning('W3B summary group not built', exc_info=True)
    _addNotes_noW3B(self)


_FoamMeshSummaryDialog_addNotes_W3B.__wrapped__ = _addNotes_noW3B
FoamMeshSummaryDialog._addNotes = _FoamMeshSummaryDialog_addNotes_W3B


# ------------------------------------------------- HO3 wave 4 lane W4B (module tail)
# * A region material added from FoamFlow's material library reads "added from the library (<entry>)" in
#   the Materials table of the W3B group.
# * The Re-import group of a W4B report lists the values that depended on a changed geometry (an inlet
#   velocity from flow rate x area; table summaryReimportDependent), the monitors, scalars and particle
#   entries reset because they named a removed item (summaryReimportReset), and the expressions that still
#   name one (summaryReimportListed), in place of the old "everything was reset" warning.
_addNotes_noW4B = FoamMeshSummaryDialog._addNotes
_addReimport_noW4B = FoamMeshSummaryDialog._addReimport


def _FoamMeshSummaryDialog_addNotes_W4B(self):
    _addNotes_noW4B(self)
    try:
        materials = (self._summary.get('w3b') or {}).get('materials') or []
        table = next((t for t in self.findChildren(QTableWidget) if t.objectName() == 'summaryMaterials'), None)
        if table is None:
            return
        for row, m in enumerate(materials):
            if m.get('addedFromLibrary') and row < table.rowCount() and table.item(row, 2) is not None:
                table.item(row, 2).setText(self.tr('added from the library ({0})').format(m['addedFromLibrary']))
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        import logging
        logging.getLogger(__name__).warning('library material rows not updated', exc_info=True)


def _FoamMeshSummaryDialog_addReimport_W4B(self):
    report = self._summary.get('reimport')
    if not report or 'referencesReset' not in report:
        return _addReimport_noW4B(self)
    self._summary['reimport'] = dict(report, referencesKept=True)
    try:
        _addReimport_noW4B(self)
    finally:
        self._summary['reimport'] = report
    box = next((g for g in self.findChildren(QGroupBox) if g.objectName() == 'summaryReimport'), None)
    if box is None:
        return
    layout = box.layout()

    def text(v):
        return f'({" ".join(str(c) for c in v)})' if isinstance(v, list) else str(v)

    dependent = report.get('dependent') or []
    if dependent:
        layout.addWidget(_label(self.tr('Depends on a changed geometry ({0})').format(len(dependent)), role='heading'))
        layout.addWidget(_table(
            [self.tr('Item'), self.tr('Your value'), self.tr('Came from'), self.tr('The same input now gives')],
            [(_reimportWhere(e), text(e.get('value')),
              self.tr('{0} m³/s over {1} m²').format(e.get('flowRate'), e.get('oldArea')),
              text(e.get('newValue')) if e.get('newValue') is not None else e.get('reason'))
             for e in dependent], 'summaryReimportDependent'))
        layout.addWidget(_label(self.tr('Your value is kept; enter the new one on the boundary if you want it.'),
                                role='hint'))
    reset = report.get('referencesReset') or []
    if reset:
        layout.addWidget(_label(self.tr('Reset because they named a removed item ({0})').format(len(reset)),
                                tone='warning'))
        layout.addWidget(_table([self.tr('What'), self.tr('Name'), self.tr('Why')],
                                [(e.get('kind'), e.get('name'), e.get('reason')) for e in reset],
                                'summaryReimportReset'))
    listed = report.get('referencesListed') or []
    if listed:
        layout.addWidget(_label(self.tr('Still name a removed item ({0}): a save is refused until they name an '
                                        'existing patch or zone').format(len(listed)), tone='warning'))
        layout.addWidget(_table([self.tr('What'), self.tr('Name'), self.tr('Why')],
                                [(e.get('kind'), e.get('name'), e.get('reason')) for e in listed],
                                'summaryReimportListed'))


_FoamMeshSummaryDialog_addNotes_W4B.__wrapped__ = _addNotes_noW4B
_FoamMeshSummaryDialog_addReimport_W4B.__wrapped__ = _addReimport_noW4B
FoamMeshSummaryDialog._addNotes = _FoamMeshSummaryDialog_addNotes_W4B
FoamMeshSummaryDialog._addReimport = _FoamMeshSummaryDialog_addReimport_W4B
# ------------------------------------------------- HO3 wave 4 lane W4A (rotor interface and walls; module tail)
# A group "Rotors" before the notes: each rotating part's interface (coupled non-conformally, for MRF and
# sliding mesh alike) and its walls (they follow the choice: MRF gives MRFnoSlip, a sliding mesh gives
# movingWallVelocity; nothing is switched on by the import). Shown only when the file names either.
_addNotes_noW4A = FoamMeshSummaryDialog._addNotes


def _FoamMeshSummaryDialog_addW4A(self):
    rotors = (self._summary.get('w4a') or {}).get('rotors') or []
    if not rotors:
        return
    box, layout = _group(self.tr('Rotors'), 'summaryW4A')
    rows = [[r.get('name'), ' / '.join(r.get('interface') or []) or self.tr('not carried on both sides'),
             ', '.join(r.get('walls') or []) or '-'] for r in rotors]
    layout.addWidget(_table([self.tr('Part'), self.tr('Interface (non-conformal)'), self.tr('Walls')], rows,
                            'summaryRotors'))
    layout.addWidget(_label(self.tr('The interface is coupled non-conformally whatever you choose. The walls '
                                    'follow your choice for the part: MRF sets them stationary in the MRF frame '
                                    '(MRFnoSlip), a sliding mesh moves them with the mesh (movingWallVelocity).'),
                            role='hint'))
    self._body.addWidget(box)


def _FoamMeshSummaryDialog_addNotes_W4A(self):
    try:
        _FoamMeshSummaryDialog_addW4A(self)
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        import logging
        logging.getLogger(__name__).warning('W4A summary group not built', exc_info=True)
    _addNotes_noW4A(self)


_FoamMeshSummaryDialog_addNotes_W4A.__wrapped__ = _addNotes_noW4A
FoamMeshSummaryDialog._addNotes = _FoamMeshSummaryDialog_addNotes_W4A
# ------------------------------------------------- HO3 lane W5 (owner decisions 2026-12-07, items 3 and 4; module tail)
# Re-import part: under "Depends on a changed geometry", a hint that points to the Flow Rate Inlet (v13
# flowRateInletVelocity) for a flow rate held constant (FoamFlow switches nothing); and a table "Check these"
# for what mentions a removed name but could not be read (``referencesReview``, never refused).
_addReimport_noW5 = FoamMeshSummaryDialog._addReimport


def _FoamMeshSummaryDialog_addReimport_W5(self):
    from foamflow.base.boundary import handoff_dependent
    _addReimport_noW5(self)
    report = self._summary.get('reimport') or {}
    box = next((g for g in self.findChildren(QGroupBox) if g.objectName() == 'summaryReimport'), None)
    if box is None or 'referencesReset' not in report:
        return
    layout = box.layout()
    if report.get('dependent'):
        table = next((t for t in box.findChildren(QTableWidget) if t.objectName() == 'summaryReimportDependent'),
                     None)
        hint = _label(self.tr(handoff_dependent.NATIVE_INLET_NOTE), role='hint')
        hint.setObjectName('summaryReimportNativeInlet')
        at = layout.indexOf(table) if table is not None else -1
        if at >= 0:
            layout.insertWidget(at + 2, hint)       # after the table and its "Your value is kept" hint
        else:
            layout.addWidget(hint)
    review = report.get('referencesReview') or []
    if review:
        layout.addWidget(_label(self.tr('Check these ({0}): they mention a removed item, but FoamFlow could not '
                                        'read them; a save is not refused').format(len(review)), role='hint'))
        layout.addWidget(_table([self.tr('What'), self.tr('Name'), self.tr('Why')],
                                [(e.get('kind'), e.get('name'), e.get('reason')) for e in review],
                                'summaryReimportReview'))


_FoamMeshSummaryDialog_addReimport_W5.__wrapped__ = _addReimport_noW5
FoamMeshSummaryDialog._addReimport = _FoamMeshSummaryDialog_addReimport_W5


# ------------------------------------------------- GW.6 widget decision menus/16_foammesh_summary (module tail)
# Owner-approved 2026-12-07: action first. An "At a glance" strip on top (counts of Filled, Left for you,
# Failed, Unresolved, Kept on re-import, and one line file . producer . dimensionality . cells . regions),
# then Marked by FoamMesh, Left for you to enter, Re-import (when re-importing), Filled from the file, the
# set-up blocks (Set-up data, Jump surfaces / regions / datums, Rotors: only when the file has them), Notes
# in normal type, and the Mesh and File sections closed at the bottom (File last, titled with its one-line
# summary). Every group box, table and objectName built above is kept; the boxes are only re-ordered and
# Mesh / File are placed inside closed sections.
from foamflow.view.widgets.collapsible_group import CollapsibleGroup  # noqa: E402

_GW6_ORDER = ('summaryMarked', 'summaryLeft', 'summaryReimport', 'summaryFilled', 'summarySetup', 'summaryW3B',
              'summaryW4A', 'summaryNotes')
_FoamMeshSummaryDialog_init_before_gw6 = FoamMeshSummaryDialog.__init__


def _gw6Count(value):
    return len(value) if isinstance(value, (list, tuple)) else 0


def _gw6FileLine(self, s):
    source = s.get('source') or {}
    producer = s.get('producer') or {}
    mesh = s.get('mesh') or {}
    counts = mesh.get('counts') or {}
    regions = s.get('regions') or []
    parts = [str(source.get('file') or '-'),
             ' '.join(x for x in (producer.get('application'), producer.get('version')) if x) or '-']
    if mesh.get('dimensionality'):
        parts.append(str(mesh['dimensionality']))
    cells = counts.get('cells')
    if cells is not None:
        parts.append(self.tr('{0} cells').format(f'{cells:,}' if isinstance(cells, int) else cells))
    if regions:
        parts.append(self.tr('{0} regions').format(len(regions)) if len(regions) != 1 else self.tr('1 region'))
    return ' \u00b7 '.join(parts)


def _gw6FileTitle(self, s):
    source = s.get('source') or {}
    producer = s.get('producer') or {}
    fc = s.get('foamcad')
    parts = [str(source.get('file') or '-'),
             ' '.join(x for x in (producer.get('application'), producer.get('version')) if x) or '-',
             str(s.get('route') or self.tr('route not given')),
             self.tr('from FoamCAD {0}').format(fc.get('name') or '-') if fc else self.tr('not from FoamCAD')]
    return self.tr('File: {0}').format(' \u00b7 '.join(parts))


def _gw6AtAGlance(self):
    s = self._summary
    # a framed strip, not a group box: the summary's group boxes stay the data groups
    from PySide6.QtWidgets import QFrame
    box = QFrame()
    box.setObjectName('summaryAtAGlance')
    box.setFrameShape(QFrame.Shape.StyledPanel)
    layout = QVBoxLayout(box)
    layout.addWidget(_label(self.tr('At a glance'), role='heading'))
    filled = sum(int(f.get('count') or 0) for f in (s.get('filled') or []) if isinstance(f, dict)
                 and isinstance(f.get('count'), (int, float)))
    items = [('summaryGlanceFilled', self.tr('Filled'), filled, None),
             ('summaryGlanceLeft', self.tr('Left for you'), _gw6Count(s.get('leftForPerson')), 'warning'),
             ('summaryGlanceFailed', self.tr('Failed'), _gw6Count(s.get('failed')), 'danger'),
             ('summaryGlanceUnresolved', self.tr('Unresolved'), _gw6Count(s.get('unresolved')), 'warning')]
    report = s.get('reimport')
    if report:
        items.append(('summaryGlanceKept', self.tr('Kept on re-import'), _gw6Count(report.get('kept')), None))
    strip = QHBoxLayout()
    for name, title, count, tone in items:
        label = _label(f'{title}: {count}', tone=tone if count else None, wrap=False)
        label.setObjectName(name)
        strip.addWidget(label)
    strip.addStretch(1)
    layout.addLayout(strip)
    line = _label(_gw6FileLine(self, s), role='muted')
    line.setObjectName('summaryGlanceIdentity')
    layout.addWidget(line)
    return box


def _gw6Closed(self, box, title, name):
    section = CollapsibleGroup(title, name, self)
    box.setTitle('')
    section.setBodyWidget(box)
    return section


def _gw6MeshTwoColumns(box):
    """Mesh: the counts beside the Regions table (two columns) when both are there."""
    layout = box.layout()
    table = next((t for t in box.findChildren(QTableWidget) if t.objectName() == 'summaryRegions'), None)
    form = next((layoutAt(layout, i) for i in range(layout.count())
                 if isinstance(layoutAt(layout, i), QFormLayout)), None)
    if table is None or form is None:
        return
    heading = next((widgetAt(layout, i) for i in range(layout.count())
                    if isinstance(widgetAt(layout, i), QLabel)), None)
    layout.removeItem(form)
    right = QVBoxLayout()
    for w in (heading, table):
        if w is not None:
            layout.removeWidget(w)
            right.addWidget(w)
    right.addStretch(1)
    row = QHBoxLayout()
    row.addLayout(form)
    row.addLayout(right, 1)
    layout.insertLayout(0, row)


def _gw6_init(self, parent, summary):
    _FoamMeshSummaryDialog_init_before_gw6(self, parent, summary)
    body = self._body
    taken = []
    while body.count():                      # the boxes and the stretch; the boxes are re-added below
        item = body.takeAt(0)
        if item.widget() is not None:
            taken.append(item.widget())
    boxes = {w.objectName(): w for w in taken}
    body.addWidget(_gw6AtAGlance(self))
    order = [n for n in _GW6_ORDER if n != 'summaryNotes']
    order += [w.objectName() for w in taken if w.objectName() not in _GW6_ORDER
              and w.objectName() not in ('summaryMesh', 'summaryFile')]   # a box this list does not name
    order.append('summaryNotes')
    for name in order:
        if name in boxes:
            body.addWidget(boxes[name])
    for label in (boxes['summaryNotes'].findChildren(QLabel) if 'summaryNotes' in boxes else []):
        setRole(label, '')                   # Notes in normal type, not small and muted
    if 'summaryMesh' in boxes:
        _gw6MeshTwoColumns(boxes['summaryMesh'])
        body.addWidget(_gw6Closed(self, boxes['summaryMesh'], self.tr('Mesh'), 'summaryMeshSection'))
    if 'summaryFile' in boxes:
        body.addWidget(_gw6Closed(self, boxes['summaryFile'], _gw6FileTitle(self, self._summary),
                                  'summaryFileSection'))
    body.addStretch(1)


_gw6_init.__wrapped__ = _FoamMeshSummaryDialog_init_before_gw6
FoamMeshSummaryDialog.__init__ = _gw6_init

# GW.7 t5: keep the wrapped __init__'s annotations, which typing.get_type_hints reads (FF-0770, as panel_layout.wrapInit).
import functools  # noqa: E402
functools.update_wrapper(_gw6_init, _FoamMeshSummaryDialog_init_before_gw6)
