# foamflow.volume_ops: volume operations (R11.14 stage A2.4)

Every filter and number that runs on the volume (the internal mesh) moves out of the window. The window
asks for a result; the result is computed where the volume is. Today that is the VTK worker thread of the
window process (local mode). After A2.3's data server merges it is the server process (server mode).
VTK keeps the GIL for a whole `Update()`, so only server mode removes the stall. Local mode lets every
package move its code now, with the same behaviour as before.

Sub-plan: the lane A2.4 sub-plan (section 2, "The shape every package uses").

## The contract

- A compute function has one shape: `fn(view: VolumeView, params: dict) -> Result`.
- It registers itself: `@volume_op('scaffold.plane')` (`registry.py`). Kinds are `area.name`.
- The registry finds the functions by importing every public module of this package
  (`registry.discover()`). There is no shared list file. Each package adds its own module
  (P2 `scaffold_ops.py`, P3 `flow_ops.py`, P4 `locate_ops.py`, P5 `number_ops.py`). Two packages never edit
  one file. Core modules (`registry`, `ref`, `view`, `result`, `client`, `rules`) hold no operations.
- `params` is plain data: numbers, strings, bytes, lists, tuples, dicts with string keys, numeric numpy arrays.
  No VTK object, no scaffold object, no Qt, no CoreDB. `client.checkParams` refuses anything else
  (`ParamsNotPlain`).
- `Result` (`result.py`) is one of `polydata`, `image`, `numbers` (a dict), `blocks` (name -> polydata) or
  `file` (a path). `reason` says why a result is empty on purpose; `info` carries small extras.
- The window calls `await volume_ops.request(kind, params, ref)`. `ref` is a `VolumeRef`; `refOf(x)` finds it
  from a graphic (`graphic.volumeRef`), from `graphic.internalMesh` once it is a ref, or from a block that
  `readGraphicMesh` tagged (field-data array `foamflow.volume_ops.ref`, so `getDataSet(mBlock)` can find it).
- Code already on the VTK worker, tests and the server use `requestBlocking(kind, params, ref)`.

## VolumeRef (`ref.py`)

