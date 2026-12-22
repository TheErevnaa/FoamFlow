#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The legends of the Results view: which ones there are, where they lie, and what a click on one does (R11.26).

``entries`` lists every legend the view needs: one per graphic whose shown parts take their colours from it, one for
arrows or lines coloured by another field, one for the particles. ``restack`` lays them out as one even stack, beside
the model when there is room; on the model at most two are drawn and the rest fold behind the "+N legends" button.
"""
from __future__ import annotations

import logging
import weakref

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget


from foamflow.view.results.graphics import graphic_eye, legend_layout, view_corners

logger = logging.getLogger(__name__)

ON_MODEL = 2            # legends drawn on the model; the rest fold
BAR_PIXELS = 72         # title, bar and numbers of one legend
GAP_PIXELS = 12         # between two legends of the stack
ROW_PIXELS = 160        # a bar narrower than this is not worth a row
BUTTON_PIXELS = 54      # the buttons above a stack, and the title they stand over
SHARES = (1.0, 0.75, 0.5)     # widths tried for a place beside the model
LABEL_PAD = 32          # an end number is centred on the end of the bar: half of it lies outside
DIGIT_PIXELS = 8


def _tr(text: str) -> str:
    return QCoreApplication.translate('LegendsOnView', text)


class Entry:
    """One legend: its bar, the graphic it belongs to and whether it is that graphic's own colour scale."""

    def __init__(self, key, bar, graphic=None, own=False):
        self.key, self.bar, self.graphic, self.own = key, bar, graphic, own

    @property
    def primary(self) -> bool:
        return self.key == 'primary'

    def actor(self):
        return self.bar.GetScalarBarActor() if self.primary else self.bar

    def rect(self) -> tuple:
        if self.primary:
            rep = self.bar.GetScalarBarRepresentation()
            return tuple(rep.GetPosition()) + tuple(rep.GetPosition2())
        return tuple(self.bar.GetPosition()) + (self.bar.GetWidth(), self.bar.GetHeight())

    def place(self, x, y, w, h) -> None:
        if self.primary:
            rep = self.bar.GetScalarBarRepresentation()
            rep.SetOrientation(0)
            rep.SetPosition(x, y)
            rep.SetPosition2(w, h)
        else:
            self.bar.SetOrientationToHorizontal()
            self.bar.SetPosition(x, y)
            self.bar.SetWidth(w)
            self.bar.SetHeight(h)

    def visible(self) -> bool:
        if self.primary:
            return bool(self.bar.GetEnabled())
        return bool(self.bar.GetVisibility())

    def show(self, on: bool) -> None:
        if self.primary:
            if hasattr(self.bar, 'GetEnabled') and bool(self.bar.GetEnabled()) != bool(on):
                self.bar.On() if on else self.bar.Off()
        elif hasattr(self.bar, 'SetVisibility'):
            self.bar.SetVisibility(int(bool(on)))


