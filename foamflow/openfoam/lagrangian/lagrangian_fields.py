# -*- coding: utf-8 -*-
import os
from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry

class LagrangianFieldsWriter:
    @staticmethod
    def write(case_dir, cloud):
        reg = LagrangianRegistry()
        out_dir = os.path.join(case_dir, "0", "Lagrangian", cloud.name)
        os.makedirs(out_dir, exist_ok=True)
        
        for field in cloud.fields:
            meta = reg.get_field_metadata(field.name)
            field_class = field.field_class or meta.get('class', 'scalarField')
            dims = field.dimensions or meta.get('dimensions', '[0 0 0 0 0 0 0]')
            init_val = field.initial_value or meta.get('default_initial', '0')
            
            content = f"""FoamFile
{{
    version     2.0;
    format      ascii;
    class       {field_class};
    location    "0/Lagrangian/{cloud.name}";
    object      {field.name};
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

dimensions      {dims};
internalField   uniform {init_val};
boundaryField
{{
    ".*"
    {{
        type            {field.source_condition};
    }}
}}
"""
            with open(os.path.join(out_dir, field.name), "w", encoding="utf-8") as f:
                f.write(content)
