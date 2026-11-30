# Guide de Packaging, d'Installation sur Banc de Test et d'Intégration Gherkin (`@cucumber/cucumber`)

Ce document décrit comment **packager**, **installer** (sur **macOS** et **Windows**, sans Python requis sur le banc) et **intégrer** l'outil de pilotage matériel `banc-cv` avec la couche logicielle Gherkin / Cucumber du banc de test.

---

## 1. Vue d'ensemble de l'architecture sur le banc de test

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    BANC DE TEST (macOS ou Windows)                      │
│                                                                         │
│  ┌───────────────────────────┐      sous-processus CLI (--json)         │
│  │  Runner Gherkin           │ ───────────────────────────────────►     │
│  │  @cucumber/cucumber (TS)  │ ◄───────────────────────────────────     │
│  │  (Step Definitions)       │      JSON stdout + exit code (0..3)      │
│  └───────────────────────────┘                     │                    │
│                                                    ▼                    │
│                                      ┌──────────────────────────┐       │
│                                      │   banc-cv / banc-cv.exe  │       │
│                                      │ (Binaire autonome 0-dep) │       │
│                                      └──────┬────────────┬──────┘       │
└─────────────────────────────────────────────┼────────────┼──────────────┘
                                  USB Série   │            │  PC/SC (OS)
                                 (9600 bauds) │            │  WinSCard / PCSC
                                              ▼            ▼
                                    ┌──────────────┐  ┌──────────────────┐
                                    │ Arduino UNO  │  │ Lecteur PC/SC    │
                                    │ + Servo SG90 │  │ Fentes (1) & (2) │
                                    └──────────────┘  └──────────────────┘
```

**Responsabilités découplées :**
- **`banc-cv` (cet outil)** : pilote le servomoteur, gère les rattrapages dynamiques (`+1°..+3°`), remet le servo au repos (`90°` anti-chauffe), vérifie physiquement par **PC/SC** que la carte est bien `LISIBLE` (avec son `ATR`) ou `NON LISIBLE`, et expose un contrat CLI `--json` déterministe.
- **Logiciel du banc de test (Gherkin / `@cucumber/cucumber`)** : exécute les scénarios métier `.feature` et appelle `banc-cv insert` / `banc-cv remove` lors des étapes nécessitant une action physique sur la carte.

---

## 2. Générer les packages d'installation (macOS & Windows)

L'outil est compilé via **PyInstaller** en un exécutable unique autonome (`banc-cv` sur macOS, `banc-cv.exe` sur Windows) qui embarque :
- l'interpréteur Python et toutes les bibliothèques (`pyserial`, `pyscard` + extensions natives SWIG PC/SC),
- le firmware Arduino `banc_test_servo.ino` (extractible et téléversable directement depuis le binaire).

> **Important :** PyInstaller ne fait pas de compilation croisée entre OS. Le binaire macOS se compile sur macOS, et le binaire Windows se compile sur Windows (ou automatiquement via le workflow CI GitHub Actions fourni).

### Option A — Build automatique multi-OS via GitHub Actions (Recommandé)
Le workflow `.github/workflows/release-binaries.yml` compile simultanément :
- `banc-cv-<version>-macos-arm64.zip` (sur runner `macos-14`)
- `banc-cv-<version>-windows-x86_64.zip` (sur runner `windows-latest`)

Il se déclenche manuellement (*Actions → Build Standalone Binaries → Run workflow*) ou automatiquement lors du push d'un tag Git `v*` (ex. `git tag v0.3.0 && git push --tags`).

### Option B — Build local sur un poste de développement

**Sur macOS :**
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[packaging]"
.venv/bin/python packaging/build_release.py
# Produit : dist/banc-cv-0.3.0-macos-arm64.zip
```

