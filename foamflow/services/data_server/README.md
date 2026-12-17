# FoamFlow data server (R11.14 stage A2.3)

The window process never runs a VTK reader `Update()`. VTK's Python wrapper keeps the GIL for the whole
`Update()`, so a read in the window, even on a worker thread, freezes the window (3.8 M cells: 9-13 s).
Mesh and result reads run in a separate process, the data server. The window gets copies of the datasets
back through shared memory.

Plan: the R11.14 fix plan (2026-12-14), "Lane A, part 2 (A2)", design items 1-4, 7, 8.

## Process and start

- Started by the window with `subprocess` (never `multiprocessing` spawn: that re-imports `foamflow.main`,
  3 s and 417 MB):
  `python -m foamflow.services.data_server` (entry `__main__.py` -> `server.main()`).
- Light entry module: the import chain of the server never reaches PySide6, shiboken6, qasync or
  `foamflow.main`. `tests/test_ff1115a_data_server.py` guards it, before and after a read.
- One server per window. It stays warm between requests and owns the VTK readers
  (`vtkPOpenFOAMReader`, STDThread backend, parallel processor reading).
- No Python observer on any reader or filter in the server (FF-1114a). No progress from the server's own Python.
- The server's stdout is the protocol pipe. Stray prints and VTK messages go to stderr, which the window
  writes to its log. VTK error text of a read comes back in the answer (`warnings`).

## Pipe protocol

- Frames on the child's stdin (window -> server) and stdout (server -> window): 4-byte little-endian length,
  then a pickled `dict`. Pickle crosses only between the window and the server it started.
- The window reads the pipe on a daemon thread that blocks in `read()` (the GIL is free while it waits).
  Each message wakes the window's event loop with `loop.call_soon_threadsafe`. No poll timer for answers.
- Every request has an integer `id`. Every answer carries the same `id`.

### Request kinds (window -> server)

| kind | fields | answer |
|---|---|---|
| `hello` | - | `result`: `pid`, `vtk` version, `python` |
| `open` | `case`, `foamFile`, `source` (`SERIAL` / `DECOMPOSED`), `refresh` | `result`: `times`, `patches`, `cellArrays`, `pointArrays`, `label64` (reader information only, no `Update()`) |
| `read_time` | `case`, `foamFile`, `source`, `time` (float), `refresh` (bool), `tensors` (registered symmTensor names), `memoryLimit` (optional, tests) | `plan`, then `dataset` (the whole reader output: mesh + all fields of that time, as `OpenFOAMReader.readResolved` gave it), or `error` |
| `mesh` | `case`, `foamFile`, `source`, `internalOnly` (bool), `time` (default 0) | `plan`, then `dataset`: mesh blocks only, no fields, no cell-to-point (what `updateMeshOnly` and `readInternalMeshesNow` read) |
| `boundary` | `case`, `regions`, `layout` (`reconstructed` / `decomposed`) | `dataset`: one polydata per patch from FoamFlow's own `boundary_reader` (no VTK reader), or `error` with the refusal reason |
| `estimate` | `case`, `source` | `result`: the memory estimate (below) without reading |
| `release` | `case` (or none: all) | `result`: the readers of the case are dropped and their memory freed |
| `ack` | `blocks` (names) | none. The server unlinks those shared-memory blocks |
| `status` | - | `result`: loaded module names that matter for the guard, pending blocks, working set |
| `shutdown` | - | the server exits |

Cancel and soft cancel are not messages: the server cannot read its pipe while `Update()` runs.

- **Soft cancel** (`DataServerClient.softCancel(requestId)`, or cancelling the awaiting task): the window stops
  waiting at once. The read finishes in the server. Its answer is dropped: the blocks are acknowledged
  without a copy. The server keeps its warm reader, so the next request of the same case is quick.
- **Cancel** (`DataServerClient.cancel()` / `forceStop()`): the window kills the server process (8 ms) and
  starts a new one (about 0.2 s). Every pending request fails with `DataServerKilled`. Everything the server
  held is gone; the next read reads again. Used at project open and for "Force stop".

### Answer kinds (server -> window)

| kind | fields |
|---|---|
| `result` | `id`, `value` (small, picklable) |
| `plan` | `id`, `phase` (`read`, `mesh`), `files`, `bytes`: the files the read will touch and their total size (progress) |
| `dataset` | `id`, `tree` (descriptor below), `blocks` (shared-memory names), `warnings` (VTK error text), `seconds` |
| `error` | `id`, `type` (`TimeUnavailable`, `TimeMismatch`, `MemoryRefused`, `Unsupported`, `ReadError`), `message`, `details` |

## Dataset hand-back (shared memory, copy, acknowledge)

- The server packs every array of the output into shared-memory blocks (`multiprocessing.shared_memory`,
  `track=False`). Arrays are packed back to back, 64-byte aligned. A block is closed at about 64 MB so a large
  dataset comes in several blocks.
