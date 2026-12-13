# -*- coding: utf-8 -*-
"""Family ``materials``: the Materials page, its cards, the Add Material
dialog and the Mixture dialog (stream S3, work package S3-2).

``cards.py`` holds the page's removes and the Add Material dialog's adds;
``mixture.py`` the Mixture dialog's rule;
``library.py`` what the library browser shows (filters, details, plot);
``userfiles.py`` the user's own library and the classic database file;
``material.py`` the Material dialog's library actions (S3-1 part a);
``properties.py`` the Material dialog's OK and what it hosts (S3-1 part b);
``specdata.py`` the plain-data form of a user library spec;
``coverage.py`` says which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import cards, library, material, mixture, properties, userfiles
    registry.add_operations(cards.operations())
    registry.add_operations(mixture.operations())
    registry.add_operations(library.operations())
    registry.add_operations(userfiles.operations())
    registry.add_operations(material.operations())
    registry.add_operations(properties.operations())
