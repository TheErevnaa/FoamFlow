# Material library service: API for wave B

Package `foamflow.base.material.library` (plan `planning/material_library/06_INTEGRATION_PLAN.md`
sections 1 and 4; format `05_LIBRARY_FORMAT.md`). json + numpy only: no CoolProp, no Qt, no
CoreDB. Tests: `tests/test_material_library_service.py`.

```python
from foamflow.base.material.library import (
    default_catalog, MaterialCatalog, CatalogItem, MaterialEntry, LibraryModel, ModelChoice,
    Table1D, Table2D, DataPoints, Reference, BibEntry,
    UserLibrary, UserMaterialSpec, UserLibraryError, LibraryDataError, SOLVER_FAMILIES)
```

## 1. Sources, ids, paths

| source | `item.source` | label (`source_label`) | where | ids |
|---|---|---|---|---|
| shipped library | `'shipped'` | FoamFlow library | `resources/material_library/` via `resources.resource.file()` (read-only) | `index.json` ids (`Water`, `R459A`, `CH4`, `a_b_alumina`) |
| user library | `'user'` | My library | `<settings home>/material_library_user/` | `[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}` |
| FoamFlow classic | `'classic'` | FoamFlow classic | the user's `materials.yaml` (AppSettings) else `resources/materials.yaml` | `classic:<yaml key>` |

`<settings home>` is `AppSettings._settingsPath` when AppSettings has been set up, else
`Path.home()/.FoamFlow` (`paths.user_library_path()`); tests isolate `Path.home()`.
`MaterialCatalog(shipped_path=, user_path=, classic_path=, include_user=True, include_classic=True)`
overrides any of them.

**Shadowing.** A user entry whose id equals a shipped id hides the shipped one in `items()`,
`filter()`, `search()` and `get(id)`. That item has `shadows == 'shipped'` and the label
`entry.SHADOW_LABEL`. The shipped one stays reachable via `get(id, source='shipped')` /
`load_entry(id, source='shipped')` and is listed by `catalog.shadowed()`. Nothing ever writes to
the shipped library (`UserLibrary` refuses a root inside it).

## 2. Catalog

`default_catalog()` is the shared instance (lazy; `reset_default_catalog()` for tests). Construction
reads nothing. The first access reads `index.json` once (about 0.05 s; the guard test allows under
2 s), scans the user folder and parses the classic yaml. Unreadable sources never raise: the reason
goes to `catalog.load_errors` (list of str).

| call | returns |
|---|---|
| `items()` | `list[CatalogItem]`, all visible items (shipped, then user, then classic) |
| `get(id, source=None)` | `CatalogItem` or None |
| `len(c)`, `id in c`, `iter(c)` | |
| `groups()` | `{group: count}` in browser order (`entry.GROUPS`), empty groups left out |
| `categories()` | `{category: count}` |
| `search(text, items=None)` | items ranked best first, see below |
| `filter(text=, category=, group=, phase=, grade=, min_grade=, source=, precompiled_only=, solver_family=)` | `list[CatalogItem]` |
| `suitable(item, family, precompiled_only=False)` | bool |
| `model_summary(item)` | `{(phase, category): [(precompiled, meets_tolerance, fraction, form)]}` of usable models, read from the JSON flags only (no npz) |
| `load_entry(item or id, source=None)` | `MaterialEntry` (LRU cache of 64) |
| `bib`, `reference(key)` | merged `references.bib` + `condensed/_references_*.bib` → `BibEntry` |
| `library_version` | `'foamflow-material-index/1@<12 hex of sha256(index.json)>'`; put it in `libraryOrigin` |
| `index_sha256`, `index` | |
| `refresh()` | re-reads the user folder and classic yaml. `user_library()` edits call it for you |
| `user_library()` | `UserLibrary` on this catalog's user path, with `on_change=self.refresh` |

**CatalogItem** (frozen): `id, name, source, source_label, category, library_category, group,
phases (tuple), aliases (tuple), subcategory, grade, labels (tuple), shadows, file (Path),
has_grid, molWeight, T_range (Tmin, Tmax) or None, fraction ({'basis','min','max'} for solutions),
flags (index flags), key == (source, id)`.