# ---- which legends there are ----------------------------------------------- #
def entries(view) -> tuple[list, list]:
    """(wanted, not wanted) legends of ``view``, the graphics' own first."""
    from foamflow.view.results.graphics.colormap_view_hooks import legendOwner
    on = bool(getattr(view, '_legendsVisible', True))
    flags = getattr(view, '_graphicLegendVisible', {})
    primary = getattr(view, '_graphic', None)
    primaryUid = getattr(primary, 'uuid', None)
    overlays = getattr(view, '_overlayGraphics', {})
    wanted, rest = [], []

    def add(entry, yes):
        (wanted if yes and on else rest).append(entry)

    def shows(graphic, uid):
        if not flags.get(uid, True):
            return False
        return graphic is None or (graphic_eye.isShown(graphic) and graphic_eye.needsLegend(graphic)
                                   and legendOwner(view, graphic) is None)

    colormap = getattr(view, '_colormap', None)
    if primary is not None and colormap is not None:
        add(Entry('primary', colormap, primary, True), shows(primary, primaryUid))
    for uid, bar in getattr(view, '_overlayScalarBars', {}).items():
        add(Entry(uid, bar, overlays.get(uid), True), shows(overlays.get(uid), uid))
    for control in getattr(view, '_controls', {}).values():
        graphic = getattr(control, '_graphic', None) or primary
        flag = graphic is not None and flags.get(getattr(graphic, 'uuid', None), True)
        for name, legend, drawn in (('arrows', '_vectorLegend', '_vectorActor'),
                                    ('lines', '_streamLegend', '_streamActor')):
            bar = getattr(control, legend, None)
            if bar is not None:
                actor = getattr(control, drawn, None)
                add(Entry((name, id(control)), bar, graphic),
                    flag and (bool(actor.GetVisibility()) if actor is not None else name == 'arrows'))
    from foamflow.view.results.graphics.graphic_view import _particleBarEntries
    from foamflow.view.results.graphics.overlay_parts import split
    from foamflow.view.results.graphics.particles_panel import TRACKS_KEY
    byName, drawnFields = {str(uid): g for uid, g in overlays.items()}, {}
    for (key,), bar in _particleBarEntries(view):
        owner, plain = split(key)
        fields = drawnFields.setdefault(owner, set())
        item = view._sceneManager.item(key)
        field = getattr(item, '_colorName', None)
        ranged = item.colorRange() is not None if hasattr(item, 'colorRange') else True
        # tracks and particles coloured by the same quantity have one legend
        yes = ranged and not (plain == TRACKS_KEY and field is not None and field in fields)
        if yes and field is not None:
            fields.add(field)
        if hasattr(item, 'isVisible') and not item.isVisible():
            yes = False
        add(Entry((key,), bar, byName.get(owner, primary)), yes)
    return wanted, rest


def sameQuantity(view, wanted=None) -> list:
    """The graphics with a legend of their own that show one quantity and do not share a scale yet (two or more)."""
    from foamflow.base.graphic import colour_sharing
    if wanted is None:
        wanted = entries(view)[0]
    groups = {}
    for entry in wanted:
        if entry.own and entry.graphic is not None:
            groups.setdefault(colour_sharing.quantity(entry.graphic), []).append(entry.graphic)
    return max((g for g in groups.values() if len(g) > 1), key=len, default=[])


# ---- where they lie -------------------------------------------------------- #
def _canvasSize(view) -> tuple[int, int]:
    canvas = getattr(view, '_view', None)
    if canvas is None or not hasattr(canvas, 'width'):
        return 0, 0
    w, h = canvas.width(), canvas.height()
    return (w, h) if w >= 50 and h >= 50 else (0, 0)


def labelWidth(actor) -> int:
    """Half the width in pixels of the longest end number of ``actor``, as it is written."""
    try:
        lo, hi = actor.GetLookupTable().GetRange()[:2]
        fmt = actor.GetLabelFormat()
        longest = max(len((fmt % v).strip()) for v in (lo, hi))
    except (AttributeError, TypeError, ValueError):
        return LABEL_PAD
    return longest * DIGIT_PIXELS // 2


def labelPad(actor) -> int:
    """Pixels the end numbers of ``actor`` need outside its bar, on each side."""
    return max(LABEL_PAD, labelWidth(actor) + 4)


