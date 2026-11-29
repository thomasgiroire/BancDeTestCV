# Dossier complet — Banc de test physique de cartes Vitale / CPS (Lecteur PC/SC bi-fente)

## 1. Objectif du projet

Ce projet vise à automatiser l'insertion et le retrait physiques de cartes à puce (type **carte Vitale** ou **CPS**) dans un **lecteur bi-fente PC/SC** (fentes `1` et `2`), afin d'exécuter des scénarios de tests matériels et logiciels reproductibles depuis un ordinateur (macOS / Windows) via liaison USB / Série et interface PC/SC.

---

## 2. Histoire du projet : chronologie des essais, blocages et solutions

### Étape 1 — Prise en main et connexion à l'Arduino
- **Constat initial :** Le répertoire de travail était vide. L'Elegoo UNO R3 branchée en USB sur `/dev/cu.usbmodem2101` contenait un ancien firmware RFID (`MFRC522`).
- **Actions :**
  - Création de l'environnement Python (`.venv`) avec `pyserial`.
  - Installation d'`arduino-cli` (`1.6.0`), du cœur `arduino:avr@1.8.8` et de la bibliothèque `Servo@1.3.0`.
  - Téléversement du premier firmware de pilotage série (`banc_test_servo.ino`) et validation de la communication à `9600 bauds`.

### Étape 2 — Câblage du servomoteur SG90 et premiers blocages
- **Blocage 1 (alimentation) :** Lors des premiers envois de commandes (`EXT_IN`, `EXT_OUT`), l'Arduino répondait `OK`, mais le servo restait immobile : le module d'alimentation **MB102** sur la breadboard n'était pas allumé.
- **Blocage 2 (masse commune) :** L'inspection du câblage a révélé l'absence de fil reliant le rail bleu `GND (-)` de la breadboard à une broche `GND` de l'Elegoo UNO R3. Sans masse commune, le signal PWM de la broche `D9` n'avait aucune référence.
- **Résolution :** Ajout du fil de masse commune `GND` → le servo a immédiatement répondu aux commandes.

### Étape 3 — Calibration manuelle au joystick (`KY-023`)
- **Objectif :** Piloter le servo en direct au joystick pour mettre au point la biellette.
- **Blocages rencontrés :**
  1. **Dérive au repos :** La zone morte initiale (`460–560`) était trop étroite pour le stick utilisé, provoquant une dérive continue dans une direction. → **Solution :** élargissement de la zone morte à `380–640`.
  2. **Mouvement trop rapide :** Le pas de `1 à 4°` toutes les `25 ms` manquait de finesse pour repérer le degré exact. → **Solution :** passage à `1°` par pas avec pause progressive (`35–100 ms`).
  3. **Bourdonnement en butée :** En fin de course (`0°` / `180°`), le SG90 forçait contre sa butée mécanique. → **Solution :** restriction de la plage sûre logicielle à `10°–170°`.

### Étape 4 — Mise au point mécanique (palonnier & biellette)
- **Constat :** Le servo parvenait à retirer la carte mais bloquait pour l'insérer à fond contre les contacts à ressort du lecteur.
- **Cause :** La biellette était fixée sur le trou le plus éloigné du palonnier (bras de levier maximal = couple minimal) et poussait en biais.
- **Solution :** Rapprocher le point de pivot vers le centre du palonnier et aligner le palonnier à `90°` par rapport à la biellette à mi-course.

### Étape 5 — Détection PC/SC des cartes côté poste hôte
- **Actions :** Installation de `pyscard` dans `.venv`, détection automatique des deux fentes PC/SC (`(1)` et `(2)`) et lecture de l'ATR (`3B AC 00 40 2A 00 12 25 00 64 80 00 03 10 00 90 00`).
- **Outil créé :** `scripts/monitor_cards.py` pour afficher en temps réel l'instant exact où la carte devient `LISIBLE` ou `NON LISIBLE`.

