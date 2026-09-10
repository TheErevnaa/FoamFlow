# -*- coding: utf-8 -*-
import os

class LagrangianCloudFunctionWriter:
    @staticmethod
    def write(case_dir, cloud):
        # We append to system/functions or controlDict
        functions_path = os.path.join(case_dir, "system", "functions")
        
        if os.path.exists(functions_path):
            with open(functions_path, "r", encoding="utf-8") as f:
                content = f.read()
        else:
            content = """FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system";
    object      functions;
}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //
"""
        entry = f"""
{cloud.name}Function
{{
    type            lagrangianFunctionObject;
    libs            (lagrangianFunctionObjects);
    cloud           {cloud.name};
}}
"""
        if entry not in content:
            content += entry
            with open(functions_path, "w", encoding="utf-8") as f:
                f.write(content)
