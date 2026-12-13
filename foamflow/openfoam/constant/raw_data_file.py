# -*- coding: utf-8 -*-
import shutil; from foamflow.openfoam.generation_report import writer_fault
from pathlib import Path

from foamflow.openfoam.file_system import FileSystem


class RawDataFile:
    """Copies an external data file into the case's constant/ directory.

    Follows the build().write() protocol used by the case generator, but
    copies a user-supplied file verbatim instead of generating content.
    Typical uses: reaction mechanism files, thermodynamic data tables.
    """

    def __init__(self, src: str, target_name: str, region: str = ''):
        self._src = Path(src)
        self._region = region
        self._target_name = target_name

    @property
    def path(self) -> Path:
        return self._target_path()

    def _target_path(self) -> Path:
        from foamflow_core.openfoam.constants import Directory
        # A 'system/'-prefixed target roots at the case system directory
        # (function-object / utility dicts, e.g. pipeBend's
        # populationBalanceSetPhaseSizeDistribution); everything else lands
        # in constant/<region>/ as before.
        target = Path(self._target_name)
        if target.parts and target.parts[0] in (Directory.SYSTEM_DIRECTORY_NAME, 'validation',
                                               Directory.CONSTANT_DIRECTORY_NAME):  # FA-A28-8
            return (FileSystem.caseRoot()
                    / target.parts[0]
                    / self._region
                    / Path(*target.parts[1:]))
        return (FileSystem.caseRoot()
                / Path(Directory.CONSTANT_DIRECTORY_NAME)
                / self._region
                / self._target_name)

    def build(self):
        return self

    def write(self):
        # P1-03 (AJ AT): a missing source used to return here, leaving a clean
        # case without the file and an existing case with stale bytes. The
        # project's own copy stands in (with a warning naming its origin);
        # without one the write fails with the file's name. The copy is atomic,
        # so a failure or cancellation leaves an existing file as it was.
        from foamflow.openfoam.constant.external_attachments import (
            AttachmentTargetOutsideCaseError, atomic_copy, keep_project_copy, resolve_source)
        # RV-X4-4: a stored absolute or ../ target is refused here too, not only at entry.
        dest = self._target_path()
        if not dest.resolve().is_relative_to(Path(FileSystem.caseRoot()).resolve()):
            raise AttachmentTargetOutsideCaseError([self._target_name])
        source = resolve_source(self._src, self._target_name)
        atomic_copy(source, dest)
        if source == self._src:
            keep_project_copy(self._src, self._target_name)


# WB-129: chemkin = the chemkinToFoam output, constant/<generatedReactionsTarget>.
_MECHANISM_MODES_WITH_TARGET = ('singleReaction', 'reactionList', 'externalOpenFOAM', 'chemkin')


def reactions_file_name(mech_params=None, ext_files=None) -> str:
    """The ONE name the reactions file is written under and #included by.

    chemistryProperties' #include and the copied reactions file used to be
    named by two leaves: the include by the mechanism targetFile (the picked
    basename, e.g. reactionsGRI) and the copy by the external data-file role
    target ('reactions'), so foamRun aborted "Cannot open include file
    constant/reactionsGRI" (LWB-029, WB-063/140/141; t155, t158-t160).
    """
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    if mech_params is None:
        try:
            mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
        except Exception as exc:
            writer_fault('raw_data_file.reactions_file_name', exc); mech_params = {}
    if ext_files is None:
        try:
            ext_files = SpeciesCombustionModelDB.getExternalDataFiles()
        except Exception as exc:
            writer_fault('raw_data_file.reactions_file_name', exc); ext_files = {}
    if mech_params.get('mode', 'none') in _MECHANISM_MODES_WITH_TARGET:
        return mech_params.get('targetFile') or 'reactions'
    info = ext_files.get('reactions')
    if info and info.get('target'):
        return info['target']
    return 'reactions'


def external_data_files_as_written() -> dict:
    """getExternalDataFiles() with the reactions role renamed to the file the
    chemistryProperties #include names. Every adapter copies from this."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    files = {role: dict(info) for role, info in
             SpeciesCombustionModelDB.getExternalDataFiles().items()
             if role != 'thermoData'}  # FA-RD-6: a thermo file is import-only, the stored species win
    if 'reactions' not in files:
        return files
    try:
        mech_params = SpeciesCombustionModelDB.getReactionMechanismParams()
    except Exception as exc:
        writer_fault('raw_data_file.external_data_files_as_written', exc); mech_params = {}
    if mech_params.get('mode', 'none') in ('singleReaction', 'reactionList'):
        # The ReactionMechanism writer authors the included file itself.
        return files
    files['reactions']['target'] = reactions_file_name(mech_params, files)
    return files
