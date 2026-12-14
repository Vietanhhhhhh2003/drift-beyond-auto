"""Compatibility entry point; implementation: drift_beyond.rendering.ambient."""
import sys
from drift_beyond.rendering import ambient as _implementation

if __name__ == "__main__":
    pass
else:
    sys.modules[__name__] = _implementation
