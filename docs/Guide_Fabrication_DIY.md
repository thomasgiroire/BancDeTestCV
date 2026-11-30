# Guide de fabrication DIY — Construire son banc de test lecteur de carte chez soi

Ce guide explique pas à pas comment **fabriquer physiquement, câbler, flasher et calibrer** le banc de test automatisé de cartes à puce (Carte Vitale / CPS / PC/SC) chez soi ou au bureau, en **~45 à 60 minutes** et pour un budget matériel inférieur à **25 €** (hors lecteur de carte).

![Schéma industriel — Vue de dessus et vue de dessous](images/schema_industriel_banc_de_test.jpg)

---

## 1. Liste du matériel (BOM) & outillage

### 1.1 Composants électroniques et mécaniques

> 💡 **Astuce budget :** La quasi-totalité des pièces électroniques se trouve dans n'importe quel *Starter Kit Arduino / Elegoo UNO R3* standard (~20–25 €), ou à l'unité pour moins de 15 €. Aucune soudure n'est nécessaire !

| Qté | Composant | Rôle & Remarques pratiques |
| :---: | :--- | :--- |
| **1** | **Carte Arduino UNO R3** (officielle ou clone type *Elegoo UNO R3*) + son câble **USB-A vers USB-B** | Pilote le servomoteur via USB Série (`9600 bauds`) et fournit le `+5V` USB. |
| **1** | **Micro-servomoteur Tower Pro SG90 (9g)** + son sachet de **palonniers plastiques blancs** et ses petites vis | Actionneur principal (`~1,8 kg·cm`). **Conservez bien au moins 2 palonniers blancs** : le 1er va sur l'axe du servo, le 2e sert de **bielle articulée** ! |
| **3** | **Fils jumpers Dupont Mâle–Mâle** (`10` à `15 cm`, idéalement Rouge, Noir, Orange) | Relient directement le connecteur femelle 3 points de la nappe du SG90 aux headers de l'UNO R3 (`5V`, `GND`, `D9`). |
| **1** | **Lecteur de carte à puce PC/SC** (simple ou bi-fente) + son câble USB | Le lecteur testé par vos scénarios logiciels. |
| **1 à 2** | **Cartes à puce de TEST** (Carte Vitale de test, CPS de test ou carte à puce vierge) | ⚠️ **Ne percez jamais une vraie carte personnelle !** Utilisez une carte de test dédiée au banc (ou collez une languette plastique percée au bas de la carte si vous ne devez pas la percer). |
| **1** | **Planche en bois massif / pin / contreplaqué** (`~18 × 28 cm`, ép. `15` à `18 mm`) | Plateau supérieur rigide supportant l'UNO R3, le lecteur et le servo. *(Optionnel : une seconde planchette ou tasseaux dessous pour un double fond encore plus stable).* |
| **4** | **Pieds / butées rondes en caoutchouc antidérapant** (`Ø 20–25 mm`, haut. `10–15 mm`) + 4 vis à bois | Indispensables sous la planche : ils empêchent le banc de glisser sur le bureau **et** surélèvent le châssis pour laisser passer la nappe du servo dessous sans l'écraser. |
| **5** | **Petits clous à tête plate** (`25–30 mm`) | `4` clous latéraux + `1` clou de butée arrière pour immobiliser le lecteur sans l'abîmer ni le coller. |
| **4** | **Petits élastiques solides** (noirs ou caoutchouc) | `2` sur le dessus (tendus entre les clous latéraux pour plaquer le lecteur) + `2` sous la planche (brides passe-câble). |
| **8 à 10** | **Petites vis à bois** (`3 × 12 mm` ou `3 × 16 mm`) + `1` mini-vis/goupille (`Ø 1,5 mm`) | Fixation de l'UNO R3 (`2` à `3` vis), brides passe-câble sous la planche (`4` vis) et articulation de la biellette. |
| *(Option)* | **Lame plate rigide** (aluminium fin, mécano ou plastique rigide `~10–12 cm`) | Uniquement si vous souhaitez aussi actionner la **fente supérieure/interne** d'un lecteur bi-fente avec le même servo. |

### 1.2 Outillage requis
- Tournevis cruciforme (`PH1` / `PH2`) + petit tournevis de précision (`PH0` pour les vis du SG90)
- Petit marteau (pour les clous de calage du lecteur)
- Foret fin **`Ø 1,5 mm` ou `2 mm`** (ou aiguille / poinçon chauffé) pour percer le trou de pivot au bas de la carte de test
- Crayon à papier et règle

---

## 2. Préparation du châssis en bois (Dessus & Dessous)

| Implantation sur le plateau (Vue de dessus) | Guidage sous le plateau (Vue de dessous) |
| :---: | :---: |
| ![Vue de dessus](images/vue_de_dessus.jpg) | ![Vue de dessous](images/vue_de_dessous.jpg) |

