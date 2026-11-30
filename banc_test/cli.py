"""Point d'entrée CLI unifié `banc-cv` pour piloter, calibrer, flasher et tester le banc."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Optional

from banc_test import __version__
from banc_test.bench import (
    DEFAULT_PRESENCE_SETTLE_S,
    BenchController,
    feedback_fields,
    resolve_check_presence,
    state_is_consistent,
    wait_for_presence,
)
from banc_test.config import CalibrationStore
from banc_test.firmware_manager import (
    DEFAULT_FQBN,
    FirmwareError,
    export_firmware_sketch,
    flash_arduino_firmware,
)
from banc_test.hardware.reader import (
    NO_READER_HINT,
    ReaderNotFoundError,
    SmartCardReader,
    list_all_readers,
    read_pcsc_reader,
)
from banc_test.hardware.servo import ServoDriver, ServoError
from banc_test.session import run_session
from banc_test.uninstaller import run_uninstall
from banc_test.updater import UpdateCheckError, check_latest_version, maybe_notify_update
from banc_test import ui

# Codes de sortie normalisés pour l'intégration CI / Gherkin (Cucumber)
EXIT_OK = 0
EXIT_ACTION_FAILED = 1
EXIT_HARDWARE_ERROR = 2
EXIT_CALIBRATION_ERROR = 3


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _classify_exception(exc: Exception) -> tuple[int, str]:
    if isinstance(exc, (FileNotFoundError, KeyError, ValueError)):
        return EXIT_CALIBRATION_ERROR, "CalibrationError"
    if isinstance(exc, (ServoError, ReaderNotFoundError, FirmwareError)):
        return EXIT_HARDWARE_ERROR, exc.__class__.__name__
    return EXIT_HARDWARE_ERROR, exc.__class__.__name__


def _env_flag_true(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _calibration_error_fields(
    exc: Exception,
    *,
    slot: Optional[int],
    calibration_path: Optional[str] = None,
) -> dict[str, Any]:
    """Champs JSON additionnels normalisés lorsqu'une calibration est absente ou incomplète."""
    code, _ = _classify_exception(exc)
    if code != EXIT_CALIBRATION_ERROR:
        return {}
    store = CalibrationStore(calibration_path)
    slot_arg = f" --slot {slot}" if slot is not None else ""
    cal_arg = f" --calibration {calibration_path}" if calibration_path else ""
    return {
        "calibration_required": True,
        "calibration_path": str(store.path),
        "calibration_command": f"banc-cv calibrate{slot_arg}{cal_arg}",
    }


def _ensure_calibrated_or_offer(
    *,
    slot: int,
    port: Optional[str] = None,
    calibration_path: Optional[str] = None,
    as_json: bool = False,
    machine_mode: bool = False,
) -> Optional[int]:
    """Vérifie au démarrage que la calibration du `slot` existe.

    - Si la calibration est valide : retourne `None` (la commande poursuit normalement).
    - En mode `--json` / `--machine` ou hors terminal interactif : retourne `None` pour laisser
      la commande émettre son erreur structurée habituelle (`exit code 3` + `calibration_required`).
    - En mode interactif humain (`sys.stdin.isatty()`) : signale l'absence du fichier ou de la
      fente et propose « Lancer la calibration maintenant ? [O/n] ». Si l'utilisateur accepte et
      que la calibration aboutit, retourne `None` afin d'enchaîner directement la commande demandée.
      Sinon retourne `EXIT_CALIBRATION_ERROR` (`3`).
    """
    store = CalibrationStore(calibration_path)
    if store.is_slot_ready(slot):
        return None

    if as_json or machine_mode or not sys.stdin.isatty():
        return None

    if not store.exists():
        reason = f"Fichier de calibration introuvable ({store.path})."
    else:
        reason = f"Aucune calibration valide pour la fente {slot} dans {store.path}."

    print(f"\n{ui.YELLOW}⚠ Calibration requise :{ui.RESET} {reason}")
    try:
        answer = input(f"  Lancer la calibration de la fente {slot} maintenant ? [O/n] : ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nCalibration annulée.")
        return EXIT_CALIBRATION_ERROR

    if answer not in ("", "o", "oui", "y", "yes"):
        print(
            f"  {ui.DIM}Astuce : lancez `banc-cv calibrate --slot {slot}` avant d'utiliser le banc.{ui.RESET}"
        )
        return EXIT_CALIBRATION_ERROR

    from banc_test.calibration_runner import run_calibration_cli

    cal_argv = ["--slot", str(slot)]
    if port:
        cal_argv.extend(["--port", port])
    if calibration_path:
        cal_argv.extend(["--calibration", calibration_path])

    rc = run_calibration_cli(cal_argv)
    if rc != 0 or not store.is_slot_ready(slot):
        print(
            f"{ui.RED}ERREUR : La calibration de la fente {slot} n'a pas abouti.{ui.RESET}",
            file=sys.stderr,
        )
        return EXIT_CALIBRATION_ERROR

    print(f"  {ui.GREEN}✔ Calibration enregistrée — reprise de la commande demandée...{ui.RESET}\n")
    return None


def _action_json_payload(
    res: Any,
    *,
    action: str,
    slot: int,
    reader_name: Optional[str],
    resolved_port: Optional[str],
    code: int,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": res.ok,
        "action": action,
        "slot": slot,
        "reader": reader_name,
        "reader_checked": res.reader_checked,
        "port": resolved_port,
        "readable": res.readable,
        "atr": res.atr,
        "target_angle": res.target_angle,
        "used_angle": res.used_angle,
        "extra_deg": res.extra_deg,
        "attempts": res.attempts,
        "duration_ms": res.duration_ms,
        "theoretical_state": res.theoretical_state,
        "ts_ms": _now_ms(),
        "exit_code": code,
    }
    if res.estimated_cutoff_ms is not None:
        payload["estimated_cutoff_ms"] = res.estimated_cutoff_ms
    if res.armed:
        payload["armed"] = True
    if res.delay_ms:
        payload["delay_ms"] = res.delay_ms
    if res.hold_ms:
        payload["hold_ms"] = res.hold_ms
    if res.skipped:
        payload["skipped"] = True
    payload.update(feedback_fields(res))
    return payload


def _print_presence_line(res: Any) -> None:
    """Ligne texte sur la présence réelle (PC/SC non intrusif), si elle a été demandée."""
    if res.present_checked:
        txt = "carte PRÉSENTE" if res.present else "fente VIDE"
        if res.presence_matches is False:
            txt += f" {ui.YELLOW}(différent de l'attendu){ui.RESET}"
        print(f"  Présence réelle (PC/SC) : {txt}")
    elif res.presence_error:
        print(f"  {ui.DIM}Présence réelle (PC/SC) non lisible : {res.presence_error}{ui.RESET}")


