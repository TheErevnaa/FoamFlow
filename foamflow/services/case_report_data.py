#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-29: read-only extraction for the case report document.

Everything here READS: the CoreDB through a ``CoreDBReader``-shaped object
(``getRegions`` / ``getElements`` / ``getValue`` only) and the case folder
through plain file reads.  Nothing is written, no transaction is opened.

The result is a plain ``ReportDocument`` (title block + sections made of
paragraphs, tables, preformatted text and images) that the writers in
``foamflow.view.results.reports.case_report`` turn into PDF, DOCX and Markdown.
Case-file reading lives here, not in the view, so the results-view facade guard
(tests/test_gfx_w3b_facade_guard.py) stays at its baseline.
"""
from __future__ import annotations

import logging
import datetime
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from foamflow.base import field_files

# (group, [(key, title, description)]) -- mirrors RSEC in the layout mockup.
RSEC = [
    ('Case', [('case', 'Case and folders', 'Case path, solver application, OpenFOAM v13 environment, FoamFlow version, date; the folder tree 0/, constant/, system/, postProcessing/, images/ with file counts and sizes')]),
    ('Mesh', [('mesh', 'Mesh and quality', 'Cells, faces, points, each patch with its face count, bounding box, and the full checkMesh table with OK / warning / failed')]),
    ('Physics', [
        ('models', 'Models', 'Solver type, time, turbulence model and coefficients, energy, gravity, multiphase, species'),
        ('materials', 'Materials', 'Every material and its properties, with units'),
        ('zones', 'Cell zone conditions', 'Zones, porous media, MRF, sources, fixed values'),
        ('bc', 'Boundary conditions', 'One table, patch × field: the type and value of U, p, k, ω … on every patch, and coupled interfaces'),
        ('ref', 'Reference values', 'U∞, p∞, ρ, area and length used by every coefficient')]),
    ('Numerics', [
        ('schemes', 'Discretisation (fvSchemes)', 'ddt, grad, every div term, laplacian, interpolation, snGrad, wallDist'),
        ('solution', 'Solvers (fvSolution)', 'Per field: solver, smoother or preconditioner, tolerance, relTol; PIMPLE/SIMPLE controls; relaxation factors'),
        ('run', 'Run controls (controlDict)', 'Start, end, Δt, adjustable time step, max Courant, write control and format'),
        ('parallel', 'Parallel', 'Decomposition method, processors, environment'),
        ('init', 'Initialisation', 'Initial values and setFields regions'),
        ('fo', 'Monitors and function objects', 'Each function object, its fields, patches and write settings')]),
    ('Results', [
        ('conv', 'Convergence', 'Residual chart, final residuals, iterations, wall-clock time, Courant number'),
        ('results', 'Results summary', 'Report-definition values (Cd mean, Cl amplitude, Strouhal) and every monitor at the last time'),
        ('media', 'Images and plots', 'The images and plots ticked in Images, with captions')]),
    ('Appendix', [('dicts', 'Generated files, verbatim', 'The exact dictionaries FoamFlow wrote (as in Preview Generated Files)')]),
]
SECTION_KEYS = [k for _g, its in RSEC for k, _t, _d in its]
SECTION_TITLES = {k: t for _g, its in RSEC for k, t, _d in its}
SECTION_GROUP = {k: g for g, its in RSEC for k, _t, _d in its}
SETUP_ONLY = [k for k in SECTION_KEYS if SECTION_GROUP[k] not in ('Results',)]

IMAGE_EXTS = ('.png', '.jpg', '.jpeg')
_MAX_DICT_BYTES = 2_000_000
_MAX_APPENDIX_CHARS = 60_000


@dataclass
class Table:
    headers: list
    rows: list


@dataclass
class ImageRef:
    caption: str
    path: str
    data: bytes = b''       # RG-127: a chart drawn for the report, held in memory (no file)


@dataclass
class Block:
    """One content block: kind in {'p', 'table', 'pre', 'image'}."""
    kind: str
    text: str = ''
    table: Table | None = None
    image: ImageRef | None = None


@dataclass
class ReportSection:
    key: str
    group: str
    title: str
    blocks: list = field(default_factory=list)


@dataclass
class ReportDocument:
    title: str
    subtitle: str
    notes: str
    sections: list = field(default_factory=list)

    def images(self):
        return [b.image for s in self.sections for b in s.blocks if b.kind == 'image']


# ---------------------------------------------------------------- helpers

def defaultCaseDir():
    """The open case's folder (None when no case is open)."""
    try:
        from foamflow.openfoam.file_system import FileSystem
        root = FileSystem.caseRoot()
        return Path(root) if root else None
    except Exception:
        return None