**Search** matches id, name, aliases, chemical formula and CAS number. Ranking:
0 = exact id/name/alias (case-insensitive), exact CAS, or exact formula (case-sensitive, so 'CO' is
not 'Co'; `'H_{2}O_{1}'` is normalised to `'H2O'`); 1 = prefix; 2 = substring; 3 = formula match
ignoring case. Ties go by group order, then name. The first search that needs formula/CAS reads
every entry JSON once (about 0.4 s) and caches the result. An empty text returns the pool unchanged.

**Filters.** A multi-valued argument takes a str or an iterable.
- `category`: an exact browser category or a top-level prefix (`'fluid'`, `'solid'`, `'species'`).
- `phase`: matches if it is in `item.phases`.
- `grade`: exact match. `min_grade`: by the order in `GRADES` =
  `reference > good > estimated > generic > low > unrated (classic) > user`.
- `source`: `'shipped'`, `'user'`, `'classic'`.
- With `text`, the result keeps search ranking; without it, the order is group, then name.

### Browser categories and groups (`entry.classify`)

`category` is the browser category; `library_category` is the value in the JSON. They differ only for
the 53 ht entries flagged `not_a_solid`, which never show as bulk solids:
- 6 gas-layer and 3 liquid-water design values: `category='fluid/generic'`, `phases=['gas'|'liquid']`,
  group "Generic handbook fluids". They hold constants only (rho, cp, kappa; no viscosity). Their
  solid-form models are never offered (`models()` is empty).
- 44 ASHRAE layer/assembly entries (kappa = thickness / R-value): `category='solid/layer'`, group
  "Building layers and assemblies". These are not fluids. They are usable as a solid region with an
  effective conductivity.
- All 53 carry the label and caution `"generic handbook, constant properties"` (`GENERIC_HANDBOOK_LABEL`).
  The layers also carry `LAYER_LABEL`.

Categories (`CATEGORIES`): `fluid/pure, fluid/pseudo-pure, fluid/mixture, fluid/incompressible,
fluid/solution, fluid/humid-air, fluid/generic, solid, solid/layer, species/gas, classic`.
Groups (`GROUPS`, display order): Pure fluids; Mixtures and refrigerant blends; Incompressible
liquids; Solutions (brines, glycols); Humid air; Generic handbook fluids; Solids: metals and alloys;
Solids: cryogenic (NIST) (every NIST-cryogenic solid); Solids: building and insulation (building,
insulation, wood, stone); Solids: other; Building layers and assemblies; Gas species (NASA Glenn);
FoamFlow classic. A user entry goes in the group of its category.
`condensed/` (NASA condensed phases, curated PCM) is not in `index.json`, so it is not in the catalog yet.

### Solver families (`SOLVER_FAMILIES`)

The vocabulary of `foamflow.openfoam.feature_availability.solver_family()`, plus `'solid'`. Rules,
evaluated on usable models only (and precompiled models only with `precompiled_only=True`):

| family | suitable when |
|---|---|
| `incompressible` | a liquid or gas phase (same fraction for solutions) has `rhoConst` + `const` transport |
| `compressible` | a liquid/gas/supercritical phase (same fraction) has an eos, a thermo and a transport model |
| `multiphase` | incompressible or compressible |
| `combustion` | has `gas.janaf` (NASA species, fluids with a cp0 fit, classic gases with janaf) |
| `solid` | solid thermo + solid transport models + density (`constants.rho` or `rhoConst`) |

Humid air has no fitted models (D5: it is built at add time from its (p, T, R) grid). It counts as
suitable for the three fluid families. `precompiled_only` without a family keeps an entry if it is
suitable for at least one family using precompiled models only. The entries it drops are solids
without cp, generic handbook fluids, and the like.

## 3. MaterialEntry

Identity: `id, name, aliases, category, library_category, subcategory, group, phases, labels,
source, source_label, shadows, file, sha256` (sha256 of the JSON bytes; None for classic),
`formula, formula_plain, cas, classic_name` (classic: the yaml key, for the existing classic add path).

