"""Permet l'exécution via `python -m banc_test`."""

from __future__ import annotations

import sys
from banc_test.cli import main

if __name__ == "__main__":
    sys.exit(main())
