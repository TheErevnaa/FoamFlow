#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from threading import Lock
from uuid import UUID, uuid4

from foamflow.coredb import coredb
from foamflow.base.graphic.graphic import Graphic
from foamflow.base.units.field_units import convertSavedRange

from foamflow.coredb.libdb import nsmap

from foamflow_core.async_signal import AsyncSignal


GRAPHICS_NAME_PREFIX = 'Graphics'


_mutex = Lock()


class GraphicsDB:
    GRAPHICS_PATH = '/graphics'

    def __new__(cls, *args, **kwargs):
        with _mutex:
            if not hasattr(cls, '_instance'):
                cls._instance = super(GraphicsDB, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _mutex:
            if hasattr(self, '_initialized'):
                return
            else:
                self._initialized = True

        self.reportAdded    = AsyncSignal(UUID)
        self.reportUpdated  = AsyncSignal(UUID)
        self.removingReport = AsyncSignal(UUID)

        self._reports: dict[UUID, Graphic] = {}
        self._loading = False

    @property
    def isLoading(self) -> bool:
        """True while load() is replaying saved graphics, so listeners can tell
        a bulk restore apart from an interactive add (e.g. to avoid stealing
        the focused dock tab on project open)."""
        return self._loading

    async def load(self):
        self._loading = True
        try:
            self._reports = await self._parseGraphics()

            for report in self._reports.values():
                report.instanceUpdated.asyncConnect(self._reportUpdated)
                await self.reportAdded.emit(report.uuid)
        finally:
            self._loading = False

    async def close(self):
        for report in self._reports.values():
            await self.removingReport.emit(report.uuid)

        self._reports = {}

    async def _parseGraphics(self) -> dict[UUID, Graphic]:
        reports = {}
        parent = coredb.CoreDB().getElement(self.GRAPHICS_PATH)

        for e in parent.findall('graphic', namespaces=nsmap):
            # W2-E A-12: one graphic that cannot be built or read is logged and
            # isolated; it no longer aborts the load of every other graphic.
            try:
                c = Graphic.fromElement(e)
            except Exception:
                logging.getLogger(__name__).exception('graphic could not be parsed; skipped')
                continue
            reports[c.uuid] = c
            if convertSavedRange(c):     # GH U-2: once; the flag stops a second time
                c.saveToCoreDB()

            c.time = latestTime() or c.time      # the time is not saved: a reopened graphic shows the last results, not 0
            if len(c.getScaffolds()) == 0:
                continue

            try:
                await c.updatePolyMesh()
            except Exception:
                logging.getLogger(__name__).exception(
                    'graphic %s could not be read; kept without data', c.uuid)

        return reports

    def convertSavedRanges(self) -> list[UUID]:
        """GH U-2: bring every loaded graphic's saved manual colour range into the
        unit it is shown in now (after the kinematic pressure switch changed)."""
        changed = []
        for report in self._reports.values():
            if convertSavedRange(report):
                report.saveToCoreDB()
                changed.append(report.uuid)
        return changed

    def isScaffoldUsed(self, scaffoldUuid: UUID) -> bool:
        for report in self._reports.values():
            if report.hasScaffold(scaffoldUuid):
                return True

        return False

    async def updatePolyMeshAll(self):
        for report in self._reports.values():
            await report.updatePolyMesh()

    def getVisualReports(self):
        return self._reports

    def getVisualReport(self, uuid: UUID):
        return self._reports[uuid]

    async def addVisualReport(self, report: Graphic):
        self.storeNewReport(report)
        await self.reportAdded.emit(report.uuid)

    def storeNewReport(self, report: Graphic):
        """GW.7 nsh: the one add path of a new graphic (workspace.graphic.add via
        addVisualReport, and results_api GraphicsAPI.create / duplicate): check,
        stamp the kind, write, keep.  No signal: the caller announces it."""
        if report.uuid in self._reports:
            raise AssertionError

        # W4-GFX: a graphic's kind is persisted from the moment it exists (G9)
        from foamflow.base.graphic.graphic_kind import stampKind
        stampKind(report)
        report.saveToCoreDB()   # self-wraps in a CoreDB transaction

        self._reports[report.uuid] = report

        report.instanceUpdated.asyncConnect(self._reportUpdated)

    async def removeVisualReport(self, report: Graphic):
        if report.uuid not in self._reports:
            raise AssertionError

        await self.removingReport.emit(report.uuid)

        with coredb.CoreDB():
            coredb.CoreDB().removeElement(self.GRAPHICS_PATH + report.xpath())

        del self._reports[report.uuid]

    async def _reportUpdated(self, uuid: UUID):
        if uuid not in self._reports:
            return

        report = self._reports[uuid]

        await self.reportUpdated.emit(report.uuid)

    def nameDuplicates(self, uuid: UUID, name: str) -> bool:
        candidate = str(name).strip().casefold()
        for v in self._reports.values():
            if v.name.strip().casefold() == candidate and v.uuid != uuid:
                return True

        return False

    def getNewGraphicName(self, prefix: str = GRAPHICS_NAME_PREFIX) -> str:
        return self._getNewVisualReportName(prefix)

    def _getNewVisualReportName(self, prefix: str) -> str:
        folded = prefix.casefold()
        suffixes = [
            v.name[len(prefix):] for v in self._reports.values()
            if v.name.casefold().startswith(folded)]
        for i in range(1, 1000):
            if f'-{i}' not in suffixes:
                return f'{prefix}-{i}'
        return f'{prefix}-{uuid4()}'


# GW.7 nsh: the P4 CMAP-20 field colour-map default is installed by the base layer when
# GraphicsDB is loaded, so a headless API process (a local API client) and the GUI behave the same.
# Idempotent: colormap_view_hooks' own call finds it installed and does nothing.
def _installColourDefaults() -> None:
    try:
        from foamflow.base.render import colormap_defaults
        colormap_defaults.installCreationHook()
    except Exception:   # noqa: BLE001 - a default never blocks the store
        logging.getLogger(__name__).warning('colour-map default creation hook not installed', exc_info=True)


_installColourDefaults()


# R11.26 (owner 2026-12-21, "if it's visible it should be visible"): what a graphic shows when it is opened later.
#: ``surface uuid -> ids of the display items an open view re-cuts itself`` (graphic_view sets it)
drawnItems = None


async def _surfaceMoved(uuid: UUID) -> None:
    """Re-cut a changed surface for the graphics that are not on screen: only an open view followed it, so a
    contour opened after its plane was moved still showed the cut at the old place."""
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    scaffold = ScaffoldsDB().findScaffold(uuid)
    if scaffold is None:
        return
    drawn = drawnItems(uuid) if drawnItems is not None else ()
    for graphic in list(GraphicsDB()._reports.values()):
        item = graphic.displayItems.get(uuid)
        if item is None or item.dataSet is None or id(item) in drawn or getattr(graphic, 'polyMesh', None) is None:
            continue
        try:
            item.dataSet = await scaffold.getDataSet(graphic.polyMesh)
        except Exception:
            logging.getLogger(__name__).exception('graphic %s: surface %s could not be cut again', graphic.uuid, uuid)


_loadReports = GraphicsDB.load


async def _loadAndFollowSurfaces(self):
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    if not getattr(self, '_followsSurfaces', False):
        self._followsSurfaces = True
        ScaffoldsDB().scaffoldUpdated.asyncConnect(_surfaceMoved)
    await _loadReports(self)


GraphicsDB.load = _loadAndFollowSurfaces


def latestTime() -> 'str | None':
    """The case's last saved time (its folder name); None without results."""
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.results.results_service import ResultsService
    try:
        context = ResultsService.instance().context(FileSystem.caseRoot())
        latest = context.latest_value()
        return None if latest is None else context.resolve(latest).dir_name
    except Exception:
        logging.getLogger(__name__).debug('latest time not known', exc_info=True)
        return None
