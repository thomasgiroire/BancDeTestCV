# Banc de Test Lecteur de Carte (`banc-cv`) — Guide d'utilisation poste automate

Ce package contient l'outil CLI autonome `banc-cv` destiné au poste de l'automate de test (sans installation Python requise).

---

## 1. Contenu du package

- `banc-cv` (ou `banc-cv.exe` sous Windows) : binaire CLI autonome
- `install.sh` / `install.ps1` : script d'installation dans le `PATH`
- `uninstall.sh` / `uninstall.ps1` : script de désinstallation complète (binaire + `calibration.json`)
- `firmware/banc_test_servo/banc_test_servo.ino` : firmware Arduino UNO R3 (également embarqué dans `banc-cv`)
- `GUIDE_INSTALLATION_GHERKIN.md` : guide détaillé d'intégration Cucumber / CI

---

## 2. Téléchargement & Installation rapide

Dernière version disponible sur GitHub Releases :
https://github.com/thomasgiroire/BancDeTestCV/releases/latest

### macOS / Linux (depuis l'archive extraite ou via `curl`)
```bash
chmod +x install.sh
./install.sh
```

Ou en une ligne depuis GitHub Releases (macOS `arm64`). Le lien `banc-cv-macos-arm64.zip` est un alias sans version, disponible à partir de la prochaine release publiée après la 0.4.0 ; une version précise se télécharge aussi par `https://github.com/thomasgiroire/BancDeTestCV/releases/download/vX.Y.Z/banc-cv-X.Y.Z-<os>-<arch>.zip` :
```bash
curl -fsSL -o /tmp/banc-cv-macos.zip https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip \
  && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg \
  && /tmp/banc-cv-pkg/banc-cv-*/install.sh \
  && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
```

### Windows (PowerShell)
```powershell
.\install.ps1
```

Vérifier l'installation :
```bash
banc-cv --version
banc-cv status --no-reader
```

---

## 3. Mise en route sur un nouveau banc

L'Arduino UNO R3 est déjà pré-flashé en usine.

