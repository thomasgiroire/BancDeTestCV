"""Procédure de désinstallation complète de `banc-cv` (binaire, configuration et calibration.json)."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Optional

from banc_test.config import default_user_config_dir, resolve_calibration_path


@dataclass
class UninstallResult:
    """Bilan détaillé d'une exécution de désinstallation."""

    ok: bool = True
    dry_run: bool = False
    removed_binaries: list[str] = field(default_factory=list)
    scheduled_binaries: list[str] = field(default_factory=list)
    removed_calibrations: list[str] = field(default_factory=list)
    removed_config_dirs: list[str] = field(default_factory=list)
    path_cleaned: bool = False
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": "uninstall",
            "dry_run": self.dry_run,
            "removed_binaries": self.removed_binaries,
            "scheduled_binaries": self.scheduled_binaries,
            "removed_calibrations": self.removed_calibrations,
            "removed_config_dirs": self.removed_config_dirs,
            "path_cleaned": self.path_cleaned,
            "notes": self.notes,
            "errors": self.errors,
        }


def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def _is_repo_dev_script(candidate: Path) -> bool:
    """Évite de supprimer le script wrapper `./banc-cv` ou `.venv/bin/banc-cv` d'un dépôt de dev."""
    try:
        resolved = candidate.resolve()
    except OSError:
        resolved = candidate

    parent = resolved.parent
    if (parent / "pyproject.toml").exists() and (parent / "banc_test").is_dir():
        return True
    # Cas `.venv/bin/banc-cv` ou `.venv/Scripts/banc-cv.exe`
    if parent.name in ("bin", "Scripts") and (parent.parent / "pyvenv.cfg").exists():
        return True
    return False


def discover_candidate_binaries(
    *,
    install_dir: Optional[os.PathLike[str] | str] = None,
    platform_name: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    frozen: Optional[bool] = None,
    executable: Optional[Path] = None,
) -> list[Path]:
    """Identifie les emplacements possibles du binaire installé `banc-cv` / `banc-cv.exe`."""
    plat = platform_name or sys.platform
    environ = env if env is not None else os.environ
    home_dir = home or Path.home()
    is_win = plat.startswith("win")
    exe_name = "banc-cv.exe" if is_win else "banc-cv"

    candidates: list[Path] = []

    def _add(p: Path) -> None:
        if _is_repo_dev_script(p):
            return
        if not any(_same_path(p, existing) for existing in candidates):
            candidates.append(p)

    # 1. Dossier explicite (--prefix / BANC_CV_INSTALL_DIR)
    explicit_dir = str(install_dir).strip() if install_dir is not None else ""
    if not explicit_dir:
        explicit_dir = environ.get("BANC_CV_INSTALL_DIR", "").strip()
    if explicit_dir:
        p_dir = Path(explicit_dir).expanduser()
        if p_dir.is_file():
            _add(p_dir)
        else:
            _add(p_dir / exe_name)

    # 2. Variable BANC_CV_BIN si définie
    env_bin = environ.get("BANC_CV_BIN", "").strip()
    if env_bin:
        _add(Path(env_bin).expanduser())

    # 3. Exécutable courant s'il s'agit d'un binaire autonome PyInstaller
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if is_frozen:
        curr_exe = executable or Path(sys.executable)
        _add(curr_exe)

    # 4. Emplacements standard des installeurs `install.sh` / `install.ps1`
    if is_win:
        local_app = environ.get("LOCALAPPDATA")
        base_local = Path(local_app) if local_app else (home_dir / "AppData" / "Local")
        _add(base_local / "Programs" / "banc-cv" / exe_name)
    else:
        _add(home_dir / ".local" / "bin" / exe_name)
        _add(Path("/usr/local/bin") / exe_name)

    return candidates


