# Dossier complet — Banc de test physique de cartes Vitale / CPS (Lecteur PC/SC bi-fente)

![Schéma industriel — Banc de test lecteur de carte](images/schema_industriel_banc_de_test.jpg)

## 1. Objectif du projet

Ce projet vise à automatiser l'insertion, le retrait, l'insertion partielle et l'arrachage physiques de cartes à puce (type **carte Vitale** ou **CPS**) dans un **lecteur bi-fente PC/SC** (fentes `1` et `2`), afin d'exécuter des scénarios de tests matériels et logiciels reproductibles (notamment BDD / Gherkin `@cucumber/cucumber`) depuis un ordinateur (**macOS** ou **Windows**) via liaison USB / Série et interface PC/SC.

> 👉 **Vous souhaitez construire votre propre exemplaire du banc ?** Consultez le tutoriel pas-à-pas : [`Guide_Fabrication_DIY.md`](Guide_Fabrication_DIY.md).
> 👉 **Vous souhaitez l'installer sur un poste automate ou l'intégrer à Cucumber ?** Consultez : [`Guide_Installation_Et_Integration_Gherkin.md`](Guide_Installation_Et_Integration_Gherkin.md).

---

## 2. Histoire du projet : chronologie des essais, blocages et solutions

### Étape 1 — Prise en main et connexion à l'Arduino
- **Constat initial :** Le répertoire de travail était vide. L'Elegoo UNO R3 branchée en USB sur `/dev/cu.usbmodem2101` contenait un ancien firmware RFID (`MFRC522`).
- **Actions :**
  - Création de l'environnement Python (`.venv`) avec `pyserial`.
  - Installation d'`arduino-cli` (`1.6.0`), du cœur `arduino:avr@1.8.8` et de la bibliothèque `Servo@1.3.0`.
  - Téléversement du premier firmware de pilotage série (`banc_test_servo.ino`) et validation de la communication à `9600 bauds`.

### Étape 2 — Prototype initial sur breadboard et premiers blocages électriques
- **Blocage 1 (alimentation prototype) :** Lors des premiers envois de commandes (`EXT_IN`, `EXT_OUT`) sur le montage d'essai avec breadboard, l'Arduino répondait `OK`, mais le servo restait immobile : le module d'alimentation **MB102** n'était pas allumé.
- **Blocage 2 (masse commune) :** L'inspection du câblage prototype a révélé l'absence de fil reliant le rail bleu `GND (-)` de la breadboard à une broche `GND` de l'Elegoo UNO R3. Sans masse commune, le signal PWM de la broche `D9` n'avait aucune référence.
- **Résolution :** Ajout du fil de masse commune `GND` → le servo a immédiatement répondu aux commandes.

### Étape 3 — Calibration manuelle au joystick (`KY-023`)
- **Objectif :** Piloter le servo en direct au joystick pendant la phase de maquettage pour étudier la cinématique de la biellette.
- **Blocages rencontrés :**
  1. **Dérive au repos :** La zone morte initiale (`460–560`) était trop étroite pour le stick utilisé, provoquant une dérive continue dans une direction. → **Solution :** élargissement de la zone morte à `380–640`.
  2. **Mouvement trop rapide :** Le pas de `1 à 4°` toutes les `25 ms` manquait de finesse pour repérer le degré exact. → **Solution :** passage à `1°` par pas avec pause progressive (`35–100 ms`).
  3. **Bourdonnement en butée :** En fin de course (`0°` / `180°`), le SG90 forçait contre sa butée mécanique. → **Solution :** restriction de la plage sûre logicielle à `10°–170°`.

### Étape 4 — Mise au point mécanique (palonnier & biellette articulée)
- **Constat :** Le servo parvenait à retirer la carte mais bloquait parfois pour l'insérer à fond contre les contacts à ressort du lecteur.
- **Cause :** La biellette était initialement fixée sur le trou le plus éloigné du palonnier (bras de levier maximal = couple minimal) et poussait trop en biais.
- **Solution :** Rapprocher le point de pivot sur le palonnier pour augmenter la poussée axiale, utiliser un **second palonnier plastique en guise de bielle articulée** (ou une rallonge plate rigide pour la fente supérieure) et caler le palonnier autour de `90°` à mi-course.

