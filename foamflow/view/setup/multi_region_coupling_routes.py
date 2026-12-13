# -*- coding: utf-8 -*-
"""R-SOL (one code path; owner's answer, 2026-11-18): the Multi-Region Coupling page's Create
Baffles Now calls ``mesh_interfaces.baffles.create``, the operation an API client calls.

The operation sends createBaffles' output to the Console (the sink the page used) and returns the
result; the page shows it as before: the button is off while the tool runs and follows the
workflow's Enabled box after, the status line shows the result's sentence (or the first sentence
of a refused baffle). The runner (``runner`` or the page's ``_baffleRunner``) reaches the operation
through its test seam (``mesh_interfaces.ops.runner_seam``). With no project open the page's former
body (``createBafflesNowLocal``) runs. Imported at the tail of ``multi_region_coupling_page``."""
from __future__ import annotations

from foamflow.view.setup.multi_region_coupling_page import MultiRegionCouplingPage


def _baffleResult(out: dict):
    """The operation's result as the service's BaffleResult (what the page returned before)."""
    from pathlib import Path
    from foamflow.services.create_baffles import BaffleResult
    return BaffleResult(ok=out['ok'], status=out['status'], message=out['message'], returncode=out['returncode'],
                        argv=list(out['argv']), backupPath=Path(out['backup']) if out['backup'] else None,
                        restored=out['restored'], added=list(out['added']), log=out['log'])


async def _MultiRegionCouplingPage_createBafflesNow_routed(self, runner=None):
    """Save the shown region's baffles, then mesh_interfaces.baffles.create. Returns the result."""
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return await self.createBafflesNowLocal(runner)
    from foamflow.commands import session
    from foamflow.commands.errors import PreconditionFailed
    from foamflow.commands.mesh_interfaces import ops as mesh_interfaces
    rname = self._regionSelector.currentData()
    if rname is None or not self._saveBaffleWorkflow(rname):   # FF-0838: a refused save runs nothing
        return None
    self._baffleEditor.baffleCreateNowButton.setEnabled(False)
    try:
        with mesh_interfaces.runner_seam(runner or self._baffleRunner):
            out = await session().call_async('mesh_interfaces.baffles.create', {'region': rname})
    except PreconditionFailed as e:      # a baffle the dialog would refuse: its first sentence
        self._baffleEditor.setCreateStatus(e.message)
        return None
    finally:
        self._baffleEditor.baffleCreateNowButton.setEnabled(self._baffleEditor.baffleWorkflowEnabled.isChecked())
    res = _baffleResult(out)
    self._baffleEditor.setCreateStatus(res.message)
    return res


MultiRegionCouplingPage.createBafflesNow = _MultiRegionCouplingPage_createBafflesNow_routed
