#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Image recipes and their project store, widget-free (Wave 4 GFX S-MOVE).

Moved here from ``view/results/workspace/image_recipes.py`` (0 register-cited
lines; the old module re-exports every name) so ``results().media``
(recipes, save_recipe, apply_recipe) uses the same recipe, the same
``.images_page.json`` store and the same apply/restore backend as the Images
page, without importing a view module.

* `ImageRecipe`        how one saved picture was made
* `ProjectImageStore`  recipes, user presets and export settings,
                       ``<case>/results/media/.images_page.json``
* `RecipeBackend`      records a recipe from the live graphic, applies a recipe
                       to the real VTK pipeline and restores it
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import logging
import math
import os
import re
import tempfile
import time as _time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

STORE_NAME = '.images_page.json'
STORE_VERSION = 1

# mockup PL: plane -> normal axis
PLANES = {'XY': 'z', 'YZ': 'x', 'XZ': 'y'}
CAMERAS = ('+X', '−X', '+Y', '−Y', '+Z', '−Z', 'Iso')
SIZES = ('1280 × 720', '1920 × 1080', '3840 × 2160')
_STD_DIRECTIONS = {'+X': (1, 0, 0), '−X': (-1, 0, 0), '+Y': (0, 1, 0),
                   '−Y': (0, -1, 0), '+Z': (0, 0, 1), '−Z': (0, 0, -1),
                   'Iso': (1, 1, 1)}
_AXIS_INDEX = {'x': 0, 'y': 1, 'z': 2}

def now() -> float:
    return _time.time()


def sizeText(w: int, h: int) -> str:
    return f'{int(w)} × {int(h)}'


def parseSize(text: str) -> tuple:
    nums = [int(n) for n in re.findall(r'\d+', str(text or ''))]
    if len(nums) >= 2 and nums[0] > 0 and nums[1] > 0:
        return nums[0], nums[1]
    return 1920, 1080


# ====================================================================== #
# The recipe
# ====================================================================== #
@dataclass
class ImageRecipe:
    """How one picture is made (names follow the mockup's S.images entries)."""
    file: str = ''              # store key: name in the media folder, or absolute path
    graphicUid: str = ''
    graphicName: str = ''
    field: str = ''             # '<category>:<codeName>'
    fieldText: str = ''
    component: int = 0          # VectorComponent value, 0 = keep the graphic's
    plane: str = ''             # XY / YZ / XZ; '' = the graphic is not on an axis plane
    off: float = 0.0            # plane position along its normal [m]
    t: float = 0.0
    cmap: str = ''              # ColormapScheme member name
    view: str = 'Iso'           # one of CAMERAS
    camera: Optional[dict] = None   # the exact camera at export time
    cameraView: str = ''        # `view` the exact camera was matched to
    res: str = SIZES[1]
    created: float = 0.0

    @property
    def id(self) -> str:
        return Path(self.file).stem if self.file else ''

    def size(self) -> tuple:
        return parseSize(self.res)

    def usesExactCamera(self) -> bool:
        """The saved camera is used until the Camera choice is changed."""
        return bool(self.camera) and self.view == self.cameraView

    def toDict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def fromDict(cls, data) -> 'ImageRecipe':
        known = {f.name for f in dataclasses.fields(cls)}
        out = cls(**{k: v for k, v in (data or {}).items() if k in known})
        if out.view not in CAMERAS:
            out.view = 'Iso'
        if out.plane and out.plane not in PLANES:
            out.plane = ''
        return out


def nearestCamera(camera: Optional[dict]) -> str:
    """The standard view closest to a serialized camera's viewing direction."""
    try:
        pos, fp = camera['position'], camera['focalPoint']
        d = [float(pos[i]) - float(fp[i]) for i in range(3)]
    except (TypeError, KeyError, IndexError, ValueError):
        return 'Iso'
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    best, score = 'Iso', -2.0
    for name, direction in _STD_DIRECTIONS.items():
        m = math.sqrt(sum(c * c for c in direction))
        s = sum(d[i] * direction[i] for i in range(3)) / (n * m)
        if s > score + 1e-9:
            best, score = name, s
    return best


def cameraKey(view: str) -> str:
    """CAMERAS label -> SceneManager.setStandardView key."""
    return str(view).replace('−', '-').lower()


