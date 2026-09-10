# FoamFlow — UI Theming, Visual Refresh & Fluidity Design

**Status:** Draft for review · **Branch:** `foamflow-v1` · **Date:** 2026-06-21

This document is the technical design for three related workstreams:

1. **Theming** — a first-class light/dark theme system that follows the OS by default, with a neutral palette and a single calm accent.
2. **Visual refresh** — modernizing the look (typography, spacing, icons, navigator, start window, dialogs).
3. **Fluidity** — removing freezes/hangs and making long operations feel responsive.

No code is changed by this document; it defines the architecture, file layout, public APIs, token list, and a phased rollout so the implementation can be reviewed before it starts.

---

## 1. Current state (as built)

| Area | Finding | Implication |
|------|---------|-------------|
| Global stylesheet | `app.setStyleSheet(...)` is **commented out** at [`main.py:150`](../foamflow/main.py); there is **no active app-level QSS**. | Free at the global level — but see local-style debt below; this is *not* a clean visual slate. |
| Existing QSS file | [`resources/ElegantDark.qss`](../resources/ElegantDark.qss) — a 2018 third-party sheet, hardcoded `rgb()` grays, heavy bevels, dark-only, no tokens. | Replace, don't extend. |
| **Local style debt** | **191 `setStyleSheet(...)` calls across 69 `.py` files** and **74 `styleSheet` properties across 26 `.ui` files** are already active. Examples: white chart bg at [`chart_dock.py:55`](../foamflow/view/dock_widgets/chart_dock.py), `color:#888` status text at [`v13_readiness_dialog.py:65`](../foamflow/view/main_window/menu/settings/v13_readiness_dialog.py), QtAds tab override at [`dock_view.py:11`](../foamflow/view/main_window/dock_view.py). | A global QSS rule **will fight these locals**. Inventory + migrate is a Phase 1 deliverable, not a footnote. |
| Icons | Two complete sets: `resources/ionicons` (dark) and `resources/ioniconsWhite` (light) — **1331 each** — but used in only ~2 views. | Dark/light icon swap is half-built; finish it. |
| Font | `PretendardVariable.ttf` + `Pretendard-Bold.ttf` are vendored in `resources/` but **never loaded**. | Free modern typography once registered with `QFontDatabase`. |
| Settings | [`app_settings.py`](../foamflow/coredb/app_settings.py) has `getUiScaling`/`updateUiScaling` and language, but **no theme key**. | Add theme persistence. |
| Async | App already runs on a `qasync` event loop ([`main.py:167`](../foamflow/main.py)). | Long ops *can* be made non-blocking with `async`/executors. |
| Docking | UI uses **PySide6-QtAds** (`CDockManager`) in [`foamflow/view/dock_widgets/`](../foamflow/view/dock_widgets/). | QtAds has its own QSS surface that must be themed separately. |
| 3D / charts | VTK 9.4.2 renderer + pyqtgraph. Renderer background is **centralized** in [`scene.py:341`](../foamflow/base/render/scene.py) (`applyBackgroundPreset` + `BACKGROUND_PRESETS`), not per-dock. | Both ignore QSS — need explicit theme hooks; VTK hook belongs at the `Scene`/preset level so *all* render scenes (incl. results graphics) update. |
| Existing dark-awareness | [`dock_view.py:11`](../foamflow/view/main_window/dock_view.py) already adapts QtAds tab labels via `palette(placeholder-text)` for dark mode. | A correct pattern already exists — extend it, don't duplicate. |
| Freeze sites | `QApplication.processEvents()` used as a manual pump in [`v13_readiness_dialog.py:118,127`](../foamflow/view/main_window/menu/settings/v13_readiness_dialog.py) (runs WSL/container subprocess checks synchronously) and in [`main_window.py:335`](../foamflow/view/main_window/main_window.py) (gated debug path `FOAMFLOW_PAGE_AUDIT`, not production). | First is a real hang risk; second is benign but should not be a pattern. |

**Design principle:** Qt theming has two disjoint surfaces — (a) standard widgets, themed by **QSS + QPalette**; (b) "owner-drawn" surfaces (VTK, pyqtgraph, QtAds, hand-set `setStyleSheet`/icons) that **ignore QSS** and must each subscribe to a theme-changed signal. The architecture below treats (b) as first-class, not an afterthought.