Data (each returns a deep copy): `constants, availability, derived, functions` (solid source
functions), `phase_change` (the 7c block or None), `quality, source_info` (the JSON `source`
block; for user entries also `created, modified, origin, imported*`), `note, notes, raw, grid_info`.
- `state(phase, fraction=None)`: the derived default state (rho, cp, mu, kappa, hf, ... at T, p).
- `grade`: `quality.overall`, else 'unrated' (classic) or 'user'. `property_grades`: `{prop: grade}`.
- `cautions`: `quality.cautions` + placement labels.
- `references`: `list[Reference(role, key, entry: BibEntry|None)]`, with `.citation` and `.doi`. A
  key resolves from the entry's own `bib` first (user entries), then the shipped .bib files.
  Comma/semicolon key lists are split. Free text (handbook titles, NASA codes, NIST page URLs) is
  in `reference_notes` (`{role: text}`), never in `references`.
- `bib`: the BibTeX entries stored in a user entry.

Curves:
- `isobars`: `list[IsobarInfo(p, phase, T_range, n, Tsat)]`.
- `isobar(p, phase)`: `{'T','rho','cp','cv','h','s','mu','kappa','a','beta': ndarray}`, NaN where
  unavailable. Raises `LibraryDataError` if there is no such isobar.
- `grid()`: the full grid npz as a dict of arrays: (p, T); (x, T) for solutions; (p, T, R) for humid air.
- `fractions`, `fraction_basis`: for solutions, models exist per concentration x.
- `data_points`: `{name: DataPoints(name, property, T, values, p, unit, source, note)}` (user entries).
- `array(npz, key)`, `npz_keys(npz)`: raw npz access, cached (`allow_pickle=False`; paths outside the
  entry folder are refused). Every file is closed after reading.

### Models

- `models(phase=, category=, form=, fraction=, precompiled_only=, meets_tolerance_only=, include_invalid=False)`
  returns `list[LibraryModel]`. **Invalid models are excluded by default and must never be offered.**
- `model(key)` returns any model, invalid included. Check `.usable`.
- `all_models()` returns `{key: LibraryModel}` including invalid ones, for QA.
- A model is invalid when the JSON says `invalid`, for example R459A
  `liquid.icoTabulatedTransport`, "non-finite values in mu table". It is also marked invalid at load
  time when any of its npz tables is non-finite or missing, and when it is a solid form on a
  generic handbook fluid.
- JSON `null` models (form not available) are absent.

`LibraryModel` attributes:

| attribute | meaning |
|---|---|
| `key` | full key: `'liquid.hPolynomial'`, `'x=0.3.liquid.Andrade'`, `'constIsoSolid'`, `'saturation.Antoine'` |
| `form` | library form name (`'icoTabulatedTransport'`) |
| `v13_name` | the thermoType word (`'icoTabulated'`; `liquidProperties` → `'liquid'`) |
| `category` | `eos`, `thermo`, `transport`, `liquid` (liquidProperties), `saturation`, `surfaceTension` or `mechanical` (solidDisplacement) |
| `phase` | `liquid`, `gas`, `supercritical` or `solid`; None for saturation and surfaceTension |
| `fraction` | the concentration x for solutions, else None |
| `T_range` | (lo, hi), or None for a constant with no stated range. Comes from low/high for top-level 2-D tables |
| `p` | float, (lo, hi) or `'saturation'` |
| `max_rel_err`, `rms_rel_err` | float or None. NASA janaf uses `max_rel_err_cp`. 2-D `rhoTabulated` refs carry no error: None |
| `meets_tolerance` | True, False or None (unknown). The library tolerance is 0.5 % (`DEFAULT_TOLERANCE`) |
| `precompiled` | from the JSON, else the `entry.PRECOMPILED` table. `needs_compiler` = not precompiled |
| `origin`, `notes`, `raw` | |
| `invalid`, `usable` | `invalid` is the reason or None; `usable` = not invalid |
| `property_errors()` | `{'mu': e, 'kappa': e}` for models with several properties |
| `covers(T_lo, T_hi)` | True when `T_range` contains the window |
| `parameter_names()`, `table_refs()` | v13 keywords present; `[(keyword, npz ref dict)]` |