### Étape 5 — Détection PC/SC des cartes côté poste hôte
- **Actions :** Installation de `pyscard` dans `.venv`, détection automatique des deux fentes PC/SC (`(1)` et `(2)`) et lecture de l'ATR (`3B AC 00 40 2A 00 12 25 00 64 80 00 03 10 00 90 00`).
- **Outil créé :** `scripts/monitor_cards.py` (puis `banc-cv monitor`) pour afficher en temps réel l'instant exact où la carte devient `LISIBLE` ou `NON LISIBLE`.

### Étape 6 — Calibration automatique 4 phases et rattrapage dynamique
- **Évolution de la calibration (`banc-cv calibrate`) :**
  1. Ajout des commandes `ANGLE:<0-180>` et `MOVE:<angle>:<step_ms>` dans `banc_test_servo.ino` avec initialisation douce à `90°`.
  2. Séquence guidée au clavier : départ à `90°` (carte insérée manuellement), recherche automatique du seuil de perte/reprise de lecture PC/SC par pas rapides (`3°`) puis affinage au degré près (`1°`).
  3. Application de marges mécaniques sûres, mesure chronométrée des temps physiques (`insert_ms`, `remove_ms`, `remove_fast_ms`) et validation sur cycles consécutifs avant sauvegarde dans `calibration.json`.
  4. Rattrapage dynamique à l'exécution (`+1°..+3°`) dans `BenchController.insert_card()` si le contact PC/SC n'est pas franc du premier coup.

### Étape 7 — Scénarios avancés SESAM-Vitale (arrachage `TEAR`, `GLITCH`, session NDJSON & binaires autonomes)
- Ajout dans le firmware et la CLI des commandes temps réel **`tear`** (arrachage à vitesse maximale pendant une signature, programmable à la milliseconde près et annulable par `ABORT`), **`partial`** (carte mal enfoncée) et **`glitch`** (micro-coupure).
- Création du mode **`banc-cv session --machine`** (protocole NDJSON sur `stdin`/`stdout` maintenant le port série ouvert pour supprimer le reset DTR de `2,2 s`) et packaging **PyInstaller** multi-OS (`macOS arm64` & `Windows x86_64`) sans dépendance Python.

### Étape 8 — Industrialisation & simplification matérielle finale (Zéro Breadboard / 100 % USB)
- **Constat décisif :** Grâce au retour systématique en position neutre (`90°`) après insertion et au détachement automatique du PWM après `350 ms` d'inactivité (`IDLE_DETACH_MS = 350` → `servoTest.detach()`), le servomoteur SG90 ne consomme **aucun courant de maintien (`0 mA` au repos)** et seulement `~150–250 mA` pendant une fraction de seconde lors d'un déplacement.
- **Simplification radicale du banc final :**
  - **Suppression complète de la breadboard 830 points, du module d'alimentation MB102, du bloc secteur externe et du joystick KY-023** en utilisation nominale.
  - **Câblage direct en 3 fils** entre le SG90 et les connecteurs de l'UNO R3 (`5V`, `GND`, `D9`), éliminant tout risque d'oubli d'interrupteur MB102 ou de faux contact sur platine d'essai.
  - **Châssis bois double niveau sur pieds antidérapants :** l'UNO R3 est vissée en haut à gauche du plateau supérieur, le lecteur est maintenu au centre par clous de calage + brides élastiques anti-soulèvement, le SG90 est encastré sur la tranche avant, et sa nappe 3 fils chemine proprement **sous le plateau** maintenue par deux brides vissées.

---

## 3. Architecture matérielle finale, photos et schémas

### 3.1 Galerie de l'installation finale

| Vue de dessus (implantation complète) | Vue de dessous (passage de câble & pieds) |
| :---: | :---: |
| ![Vue de dessus du banc final](images/vue_de_dessus.jpg) | ![Vue de dessous du banc final](images/vue_de_dessous.jpg) |
| *UNO R3 vissée en haut à gauche, 3 fils directs (`5V`, `GND`, `D9`), lecteur calé par pointes + élastiques, SG90 en tranche basse.* | *4 patins antidérapants vissés aux angles et nappe 3 fils guidée sous le plateau par 2 brides (vis + élastiques) jusqu'au raccord Dupont.* |

### 3.2 Cinématique de la biellette articulée (Fente externe vs Fente supérieure)

