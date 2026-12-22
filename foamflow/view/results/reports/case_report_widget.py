#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-29 / WP-E: the "Case report" tab of the Reports page (mockup ``reportsHTML``).

Placement (the Reports page owner, WP-F)::

    widget = CaseReportWidget.forWorkspace(workspace)   # Images wired to the Images page
    tabs.addTab(widget, 'Case report')                  # or page.addSection(widget, 'Case report')

Layout, in the mockup's order: Title page; What goes in · N sections (All /
Setup only, six groups of sections, each with its description); Output
(Format, Paper, Folder, File name, Will write, Images, When done); the
actions Preview, Export report, Save these choices as a template.  A saved
template is offered in the Template row above the title page.

Formats are PDF, Word and Markdown (decision D-5: no HTML).  The widget only
collects choices and calls the read-only builder (services/case_report_data)
plus the writers; it never writes to the case or the CoreDB.  The files it
writes are the exported report and, on request, the user-level template store.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from foamflow.services import case_report_data as D
from foamflow.view.results.reports import case_report
from foamflow.view.results.reports.case_report_templates import TemplateStore
from foamflow.view.widgets.narrow_widgets import (ElidedLabel, WrapCheckBox, fitFormsAndCombos,
                                                  wrapRow)

_EXT = {'pdf': 'pdf', 'docx': 'docx', 'md': 'md'}
_NO_TEMPLATE = ''

logger = logging.getLogger(__name__)


def _token(key, fallback):
    try:
        from foamflow.view.theming.status_colors import token
        return token(key)
    except Exception:
        return fallback


def _openFile(path):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class ImagesSelection:
    """``imagesProvider`` that reads what is ticked on the Images page.

    The Images page is a sibling page built by the workspace's page registry;
    when it has not been opened yet nothing is ticked (``ticked() == 0``)."""

    def __init__(self, workspace):
        self._workspace = workspace

    def _items(self):
        ws = self._workspace
        try:
            from foamflow.view.main_window.navigator_view import MenuItem
            page = ws.pageRegistry().cachedPages().get(MenuItem.MENU_RESULTS_IMAGES)
            return list(page.model.selectedItems()) if page is not None else []
        except Exception:
            return []

    def model(self):
        try:
            from foamflow.view.main_window.navigator_view import MenuItem
            page = self._workspace.pageRegistry().cachedPages().get(MenuItem.MENU_RESULTS_IMAGES)
            return page.model if page is not None else None
        except Exception:
            return None

    def ticked(self):
        return len(self._items())

    def unsaved(self):
        return D.imagesFromItems(self._items())[1]

    def __call__(self):
        return D.imagesFromItems(self._items())[0]


