# -*- coding: utf-8 -*-
import os

class LagrangianSchemesWriter:
    @staticmethod
    def write(case_dir, cloud):
        out_dir = os.path.join(case_dir, "system", "Lagrangian", cloud.name)
        os.makedirs(out_dir, exist_ok=True)

        schemes = cloud.lagrangian_schemes or {
            "ddtSchemes": {"default": "Euler"},
            "trackingSchemes": {"default": "linear"}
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

        body = dict_to_foam(schemes, "    ")

        content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "system/Lagrangian/{cloud.name}";
    object      LagrangianSchemes;
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

{body}
"""
        with open(os.path.join(out_dir, "LagrangianSchemes"), "w", encoding="utf-8") as f:
            f.write(content)
