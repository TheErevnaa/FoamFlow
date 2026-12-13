# -*- coding: utf-8 -*-
"""FoamFlow material library service (read-only shipped library + user library + classic).

numpy + json only; never imports CoolProp or Qt. Contract: API.md in this folder.
"""
from .bibtex import BibEntry, parse_bibtex
from .catalog import SOLVER_FAMILIES, CatalogItem, MaterialCatalog, default_catalog, reset_default_catalog
from .entry import (CATEGORIES, DEFAULT_TOLERANCE, GRADES, GROUPS, SCHEMA, SOURCE_CLASSIC, SOURCE_SHIPPED,
                    SOURCE_USER, DataPoints, IsobarInfo, LibraryDataError, LibraryModel, MaterialEntry,
                    ModelChoice, Reference, Table1D, Table2D)
from .user_library import UserLibrary, UserLibraryError, UserMaterialSpec, make_id

__all__ = [
    'BibEntry', 'parse_bibtex', 'SOLVER_FAMILIES', 'CatalogItem', 'MaterialCatalog', 'default_catalog',
    'reset_default_catalog', 'CATEGORIES', 'DEFAULT_TOLERANCE', 'GRADES', 'GROUPS', 'SCHEMA', 'SOURCE_CLASSIC',
    'SOURCE_SHIPPED', 'SOURCE_USER', 'DataPoints', 'IsobarInfo', 'LibraryDataError', 'LibraryModel',
    'MaterialEntry', 'ModelChoice', 'Reference', 'Table1D', 'Table2D', 'UserLibrary', 'UserLibraryError',
    'UserMaterialSpec', 'make_id',
]
