import logging
import time
from typing import Callable

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMenu

from vtkmodules.vtkCommonCore import vtkCommand
from vtkmodules.vtkInteractionWidgets import vtkBorderRepresentation, vtkScalarBarWidget

from foamflow.base.graphic import props_xml as _props
from foamflow.base.graphic.graphic import Graphic

# WP-38: a press and release closer than this (display pixels) is a click, not a drag.
CLICK_SLOP_PIXELS = 4
# UI-E-006: the release that ends a double-click is not a second single click.
DOUBLE_CLICK_QUIET_SECONDS = 0.5
LEGEND_TOOLTIP = 'Click: quick edit, double-click: full editor, right-click: menu'


class ScalarBarWidget(vtkScalarBarWidget):
    """The VTK colour legend.

    WP-38: dragging it stores its place as FRACTIONS of the viewport
    (``colormap.x/y/w/h`` in the graphic's ``renderOptions``, the keys
    ``GraphicView._updateLookupTable`` and the colormap dialog already use), so
    it keeps its place across window resizes and viewport framing.  A click
    without a drag opens the range / levels / colour-map pop-up.
    """

    def __init__(self, parent, report: Graphic, callback: Callable[[], None]):
        super().__init__()

        self._parent = parent
        self._report = report
        self._callback = callback

        self._doubleClickTag = None
        self._dialog = None
        self._popup = None
        self._pressAt = None
        self._persist = None   # None: legend_popup.persistGraphic
        self._positionChanged = []
        self._doubleClickedAt = None
        self._tipShown = False
        self._hoverTag = None
        self._rightTag = None

        self._enableTag  = self.AddObserver(vtkCommand.EnableEvent, self._enabled)
        self._disableTag = self.AddObserver(vtkCommand.DisableEvent, self._disabled)
        self._startTag = self.AddObserver(vtkCommand.StartInteractionEvent, self._interactionStarted)
        self._endTag = self.AddObserver(vtkCommand.EndInteractionEvent, self._interactionEnded)

    def _enabled(self, obj, event):
        interactor = self.GetInteractor()
        self._doubleClickTag = interactor.AddObserver(vtkCommand.LeftButtonDoubleClickEvent, self._leftButtonDoubleClickEvent)
        # after the widget's own handlers (priority -1), so its interaction state is current
        self._hoverTag = interactor.AddObserver(vtkCommand.MouseMoveEvent, self._hover, -1.0)
        self._rightTag = interactor.AddObserver(vtkCommand.RightButtonPressEvent,
                                                self._rightButtonPress, -1.0)

    def _disabled(self, obj=None, event=None):
        interactor = self.GetInteractor()
        if interactor is not None:
            for tag in (self._doubleClickTag, self._hoverTag, self._rightTag):
                if tag is not None:
                    interactor.RemoveObserver(tag)
        self._doubleClickTag = self._hoverTag = self._rightTag = None
        self._clearTip()

    def _leftButtonDoubleClickEvent(self, obj, event):
        representation = self.GetScalarBarRepresentation()
        if representation.GetInteractionState() == vtkBorderRepresentation.Outside:
            return

        self.openFullEditor()

    def openFullEditor(self):
        """Double-click: close the quick pop-up, then open the full colour-scale editor."""
        self._doubleClickedAt = time.monotonic()
        self.closeLegendPopup()
        self._callback()

    def closeLegendPopup(self):
        popup, self._popup = self._popup, None
        if popup is not None:
            try:
                popup.close()
            except RuntimeError:        # already deleted by Qt
                pass

    def _insideBar(self) -> bool:
        representation = self.GetScalarBarRepresentation()
        return representation.GetInteractionState() != vtkBorderRepresentation.Outside

    # ---- UI-E-006: hint and right-click menu -----------------------------
    def _hover(self, obj=None, event=None):
        parent = self._parent
        if parent is None or not hasattr(parent, 'setToolTip'):
            return
        if self._insideBar():
            if not self._tipShown:
                parent.setToolTip(QCoreApplication.translate('ScalarBarWidget', LEGEND_TOOLTIP))
                self._tipShown = True
        else:
            self._clearTip()

    def _clearTip(self):
        if self._tipShown and self._parent is not None and hasattr(self._parent, 'setToolTip'):
            try:
                self._parent.setToolTip('')
            except RuntimeError:
                pass
        self._tipShown = False

    def contextMenu(self) -> QMenu:
        """Legend right-click menu: the same two editors plus the range lock."""
        from foamflow.view.results.graphics import colormap_range_modes as RM
        menu = QMenu(self._parent)
        menu.setObjectName('results.legendMenu')
        tr = lambda text: QCoreApplication.translate('ScalarBarWidget', text)   # noqa: E731
        menu.addAction(tr('Quick edit…'), self.openLegendPopup).setObjectName('results.legendMenu.quick')
        menu.addAction(tr('Full editor…'), self.openFullEditor).setObjectName('results.legendMenu.full')
        if self._report is not None:
            locked = RM.isLocked(self._report)
            menu.addSeparator()
            action = menu.addAction(tr(RM.UNLOCK_TEXT if locked else RM.LOCK_TEXT), self.toggleRangeLock)
            action.setObjectName('results.legendMenu.lock')
            if not RM.canLock(self._report):     # RG-208: say why, rather than store a lock that does nothing
                action.setEnabled(False)
                action.setToolTip(tr(RM.LOCK_CUSTOM_TIP))
                menu.setToolTipsVisible(True)
        return menu

    def toggleRangeLock(self):
        from foamflow.view.results.graphics import colormap_range_modes as RM
        graphic = self._report
        if graphic is None:
            return False
        if RM.isLocked(graphic):
            RM.unlockRange(graphic)
        elif RM.lockCurrentRange(graphic) is None:
            return False
        persist = self._persist
        if persist is None:
            from foamflow.view.results.graphics.legend_popup import persistGraphic as persist
        persist(graphic)
        return True

    def _rightButtonPress(self, obj=None, event=None):
        if getattr(self, '_menuElsewhere', False) or not self._insideBar():
            return
        self._menu = self.contextMenu()           # kept: a parentless menu dies with its last reference
        self._menu.popup(QCursor.pos())

    # ---- WP-38: fractional position ------------------------------------
    def addPositionObserver(self, fn: Callable[[tuple], None]):
        """``fn((x, y, w, h))`` after every stored move."""
        self._positionChanged.append(fn)

    def fractions(self) -> tuple[float, float, float, float]:
        """(x, y, w, h) as fractions of the viewport, y from the bottom (VTK)."""
        representation = self.GetScalarBarRepresentation()
        x, y = representation.GetPosition()
        w, h = representation.GetPosition2()
        return x, y, w, h

    def setFractions(self, x: float, y: float, w: float | None = None, h: float | None = None):
        """Place the bar by fractions; the representation is already normalised
        to the viewport, so a resize needs no recomputation."""
        x = min(max(float(x), 0.0), 1.0)
        y = min(max(float(y), 0.0), 1.0)
        representation = self.GetScalarBarRepresentation()
        representation.SetPosition(x, y)
        if w is not None and h is not None:
            representation.SetPosition2(min(max(float(w), 0.01), 1.0),
                                        min(max(float(h), 0.01), 1.0))
        return self.fractions()

    def storeFractions(self, fractions: tuple[float, float, float, float] | None = None):
        """Write the fractions into the graphic's renderOptions and persist."""
        x, y, w, h = fractions or self.fractions()
        graphic = self._report
        if graphic is None:
            return
        options = graphic.renderOptions
        options['colormap.x'] = f'{x:.4f}'
        options['colormap.y'] = f'{y:.4f}'
        options['colormap.w'] = f'{w:.4f}'
        options['colormap.h'] = f'{h:.4f}'
        persist = self._persist
        if persist is None:
            from foamflow.view.results.graphics.legend_popup import persistGraphic as persist
        persist(graphic)
        for fn in list(self._positionChanged):
            fn((x, y, w, h))

    def storedFractions(self) -> tuple[float, float, float, float] | None:
        """The persisted (x, y, w, h), or None if never moved."""
        options = self._report.renderOptions if self._report is not None else {}
        if 'colormap.x' not in options:
            return None
        return (_props.getFloat(options, 'colormap.x'), _props.getFloat(options, 'colormap.y'),
                _props.getFloat(options, 'colormap.w'), _props.getFloat(options, 'colormap.h'))

    def _eventPosition(self):
        interactor = self.GetInteractor()
        return tuple(interactor.GetEventPosition()) if interactor is not None else None

    def _interactionStarted(self, obj, event):
        self._pressAt = self._eventPosition()
        self._fractionsAtPress = self.fractions()

    def _interactionEnded(self, obj, event):
        pressed, self._pressAt = self._pressAt, None
        released = self._eventPosition()
        moved = (pressed is None or released is None
                 or max(abs(pressed[0] - released[0]), abs(pressed[1] - released[1])) > CLICK_SLOP_PIXELS)
        if moved:
            if self.fractions() != getattr(self, '_fractionsAtPress', None):
                self.storeFractions()
        else:
            quiet = self._doubleClickedAt
            if quiet is not None and time.monotonic() - quiet < DOUBLE_CLICK_QUIET_SECONDS:
                return                      # the tail of a double-click: the editor is opening
            self._popupUnlessDoubleClick()

    def _popupUnlessDoubleClick(self):
        """RG-174: the pop-up of the first click took the second one, so a double-click never opened the full editor."""
        clickedAt = time.monotonic()

        def single():
            if self._doubleClickedAt is None or self._doubleClickedAt < clickedAt:
                self.openLegendPopup()
        QTimer.singleShot(QApplication.doubleClickInterval(), single)

    # ---- WP-38: click pop-up -------------------------------------------
    def openLegendPopup(self):
        """Open the range / levels / colour-map pop-up next to the legend."""
        if self._report is None:
            return None
        shown = self._popup
        try:
            if shown is not None and shown.isVisible():
                return shown                # one pop-up at a time: reuse it
        except RuntimeError:
            self._popup = None
        from foamflow.view.results.graphics.legend_popup import LegendPopup
        kwargs = {} if self._persist is None else {'persist': self._persist}
        popup = LegendPopup(self._report, self._callback, self._parent, **kwargs)
        self._popup = popup
        try:
            popup.adjustSize()
            if self._parent is not None and hasattr(self._parent, 'mapToGlobal'):
                x, y, w, h = self.fractions()
                size = self._parent.size()
                gx = int(x * size.width())
                gy = int((1.0 - y - h) * size.height())
                where = self._parent.mapToGlobal(self._parent.rect().topLeft())
                screen = self._parent.screen().availableGeometry()
                px, py = where.x() + max(0, gx), where.y() + gy - popup.height() - 8       # above the legend, all of it on screen
                popup.move(max(screen.left(), min(px, screen.right() - popup.width())), max(screen.top() + 40, min(py, screen.bottom() - popup.height())))
        except Exception:
            logging.getLogger(__name__).debug('openLegendPopup: ignored', exc_info=True)
        popup.show()
        return popup
