"""Lets ``python -m emberlang`` behave like the ``ember`` command."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