def planeOf(scaffold) -> Optional[tuple]:
    """(plane, offset) when a plane scaffold's normal is a coordinate axis."""
    try:
        n = [float(getattr(scaffold, f'normal{c}')) for c in 'XYZ']
        o = [float(getattr(scaffold, f'origin{c}')) for c in 'XYZ']
    except (AttributeError, TypeError, ValueError):
        return None
    length = math.sqrt(sum(c * c for c in n))
    if length <= 0:
        return None
    n = [c / length for c in n]
    for plane, axis in PLANES.items():
        i = _AXIS_INDEX[axis]
        if abs(abs(n[i]) - 1.0) < 1e-6:
            return plane, o[i]
    return None


def _num(v: float) -> str:
    text = repr(float(v))
    return text[:-2] if text.endswith('.0') else text


def applyPlane(scaffold, plane: str, off: float) -> None:
    """Set a plane scaffold to the axis plane ``plane`` at ``off`` (in memory)."""
    axis = PLANES[plane]
    for c in 'XYZ':
        setattr(scaffold, f'normal{c}', '1' if c.lower() == axis else '0')
    setattr(scaffold, f'origin{axis.upper()}', _num(off))


_SCAFFOLD_KEYS = tuple(f'{p}{c}' for p in ('origin', 'normal') for c in 'XYZ')
_GRAPHIC_KEYS = ('field', 'fieldComponent', 'fieldDisplayName', 'useCustomRange', 'colorScheme', 'time')


# ====================================================================== #
# Persistence with the project
# ====================================================================== #
class ProjectImageStore:
    """Recipes, user presets and export settings of one project.

    ``root`` is the case's media folder; with no root everything is kept in
    memory only (``persistent`` is False)."""

    def __init__(self, root=None):
        self.root = Path(root) if root else None
        self._data = {'version': STORE_VERSION, 'recipes': {}, 'presets': {}, 'settings': None}
        self.load()

    @property
    def persistent(self) -> bool:
        return self.root is not None

    def path(self) -> Optional[Path]:
        return self.root / STORE_NAME if self.root is not None else None

    def load(self) -> None:
        p = self.path()
        if p is None or not p.is_file():
            return
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            logger.warning('images: %s is unreadable; starting empty', p, exc_info=True)
            return
        if isinstance(data, dict):
            self._data['recipes'] = dict(data.get('recipes') or {})
            self._data['presets'] = dict(data.get('presets') or {})
            self._data['settings'] = data.get('settings') or None

    def save(self) -> bool:
        p = self.path()
        if p is None:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.images_page_', suffix='.tmp', dir=str(p.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                json.dump(self._data, handle, indent=1, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError:
            logger.exception('images: could not write %s', p)
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False
        return True

    # -- keys ----------------------------------------------------------
    def keyFor(self, path) -> str:
        path = Path(path)
        if self.root is not None:
            try:
                return path.resolve().relative_to(self.root.resolve()).as_posix()
            except ValueError:
                pass
        return str(path.resolve())

    # -- recipes ---------------------------------------------------------
    def recipe(self, path) -> Optional[ImageRecipe]:
        data = self._data['recipes'].get(self.keyFor(path))
        return ImageRecipe.fromDict(data) if data else None

    def setRecipe(self, path, recipe: ImageRecipe, save: bool = True) -> None:
        recipe.file = self.keyFor(path)
        self._data['recipes'][recipe.file] = recipe.toDict()
        if save:
            self.save()

    def recipeKeys(self) -> list:
        return list(self._data['recipes'])

    def moveRecipe(self, oldPath, newPath) -> bool:
        """Re-key the recipe of ``oldPath`` to ``newPath`` (a media rename)
        and save; False -- with the store unchanged in memory -- when the
        store could not be written.  True when there was nothing to move."""
        old, new = self.keyFor(oldPath), self.keyFor(newPath)
        data = self._data['recipes'].get(old)
        if data is None:
            return True
        recipes = dict(self._data['recipes'])
        self._data['recipes'].pop(old)
        self._data['recipes'][new] = dict(data, file=new)
        if self.save():
            return True
        self._data['recipes'] = recipes
        return False

    # -- presets and settings -------------------------------------------
    def presets(self) -> dict:
        return dict(self._data['presets'])

    def setPreset(self, key: str, entry: dict) -> None:
        self._data['presets'][key] = entry
        self.save()

    def settings(self) -> Optional[dict]:
        return self._data['settings']

    def setSettings(self, values: dict) -> None:
        self._data['settings'] = dict(values)
        self.save()