### Étape 6 — Calibration automatique et itérations UI/UX
- **Évolution de `scripts/calibrate_angles.py` :**
  1. Ajout de la commande `ANGLE:<0-180>` dans `banc_test_servo.ino` et initialisation à `90°` dans `setup()` (pour éviter le saut brusque à `20°` à chaque ouverture du port série).
  2. Séquence adaptée au montage réel : départ à `90°` (carte insérée), confirmation par **barre ESPACE**, suppression de l'ancien `calibration.json`.
  3. **Phase 1 (Retrait)** `90° → 10°` puis **Phase 2 (Insertion)** vers `170°`, avec approche rapide (`3°`) puis affinage exact (`1°`) et arrêt de sécurité (`+2°`) pour ne pas tordre la carte.
  4. **Phase 3 (Validation)** : `3` cycles consécutifs réussis requis, avec marges séparées (`--margin-out 6°` pour atteindre franchement le 2e trait visuel de retrait, `--margin-in 3°` pour une insertion douce) et affinage automatique à `1°`.
  5. **Interface terminal ANSI/ASCII :** Animation directionnelle (`»` au retrait, `«` à l'insertion) et schéma en direct `[LECTEUR]══[CARTE]`.

### Étape 7 — Pilotage unitaire et endurance
- Création de `scripts/move_card.py` (`insert`, `remove`, `rest`) et `scripts/test_cycles.py` (test d'endurance sur `N` cycles).
- **Dernier constat :**
  - Certains lecteurs USB PC/SC peuvent se mettre en **veille USB** (renvoyant `NON LISIBLE` même carte insérée tant qu'ils ne sont pas réveillés).
  - Pour éviter de faire chauffer le SG90 en maintien, `move_card.py insert` vérifie la lecture de la carte puis revient automatiquement en position repos (`90°`).

---

## 3. Architecture matérielle et schémas

### Schéma de câblage électrique

```text
  [ Elegoo UNO R3 ]                  [ Breadboard 830 pts ]           [ Alim MB102 (5V) ]
  ┌───────────────┐                  ┌────────────────────┐           ┌─────────────────┐
  │            D9 ├──────────────────┤ Signal (Jaune)     │           │                 │
  │               │                  │   └─► Servo SG90   │           │                 │
  │   (D10 rés.)  │  (Réservée 2e    │                    │           │                 │
  │               │   servo futur)   │                    │           │                 │
  │           GND ├──────────────────┤ Rail bleu GND (-)  ◄───────────┤ GND (-)         │
  │               │                  │   └─► Servo Marron │           │                 │
  │               │                  │                    │           │                 │
  │               │                  │ Rail rouge +5V (+) ◄───────────┤ +5V (Cavaliers) │
  │               │                  │   └─► Servo Rouge  │           └─────────────────┘
  │               │                  └────────────────────┘
  │            5V ├──────────────────► +5V  ┐
  │            A0 ├──────────────────► VRx  ├─ [ Joystick KY-023 ] (calibration manuelle)
  │            D2 ├──────────────────► SW   ┘  (GND sur rail bleu)
  └───────────────┘
```

### Schéma mécanique (vue du dessus)

```text
          [   Lecteur Carte   ]
          |    [  Carte  ]    |
          +----+---------+----+
               |   (*)   |   <-- Point de fixation sur la carte
                    |
                    |  <-- BIELLETTE
                    |
        (o) . . . .(*) . . . (o)   <-- PALONNIER vissé sur l'axe du SG90
         ^          ^
    Axe SG90    Pivot rapproché = plus de couple à l'insertion
```

---

## 4. Inventaire des firmwares et scripts créés

| Fichier | Rôle & Usage principal |
| :--- | :--- |
| `firmware/banc_test_servo/banc_test_servo.ino` | Firmware principal (9600 bauds). Supporte `EXT_IN`, `EXT_OUT`, `INT_IN`, `INT_OUT` et `ANGLE:<0-180>`. Démarre à `90°`. |
| `firmware/calibration_joystick/calibration_joystick.ino` | Firmware de calibration manuelle au joystick KY-023 (zone morte `380–640`, pas fin `1°`, clic `SW` → `90°`). |
| `scripts/test_connection.py` | Vérifie la connexion série avec l'Arduino et permet d'envoyer une commande ponctuelle (`--cmd ANGLE:95`). |
| `scripts/monitor_cards.py` | Moniteur PC/SC temps réel des fentes du lecteur de carte (`--once` pour un état ponctuel). |
| `scripts/calibrate_angles.py` | Calibration automatique complète (départ `90°`, `ESPACE`, approche `3°` + affinage `1°`, marges `-6°/+3°`, validation `3/3`, export `calibration.json`). |
| `scripts/test_cycles.py` | Test d'endurance sur `N` cycles (`--cycles 20`) à partir de `calibration.json`, avec taux de réussite et durée moyenne. |
| `banc_test/hardware/` | Couche matérielle : `ServoDriver` (série 9600 bauds, `ANGLE`/`PING`/`STATUS`) et `SmartCardReader` (PC/SC bi-fente). |
| `banc_test/config.py` | Lecture/écriture typée de `calibration.json` (`CalibrationStore`, `SlotCalibration`). |
| `banc_test/bench.py` | Façade métier unique `BenchController` (`insert_card` avec retry dynamique `+1°..+3°` et maintien vérifié au retour `90°`, `remove_card`, `rest`). |
| `banc_test/cli.py` | Commande CLI unifiée `./banc-cv` (`status`, `insert`, `remove`, `rest`, `endurance`, `calibrate`, `monitor`). |
| `banc_test/calibration_runner.py` | Assistant de calibration 4 phases (`--margin-out 21°`, `--max-margin-in 25°`, `10` cycles consécutifs, conservation multi-slots et conseils auto en cas d'échec). |
| `scripts/move_card.py` | Adaptateur CLI compatible (`insert`, `remove`, `rest`) s'appuyant sur `BenchController`. |
| `tests/test_bench_unit.py` | Suite de tests unitaires (mocks servo & lecteur PC/SC) validant les retries dynamiques et le maintien au repos. |

---

## 5. Limites constatées et pistes d'évolution

1. **Couple limité du SG90 (`~1,8 kg·cm`) :** Sensible au bras de levier et aux frottements de la carte sur le support.
2. **Bourdonnement au maintien :** Le SG90 vibre légèrement lorsqu'il maintient une position sous contrainte. L'appel à `servoTest.detach()` après mouvement ou le retour à `90°` résout ce point.
3. **Mise en veille USB du lecteur :** En cas d'inactivité prolongée, certains lecteurs USB passent en veille et retournent `NON LISIBLE` jusqu'à réveil.
4. **Reset série de l'UNO R3 :** Toute ouverture du port série depuis Python réinitialise la carte (`DTR`), imposant une pause de `~2,2 s` au démarrage de chaque commande unitaire (résolu par le mode `banc-cv session`).
5. **Sélection manuelle de fente :** Un seul servo pilote une carte à la fois (`D9`).

---

## 6. Feuille de route — Évolution vers un 2e servomoteur (`D10` réservée)

Pour piloter **simultanément la CPS (fente `1`) et la Carte Vitale (fente `2`)** sans déplacer la biellette, la broche **`D10`** (PWM Timer1, partagée avec `D9` par la bibliothèque `Servo.h`) est réservée dans le firmware.

### Ce qu'il faudra faire le jour de l'ajout du 2e servo :
1. **Câblage matériel :**
   - Fil Signal (Jaune) du 2e SG90 → **`D10`** de l'Elegoo UNO R3.
   - Alimentation `+5V` (Rouge) et `GND` (Marron) du 2e SG90 → rails `+5V`/`GND` du module **MB102** *(attention : si les 2 servos bougent au même instant, prévoir une alimentation `5V / 2A` stable sur le MB102, ou séquencer les mouvements sur l'UNO R3)*.
2. **Firmware (`banc_test_servo.ino`) :**
   - Décommenter `PIN_SERVO_2 = 10` et déclarer un tableau `Servo servos[2]` + `int angleActuel[2]` + `CardState etatCarte[2]` (avec 2 octets distincts en EEPROM : `EEPROM_ADDR_STATE_1 = 2`, `EEPROM_ADDR_STATE_2 = 3`).
   - Étendre le protocole série avec un préfixe optionnel `S1:` / `S2:` (ou `SLOT:1|2` sélectionnant le servo actif, défaut `1` pour rétrocompatibilité 100%).
3. **Couche Python (`banc_test/`) :**
   - `calibration.json` gère **déjà** `slot_1` et `slot_2` indépendamment (angles + `timings`).
   - `ServoDriver` passera simplement `slot` dans les commandes (`S<slot>:MOVE:...` ou `SLOT:<slot>`).
   - Aucun changement de contrat CLI ou NDJSON côté automate (`--slot 1` / `--slot 2` existent déjà partout).
