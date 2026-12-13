#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""User function objects: the ones a Results page asks OpenFOAM to write.

Results > Surfaces ("Add as a function object") and Results > Plots ("Add as
a function object") turn a surface or a sampled plot into a v13 ``surfaces`` /
``sets`` function object (plus its ``mag`` / ``components`` companions).  They
used to live only in the case's ``system/controlDict``, so every regeneration
of that file (``ControlDict.build``) dropped them.  They are now kept here, in
the project, and ``ControlDict.build`` merges them into ``functions``.

Layout, under the ``/reports`` wildcard branch the Results workspace already
uses for ``plots`` and ``resultsWorkspace`` (``db_wildcard_manifest.yaml``:
``/reports``), so, like those, it is created on first use and needs no schema
version step::

    <reports>
      <userFunctionObjects>
        <functionObject>
          <name>wake_sets</name>          OpenFOAM word, the key in ``functions``
          <type>sets</type>               the function-object ``type``
          <origin>surface</origin>        'surface' or 'plot'
          <owner>3f2c...</owner>          the surface uuid / 'plot:<word>'
          <entries>{...}</entries>        every other keyword, as JSON
          <caseName>wake_sets</caseName>  optional: the name the front end wrote
                                          into the case file (``<name>_user`` on
                                          a clash), so removal takes that one out
          <sharedWith>mag_U</sharedWith>  optional: the case file already had an
                                          entry computing the same thing (a field
                                          function's result), which this one
                                          uses and never removes
        </functionObject>
      </userFunctionObjects>
    </reports>

One owner (a surface, a plot) may own several function objects; they are
replaced and removed together.  Writes go through ``with coredb.CoreDB() as db``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap

logger = logging.getLogger(__name__)

REPORTS_XPATH = '/reports'
USER_FUNCTION_OBJECTS_XPATH = '/reports/userFunctionObjects'
USER_FUNCTION_OBJECT_XPATH = USER_FUNCTION_OBJECTS_XPATH + '/functionObject'

ORIGIN_SURFACE = 'surface'
ORIGIN_PLOT = 'plot'
ORIGINS = (ORIGIN_SURFACE, ORIGIN_PLOT)


@dataclass
class UserFunctionObject:
    name: str
    type: str
    origin: str
    owner: str
    entries: dict = field(default_factory=dict)
    caseName: str = ''
    sharedWith: str = ''

    def functionDict(self) -> dict:
        """The ``functions { <name> {...} }`` body: ``type`` first, then the entries."""
        return {'type': self.type, **self.entries}

    @staticmethod
    def fromElement(e) -> 'UserFunctionObject':
        def text(tag):
            child = e.find(tag, namespaces=nsmap)
            return (child.text or '') if child is not None else ''
        try:
            entries = json.loads(text('entries') or '{}')
        except ValueError:
            logger.warning('user function object %s: unreadable entries; kept empty', text('name'))
            entries = {}
        return UserFunctionObject(name=text('name'), type=text('type'), origin=text('origin'),
                                  owner=text('owner'),
                                  entries=entries if isinstance(entries, dict) else {},
                                  caseName=text('caseName'), sharedWith=text('sharedWith'))

    def toElement(self):
        e = E('functionObject',
              E('name', self.name),
              E('type', self.type),
              E('origin', self.origin),
              E('owner', self.owner),
              E('entries', json.dumps(self.entries)))
        if self.caseName:
            e.append(E('caseName', self.caseName))
        if self.sharedWith:
            e.append(E('sharedWith', self.sharedWith))
        return e


def _ownerXPath(owner: str) -> str:
    return f'{USER_FUNCTION_OBJECT_XPATH}[owner="{owner}"]'


class UserFunctionObjectsDB:
    """Static access, like the other ``*_db`` modules.  Reads answer [] with no
    CoreDB loaded (no project open)."""

    @staticmethod
    def _ensureBranch(db):
        if not db.exists(REPORTS_XPATH):
            db.addElement('/configuration', E('reports', E('userFunctionObjects')))
        elif not db.exists(USER_FUNCTION_OBJECTS_XPATH):
            db.addElement(REPORTS_XPATH, E('userFunctionObjects'))

    @staticmethod
    def functionObjects(origin: str | None = None, owner: str | None = None) -> list[UserFunctionObject]:
        if not coredb.loaded():
            return []
        db = coredb.CoreDB()
        if not db.exists(USER_FUNCTION_OBJECTS_XPATH):
            return []
        out = [UserFunctionObject.fromElement(e) for e in db.getElements(USER_FUNCTION_OBJECT_XPATH)]
        if origin is not None:
            out = [fo for fo in out if fo.origin == origin]
        if owner is not None:
            out = [fo for fo in out if fo.owner == str(owner)]
        return out

    @staticmethod
    def names(owner: str) -> list[str]:
        return [fo.name for fo in UserFunctionObjectsDB.functionObjects(owner=owner)]

    @staticmethod
    def caseNames(owner) -> list[str]:
        """The names ``owner``'s function objects were written under in the case file
        (not the shared ones: those belong to whoever wrote them)."""
        return [fo.caseName or fo.name for fo in UserFunctionObjectsDB.functionObjects(owner=owner)
                if not fo.sharedWith]

    @staticmethod
    def otherCaseNames(owner) -> set[str]:
        """The case-file names every OTHER owner's function objects use."""
        return {fo.sharedWith or fo.caseName or fo.name
                for fo in UserFunctionObjectsDB.functionObjects() if fo.owner != str(owner)}

    @staticmethod
    def setOwnerFunctionObjects(origin: str, owner, functions: dict, caseNames=None,
                                shared=None) -> list[str]:
        """Replace everything ``owner`` stored by ``functions`` ({name: dict with
        ``type``}); ``caseNames`` ({name: name in the case file}) when the front end
        wrote one under another name; ``shared`` ({name: existing case name}) for the
        ones it found already computed there.  Returns the stored names.  A no-op (returns
        []) with no CoreDB."""
        if origin not in ORIGINS:
            raise ValueError(f'origin {origin!r} is not one of {ORIGINS}')
        if not coredb.loaded():
            return []
        owner = str(owner)
        records = []
        for name, body in functions.items():
            body = dict(body)
            foType = str(body.pop('type', '') or '')
            if not foType:
                raise ValueError(f'function object {name!r} has no type')
            caseName = str((caseNames or {}).get(name) or '')
            records.append(UserFunctionObject(name=str(name), type=foType, origin=origin,
                                              owner=owner, entries=body,
                                              caseName='' if caseName == str(name) else caseName,
                                              sharedWith=str((shared or {}).get(name) or '')))
        with coredb.CoreDB() as db:
            UserFunctionObjectsDB._ensureBranch(db)
            for _ in range(len(db.getElements(_ownerXPath(owner)))):
                db.removeElement(_ownerXPath(owner))
            for record in records:
                db.addElement(USER_FUNCTION_OBJECTS_XPATH, record.toElement())
        return [r.name for r in records]

    @staticmethod
    def removeOwner(owner) -> list[str]:
        """Remove every function object ``owner`` stored; returns their names."""
        if not coredb.loaded():
            return []
        owner = str(owner)
        names = UserFunctionObjectsDB.names(owner)
        if not names:
            return []
        with coredb.CoreDB() as db:
            for _ in names:
                db.removeElement(_ownerXPath(owner))
        return names