1. **Branchements physiques sur le poste de test :**
   - Brancher le **lecteur de carte à puce bi-fente** en direct en USB sur le poste de test.
   - Brancher la carte **Arduino UNO R3** en USB sur le poste de test (avec le servomoteur relié au bras mécanique).
   - S'assurer que le logiciel métier n'utilise pas le lecteur pendant cette phase (la calibration nécessite l'accès PC/SC).
2. **Calibrer la ou les fentes** (1 seule fois par banc) :
   ```bash
   banc-cv calibrate --slot 1
   ```
   Suivre les instructions à l'écran pour positionner la carte dans la fente et valider les seuils mécaniques.
   Le fichier `calibration.json` est sauvegardé de manière persistante :
   - **macOS** : `~/.config/banc-cv/calibration.json`
   - **Windows** : `%APPDATA%\banc-cv\calibration.json`

---

## 4. Commandes courantes pour l'automate

> **Important :** Sur le poste de test, utilisez `--no-reader` ou `--machine` (équivalent à `--json --no-color --no-reader`) pour ne pas interférer avec le logiciel métier qui utilise déjà le lecteur PC/SC.

```bash
# Insertion / retrait / repos en mode automate
banc-cv insert --slot 1 --machine
banc-cv remove --slot 1 --machine
banc-cv rest --slot 1 --machine

# Insertion avec décalage supplémentaire (rattrapage jeu mécanique)
banc-cv insert --slot 1 --no-reader --extra-deg 2 --json

# Arrachage rapide (ex: test de coupure pendant signature)
banc-cv tear --slot 1 --delay-ms 1500 --machine

# Micro-coupure (arrachage + maintien + réinsertion)
banc-cv glitch --slot 1 --hold-ms 250 --machine

# Session persistante NDJSON (0 reset DTR entre commandes)
banc-cv session --slot 1 --machine

# Diagnostic complet
banc-cv status --no-reader --json
```

Utilisez `banc-cv -h` ou `banc-cv <commande> -h` pour la liste complète des paramètres.

---

## 5. Codes de sortie (`exit code`)

| Code | Signification | Action recommandée |
|---|---|---|
| `0` | Succès | Continuer le scénario |
| `1` | Échec fonctionnel (carte non lisible / non retirée en mode lecteur) | Marquer le step en échec |
| `2` | Erreur matérielle (`ServoError` / `ReaderNotFoundError`) | Vérifier le câblage USB / port série |
| `3` | Banc non calibré (`CalibrationError`) | Lancer `banc-cv calibrate --slot N` |

---

## 6. Troubleshooting (problèmes connus & solutions)

### Conflit d'accès PC/SC avec le logiciel métier
- **Symptôme :** `banc-cv` échoue à lire la carte ou perturbe la session du logiciel testé.
- **Cause :** Le lecteur PC/SC est déjà verrouillé par l'application métier sur le poste de test.
- **Solution :** Toujours passer `--no-reader` ou `--machine` (ou définir `BANC_CV_NO_READER=1` / `BANC_CV_MACHINE=1`). Le servo est alors piloté sans interroger PC/SC.

### Latence de ~2,2 s à chaque commande / timeout automate
- **Symptôme :** Chaque appel `banc-cv` met plus de 2 secondes à démarrer, ou l'arrachage pendant une signature arrive trop tard.
- **Cause :** À chaque ouverture du port série USB, l'Arduino UNO R3 effectue un reset matériel (`DTR`) d'environ `2,2 s`.
- **Solution :**
  - Pour les appels unitaires : configurer un **timeout ≥ 15 s** côté automate (Cucumber / CI).
  - Pour les enchaînements rapides ou l'arrachage précis : utiliser **`banc-cv session --machine`** qui garde le port série ouvert entre les commandes (zéro reset DTR).

### Carte non détectée après insertion ou retrait incomplet (jeu mécanique)
- **Symptôme :** La carte n'est pas tout à fait en contact ou pas complètement dégagée.
- **Solution :**
  - En mode `--no-reader`, ajouter `--extra-deg 1` (jusqu'à `3`) pour compenser un léger jeu mécanique.
  - Si le décalage devient récurrent, relancer `banc-cv calibrate --slot N` ou `banc-cv endurance --slot N --auto-adjust`.

### Saut brusque au démarrage ou chauffe du servomoteur SG90
- **Symptôme :** Le servo force en butée ou chauffe entre deux tests.
- **Solution :** Le firmware s'initialise à `90°` (position repos). Appeler `banc-cv rest --slot N --machine` en fin de scénario pour relâcher la contrainte mécanique.

### Absence de `calibration.json` / Erreur `CalibrationError` (code de sortie `3`)
- **Symptôme :** Le fichier `calibration.json` est introuvable (nouveau banc ou après désinstallation) ou la fente demandée n'est pas calibrée.
- **Comportement :**
  - **En terminal interactif (humain) :** `banc-cv` détecte automatiquement l'absence de calibration au démarrage et propose *« Lancer la calibration de la fente N maintenant ? [O/n] »*, puis enchaîne directement la commande demandée.
  - **En mode automate (`--json` / `--machine`) :** `banc-cv` ne bloque jamais sur une saisie clavier et renvoie immédiatement le code de sortie `3` avec `"calibration_required": true` et `"calibration_command": "banc-cv calibrate --slot N"`.

### Arduino non détecté (`ServoError`, code de sortie `2`)
- **Symptôme :** Port série introuvable ou mauvais périphérique sélectionné.
- **Solution :**
  1. Vérifier la détection avec `banc-cv status --no-reader`.
  2. Forcer le port avec `--port /dev/cu.usbmodem...` (macOS) ou `--port COM4` (Windows), ou via la variable `BANC_CV_PORT`.

### Remplacement d'Arduino UNO R3 / plusieurs boards (firmware absent ou obsolète)
- **Symptôme :** Une nouvelle carte Arduino UNO R3 (non pré-flashée) est branchée sur le banc, ou le firmware doit être mis à jour.
- **Solution :** Flasher directement avec `banc-cv flash-firmware` (ou extraire le `.ino` avec `banc-cv flash-firmware --export-dir ./firmware_export` pour le flasher via Arduino IDE).

---

## 7. Vérifier les mises à jour

```bash
banc-cv update --check          # signale si une version plus récente existe (aucun téléchargement)
banc-cv update --check --json   # update_available, current_version, latest_version, release_url
```

- Pour mettre à jour : téléchargez la dernière archive sur GitHub Releases et relancez `install.sh` / `install.ps1` (`calibration.json` est conservé).
- En terminal interactif, un rappel discret peut s'afficher au plus une fois par 24 h ; `BANC_CV_NO_UPDATE_CHECK=1` le désactive.
- Aucune requête réseau en mode automate (`--machine`, `--json`, hors terminal) ; `banc-cv` ne télécharge ni n'exécute jamais de binaire et ne touche jamais à `calibration.json`.

## 8. Désinstallation

La désinstallation retire le binaire `banc-cv` (et l'entrée `PATH` utilisateur sous Windows) et **supprime systématiquement le fichier `calibration.json`** ainsi que le dossier de configuration du banc (`~/.config/banc-cv` sous macOS/Linux, `%APPDATA%\banc-cv` sous Windows).

### Option A — Directement via la commande CLI
```bash
banc-cv uninstall          # Demande confirmation
banc-cv uninstall --yes    # Sans confirmation
banc-cv uninstall --dry-run
```

### Option B — Via le script fourni dans l'archive

**macOS / Linux :**
```bash
chmod +x uninstall.sh
./uninstall.sh             # ou ./uninstall.sh --yes
# Si installé dans /usr/local/bin sans droits d'écriture utilisateur :
sudo ./uninstall.sh --yes
```

**Windows (PowerShell) :**
```powershell
.\uninstall.ps1            # ou .\uninstall.ps1 -Yes
```