| Carte insérée à fond (`INSERTED`) | Carte sortie à fond (`REMOVED`) | Variante rallonge (Fente interne / CPS) |
| :---: | :---: | :---: |
| ![Carte insérée à fond](images/cinemathique_carte_inseree.jpg) | ![Carte sortie à fond](images/cinemathique_carte_sortie.jpg) | ![Rallonge fente supérieure](images/rallonge_fente_superieure.jpg) |
| *Palonnier SG90 relevé : la bielle pousse la carte dans l'axe jusqu'en butée des contacts PC/SC, puis revient à `90°` sans retirer la carte.* | *Palonnier SG90 abaissé : l'articulation tire franchement la carte hors de la zone de lecture sans la coincer de travers.* | *Ajout d'une lame métallique plate entre la bielle et la carte supérieure pour piloter la fente interne (`slot 1`) avec le même servo.* |

### 3.3 Schéma de câblage électronique (Montage final 3 fils)

![Schéma de câblage électronique](images/schema_cablage_electronique.svg)

| Broche Servomoteur SG90 | Couleur nappe SG90 | Fil Dupont (côté UNO) | Broche Arduino / Elegoo UNO R3 | Rôle électrique |
| :--- | :--- | :--- | :--- | :--- |
| **VCC (`+4,8–5 V`)** | Rouge | Rouge | **`5V`** *(connecteur `POWER` à gauche)* | Alimentation 5 V issue du port USB-B |
| **GND (`0 V`)** | Marron | Noir | **`GND`** *(connecteur `POWER` à gauche)* | Masse commune directe |
| **Signal PWM** | Orange / Jaune | Orange | **`~9` (`D9`)** *(connecteur `DIGITAL PWM~` à droite)* | Commande angulaire PWM 50 Hz (`10°..170°`) |
| *(Réservé Servo 2)* | *(Orange / Jaune)* | *(Au choix)* | **`~10` (`D10`)** *(réservée dans le firmware)* | Évolution bi-servo simultanée |

> [!NOTE]
> **Annexe historique (mode laboratoire / calibration manuelle sans PC) :** Le sketch optionnel [`firmware/calibration_joystick/calibration_joystick.ino`](../firmware/calibration_joystick/calibration_joystick.ino) reste disponible dans le dépôt si vous souhaitez brancher temporairement un joystick analogique **KY-023** (`+5V` → `5V`, `GND` → `GND`, `VRx` → `A0`, `SW` → `D2`) sur une breadboard pour explorer manuellement des angles. Il n'est **pas nécessaire** sur le banc final grâce à la commande interactive `banc-cv calibrate`.

---

## 4. Inventaire complet du dépôt (Firmwares, Cœur Python, Packaging & Tests)

