# -*- coding: utf-8 -*-
import os

class LagrangianPhysicalPropertiesWriter:
    @staticmethod
    def write(case_dir, cloud):
        out_dir = os.path.join(case_dir, "constant", "Lagrangian", cloud.name)
        os.makedirs(out_dir, exist_ok=True)
        
        # Serialize physical_properties dict to OpenFOAM dictionary style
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

        body = dict_to_foam(cloud.physical_properties, "    ")

        content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    location    "constant/Lagrangian/{cloud.name}";
    object      physicalProperties;
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

active          true;
carrierRegion   {cloud.carrier_region};
carrierPhase    {cloud.carrier_phase};

{body}
"""
        with open(os.path.join(out_dir, "physicalProperties"), "w", encoding="utf-8") as f:
            f.write(content)