1. **Visser les 4 pieds antidérapants sous la planche :**
   - Retournez la planche et vissez un patin en caoutchouc à chaque angle (à `~2 cm` des bords).
   - Vérifiez que la planche posée à plat sur la table ne boite pas et laisse un vide d'au moins **`8` à `10 mm`** dessous pour le câble du servo.
2. **Positionner et immobiliser le lecteur de carte au centre :**
   - Posez le lecteur au centre de la planche, fente d'insertion orientée **vers le bas** (vers vous) et sortie du câble USB vers le **haut**.
   - Insérez la carte de test dans la fente basse : son bord inférieur doit s'arrêter à **`~2,5` à `3,5 cm`** du bord inférieur de la planche (pour laisser la place au débattement de la biellette).
   - Plantez **`4` clous au ras des flancs gauche et droit** du lecteur (deux en haut, deux en bas) en laissant dépasser les têtes d'environ `5 mm` au-dessus du boîtier.
   - Plantez **`1` clou de butée juste derrière le haut du lecteur** : c'est **crucial**, car lorsque le servo pousse la carte contre les contacts à ressort du lecteur, le lecteur reculerait sans cette butée !
   - Tendez **`2` élastiques** horizontalement d'un clou gauche au clou droit correspondant pour plaquer fermement le lecteur contre le bois (démontable en 2 secondes sans colle).
3. **Fixer la carte Arduino / Elegoo UNO R3 :**
   - Placez l'UNO R3 dans le **coin supérieur gauche**, connecteur USB-B gris dirigé **vers le bord supérieur** de la planche.
   - Fixez-la sans serrer excessivement avec `2` ou `3` petites vis à travers les trous de fixation du PCB (évitez que la tête de vis ne touche une piste voisine ; une petite rondelle nylon/carton est idéale).

---

## 3. Montage du servomoteur SG90 et fabrication de la biellette articulée

> [!IMPORTANT]
> **Le secret de la fiabilité mécanique :** Un SG90 développe `~1,8 kg·cm`. Si vous reliez une tige rigide unique, elle va pousser la carte en biais et la coincer dans les glissières du lecteur. L'utilisation d'une **biellette articulée à 2 segments** (le palonnier moteur + un 2e palonnier servant de bielle libre) transforme la rotation du servo en une poussée quasi-linéaire dans l'axe de la fente !