def _local(tag):
    return str(tag).split('}')[-1]


def flattenElement(element, prefix='', depth=0, limit=400):
    """Leaf ``(path, text)`` pairs of a CoreDB subtree, empties skipped."""
    out = []
    if depth > 8:
        return out
    children = [c for c in element if isinstance(c.tag, str)]
    if not children:
        text = (element.text or '').strip()
        if text:
            out.append((prefix, text))
        return out
    for child in children:
        name = _local(child.tag)
        out.extend(flattenElement(child, f'{prefix}/{name}' if prefix else name, depth + 1, limit))
        if len(out) >= limit:
            break
    return out[:limit]


def _value(reader, xpath, default=''):
    try:
        return str(reader.getValue(xpath))
    except Exception:
        return default


# ------------------------------------------------- OpenFOAM dictionary reader

_TOKEN = re.compile(r'"[^"]*"|[{};]|[^\s{};"]+')


def _strip_comments(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def parseFoamDict(text):
    """Tolerant parse of an OpenFOAM dictionary into nested dicts.

    A leaf is stored as a string; a sub-dictionary as a dict.  Anything that is
    not understood is skipped rather than raised: a report must not die on a
    file it only reads.
    """
    # drop the header banner (FoamFile block stays: it is part of the file)
    tokens = _TOKEN.findall(_strip_comments(text))
    pos = 0

    def block(top):
        nonlocal pos
        result = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == '}':
                pos += 1
                if not top:
                    return result
                continue
            if tok == ';':
                pos += 1
                continue
            pos += 1
            if pos < len(tokens) and tokens[pos] == '{':
                pos += 1
                result[tok.strip('"')] = block(False)
                continue
            vals = []
            while pos < len(tokens) and tokens[pos] not in (';', '}'):
                if tokens[pos] == '{':      # "key a b {": treat as a dict named by the key
                    break
                vals.append(tokens[pos])
                pos += 1
            if pos < len(tokens) and tokens[pos] == ';':
                pos += 1
            result[tok.strip('"')] = ' '.join(vals)
        return result

    try:
        return block(True)
    except Exception:
        return {}


def flattenDict(d, prefix=''):
    rows = []
    for k, v in d.items():
        key = f'{prefix}.{k}' if prefix else k
        if isinstance(v, dict):
            rows.extend(flattenDict(v, key))
        else:
            rows.append((key, v))
    return rows


def _read_text(path, limit=_MAX_DICT_BYTES):
    if not path.is_file():   # FF-0809: path.gz, as v13's IFstream reads it
        return field_files.readText(path, limit)
    try:
        if path.stat().st_size > limit:
            return None
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None


def _read_dict(case, rel):
    text = _read_text(case / rel)
    if text is None:
        return None
    return parseFoamDict(text)


def _dict_table(rows, headers=('Setting', 'Value')):
    return Table(list(headers), [[k, v] for k, v in rows])


# ------------------------------------------------------------ case folders

def _folder_summary(case):
    rows = []
    try:
        entries = sorted(os.scandir(case), key=lambda e: e.name)
    except OSError:
        return rows
    for e in entries:
        if not e.is_dir():
            continue
        n = size = 0
        for dirpath, _dirs, files in os.walk(e.path):
            for f in files:
                n += 1
                try:
                    size += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
        rows.append([e.name + '/', str(n), f'{size / 1024:.1f} KiB'])
    return rows


def discoverImages(case):
    """Images the case already holds under images/ (PNG/JPEG), name order."""
    out = []
    folder = Path(case) / 'images'
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if n.lower().endswith(IMAGE_EXTS):
            out.append(ImageRef(Path(n).stem, str(folder / n)))
    return out


# ---------------------------------------------------------------- the build

def _poly_counts(case):
    counts = {}
    text = _read_text(case / 'constant' / 'polyMesh' / 'owner', 4096) or ''
    head = text
    if not head:
        try:
            head = field_files.readHead(case / 'constant' / 'polyMesh' / 'owner', 4096).decode('latin-1')
        except (OSError, EOFError):
            head = ''
    m = re.search(r'nPoints:\s*(\d+)\s+nCells:\s*(\d+)\s+nFaces:\s*(\d+)', head)
    if m:
        counts = {'Points': m.group(1), 'Cells': m.group(2), 'Faces': m.group(3)}
    return counts


def _patches(case):
    text = _read_text(case / 'constant' / 'polyMesh' / 'boundary')
    out = []
    if not text:
        return out
    for name, body in re.findall(r'(\w+)\s*\{([^}]*)\}', _strip_comments(text)):
        if name == 'FoamFile':
            continue
        d = parseFoamDict(body)
        out.append([name, d.get('type', ''), d.get('nFaces', '')])
    return out


def build(case_dir, reader, *, title='Case report', author='', organisation='',
          notes='', sections=None, images=None, now=None, resultsRows=None):
    """Assemble a ``ReportDocument``.  READ-ONLY.

    ``reader``: a CoreDBReader (or anything with getRegions/getElements/getValue).
    ``images``: list of ``ImageRef``; None means the case's own ``images/`` folder.
    ``resultsRows``: callable -> (headers, rows) for the Results summary's
    report-definition table; None means WP-F's ``quantity_compute.caseReportRows``
    (the definitions ticked "Include in the case report" with their last value).
    """
    case = Path(case_dir) if case_dir else None
    wanted = list(SECTION_KEYS if sections is None else sections)
    now = now or datetime.datetime.now()
    byline = ' · '.join(x for x in (author, organisation, now.strftime('%d %B %Y'), f'FoamFlow {_say().version()}', 'OpenFOAM v13') if x)
    doc = ReportDocument(title, byline, notes)
    if images is None:
        images = discoverImages(case) if case else []

    def regions():
        try:
            return list(reader.getRegions())
        except Exception:
            return []

    def dictfile(rel):
        return _read_dict(case, rel) if case else None

    for group, items in RSEC:
        for key, stitle, _desc in items:
            if key not in wanted:
                continue
            sec = ReportSection(key, group, stitle)
            B = sec.blocks
            if key == 'case':
                app = ''
                cd = dictfile('system/controlDict')
                if cd:
                    app = cd.get('application', '') or cd.get('solver', '')
                B.append(Block('table', table=Table(['Item', 'Value'], [
                    ['Case folder', str(case) if case else '(no case open)'],
                    ['Solver', app or '(not set)'],
                    ['Environment', 'OpenFOAM v13'],
                    ['Date', now.strftime('%Y-%m-%d')]])))
                if case:
                    B.append(Block('table', table=Table(['Folder', 'Files', 'Size'], _say().folderRows(_folder_summary(case)))))
            elif key == 'mesh':
                counts = _poly_counts(case) if case else {}
                patches = _patches(case) if case else []
                if counts:
                    B.append(Block('table', table=Table(list(counts), [list(counts.values())])))
                if patches:
                    B.append(Block('table', table=Table(['Patch', 'Type', 'Faces'], patches)))
                if not counts and not patches:
                    B.append(Block('p', 'No mesh is present in the case.'))
                log = _read_text(case / 'log.checkMesh') if case else None
                if log:
                    tail = [ln for ln in log.splitlines() if re.search(r'(Mesh OK|Failed|Max |cells:|faces:|points:)', ln)]
                    if tail:
                        B.append(Block('pre', '\n'.join(tail[:40])))
            elif key == 'models':
                rows = _say().modelRows(case, reader, dictfile)   # RG-126: the models in use, in words
                B.append(Block('table', table=Table(['Model', 'Setting'], rows)) if rows else Block('p', 'No model settings.'))
            elif key == 'materials':
                rows = _say().materialRows(reader)
                B.append(Block('table', table=Table(['Material', 'Property', 'Value'], rows)) if rows else Block('p', 'No materials.'))
            elif key == 'zones':
                rows = _say().zoneRows(reader)
                B.append(Block('table', table=Table(['Zone', 'Setting', 'Value'], rows)) if rows else Block('p', 'No cell zones.'))
            elif key == 'bc':
                B.extend(_bc_blocks(case, reader, regions()))
            elif key == 'ref':
                rows = _say().referenceRows(reader)
                B.append(Block('table', table=Table(['Reference value', 'Value'], rows)) if rows else Block('p', 'No reference values.'))
                note = unitsNote()
                if note:
                    B.append(Block('p', note))
            elif key in ('schemes', 'solution', 'run'):
                rel = {'schemes': 'system/fvSchemes', 'solution': 'system/fvSolution',
                       'run': 'system/controlDict'}[key]
                d = dictfile(rel)
                if d:
                    d.pop('FoamFile', None)
                    B.append(Block('table', table=_dict_table(flattenDict(d))))
                else:
                    B.append(Block('p', f'{rel} has not been written.'))
                    rows = _say().runRows(reader) if key == 'run' else []
                    if rows:
                        B.append(Block('table', table=Table(['Run condition', 'Value'], rows)))
            elif key == 'parallel':
                d = dictfile('system/decomposeParDict')
                rows = flattenDict(d) if d else []
                B.append(Block('table', table=_dict_table(rows)) if rows else Block('p', 'Serial run (no decomposeParDict).'))
            elif key == 'init':
                rows = _say().initialRows(reader)
                B.append(Block('table', table=Table(['Initial value', 'Value'], rows)) if rows else Block('p', 'Default initialisation.'))
            elif key == 'fo':
                rows = _say().monitorRows(reader)
                B.append(Block('table', table=Table(['Monitor', 'Type', 'Quantity', 'On', 'Written'], rows)) if rows else Block('p', 'No monitors.'))
            elif key == 'conv':
                B.extend(_convergenceBlocks(case))   # RG-127: the residuals the run wrote, not a log of one fixed name
            elif key == 'results':
                headers, defRows = _results_rows(resultsRows)
                if defRows:
                    B.append(Block('table', table=Table(list(headers), defRows)))
                    note = unitsNote()
                    if note:
                        B.append(Block('p', note + ' Each last value carries the unit it was computed in.'))
                rows = _say().monitorResultRows(case, reader)     # RG-127: results, not run settings
                if rows:
                    B.append(Block('table', table=Table(['Monitor', 'Quantity', 'Last value', 'At time'], rows)))
                if not defRows and not rows:
                    B.append(Block('p', 'No results recorded.'))
            elif key == 'media':
                if images:
                    for im in images:
                        B.append(Block('image', text=im.caption, image=im))
                else:
                    B.append(Block('p', 'No images selected.'))
            elif key == 'dicts':
                if case:
                    for rel in ('system/controlDict', 'system/fvSchemes', 'system/fvSolution',
                                'system/decomposeParDict'):
                        text = _read_text(case / rel)
                        if text is not None:
                            B.append(Block('p', rel))
                            B.append(Block('pre', text[:_MAX_APPENDIX_CHARS]))
                if not B:
                    B.append(Block('p', 'No generated files.'))
            doc.sections.append(sec)
    return doc


def unitsNote() -> str:
    """GH U-2: how pressure-type values are shown on this case ('' when its
    pressure is not kinematic or no project is open)."""
    try:
        from foamflow.base.units import field_units
        return field_units.unitsNote()
    except Exception:   # noqa: BLE001 - the report is built without the note
        logging.getLogger(__name__).debug('units note not built', exc_info=True)
        return ''


def _results_rows(provider):
    """(headers, rows) of the report-definition values; ([], []) when unavailable."""
    if provider is None:
        try:
            from foamflow.view.results.reports.quantity_compute import caseReportRows as provider
        except Exception:
            return [], []
    try:
        headers, rows = provider()
    except Exception:
        return [], []
    return list(headers or []), [[str(c) for c in r] for r in (rows or [])]


def _bc_blocks(case, reader, regions):
    blocks = []
    if case:
        fields = {}
        zero = case / '0'
        names = sorted(field_files.fieldNames(zero))   # FF-0809: U or U.gz, once each
        for n in names:
            d = _read_dict(case, f'0/{n}')
            bf = d.get('boundaryField') if d else None
            if isinstance(bf, dict):
                fields[n] = {p: (v.get('type', '') if isinstance(v, dict) else v) for p, v in bf.items()}
        if fields:
            patches = []
            for f in fields.values():
                for p in f:
                    if p not in patches:
                        patches.append(p)
            names_ = list(fields)
            blocks.append(Block('table', table=Table(
                ['Patch'] + names_, [[p] + [fields[f].get(p, '') for f in names_] for p in patches])))
            return blocks
    rows = []
    for r in regions:
        try:
            for el in reader.getElements(f'/regions/region[name="{r}"]/boundaryConditions/boundaryCondition'):
                nm = el.find('{*}name')
                pt = el.find('{*}physicalType')
                rows.append([r, nm.text if nm is not None else '', pt.text if pt is not None else ''])
        except Exception:
            logging.getLogger(__name__).debug('_bc_blocks: ignored', exc_info=True)
    blocks.append(Block('table', table=Table(['Region', 'Patch', 'Type'], rows)) if rows
                  else Block('p', 'No boundary conditions.'))
    return blocks


# ------------------------------------------------- output path and images (WP-E)

DEFAULT_NAME = '{case}_report_{date}'
REPORTS_FOLDER = 'reports'
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def expandName(pattern, case_dir=None, now=None):
    """Expand ``{case}`` (the case folder's name) and ``{date}`` (YYYY-MM-DD)
    in a report file name; characters a file name cannot hold become ``_``."""
    now = now or datetime.datetime.now()
    case = Path(case_dir).name if case_dir else 'case'
    text = (str(pattern or '').strip() or DEFAULT_NAME)
    text = text.replace('{case}', case).replace('{date}', now.strftime('%Y-%m-%d'))
    return _UNSAFE.sub('_', text).strip(' .') or 'case_report'


def defaultReportFolder(case_dir=None):
    """``<case>/reports`` (the mockup's default); the home folder with no case open."""
    return Path(case_dir) / REPORTS_FOLDER if case_dir else Path.home()


def imagesFromItems(items):
    """Turn Images-page items (``.name``/``.path``) into ``ImageRef``s.

    Returns ``(refs, unsaved)``: ``unsaved`` names the ticked items that have
    no saved image file yet (a live graphic or plot must be exported from
    Images first; the report embeds files, it does not re-render)."""
    refs, unsaved = [], []
    for it in items or ():
        name = str(getattr(it, 'name', '') or getattr(it, 'caption', '') or '')
        path = getattr(it, 'path', None)
        if path and Path(path).is_file() and str(path).lower().endswith(IMAGE_EXTS):
            refs.append(ImageRef(name or Path(path).stem, str(path)))
        else:
            unsaved.append(name or '?')
    return refs, unsaved


def _say():
    """RG-126, RG-127: the rows of the report in plain words (``case_report_sections``)."""
    from foamflow.services import case_report_sections
    return case_report_sections


def _convergenceBlocks(case) -> list:
    """The residual chart, first and last residual of every equation, last time and clock time."""
    say = _say()
    data = say.residuals(case)
    if not data:
        return [Block('p', 'The case has written no residuals yet.')]
    blocks = []
    text = say.runTimeText(case)
    if text:
        blocks.append(Block('p', text))
    chart = say.residualChart(data)
    if chart:
        image = ImageRef('Residuals', '', chart)
        blocks.append(Block('image', text=image.caption, image=image))
    rows = say.residualRows(data)
    headers = ['Equation', 'First residual', 'Last residual', 'After the last solve', 'Solver iterations']
    keep = [i for i in range(5) if i < 3 or any(r[i] for r in rows)]
    blocks.append(Block('table', table=Table([headers[i] for i in keep], [[r[i] for i in keep] for r in rows])))
    return blocks
