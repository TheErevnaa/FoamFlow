from abc import ABC

class DictWriter(ABC):
    """Base class for all target-specific dictionary writers."""

    @staticmethod
    def for_backend(v13_cls, _deprecated_cls=None):
        """Factory: return instance of the V13 writer.

        Args:
            v13_cls: The OpenFOAM v13 writer class to instantiate.
            _deprecated_cls: Unused, kept for call-site compatibility during transition.
        """
        return v13_cls()
