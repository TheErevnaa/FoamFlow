# FoamFlow 1.1.7

A reworked Results tab: the view, the graphic options, legends, plots, time, pictures and the case report.

- **The domain no longer looks deformed.** While a graphic is shown, the case is drawn as the outline of its walls with
  faint walls, on every side. The model keeps its true shape on wide screens (16:9, 21:9, 32:9). Straight views (+X, -Y,
  ...) switch to the flat view by themselves; turning freely goes back to perspective.
- **Options bar on the right edge.** The options of the selected graphic (contour, colours, legend, range, surfaces, look,
  section) open from a slim bar on the right of the view. It can be hidden, shown and pinned.
- **Legends.** At most two legends are drawn on the model, the rest fold behind a "+N legends" button. Legends stand beside
  the model when there is room, and Fit leaves room for a legend at the bottom. Right-click a legend for its settings; graphics
  of one quantity can share one colour scale when you ask for it ("Use one scale"). The legend number format is plain and
  readable.
- **Picking.** Click a surface on the model to select it and move it. A sphere is moved by its centre and sized by its rim; a
  plane's box moves with the plane. A click on the mesh selects nothing. The ruler and the rotation centre get their clicks.
- **X, Y and Z in separate boxes** for points, normals and boxes on the Results pages and in monitors; pasted "x, y, z" text
  fills all three.
- **Plots** are drawn large in the 3D area. Plot kinds are buttons; a curve lists what defines it.
- **Time.** The separate Time window is gone; its tools are in the More menu of the time bar. While playing, the colours keep
  one range over all times ("current range" is the other choice). Forward, reverse and bounce playback; the direction list
  opens in full above the bar.
- **Pictures and films** show what the view shows: legends, notes, the scale bar and the origin axes, in the free part of
  the view. White paper draws the outline dark.
- **Case report.** Every graphic, scene and plot ticked in Images goes into the report as a figure, drawn when the report is
  built.
- **Scenes.** Notes and the scale bar keep clear of the legends; a note can be placed by a click in the view.
- **Removed (owner's decision):** the typed "Link range with" and "Share legend" rows (replaced by the shared scale), the old
  right-click windows that repeated the graphic editor, and the separate Time window. The Results button menu lists the pages
  and the five last objects.
- **Mouse wheel.** The wheel scrolls a form; a list or number box under the pointer changes only after it has been
  clicked.
- Many smaller fixes to the Graphics, Surfaces, Plots, Animations, Images, Scenes and Reports pages (results register
  RG-01 to RG-215).