def modelBox(view):
    """(x, y, w, h) of what is drawn, in fractions of the view (origin bottom left); None when nothing is."""
    try:
        renderer = view._view.renderer()
        bounds = renderer.ComputeVisiblePropBounds()
        if bounds[0] > bounds[1]:
            return None
        matrix = renderer.GetActiveCamera().GetCompositeProjectionTransformMatrix(
            renderer.GetTiledAspectRatio(), -1, 1)
        xs, ys = [], []
        for i in range(8):
            corner = (bounds[i & 1], bounds[2 + (i >> 1 & 1)], bounds[4 + (i >> 2)], 1.0)
            x, y, _z, w = matrix.MultiplyPoint(corner)
            if w <= 0:
                return 0.0, 0.0, 1.0, 1.0
            xs.append((x / w + 1) / 2)
            ys.append((y / w + 1) / 2)
    except Exception:   # noqa: BLE001 - no camera yet: treat the model as filling the view
        logger.debug('model box unreadable', exc_info=True)
        return 0.0, 0.0, 1.0, 1.0
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _blocks(count, clear, size, barH, step, pad, share=1.0, head=0.0) -> list:
    """The corners a stack of ``count`` can stand in, the usual one (bottom left, right of the axes) first.
    ``share``: how much of the usual width the bars take. ``head``: room above the stack for its buttons."""
    left, bottom, right, top = clear if clear is not None else (0.0, 0.0, 1.0, 1.0)
    pad = pad / size[0]
    x0 = max(legend_layout.TRIAD + legend_layout.MARGIN, left + legend_layout.axesSide() + pad)
    y0 = max(legend_layout.MARGIN, bottom + legend_layout.MARGIN)
    width = share * max(0.10, min(legend_layout.BAR_W, right - pad - x0))
    if share < 1 and width * size[0] < ROW_PIXELS:
        return []
    height = step * (count - 1) + barH + head
    xr, yt = right - pad - width, top - legend_layout.MARGIN - height
    out = [(x0, y0)]
    if yt >= y0:
        out += [(max(x0, xr), y0), (max(left + pad, 0.0) + legend_layout.MARGIN, yt), (max(x0, xr), yt)]
    return [(x, y, width, height, pad) for x, y in out]


def _row(count, clear, size, barH, pad) -> list:
    """``count`` legends side by side along the bottom of the view; [] when they do not fit in one row."""
    left, bottom, right, _top = clear if clear is not None else (0.0, 0.0, 1.0, 1.0)
    pad = pad / size[0]
    x0 = max(legend_layout.TRIAD + legend_layout.MARGIN, left + legend_layout.axesSide() + pad)
    y0 = max(legend_layout.MARGIN, bottom + legend_layout.MARGIN)
    apart = 2 * pad + GAP_PIXELS / size[0]
    width = min(legend_layout.BAR_W, (right - pad - x0 - apart * (count - 1)) / count)
    if width < 0.10 or width * size[0] < ROW_PIXELS:
        return []
    return [(x0 + (width + apart) * i, y0, width, barH) for i in range(count)]


def _covered(slots, pad, box) -> float:
    """Area of ``box`` that ``slots`` (with their end numbers) lie on."""
    area = 0.0
    for x, y, w, h in slots:
        across = min(x + w + pad, box[0] + box[2]) - max(x - pad, box[0])
        up = min(y + h, box[1] + box[3]) - max(y, box[1])
        area += max(0.0, across) * max(0.0, up)
    return area


def _slots(view, wanted, avoid, allowMoving=True) -> list:
    """(x, y, w, h) per legend that is drawn; shorter than ``wanted`` when some fold."""
    size = _canvasSize(view)
    clear = legend_layout.clearFractions()
    if not size[0]:
        return legend_layout.stackSlots(len(wanted), clear, avoid)
    if not wanted:
        return []
    barH = max(legend_layout.BAR_H, BAR_PIXELS / size[1])
    step = barH + GAP_PIXELS / size[1]
    pad = max(labelPad(e.actor()) for e in wanted)
    model = modelBox(view)
    limit = max(1, ON_MODEL - len(avoid))
    boxes = list(avoid) + ([model] if model is not None else [])

    def free(block):
        x, y, w, h, p = block
        return not any(legend_layout._overlaps((x - p, y, w + 2 * p, h), b) for b in boxes)

    same, roof = bool(sameQuantity(view, wanted)), clear[3] if clear is not None else 1.0

    def beside(count):
        # RG-172: a narrower bar beside the model is better than a full one on it
        # RG-178: the buttons above the stack need their place too, or they lie under the open options
        head = BUTTON_PIXELS / size[1] if same or count < len(wanted) else 0.0
        return next((b for share in SHARES for b in _blocks(count, clear, size, barH, step, pad, share, head)
                     if b[1] + b[3] <= roof and free(b)), None)
    count = len(wanted)
    chosen = beside(count)
    if chosen is None:
        count = min(count, limit)
        blocks = _blocks(count, clear, size, barH, step, pad)
        chosen = beside(count)
        if chosen is None:
            boxes = list(avoid)
            chosen = next((b for b in blocks if free(b)), blocks[0])
            row = _row(count, clear, size, barH, pad) if count > 1 else []
            if row and not any(legend_layout._overlaps(s, b) for s in row for b in avoid):
                # RG-161: nothing is free; side by side they hide less of the model than one above the other
                stack = [(chosen[0], chosen[1] + step * i, chosen[2], barH) for i in range(count)]
                if _covered(row, pad / size[0], model) < _covered(stack, pad / size[0], model):
                    return row
    x, y, w, _h, _p = chosen
    return [(x, y + step * i, w, barH) for i in range(count)]


