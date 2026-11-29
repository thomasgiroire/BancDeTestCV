#!/usr/bin/env python3
"""Script de test de connexion série avec l'Arduino Elegoo UNO R3 via `ServoDriver`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from banc_test.hardware.servo import ServoDriver, ServoError


def main() -> int:
    parser = argparse.ArgumentParser(description="Test de connexion série Arduino")
    parser.add_argument("--port", default=None, help="Port série (ex: /dev/cu.usbmodem2101)")
    parser.add_argument("--baud", type=int, default=9600, help="Vitesse en bauds (défaut: 9600)")
    parser.add_argument("--cmd", default=None, help="Commande optionnelle à envoyer (ex: STATUS, PING, EXT_OUT)")
    args = parser.parse_args()

    try:
        driver = ServoDriver(port=args.port, baud=args.baud)
        if not driver.port:
            print("ERREUR: Aucun port Arduino détecté (/dev/cu.usbmodem* ou /dev/cu.usbserial*).", file=sys.stderr)
            return 1

        print(f"Connexion à {driver.port} ({args.baud} bauds)...")
        with driver:
            if driver.startup_messages:
                print("Messages reçus au démarrage :")
                for line in driver.startup_messages:
                    print(f"  < {line}")
            else:
                print("Connexion établie (aucun message spontané reçu au démarrage).")

            if args.cmd:
                print(f"Envoi de la commande : {args.cmd}")
                resp = driver.send_raw(args.cmd)
                print(f"Réponse : {resp}")

        print("Test de connexion terminé avec succès.")
        return 0
    except ServoError as exc:
        print(f"ERREUR série : {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