---

## 2. Theming architecture

### 2.1 Module layout

```
foamflow/view/theming/
  __init__.py
  tokens.py            # Token enum/keys + dataclass for a token set
  theme_manager.py     # ThemeManager singleton: load, render, apply, signal
  qss_renderer.py      # {{token}} template -> concrete QSS
  palette.py           # build QPalette from a token set
  icons.py             # icon(name) -> theme-correct QIcon (ionicons vs white)
  themeable.py         # Themeable mixin/protocol for owner-drawn widgets

resources/theme/
  base.qss.tmpl        # single QSS template with {{token}} placeholders
  light.json           # token set: light
  dark.json            # token set: dark
  qtads.qss.tmpl       # QtAds-specific template (title bars, tabs, splitters)
```

The old `ElegantDark.qss` is removed once `base.qss.tmpl` reaches parity.

### 2.2 Token model

A **token** is a semantic name (not a raw color). Each theme provides one value per token. Widgets and QSS reference tokens, never literals — this is what makes light/dark a single switch.

`resources/theme/dark.json` (illustrative subset):

```json
{
  "name": "dark",
  "color": {
    "bg.base":        "#1e1f22",
    "bg.elevated":    "#2b2d31",
    "bg.input":       "#1a1b1e",
    "border":         "#3a3d42",
    "border.focus":   "#4f8cff",
    "text.primary":   "#e6e6e6",
    "text.muted":     "#9aa0a6",
    "text.disabled":  "#5c6066",
    "accent":         "#4f8cff",
    "accent.hover":   "#6ba0ff",
    "accent.text":    "#ffffff",
    "status.success.text": "#3fb950",
    "status.warning.text": "#d2a106",
    "status.danger.text":  "#e5534b",
    "status.muted.text":   "#9aa0a6",
    "selection.bg":   "#2f4a78",
    "viewport.top":   "#2b2f36",
    "viewport.bottom":"#15171a",
    "chart.bg":       "#1a1b1e",
    "chart.fg":       "#c8ccd2",
    "chart.grid":     "#33363b"
  },
  "icon.variant": "white"
}
```

`light.json` mirrors the same keys with a light palette and `"icon.variant": "dark"`. Neutral grays + one blue accent satisfy the "follow OS, neutral accent" decision; accent is the only chromatic token, so rebranding later is a one-line change.

`tokens.py` defines the canonical key list so a missing/typo'd key fails loudly at load instead of producing a half-styled UI.

**Status colors are tokens, not raw strings** *(resolves open question 1)*. The readiness dialog and similar widgets currently hardcode `'green'`/`'red'`/`'#CC8800'`/`'#888'` (e.g. [`v13_readiness_dialog.py:65,133-139`](../foamflow/view/main_window/menu/settings/v13_readiness_dialog.py)). These become `status.success.text` / `status.danger.text` / `status.warning.text` / `status.muted.text`, resolved per theme via `ThemeManager.color(...)`. Raw status colors do not survive the migration — they are part of the local-style sweep (§2.5).

### 2.3 QSS template + renderer

`base.qss.tmpl` is normal QSS with `{{color.bg.elevated}}`-style placeholders. `qss_renderer.render(template, tokenset)` does a strict substitution (unknown token → error). Example:

```css
/* Base colors come from QPalette (§2.4), NOT a universal `QWidget { background }`
   rule. A blanket QWidget rule recolors every child and overrides local styles
   unpredictably (e.g. the white chart bg at chart_dock.py:55), so we set the
   window/text base via palette and use QSS only for *targeted* widget classes. */
QMainWindow, QDialog { background: {{color.bg.base}}; }
* { font-family: "Pretendard"; font-size: 13px; }   /* font is safe to globalize */

QPushButton      { background: {{color.bg.elevated}}; border: 1px solid {{color.border}};
                   border-radius: 6px; padding: 6px 14px; color: {{color.text.primary}}; }
QPushButton:hover{ border-color: {{color.accent}}; }
QPushButton:default { background: {{color.accent}}; color: {{color.accent.text}}; border: none; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit { background: {{color.bg.input}};
                   border: 1px solid {{color.border}}; border-radius: 6px; padding: 4px 8px; }

/* Focus ring is SCOPED to widgets that normally carry a border — a universal
   `*:focus` rule adds borders to labels/frames and shifts their layout. */
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus,
QTextEdit:focus, QPushButton:focus, QTabBar::tab:selected,
QTreeView:focus, QListView:focus, QTableView:focus { border: 1px solid {{color.border.focus}}; }
```