def _signature(view, wanted) -> tuple:
    return (tuple(str(e.key) for e in wanted), _canvasSize(view), legend_layout.clearFractions(),
            legend_layout.axesSide(),
            max((labelPad(e.actor()) for e in wanted), default=0), bool(sameQuantity(view, wanted)))


# ---- the layout pass ------------------------------------------------------- #
def restack(view) -> None:
    """Show, name and place every legend of ``view``."""
    wanted, rest = entries(view)
    front = view.__dict__.get('_legendFront')
    if front is not None:
        wanted.sort(key=lambda e: e.key != front)
    for entry in rest:
        entry.show(False)
    placed, stack = [], []
    for entry in wanted:
        options = getattr(entry.graphic, 'renderOptions', None) or {}
        stored = entry.own and legend_layout.isUserPlaced(options)   # RG-210: a graphic's own legend on the view too
        (placed if stored else stack).append(entry)
        if not stored:
            _setLabels(entry, _labelCount(entry))    # all its numbers; the place found below may hold fewer
    avoid = []
    from foamflow.view.results.graphics.graphic_view import _placeStored
    for entry in placed:
        entry.show(True)
        if entry.primary:
            _orientation, *rect = _placeStored(entry.bar.GetScalarBarRepresentation(), entry.graphic.renderOptions)
        else:
            rect = _placeOwn(entry, entry.graphic.renderOptions, avoid)
        avoid.append(tuple(rect))
    signature = _signature(view, stack) + (tuple(avoid),)
    if signature != view.__dict__.get('_legendSignature'):
        view.__dict__['_legendSignature'] = signature
        view.__dict__['_legendSlots'] = _slots(view, stack, avoid)
        _roomInUntouchedView(view)
    slots = view.__dict__['_legendSlots']
    for index, entry in enumerate(stack):
        entry.show(index < len(slots))
        if index < len(slots):
            entry.place(*slots[index])
            _fitLabels(view, entry, slots[index][2])
    name(view, wanted, placed + stack[:len(slots)])
    boxes = [entry.rect() for entry in placed + stack[:len(slots)]]
    view_corners.setLegendBoxes([(x, y, x + w, y + h) for x, y, w, h in boxes])
    view.__dict__['_legendState'] = state(view)
    _syncButtons(view, wanted, stack[len(slots):])


def _placeOwn(entry, options, taken) -> tuple:
    """RG-210: the stored orientation and place of a legend that is not the main one; one that would lie on
    a legend already placed moves beside it (left for upright bars, up for flat ones)."""
    orientation, x, y, w, h = legend_layout.storedPlacement(options)
    for _turn in range(8):
        if not any(legend_layout._overlaps((x, y, w, h), box) for box in taken):
            break
        if orientation == 'vertical':
            x = max(0.0, x - w - 2 * legend_layout.MARGIN)
        else:
            y = min(1.0 - h, y + h + legend_layout.MARGIN)
    bar = entry.bar
    bar.SetOrientationToVertical() if orientation == 'vertical' else bar.SetOrientationToHorizontal()
    bar.SetPosition(x, y)
    bar.SetWidth(w)
    bar.SetHeight(h)
    return x, y, w, h


def state(view) -> tuple:
    """What the particle clock may change behind the layout: compared before each render."""
    from foamflow.view.results.graphics.graphic_view import _particleBarEntries
    items = getattr(view, '_sceneManager', None)
    out = []
    for (key,), bar in _particleBarEntries(view):
        item = items.item(key)
        ranged = item.colorRange() is not None if hasattr(item, 'colorRange') else True
        out.append((id(bar), bool(bar.GetVisibility()), ranged))
    return tuple(out)


