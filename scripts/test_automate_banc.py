#!/usr/bin/env python3
"""Simulateur d'automate de test (type Gherkin) pilotant le binaire autonome `banc-cv` en mode `--no-reader`.

Principe démontré (fidèle au banc de test réel) :
  1. `banc-cv` est exécuté en sous-processus avec `--no-reader --json` :
     il pilote UNIQUEMENT le servomoteur et ne touche jamais au lecteur PC/SC.
  2. L'automate de test (ici simulé par la lecture du lecteur côté appelant) vérifie
     lui-même l'état de la carte après chaque commande du servo.
  3. Si l'automate constate que la carte n'est pas encore lisible (ou pas encore retirée),
     il pilote lui-même le rattrapage dynamique en rappelant `banc-cv` avec `--extra-deg 1..3`.

Usage :
  .venv/bin/python scripts/test_automate_banc.py --slot 2 --cycles 2
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent


def default_binary_path() -> Path:
    exe_name = "banc-cv.exe" if os.name == "nt" else "banc-cv"
    return REPO_ROOT / "dist" / exe_name


class TestBenchAutomaton:
    """Simule la couche logicielle Gherkin du banc de test appelant le binaire `banc-cv`."""

    def __init__(
        self,
        binary_path: Path,
        slot: int,
        calibration_path: Optional[Path] = None,
        port: Optional[str] = None,
        timeout_sec: float = 20.0,
    ) -> None:
        self.binary_path = binary_path
        self.slot = slot
        self.calibration_path = calibration_path
        self.port = port
        self.timeout_sec = timeout_sec

    def _call_binary(self, subcommand: str, extra_args: Optional[list[str]] = None) -> tuple[int, dict[str, Any], float]:
        cmd = [str(self.binary_path), subcommand, "--no-reader", "--json"]
        if subcommand in ("insert", "remove", "rest"):
            cmd.extend(["--slot", str(self.slot)])
        if self.calibration_path is not None:
            cmd.extend(["--calibration", str(self.calibration_path)])
        if self.port:
            cmd.extend(["--port", self.port])
        if extra_args:
            cmd.extend(extra_args)

        t0 = time.monotonic()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout_sec, check=False)
        elapsed = time.monotonic() - t0

        raw_out = (proc.stdout or "").strip()
        if not raw_out.startswith("{"):
            raise RuntimeError(
                f"Sortie non-JSON de {' '.join(cmd)} (code {proc.returncode}): "
                f"stdout={raw_out!r} stderr={proc.stderr!r}"
            )
        return proc.returncode, json.loads(raw_out), elapsed

    def check_software_reader_state(self) -> tuple[bool, str]:
        """Simule le logiciel métier du banc qui possède le lecteur et renvoie l'état de la carte."""
        sys.path.insert(0, str(REPO_ROOT))
        from banc_test.hardware.reader import SmartCardReader

        reader = SmartCardReader(slot=self.slot)
        return reader.is_readable()

    def step_check_bench_ready(self) -> dict[str, Any]:
        """Hook BeforeAll : vérifie Arduino + calibration sans toucher au lecteur PC/SC."""
        code, payload, dt = self._call_binary("status")
        assert code == 0 and payload.get("ok"), f"Banc non prêt : {payload}"
        assert payload.get("reader_checked") is False, "status aurait dû ignorer PC/SC (--no-reader)"
        assert payload.get("calibration_exists"), f"Calibration absente : {payload.get('calibration_path')}"
        print(
            f"  [BeforeAll] ✔ Binaire {payload['version']} prêt "
            f"(Arduino={payload['arduino']['port']}, reader_checked={payload['reader_checked']}, {dt:.2f}s)"
        )
        return payload

    def step_remove_card_with_delegated_check(self, max_extra_deg: int = 2) -> tuple[bool, int]:
        """Step Gherkin 'Quand je retire la carte' : pilote le servo puis vérifie côté logiciel."""
        for extra in range(0, max_extra_deg + 1):
            extra_args = ["--extra-deg", str(extra)] if extra > 0 else []
            code, payload, dt = self._call_binary("remove", extra_args)
            assert code == 0 and payload.get("ok"), f"Erreur commande remove : {payload}"
            assert payload.get("reader_checked") is False, "banc-cv ne doit pas lire PC/SC en mode --no-reader"

            # L'automate vérifie l'état via son propre accès au lecteur (logiciel métier)
            readable, _ = self.check_software_reader_state()
            if not readable:
                print(
                    f"  [Step REMOVE] ✔ Servo={payload['used_angle']}° (extra=-{extra}°, {dt:.2f}s) "
                    f"→ Contrôle logiciel banc : CARTE ABSENTE"
                )
                return True, extra
            print(
                f"  [Step REMOVE] ↻ Encore lisible après {payload['used_angle']}° → retry automate (--extra-deg {extra + 1})"
            )
        return False, max_extra_deg

    def step_insert_card_with_delegated_check(self, max_extra_deg: int = 3) -> tuple[bool, str, int]:
        """Step Gherkin 'Quand j'insère la carte' : pilote le servo puis vérifie ATR côté logiciel."""
        for extra in range(0, max_extra_deg + 1):
            extra_args = ["--extra-deg", str(extra)] if extra > 0 else []
            code, payload, dt = self._call_binary("insert", extra_args)
            assert code == 0 and payload.get("ok"), f"Erreur commande insert : {payload}"
            assert payload.get("reader_checked") is False, "banc-cv ne doit pas lire PC/SC en mode --no-reader"

            # L'automate vérifie l'état via son propre accès au lecteur (logiciel métier)
            readable, atr = self.check_software_reader_state()
            if readable and atr:
                print(
                    f"  [Step INSERT] ✔ Servo={payload['used_angle']}°→90° (extra=+{extra}°, {dt:.2f}s) "
                    f"→ Contrôle logiciel banc : LISIBLE (ATR: {atr})"
                )
                return True, atr, extra
            print(
                f"  [Step INSERT] ↻ Non lisible après {payload['used_angle']}° → retry automate (--extra-deg {extra + 1})"
            )
        return False, "", max_extra_deg


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Script automate de test pilotant le binaire `banc-cv` en mode `--no-reader`."
    )
    parser.add_argument("--binary", type=Path, default=default_binary_path(), help="Chemin du binaire banc-cv")
    parser.add_argument("--slot", type=int, default=2, choices=[1, 2], help="Fente à tester (défaut: 2)")
    parser.add_argument(
        "--calibration",
        type=Path,
        default=REPO_ROOT / "calibration.json",
        help="Fichier calibration.json à utiliser",
    )
    parser.add_argument("--port", default=None, help="Port série Arduino (défaut: auto)")
    parser.add_argument("--cycles", type=int, default=2, help="Nombre de scénarios Retrait→Insertion (défaut: 2)")
    args = parser.parse_args()

    if not args.binary.exists():
        print(f"ERREUR : binaire introuvable ({args.binary}). Lancez `python packaging/build_release.py`.", file=sys.stderr)
        return 2

    print(f"\n🤖 AUTOMATE DE TEST — Binaire : {args.binary} | Slot : {args.slot} | Mode : --no-reader")
    print("=" * 78)

    automaton = TestBenchAutomaton(
        binary_path=args.binary,
        slot=args.slot,
        calibration_path=args.calibration if args.calibration.exists() else None,
        port=args.port,
    )

    automaton.step_check_bench_ready()

    passed = 0
    t_start = time.monotonic()
    for idx in range(1, args.cycles + 1):
        print(f"\nScénario {idx}/{args.cycles} : Retrait physique puis insertion physique de la carte (fente {args.slot})")
        rem_ok, _ = automaton.step_remove_card_with_delegated_check()
        ins_ok, _, _ = automaton.step_insert_card_with_delegated_check()
        if rem_ok and ins_ok:
            passed += 1
            print(f"  => SCÉNARIO {idx} : PASS ✔")
        else:
            print(f"  => SCÉNARIO {idx} : FAIL ✘")

    elapsed = time.monotonic() - t_start
    print("\n" + "=" * 78)
    print(f"Bilan automate : {passed}/{args.cycles} scénarios PASS en {elapsed:.1f}s")
    return 0 if passed == args.cycles else 1


if __name__ == "__main__":
    raise SystemExit(main())
