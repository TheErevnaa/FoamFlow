#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure geometry of the viewport-first shell (WP-11).

`compute(state, w, h)` is the mockup's `geom(st, W, H)`
(planning/mockups/gui-viewport-20261016/foamflow-layout.html) plus the
available-space solver of plan §8 WP-11 (review R-3: the mockup yields
negative sizes for reachable grip combinations).

Pure Python, no Qt, no import of `layout_state` (WP-10): `state` is any object
carrying the attributes of `interfaces.LAYOUT_STATE_FIELDS`. Missing
attributes fall back to the Setup preset, so a partial state is fine.

Differences to the mockup that are NOT solver rules (documented because the
fixture test compares through them):
- `Regions.vp` is the mockup's `vp` with a DOCKED output area carved out
  (bottom band: height - ch, right output: width - cw), so that docked regions
  never overlap. The mockup's `vp` includes the band.
- A ribbon (`nav == 'ribbon'`) takes 36 px at the top; everything else is laid
  out below it (the mockup keeps the ribbon outside `#work`).
- `Regions.clear` excludes a floating output area (the mockup only excludes a
  floating sheet).

Solver rules (each records a string in `Regions.adjusted` when it changes a
requested size; the requested values stay in the state):
 1. limits: viewport >= 480 x 320; a panel requested below its snap point is
    laid out minimised; the top bar overflows below 240 px;
 2. when the minimums cannot all be met, shrink right output -> sheet -> outline
    (width) and band (height); floating panels are clamped inside the viewport;
 3. the final value is decided here, the request is untouched;
 4. CLEAR below 200 x 150 ignores floating panels (`clearDegraded`).
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from foamflow.view.shell import interfaces as I
from foamflow.view.shell import metrics as M
from foamflow.view.shell.interfaces import Rect, Regions

#: Height of the Classic tab strip (mockup `top0`).
CLASSIC_TOP = 28
RIBBON_H = 36
# F-05: one set of margins (metrics): 10 from the viewport's edges, 8 between panels
FLOAT_MARGIN = M.FLOAT_MARGIN
FLOAT_GAP = M.FLOAT_GAP
#: smallest height a floating sheet is given (its edge drag stops there too)
FLOAT_SHEET_MIN_H = 200
FLOAT_OUTPUT_MARGIN = M.FLOAT_MARGIN     # F-05: was 14, now the panels' 10
TBOX_W = 236
TBOX_H = 360
TBOX_COLLAPSED = 40
TBOX_MARGIN = 6
#: layout_state's factory tbPos: the box was never dragged, so it takes the
#: mockup's default place (tbPos {fx:.015, fy:.03} of the clear area)
TBOX_UNMOVED = [12, 12]
#: layout_state's factory cfx/cfy: the floating output was never moved, so it
#: sits in the bottom-right corner of the viewport (mockup)
FLOAT_OUTPUT_UNMOVED = [40, 40]
SCHIP_W = 28
SCHIP_H = 120
SCHIP_TOP = 52
CCHIP_W = 320
CCHIP_H = 30      # mockup .cchip: 5 + 18 + 5 px and a 1 px border
CCHIP_LEFT = 12
CCHIP_BOTTOM = 44
RIGHT_BAR_MIN_H = 2 * I.EDGE_RIGHT_W
BOT_BAR_MIN_W = 200


# ---------------------------------------------------------------------------
# Mockup presets (PRE), as plain data. Used by the fixtures, tests and as the
# fallback state of ShellFrame before WP-10's LayoutState is wired in.
# ---------------------------------------------------------------------------

_OUT0 = dict(outPlace='bottom', cw=560, cfw=760, cfh=360, paneA='Console',
             paneB='Residuals', ratio=.42)


def _pre(**kw):
    d = dict(nav='tree', navW=220, sheet='docked', side='left', sw=380, con=True,
             ch=190, shown={'top': True, 'bot': True, 'right': True},
             pins={'top': True, 'bot': False, 'right': False, 'disp': False},
             split=1, dispPin=False, outMode='tabs', tbMode='edges', tbCol=False,
             tbPos=None, cfx=None, cfy=None)
    d.update(_OUT0)
    d.update(kw)
    return d


