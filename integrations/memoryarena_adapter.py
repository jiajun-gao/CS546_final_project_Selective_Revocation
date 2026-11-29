"""Expose the MemoryArena tools at their original import path."""

import sys

from selective_revocation.memoryarena import read_tools

if __name__ == "__main__":
    read_tools.main()
else:
    sys.modules[__name__] = read_tools
