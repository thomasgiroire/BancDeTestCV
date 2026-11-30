"""Moteur interactif de calibration (4 phases) réutilisant `ServoDriver`, `SmartCardReader` et `CalibrationStore`."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import statistics
import sys
import time
from typing import Callable, Optional

from banc_test.config import CalibrationStore, SlotCalibration, TimingMetrics
from banc_test.hardware.reader import NO_READER_HINT, ReaderNotFoundError, SmartCardReader, list_all_readers
from banc_test.hardware.servo import (
    MAX_SAFE_ANGLE,
    MIN_SAFE_ANGLE,
    ServoDriver,
    ServoError,
    find_arduino_port,
)
from banc_test.ui import (
    BOLD,
    PlainArgumentParser,
    CLEAR_LINE,
    CYAN,
    DIM,
    GREEN,
    RED,
    RESET,
    YELLOW,
    print_box_header,
    print_mechanical_guide,
    read_key,
    render_live_line,
    wait_for_space_or_enter,
)


def measure_transition_latency_ms(
    trigger_fn: Callable[[], object],
    reader: SmartCardReader,
    target_readable: bool,
    *,
    poll_interval: float = 0.01,
    timeout: float = 2.0,
) -> tuple[bool, Optional[int]]:
    """Exécute `trigger_fn` puis sonde le capteur de présence PC/SC (`SCardGetStatusChange`).

    N'appelle jamais `SCardConnect` pendant le mouvement mécanique (évite les timeouts CCID
    de 1000 ms et les blocages PC/SC lors des arrachages rapides `tear`).
    Pour une insertion (`target_readable=True`), une unique lecture ATR (`read_state`) est
    effectuée une fois la présence détectée pour confirmer la lisibilité.
    """
    check_present = getattr(reader, "is_card_present", None)
    t0 = time.monotonic()
    trigger_fn()
    deadline = t0 + max(0.2, timeout)
    while True:
        present = bool(check_present()) if callable(check_present) else reader.read_state().readable
        if present == target_readable:
            elapsed_ms = int(round((time.monotonic() - t0) * 1000))
            if target_readable:
                # Une seule confirmation ATR propre une fois la carte physiquement présente
                time.sleep(0.05)
                if not reader.read_state().readable:
                    if time.monotonic() >= deadline:
                        return False, None
                    time.sleep(poll_interval)
                    continue
            return True, elapsed_ms
        if time.monotonic() >= deadline:
            return False, None
        time.sleep(poll_interval)


def compute_timing_metrics(
    remove_normal_samples: list[int],
    remove_fast_samples: list[int],
    insert_samples: list[int],
) -> Optional[TimingMetrics]:
    """Synthétise les délais physiques médians (ms) et la gigue d'arrachage rapide."""
    total = len(remove_normal_samples) + len(remove_fast_samples) + len(insert_samples)
    if total == 0:
        return None
    rem_norm = int(round(statistics.median(remove_normal_samples))) if remove_normal_samples else None
    rem_fast = int(round(statistics.median(remove_fast_samples))) if remove_fast_samples else None
    ins_ms = int(round(statistics.median(insert_samples))) if insert_samples else None
    jitter = (
        int(round((max(remove_fast_samples) - min(remove_fast_samples)) / 2.0))
        if len(remove_fast_samples) >= 2
        else (0 if len(remove_fast_samples) == 1 else None)
    )
    return TimingMetrics(
        remove_normal_ms=rem_norm,
        remove_fast_ms=rem_fast,
        insert_ms=ins_ms,
        remove_fast_jitter_ms=jitter,
        samples=min(len(insert_samples), len(remove_normal_samples) + len(remove_fast_samples)) or total,
    )


SLOT_NAME_MAX_LEN = 24


def clean_slot_name(text: Optional[str]) -> str:
    """Nom de fente nettoyé : espaces réduits, caractères de contrôle retirés, 24 caractères au plus."""
    cleaned = "".join(ch for ch in (text or "") if ch.isprintable())
    return " ".join(cleaned.split())[:SLOT_NAME_MAX_LEN]


def choose_slot_name(
    explicit: Optional[str],
    previous: str,
    *,
    interactive: bool,
    input_fn: Callable[[str], str] = input,
) -> str:
    """Nom à enregistrer pour la fente : `--name`, sinon demandé (Entrée garde le nom actuel), sinon l'actuel."""
    if explicit is not None:
        return clean_slot_name(explicit)
    previous = clean_slot_name(previous)
    if not interactive:
        return previous
    shown = f" [{previous}]" if previous else ""
    try:
        answer = input_fn(f"  Nom de la carte de cette fente (ex : CV, CPS){shown}, Entrée pour {'garder' if previous else 'ne pas nommer'} : ")
    except (EOFError, KeyboardInterrupt):
        print()
        return previous
    answer = clean_slot_name(answer)
    return answer or previous


LEGACY_DEFAULT_SLOT = 2  # fente utilisée sans option quand on ne peut pas poser la question (sortie non interactive)


@dataclass(frozen=True)
class SlotInfo:
    """État d'une fente du lecteur, pour choisir laquelle calibrer."""

    slot: int
    reader: Optional[str]  # nom PC/SC, None si la fente n'existe pas sur ce poste
    present: Optional[bool]  # carte présente dans la fente (None = inconnu)
    calibrated: bool  # angles valides enregistrés dans calibration.json
    verified: bool  # calibration validée sur cycles réels
    label: str = ""  # nom donné à la fente (ex : CV, CPS), vide si aucun


def describe_slots(
    store: CalibrationStore,
    slots: tuple[int, ...] = (1, 2),
    reader_factory: Callable[[int], SmartCardReader] = lambda slot: SmartCardReader(slot=slot),
) -> list[SlotInfo]:
    """Nom du lecteur, présence de la carte (lecture PC/SC non intrusive) et état de calibration de chaque fente."""
    try:
        saved = store.load_all()
    except (OSError, ValueError, KeyError):
        saved = {}
    infos: list[SlotInfo] = []
    for slot in slots:
        name: Optional[str] = None
        present: Optional[bool] = None
        try:
            reader = reader_factory(slot)
            name = str(reader.resolve(allow_positional_fallback=False))
            present = bool(reader.is_card_present_strict())
        except ReaderNotFoundError:
            name = None
        except Exception:  # PC/SC indisponible, lecture impossible : on ne sait pas, sans bloquer le choix
            present = None
        cal = saved.get(f"slot_{slot}")
        infos.append(SlotInfo(slot, name, present, store.is_slot_ready(slot), bool(cal and cal.verified), cal.name if cal else ""))
    return infos