def discover_candidate_calibrations(
    *,
    explicit_calibration: Optional[os.PathLike[str] | str] = None,
    candidate_binaries: Optional[list[Path]] = None,
    platform_name: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    frozen: Optional[bool] = None,
    executable: Optional[Path] = None,
) -> tuple[list[Path], Path]:
    """Retourne tous les fichiers `calibration.json` à supprimer ainsi que le dossier config OS."""
    environ = env if env is not None else os.environ
    config_dir = default_user_config_dir(platform_name=platform_name, env=environ, home=home)
    cal_files: list[Path] = []

    def _add(p: Path) -> None:
        if not any(_same_path(p, existing) for existing in cal_files):
            cal_files.append(p)

    # 1. Fichier de calibration standard de l'OS (~/.config/banc-cv/calibration.json ou %APPDATA%\banc-cv\calibration.json)
    _add(config_dir / "calibration.json")

    # 2. Chemin explicite (--calibration) ou BANC_CV_CALIBRATION
    if explicit_calibration is not None and str(explicit_calibration).strip():
        _add(Path(explicit_calibration).expanduser())
    env_cal = environ.get("BANC_CV_CALIBRATION", "").strip()
    if env_cal:
        _add(Path(env_cal).expanduser())

    # 3. Fichier portable `calibration.json` éventuellement présent à côté des binaires installés
    for bin_path in candidate_binaries or []:
        _add(bin_path.parent / "calibration.json")

    # 4. Chemin résolu par défaut (hors dépôt de développement sauf si explicitement demandé)
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if is_frozen:
        resolved = resolve_calibration_path(
            explicit_calibration,
            platform_name=platform_name,
            env=environ,
            frozen=True,
            executable=executable,
        )
        _add(resolved)

    return cal_files, config_dir


def _schedule_windows_self_delete(target_exe: Path, remove_parent_if_empty: bool = True) -> None:
    """Planifie la suppression différée de `banc-cv.exe` sous Windows (fichier verrouillé pendant l'exécution)."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "DETACHED_PROCESS", 0x00000008
    )
    exe_str = str(target_exe)
    parent_str = str(target_exe.parent)
    if remove_parent_if_empty:
        cmd_line = f'ping 127.0.0.1 -n 3 > nul & del /f /q "{exe_str}" > nul 2>&1 & rmdir "{parent_str}" > nul 2>&1'
    else:
        cmd_line = f'ping 127.0.0.1 -n 3 > nul & del /f /q "{exe_str}" > nul 2>&1'

    subprocess.Popen(
        ["cmd.exe", "/c", cmd_line],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )


def _clean_windows_user_path(dir_to_remove: Path, dry_run: bool = False) -> bool:
    """Retire `dir_to_remove` du `Path` utilisateur dans le registre Windows (`HKCU\\Environment`)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return False

    norm_target = os.path.normcase(os.path.normpath(str(dir_to_remove))).rstrip("\\/")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                raw_path, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                return False
            if not isinstance(raw_path, str) or not raw_path.strip():
                return False
            parts = [p for p in raw_path.split(";") if p.strip()]
            kept = [
                p
                for p in parts
                if os.path.normcase(os.path.normpath(p.strip())).rstrip("\\/") != norm_target
            ]
            if len(kept) == len(parts):
                return False
            if not dry_run:
                winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(kept))
            return True
    except OSError:
        return False


