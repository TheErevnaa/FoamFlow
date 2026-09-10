#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.base.region.regions_cache import regionCache


class CacheManager:
    @staticmethod
    def load():
        regionCache.load()
        from foamflow.base.event_bus import EventBus
        # Idempotent: load() runs on every project open, but the EventBus and
        # regionCache are process-global singletons, so a prior connection
        # survives. Without this, the second open raises "Already connected" and
        # leaves the Case Loading dialog stranded. Disconnect-then-connect
        # guarantees exactly one subscription regardless of prior state.
        signal = EventBus().onConfigChanged
        try:
            signal.disconnect(regionCache.reload)
        except AssertionError:
            pass  # was not connected yet
        signal.connect(regionCache.reload)