`parameters(resolve_tables=True)` returns exactly the v13 keywords of the form (`entry.PARAMETERS[form]`,
in v13 order, those present):
- scalars and coefficient lists as stored (`rhoCoeffs`/`CpCoeffs`/`muCoeffs` have 8, `C` 5,
  `Andrade` 5, janaf 7 + 7);
- 1-D tables: `Table1D(x, y)`, with `to_pairs()` giving `[[T, v], ...]` and `.finite`;
- 2-D tables: `Table2D(low=(p, T), high=(p, T), values)`, where `values` is m × n with rows = p,
  plus `p_axis`, `T_axis`, `.finite`. `rhoTabulated` returns `{'rho': Table2D}`. `hTabulated`
  returns `hf, sf, hs, Cp, Cv`. `tabulated` returns `mu, kappa`;
- `function1Temperature` and `temperatureDependent` return `{'values': Table1D}`;
- each `liquidProperties` function is `{'type': 'NSRDS5', 'coeffs': {...}, 'T_range', ...}` or
  `{'type': 'table', 'values': Table1D, ...}`;
- `const` returns `mu`, `kappa` and `Pr`. **v13 takes `mu` plus exactly one of `Pr` or `kappa`**:
  the writer chooses one.
- `resolve_tables=False` returns the raw npz ref dicts instead of arrays.

Not decided here, and the writer agents' job: v13 margins for tables (fatal at or over `high`),
energy form, thermoType composition, and the `thermos.csv` gate per combination. Wave B should
check the combination with `materialsBase.validateThermos(...)` before writing.

`best_model(category, phase=None, *, fraction=None, T_window=None, tolerance=None, precompiled_only=False)`
returns a `ModelChoice(model, meets_tolerance, needs_compiler, reason)` or None. This is decision D3:
1. Candidates are the usable models whose T_range covers `T_window`.
2. Among the precompiled models within tolerance, pick the lowest `max_rel_err`.
3. Else pick any model within tolerance (`needs_compiler` = not precompiled). The UI must warn when
   `needs_compiler` is True.
4. Else pick the most accurate candidate, with `meets_tolerance=False`.

`tolerance=None` uses the stored `meets_tolerance` flag. A number compares it against `max_rel_err`.

## 4. User library

`lib = catalog.user_library()` (preferred), or `UserLibrary(root=None, on_change=None, shipped_path=None)`.
One entry is stored as `<root>/<id>.json` plus `<root>/<id>.models.npz` (when it has tables or data
points), in format `foamflow-material/1`. A user entry also stores `phases`, `bib` (self-contained
references), `data_points` (arrays under `data/<name>` in the npz), `note`, `references_unresolved`
and `source.{tool, created, modified, origin}`. Writes are atomic (temporary file, then
`os.replace`). JSON floats must be finite.

| call | effect |
|---|---|
| `ids()`, `exists(id)`, `json_path(id)`, `npz_path(id)` | |
| `load(id)` | `MaterialEntry` with source 'user' (prefer `catalog.load_entry` for bib resolution and the shadow flag) |
| `save_new(spec, *, entry_id=None, overwrite=False)` | returns the saved `MaterialEntry` (all write calls do). The id defaults to `make_id(spec.name)`. An existing id raises `FileExistsError`. An id that differs only in case, or an invalid id, raises `UserLibraryError` |
| `update(id, spec)` | replaces the content and keeps `created` (`KeyError` if the entry is missing) |
| `duplicate(id, *, new_id=None, new_name=None)` | defaults: `unique_id('<id>_copy')`, name "<name> (copy)" |
| `save_copy_of(entry, *, new_id=None, name=, note=, overwrite=, catalog_version=)` | copies ANY entry (shipped, classic, user) into the user library; the default id is a free form of `entry.id` (`classic:` → `classic_`). Invalid models are dropped. `new_id` equal to a shipped id makes it shadow that entry. `source.origin = {source, id, sha256, library_version}` |
| `delete(id)` | removes the JSON and npz (`KeyError` if missing). The UI should confirm first |
| `export(id, dest_dir)` | copies `<id>.json` (+ `<id>.models.npz`) and returns the paths |
| `import_entry(json_path, *, new_id=None, overwrite=False)` | takes a user export or a shipped entry JSON with its npz in the same folder. Checks the schema, the category, finite values, and that every referenced array exists. Rewrites npz references for a new id, copies isobars, and drops the (p, T) `grid`. Refusals raise `UserLibraryError` |
| `unique_id(base)` | a free id (`base`, `base_2`, ...) |