def nextImageName(folder: Path, ext: str, taken=()) -> Path:
    """The next free ``image-NNNN.<ext>`` in ``folder`` (probes names, lists nothing)."""
    taken = {str(Path(t)) for t in taken}
    n = 1
    while ((Path(folder) / f'image-{n:04d}.{ext}').exists()
           or str(Path(folder) / f'image-{n:04d}.{ext}') in taken):
        n += 1
    return Path(folder) / f'image-{n:04d}.{ext}'


# ====================================================================== #
# Async helper (qasync in the app, a private loop in tests and scripts)
# ====================================================================== #
def runAsync(coro, done: Optional[Callable] = None, failed: Optional[Callable] = None):
    """Run ``coro``: scheduled on the running loop, else run to completion."""
    def finish(fut):
        exc = fut.exception()
        if exc is not None:
            logger.error('images: recipe task failed', exc_info=exc)
            if failed is not None:
                failed(exc)
        elif done is not None:
            done(fut.result())

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(coro)
        task.add_done_callback(finish)
        return task
    try:
        result = asyncio.run(coro)
    except Exception as exc:                           # noqa: BLE001
        logger.error('images: recipe task failed', exc_info=True)
        if failed is not None:
            failed(exc)
        return None
    if done is not None:
        done(result)
    return result


async def _maybeAwait(value):
    if inspect.isawaitable(value):
        return await value
    return value