- `tree` describes the composite structure: a node is
  `{'type': 'multiblock', 'children': [(name or None, node), ...]}`,
  `{'type': 'unstructured' | 'polydata', 'points': ref, 'cells': ..., 'pointData': [...], 'cellData': [...],
  'fieldData': [...]}` or `None`. An array `ref` is `(block, offset, dtype, shape)` plus the VTK array name.
  Unstructured grids carry `types`, `offsets`, `connectivity` and, when they hold polyhedra, the polyhedron
  face locations and faces. Polydata carry `verts`, `lines`, `polys`, `strips`.
- The window **copies** every array out of the block (on a worker thread: numpy releases the GIL while it
  copies), closes the block and sends `ack`. Only then does the server unlink it. VTK objects are built from
  the window's own numpy copies, one leaf at a time with the event loop running between leaves. No VTK array
  ever points into shared memory (no-copy views crash the window when the block goes: V1 Q4).
- A block the window cannot attach (the server died before the window copied it) is a lost answer:
  the request fails with `DataServerCrashed`, never an error dialog of its own.
- A block whose answer was soft-cancelled is acknowledged without a copy.
- After a kill the window unlinks the blocks it was told about (Linux keeps them in /dev/shm otherwise;
  Windows frees them with the last handle).

## Progress

- Before each read the server sends `plan`: the number and total size of the files the read will touch
  (polyMesh members and the time folder, in every processor folder for a decomposed read).
- The window polls the server process's OS I/O counters (`psutil.Process(pid).io_counters().read_bytes`) on a
  100 ms timer while a planned read runs, and reports
  `progress(requestId, phase, fraction, elapsed, cpuSeconds)` to its listeners
  (`DataServerClient.addProgressListener`). `fraction` = bytes read since the plan / planned bytes, clamped
  to 0..0.99, and 1.0 when the answer arrives.
- During the mesh build the fraction stands still (about 0.3 s per million cells per folder); `elapsed` and
  `cpuSeconds` keep moving, so the window always shows activity.

## Liveness and crash restart

- Liveness comes from the OS: process alive (`Popen.poll()`), CPU time and I/O counters. Never from
  "the server answered in time": it cannot answer while it reads, and a time-out would kill healthy servers.
- The pipe thread sees end-of-file when the server dies. Pending requests fail with `DataServerCrashed`, the
  blocks of the dead server are unlinked, and the next request starts a new server. A crash never takes the
  window down.

## Memory check (before every read)

- Estimated from the `owner` and `faces` headers of every region and processor folder (`note` line: points,
  cells, faces, internal faces; `arch` line: label size), without reading the mesh.
- Polyhedral share is judged from faces per cell: a hex mesh has about 3 faces per cell; a mesh with more is
  counted as snappyHexMesh-like.
- Budget per million cells (GB), from V1 Q3 and V2: working set peak 0.4 (one folder) / 0.5 (processor folders)
  for hex-like meshes, 1.0 / 1.2 with polyhedra; commit 0.9 hex-like, 2.0 with polyhedra; plus the copy the
  window keeps (0.3 per million cells) as long as volume blocks come back to the window (until A2.4).
- Refused when the peak working set exceeds free RAM, or the commit exceeds the free commit (RAM + page file).
  `GetActualMemorySize()` is never used (wrong by orders of magnitude with cell-to-point on).
- A refusal is an `error` of type `MemoryRefused` with the numbers in `details`
  (`cells`, `needGB`, `freeGB`, `commitGB`, `freeCommitGB`) and the offers: boundary only (`boundary`
  request: FoamFlow's own reader) or fewer fields.
- Label size: a `label=64` header turns on `Use64BitLabels`. Label-32 meshes above about 178 M hex cells do
  not exist in v13 (its labels stop first).

## Window side

`foamflow.services.data_server.client.DataServerClient` (asyncio, no Qt import):

- `DataServerClient.instance()`: the window's one client; `start()`, `stop()`, `active()`.
- `await readTime(case, foamFile, source, time, refresh, tensors)` -> `vtkMultiBlockDataSet` (copy).
- `await readMesh(case, foamFile, source, internalOnly)` -> `vtkMultiBlockDataSet`.
- `await readBoundary(case, regions, layout)` -> `{region: {patch: vtkPolyData}}`.
- `await estimate(case, source)` -> dict.
- `softCancel(requestId)`, `cancel()` / `forceStop()`, `addProgressListener(fn)`, `liveness()`.

Call sites that use it (A2.3): `base/render/time_cache.readTime` (every Results read, project open,
time change, prefetch) and the Setup mesh reads of `PolyMeshLoader` (`_getVtkMesh`, the cell read of a
boundary-first open). When the client is not started (unit tests, headless tools) they read in the process
as before.

## For A2.5 and A2.4

- A2.5 receives datasets from the window side only: `vtkMultiBlockDataSet` / `vtkPolyData` objects that the
  client built from its own copies. They are ordinary VTK objects; A2.5 may draw them block by block.
- A2.4 (filters in the server) adds request kinds next to `read_time` (plane, iso, clip, report) that answer
  with `dataset` (polydata) or `result` (numbers), through the same pack, copy and acknowledge path
  (`shm_codec.pack` / `shm_codec.unpack`).
