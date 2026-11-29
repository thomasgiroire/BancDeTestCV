#!/usr/bin/env python3
"""Adaptateur CLI unitaire (`insert` / `remove` / `rest`) utilisant `banc_test`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

# Permet l'exécution directe sans installation préalable du package
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from banc_test.cli import cmd_move


def main() -> int:
    parser = argparse.ArgumentParser(description="Positionner la carte (insert / remove / rest)")
    parser.add_argument("action", choices=["insert", "remove", "rest"], help="Position cible")
    parser.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente du lecteur (défaut: 1)")
    parser.add_argument("--port", default=None, help="Port série Arduino")
    parser.add_argument(
        "--max-retry-deg",
        type=int,
        default=3,
        help="Poussée dynamique supplémentaire max sur insert en cas d'échec (défaut: 3°)",
    )
    args = parser.parse_args()
    return cmd_move(args.action, args.slot, args.port, args.max_retry_deg)


if __name__ == "__main__":
    sys.exit(main())