This kills the dated 2018 gradients/bevels in favor of flat surfaces, 6px radii, and a consistent focus ring — **without** a blanket `QWidget`/`*:focus` rule that would fight the 191 local styles or recolor children unexpectedly. Window/base text colors come from `QPalette` (which mixed old/new screens already respect), so a screen that hasn't been migrated still reads correctly.

### 2.4 ThemeManager API

```python
class Theme(StrEnum):
    SYSTEM = "system"   # follow OS (default)
    LIGHT  = "light"
    DARK   = "dark"

class ThemeManager(QObject):
    themeChanged = Signal(str)          # emits RESOLVED theme: "light" | "dark"

    def instance() -> "ThemeManager": ...
    def initialize(self, app: QApplication) -> None
    def setTheme(self, theme: Theme) -> None      # persists + applies the CONFIGURED choice

    # Configured vs resolved are distinct *(resolves open question 2)*:
    def configured(self) -> Theme                  # what the user picked: SYSTEM | LIGHT | DARK
    def resolved(self) -> str                      # what is actually shown: "light" | "dark"

    def currentTokens(self) -> TokenSet
    def color(self, key: str) -> QColor            # for owner-drawn widgets
```

The **configured** value (`SYSTEM`/`LIGHT`/`DARK`) is what the Settings submenu checks/persists; the **resolved** value (`light`/`dark`) is what `themeChanged` carries and what owner-drawn widgets and `color()` use. When configured is `SYSTEM`, resolved tracks the OS and can change without any user action — so consumers must always read `resolved()`/the signal payload, never `configured()`.

`initialize()`:
1. Loads & registers Pretendard via `QFontDatabase.addApplicationFont`.
2. Reads `AppSettings.getTheme()` (default `SYSTEM`).
3. For `SYSTEM`, reads `QApplication.styleHints().colorScheme()` (Qt 6.5+) and subscribes to its `colorSchemeChanged` signal for live OS switches.
4. Renders + applies QSS, sets `QPalette`, then emits `themeChanged`.

`setTheme()` re-renders and re-emits; every owner-drawn widget repaints on the signal.

### 2.5 Owner-drawn surfaces (the QSS-blind ones)

Each subscribes to `themeChanged` in its constructor and restyles:

- **Icons** — `theming/icons.py::icon(name) -> QIcon` picks `ionicons` vs `ioniconsWhite` by `tokens.icon.variant`. Replaces ad-hoc icon path strings across views. A small `ThemedIcon` wrapper can auto-refresh on theme change for toolbar/menu actions.
- **VTK** — **owner is `Scene`, not the dock.** Background is already centralized in [`scene.py:341`](../foamflow/base/render/scene.py) (`applyBackgroundPreset` / `BACKGROUND_PRESETS`). Add a theme-derived preset (or a `applyThemeBackground(tokens)` method) on `Scene` driven by `viewport.top`/`viewport.bottom`, and have every scene owner subscribe to `themeChanged` and call it. This covers the rendering dock **and** results graphics from one place — theming individual docks would miss scenes and duplicate logic.
- **pyqtgraph** ([`chart_dock.py`](../foamflow/view/dock_widgets/chart_dock.py), monitors/plots) — `pg.setConfigOption('background', chart.bg)`, `('foreground', chart.fg)`, and per-plot axis/grid pens from `chart.grid`. Note this also retires the hardcoded `setStyleSheet('background-color: white')` at [`chart_dock.py:55`](../foamflow/view/dock_widgets/chart_dock.py).
- **QtAds** — render `qtads.qss.tmpl` and apply to the `CDockManager`. **Extend the existing dark-aware override** at [`dock_view.py:11`](../foamflow/view/main_window/dock_view.py) (which already uses `palette(...)` for tab labels) rather than replacing it; fold its tab-label rule into the template so title bars, tab bars, and splitters all derive from tokens.
- **Hand-set stylesheets** — sweep all **191 `setStyleSheet` calls / 74 `.ui styleSheet` props**, replacing color literals (`'color:#888'`, `'green'`, etc.) with token lookups or palette roles. This is the bulk of the migration risk and is scheduled explicitly (§5).