def cmd_move(
    action: str,
    slot: int,
    port: Optional[str],
    max_retry_deg: int,
    calibration_path: Optional[str] = None,
    as_json: bool = False,
    no_reader: bool = False,
    extra_deg: int = 0,
    check_presence: Optional[bool] = None,
    settle_s: float = DEFAULT_PRESENCE_SETTLE_S,
) -> int:
    presence_on = resolve_check_presence(check_presence, action in ("insert", "remove"))
    try:
        if action in ("insert", "remove"):
            cal = CalibrationStore(calibration_path).load_slot(slot)
            _ = cal.effective_insert_angle if action == "insert" else cal.effective_remove_angle

        with BenchController(
            slot=slot,
            port=port,
            calibration_path=calibration_path,
            use_reader=not no_reader,
        ) as bench:
            reader_name = bench.reader.name if bench.reader is not None else None
            resolved_port = bench.servo.port

            if action == "insert":
                res = bench.observe(
                    lambda: bench.insert_card(
                        max_retry_deg=max_retry_deg,
                        extra_deg=extra_deg,
                        on_retry=(
                            None
                            if as_json
                            else lambda step, ang: print(
                                f"  {ui.YELLOW}↻ Non lisible → retry dynamique +{step}° ({ang}°)...{ui.RESET}"
                            )
                        ),
                    ),
                    check_presence=presence_on,
                    presence_settle_s=settle_s,
                )
                code = EXIT_OK if res.ok else EXIT_ACTION_FAILED
                if as_json:
                    _emit_json(
                        _action_json_payload(
                            res,
                            action="insert",
                            slot=slot,
                            reader_name=reader_name,
                            resolved_port=resolved_port,
                            code=code,
                        )
                    )
                    return code

                _print_presence_line(res)
                extra_txt = f" (+{res.extra_deg}°)" if res.extra_deg > 0 else ""
                if not res.reader_checked:
                    print(
                        f"Position 'insert' ({res.used_angle}°{extra_txt}) -> "
                        f"{ui.CYAN}SERVO UNIQUEMENT (vérification déléguée à l'automate){ui.RESET}"
                    )
                    print(f"Retour en position repos ({bench.load_calibration().effective_rest_angle}°).")
                    return EXIT_OK

                if res.ok:
                    print(
                        f"Position 'insert' ({res.used_angle}°{extra_txt}) -> {reader_name} : "
                        f"{ui.GREEN}LISIBLE{ui.RESET} (ATR: {res.atr})"
                    )
                    print(f"Retour en position repos ({bench.load_calibration().effective_rest_angle}°).")
                    return EXIT_OK
                print(
                    f"Position 'insert' (jusqu'à {res.used_angle}°) -> {reader_name} : {ui.RED}NON LISIBLE{ui.RESET}"
                )
                print(f"Retour en position repos ({bench.load_calibration().effective_rest_angle}°).")
                return EXIT_ACTION_FAILED

            if action == "remove":
                res = bench.observe(
                    lambda: bench.remove_card(
                        max_retry_deg=max_retry_deg,
                        extra_deg=extra_deg,
                        on_retry=(
                            None
                            if as_json
                            else lambda step, ang: print(
                                f"  {ui.YELLOW}↻ Encore lisible → retry retrait -{step}° ({ang}°)...{ui.RESET}"
                            )
                        ),
                    ),
                    check_presence=presence_on,
                    presence_settle_s=settle_s,
                )
                code = EXIT_OK if res.ok else EXIT_ACTION_FAILED
                if as_json:
                    _emit_json(
                        _action_json_payload(
                            res,
                            action="remove",
                            slot=slot,
                            reader_name=reader_name,
                            resolved_port=resolved_port,
                            code=code,
                        )
                    )
                    return code

                _print_presence_line(res)
                if not res.reader_checked:
                    extra_txt = f" (-{res.extra_deg}°)" if res.extra_deg > 0 else ""
                    print(
                        f"Position 'remove' ({res.used_angle}°{extra_txt}) -> "
                        f"{ui.CYAN}SERVO UNIQUEMENT (vérification déléguée à l'automate){ui.RESET}"
                    )
                    return EXIT_OK

                state_txt = (
                    f"{ui.YELLOW}NON LISIBLE{ui.RESET}"
                    if not res.readable
                    else f"{ui.RED}ENCORE LISIBLE{ui.RESET}"
                )
                print(f"Position 'remove' ({res.used_angle}°) -> {reader_name} : {state_txt}")
                return code

            res = bench.observe(bench.rest, check_presence=presence_on, presence_settle_s=settle_s)
            if as_json:
                _emit_json(
                    _action_json_payload(
                        res,
                        action="rest",
                        slot=slot,
                        reader_name=reader_name,
                        resolved_port=resolved_port,
                        code=EXIT_OK,
                    )
                )
                return EXIT_OK

            _print_presence_line(res)
            if not res.reader_checked:
                print(f"Position 'rest' ({res.used_angle}°) -> {ui.CYAN}SERVO UNIQUEMENT{ui.RESET}")
                return EXIT_OK

            state_txt = f"{ui.GREEN}LISIBLE{ui.RESET} (ATR: {res.atr})" if res.readable else "NON LISIBLE"
            print(f"Position 'rest' ({res.used_angle}°) -> {reader_name} : {state_txt}")
            return EXIT_OK

    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": action,
                    "slot": slot,
                    "reader_checked": not no_reader,
                    "error": str(exc),
                    "error_type": err_type,
                    **_calibration_error_fields(exc, slot=slot, calibration_path=calibration_path),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def cmd_endurance(
    slot: int,
    port: Optional[str],
    cycles: int,
    margin: int,
    settle: float,
    max_retry_deg: int,
    auto_adjust: bool,
    calibration_path: Optional[str] = None,
    as_json: bool = False,
) -> int:
    store = CalibrationStore(calibration_path)
    try:
        cal = store.load_slot(slot)
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "slot": slot,
                    "error": str(exc),
                    "error_type": err_type,
                    **_calibration_error_fields(exc, slot=slot, calibration_path=calibration_path),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code

    sign = 1 if cal.effective_insert_angle >= cal.effective_remove_angle else -1
    out_angle = cal.effective_remove_angle - sign * margin
    in_angle = cal.effective_insert_angle + sign * margin

    try:
        with BenchController(slot=slot, port=port, store=store) as bench:
            reader_name = bench.reader.name
            if not as_json:
                ui.print_box_header(
                    f"🔁 TEST D'ENDURANCE ({cycles} cycles)",
                    f"{ui.DIM}Lecteur :{ui.RESET} {reader_name}  {ui.DIM}Angles nominaux :{ui.RESET} "
                    f"Retrait={ui.YELLOW}{out_angle}°{ui.RESET} | Insertion={ui.GREEN}{in_angle}°{ui.RESET} "
                    f"{ui.DIM}(retry dynamique max +{max_retry_deg}°){ui.RESET}\n",
                )

            passed = 0
            retried_cycles = 0
            t_start = time.time()

            for i in range(1, cycles + 1):
                rem_res = bench.remove_card(
                    max_retry_deg=2 if (max_retry_deg > 0 or auto_adjust) else 0,
                    settle=settle,
                    angle_override=out_angle,
                )
                ins_res = bench.insert_card(
                    max_retry_deg=max_retry_deg,
                    settle=settle,
                    angle_override=in_angle,
                    return_to_rest=True,
                )

                if auto_adjust:
                    if not rem_res.ok:
                        out_angle -= sign
                    if not ins_res.ok:
                        in_angle += sign

                ok = rem_res.ok and ins_res.ok
                if ok:
                    passed += 1
                if rem_res.extra_deg > 0 or ins_res.extra_deg > 0:
                    retried_cycles += 1

                if not as_json:
                    badge = f"{ui.GREEN}PASS{ui.RESET}" if ok else f"{ui.RED}FAIL{ui.RESET}"
                    out_s = f"{ui.GREEN}OK{ui.RESET}" if rem_res.ok else f"{ui.RED}KO{ui.RESET}"
                    in_s = f"{ui.GREEN}OK{ui.RESET}" if ins_res.ok else f"{ui.RED}KO{ui.RESET}"
                    extra_note = (
                        f" {ui.YELLOW}(+{ins_res.extra_deg}° dyn){ui.RESET}" if ins_res.extra_deg > 0 else ""
                    )
                    print(
                        f"  Cycle {i:3d}/{cycles} │ [{badge}] Retrait ({rem_res.used_angle:3d}°): {out_s} │ "
                        f"Insertion ({ins_res.used_angle:3d}°→repos ({cal.rest_angle}°)): {in_s}{extra_note}"
                    )

            elapsed = time.time() - t_start
            rate = (passed / cycles) * 100 if cycles else 0.0

            if auto_adjust and passed == cycles:
                cal.safe_remove_angle = out_angle
                cal.safe_insert_angle = in_angle
                cal.verify_cycles = cycles
                store.save_slot(slot, cal)

            code = EXIT_OK if passed == cycles else EXIT_ACTION_FAILED
            if as_json:
                _emit_json(
                    {
                        "ok": passed == cycles,
                        "slot": slot,
                        "reader": reader_name,
                        "cycles": cycles,
                        "passed": passed,
                        "pass_rate": round(rate, 2),
                        "retried_cycles": retried_cycles,
                        "elapsed_seconds": round(elapsed, 2),
                        "exit_code": code,
                    }
                )
                return code

            color = ui.GREEN if passed == cycles else (ui.YELLOW if passed > 0 else ui.RED)
            print(
                f"\n  {ui.BOLD}Bilan endurance :{ui.RESET} {color}{passed}/{cycles} ({rate:.1f}%){ui.RESET} "
                f"en {elapsed:.1f}s ({elapsed / max(cycles, 1):.2f}s/cycle) "
                f"{ui.DIM}— rattrapages dynamiques : {retried_cycles}{ui.RESET}\n"
            )
            if auto_adjust and passed == cycles:
                print(f"  {ui.DIM}Angles ajustés enregistrés dans {store.path}{ui.RESET}\n")

            return code
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "slot": slot,
                    "error": str(exc),
                    "error_type": err_type,
                    **_calibration_error_fields(exc, slot=slot, calibration_path=calibration_path),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def uno_info(servo_port: Any, st: dict[str, Any], pong: Optional[bool] = None) -> dict[str, Any]:
    """Description de l'UNO R3 à partir d'une réponse STATE/STATUS : même structure pour `status` et `state`."""
    info: dict[str, Any] = {"connected": True, "port": servo_port}
    if pong is not None:
        info["ping"] = pong
    info.update(
        angle=st.get("angle"),
        attached=st.get("attached"),
        theoretical_state=st.get("card", "UNKNOWN"),
        pending=st.get("pending", False),
        uptime_ms=st.get("uptime_ms"),
        firmware_rest=st.get("rest"),
    )
    return info


