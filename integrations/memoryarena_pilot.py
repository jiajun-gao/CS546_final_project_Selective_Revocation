"""Expose the package pilot at the original development entry point."""

import sys

from selective_revocation.memoryarena import pilot

if __name__ == "__main__":
    pilot.main()
else:
    sys.modules[__name__] = pilot