#: `con` is a bool (output area shown); Classic is `outMode == 'classic'`.
PRESET_TABLE = {
    'classic': _pre(outMode='classic', shown={'top': True, 'bot': False, 'right': False},
                    pins={'top': True, 'bot': True, 'right': True, 'disp': False}),
    'setup': _pre(),
    'run': _pre(nav='rail', sw=340, ch=330, outMode='split'),
    'results': _pre(nav='rail', sheet='float', sw=350, con=False, ch=230,
                    pins={'top': False, 'bot': False, 'right': False, 'disp': False},
                    outMode='tiles', tbMode='float'),
    'focus': _pre(nav='hidden', sheet='min', con=False, ch=230,
                  pins={'top': False, 'bot': False, 'right': False, 'disp': False},
                  tbMode='float', tbCol=True),
}


class MockupState(SimpleNamespace):
    """A minimal LayoutState stand-in (attributes + copy/toDict)."""

    def copy(self):
        import copy as _copy
        return MockupState(**_copy.deepcopy(vars(self)))

    def toDict(self):
        import copy as _copy
        return _copy.deepcopy(vars(self))


def stateFromPreset(name: str, **overrides: Any) -> MockupState:
    import copy as _copy
    d = _copy.deepcopy(PRESET_TABLE[name])
    d.update(preset=name, mod=False, schema=I.LAYOUT_SCHEMA, fellBack=False)
    d.update(overrides)
    return MockupState(**d)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _g(state, name, default):
    v = getattr(state, name, None)
    return default if v is None else v


def _int(v, default=0):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def _rect(x, y, w, h) -> Rect:
    return Rect(int(x), int(y), max(0, int(w)), max(0, int(h)))


def _outputKind(state) -> str:
    """'classic', 'band' or 'min' from either the bool (`con`) + `outMode`
    form of interfaces.py or the mockup's string form."""
    con = getattr(state, 'con', True)
    if isinstance(con, str):
        return con if con in ('classic', 'band', 'min') else 'band'
    if not con:
        return 'min'
    mode = _g(state, 'outMode', 'tabs')
    if mode == 'classic':
        return 'classic'
    if mode == 'min':
        return 'min'
    return 'band'


def _plain(v):
    return v if isinstance(v, dict) else {}


def _floatSheetH(state, H: int) -> int:
    """Height of a floating sheet in a work area `H` high: the height the
    user dragged (`sfh`, S-02), else the height its page needs
    (`sheetContentH`, F-01), else the full height; never above the room
    between the margins, never below FLOAT_SHEET_MIN_H unless the room is."""
    room = max(0, H - 2 * FLOAT_MARGIN)
    want = _int(_g(state, 'sfh', 0), 0)
    if want <= 0:
        want = _int(_g(state, 'sheetContentH', 0), 0)
    if want <= 0:
        return room
    return min(room, max(FLOAT_SHEET_MIN_H, want))


# ---------------------------------------------------------------------------
# compute
# ---------------------------------------------------------------------------

