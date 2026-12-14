"""Compatibility entry point; implementation: drift_beyond.rendering.mascot."""
import sys
from drift_beyond.rendering import mascot as _implementation

if __name__ == "__main__":
    pass
else:
    sys.modules[__name__] = _implementation