**Sur Windows (PowerShell) :**
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\pip install -e ".[packaging]"
.\.venv\Scripts\python packaging\build_release.py
# Produit : dist\banc-cv-0.3.0-windows-x86_64.zip
```

### Contenu de l'archive `.zip` livrée au banc de test
```text
banc-cv-0.3.0-<os>-<arch>/
├── banc-cv (ou banc-cv.exe)          # Binaire autonome (aucun Python requis)
├── install.sh                        # Installeur macOS / Linux
├── install.ps1                       # Installeur Windows (PowerShell)
├── uninstall.sh                      # Désinstalleur macOS / Linux
├── uninstall.ps1                     # Désinstalleur Windows (PowerShell)
├── README.md                         # Guide rapide poste automate
├── GUIDE_INSTALLATION_GHERKIN.md     # Ce guide
└── firmware/
    └── banc_test_servo/
        └── banc_test_servo.ino       # Code source du firmware (aussi embarqué dans le binaire)
```

---

## 3. Télécharger, installer et initialiser `banc-cv` sur un banc de test

Les archives autonomes sont publiées sur **[GitHub Releases (`latest`)](https://github.com/thomasgiroire/BancDeTestCV/releases/latest)** :
- **macOS (`arm64`) :** `https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip`
- **Windows (`x86_64`) :** `https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-windows-x86_64.zip`

> **Lien sans version :** `banc-cv-macos-arm64.zip` et `banc-cv-windows-x86_64.zip` sont des alias stables (copie identique de l'archive versionnée) qui existent à partir de la prochaine release publiée après la 0.4.0. Une version précise se télécharge aussi par `https://github.com/thomasgiroire/BancDeTestCV/releases/download/vX.Y.Z/banc-cv-X.Y.Z-<os>-<arch>.zip`. Le dossier extrait garde le nom versionné (`banc-cv-X.Y.Z-<os>-<arch>/`).

### 3.1 Installation sur un banc **macOS**

- **En une commande via `curl` :**
  ```bash
  curl -fsSL -o /tmp/banc-cv-macos.zip \
    https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip \
    && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg \
    && /tmp/banc-cv-pkg/banc-cv-*/install.sh \
    && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
  ```
- **Ou manuellement depuis l'archive téléchargée :**
  1. Décompressez `banc-cv-macos-arm64.zip` (ou `banc-cv-X.Y.Z-macos-arm64.zip`) sur le banc.
  2. Lancez le script d'installation (il copie le binaire dans `/usr/local/bin` ou `~/.local/bin` et retire la quarantaine Gatekeeper) :
     ```bash
     cd banc-cv-*-macos-arm64
     ./install.sh
     ```