### 3.1 Mettre le servo à `90°` (neutre) AVANT de visser le palonnier
Avant tout assemblage mécanique, flashez le firmware (voir [Section 5](#5-flash-du-firmware-calibration-et-validation)) ou branchez l'UNO R3 déjà flashée : à la mise sous tension, le firmware positionne automatiquement l'axe du SG90 à **`90°` exactement**. Débranchez ensuite l'USB sans tourner l'axe blanc à la main.

### 3.2 Encastrer / fixer le SG90 sur la tranche avant (basse)
- Présentez le SG90 sur la **tranche inférieure de la planche**, axe cranté blanc **orienté vers le haut** (perpendiculaire à la planche), légèrement décalé (`~1` à `1,5 cm`) à gauche de l'axe du trou de la carte afin que le bras du palonnier tombe pile en face du trou à mi-course.
- Vissez les deux oreilles latérales du SG90 dans l'épaisseur de la planche (ou dans le rebord inférieur si vous utilisez deux planches superposées comme sur les photos).

### 3.3 Assembler la biellette articulée sur la carte de test

| Position carte insérée à fond | Position carte retirée à fond | Option rallonge (fente supérieure) |
| :---: | :---: | :---: |
| ![Carte insérée](images/cinemathique_carte_inseree.jpg) | ![Carte sortie](images/cinemathique_carte_sortie.jpg) | ![Rallonge fente supérieure](images/rallonge_fente_superieure.jpg) |

1. **Préparer la carte de test :**
   - Percez un petit trou propre (**`Ø 1,5` à `2 mm`**) au milieu de la largeur de la carte, à environ **`5` à `7 mm`** de son bord inférieur.
   - *Alternative sans percer la carte :* collez au ruban adhésif double-face fort une petite languette de plastique rigide dépassant de `1 cm` au bas de la carte et percez la languette.
2. **Assembler les 2 palonniers plastiques :**
   - **Segment 1 (Palonnier moteur, sur l'axe du SG90) :** utilisez un palonnier simple bras.
   - **Segment 2 (Bielle flottante, vers la carte) :** prenez le palonnier double bras fourni avec le SG90.
   - Reliez l'extrémité de la bielle au **3e ou 4e trou du palonnier moteur** (à `~12–15 mm` du centre de l'axe SG90 : **pas tout au bout** pour conserver un bon couple d'insertion, mais assez loin pour obtenir les `~12 à 16 mm` de course linéaire nécessaires entre carte insérée et carte retirée) à l'aide d'une toute petite vis auto-taraudeuse fournie avec le SG90.
   - ⚠️ **Laissez `0,5 mm` de jeu axial sur cette petite vis d'articulation** : les deux pièces blanches doivent pivoter librement l'une par rapport à l'autre sans frottement !
3. **Relier la bielle à la carte :**
   - Engagez la carte à mi-course dans le lecteur.
   - Fixez l'autre extrémité de la bielle dans le trou de la carte avec une petite vis M1.5/M2 (tête dessous ou dessus, sans serrer à bloc pour garder un pivot libre).
   - Le SG90 étant à `90°`, emboîtez le palonnier moteur sur l'axe cranté blanc à mi-course et vissez la vis centrale d'axe du SG90.
4. *(Optionnel)* **Fabriquer la rallonge pour la fente supérieure (`slot 1`) :**
   - Pour piloter la carte logée dans la fente haute/interne sans déplacer le servo, intercalez simplement une **petite lame plate rigide en aluminium ou plastique percée aux deux bouts** (`~11 cm`) entre la bielle blanche et le bas de la carte supérieure (voir 3e photo ci-dessus).

---

## 4. Câblage électronique (3 fils directs + passage propre sous le châssis)

![Schéma de câblage électronique](images/schema_cablage_electronique.svg)

### 4.1 Guidage de la nappe sous la planche
1. Faites passer la nappe 3 fils du SG90 (Marron / Rouge / Orange) **sous la planche** en ligne droite du bas vers le haut.
2. Vissez deux paires de petites vis espacées de `~2 cm` sous la planche (sans traverser le plateau !) et tendez un petit élastique sur chaque paire pour plaquer la nappe contre le bois (**zéro fil qui traîne**).
3. En haut de la planche, enfichez les **3 jumpers Dupont Mâle–Mâle** dans la prise femelle noire 3 points du servo.

### 4.2 Branchement sur l'Arduino / Elegoo UNO R3

| Fil côté nappe SG90 | Fil jumper Dupont | Broche exacte sur l'UNO R3 | Vérification |
| :--- | :--- | :--- | :--- |
| **Rouge** (`VCC`) | **Rouge** | **`5V`** *(rangée gauche `POWER`)* | ⚠️ Ne pas brancher sur `3.3V` ni `Vin` ! |
| **Marron** (`GND`) | **Noir** | **`GND`** *(rangée gauche `POWER`)* | Juste à côté de la broche `5V`. |
| **Orange / Jaune** (`SIG`) | **Orange** | **`~9` (`D9`)** *(rangée droite `DIGITAL PWM~`)* | Deuxième broche en partant du bas du bloc `8..AREF`. |

> [!TIP]
> **Pourquoi n'y a-t-il besoin d'aucune alimentation externe ?**
> Un port USB standard délivre jusqu'à `500 mA`. En course légère, un unique SG90 consomme `~150–250 mA` pendant moins d'une seconde, puis le firmware `banc_test_servo.ino` ramène le bras au neutre (`90°`) et appelle automatiquement **`servoTest.detach()` après `350 ms`**. Le courant de maintien tombe alors à **`0 mA`** : l'UNO R3 ne reset jamais, le régulateur USB reste froid et le servo ne bourdonne pas.

---

## 5. Flash du firmware, calibration automatique et validation

### 5.1 Installer l'outil `banc-cv` sur votre ordinateur (macOS ou Windows)

Téléchargez la dernière archive pré-compilée sur **[GitHub Releases](https://github.com/thomasgiroire/BancDeTestCV/releases/latest)** (aucun Python requis) :

> **Lien sans version :** `banc-cv-macos-arm64.zip` et `banc-cv-windows-x86_64.zip` sont des alias stables (copie identique de l'archive versionnée) qui existent à partir de la prochaine release publiée après la 0.4.0. Une version précise se télécharge aussi par `https://github.com/thomasgiroire/BancDeTestCV/releases/download/vX.Y.Z/banc-cv-X.Y.Z-<os>-<arch>.zip`. Le dossier extrait garde le nom versionné (`banc-cv-X.Y.Z-<os>-<arch>/`).

- **Sur macOS (Terminal) :**
  ```bash
  curl -fsSL -o /tmp/banc-cv-macos.zip \
    https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-macos-arm64.zip \
    && unzip -qo /tmp/banc-cv-macos.zip -d /tmp/banc-cv-pkg \
    && /tmp/banc-cv-pkg/banc-cv-*/install.sh \
    && rm -rf /tmp/banc-cv-macos.zip /tmp/banc-cv-pkg
  ```
- **Sur Windows (PowerShell) :**
  ```powershell
  $Zip = "$env:TEMP\banc-cv-windows.zip"
  $Dir = "$env:TEMP\banc-cv-pkg"
  Invoke-WebRequest -Uri "https://github.com/thomasgiroire/BancDeTestCV/releases/latest/download/banc-cv-windows-x86_64.zip" -OutFile $Zip
  Expand-Archive -Path $Zip -DestinationPath $Dir -Force
  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
  & (Get-ChildItem -Path $Dir -Filter "install.ps1" -Recurse | Select-Object -First 1).FullName
  Remove-Item $Zip, $Dir -Recurse -Force
  ```
  *(Note Windows : si votre clone UNO R3 utilise une puce USB CH340, installez le pilote CH340 standard si aucun port `COMx` n'apparaît dans le Gestionnaire de périphériques).*

### 5.2 Téléverser le firmware Arduino (`1` seule fois)
Branchez le câble USB de l'UNO R3 et le câble USB du lecteur PC/SC à l'ordinateur :

- **Méthode automatique en 1 commande** (avec [`arduino-cli`](https://arduino.github.io/arduino-cli/) installé : `brew install arduino-cli` sur macOS ou `winget install ArduinoSA.CLI` sur Windows) :
  ```bash
  banc-cv flash-firmware
  ```
- **Méthode graphique avec Arduino IDE :**
  Ouvrez [`banc_test/firmware/banc_test_servo/banc_test_servo.ino`](../banc_test/firmware/banc_test_servo/banc_test_servo.ino), sélectionnez la carte **Arduino Uno** et le port USB correspondant, puis cliquez sur **Téléverser**.

### 5.3 Lancer la calibration automatique de votre banc (`1` seule fois)
Chaque montage artisanal ayant ses propres millimètres d'écart, `banc-cv` inclut un assistant qui découvre tout seul les angles exacts d'insertion et de retrait en écoutant le lecteur PC/SC :

```bash
# Pour calibrer la fente externe (ex: slot 2) ou interne (slot 1) :
banc-cv calibrate --slot 2
```

1. Le servo se place automatiquement à **`90°`**.
2. Insérez la carte à fond à la main (si besoin, ajustez d'un cran le palonnier sur l'axe du servo) et appuyez sur **`ESPACE`**.
3. L'assistant retire progressivement la carte jusqu'à perte de l'ATR (`NON LISIBLE`), puis la réinsère au degré près jusqu'à lecture franche (`LISIBLE`), ajoute les marges de sécurité, chronomètre la mécanique et valide **10 cycles consécutifs** avant d'enregistrer votre fichier `calibration.json`.

### 5.4 Tester vos premiers mouvements et l'endurance !

```bash
# Vérifier l'état complet (UNO R3 + lecteur PC/SC + calibration)
banc-cv status

# Retirer puis réinsérer physiquement la carte
banc-cv remove --slot 2
banc-cv insert --slot 2

# Tester un arrachage rapide (simulation retrait brusque pendant signature)
banc-cv tear --slot 2

# Valider la fiabilité mécanique sur 20 cycles d'affilée
banc-cv endurance --slot 2 --cycles 20
```

---

## 6. Dépannage rapide (Troubleshooting DIY)

| Symptôme observé | Cause probable | Solution immédiate |
| :--- | :--- | :--- |
| **`banc-cv status` dit `OK`, mais le servo ne bouge pas du tout** | Fil `D9`, `5V` ou `GND` mal enfiché dans le raccord Dupont ou décalé d'un cran sur le header de l'UNO R3. | Vérifiez que le fil Orange est bien sur `~9` (et non `8` ou `10`) et le couple Rouge/Noir sur `5V`/`GND`. |
| **Le servo tire bien la carte, mais bloque avant de l'enfoncer tout au fond** | Bras de levier trop long sur le palonnier (manque de couple face aux ressorts du lecteur) ou lecteur qui recule légèrement. | 1) Rapprochez d'un ou deux trous l'articulation vers le centre de l'axe du SG90.<br>2) Vérifiez le clou de butée arrière derrière le lecteur. |
| **L'articulation blanche plie dans le mauvais sens ou se bloque à plat** | Alignement au neutre (`90°`) trop tendu (point mort mécanique). | Décalez le palonnier d'une dent sur l'axe cranté du SG90 pour qu'il conserve toujours un léger angle ouvert (`15°..165°` entre les 2 bras). |
| **La carte est bien enfoncée visuellement mais reste `NON LISIBLE`** | Lecteur USB passé en veille d'économie d'énergie de l'OS, ou puce insérée à l'envers. | Lancez `banc-cv monitor`, vérifiez le sens de la puce selon le pictogramme du lecteur et désactivez la suspension sélective USB sur ce port. |
| **Vous voulez intégrer le banc dans vos tests automatisés Cucumber / CI** | — | Suivez maintenant [`Guide_Installation_Et_Integration_Gherkin.md`](Guide_Installation_Et_Integration_Gherkin.md) (mode `banc-cv session --machine`). |
