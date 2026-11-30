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
- 🍎 **macOS (Apple Silicon `arm64`) :** [`banc-cv-macos-arm64.zip`](https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip)
- 🪟 **Windows (`x86_64`) :** [`banc-cv-windows-x86_64.zip`](https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-windows-x86_64.zip)

> **Mises à jour :** `banc-cv update --check` indique si une version plus récente est disponible, et `banc-cv` affiche, après chaque commande en terminal interactif, un rappel discret tant qu'une version plus récente existe (GitHub n'est interrogé qu'une fois par 24 h) (désactivable via `BANC_CV_NO_UPDATE_CHECK=1`, jamais en mode `--machine` / `--json`). Pour mettre à jour, retéléchargez la dernière archive et relancez `install.sh` / `install.ps1` (`calibration.json` est conservé).

> **Lien sans version :** `banc-cv-macos-arm64.zip` et `banc-cv-windows-x86_64.zip` sont des alias stables (copie identique de l'archive versionnée) qui existent à partir de la prochaine release publiée après la 0.4.0. Une version précise se télécharge aussi par `https://github.com/thomasgiroire/BancDeTestCV/releases/download/vX.Y.Z/banc-cv-X.Y.Z-<os>-<arch>.zip`. Le dossier extrait garde le nom versionné (`banc-cv-X.Y.Z-<os>-<arch>/`).

### Installation en une commande via `curl` (macOS)

Télécharge la dernière archive, l'extrait et installe `banc-cv` dans `/usr/local/bin` ou `~/.local/bin` (en retirant automatiquement la quarantaine Gatekeeper) :

```bash
curl -fsSL -o /tmp/banc-cv-macos.zip \
  https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip \
  && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg \
  && /tmp/banc-cv-pkg/banc-cv-*/install.sh \
  && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
```

*(Pour télécharger uniquement l'archive `.zip` dans le dossier courant :)*
```bash
curl -fLO https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip
```

### Installation en une commande via PowerShell (Windows)

Télécharge la dernière archive, l'extrait et installe `banc-cv.exe` dans `%LOCALAPPDATA%\Programs\banc-cv` (avec ajout automatique au `PATH` utilisateur) :

```powershell
$Zip = "$env:TEMP\banc-cv-windows.zip"
$Dir = "$env:TEMP\banc-cv-pkg"
Invoke-WebRequest -Uri "https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-windows-x86_64.zip" -OutFile $Zip
Expand-Archive -Path $Zip -DestinationPath $Dir -Force
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
& (Get-ChildItem -Path $Dir -Filter "install.ps1" -Recurse | Select-Object -First 1).FullName
Remove-Item $Zip, $Dir -Recurse -Force
```

*(Sous Windows 10/11, `curl.exe` est aussi disponible nativement pour récupérer uniquement le `.zip` : `curl.exe -fLO https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-windows-x86_64.zip`)*

---

## 🐍 Installation Python avec `pipx` (alternative au binaire, sans signature)

Le binaire autonome n'est **pas signé** (signature « ad hoc ») : macOS (Gatekeeper) peut le refuser et un antivirus / EDR peut le supprimer au premier lancement. L'installation Python n'a pas ce défaut : c'est du code Python dans un environnement isolé. Prérequis : Python ≥ 3.9 et [`pipx`](https://pipx.pypa.io) (`brew install pipx && pipx ensurepath`).

**Choisir UNE des trois options** ; chaque bloc fonctionne tel quel (le copier seul).

**Option A : la dernière version publiée (recommandé)**

```bash
TAG=$(curl -fsSL https://api.github.com/repos/thomasgiroire/BancDeTestCV/releases/latest | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p')
pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@$TAG"
```

**Option B : une version précise (reproductible)** ; changer `VERSION` pour une version publiée ([liste](https://github.com/thomasgiroire/BancDeTestCV/releases))

```bash
VERSION=0.6.0
pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@v$VERSION"
```

**Option C : le wheel joint à la release (sans git)**

```bash
VERSION=0.6.0
pipx install --force "https://github.com/thomasgiroire/BancDeTestCV/releases/download/v$VERSION/banc_test_cv-$VERSION-py3-none-any.whl"
```

Vérification : `banc-cv --version`.

- **Mettre à jour** : `banc-cv update --check` indique la commande exacte à lancer (selon le mode d'installation : pipx, pip ou binaire) ; la calibration (`~/.config/banc-cv/`) est conservée.
- **Désinstaller** : `pipx uninstall banc-test-cv` (puis, si besoin, supprimer `~/.config/banc-cv/`).
- Le **firmware Arduino est embarqué dans le paquet** à partir de la **0.6.0** (avant, `banc-cv flash-firmware` échouait avec pip / pipx) : `flash-firmware` fonctionne alors comme avec le binaire.
- Les deux modes ne se mélangent pas bien : si `banc-cv` est déjà installé en binaire, le retirer (`~/.local/bin/banc-cv`) avant d'installer avec pipx.

## Architecture modulaire (`banc_test`)

- `banc_test/hardware/` : Pilotes matériels isolés (`ServoDriver` série 9600 bauds multi-OS `COM*` / `/dev/cu.*`, `SmartCardReader` PC/SC auto-détecté ou configurable via `BANC_CV_READER_SLOT_1/2`).
- `banc_test/config.py` : Gestion typée et multi-OS de `calibration.json` (`~/.config/banc-cv/` sur macOS, `%APPDATA%\banc-cv\` sur Windows, `BANC_CV_CALIBRATION` ou `--calibration`).
- `banc_test/bench.py` : **Contrôleur métier unique (`BenchController`)** :
  - `insert_card(max_retry_deg=3, return_to_rest=True)` : insertion avec **rattrapage dynamique `+1°..+3°`**, retour automatique au repos (`90°` anti-chauffe) et vérification du maintien de contact.
  - `remove_card(max_retry_deg=2)` : retrait franc avec vérification `NON LISIBLE` (ou mode `--no-reader` sur poste automate).
  - `tear` / `partial` / `glitch` / `session` : arrachage rapide pendant signature, insertion partielle, micro-coupure et session série persistante NDJSON (zéro reset DTR).
  - `rest()` : positionnement neutre à `90°`.
- `banc_test/firmware_manager.py` : Extraction et flash automatique du firmware Arduino embarqué (`banc-cv flash-firmware`).
- `banc_test/cli.py` : Commande CLI unifiée **`banc-cv`** avec sortie structurée **`--json` / `--machine`** et codes de retour normalisés (`0..3`) pour l'automatisation Gherkin / Cucumber (inclut `banc-cv uninstall` et `banc-cv update --check`).
- `banc_test/uninstaller.py` : Procédure de désinstallation propre supprimant le binaire, le dossier de configuration et systématiquement `calibration.json`.
- `banc_test/updater.py` : Vérification de nouvelle version (`banc-cv update --check`) et rappel passif quotidien ; signalement uniquement, aucun téléchargement.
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
# Génère : dist/banc-cv-<version>-<os>-<arch>.zip (+ l'alias sans version banc-cv-<os>-<arch>.zip)
```

Un workflow CI GitHub Actions ([`.github/workflows/release-binaries.yml`](.github/workflows/release-binaries.yml)) compile et publie automatiquement les archives **macOS** et **Windows** sur GitHub Releases lors du push d'un tag `v*` (ex. `v0.3.0`).

### Publier une version

La version a une **source unique** : `banc_test/__init__.py` (`setup.py` la lit). Pour publier :

```bash
# 1. décrire la version dans CHANGELOG.md (section `## [Non publié]` -> `## [0.5.0] - AAAA-MM-JJ`) : elle devient le descriptif de la release
python packaging/set_version.py 0.5.0     # 2. incrémente banc_test/__init__.py (X.Y.Z, tag vX.Y.Z accepté)
git commit -am "chore(release): v0.5.0"   # + PR / merge sur main
git tag v0.5.0 && git push origin v0.5.0  # déclenche le workflow de release
```

Le tag poussé **fait foi** : le workflow exécute `packaging/set_version.py` sur le nom du tag avant le build, donc le binaire, `banc-cv --version` et le nom de l'archive portent toujours la version du tag, même si le commit n'a pas été incrémenté. Un tag qui n'est pas de la forme `vX.Y.Z` (pré-release comprise) fait échouer le workflow dès cette étape.

### Revenir à la version précédente (rollback) et voir ce qui a changé

Seules les **archives des deux dernières versions** sont conservées sur GitHub (après chaque publication, le workflow retire les archives des versions plus anciennes). Les **pages de release restent toutes consultables**, avec leurs notes de version, et les tags Git aussi.

- **Voir ce qui a changé** : la liste des versions et leurs notes est sur <https://github.com/thomasgiroire/BancDeTestCV/releases>. Pour comparer deux versions : `https://github.com/thomasgiroire/BancDeTestCV/compare/v0.5.0...v0.5.1` (commits et fichiers modifiés). En local : `git log v0.5.0..v0.5.1 --oneline`.
- **Revenir en arrière** : télécharger l'archive de la version précédente, avec son numéro dans le nom, et relancer son `install.sh` (la calibration est conservée). Cela ne marche que pour une version dont la page de release affiche encore ses archives ; au-delà, reconstruire depuis le tag (`git checkout vX.Y.Z`, puis `packaging/build_release.py`).

```bash
VERSION=0.5.1   # version à restaurer : l'avant-dernière, seule autre version à garder ses archives (voir la page des releases)
curl -fsSL -o /tmp/banc-cv-macos.zip "https://github.com/thomasgiroire/BancDeTestCV/releases/download/v$VERSION/banc-cv-$VERSION-macos-arm64.zip" \
  && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg && /tmp/banc-cv-pkg/banc-cv-*/install.sh && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
```

👉 **Documentation complète (installation banc macOS/Windows, contrat JSON CLI & exemples Cucumber TypeScript) :**
Voir [`docs/Guide_Installation_Et_Integration_Gherkin.md`](docs/Guide_Installation_Et_Integration_Gherkin.md).

## Utilisation CLI unifiée (`banc-cv`)

```bash
# Diagnostic complet (texte ou JSON pour CI/Gherkin)
banc-cv status
banc-cv status --machine

# Flash du firmware Arduino embarqué (via arduino-cli, si nouvelle carte UNO R3)
banc-cv flash-firmware

# Assistant de calibration automatique (1 fois par banc). Sans --slot, il déduit la fente si c'est évident
# et sinon demande laquelle calibrer (carte présente / déjà calibrée affichés pour chaque fente).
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

# Nommer une fente déjà calibrée (ex : CV, CPS) sans refaire la calibration ni toucher au matériel
# (le nom peut aussi être donné à la fin de `banc-cv calibrate`, ou avec `calibrate --name`)
banc-cv name --slot 1 CV
banc-cv name --slot 1 --clear       # supprime le nom

# Attendre la présence réelle (sondage PC/SC non intrusif ; ne bouge JAMAIS le servo, n'ouvre pas l'UNO)
# exit 0 = atteint, 1 = timeout, 2 = PC/SC / lecteur en erreur
banc-cv wait-presence INSERTED --slot 1 --timeout-s 10 --poll-ms 50 --machine

# Retour d'information ajouté au JSON (champs additifs, ne changent JAMAIS le code de sortie) :
#   present / present_checked / presence_matches (lecture PC/SC non intrusive APRÈS le mouvement),
#   started_ts_ms + contact_ts_ms / loss_ts_ms (ESTIMATIONS issues de la calibration).
# Activé par défaut pour insert / remove / ensure, désactivé pour tear / partial / glitch / rest.
banc-cv insert --slot 1 --machine --no-check-presence   # ou BANC_CV_CHECK_PRESENCE=0
banc-cv tear --slot 1 --machine --check-presence --settle 0.5
banc-cv status --machine                                 # + presence / in_sync par fente calibrée

# Session persistante NDJSON (recommandée pour éviter le reset DTR de 2,2 s)
banc-cv session --slot 1 --machine

# Campagne d'endurance (20 cycles par défaut)
banc-cv endurance --slot 1 --cycles 20

# Surveillance temps réel PC/SC
banc-cv monitor

# Vérifier si une nouvelle version existe (requête GitHub explicite, jamais en --machine)
banc-cv update --check

# Désinstallation complète (supprime le binaire et calibration.json)
banc-cv uninstall --yes
```

## Vérification de nouvelle version

`banc-cv` ne se met **jamais** à jour tout seul : il se contente de **signaler** qu'une version plus récente existe, la mise à jour restant manuelle (relancer `install.sh` / `install.ps1` de la nouvelle archive : `calibration.json` est conservé).

```bash
banc-cv update --check          # version actuelle / disponible + lien des notes de version
banc-cv update --check --json   # {"current_version", "latest_version", "update_available", "release_url", ...}
```

- `update --check` interroge uniquement `https://api.github.com/repos/thomasgiroire/BancDeTestCV/releases/latest` (HTTPS, aucune redirection suivie, réponse limitée à 1 Mio, pré-releases ignorées). Code de sortie `0` que la version soit à jour ou non (lire `update_available` en JSON) ; `1` si GitHub est injoignable ou répond de façon invalide. Aucun nouveau code de sortie n'est introduit (`0..3` inchangés).
- **Certificats TLS** : la vérification du certificat et du nom d'hôte est toujours active. Si le magasin de certificats du binaire est vide (cas du binaire autonome), `banc-cv` charge le bundle système de macOS (`/etc/ssl/cert.pem`) ; sous Windows le magasin système est utilisé directement. Derrière un proxy TLS d'entreprise, ajouter son autorité avec `BANC_CV_CA_BUNDLE=/chemin/vers/ca.pem` (ou `SSL_CERT_FILE`). Un échec reste sans conséquence sur les commandes matérielles : `update --check` renvoie le code `1` avec le message, le rappel automatique reste silencieux.
- **Rappel passif :** dans un terminal interactif, après une commande, `banc-cv` affiche au plus **1 fois par 24 h** une ligne `Nouvelle version X disponible (vous avez Y) : <lien>` (timeout 2 s, échec silencieux, résultat mis en cache dans `update_check.json` du dossier de configuration, jamais dans `calibration.json`). Désactivation : `BANC_CV_NO_UPDATE_CHECK=1`.
- **Politique réseau :** aucune requête n'est émise en mode automate (`--machine`, `BANC_CV_MACHINE=1`), avec `--json`, hors terminal interactif ni avec `BANC_CV_NO_UPDATE_CHECK=1` ; aucun binaire n'est jamais téléchargé ni exécuté par `banc-cv` ; la calibration n'est jamais touchée ; aucune télémétrie.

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
