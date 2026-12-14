"""Compatibility entry point; implementation: drift_beyond.rendering.documentary."""
import sys
from drift_beyond.rendering import documentary as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
