"""Gestion centralisée du fichier `calibration.json` (compatible binaire PyInstaller, macOS et Windows)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Optional


def default_user_config_dir(
    platform_name: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
) -> Path:
    """Retourne le dossier de configuration persistant du banc selon l'OS."""
    plat = platform_name or sys.platform
    environ = env if env is not None else os.environ
    home_dir = home or Path.home()

    if plat.startswith("win"):
        appdata = environ.get("APPDATA")
        base = Path(appdata) if appdata else (home_dir / "AppData" / "Roaming")
        return base / "banc-cv"

    xdg = environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (home_dir / ".config")
    return base / "banc-cv"


def resolve_calibration_path(
    explicit_path: Optional[os.PathLike[str] | str] = None,
    *,
    platform_name: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    frozen: Optional[bool] = None,
    executable: Optional[Path] = None,
) -> Path:
    """Résout l'emplacement de `calibration.json` par ordre de priorité :

    1. Chemin explicite (`--calibration` ou paramètre Python)
    2. Variable d'environnement `BANC_CV_CALIBRATION`
    3. Mode portable (binaire PyInstaller) : `calibration.json` à côté de l'exécutable s'il existe
    4. Mode dépôt de développement (non-frozen) : `<repo>/calibration.json` s'il existe
    5. Dossier de configuration persistant OS (`%APPDATA%\\banc-cv\\calibration.json` sous Windows,
       `~/.config/banc-cv/calibration.json` sous macOS / Linux)
    """
    if explicit_path is not None and str(explicit_path).strip():
        return Path(explicit_path).expanduser()

    environ = env if env is not None else os.environ
    env_cal = environ.get("BANC_CV_CALIBRATION", "").strip()
    if env_cal:
        return Path(env_cal).expanduser()

    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if is_frozen:
        exe_path = executable or Path(sys.executable)
        portable_cal = exe_path.resolve().parent / "calibration.json"
        if portable_cal.exists():
            return portable_cal
    else:
        repo_cal = Path(__file__).resolve().parent.parent / "calibration.json"
        if repo_cal.exists():
            return repo_cal

    return default_user_config_dir(platform_name=platform_name, env=environ) / "calibration.json"


DEFAULT_CALIBRATION_PATH = resolve_calibration_path()