Plain data, picklable, no VTK object inside: `case`, `time`, `region`, `source` (`SERIAL` one folder,
`DECOMPOSED` processor folders), `generation` (the time cache's), `key`, and `meta`: bounds, cell and point
counts, polyhedra count, cell-type census, cell and point field names (with component counts), number of
pieces, and the field ranges asked so far.

- `GetBounds()`, `GetNumberOfCells()`, `GetNumberOfPoints()` answer from `meta`. `graphic_view.py`,
  `time_toolbar.py` and `scene_tools.py` need no edit.
- Any other VTK-style call (`GetCellData`, `GetPoints`, `FindCell`, ...) raises `VolumeRefError`, which names
  the request to use. It is a `TypeError`, not an `AttributeError`, so `getattr(ref, name, None)` and
  `hasattr` do not hide a window site that still expects a grid.
- A ref is always truthy (`graphic.internalMesh or data` keeps it).

## VolumeView (`view.py`)

What a function sees: `internal(region)` (the merged internal mesh), `pieces(region)` (the `internalMesh`
leaves as read), `patch(name, region)`, `patches(region)`, `zone(name, region)`, `pointField(name, region)`,
`layout` (`'reconstructed'` / `'decomposed'`), `cellTypes`, `hasPolyhedra`, `range(field, component, points)`.
`LocalVolumeView` implements it over a block held in this process; the server builds the same view over its
own block. Caches (merged mesh per region, point fields, ranges, census) live in the view and go with
`volume.release`.

## Modes (`client.py`)

### Which mode

- `MODE = 'local'` at import. `client.serverStarted(loop)` (main.py, once the data server started) sets
  `MODE = 'server'`, binds the loop for worker requests and calls `flow_ops.bindLoop`; `serverStopped()`
  goes back to local. With `FOAMFLOW_DATA_SERVER=0` the server never starts, so the mode stays local.
  Unit tests stay local unless they call `serverStarted` or monkeypatch `MODE`.
- Code that asks "may I take a block here?" uses `client.isRemote(ref)` / `client.canBlock(ref)`, not `MODE`.
- Routing is per ref, not global. A ref whose volume the data server holds (`isRemote(ref)`) always goes to
  the server. A ref held in this process (`hold`: the Setup mesh, an injected test block, `volumeOf` on a
  grid) always runs here, on the VTK worker. `MODE` only decides where a NEW case-time volume is held
  (`holdTime`, and `holdAsync` with a case and a numeric time): in the server when `serverActive()`
  (`MODE == 'server'` and the window started the data server), else here (old behaviour: unit tests,
  headless tools, `FOAMFLOW_DATA_SERVER=0`).
- `ENFORCE` (below) is turned on last, by the coordinator, once every lane is in.

### Calling a request: four rules

1. **GUI thread (a coroutine on the window loop):** `await request(kind, params, ref, progress=None,
   latest=None)`. Never block the loop. Cancelling the awaiting task is a soft cancel (below).
2. **VTK worker or any other thread:** `requestBlocking(kind, params, ref, progress=None, latest=None)`.
   A local ref runs inline on this thread. A remote ref is sent through the bound window loop
   (`asyncio.run_coroutine_threadsafe`) and this thread waits for the answer. On the loop thread with a
   remote ref it raises `RuntimeError` (it would dead-lock the loop): await `request` there instead.
3. **The loop is bound once at app start:** `main._startDataServer` calls `client.serverStarted(loop)`. That
   calls `client.bindLoop(loop)` and, when `foamflow.volume_ops.flow_ops` exists, `flow_ops.bindLoop(loop)`.
   `flow_ops._serverFromWorker` may simply call `client.requestBlocking` (same behaviour). A test that
   drives server mode from a worker calls `client.bindLoop(loop)` itself.
4. **Inside the server** an op never calls `request`. An op is a plain function of its `VolumeView`; one op
   that needs another calls `registry.lookup(kind)(view, params)`.

### Getting a ref

- `ref = await holdTime(case, timeValue, region='', source=SERIAL, generation=0, refresh=False, timeName=None,
  coordinates=None, boundary=False)`: the ref of
  one case time. Server mode: one `read_time` frame with `keep` and `noBlock`; no dataset crosses. If the
  server already holds that case, time, source and generation it answers at once (no second `Update()`).
  Local mode: `time_cache.readTime` + `hold`. A `region` other than `''` gives a region ref (`volume.region`
  on the server: the region's sub-block, its own caches, the region's metadata).
  - Counted: every `holdTime` (and every `adoptRead`) is one holder of its key; `release(ref)` drops one and
    the volume goes with the last. A caller asking for the graphic's own case/time gets the same ref, and its
    release never drops the graphic's volume.
  - `coordinates=<name or True>` (True: the solver name of COORDINATE): the server adds the coordinate vector
    (point and cell array, as `addCoordinateVector`) to the held read, once; other holders only see the
    extra array.
  - `boundary=True` returns `(block, ref)`: the boundary-only blocks of the read, tagged with `ref`
    (`readTimeKeep(keep boundaryOnly)` + `adoptRead`).
- `holdAsync(case, time, block, merged, region=, source=, generation=)` (what `readGraphicMesh` calls):
  server mode, with a case and a numeric time -> `holdTime(...)` (the block passed in is not sent);
  otherwise a local hold, as before.
- `adoptRead(block, refState)` is for `time_cache` (lane a23x). A `read_time` sent with `keep` answers the
  dataset (the whole read, or boundary only with `keep['boundaryOnly']`) AND the server's ref state:
  `block, warnings, refState = await DataServerClient.readTimeKeep(case, foamFile, source, time, refresh=,
  tensors=, timeName=, keep={'generation': g, 'boundaryOnly': bool})`, then
  `ref = volume_ops.client.adoptRead(block, refState)`. It tags the block (`refOf(block)` finds the ref,
  also on shallow copies) and records the ref, so a later `holdTime` of that time reuses it.
- `refOf(obj)`: a ref, a graphic (`volumeRef`, or `internalMesh` when it is a ref) or a tagged block; local
  or remote.
- `_case_volume.volumeAt(case, time, region)` works in both modes (server mode: `holdTime`).

### Release

- `release(ref)` (or `release()` for all). Local: the view's caches AND the op state (`view._opState`:
  prepared sections, selections) go. Remote: a `volume.release` frame (fire and forget); the server drops
  the view, its caches and its op state. Releasing a time ref also drops its region refs.