# ====================================================================== #
# Backend: the real VTK pipeline of the Results workspace
# ====================================================================== #
class RecipeBackend:
    """Recipes against the Results workspace's graphics and canvas.

    Every lookup is injectable so the logic runs without a case:
    ``graphicFn(uid)``, ``scaffoldFn(uid)``, ``viewportFn()`` (the
    GraphicsViewportHost), ``exportFn(spec, source)``, ``timeDirFn(value)``
    (time value -> case time directory name; default: the plain number).

    Widget-free half of the Images page backend (Wave 4 GFX S-MOVE);
    ``view/results/workspace/image_recipes.WorkspaceRecipeBackend`` adds the
    canvas widget lookup and the ResultsContext time-directory resolution."""

    def __init__(self, workspace=None, graphicFn=None, scaffoldFn=None, viewportFn=None,
                 exportFn=None, timesFn=None, fieldsFn=None, graphicsFn=None, timeDirFn=None):
        self._workspace = workspace
        self._graphicFn = graphicFn or self._graphicFromDB
        self._scaffoldFn = scaffoldFn or self._scaffoldFromDB
        self._viewportFn = viewportFn or (lambda: getattr(self._workspace, '_viewport', None))
        self._exportFn = exportFn or self._imageExport
        self._timesFn = timesFn or self._timesFromCase
        self._fieldsFn = fieldsFn or self._fieldsFromCase
        self._graphicsFn = graphicsFn or self._graphicsFromDB
        self._timeDirFn = timeDirFn

    # -- default lookups --------------------------------------------------
    @staticmethod
    def _imageExport(spec, source):
        from foamflow.base.render import image_export
        return image_export.export(spec, source)

    @staticmethod
    def _graphicFromDB(uid):
        from uuid import UUID
        from foamflow.base.graphic.graphics_db import GraphicsDB
        try:
            return GraphicsDB().getVisualReport(UUID(str(uid)))
        except (ValueError, KeyError):
            return None

    @staticmethod
    def _graphicsFromDB() -> list:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        return list(GraphicsDB().getVisualReports().values())

    @staticmethod
    def _scaffoldFromDB(uid):
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        return ScaffoldsDB().findScaffold(uid)

    @staticmethod
    def _timesFromCase() -> list:
        from foamflow.services.results import result_files
        from foamflow.services.results.results_service import ResultsService
        return [float(t) for t in ResultsService.instance().context(result_files.case_root()).time_values()]

    @staticmethod
    def _fieldsFromCase() -> list:
        from foamflow.openfoam.solver_field import getAvailableFields
        return list(getAvailableFields(includeCoordinate=True))

    # -- choices for the editor ---------------------------------------------
    def graphics(self) -> list:
        try:
            return [(str(g.uuid), g.name) for g in self._graphicsFn()]
        except Exception:
            logger.debug('images: graphics list unavailable', exc_info=True)
            return []

    def fields(self) -> list:
        try:
            return [(fieldKey(f), f.text) for f in self._fieldsFn()]
        except Exception:
            logger.debug('images: field list unavailable', exc_info=True)
            return []

    @staticmethod
    def colourScales() -> list:
        try:
            from foamflow.base.graphic.color_scheme import ColormapScheme, colormapName
            return [(m.name, str(colormapName.get(m, m.value))) for m in ColormapScheme]
        except Exception:
            return []

    def times(self) -> list:
        try:
            return sorted(self._timesFn())
        except Exception:
            logger.debug('images: time list unavailable', exc_info=True)
            return []

    # -- canvas -----------------------------------------------------------
    def view(self):
        viewport = self._viewportFn()
        return viewport.currentView() if viewport is not None else None

    def renderWindow(self):
        view = self.view()
        inner = getattr(view, '_view', None)
        if inner is None:
            return None
        try:
            return inner.renderer().GetRenderWindow()
        except Exception:
            return None

    # -- recipe from what is on the model ------------------------------------
    def _planeScaffold(self, graphic):
        try:
            uids = list(graphic.getScaffolds())
        except Exception:
            return None
        for uid in uids:
            scaffold = self._scaffoldFn(uid)
            if scaffold is not None and planeOf(scaffold) is not None:
                return scaffold
        return None

    def recipeFor(self, graphic=None, size=(1920, 1080), timeValue=None) -> Optional[ImageRecipe]:
        """The recipe of ``graphic`` as it is now (camera from the canvas)."""
        if graphic is None:
            viewport = self._viewportFn()
            uid = getattr(viewport, 'currentGraphicUid', None)
            uid = uid() if callable(uid) else uid
            graphic = self._graphicFn(uid) if uid is not None else None
        if graphic is None:
            return None
        r = ImageRecipe(graphicUid=str(graphic.uuid), graphicName=str(graphic.name),
                        created=_time.time())
        f = getattr(graphic, 'field', None)
        if f is not None:
            r.field, r.fieldText = fieldKey(f), str(getattr(f, 'text', ''))
        r.component = int(getattr(graphic, 'fieldComponent', 0) or 0)
        scheme = getattr(graphic, 'colorScheme', None)
        r.cmap = getattr(scheme, 'name', '') or ''
        try:
            r.t = float(timeValue if timeValue is not None else graphic.time)
        except (TypeError, ValueError):
            r.t = 0.0
        scaffold = self._planeScaffold(graphic)
        if scaffold is not None:
            r.plane, r.off = planeOf(scaffold)
        viewport = self._viewportFn()
        camera = None
        if viewport is not None and hasattr(viewport, 'serializeCamera'):
            try:
                camera = viewport.serializeCamera()
            except Exception:
                camera = None
        if camera:
            r.camera = {k: list(v) if isinstance(v, (tuple, list)) else v for k, v in camera.items()}
            r.view = r.cameraView = nearestCamera(camera)
        r.res = sizeText(*size)
        return r

    # -- apply / restore -----------------------------------------------------
    def _field(self, key: str):
        for f in self._fieldsFn():
            if fieldKey(f) == key:
                return f
        return None

    async def show(self, graphic) -> None:
        viewport = self._viewportFn()
        if viewport is not None and hasattr(viewport, 'showGraphic'):
            viewport.showGraphic(graphic)
        if getattr(graphic, 'polyMesh', 1) is None:
            await _maybeAwait(graphic.updatePolyMesh())

    async def apply(self, recipe: ImageRecipe) -> dict:
        """Put the recipe on the model (in memory). Returns the restore token."""
        graphic = self._graphicFn(recipe.graphicUid)
        if graphic is None:
            raise LookupError(f'The graphic {recipe.graphicName or recipe.graphicUid} no longer exists')
        viewport = self._viewportFn()
        token_ = {'graphic': graphic,
                  'attrs': {k: getattr(graphic, k) for k in _GRAPHIC_KEYS if hasattr(graphic, k)},
                  'scaffold': None, 'scaffoldAttrs': None, 'camera': None,
                  'shown': getattr(viewport, 'currentGraphicUid', None)}
        if callable(token_['shown']):
            token_['shown'] = token_['shown']()
        if viewport is not None and hasattr(viewport, 'serializeCamera'):
            try:
                token_['camera'] = viewport.serializeCamera()
            except Exception:
                token_['camera'] = None
        await self.show(graphic)
        changed = False
        if recipe.field:
            f = self._field(recipe.field)
            if f is not None and f != graphic.field:
                graphic.field = f
                graphic.useCustomRange = False
                changed = True
        if recipe.component and getattr(graphic, 'fieldComponent', None) is not None:
            try:
                comp = type(graphic.fieldComponent)(int(recipe.component))
            except (TypeError, ValueError):
                comp = graphic.fieldComponent
            if comp != graphic.fieldComponent:
                graphic.fieldComponent = comp
                changed = True
        if changed and hasattr(graphic, 'getDefaultFieldDisplayName'):
            graphic.fieldDisplayName = graphic.getDefaultFieldDisplayName()
        if recipe.cmap:
            try:
                from foamflow.base.graphic.color_scheme import ColormapScheme
                graphic.colorScheme = ColormapScheme[recipe.cmap]
            except (KeyError, ImportError):
                logger.debug('images: unknown colour scale %s', recipe.cmap)
        graphic.time = resolveTime(recipe.t, self.times(), self._timeDirFn)
        if recipe.plane:
            scaffold = self._planeScaffold(graphic)
            if scaffold is not None:
                token_['scaffold'] = scaffold
                token_['scaffoldAttrs'] = {k: getattr(scaffold, k) for k in _SCAFFOLD_KEYS}
                applyPlane(scaffold, recipe.plane, recipe.off)
        await _maybeAwait(graphic.updatePolyMesh())
        self._applyCamera(recipe)
        return token_

    def _applyCamera(self, recipe: ImageRecipe) -> None:
        viewport = self._viewportFn()
        view = self.view()
        if recipe.usesExactCamera() and viewport is not None and hasattr(viewport, 'restoreCamera'):
            viewport.restoreCamera(recipe.camera)
        elif view is not None and hasattr(view, '_setStandardView'):
            view._setStandardView(cameraKey(recipe.view))

    async def restore(self, token_: dict) -> None:
        graphic = token_['graphic']
        for k, v in token_['attrs'].items():
            setattr(graphic, k, v)
        if token_['scaffold'] is not None:
            for k, v in token_['scaffoldAttrs'].items():
                setattr(token_['scaffold'], k, v)
        await _maybeAwait(graphic.updatePolyMesh())
        viewport = self._viewportFn()
        shown = token_.get('shown')
        if shown is not None and str(shown) != str(graphic.uuid) and viewport is not None:
            other = self._graphicFn(shown)
            if other is not None:
                viewport.showGraphic(other)
        if token_['camera'] and viewport is not None and hasattr(viewport, 'restoreCamera'):
            viewport.restoreCamera(token_['camera'])

    async def render(self, recipe: ImageRecipe, spec):
        """Apply, export through image_export, restore. Returns the ExportResult."""
        token_ = await self.apply(recipe)
        try:
            from foamflow.base.render import capture_settle
            await capture_settle.settled()          # FF-0759: overlays in place before the capture
            window = self.renderWindow()
            if window is None:
                raise RuntimeError('The Results canvas is not ready')
            return self._exportFn(spec, window)
        finally:
            await self.restore(token_)

    async def persist(self, recipe: ImageRecipe) -> None:
        """"Show on model": apply and keep (graphic and plane saved to the project)."""
        token_ = await self.apply(recipe)
        graphic = token_['graphic']
        if hasattr(graphic, 'notifyReportUpdated'):
            await _maybeAwait(graphic.notifyReportUpdated())
        scaffold = token_['scaffold']
        if scaffold is not None and token_['scaffoldAttrs'] != {k: getattr(scaffold, k) for k in _SCAFFOLD_KEYS}:
            if hasattr(scaffold, 'markUpdated'):
                await _maybeAwait(scaffold.markUpdated())


def fieldKey(f) -> str:
    cat = getattr(getattr(f, 'category', None), 'value', getattr(f, 'category', ''))
    return f'{cat}:{getattr(f, "codeName", "")}'


def resolveTime(value: float, times, dirName=None) -> str:
    """The case time directory nearest to ``value`` (plain number without
    times).  ``dirName(value)`` names the directory; without it, or when it
    fails, the plain number is used."""
    times = list(times or [])
    target = float(value)
    if times:
        target = min(times, key=lambda t: abs(float(t) - float(value)))
    if dirName is not None:
        try:
            return dirName(target)
        except Exception:
            logger.debug('images: time %r has no directory name; plain number used', target,
                         exc_info=True)
    return _num(target)
