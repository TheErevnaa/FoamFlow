# -*- coding: utf-8 -*-
"""Widget layouts of the scene-tool dialogs (GW.6 lane E, results/13-18, 2026-12-07).

The owner-approved widget decisions regroup the Repeats, Viewports, Camera
Animation, Annotations, Screenshot and Video settings dialogs.  Their build
code in ``scene_tools`` sits above lines the defect register cites, so each
dialog is re-laid out AFTER it is built (``scene_tools`` wraps ``__init__`` at
its end).  Widgets are moved, never renamed or removed; every value, option
and save path is unchanged.  Rows that a switch turns on are hidden (not
greyed) until it does, driven by the state ``options()`` / ``apply*`` read.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QVBoxLayout, QWidget

from foamflow.view.results.disclosure import hideWhenDisabled, setRowVisible
from foamflow.view.results.graphics.panel_layout import box, caption, containingLayout, dropLabel, moveRow


def _buttons(dialog):
    return dialog.findChild(QDialogButtonBox)


def _insertBeforeButtons(dialog, widget):
    layout = dialog.layout()
    buttons = _buttons(dialog)
    index = layout.indexOf(buttons) if buttons is not None else -1
    if index < 0:
        layout.addWidget(widget)
    else:
        layout.insertWidget(index, widget)


def _dropRowLabel(widget):
    """Hide the form label of the layout row that holds *widget* (a path or logo row)."""
    inner = containingLayout(widget)
    if inner is None:
        return
    for form in widget.parentWidget().findChildren(QFormLayout):
        label = form.labelForField(inner)
        if label is not None:
            label.hide()


def _holder(widgets, name, parent):
    """Several widgets side by side (moved out of a layout row)."""
    holder = QWidget(parent)
    holder.setObjectName(name)
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        if widget is None:
            lay.addStretch(1)
            continue
        dropLabel(widget)
        lay.addWidget(widget, 1 if widget.objectName().endswith(('Path', 'logo')) else 0)
    return holder


# ------------------------------------------------------------------ 13 Repeats
def repeats(dialog):
    tr = dialog.tr
    dialog._mirrorOn.setText(tr('Show mirror image'))
    for edit in (dialog._mirrorOrigin, dialog._mirrorNormal, dialog._axis, dialog._axisOrigin):
        edit.setPlaceholderText('x, y, z')
    form = dialog._count.parentWidget().layout()
    dialog._angle.setSuffix(tr(' deg'))
    moveRow(form, tr('Sector angle'), dialog._angle)
    moveRow(form, tr('Axis'), dialog._axis)
    moveRow(form, tr('Axis origin'), dialog._axisOrigin)
    from foamflow.view.widgets.xyz_boxes import replaceField
    for edit, unit in ((dialog._mirrorOrigin, 'm'), (dialog._mirrorNormal, None), (dialog._axis, None),
                       (dialog._axisOrigin, 'm')):
        replaceField(edit, unit)

    def sync(*_unused):
        mirror = dialog._mirrorOn.isChecked()
        setRowVisible(dialog._mirrorOrigin, mirror)
        setRowVisible(dialog._mirrorNormal, mirror)
        periodic = dialog._count.value() > 0
        for widget in (dialog._angle, dialog._axis, dialog._axisOrigin):
            setRowVisible(widget, periodic)

    dialog._mirrorOn.toggled.connect(sync)
    dialog._count.valueChanged.connect(sync)
    sync()


# ---------------------------------------------------------------- 14 Viewports
def viewports(dialog):
    tr = dialog.tr
    table = dialog._table
    table.setHorizontalHeaderLabels([tr('Item')] + [tr('View {0}').format(n) for n in range(1, 5)])
    table.verticalHeader().hide()
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for col in range(1, 5):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
    dialog.resize(440, dialog.sizeHint().height())
    layout = dialog.layout()
    layout.insertWidget(layout.indexOf(table), caption(tr('Show in viewport'), 'viewportsTableCaption', dialog))

    def sync(*_unused):
        setRowVisible(dialog._linked, dialog._viewportCount() > 1)

    dialog._layout.currentIndexChanged.connect(sync)
    sync()


# --------------------------------------------------------- 15 Camera animation
def cameraAnimation(dialog):
    tr = dialog.tr
    layout = dialog.layout()
    lst = dialog._list
    up = dialog.findChild(QWidget, 'initUp')
    down = dialog.findChild(QWidget, 'initDown')

    keyBox = QGroupBox(tr('Key views (played top to bottom)'), dialog)
    keyBox.setObjectName('cameraKeyViewsGroup')
    keyLayout = QVBoxLayout(keyBox)
    listRow = QHBoxLayout()
    layout.removeWidget(lst)
    listRow.addWidget(lst, 1)
    side = QVBoxLayout()
    for button in (up, down):
        if button is not None:
            side.addWidget(button)
    side.addStretch(1)
    listRow.addLayout(side)
    keyLayout.addLayout(listRow)
    empty = caption(tr('No saved views. Save two or more views of this graphic first.'),
                    'cameraKeyViewsEmpty', keyBox)
    keyLayout.addWidget(empty)
    empty.setVisible(lst.count() == 0)
    layout.insertWidget(0, keyBox)

    # A Use tick per view: the ticks say which views play; selection only
    # marks the view Up / Down move (one click no longer drops the others).
    for i in range(lst.count()):
        item = lst.item(i)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
    lst.clearSelection()                 # the ticks, not the highlight, say what plays
    if lst.count():
        lst.setCurrentRow(0)

    playBox, playForm = box(tr('Playback'), 'cameraPlaybackGroup', dialog)
    dialog._duration.setSuffix(tr(' s'))
    dialog._fps.setSuffix(tr(' fps'))
    moveRow(playForm, tr('Total duration'), dialog._duration)
    moveRow(playForm, tr('Frame rate'), dialog._fps)
    layout.insertWidget(1, playBox)


def cameraKeyframes(dialog):
    """The views to play, in list order: the ticked ones (Use), else the selected ones."""
    from foamflow.base.render.animation import CameraKeyframe
    lst = dialog._list
    checkable = [lst.item(i) for i in range(lst.count())
                 if lst.item(i).flags() & Qt.ItemFlag.ItemIsUserCheckable]
    if checkable:
        chosen = {item.text() for item in checkable if item.checkState() == Qt.CheckState.Checked}
    else:
        chosen = {item.text() for item in lst.selectedItems()}
    return [CameraKeyframe(lst.item(i).text(), dialog._views[lst.item(i).text()])
            for i in range(lst.count()) if lst.item(i).text() in chosen]


# -------------------------------------------------------------- 16 Annotations
CORNER_NAMES = {'bottom-right': 'Bottom right', 'bottom-left': 'Bottom left',
                'top-right': 'Top right', 'top-left': 'Top left'}


def annotations(dialog):
    tr = dialog.tr
    layout = dialog.layout()
    table = dialog._table
    table.setHorizontalHeaderLabels([tr('Text'), tr('X (px)'), tr('Y (px)'), tr('Size (pt)')])
    add = dialog.findChild(QWidget, 'initAdd')
    remove = dialog.findChild(QWidget, 'initRemove')

    textBox = QGroupBox(tr('Text labels'), dialog)
    textBox.setObjectName('annotationsTextGroup')
    textLayout = QVBoxLayout(textBox)
    layout.removeWidget(table)
    textLayout.addWidget(table)
    empty = caption(tr('No text labels. Use Add Text.'), 'annotationsTextEmpty', textBox)
    textLayout.addWidget(empty)
    textLayout.addWidget(_holder([add, remove, None], 'annotationsTextButtons', textBox))
    layout.insertWidget(0, textBox)

    def syncEmpty(*_unused):
        empty.setVisible(table.rowCount() == 0)

    table.model().rowsInserted.connect(syncEmpty)
    table.model().rowsRemoved.connect(syncEmpty)
    syncEmpty()

    logoBox, logoForm = box(tr('Logo and scale ruler'), 'annotationsLogoGroup', dialog)
    browse = dialog.findChild(QWidget, 'annotationLogoBrowse')
    _dropRowLabel(dialog._logo)
    moveRow(logoForm, None, dialog._ruler)
    logoForm.addRow(tr('Logo file'), _holder([dialog._logo, browse], 'annotationsLogoRow', logoBox))
    for i in range(dialog._corner.count()):
        name = dialog._corner.itemData(i)
        dialog._corner.setItemText(i, tr(CORNER_NAMES.get(name, name)))
    moveRow(logoForm, tr('Logo corner'), dialog._corner)
    layout.insertWidget(1, logoBox)

    def syncCorner(*_unused):
        setRowVisible(dialog._corner, bool(dialog._logo.text().strip()))

    dialog._logo.textChanged.connect(syncCorner)
    syncCorner()
    dialog.resize(440, dialog.sizeHint().height())


# --------------------------------------------------------------- 17 Screenshot
def screenshot(dialog):
    tr = dialog.tr
    layout = dialog.layout()
    browse = dialog.findChild(QWidget, 'screenshotBrowse')
    _dropRowLabel(dialog._path)

    fileBox, fileForm = box(tr('File'), 'screenshotFileGroup', dialog)
    fileForm.addRow(tr('Output file'), _holder([dialog._path, browse], 'screenshotPathRow', fileBox))
    moveRow(fileForm, tr('Format'), dialog._format)
    moveRow(fileForm, tr('JPEG quality'), dialog._quality)

    sizeBox, sizeForm = box(tr('Image size'), 'screenshotSizeGroup', dialog)
    moveRow(sizeForm, tr('Size multiplier'), dialog._scale)
    moveRow(sizeForm, tr('Output resolution'), dialog._resolution)
    moveRow(sizeForm, tr('DPI metadata'), dialog._dpi)
    moveRow(sizeForm, tr('Anti-alias samples'), dialog._samples)
    sizeForm.addRow('', caption(tr('DPI 0 = not written; samples 0 = current view setting'),
                                'screenshotSizeNote', sizeBox))

    contentBox, contentForm = box(tr('Content'), 'screenshotContentGroup', dialog)
    contentForm.addRow(tr('Background'), _holder([dialog._transparent, dialog._whitePaper, None],
                                                 'screenshotBackgroundRow', contentBox))
    moveRow(contentForm, None, dialog._legend)
    moveRow(contentForm, None, dialog._annotations)

    previewBox = QGroupBox(tr('Preview'), dialog)
    previewBox.setObjectName('screenshotPreviewGroup')
    previewLayout = QVBoxLayout(previewBox)
    dropLabel(dialog._preview)
    previewLayout.addWidget(dialog._preview, 1)
    dialog._preview.setMinimumWidth(240)    # the width of the picture, else its sides are cut off

    left = QVBoxLayout()
    for group in (fileBox, sizeBox, contentBox):
        left.addWidget(group)
    left.addStretch(1)
    columns = QHBoxLayout()
    columns.addLayout(left, 3)
    columns.addWidget(previewBox, 2)
    layout.insertLayout(0, columns)

    hideWhenDisabled(dialog._quality)
    hideWhenDisabled(dialog._transparent, row=False)
    dialog.resize(max(660, dialog.sizeHint().width()), dialog.sizeHint().height())


# ----------------------------------------------------------- 18 Video settings
def videoSettings(dialog):
    tr = dialog.tr
    layout = dialog.layout()
    browse = dialog.findChild(QWidget, 'videoBrowse')
    _dropRowLabel(dialog._path)

    fileBox, fileForm = box(tr('File && format'), 'videoFileGroup', dialog)
    fileForm.addRow(tr('Output file'), _holder([dialog._path, browse], 'videoPathRow', fileBox))
    moveRow(fileForm, tr('Format'), dialog._format)
    moveRow(fileForm, '', dialog._unavailable)
    moveRow(fileForm, tr('Quality'), dialog._quality)
    moveRow(fileForm, tr('Bitrate (kbps)'), dialog._bitrate)
    moveRow(fileForm, '', dialog._loop)

    dialog._path.setMinimumWidth(320)       # the folder is readable, not only the end of the name

    rangeBox, rangeForm = box(tr('Recording && time range'), 'videoRangeGroup', dialog)
    moveRow(rangeForm, tr('Frame rate (fps)'), dialog._fps)
    moveRow(rangeForm, None, dialog._range)
    moveRow(rangeForm, tr('Start frame'), dialog._start)
    moveRow(rangeForm, tr('End frame'), dialog._end)
    moveRow(rangeForm, tr('Duration'), dialog._duration)
    if not dialog._range.isEnabled():
        dialog._range.setToolTip(tr('Needs a result with more than one time frame.'))

    renderBox, renderForm = box(tr('Rendering'), 'videoRenderGroup', dialog)
    moveRow(renderForm, tr('Size multiplier'), dialog._scale)
    moveRow(renderForm, tr('Output resolution'), dialog._resolution)
    moveRow(renderForm, None, dialog._offscreen)

    contentBox, contentForm = box(tr('Content'), 'videoContentGroup', dialog)
    moveRow(contentForm, None, dialog._legend)
    moveRow(contentForm, None, dialog._annotations)

    for index, group in enumerate((fileBox, rangeBox, renderBox, contentBox)):
        layout.insertWidget(index, group)

    for widget in (dialog._quality, dialog._bitrate, dialog._loop, dialog._start, dialog._end):
        hideWhenDisabled(widget)
