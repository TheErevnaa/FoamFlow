#!/usr/bin/env python
# -*- coding: utf-8 -*-


import weakref
from typing import Callable

from foamflow_core.sync_signal import SyncSignal


class ConsensusSignal(SyncSignal):
    def connect(self, func: Callable[..., bool], obj=None):
        if func in self._callbacks:
            raise AssertionError('Already connected')

        if obj is not None:
            self._callbacks[func] = weakref.ref(obj)
        else:
            self._callbacks[func] = None

    def emit(self, *args, **kwargs) -> bool:
        if len(args) != len(self._types):
            raise AssertionError('Wrong number of Parameters')

        for arg, type_ in zip(args, self._types):
            if not isinstance(arg, type_):
                raise AssertionError('Wrong parameter type')

        dead = []
        # FF-0914: a snapshot, so a callback may connect or disconnect while the signal is emitted
        for cb, wref in list(self._callbacks.items()):
            if cb not in self._callbacks:   # disconnected by an earlier callback of this emit
                continue
            if wref is None or wref() is not None:
                if not cb(*args, **kwargs):
                    return False
            else:
                dead.append(cb)

        for cb in dead:
            self._callbacks.pop(cb, None)

        return True


def main():
    signal = ConsensusSignal(str, int)
    signal.emit('test', 1)

    signal = ConsensusSignal(str)
    signal.emit('test')

    signal = ConsensusSignal()
    signal.emit()


if __name__ == '__main__':
    main()