| Chemin | Rôle & Usage principal |
| :--- | :--- |
| [`banc_test/firmware/banc_test_servo/banc_test_servo.ino`](../banc_test/firmware/banc_test_servo/banc_test_servo.ino) | Firmware de production (9600 bauds, zéro `String` dynamique, état persisté en EEPROM via `EEPROM.update`). Supporte `MOVE`, `ANGLE`, `TEAR` (immédiat ou différé non-bloquant), `GLITCH`, `ABORT`, `REST`, `DETACH`, `STATUS`, `STATE`, `SET_STATE`, `RESET_STATE`, `PING` + auto-detach à `350 ms`. |
| [`firmware/calibration_joystick/calibration_joystick.ino`](../firmware/calibration_joystick/calibration_joystick.ino) | Firmware optionnel d'atelier pour piloter manuellement le SG90 avec un joystick `KY-023` (zone morte `380–640`, pas de `1°`, clic `SW` → `90°`). |
| [`banc_test/hardware/servo.py`](../banc_test/hardware/servo.py) | Pilote série multi-OS (`COM*` Windows / `/dev/cu.*` macOS / `/dev/ttyACM*` Linux) avec auto-détection USB et commandes typées. |
| [`banc_test/hardware/reader.py`](../banc_test/hardware/reader.py) | Pilote PC/SC (`pyscard`) multi-fentes avec lecture d'ATR et surcharge par variables d'environnement (`BANC_CV_READER_SLOT_1/2`). |
| [`banc_test/config.py`](../banc_test/config.py) | Stockage typé de `calibration.json` par banc (`~/.config/banc-cv/` sur macOS, `%APPDATA%\banc-cv\` sur Windows) incluant angles et `timings`. |
| [`banc_test/bench.py`](../banc_test/bench.py) | Contrôleur métier `BenchController` : `insert_card` (avec rattrapage dynamique `+1°..+3°` et retour repos `90°`), `remove_card`, `tear_card`, `partial_insert`, `glitch_card`, `ensure_state`. |
| [`banc_test/session.py`](../banc_test/session.py) | Serveur de session persistante NDJSON (`banc-cv session --machine`) évitant le reset série DTR entre les steps BDD. |
| [`banc_test/calibration_runner.py`](../banc_test/calibration_runner.py) | Assistant interactif de calibration automatique multi-phases et mesure des temps physiques de déplacement. |
| [`banc_test/firmware_manager.py`](../banc_test/firmware_manager.py) | Extraction et téléversement automatique du firmware embarqué via `arduino-cli` (`banc-cv flash-firmware`). |
| [`banc_test/cli.py`](../banc_test/cli.py) | Point d'entrée CLI unifié `banc-cv` (mode humain ANSI et mode `--machine` JSON déterministe, codes de sortie `0..3`). |
| [`packaging/`](../packaging/) | Configuration PyInstaller (`banc-cv.spec`), script de release (`build_release.py`) et installeurs/désinstalleurs `macOS` & `Windows`. |
| [`examples/cucumber-ts/`](../examples/cucumber-ts/) | Exemple complet d'intégration TypeScript + `@cucumber/cucumber` (`BenchCliClient` & `BenchSessionClient`). |
| [`tests/`](../tests/) | Suite de tests automatisés (`test_bench_unit.py`, `test_cli_commands.py`, `test_e2e_cli.py`, `test_uninstaller.py`). |

---

## 5. Limites connues et bonnes pratiques d'exploitation

1. **Couple du micro-servo SG90 (`~1,8 kg·cm`) :** Toujours privilégier un point d'ancrage rapproché sur le palonnier du SG90 et veiller à l'alignement axial lecteur ↔ servo (voir [`Guide_Fabrication_DIY.md`](Guide_Fabrication_DIY.md)).
2. **Zéro chauffe au maintien :** Grâce au retour à `90°` suivi de l'auto-`detach` à `350 ms`, le servo est libre hors mouvement et ne bourdonne jamais.
3. **Mise en veille USB de certains lecteurs PC/SC :** Après une longue inactivité, l'OS peut suspendre le port USB du lecteur ; désactiver la suspension sélective USB sur le port du banc en environnement CI continu.
4. **Reset matériel `DTR` de l'UNO R3 (`~2,2 s`) :** Inhérent à toute ouverture fraîche du port série sur UNO R3. Utiliser **`banc-cv session --machine`** dans vos suites Gherkin pour descendre sous `< 10 ms` de latence de commande.
5. **Sélection de fente :** Un seul SG90 sur `D9` pilote la fente à laquelle sa biellette est reliée (biellette courte sur la carte basse `slot 2`, ou lame rallonge sur la carte haute `slot 1`).

---

## 6. Feuille de route — Évolution vers un 2e servomoteur simultané (`D10` réservée)

Pour piloter **simultanément la fente `1` (CPS) et la fente `2` (Carte Vitale)** sans changer de biellette, la broche **`D10`** (PWM Timer1, partagée avec `D9` par `Servo.h`) est déjà réservée :

1. **Câblage matériel :**
   - Signal PWM du 2e SG90 → **`D10`** de l'UNO R3.
   - Alimentation `+5V` / `GND` :
     - Si les 2 servos sont **toujours séquencés l'un après l'autre** (jamais en mouvement au même instant), l'alimentation USB 5 V reste suffisante grâce à l'auto-detach.
     - Si les 2 servos doivent **bouger simultanément**, alimenter leurs fils `+5V` via une alimentation `5 V / 2 A` externe (ou module MB102) en reliant impérativement son `GND` au `GND` de l'UNO R3.
2. **Firmware (`banc_test_servo.ino`) :**
   - Activer `PIN_SERVO_2 = 10` avec deux instances `Servo servos[2]` et deux octets d'état EEPROM (`EEPROM_ADDR_STATE_1 = 2`, `EEPROM_ADDR_STATE_2 = 3`).
   - Supporter le préfixe `S1:` / `S2:` sur le port série (avec repli implicite sur `S1` pour conserver 100 % de rétrocompatibilité).
3. **Couche Python (`banc_test/`) :**
   - `calibration.json` stocke déjà `slot_1` et `slot_2` séparément ; seul `ServoDriver` aura à préfixer l'identifiant de servo selon `--slot`.
