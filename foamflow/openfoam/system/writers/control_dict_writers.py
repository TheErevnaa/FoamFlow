from abc import abstractmethod
from PyFoam.Basics.DataStructures import Unparsed
from foamflow.openfoam.system.writers.base import DictWriter

class ControlDictWriter(DictWriter):
    @abstractmethod
    def application_fields(self, solver_key) -> dict: ...
    @abstractmethod
    def adjust_libs(self, libs: list[str]) -> list[str]: ...
    @abstractmethod
    def adjust_function_object(self, name: str, fo_dict: dict) -> dict: ...
    @abstractmethod
    def multi_region_application(self) -> dict: ...

class V13ControlDictWriter(ControlDictWriter):
    def application_fields(self, solver_key) -> dict:
        # FA-RL7-1: solver_key is the SolverCommand findSolver() resolves from
        # the current module selection; the legacy solver-name remap is gone.
        fields = {'application': solver_key.executable}
        if solver_key.solver_module and not solver_key.is_multi_run:
            fields['solver'] = solver_key.solver_module
        return fields

    def adjust_libs(self, libs):
        return [f'"lib{lib}.so"' if not lib.startswith('lib') else f'"{lib}"' for lib in libs]

    def adjust_function_object(self, name, fo_dict):
        result = dict(fo_dict)
        if result.get('type') == 'fieldMinMax':
            from foamflow.openfoam.backend_capabilities import get_capabilities
            if get_capabilities().supports_codedFunctionObject:
                fields = result.get('fields', [])
                log_val = str(result.get('log', 'false')).strip('"').lower() in ('true', 'yes')
                write_val = str(result.get('writeToFile', 'true')).strip('"').lower() in ('true', 'yes')
                
                # Format fields for C++ wordList
                fields_str = ', '.join(f'"{f}"' for f in fields)
                # The entry name becomes part of a C++ identifier; a report's
                # `report_<uuid4>` name carries '-', which does not compile.
                import re
                ident = re.sub(r'\W', '_', str(name))
                log_cpp = "true" if log_val else "false"
                write_cpp = "true" if write_val else "false"
                # FA-RH2-8: `mode component` writes the component-wise extrema of a vector field as (x y z)
                # (gMin/gMax of a vectorField are component-wise); magnitude (the default) writes min/max of mag
                cmpt = str(result.get('mode', 'magnitude')).strip('"') == 'component'
                cmpt_file = ('''
                            if (mesh.foundObject<volVectorField>(fName))
                            {
                                const volVectorField& fld = mesh.lookupObject<volVectorField>(fName);
                                os << gMin(fld.primitiveField()) << tab << gMax(fld.primitiveField()) << tab;
                                continue;
                            }''' if cmpt else '')
                cmpt_log = ('''
                        if (mesh.foundObject<volVectorField>(fName))
                        {
                            const volVectorField& fld = mesh.lookupObject<volVectorField>(fName);
                            Info<< "    " << fName << " min = " << gMin(fld.primitiveField()) << ", max = " << gMax(fld.primitiveField()) << nl;
                            continue;
                        }''' if cmpt else '')
                
                coded_dict = {
                    'type': 'coded',
                    'libs': ['"libutilityFunctionObjects.so"'],
                    'name': name,
                    'codeInclude': Unparsed('#{\n        #include "OFstream.H"\n        #include "OStringStream.H"\n        #include "OSspecific.H"\n    #}'),
                    'codeFields': Unparsed(f'#{{\n        return wordList({{{fields_str}}});\n    #}}'),
                    'localCode': Unparsed(f'''#{{
            static void update_minmax_{ident}(const Foam::fvMesh& mesh)
            {{
                using namespace Foam;
                // FF-1114y: codeExecute and codeWrite both call this; one row (and one log block) per time
                // step. timeIndex is the same on every rank, so all ranks skip the reductions together.
                static label lastTimeIndex = -1;
                if (mesh.time().timeIndex() == lastTimeIndex)
                {{
                    return;
                }}
                lastTimeIndex = mesh.time().timeIndex();
                wordList fields({{{fields_str}}});
                bool logVal = {log_cpp};
                bool writeVal = {write_cpp};
                
                if (writeVal)
                {{
                    // FF-1114g: every rank takes part in gMin/gMax (a reduction); the text is built on every rank
                    // and only the master writes it, under the case root (time().globalPath(), as v13's own
                    // writeFile.C:51), not under processor<N>/ (the local path of a parallel run).
                    // FF-1114y: as v13's logFiles::createFiles (logFiles.C:32-48) the file is opened once per run,
                    // in the folder of this run's start time (Time::startTime().name(), Time.C:791), the header is
                    // written once and one line is appended per execution (no folder per execution time).
                    OStringStream hdr;
                    OStringStream os;
                    {{
                        hdr << "# Time" << tab;
                        for (const word& fName : fields)
                        {{
                            if (fields.size() == 1)
                            {{
                                hdr << "min" << tab << "max" << tab;
                            }}
                            else
                            {{
                                hdr << "min(" << fName << ")" << tab << "max(" << fName << ")" << tab;
                            }}
                        }}
                        hdr << endl;
    
                        os << mesh.time().value() << tab;
                        for (const word& fName : fields)
                        {{{cmpt_file}
                            scalar minVal = 0.0;
                            scalar maxVal = 0.0; bool found = true;  // P-RMEX-24: no silent 0 for a missing field
                            if (mesh.foundObject<volScalarField>(fName))
                            {{
                                const volScalarField& fld = mesh.lookupObject<volScalarField>(fName);
                                minVal = gMin(fld.primitiveField());
                                maxVal = gMax(fld.primitiveField());
                            }}
                            else if (mesh.foundObject<volVectorField>(fName))
                            {{
                                const volVectorField& fld = mesh.lookupObject<volVectorField>(fName);
                                minVal = gMin(mag(fld.primitiveField()));
                                maxVal = gMax(mag(fld.primitiveField()));
                            }} else {{ found = false; WarningInFunction << "fieldMinMax {name}: " << fName << " is not a volScalarField/volVectorField of " << mesh.name() << " at time " << mesh.time().name() << "; written as N/A" << endl; }}
                            if (found) {{ os << minVal << tab << maxVal << tab; }} else {{ os << "N/A" << tab << "N/A" << tab; }}
                        }}
                        os << endl;
                    }}
                    if (Pstream::master())
                    {{
                        static autoPtr<OFstream> filePtr;  // one per coded function (one mesh each), as logFiles::filePtrs_
                        if (!filePtr.valid())
                        {{
                            fileName dirPath = mesh.time().globalPath()/"postProcessing";
                            if (mesh.name() != polyMesh::defaultRegion)  // writeFile.C:54-60: a region's own folder
                            {{
                                dirPath = dirPath/mesh.name();
                            }}
                            dirPath = dirPath/"{name}"/mesh.time().startTime().name();
                            mkDir(dirPath);
                            filePtr.reset(new OFstream(dirPath/"fieldMinMax.dat"));
                            if (filePtr().good())
                            {{
                                filePtr() << hdr.str().c_str();
                            }}
                        }}
                        if (filePtr().good())
                        {{
                            filePtr() << os.str().c_str();
                            filePtr().flush();
                        }}
                    }}
                }}
                if (logVal)  // FF-1114g: gMin/gMax reduce over all ranks; Info prints on the master only
                {{
                    Info<< "{name}:" << nl;
                    for (const word& fName : fields)
                    {{{cmpt_log}
                        scalar minVal = 0.0;
                        scalar maxVal = 0.0; bool found = true;
                        if (mesh.foundObject<volScalarField>(fName))
                        {{
                            const volScalarField& fld = mesh.lookupObject<volScalarField>(fName);
                            minVal = gMin(fld.primitiveField());
                            maxVal = gMax(fld.primitiveField());
                        }}
                        else if (mesh.foundObject<volVectorField>(fName))
                        {{
                            const volVectorField& fld = mesh.lookupObject<volVectorField>(fName);
                            minVal = gMin(mag(fld.primitiveField()));
                            maxVal = gMax(mag(fld.primitiveField()));
                        }} else {{ found = false; if (!writeVal) {{ WarningInFunction << "fieldMinMax {name}: " << fName << " is not a volScalarField/volVectorField of " << mesh.name() << " at time " << mesh.time().name() << "; written as N/A" << endl; }} }}
                        if (found) {{ Info<< "    " << fName << " min = " << minVal << ", max = " << maxVal << nl; }} else {{ Info<< "    " << fName << " N/A (not a field of " << mesh.name() << ")" << nl; }}
                    }}
                }}
            }}
        #}}'''),
                    'codeExecute': Unparsed(f'''#{{
            update_minmax_{ident}(mesh());
        #}}'''),
                    'codeWrite': Unparsed(f'''#{{
            update_minmax_{ident}(mesh());
        #}}''')
                }
                # Copy timing controls and other keys like executeControl, writeControl, region, etc.
                for k in ('executeControl', 'executeInterval', 'writeControl', 'writeInterval', 'region',
                          'executeTimes', 'writeTimes', 'executeFrequencies', 'writeFrequencies',
                          'executeRepeat', 'writeRepeat'):  # GFOS: runTimes lists survive the coded fallback
                    if k in result:
                        coded_dict[k] = result[k]
                
                result = coded_dict

        if result.get('type') in ('scalarTransport', 'phaseScalarTransport'):  # FA-RP4-1: same keys (phaseScalarTransport.C:345-372)
            # Foundation 13 scalarTransport is a solver functionObject: it is
            # not linked into foamRun (needs libsolverFunctionObjects.so), and
            # it requires 'diffusivity' (none|constant|viscosity) with
            # 'D' / 'alphal'+'alphat' instead of the legacy bare
            # D / alphaD / alphaDt keys (cf. etc/caseDicts/functions/solvers/
            # scalarTransport[.cfg] and src/functionObjects/solvers/
            # scalarTransport/scalarTransport.C).
            result['libs'] = ['"libsolverFunctionObjects.so"']
            if 'alphaD' in result or 'alphaDt' in result:
                result['diffusivity'] = 'viscosity'
                result['alphal'] = result.pop('alphaD', 1)
                result['alphat'] = result.pop('alphaDt', 1)
            elif 'D' in result:
                result['diffusivity'] = 'constant'
            elif 'diffusivity' not in result:  # idempotent: a second pass keeps the mapped value
                result['diffusivity'] = 'none'
            from foamflow.openfoam.system.scalar_transport import apply_to_function_object
            apply_to_function_object(result)  # GG-333 / WB-115

        if 'libs' in result:
            if result.get('type') not in ('coded', 'age', 'scalarTransport', 'phaseScalarTransport'):
                del result['libs']
            else:
                result['libs'] = [f'"{lib}"' if not (lib.startswith('"') and lib.endswith('"')) else lib for lib in result['libs']]
        if result.get('executeControl') == 'onEnd':
            result['executeControl'] = 'none'
        if result.get('writeControl') == 'onEnd':
            result['writeControl'] = 'none'
        result.pop('_generated_field', None)  # FA-RH2-3: FoamFlow's own marker; no v13 function object reads it
        result.pop('updateHeader', None)  # FA-RH-1: an older project's dict still carries it; no v13 function object reads it
        return _normalise_v13_fo_selectors(result, name)

    def multi_region_application(self):
        return {'application': 'foamMultiRun'}


