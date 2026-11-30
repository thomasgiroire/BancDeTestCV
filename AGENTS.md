# AGENTS.md — règles pour les agents (et les humains) qui modifient `banc-cv`

Ce fichier fixe les règles de **versionnage et de publication**, et les garde-fous du projet. À lire avant toute modification qui touche la version, le workflow de release ou le contrat de la CLI.

## 1. Version : une source unique

- La version est définie **uniquement** dans `banc_test/__init__.py` (`__version__ = "X.Y.Z"`).
- `setup.py` la **lit** : ne jamais y écrire de version en dur (un test l'interdit).
- Pour l'incrémenter, utiliser `python packaging/set_version.py X.Y.Z` (le préfixe `v` est accepté). Ne pas éditer la ligne à la main.
- Format strict **`X.Y.Z`** : pas de suffixe de pré-release (`-rc1`, `a1`…). `banc-cv update --check` ignore de toute façon les pré-releases.

## 2. Quand incrémenter quoi (SemVer)

| Changement | Incrément | Exemples |
| :--- | :---: | :--- |
| Rupture du **contrat automate** | **majeur** (`X`) | changer ou ajouter un code de sortie (le contrat est `0`..`3`), renommer ou supprimer un champ JSON, une sous-commande ou une commande NDJSON, changer le sens d'une option |
| Fonctionnalité **rétrocompatible** | **mineur** (`Y`) | nouvelle sous-commande ou option, nouvelle commande NDJSON, nouveau champ JSON (ajout seulement), nouvelle commande série firmware avec repli sur l'ancien firmware |
| Correction sans changement de contrat | **patch** (`Z`) | bug, robustesse, message d'erreur, timing |
| Documentation, tests, CI, commentaires | **aucun** | pas de release pour ça seule |

Règles du contrat à ne jamais casser en mineur/patch : codes de sortie `0` OK / `1` échec / `2` matériel / `3` calibration ; `--json` / `--machine` n'émettent **qu'un objet JSON** sur `stdout` ; les champs JSON existants ne changent ni de nom ni de type (on peut en **ajouter**).

## 3. Publier une version

1. S'assurer que la suite passe : `python -m pytest tests -q` (le CI lance `python -m unittest discover -s tests`).
2. **Décrire la version dans `CHANGELOG.md`** : renommer la section `## [Non publié]` en `## [X.Y.Z] - AAAA-MM-JJ` (et en rouvrir une `## [Non publié]` vide au-dessus). Ce texte devient le descriptif de la release GitHub (`packaging/release_notes.py`) ; un test échoue si la version courante n'a pas de section. Ne pas compter sur la liste automatique de GitHub : elle ne recense que les pull requests, donc rien pour des commits directs sur `main`.
3. Incrémenter : `python packaging/set_version.py X.Y.Z`.
4. Commit : `chore(release): vX.Y.Z` (Conventional Commits, voir §5) sur `main`.
5. Tag **annoté** `vX.Y.Z` sur ce commit, puis pousser le tag : `git tag -a vX.Y.Z -m "banc-cv X.Y.Z: <résumé>" && git push origin vX.Y.Z`.
6. Le workflow `.github/workflows/release-binaries.yml` construit macOS arm64 et Windows x86_64, construit et contrôle le wheel Python (`packaging/check_wheel.py` : firmware embarqué, commande `banc-cv`, version du tag) et crée la release GitHub.

**Le tag fait foi.** Sur un tag `v*`, le workflow exécute `packaging/set_version.py` avec le nom du tag **avant** le build : le binaire, `banc-cv --version` et le nom de l'archive portent la version du tag. Un tag qui n'est pas `vX.Y.Z` fait échouer le workflow à cette étape. Ne jamais publier un tag dont la version est inférieure ou égale à la dernière release.

**Rétention : seules les archives (binaires) des deux dernières versions sont conservées sur GitHub** (fenêtre de rollback). À la fin d'une publication, le workflow lance `packaging/prune_releases.py --keep 2 --current <tag> --apply` : pour les versions plus anciennes il retire **uniquement les archives** (`gh release delete-asset`), triées par **version** (pas par date), jamais celles de la release qui vient d'être publiée, jamais un brouillon ni une pré-release. **Les pages de release (notes de version / changelog) et les tags Git sont toujours conservés** : ne jamais supprimer une release avec `gh release delete`. Un échec de cette étape n'invalide pas la release. Diagnostic sans rien retirer : `python packaging/prune_releases.py` (sans `--apply`).

Ne pas publier de tag ni modifier le workflow de release sans demande explicite du propriétaire du dépôt.

## 4. Garde-fous du projet

- **Réseau** : aucune requête hors `banc-cv update --check` et du rappel de version (`api.github.com`, HTTPS, sans redirection). **`--machine` ne fait jamais de réseau.** Aucun téléchargement ni remplacement de binaire sans commande explicite. La vérification TLS (certificat et nom d'hôte) ne se désactive jamais ; le repli sur `/etc/ssl/cert.pem` (macOS) et `BANC_CV_CA_BUNDLE` existent pour le binaire embarqué, sans sous-processus.
- **Calibration** : `calibration.json` n'est jamais modifié ni supprimé par une mise à jour ou une installation (seul `banc-cv uninstall` la supprime).
- **Matériel** : les tests n'utilisent que des doubles (`FakeServo`, lecteurs simulés), jamais le banc. Un agent ne lance pas de commande qui actionne le servo (`insert`, `remove`, `tear`, `partial`, `glitch`, `ensure`, `endurance`, `rest`) sans demande explicite. `sync --check`, `state` et `status` sont en lecture seule.
- **Firmware** : toute nouvelle commande série doit se dégrader proprement sur un ancien firmware (erreur claire demandant `banc-cv flash-firmware`) et exige au minimum un incrément **mineur**. Le sketch vit dans le paquet Python (`banc_test/firmware/banc_test_servo/banc_test_servo.ino`, déclaré en `package_data`) : ne pas le remettre hors du paquet, sinon `pip` / `pipx` perd `flash-firmware` (un test le vérifie).
- **Tests** : aucun test ne touche le réseau (`tests/conftest.py` pose `BANC_CV_NO_UPDATE_CHECK=1`). Toute nouvelle fonctionnalité vient avec ses tests.

## 5. Commits et PR

- Conventional Commits en anglais : `feat(scope):`, `fix(scope):`, `docs:`, `test:`, `chore(release):`…
- Les commits écrits avec une IA se terminent par `Co-Authored-By: Claude <noreply@anthropic.com>`.
- Les descriptions de PR générées se terminent par `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Commit direct sur `main` uniquement quand le propriétaire du dépôt le demande ; sinon branche + PR.

## 6. À faire (connu)

- **Fait** : liens « dernière version » sans version. `packaging/build_release.py` produit, en plus de `banc-cv-<version>-<os>-<arch>.zip`, une copie octet pour octet `banc-cv-<os>-<arch>.zip` (alias, nom calculé par `alias_archive_name`) ; le workflow la publie avec l'archive versionnée (globs `dist/banc-cv-*.zip` et `artifacts/**/*.zip` inchangés) et les docs pointent sur `releases/latest/download/banc-cv-<os>-<arch>.zip`. La release **v0.4.0 n'a pas d'alias** : ces liens ne fonctionnent qu'à partir de la release suivante (ou après un `gh release upload` manuel des alias sur v0.4.0).