def replace(view) -> None:
    """The model moved in the view (Fit): choose the place of the stack again."""
    view.__dict__.pop('_legendSignature', None)
    view._restackScalarBars()


def name(view, wanted, drawn) -> None:
    """With two or more legends drawn, each graphic's own says which graphic it belongs to; a legend several graphics
    share names none of them (its tooltip does). The one rule for the end of a title: the title itself has no line
    break, its component title (the [fixed] / [locked] mark) ends with one, the free line above the numbers."""
    from foamflow.view.results.graphics.colormap_view_hooks import legendSharers
    suffixes = view.__dict__.setdefault('_legendSuffix', {})
    for entry in wanted:
        actor = entry.actor()
        title, mark = str(actor.GetTitle() or ''), str(actor.GetComponentTitle() or '')
        if not entry.own or entry.graphic is None:
            if mark.rstrip('\n') + '\n' != mark:       # RG-172: the title of a particle legend lay on its numbers
                actor.SetComponentTitle(mark.rstrip('\n') + '\n')
            continue
        plain = title.rstrip('\n')
        before = suffixes.get(entry.key, '')
        if before and plain.endswith(before):
            plain = plain[:-len(before)]
        alone = len(drawn) < 2 or entry not in drawn or legendSharers(view, entry.graphic)
        suffixes[entry.key] = suffix = '' if alone else f'  ({entry.graphic.name})'
        if plain + suffix != title:
            actor.SetTitle(plain + suffix)
        if mark.rstrip('\n') + '\n' != mark:
            actor.SetComponentTitle(mark.rstrip('\n') + '\n')


def _labelCount(entry) -> int:
    from foamflow.base.graphic import props_xml
    options = getattr(entry.graphic, 'renderOptions', None) or {}
    return max(2, props_xml.getInt(options, 'colormap.labels', 5) if entry.own else 5)


def _setLabels(entry, count) -> None:
    from foamflow.base.render import label_format
    actor = entry.actor()
    if hasattr(actor, 'SetNumberOfLabels'):
        actor.SetNumberOfLabels(count)
        label_format.dress(actor)       # fewer or more numbers may need other digits


def _fitLabels(view, entry, width) -> None:
    """Fewer numbers on a short bar, so that they never run into each other."""
    pixels = _canvasSize(view)[0] * width
    actor = entry.actor()
    if not pixels or not hasattr(actor, 'SetNumberOfLabels'):
        return
    count = _labelCount(entry)
    fits = max(2, int(pixels / (2 * labelWidth(actor) + 8)) + 1)
    if fits < count:
        _setLabels(entry, fits)


# ---- the two small buttons beside the stack --------------------------------- #
FIT_SHARE = 0.66         # Fit keeps at least this much of the height when it makes room for the legends
TITLE_PIXELS = 24       # the title stands above the rectangle of its bar


class LegendButtons(QWidget):
    """"+N legends" (the folded ones) and "Use one scale" (two or more legends of one quantity)."""

    def __init__(self, view):
        super().__init__(view._view)
        self.setObjectName('results.legendButtons')
        self._view = weakref.ref(view)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(6)
        # on the canvas only a widget with a ground of its own is wiped before it is drawn again
        from foamflow.view.results.graphics.interactor_styles import _chromeColor
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet('QWidget#results\\.legendButtons{background:%s;}' % _chromeColor('bg.elevated', 'palette(window)'))
        self.folded = QToolButton(self)
        self.folded.setObjectName('results.foldedLegends')
        self.folded.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.folded.setToolTip(_tr('Legends that would cover the model. Choose one to show it.'))
        self._menu = QMenu(self.folded)
        self.folded.setMenu(self._menu)
        self.oneScale = QToolButton(self)
        self.oneScale.setObjectName('results.useOneScale')
        self.oneScale.setText(_tr('Use one scale'))
        self.oneScale.setToolTip(_tr('Give the graphics that show the same quantity one colour scale and one legend.'))
        self.oneScale.clicked.connect(self._useOneScale)
        row.addWidget(self.folded)
        row.addWidget(self.oneScale)

    def _useOneScale(self):
        view = self._view()
        if view is not None:
            share(sameQuantity(view))

    def showFor(self, view, wanted, folded) -> None:
        same = sameQuantity(view, wanted)
        self.folded.setVisible(bool(folded))
        self.oneScale.setVisible(bool(same))
        self._menu.clear()
        for entry in folded:
            text = ' '.join(str(entry.actor().GetTitle() or '').split())
            if entry.own and entry.graphic is not None:
                text = f'{text} ({entry.graphic.name})'
            action = self._menu.addAction(text)
            action.triggered.connect(lambda _checked=False, key=entry.key: self._bringForward(key))
        self.folded.setText(_tr('+{0} legends').format(len(folded)) if len(folded) > 1 else _tr('+1 legend'))
        self.setVisible(bool(folded or same))
        self.adjustSize()
        rects = [e.rect() for e in wanted if e.visible()]
        if rects and (folded or same):
            width, height = _canvasSize(view)
            x, top = min(r[0] for r in rects), max(r[1] + r[3] for r in rects)
            y = int((1 - top) * height) - self.height() - TITLE_PIXELS
            if y < 0:
                y = int((1 - min(r[1] for r in rects)) * height) + 4
            self.move(int(x * width), max(0, min(y, height - self.height())))
            self.raise_()

    def _bringForward(self, key):
        view = self._view()
        if view is not None:
            view.__dict__['_legendFront'] = key
            replace(view)
            view._view.refresh()