def compute(state, w: int, h: int, noBars: tuple = ()) -> Regions:
    """`noBars`: edge bars the shell has merged away; they take no room."""
    W = max(0, _int(w))
    Htot = max(0, _int(h))
    adjusted: list[str] = []
    minimised: list[str] = []

    navMode = _g(state, 'nav', 'tree')
    navReq = _int(_g(state, 'navW', I.OUTLINE_TREE_W), I.OUTLINE_TREE_W)
    sheetMode = _g(state, 'sheet', 'docked')
    side = 'right' if _g(state, 'side', 'left') == 'right' else 'left'
    L = side == 'left'
    sw = _int(_g(state, 'sw', 420), 420)
    kind = _outputKind(state)
    place = _g(state, 'outPlace', 'bottom')
    ch = _int(_g(state, 'ch', 190), 190)
    cw = _int(_g(state, 'cw', I.RIGHT_OUTPUT_W), I.RIGHT_OUTPUT_W)
    cfw = _int(_g(state, 'cfw', I.FLOAT_OUTPUT_W), I.FLOAT_OUTPUT_W)
    cfh = _int(_g(state, 'cfh', I.FLOAT_OUTPUT_H), I.FLOAT_OUTPUT_H)
    classic = kind == 'classic'
    top0 = CLASSIC_TOP if classic else 0

    # ribbon: a strip above everything else
    ribH = RIBBON_H if navMode == 'ribbon' else 0
    rib = _rect(0, 0, W, ribH) if ribH else Rect()
    oy = min(ribH, Htot)
    H = Htot - oy

    # ---- rule 1: snap points -------------------------------------------
    if navMode == 'tree' and navReq < I.SNAP_OUTLINE:
        adjusted.append('outline: %d is below %d, laid out as a rail' % (navReq, I.SNAP_OUTLINE))
        minimised.append('outline')
        navMode = 'rail'
    sheetShown = sheetMode in ('docked', 'float')
    if sheetShown and sw < I.SNAP_SHEET:
        adjusted.append('sheet: %d is below %d, laid out minimised' % (sw, I.SNAP_SHEET))
        minimised.append('sheet')
        sheetShown = False
    if kind == 'band' and place == 'bottom' and ch < I.SNAP_BAND:
        adjusted.append('output: height %d is below %d, laid out minimised' % (ch, I.SNAP_BAND))
        minimised.append('output')
        kind = 'min'
    if kind == 'band' and place == 'right' and cw < I.SNAP_RIGHT_OUTPUT:
        adjusted.append('output: width %d is below %d, laid out minimised' % (cw, I.SNAP_RIGHT_OUTPUT))
        minimised.append('output')
        kind = 'min'

    docked = sheetShown and sheetMode == 'docked'
    floatSheet = sheetShown and sheetMode == 'float'
    band = kind == 'band'
    navW = I.OUTLINE_RAIL_W if navMode == 'rail' else (navReq if navMode == 'tree' else 0)
    sheetW = sw if docked else 0
    outR = cw if (band and place == 'right') else 0

    # ---- rule 2 (horizontal): shrink right output -> sheet -> outline ----
    def deficit():
        return I.VIEWPORT_MIN_W - (W - navW - sheetW - outR)

    d = deficit()
    if d > 0 and outR > I.SNAP_RIGHT_OUTPUT:
        dec = min(d, outR - I.SNAP_RIGHT_OUTPUT)
        adjusted.append('outputRight: %d -> %d to keep the viewport at %d'
                        % (outR, outR - dec, I.VIEWPORT_MIN_W))
        outR -= dec
        d = deficit()
    if d > 0 and docked and sheetW > I.SNAP_SHEET:
        dec = min(d, sheetW - I.SNAP_SHEET)
        adjusted.append('sheet: %d -> %d to keep the viewport at %d'
                        % (sheetW, sheetW - dec, I.VIEWPORT_MIN_W))
        sheetW -= dec
        d = deficit()
    if d > 0 and navMode == 'tree' and navW > I.SNAP_OUTLINE:
        dec = min(d, navW - I.SNAP_OUTLINE)
        adjusted.append('outline: %d -> %d to keep the viewport at %d'
                        % (navW, navW - dec, I.VIEWPORT_MIN_W))
        navW -= dec
        d = deficit()
    if d > 0 and outR > 0:
        adjusted.append('outputRight: minimised to keep the viewport at %d' % I.VIEWPORT_MIN_W)
        minimised.append('output')
        kind, band, outR = 'min', False, 0
        d = deficit()
    if d > 0 and docked and sheetW > 0:
        adjusted.append('sheet: minimised to keep the viewport at %d' % I.VIEWPORT_MIN_W)
        minimised.append('sheet')
        sheetShown = docked = False
        sheetW = 0
        d = deficit()
    if d > 0 and navMode == 'tree':
        adjusted.append('outline: tree -> rail to keep the viewport at %d' % I.VIEWPORT_MIN_W)
        minimised.append('outline')
        navMode, navW = 'rail', I.OUTLINE_RAIL_W
        d = deficit()
    navW = min(navW, W)
    sheetW = min(sheetW, max(0, W - navW))
    outR = min(outR, max(0, W - navW - sheetW))

    # ---- rule 2 (vertical): shrink the band ------------------------------
    bandH = 0
    if band and place == 'bottom':
        bandH = ch
        # owner spec 2026-12-07 point 5: the card keeps CONSOLE_BOTTOM_GAP
        # px under it
        room = H - I.VIEWPORT_MIN_H - M.CONSOLE_BOTTOM_GAP
        if bandH > room:
            if room >= I.SNAP_BAND:
                adjusted.append('band: %d -> %d to keep the viewport at %d'
                                % (bandH, room, I.VIEWPORT_MIN_H))
                bandH = room
            else:
                adjusted.append('band: minimised to keep the viewport at %d' % I.VIEWPORT_MIN_H)
                minimised.append('output')
                kind, band, bandH = 'min', False, 0

    # ---- build the regions (mockup geom) ---------------------------------
    dockL = docked and L
    dockR = docked and not L
    vpX = navW + (sheetW if dockL else 0)
    vpWfull = W - (sheetW if dockR else 0) - vpX
    vpRfull = vpX + vpWfull

    con = None
    if band and place == 'right':
        con = _rect(vpRfull - outR, oy, outR, H)
    rightEdge = con.x if con else W

    sh = None
    shAdj = False
    if sheetShown:
        if floatSheet:
            maxw = max(0, min(W, rightEdge) - vpX - 2 * FLOAT_MARGIN)
            fw = min(sw, maxw)
            if fw != sw:
                shAdj = True
                adjusted.append('sheet(float): %d -> %d to stay inside the viewport' % (sw, fw))
            x = vpX + FLOAT_MARGIN if L else min(W, rightEdge) - fw - FLOAT_MARGIN
            sh = _rect(x, oy + FLOAT_MARGIN, fw, _floatSheetH(state, H))
        else:
            sh = _rect(navW if L else W - sheetW, oy, sheetW, H)

    # owner spec 2026-12-07 point 5: the bottom band is a rounded card over
    # the view, CONSOLE_SIDE_GAP px from what is beside it (the sheet, a
    # pinned sheet, or the edge of the view) on both sides and
    # CONSOLE_BOTTOM_GAP px above the bottom
    gapX, gapB = M.CONSOLE_SIDE_GAP, M.CONSOLE_BOTTOM_GAP
    if band and place == 'bottom':
        x0 = (sh.x + sh.w if (sh and L) else vpX) + gapX
        x1 = (sh.x if (sh and not L) else vpRfull) - gapX
        con = _rect(x0, oy + H - bandH - gapB, max(0, x1 - x0), bandH)

    # the viewport proper: a right-hand output is carved out. F-02 / owner
    # spec 2026-12-07 point 5: a bottom band is never carved out; it lies
    # over the viewport's bottom as a card, and the viewport runs on under
    # (and around) it
    conFloats = bool(band and place == 'bottom')
    vpW = vpWfull - (outR if (band and place == 'right') else 0)
    vpH = H - (0 if conFloats else bandH)
    vp = _rect(vpX, oy, vpW, vpH)

    # owner spec 2026-12-07 point 5: the bars and the free view end at the
    # console card's top, open (con) or folded (one header high, CCHIP_H)
    ta = {'x0': vpX, 'x1': con.x if (con and place == 'right') else vpRfull,
          'y0': oy + top0,
          'y1': (con.y if (con and place == 'bottom')
                 else oy + H - M.CONSOLE_BOTTOM_GAP - CCHIP_H if kind == 'min' else oy + H)}
    taPlain = dict(ta)
    if floatSheet and sh is not None:
        if L:
            ta['x0'] = max(ta['x0'], sh.x + sh.w)
        else:
            ta['x1'] = min(ta['x1'], sh.x)

    if band and place == 'float':
        # beside a floating sheet, unless that leaves nothing usable (rule 4)
        room = ta['x1'] - ta['x0'] - 2 * FLOAT_OUTPUT_MARGIN
        fw = min(cfw, max(0, room if room >= I.CLEAR_MIN_W else vp.w - 2 * FLOAT_OUTPUT_MARGIN))
        fh = min(cfh, max(0, vp.h - 2 * FLOAT_OUTPUT_MARGIN))
        if fw != cfw or fh != cfh:
            adjusted.append('output(float): %dx%d -> %dx%d to stay inside the viewport'
                            % (cfw, cfh, fw, fh))
        # anchored bottom right like the mockup until the user moves it by its
        # title (S-03): then `cfx`/`cfy` (relative to the viewport) are kept,
        # clear of a floating sheet when there is room for that
        pos = [_g(state, 'cfx', None), _g(state, 'cfy', None)]
        if all(isinstance(v, (int, float)) for v in pos) and [_int(v) for v in pos] != FLOAT_OUTPUT_UNMOVED:
            fx, fy = vp.x + _int(pos[0]), vp.y + _int(pos[1])
            lo = ta['x0'] if ta['x1'] - ta['x0'] >= fw else vp.x
            fx = max(lo, fx)
        else:
            fx = ta['x1'] - fw - FLOAT_OUTPUT_MARGIN
            fy = oy + H - fh - FLOAT_OUTPUT_MARGIN
        fx = max(vp.x, min(fx, vp.right - fw))
        fy = max(vp.y, min(fy, vp.bottom - fh))
        con = _rect(fx, fy, fw, fh)

    # ---- edge bars and CLEAR (mockup) + rule 4 ----------------------------
    floatTools = _g(state, 'tbMode', 'edges') == 'float'
    shownIn = _plain(_g(state, 'shown', {}))
    pinsIn = _plain(_g(state, 'pins', {}))
    sn = {'top': False, 'right': False, 'bot': bool(shownIn.get('bot', True))} if floatTools \
        else {k: bool(shownIn.get(k, True)) for k in ('top', 'right', 'bot')}
    sn.update({k: False for k in noBars})
    pn = {k: bool(pinsIn.get(k, False)) for k in ('top', 'right', 'bot')}
    tH, bH, rW = I.EDGE_TOP_H, I.EDGE_BOT_H, I.EDGE_RIGHT_W

    def bars(t, excludeFloatOutput):
        pt, pb, pr = sn['top'] and pn['top'], sn['bot'] and pn['bot'], sn['right'] and pn['right']
        out = {}
        tw = t['x1'] - t['x0']
        if sn['top']:
            out['top'] = _rect(t['x0'], t['y0'], tw, tH)
        rTop = t['y0'] + (tH if pt else 0)
        rBot = t['y1'] - (bH if pb else 0)
        if sn['right']:
            out['right'] = _rect(t['x1'] - rW, rTop, rW, rBot - rTop)
        if sn['bot']:
            # full width: TB-RIGHT hugs its tools from the top (EdgeBar), so it
            # no longer reaches down to TB-BOT's corner
            out['bot'] = _rect(t['x0'], t['y1'] - bH, tw, bH)
        cl = _rect(t['x0'], rTop, tw - (rW if pr else 0), rBot - rTop)
        if excludeFloatOutput and band and place == 'float' and con is not None \
                and con.y > cl.y and con.x < cl.right and con.right > cl.x:
            cl = _rect(cl.x, cl.y, cl.w, min(cl.bottom, con.y) - cl.y)
        return out, cl

    barsD, clear = bars(ta, True)
    degraded = False
    if (clear.w < I.CLEAR_MIN_W or clear.h < I.CLEAR_MIN_H) and \
            (floatSheet or (band and place == 'float')):
        barsD, clear = bars(taPlain, False)
        degraded = True
        adjusted.append('clear: below %dx%d, floating panels are ignored for it'
                        % (I.CLEAR_MIN_W, I.CLEAR_MIN_H))
    elif clear.w < I.CLEAR_MIN_W or clear.h < I.CLEAR_MIN_H:
        degraded = True
    # clear never leaves the viewport
    if not vp.contains(clear):
        x0, y0 = max(clear.x, vp.x), max(clear.y, vp.y)
        x1, y1 = min(clear.right, vp.right), min(clear.bottom, vp.bottom)
        clear = _rect(x0, y0, x1 - x0, y1 - y0)

    tbTop = barsD.get('top', Rect())
    tbRight = barsD.get('right', Rect())
    tbBot = barsD.get('bot', Rect())
    overflow = bool(sn['top'] and tbTop.w < I.TOP_BAR_OVERFLOW_W)
    if sn['right'] and tbRight.h < RIGHT_BAR_MIN_H:
        adjusted.append('tbRight: collapsed, %d px is below %d' % (tbRight.h, RIGHT_BAR_MIN_H))
        tbRight = Rect()
    if sn['bot'] and tbBot.w < BOT_BAR_MIN_W:
        adjusted.append('tbBot: collapsed, %d px is below %d' % (tbBot.w, BOT_BAR_MIN_W))
        tbBot = Rect()

    # ---- floating toolbox -------------------------------------------------
    tbox = Rect()
    if floatTools:
        tw = TBOX_COLLAPSED if _g(state, 'tbCol', False) else TBOX_W
        th = TBOX_COLLAPSED if _g(state, 'tbCol', False) else TBOX_H
        tw = min(tw, max(0, clear.w - 2 * TBOX_MARGIN))
        th = min(th, max(0, clear.h - 2 * TBOX_MARGIN))
        pos = _g(state, 'tbPos', None)
        if (isinstance(pos, (list, tuple)) and len(pos) == 2 and list(pos) != TBOX_UNMOVED
                and all(isinstance(v, (int, float)) for v in pos)):
            px, py = vp.x + _int(pos[0]), vp.y + _int(pos[1])
        else:
            px, py = clear.x + int(.015 * clear.w), clear.y + int(.03 * clear.h)
        px = max(clear.x + TBOX_MARGIN, min(px, clear.right - tw - TBOX_MARGIN))
        py = max(clear.y + TBOX_MARGIN, min(py, clear.bottom - th - TBOX_MARGIN))
        if tw > 0 and th > 0:
            tbox = _rect(px, py, tw, th)

    # ---- chips -------------------------------------------------------------
    schip = Rect()
    # minimised sheet: asked for, snapped or shrunk away
    sheetMinimised = (sheetMode == 'min') or ('sheet' in minimised)
    if sheetMinimised:
        sx = navW if L else ta['x1'] - SCHIP_W
        schip = _rect(sx, ta['y0'] + SCHIP_TOP, SCHIP_W, SCHIP_H)
    cchip = Rect()
    if kind == 'min':
        # owner spec 2026-12-07 point 5: folded, the console is the same
        # rounded card, one header high: the open card's gaps on its sides
        # and under it
        cy = oy + H - gapB - CCHIP_H     # the bars end above it (ta['y1'])
        cx0 = (sh.x + sh.w if (sh is not None and sheetShown and L) else vpX) + gapX
        cx1 = (sh.x if (sh is not None and sheetShown and not L) else vpRfull) - gapX
        cchip = _rect(cx0, cy, max(0, cx1 - cx0), CCHIP_H)

    below = bool(d > 0 or vp.w < I.VIEWPORT_MIN_W or vp.h < I.VIEWPORT_MIN_H)

    nav = _rect(0, oy, navW, H) if navW else Rect()
    sheetRect = sh if (sh is not None and not sheetMinimised) else Rect()
    return Regions(
        nav=nav, rib=rib, sheet=sheetRect, vp=vp, clear=clear,
        tbTop=tbTop, tbRight=tbRight, tbBot=tbBot, tbox=tbox,
        con=con if con is not None else Rect(), schip=schip, cchip=cchip,
        navMode=navMode, topBarOverflow=overflow, clearDegraded=degraded,
        belowMinimum=below, adjusted=tuple(adjusted),
        minimised=tuple(dict.fromkeys(minimised)), conFloats=conFloats)


def dockAreaRect(regions: Regions, state=None) -> Rect:
    """The rectangle the QtAds dock manager occupies: the viewport plus a
    DOCKED output area (the mockup's `vp`). A floating output is inside it."""
    vp, con = regions.vp, regions.con
    if state is not None and _outputKind(state) == 'classic' and not vp.isEmpty():
        # mockup Classic: the 28 px above the viewport is the tab row
        # (Mesh | Console | Residuals | Monitor), i.e. the dock area's title bar
        return Rect(vp.x, max(vp.y - CLASSIC_TOP, 0), vp.w, vp.h + min(CLASSIC_TOP, vp.y))
    if con.isEmpty() or vp.contains(con):
        return vp
    x0, y0 = min(vp.x, con.x), min(vp.y, con.y)
    x1, y1 = max(vp.right, con.right), max(vp.bottom, con.bottom)
    return Rect(x0, y0, x1 - x0, y1 - y0)
