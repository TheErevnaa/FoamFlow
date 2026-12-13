#!/usr/bin/env python
# -*- coding: utf-8 -*-

from threading import Lock
from typing import NamedTuple, cast
from uuid import UUID, uuid4

from PySide6.QtCore import QCoreApplication

from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
from foamflow.base.scaffold.curve_scaffold import CurveScaffold
from foamflow.base.scaffold.disk_scaffold import DiskScaffold
from foamflow.base.scaffold.iso_clip import IsoClipScaffold
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.point_scaffold import PointScaffold

from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.rake_scaffold import RakeScaffold
from foamflow.base.scaffold.region_scaffold import RegionScaffold
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
from foamflow.coredb import coredb
from foamflow_core.async_signal import AsyncSignal


BOUNDARY_SCAFFOLD_NAME_PREFIX = 'boundary'
DISK_SCAFFOLD_NAME_PREFIX = 'disk-scaffold'
ISO_SURFACE_NAME_PREFIX = 'iso-surface'
LINE_SCAFFOLD_NAME_PREFIX = 'line-scaffold'
RAKE_SCAFFOLD_NAME_PREFIX = 'rake'
PARALLELOGRAM_NAME_PREFIX = 'parallelogram'
PLANE_SCAFFOLD_NAME_PREFIX = 'plane-scaffold'
SPHERE_SCAFFOLD_NAME_PREFIX = 'sphere-scaffold'

_mutex = Lock()


