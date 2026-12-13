# -*- coding: utf-8 -*-
"""The local API: programs on this PC read and change the project that is open
in the window, through the command layer (``foamflow.commands``).

Off by default. It is switched on for one launch with ``--api`` (or
``--api-attach``), or for every launch by the setting
``AppSettings.getLocalApiEnabled()``. When it is on, the window serves the
``/v1`` routes (``routes_v1.py``) on 127.0.0.1 at a random port, with a fresh
random token for every launch, and writes a discovery file only this user
should read (``discovery.py``). Developer reference:
planning/app_api/TRANSPORT.md.

Modules that load the web libraries (``server.py``, ``routes_v1.py``) are
imported only when the API is switched on. Importing this package, or
``launch``, ``discovery``, ``allow_roots``, ``envelope`` or ``bridge``, loads
neither fastapi nor uvicorn, so the window starts normally when they are not
installed.
"""
