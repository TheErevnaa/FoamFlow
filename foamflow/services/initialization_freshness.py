#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 FA-A80-11: is the initialisation of the case out of date?

setFields / mapFields / potentialFoam run only when the user presses
Initialize. Generate writes the 0/ files again but keeps the internal values the
initialisation produced (boundary_condition.py preserves setFields data), so a
later change to the initial values, the setFields sections, mapFields, potential
flow, or the phases / species of a region does NOT reach the fields until the
user initialises again. OpenFOAM 13 setFields reads each 0/ field, sets the
selected cells and writes the field back (applications/utilities/preProcessing/
setFields/setCellField.H:63-74 MUST_READ, :109 field.write()), so only a new run
of the utility can change them.

This module never runs the utilities. It records a fingerprint of everything
that feeds the initial fields when initialisation succeeds, and answers whether
the current settings still match it. A case initialised before this record
existed has no fingerprint and is not reported (nothing to compare with).
"""
import hashlib
import logging
from pathlib import Path

from lxml import etree

logger = logging.getLogger(__name__)

FINGERPRINT_FILE = '.foamflow_initialization'


def _region_part(db, rname):
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.initialization_db import InitializationDB
    parts = [f'region={rname}']
    try:
        parts.append('material=' + str(RegionDB.getMaterial(rname)))
        parts.append('secondary=' + ','.join(sorted(str(m) for m in RegionDB.getSecondaryMaterials(rname))))
    except Exception:
        logger.debug('region materials unreadable for %s', rname, exc_info=True)
    try:
        element = db.getElement(InitializationDB.getXPath(rname))
        parts.append(etree.tostring(element, method='c14n').decode('utf-8'))
    except Exception:
        logger.debug('no initialization element for %s', rname, exc_info=True)
    return '\n'.join(parts)


def fingerprint(db=None) -> str:
    """A digest of every setting that feeds the initial fields."""
    from foamflow.coredb import coredb
    db = db or coredb.CoreDB()
    text = '\n--\n'.join(_region_part(db, rname) for rname in db.getRegions())
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _path(case_root) -> Path:
    return Path(case_root) / FINGERPRINT_FILE


def record(case_root, db=None):
    """Store the fingerprint of the settings the case was just initialised with."""
    try:
        _path(case_root).write_text(fingerprint(db), encoding='utf-8')
    except OSError:
        logger.warning('could not record the initialisation fingerprint in %s', case_root, exc_info=True)


def is_out_of_date(case_root, db=None) -> bool:
    """True when the case was initialised and its settings changed since."""
    path = _path(case_root)
    try:
        stored = path.read_text(encoding='utf-8').strip()
    except OSError:
        return False
    return bool(stored) and stored != fingerprint(db)


def notice() -> str:
    from PySide6.QtCore import QCoreApplication
    return QCoreApplication.translate(
        'InitializationFreshness',
        'Initial fields are out of date: settings that feed them changed after the last '
        'initialisation. Press Initialize on the Initialization page to apply them '
        '(Generate keeps the current initial fields).')
