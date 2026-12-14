"""Compatibility entry point; implementation: drift_beyond.application.reporting."""
import sys
from drift_beyond.application import reporting as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