def format_slot_line(info: SlotInfo) -> str:
    card = {True: "carte présente", False: "fente vide", None: "présence inconnue"}[info.present]
    if info.verified:
        cal = "déjà calibrée et vérifiée (la calibration serait remplacée)"
    elif info.calibrated:
        cal = "calibrée, non vérifiée"
    else:
        cal = "non calibrée"
    label = f" « {info.label} »" if info.label else ""
    return f"{info.reader or f'fente {info.slot} introuvable'}{label} : {card}, {cal}"


def resolve_slot_choice(
    explicit: Optional[int],
    infos: list[SlotInfo],
    *,
    interactive: bool,
    ask: Callable[[list[SlotInfo]], Optional[int]],
) -> tuple[Optional[int], str]:
    """Choisit la fente à calibrer. Retourne (fente ou None si l'utilisateur renonce, message d'information).

    Évident (aucune question) : `--slot` donné, ou une seule fente existe sur ce poste. Sinon on demande ;
    hors terminal interactif on ne peut pas demander : fente 2 historique avec un avertissement.
    """
    if explicit is not None:
        return explicit, ""
    available = [i for i in infos if i.reader]
    if len(available) == 1:
        return available[0].slot, f"Une seule fente détectée ({available[0].reader}) : calibration de la fente {available[0].slot}."
    if not interactive:
        return LEGACY_DEFAULT_SLOT, (
            f"AVERTISSEMENT : --slot non précisé et terminal non interactif : fente {LEGACY_DEFAULT_SLOT} par défaut. "
            "Précisez --slot 1 ou --slot 2."
        )
    return ask(infos), ""


