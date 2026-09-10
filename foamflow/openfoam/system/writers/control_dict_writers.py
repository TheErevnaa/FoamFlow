from abc import abstractmethod
from PyFoam.Basics.DataStructures import Unparsed
from foamflow.openfoam.system.writers.base import DictWriter

class ControlDictWriter(DictWriter):
    @abstractmethod
    def application_fields(self, solver_key: str) -> dict: ...
    @abstractmethod
    def adjust_libs(self, libs: list[str]) -> list[str]: ...
    @abstractmethod
    def adjust_function_object(self, name: str, fo_dict: dict) -> dict: ...
    @abstractmethod
    def multi_region_application(self) -> dict: ...

class V13ControlDictWriter(ControlDictWriter):
    # LEGACY / MIGRATION COMPATIBILITY MAPPING
    # These mappings allow legacy solver names to be resolved
    # to Foundation v13 modules for backward compatibility/migration of old cases.
    # This is not the canonical solver resolver catalog (see CapabilityRegistry).
    _SOLVER_MODULE_MAP = {
        'buoyantSimpleNFoam': 'incompressibleFluid',
        'buoyantPimpleNFoam': 'incompressibleFluid',
        'interFoam': 'incompressibleVoF',
        'interPhaseChangeFoam': 'incompressibleVoF',
        'interPhaseChangeDyMFoam': 'incompressibleVoF',
        'multiphaseInterFoam': 'incompressibleMultiphaseVoF',
        'thermoParcelBuoyantSimpleNFoam': 'incompressibleFluid',
        'thermoParcelBuoyantPimpleNFoam': 'incompressibleFluid',
        'reactingParcelFoam': 'fluid',
    }

    def application_fields(self, solver_key) -> dict:
        if not isinstance(solver_key, str):  # solver_key is SolverCommand
            fields = {'application': solver_key.executable}
            if solver_key.solver_module and not solver_key.is_multi_run:
                fields['solver'] = solver_key.solver_module
            return fields

        module = self._SOLVER_MODULE_MAP.get(solver_key)
        if module is None:
            raise NotImplementedError(f"No v13 solver module mapping for '{solver_key}'. Density-based solvers are not supported.")
        return {'application': 'foamRun', 'solver': module}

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
                log_cpp = "true" if log_val else "false"
                write_cpp = "true" if write_val else "false"
                
                coded_dict = {
                    'type': 'coded',
                    'libs': ['"libutilityFunctionObjects.so"'],
                    'name': name,
                    'codeInclude': Unparsed('#{\n        #include "OFstream.H"\n        #include "OSspecific.H"\n    #}'),
                    'codeFields': Unparsed(f'#{{\n        return wordList({{{fields_str}}});\n    #}}'),
                    'localCode': Unparsed(f'''#{{
            static void update_minmax_{name}(const Foam::fvMesh& mesh)
            {{
                using namespace Foam;
                wordList fields({{{fields_str}}});
                bool logVal = {log_cpp};
                bool writeVal = {write_cpp};
                
                if (writeVal)
                {{
                    fileName dirPath = mesh.time().path()/"postProcessing"/"{name}"/mesh.time().name();
                    mkDir(dirPath);
                    OFstream os(dirPath/"fieldMinMax.dat");
                    if (os.good())
                    {{
                        os << "# Time" << tab;
                        for (const word& fName : fields)
                        {{
                            if (fields.size() == 1)
                            {{
                                os << "min" << tab << "max" << tab;
                            }}
                            else
                            {{
                                os << "min(" << fName << ")" << tab << "max(" << fName << ")" << tab;
                            }}
                        }}
                        os << endl;
    
                        os << mesh.time().value() << tab;
                        for (const word& fName : fields)
                        {{
                            scalar minVal = 0.0;
                            scalar maxVal = 0.0;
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
                            }}
                            os << minVal << tab << maxVal << tab;
                        }}
                        os << endl;
                    }}
                }}
                if (logVal && Pstream::master())
                {{
                    Info<< "{name}:" << nl;
                    for (const word& fName : fields)
                    {{
                        scalar minVal = 0.0;
                        scalar maxVal = 0.0;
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
                        }}
                        Info<< "    " << fName << " min = " << minVal << ", max = " << maxVal << nl;
                    }}
                }}
            }}
        #}}'''),
                    'codeExecute': Unparsed(f'''#{{
            update_minmax_{name}(mesh());
        #}}'''),
                    'codeWrite': Unparsed(f'''#{{
            update_minmax_{name}(mesh());
        #}}''')
                }
                # Copy timing controls and other keys like executeControl, writeControl, region, etc.
                for k in ('executeControl', 'executeInterval', 'writeControl', 'writeInterval', 'region'):
                    if k in result:
                        coded_dict[k] = result[k]
                
                result = coded_dict

        if result.get('type') == 'scalarTransport':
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
            else:
                result['diffusivity'] = 'none'

        if 'libs' in result:
            if result.get('type') not in ('coded', 'age', 'scalarTransport'):
                del result['libs']
            else:
                result['libs'] = [f'"{lib}"' if not (lib.startswith('"') and lib.endswith('"')) else lib for lib in result['libs']]
        if result.get('executeControl') == 'onEnd':
            result['executeControl'] = 'none'
        if result.get('writeControl') == 'onEnd':
            result['writeControl'] = 'none'
        return result

    def multi_region_application(self):
        return {'application': 'foamMultiRun'}