class CaseReportWidget(QWidget):
    exported = Signal(str)
    failed = Signal(str)

    def __init__(self, reader=None, caseDirProvider=None, imagesProvider=None, parent=None,
                 templateStore=None):
        super().__init__(parent)
        self.setObjectName('results.caseReport')
        self._reader = reader
        self._caseDir = caseDirProvider or D.defaultCaseDir
        self._images = imagesProvider        # () -> list[ImageRef] | None (None = case images/)
        self._templates = templateStore if templateStore is not None else TemplateStore()
        self.openHook = _openFile            # (path) -> None; replaced by tests
        self.askTemplateName = self._askTemplateName
        self._preview = None
        self._watchedModel = None
        self._build()
        self._reloadTemplates()
        self._refresh()

    @classmethod
    def forWorkspace(cls, workspace, parent=None, **kw):
        """The widget with Images wired to the Images page's ticked items."""
        return cls(imagesProvider=ImagesSelection(workspace) if workspace is not None else None,
                   parent=parent, **kw)

    # ------------------------------------------------------------------ UI
    def _build(self):
        root = QVBoxLayout(self)

        self._templateRow = QWidget()
        tr = QHBoxLayout(self._templateRow)
        tr.setContentsMargins(0, 0, 0, 0)
        tr.addWidget(QLabel(self.tr('Template')))
        self._template = QComboBox()
        self._template.setObjectName('results.caseReport.template')
        self._template.activated.connect(lambda _i: self.applyTemplate(self._template.currentData()))
        tr.addWidget(self._template, 1)
        root.addWidget(self._templateRow)

        title = QGroupBox(self.tr('Title page'))
        form = QFormLayout(title)
        self._fields = {}
        for key, label, hint in (('title', 'Title', ''), ('author', 'Author', 'your name'),
                                 ('org', 'Organisation', 'optional'),
                                 ('notes', 'Notes', 'purpose, revision…')):
            e = QLineEdit()
            e.setObjectName(f'results.caseReport.{key}')
            if hint:
                e.setPlaceholderText(self.tr(hint))
            self._fields[key] = e
            form.addRow(self.tr(label), e)
        self._fields['title'].setText('Case report')
        root.addWidget(title)

        self._sectionsBox = QGroupBox(self.tr('What goes in'))
        self._sectionsBox.setObjectName('results.caseReport.sections')
        bl = QVBoxLayout(self._sectionsBox)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addStretch(1)
        for text, setup_only in ((self.tr('All'), False), (self.tr('Setup only'), True)):
            b = QPushButton(text)
            b.setObjectName('results.caseReport.' + ('setupOnly' if setup_only else 'all'))
            b.clicked.connect(lambda _=False, so=setup_only: self.selectSections(D.SETUP_ONLY if so else D.SECTION_KEYS))
            bar.addWidget(b)
        bl.addLayout(bar)
        accent = _token('accent', '#2f6fdf')
        muted = _token('text.muted', '#777777')
        self._checks = {}
        for group, items in D.RSEC:
            g = QLabel(group.upper())
            if not self._checks:          # the first group label heads the All row
                g.setStyleSheet(f'color: {accent}; font-size: 11px; font-weight: 600;')
                bar.insertWidget(0, g)
            else:
                g.setStyleSheet(f'color: {accent}; font-size: 11px; font-weight: 600; margin-top: 6px;')
                bl.addWidget(g)
            for key, t, desc in items:
                c = WrapCheckBox(t)
                c.setToolTip(desc)
                c.setChecked(True)
                c.setObjectName(f'results.caseReport.sec.{key}')
                f = c.font()
                f.setBold(True)
                c.setFont(f)
                c.toggled.connect(self._refresh)
                self._checks[key] = c
                bl.addWidget(c)
                d = QLabel(desc)
                d.setWordWrap(True)
                d.setStyleSheet(f'color: {muted}; font-size: 11px; margin-left: 22px;')
                bl.addWidget(d)
        root.addWidget(self._sectionsBox)

        out = QGroupBox(self.tr('Output'))
        of = QFormLayout(out)
        self._format = QComboBox()
        self._format.setObjectName('results.caseReport.format')
        for k, label in (('pdf', 'PDF'), ('docx', 'Word (.docx)'), ('md', 'Markdown (images embedded)')):
            self._format.addItem(label, k)
        self._paper = QComboBox()
        self._paper.setObjectName('results.caseReport.paper')
        self._paper.addItems(['A4', 'Letter'])
        self._folder = QLineEdit()
        self._folder.setObjectName('results.caseReport.folder')
        self._name = QLineEdit(D.DEFAULT_NAME)
        self._name.setObjectName('results.caseReport.name')
        self._name.setToolTip(self.tr('{case} is the case folder name, {date} today (YYYY-MM-DD)'))
        # one line, '…' in the middle when the sheet is narrow; the tooltip
        # and text() keep the whole path (a path has no space to wrap at)
        self._willWrite = ElidedLabel(mode=Qt.TextElideMode.ElideMiddle)
        self._willWrite.setObjectName('results.caseReport.willWrite')
        self._willWrite.setStyleSheet('font-family: Consolas, "Courier New", monospace;')
        self._media = WrapCheckBox()
        self._media.setObjectName('results.caseReport.media')
        self._media.setChecked(True)
        self._openWhenDone = QCheckBox(self.tr('Open the report'))
        self._openWhenDone.setObjectName('results.caseReport.open')
        self._openWhenDone.setChecked(True)
        of.addRow(self.tr('Format'), self._format)
        of.addRow(self.tr('Paper'), self._paper)
        of.addRow(self.tr('Folder'), self._folder)
        of.addRow(self.tr('File name'), self._name)
        of.addRow(QLabel(self.tr('Will write')))          # the path on its own full-width row
        of.addRow(self._willWrite)
        of.addRow(self.tr('Images'), self._media)
        of.addRow(self.tr('When done'), self._openWhenDone)
        for w in (self._folder, self._name):
            w.textChanged.connect(self._refresh)
        self._format.currentIndexChanged.connect(self._refresh)
        root.addWidget(out)

        self.previewButton = QPushButton(self.tr('Preview'))
        self.previewButton.setObjectName('results.caseReport.preview')
        self.previewButton.clicked.connect(self.showPreview)
        self.exportButton = QPushButton(self.tr('Export report'))
        self.exportButton.setObjectName('results.caseReport.export')
        self.exportButton.setDefault(True)
        self.exportButton.clicked.connect(self.exportReport)
        self.saveTemplateButton = QPushButton(self.tr('Save these choices as a template'))
        self.saveTemplateButton.setObjectName('results.caseReport.saveTemplate')
        self.saveTemplateButton.clicked.connect(lambda: self.saveTemplate())
        # the three actions wrap instead of setting the sheet's width
        root.addWidget(wrapRow([self.previewButton, self.exportButton, self.saveTemplateButton]))

        self._status = QLabel()
        self._status.setObjectName('results.caseReport.status')
        self._status.setWordWrap(True)
        root.addWidget(self._status)
        root.addStretch(1)
        fitFormsAndCombos(self)
        from foamflow.view.results.workspace.fit_helpers import fitResultsPage
        fitResultsPage(self)

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()

    def _watchImages(self):
        """Follow the Images page's selection once that page exists."""
        model_fn = getattr(self._images, 'model', None)
        model = model_fn() if callable(model_fn) else None
        if model is not None and model is not self._watchedModel and hasattr(model, 'changed'):
            model.changed.connect(self._refresh)
            self._watchedModel = model

    def _refresh(self, *_):
        n = len(self.selectedSections())
        self._sectionsBox.setTitle(self.tr('What goes in · {0} sections').format(n))
        self._folder.setPlaceholderText(str(D.defaultReportFolder(self._caseDir())))
        self._willWrite.setText(str(self.outputPath()))
        self._paper.setEnabled(self._format.currentData() == 'pdf')    # FA-A51-3: only the PDF writer reads it
        self._watchImages()
        self._media.setText(self._mediaLabel())

    def _mediaLabel(self):
        if self._images is None:
            case = self._caseDir()
            n = len(D.discoverImages(case)) if case else 0
            return self.tr("Use the {0} images saved in the case's images/ folder").format(n)
        ticked = getattr(self._images, 'ticked', None)
        n = ticked() if callable(ticked) else len(self._images() or [])
        return self.tr('Use the {0} items ticked in Images').format(n)

    # ----------------------------------------------------------------- API
    def selectSections(self, keys):
        keys = set(keys)
        for k, c in self._checks.items():
            c.setChecked(k in keys)

    def selectedSections(self):
        return [k for k in D.SECTION_KEYS if self._checks[k].isChecked()]

    def setOutput(self, fmt, folder, name):
        self._format.setCurrentIndex(max(0, self._format.findData(fmt)))
        self._folder.setText(str(folder))
        self._name.setText(name)

    def outputPath(self, now=None):
        fmt = self._format.currentData()
        case = self._caseDir()
        folder = self._folder.text().strip()
        folder = Path(folder) if folder else D.defaultReportFolder(case)
        return folder / f'{D.expandName(self._name.text(), case, now)}.{_EXT[fmt]}'

    def mediaEnabled(self):
        return self._media.isChecked()

    def setMediaEnabled(self, on):
        self._media.setChecked(bool(on))

    def openWhenDone(self):
        return self._openWhenDone.isChecked()

    def setOpenWhenDone(self, on):
        self._openWhenDone.setChecked(bool(on))

    def _reportImages(self):
        """``images`` for the builder: None = the case's images/ folder."""
        if not self._media.isChecked():
            return []
        return self._images() if self._images else None

    def _documentArgs(self):
        """The page's choices as the case_report_* operations' parameters."""
        f = {k: e.text() for k, e in self._fields.items()}
        case = self._caseDir()
        return {'case_dir': str(case) if case else '', 'title': f['title'] or 'Case report',
                'author': f['author'], 'organisation': f['org'], 'notes': f['notes'],
                'sections': self.selectedSections(), 'images': self._reportImages(), 'reader': self._reader}

    def buildDocument(self):
        """S6A: results.reports.case_report_document (the document object, in-process)."""
        try:
            return _command('results.reports.case_report_document', self._documentArgs(), raw=True)
        except CommandError as exc:
            raise (exc.cause or exc) from None

    def exportReport(self):
        path = self.outputPath()
        try:     # S6A: results.reports.case_report_export (folder created, document built, file written)
            done = _command('results.reports.case_report_export',
                            {'path': str(path), 'format': self._format.currentData(),
                             'paper': self._paper.currentText(), **self._documentArgs()})
        except CommandError as exc:
            ex = exc.cause or exc
            msg = self.tr('Report export failed: {0}').format(ex)
            self._status.setText(msg)
            self.failed.emit(msg)
            return None
        text = self.tr('Written {0} with {1} sections').format(path, done['sections'])
        unsaved_fn = getattr(self._images, 'unsaved', None)
        unsaved = unsaved_fn() if (callable(unsaved_fn) and self._media.isChecked() and not self._namedFailures) else []
        if unsaved:
            text += self.tr('; not in the report, because they could not be drawn: {0}').format(
                ', '.join(unsaved))
        self._status.setText(text)
        self.exported.emit(str(path))
        if self._openWhenDone.isChecked():
            try:
                self.openHook(path)
            except Exception:
                logger.exception('could not open %s', path)
        return path

    # -------------------------------------------------------------- preview
    def showPreview(self):
        """'Case report preview': the document built from the case, as the PDF lays it out."""
        try:
            doc = self.buildDocument()
        except Exception as ex:
            msg = self.tr('Preview failed: {0}').format(ex)
            self._status.setText(msg)
            self.failed.emit(msg)
            return None
        dlg = self._preview
        if dlg is None:
            dlg = QDialog(self)
            dlg.setObjectName('results.caseReport.previewDialog')
            dlg.setWindowTitle(self.tr('Case report preview'))
            dlg.resize(760, 860)
            lay = QVBoxLayout(dlg)
            head = QHBoxLayout()
            head.addWidget(QLabel(f"<b>{self.tr('Case report preview')}</b>"))
            head.addStretch(1)
            exp = QPushButton(self.tr('Export'))
            exp.setObjectName('results.caseReport.previewExport')
            exp.clicked.connect(lambda: self.exportButton.click())
            head.addWidget(exp)
            close = QPushButton(self.tr('Close'))
            close.clicked.connect(dlg.close)
            head.addWidget(close)
            lay.addLayout(head)
            dlg._browser = QTextBrowser()
            dlg._browser.setObjectName('results.caseReport.previewText')
            lay.addWidget(dlg._browser)
            self._preview = dlg
        browser = dlg._browser
        try:
            browser.document().setHtml(case_report.previewHtml(doc, browser.document()))
        except Exception as ex:
            msg = self.tr('Preview failed: {0}').format(ex)
            self._status.setText(msg)
            self.failed.emit(msg)
            return None
        self._toFirstPage(browser)      # RG-146
        dlg.show()
        dlg.raise_()
        return dlg

    def previewDialog(self):
        return self._preview

    # ------------------------------------------------------------ templates
    def choices(self):
        return {'title': self._fields['title'].text(), 'author': self._fields['author'].text(),
                'org': self._fields['org'].text(), 'notes': self._fields['notes'].text(),
                'sections': self.selectedSections(), 'format': self._format.currentData(),
                'paper': self._paper.currentText(), 'folder': self._folder.text(),
                'name': self._name.text(), 'media': self._media.isChecked(),
                'open': self._openWhenDone.isChecked()}

    def setChoices(self, c):
        for k in ('title', 'author', 'org', 'notes'):
            if k in c:
                self._fields[k].setText(str(c[k]))
        if 'sections' in c:
            self.selectSections([k for k in c['sections'] if k in self._checks])
        if 'format' in c and self._format.findData(c['format']) >= 0:
            self._format.setCurrentIndex(self._format.findData(c['format']))
        if 'paper' in c and self._paper.findText(str(c['paper'])) >= 0:
            self._paper.setCurrentText(str(c['paper']))
        if 'folder' in c:
            self._folder.setText(str(c['folder']))
        if 'name' in c:
            self._name.setText(str(c['name']))
        if 'media' in c:
            self._media.setChecked(bool(c['media']))
        if 'open' in c:
            self._openWhenDone.setChecked(bool(c['open']))
        self._refresh()

    def _askTemplateName(self):
        name, ok = QInputDialog.getText(self, self.tr('Save as a report template'),
                                        self.tr('Template name'), text=self._fields['title'].text())
        return name if ok else None

    def saveTemplate(self, name=None):
        if name is None:
            name = self.askTemplateName()
        if not name or not str(name).strip():
            return None
        try:     # S6A: results.reports.case_report_template_save
            path = Path(_command('results.reports.case_report_template_save',
                                 {'name': str(name), 'choices': self.choices(), 'store_path': self._storePath()})['path'])
        except CommandError as exc:
            self._status.setText(self.tr('Template not saved: {0}').format(exc.cause or exc))
            return None
        self._reloadTemplates(select=str(name).strip())
        self._status.setText(self.tr('Saved as a report template; it is offered for every case.'))
        return path

    def _storePath(self):
        return str(self._templates.path())

    def templateNames(self):
        return _command('results.reports.case_report_templates', {'store_path': self._storePath()})

    def applyTemplate(self, name):
        if not name:
            return False
        try:     # S6A: results.reports.case_report_template_get
            c = _command('results.reports.case_report_template_get', {'name': name, 'store_path': self._storePath()})
        except CommandError:
            return False
        self.setChoices(c)
        self._status.setText(self.tr('Template "{0}" applied').format(name))
        return True

    def _reloadTemplates(self, select=None):
        names = self.templateNames()
        self._template.blockSignals(True)
        self._template.clear()
        self._template.addItem(self.tr('(choose a saved template)'), _NO_TEMPLATE)
        for n in names:
            self._template.addItem(n, n)
        if select is not None and self._template.findData(select) >= 0:
            self._template.setCurrentIndex(self._template.findData(select))
        self._template.blockSignals(False)
        self._templateRow.setVisible(bool(names))


