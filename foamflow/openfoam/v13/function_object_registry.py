# -*- coding: utf-8 -*-

LAGRANGIAN_FUNCTION_OBJECTS = {
    "lagrangianFieldValue": {
        "type": "lagrangianFieldValue",
        "libs": ["lagrangianFunctionObjects"],
        "required_keys": ["cloud", "fields"],
        "template": """
    {name}
    {{
        type            lagrangianFieldValue;
        libs            (lagrangianFunctionObjects);
        cloud           {cloud};
        fields          ({fields});
        writeControl    writeTime;
    }}
    """
    },
    "lagrangianDistribution": {
        "type": "lagrangianDistribution",
        "libs": ["lagrangianFunctionObjects"],
        "required_keys": ["cloud", "field"],
        "template": """
    {name}
    {{
        type            lagrangianDistribution;
        libs            (lagrangianFunctionObjects);
        cloud           {cloud};
        field           {field};
        nBins           100;
        writeControl    writeTime;
    }}
    """
    },
    "cloudInfo": {
        "type": "cloudInfo",
        "libs": ["lagrangianFunctionObjects"],
        "required_keys": ["cloud"],
        "template": """
    {name}
    {{
        type            cloudInfo;
        libs            (lagrangianFunctionObjects);
        cloud           {cloud};
        writeControl    writeTime;
    }}
    """
    }
}
