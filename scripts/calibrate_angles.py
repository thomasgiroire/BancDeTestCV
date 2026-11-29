#!/usr/bin/env python3
"""Point d'entrée script de la calibration automatique utilisant `banc_test`."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from banc_test.calibration_runner import run_calibration_cli


if __name__ == "__main__":
    sys.exit(run_calibration_cli())
