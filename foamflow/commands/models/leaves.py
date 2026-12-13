# -*- coding: utf-8 -*-
"""Read / write one optional string leaf (R2-fix5 GFVM, MA-069/070/071).

Moved from ``foamflow/view/setup/models/optional_leaf.py`` (work package
S1-5), which re-exports both functions for the views that read with them.
The leaf is absent from a project that never set it, so a blank value on an
absent leaf writes nothing (the XML of an untouched project is unchanged).
Commands call these inside their own transaction.
"""
from __future__ import annotations

from xml.sax.saxutils import escape


def read_optional_leaf(db, xpath):
    try:
        return db.getValue(xpath) or ''
    except (LookupError, ValueError, TypeError):
        return ''


def write_optional_leaf(db, parent_xpath, tag, text, label=None):
    text = (text or '').strip()
    path = f'{parent_xpath}/{tag}'
    if db.exists(path):
        db.setValue(path, text, label or tag)
    elif text:
        db.addElementFromString(
            parent_xpath, f'<{tag} xmlns="https://foamflow.org">{escape(text)}</{tag}>')