### 2.6 Settings & toggle

- Add to [`app_settings.py`](../foamflow/coredb/app_settings.py): `getTheme() -> str` (default `"system"`) and `setTheme(value)`.
- Add a **Theme** submenu under Settings (System / Light / Dark) wired to `ThemeManager.setTheme`. Optional quick-toggle button in the main toolbar.
- `main()` change: replace the dead [`main.py:146-150`](../foamflow/main.py) QFile block with `ThemeManager.instance().initialize(application)`.

---

## 3. Visual refresh (Phase 3 detail)

- **Typography:** Pretendard everywhere; type scale 11/13/15/20 px (caption/body/subhead/title); bold weight for headers only.
- **Spacing:** adopt an 8px grid (4/8/12/16/24). Normalize dialog margins and form row heights (target 28–32px field height).
- **Navigator** ([`navigator_view.py`](../foamflow/view/main_window/navigator_view.py)) — the `MenuItem` tree (Setup/Solution/Results): clearer selected/hover states from `selection.bg`/`accent`, section spacing, themed expand/collapse icons.
- **Start window** ([`start_window.py`](../foamflow/view/main_window/start_window.py)) — refreshed layout, recent-project cards, logo treatment using `resources/foamsolve_logo.png` / `erevnaa_logo.png`.
- **Dialogs** — standardize button order (primary right, `:default` accent-styled), table header styling, and group-box framing across the ~166 `.ui` forms (themed centrally via QSS, so mostly free once Phase 1 lands).

---

## 4. Fluidity & freeze prevention (Phase 4 detail)

**Goal:** the GUI thread never blocks on I/O, subprocesses, or heavy compute; long ops show progress and stay cancellable.

1. **v13 readiness checks** ([`v13_readiness_dialog.py:109-129`](../foamflow/view/main_window/menu/settings/v13_readiness_dialog.py)) — today the synchronous check methods (`_check*`, which spawn WSL/container subprocesses) run **inline on the GUI thread**, with `processEvents()` pumped between rows. **Making `_runAllChecks` `async` alone does NOT fix this** — an `async def` still blocks the event loop wherever it does synchronous work, so the subprocess calls would still freeze the UI. The required contract:

   - **Blocking work runs off the GUI thread.** Each check's subprocess/IO body runs in a worker — either `await loop.run_in_executor(None, check_fn)` (qasync is already the loop) or a `QThreadPool`/`QRunnable`. The check functions must do **no** widget access.
   - **All widget mutation happens on the GUI thread**, delivered via signals (`checkStarted(i)`, `checkFinished(i, icon, detail, statusToken)`) — never by touching `self._iconLabels[i]` from the worker.
   - **No `processEvents()`.** Rows update as each worker result arrives; the dialog (including Cancel/Close) stays interactive throughout. Checks may run sequentially or concurrently, but none on the GUI thread.

   This is a hard requirement, not "async or thread, either way."
2. **Debug pump** ([`main_window.py:335`](../foamflow/view/main_window/main_window.py)) — gated by `FOAMFLOW_PAGE_AUDIT`, not a production path; leave functionally but treat `processEvents()` as banned in new code (lint note / review checklist).
3. **Blocking-work audit** — sweep mesh load, VTK actor construction, file parsing, and subprocess calls reachable from slots; move heavy ones to `loop.run_in_executor` or `QThreadPool` workers that emit results back to the GUI thread. (Mesh import and case open are the prime suspects — to be profiled during implementation.)
4. **Standard busy UX** — a reusable async progress overlay/spinner + status text, plus busy-cursor scoping, so any long op has consistent, non-frozen feedback.
5. **VTK render throttling** — debounce interactive re-renders on large meshes to avoid input-thread stutter.

**Acceptance for Phase 4:** no `processEvents()` in new code; readiness dialog stays interactive while checks run; opening a large mesh shows progress and never white-screens the window.

---

## 5. Phased rollout

