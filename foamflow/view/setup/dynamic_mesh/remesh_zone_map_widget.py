# -*- coding: utf-8 -*-
"""Map of the remesh zones for the zone preview dialog (WP8.3): protected, next window, morph band, retained."""

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from foamflow.services.dynamic_mesh.remesh.zone_map import KINDS, ZoneLayers

# colours of the classes; chosen to stay distinct on a light and a dark page (the map has its own background)
COLOURS = {'protected': QColor('#d1495b'), 'window': QColor('#2e86c1'), 'retained': QColor('#8d99a6'),
           'band': QColor('#f2c14e')}
LABELS = {'protected': 'Protected zone (moves with the body, never rebuilt)',
          'window': 'Buffer = next window (the cells the next event rebuilds)',
          'band': 'Morph band (stretched smoothly between events, innerDistance to outerDistance; drawn as a ring)',
          'retained': 'Retained (never touched)'}
MAX_RETAINED_DOTS = 6000          # retained cells are thinned for drawing; the counts stay exact


class ZoneMapWidget(QWidget):
    def __init__(self, layers: ZoneLayers, parent=None):
        super().__init__(parent)
        self.setObjectName('remeshZoneMap')
        self._layers = layers
        self.setMinimumHeight(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        c = layers.counts()
        self.setToolTip('\n'.join(f'{LABELS[k]}: {c[k]} cells' for k in ('protected', 'window', 'band', 'retained')))

    def layers(self) -> ZoneLayers:
        return self._layers

    def _project(self, rect: QRectF):
        L = self._layers
        xy = L.centres[:, list(L.plane)] if len(L.centres) else np.zeros((0, 2))
        if not len(xy):
            return xy, 1.0, (0.0, 0.0)
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        span = np.maximum(hi - lo, 1e-12)
        scale = min(rect.width() / span[0], rect.height() / span[1])
        off = (rect.center().x() - scale * (lo[0] + span[0] / 2), rect.center().y() + scale * (lo[1] + span[1] / 2))
        return xy, scale, off

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#1b1f24'))
        rect = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        L = self._layers
        xy, scale, off = self._project(rect)
        if not len(xy):
            return
        step = max(1, int(np.ceil(L.count('retained') / MAX_RETAINED_DOTS)))
        idx_ret = np.flatnonzero(L.kind == KINDS.index('retained'))[::step]
        r = max(1.2, min(4.0, 0.35 * scale * self._spacing(xy)))

        def pt(i):
            return QPointF(off[0] + scale * xy[i, 0], off[1] - scale * xy[i, 1])

        p.setPen(Qt.PenStyle.NoPen)
        for name, ids in (('retained', idx_ret),
                          ('window', np.flatnonzero(L.kind == KINDS.index('window'))),
                          ('protected', np.flatnonzero(L.kind == KINDS.index('protected')))):
            p.setBrush(COLOURS[name])
            for i in ids:
                p.drawEllipse(pt(i), r, r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(COLOURS['band'], 1.2))
        for i in np.flatnonzero(L.band)[::max(1, int(np.ceil(L.count('band') / 4000)))]:
            p.drawEllipse(pt(i), r + 1.6, r + 1.6)

    @staticmethod
    def _spacing(xy) -> float:
        """A typical distance between neighbouring dots (sets the dot radius)."""
        n = len(xy)
        span = float(np.prod(np.maximum(np.ptp(xy, axis=0), 1e-12)))
        return (span / max(n, 1)) ** 0.5


class ZoneLegend(QWidget):
    """Legend with exact counts, one row per class."""

    def __init__(self, layers: ZoneLayers, parent=None):
        super().__init__(parent)
        self.setObjectName('remeshZoneLegend')
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        c = layers.counts()
        head = QLabel('Legend: what each colour on the map means', self)
        head.setObjectName('remeshZoneLegendHeading')
        col.addWidget(head)
        for name in ('protected', 'window', 'band', 'retained'):
            row = QHBoxLayout()
            swatch = QLabel(self)
            swatch.setFixedSize(12, 12)
            if name == 'band':
                swatch.setStyleSheet(f'border: 2px solid {COLOURS[name].name()}; border-radius: 6px;')
            else:
                swatch.setStyleSheet(f'background: {COLOURS[name].name()}; border-radius: 6px;')
            text = QLabel(f'{LABELS[name]}: {c[name]} cells', self)
            text.setWordWrap(True)
            text.setObjectName(f'remeshZoneLegend_{name}')
            row.addWidget(swatch)
            row.addWidget(text, 1)
            col.addLayout(row)
        if layers.bands:
            note = ', '.join(f"{b}: {i:.3g} to {o:.3g} m" for b, (i, o) in layers.bands.items())
            lab = QLabel(f'Morph band written as {note}.', self)
            lab.setObjectName('remeshZoneLegendBands')
            lab.setWordWrap(True)
            col.addWidget(lab)
