"""W3-B (GFX-C-07 / B-24): the one write path for results objects.

Results views (scaffold list, scaffold widgets, graphics list, scene tools,
oil-flow and particle panels) used to call the stores directly --
``ScaffoldsDB().addScaffold``, ``GraphicsDB().removeVisualReport``,
``graphic.saveToCoreDB()``.  They now call this service, so every create,
update and delete of a scaffold or visual report goes through one place
where a case-state check can live.

Each store method below owns its own ``with coredb.CoreDB():`` transaction
(and rolls the live object back on failure, see ScaffoldsDB.updateScaffold);
this service adds no second transaction around them.  The stores are looked
up at call time so a test that patches ``ScaffoldsDB``/``GraphicsDB`` at the
class still applies.
"""
from __future__ import annotations


def _scaffolds():
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    return ScaffoldsDB()


def _graphics():
    from foamflow.base.graphic.graphics_db import GraphicsDB
    return GraphicsDB()


class ResultsObjectsService:
    """Stateless; every method is a static entry point."""

    # ------------------------------------------------------------ scaffolds
    @staticmethod
    async def add_scaffold(scaffold):
        await _scaffolds().addScaffold(scaffold)

    @staticmethod
    async def update_scaffold(scaffold, draft):
        await _scaffolds().updateScaffold(scaffold, draft)

    @staticmethod
    async def remove_scaffold(scaffold):
        await _scaffolds().removeScaffold(scaffold)

    # ------------------------------------------------------- visual reports
    @staticmethod
    async def add_graphic(graphic):
        await _graphics().addVisualReport(graphic)

    @staticmethod
    async def remove_graphic(graphic):
        await _graphics().removeVisualReport(graphic)

    @staticmethod
    def save_graphic(graphic):
        """Persist a graphic's edited options (Graphic.saveToCoreDB wraps its
        own transaction)."""
        graphic.saveToCoreDB()
