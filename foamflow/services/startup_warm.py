"""FF-1116u (R11.14 A2 boot): start-up work moved off the GUI thread.

Opening a project froze the window for 1.1-1.3 s on a 3.8 M cell case, all of it
case-independent start-up work the GUI thread did on first use:

* the command registry (``commands.registry.default_registry``: imports every
  family, options_api introspection, schema attach); the navigator's first
  ``setCurrentMenu`` in ``MainWindow._projectOpened`` runs a command and so built it;
* the v13 option tables read from YAML on first use (turbulence, dynamic mesh);
* with ``--api``, the fastapi / pydantic / uvicorn imports of ``local_api.server``.

``start()`` (called from ``main._main`` while the splash is up) builds the same
objects in one daemon thread. Each is the module's own cached singleton, built by
the module's own function, so the answers are the ones the GUI thread would
have built: the registry does not depend on the project (built with no CoreDB at
all and with a default one gives the same 1005 operations, test_ff1116u). A GUI
call that comes while the thread is still building waits on the registry's own
lock instead of building a second one.

Thread rule: the thread starts after ``foamflow.main``'s imports (which import the
main window and coredb), so no module it imports makes a QObject in the worker
thread (test_ff1116u checks that no QObject ends up with the worker's affinity).

``FOAMFLOW_STARTUP_WARM=0`` switches it off (the GUI thread then builds on first use,
as before). Never raises.
"""
from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

_thread: threading.Thread | None = None
timings: dict = {}


def _registry() -> None:
    from foamflow.commands.registry import default_registry
    default_registry()


def _optionTables() -> None:
    from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
    if TurbulenceRegistry._instance is None:
        registry = TurbulenceRegistry()
        if TurbulenceRegistry._instance is None:      # the GUI thread did not make one meanwhile
            TurbulenceRegistry._instance = registry
    from foamflow.openfoam.v13.dynamic_mesh_options import get_dynamic_mesh_options_registry
    get_dynamic_mesh_options_registry()


_api = False


def _apiLibraries() -> None:
    """Third-party imports of local_api.server / routes_v1 only (no Qt in them); the
    GUI thread still imports and starts the FoamFlow modules itself."""
    if not _api:
        return
    import fastapi  # noqa: F401
    import fastapi.responses  # noqa: F401
    import starlette.exceptions  # noqa: F401
    import pydantic  # noqa: F401
    import uvicorn  # noqa: F401
    import uvicorn.lifespan.off  # noqa: F401
    from uvicorn.protocols.http.h11_impl import H11Protocol  # noqa: F401
    from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol  # noqa: F401
    import fastapi.routing  # noqa: F401
    import fastapi.utils  # noqa: F401
    import pydantic.v1  # noqa: F401 - fastapi imports it lazily while create_app builds the routes


STEPS = (('registry', _registry), ('option_tables', _optionTables), ('api_libraries', _apiLibraries))


def _run() -> None:
    for name, step in STEPS:
        t0 = time.perf_counter()
        try:
            step()
        except Exception:  # noqa: BLE001 - the GUI thread builds it on first use, as before
            logger.debug('start-up warm step %s failed', name, exc_info=True)
        timings[name] = round(time.perf_counter() - t0, 3)
    logger.info('start-up warm-up done: %s', timings)


def enabled() -> bool:
    return os.environ.get('FOAMFLOW_STARTUP_WARM', '1') != '0'


def start() -> threading.Thread | None:
    """Start the warm-up thread once (None when switched off)."""
    global _thread, _api
    if not enabled():
        return None
    if _thread is None:
        try:     # read on the GUI thread (launch flags and the setting)
            from foamflow.local_api import launch
            _api = bool(launch.wanted())
        except Exception:  # noqa: BLE001
            _api = False
        try:
            _thread = threading.Thread(target=_run, name='foamflow-startup-warm', daemon=True)
            _thread.start()
        except Exception:  # noqa: BLE001
            logger.debug('start-up warm-up not started', exc_info=True)
            _thread = None
    return _thread


def wait(timeout: float | None = None) -> bool:
    """For tests: True when the warm-up finished."""
    if _thread is None:
        return True
    _thread.join(timeout)
    return not _thread.is_alive()


# R11.24 S (start-up "Not Responding"): the configuration schema the first CoreDB compiles.
# createDB on the GUI thread compiled foamflow.cfg.xsd with xmlschema (1.5 s measured, GIL-bound pure
# Python that the GUI thread could not interleave with anything), and the first chart id written while
# the main window is built walked the same XSD for the child orders (0.35 s). Both are the module's own
# cached answers (coredb._sharedXsdSchema is locked: a GUI call that comes first, or meanwhile, builds or
# waits for the one schema; _xsd_child_orders is a pure function of the file, so a race only builds the
# same tables twice). They are built first, before the registry, because createDB needs them first.
# Appended so no register-cited line moves (FF-H712).
def _coredbSchema() -> None:
    from foamflow.coredb import coredb
    from resources import resource
    coredb._sharedXsdSchema(resource.file(coredb._CoreDB.XSD_PATH))
    coredb._xsd_child_orders()


STEPS = (('coredb_schema', _coredbSchema),) + STEPS