def print_uno_line(info: dict[str, Any]) -> None:
    """Ligne « Arduino » commune à `status` et `state`."""
    if info.get("connected"):
        ping = f"PING={'OK' if info.get('ping') else 'KO'}, " if "ping" in info else ""
        print(
            f"  {ui.GREEN}●{ui.RESET} {ui.BOLD}Arduino :{ui.RESET} {info['port']} "
            f"({ping}ANGLE={info.get('angle')}°, ATTACHED={info.get('attached')}, "
            f"CARD={info.get('theoretical_state', 'UNKNOWN')}, PENDING={info.get('pending')})"
        )
    else:
        print(f"  {ui.RED}●{ui.RESET} {ui.BOLD}Arduino :{ui.RESET} {info.get('error')}")


def print_calibration_section(
    store: CalibrationStore,
    slots: dict[str, Any],
    angle_reports: list[dict[str, Any]],
    arduino_info: dict[str, Any],
) -> None:
    """Section « calibration » commune à `status` et `state` : une ligne par fente (★ = dernière utilisée), avertissements d'angle."""
    last_used = store.last_used_slot()
    at_rest = {r["slot"]: r["at_rest"] for r in angle_reports}
    print(f"  {ui.DIM}Fichier calibration : {store.path}{ui.RESET}")
    for key, cal in slots.items():
        ver = f"{ui.GREEN}vérifié{ui.RESET}" if cal.verified else f"{ui.YELLOW}non vérifié{ui.RESET}"
        timing_txt = ""
        if cal.timings is not None and cal.timings.remove_fast_ms is not None:
            timing_txt = (
                f" {ui.DIM}| Latences: tear={cal.timings.remove_fast_ms}ms, "
                f"in={cal.timings.insert_ms}ms{ui.RESET}"
            )
        try:
            rem_txt = f"{cal.effective_remove_angle}° (seuil {cal.remove_angle}°)"
        except ValueError:
            rem_txt = "non calibré"
        try:
            ins_txt = f"{cal.effective_insert_angle}° (seuil {cal.insert_angle}°)"
        except ValueError:
            ins_txt = "non calibré"
        try:
            is_last = last_used == int(str(key).rsplit("_", 1)[-1])
        except ValueError:
            is_last = False
        rest_txt = f" {ui.DIM}| servo à ce repos{ui.RESET}" if at_rest.get(key) else ""
        print(
            f"  {ui.CYAN}{'★' if is_last else '●'}{ui.RESET} {ui.BOLD}Calibration {key}{f' ({cal.name})' if cal.name else ''} :{ui.RESET} "
            f"Retrait={rem_txt} | "
            f"Insertion={ins_txt} | Repos={cal.effective_rest_angle}° [{ver}]{timing_txt}{rest_txt}"
        )
    for r in angle_reports:
        if r["warning"]:
            print(f"  {ui.YELLOW}⚠ {_slot_label(r)} : {r['warning']}. Vérifier avec `banc-cv sync --check`.{ui.RESET}")
    if arduino_info.get("connected"):
        legend = " ★ = dernière fente utilisée (son repos est celui mémorisé dans l'UNO)." if last_used else ""
        print(
            f"  {ui.DIM}ANGLE = dernier angle commandé au servo (pas une mesure). "
            f"{firmware_rest_note(arduino_info.get('firmware_rest'))}{legend}{ui.RESET}"
        )


