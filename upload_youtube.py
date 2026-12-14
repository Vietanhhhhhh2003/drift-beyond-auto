"""Compatibility entry point; implementation: drift_beyond.infrastructure.youtube."""
import sys
from drift_beyond.infrastructure import youtube as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
