"""Compatibility entry point; implementation: drift_beyond.application.content_generation."""
import sys
from drift_beyond.application import content_generation as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
