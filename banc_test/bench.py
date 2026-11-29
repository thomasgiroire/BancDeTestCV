"""Contrôleur métier unifié pour l'insertion, le retrait et le repos des cartes."""

from __future__ import annotations

from dataclasses import dataclass
import os
import time
from typing import Any, Callable, Optional

from banc_test.config import CalibrationStore, SlotCalibration
from banc_test.hardware.reader import SmartCardReader
from banc_test.hardware.servo import (
    MAX_SAFE_ANGLE,
    MIN_SAFE_ANGLE,
    REST_ANGLE,
    ServoDriver,
    clamp_safe_angle,
)


@dataclass(frozen=True)
class ActionResult:
    """Résultat structuré d'une opération métier sur le banc."""

    action: str                              # "insert" | "remove" | "rest" | "tear" | "partial" | "glitch" | "ensure"
    ok: bool                                 # Succès (vérifié PC/SC ou mouvement exécuté si reader_checked=False)
    target_angle: int                        # Angle nominal issu de calibration.json
    used_angle: int                          # Angle effectivement utilisé (après éventuel retry/extra_deg)
    extra_deg: int                           # Degrés ajoutés/retranchés (0 si nominal)
    readable: Optional[bool]                 # État final de la carte (None si reader_checked=False)
    atr: str = ""                            # ATR lu si lisible et reader_checked=True
    attempts: int = 1                        # Nombre d'essais effectués
    reader_checked: bool = True              # False en mode banc de test (--no-reader)
    duration_ms: int = 0                     # Durée mesurée de l'opération (ms)
    theoretical_state: str = "UNKNOWN"       # État théorique mémorisé côté UNO R3
    estimated_cutoff_ms: Optional[int] = None  # Délai estimé jusqu'à coupure/contact (issu de calibration.json)
    armed: bool = False                      # True si un arrachage différé est armé (non-bloquant)
    delay_ms: int = 0                        # Délai programmé avant arrachage (ms)
    hold_ms: int = 0                         # Durée de retrait maintenu sur glitch (ms)
    skipped: bool = False                    # True si `ensure_state` a constaté que l'état était déjà atteint