def _syncButtons(view, wanted, folded) -> None:
    if not isinstance(getattr(view, '_view', None), QWidget) or not isinstance(view, QWidget):
        return
    buttons = view.__dict__.get('_legendButtons')
    if buttons is None:
        if not folded and not sameQuantity(view, wanted):
            return
        buttons = view.__dict__['_legendButtons'] = LegendButtons(view)
    buttons.showFor(view, wanted, folded)


# ---- one scale for several graphics ----------------------------------------- #
def _run(op, params) -> None:
    """Run a colour scale operation; a refusal is told like every other one."""
    from foamflow.commands.results_graphics.client import call_async
    from foamflow.base.graphic.colour_sharing import CannotShare
    from foamflow.commands.errors import CommandError
    from foamflow.core_utils import tasks

    async def go():
        try:
            await call_async(op, params)
        except (CommandError, CannotShare) as exc:
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(str(exc))
    tasks.spawn(go(), owner=tasks.PROJECT, name='colour scale')


def share(graphics) -> None:
    if len(graphics) > 1:
        _run('results.graphic_edit.colour_scale_share', {'graphics': [str(g.uuid) for g in graphics]})


def separate(graphic, everyone=False) -> None:
    _run('results.graphic_edit.colour_scale_separate', {'graphic': str(graphic.uuid), 'all': bool(everyone)})


def addShareActions(menu, graphic, graphics=None, shown=None) -> None:
    """"Share colour scale with" (a ticked list) and, in a group, "Use its own colour scale" and "Separate all".
    ``graphics``: the graphics to offer (default: every one of the project); ``shown``: those for "All shown"."""
    from foamflow.base.graphic import colour_sharing as CS
    if graphics is None:
        from foamflow.base.graphic.graphics_db import GraphicsDB
        graphics = list(GraphicsDB().getVisualReports().values())
    if not CS.colouredByValue(graphic):
        return
    group = CS.members(graphic, graphics)
    sub = menu.addMenu(_tr('Share colour scale with'))
    sub.setObjectName('results.shareScale')
    sub.setToolTipsVisible(True)
    others = [g for g in graphics if g is not graphic and g.uuid != graphic.uuid]
    fitting = []
    for other in others:
        reason = CS.whyNot(graphic, other)
        action = sub.addAction(other.name)
        action.setCheckable(True)
        action.setChecked(any(m is other for m in group))
        action.setEnabled(not reason)
        if reason:
            action.setText(f'{other.name}  –  {reason}')
            action.setToolTip(reason)
            continue
        fitting.append(other)
        action.triggered.connect(
            lambda on, other=other: share([graphic, other]) if on else separate(other))
    if not others:
        sub.addAction(_tr('No other graphic')).setEnabled(False)
    visible = [g for g in fitting if graphic_eye.isShown(g) and (shown is None or any(g is s for s in shown))]
    if visible:
        sub.addSeparator()
        sub.addAction(_tr('All shown'), lambda: share([graphic, *visible])).setObjectName('results.shareScale.allShown')
    if group:
        menu.addAction(_tr('Use its own colour scale'), lambda: separate(graphic)).setObjectName(
            'results.shareScale.own')
        menu.addAction(_tr('Separate all'), lambda: separate(graphic, True)).setObjectName(
            'results.shareScale.separateAll')


