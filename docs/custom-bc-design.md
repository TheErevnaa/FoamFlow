# FoamFlow — Custom Boundary Conditions: Design & Plan

**Status:** Draft for review · **Branch:** `foamflow-v1` · No code — design only.

This document specifies a proper, usable custom-boundary-condition (BC) system for
FoamFlow, written from the **user's perspective** first and the architecture
second. It builds on the audit of the v13 catalog (`bc_database_v13.yaml`, 116
patch-field entries), the existing hardcoded boundary-type picker, and the
existing hidden per-field override store.

---

## 1. The problem, in one sentence

Today a "custom BC" is a **hidden, per-(boundary, field) raw-dictionary override**
that silently replaces what the standard dialog shows at case-generation time — so
the GUI can display one thing while OpenFOAM receives another, and the feature is
undiscoverable. We want custom BCs to be **explicit, discoverable, validated, and
visible**, selectable per field exactly where the user already chooses a field's
behavior.

## 2. Design principles (the non-negotiables)

1. **Single source of truth = the field.** OpenFOAM's truth is the per-field
   patch entry in `0/`. The GUI's per-field selection must be authoritative.
   Nothing may silently override it.
2. **WYSIWYG.** The user can always see the exact dictionary that will be written.
3. **Prevent invalid cases at design time.** Invalid options are greyed out with a
   reason, not discovered as a solver crash.
4. **Curate the common, expose the rest.** Friendly parameter forms for the
   high-value BCs; raw dictionary as an honest escape hatch for the long tail.
5. **Respect OpenFOAM's actual structure** (geometry vs field BC; constraint types
   lock fields) — see §4.
6. **Don't regress the happy path.** "Pick Velocity Inlet and go" must stay as fast
   as it is today.

---

## 3. The three layers (refined)

| Layer | What it is | Lives where | Lifetime |
|-------|-----------|-------------|----------|
| **A — Geometry / constraint type** | `patch`, `wall`, `symmetry`, `symmetryPlane`, `empty`, `wedge`, `cyclic`, `cyclicAMI`, `processor` | Boundary-level, in Change Type | **Live** boundary attribute |
| **B — Field BC** | Per-field patch-field type + parameters (e.g. `p → totalPressure(p0=…)`) | Inside the boundary editor, per field | **Live**, authoritative |
| **C — Preset** | A named bundle that *stamps* a geometry + a set of field BCs | Change Type (built-in + user) | **One-shot** (apply and forget) |

**Key relationships**
- **Constraint geometry locks fields.** Choosing `empty`/`wedge`/`cyclic`/
  `symmetry`/… auto-fills and disables every field selector (OpenFOAM requires the
  matching constraint type on all fields). Plain `patch`/`wall` leave Layer B free.
- **Presets are macros, not storage.** A preset = "set geometry + stamp these field
  BCs." It introduces no new persisted primitive; after it stamps, Layer B is the
  truth. This is what prevents the dual-source-of-truth footgun.
- **Today's "boundary types" are already presets.** Velocity Inlet / Pressure Outlet
  / Wall become *built-in* presets in this system. If the preset format can't
  re-express them, it isn't finished.

---

## 4. Field-BC validity is multi-dimensional

A patch-field type is offered for a field only when it passes **all** filters:

- **Field applicability** — `totalPressure` is p-only, `swirlInletVelocity` is
  U-only, `epsilonWallFunction` is epsilon-only, `codedFixedValue` is any-scalar/vector.
- **Physics** — `p` vs `p_rgh`; T BCs require energy on; k/ε/ω/nut/nuTilda existence
  depends on the turbulence model; alpha/contactAngle require multiphase.
- **Geometry / role** — wall functions only on `wall`; inlet/outlet BCs only on
  `patch`; constraint types only on constraint geometry.

This is why the catalog must carry **metadata** (§7), and it is the core value of
going data-driven: **runtime solver errors become design-time greyed-out options
with an explanation.**

---

## 5. User experience

### 5.1 The per-field BC selector (the heart of it)
Each field row in a boundary editor shows: **`[ Field ]  [ BC type ▾ ]  [ params… ]  [ⓘ source badge]`**

The **BC type** dropdown is grouped into tiers so users aren't dumped into 116 options:

```
p ▾
 ── Standard ───────────────
   Constant (zeroGradient / fixedValue)   ← today's curated profiles
   Spatial distribution
 ── v13 Catalog (valid here) ───────────
   totalPressure
   prghTotalPressure
   plenumPressure …                        ← filtered by field × physics × geometry
 ── Expert ─────────────────
   Custom (raw dictionary)…
```

- Selecting a **Standard** profile → today's curated inputs (unchanged).
- Selecting a **Catalog** type with a curated form → an inline **parameter form**
  (labelled, with units + tooltips). Without one → falls through to raw dictionary.
- Selecting **Custom (raw dictionary)** → inline syntax-highlighted editor (reuse the
  existing one), scoped to this single field.

Invalid-for-this-context types are not silently absent — they can be shown disabled
with a hover reason ("requires energy model", "wall patches only"), so users learn
*why*.

### 5.2 Live dictionary preview (trust)
A collapsible **"OpenFOAM preview"** pane shows the exact `0/<field>` patch entry that
will be written for the current selection, updating live. This is the WYSIWYG
guarantee and reuses the existing dict-preview infrastructure. Users can copy it.

### 5.3 Boundary field-coverage panel (kills the hidden-override footgun)
At the top of each boundary editor, a compact table:

| Field | BC type | Source |
|------|---------|--------|
| U | fixedValue | preset: Velocity Inlet |
| p | **totalPressure** | **custom** |
| T | fixedValue | default |
| k | turbulentIntensityKineticEnergyInlet | preset |

So the user sees, at a glance, **every** active field, its type, and where it came
from (default / preset / custom). No silent surprises.

### 5.4 Validation, in tiers
1. **Syntax** — dictionary parses.
2. **Type/catalog** — patch-field type exists in v13 and is valid for this field.
3. **Applicability** — passes physics/geometry/role filters (§4).
4. **Cross-field consistency** — e.g. turbulence trio consistent; constraint types
   uniform across fields.
5. **Pre-launch lint** — a final whole-case pass (the existing pre-launch lint hook)
   catches anything before Run.

Levels 1–4 run live in the editor (inline ✓ / ⚠ / ✖ with messages). Raw-dictionary
fields are clearly badged "expert — you own correctness," but still get levels 1–3.

### 5.5 Presets — management & reuse
- **Apply:** presets appear in Change Type beside built-ins, grouped *Built-in* /
  *My presets*, physics-gated (hidden when inapplicable). Applying **stamps** the
  boundary (§3) and the user can then tweak any field.
- **Create:** "**Save as preset…**" on a configured boundary captures its geometry +
  field BCs into a named, per-project preset. Prompts for which fields to include and
  a default-fill policy for fields it omits.
- **Manage:** list / rename / edit / delete user presets; built-ins are read-only but
  "Duplicate to edit."
- **Share:** import/export presets as JSON so teams can share recipes. Import
  re-validates against the current case's physics.

### 5.6 Safety, feedback, recovery
- **Reset to default** and **Undo/redo** per field.
- A **"Custom" badge** on boundaries in the list that carry any custom/expert field,
  so they're visible without opening them.
- Changing geometry to a constraint type warns that it will overwrite field BCs.
- Clear, themed status colors (reuse the theming tokens) for ✓/⚠/✖.

---

## 6. User journeys (acceptance scenarios)

1. **Standard, fast path (unchanged):** Change Type → Velocity Inlet → fill U/p →
   done. No new friction.
2. **One special field:** open outlet → `p` row → choose `totalPressure` → fill `p0`
   (or pick *Custom* and type the dict) → see live preview → ✓ → save. It shows as
   `p: totalPressure (custom)` in the coverage panel.
3. **Recurring recipe:** configure a wave boundary (U=`waveVelocity`,
   alpha=`waveAlpha`, p_rgh=`waveSurfacePressure`) → **Save as preset "Wave inlet"** →
   later apply it on another patch from Change Type.
4. **Expert:** set any field to raw dictionary, or open the all-fields expert editor;
   everything still previews and lint-checks.
5. **Constraint:** set geometry to `cyclic` → field rows lock to the cyclic
   constraint automatically, with an explanation.

---

## 7. Catalog metadata (the data foundation)

Enrich each of the 116 `bc_database_v13.yaml` entries with:

