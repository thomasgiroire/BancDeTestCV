# Banc de test lecteur de carte (SESAM-Vitale / CPS)

Automatisation modulaire de l'insertion, du retrait et de l'arrachage physiques de cartes à puce (type **Carte Vitale** / **CPS**) sur un lecteur bi-fente **PC/SC** via **Arduino UNO R3** + micro-servomoteur **Tower Pro SG90** (montage autonome en **3 fils directs** alimenté par USB, sans breadboard ni alimentation externe), compatible **macOS** et **Windows** (sans Python requis sur le poste automate).

![Schéma industriel — Banc de test lecteur de carte](docs/images/schema_industriel_banc_de_test.jpg)

---

## 📚 Documentation complète & Fabrication DIY ("Refaire le banc chez soi")

Tout le nécessaire pour fabriquer le banc matériel, comprendre son câblage ou l'intégrer dans vos tests automatisés est documenté dans [`docs/`](docs/) :

| Guide | Contenu |
| :--- | :--- |
| 🛠️ **[`docs/Guide_Fabrication_DIY.md`](docs/Guide_Fabrication_DIY.md)** | **Construire le banc chez soi de A à Z (~45 min, < 25 €)** : liste de courses (BOM), découpe/calage sur planche bois, astuce de la biellette articulée, câblage 3 fils (`5V`, `GND`, `D9`), flash et 1re calibration. |
| 📐 **[`docs/Dossier_Complet_Banc_De_Test.md`](docs/Dossier_Complet_Banc_De_Test.md)** | **Dossier d'ingénierie & photos de l'installation finale** : vues de dessus/dessous, schéma de câblage électronique vectoriel, cinématique d'insertion/retrait, chronologie R&D et feuille de route bi-servo (`D10`). |
| 🤖 **[`docs/Guide_Installation_Et_Integration_Gherkin.md`](docs/Guide_Installation_Et_Integration_Gherkin.md)** | **Guide poste automate & `@cucumber/cucumber` (TypeScript)** : installation binaire sans Python (`macOS` / `Windows`), contrat JSON `--machine`, session persistante NDJSON et exemples de *Step Definitions*. |

<details>
<summary><b>📸 Aperçu rapide du matériel (vues réelles & schéma électronique)</b></summary>

<br>

| Vue de dessus (installation finale) | Vue de dessous (passage de nappe) |
| :---: | :---: |
| ![Vue de dessus](docs/images/vue_de_dessus.jpg) | ![Vue de dessous](docs/images/vue_de_dessous.jpg) |

![Schéma de câblage électronique](docs/images/schema_cablage_electronique.svg)

</details>

---

## 📥 Téléchargement & Installation rapide (Poste Automate — sans Python)