# S6A (S6-1): the page's export, document and templates go through the command layer.
from foamflow.commands import CommandError  # noqa: E402


def _command(op_id, params, raw=False):
    from foamflow.commands import session
    return session().call(op_id, params, raw=raw)


# --------------------------------------------------------------------- FF-0452 (T6-F3)
# Owner's answer to S4 Q4 (2026-11-22): "Ticked in Images". The saved plots ticked on
# the Images page go into the case report as figures drawn at build time. Preview and
# Export first run results.reports.case_report_figures (the one plot generator, through
# results.plots.export_image) on the ticked plot ids and add its figures to ``images``;
# the "not embedded" warning then names only what is still not drawn (graphics, scenes,
# monitor charts). With no saved plot ticked the buttons work exactly as before
# (synchronously). Appended at the module tail (FF-H712).
FIGURES_FOLDER = 'figures'        # next to the exported report: <report folder>/figures


def _isSavedPlot(item):
    return getattr(item, 'kind', '') == 'chart' and getattr(item, 'grp', '') == 'Plots'


def _plotIdOf(item):
    ref = getattr(item, 'ref', None)
    uid = getattr(ref, 'uid', None)
    if uid is not None:
        return str(uid)
    ident = str(getattr(item, 'id', ''))
    return ident.split(':', 1)[1] if ident.startswith('chart:') else ident


