#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Generic key/value property serialization for Results display items.

Typed display items (contours, vectors, pathlines, particle tracks, clip,
threshold, ...) carry their per-type controls as a flat string->string dict.
This keeps the XML schema stable while the Results overhaul adds controls.

Pure lxml; no Qt, no VTK — unit-testable anywhere.
"""
from __future__ import annotations

from lxml import etree
from lxml.builder import ElementMaker

ns = 'https://foamflow.org'
nsmap = {'': ns}
_E = ElementMaker(namespace=ns)


def propsToElement(tag: str, props: dict) -> etree._Element:
    """Serialize a dict into <tag><property name="...">value</property>...</tag>."""
    e = _E(tag)
    for key in sorted(props):
        p = _E('property', str(props[key]))
        p.set('name', str(key))
        e.append(p)
    return e


def propsFromElement(parent: etree._Element, tag: str) -> dict:
    """Read dict back from <tag> child of parent. Missing tag -> {} (old projects)."""
    if parent is None:
        return {}
    e = parent.find(tag, namespaces=nsmap)
    if e is None:
        return {}
    props = {}
    for p in e.findall('property', namespaces=nsmap):
        name = p.get('name')
        if name:
            props[name] = p.text or ''
    return props


# typed accessors -------------------------------------------------------- #
def getBool(props: dict, key: str, default: bool = False) -> bool:
    v = props.get(key)
    if v is None:
        return default
    return str(v).strip().lower() in ('true', '1', 'yes', 'on')


def getFloat(props: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(props[key])
    except (KeyError, TypeError, ValueError):
        return default


def getInt(props: dict, key: str, default: int = 0) -> int:
    try:
        return int(float(props[key]))
    except (KeyError, TypeError, ValueError):
        return default


def getStr(props: dict, key: str, default: str = '') -> str:
    v = props.get(key)
    return default if v is None else str(v)


def getFloats(props: dict, key: str, default=(0.0, 0.0, 0.0)):
    """Comma-separated float tuple."""
    v = props.get(key)
    if not v:
        return tuple(default)
    try:
        return tuple(float(x) for x in str(v).split(','))
    except ValueError:
        return tuple(default)


def setFloats(props: dict, key: str, values):
    props[key] = ','.join(repr(float(x)) for x in values)