3. *(Si l'Arduino du banc est neuf / non flashé)* Installez `arduino-cli` (`brew install arduino-cli`) puis flashez le firmware embarqué :
   ```bash
   banc-cv flash-firmware
   # ou en une seule étape à l'installation : ./install.sh --flash
   ```

### 3.2 Installation sur un banc **Windows**

1. **Prérequis matériel Windows :**
   - Vérifiez que le lecteur de carte à puce apparaît dans le Gestionnaire de périphériques (*Lecteurs de cartes à puce*). Le script `install.ps1` vérifie que le service Windows **Carte à puce (`SCardSvr`)** est démarré.
   - Si l'Arduino est un clone type Elegoo avec puce USB **CH340**, assurez-vous que le pilote Windows CH340 est installé pour qu'un port `COMx` apparaisse dans *Ports (COM et LPT)*.
2. Décompressez `banc-cv-windows-x86_64.zip` (ou `banc-cv-X.Y.Z-windows-x86_64.zip`), ouvrez **PowerShell** dans ce dossier et exécutez :
   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   .\install.ps1
   ```
   Le binaire est installé dans `%LOCALAPPDATA%\Programs\banc-cv\banc-cv.exe` et ajouté automatiquement au `PATH` de l'utilisateur.
3. *(Si l'Arduino du banc est neuf / non flashé)* Installez `arduino-cli` (`winget install ArduinoSA.CLI`), puis lancez :
   ```powershell
   banc-cv flash-firmware
   # (Alternative sans arduino-cli : ouvrez firmware\banc_test_servo\banc_test_servo.ino dans Arduino IDE)
   ```

### 3.3 Calibration mécanique initiale du banc (1 seule fois par banc)

Chaque banc possède sa propre géométrie physique (position exacte de la biellette et du lecteur). Après l'installation, lancez l'assistant interactif :

```bash
banc-cv calibrate
```

Sans `--slot`, l'assistant détecte la fente quand c'est évident (un seul lecteur sur le poste) et **sinon vous demande laquelle calibrer**, en indiquant pour chaque fente si une carte y est présente et si elle est déjà calibrée (une fente déjà vérifiée serait remplacée). Si, à l'étape 2, la carte n'est pas lisible dans la fente visée alors qu'elle est détectée dans l'autre, l'assistant le signale et propose de relancer avec la bonne fente. Pour imposer la fente (obligatoire hors terminal interactif, sinon la fente 2 est utilisée avec un avertissement) :

```bash
banc-cv calibrate --slot 1
```

Remplacer `1` par `2` pour calibrer la seconde fente.

**Garde-fous de l'assistant :**
- Quand les deux fentes contiennent une carte, il demande d'abord sur laquelle la biellette sera fixée.
- Avant le balayage, il **contrôle le couplage** : un retrait franc doit rendre la carte surveillée *non lisible*, puis l'insertion la rendre à nouveau *lisible*. Si elle reste lisible au retrait, la biellette n'entraîne pas cette carte (souvent celle de l'autre fente) : l'assistant s'arrête et demande s'il faut calibrer l'autre fente, réessayer ou quitter.
- **Aucun lecteur détecté** (`Détectés : []`) : l'assistant demande de vérifier le branchement USB du lecteur (débrancher puis rebrancher, autre port ou câble, sans hub) et propose de réessayer ou de quitter.
- **Un essai qui échoue n'écrase jamais une calibration existante** (`calibration.json` reste inchangé), et la version précédente est copiée avant chaque écriture dans `calibration.json.bak` (`cp ~/.config/banc-cv/calibration.json.bak ~/.config/banc-cv/calibration.json` pour la restaurer).

Le fichier `calibration.json` est enregistré automatiquement dans un dossier persistant propre au banc (conservé lors des mises à jour du binaire `banc-cv`) :
- **macOS** : `~/.config/banc-cv/calibration.json`
- **Windows** : `%APPDATA%\banc-cv\calibration.json`

> **Détection automatique au démarrage :** Si `calibration.json` a été supprimé (par exemple après `banc-cv uninstall`) ou que la fente demandée n'est pas encore calibrée :
> - **En mode interactif (terminal humain)** : toute commande métier (`status`, `insert`, `remove`, `tear`, `endurance`, etc.) détecte l'absence de calibration dès le démarrage, propose **« Lancer la calibration maintenant ? [O/n] »**, puis poursuit automatiquement la commande une fois la calibration terminée.
> - **En mode automate (`--json` / `--machine`)** : aucun prompt interactif n'est affiché pour ne jamais bloquer la CI ; la CLI renvoie immédiatement le code `3` avec `"calibration_required": true` et `"calibration_command"`.

Vérifiez enfin que tout est au vert :
```bash
banc-cv status
```

### 3.3 bis Alternative : installation Python avec `pipx` (sans binaire non signé)

Le binaire autonome n'est pas signé : macOS (Gatekeeper) peut le refuser et un antivirus / EDR peut le supprimer au premier lancement. Avec Python ≥ 3.9 et [`pipx`](https://pipx.pypa.io), `banc-cv` s'installe comme un paquet Python dans un environnement isolé, sans binaire à signer :

Chaque bloc ci-dessous fonctionne tel quel (en copier un seul). Dernière version publiée :

```bash
TAG=$(curl -fsSL https://api.github.com/repos/thomasgiroire/BancDeTestCV/releases/latest | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p')
pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@$TAG"
```

Ou une version précise (changer `VERSION`), depuis git :

```bash
VERSION=0.6.0
pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@v$VERSION"
```

Ou, sans git, depuis le wheel de la release :

```bash
VERSION=0.6.0
pipx install --force "https://github.com/thomasgiroire/BancDeTestCV/releases/download/v$VERSION/banc_test_cv-$VERSION-py3-none-any.whl"
```

La calibration est identique (`~/.config/banc-cv/calibration.json`) et la commande est la même (`banc-cv ...`). Désinstallation : `pipx uninstall banc-test-cv`. Le firmware Arduino est embarqué dans le paquet : `banc-cv flash-firmware` fonctionne comme avec le binaire (à partir de la 0.6.0 ; avant, il échouait avec pip / pipx). Ne pas installer les deux modes sur le même poste (le binaire dans `~/.local/bin/banc-cv` masquerait l'autre).

### 3.4 Mettre à jour `banc-cv`

`banc-cv` ne se met jamais à jour automatiquement et ne télécharge jamais de binaire : il **signale** seulement une nouvelle version.

```bash
banc-cv update --check          # texte : version actuelle / disponible / lien des notes
banc-cv update --check --json   # JSON : current_version, latest_version, update_available, release_url
```

- Code de sortie `0` que le poste soit à jour ou non (lire `update_available`) ; `1` si GitHub est injoignable ou répond de façon invalide. Les codes `0..3` du contrat restent inchangés.
- **Rappel passif :** en terminal interactif uniquement, une ligne `Nouvelle version X disponible (vous avez Y) : <lien>` s'affiche après chaque commande tant qu'une version plus récente existe (GitHub interrogé au plus une fois par 24 h, 1 h après un échec ; timeout 2 s, échec silencieux, cache `update_check.json` dans le dossier de configuration). `BANC_CV_NO_UPDATE_CHECK=1` la désactive.
- **Aucune requête réseau en mode automate :** `--machine`, `BANC_CV_MACHINE=1`, `--json` ou sortie non interactive n'émettent jamais de rappel ; `banc-cv update --check --machine` est refusé (code `1`) sans aucun accès réseau. Les runners Gherkin / CI ne sont donc jamais ralentis ni bloqués.
- **Commande de mise à jour adaptée :** `update --check` ajoute au JSON `install_method` (`pipx`, `pip` ou `binary`) et `upgrade_command` (la commande à lancer ; `null` pour le binaire ou si le poste est à jour). Le rappel passif affiche aussi cette commande quand elle existe.
- **Pour mettre à jour :** téléchargez la dernière archive depuis [GitHub Releases](https://github.com/thomasgiroire/BancDeTestCV/releases/latest) et relancez `./install.sh` ou `.\install.ps1` : `calibration.json` est conservé (la calibration n'est jamais touchée par la vérification de version).

### 3.5 Désinstaller `banc-cv` d'un banc de test

La procédure de désinstallation supprime l'exécutable `banc-cv` / `banc-cv.exe`, nettoie le `PATH` utilisateur Windows et **supprime systématiquement le fichier `calibration.json`** ainsi que le dossier de configuration du banc (`~/.config/banc-cv` sur macOS/Linux, `%APPDATA%\banc-cv` sur Windows).

> **Note mise à jour vs désinstallation :** Pour une simple **mise à jour** du binaire en conservant la calibration mécanique du banc, relancez directement `./install.sh` ou `.\install.ps1` sans désinstaller. N'utilisez `uninstall` que pour remettre le poste à zéro.

- **Via la sous-commande intégrée (macOS & Windows) :**
  ```bash
  banc-cv uninstall          # Confirmation interactive
  banc-cv uninstall --yes    # Désinstallation directe (CI / scripts)
  banc-cv uninstall --dry-run
  ```
- **Sur macOS / Linux via le script du package :**
  ```bash
  ./uninstall.sh --yes
  # Si le binaire a été installé dans /usr/local/bin avec privilèges admin :
  sudo ./uninstall.sh --yes
  ```
- **Sur Windows (PowerShell) via le script du package :**
  ```powershell
  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
  .\uninstall.ps1 -Yes
  ```

---

## 4. Contrat d'interface CLI pour l'implémentation Gherkin

L'équipe logicielle du banc de test doit appeler `banc-cv` avec l'option **`--json`**. Dans ce mode :
- aucune couleur ANSI ni texte parasite n'est émis sur `stdout`,
- `stdout` contient **toujours un unique objet JSON valide** sur une ligne (même en cas d'erreur !).

### 4.1 Commandes principales à appeler depuis les steps Gherkin

> **Mode banc de test (`--no-reader` / `BANC_CV_NO_READER=1`) :**
> Sur le banc de test, le lecteur PC/SC est utilisé par le logiciel métier testé. Passez **`--no-reader`** (ou définissez `BANC_CV_NO_READER=1`) pour que `banc-cv` pilote **exclusivement le servomoteur** sans jamais interroger PC/SC. L'automate de test vérifie lui-même l'état de la carte via le logiciel métier et peut, si nécessaire, relancer l'action avec `--extra-deg 1` (jusqu'à `3`) pour compenser un léger jeu mécanique.
> En phase de **calibration / configuration** (`banc-cv calibrate`, `banc-cv endurance`), `banc-cv` conserve son accès PC/SC natif.
> **Exception — présence en `--machine` :** `insert` / `remove` / `ensure` (et `status`, `wait-presence`) lisent la *présence* par `SCardGetStatusChange` (non intrusif) pour renseigner `present`, `presence_matches`, etc. (voir § 4.3 bis) ; cette lecture ne change jamais les codes de sortie. `BANC_CV_CHECK_PRESENCE=0` la coupe.
> **Exception — `banc-cv sync` :** cette commande lit la *présence* de la carte par `SCardGetStatusChange` (sans `SCardConnect`, donc sans toucher à la carte ni gêner le logiciel testé) même avec `--machine` / `--no-reader`, pour réaligner l'état théorique de l'UNO sur la réalité. Elle réécrit l'état avec le `SET_STATE` du firmware, sans mouvement du servo. Un firmware ancien sans `SET_STATE` renvoie une erreur matérielle (code `2`) : `banc-cv flash-firmware`.

| Besoin Gherkin | Commande CLI à exécuter | Durée typique |
| :--- | :--- | :--- |
| Démarrer une session persistante (recommandé pour l'arrachage) | `banc-cv session --machine --slot 1` | `~2,2 s` (1 seule fois en `BeforeAll`, puis `< 10 ms`/cmd) |
| Vérifier que le banc est prêt (`BeforeAll`) | `banc-cv status --machine` | `~2,5 s` |
| Insérer la carte dans la fente `1` ou `2` | `banc-cv insert --slot 2 --machine` | `~3,5 s` (`~0,8 s` en session) |
| Arrachage rapide pendant signature (`tear`) | `banc-cv tear --slot 1 --delay-ms 150 --machine` | `~40–60 ms` en session (+ `delay_ms`) |
| Insertion partielle (carte mal enfoncée) | `banc-cv partial --slot 1 --offset-deg 3 --machine` | `~0,3 s` en session |
| Micro-coupure (retrait rapide + réinsertion) | `banc-cv glitch --slot 1 --hold-ms 250 --machine` | `hold_ms + ~0,6 s` en session |
| Garantir un état avant/après scénario (`After`) | `banc-cv ensure INSERTED --slot 1 --machine` | `< 10 ms` si déjà insérée |
| Interroger / réinitialiser l'état théorique UNO R3 | `banc-cv state --machine` / `banc-cv reset-state --machine` | `< 10 ms` en session |
| Resynchroniser l'état théorique sur la présence réelle (PC/SC), sans mouvement | `banc-cv sync --slot 1 --machine` (diagnostic : `--check`) ; en session : `{"cmd":"sync"}` (`"check":true` pour le diagnostic) | `< 50 ms` |
| Nommer une fente déjà calibrée (CV, CPS…), sans servo ni lecteur | `banc-cv name --slot 1 CV --machine` (`--clear` pour supprimer) ; code `3` si la fente n'est pas calibrée | `< 50 ms` |
| Attendre la présence réelle (`INSERTED` / `REMOVED`), sans bouger le servo | `banc-cv wait-presence INSERTED --slot 1 --timeout-s 10 --machine` (exit `0` atteint, `1` timeout, `2` PC/SC) ; en session : `{"cmd":"wait_presence","state":"INSERTED","timeout_ms":10000,"poll_ms":50}` (**bloque la boucle de session** pendant l'attente, plafonné à `60 000 ms`) | `≤ timeout` |
| Arrachage relatif au contact (session uniquement) | `{"cmd":"tear","after_contact_ms":300}` | `~40–60 ms` + délai restant |
| Retry d'insertion piloté par l'automate (`+1°`) | `banc-cv insert --slot 2 --machine --extra-deg 1` | `~3,5 s` (`~0,8 s` en session) |
| Savoir si une nouvelle version de `banc-cv` existe (poste de maintenance, jamais en `--machine`) | `banc-cv update --check --json` | `< 2 s` (requête GitHub) |
| Retirer la carte de la fente `1` ou `2` | `banc-cv remove --slot 2 --machine` | `~3,0 s` (`~0,6 s` en session) |
| Mettre le servo au repos neutre (`90°`) | `banc-cv rest --slot 2 --machine` | `~2,6 s` (`~0,3 s` en session) |

> **Mode machine (`--machine` / `BANC_CV_MACHINE=1`) :** Active automatiquement `--json --no-color --no-reader` pour une intégration orientée automate sans sortie décorative.
>
> **Mode session persistante (`banc-cv session --machine`) :** Indispensable pour les tests d'**arrachage pendant signature SESAM-Vitale**. Le port série reste ouvert entre les commandes (zéro reset DTR), les délais physiques mesurés lors de la calibration (`timings.remove_fast_ms`, `timings.insert_ms`) sont renvoyés dès l'événement `ready`, et chaque commande NDJSON accepte un champ `id` recopié dans la réponse. Voir `BenchSessionClient` dans `examples/cucumber-ts/src/benchCli.ts`.

> **Note sur les timeouts Cucumber :** À chaque ouverture du port série USB, l'Arduino UNO R3 effectue un reset matériel (`DTR`) nécessitant `2,2 s` d'initialisation avant le mouvement du servo. Configurez un **timeout d'au moins `15 000 ms` (`15 s`)** sur les steps Cucumber qui appellent `banc-cv` (pour couvrir le boot + le mouvement + d'éventuels rattrapages dynamiques `+1°..+3°`).

### 4.2 Codes de sortie (`exit code`)

| Exit code | Signification | Action recommandée côté runner Gherkin |
| :---: | :--- | :--- |
| **`0`** | **Succès** : mouvement effectué **et** état de lecture PC/SC confirmé (`LISIBLE` sur `insert`, `NON LISIBLE` sur `remove`). | Marquer le step `PASSED`. |
| **`1`** | **Échec métier / mécanique** : après tous les essais de rattrapage dynamique, la carte reste non lisible (sur `insert`) ou encore lisible (sur `remove`). | Faire échouer le scénario (carte mal engagée, lecteur en veille). |
| **`2`** | **Erreur matérielle** : Arduino débranché (`ServoError`) ou lecteur PC/SC absent (`ReaderNotFoundError`). | Stopper la suite de tests (problème câblage USB du banc). |
| **`3`** | **Banc non calibré** : `calibration.json` introuvable ou fente non calibrée. | Stopper dès `BeforeAll` en demandant `banc-cv calibrate --slot N`. |

### 4.3 Exemples de réponses JSON (`stdout`)

**Insertion réussie (`exit code 0`) :**
```json
{
  "ok": true,
  "action": "insert",
  "slot": 1,
  "reader": "SMARTCARD READER (1)",
  "port": "COM3",
  "readable": true,
  "atr": "3B AC 00 40 2A 00 12 25 00 64 80 00 03 10 00 90 00",
  "target_angle": 97,
  "used_angle": 97,
  "extra_deg": 0,
  "attempts": 1,
  "exit_code": 0
}
```

**Retrait réussi (`exit code 0`) :**
```json
{
  "ok": true,
  "action": "remove",
  "slot": 1,
  "reader": "SMARTCARD READER (1)",
  "port": "COM3",
  "readable": false,
  "atr": "",
  "target_angle": 63,
  "used_angle": 63,
  "extra_deg": 0,
  "attempts": 1,
  "exit_code": 0
}
```

**Erreur structurée (`exit code 2` ou `3`) :**
```json
{
  "ok": false,
  "action": "insert",
  "slot": 1,
  "reader_checked": false,
  "error": "C:\\Users\\bench\\AppData\\Roaming\\banc-cv\\calibration.json introuvable. Lancez d'abord la calibration (`banc-cv calibrate --slot 1`).",
  "error_type": "CalibrationError",
  "calibration_required": true,
  "calibration_path": "C:\\Users\\bench\\AppData\\Roaming\\banc-cv\\calibration.json",
  "calibration_command": "banc-cv calibrate --slot 1",
  "exit_code": 3
}
```

### 4.3 bis Contrat JSON : champs additifs de retour d'information

Ces champs sont **ajoutés** aux réponses existantes (CLI `--json` / `--machine` et session NDJSON) ; aucun champ existant ne change de nom, de type ni de sens, et **les codes de sortie `0`..`3` sont inchangés**.

**Politique de présence :** la présence ne change **jamais** un code de sortie ni le champ `ok`. Elle est lue par `SCardGetStatusChange` (sans `SCardConnect` : non intrusif, utilisable pendant que le logiciel testé tient le lecteur) **même en `--machine`**, APRÈS le mouvement (jamais avant ni pendant) et après une stabilisation `--settle` (CLI) / `"settle_s"` (session), `0,3 s` par défaut. Toute erreur PC/SC ou lecteur introuvable donne `present: null`, `present_checked: false` et `presence_error` (texte court).

| Champ | Où | Sens |
| :--- | :--- | :--- |
| `present` | `insert`, `remove`, `ensure`, `tear`, `partial`, `glitch`, `rest` | `true` / `false` : carte présente après le mouvement ; `null` si non lue |
| `present_checked` | idem | `true` si la lecture a réussi |
| `presence_matches` | idem | `true` / `false` si la présence correspond à l'état final attendu (`insert`, `glitch` : présente ; `remove`, `tear`, `partial` : absente ; `ensure` : selon l'état cible ; `rest` : `null`) ; `null` si non lue |
| `presence_error` | idem, uniquement en cas d'erreur | ex. `ReaderStatusError: ...` |
| `started_ts_ms` | idem | epoch ms côté hôte **juste avant le mouvement** (après l'ouverture du port série, donc hors reset DTR) |
| `contact_ts_ms` | `insert`, `ensure INSERTED`, `glitch` | **ESTIMATION** du contact électrique = `started_ts_ms + estimated_cutoff_ms` ; `null` si les `timings` ne sont pas calibrés |
| `loss_ts_ms` | `remove`, `tear`, `ensure REMOVED`, `glitch` | **ESTIMATION** de la perte de contact = `started_ts_ms + estimated_cutoff_ms` |

Les dates `*_ts_ms` sont des **estimations fondées sur la calibration** (`timings`), pas des mesures. Pour `glitch`, hypothèse : retrait perçu à `remove_fast_ms`, maintien `hold_ms`, puis contact rétabli `insert_ms` plus tard (`contact_ts_ms = started + remove_fast_ms + hold_ms + insert_ms`).

Activation : **en ligne de commande isolée**, `insert`, `remove`, `ensure` lisent la présence par défaut (+0,3 s, négligeable devant le reset DTR de 2,2 s) ; `tear`, `partial`, `glitch`, `rest` ne la lisent que sur demande (sensibles au timing). **En session NDJSON, aucune commande ne lit la présence par défaut** : la réponse n'est pas retardée et un enchaînement `insert` puis `tear` garde son timing ; ajouter `"check_presence": true` pour l'obtenir. `--check-presence` / `--no-check-presence` (CLI), `"check_presence": true|false` (session), `BANC_CV_CHECK_PRESENCE=0` pour couper le défaut (une option explicite prime). Un `tear` différé armé (`--no-wait`) n'est pas lu (le mouvement n'a pas encore eu lieu).

**`banc-cv status --machine`** ajoute, pour chaque fente calibrée, `"presence": {"1": true, "2": null}` (`null` si non lisible, détail dans `presence_errors`) et `"in_sync": {"1": true, ...}` (cohérence avec l'état théorique de l'UNO : présente → `INSERTED` ; absente → `REMOVED` ou `PARTIAL`). `readers` et `reader_checked` sont inchangés.

**Événement `ready` (session)** ajoute `real_presence` (`bool|null`), `in_sync` (`bool|null`) et, si désynchronisé, `sync_hint` ; en cas d'erreur PC/SC : `null` + `presence_error`. Rien n'est jamais corrigé automatiquement (utiliser `sync`).

**`wait-presence`** (`{"ok","action":"wait_presence","slot","state","reached","real_state","waited_ms","timeout_ms","poll_ms","exit_code"}`) : exit `0` atteint, `1` timeout (`ok:false`, sans `error`), `2` PC/SC ou lecteur en erreur (`error`, `error_type`). Le servo n'est ni ouvert ni bougé. En session, `timeout_ms` est plafonné à `60 000` (`timeout_capped: true` si écrêté).

**`tear` avec `after_contact_ms` (session uniquement)** : la session mémorise, par fente, le dernier `contact_ts_ms` d'un `insert` / `glitch` / `ensure INSERTED` (oublié après `remove`, `tear`, `partial`, `reset_state` ou `sync` qui réécrit l'état). Le délai embarqué vaut `max(0, after_contact_ms - (maintenant - contact_ts_ms))`. La réponse ajoute `after_contact_ms`, `delay_ms` (effectivement utilisé) et `contact_ref_ts_ms`. Sans contact connu : `ok:false`, `error_type:"NoContactReference"` (jamais d'arrachage immédiat silencieux). `after_contact_ms` + `delay_ms` ensemble : erreur de validation (`ValueError`). La CLI isolée ne connaît pas le contact : option réservée à la session.

### 4.4 Variables d'environnement supportées sur le banc

Pratique pour configurer le runner CI / Cucumber du banc sans modifier les arguments CLI :

| Variable | Rôle | Exemple macOS | Exemple Windows |
| :--- | :--- | :--- | :--- |
| `BANC_CV_BIN` | Chemin vers le binaire (utilisé par le wrapper TS) | `/usr/local/bin/banc-cv` | `C:\Tools\banc-cv\banc-cv.exe` |
| `BANC_CV_PORT` | Forcer le port série Arduino | `/dev/cu.usbmodem2101` | `COM4` |
| `BANC_CV_CALIBRATION` | Chemin personnalisé vers `calibration.json` | `/etc/banc-cv/calibration.json` | `C:\banc-cv\calibration.json` |
| `BANC_CV_READER_PREFIX` | Préfixe commun PC/SC des fentes `(1)` / `(2)` | `SMARTCARD READER ` | `SMARTCARD READER ` |
| `BANC_CV_READER_SLOT_1` | Surcharger le nom exact PC/SC de la fente 1 | `SMARTCARD READER (1)` | `SMARTCARD READER 0` |
| `BANC_CV_READER_SLOT_2` | Surcharger le nom exact PC/SC de la fente 2 | `SMARTCARD READER (2)` | `SMARTCARD READER 1` |
| `BANC_CV_CHECK_PRESENCE` | `0` = ne pas lire la présence PC/SC après `insert` / `remove` / `ensure` (une option `--check-presence` explicite prime) | `0` | `0` |
| `BANC_CV_NO_UPDATE_CHECK` | `1` = désactiver le rappel passif de nouvelle version (déjà inactif en `--machine` / `--json` / hors terminal) | `1` | `1` |

---

## 5. Exemple complet TypeScript + `@cucumber/cucumber`

Un projet complet prêt à copier est fourni dans le dossier [`examples/cucumber-ts/`](../examples/cucumber-ts/) :
- `examples/cucumber-ts/src/benchCli.ts` : client TypeScript typé multi-OS (`macOS` & `Windows`) encapsulant `execFile`, le parsing JSON, les timeouts et les messages de diagnostic.
- `examples/cucumber-ts/features/lecteur_carte.feature` : scénario Gherkin en français.
- `examples/cucumber-ts/src/steps/cardBench.steps.ts` : *step definitions* (`BeforeAll`, `Given`, `When`, `Then`).

### Extrait d'utilisation dans les Step Definitions TypeScript

```typescript
import { Given, When, setDefaultTimeout } from "@cucumber/cucumber";
import { BenchCliClient } from "../benchCli.js";

setDefaultTimeout(20_000);
const bench = new BenchCliClient();

When("j'insère physiquement la carte dans la fente {int} du lecteur", async function (slot: number) {
  await bench.insertCard(slot as 1 | 2);
});

When("je retire physiquement la carte de la fente {int} du lecteur", async function (slot: number) {
  await bench.removeCard(slot as 1 | 2);
});
```

Pour tester l'exemple directement sur un banc équipé de Node.js (>= 18) et de `banc-cv` installé :
```bash
cd examples/cucumber-ts
npm install
npm run test:bdd
```
