# -*- coding: utf-8 -*-
"""The imported data table of a sixDoFMotion motion function (GG-484).

v13 sixDoFMotion::read (src/motionSolvers/displacement/solidBody/
solidBodyMotionFunctions/sixDoFMotion/sixDoFMotion.C:87-119) builds
`translation` and `rotation` as Function1<vector>.  The tutorial
(incompressibleVoF/sloshingTank3D6DoF/constant/dynamicMeshDict) gives both as
    { type table; file "$FOAM_CASE/constant/6DoF.dat"; columns (0 1); }
and TableFileReader reads the keyword `file`
(src/OpenFOAM/primitives/functions/Function1/Table/TableReader/
TableFileReader/TableFileReader.C:107).  v13 has no tabulated6DoFMotion and no
timeDataFileName: `file` is the keyword the written dictionary references.

Nothing used to put that table into the case; users staged constant/6DoF.dat
by hand.  The Six-DoF Motion dialog now imports it.  The file's text is stored
in the project's FileDB (configuration.h5), keyed by the motion function's
uuid, so it is saved and reloaded with the project and does not depend on the
source file staying where it was.  The case writer copies it into constant/
under the name the dictionary's `file` entry references.
"""
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

FILEDB_KEY_PREFIX = 'sixDoFMotionData_'

# The forms of a `file` entry that name a file in the case's constant/.
_CONSTANT_PREFIXES = ('$FOAM_CASE/constant/', '<constant>/', 'constant/')


def fileDBKey(motionFunction) -> str:
    from foamflow_core.natural_name_uuid import uuidToNnstr
    return FILEDB_KEY_PREFIX + uuidToNnstr(motionFunction.uuid)


def caseFileReference(fileName: str) -> str:
    """The `file` entry that names `fileName` in the case's constant/."""
    return f'$FOAM_CASE/constant/{fileName}'


def caseFileName(sourcePath) -> str:
    """The name an imported file is written under: its own basename, with
    blanks replaced so the `file` entry stays one token."""
    return '_'.join(Path(sourcePath).name.split())


def referencedConstantName(reference: str):
    """The file name a `file` entry names in constant/, or None."""
    text = str(reference or '').strip().strip('"').strip()
    for prefix in _CONSTANT_PREFIXES:
        if text.startswith(prefix):
            name = text[len(prefix):]
            if name and '/' not in name and '\\' not in name:
                return name
    return None


def readDataFile(sourcePath) -> str:
    """The text of a picked data file, line endings kept.  Raises ValueError
    for a file that is not text."""
    raw = Path(sourcePath).read_bytes()
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError as e:
        raise ValueError(f'{Path(sourcePath).name} is not a text file') from e


def _projectFileDB():
    from foamflow.coredb.project import Project
    return Project.instance().fileDB()


def storeImportedDataFile(motionFunction, fileName: str, text: str, fileDB=None):
    """Keep the imported table with the project."""
    if fileDB is None:
        fileDB = _projectFileDB()
    fileDB.putText(fileDBKey(motionFunction),
                   json.dumps({'fileName': fileName, 'text': text}))


def importedDataFile(motionFunction, fileDB=None):
    """{'fileName': ..., 'text': ...} imported for this motion function, or None."""
    try:
        if fileDB is None:
            fileDB = _projectFileDB()
        stored = fileDB.getText(fileDBKey(motionFunction))
    except (OSError, KeyError, AttributeError, RuntimeError):
        return None
    if not stored:
        return None
    try:
        record = json.loads(stored)
    except ValueError:
        return None
    if not isinstance(record, dict) or not record.get('fileName'):
        return None
    return record


def tableEntryProblem(label: str, reference: str, columns: str, importedName, constantPath=None):
    """MOTION-D8b: why sixDoFMotion could not read this table entry, or None.

    TableFileReader.C:107 looks `file` up (no default); FoamTableReader.C:61 reads
    `columns` as a labelPair (default (0 1), so an empty box is left out).  A `file`
    that names a table in constant/ must be the imported one, or already staged
    there (`constantPath`); any other path is the user's and is not checked here."""
    if not str(reference or '').strip().strip('"').strip():
        return f'{label}: a data file is required.'
    words = str(columns or '').replace(',', ' ').split()
    if words and (len(words) != 2 or not all(w.isdigit() for w in words)):
        return f'{label}: columns must be two column numbers (0 or more), as "0 1".'
    name = referencedConstantName(reference)
    if name is not None and name != importedName and not (
            constantPath is not None and (Path(constantPath) / name).is_file()):
        return f'{label}: constant/{name} is not in the case. Import the table.'
    return None


def writeSixDoFDataFiles(motionFunctions, constantPath: Path, fileDB=None) -> list:
    """Copy each sixDoFMotion's imported table into `constantPath` under the
    name its translation/rotation `file` entry references.  A `file` entry
    that names some other file (staged by hand) is left alone."""
    from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
    written = []
    for f in motionFunctions:
        if f.functionType != MotionFunctionType.SIX_DOF_MOTION:
            continue
        record = importedDataFile(f, fileDB)
        if record is None:
            continue
        referenced = {referencedConstantName(f.sixDoF.translationFile),
                      referencedConstantName(f.sixDoF.rotationFile)}
        if record['fileName'] not in referenced:
            continue
        path = Path(constantPath) / record['fileName']
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='') as stream:
            stream.write(record['text'])
        written.append(path)
    return written


def missingTableProblems(motionFunctions, constantPath, fileDB=None) -> list:
    """R11.19 D-6DOF: at Generate, why each sixDoFMotion table entry cannot be
    read by OpenFOAM (the dialog and API check, tableEntryProblem, at write
    time). A `file` naming constant/<name> needs the table imported with the
    project or already in the case's constant/; otherwise every rank stops
    `Cannot open file "$FOAM_CASE/constant/<name>"` (TableFileReader.C:107)."""
    from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
    problems = []
    for f in motionFunctions:
        if f.functionType != MotionFunctionType.SIX_DOF_MOTION:
            continue
        record = importedDataFile(f, fileDB)
        importedName = record['fileName'] if record else None
        sixDoF = f.sixDoF
        for label, reference, columns in (
                ('Translation', sixDoF.translationFile, sixDoF.translationColumns),
                ('Rotation', sixDoF.rotationFile, sixDoF.rotationColumns)):
            problem = tableEntryProblem(label, reference, columns, importedName, constantPath)
            if problem and problem not in problems:
                problems.append(problem)
    return problems


def missingTablesMessage(problems) -> str:
    """The Generate refusal for missingTableProblems, with what makes it accepted."""
    return ('Six-DoF motion (sixDoFMotion): ' + ' '.join(problems) + ' OpenFOAM 13 reads the table '
            'file when the mesh moves (TableFileReader.C:107) and every rank stops "Cannot open file". '
            'Import the table in the Six-DoF Motion dialog (Dynamic Mesh > motion definition > Import), '
            'or with the API import_file of the motion function, then Generate again.')
