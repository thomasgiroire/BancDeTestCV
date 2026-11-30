"""Pilote série pour le microcontrôleur Arduino (Elegoo UNO R3 + servomoteur SG90)."""

from __future__ import annotations

import glob
import os
import time
from typing import Any, Optional
import serial
from serial.tools import list_ports

MIN_SAFE_ANGLE = 10
MAX_SAFE_ANGLE = 170
REST_ANGLE = 90
DEFAULT_BAUD = 9600
BOOT_WAIT_SECONDS = 2.2
VALID_CARD_STATES = ("UNKNOWN", "INSERTED", "REMOVED", "PARTIAL")

# VID USB courants pour Arduino UNO R3 / Elegoo UNO R3 (ATmega16U2, CH340, CP210x, FTDI)
ARDUINO_USB_VIDS = {0x2341, 0x2A03, 0x1A86, 0x10C4, 0x0403}
ARDUINO_KEYWORDS = ("arduino", "elegoo", "usbmodem", "usbserial", "usb-serial", "usb serial", "ch340", "cp210")


class ServoError(RuntimeError):
    """Erreur matérielle ou protocole renvoyée par le firmware Arduino."""


def _normalize_macos_port(device: str) -> str:
    """Sur macOS, privilégie `/dev/cu.*` à `/dev/tty.*` pour éviter le blocage DCD."""
    if device.startswith("/dev/tty."):
        cu_dev = "/dev/cu." + device[len("/dev/tty.") :]
        if os.path.exists(cu_dev):
            return cu_dev
    return device


def find_arduino_port() -> Optional[str]:
    """Détecte automatiquement le port série de l'Arduino sur macOS, Windows (`COM*`) et Linux."""
    env_port = os.environ.get("BANC_CV_PORT", "").strip()
    if env_port:
        return env_port

    try:
        detected = list(list_ports.comports())
    except Exception:
        detected = []

    prioritized: list[str] = []
    for info in detected:
        dev = getattr(info, "device", "") or ""
        if not dev:
            continue
        vid = getattr(info, "vid", None)
        meta = " ".join(
            str(getattr(info, attr, "") or "")
            for attr in ("description", "manufacturer", "product", "hwid", "device")
        ).lower()
        if (vid in ARDUINO_USB_VIDS) or any(kw in meta for kw in ARDUINO_KEYWORDS):
            prioritized.append(_normalize_macos_port(dev))

    if prioritized:
        # Dédupliquer tout en conservant l'ordre trié
        return sorted(set(prioritized))[0]

    # Fallback par motifs de périphériques Unix
    ports = sorted(
        glob.glob("/dev/cu.usbmodem*")
        + glob.glob("/dev/cu.usbserial*")
        + glob.glob("/dev/ttyACM*")
        + glob.glob("/dev/ttyUSB*")
    )
    return ports[0] if ports else None


def clamp_safe_angle(angle: int) -> int:
    """Borne un angle dans la plage mécanique sûre du SG90 [10°..170°]."""
    return max(MIN_SAFE_ANGLE, min(MAX_SAFE_ANGLE, int(angle)))


