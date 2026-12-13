#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UI2 A7 / W2_COLOUR: kept as the import path of the colour-scale controls.

The implementation moved to ``foamflow.view.widgets.colour_field`` (PKG-09: one
colour input everywhere); this module only re-exports it.
"""
from foamflow.view.widgets.colour_field import (                # noqa: F401
    HEX_PATTERN, HexEdit, HexField, connectThemeChanged, hexFieldFor, pairedWithHex,
    swatchStyleSheet, tokenHex)
