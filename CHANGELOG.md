# Changelog

Toutes les évolutions notables de `banc-cv`. Format inspiré de [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/), versionnage [SemVer](https://semver.org/lang/fr/) (voir `AGENTS.md`).

Le texte de chaque section `## [X.Y.Z]` devient automatiquement le descriptif de la release GitHub correspondante (`packaging/release_notes.py`). **Avant d'incrémenter la version, ajouter ici la section de la nouvelle version** (un test échoue sinon).

## [Non publié]

## [0.7.1] - 2026-11-30

Affichage de `state` et `status` : aucune nouvelle commande ni option.

### Modifié
- **`banc-cv state` reprend la mise en page de `status`** (même encadré, mêmes lignes `Calibration slot_N (nom) : Retrait | Insertion | Repos | [vérifié] | Latences` pour les deux fentes, même rendu des avertissements d'angle, section commune) ; `status` et `state` partagent désormais la lecture de l'UNO et l'affichage (la ligne `Arduino` de `status` indique aussi `PENDING`), avec une **★ sur la dernière fente utilisée** et la mention « servo à ce repos ». La dernière fente utilisée est celle dont le repos est mémorisé dans l'UNO : elle est enregistrée à chaque retour au repos et à chaque calibration, dans un fichier voisin `calibration.json.last_slot` (jamais dans `calibration.json`). `status` marque aussi la fente d'une ★. JSON : `last_used_slot` (`state` et `status`) et `last_used` par fente dans `angle_vs_calibration`.

## [0.7.0] - 2026-11-30

Nouveautés : repos mémorisé par le firmware (reflasher : `banc-cv flash-firmware`), nom de fente, avertissements d'angle.

### Ajouté
- **Nom de la fente (ex : `CV`, `CPS`) donné à la fin de la calibration.** Une fois la calibration enregistrée, l'assistant demande « Nom de la carte de cette fente » (Entrée garde le nom actuel). `banc-cv calibrate --slot N --name CPS` le donne sans question ; hors terminal interactif, le nom actuel est conservé. Le nom est enregistré dans `calibration.json` (champ `name`, absent tant qu'aucun nom n'est donné : les fichiers existants restent valides) et affiché par `status` (`Calibration slot_1 (CV)`), `state`, la question « Quelle fente calibrer ? » et le JSON (`calibration.slot_N.name`, `angle_vs_calibration[].name`). 24 caractères au plus. Aucun nom n'est demandé quand la calibration n'est pas enregistrée.
- **`banc-cv name --slot N <nom>`** nomme ou renomme une fente déjà calibrée, sans refaire la calibration ni toucher au servo, à l'UNO ou au lecteur ; `--clear` supprime le nom. Seul le champ `name` change (angles et date de calibration intacts), avec copie dans `calibration.json.bak`. Refus (code 3, avec la commande de calibration à lancer) si la fente n'a pas de calibration. `--json` : `action: "name"`, `name`, `previous_name`.

### Modifié
- **Le servo repart au repos de la dernière fente active après un reset de l'UNO** (firmware). Ouvrir le port série réinitialise l'UNO R3, et le firmware replaçait alors le servo à 90° quel que soit le repos calibré : sur un banc dont le retrait commence à 92°, une simple commande `state` pouvait faire sortir la carte alors que l'état théorique restait INSERTED. Le firmware mémorise maintenant le repos en EEPROM (nouvelle commande `SET_REST:<angle>`, bornée à 10°–170°, écrite seulement si la valeur change ; `REST` et le champ `REST=` de `STATUS` l'utilisent) et y retourne au démarrage. `banc-cv` l'enregistre à chaque retour au repos et à la fin d'une calibration validée. **Il faut reflasher l'UNO une fois : `banc-cv flash-firmware`** ; avec l'ancien firmware tout fonctionne comme avant (la commande inconnue est ignorée) et `state` / `status` le signalent. Le firmware n'a pas pu être compilé ici : le contrôler à la première mise à jour (le flash échoue si la compilation échoue).
- **`banc-cv state` et `banc-cv status` situent l'angle du servo par rapport à la calibration.** L'`angle` affiché est le dernier angle *commandé* (le firmware ne le mesure pas). Les deux commandes indiquent maintenant le repos calibré de chaque fente (`status` : `Repos=…°` sur la ligne de calibration) et **avertissent** quand l'angle est incompatible avec l'état théorique (INSERTED sous le seuil de retrait, ou REMOVED au-dessus du seuil d'insertion : la carte est alors probablement dans l'autre état), avec renvoi vers `banc-cv sync --check`. Le servo ne pilote qu'une fente que l'UNO ne connaît pas : quand l'angle ne contredit que certaines fentes, l'avertissement est présenté comme une hypothèse (« si la biellette est sur cette fente »). JSON : nouveau champ `angle_vs_calibration` (liste par fente : `rest_angle`, `at_rest`, `warning`) et `firmware_rest_angle` (`state`) ; champs existants inchangés.

## [0.6.4] - 2026-11-30

Correction du rappel de version : aucune nouvelle commande ni option.

### Corrigé
- **Le rappel de nouvelle version s'affiche à chaque commande interactive** tant qu'une version plus récente existe, et non plus une seule fois par 24 h (il passait inaperçu). La version connue est mémorisée : le rappel ne coûte aucun accès réseau. GitHub n'est interrogé qu'au plus toutes les 24 h ; après un échec (hors-ligne, proxy), nouvelle tentative au bout d'1 h seulement (avant : 24 h, un échec masquait donc le rappel toute une journée) et un échec n'efface plus la version déjà connue. Conditions inchangées : terminal interactif, jamais en `--json` / `--machine`, `BANC_CV_NO_UPDATE_CHECK=1` pour le couper.

## [0.6.3] - 2026-11-30

Correction de la 0.6.2 : aucune nouvelle commande ni option.

### Corrigé
- **Le contrôle du couplage de la 0.6.2 signalait à tort un échec** (« ne redevient pas LISIBLE à l'insertion ») alors que la biellette était sur la bonne carte. La carte a un jeu mécanique (sur un banc réel : lisible à partir de 101°, illisible sous 89°, et entre les deux elle garde son état) : après le retrait, revenir à l'angle de départ (97°) la laissait sortie. L'insertion du contrôle pousse maintenant doucement jusqu'au contact, comme l'assistant le fait déjà avant la phase 1, et la phase 1 repart de l'angle où le contact est retrouvé.
- À la question « Que voulez-vous faire ? », le **numéro de fente** (1 ou 2) est accepté en plus de a / b / q (un utilisateur avait tapé « 1 »).

## [0.6.2] - 2026-11-30

Gestion d'erreur de la calibration et du lecteur : aucune nouvelle commande ni option.

### Corrigé
- **Un échec de calibration n'écrase plus une calibration existante.** Un essai raté (par exemple parce que la biellette était sur l'autre carte) enregistrait des angles vides (`insert_angle` et `remove_angle` à `null`, `verified: false`) par-dessus la calibration vérifiée de la fente : elle était perdue. Désormais, un essai non validé n'est enregistré que si la fente n'a encore aucune donnée ; sinon l'assistant l'indique et laisse `calibration.json` inchangé. Une calibration validée est toujours enregistrée.
- Avant chaque écriture, `calibration.json` est copié vers **`calibration.json.bak`** (un niveau) : on peut revenir à la version précédente (`cp calibration.json.bak calibration.json`). Une sauvegarde impossible n'empêche jamais d'enregistrer.
- **La calibration détecte qu'elle surveille la mauvaise carte**, au lieu d'échouer après un long balayage. Au début de la phase 1, un retrait franc doit rendre la carte surveillée **non lisible**, puis l'insertion doit la rendre à nouveau **lisible**. Si elle reste lisible au retrait, la biellette n'entraîne pas cette carte (typiquement elle est fixée sur la carte de l'autre fente) : l'assistant s'arrête, indique la carte qui a bougé quand il l'a vue sortir (« la biellette est probablement fixée sur la carte de SR(1) ») et **demande quoi faire** : a) calibrer l'autre fente, b) réessayer, q) quitter sans rien enregistrer. Hors terminal interactif, il s'arrête sans poser de question.
- Quand les deux fentes contiennent une carte, la question « Quelle fente calibrer ? » précise de choisir la fente de la carte sur laquelle la biellette sera fixée.
- **Aucun lecteur détecté : le message demande de vérifier le branchement USB.** L'erreur `Lecteur PC/SC pour la fente N introuvable. Détectés : []` (toutes commandes : `calibrate`, `sync`, `insert`…) et celle de `monitor` ajoutent désormais : débrancher puis rebrancher le lecteur, essayer un autre port ou câble sans hub, attendre quelques secondes puis relancer. La calibration propose de réessayer après vérification (Entrée) ou de quitter (q). Quand des lecteurs sont détectés mais qu'aucun ne correspond à la fente, le message renvoie à `BANC_CV_READER_SLOT_N`.

## [0.6.1] - 2026-11-30

### Modifié
- **`banc-cv calibrate` choisit ou demande la fente à calibrer.** Sans `--slot`, il utilisait toujours la fente 2, ce qui piégeait un banc dont le servo pilote la fente 1 : l'assistant attendait une carte dans SR(2) et répondait « Carte non lisible » en boucle. Désormais, la fente est déduite quand c'est évident (un seul lecteur sur le poste) ; sinon l'assistant demande « Quelle fente calibrer ? » en indiquant, pour chaque fente, le lecteur, la présence d'une carte et l'état de calibration (une fente déjà vérifiée serait remplacée). Hors terminal interactif, la fente 2 reste utilisée, avec un avertissement.

### Ajouté
- À l'étape 2 de la calibration, si la carte n'est pas lisible dans la fente visée alors qu'une carte est détectée dans l'autre fente, l'assistant le signale et indique la commande à relancer (`banc-cv calibrate --slot N`). Après 3 échecs, il rappelle que Ctrl+C permet d'abandonner. L'étape 2 nomme maintenant le lecteur visé.

### Corrigé
- **L'aide (`-h`) et les messages d'erreur de la CLI n'ont plus de couleur.** Python ≥ 3.14 colore l'aide d'`argparse` par défaut ; elle s'affichait en magenta, bleu et vert (76 séquences de couleur pour `banc-cv -h`). Toutes les sous-commandes sont concernées. Les couleurs de l'assistant de calibration et des messages d'état restent inchangées ; `--no-color` et `NO_COLOR` continuent de les couper.

## [0.6.0] - 2026-11-30

### Ajouté
- **Installation Python avec `pipx` / `pip`**, alternative au binaire autonome non signé (que macOS peut refuser et qu'un EDR peut supprimer) : `pipx install --force "git+https://github.com/thomasgiroire/BancDeTestCV@vX.Y.Z"`.
- **Wheel Python** `banc_test_cv-X.Y.Z-py3-none-any.whl` publié avec chaque release (job de workflow dédié, contrôlé par `packaging/check_wheel.py` : firmware embarqué, commande `banc-cv` déclarée, version du tag).
- `banc-cv update --check` et le rappel de version indiquent la **commande de mise à jour adaptée au mode d'installation** (`install_method` et `upgrade_command` en JSON : `pipx`, `pip` ou `binary`).

### Corrigé
- Le **firmware Arduino est embarqué dans le paquet Python** (`banc_test/firmware/banc_test_servo/banc_test_servo.ino`) : avec `pip` / `pipx`, `banc-cv flash-firmware` échouait (« Sketch firmware introuvable »). Le sketch a été déplacé depuis `firmware/banc_test_servo/` ; l'archive du binaire et son contenu ne changent pas.

### Modifié
- Release : seules les **archives** des versions plus anciennes que les deux dernières sont retirées de GitHub. Les pages de release (notes de version) et les tags Git sont toujours conservés.
- Release : le descriptif de chaque release GitHub est tiré de ce fichier (au lieu de la liste automatique des pull requests, vide pour des commits directs sur `main`).

## [0.5.1] - 2026-11-30

### Corrigé
- `banc-cv update --check` et le rappel automatique de nouvelle version **fonctionnent maintenant dans le binaire autonome**. Ils échouaient en `CERTIFICATE_VERIFY_FAILED` : le Python embarqué n'a aucun certificat racine. Le bundle système de macOS (`/etc/ssl/cert.pem`) est chargé quand le magasin est vide ; la vérification du certificat et du nom d'hôte reste toujours stricte.
- `BANC_CV_CA_BUNDLE=<fichier.pem>` ajoute une autorité de certification (proxy TLS d'entreprise). Un échec de certificat indique désormais quoi faire.

## [0.5.0] - 2026-11-30

### Ajouté
- **Retour d'information pour les automates** : les résultats d'`insert`, `remove`, `ensure` (et `tear`, `partial`, `glitch`, `rest` sur demande) contiennent `present`, `present_checked` et `presence_matches`, lus sur PC/SC sans toucher à la carte. En ligne de commande isolée la lecture est active par défaut pour `insert`, `remove` et `ensure` (+0,3 s) ; **en session NDJSON elle est désactivée par défaut** (`"check_presence": true` pour l'obtenir) afin de ne pas retarder les réponses. La présence ne change jamais un code de sortie.
- **Présence et `in_sync`** dans l'événement `ready` de la session et dans `status --machine` / `--json`, avec un indice de correction si l'UNO est désynchronisé.
- **Dates d'événement** : `started_ts_ms`, `contact_ts_ms`, `loss_ts_ms` (estimations tirées de la calibration), pour recouper le banc avec les journaux du logiciel testé.
- **`banc-cv wait-presence INSERTED|REMOVED`** (CLI et session `wait_presence`) : attend la présence réelle, sans jamais bouger le servo (codes 0 atteint, 1 délai dépassé, 2 erreur PC/SC).
- **`tear` avec `after_contact_ms`** (session) : arrachage armé par rapport au dernier contact estimé.
- **Archives sans version** `banc-cv-macos-arm64.zip` et `banc-cv-windows-x86_64.zip` publiées avec chaque release : les liens « dernière version » de la documentation ne dépendent plus du numéro de version.
- `AGENTS.md` : règles de versionnage, de publication et garde-fous du projet.

### Modifié
- Version à source unique (`banc_test/__init__.py`) ; le workflow de release fixe la version à partir du tag poussé.
- Release : seules les deux dernières versions conservent leurs archives sur GitHub (fenêtre de rollback).

## [0.4.0] - 2026-11-29

### Ajouté
- **`banc-cv sync`** (et `{"cmd":"sync"}` en session) : réaligne l'état théorique de l'UNO R3 sur la présence réelle de la carte (PC/SC), sans mouvement du servo. `--check` pour un diagnostic seul (code 1 si désynchronisé).
- **`banc-cv update --check`** et un **rappel discret** de nouvelle version, au plus une fois par 24 h, uniquement en terminal interactif, jamais en `--machine` / `--json` (`BANC_CV_NO_UPDATE_CHECK=1` pour le couper). Aucune mise à jour automatique : le binaire n'est jamais téléchargé ni remplacé.

### Modifié
- Version à source unique et incrément à 0.4.0.

## [0.3.0] - 2026-11-29

### Ajouté
- Première version publique : pilotage d'un lecteur de carte à puce bi-fente PC/SC avec un Arduino UNO R3 et un servomoteur SG90 (`insert`, `remove`, `tear`, `partial`, `glitch`, `ensure`, `rest`, `session` NDJSON, `endurance`, `status`, `monitor`, `calibrate`, `flash-firmware`, `uninstall`).
- Binaires autonomes macOS (Apple Silicon) et Windows (x86_64), sans Python requis, avec le firmware Arduino embarqué.
- Contrat automate : sortie JSON (`--json` / `--machine`) et codes de sortie `0`..`3`.