# OpenFOAM 13 selects a fieldValue's region by KEY, not by `regionType`:
# surfaceFieldValue reads exactly one of `faceZone <n>`, `patch <n>`,
# `patches (...)` or a `sampledSurface {}` sub-dict (selectionTypeNames.select),
# and volFieldValue reads `cellZone all|<n>` (generatedCellZone). forceCoeffs
# looks `pitchAxis` up with no default and has no `coefficients` entry. A dict
# built or saved in the older `regionType` + `name` form aborts the solver at
# start (GFX-006/007/008); this maps it onto the v13 form. It is idempotent, and
# a dict already in the v13 form passes through unchanged. DF-23 extension (owner
# 2026-12-09): a forceCoeffs dict without pitchAxis (or with a zero one) is
# refused with the v13 reason (ValueError, force_coeffs.rawPitchAxisRefusal), as
# the case writer refuses a force monitor's blank axis; no axis is added for it.
def _normalise_v13_fo_selectors(fo, name=None):
    if not isinstance(fo, dict):
        return fo
    fo_type = fo.get('type')

    if fo_type == 'surfaceFieldValue' and 'regionType' in fo:
        region_type = str(fo['regionType'])
        if region_type in ('patch', 'faceZone') and 'name' in fo and region_type not in fo:
            fo = {(region_type if k == 'regionType' else k): (fo['name'] if k == 'regionType' else v)
                  for k, v in fo.items() if k != 'name'}
        elif region_type == 'sampledSurface' and 'sampledSurfaceDict' in fo and 'sampledSurface' not in fo:
            fo = {('sampledSurface' if k == 'regionType' else k): (fo['sampledSurfaceDict'] if k == 'regionType' else v)
                  for k, v in fo.items() if k not in ('name', 'sampledSurfaceDict')}

    elif fo_type == 'volFieldValue' and 'regionType' in fo and 'cellZone' not in fo:
        region_type = str(fo['regionType'])
        if region_type == 'all':
            fo = {('cellZone' if k == 'regionType' else k): ('all' if k == 'regionType' else v)
                  for k, v in fo.items()}
        elif region_type == 'cellZone' and 'name' in fo:
            fo = {('cellZone' if k == 'regionType' else k): (fo['name'] if k == 'regionType' else v)
                  for k, v in fo.items() if k != 'name'}

    elif fo_type == 'forceCoeffs':
        if 'coefficients' in fo:
            fo = {k: v for k, v in fo.items() if k != 'coefficients'}
        from foamflow.openfoam.function_objects.force_coeffs import rawPitchAxisRefusal
        if refusal := rawPitchAxisRefusal(fo, name):
            raise ValueError(refusal)

    return fo