Every write calls `on_change`. With `catalog.user_library()` that is `catalog.refresh()`.

`UserMaterialSpec` fields: `name` (required); `category` (one of `CATEGORIES` except `classic`;
default `fluid/pure`); `phases`; `constants`; `models`; `data_points` (list of `DataPoints`, or dicts
of its fields); `references` (role → key or list); `bib` (key → `BibEntry`, `{'type','fields'}`, or
BibTeX text; or the whole thing as one BibTeX string); `note`; `aliases`; `formula`; `cas`;
`subcategory`; `grade` (default `'user'`); `cautions`; `origin` (dict, free form: for example
`{'case_material': 'water', 'library_id': 'Water', 'library_version': ...}`); `phase_change`.

- `UserMaterialSpec.from_entry(entry, name=None, note=None, catalog_version=None)` prefills a spec
  from an entry, with tables resolved (classic entries map to `solid` or `fluid/pure`).
- `models` maps a model key (see §3) to `{v13 keyword: value, ...}`, plus optional metadata
  `T_range, p, max_rel_err, rms_rel_err, meets_tolerance, precompiled, origin, category, notes,
  order, mu_max_rel_err, kappa_max_rel_err, fit`.
- Values may be numbers, lists, `Table1D` (x strictly increasing, at least 2 points), an (n, 2)
  array, `Table2D`, or liquidProperties function dicts.
- An unknown form, an unknown keyword, a phase prefix that is not a phase, or a non-finite value
  raises `UserLibraryError`, with the message naming the model and keyword.
- `precompiled` defaults from `PRECOMPILED`; `origin` defaults to `'user'`. Given `max_rel_err`,
  `meets_tolerance` is derived from it at 0.5 %.

## 5. Errors

- `LibraryDataError(ValueError)`: malformed entry, missing npz or array, or a missing isobar.
- `UserLibraryError(ValueError)`: a refused save or import. The message is user-facing.
- `KeyError`: an unknown id.
- `FileExistsError`: `save_new` without `overwrite` on an existing id.

## 6. Add to case (06 section 3)

Pure: `foamflow.base.material.library.addcase` (no Qt, no CoreDB).

```python
from foamflow.base.material.library import addcase as A
window = A.OperatingWindow(Tmin, Tmax, p)               # or A.default_window(entry)
spec = A.build_spec(entry, window, phase=None, fraction=None, humidity=None, density=None,
                    context=A.CaseContext(constantOnly=False), catalog_version=catalog.library_version,
                    prefer={'eos': model, 'thermo': model, 'transport': model})
# spec: CaseMaterialSpec(name, phase, mtype 'nonmixture'|'specie', W, density/Cp/mu/kappa: PropertyChoice,
#       Pr, base, origin, warnings, elements, liquid); raises A.LibraryAddError (user-facing message)
```
D3: per property the library models of an allowed form covering the window are ranked as
`best_model` ranks them; the best form whose fit over the window meets 0.5 % is used (`const` and
`polynomial` always as fallbacks); the combination is checked with `validateThermos`. Humid air is
fitted at a relative humidity (D5). `A.form_use(form)` says what a library form becomes: `A.FITTED_USE`,
`A.TABLE_USE` (rhoTabulated, hTabulated, tabulated) or `A.NOT_OFFERED_USE`; every form of `entry.PRECOMPILED`
that is not offered has a reason in `A.NOT_OFFERED_WHY` (PengRobinsonGas, Boussinesq, perfectFluid,
incompressiblePerfectGas, rPolynomial, adiabaticPerfectFluid, icoTabulated set, Andrade/logPolynomial/WLF,
exponentialSolid, tabulatedSolid, saturation, surface tension, ...). A `prefer` model that is not offered adds
a warning to `spec.warnings`; nothing is silently approximated.