def withShareActions(menu, graphic):
    """D2, a right-click on the picture: the standing menu of the parts with the colour scale entries of ``graphic``."""
    for old in menu.__dict__.pop('_shareActions', []):
        menu.removeAction(old)
    before = menu.actions()
    menu.addSeparator()
    addShareActions(menu, graphic)
    menu._shareActions = [a for a in menu.actions() if a not in before]
    return menu


def addOneScaleAction(menu, graphics) -> None:
    """D1, several graphics selected in the list: "Use one colour scale", greyed with the reason when it cannot be."""
    from foamflow.base.graphic import colour_sharing as CS
    menu.setToolTipsVisible(True)
    action = menu.addAction(_tr('Use one colour scale'), lambda: share(graphics))
    action.setObjectName('results.shareScale.one')
    first = graphics[0] if graphics else None
    reason = next((f'{g.name}: {CS.whyNot(first, g)}' for g in graphics if CS.whyNot(first, g)), '')
    if len(graphics) < 2 or reason:
        action.setEnabled(False)
        if reason:
            action.setToolTip(reason)
            action.setText(_tr('Use one colour scale') + f'  –  {reason}')
    if any(CS.groupOf(g) for g in graphics):
        grouped = next(g for g in graphics if CS.groupOf(g))
        menu.addAction(_tr('Separate all'), lambda: separate(grouped, True)).setObjectName(
            'results.shareScale.separateAll')


# ---- a click on a legend ---------------------------------------------------- #
def hit(view, pos):
    """The visible legend under the point ``pos`` of the canvas (Qt pixels), front one first; else None."""
    width, height = _canvasSize(view)
    if not width:
        return None
    x, y = pos.x() / width, 1 - pos.y() / height
    for entry in entries(view)[0]:
        if entry.visible():
            left, bottom, w, h = entry.rect()
            pad = labelPad(entry.actor()) / width
            if left - pad <= x <= left + w + pad and bottom <= y <= bottom + h:
                return entry
    return None


def openSettings(view, graphic) -> None:
    from foamflow.view.results.graphics.colormap_dialog import ColormapDialog
    if graphic is view._graphic:
        view._colormap.openFullEditor()
        return
    view._dialog = ColormapDialog(view, graphic)
    view._dialog.accepted.connect(lambda: view._updateLookupTable(graphic))
    view._dialog.open()


def legendMenu(view, entry) -> QMenu:
    from foamflow.view.results.graphics.colormap_view_hooks import legendSharers, viewGraphics
    graphic = entry.graphic
    if graphic is view._graphic:
        menu = view._colormap.contextMenu()
    else:
        menu = QMenu(view)
        menu.setObjectName('results.legendMenu')
        menu.addAction(_tr('Full editor…'), lambda: openSettings(view, graphic)).setObjectName(
            'results.legendMenu.full')
    if entry.own:
        sharers = legendSharers(view, graphic)
        if sharers:
            names = menu.addAction(_tr('Shared by: {0}').format(', '.join(g.name for g in [graphic, *sharers])))
            names.setEnabled(False)
        menu.addSeparator()
        addShareActions(menu, graphic, shown=viewGraphics(view))
    return menu