def _imagesPlotIds(self):
    """The ticked saved plots (Images page group "Plots"), as plot ids, in tick order."""
    return [_plotIdOf(it) for it in self._items() if _isSavedPlot(it)]


def _imagesUnsavedExcept(self, drawnIds=()):
    """``unsaved()`` without the saved plots that were drawn as figures."""
    drawn = {str(i) for i in drawnIds or ()}
    keep = [it for it in self._items() if not (_isSavedPlot(it) and _plotIdOf(it) in drawn)]
    return D.imagesFromItems(keep)[1]


ImagesSelection.plotIds = _imagesPlotIds
ImagesSelection.unsavedExcept = _imagesUnsavedExcept


def _tickedPlotIds(self):
    if not self._media.isChecked():
        return []
    fn = getattr(self._images, 'plotIds', None)
    return list(fn()) if callable(fn) else []


async def _drawTickedPlots(self):
    """results.reports.case_report_figures on the ticked saved plots; [] when none.
    A refusal is shown in the status line and the report goes on without them."""
    ids = self._tickedPlotIds()
    if not ids:
        return []
    from foamflow.commands import session
    case = self._caseDir()
    params = {'plots': ids, 'folder': str(self.outputPath().parent / FIGURES_FOLDER),
              'case_dir': str(case) if case else ''}
    try:
        return list(await session().call_async('results.reports.case_report_figures', params) or [])
    except CommandError as exc:
        self._figureError = str(exc.cause or exc)
        return []