@dataclass
class TimingMetrics:
    """Délais physiques mesurés entre commande série et changement d'état PC/SC (en ms)."""

    remove_normal_ms: Optional[int] = None
    remove_fast_ms: Optional[int] = None
    insert_ms: Optional[int] = None
    remove_fast_jitter_ms: Optional[int] = None
    samples: int = 0

    @classmethod
    def from_dict(cls, raw: Optional[dict[str, Any]]) -> Optional["TimingMetrics"]:
        if not isinstance(raw, dict):
            return None
        return cls(
            remove_normal_ms=int(raw["remove_normal_ms"]) if raw.get("remove_normal_ms") is not None else None,
            remove_fast_ms=int(raw["remove_fast_ms"]) if raw.get("remove_fast_ms") is not None else None,
            insert_ms=int(raw["insert_ms"]) if raw.get("insert_ms") is not None else None,
            remove_fast_jitter_ms=(
                int(raw["remove_fast_jitter_ms"]) if raw.get("remove_fast_jitter_ms") is not None else None
            ),
            samples=int(raw.get("samples", 0) or 0),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SlotCalibration:
    """Paramètres calibrés et validés pour une fente du lecteur."""

    reader: str
    insert_angle: Optional[int]
    remove_angle: Optional[int]
    safe_insert_angle: Optional[int] = None
    safe_remove_angle: Optional[int] = None
    rest_angle: Optional[int] = None
    margin_in: Optional[int] = None
    margin_out: Optional[int] = None
    verified: bool = False
    verify_cycles: int = 0
    updated_at: str = ""
    timings: Optional[TimingMetrics] = None
    name: str = ""  # nom donné à la fente à la fin de la calibration (ex : CV, CPS)

    @property
    def effective_rest_angle(self) -> int:
        return int(self.rest_angle) if self.rest_angle is not None else 90

    @property
    def effective_insert_angle(self) -> int:
        val = self.safe_insert_angle if self.safe_insert_angle is not None else self.insert_angle
        if val is None:
            raise ValueError("Aucun angle d'insertion disponible dans la calibration.")
        return int(val)

    @property
    def effective_remove_angle(self) -> int:
        val = self.safe_remove_angle if self.safe_remove_angle is not None else self.remove_angle
        if val is None:
            raise ValueError("Aucun angle de retrait disponible dans la calibration.")
        return int(val)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SlotCalibration":
        return cls(
            reader=str(raw.get("reader", "")),
            insert_angle=raw.get("insert_angle"),
            remove_angle=raw.get("remove_angle"),
            safe_insert_angle=raw.get("safe_insert_angle"),
            safe_remove_angle=raw.get("safe_remove_angle"),
            rest_angle=int(raw["rest_angle"]) if raw.get("rest_angle") is not None else None,
            margin_in=raw.get("margin_in"),
            margin_out=raw.get("margin_out"),
            verified=bool(raw.get("verified", False)),
            verify_cycles=int(raw.get("verify_cycles", raw.get("cycles_verified", 0)) or 0),
            updated_at=str(raw.get("updated_at", "")),
            timings=TimingMetrics.from_dict(raw.get("timings")),
            name=str(raw.get("name") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if not data["updated_at"]:
            data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if data.get("timings") is None:
            data.pop("timings", None)
        if not data.get("name"):
            data.pop("name", None)
        return data


class CalibrationStore:
    """Lecture / écriture typée de `calibration.json`."""

    def __init__(self, path: Optional[os.PathLike[str] | str] = None) -> None:
        self.path = resolve_calibration_path(path)

    def exists(self) -> bool:
        return self.path.exists()

    @property
    def last_used_path(self) -> Path:
        """Fichier voisin qui mémorise la dernière fente utilisée (jamais dans calibration.json)."""
        return self.path.with_name(self.path.name + ".last_slot")

    def mark_last_used(self, slot: int) -> None:
        """Mémorise la dernière fente pilotée (best effort : une erreur d'écriture est ignorée)."""
        try:
            if self.last_used_slot() == slot:
                return
            self.last_used_path.parent.mkdir(parents=True, exist_ok=True)
            self.last_used_path.write_text(f"{int(slot)}\n", encoding="utf-8")
        except (OSError, ValueError):
            pass

    def last_used_slot(self) -> Optional[int]:
        """Dernière fente pilotée, ou None si inconnue."""
        try:
            value = int(self.last_used_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None
        return value if value in (1, 2) else None

    def is_slot_ready(self, slot: int) -> bool:
        """Retourne True si `calibration.json` existe et contient des angles valides pour `slot`."""
        try:
            cal = self.load_slot(slot)
            _ = cal.effective_insert_angle
            _ = cal.effective_remove_angle
            return True
        except (FileNotFoundError, KeyError, ValueError):
            return False

    def reset(self) -> bool:
        """Supprime `calibration.json` s'il existe. Retourne True s'il a été supprimé."""
        if self.path.exists():
            self.path.unlink()
            return True
        return False

    def load_all(self) -> dict[str, SlotCalibration]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        result: dict[str, SlotCalibration] = {}
        if isinstance(raw, dict):
            for key, val in raw.items():
                if isinstance(val, dict):
                    result[key] = SlotCalibration.from_dict(val)
        return result

    def load_slot(self, slot: int) -> SlotCalibration:
        if not self.path.exists():
            raise FileNotFoundError(
                f"{self.path} introuvable. Lancez d'abord la calibration (`banc-cv calibrate --slot {slot}`)."
            )
        all_slots = self.load_all()
        key = f"slot_{slot}"
        if key not in all_slots:
            raise KeyError(
                f"Aucune calibration pour '{key}' dans {self.path}. Lancez `banc-cv calibrate --slot {slot}`."
            )
        return all_slots[key]

    @property
    def backup_path(self) -> Path:
        """Copie de sécurité de la version précédente (`calibration.json.bak`), un seul niveau."""
        return self.path.with_name(self.path.name + ".bak")

    def backup(self) -> bool:
        """Copie `calibration.json` vers `calibration.json.bak` avant une écriture. Ne lève jamais :
        une sauvegarde impossible ne doit pas empêcher d'enregistrer."""
        try:
            if self.path.is_file():
                shutil.copy2(self.path, self.backup_path)
                return True
        except OSError:
            pass
        return False

    def rename_slot(self, slot: int, name: str) -> str:
        """Change (ou efface, avec "") le nom d'une fente déjà calibrée ; retourne l'ancien nom.

        Ne touche à aucune autre donnée de la fente (angles, date de calibration, champs inconnus) et conserve la
        version précédente dans `calibration.json.bak`. Lève FileNotFoundError / KeyError (comme `load_slot`) si la
        fente n'a pas de calibration.
        """
        self.load_slot(slot)  # mêmes erreurs et mêmes messages que partout ailleurs
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        entry = raw[f"slot_{slot}"]
        previous = str(entry.get("name") or "")
        if name:
            entry["name"] = name
        else:
            entry.pop("name", None)
        self.backup()
        self.path.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return previous

    def save_slot(self, slot: int, calibration: SlotCalibration) -> None:
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception:
                raw = {}
        calibration.updated_at = time.strftime("%Y-%m-%dT%H:%M:%S")
        raw[f"slot_{slot}"] = calibration.to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.backup()
        self.path.write_text(
            json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
