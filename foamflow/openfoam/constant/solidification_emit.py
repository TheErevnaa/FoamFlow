# -*- coding: utf-8 -*-
"""Writer side of the dedicated solidification & melting entries (plan s4, s7).

* ``append_dedicated_models`` adds one ``V13RegistryFvModel`` per enabled entry of a region to
  the fvModels list (same writer, same dictionary shape as a YAML entry).
* ``SolidificationAlphaField`` writes the stored fraction ``<model>:alpha1`` in the start-time
  directory, consistent with the initial temperature, so v13 never falls back to its
  default 0 (all solid) without the user saying so.
* On a restart (existing controlDict ``startFrom latestTime``, later time directories present) the
  stored fraction is also written into that latest time directory when the file is missing there,
  from that time's own ``T``; if ``T`` is not there either, generation is refused with a clear
  message (``restart_alpha_errors``). It is never left missing.
* ``solidificationMeltingError`` is the generation gate (``CaseGenerator._validate``).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from foamflow_core.openfoam.dictionary.dictionary_file import DataClass, DictionaryFile

from foamflow.base.solidification import emission
from foamflow.base.solidification.entry import (
    MODEL_KIND, alpha1_field_name, alpha1_file_name, equilibrium_fraction, initial_fraction, resolve)
from foamflow.base.solidification.gates import buoyancy_decision
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)


def append_dedicated_models(models, db, rname) -> None:
    """Append the enabled dedicated entries of region ``rname`` (``''`` = single region)."""
    from foamflow.base.fv_models.fv_model import V13RegistryFvModel
    from foamflow.coredb.solidification_db import SolidificationDB, region_facts
    entries = [e for e in SolidificationDB.entries_in_region(rname or '', db) if e.enabled]
    if not entries:
        return
    facts = region_facts(db, rname or '')
    for e in entries:
        res = resolve(e, facts.material)
        params = emission.model_params(e, facts, res, buoyancy_decision(e, facts, res))
        models.append(V13RegistryFvModel(kind=MODEL_KIND, entry_name=e.name, params=params))


class SolidificationAlphaField(DictionaryFile):
    """``<start>/[region/]<model>:alpha1`` (the file name carries U+F03A on Windows)."""

    def __init__(self, entry, startTime: str = '0', fromTemperatureOf=None):
        self._entry = entry
        self._fromT = fromTemperatureOf     # Path of that time's T file (restart), else None
        super().__init__(FileSystem.caseRoot(), self.boundaryLocation(entry.region or '', startTime),
                         alpha1_field_name(entry.name), DataClass.CLASS_VOL_SCALAR_FIELD)

    def fullPath(self, processorNo=None) -> Path:
        processorDir = '' if processorNo is None else f'processor{processorNo}'
        return (self._casePath / processorDir / self._header['location']
                / alpha1_file_name(self._entry.name))

    def build(self):
        if self._data is not None:
            return self
        from foamflow.coredb import coredb
        from foamflow.coredb.solidification_db import region_facts
        db = coredb.CoreDB()
        facts = region_facts(db, self._entry.region or '')
        res = resolve(self._entry, facts.material)
        if self._fromT is not None:
            internal = fraction_internal_field(self._entry, res, read_scalar_internal_field(self._fromT))
        else:
            internal = f'uniform {initial_fraction(self._entry, res, facts.T_initial):g}'
        self._data = {
            'dimensions': '[0 0 0 0 0 0 0]',
            'internalField': internal,
            'boundaryField': {
                '#includeEtc': '"caseDicts/setConstraintTypes"',
                '".*"': {'type': 'zeroGradient'},
            },
        }
        return self

    def _write(self, processorNo=None):
        # the header 'object' keeps the colon (v13 reads it from the file name, not the header)
        super()._write(processorNo)


def alpha_files(db):
    """File objects for every enabled entry of the case."""
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    from foamflow.coredb.solidification_db import SolidificationDB
    start = RunCalculationDB.getStartTime(db)
    enabled = [e for e in SolidificationDB.entries(db) if e.enabled]
    files = [SolidificationAlphaField(e, start) for e in enabled]
    for t in restart_times(db):
        for e in enabled:
            tfile = _field_path(e, t, 'T')
            if not _alpha_path(e, t).exists() and tfile.is_file():
                files.append(SolidificationAlphaField(e, t, fromTemperatureOf=tfile))
    return files


def solidificationMeltingError(db) -> str:
    """Blocking problems of the dedicated entries and the YAML/dedicated mix, as one message ('' = none)."""
    from foamflow.coredb.solidification_db import SolidificationDB
    try:
        found = SolidificationDB.generation_report(db)
    except Exception as ex:      # a half-configured case is reported by the page; never crash generation
        logger.debug('solidification generation check failed', exc_info=True)
        return ''
    from foamflow.openfoam.generation_report import GenerationReport
    for w in found.warnings:
        GenerationReport.current().warn(w)
    return '\n'.join(list(found.errors) + restart_alpha_errors(db))


# --------------------------------------------------------------------------- restart
def _time_dir(t: str, region: str) -> Path:
    return FileSystem.caseRoot() / t / (region or '')


def _field_path(entry, t: str, name: str) -> Path:
    return _time_dir(t, entry.region) / name


def _alpha_path(entry, t: str) -> Path:
    return _time_dir(t, entry.region) / alpha1_file_name(entry.name)


def restart_times(db) -> list:
    """Later time directories the run starts from besides the GUI start time.

    Generation writes controlDict ``startFrom startTime``, but a case whose existing controlDict says
    ``startFrom latestTime`` starts from its latest time directory; that time needs the fraction too.
    """
    from foamflow.coredb.run_calculation_db import RunCalculationDB
    root = FileSystem.caseRoot()
    try:
        text = (root / 'system' / 'controlDict').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    if not re.search(r'^\s*startFrom\s+latestTime\s*;', text, re.M):
        return []
    try:
        latest = FileSystem.latestTime(root)
        if float(latest) == float(RunCalculationDB.getStartTime(db)):
            return []
    except (ValueError, TypeError, OSError):
        return []
    return [latest]


_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'


def read_scalar_internal_field(path: Path):
    """``internalField`` of a scalar field: a float (uniform) or a list of floats.

    FF-1114v: the file is ASCII or v13 binary as its own header says (a restart starts from a solver
    result time, written binary when the run's data format is binary); the nonuniform list is read
    through ``particle_io.readFoamList`` (binary-safe, label 32 / scalar 64 when no ``arch`` entry)."""
    from foamflow.base.render.particle_io import ParticleFormatError, parseHeader, readFoamBytes, readFoamList
    path = Path(path)
    raw = readFoamBytes(path)
    _hdr, end = parseHeader(raw)
    body = raw[end:]
    m = re.search(rb'internalField\s+uniform\s+(' + _NUM.encode() + rb')\s*;', body)
    if m:
        return float(m.group(1))
    if not re.search(rb'internalField\s+nonuniform\s+List<scalar>', body):
        raise ValueError(f'{path.name}: no readable scalar internalField')
    try:
        return readFoamList(path, 1, 'f', raw=raw).tolist()
    except (ParticleFormatError, ValueError, IndexError) as ex:
        raise ValueError(f'{path.parent.name}/{path.name}: {ex}') from None


def fraction_internal_field(entry, res, T) -> str:
    """The ``internalField`` of ``<model>:alpha1`` that is in equilibrium with temperature ``T``."""
    if res.Tsol is None or res.Tliq is None:
        raise ValueError('Tsol / Tliq are not defined')
    w = entry.numericalMushyHalfWidth or 0.0
    lo, hi, a1e = res.Tsol - w, res.Tliq + w, entry.alpha1e or 0.0
    if isinstance(T, (int, float)):
        return f'uniform {equilibrium_fraction(T, lo, hi, a1e):g}'
    vals = [equilibrium_fraction(t, lo, hi, a1e) for t in T]
    return f'nonuniform List<scalar> {len(vals)}\n(\n' + '\n'.join(f'{v:.10g}' for v in vals) + '\n)'


def restart_alpha_errors(db) -> list:
    """Messages for entries whose fraction cannot be given at a restart time (empty = fine)."""
    from foamflow.coredb.solidification_db import SolidificationDB, region_facts
    out = []
    for t in restart_times(db):
        for e in (x for x in SolidificationDB.entries(db) if x.enabled):
            if _alpha_path(e, t).exists():
                continue
            where = f"time directory '{t}'" + (f" of region '{e.region}'" if e.region else '')
            tfile = _field_path(e, t, 'T')
            if not tfile.is_file():
                out.append(f"Solidification entry '{e.name}': the case restarts from {where}, which has neither "
                           f"'{alpha1_file_name(e.name)}' nor a temperature field T to derive it from. Add T there, "
                           'or start from the start time.')
                continue
            try:
                res = resolve(e, region_facts(db, e.region or '').material)
                fraction_internal_field(e, res, read_scalar_internal_field(tfile))
            except (ValueError, OSError) as ex:
                out.append(f"Solidification entry '{e.name}': cannot derive the melt fraction at {where} "
                           f"from T: {ex}")
    return out
