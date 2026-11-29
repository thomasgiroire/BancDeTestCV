#!/usr/bin/env python3
"""Test d'endurance d'insertion/retrait de carte utilisant `BenchController`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from banc_test.cli import cmd_endurance


def main() -> int:
    parser = argparse.ArgumentParser(description="Test d'endurance d'insertion/retrait de carte")
    parser.add_argument("--port", default=None, help="Port série Arduino")
    parser.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente du lecteur (défaut: 1)")
    parser.add_argument("--cycles", type=int, default=20, help="Nombre de cycles d'endurance (défaut: 20)")
    parser.add_argument("--margin", type=int, default=0, help="Marge supplémentaire en degrés (défaut: 0)")
    parser.add_argument("--settle", type=float, default=0.45, help="Pause après mouvement avant lecture (s)")
    parser.add_argument(
        "--max-retry-deg",
        type=int,
        default=3,
        help="Poussée dynamique supplémentaire max sur insert (défaut: 3°)",
    )
    parser.add_argument("--auto-adjust", action="store_true", help="Ajuster et mémoriser la marge en cas d'échec")
    args = parser.parse_args()
    return cmd_endurance(
        args.slot,
        args.port,
        args.cycles,
        args.margin,
        args.settle,
        args.max_retry_deg,
        args.auto_adjust,
    )


if __name__ == "__main__":
    sys.exit(main())