class _Clicks(QObject):
    """Double-click on any legend opens its settings, before the 3D view or a plane's handles see the click.
    The pointer over a shared legend names the graphics that share it."""

    def __init__(self, view):
        super().__init__(view)
        self._view = weakref.ref(view)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonDblClick:
            view = self._view()
            entry = hit(view, event.position()) if view is not None else None
            if entry is not None and entry.graphic is not None:
                QTimer.singleShot(0, lambda: openSettings(view, entry.graphic))
                return True
        elif event.type() == QEvent.Type.ToolTip:
            view = self._view()
            entry = hit(view, event.pos()) if view is not None else None
            if entry is not None and entry.own:
                from PySide6.QtWidgets import QToolTip
                from foamflow.view.results.graphics.colormap_view_hooks import legendSharers
                sharers = legendSharers(view, entry.graphic)
                if sharers:
                    QToolTip.showText(event.globalPos(), _tr('Shared by: {0}').format(
                        ', '.join(g.name for g in [entry.graphic, *sharers])), watched)
                    return True
        return False


def _roomInUntouchedView(view) -> None:
    """The first legend comes to a view nobody has turned, moved or zoomed since it was fitted: the model makes room.
    In the next turn: showing a graphic puts the camera back where it was."""
    canvas = getattr(view, '_view', None)
    if getattr(canvas, '_fitted', None) is None or not isinstance(view, QObject):
        return

    def go():
        from foamflow.base.render import camera_lens
        fitted = getattr(canvas, '_fitted', None)
        if fitted is not None and camera_lens.samePlace(
                fitted[0], camera_lens.place(canvas.renderer().GetActiveCamera())) and leaveRoom(view, canvas):
            canvas.refresh()
    QTimer.singleShot(0, view, go)


def leaveRoom(view, canvas) -> bool:
    """RG-197: after Fit a legend along the bottom still lay on the model. The model is fitted once more, above it,
    when that costs less than a third of the height. True when it was."""
    from foamflow.view.results.graphics import viewport_framing
    from foamflow.view.shell.interfaces import Rect
    slots, model, size = view.__dict__.get('_legendSlots'), modelBox(view), _canvasSize(view)
    rects = viewport_framing.clearRects()
    if not slots or model is None or rects is None or not size[0] or getattr(canvas, '_cubeAxesActor', None) is not None:
        return False
    pad = max(labelPad(e.actor()) for e in entries(view)[0]) / size[0]
    gap = GAP_PIXELS / size[1]              # the title reaches the top of its rectangle
    if _covered([(x, y, w, h + gap) for x, y, w, h in slots], pad, model) <= 0:
        return False
    clear, port = rects
    roof = port.bottom - int(max(y + h for _x, y, _w, h in slots) * port.h) - GAP_PIXELS
    if roof - clear.y < FIT_SHARE * clear.h:
        return False
    viewport_framing.framing().fit(canvas.renderer(), Rect(clear.x, clear.y, clear.w, roof - clear.y), port)
    from foamflow.base.render import camera_lens
    if getattr(canvas, '_fitted', None) is not None:
        canvas._fitted = (camera_lens.place(canvas.renderer().GetActiveCamera()), *canvas._fitted[1:])
    return True


def install(view) -> None:
    """Legend clicks of ``view``, and a new place for the stack after Fit."""
    canvas = view._view
    clicks = view.__dict__['_legendClicks'] = _Clicks(view)
    canvas.installEventFilter(clicks)
    for child in canvas.findChildren(QWidget):
        child.installEventFilter(clicks)
    view._colormap._menuElsewhere = True
    ref, fit = weakref.ref(view), canvas.fitCamera

    def fitCamera(*args, **kwargs):
        out = fit(*args, **kwargs)
        v = ref()
        if v is not None:
            before = v.__dict__.get('_legendSlots')
            replace(v)
            if leaveRoom(v, canvas) or v.__dict__.get('_legendSlots') != before:
                canvas.refresh()
        return out
    canvas.fitCamera = fitCamera

    def clearMoved():
        v = ref()
        if v is None:
            return
        before = v.__dict__.get('_legendSlots')
        restack(v)          # a panel was docked, dragged or closed: the stack keeps to the free area
        if v.__dict__.get('_legendSlots') != before:
            canvas.refresh()
        _roomInUntouchedView(v)
    from foamflow.view.results.graphics import viewport_framing
    viewport_framing.addClearListener(clearMoved)
    view.destroyed.connect(lambda *_a: viewport_framing.removeClearListener(clearMoved))


__all__ = ['Entry', 'entries', 'restack', 'hit', 'install', 'share', 'separate']