def ask_slot(infos: list[SlotInfo], input_fn: Callable[[str], str] = input) -> Optional[int]:
    """Demande quelle fente calibrer (1 ou 2). Retourne None si l'utilisateur renonce (q)."""
    valid = {i.slot for i in infos if i.reader} or {i.slot for i in infos}
    print(f"\n  {BOLD}Quelle fente calibrer ?{RESET} {DIM}(--slot n'est pas précisé){RESET}")
    if sum(1 for i in infos if i.present) >= 2:
        print(
            f"  {YELLOW}Deux cartes sont insérées : choisissez la fente de la carte sur laquelle la biellette "
            f"sera fixée.{RESET}"
        )
    for info in infos:
        print(f"    {info.slot}) {format_slot_line(info)}")
    options = "/".join(str(s) for s in sorted(valid))
    while True:
        try:
            answer = input_fn(f"  {YELLOW}▶{RESET} Fente à calibrer [{options}] (q pour quitter) : ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        if answer in ("q", "quit", "quitter", "exit"):
            return None
        if answer.isdigit() and int(answer) in valid:
            return int(answer)
        print(f"  {RED}✘ Réponse invalide : tapez {options} ou q.{RESET}")


def other_slot_with_card_hint(slot: int, infos: list[SlotInfo]) -> Optional[str]:
    """Indice quand la fente visée est vide mais qu'une carte est détectée dans une autre fente."""
    target = next((i for i in infos if i.slot == slot), None)
    if target is None or target.present:
        return None
    others = [i for i in infos if i.slot != slot and i.present]
    if not others:
        return None
    other = others[0]
    return (
        f"Aucune carte dans {target.reader or f'la fente {slot}'}, mais une carte est détectée dans {other.reader}. "
        f"Vouliez-vous calibrer cette fente ? Quittez (Ctrl+C) puis relancez : banc-cv calibrate --slot {other.slot}"
    )


@dataclass(frozen=True)
class CouplingResult:
    """Résultat du contrôle de couplage biellette / carte surveillée."""

    ok: bool
    stage: str  # "ok" | "retrait" (carte restée lisible au retrait) | "insertion" (non lisible après le retour)
    angle_checked: Optional[int] = None
    restored_angle: Optional[int] = None  # angle où la carte est redevenue lisible (point de départ de la phase 1)


def check_coupling(
    servo: ServoDriver,
    reader: SmartCardReader,
    *,
    start_angle: int,
    min_angle: int,
    settle: float,
    on_retracted: Callable[[], None] = lambda: None,
    restore: Optional[Callable[[], Optional[int]]] = None,
    sleep: Optional[Callable[[float], None]] = None,
    insert_tries: int = 3,
) -> CouplingResult:
    """Contrôle que la carte surveillée suit bien la biellette, AVANT le long balayage de la phase 1.

    1. Retrait franc jusqu'à `min_angle` : la carte doit devenir NON LISIBLE. Si elle reste lisible, la biellette
       n'entraîne pas cette carte (typiquement elle est fixée sur la carte de l'autre fente).
    2. Insertion : la carte doit redevenir LISIBLE. Le retour à `start_angle` ne suffit pas : la carte a un jeu
       mécanique (hystérésis), elle ne redevient lisible qu'en poussant au-delà du seuil d'insertion. `restore`
       fait donc pousser doucement à partir de `start_angle` (en pratique `ensure_readable_start_angle`) et
       retourne l'angle où le contact est retrouvé, ou None s'il reste introuvable. Sans `restore`, on relit
       seulement à `start_angle` (`insert_tries` fois).

    `on_retracted` est appelé pendant le retrait, juste après la lecture (instantané des autres fentes : c'est à ce
    moment que la carte réellement entraînée est sortie).
    """
    sleep = sleep or time.sleep  # résolu à l'appel (et non à la définition) : les tests peuvent le simuler
    servo.move(min_angle, 10)
    sleep(max(settle, 0.2) * 2)
    readable_when_retracted = reader.read_state().readable
    on_retracted()
    if readable_when_retracted:
        servo.move(start_angle, 10)
        sleep(max(settle, 0.2))
        return CouplingResult(False, "retrait", min_angle)
    servo.move(start_angle, 10)
    if restore is not None:
        restored = restore()
        if restored is None:
            return CouplingResult(False, "insertion", start_angle)
        return CouplingResult(True, "ok", start_angle, restored_angle=restored)
    for _ in range(max(1, insert_tries)):
        sleep(max(settle, 0.2))
        if reader.read_state().readable:
            return CouplingResult(True, "ok", start_angle, restored_angle=start_angle)
    return CouplingResult(False, "insertion", start_angle)


def calibration_save_decision(previous: Optional[SlotCalibration], verified: bool) -> tuple[bool, str]:
    """Faut-il enregistrer le résultat ? Un échec ne remplace JAMAIS une calibration existante.

    Une calibration validée est toujours enregistrée. Un essai non validé n'est enregistré que si la fente n'a
    encore aucune donnée (résultat partiel utile) ; sinon il aurait écrasé une calibration vérifiée par des
    angles vides. Retourne (enregistrer, message à afficher quand on n'enregistre pas).
    """
    if verified:
        return True, ""
    has_data = previous is not None and any(
        v is not None
        for v in (previous.insert_angle, previous.remove_angle, previous.safe_insert_angle, previous.safe_remove_angle)
    )
    if not has_data:
        return True, ""
    state = "vérifiée" if previous is not None and previous.verified else "existante"
    return False, (
        f"Calibration NON enregistrée : l'essai a échoué et la calibration {state} de cette fente est conservée."
    )


def detect_moved_card(before: dict[int, Optional[bool]], after: dict[int, Optional[bool]], current_slot: int) -> Optional[int]:
    """Fente (autre que `current_slot`) dont la carte était présente avant le balayage et ne l'est plus après.

    Cas typique : la biellette est fixée sur la carte d'une autre fente que celle surveillée. Pendant le retrait,
    c'est cette carte qui sort, alors que la carte surveillée reste lisible. Les états inconnus sont ignorés.
    """
    for slot, was_present in sorted(before.items()):
        if slot != current_slot and was_present is True and after.get(slot) is False:
            return slot
    return None


def wrong_card_message(current_name: str, other_name: str) -> str:
    return (
        f"La carte de {other_name} est devenue illisible pendant le retrait, alors que celle de {current_name} est "
        f"restée lisible : la biellette est probablement fixée sur la carte de {other_name}."
    )


def ask_after_wrong_card(
    current_slot: int,
    other_slot: Optional[int],
    current_name: str,
    other_name: str,
    input_fn: Callable[[str], str] = input,
    *,
    moved: bool = True,
) -> str:
    """Que faire quand le couplage n'est pas établi : `other` (relancer sur l'autre fente), `retry` ou `quit`.

    `moved` : la carte de l'autre fente a été vue sortir pendant le retrait (la biellette est probablement dessus).
    `other_slot=None` : il n'y a pas d'autre fente, seules « réessayer » et « quitter » sont proposées.
    """
    choices = ["b", "q"] if other_slot is None else ["a", "b", "q"]
    print(f"\n  {BOLD}Que voulez-vous faire ?{RESET}")
    if other_slot is not None:
        why = " (la carte qui a bougé)" if moved else ""
        print(f"    a) Calibrer {other_name}{why} : l'assistant est relancé sur la fente {other_slot}")
    print(f"    b) Réessayer sur {current_name} (fente {current_slot}) : l'assistant est relancé tel quel")
    print("    q) Quitter sans rien enregistrer")
    options = "/".join(choices)
    # Le numéro de fente est accepté aussi : « 1 » = calibrer la fente 1, « 2 » = la fente 2.
    by_slot = {str(current_slot): "retry"}
    if other_slot is not None:
        by_slot[str(other_slot)] = "other"
    while True:
        try:
            answer = input_fn(f"  {YELLOW}▶{RESET} Votre choix [{options}] (ou un numéro de fente) : ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        if answer in choices:
            return {"a": "other", "b": "retry", "q": "quit"}[answer]
        if answer in by_slot:
            return by_slot[answer]
        print(f"  {RED}✘ Réponse invalide : tapez {', '.join(choices[:-1])} ou {choices[-1]}, ou un numéro de fente.{RESET}")


def argv_with_slot(argv: list[str], slot: int) -> list[str]:
    """Copie de `argv` où `--slot` vaut `slot` (remplace une valeur existante, `--slot N` ou `--slot=N`)."""
    out: list[str] = []
    skip = False
    for token in argv:
        if skip:
            skip = False
            continue
        if token == "--slot":
            skip = True
            continue
        if token.startswith("--slot="):
            continue
        out.append(token)
    return [*out, "--slot", str(slot)]


def print_troubleshooting_tips() -> None:
    """Affiche les conseils de dépannage matériel/lecture."""
    print(f"  {YELLOW}💡 Conseil 1 : débranchez puis rebranchez le lecteur de carte USB (mise en veille ou blocage PC/SC possible).{RESET}")
    print(
        f"  {YELLOW}💡 Conseil 2 : vérifiez la fixation de la biellette (tige de liaison) "
        f"et rapprochez-la de l'axe du palonnier (bras du moteur) pour plus de couple.{RESET}"
    )
    print(f"  {YELLOW}💡 Conseil 3 : essayez d'augmenter le temps de lecture avec --settle 0.7.{RESET}")


def jog_rest_angle(
    servo: ServoDriver,
    reader: SmartCardReader,
    *,
    initial_angle: int,
    min_angle: int,
    max_angle: int,
    settle: float,
    key_fn: Callable[[], str] = read_key,
) -> int:
    """Étape 3 interactive : permet d'ajuster l'angle de départ/repos au clavier (←/→ ±1°, ↓/↑ ±5°)."""
    angle = max(min_angle, min(max_angle, initial_angle))
    servo.set_angle(angle)
    print(
        f"  {YELLOW}▶{RESET} Étape 3 : Servo à {BOLD}{angle}°{RESET}. Replacez le {BOLD}palonnier{RESET}, la {BOLD}biellette{RESET} et la {BOLD}goupille{RESET} dans la carte\n"
        f"     {DIM}(palonnier = bras rotatif sur le moteur │ biellette = tige de liaison │ goupille = broche sur la carte){RESET}\n"
        f"     {DIM}(utilisez les flèches pour ajuster le bras pour que la goupille tombe dans la carte sans effort){RESET}\n"
        f"     {DIM}(une fois la goupille dans la carte, appuyez sur la carte pour vérifier qu'il n'y a pas de frottement avec la goupille){RESET}\n"
        f"     {CYAN}← / →{RESET} : reculer / avancer la biellette (±1°)  │  "
        f"{CYAN}↓ / ↑{RESET} : ±5°  │  {BOLD}[ESPACE]{RESET} : lancer"
    )

    def _print_status(cur_angle: int, readable: bool) -> None:
        state_txt = f"{GREEN}● LISIBLE{RESET}" if readable else f"{YELLOW}○ NON LISIBLE{RESET}"
        print(
            f"{CLEAR_LINE}     Position départ/repos : {BOLD}{cur_angle:3d}°{RESET} │ Carte : {state_txt}",
            end="",
            flush=True,
        )

    time.sleep(min(0.2, settle))
    _print_status(angle, reader.read_state().readable)

    while True:
        key = key_fn()
        if key == "ENTER":
            print("\r\n", end="", flush=True)
            return angle
        delta = {"LEFT": -1, "RIGHT": 1, "DOWN": -5, "UP": 5}.get(key, 0)
        if delta == 0:
            continue
        new_angle = max(min_angle, min(max_angle, angle + delta))
        if new_angle != angle:
            angle = new_angle
            servo.set_angle(angle)
            time.sleep(min(0.2, settle))
        _print_status(angle, reader.read_state().readable)


def ensure_readable_start_angle(
    servo: ServoDriver,
    reader: SmartCardReader,
    *,
    start_angle: int,
    max_angle: int,
    max_probe_offset: int,
    settle: float,
) -> Optional[int]:
    """Vérifie que la carte est lisible avant Phase 1 ; sinon pousse doucement pour retrouver le contact.

    Permet à l'utilisateur de laisser du jeu mécanique à l'étape 3 sans fausser la Phase 1 (Retrait).
    Retourne l'angle de départ lisible (`>= start_angle`), ou `None` si le contact reste introuvable.
    """
    if reader.read_state().readable:
        return start_angle

    probe_limit = min(max_angle, start_angle + max(0, max_probe_offset))
    print(
        f"  {YELLOW}↪ Carte non lisible à {start_angle}° (jeu mécanique) : "
        f"pré-insertion auto ({start_angle + 1}° → {probe_limit}°) pour retrouver le contact...{RESET}"
    )
    for angle in range(start_angle + 1, probe_limit + 1):
        servo.set_angle(angle)
        time.sleep(settle)
        if reader.read_state().readable:
            print(f"  {GREEN}✔ Contact retrouvé à {BOLD}{angle}°{RESET} {DIM}(point de départ Phase 1){RESET}")
            return angle

    return None


def find_threshold_coarse_fine(
    servo: ServoDriver,
    reader: SmartCardReader,
    phase_label: str,
    start: int,
    limit: int,
    target_readable: bool,
    settle: float,
    stop_after: int,
) -> tuple[Optional[int], int, str]:
    """Balayage rapide (pas 3°) puis affinage (pas 1°) autour du seuil exact."""
    direction = 1 if limit >= start else -1
    step_coarse = 3 * direction
    angles_coarse = list(range(start, limit + direction, step_coarse))

    prev_angle = start
    coarse_hit: Optional[int] = None
    last_atr = ""

    for idx, angle in enumerate(angles_coarse):
        servo.set_angle(angle)
        time.sleep(settle)
        state = reader.read_state()
        render_live_line(f"{phase_label} (3°)", angle, start, limit, state.readable, idx)
        if state.readable == target_readable:
            coarse_hit = angle
            last_atr = state.atr
            break
        prev_angle = angle

    if coarse_hit is None:
        print()
        return None, angles_coarse[-1], ""

    fine_start = prev_angle
    fine_end = coarse_hit
    angles_fine = list(range(fine_start, fine_end + direction, direction))
    exact_angle: Optional[int] = None
    last_angle = fine_start

    for idx, angle in enumerate(angles_fine):
        last_angle = angle
        servo.set_angle(angle)
        time.sleep(settle)
        state = reader.read_state()
        render_live_line(f"{phase_label} (1°)", angle, fine_start, fine_end, state.readable, idx)
        if state.readable == target_readable and exact_angle is None:
            exact_angle = angle
            last_atr = state.atr
            break

    if exact_angle is not None and stop_after > 0:
        safe_end = max(MIN_SAFE_ANGLE, min(MAX_SAFE_ANGLE, exact_angle + direction * stop_after))
        servo.set_angle(safe_end)
        time.sleep(settle)
        last_angle = safe_end

    return exact_angle, last_angle, last_atr


DEFAULT_MAX_REST_LOSS = 4
DEFAULT_MAX_REST_OFFSET = 8


def find_reliable_insert_angle(
    servo: ServoDriver,
    reader: SmartCardReader,
    *,
    insert_angle: int,
    safe_remove: int,
    rest_angle: int,
    min_angle: int,
    max_angle: int,
    margin_in: int,
    max_margin_in: int,
    settle: float,
    max_rest_loss: int = DEFAULT_MAX_REST_LOSS,
    max_rest_offset: int = DEFAULT_MAX_REST_OFFSET,
) -> tuple[Optional[int], int, int, bool]:
    """Phase 3 : cherche la plus petite marge d'insertion qui reste lisible après retour repos.

    1. Essaie d'abord avec le repos nominal (`rest_angle`, 90° par défaut).
    2. Si la poussée réussit mais que le contact est perdu `max_rest_loss` fois d'affilée au
       retour `rest_angle`, arrête la montée en poussée (anti-torsion) et tente un ajustement
       court de l'angle de repos dans `[rest_angle + 1, min(rest_angle + max_rest_offset, push - 1)]`
       (ex. 91°..98° max) afin d'éviter toute tension permanente sur le servo/la biellette.

    Retourne `(safe_insert, safe_remove, calibrated_rest, aborted_on_rest_loss)`.
    """
    ceil_insert = min(max_angle, insert_angle + max_margin_in)
    candidate = min(ceil_insert, insert_angle + margin_in)
    print(
        f"\n  {BOLD}Phase 3/4 — Recherche auto de la marge d'insertion fiable{RESET} "
        f"{DIM}(plage {candidate}° → {ceil_insert}°, test avec retour repos {rest_angle}°){RESET}"
    )

    consecutive_rest_loss = 0
    first_push_ok_angle: Optional[int] = None
    while candidate <= ceil_insert:
        servo.set_angle(safe_remove)
        time.sleep(settle)
        out_ok = not reader.read_state().readable
        if not out_ok and safe_remove > min_angle:
            safe_remove -= 1
            servo.set_angle(safe_remove)
            time.sleep(settle)
            out_ok = not reader.read_state().readable

        servo.set_angle(candidate)
        time.sleep(settle)
        in_at_push = reader.read_state().readable

        servo.set_angle(rest_angle)
        time.sleep(settle)
        in_at_rest = reader.read_state().readable

        margin_cur = candidate - insert_angle
        if out_ok and in_at_push and in_at_rest:
            safe_insert = min(ceil_insert, candidate + 1)
            print(
                f"  {GREEN}✔ Point d'insertion dynamique trouvé à {BOLD}{candidate}°{RESET} "
                f"{DIM}(+{margin_cur}°) → sécurisé à {BOLD}{safe_insert}°{RESET} {DIM}(+{safe_insert - insert_angle}°){RESET}"
            )
            return safe_insert, safe_remove, rest_angle, False

        is_rest_loss = out_ok and in_at_push and not in_at_rest
        if is_rest_loss:
            if first_push_ok_angle is None:
                first_push_ok_angle = candidate
            consecutive_rest_loss += 1
        else:
            consecutive_rest_loss = 0

        reason = (
            "KO à la poussée"
            if not in_at_push
            else (f"perte au retour {rest_angle}°" if not in_at_rest else "retrait KO")
        )
        print(f"  {DIM}  Essai {candidate:3d}° (+{margin_cur}°) : {reason} → +1°{RESET}")

        if max_rest_loss > 0 and consecutive_rest_loss >= max_rest_loss:
            # Tentative d'ajustement court de l'angle de repos (ex. 91°..98° max, toujours < poussée)
            push_angle = first_push_ok_angle if first_push_ok_angle is not None else candidate
            rest_limit = min(rest_angle + max(0, max_rest_offset), push_angle - 1, max_angle)
            if max_rest_offset > 0 and rest_limit > rest_angle:
                print(
                    f"  {YELLOW}↪ {consecutive_rest_loss} pertes consécutives au retour {rest_angle}° : "
                    f"recherche courte d'un angle de repos ({rest_angle + 1}° → {rest_limit}°, poussée {push_angle}°){RESET}"
                )
                for cand_rest in range(rest_angle + 1, rest_limit + 1):
                    servo.set_angle(safe_remove)
                    time.sleep(settle)
                    out_ok_r = not reader.read_state().readable

                    servo.set_angle(push_angle)
                    time.sleep(settle)
                    in_push_r = reader.read_state().readable

                    servo.set_angle(cand_rest)
                    time.sleep(settle)
                    in_rest_r = reader.read_state().readable

                    if out_ok_r and in_push_r and in_rest_r:
                        safe_insert = min(ceil_insert, push_angle + 1)
                        print(
                            f"  {GREEN}✔ Repos ajusté trouvé à {BOLD}{cand_rest}°{RESET} "
                            f"{DIM}(+{cand_rest - rest_angle}° vs {rest_angle}°) | "
                            f"Insertion sécurisée à {BOLD}{safe_insert}°{RESET} {DIM}(+{safe_insert - insert_angle}°){RESET}"
                        )
                        return safe_insert, safe_remove, cand_rest, False

                    r_reason = (
                        "KO à la poussée"
                        if not in_push_r
                        else (f"perte au retour {cand_rest}°" if not in_rest_r else "retrait KO")
                    )
                    print(
                        f"  {DIM}  Essai repos {cand_rest:3d}° (+{cand_rest - rest_angle}°) : {r_reason} → +1°{RESET}"
                    )

            print(
                f"  {RED}⛔ Arrêt sécurité anti-torsion : maintien au repos impossible "
                f"(plage testée {rest_angle}°..{max(rest_angle, rest_limit)}°) alors que la poussée réussit.{RESET}"
            )
            if insert_angle > rest_angle:
                print(
                    f"  {YELLOW}💡 Diagnostic : le seuil d'insertion ({insert_angle}°) est trop au-delà du repos ({rest_angle}°). "
                    f"Aller au-delà de {max(rest_angle, rest_limit)}° créerait une tension permanente sur la biellette.{RESET}"
                )
            else:
                print(
                    f"  {YELLOW}💡 Diagnostic : la carte perd le contact dès le retour repos ; "
                    f"pousser plus loin ne résout pas ce retrait et risque de forcer sur la biellette.{RESET}"
                )
            print(
                f"  {YELLOW}💡 Action : rapprochez légèrement le lecteur (1-2 mm) ou décalez le palonnier d'un cran vers l'insertion.{RESET}"
            )
            return None, safe_remove, rest_angle, True

        candidate += 1

    print(f"  {YELLOW}⚠ Plafond anti-torsion atteint ({ceil_insert}°). Validation sur ce point.{RESET}")
    print_troubleshooting_tips()
    return ceil_insert, safe_remove, rest_angle, False


def run_calibration_cli(argv: Optional[list[str]] = None) -> int:
    parser = PlainArgumentParser(
        description=(
            "Calibration automatique du banc de test servo SG90 <-> lecteur de carte.\n\n"
            "Déroulement en 4 phases :\n"
            "  1. Seuil de retrait + placement en retrait franc (-margin-out)\n"
            "  2. Seuil minimal d'insertion depuis le retrait complet\n"
            "  3. Recherche automatique de la marge d'insertion fiable (avec retour 90°)\n"
            "  4. Validation sur --verify-cycles cycles consécutifs réels"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--port", default=None, help="Port série Arduino (défaut: détection auto)")
    parser.add_argument("--calibration", default=None, help="Chemin du fichier calibration.json")
    parser.add_argument(
        "--slot",
        type=int,
        default=None,
        choices=[1, 2],
        help="Fente du lecteur à calibrer (1 ou 2). Sans option : déterminée automatiquement si c'est évident, "
        "sinon demandée (hors terminal interactif : 2)",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="Nom à donner à la fente à la fin de la calibration (ex : CV, CPS). Sans option : demandé en fin de "
        "calibration, le nom actuel est conservé hors terminal interactif",
    )
    parser.add_argument("--start", type=int, default=90, help="Angle de repos carte insérée (défaut: 90)")
    parser.add_argument("--min-angle", type=int, default=MIN_SAFE_ANGLE, help="Angle min retrait (défaut: 10)")
    parser.add_argument("--max-angle", type=int, default=MAX_SAFE_ANGLE, help="Angle max insertion (défaut: 170)")
    parser.add_argument("--step", type=int, default=1, help="Pas d'affinage en degrés (défaut: 1)")
    parser.add_argument("--settle", type=float, default=0.35, help="Pause après mouvement avant lecture (s)")
    parser.add_argument("--stop-after-read", type=int, default=2, help="Arrêt sécurité N degrés après détection")
    parser.add_argument("--margin-out", type=int, default=21, help="Marge constatée au retrait (défaut: 21°)")
    parser.add_argument("--margin-in", type=int, default=2, help="Marge minimale initiale à l'insertion (défaut: 2°)")
    parser.add_argument("--max-margin-in", type=int, default=25, help="Plafond auto-recherché anti-torsion (défaut: 25°)")
    parser.add_argument(
        "--max-rest-loss",
        type=int,
        default=DEFAULT_MAX_REST_LOSS,
        help=f"Arrêt sécurité après N pertes consécutives au retour repos (défaut: {DEFAULT_MAX_REST_LOSS}, 0 pour désactiver)",
    )
    parser.add_argument(
        "--max-rest-offset",
        type=int,
        default=DEFAULT_MAX_REST_OFFSET,
        help=f"Plage courte d'ajustement auto du repos au-delà de --start (défaut: +{DEFAULT_MAX_REST_OFFSET}°, 0 pour désactiver)",
    )
    parser.add_argument("--verify-cycles", type=int, default=10, help="Cycles consécutifs requis (défaut: 10)")
    args = parser.parse_args(argv)
    base_argv = list(argv) if argv is not None else sys.argv[1:]  # pour relancer l'assistant sur une autre fente

    port = args.port or find_arduino_port()
    if not port:
        print(f"{RED}ERREUR: Aucun port Arduino détecté.{RESET}", file=sys.stderr)
        return 1

    store = CalibrationStore(args.calibration)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    slot_infos = describe_slots(store)
    # Aucun lecteur détecté du tout : le plus souvent un problème de branchement USB. On le dit et on laisse
    # l'utilisateur vérifier puis réessayer (hors terminal interactif : on s'arrête avec le même message).
    while not any(i.reader for i in slot_infos) and not list_all_readers():
        print(f"{RED}ERREUR: Aucun lecteur PC/SC détecté.{RESET}", file=sys.stderr)
        print(f"{YELLOW}{NO_READER_HINT}{RESET}", file=sys.stderr)
        if not interactive:
            return 1
        try:
            answer = input(
                f"  {YELLOW}▶{RESET} Vérifiez le branchement USB du lecteur, puis appuyez sur {BOLD}[ENTRÉE]{RESET} "
                f"pour réessayer (q pour quitter) : "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 1
        if answer in ("q", "quit", "quitter", "exit"):
            return 1
        slot_infos = describe_slots(store)
    slot, notice = resolve_slot_choice(args.slot, slot_infos, interactive=interactive, ask=ask_slot)
    if slot is None:
        print(f"{YELLOW}Calibration annulée : aucune fente choisie.{RESET}")
        return 1
    if notice.startswith("AVERTISSEMENT"):
        print(f"{YELLOW}{notice}{RESET}", file=sys.stderr)
    elif notice:
        print(f"{DIM}{notice}{RESET}")
    args.slot = slot

    reader = SmartCardReader(slot=args.slot)
    try:
        reader_name = reader.name
    except ReaderNotFoundError as exc:
        print(f"{RED}ERREUR: {exc}{RESET}", file=sys.stderr)
        return 1

    print_box_header(
        "⚡ BANC DE TEST LECTEUR DE CARTE — CALIBRATION SERVO SG90",
        f"{DIM}Arduino :{RESET} {port}    {DIM}Lecteur :{RESET} {reader_name}",
    )

    insert_angle: Optional[int] = None
    remove_angle: Optional[int] = None
    safe_remove: Optional[int] = None
    safe_insert: Optional[int] = None
    detected_atr = ""
    verified = False
    wrong_card_slot: Optional[int] = None
    coupling_failed = False

    print_mechanical_guide()
    wait_for_space_or_enter(
        f"\n  {YELLOW}▶{RESET} Étape 1 : Retirez la {BOLD}biellette{RESET} {DIM}(tige de liaison entre le bras et la carte){RESET} accrochée à la carte, puis appuyez sur {BOLD}[ENTRÉE]{RESET}..."
    )

    failed_attempts = 0
    while True:
        wait_for_space_or_enter(
            f"  {YELLOW}▶{RESET} Étape 2 : Insérez la carte à fond dans le lecteur {BOLD}{reader_name}{RESET}, puis appuyez sur {BOLD}[ENTRÉE]{RESET}..."
        )
        init_state = reader.read_state()
        if init_state.readable:
            print(f"  {GREEN}✔ Carte détectée et lisible{RESET} {DIM}(ATR: {init_state.atr}){RESET}")
            break
        failed_attempts += 1
        print(f"  {RED}✘ Carte non lisible sur {reader_name}. Vérifiez l'insertion (ou le réveil du lecteur) et réessayez.{RESET}")
        hint = other_slot_with_card_hint(args.slot, describe_slots(store))
        if hint:
            print(f"  {YELLOW}➜ {hint}{RESET}")
        print(f"  {YELLOW}💡 Conseil : débranchez puis rebranchez le lecteur de carte USB (mise en veille ou blocage PC/SC possible).{RESET}")
        if failed_attempts >= 3:
            print(f"  {DIM}Pour abandonner : Ctrl+C.{RESET}")

    try:
        with ServoDriver(port=port) as servo:
            user_rest_angle = args.start
            while True:
                user_rest_angle = jog_rest_angle(
                    servo,
                    reader,
                    initial_angle=user_rest_angle,
                    min_angle=args.min_angle,
                    max_angle=args.max_angle,
                    settle=args.settle,
                )
                time.sleep(args.settle)
                phase1_start = ensure_readable_start_angle(
                    servo,
                    reader,
                    start_angle=user_rest_angle,
                    max_angle=args.max_angle,
                    max_probe_offset=args.max_margin_in,
                    settle=args.settle,
                )
                if phase1_start is not None:
                    break
                servo.set_angle(user_rest_angle)
                print(
                    f"  {RED}✘ Carte toujours non lisible jusqu'à {min(args.max_angle, user_rest_angle + args.max_margin_in)}°.{RESET}"
                )
                print(
                    f"  {YELLOW}💡 Poussez légèrement la carte (ou avancez avec →) et réessayez.{RESET}"
                )

            # Ne supprime pas les autres slots (ex: slot_1 conservé lors de la calibration du slot_2)
            print(f"  {DIM}Calibration du slot {args.slot} (les autres slots dans calibration.json sont conservés).{RESET}")

            presence_before = {i.slot: i.present for i in describe_slots(store)}
            retracted_infos: list[SlotInfo] = []

            # Contrôle du couplage : le retrait doit rendre la carte NON LISIBLE, l'insertion la rendre LISIBLE.
            print(
                f"\n  {BOLD}Contrôle du couplage{RESET} "
                f"{DIM}(retrait franc à {args.min_angle}° → NON LISIBLE attendu, puis insertion → LISIBLE attendu){RESET}"
            )
            coupling = check_coupling(
                servo,
                reader,
                start_angle=phase1_start,
                min_angle=args.min_angle,
                settle=args.settle,
                on_retracted=lambda: retracted_infos.extend(describe_slots(store)),
                restore=lambda: ensure_readable_start_angle(
                    servo,
                    reader,
                    start_angle=phase1_start,
                    max_angle=args.max_angle,
                    max_probe_offset=args.max_margin_in,
                    settle=args.settle,
                ),
            )
            coupling_failed = not coupling.ok
            if coupling.ok:
                if coupling.restored_angle is not None:
                    phase1_start = coupling.restored_angle  # la carte est de nouveau lisible à cet angle
                print(f"  {GREEN}✔ Retrait → non lisible, insertion → lisible : la carte surveillée suit bien la biellette.{RESET}")
            elif coupling.stage == "retrait":
                print(f"  {RED}✘ Au retrait franc ({args.min_angle}°) la carte de {reader_name} reste LISIBLE.{RESET}")
                wrong_card_slot = detect_moved_card(presence_before, {i.slot: i.present for i in retracted_infos}, args.slot)
                if wrong_card_slot is not None:
                    other_name = next((i.reader for i in retracted_infos if i.slot == wrong_card_slot), None) or f"la fente {wrong_card_slot}"
                    print(f"  {YELLOW}➜ {wrong_card_message(reader_name, other_name)}{RESET}")
                else:
                    print(
                        f"  {YELLOW}💡 La biellette n'entraîne pas cette carte : vérifiez qu'elle est bien accrochée à la carte de "
                        f"{reader_name} (et non à celle de l'autre fente), puis relancez.{RESET}"
                    )
            else:
                print(
                    f"  {RED}✘ Après le retrait, la carte de {reader_name} ne redevient pas LISIBLE à l'insertion "
                    f"(poussée jusqu'à {min(args.max_angle, phase1_start + args.max_margin_in)}°).{RESET}"
                )
                print(f"  {YELLOW}💡 Vérifiez la goupille et la fixation de la biellette, poussez légèrement la carte, puis relancez.{RESET}")

            # Phase 1 : Seuil de retrait + placement en retrait franc
            if coupling.ok:
                print(f"\n  {BOLD}Phase 1/4 — Seuil de retrait{RESET} {DIM}({phase1_start}° → {args.min_angle}°, approche 3° puis affinage 1°){RESET}")
                remove_angle, _, _ = find_threshold_coarse_fine(
                    servo, reader, "Retrait", phase1_start, args.min_angle, False, args.settle, 0
                )
            else:
                remove_angle = None  # couplage non établi : inutile de balayer, les phases suivantes sont ignorées
            if remove_angle is not None:
                safe_remove = max(args.min_angle, remove_angle - args.margin_out)
                servo.set_angle(safe_remove)
                time.sleep(args.settle)
                print(
                    f"\n  {YELLOW}✔ Seuil retrait : {BOLD}{remove_angle}°{RESET} "
                    f"{DIM}→ Point de retrait franc placé à {BOLD}{safe_remove}°{RESET} {DIM}(-{remove_angle - safe_remove}°){RESET}"
                )
            elif coupling.ok:
                print(f"\n  {RED}✘ Retrait non détecté jusqu'à {args.min_angle}°{RESET}")
                print(f"  {YELLOW}💡 Conseil : débranchez puis rebranchez le lecteur de carte USB (mise en veille ou blocage PC/SC possible).{RESET}")

            # Phase 2 : Seuil minimal d'insertion depuis le retrait complet
            if safe_remove is not None:
                print(
                    f"\n  {BOLD}Phase 2/4 — Seuil minimal d'insertion depuis {safe_remove}°{RESET} "
                    f"{DIM}({safe_remove}° → {args.max_angle}°, jeu mécanique inclus){RESET}"
                )
                insert_angle, _, detected_atr = find_threshold_coarse_fine(
                    servo, reader, "Insertion", safe_remove, args.max_angle, True, args.settle, 0
                )
                if insert_angle is not None:
                    print(f"\n  {GREEN}✔ Seuil minimal d'insertion : {BOLD}{insert_angle}°{RESET} {DIM}(ATR: {detected_atr}){RESET}")
                else:
                    print(f"\n  {RED}✘ Insertion non détectée jusqu'à {args.max_angle}°{RESET}")
                    print_troubleshooting_tips()

            # Phase 3 : Recherche auto de la marge d'insertion fiable
            calibrated_rest = user_rest_angle
            if safe_remove is not None and insert_angle is not None:
                safe_insert, safe_remove, calibrated_rest, _ = find_reliable_insert_angle(
                    servo,
                    reader,
                    insert_angle=insert_angle,
                    safe_remove=safe_remove,
                    rest_angle=user_rest_angle,
                    min_angle=args.min_angle,
                    max_angle=args.max_angle,
                    margin_in=args.margin_in,
                    max_margin_in=args.max_margin_in,
                    settle=args.settle,
                    max_rest_loss=args.max_rest_loss,
                    max_rest_offset=args.max_rest_offset,
                )

            # Phase 4 : Validation sur N cycles consécutifs réels + mesure des délais physiques
            remove_normal_samples: list[int] = []
            remove_fast_samples: list[int] = []
            insert_samples: list[int] = []
            timings: Optional[TimingMetrics] = None

            if safe_remove is not None and safe_insert is not None and insert_angle is not None:
                ceil_insert = min(args.max_angle, insert_angle + args.max_margin_in)
                print(
                    f"\n  {BOLD}Phase 4/4 — Validation ({args.verify_cycles} cycles consécutifs + mesure latences physiques){RESET}"
                )
                consecutive_ok = 0
                attempt = 0
                max_attempts = args.verify_cycles * 3
                poll_timeout = max(1.2, args.settle + 0.8)
                while consecutive_ok < args.verify_cycles and attempt < max_attempts:
                    attempt += 1
                    use_fast_remove = (attempt % 2 == 0)
                    if use_fast_remove:
                        out_ok, rem_ms = measure_transition_latency_ms(
                            lambda: servo.move(safe_remove, step_ms=0),
                            reader,
                            False,
                            timeout=poll_timeout,
                        )
                    else:
                        out_ok, rem_ms = measure_transition_latency_ms(
                            lambda: servo.set_angle(safe_remove),
                            reader,
                            False,
                            timeout=poll_timeout,
                        )
                    if out_ok and rem_ms is not None:
                        if use_fast_remove:
                            remove_fast_samples.append(rem_ms)
                        else:
                            remove_normal_samples.append(rem_ms)
                    time.sleep(max(0.1, args.settle * 0.5))

                    in_push_ok, ins_ms = measure_transition_latency_ms(
                        lambda: servo.set_angle(safe_insert),
                        reader,
                        True,
                        timeout=poll_timeout,
                    )
                    if in_push_ok and ins_ms is not None:
                        insert_samples.append(ins_ms)

                    servo.set_angle(calibrated_rest)
                    time.sleep(args.settle)
                    in_rest_ok = reader.read_state().readable

                    in_ok = in_push_ok and in_rest_ok
                    cycle_ok = out_ok and in_ok
                    if cycle_ok:
                        consecutive_ok += 1
                    else:
                        consecutive_ok = 0
                        if not out_ok and safe_remove > args.min_angle:
                            safe_remove -= 1
                        if not in_ok and safe_insert < ceil_insert:
                            safe_insert += 1

                    badge = f"{GREEN}PASS{RESET}" if cycle_ok else f"{RED}FAIL{RESET}"
                    mode_lbl = "tear" if use_fast_remove else "doux"
                    rem_lbl = f"{rem_ms}ms" if rem_ms is not None else "KO"
                    ins_lbl = f"{ins_ms}ms" if ins_ms is not None else "KO"
                    print(
                        f"  Cycle {attempt:2d} [{badge}] ({consecutive_ok:2d}/{args.verify_cycles}) "
                        f"Retrait {safe_remove:3d}° [{mode_lbl}] ({rem_lbl}) │ "
                        f"Insertion {safe_insert:3d}°→{calibrated_rest}° ({ins_lbl})"
                    )
                verified = consecutive_ok >= args.verify_cycles
                timings = compute_timing_metrics(remove_normal_samples, remove_fast_samples, insert_samples)

            if safe_insert is not None:
                print(f"\n  {DIM}Position finale : insertion à {safe_insert}° puis repos à {calibrated_rest}°...{RESET}")
                servo.set_angle(safe_insert)
                time.sleep(args.settle)
                servo.set_angle(calibrated_rest)
                servo.set_card_state("INSERTED")
                if verified:  # une calibration validée est toujours enregistrée : l'UNO reviendra à ce repos à chaque démarrage
                    servo.set_rest_angle(calibrated_rest)
            else:
                print(f"\n  {DIM}Retour position repos ({user_rest_angle}°)...{RESET}")
                servo.set_angle(user_rest_angle)
                servo.set_card_state("UNKNOWN")
    except ServoError as exc:
        print(f"{RED}ERREUR série : {exc}{RESET}", file=sys.stderr)
        return 1

    if coupling_failed and interactive:
        slots_now = describe_slots(store)
        other_slot = wrong_card_slot
        if other_slot is None:  # carte entraînée non identifiée : on propose quand même l'autre fente s'il y en a une
            other_slot = next((i.slot for i in slots_now if i.slot != args.slot and i.reader), None)
        other_name = next((i.reader for i in slots_now if i.slot == other_slot), None) or f"la fente {other_slot}"
        action = ask_after_wrong_card(args.slot, other_slot, reader_name, other_name, moved=wrong_card_slot is not None)
        if action == "other" and other_slot is not None:
            print(f"\n  {DIM}Relance de l'assistant sur la fente {other_slot}…{RESET}")
            return run_calibration_cli(argv_with_slot(base_argv, other_slot))
        if action == "retry":
            print(f"\n  {DIM}Relance de l'assistant sur la fente {args.slot}…{RESET}")
            return run_calibration_cli(argv_with_slot(base_argv, args.slot))
        print(f"\n  {YELLOW}Calibration abandonnée : rien n'est enregistré, la calibration existante est conservée.{RESET}")
        return 1

    eff_margin_in = (safe_insert - insert_angle) if (safe_insert is not None and insert_angle is not None) else None
    eff_margin_out = (remove_angle - safe_remove) if (safe_remove is not None and remove_angle is not None) else None

    ins_txt = f"{GREEN}{BOLD}{insert_angle}°{RESET}" if insert_angle is not None else f"{RED}Non détectée{RESET}"
    rem_txt = f"{YELLOW}{BOLD}{remove_angle}°{RESET}" if remove_angle is not None else f"{RED}Non détecté{RESET}"
    safe_txt = (
        f"{YELLOW}{BOLD}Retrait {safe_remove}° (-{eff_margin_out}°){RESET} / "
        f"{GREEN}{BOLD}Insertion {safe_insert}° (+{eff_margin_in}°){RESET} / "
        f"{CYAN}{BOLD}Repos {calibrated_rest}°{RESET}"
        if safe_remove is not None and safe_insert is not None
        else f"{RED}N/A{RESET}"
    )
    ver_txt = f"{GREEN}{BOLD}VALIDÉ ({args.verify_cycles}/{args.verify_cycles}) ✔{RESET}" if verified else f"{RED}{BOLD}ÉCHEC ✘{RESET}"

    print()
    print(f"{CYAN}╭─────────────────── RÉSULTAT CALIBRATION ─────────────────╮{RESET}")
    print(
        f"{CYAN}│{RESET}  Slot calibré & USB                           : "
        f"{BOLD}Slot {args.slot}{RESET} — {CYAN}{BOLD}{reader_name}{RESET} {DIM}(Arduino : {port}){RESET}"
    )
    print(f"{CYAN}│{RESET}  Seuil mini Insertion (NON LISIBLE → LISIBLE) : {ins_txt}")
    print(f"{CYAN}│{RESET}  Seuil mini Retrait   (LISIBLE → NON LISIBLE) : {rem_txt}")
    print(f"{CYAN}│{RESET}  Points fiabilisés & marges retenues          : {safe_txt}")
    print(f"{CYAN}│{RESET}  Validation cycles réels (retour repos {calibrated_rest}°)  : {ver_txt}")
    if timings is not None:
        print(
            f"{CYAN}│{RESET}  Latences physiques (médiane PC/SC)           : "
            f"Arrachage={YELLOW}{BOLD}{timings.remove_fast_ms}ms{RESET} (±{timings.remove_fast_jitter_ms}ms) | "
            f"Retrait doux={timings.remove_normal_ms}ms | Insertion={GREEN}{timings.insert_ms}ms{RESET}"
        )
    if detected_atr:
        print(f"{CYAN}│{RESET}  {DIM}ATR : {detected_atr}{RESET}")
    print(f"{CYAN}╰──────────────────────────────────────────────────────────╯{RESET}")
    if not verified:
        print()
        print_troubleshooting_tips()

    try:
        previous = store.load_all().get(f"slot_{args.slot}")
    except (OSError, ValueError, KeyError):
        previous = None
    save, reason = calibration_save_decision(previous, verified)
    if not save:
        print(f"  {YELLOW}{reason}{RESET}")
        print(f"  {DIM}Fichier inchangé : {store.path}{RESET}\n")
        return 0
    store.mark_last_used(args.slot)  # calibrée = pilotée en dernier (son repos est mémorisé dans l'UNO)
    slot_name = choose_slot_name(args.name, previous.name if previous else "", interactive=interactive)
    store.save_slot(
        args.slot,
        SlotCalibration(
            name=slot_name,
            reader=reader_name,
            insert_angle=insert_angle,
            remove_angle=remove_angle,
            safe_insert_angle=safe_insert,
            safe_remove_angle=safe_remove,
            rest_angle=calibrated_rest,
            margin_in=eff_margin_in,
            margin_out=eff_margin_out,
            verified=verified,
            verify_cycles=args.verify_cycles,
            timings=timings,
        ),
    )
    print(f"  {DIM}Enregistré dans {store.path}" + (f" (fente nommée « {slot_name} »)" if slot_name else "") + f"{RESET}")
    if store.backup_path.is_file():
        print(f"  {DIM}Version précédente conservée dans {store.backup_path}{RESET}")
    print()
    return 0