def run_uninstall(
    *,
    install_dir: Optional[os.PathLike[str] | str] = None,
    calibration_path: Optional[os.PathLike[str] | str] = None,
    dry_run: bool = False,
    platform_name: Optional[str] = None,
    env: Optional[dict[str, str]] = None,
    home: Optional[Path] = None,
    frozen: Optional[bool] = None,
    executable: Optional[Path] = None,
    windows_self_delete_fn: Optional[Callable[[Path, bool], None]] = None,
    clean_windows_path_fn: Optional[Callable[[Path, bool], bool]] = None,
) -> UninstallResult:
    """Exécute la désinstallation complète : suppression des binaires, de `calibration.json` et nettoyage du dossier config."""
    plat = platform_name or sys.platform
    environ = env if env is not None else os.environ
    home_dir = home or Path.home()
    is_win = plat.startswith("win")
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    curr_exe = (executable or Path(sys.executable)) if is_frozen else None

    result = UninstallResult(ok=True, dry_run=dry_run)

    binaries = discover_candidate_binaries(
        install_dir=install_dir,
        platform_name=plat,
        env=environ,
        home=home_dir,
        frozen=is_frozen,
        executable=curr_exe,
    )
    calibrations, config_dir = discover_candidate_calibrations(
        explicit_calibration=calibration_path,
        candidate_binaries=binaries,
        platform_name=plat,
        env=environ,
        home=home_dir,
        frozen=is_frozen,
        executable=curr_exe,
    )

    # 1. Suppression systématique des fichiers calibration.json
    for cal_file in calibrations:
        if cal_file.exists() and cal_file.is_file():
            if dry_run:
                result.removed_calibrations.append(str(cal_file))
            else:
                try:
                    cal_file.unlink()
                    result.removed_calibrations.append(str(cal_file))
                except OSError as exc:
                    result.ok = False
                    result.errors.append(f"Impossible de supprimer {cal_file} : {exc}")

    # 2. Suppression du dossier de configuration `~/.config/banc-cv` / `%APPDATA%\banc-cv` s'il est vide
    if config_dir.exists() and config_dir.is_dir():
        try:
            remaining = [p for p in config_dir.iterdir() if not (dry_run and p in calibrations)]
            if not remaining:
                if not dry_run:
                    config_dir.rmdir()
                result.removed_config_dirs.append(str(config_dir))
        except OSError as exc:
            result.errors.append(f"Impossible de nettoyer le dossier {config_dir} : {exc}")

    # 3. Suppression des binaires installés
    self_delete_cb = windows_self_delete_fn or _schedule_windows_self_delete
    for bin_path in binaries:
        if not (bin_path.exists() and bin_path.is_file()):
            continue

        is_running_self = bool(is_win and curr_exe is not None and _same_path(bin_path, curr_exe))
        remove_install_folder = bin_path.parent.name.lower() == "banc-cv"

        if dry_run:
            result.removed_binaries.append(str(bin_path))
            continue

        if is_running_self:
            try:
                self_delete_cb(bin_path, remove_install_folder)
                result.scheduled_binaries.append(str(bin_path))
            except OSError as exc:
                result.ok = False
                result.errors.append(f"Impossible de planifier la suppression de {bin_path} : {exc}")
            continue

        try:
            bin_path.unlink()
            result.removed_binaries.append(str(bin_path))
            if remove_install_folder and bin_path.parent.exists():
                try:
                    if not any(bin_path.parent.iterdir()):
                        bin_path.parent.rmdir()
                        result.removed_config_dirs.append(str(bin_path.parent))
                except OSError:
                    pass
        except PermissionError as exc:
            if is_win:
                try:
                    self_delete_cb(bin_path, remove_install_folder)
                    result.scheduled_binaries.append(str(bin_path))
                except OSError:
                    result.ok = False
                    result.errors.append(f"Permission refusée pour supprimer {bin_path} : {exc}")
            else:
                result.ok = False
                result.errors.append(
                    f"Permission refusée pour supprimer {bin_path} (essayez avec `sudo` : sudo banc-cv uninstall)"
                )
        except OSError as exc:
            result.ok = False
            result.errors.append(f"Impossible de supprimer {bin_path} : {exc}")

    # 4. Nettoyage du PATH utilisateur sous Windows / note informative sous macOS/Linux
    if is_win:
        local_app = environ.get("LOCALAPPDATA")
        base_local = Path(local_app) if local_app else (home_dir / "AppData" / "Local")
        win_install_dir = (
            Path(str(install_dir)).expanduser()
            if install_dir and str(install_dir).strip()
            else (base_local / "Programs" / "banc-cv")
        )
        path_cleaner = clean_windows_path_fn or _clean_windows_user_path
        if path_cleaner(win_install_dir, dry_run):
            result.path_cleaned = True
    else:
        zshrc = home_dir / ".zshrc"
        if zshrc.exists():
            try:
                content = zshrc.read_text(encoding="utf-8", errors="ignore")
                if ".local/bin" in content or "banc-cv" in content:
                    result.notes.append(
                        f"Si vous aviez ajouté manuellement le PATH dans {zshrc}, vous pouvez retirer la ligne correspondante."
                    )
            except OSError:
                pass

    if not is_frozen:
        result.notes.append(
            "Environnement Python détecté : pour désinstaller également le paquet pip, exécutez `pip uninstall -y banc-test-cv`."
        )

    return result