_reportImagesWithoutFigures = CaseReportWidget._reportImages


def _reportImagesWithFigures(self):
    images = _reportImagesWithoutFigures(self)
    figures = getattr(self, '_figures', None)
    if not figures or not self._media.isChecked():
        return images
    return list(images or []) + [{'caption': f['caption'], 'path': f['path']} for f in figures]


_reportImagesWithFigures.__name__ = '_reportImages'
_reportImagesWithFigures.__wrapped__ = _reportImagesWithoutFigures
CaseReportWidget._reportImages = _reportImagesWithFigures


class _UnsavedAfterFigures:
    """The images provider as exportReport sees it while figures are held: its
    ``unsaved`` leaves out the plots that were drawn (the warning names only the rest)."""

    def __init__(self, provider, drawnIds):
        self._provider, self._drawn = provider, list(drawnIds)

    def __call__(self):
        return self._provider()

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def unsaved(self):
        fn = getattr(self._provider, 'unsavedExcept', None)
        return fn(self._drawn) if callable(fn) else self._provider.unsaved()


async def _withFigures(self, run):
    self._figureError = ''
    figures = await self._drawTickedPlots()
    provider = self._images
    self._figures = figures
    if figures:
        self._images = _UnsavedAfterFigures(provider, [f['plot'] for f in figures])
    try:
        out = run()
    finally:
        self._figures, self._images = None, provider
    if self._figureError:
        self._status.setText(self._status.text() + self.tr('; plots not drawn: {0}').format(self._figureError))
    return out