- The server keeps at most `serving.MAX_READS` (4) case-time reads and `serving.MAX_READ_CELLS` cells (the
  newest read always stays), least recently used out. A request on an
  evicted ref that came from `holdTime` / `adoptRead` is held again once, transparently (the same `ref`
  object gets the new key). Other refs raise `VolumeReleased`.

### Results across the pipe (`serving.answer` / `serving.resultFromAnswer`)

Every `Result` kind crosses: `numbers` (plain data; numpy arrays included), `polydata`, `image`
(`vtkImageData`), `blocks` (name -> polydata OR `vtkUnstructuredGrid`, e.g. `selection.cells`) and `file`.
VTK objects anywhere in the value (top level, in a `blocks` dict, or nested in a `numbers` dict or list)
are lifted into one shared-memory dataset (pack, copy, acknowledge; `shm_codec` carries polydata,
unstructured grids with polyhedra, image data and multiblocks) and put back in place in the window. A value
with no VTK object goes as one plain `result` frame. VTK objects are never pickled. `info` must be plain.

### Progress and soft cancel (`foamflow.volume_ops.job`)

- Inside an op: `j = job.current()`; `j.progress(fraction, text='')` (0..1; at most 10 frames a second);
  `j.checkpoint()` raises `job.OpCancelled` when the request was cancelled or superseded; `j.cancelled`
  (bool); `j.watch(*algorithms)`: at the first checkpoint after a cancel, `AbortExecuteOn()` on each.
  Call `checkpoint()` between steps (the times of a series, pieces, seeds, frames). A single VTK `Update()`
  cannot be stopped from outside: VTK keeps the GIL for the whole call, and FF-1114a forbids a Python
  observer on a filter (it may fire on SMP pool threads). Long work must therefore be split into steps.
- Window: `request(..., progress=fn)` calls `fn(fraction, text)` on the loop thread for each progress frame
  (server) or each `job.progress` (local mode, through `call_soon_threadsafe`).
  `DataServerClient.addProgressListener` listeners see them too, with phase `'volume'`.
- Soft cancel: cancel the task awaiting `request` (or `DataServerClient.softCancel(rid)`). The window stops
  waiting at once; a `soft_cancel` frame tells the server; the op stops at its next checkpoint and its
  answer is dropped. Local mode: the same flag, seen by `checkpoint()` on the worker.
- `latest='<group>'` ("latest wins", e.g. `'section.cut:<handle>'`): when the server takes a request off its
  queue and a newer request of the same group is already queued, the older one is answered `Superseded`
  without running. In the window it raises `client.Superseded` (catch it; it is not a `CancelledError`).

### Server side (`serving.py`; hooks in `services/data_server/server.py`)

- `do_volume(rid, message)` -> `serving.handle`. Frame fields: `op`, `params`, `ref` (plain state), and
  optional `latest`.
