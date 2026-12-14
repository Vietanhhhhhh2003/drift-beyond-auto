"""Compatibility entry point; implementation: drift_beyond.infrastructure.media."""
import sys
from drift_beyond.infrastructure import media as _implementation

if __name__ == "__main__":
    pass
else:
    sys.modules[__name__] = _implementation