async def _exportReportAsync(self):
    """Export with the ticked saved plots drawn first (results.reports.case_report_figures)."""
    return await self._withFigures(self.exportReport)


async def _showPreviewAsync(self):
    """Preview with the ticked saved plots drawn first (results.reports.case_report_figures)."""
    return await self._withFigures(self.showPreview)


def _runClicked(self, syncFn, asyncFn):
    if not self._tickedPlotIds():
        return syncFn()
    from foamflow.core_utils import tasks
    try:
        return tasks.spawn(asyncFn(), owner=self, name='case report figures')
    except RuntimeError:            # no event loop: the report without drawn plots, as before
        return syncFn()


def _exportClicked(self, *_signalArgs):
    return self._runClicked(self.exportReport, self.exportReportAsync)


def _previewClicked(self, *_signalArgs):
    return self._runClicked(self.showPreview, self.showPreviewAsync)


_buildWithoutFigureRoutes = CaseReportWidget._build


def _buildWithFigureRoutes(self):
    _buildWithoutFigureRoutes(self)
    self.previewButton.clicked.disconnect(self.showPreview)
    self.previewButton.clicked.connect(self._previewClicked)
    self.exportButton.clicked.disconnect(self.exportReport)
    self.exportButton.clicked.connect(self._exportClicked)