- `do_read_time` with `keep` (`generation`, `boundaryOnly`, `noBlock`): holds the read (`serving.keepRead`:
  a leaf-level shallow copy, so the warm reader's next time does not change it) and answers the dataset with
  the ref state as `warnings[0] = {'volume_ref': state}`; with `noBlock`, a `result` `{'volume_ref': state}`.
- Every `read_time` is held (also without `keep`); a time held already answers without a second `Update()`
  unless `refresh`.
- Inside an op (server process only): `serving.readOnce(case, timeValue, source, region='', coordinates=None)`
  reads one time with the warm reader and returns this call's own copy; `serving.viewOnce(case, timeValue,
  source, region='', generation=None)` wraps it in a `LocalVolumeView`. Neither holds the read nor evicts a
  held one; a missing time raises `TimeUnavailable` / `TimeMismatch`. Ops find case and source on
  `view.ref.case` / `view.ref.source`.
- The server reads its pipe on its own thread. `ack` and `soft_cancel` are handled there at once (also
  while an op runs Python between its steps); every other frame queues for the main thread.

### Report and enforce phase

- `ENFORCE = False` (report phase): `readGraphicMesh` keeps `graphic.internalMesh` the merged grid and
  `graphic.polyMesh` the whole block, and adds `graphic.volumeRef`. `ENFORCE = True`:
  `graphic.internalMesh` IS the `VolumeRef` and `graphic.polyMesh` holds only boundary polydata
  (`graphic.boundaryOnly`). The guard test turns with the same switch.

## Request kinds of P1 (`meta_ops.py`)

| kind | params | result |
|---|---|---|
| `volume.meta` | - | numbers: bounds, counts, `cellTypes`, `nPolyhedra`, `contourFilter`, fields, `layout` |
| `field.range` | `field`, `component` (None / `'magnitude'` / int), `points` | numbers: `min`, `max` (NaN when absent); `pointSource` with `points` |
| `boundary.patches` | `region`, `names` (optional) | blocks: patch name -> polydata (server mode: A2.3's `boundary`) |
| `volume.release` | - | numbers: `released`; the ref is no longer held |

## Rules (`rules.py`, sub-plan section 4)

- `mergePieces`: the merged internal mesh, as `collectInternalMesh` builds it (one rule:
  `foamflow_core.openfoam.polymesh.mergeInternalLeaves`). Points are not merged.
- Point-field rule: `pointFieldArray(grid, name, layout)` uses the reader's point array when there is one;
  when the reader made none (A2.3: one-folder reads), one `vtkCellDataToPointData` on that field only.
  Compute functions ask `view.pointField(name)` for exactly the fields they use and never run cell-to-point
  on a volume themselves.
- Outer-surface rule (FF-1115p): `outerSurface(datasets)`: each piece's surface, then every face two pieces
  share is dropped (key: the sorted coordinates of its points). Cost grows with the surface. The outer
  surface of the whole mesh is the patch blocks, never this filter.
- Iso choice (fault 14, FF-1115n): `contourFilterFor(census)`: `vtkContour3DLinearGrid` only when every cell of
  the held grid is a linear 3D cell (tet, voxel, hex, wedge, pyramid); otherwise `vtkContourFilter`.
- Range answer (fault 15, FF-1115o): `isoAnswer(values, range)` is empty at once for a constant field or values
  outside the range; `isoClipAnswer(lower, upper, range)` is `'empty'`, `'all'` (the outer surface, no
  threshold) or `'run'`.
- `arrayRange` / `fieldRange`: NaN-aware numpy ranges (`component`: None, `'magnitude'`, an index).

## Imports

No module here imports PySide6, shiboken6, qasync or `foamflow.main`, at import or at `discover()`.
`tests/test_r1114_a24_volume_ops_contract.py` checks it in a fresh interpreter. Window-side helpers that
need Qt stay outside this package.

## Guard

`tests/test_r1114_a24_no_volume_filter_in_window.py` scans the product code (AST: calls, not comments) for
volume filters and own volume reads in the window. Report phase: every site must be in a file a package
owns (still to move) or in the allowed list (surfaces, screen side, A2.3's read path); a new file fails.
The list of remaining sites is written to `_logs/r1114_a24_window_sites.log`. Enforce phase: no site may
remain in a package file.
