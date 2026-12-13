"""Out-of-process worker for the Gmsh region backend.

Run by :mod:`foamflow.services.dynamic_mesh.remesh.backends_gmsh`; never
imported into the FoamFlow process. It has two sub-commands because the two
halves need different Python environments:

``mesh``     needs the ``gmsh`` module (today only the WSL runtime, python3.10,
             has it). Reads a region boundary surface (``.npz``), meshes the
             volume it bounds, writes an MSH 2.2 file with one physical surface
             per patch (patch names intact) and one physical volume.
``publish``  needs FoamMesh importable (the app setting's FoamMesh src folder on ``sys.path``, read
             only). Publishes that MSH through FoamMesh's own publisher
             (``foammesh.core.gmsh.publish.publish`` -> ``FoamPolyMeshWriter``),
             which needs no Gmsh install.

This file imports nothing from FoamFlow and only numpy at module level, so it
runs unchanged in either interpreter. Both sub-commands print one JSON object
as their last stdout line and exit 0 on success, 2 on bad arguments, 3 when
the surface is not a closed manifold, 4 on a meshing/publishing failure.

Surface file (``--surface``), numpy ``.npz``:
    points      (n, 3) float64
    face_nodes  (sum(face_sizes),) int64, point ids of every face, concatenated
    face_sizes  (nFaces,) int64
    face_patch  (nFaces,) int64, index into the ``patches`` list of --meta
    face_size   (nFaces,) float64, target cell size next to each face (metres)
Meta file (``--meta``), JSON: ``{"patches": [{"name": ..., "type": ...}, ...],
"params": {...}}`` with params: algorithm3D, optimize, optimizeNetgen,
optimizers (list of gmsh optimiser names run after generate), sizeFactor,
sizeMaxFactor, splitBoundaryCells, randomFactor3D.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

EXIT_BAD_ARGS = 2
EXIT_NOT_CLOSED = 3
EXIT_FAILED = 4


class SurfaceError(ValueError):
    """The region boundary is not a closed, consistently shared surface."""


# --------------------------------------------------------------------------
# surface preparation (numpy only)
# --------------------------------------------------------------------------

def triangulate(points, face_nodes, face_sizes, face_patch, face_size):
    """Triangulate polygon faces; returns (tris (m,3), tri_patch, tri_size).

    Triangles keep the face's orientation. A quad is split along its shorter
    diagonal; a larger polygon is fanned from its first vertex.
    """
    off = np.concatenate([[0], np.cumsum(face_sizes)]).astype(np.int64)
    tris, tpatch, tsize = [], [], []
    for f in range(len(face_sizes)):
        v = face_nodes[off[f]:off[f + 1]]
        k = len(v)
        if k == 3:
            t = [(v[0], v[1], v[2])]
        elif k == 4:
            d02 = np.linalg.norm(points[v[0]] - points[v[2]])
            d13 = np.linalg.norm(points[v[1]] - points[v[3]])
            if d02 <= d13:
                t = [(v[0], v[1], v[2]), (v[0], v[2], v[3])]
            else:
                t = [(v[0], v[1], v[3]), (v[1], v[2], v[3])]
        else:
            t = [(v[0], v[i], v[i + 1]) for i in range(1, k - 1)]
        tris.extend(t)
        tpatch.extend([face_patch[f]] * len(t))
        tsize.extend([face_size[f]] * len(t))
    return (np.asarray(tris, dtype=np.int64).reshape(-1, 3),
            np.asarray(tpatch, dtype=np.int64), np.asarray(tsize, dtype=np.float64))


def check_closed(tris):
    """Every undirected edge must be used by exactly two triangles, once in each direction."""
    e = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    lo, hi = e.min(axis=1), e.max(axis=1)
    n = int(tris.max()) + 1
    key = lo * n + hi
    _, cnt = np.unique(key, return_counts=True)
    bad = int((cnt != 2).sum())
    if bad:
        raise SurfaceError(f'{bad} edges are not shared by exactly two boundary triangles '
                           f'(surface is open or non-manifold)')
    directed = e[:, 0] * n + e[:, 1]
    if np.unique(directed).size != directed.size:
        raise SurfaceError('boundary triangles are not consistently oriented')


def components(tris, n_points):
    """Connected components of the triangle set (via shared points); returns labels per triangle."""
    parent = np.arange(n_points)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]]]):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    root = np.array([find(a) for a in tris[:, 0]])
    _, label = np.unique(root, return_inverse=True)
    return label


def signed_volume(points, tris):
    a, b, c = points[tris[:, 0]], points[tris[:, 1]], points[tris[:, 2]]
    return float(np.einsum('ij,ij->i', a, np.cross(b, c)).sum() / 6.0)


def group_shells(points, tris, label):
    """Group shells into volumes: returns list of (outer_label, [hole_labels]).

    Shells whose normals point out of the enclosed volume (positive signed
    volume) are outer shells; negative ones are cavities and belong to the
    smallest outer shell whose bounding box contains them.
    """
    n = int(label.max()) + 1
    vol = np.array([signed_volume(points, tris[label == i]) for i in range(n)])
    boxes = []
    for i in range(n):
        p = points[np.unique(tris[label == i])]
        boxes.append((p.min(axis=0), p.max(axis=0)))
    outers = [i for i in range(n) if vol[i] > 0]
    if not outers:
        raise SurfaceError('no shell encloses a positive volume (all normals point inward)')
    groups = {i: [] for i in outers}
    for i in range(n):
        if vol[i] > 0:
            continue
        cand = [o for o in outers
                if np.all(boxes[i][0] >= boxes[o][0] - 1e-12) and np.all(boxes[i][1] <= boxes[o][1] + 1e-12)]
        if not cand:
            raise SurfaceError('a cavity shell lies outside every outer shell')
        groups[min(cand, key=lambda o: vol[o])].append(i)
    return [(o, groups[o]) for o in outers]


# --------------------------------------------------------------------------
# boundary-cell splitting (numpy only)
# --------------------------------------------------------------------------

def boundary_face_counts(tets, tris):
    """Number of boundary triangles on each tet (tets (n,4), tris (m,3) node ids)."""
    base = int(max(tets.max(), tris.max())) + 1
    faces = np.concatenate([tets[:, [1, 2, 3]], tets[:, [0, 2, 3]],
                            tets[:, [0, 1, 3]], tets[:, [0, 1, 2]]])
    faces.sort(axis=1)
    fkey = (faces[:, 0] * base + faces[:, 1]) * base + faces[:, 2]
    t = np.sort(tris, axis=1)
    bkey = (t[:, 0] * base + t[:, 1]) * base + t[:, 2]
    isb = np.isin(fkey, bkey).reshape(4, -1)
    return isb.sum(axis=0)


def split_multi_boundary_tets(tets, tris, coords_of, next_node):
    """Centroid-split every tet that has two or more boundary faces.

    OpenFOAM's checkMesh counts only internal faces when it computes the cell
    determinant, so a cell with two boundary faces has rank <= 2 and is always
    flagged ("Cells with small determinant"). Splitting such a tet at its
    centroid gives four tets with at most one boundary face each, and keeps the
    boundary triangles (hence every patch face) untouched.

    Returns (bad tet indices, new_tets (k,4), new_node_ids (c,), new_coords (c,3)).
    """
    nb = boundary_face_counts(tets, tris)
    bad = np.nonzero(nb >= 2)[0]
    if bad.size == 0:
        return bad, np.zeros((0, 4), dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros((0, 3))
    ids = np.arange(next_node, next_node + bad.size, dtype=np.int64)
    cent = coords_of(tets[bad]).mean(axis=1)
    v = tets[bad]
    new = []
    for k in range(4):
        t = v.copy()
        t[:, k] = ids
        new.append(t)
    return bad, np.concatenate(new), ids, cent


# --------------------------------------------------------------------------
# mesh sub-command (needs gmsh)
# --------------------------------------------------------------------------

def run_mesh(args):
    import gmsh

    meta = json.load(open(args.meta, encoding='utf-8'))
    patches = meta['patches']
    params = dict(meta.get('params') or {})
    data = np.load(args.surface)
    points = np.asarray(data['points'], dtype=np.float64)
    tris, tpatch, tsize = triangulate(points, data['face_nodes'], data['face_sizes'],
                                      data['face_patch'], data['face_size'])
    check_closed(tris)
    label = components(tris, len(points))
    volumes = group_shells(points, tris, label)

    gmsh.initialize()
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.model.add('region')
        used = np.unique(tris)
        node_id = np.zeros(len(points), dtype=np.int64)
        node_id[used] = np.arange(1, used.size + 1)
        tri_nodes = node_id[tris]

        # one discrete surface per (patch, shell); physical group per patch
        surf_of = {}
        tag = 0
        patch_surfaces = {i: [] for i in range(len(patches))}
        shell_surfaces = {}
        for p in range(len(patches)):
            for s in np.unique(label[tpatch == p]):
                tag += 1
                gmsh.model.addDiscreteEntity(2, tag)
                surf_of[(p, int(s))] = tag
                patch_surfaces[p].append(tag)
                shell_surfaces.setdefault(int(s), []).append(tag)
        first = surf_of[next(iter(surf_of))]
        gmsh.model.mesh.addNodes(2, first, list(range(1, used.size + 1)),
                                 points[used].ravel().tolist())
        for (p, s), t in surf_of.items():
            sel = (tpatch == p) & (label == s)
            gmsh.model.mesh.addElementsByType(t, 2, [], tri_nodes[sel].ravel().tolist())
        for p, ts in patch_surfaces.items():
            if ts:
                gmsh.model.addPhysicalGroup(2, ts, p + 1, patches[p]['name'])

        gmsh.model.mesh.createTopology()
        vol_tags = []
        for k, (outer, holes) in enumerate(volumes):
            loops = []
            for shell in [outer] + holes:
                loops.append(gmsh.model.geo.addSurfaceLoop(shell_surfaces[shell]))
            vol_tags.append(gmsh.model.geo.addVolume(loops))
        gmsh.model.geo.synchronize()
        gmsh.model.addPhysicalGroup(3, vol_tags, 1000, params.get('regionName', 'region'))

        size_factor = float(params.get('sizeFactor', 1.0))
        gmsh.option.setNumber('Mesh.MeshSizeFactor', size_factor)
        max_factor = float(params.get('sizeMaxFactor', 0) or 0)
        if max_factor > 0:
            gmsh.option.setNumber('Mesh.MeshSizeMax', max_factor * float(tsize.max()))
        gmsh.option.setNumber('Mesh.Algorithm3D', float(params.get('algorithm3D', 1)))
        gmsh.option.setNumber('Mesh.Optimize', 1.0 if params.get('optimize', True) else 0.0)
        gmsh.option.setNumber('Mesh.OptimizeNetgen', 1.0 if params.get('optimizeNetgen', False) else 0.0)
        if params.get('randomFactor3D'):
            gmsh.option.setNumber('Mesh.RandomFactor3D', float(params['randomFactor3D']))
        t0 = time.time()
        gmsh.model.mesh.generate(3)
        for name in params.get('optimizers') or ():
            gmsh.model.mesh.optimize(str(name))

        n_tets = 0
        n_split = 0
        ntags, ncoord, _ = gmsh.model.mesh.getNodes()
        order = np.argsort(np.asarray(ntags, dtype=np.int64))
        ntags = np.asarray(ntags, dtype=np.int64)[order]
        coord = np.asarray(ncoord, dtype=np.float64).reshape(-1, 3)[order]

        def coords_of(t):
            return coord[np.searchsorted(ntags, t)]

        next_node = int(ntags.max()) + 1
        # boundary triangles in the model's own node numbering (the mesher may
        # renumber the boundary nodes relative to the ids given above)
        model_tris = np.asarray(gmsh.model.mesh.getElementsByType(2)[1], dtype=np.int64).reshape(-1, 3)
        for v in vol_tags:
            for t, tags, nodes in zip(*gmsh.model.mesh.getElements(3, v)):
                if t != 4:
                    continue
                tags = np.asarray(tags, dtype=np.int64)
                nodes = np.asarray(nodes, dtype=np.int64).reshape(-1, 4)
                n_tets += int(tags.size)
                if not params.get('splitBoundaryCells', True):
                    continue
                bad, new_tets, new_ids, new_xyz = split_multi_boundary_tets(
                    nodes, model_tris, coords_of, next_node)
                if bad.size:
                    next_node += int(bad.size)
                    n_split += int(bad.size)
                    gmsh.model.mesh.removeElements(3, v, tags[bad].tolist())
                    gmsh.model.mesh.addNodes(3, v, new_ids.tolist(), new_xyz.ravel().tolist())
                    gmsh.model.mesh.addElementsByType(v, 4, [], new_tets.ravel().tolist())
        if n_tets == 0:
            raise RuntimeError('Gmsh produced no tetrahedra')
        gmsh.option.setNumber('Mesh.MshFileVersion', 2.2)
        gmsh.option.setNumber('Mesh.Binary', 0)
        gmsh.option.setNumber('Mesh.SaveAll', 0)
        gmsh.write(args.out)
        report = {'ok': True, 'seconds': time.time() - t0, 'tets': n_tets, 'split': n_split,
                  'volumes': len(volumes), 'surfaceTriangles': int(len(tris)),
                  'gmsh': gmsh.__version__}
    finally:
        gmsh.finalize()
    return report


# --------------------------------------------------------------------------
# publish sub-command (needs FoamMesh importable; no gmsh)
# --------------------------------------------------------------------------

def default_foammesh_dir(kind: str) -> str:
    """FA-A56-19: FOAMFLOW_FOAMMESH_SRC / _VENDOR, else the FoamFlow app setting (imported only here, so the
    module itself still imports nothing from FoamFlow), else '' when FoamFlow is not importable."""
    env = os.environ.get('FOAMFLOW_FOAMMESH_SRC' if kind == 'src' else 'FOAMFLOW_FOAMMESH_VENDOR')
    if env:
        return env
    try:
        from foamflow.coredb.app_settings import AppSettings
    except Exception:
        return ''
    return AppSettings.getFoamMeshSrc() if kind == 'src' else AppSettings.getFoamMeshVendor()


NO_FOAMMESH_SRC = ('the FoamMesh source folder is not set: name it in the app settings (FoamMesh source '
                   'folder) or set FOAMFLOW_FOAMMESH_SRC')


def run_publish(args):
    src = default_foammesh_dir('src') if args.foammesh_src is None else args.foammesh_src
    vendor = default_foammesh_dir('vendor') if args.foammesh_vendor is None else args.foammesh_vendor
    if not src:                                  # HO3 G10: no fixed-drive default; the person or the run names it
        raise RuntimeError(NO_FOAMMESH_SRC)
    sys.path[:0] = [p for p in (src, vendor) if p]
    from foammesh.core.gmsh import publish

    cats = json.load(open(args.categories, encoding='utf-8')) if args.categories else {}
    t0 = time.time()
    rep = publish.publish(args.msh, args.out, categories=cats, source_fingerprint='foamflow-remesh')
    d = rep.to_dict()
    d.pop('export', None)
    return {'ok': True, 'seconds': time.time() - t0, 'report': d}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('mesh')
    m.add_argument('--surface', required=True)
    m.add_argument('--meta', required=True)
    m.add_argument('--out', required=True)
    p = sub.add_parser('publish')
    p.add_argument('--msh', required=True)
    p.add_argument('--out', required=True, help='polyMesh directory to create (must not exist)')
    p.add_argument('--categories', default='', help='JSON {patch name: wall|patch|symmetry|...}')
    p.add_argument('--foammesh-src', default=None, help='default: the app setting (FA-A56-19)')
    p.add_argument('--foammesh-vendor', default=None, help='default: the app setting (FA-A56-19)')
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return EXIT_BAD_ARGS
    try:
        report = run_mesh(args) if args.cmd == 'mesh' else run_publish(args)
    except SurfaceError as exc:
        print(json.dumps({'ok': False, 'error': 'surface', 'message': str(exc)}))
        return EXIT_NOT_CLOSED
    except Exception as exc:                       # noqa: BLE001 - reported to the caller as JSON
        print(json.dumps({'ok': False, 'error': type(exc).__name__, 'message': str(exc)[:2000]}))
        return EXIT_FAILED
    print(json.dumps(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