- `name`, `applicableFields` (e.g. `[U]`, `[p, p_rgh]`, `[any-scalar]`)
- `role`: `inlet | outlet | wall | constraint | generic`
- `requires`: `{ compressible?, energy?, multiphase?, turbulenceModels?: [...] }`
- `geometry`: which Layer-A types it's valid on
- `params`: ordered schema `{ key, label, type, units, default, required }` for the
  curated form (absent ⇒ raw-dictionary only)
- `template`: the dictionary skeleton the generator emits
- `help`: one-line description + doc link

This catalog becomes the **single source of BC truth** for filtering, validation, and
preview — consolidating knowledge currently scattered across the hand-written
`openfoam/boundary_conditions/*.py` generators (which can stay for curated BCs).

**Preset format** (per-project, e.g. in CoreDB or a sidecar): `name`, `geometry`,
`fields: { field: {type, params|dict} }`, `requires` (physics gate), `defaultFill`
policy, `builtin: true|false`.

---

## 8. Phased delivery (each phase independently shippable)

| Phase | Deliverable | User-visible? | Risk |
|------|-------------|---------------|------|
| **0. Catalog metadata** | Enrich the 116 entries (§7) | No | Low (pure data) |
| **1. Per-field Custom selector** | Tiered dropdown + raw-dict + live preview + validation levels 1–3, backed by the existing override store | **Yes — this is the original ask** | Med (touches field widgets) |
| **2. Field-coverage panel** | Per-boundary source/type table (§5.3) | Yes | Low |
| **3. Built-in types → data-driven presets** | Re-express Velocity Inlet/Wall/etc. as presets; dogfood format | No (parity) | Med |
| **4. User presets** | Save-as / apply (stamp) / manage, in Change Type | Yes | Med |
| **5. Curated param forms** | Friendly forms for high-value BCs (totalPressure, externalTemperature, swirlInletVelocity, wall functions) | Yes | Med |
| **6. Preset import/export + cross-field validation** | JSON share; consistency checks (§5.4 lvl 4) | Yes | Med |

**Sequencing logic:** Phase 1 alone delivers what you originally wanted and removes
the silent-override footgun. Phases 2 and 5 are pure UX upgrades on top. Phases 3–4
add the preset layer without disturbing 1–2. Nothing downstream blocks Phase 1.

---

## 9. Migration & backward compatibility

- Existing hidden `(bcid, field)` overrides → on project load, surface them as
  explicit **Custom** selections on those fields (so meaning is preserved but now
  visible). One-time migration.
- Existing `BoundaryType.*` values → map to the corresponding **built-in preset**
  (Phase 3). Until Phase 3, the current picker stays as-is.
- The override store can remain the backing storage for raw-dict fields — Phase 1
  just makes the selection explicit instead of hidden.

---

## 10. Risks & open decisions

**Risks**
- **Breadth in Phase 1** — many field widgets gain the tiered selector. Mitigate by
  starting with p, U, T and extending.
- **Param-form scope creep** — resist auto-generating forms for all 116; curate
  (§2.4). Raw dict is the safety valve.
- **Constraint coupling** — must be enforced or invalid cases result (§3).
- **Catalog accuracy** — wrong metadata → wrong greying. Treat the catalog as a
  reviewed asset; validate against the v13 solver-module help where possible.

**Open decisions (need your call)**
1. **Expert all-fields editor:** retire it once per-field Custom exists, or keep it as
   a power-user "edit all fields at once" view backed by the same store?
2. **Preset scope:** per-project only (recommended to start) vs a global cross-project
   library?
3. **Disabled-with-reason vs hidden:** show invalid catalog types greyed with a
   tooltip (more learnable) or hide them entirely (cleaner)? Recommend
   greyed-with-reason for power users, hidden for "Standard" tier.
4. **Curated form coverage:** which BCs get friendly forms in Phase 5 (propose the
   ~8 highest-traffic: totalPressure, prghTotalPressure, externalTemperature,
   swirlInletVelocity, flowRateInletVelocity, the wall functions, codedFixedValue)?

---

## 11. Definition of "usable" (success criteria)

- A user can set a non-standard BC on a single field **without leaving** the boundary
  editor, and **see** the resulting dictionary before saving.
- The boundary editor always shows **every active field**, its BC type, and its source.
- Selecting an invalid option is **impossible or explained**, not a solver crash.
- A recurring multi-field recipe can be **saved once and reused** from Change Type.
- An expert can drop to **raw dictionary** for anything, with validation still helping.
- Nothing the GUI displays disagrees with what OpenFOAM receives.
