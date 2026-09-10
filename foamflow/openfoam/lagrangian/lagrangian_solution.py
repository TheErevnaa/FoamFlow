# -*- coding: utf-8 -*-
import os

class LagrangianSolutionWriter:
    @staticmethod
    def write(case_dir, cloud):
        out_dir = os.path.join(case_dir, "system", "Lagrangian", cloud.name)
        os.makedirs(out_dir, exist_ok=True)

        solution = cloud.lagrangian_solution or {
            "nCorrectors": "1",
            "outerCorrectors": "1"
        }

        def dict_to_foam(d, indent=""):
            lines = []
            for k, v in d.items():
                if isinstance(v, dict):
                    lines.append(f"{indent}{k}")
                    lines.append(f"{indent}{{")
                    lines.append(dict_to_foam(v, indent + "    "))
                    lines.append(f"{indent}}}")
                else:
                    lines.append(f"{indent}{k} {v};")
            return "\n".join(lines)

        body = dict_to_foam(solution, "    ")

        content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system/Lagrangian/{cloud.name}";
    object      LagrangianSolution;
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

{body}
"""
        with open(os.path.join(out_dir, "LagrangianSolution"), "w", encoding="utf-8") as f:
            f.write(content)
