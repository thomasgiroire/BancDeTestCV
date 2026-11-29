#!/usr/bin/env python3
"""Moniteur temps réel de présence/lisibilité des cartes utilisant `banc_test`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from banc_test.cli import cmd_monitor


def main() -> int:
    parser = argparse.ArgumentParser(description="Moniteur temps réel des fentes du lecteur de carte")
    parser.add_argument("--interval", type=float, default=0.2, help="Intervalle de sondage en secondes (défaut: 0.2)")
    parser.add_argument("--once", action="store_true", help="Affiche l'état initial et quitte")
    args = parser.parse_args()
    return cmd_monitor(args.interval, args.once)


if __name__ == "__main__":
    sys.exit(main())