class BenchController:
    """Façade métier réutilisable par les CLI, les tests d'endurance et les tests logiciels."""

    def __init__(
        self,
        slot: int = 1,
        port: Optional[str] = None,
        calibration_path: Optional[os.PathLike[str] | str] = None,
        servo: Optional[ServoDriver] = None,
        reader: Optional[SmartCardReader] = None,
        store: Optional[CalibrationStore] = None,
        use_reader: bool = True,
    ) -> None:
        self.slot = slot
        self.use_reader = use_reader
        self.store = store or CalibrationStore(calibration_path)
        self.servo = servo or ServoDriver(port=port)
        self.reader: Optional[SmartCardReader] = (
            (reader or SmartCardReader(slot=slot)) if use_reader else None
        )
        self._owns_servo = servo is None

    def open(self) -> "BenchController":
        self.servo.open()
        return self

    def close(self) -> None:
        if self._owns_servo:
            self.servo.close()

    def __enter__(self) -> "BenchController":
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def load_calibration(self) -> SlotCalibration:
        return self.store.load_slot(self.slot)

    def _direction_sign(self, cal: SlotCalibration) -> int:
        return 1 if cal.effective_insert_angle >= cal.effective_remove_angle else -1

    def _move_to_rest(self, rest_angle: int = REST_ANGLE) -> int:
        safe_rest = clamp_safe_angle(rest_angle)
        if safe_rest == REST_ANGLE:
            return self.servo.rest()
        return self.servo.set_angle(safe_rest)

    def _resolve_rest_angle(self, cal: Optional[SlotCalibration] = None) -> int:
        if cal is not None:
            return clamp_safe_angle(cal.effective_rest_angle)
        try:
            loaded = self.load_calibration()
            return clamp_safe_angle(loaded.effective_rest_angle)
        except (FileNotFoundError, KeyError, ValueError):
            return REST_ANGLE

    def _try_set_card_state(self, state: str) -> str:
        setter = getattr(self.servo, "set_card_state", None)
        if callable(setter):
            try:
                return str(setter(state))
            except Exception:
                return state
        return state

    def insert_card(
        self,
        max_retry_deg: int = 3,
        settle: float = 0.6,
        rest_settle: float = 0.35,
        return_to_rest: bool = True,
        angle_override: Optional[int] = None,
        extra_deg: int = 0,
        on_retry: Optional[Callable[[int, int], None]] = None,
    ) -> ActionResult:
        """Insère la carte.

        - Avec `use_reader=True` (calibration / autonome) : retry dynamique `+1°..+max_retry_deg`
          guidé par PC/SC et vérification du maintien après retour au repos (`90°`).
        - Avec `use_reader=False` (mode banc de test `--no-reader`) : ne touche jamais à PC/SC,
          pousse à `base_angle + sign * extra_deg` puis revient au repos (`90°`). L'automate de
          test vérifie lui-même l'état du lecteur et peut rappeler avec `--extra-deg 1..3` si besoin.
        """
        t0 = time.monotonic()
        cal = self.load_calibration() if angle_override is None else None
        base_angle = clamp_safe_angle(
            angle_override if angle_override is not None else cal.effective_insert_angle  # type: ignore[union-attr]
        )
        rest_angle = self._resolve_rest_angle(cal)
        sign = self._direction_sign(cal) if cal is not None else 1
        est_insert_ms = cal.timings.insert_ms if (cal is not None and cal.timings is not None) else None

        if not self.use_reader or self.reader is None:
            used_angle = clamp_safe_angle(base_angle + sign * max(0, extra_deg))
            self.servo.set_angle(used_angle)
            if settle > 0:
                time.sleep(settle)
            if return_to_rest:
                self._move_to_rest(rest_angle)
                if rest_settle > 0:
                    time.sleep(rest_settle)
            th_state = self._try_set_card_state("INSERTED")
            return ActionResult(
                action="insert",
                ok=True,
                target_angle=base_angle,
                used_angle=used_angle,
                extra_deg=abs(used_angle - base_angle),
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
                theoretical_state=th_state,
                estimated_cutoff_ms=est_insert_ms,
            )

        used_angle = base_angle
        attempts = 0
        last_state = self.reader.read_state()

        for step in range(max(0, extra_deg), max(0, max_retry_deg) + 1):
            attempts += 1
            used_angle = clamp_safe_angle(base_angle + sign * step)
            if step > 0 and on_retry is not None:
                on_retry(step, used_angle)

            self.servo.set_angle(used_angle)
            if settle > 0:
                time.sleep(settle)
            push_state = self.reader.read_state()

            if push_state.readable:
                if return_to_rest:
                    self._move_to_rest(rest_angle)
                    if rest_settle > 0:
                        time.sleep(rest_settle)
                    rest_state = self.reader.read_state()
                    if rest_state.readable:
                        th_state = self._try_set_card_state("INSERTED")
                        return ActionResult(
                            action="insert",
                            ok=True,
                            target_angle=base_angle,
                            used_angle=used_angle,
                            extra_deg=abs(used_angle - base_angle),
                            readable=True,
                            atr=rest_state.atr,
                            attempts=attempts,
                            duration_ms=int(round((time.monotonic() - t0) * 1000)),
                            theoretical_state=th_state,
                            estimated_cutoff_ms=est_insert_ms,
                        )
                    last_state = rest_state
                else:
                    th_state = self._try_set_card_state("INSERTED")
                    return ActionResult(
                        action="insert",
                        ok=True,
                        target_angle=base_angle,
                        used_angle=used_angle,
                        extra_deg=abs(used_angle - base_angle),
                        readable=True,
                        atr=push_state.atr,
                        attempts=attempts,
                        duration_ms=int(round((time.monotonic() - t0) * 1000)),
                        theoretical_state=th_state,
                        estimated_cutoff_ms=est_insert_ms,
                    )
            else:
                last_state = push_state

            # Si on a déjà atteint la borne physique, inutile de boucler davantage
            if used_angle in (MIN_SAFE_ANGLE, MAX_SAFE_ANGLE) and step > 0:
                break

        if return_to_rest:
            self._move_to_rest(rest_angle)

        return ActionResult(
            action="insert",
            ok=False,
            target_angle=base_angle,
            used_angle=used_angle,
            extra_deg=abs(used_angle - base_angle),
            readable=last_state.readable,
            atr=last_state.atr,
            attempts=attempts,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
            theoretical_state="UNKNOWN",
            estimated_cutoff_ms=est_insert_ms,
        )

    def remove_card(
        self,
        max_retry_deg: int = 2,
        settle: float = 0.45,
        angle_override: Optional[int] = None,
        extra_deg: int = 0,
        on_retry: Optional[Callable[[int, int], None]] = None,
    ) -> ActionResult:
        """Retire la carte (avec vérification PC/SC si `use_reader=True`, ou pur pilotage servo sinon)."""
        t0 = time.monotonic()
        cal = self.load_calibration() if angle_override is None else None
        base_angle = clamp_safe_angle(
            angle_override if angle_override is not None else cal.effective_remove_angle  # type: ignore[union-attr]
        )
        sign = self._direction_sign(cal) if cal is not None else 1
        est_remove_ms = cal.timings.remove_normal_ms if (cal is not None and cal.timings is not None) else None

        if not self.use_reader or self.reader is None:
            used_angle = clamp_safe_angle(base_angle - sign * max(0, extra_deg))
            self.servo.set_angle(used_angle)
            if settle > 0:
                time.sleep(settle)
            th_state = self._try_set_card_state("REMOVED")
            return ActionResult(
                action="remove",
                ok=True,
                target_angle=base_angle,
                used_angle=used_angle,
                extra_deg=abs(used_angle - base_angle),
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
                theoretical_state=th_state,
                estimated_cutoff_ms=est_remove_ms,
            )

        used_angle = base_angle
        attempts = 0
        last_state = self.reader.read_state()

        for step in range(max(0, extra_deg), max(0, max_retry_deg) + 1):
            attempts += 1
            used_angle = clamp_safe_angle(base_angle - sign * step)
            if step > 0 and on_retry is not None:
                on_retry(step, used_angle)

            self.servo.set_angle(used_angle)
            if settle > 0:
                time.sleep(settle)
            last_state = self.reader.read_state()
            if not last_state.readable:
                th_state = self._try_set_card_state("REMOVED")
                return ActionResult(
                    action="remove",
                    ok=True,
                    target_angle=base_angle,
                    used_angle=used_angle,
                    extra_deg=abs(used_angle - base_angle),
                    readable=False,
                    atr="",
                    attempts=attempts,
                    duration_ms=int(round((time.monotonic() - t0) * 1000)),
                    theoretical_state=th_state,
                    estimated_cutoff_ms=est_remove_ms,
                )

            if used_angle in (MIN_SAFE_ANGLE, MAX_SAFE_ANGLE) and step > 0:
                break

        return ActionResult(
            action="remove",
            ok=False,
            target_angle=base_angle,
            used_angle=used_angle,
            extra_deg=abs(used_angle - base_angle),
            readable=last_state.readable,
            atr=last_state.atr,
            attempts=attempts,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
            theoretical_state="UNKNOWN",
            estimated_cutoff_ms=est_remove_ms,
        )

    def tear_card(
        self,
        delay_ms: int = 0,
        extra_deg: int = 0,
        wait: bool = True,
        settle: float = 0.0,
        angle_override: Optional[int] = None,
    ) -> ActionResult:
        """Arrachage rapide (`step_ms=0`) avec temporisation optionnelle embarquée côté UNO R3."""
        t0 = time.monotonic()
        cal = self.load_calibration() if angle_override is None else None
        base_angle = clamp_safe_angle(
            angle_override if angle_override is not None else cal.effective_remove_angle  # type: ignore[union-attr]
        )
        sign = self._direction_sign(cal) if cal is not None else 1
        used_angle = clamp_safe_angle(base_angle - sign * max(0, extra_deg))
        fast_ms = cal.timings.remove_fast_ms if (cal is not None and cal.timings is not None) else None
        est_cutoff = (int(delay_ms) + fast_ms) if fast_ms is not None else None

        info = self.servo.tear(used_angle, delay_ms=delay_ms, wait=wait)
        armed = bool(info.get("armed", False))

        if armed or not self.use_reader or self.reader is None:
            if settle > 0 and not armed:
                time.sleep(settle)
            return ActionResult(
                action="tear",
                ok=True,
                target_angle=base_angle,
                used_angle=used_angle,
                extra_deg=abs(used_angle - base_angle),
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
                theoretical_state="INSERTED" if armed else "REMOVED",
                estimated_cutoff_ms=est_cutoff,
                armed=armed,
                delay_ms=int(delay_ms),
            )

        if settle > 0:
            time.sleep(settle)
        state = self.reader.read_state()
        return ActionResult(
            action="tear",
            ok=not state.readable,
            target_angle=base_angle,
            used_angle=used_angle,
            extra_deg=abs(used_angle - base_angle),
            readable=state.readable,
            atr=state.atr,
            attempts=1,
            reader_checked=True,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
            theoretical_state="REMOVED" if not state.readable else "UNKNOWN",
            estimated_cutoff_ms=est_cutoff,
            armed=False,
            delay_ms=int(delay_ms),
        )

    def partial_insert(
        self,
        offset_deg: int = 3,
        settle: float = 0.35,
    ) -> ActionResult:
        """Positionne la carte en insertion partielle juste avant le seuil de contact (`insert_angle - offset`)."""
        t0 = time.monotonic()
        cal = self.load_calibration()
        sign = self._direction_sign(cal)
        threshold = cal.insert_angle if cal.insert_angle is not None else cal.effective_insert_angle
        target_angle = clamp_safe_angle(threshold - sign * max(1, int(offset_deg)))

        self.servo.set_angle(target_angle)
        if settle > 0:
            time.sleep(settle)
        th_state = self._try_set_card_state("PARTIAL")

        if not self.use_reader or self.reader is None:
            return ActionResult(
                action="partial",
                ok=True,
                target_angle=threshold,
                used_angle=target_angle,
                extra_deg=abs(target_angle - threshold),
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
                theoretical_state=th_state,
            )

        state = self.reader.read_state()
        return ActionResult(
            action="partial",
            ok=not state.readable,
            target_angle=threshold,
            used_angle=target_angle,
            extra_deg=abs(target_angle - threshold),
            readable=state.readable,
            atr=state.atr,
            attempts=1,
            reader_checked=True,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
            theoretical_state=th_state,
        )

    def glitch_card(
        self,
        hold_ms: int = 250,
        extra_deg: int = 0,
        settle: float = 0.25,
    ) -> ActionResult:
        """Micro-coupure (scénario useless box) : arrachage rapide, maintien `hold_ms`, puis réinsertion."""
        t0 = time.monotonic()
        cal = self.load_calibration()
        sign = self._direction_sign(cal)
        out_angle = clamp_safe_angle(cal.effective_remove_angle - sign * max(0, extra_deg))
        in_angle = clamp_safe_angle(cal.effective_insert_angle)
        rest_angle = clamp_safe_angle(cal.effective_rest_angle)

        self.servo.glitch(out_angle=out_angle, hold_ms=hold_ms, in_angle=in_angle, rest_angle=rest_angle)

        if not self.use_reader or self.reader is None:
            return ActionResult(
                action="glitch",
                ok=True,
                target_angle=out_angle,
                used_angle=in_angle,
                extra_deg=max(0, extra_deg),
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
                theoretical_state="INSERTED",
                hold_ms=int(hold_ms),
            )

        if settle > 0:
            time.sleep(settle)
        state = self.reader.read_state()
        return ActionResult(
            action="glitch",
            ok=state.readable,
            target_angle=out_angle,
            used_angle=in_angle,
            extra_deg=max(0, extra_deg),
            readable=state.readable,
            atr=state.atr,
            attempts=1,
            reader_checked=True,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
            theoretical_state="INSERTED" if state.readable else "UNKNOWN",
            hold_ms=int(hold_ms),
        )

    def abort(self) -> bool:
        """Annule un arrachage programmé (`tear` différé) en attente sur l'UNO R3."""
        return self.servo.abort()

    def get_theoretical_state(self) -> dict[str, Any]:
        """Interroge l'UNO R3 pour obtenir l'état théorique de la carte sans toucher à PC/SC."""
        return self.servo.state()

    def reset_theoretical_state(self) -> str:
        """Réinitialise l'état théorique de la carte à UNKNOWN sur l'UNO R3 (RAM + EEPROM)."""
        return self.servo.reset_card_state()

    def ensure_state(
        self,
        target: str,
        *,
        force: bool = False,
        extra_deg: int = 0,
    ) -> ActionResult:
        """Garantit que le banc est dans l'état théorique demandé (`INSERTED`, `REMOVED`, `PARTIAL`)."""
        desired = target.strip().upper()
        if desired not in ("INSERTED", "REMOVED", "PARTIAL"):
            raise ValueError(f"État cible invalide '{target}'. Attendus : INSERTED, REMOVED, PARTIAL.")

        if not force:
            current = str(self.get_theoretical_state().get("card", "UNKNOWN")).upper()
            if current == desired:
                return ActionResult(
                    action="ensure",
                    ok=True,
                    target_angle=REST_ANGLE,
                    used_angle=REST_ANGLE,
                    extra_deg=0,
                    readable=None,
                    atr="",
                    attempts=0,
                    reader_checked=False,
                    duration_ms=0,
                    theoretical_state=current,
                    skipped=True,
                )

        if desired == "INSERTED":
            return self.insert_card(extra_deg=extra_deg)
        if desired == "REMOVED":
            return self.remove_card(extra_deg=extra_deg)
        return self.partial_insert()

    def rest(self, settle: float = 0.35) -> ActionResult:
        """Place le servomoteur en position repos calibrée (90° par défaut) et lit l'état courant si `use_reader=True`."""
        t0 = time.monotonic()
        rest_angle = self._resolve_rest_angle()
        self._move_to_rest(rest_angle)
        if settle > 0:
            time.sleep(settle)
        if not self.use_reader or self.reader is None:
            return ActionResult(
                action="rest",
                ok=True,
                target_angle=rest_angle,
                used_angle=rest_angle,
                extra_deg=0,
                readable=None,
                atr="",
                attempts=1,
                reader_checked=False,
                duration_ms=int(round((time.monotonic() - t0) * 1000)),
            )
        state = self.reader.read_state()
        return ActionResult(
            action="rest",
            ok=True,
            target_angle=rest_angle,
            used_angle=rest_angle,
            extra_deg=0,
            readable=state.readable,
            atr=state.atr,
            attempts=1,
            reader_checked=True,
            duration_ms=int(round((time.monotonic() - t0) * 1000)),
        )
