"""Compatibility entry point; implementation: drift_beyond.infrastructure.localization."""
import sys
from drift_beyond.infrastructure import localization as _implementation

if __name__ == "__main__":
    pass
else:
    sys.modules[__name__] = _implementation