def cmd_status(
    port: Optional[str],
    calibration_path: Optional[str] = None,
    as_json: bool = False,
    no_reader: bool = False,
) -> int:
    arduino_info: dict[str, Any] = {"connected": False, "port": None}
    try:
        with ServoDriver(port=port) as servo:
            pong = servo.ping()
            arduino_info = uno_info(servo.port, servo.status(), pong)
    except Exception as exc:
        arduino_info = {"connected": False, "port": port, "error": str(exc)}

    readers_info: list[dict[str, Any]] = []
    if not no_reader:
        r_list = list_all_readers()
        for r in r_list:
            state = read_pcsc_reader(r)
            readers_info.append({"name": str(r), "readable": state.readable, "atr": state.atr})

    store = CalibrationStore(calibration_path)
    slots = store.load_all()

    # Présence réelle par fente calibrée : `SCardGetStatusChange` seul (non intrusif), lue AUSSI en
    # --machine / --no-reader ; une erreur donne null, jamais un échec de la commande.
    presence: dict[str, Optional[bool]] = {}
    presence_in_sync: dict[str, Optional[bool]] = {}
    presence_errors: dict[str, str] = {}
    uno_card = arduino_info.get("theoretical_state") if arduino_info.get("connected") else None
    for key in slots:
        try:
            slot_no = int(str(key).rsplit("_", 1)[-1])
        except ValueError:
            continue
        sk = str(slot_no)
        try:
            present = bool(SmartCardReader(slot=slot_no).is_card_present_strict())
            presence[sk] = present
            presence_in_sync[sk] = state_is_consistent(present, uno_card) if uno_card is not None else None
        except Exception as exc:
            presence[sk] = None
            presence_in_sync[sk] = None
            presence_errors[sk] = f"{exc.__class__.__name__}: {exc}"[:160]

    angle_reports = (
        angle_report(arduino_info.get("theoretical_state"), arduino_info.get("angle"), slots, store.last_used_slot())
        if arduino_info.get("connected")
        else []
    )
    if as_json:
        _emit_json(
            {
                "ok": bool(arduino_info.get("connected")) and (no_reader or bool(readers_info)),
                "version": __version__,
                "reader_checked": not no_reader,
                "arduino": arduino_info,
                "readers": readers_info,
                "calibration_path": str(store.path),
                "calibration_exists": store.exists(),
                "calibration_required": not bool(slots),
                "calibration": {k: v.to_dict() for k, v in slots.items()},
                "presence": presence,
                "in_sync": presence_in_sync,
                "angle_vs_calibration": angle_reports,
                "last_used_slot": store.last_used_slot(),
                **({"presence_errors": presence_errors} if presence_errors else {}),
            }
        )
        return EXIT_OK

    ui.print_box_header("🩺 ÉTAT DU BANC DE TEST LECTEUR DE CARTE")
    print_uno_line(arduino_info)

    if no_reader:
        print(f"  {ui.CYAN}●{ui.RESET} {ui.BOLD}PC/SC   :{ui.RESET} Ignoré (--no-reader, délégué au logiciel du banc)")
    elif not readers_info:
        print(f"  {ui.RED}●{ui.RESET} {ui.BOLD}PC/SC   :{ui.RESET} Aucun lecteur détecté.")
    else:
        for item in readers_info:
            badge = (
                f"{ui.GREEN}LISIBLE{ui.RESET} (ATR: {item['atr']})"
                if item["readable"]
                else f"{ui.DIM}NON LISIBLE / ABSENTE{ui.RESET}"
            )
            print(f"  {ui.CYAN}●{ui.RESET} {ui.BOLD}{item['name']} :{ui.RESET} {badge}")

    if presence:
        parts = []
        for sk, val in presence.items():
            if val is None:
                parts.append(f"fente {sk} = non lisible")
                continue
            sync_txt = presence_in_sync.get(sk)
            tail = "" if sync_txt is None else (" (cohérent avec l'UNO)" if sync_txt else " (DÉSYNCHRONISÉ : `banc-cv sync`)")
            parts.append(f"fente {sk} = {'carte présente' if val else 'fente vide'}{tail}")
        print(f"  {ui.CYAN}●{ui.RESET} {ui.BOLD}Présence réelle (PC/SC, non intrusif) :{ui.RESET} " + " ; ".join(parts))

    if not slots:
        print(f"  {ui.YELLOW}●{ui.RESET} {ui.BOLD}Calibration :{ui.RESET} Aucun fichier ({store.path})")
        if sys.stdin.isatty():
            try:
                ans = input("  Lancer la calibration de la fente 1 maintenant ? [O/n] : ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = "n"
                print()
            if ans in ("", "o", "oui", "y", "yes"):
                from banc_test.calibration_runner import run_calibration_cli

                cal_argv = ["--slot", "1"]
                if port:
                    cal_argv.extend(["--port", port])
                if calibration_path:
                    cal_argv.extend(["--calibration", calibration_path])
                print()
                return run_calibration_cli(cal_argv)
            print(f"  {ui.DIM}Astuce : lancez `banc-cv calibrate --slot 1` pour calibrer ce banc.{ui.RESET}")
        else:
            print(f"  {ui.DIM}Astuce : lancez `banc-cv calibrate --slot 1` pour calibrer ce banc.{ui.RESET}")
    else:
        print_calibration_section(store, slots, angle_reports, arduino_info)
    print()
    return EXIT_OK


def cmd_monitor(interval: float, once: bool, as_json: bool = False) -> int:
    r_list = list_all_readers()
    if not r_list:
        if as_json:
            _emit_json({"ok": False, "error": f"Aucun lecteur PC/SC détecté. {NO_READER_HINT}", "exit_code": EXIT_HARDWARE_ERROR})
        else:
            print(f"{ui.RED}ERREUR: Aucun lecteur PC/SC détecté.{ui.RESET}", file=sys.stderr)
            print(f"{ui.YELLOW}{NO_READER_HINT}{ui.RESET}", file=sys.stderr)
        return EXIT_HARDWARE_ERROR

    last_states: dict[str, bool] = {}
    snapshot: list[dict[str, Any]] = []
    for r in r_list:
        name = str(r)
        st = read_pcsc_reader(r)
        last_states[name] = st.readable
        snapshot.append({"name": name, "readable": st.readable, "atr": st.atr})

    if once and as_json:
        _emit_json({"ok": True, "readers": snapshot, "exit_code": EXIT_OK})
        return EXIT_OK

    print(f"Lecteurs détectés : {[item['name'] for item in snapshot]}")
    for item in snapshot:
        status = f"LISIBLE (ATR: {item['atr']})" if item["readable"] else "NON LISIBLE / ABSENTE"
        print(f"  [{item['name']}] {status}")

    if once:
        return EXIT_OK

    print("\nSurveillance en cours (Ctrl+C pour quitter)...")
    try:
        while True:
            for r in r_list:
                name = str(r)
                st = read_pcsc_reader(r)
                if st.readable != last_states[name]:
                    ts = time.strftime("%H:%M:%S")
                    if st.readable:
                        print(f"[{ts}] {name} -> CARTE LISIBLE (ATR: {st.atr})")
                    else:
                        print(f"[{ts}] {name} -> CARTE RETIRÉE / NON LISIBLE")
                    last_states[name] = st.readable
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nArrêt du moniteur.")
        return EXIT_OK


def cmd_flash_firmware(
    port: Optional[str],
    fqbn: str,
    install_deps: bool,
    export_dir: Optional[str],
    as_json: bool = False,
) -> int:
    try:
        if export_dir:
            dst = export_firmware_sketch(Path(export_dir).expanduser())
            if as_json:
                _emit_json({"ok": True, "exported_sketch": str(dst), "exit_code": EXIT_OK})
            else:
                print(f"{ui.GREEN}✔ Sketch exporté vers :{ui.RESET} {dst}")
            return EXIT_OK

        if not as_json:
            ui.print_box_header("⚡ TÉLÉVERSEMENT FIRMWARE ARDUINO (`banc_test_servo.ino`)")
            print(f"  Compilation et téléversement ({fqbn}) en cours...")

        info = flash_arduino_firmware(port=port, fqbn=fqbn, install_deps=install_deps)
        if as_json:
            _emit_json({**info, "exit_code": EXIT_OK})
        else:
            print(
                f"  {ui.GREEN}✔ Firmware flashé avec succès sur {info['port']}{ui.RESET} "
                f"(PING={'OK' if info['ping_verified'] else 'KO'})\n"
            )
        return EXIT_OK
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json({"ok": False, "error": str(exc), "error_type": err_type, "exit_code": code})
        else:
            print(f"{ui.RED}ERREUR firmware : {exc}{ui.RESET}", file=sys.stderr)
        return code


def cmd_scenario(
    action: str,
    slot: int,
    port: Optional[str],
    calibration_path: Optional[str] = None,
    as_json: bool = False,
    no_reader: bool = False,
    delay_ms: int = 0,
    extra_deg: int = 0,
    offset_deg: int = 3,
    hold_ms: int = 250,
    wait: bool = True,
    target_state: str = "INSERTED",
    force: bool = False,
    check_presence: Optional[bool] = None,
    settle_s: float = DEFAULT_PRESENCE_SETTLE_S,
) -> int:
    presence_on = resolve_check_presence(check_presence, action == "ensure")
    try:
        if action in ("tear", "partial", "glitch") or (
            action == "ensure" and target_state.upper() in ("INSERTED", "REMOVED")
        ):
            cal = CalibrationStore(calibration_path).load_slot(slot)
            if action == "partial":
                _ = cal.effective_insert_angle
            elif action == "tear":
                _ = cal.effective_remove_angle
            elif action == "glitch":
                _ = cal.effective_remove_angle
                _ = cal.effective_insert_angle
            else:
                _ = (
                    cal.effective_insert_angle
                    if target_state.upper() == "INSERTED"
                    else cal.effective_remove_angle
                )

        with BenchController(
            slot=slot,
            port=port,
            calibration_path=calibration_path,
            use_reader=not no_reader,
        ) as bench:
            reader_name = bench.reader.name if bench.reader is not None else None
            resolved_port = bench.servo.port

            if action == "tear":
                call = lambda: bench.tear_card(delay_ms=delay_ms, extra_deg=extra_deg, wait=wait)  # noqa: E731
            elif action == "partial":
                call = lambda: bench.partial_insert(offset_deg=offset_deg)  # noqa: E731
            elif action == "glitch":
                call = lambda: bench.glitch_card(hold_ms=hold_ms, extra_deg=extra_deg)  # noqa: E731
            elif action == "ensure":
                call = lambda: bench.ensure_state(target_state, force=force, extra_deg=extra_deg)  # noqa: E731
            else:
                raise ValueError(f"Action scénario inconnue : {action}")
            res = bench.observe(call, check_presence=presence_on, presence_settle_s=settle_s)

            code = EXIT_OK if res.ok else EXIT_ACTION_FAILED
            if as_json:
                _emit_json(
                    _action_json_payload(
                        res,
                        action=action,
                        slot=slot,
                        reader_name=reader_name,
                        resolved_port=resolved_port,
                        code=code,
                    )
                )
                return code

            status_lbl = f"{ui.GREEN}OK{ui.RESET}" if res.ok else f"{ui.RED}KO{ui.RESET}"
            _print_presence_line(res)
            print(
                f"Scénario '{action}' (slot {slot}, angle={res.used_angle}°, "
                f"état={res.theoretical_state}, {res.duration_ms} ms) -> {status_lbl}"
            )
            return code
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": action,
                    "slot": slot,
                    "reader_checked": not no_reader,
                    "error": str(exc),
                    "error_type": err_type,
                    **_calibration_error_fields(exc, slot=slot, calibration_path=calibration_path),
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def _slot_title(report: dict[str, Any]) -> str:
    return f"{report['slot']} ({report['name']})" if report.get("name") else str(report["slot"])


def _slot_label(report: dict[str, Any]) -> str:
    label = f"{report['slot']} ({report['name']})" if report.get("name") else str(report["slot"])
    return f"{label}, si la biellette est sur cette fente" if report.get("conditional") else label


def firmware_rest_note(rest: Any) -> str:
    """Explique où repart le servo quand l'UNO redémarre (chaque ouverture du port série le réinitialise)."""
    if isinstance(rest, int):
        return f"Au démarrage de l'UNO, le servo repart au repos mémorisé : {rest}°."
    return (
        "Firmware ancien : au démarrage de l'UNO, le servo repart à 90° (pas au repos calibré), ce qui peut "
        "déplacer la carte. Reflasher : `banc-cv flash-firmware`."
    )


def angle_report(card: Any, angle: Any, slots: dict[str, Any], last_used: Optional[int] = None) -> list[dict[str, Any]]:
    """Compare l'angle courant du servo à la calibration de chaque fente (repos, seuils).

    `angle` est le dernier angle COMMANDÉ au servo (le firmware ne le lit pas), pas une mesure. Après un
    reset de l'UNO il repart à 90° (valeur du firmware), pas au repos calibré. `warning` signale un angle
    incompatible avec l'état théorique : INSERTED sous le seuil de retrait, ou REMOVED au-dessus du seuil
    d'insertion (la carte serait alors dans l'autre état). Entre les deux, la carte garde son état.
    """
    out: list[dict[str, Any]] = []
    for key, cal in slots.items():
        rest = cal.effective_rest_angle
        item: dict[str, Any] = {
            "slot": key,
            "name": cal.name,
            "last_used": last_used is not None and key == f"slot_{last_used}",
            "rest_angle": rest,
            "insert_angle": cal.insert_angle,
            "remove_angle": cal.remove_angle,
            "at_rest": isinstance(angle, int) and angle == rest,
            "warning": None,
        }
        if isinstance(angle, int):
            if card == "INSERTED" and cal.remove_angle is not None and angle <= cal.remove_angle:
                item["warning"] = f"angle {angle}° <= seuil de retrait {cal.remove_angle}° : la carte est probablement sortie malgré l'état INSERTED"
            elif card == "REMOVED" and cal.insert_angle is not None and angle >= cal.insert_angle:
                item["warning"] = f"angle {angle}° >= seuil d'insertion {cal.insert_angle}° : la carte est probablement insérée malgré l'état REMOVED"
        out.append(item)
    # Le servo ne pilote qu'une fente, que l'UNO ne connaît pas : si l'angle ne contredit que certaines fentes,
    # l'avertissement n'est qu'une hypothèse (vraie seulement si la biellette est sur cette fente).
    warned = [r for r in out if r["warning"]]
    for r in out:
        r["conditional"] = bool(r["warning"]) and len(warned) < len(out)
    return out


def cmd_name(
    slot: int,
    name: Optional[str],
    clear: bool,
    calibration_path: Optional[str] = None,
    as_json: bool = False,
) -> int:
    """Nomme (ou efface le nom d') une fente déjà calibrée : fichier de calibration seul, aucun matériel."""
    from banc_test.calibration_runner import clean_slot_name

    store = CalibrationStore(calibration_path)
    new_name = "" if clear else clean_slot_name(name)
    try:
        previous = store.rename_slot(slot, new_name)
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": "name",
                    "slot": slot,
                    "error": str(exc),
                    "error_type": err_type,
                    **_calibration_error_fields(exc, slot=slot, calibration_path=calibration_path),
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code
    if as_json:
        _emit_json(
            {
                "ok": True,
                "action": "name",
                "slot": slot,
                "name": new_name,
                "previous_name": previous,
                "calibration_path": str(store.path),
                "ts_ms": _now_ms(),
                "exit_code": EXIT_OK,
            }
        )
    elif new_name:
        print(f"Fente {slot} nommée « {new_name} »" + (f" (ancien nom : « {previous} »)." if previous else "."))
    else:
        print(f"Nom de la fente {slot} supprimé" + (f" (ancien nom : « {previous} »)." if previous else " (elle n'en avait pas)."))
    return EXIT_OK


def cmd_uno_state(
    action: str,
    port: Optional[str],
    as_json: bool = False,
    calibration_path: Optional[str] = None,
) -> int:
    try:
        with ServoDriver(port=port) as servo:
            if action == "state":
                info = uno_info(servo.port, servo.state())
                cal_store = CalibrationStore(calibration_path)
                try:
                    reports = angle_report(info["theoretical_state"], info["angle"], cal_store.load_all(), cal_store.last_used_slot())
                except Exception:
                    reports = []
                payload: dict[str, Any] = {
                    "ok": True,
                    "action": "state",
                    "port": info["port"],
                    "theoretical_state": info["theoretical_state"],
                    "angle": info["angle"],
                    "attached": info["attached"],
                    "pending": info["pending"],
                    "uptime_ms": info["uptime_ms"],
                    "angle_vs_calibration": reports,
                    "last_used_slot": cal_store.last_used_slot(),
                    "firmware_rest_angle": info["firmware_rest"],
                    "ts_ms": _now_ms(),
                    "exit_code": EXIT_OK,
                }
                if as_json:
                    _emit_json(payload)
                else:
                    ui.print_box_header("🩺 ÉTAT DE L'UNO R3 (SERVO)")
                    print_uno_line(info)
                    cal_slots = cal_store.load_all()
                    if cal_slots:
                        print_calibration_section(
                            cal_store, cal_slots, reports, info
                        )
                    else:
                        print(f"  {ui.YELLOW}●{ui.RESET} {ui.BOLD}Calibration :{ui.RESET} Aucun fichier ({cal_store.path})")
                        print(f"  {ui.DIM}{firmware_rest_note(info['firmware_rest'])}{ui.RESET}")
                    print()
                return EXIT_OK

            if action == "reset-state":
                new_state = servo.reset_card_state()
                payload = {
                    "ok": True,
                    "action": "reset_state",
                    "port": servo.port,
                    "theoretical_state": new_state,
                    "ts_ms": _now_ms(),
                    "exit_code": EXIT_OK,
                }
                if as_json:
                    _emit_json(payload)
                else:
                    print(f"État théorique UNO R3 ({servo.port}) réinitialisé à {ui.YELLOW}{new_state}{ui.RESET}.")
                return EXIT_OK

            cancelled = servo.abort()
            payload = {
                "ok": True,
                "action": "abort",
                "port": servo.port,
                "cancelled": cancelled,
                "ts_ms": _now_ms(),
                "exit_code": EXIT_OK,
            }
            if as_json:
                _emit_json(payload)
            else:
                txt = "annulé" if cancelled else "aucun arrachage en attente"
                print(f"Commande ABORT ({servo.port}) : {txt}.")
            return EXIT_OK
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": action,
                    "error": str(exc),
                    "error_type": err_type,
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def cmd_sync(
    slot: int,
    port: Optional[str],
    as_json: bool = False,
    check_only: bool = False,
) -> int:
    """Aligne l'état théorique de l'UNO R3 sur l'état réel de la fente (présence PC/SC), sans mouvement.

    Contrairement aux autres commandes, `--machine` / `--no-reader` ne coupent pas PC/SC ici : la
    présence est lue par `SCardGetStatusChange` (sans connexion à la carte), sans gêner le logiciel testé.
    """
    try:
        # Résoudre la fente AVANT d'ouvrir le servo : l'ouverture reset l'UNO (DTR, ~2,2 s), inutile
        # si la fente est introuvable. Résolution stricte : jamais de repli par position.
        reader = SmartCardReader(slot=slot)
        reader.resolve(allow_positional_fallback=False)
        reader_name = reader.name
        with BenchController(slot=slot, port=port, reader=reader, use_reader=True) as bench:
            res = bench.sync_state(check_only=check_only)
            code = EXIT_OK if res.ok else EXIT_ACTION_FAILED
            if as_json:
                _emit_json(
                    {
                        "ok": res.ok,
                        "action": "sync",
                        "slot": slot,
                        "port": bench.servo.port,
                        "reader": reader_name,
                        "real_state": res.real_state,
                        "previous_state": res.previous_state,
                        "theoretical_state": res.theoretical_state,
                        "in_sync": res.in_sync,
                        "changed": res.changed,
                        "check_only": res.check_only,
                        "duration_ms": res.duration_ms,
                        "ts_ms": _now_ms(),
                        "exit_code": code,
                    }
                )
                return code

            if res.in_sync:
                print(f"{ui.GREEN}Synchronisé{ui.RESET} (slot {slot} : réel={res.real_state}, UNO={res.theoretical_state}).")
            elif res.changed:
                print(
                    f"{ui.GREEN}Resynchronisé{ui.RESET} (slot {slot}) : "
                    f"UNO {res.previous_state} -> {res.theoretical_state} (réel={res.real_state}, aucun mouvement du servo)."
                )
            else:
                print(
                    f"{ui.RED}Désynchronisé{ui.RESET} (slot {slot}) : réel={res.real_state}, UNO={res.previous_state}. "
                    f"Relancer sans --check pour corriger."
                )
            return code
    except Exception as exc:
        code, err_type = _classify_exception(exc)
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": "sync",
                    "slot": slot,
                    "error": str(exc),
                    "error_type": err_type,
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def cmd_wait_presence(
    state: str,
    slot: int,
    timeout_s: float,
    poll_ms: int,
    as_json: bool = False,
) -> int:
    """Attend (sondage PC/SC strict, non intrusif) que la carte soit INSERTED/REMOVED. Ne bouge JAMAIS le servo.

    Codes : 0 atteint, 1 timeout, 2 PC/SC ou lecteur en erreur (contrat 0..3 inchangé). Le servo n'est
    pas ouvert (pas de reset DTR) ; la fente est résolue sans repli par position.
    """
    want = state.upper()
    try:
        timeout_ms = int(round(float(timeout_s) * 1000))
        reader = SmartCardReader(slot=slot)
        reader.resolve(allow_positional_fallback=False)
        reader_name = reader.name
        res = wait_for_presence(reader, want, timeout_ms, poll_ms)
        code = EXIT_OK if res.reached else EXIT_ACTION_FAILED
        if as_json:
            _emit_json(
                {
                    "ok": res.reached,
                    "action": "wait_presence",
                    "slot": slot,
                    "reader": reader_name,
                    "state": res.state,
                    "reached": res.reached,
                    "real_state": res.real_state,
                    "waited_ms": res.waited_ms,
                    "timeout_ms": res.timeout_ms,
                    "poll_ms": res.poll_ms,
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        elif res.reached:
            print(f"{ui.GREEN}Atteint{ui.RESET} : {res.state} après {res.waited_ms} ms (slot {slot}).")
        else:
            print(
                f"{ui.RED}Timeout{ui.RESET} : {res.state} non atteint après {res.waited_ms} ms "
                f"(état réel : {res.real_state})."
            )
        return code
    except Exception as exc:
        code = EXIT_HARDWARE_ERROR  # PC/SC ou lecteur : toujours 2 pour cette commande
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "action": "wait_presence",
                    "slot": slot,
                    "state": want,
                    "reached": False,
                    "error": str(exc),
                    "error_type": exc.__class__.__name__,
                    "ts_ms": _now_ms(),
                    "exit_code": code,
                }
            )
        else:
            print(f"{ui.RED}ERREUR : {exc}{ui.RESET}", file=sys.stderr)
        return code


def cmd_uninstall(
    install_dir: Optional[str],
    calibration_path: Optional[str],
    assume_yes: bool = False,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    if not assume_yes and not dry_run and not as_json and sys.stdin.isatty():
        print(
            f"{ui.YELLOW}⚠ Désinstallation complète de `banc-cv` :{ui.RESET}\n"
            "  - Suppression du binaire installé\n"
            "  - Suppression systématique du fichier `calibration.json` et du dossier de configuration"
        )
        try:
            answer = input("Confirmer la désinstallation ? [o/N] : ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nDésinstallation annulée.")
            return EXIT_ACTION_FAILED
        if answer not in ("o", "oui", "y", "yes"):
            print("Désinstallation annulée.")
            return EXIT_ACTION_FAILED

    res = run_uninstall(
        install_dir=install_dir,
        calibration_path=calibration_path,
        dry_run=dry_run,
    )
    code = EXIT_OK if res.ok else EXIT_ACTION_FAILED

    if as_json:
        payload = res.to_dict()
        payload["exit_code"] = code
        _emit_json(payload)
        return code

    title = "🧹 SIMULATION DE DÉSINSTALLATION (`--dry-run`)" if dry_run else "🧹 DÉSINSTALLATION DE `banc-cv`"
    ui.print_box_header(title)

    prefix_verb = "Serait supprimé" if dry_run else "Supprimé"
    for cal in res.removed_calibrations:
        print(f"  {ui.GREEN}✔{ui.RESET} Calibration ({prefix_verb.lower()}) : {cal}")
    for cfg_dir in res.removed_config_dirs:
        print(f"  {ui.GREEN}✔{ui.RESET} Dossier nettoyé : {cfg_dir}")
    for b in res.removed_binaries:
        print(f"  {ui.GREEN}✔{ui.RESET} Binaire ({prefix_verb.lower()}) : {b}")
    for b in res.scheduled_binaries:
        print(f"  {ui.GREEN}✔{ui.RESET} Binaire (suppression planifiée à la fermeture) : {b}")
    if res.path_cleaned:
        print(f"  {ui.GREEN}✔{ui.RESET} Entrée retirée du PATH utilisateur Windows.")

    nothing_found = not (
        res.removed_calibrations or res.removed_config_dirs or res.removed_binaries or res.scheduled_binaries
    )
    if nothing_found and res.ok:
        print(f"  {ui.DIM}Aucun binaire installé ni fichier calibration.json détecté.{ui.RESET}")

    for note in res.notes:
        print(f"  {ui.CYAN}ℹ{ui.RESET} {note}")
    for err in res.errors:
        print(f"  {ui.RED}✖ {err}{ui.RESET}", file=sys.stderr)

    print()
    return code


def cmd_update(*, check: bool, machine_mode: bool, as_json: bool) -> int:
    """`banc-cv update --check` : signale une nouvelle version (aucun téléchargement ni remplacement)."""

    def _fail(message: str) -> int:
        if as_json:
            _emit_json({"ok": False, "action": "update_check", "error": message, "exit_code": EXIT_ACTION_FAILED})
        else:
            print(f"{ui.RED}ERREUR : {message}{ui.RESET}", file=sys.stderr)
        return EXIT_ACTION_FAILED

    if machine_mode:
        return _fail("Mode automate : aucune requête réseau n'est émise (retirez --machine / BANC_CV_MACHINE).")
    if not check:
        return _fail(
            "Seule la vérification est disponible : lancez `banc-cv update --check`. "
            "Pour mettre à jour : `banc-cv update --check` indique la commande adaptée (pipx, pip) ou la page de "
            "téléchargement : https://github.com/thomasgiroire/BancDeTestCV/releases/latest"
        )
    try:
        status = check_latest_version()
    except UpdateCheckError as exc:
        return _fail(str(exc))

    if as_json:
        _emit_json({**status.to_dict(), "exit_code": EXIT_OK})
        return EXIT_OK

    print(f"Version actuelle   : {status.current_version}")
    print(f"Version disponible : {status.latest_version}")
    if status.update_available:
        print(f"{ui.YELLOW}Une nouvelle version est disponible.{ui.RESET} Notes de version : {status.release_url}")
        if status.upgrade_command:
            print(f"Mise à jour ({status.install_method}) : {status.upgrade_command}")
        else:
            print("Mise à jour : télécharger la nouvelle archive (banc-cv-macos-arm64.zip ou banc-cv-windows-x86_64.zip) sur la page ci-dessus, puis relancer install.sh / install.ps1.")
    else:
        print(f"{ui.GREEN}banc-cv est à jour.{ui.RESET}")
    return EXIT_OK


# Contexte de la dernière invocation, utilisé pour le rappel passif de nouvelle version.
_RUN_CONTEXT: dict[str, Any] = {}

# Sous-commandes après lesquelles aucun rappel n'est affiché (redondant, interactif long ou flux machine).
_NO_NOTICE_SUBCOMMANDS = ("update", "uninstall", "session", "monitor")


def main(argv: Optional[list[str]] = None) -> int:
    """Exécute la commande puis, signale une nouvelle version tant qu'elle n'est pas installée (voir `updater`)."""
    _RUN_CONTEXT.clear()
    code = _main_impl(argv)
    ctx = dict(_RUN_CONTEXT)
    if ctx and ctx.get("subcommand") not in _NO_NOTICE_SUBCOMMANDS:
        maybe_notify_update(machine_mode=bool(ctx["machine_mode"]), as_json=bool(ctx["as_json"]))
    return code


def _main_impl(argv: Optional[list[str]] = None) -> int:
    common = ui.PlainArgumentParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        help="Sortie JSON structurée sur une ligne (idéal pour Cucumber / CI)",
    )
    common.add_argument(
        "--machine",
        action="store_true",
        help="Mode automate : équivalent à --json --no-color --no-reader (ou BANC_CV_MACHINE=1)",
    )
    common.add_argument(
        "--no-color",
        action="store_true",
        help="Désactiver les couleurs ANSI dans la sortie texte",
    )
    common.add_argument(
        "--calibration",
        default=None,
        help="Chemin explicite vers calibration.json (ou variable BANC_CV_CALIBRATION)",
    )

    def _add_presence_args(p: argparse.ArgumentParser, default_on: bool) -> None:
        p.add_argument(
            "--check-presence",
            action=argparse.BooleanOptionalAction,
            default=None,
            help=(
                "Lire la présence réelle (PC/SC non intrusif, APRÈS le mouvement) et l'ajouter au JSON "
                f"(`present`, `presence_matches`...) ; {'activé' if default_on else 'désactivé'} par défaut, "
                "BANC_CV_CHECK_PRESENCE=0 coupe le défaut ; ne change jamais le code de sortie"
            ),
        )
        p.add_argument(
            "--settle",
            type=float,
            default=DEFAULT_PRESENCE_SETTLE_S,
            help=f"Stabilisation (s) avant la lecture de présence (défaut: {DEFAULT_PRESENCE_SETTLE_S})",
        )

    examples_epilog = """Exemples d'utilisation :
  Insertion / retrait / repos :
    banc-cv insert --slot 1
    banc-cv insert --slot 1 --no-reader --extra-deg 2 --json
    banc-cv insert --slot 2 --max-retry-deg 4 --port /dev/cu.usbmodem1101
    banc-cv remove --slot 1 --max-retry-deg 2
    banc-cv rest --slot 1 --no-reader

  Scénarios avancés (arrachage, insertion partielle, micro-coupure, état) :
    banc-cv tear --slot 1 --delay-ms 1500 --no-reader
    banc-cv partial --slot 1 --offset-deg 3
    banc-cv glitch --slot 1 --hold-ms 250 --extra-deg 2
    banc-cv ensure INSERTED --slot 1 --force --machine

  Session persistante & état UNO R3 :
    banc-cv session --slot 1 --port /dev/cu.usbmodem1101
    banc-cv session --slot 1 --with-reader
    banc-cv state --json
    banc-cv reset-state
    banc-cv abort
    banc-cv sync --slot 1            # aligne l'UNO sur la présence réelle PC/SC (sans mouvement)
    banc-cv sync --slot 1 --check    # diagnostic seul (exit 1 si désynchronisé)
    banc-cv name --slot 1 CV         # nomme une fente déjà calibrée (CV, CPS…), sans servo ni lecteur
    banc-cv name --slot 1 --clear    # supprime le nom
    banc-cv wait-presence INSERTED --slot 1 --timeout-s 5 --machine   # exit 0 atteint, 1 timeout, 2 PC/SC (servo non touché)

  Retour d'information (champs JSON additifs, ne changent jamais le code de sortie) :
    banc-cv insert --slot 1 --machine                      # + present / presence_matches / started_ts_ms / contact_ts_ms
    banc-cv insert --slot 1 --machine --no-check-presence  # sans lecture PC/SC (ou BANC_CV_CHECK_PRESENCE=0)
    banc-cv tear --slot 1 --machine --check-presence --settle 0.5
    banc-cv status --machine                               # + presence / in_sync par fente (lecture non intrusive)

  Endurance, diagnostic, calibration, firmware & désinstallation :
    banc-cv endurance --slot 1 --cycles 50 --settle 0.5 --auto-adjust
    banc-cv status --no-reader --json
    banc-cv monitor --interval 0.2 --once
    banc-cv calibrate
    banc-cv flash-firmware --port /dev/cu.usbmodem1101
    banc-cv flash-firmware --export-dir ./firmware_export
    banc-cv uninstall --yes

  Vérifier la disponibilité d'une nouvelle version (requête GitHub explicite, jamais en --machine) :
    banc-cv update --check
    banc-cv update --check --json

  Astuce : utilisez `banc-cv <commande> -h` pour voir tous les paramètres d'une sous-commande."""

    parser = ui.PlainArgumentParser(
        prog="banc-cv",
        description="CLI unifiée du Banc de Test Lecteur de Carte à Puce (SESAM-Vitale / CPS)",
        epilog=examples_epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", "-V", action="version", version=f"banc-cv {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    for act, help_txt in [
        ("insert", "Insérer la carte (avec retry dynamique ou mode --no-reader sur banc)"),
        ("remove", "Retirer la carte (avec vérification PC/SC ou mode --no-reader sur banc)"),
        ("rest", "Placer le servomoteur en position repos (90°)"),
    ]:
        p = sub.add_parser(act, parents=[common], help=help_txt)
        p.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
        p.add_argument("--port", default=None, help="Port série Arduino (ex: COM3 ou /dev/cu.usbmodem*)")
        p.add_argument(
            "--no-reader",
            "--servo-only",
            dest="no_reader",
            action="store_true",
            help="Piloter le servo sans accéder au lecteur PC/SC (mode banc de test, ou BANC_CV_NO_READER=1)",
        )
        if act == "insert":
            p.add_argument("--max-retry-deg", type=int, default=3, help="Retry dynamique max avec lecteur (défaut: 3°)")
            p.add_argument("--extra-deg", type=int, default=0, help="Décalage supplémentaire en degrés (ex: retry piloté par l'automate en mode --no-reader)")
        elif act == "remove":
            p.add_argument("--max-retry-deg", type=int, default=2, help="Retry dynamique max avec lecteur (défaut: 2°)")
            p.add_argument("--extra-deg", type=int, default=0, help="Décalage de retrait supplémentaire en degrés (mode --no-reader)")

        _add_presence_args(p, act in ("insert", "remove"))

    p_tear = sub.add_parser("tear", parents=[common], help="Arrachage rapide de la carte (vitesse max SG90 + délai optionnel)")
    p_tear.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_tear.add_argument("--port", default=None, help="Port série Arduino")
    p_tear.add_argument("--no-reader", "--servo-only", dest="no_reader", action="store_true")
    p_tear.add_argument("--delay-ms", type=int, default=0, help="Temporisation embarquée sur l'UNO R3 avant arrachage (ms)")
    p_tear.add_argument("--extra-deg", type=int, default=0, help="Décalage de retrait supplémentaire (degrés)")
    p_tear.add_argument("--no-wait", action="store_true", help="Armer le délai sans attendre la fin (usage avancé)")

    _add_presence_args(p_tear, False)

    p_part = sub.add_parser("partial", parents=[common], help="Insertion partielle juste avant le seuil de contact")
    p_part.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_part.add_argument("--port", default=None, help="Port série Arduino")
    p_part.add_argument("--no-reader", "--servo-only", dest="no_reader", action="store_true")
    p_part.add_argument("--offset-deg", type=int, default=3, help="Décalage avant le seuil d'insertion (défaut: 3°)")

    _add_presence_args(p_part, False)

    p_gl = sub.add_parser("glitch", parents=[common], help="Micro-coupure (arrachage rapide + maintien + réinsertion)")
    p_gl.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_gl.add_argument("--port", default=None, help="Port série Arduino")
    p_gl.add_argument("--no-reader", "--servo-only", dest="no_reader", action="store_true")
    p_gl.add_argument("--hold-ms", type=int, default=250, help="Durée de retrait maintenu en ms (défaut: 250)")
    p_gl.add_argument("--extra-deg", type=int, default=0, help="Décalage de retrait supplémentaire (degrés)")

    _add_presence_args(p_gl, False)

    p_ens = sub.add_parser("ensure", parents=[common], help="Garantir un état théorique (INSERTED, REMOVED, PARTIAL)")
    p_ens.add_argument("state", choices=["INSERTED", "REMOVED", "PARTIAL", "inserted", "removed", "partial"])
    p_ens.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_ens.add_argument("--port", default=None, help="Port série Arduino")
    p_ens.add_argument("--no-reader", "--servo-only", dest="no_reader", action="store_true")
    p_ens.add_argument("--force", action="store_true", help="Forcer le mouvement même si l'état théorique correspond déjà")
    p_ens.add_argument("--extra-deg", type=int, default=0, help="Décalage supplémentaire (degrés)")

    _add_presence_args(p_ens, True)

    p_wait = sub.add_parser(
        "wait-presence",
        parents=[common],
        help="Attendre que la carte soit INSERTED/REMOVED (PC/SC non intrusif, sans bouger le servo ; exit 0 atteint, 1 timeout, 2 PC/SC)",
    )
    p_wait.add_argument("state", choices=["INSERTED", "REMOVED", "inserted", "removed"])
    p_wait.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_wait.add_argument("--timeout-s", type=float, default=10.0, help="Délai maximal d'attente en secondes (défaut: 10)")
    p_wait.add_argument("--poll-ms", type=int, default=50, help="Période de sondage en ms (défaut: 50, min 10)")

    p_sync = sub.add_parser(
        "sync",
        parents=[common],
        help="Resynchroniser l'état théorique de l'UNO R3 sur la présence réelle (PC/SC, lu même avec --machine), sans mouvement",
    )
    p_sync.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_sync.add_argument("--port", default=None, help="Port série Arduino")
    p_sync.add_argument(
        "--check",
        action="store_true",
        help="Diagnostic seul : ne rien écrire, code de sortie 1 et `in_sync:false` (sans champ `error`) si l'UNO est désynchronisé",
    )

    p_name = sub.add_parser(
        "name",
        parents=[common],
        help="Nommer (ex : CV, CPS) ou renommer une fente déjà calibrée, sans calibration ni matériel",
    )
    p_name.add_argument("name", nargs="?", default=None, help="Nom à donner à la fente (24 caractères au plus)")
    p_name.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_name.add_argument("--clear", action="store_true", help="Supprimer le nom de la fente")

    p_sess = sub.add_parser(
        "session",
        parents=[common],
        help="Démarrer une session persistante NDJSON sur stdin/stdout (0 reset DTR entre commandes)",
    )
    p_sess.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente par défaut (défaut: 1)")
    p_sess.add_argument("--port", default=None, help="Port série Arduino")
    p_sess.add_argument("--with-reader", action="store_true", help="Activer la vérification PC/SC en session (désactivé par défaut)")

    for act, help_txt in [
        ("state", "Interroger l'état théorique de la carte mémorisé par l'UNO R3"),
        ("reset-state", "Réinitialiser l'état théorique de l'UNO R3 à UNKNOWN (RAM + EEPROM)"),
        ("abort", "Annuler un arrachage programmé (`tear`) en attente sur l'UNO R3"),
    ]:
        p_u = sub.add_parser(act, parents=[common], help=help_txt)
        p_u.add_argument("--port", default=None, help="Port série Arduino")

    p_end = sub.add_parser("endurance", parents=[common], help="Lancer une campagne de cycles retrait/insertion")
    p_end.add_argument("--slot", type=int, default=1, choices=[1, 2], help="Fente (défaut: 1)")
    p_end.add_argument("--port", default=None, help="Port série Arduino")
    p_end.add_argument("--cycles", type=int, default=20, help="Nombre de cycles (défaut: 20)")
    p_end.add_argument("--margin", type=int, default=0, help="Marge additionnelle (défaut: 0°)")
    p_end.add_argument("--settle", type=float, default=0.45, help="Pause avant lecture (s)")
    p_end.add_argument("--max-retry-deg", type=int, default=3, help="Retry dynamique max sur insert (défaut: 3°)")
    p_end.add_argument("--auto-adjust", action="store_true", help="Mémoriser le décalage si besoin")

    p_st = sub.add_parser(
        "status",
        parents=[common],
        help="Afficher l'état complet (Arduino, lecteurs PC/SC, calibration)",
    )
    p_st.add_argument("--port", default=None, help="Port série Arduino")
    p_st.add_argument(
        "--no-reader",
        "--servo-only",
        dest="no_reader",
        action="store_true",
        help="Ne pas interroger les lecteurs PC/SC (mode banc de test, ou BANC_CV_NO_READER=1)",
    )

    p_mon = sub.add_parser("monitor", parents=[common], help="Surveiller en temps réel la lisibilité des cartes")
    p_mon.add_argument("--interval", type=float, default=0.2, help="Intervalle (s)")
    p_mon.add_argument("--once", action="store_true", help="Afficher une seule fois et quitter")

    p_cal = sub.add_parser("calibrate", add_help=False, help="Lancer l'assistant interactif de calibration")

    p_fw = sub.add_parser(
        "flash-firmware",
        parents=[common],
        help="Compiler/téléverser le firmware Arduino embarqué (`banc_test_servo.ino`)",
    )
    p_fw.add_argument("--port", default=None, help="Port série Arduino cible (défaut: auto)")
    p_fw.add_argument("--fqbn", default=DEFAULT_FQBN, help=f"Type de carte Arduino (défaut: {DEFAULT_FQBN})")
    p_fw.add_argument(
        "--no-install-deps",
        action="store_true",
        help="Ne pas installer automatiquement le core arduino:avr et la lib Servo",
    )
    p_fw.add_argument(
        "--export-dir",
        default=None,
        help="Extraire uniquement le fichier .ino embarqué dans ce dossier sans flasher",
    )

    p_uninst = sub.add_parser(
        "uninstall",
        parents=[common],
        help="Désinstaller complètement `banc-cv` (binaire, dossier de config et `calibration.json`)",
    )
    p_uninst.add_argument(
        "--prefix",
        dest="install_dir",
        default=None,
        help="Dossier d'installation personnalisé du binaire (ou BANC_CV_INSTALL_DIR)",
    )
    p_uninst.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Désinstaller sans demander de confirmation interactive",
    )
    p_uninst.add_argument(
        "--dry-run",
        action="store_true",
        help="Afficher les fichiers qui seraient supprimés sans rien effacer",
    )

    p_update = sub.add_parser(
        "update",
        parents=[common],
        help="Vérifier si une nouvelle version de `banc-cv` est disponible (aucun téléchargement)",
    )
    p_update.add_argument(
        "--check",
        action="store_true",
        help="Interroger GitHub et signaler la version disponible (code 0 dans les deux cas, voir `update_available` en JSON)",
    )

    args, remaining = parser.parse_known_args(argv)

    machine_mode = bool(getattr(args, "machine", False) or _env_flag_true("BANC_CV_MACHINE"))
    as_json = bool(getattr(args, "json", False) or machine_mode)
    _RUN_CONTEXT.update(subcommand=args.subcommand, machine_mode=machine_mode, as_json=as_json)
    ui.init_console(no_color=bool(getattr(args, "no_color", False) or as_json))

    if args.subcommand == "calibrate":
        from banc_test.calibration_runner import run_calibration_cli

        return run_calibration_cli(remaining)

    if remaining:
        parser.error(f"Arguments inconnus : {' '.join(remaining)}")

    if args.subcommand in ("insert", "remove", "tear", "partial", "glitch", "ensure", "endurance", "session"):
        early_code = _ensure_calibrated_or_offer(
            slot=int(getattr(args, "slot", 1)),
            port=getattr(args, "port", None),
            calibration_path=args.calibration,
            as_json=as_json,
            machine_mode=machine_mode,
        )
        if early_code is not None:
            return early_code

    if args.subcommand == "session":
        return run_session(
            default_slot=args.slot,
            port=args.port,
            calibration_path=args.calibration,
            use_reader=bool(args.with_reader and not machine_mode),
        )

    if args.subcommand == "wait-presence":
        if args.timeout_s < 0:
            parser.error("--timeout-s doit être positif")
        return cmd_wait_presence(args.state, args.slot, args.timeout_s, args.poll_ms, as_json=as_json)

    if args.subcommand == "name":
        from banc_test.calibration_runner import clean_slot_name

        if args.clear == bool(clean_slot_name(args.name)):
            parser.error("indiquer soit un nom (banc-cv name --slot 1 CV), soit --clear")
        return cmd_name(args.slot, args.name, bool(args.clear), getattr(args, "calibration", None), as_json=as_json)

    if args.subcommand == "sync":
        return cmd_sync(args.slot, args.port, as_json=as_json, check_only=bool(args.check))

    if args.subcommand in ("state", "reset-state", "abort"):
        return cmd_uno_state(args.subcommand, args.port, as_json=as_json, calibration_path=getattr(args, "calibration", None))

    if args.subcommand in ("tear", "partial", "glitch", "ensure"):
        no_reader = bool(getattr(args, "no_reader", False) or machine_mode or _env_flag_true("BANC_CV_NO_READER"))
        return cmd_scenario(
            args.subcommand,
            args.slot,
            args.port,
            calibration_path=args.calibration,
            as_json=as_json,
            no_reader=no_reader,
            delay_ms=int(getattr(args, "delay_ms", 0) or 0),
            extra_deg=int(getattr(args, "extra_deg", 0) or 0),
            offset_deg=int(getattr(args, "offset_deg", 3) or 3),
            hold_ms=int(getattr(args, "hold_ms", 250) or 250),
            wait=not bool(getattr(args, "no_wait", False)),
            target_state=str(getattr(args, "state", "INSERTED")),
            force=bool(getattr(args, "force", False)),
            check_presence=getattr(args, "check_presence", None),
            settle_s=float(getattr(args, "settle", DEFAULT_PRESENCE_SETTLE_S)),
        )

    if args.subcommand in ("insert", "remove", "rest"):
        default_retry = 3 if args.subcommand == "insert" else (2 if args.subcommand == "remove" else 0)
        retry = getattr(args, "max_retry_deg", default_retry)
        no_reader = bool(getattr(args, "no_reader", False) or machine_mode or _env_flag_true("BANC_CV_NO_READER"))
        extra_deg = int(getattr(args, "extra_deg", 0) or 0)
        return cmd_move(
            args.subcommand,
            args.slot,
            args.port,
            retry,
            calibration_path=args.calibration,
            as_json=as_json,
            no_reader=no_reader,
            extra_deg=extra_deg,
            check_presence=getattr(args, "check_presence", None),
            settle_s=float(getattr(args, "settle", DEFAULT_PRESENCE_SETTLE_S)),
        )
    if args.subcommand == "endurance":
        return cmd_endurance(
            args.slot,
            args.port,
            args.cycles,
            args.margin,
            args.settle,
            args.max_retry_deg,
            args.auto_adjust,
            calibration_path=args.calibration,
            as_json=as_json,
        )
    if args.subcommand == "status":
        no_reader = bool(getattr(args, "no_reader", False) or machine_mode or _env_flag_true("BANC_CV_NO_READER"))
        return cmd_status(
            args.port,
            calibration_path=args.calibration,
            as_json=as_json,
            no_reader=no_reader,
        )
    if args.subcommand == "monitor":
        return cmd_monitor(args.interval, args.once, as_json=as_json)
    if args.subcommand == "flash-firmware":
        return cmd_flash_firmware(
            port=args.port,
            fqbn=args.fqbn,
            install_deps=not args.no_install_deps,
            export_dir=args.export_dir,
            as_json=as_json,
        )
    if args.subcommand == "update":
        return cmd_update(check=bool(args.check), machine_mode=machine_mode, as_json=as_json)
    if args.subcommand == "uninstall":
        return cmd_uninstall(
            install_dir=args.install_dir,
            calibration_path=args.calibration,
            assume_yes=bool(args.yes or machine_mode),
            dry_run=bool(args.dry_run),
            as_json=as_json,
        )
    return EXIT_ACTION_FAILED


if __name__ == "__main__":
    sys.exit(main())