Table set: pass one of the three table models in `prefer` (for example `{'eos': entry.model('liquid.rhoTabulated')}`).
`spec.tables` (a `base.material.tabulated.TabulatedThermo`) then holds the 2-D tables, and density, specific
heat and transport are all `table`. `A.table_set(entry, phase, window)` returns `(data, models, values at the
window)` and refuses an incomplete set, a non-fluid, or a window not inside `low <= x < high` of every table
(v13 stops at or over the upper end). The browser default is never a Table set: the user must tick one.
`A.compiler_warnings(spec)` lists the choices that v13 builds with the run-time compiler (icoPolynomial density,
hPolynomial / ePolynomial Cp, polynomial fluid transport); `build_spec` appends them to `spec.warnings`.

Library flags: `entry.NOT_COMPILED_V13` (`AntoineExtended`): `LibraryModel.precompiled` is False and
`LibraryModel.not_in_v13` True for it; the browser shows "not in v13".

Sutherland Pr: a library material never gets the writer's 0.7 fallback. `case_library.applyFit(db, xpath,
prop, result, phase=..., Pr=None)` takes the Prandtl number (computed from the case's cp, mu and kappa when
`Pr` is None and the block is new; otherwise `out.note` asks the user to set it), and the writer refuses a
library material whose stored Pr is missing or not above zero (`ValueError`, "the Sutherland transport needs a
Prandtl number above zero").

CoreDB (caller holds `with coredb.CoreDB() as db:`): `foamflow.coredb.material_library_add`:
`addLibraryMaterial(db, spec, mixtureID=None)`, `addLibrarySpecies(db, [spec], mixtureName)`,
`readOrigin(db, mid)`, `markModified(db, mid)`. Schema v71 element `material/libraryOrigin`
(children `id source version sha256 grade fraction window models references modified`).
UI: `foamflow.view.setup.materials.material_add_case.AddToCaseController` (attached to
`MaterialAddDialog` as `_addToCase`).

## Solid-liquid phase change (PCM plan 5.2-5.5)

The library block is `phaseChange` (05_LIBRARY_FORMAT.md 7c, version 1, unchanged). `phase_change.py` is a view over it:

    from foamflow.base.material.library import phase_change as PC
    sl = PC.solid_liquid(entry)                  # SolidLiquid(Tsolidus, Tliquidus, latentHeatFusion, references, quality, ...) | None
    sl.complete / sl.isothermal / sl.Tmelt
    PC.is_pcm(entry)                             # complete block and a liquid phase (index flag flags.pcm)
    PC.problems(sl, citations_required=False)    # [] = valid; positive numbers, Tliq >= Tsol, L <= 1e7 J/kg
    PC.block_problems(block)                     # QA rule PC2: citation per value, no storage-capacity-sized L
    PC.to_block(sl, previous=block)              # edited values graded 'user', unchanged keep their citation
    PC.reference_defaults(sl, ...) / PC.window_problems(...)   # plan 5.4

    catalog.filter(pcm=True)                     # entries with flags.pcm (shipped: index.json; user: computed)
    addcase.build_spec(entry, window, for_pcm=True)   # liquid phase, window = case Tmin..Tmax; clamps below/above the
                                                      # data with a warning and `origin['window']` note, never extrapolates
    spec.phase_change                            # carried to the case by material_library_add._finish

CoreDB (`foamflow/coredb/material_phase_change.py`, element `phaseChange/solidLiquid` in the material):
`readSolidLiquid(db, mid)`, `writeSolidLiquid(db, mid, sl)`, `removeSolidLiquid`, `graded_for_edit(before, typed)`,
`referenceDefaults(db, mid)` (rhoRef, beta, Tref, CpRef). `case_library.specFromCase` saves the block to My library.
Shipped PCM entries live in `resources/material_library/pcm/` (built by `tools/material_library/extract_pcm.py`).
