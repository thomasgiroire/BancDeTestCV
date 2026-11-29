#!/usr/bin/env bash
# Script d'installation du binaire autonome `banc-cv` sur un banc de test macOS.
# Usage :
#   ./install.sh                  # Installe dans ~/.local/bin (sans sudo) ou /usr/local/bin
#   ./install.sh --prefix /usr/local/bin
#   ./install.sh --flash          # Installe puis flashe le firmware sur l'Arduino connecté

set -euo pipefail

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_SRC="$BUNDLE_DIR/banc-cv"
INSTALL_DIR="${BANC_CV_INSTALL_DIR:-}"
DO_FLASH=0
FLASH_PORT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      INSTALL_DIR="$2"
      shift 2
      ;;
    --flash)
      DO_FLASH=1
      shift
      ;;
    --port)
      FLASH_PORT="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: ./install.sh [--prefix <dossier_bin>] [--flash] [--port <port_serie>]"
      exit 0
      ;;
    *)
      echo "Option inconnue : $1" >&2
      exit 1
      ;;
  esac
done

if [[ ! -f "$BIN_SRC" ]]; then
  echo "ERREUR : binaire '$BIN_SRC' introuvable dans l'archive." >&2
  exit 1
fi

if [[ -z "$INSTALL_DIR" ]]; then
  if [[ -w "/usr/local/bin" ]]; then
    INSTALL_DIR="/usr/local/bin"
  else
    INSTALL_DIR="$HOME/.local/bin"
  fi
fi

mkdir -p "$INSTALL_DIR"
TARGET_BIN="$INSTALL_DIR/banc-cv"

cp "$BIN_SRC" "$TARGET_BIN"
chmod +x "$TARGET_BIN"

# Supprime l'attribut de quarantaine Gatekeeper macOS si téléchargé depuis un navigateur / CI
if command -v xattr >/dev/null 2>&1; then
  xattr -d com.apple.quarantine "$TARGET_BIN" 2>/dev/null || true
fi

echo "✔ Binaire installé : $TARGET_BIN"
"$TARGET_BIN" --version

if [[ ":$PATH:" != *":$INSTALL_DIR:"* ]]; then
  echo ""
  echo "⚠ '$INSTALL_DIR' n'est pas encore dans votre PATH."
  echo "  Ajoutez cette ligne à ~/.zshrc :"
  echo "    export PATH=\"$INSTALL_DIR:\$PATH\""
fi

if [[ "$DO_FLASH" -eq 1 ]]; then
  echo ""
  echo "⚡ Flash du firmware Arduino..."
  if [[ -n "$FLASH_PORT" ]]; then
    "$TARGET_BIN" flash-firmware --port "$FLASH_PORT"
  else
    "$TARGET_BIN" flash-firmware
  fi
fi

echo ""
echo "🩺 Vérification de l'état du banc :"
"$TARGET_BIN" status || true
echo ""
echo "Prochaine étape sur un nouveau banc : lancez 'banc-cv calibrate --slot 1'"
