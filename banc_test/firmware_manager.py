"""Gestion du firmware Arduino embarqué (extraction et téléversement via `arduino-cli`)."""

from __future__ import annotations

from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Optional

from banc_test.hardware.servo import ServoDriver, find_arduino_port

DEFAULT_FQBN = "arduino:avr:uno"
SKETCH_SUBPATH = Path("firmware") / "banc_test_servo" / "banc_test_servo.ino"
# Emplacement dans le paquet Python (pip / pipx / wheel / dépôt) : banc_test/firmware/banc_test_servo/banc_test_servo.ino
PACKAGE_SKETCH_PATH = Path(__file__).resolve().parent / SKETCH_SUBPATH


class FirmwareError(RuntimeError):
    """Erreur lors de la localisation ou du téléversement du firmware Arduino."""


def get_bundled_firmware_path() -> Path:
    """Localise `banc_test_servo.ino` : dans le paquet Python (pip/pipx/wheel/dépôt), dans `_MEIPASS` (PyInstaller) ou à côté du binaire."""
    candidates: list[Path] = [PACKAGE_SKETCH_PATH]

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / SKETCH_SUBPATH)

    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / SKETCH_SUBPATH)


    for candidate in candidates:
        if candidate.exists():
            return candidate

    raise FirmwareError(
        f"Sketch firmware introuvable ({SKETCH_SUBPATH}). Emplacements vérifiés : "
        + ", ".join(str(c) for c in candidates)
    )


def find_arduino_cli() -> Optional[str]:
    """Recherche l'exécutable `arduino-cli` dans le PATH ou les emplacements standards macOS / Windows."""
    env_bin = os.environ.get("ARDUINO_CLI_PATH", "").strip()
    if env_bin and Path(env_bin).exists():
        return env_bin

    found = shutil.which("arduino-cli")
    if found:
        return found

    extra_paths: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        if local_app:
            extra_paths.append(Path(local_app) / "Programs" / "Arduino CLI" / "arduino-cli.exe")
            extra_paths.append(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "arduino-cli.exe")
        extra_paths.append(Path(prog_files) / "Arduino CLI" / "arduino-cli.exe")
    else:
        extra_paths.extend(
            [
                Path("/opt/homebrew/bin/arduino-cli"),
                Path("/usr/local/bin/arduino-cli"),
                Path.home() / "bin" / "arduino-cli",
            ]
        )

    for path in extra_paths:
        if path.exists():
            return str(path)
    return None


def export_firmware_sketch(target_dir: Path) -> Path:
    """Copie le sketch embarqué dans `<target_dir>/banc_test_servo/banc_test_servo.ino`."""
    src = get_bundled_firmware_path()
    sketch_dir = target_dir / "banc_test_servo"
    sketch_dir.mkdir(parents=True, exist_ok=True)
    dst = sketch_dir / "banc_test_servo.ino"
    shutil.copy2(src, dst)
    return dst


def flash_arduino_firmware(
    port: Optional[str] = None,
    fqbn: str = DEFAULT_FQBN,
    install_deps: bool = True,
    verify_ping: bool = True,
) -> dict[str, object]:
    """Compile et téléverse `banc_test_servo.ino` sur l'Arduino via `arduino-cli`."""
    cli_bin = find_arduino_cli()
    if not cli_bin:
        install_hint = (
            "winget install ArduinoSA.CLI"
            if os.name == "nt"
            else "brew install arduino-cli"
        )
        raise FirmwareError(
            f"`arduino-cli` est introuvable. Installez-le (`{install_hint}`) "
            "ou utilisez `banc-cv flash-firmware --export-dir ./firmware_out` pour téléverser via Arduino IDE."
        )

    target_port = port or find_arduino_port()
    if not target_port:
        raise FirmwareError(
            "Aucun port série Arduino détecté. Branchez l'Arduino ou passez `--port COM3` / `--port /dev/cu.usbmodem*`."
        )

    def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()
            raise FirmwareError(f"Échec `{' '.join(cmd)}` (code {res.returncode}) : {err}")
        return res

    if install_deps:
        core_list = subprocess.run([cli_bin, "core", "list"], capture_output=True, text=True, check=False)
        core_pkg = ":".join(fqbn.split(":")[:2])  # ex: arduino:avr
        if core_pkg not in (core_list.stdout or ""):
            _run([cli_bin, "core", "update-index"])
            _run([cli_bin, "core", "install", core_pkg])

        lib_list = subprocess.run([cli_bin, "lib", "list"], capture_output=True, text=True, check=False)
        if "Servo" not in (lib_list.stdout or ""):
            _run([cli_bin, "lib", "install", "Servo"])

    with tempfile.TemporaryDirectory(prefix="banc_cv_fw_") as tmp_dir:
        sketch_file = export_firmware_sketch(Path(tmp_dir))
        sketch_folder = str(sketch_file.parent)
        _run([cli_bin, "compile", "--fqbn", fqbn, sketch_folder])
        _run([cli_bin, "upload", "-p", target_port, "--fqbn", fqbn, sketch_folder])

    pong = False
    if verify_ping:
        with ServoDriver(port=target_port) as servo:
            pong = servo.ping()

    return {
        "ok": True,
        "port": target_port,
        "fqbn": fqbn,
        "arduino_cli": cli_bin,
        "ping_verified": pong,
    }