class ServoDriver:
    """Gestionnaire de session série avec le firmware `banc_test_servo.ino`."""

    def __init__(
        self,
        port: Optional[str] = None,
        baud: int = DEFAULT_BAUD,
        timeout: float = 2.0,
        boot_wait: float = BOOT_WAIT_SECONDS,
    ) -> None:
        self.port = port or find_arduino_port()
        self.baud = baud
        self.timeout = timeout
        self.boot_wait = boot_wait
        self._ser: Optional[serial.Serial] = None
        self.startup_messages: list[str] = []

    def open(self) -> "ServoDriver":
        if self._ser is not None and self._ser.is_open:
            return self
        if not self.port:
            raise ServoError(
                "Aucun port Arduino détecté (USB/COM). Branchez l'Arduino ou précisez --port / BANC_CV_PORT."
            )
        try:
            self._ser = serial.Serial(self.port, self.baud, timeout=self.timeout)
        except serial.SerialException as exc:
            raise ServoError(f"Impossible d'ouvrir {self.port} : {exc}") from exc

        # L'ouverture DTR réinitialise l'UNO R3 : attente unique du démarrage
        if self.boot_wait > 0:
            time.sleep(self.boot_wait)
        self.startup_messages = self._drain_lines()
        return self

    def close(self) -> None:
        if self._ser is not None:
            try:
                if self._ser.is_open:
                    self._ser.close()
            finally:
                self._ser = None

    def __enter__(self) -> "ServoDriver":
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _require_open(self) -> serial.Serial:
        if self._ser is None or not self._ser.is_open:
            raise ServoError("La connexion série Arduino n'est pas ouverte.")
        return self._ser

    def _drain_lines(self) -> list[str]:
        ser = self._require_open()
        lines: list[str] = []
        while ser.in_waiting > 0:
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if line:
                lines.append(line)
        return lines

    def _read_line(self, wait_timeout: float = 5.0) -> str:
        ser = self._require_open()
        deadline = time.time() + wait_timeout
        while time.time() < deadline:
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if line:
                return line
        raise ServoError(f"Timeout ({wait_timeout:.1f}s) en attente de réponse Arduino.")

    def send_raw(self, command: str, wait_timeout: float = 5.0) -> str:
        """Envoie une commande brute et retourne la première ligne de réponse non vide."""
        ser = self._require_open()
        self._drain_lines()
        ser.write(f"{command.strip()}\n".encode("utf-8"))
        ser.flush()

        deadline = time.time() + wait_timeout
        while time.time() < deadline:
            line = ser.readline().decode("utf-8", errors="replace").strip()
            if line:
                return line
        raise ServoError(f"Timeout en attente de réponse pour '{command}'.")

    def set_angle(self, angle: int) -> int:
        """Déplace progressivement le servo vers `angle` (borné entre 10° et 170°)."""
        safe = clamp_safe_angle(angle)
        resp = self.send_raw(f"ANGLE:{safe}", wait_timeout=6.0)
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur ANGLE:{safe} -> {resp}")
        if resp.startswith("OK:ANGLE:"):
            try:
                return int(resp.split(":")[-1])
            except ValueError:
                return safe
        return safe

    def move(self, angle: int, step_ms: int = 10) -> tuple[int, int]:
        """Déplace le servo vers `angle` avec une vitesse contrôlée (`step_ms=0` = vitesse max SG90)."""
        safe = clamp_safe_angle(angle)
        clamped_step = max(0, min(100, int(step_ms)))
        resp = self.send_raw(f"MOVE:{safe}:{clamped_step}", wait_timeout=8.0)
        if resp == "ERR:COMMANDE_INCONNUE":
            t0 = time.monotonic()
            reached = self.set_angle(safe)
            return reached, int(round((time.monotonic() - t0) * 1000))
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur MOVE:{safe}:{clamped_step} -> {resp}")
        reached = safe
        elapsed_ms = 0
        if resp.startswith("OK:MOVE:"):
            parts = resp.split(":")
            if len(parts) >= 3:
                try:
                    reached = int(parts[2])
                except ValueError:
                    pass
            for part in parts[3:]:
                if part.startswith("ELAPSED_MS="):
                    try:
                        elapsed_ms = int(part.split("=", 1)[1])
                    except ValueError:
                        pass
        return reached, elapsed_ms

    def tear(self, angle: int, delay_ms: int = 0, wait: bool = True) -> dict[str, Any]:
        """Exécute ou programme un arrachage rapide (`step_ms=0`) côté UNO R3."""
        safe = clamp_safe_angle(angle)
        delay = max(0, min(60_000, int(delay_ms)))
        resp = self.send_raw(f"TEAR:{safe}:{delay}", wait_timeout=6.0)
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur TEAR:{safe}:{delay} -> {resp}")

        if resp.startswith("OK:TEAR:"):
            elapsed_ms = 0
            for part in resp.split(":")[3:]:
                if part.startswith("ELAPSED_MS="):
                    elapsed_ms = int(part.split("=", 1)[1])
            return {
                "angle": safe,
                "delay_ms": delay,
                "armed": False,
                "executed": True,
                "elapsed_ms": elapsed_ms,
            }

        if resp.startswith("OK:TEAR_ARMED:"):
            if not wait:
                return {
                    "angle": safe,
                    "delay_ms": delay,
                    "armed": True,
                    "executed": False,
                    "elapsed_ms": 0,
                }
            event_line = self._read_line(wait_timeout=(delay / 1000.0) + 5.0)
            if event_line.startswith("EVENT:TEAR_DONE:"):
                elapsed_ms = delay
                for part in event_line.split(":")[3:]:
                    if part.startswith("ELAPSED_MS="):
                        elapsed_ms = int(part.split("=", 1)[1])
                return {
                    "angle": safe,
                    "delay_ms": delay,
                    "armed": False,
                    "executed": True,
                    "elapsed_ms": elapsed_ms,
                }
            raise ServoError(f"Événement inattendu après TEAR_ARMED : {event_line}")

        raise ServoError(f"Réponse TEAR inattendue : {resp}")

    def abort(self) -> bool:
        """Annule un arrachage programmé (`TEAR` avec `delay_ms > 0`) avant déclenchement."""
        resp = self.send_raw("ABORT")
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur ABORT -> {resp}")
        return resp.endswith("CANCELLED=1")

    def glitch(
        self,
        out_angle: int,
        hold_ms: int,
        in_angle: int,
        rest_angle: int = REST_ANGLE,
    ) -> dict[str, Any]:
        """Arrachage rapide + maintien `hold_ms` + réinsertion et retour repos (scénario micro-coupure)."""
        safe_out = clamp_safe_angle(out_angle)
        safe_in = clamp_safe_angle(in_angle)
        safe_rest = clamp_safe_angle(rest_angle)
        hold = max(20, min(10_000, int(hold_ms)))
        timeout = (hold / 1000.0) + 8.0
        resp = self.send_raw(f"GLITCH:{safe_out}:{hold}:{safe_in}:{safe_rest}", wait_timeout=timeout)
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur GLITCH -> {resp}")
        elapsed_ms = hold
        for part in resp.split(":"):
            if part.startswith("ELAPSED_MS="):
                try:
                    elapsed_ms = int(part.split("=", 1)[1])
                except ValueError:
                    pass
        return {
            "out_angle": safe_out,
            "in_angle": safe_in,
            "rest_angle": safe_rest,
            "hold_ms": hold,
            "elapsed_ms": elapsed_ms,
        }

    def set_card_state(self, state: str, *, strict: bool = False) -> str:
        """Met à jour l'état théorique de la carte dans l'UNO R3 (RAM + EEPROM conditionnelle)."""
        normalized = state.strip().upper()
        if normalized not in VALID_CARD_STATES:
            raise ValueError(f"État carte invalide '{state}'. Attendus : {VALID_CARD_STATES}")
        resp = self.send_raw(f"SET_STATE:{normalized}")
        if resp == "ERR:COMMANDE_INCONNUE" and not strict:
            return normalized
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur SET_STATE:{normalized} -> {resp}")
        return normalized

    def reset_card_state(self) -> str:
        """Réinitialise l'état théorique de la carte à UNKNOWN (RAM + EEPROM)."""
        resp = self.send_raw("RESET_STATE")
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur RESET_STATE -> {resp}")
        return "UNKNOWN"

    def set_rest_angle(self, angle: int) -> bool:
        """Mémorise l'angle de repos dans l'UNO (EEPROM) : le servo y retourne à chaque démarrage de la carte.

        Retourne False avec un firmware ancien (commande inconnue : reflasher avec `banc-cv flash-firmware`).
        """
        safe = clamp_safe_angle(angle)
        resp = self.send_raw(f"SET_REST:{safe}")
        if resp == "ERR:COMMANDE_INCONNUE":
            return False
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur SET_REST:{safe} -> {resp}")
        return True

    def rest(self) -> int:
        """Place le servo en position neutre de repos (90°)."""
        return self.set_angle(REST_ANGLE)

    def detach(self) -> None:
        """Coupe immédiatement le signal PWM du servomoteur."""
        resp = self.send_raw("DETACH")
        if resp.startswith("ERR:"):
            raise ServoError(f"Erreur firmware sur DETACH -> {resp}")

    def ping(self) -> bool:
        """Vérifie que le firmware répond bien PONG."""
        return self.send_raw("PING") == "PONG"

    @staticmethod
    def _parse_status_payload(payload: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for part in payload.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                key = k.strip().lower()
                val = v.strip()
                if key in ("attached", "pending"):
                    result[key] = val == "1"
                elif key == "card":
                    result[key] = val.upper()
                else:
                    try:
                        result[key] = int(val)
                    except ValueError:
                        result[key] = val
        return result

    def status(self) -> dict[str, Any]:
        """Lit l'état courant du firmware (`STATUS:ANGLE=90,ATTACHED=0,CARD=INSERTED,...`)."""
        resp = self.send_raw("STATUS")
        if not resp.startswith("STATUS:"):
            raise ServoError(f"Réponse STATUS inattendue : {resp}")
        return self._parse_status_payload(resp[len("STATUS:") :])

    def state(self) -> dict[str, Any]:
        """Interroge l'état théorique de la carte sur l'UNO R3 (`STATE` avec fallback `STATUS`)."""
        resp = self.send_raw("STATE")
        if resp == "ERR:COMMANDE_INCONNUE":
            st = self.status()
            st.setdefault("card", "UNKNOWN")
            return st
        if not resp.startswith("STATE:"):
            raise ServoError(f"Réponse STATE inattendue : {resp}")
        st = self._parse_status_payload(resp[len("STATE:") :])
        st.setdefault("card", "UNKNOWN")
        return st