_buildWithFigureRoutes.__name__ = '_build'
_buildWithFigureRoutes.__wrapped__ = _buildWithoutFigureRoutes
CaseReportWidget._build = _buildWithFigureRoutes
CaseReportWidget._figures = None
CaseReportWidget._figureError = ''
CaseReportWidget._tickedPlotIds = _tickedPlotIds
CaseReportWidget._drawTickedPlots = _drawTickedPlots
CaseReportWidget._withFigures = _withFigures
CaseReportWidget._runClicked = _runClicked
CaseReportWidget._exportClicked = _exportClicked
CaseReportWidget._previewClicked = _previewClicked
CaseReportWidget.exportReportAsync = _exportReportAsync
CaseReportWidget.showPreviewAsync = _showPreviewAsync


# --------------------------------------------------------------------- RG-125, RG-146 (R11.26)
# The ticked graphics, scenes and monitor charts are drawn when the report is built, as the
# saved plots already were (``case_report_views``); an item that fails is named and the rest
# goes in. Appended at the module tail (FF-H712).
from foamflow.view.results.reports import case_report_views as V  # noqa: E402


def _imagesViewItems(self):
    """The ticked items that must be drawn on the canvas or from a chart (no file, no saved plot)."""
    return [it for it in self._items() if getattr(it, 'kind', '') in ('gfx', 'scene', 'chart') and not _isSavedPlot(it)
            and not getattr(it, 'path', None)]


def _imagesProviderOfPage(self):
    try:
        from foamflow.view.main_window.navigator_view import MenuItem
        page = self._workspace.pageRegistry().cachedPages().get(MenuItem.MENU_RESULTS_IMAGES)
        return getattr(page, '_provider', None)
    except Exception:   # noqa: BLE001 - no Images page yet: nothing is ticked
        return None


def _unsavedExceptDrawn(self, drawnIds=()):
    drawn = {str(i) for i in drawnIds or ()}
    keep = [it for it in self._items() if str(getattr(it, 'id', '')) not in drawn
            and not (_isSavedPlot(it) and _plotIdOf(it) in drawn)]
    return D.imagesFromItems(keep)[1]


ImagesSelection.viewItems = _imagesViewItems
ImagesSelection.viewProvider = _imagesProviderOfPage
ImagesSelection.unsavedExcept = _unsavedExceptDrawn


def _tickedViews(self):
    fn = getattr(self._images, 'viewItems', None) if self._media.isChecked() else None
    return list(fn()) if callable(fn) else []