Les packages autonomes pré-compilés (`banc-cv` pour macOS Apple Silicon et `banc-cv.exe` pour Windows x64, incluant le firmware Arduino et les scripts d'installation) sont publiés sur la page **GitHub Releases** :

👉 **[Télécharger la dernière release sur GitHub (`Releases / latest`)](https://github.com/thomasgiroire/BancDeTestCV/releases/latest)**
- 🍎 **macOS (Apple Silicon `arm64`) :** [`banc-cv-0.3.0-macos-arm64.zip`](https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-macos-arm64.zip)
- 🪟 **Windows (`x86_64`) :** [`banc-cv-0.3.0-windows-x86_64.zip`](https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-windows-x86_64.zip)

### Installation en une commande via `curl` (macOS)

Télécharge la dernière archive, l'extrait et installe `banc-cv` dans `/usr/local/bin` ou `~/.local/bin` (en retirant automatiquement la quarantaine Gatekeeper) :

```bash
curl -fsSL -o /tmp/banc-cv-macos.zip \
  https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-macos-arm64.zip \
  && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg \
  && /tmp/banc-cv-pkg/banc-cv-*/install.sh \
  && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
```

*(Pour télécharger uniquement l'archive `.zip` dans le dossier courant :)*
```bash
curl -fLO https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-macos-arm64.zip
```

### Installation en une commande via PowerShell (Windows)

Télécharge la dernière archive, l'extrait et installe `banc-cv.exe` dans `%LOCALAPPDATA%\Programs\banc-cv` (avec ajout automatique au `PATH` utilisateur) :

```powershell
$Zip = "$env:TEMP\banc-cv-windows.zip"
$Dir = "$env:TEMP\banc-cv-pkg"
Invoke-WebRequest -Uri "https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-windows-x86_64.zip" -OutFile $Zip
Expand-Archive -Path $Zip -DestinationPath $Dir -Force
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
& (Get-ChildItem -Path $Dir -Filter "install.ps1" -Recurse | Select-Object -First 1).FullName
Remove-Item $Zip, $Dir -Recurse -Force
```

*(Sous Windows 10/11, `curl.exe` est aussi disponible nativement pour récupérer uniquement le `.zip` : `curl.exe -fLO https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-0.3.0-windows-x86_64.zip`)*

---

## Architecture modulaire (`banc_test`)

- `banc_test/hardware/` : Pilotes matériels isolés (`ServoDriver` série 9600 bauds multi-OS `COM*` / `/dev/cu.*`, `SmartCardReader` PC/SC auto-détecté ou configurable via `BANC_CV_READER_SLOT_1/2`).
- `banc_test/config.py` : Gestion typée et multi-OS de `calibration.json` (`~/.config/banc-cv/` sur macOS, `%APPDATA%\banc-cv\` sur Windows, `BANC_CV_CALIBRATION` ou `--calibration`).
- `banc_test/bench.py` : **Contrôleur métier unique (`BenchController`)** :
  - `insert_card(max_retry_deg=3, return_to_rest=True)` : insertion avec **rattrapage dynamique `+1°..+3°`**, retour automatique au repos (`90°` anti-chauffe) et vérification du maintien de contact.
  - `remove_card(max_retry_deg=2)` : retrait franc avec vérification `NON LISIBLE` (ou mode `--no-reader` sur poste automate).
  - `tear` / `partial` / `glitch` / `session` : arrachage rapide pendant signature, insertion partielle, micro-coupure et session série persistante NDJSON (zéro reset DTR).
  - `rest()` : positionnement neutre à `90°`.
- `banc_test/firmware_manager.py` : Extraction et flash automatique du firmware Arduino embarqué (`banc-cv flash-firmware`).
- `banc_test/cli.py` : Commande CLI unifiée **`banc-cv`** avec sortie structurée **`--json` / `--machine`** et codes de retour normalisés (`0..3`) pour l'automatisation Gherkin / Cucumber (inclut `banc-cv uninstall`).
- `banc_test/uninstaller.py` : Procédure de désinstallation propre supprimant le binaire, le dossier de configuration et systématiquement `calibration.json`.
- `packaging/` : Configuration **PyInstaller** (`banc-cv.spec`), générateur d'archive autonome (`build_release.py`), installeurs (`install.sh`, `install.ps1`) et désinstalleurs (`uninstall.sh`, `uninstall.ps1`).
- `examples/cucumber-ts/` : Exemple complet d'intégration **TypeScript + `@cucumber/cucumber`** appelant le binaire `banc-cv`.

## Développement & Build local du package

### Installation (Développement)

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[packaging]" --no-build-isolation
```

### Générer l'archive autonome localement

Pour compiler le binaire autonome (`banc-cv` sur macOS, `banc-cv.exe` sur Windows) avec le firmware embarqué et les scripts d'installation :

```bash
.venv/bin/python packaging/build_release.py
# Génère : dist/banc-cv-0.3.0-<os>-<arch>.zip
```

Un workflow CI GitHub Actions ([`.github/workflows/release-binaries.yml`](.github/workflows/release-binaries.yml)) compile et publie automatiquement les archives **macOS** et **Windows** sur GitHub Releases lors du push d'un tag `v*` (ex. `v0.3.0`).

👉 **Documentation complète (installation banc macOS/Windows, contrat JSON CLI & exemples Cucumber TypeScript) :**
Voir [`docs/Guide_Installation_Et_Integration_Gherkin.md`](docs/Guide_Installation_Et_Integration_Gherkin.md).

## Utilisation CLI unifiée (`banc-cv`)

```bash
# Diagnostic complet (texte ou JSON pour CI/Gherkin)
banc-cv status
banc-cv status --machine

# Flash du firmware Arduino embarqué (via arduino-cli, si nouvelle carte UNO R3)
banc-cv flash-firmware

# Assistant de calibration automatique (1 fois par banc)
banc-cv calibrate --slot 1

# Commandes unitaires en mode automate (--machine = --json --no-color --no-reader)
banc-cv insert --slot 1 --machine
banc-cv remove --slot 1 --machine
banc-cv tear --slot 1 --delay-ms 150 --machine
banc-cv rest --slot 1 --machine

# Resynchroniser l'état théorique de l'UNO R3 sur la présence RÉELLE de la carte (PC/SC),
# sans bouger le servo (carte déplacée à la main, session interrompue, état UNKNOWN…).
# Fonctionne aussi en --machine : lecture PC/SC non intrusive (SCardGetStatusChange, sans connexion à la carte).
banc-cv sync --slot 1
banc-cv sync --slot 1 --check       # diagnostic seul, exit 1 si désynchronisé

# Session persistante NDJSON (recommandée pour éviter le reset DTR de 2,2 s)
banc-cv session --slot 1 --machine

# Campagne d'endurance (20 cycles par défaut)
banc-cv endurance --slot 1 --cycles 20

# Surveillance temps réel PC/SC
banc-cv monitor

# Désinstallation complète (supprime le binaire et calibration.json)
banc-cv uninstall --yes
```

## Désinstallation

Sur un banc de test équipé du binaire autonome, la désinstallation supprime l'exécutable `banc-cv`, nettoie le `PATH` utilisateur (sous Windows) et **supprime systématiquement le fichier `calibration.json`** ainsi que le dossier de configuration (`~/.config/banc-cv` sur macOS/Linux, `%APPDATA%\banc-cv` sur Windows) :

- **Via la CLI intégrée :**
  ```bash
  banc-cv uninstall          # avec confirmation interactive
  banc-cv uninstall --yes    # mode non-interactif
  banc-cv uninstall --dry-run
  ```
- **Via les scripts du package :**
  - **macOS / Linux :** `./uninstall.sh` (ou `./uninstall.sh --yes`)
  - **Windows (PowerShell) :** `.\uninstall.ps1` (ou `.\uninstall.ps1 -Yes`)
- **En environnement de développement Python :**
  ```bash
  .venv/bin/pip uninstall -y banc-test-cv
  rm -rf .venv build dist banc_test_cv.egg-info calibration.json ~/.config/banc-cv
  ```

## Tests unitaires

```bash
.venv/bin/python -m unittest discover -s tests -v
```
