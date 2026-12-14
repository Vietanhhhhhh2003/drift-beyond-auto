"""Compatibility entry point; implementation: drift_beyond.application.long_pipeline."""
import sys
from drift_beyond.application import long_pipeline as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