async def _drawTickedPlotsEach(self):
    """The ticked saved plots; when one cannot be drawn the others still are."""
    figures = await _drawPlotsTogether(self)
    ids = self._tickedPlotIds()
    if figures or not ids:
        return figures
    names = {_plotIdOf(it): it.name for it in getattr(self._images, '_items', lambda: [])() if _isSavedPlot(it)}
    if len(ids) == 1:
        self._figureError = f'{names.get(ids[0], "")}: {V.plain(self._figureError, names)}'.strip(': ')
        return []
    errors = []
    for plot in ids:
        self._figureError = ''
        self._onlyPlot = plot
        try:
            done = await _drawPlotsTogether(self)
        finally:
            self._onlyPlot = None
        figures = figures + done
        if self._figureError:
            errors.append(f'{names.get(plot, "")}: {V.plain(self._figureError, names)}'.strip(': '))
    self._figureError = '; '.join(errors)
    return figures


def _plotIdsOrOne(self):
    only = getattr(self, '_onlyPlot', None)
    return [only] if only else _tickedPlotIds(self)


def _drawingText(self, index, count, name):
    self._status.setText(self.tr('Drawing {0} of {1}: {2}').format(index, count, name))


async def _withAllFigures(self, run):
    if self._drawing:
        return None
    self._drawing = True
    buttons = (self.previewButton, self.exportButton)
    provider, items = self._images, self._tickedViews()
    self._figureError = ''
    for button in buttons:
        button.setEnabled(False)
    try:
        figures = await self._drawTickedPlots()
        plotError = self._figureError
        views, viewErrors = [], []
        if items:
            views, viewErrors = await V.drawViews(provider.viewProvider(), items,
                                                  self.outputPath().parent / FIGURES_FOLDER, self._drawingText)
        self._figures = figures + views
        if self._figures:
            self._images = _UnsavedAfterFigures(provider, [f.get('item') or f['plot'] for f in self._figures])
        failed = [e for e in (plotError, *viewErrors) if e]
        self._namedFailures = bool(failed)
        out = run()
        if failed:
            self._status.setText(self._status.text() + self.tr('; not in the report: {0}').format('; '.join(failed)))
        return out
    finally:
        self._figures, self._images, self._namedFailures, self._drawing = None, provider, False, False
        for button in buttons:
            button.setEnabled(True)


def _reportImagesInOrder(self):
    images = _reportImagesAll(self)
    items = getattr(self._images, '_items', None)
    if not images or not getattr(self, '_figures', None) or not callable(items):
        return images
    files = _reportImagesWithoutFigures(self)
    return [{'caption': r['caption'], 'path': r['path']} if isinstance(r, dict) else r
            for r in V.inTickedOrder(items(), list(files or []) + list(self._figures), _plotIdOf)]


def _runClickedDrawing(self, syncFn, asyncFn):
    if not self._tickedPlotIds() and not self._tickedViews():
        return syncFn()
    from foamflow.core_utils import tasks
    try:
        return tasks.spawn(asyncFn(), owner=self, name='case report figures')
    except RuntimeError:            # no event loop: the report without what must be drawn
        return syncFn()


def _toFirstPage(self, browser):
    """The preview opens at its title, whatever part was read before (RG-146)."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor

    def top():
        browser.moveCursor(QTextCursor.MoveOperation.Start)
        browser.ensureCursorVisible()
    top()
    QTimer.singleShot(0, browser, top)      # after the first layout at the window's own width


_drawPlotsTogether = CaseReportWidget._drawTickedPlots
_reportImagesAll = CaseReportWidget._reportImages
_reportImagesInOrder.__name__ = '_reportImages'
_reportImagesInOrder.__wrapped__ = _reportImagesWithoutFigures
CaseReportWidget._drawing = False
CaseReportWidget._onlyPlot = None
CaseReportWidget._namedFailures = False
CaseReportWidget._tickedViews = _tickedViews
CaseReportWidget._tickedPlotIds = _plotIdsOrOne
CaseReportWidget._drawTickedPlots = _drawTickedPlotsEach
CaseReportWidget._withFigures = _withAllFigures
CaseReportWidget._drawingText = _drawingText
CaseReportWidget._reportImages = _reportImagesInOrder
CaseReportWidget._runClicked = _runClickedDrawing
CaseReportWidget._toFirstPage = _toFirstPage