| Phase | Deliverable | Risk | Depends on |
|-------|-------------|------|------------|
| **1. Foundation** | `theming/` module, tokens (incl. `status.*`), `base.qss.tmpl`, ThemeManager (`configured`/`resolved`), Pretendard load, settings key + Theme menu, **scoped** QSS hookup in `main()`, **full migration of all 191 `setStyleSheet` calls + 74 `.ui styleSheet` props** to tokens/palette, **smoke-test pass** across key screens in both themes | **Med–High** — global QSS interacts with active local styles, and the full sweep touches many files in one PR; mitigated by palette-based base + scoping + two-theme smoke test | — |
| **2. Owner-drawn** | icons helper + rollout, `Scene`-level VTK hook, pyqtgraph hooks (+ retire `chart_dock.py:55`), QtAds template (extend `dock_view.py:11`), full literal-stylesheet sweep | Med (touches many views) | 1 |
| **3. Visual polish** | typography/spacing pass, navigator, start window, dialog standardization | Low–Med | 1 |
| **4. Fluidity** | readiness dialog **off-thread worker + signal contract** (§4, item 1), blocking-work audit, busy overlay, VTK throttle | Med | independent of 1–3 |

Phases 1→2 deliver the visible light/dark win; 3 is incremental and mostly free once 1 lands; 4 runs in parallel since it's orthogonal to theming.

**Phase 1 scope decision:** the **full sweep** — all 191 `setStyleSheet` calls and 74 `.ui styleSheet` props are migrated to tokens/palette within Phase 1 (not deferred to Phase 2). Larger PR, but the app is fully theme-consistent at first merge.

**Phase 1 acceptance criteria:**
- Theme switches (System/Light/Dark) apply live with no restart; OS switch flips a `SYSTEM`-configured app.
- **Zero** remaining hardcoded color literals in `setStyleSheet` calls or `.ui styleSheet` props — all reference tokens, palette roles, or are demonstrably theme-neutral. (Verified by grep for `#`/named colors in those sites.)
- The base QSS uses **no** blanket `QWidget { background }` or universal `*:focus` rule; base colors come from `QPalette`.
- Smoke test: navigator, a setup form, a dialog (incl. the readiness dialog), the chart dock, and the 3D view are each visually verified in **both** light and dark — no unreadable text, no white-on-white, no clipped focus borders.

---

## 6. Risks & remaining open questions

**Resolved during review** (no longer open): status colors → `status.*` tokens (§2.2); `ThemeManager` exposes both `configured()` and `resolved()` (§2.4); global QSS scoping vs local styles (§2.3, §5); VTK theming owner is `Scene` (§2.5); **Phase 1 does the full local-style sweep** (not inventory-only) — §5.

**Risks:**
- **Local-style migration is the main risk** — 191 `setStyleSheet` calls + 74 `.ui styleSheet` props are active; the global QSS can fight them. Mitigated by palette-based base colors, scoped QSS, the Phase 1 inventory, and the two-theme smoke test.
- **QtAds styling surface** — its QSS selectors differ from stock Qt; short spike to confirm `qtads.qss.tmpl` token coverage, building on the existing `dock_view.py:11` override.
- **`.ui`-embedded styles** — colors baked into the 26 affected `.ui` files via Designer override QSS; included in the Phase 1 inventory.
- **OS color-scheme signal** — confirm `styleHints().colorScheme()` + `colorSchemeChanged` behave on the target Windows 11 + PySide6 6.9.2 build.
- **Blocking-work audit scope** — depends on profiling; mesh/VTK paths may need more than executor offloading (e.g. progressive actor building).
- **i18n** — new menu/labels must use `self.tr(...)` and feed the existing `resources/locale` flow.

---

## 7. Suggested first implementation slice

Phase 1 as one reviewable PR: `theming/` module + `light.json`/`dark.json` (incl. `status.*`) + `base.qss.tmpl` + ThemeManager (`configured`/`resolved`) + Pretendard load + `AppSettings.getTheme/setTheme` + Theme menu + scoped `main()` hookup + **the full 191-call / 74-prop local-style migration** + two-theme smoke test. This makes the app intentional, themeable, and theme-consistent on first merge, and unblocks Phases 2–3. **Risk is Medium–High** — the full sweep is broad and the local-style interaction is real; handled by palette-based base + scoping + the zero-literal acceptance check + two-theme smoke test. Given the breadth, consider splitting the sweep across a few commits within the PR (by view area) for reviewability.
