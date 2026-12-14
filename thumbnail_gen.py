"""Compatibility entry point; implementation: drift_beyond.rendering.thumbnail."""
import sys
from drift_beyond.rendering import thumbnail as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
