#!/usr/bin/env bash
# Script de désinstallation complète de `banc-cv` sur un banc de test macOS / Linux.
# Supprime le binaire installé ainsi que systématiquement `calibration.json` et le dossier de configuration.
#
# Usage :
#   ./uninstall.sh                  # Désinstalle avec confirmation interactive
#   ./uninstall.sh --yes            # Désinstalle sans confirmation
#   ./uninstall.sh --prefix /usr/local/bin --yes
#   ./uninstall.sh --dry-run        # Affiche ce qui serait supprimé sans rien effacer

set -euo pipefail

INSTALL_DIR="${BANC_CV_INSTALL_DIR:-}"
CALIBRATION_PATH="${BANC_CV_CALIBRATION:-}"
ASSUME_YES=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      INSTALL_DIR="$2"
      shift 2
      ;;
    --calibration)
      CALIBRATION_PATH="$2"
      shift 2
      ;;
    -y|--yes)
      ASSUME_YES=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      echo "Usage: ./uninstall.sh [--prefix <dossier_bin>] [--calibration <chemin>] [--yes|-y] [--dry-run]"
      exit 0
      ;;
    *)
      echo "Option inconnue : $1" >&2
      exit 1
      ;;
  esac
done

CONFIG_BASE="${XDG_CONFIG_HOME:-$HOME/.config}"
CONFIG_DIR="$CONFIG_BASE/banc-cv"

declare -a BIN_CANDIDATES=()
add_bin_candidate() {
  local p="$1"
  [[ -z "$p" ]] && return
  for existing in "${BIN_CANDIDATES[@]:-}"; do
    [[ "$existing" == "$p" ]] && return
  done
  BIN_CANDIDATES+=("$p")
}

if [[ -n "$INSTALL_DIR" ]]; then
  if [[ -f "$INSTALL_DIR" ]]; then
    add_bin_candidate "$INSTALL_DIR"
  else
    add_bin_candidate "${INSTALL_DIR%/}/banc-cv"
  fi
fi

if [[ -n "${BANC_CV_BIN:-}" ]]; then
  add_bin_candidate "$BANC_CV_BIN"
fi

add_bin_candidate "$HOME/.local/bin/banc-cv"
add_bin_candidate "/usr/local/bin/banc-cv"

declare -a CAL_CANDIDATES=()
add_cal_candidate() {
  local p="$1"
  [[ -z "$p" ]] && return
  for existing in "${CAL_CANDIDATES[@]:-}"; do
    [[ "$existing" == "$p" ]] && return
  done
  CAL_CANDIDATES+=("$p")
}

add_cal_candidate "$CONFIG_DIR/calibration.json"
if [[ -n "$CALIBRATION_PATH" ]]; then
  add_cal_candidate "$CALIBRATION_PATH"
fi
for bin_cand in "${BIN_CANDIDATES[@]:-}"; do
  [[ -z "$bin_cand" ]] && continue
  add_cal_candidate "$(dirname "$bin_cand")/calibration.json"
done

if [[ "$ASSUME_YES" -eq 0 && "$DRY_RUN" -eq 0 && -t 0 ]]; then
  echo "⚠ Désinstallation complète de banc-cv :"
  echo "  - Suppression du binaire installé"
  echo "  - Suppression systématique du fichier calibration.json et du dossier $CONFIG_DIR"
  read -r -p "Confirmer la désinstallation ? [o/N] : " REPLY
  case "$REPLY" in
    o|O|oui|OUI|y|Y|yes|YES) ;;
    *)
      echo "Désinstallation annulée."
      exit 1
      ;;
  esac
fi

REMOVED_COUNT=0
ERRORS=0

# 1. Suppression systématique des fichiers calibration.json
for cal_file in "${CAL_CANDIDATES[@]:-}"; do
  [[ -z "$cal_file" ]] && continue
  if [[ -f "$cal_file" ]]; then
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "✔ [dry-run] Supprimerait la calibration : $cal_file"
      REMOVED_COUNT=$((REMOVED_COUNT + 1))
    else
      if rm -f "$cal_file"; then
        echo "✔ Calibration supprimée : $cal_file"
        REMOVED_COUNT=$((REMOVED_COUNT + 1))
      else
        echo "✖ Impossible de supprimer $cal_file" >&2
        ERRORS=$((ERRORS + 1))
      fi
    fi
  fi
done

# 2. Nettoyage du dossier ~/.config/banc-cv s'il est vide
if [[ -d "$CONFIG_DIR" ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "✔ [dry-run] Nettoierait le dossier de configuration : $CONFIG_DIR"
  else
    rmdir "$CONFIG_DIR" 2>/dev/null && echo "✔ Dossier nettoyé : $CONFIG_DIR" || true
  fi
fi

# 3. Suppression des binaires installés (hors script ./banc-cv d'un dépôt de dev)
for bin_file in "${BIN_CANDIDATES[@]:-}"; do
  [[ -z "$bin_file" ]] && continue
  if [[ -f "$bin_file" ]]; then
    bin_dir="$(cd "$(dirname "$bin_file")" && pwd)"
    if [[ -f "$bin_dir/pyproject.toml" && -d "$bin_dir/banc_test" ]]; then
      continue
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
      echo "✔ [dry-run] Supprimerait le binaire : $bin_file"
      REMOVED_COUNT=$((REMOVED_COUNT + 1))
    else
      if rm -f "$bin_file" 2>/dev/null; then
        echo "✔ Binaire supprimé : $bin_file"
        REMOVED_COUNT=$((REMOVED_COUNT + 1))
      else
        echo "✖ Permission refusée pour supprimer '$bin_file'. Relancez avec sudo : sudo ./uninstall.sh --yes" >&2
        ERRORS=$((ERRORS + 1))
      fi
    fi
  fi
done

if [[ "$REMOVED_COUNT" -eq 0 && "$ERRORS" -eq 0 ]]; then
  echo "ℹ Aucun binaire installé ni fichier calibration.json détecté."
fi

if [[ -f "$HOME/.zshrc" ]] && grep -qE '\.local/bin|banc-cv' "$HOME/.zshrc" 2>/dev/null; then
  echo "ℹ Si vous aviez ajouté manuellement le PATH dans ~/.zshrc, vous pouvez retirer la ligne correspondante."
fi

if [[ "$ERRORS" -gt 0 ]]; then
  exit 1
fi

echo "✔ Désinstallation terminée."