class ScaffoldsDB:
    def __new__(cls, *args, **kwargs):
        with _mutex:
            if not hasattr(cls, '_instance'):
                cls._instance = super(ScaffoldsDB, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _mutex:
            if hasattr(self, '_initialized'):
                return
            else:
                self._initialized = True

        self.scaffoldAdded = AsyncSignal(UUID)
        self.scaffoldUpdated = AsyncSignal(UUID)
        self.removingScaffold = AsyncSignal(UUID)

        self._scaffolds: dict[UUID, Scaffold] = {}

    def load(self):
        scaffolds: dict[UUID, Scaffold] = {}

        scaffolds.update(BoundaryScaffold.parseScaffolds())
        scaffolds.update(DiskScaffold.parseScaffolds())
        scaffolds.update(IsoSurface.parseScaffolds())
        scaffolds.update(LineScaffold.parseScaffolds())
        scaffolds.update(RakeScaffold.parseScaffolds())
        scaffolds.update(Parallelogram.parseScaffolds())
        scaffolds.update(PlaneScaffold.parseScaffolds())
        scaffolds.update(SphereScaffold.parseScaffolds())
        scaffolds.update(PointScaffold.parseScaffolds())
        scaffolds.update(IsoClipScaffold.parseScaffolds())
        scaffolds.update(RegionScaffold.parseScaffolds())
        scaffolds.update(CurveScaffold.parseScaffolds())

        for s in scaffolds.values():
            s.instanceUpdated.asyncConnect(self._scaffoldUpdated)

        self._scaffolds = scaffolds

    def getScaffolds(self):
        return self._scaffolds

    def getScaffold(self, uuid: UUID):
        return self._getOrRaise(uuid)  # ScaffoldNotFoundError(KeyError) names the uuid

    def hasScaffold(self, uuid: UUID):
        return uuid in self._scaffolds

    async def addScaffold(self, scaffold: Scaffold):
        self.storeNewScaffold(scaffold)  # GW.7 nsh: the one add path (the editor's Save, results_api scaffolds._add)
        await self.scaffoldAdded.emit(scaffold.uuid)

    def _writeNewScaffold(self, scaffold: Scaffold):  # CoreDB writes must run inside a transaction (require_transaction)
        with coredb.CoreDB():
            scaffold.addElement()
    def storeNewScaffold(self, scaffold: Scaffold):  # check, validate (GFX-FU-023), write, keep; no signal
        if scaffold.uuid in self._scaffolds: raise AssertionError  # noqa: E701 (line-neutral, FF-H712)
        self.validateScaffold(scaffold)  # raises ScaffoldValidationError
        self._writeNewScaffold(scaffold)
        self._scaffolds[scaffold.uuid] = scaffold
        scaffold.instanceUpdated.asyncConnect(self._scaffoldUpdated)

    async def removeScaffold(self, scaffold: Scaffold):
        if scaffold.uuid not in self._scaffolds:
            raise AssertionError

        await self.removingScaffold.emit(scaffold.uuid)

        with coredb.CoreDB():
            scaffold.removeElement()

        del self._scaffolds[scaffold.uuid]

    async def _scaffoldUpdated(self, uuid: UUID):
        if uuid not in self._scaffolds:
            return

        scaffold = self._scaffolds[uuid]

        try:
            with coredb.CoreDB():
                scaffold.removeElement()
                scaffold.addElement()
        except Exception:
            # C-03: CoreDB rolled the write back; bring the live object back in
            # step with the stored element before the failure propagates, so
            # memory and CoreDB never disagree and nothing is published.
            self._restoreFromStore(scaffold)
            raise

        await self.scaffoldUpdated.emit(scaffold.uuid)

    async def refreshAllScaffolds(self):
        for scaffold in self._scaffolds.values():
            await self.scaffoldUpdated.emit(scaffold.uuid)

    # def getBoundariesInUse(self):
    #     boundaries = []

    #     for scaffold in self._scaffolds.values():
    #         if isinstance(scaffold, BoundaryScaffold):
    #             boundaries.append(scaffold.bcid)

    #     return boundaries

    def nameDuplicates(self, uuid: UUID, name: str) -> bool:
        candidate = str(name).strip().casefold()
        for scaffold in self._scaffolds.values():
            if (scaffold.name.strip().casefold() == candidate
                    and scaffold.uuid != uuid):
                return True

        return False

    def getNewBoundaryScaffoldName(self) -> str:
        return self._getNewScaffoldName(BOUNDARY_SCAFFOLD_NAME_PREFIX)

    def getNewDiskName(self) -> str:
        return self._getNewScaffoldName(DISK_SCAFFOLD_NAME_PREFIX)

    def getNewIsoSurfaceName(self) -> str:
        return self._getNewScaffoldName(ISO_SURFACE_NAME_PREFIX)

    def getNewLineName(self) -> str:
        return self._getNewScaffoldName(LINE_SCAFFOLD_NAME_PREFIX)

    def getNewRakeName(self) -> str:
        return self._getNewScaffoldName(RAKE_SCAFFOLD_NAME_PREFIX)

    def getNewParallelogramName(self) -> str:
        return self._getNewScaffoldName(PARALLELOGRAM_NAME_PREFIX)

    def getNewPlaneName(self) -> str:
        return self._getNewScaffoldName(PLANE_SCAFFOLD_NAME_PREFIX)

    def getNewPointName(self) -> str:
        return self._getNewScaffoldName('point')

    def getNewIsoClipName(self) -> str:
        return self._getNewScaffoldName('iso-clip')

    def getNewRegionName(self) -> str:
        return self._getNewScaffoldName('region')

    def getNewCurveName(self) -> str:
        return self._getNewScaffoldName('curve')

    def getNewSphereName(self) -> str:
        return self._getNewScaffoldName(SPHERE_SCAFFOLD_NAME_PREFIX)

    def _getNewScaffoldName(self, prefix: str) -> str:
        suffixes = [scaffold.name[len(prefix):] for scaffold in self._scaffolds.values() if scaffold.name.startswith(prefix)]
        for i in range(1, 1000):
            if f'-{i}' not in suffixes:
                return f'{prefix}-{i}'
        return f'{prefix}-{uuid4()}'

    def scaffoldTypeString(self, uuid: UUID):
        if uuid not in self._scaffolds:
            return None

        scaffold = self._scaffolds[uuid]
        if isinstance(scaffold, BoundaryScaffold):
            return QCoreApplication.translate('Scaffold', 'Boundary')
        elif isinstance(scaffold, DiskScaffold):
            return QCoreApplication.translate('Scaffold', 'Disk')
        elif isinstance(scaffold, IsoSurface):
            return QCoreApplication.translate('Scaffold', 'Iso-surface')
        elif isinstance(scaffold, RakeScaffold):
            return QCoreApplication.translate('Scaffold', 'Rake')
        elif isinstance(scaffold, LineScaffold):
            return QCoreApplication.translate('Scaffold', 'Line')
        elif isinstance(scaffold, Parallelogram):
            return QCoreApplication.translate('Scaffold', 'Parallelogram')
        elif isinstance(scaffold, PlaneScaffold):
            return QCoreApplication.translate('Scaffold', 'Plane')
        elif isinstance(scaffold, SphereScaffold):
            return QCoreApplication.translate('Scaffold', 'Sphere')
        elif isinstance(scaffold, PointScaffold):
            return QCoreApplication.translate('Scaffold', 'Point')
        elif isinstance(scaffold, IsoClipScaffold):
            return QCoreApplication.translate('Scaffold', 'Iso-clip')
        elif isinstance(scaffold, RegionScaffold):
            return QCoreApplication.translate('Scaffold', 'Region')
        elif isinstance(scaffold, CurveScaffold):
            return QCoreApplication.translate('Scaffold', 'Curve')
        else:
            return None


    def rematchBoundaries(self):
        for scaffold in self._scaffolds.values():
            if isinstance(scaffold, BoundaryScaffold):
                cast(BoundaryScaffold, scaffold).rematchBoundaries()

    # ---- W1-E (GFX-019 database half / C-02, C-03): safe lookup, reference
    # queries and staged validate -> persist -> publish.  Appended at the end
    # of the class (imports are local) so lines cited by the defect register
    # above keep their numbers.

    def findScaffold(self, uuid) -> Scaffold | None:
        """The scaffold for ``uuid`` (UUID or its string form), or None."""
        key = _asUuid(uuid)
        return None if key is None else self._scaffolds.get(key)

    def _getOrRaise(self, uuid) -> Scaffold:
        scaffold = self.findScaffold(uuid)
        if scaffold is None:
            raise ScaffoldNotFoundError(uuid)
        return scaffold

    def scaffoldReferences(self, uuid) -> list:
        """Every saved object that refers to scaffold ``uuid``.

        Graphics reference a scaffold through their display items; saved
        report definitions (e.g. a Surface report) hold its uuid in their
        options.  Plots copy coordinates and hold no reference.  Returns a
        list of ScaffoldReference(kind, uuid, name), kind in
        {'graphic', 'report'}; empty when nothing refers to it.
        """
        from foamflow.base.graphic.graphics_db import GraphicsDB
        from foamflow.base.report.report import ReportManager

        key = _asUuid(uuid)
        if key is None:
            return []
        references = []
        for graphic in GraphicsDB().getVisualReports().values():
            if graphic.hasScaffold(key):
                references.append(ScaffoldReference('graphic', graphic.uuid, graphic.name))
        for report in ReportManager.getReportDefinitions():
            if _mentions(report.options, str(key)):
                references.append(ScaffoldReference('report', report.uuid, report.name))
        return references

    def isScaffoldReferenced(self, uuid) -> bool:
        return bool(self.scaffoldReferences(uuid))

    def scaffoldErrors(self, scaffold: Scaffold) -> list[str]:
        """Why ``scaffold`` (a staged copy; fields may still be raw text)
        cannot be stored: duplicate name, semantic checks
        (validation.scaffoldErrors), then an XSD dry run on a copy of the
        CoreDB tree.  Empty list = storable.  Mutates nothing."""
        from foamflow.base.scaffold.validation import scaffoldErrors

        errors = []
        if self.nameDuplicates(scaffold.uuid, scaffold.name):
            errors.append(QCoreApplication.translate('ScaffoldValidation', 'Surface Name already exists.'))
        errors.extend(scaffoldErrors(scaffold))
        if not errors:
            errors = self._schemaErrors(scaffold)
        return errors

    def validateScaffold(self, scaffold: Scaffold):
        """Raise ScaffoldValidationError when ``scaffold`` cannot be stored."""
        from foamflow.base.scaffold.validation import ScaffoldValidationError

        errors = self.scaffoldErrors(scaffold)
        if errors:
            raise ScaffoldValidationError(errors)

    async def updateScaffold(self, scaffold: Scaffold, draft: Scaffold):
        """Validate ``draft``, persist it in place of ``scaffold``, then copy
        its fields onto the live object and publish scaffoldUpdated.

        On any failure the live object and CoreDB are both unchanged and the
        exception (ScaffoldValidationError, or the CoreDB error) propagates.
        """
        if (scaffold.uuid not in self._scaffolds or draft.uuid != scaffold.uuid
                or type(draft) is not type(scaffold)):
            raise AssertionError

        draft = _typedCopy(draft)
        self.validateScaffold(draft)

        with coredb.CoreDB():
            scaffold.removeElement()
            draft.addElement()

        _copyFields(draft, scaffold)

        await self.scaffoldUpdated.emit(scaffold.uuid)

    def _restoreFromStore(self, scaffold: Scaffold):
        stored = type(scaffold).parseScaffolds().get(scaffold.uuid)
        if stored is not None:
            _copyFields(stored, scaffold)

    def _schemaErrors(self, scaffold: Scaffold) -> list[str]:
        import copy

        from lxml import etree

        from foamflow.coredb.coredb import _insert_in_order
        from foamflow.coredb.libdb import nsmap

        db = coredb.CoreDB()
        try:
            element = scaffold.toElement()
        except Exception as e:  # e.g. a None field lxml cannot serialise
            return [str(e)]
        container = _CONTAINERS.get(etree.QName(element).localname)
        tree = copy.deepcopy(db.getXmlTree())
        parent = tree.getroot().find(f'scaffolds/{container}', namespaces=nsmap)
        if parent is None and container in ('regionScaffolds', 'curveScaffolds'):
            # Case files saved before WP-40 lack these containers; addElement()
            # adds them through ensureContainer(), so stage them here too.
            scaffolds = tree.getroot().find('scaffolds', namespaces=nsmap)
            if scaffolds is not None:
                parent = etree.SubElement(scaffolds, etree.QName(scaffolds).namespace and
                                          '{%s}%s' % (etree.QName(scaffolds).namespace, container) or container)
        if container is None or parent is None:
            return [f'No scaffold container for {etree.QName(element).localname}']
        for child in list(parent):
            if child.findtext('uuid', namespaces=nsmap) == str(scaffold.uuid):
                parent.remove(child)
        _insert_in_order(parent, element)
        try:
            db._xmlSchema.assertValid(tree)
        except etree.DocumentInvalid as e:
            return [QCoreApplication.translate('ScaffoldValidation',
                                               'The case file rejects this value: {0}').format(e)]
        return []


class ScaffoldNotFoundError(KeyError):
    """getScaffold(uuid) for a uuid that is not (or no longer) a scaffold.
    A KeyError so existing ``except KeyError`` callers keep working."""


class ScaffoldReference(NamedTuple):
    kind: str      # 'graphic' | 'report'
    uuid: UUID     # the referring graphic / report definition
    name: str


_CONTAINERS = {
    'boundary': 'boundaries',
    'diskScaffold': 'diskScaffolds',
    'isoClip': 'isoClips',
    'surface': 'isoSurfaces',
    'lineScaffold': 'lineScaffolds',
    'parallelogram': 'parallelograms',
    'planeScaffold': 'planeScaffolds',
    'pointScaffold': 'pointScaffolds',
    'rakeScaffold': 'rakeScaffolds',
    'regionScaffold': 'regionScaffolds',
    'curveScaffold': 'curveScaffolds',
    'sphereScaffold': 'sphereScaffolds',
}


def _asUuid(value) -> UUID | None:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _mentions(value, key: str) -> bool:
    if isinstance(value, str):  # every token: '<uuid>' or 'scaffold:<uuid>' (REP F item 3)
        return any(w in (key, 'scaffold:' + key) for w in value.replace(',', ' ').split())
    if isinstance(value, dict):
        return any(_mentions(v, key) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_mentions(v, key) for v in value)
    return False


def _initFields(scaffold):
    import dataclasses
    return [f for f in dataclasses.fields(scaffold) if f.init and f.name != 'uuid']


def _typedCopy(scaffold):
    """A copy whose int-typed fields hold ints (dialog drafts carry text)."""
    import dataclasses
    changes = {}
    for f in _initFields(scaffold):
        value = getattr(scaffold, f.name)
        if f.type in (int, 'int') and isinstance(value, str):
            try:
                changes[f.name] = int(value)
            except ValueError:
                pass  # left as text; validation reports it
    return dataclasses.replace(scaffold, **changes)


def _copyFields(source, target):
    for f in _initFields(source):
        value = getattr(source, f.name)
        if isinstance(value, (list, dict, set)):
            value = type(value)(value)  # never share a container
        setattr(target, f.name, value)


# ---- Wave 4 SCF (EOF override, seam S-OVR; cited line :96 unaffected): the
# reference query also asks the slots consumers registered in
# scaffold_references (image recipes, plots, function objects, ...), so the
# workspace delete guard, the editor's "Used by" and the results API agree.
def _scaffoldReferencesWithSlots(self, uuid) -> list:
    from foamflow.base.scaffold.scaffold_references import registered_references

    from foamflow.base.scaffold.scaffold_references import superseded_kinds

    superseded = superseded_kinds()
    references = [r for r in _scaffoldReferencesLegacy(self, uuid) if r.kind not in superseded]
    key = _asUuid(uuid)
    if key is None:
        return references
    seen = {(r.kind, str(r.uuid)) for r in references}
    for ref in registered_references(key):
        if (ref.kind, str(ref.uuid)) not in seen:
            seen.add((ref.kind, str(ref.uuid)))
            references.append(ScaffoldReference(ref.kind, ref.uuid, ref.name))
    return references


def _scaffoldSlotReferences(self, uuid) -> list:
    """Every reference with the persisted slot that holds the uuid
    (built-in graphic/report slots first, then registered slots)."""
    from foamflow.base.scaffold.scaffold_references import (builtin_references, registered_references,
                                                            superseded_kinds)

    key = _asUuid(uuid)
    if key is None:
        return []
    superseded = superseded_kinds()
    legacy = [r for r in _scaffoldReferencesLegacy(self, key) if r.kind not in superseded]
    return builtin_references(legacy) + registered_references(key)


_scaffoldReferencesLegacy = ScaffoldsDB.scaffoldReferences
ScaffoldsDB.scaffoldReferences = _scaffoldReferencesWithSlots
ScaffoldsDB.scaffoldSlotReferences = _scaffoldSlotReferences


# ---- Phase 1 section tool (EOF seam; no cited line moves): one save = ONE CoreDB
# write + ONE scaffoldUpdated.  updateScaffold already persists and publishes, so
# the callers' extra scaffold.markUpdated() (per-instance signal) only made
# _scaffoldUpdated rewrite CoreDB and emit scaffoldUpdated a second time.  The
# update now tells the per-instance listeners itself, with the DB's own listener
# muted for that one emit (a ContextVar: task-local, set only around the emit).
import contextvars as _contextvars

_INSTANCE_NOTIFY_ONLY = _contextvars.ContextVar('scaffold_instance_notify_only', default=False)
_scaffoldUpdatedOrig = ScaffoldsDB._scaffoldUpdated
_updateScaffoldOrig = ScaffoldsDB.updateScaffold


async def _scaffoldUpdatedUnlessNotifyOnly(self, uuid):
    if _INSTANCE_NOTIFY_ONLY.get():
        return  # updateScaffold has just written CoreDB and emitted scaffoldUpdated
    await _scaffoldUpdatedOrig(self, uuid)


async def _updateScaffoldNotifyingInstance(self, scaffold, draft):
    await _updateScaffoldOrig(self, scaffold, draft)
    signal = getattr(scaffold, 'instanceUpdated', None)
    if signal is None:
        return
    token = _INSTANCE_NOTIFY_ONLY.set(True)
    try:
        await signal.emit(scaffold.uuid)
    finally:
        _INSTANCE_NOTIFY_ONLY.reset(token)


ScaffoldsDB._scaffoldUpdated = _scaffoldUpdatedUnlessNotifyOnly
ScaffoldsDB.updateScaffold = _updateScaffoldNotifyingInstance


# ---- P4 surf (EOF seam; no cited line moves): the derived surface kind
# (derived_scaffold.DerivedScaffold: parallel planes, cylinder/cone, threshold /
# slice / merge of saved surfaces, wall offset, wall-adjacent cells,
# streamlines, voxel resample) is loaded, named, validated and schema-checked
# like the other kinds.
_CONTAINERS['derivedScaffold'] = 'derivedScaffolds'
_loadWithoutDerived = ScaffoldsDB.load
_scaffoldTypeStringWithoutDerived = ScaffoldsDB.scaffoldTypeString
_scaffoldErrorsWithoutDerived = ScaffoldsDB.scaffoldErrors
_schemaErrorsWithoutDerived = ScaffoldsDB._schemaErrors


def _loadWithDerived(self):
    from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
    _loadWithoutDerived(self)
    derived = DerivedScaffold.parseScaffolds()
    for s in derived.values():
        s.instanceUpdated.asyncConnect(self._scaffoldUpdated)
    self._scaffolds.update(derived)


def _scaffoldTypeStringWithDerived(self, uuid):
    from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
    scaffold = self._scaffolds.get(uuid)
    if isinstance(scaffold, DerivedScaffold):
        return QCoreApplication.translate('Scaffold', scaffold.label())
    return _scaffoldTypeStringWithoutDerived(self, uuid)


def _scaffoldErrorsWithDerived(self, scaffold):
    from foamflow.base.scaffold.derived_scaffold import DerivedScaffold
    if not isinstance(scaffold, DerivedScaffold):
        return _scaffoldErrorsWithoutDerived(self, scaffold)
    from foamflow.base.scaffold.validation import nameRuleError
    errors = []
    if self.nameDuplicates(scaffold.uuid, scaffold.name):
        errors.append(QCoreApplication.translate('ScaffoldValidation', 'Surface Name already exists.'))
    rule = nameRuleError(scaffold.name)
    if rule:
        errors.append(rule)
    errors.extend(QCoreApplication.translate('ScaffoldValidation', e) for e in scaffold.errors())
    if not errors:
        errors = self._schemaErrors(scaffold)
    return errors


def _schemaErrorsWithDerived(self, scaffold):
    from foamflow.base.scaffold.derived_scaffold import CONTAINER, DerivedScaffold
    if not isinstance(scaffold, DerivedScaffold):
        return _schemaErrorsWithoutDerived(self, scaffold)
    import copy

    from lxml import etree

    from foamflow.coredb.coredb import _insert_in_order
    from foamflow.coredb.libdb import nsmap

    db = coredb.CoreDB()
    try:
        element = scaffold.toElement()
    except Exception as e:
        return [str(e)]
    tree = copy.deepcopy(db.getXmlTree())
    parent = tree.getroot().find(f'scaffolds/{CONTAINER}', namespaces=nsmap)
    if parent is None:      # a case file saved before the kind: addElement adds it
        scaffolds = tree.getroot().find('scaffolds', namespaces=nsmap)
        if scaffolds is None:
            return ['No scaffold container for derivedScaffold']
        namespace = etree.QName(scaffolds).namespace
        parent = etree.SubElement(scaffolds, '{%s}%s' % (namespace, CONTAINER) if namespace else CONTAINER)
    for child in list(parent):
        if child.findtext('uuid', namespaces=nsmap) == str(scaffold.uuid):
            parent.remove(child)
    _insert_in_order(parent, element)
    try:
        db._xmlSchema.assertValid(tree)
    except etree.DocumentInvalid as e:
        return [QCoreApplication.translate('ScaffoldValidation',
                                           'The case file rejects this value: {0}').format(e)]
    return []


ScaffoldsDB.load = _loadWithDerived
ScaffoldsDB.scaffoldTypeString = _scaffoldTypeStringWithDerived
ScaffoldsDB.scaffoldErrors = _scaffoldErrorsWithDerived
ScaffoldsDB._schemaErrors = _schemaErrorsWithDerived
