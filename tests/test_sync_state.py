"""Tests de la resynchronisation état réel (PC/SC) / état théorique (UNO R3) : `sync_state`, `banc-cv sync`, session NDJSON."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from banc_test import cli
from banc_test.bench import BenchController
from banc_test.config import CalibrationStore, SlotCalibration
from banc_test.hardware import reader as reader_mod
from banc_test.hardware.reader import ReaderNotFoundError, ReaderStatusError, SmartCardReader
from banc_test.hardware.servo import ServoError
from banc_test.session import run_session


class _Servo:
    def set_rest_angle(self, angle: int) -> bool:
        return True

    """Double minimal de l'UNO R3 : état théorique + journal des écritures (aucun mouvement)."""

    def __init__(
        self,
        card: str = "UNKNOWN",
        port: str = "/dev/cu.fake",
        fail_set_state: bool = False,
        forget_set_state: bool = False,
        pending: bool = False,
    ) -> None:
        self.port = port
        self.card = card
        self.fail_set_state = fail_set_state
        self.forget_set_state = forget_set_state  # firmware ancien : SET_STATE accepté mais sans effet
        self.pending = pending
        self.opened = 0
        self.writes: list[str] = []
        self.moves: list[int] = []

    def open(self) -> "_Servo":
        self.opened += 1
        return self

    def close(self) -> None:
        return None

    def __enter__(self) -> "_Servo":
        return self.open()

    def __exit__(self, *args: object) -> None:
        return None

    def state(self) -> dict:
        return {"card": self.card, "angle": 90, "attached": False, "pending": self.pending, "uptime_ms": 1}

    def set_card_state(self, state: str, *, strict: bool = False) -> str:
        if self.fail_set_state:
            raise ServoError("Erreur firmware sur SET_STATE -> ERR:COMMANDE_INCONNUE")
        if not self.forget_set_state:
            self.card = state.upper()
        self.writes.append(state.upper())
        return state.upper()

    def set_angle(self, angle: int) -> int:  # ne doit jamais être appelé par sync
        self.moves.append(angle)
        return angle


class _Reader:
    """Double de SmartCardReader : `presents` = suite de réponses successives de la lecture stricte."""

    def __init__(self, *presents: bool, slot: int = 1) -> None:
        self.presents = list(presents) or [False]
        self.name = f"SMARTCARD READER ({slot})"
        self.strict_calls = 0
        self.resolved_strict = False

    def resolve(self, *, allow_positional_fallback: bool = True) -> str:
        self.resolved_strict = not allow_positional_fallback
        return self.name

    def is_card_present_strict(self) -> bool:
        self.strict_calls += 1
        return self.presents.pop(0) if len(self.presents) > 1 else self.presents[0]


def _bench(card: str, present: bool, **servo_kw: object) -> tuple[BenchController, _Servo, _Reader]:
    servo = _Servo(card=card, **servo_kw)  # type: ignore[arg-type]
    rd = _Reader(present)
    bench = BenchController(slot=1, servo=servo, reader=rd, use_reader=True)  # type: ignore[arg-type]
    return bench, servo, rd


class SyncStateTests(unittest.TestCase):
    def test_in_sync_inserted_does_nothing(self) -> None:
        bench, servo, _ = _bench("INSERTED", present=True)
        res = bench.sync_state(settle_s=0)
        self.assertTrue(res.ok)
        self.assertTrue(res.in_sync)
        self.assertFalse(res.changed)
        self.assertEqual(res.real_state, "INSERTED")
        self.assertEqual(servo.writes, [])

    def test_in_sync_removed_does_nothing(self) -> None:
        bench, servo, _ = _bench("REMOVED", present=False)
        res = bench.sync_state(settle_s=0)
        self.assertTrue(res.in_sync)
        self.assertEqual(servo.writes, [])

    def test_partial_with_empty_slot_is_consistent(self) -> None:
        bench, servo, _ = _bench("PARTIAL", present=False)
        res = bench.sync_state(settle_s=0)
        self.assertTrue(res.in_sync)
        self.assertEqual(res.theoretical_state, "PARTIAL")
        self.assertEqual(servo.writes, [])

    def test_card_present_but_uno_says_removed_is_rewritten_without_moving(self) -> None:
        bench, servo, _ = _bench("REMOVED", present=True)
        res = bench.sync_state(settle_s=0)
        self.assertTrue(res.ok)
        self.assertFalse(res.in_sync)
        self.assertTrue(res.changed)
        self.assertEqual((res.previous_state, res.theoretical_state), ("REMOVED", "INSERTED"))
        self.assertEqual(servo.writes, ["INSERTED"])
        self.assertEqual(servo.moves, [])

    def test_slot_empty_but_uno_says_inserted_is_rewritten(self) -> None:
        bench, servo, _ = _bench("INSERTED", present=False)
        res = bench.sync_state(settle_s=0)
        self.assertTrue(res.changed)
        self.assertEqual(res.theoretical_state, "REMOVED")
        self.assertEqual(servo.writes, ["REMOVED"])

    def test_unknown_state_is_resolved_from_reader(self) -> None:
        bench, _, _ = _bench("UNKNOWN", present=True)
        self.assertEqual(bench.sync_state(settle_s=0).theoretical_state, "INSERTED")
        bench2, _, _ = _bench("UNKNOWN", present=False)
        self.assertEqual(bench2.sync_state(settle_s=0).theoretical_state, "REMOVED")

    def test_partial_with_card_present_becomes_inserted(self) -> None:
        bench, _, _ = _bench("PARTIAL", present=True)
        self.assertEqual(bench.sync_state(settle_s=0).theoretical_state, "INSERTED")

    def test_check_only_reports_without_writing(self) -> None:
        bench, servo, _ = _bench("REMOVED", present=True)
        res = bench.sync_state(check_only=True, settle_s=0)
        self.assertFalse(res.ok)
        self.assertFalse(res.in_sync)
        self.assertFalse(res.changed)
        self.assertTrue(res.check_only)
        self.assertEqual(res.theoretical_state, "REMOVED")
        self.assertEqual(servo.writes, [])

    def test_old_firmware_without_set_state_raises(self) -> None:
        bench, _, _ = _bench("REMOVED", present=True, fail_set_state=True)
        with self.assertRaises(ServoError):
            bench.sync_state(settle_s=0)

    def test_state_not_retained_by_uno_is_detected_by_readback(self) -> None:
        bench, servo, _ = _bench("REMOVED", present=True, forget_set_state=True)
        with self.assertRaises(ServoError) as ctx:
            bench.sync_state(settle_s=0)
        self.assertIn("flash-firmware", str(ctx.exception))

    def test_pending_tear_blocks_sync(self) -> None:
        bench, servo, rd = _bench("INSERTED", present=False, pending=True)
        with self.assertRaises(ServoError):
            bench.sync_state(settle_s=0)
        self.assertEqual(servo.writes, [])
        self.assertEqual(rd.strict_calls, 0)

    def test_unstable_presence_between_two_reads_refuses_to_write(self) -> None:
        servo = _Servo(card="INSERTED")
        rd = _Reader(False, True)  # vide puis présente : lecture transitoire
        bench = BenchController(slot=1, servo=servo, reader=rd, use_reader=True)  # type: ignore[arg-type]
        with patch("banc_test.bench.time.sleep"):
            with self.assertRaises(ReaderStatusError):
                bench.sync_state(settle_s=0.3)
        self.assertEqual(servo.writes, [])

    def test_two_consistent_reads_are_required_and_done(self) -> None:
        servo = _Servo(card="REMOVED")
        rd = _Reader(True, True)
        bench = BenchController(slot=1, servo=servo, reader=rd, use_reader=True)  # type: ignore[arg-type]
        with patch("banc_test.bench.time.sleep") as slept:
            res = bench.sync_state(settle_s=0.3)
        self.assertEqual(rd.strict_calls, 2)
        slept.assert_called_once_with(0.3)
        self.assertTrue(res.changed)

    def test_pcsc_error_propagates_and_never_means_empty_slot(self) -> None:
        servo = _Servo(card="INSERTED")

        class _Broken(_Reader):
            def is_card_present_strict(self) -> bool:
                raise ReaderStatusError("SCardGetStatusChange a échoué (code 1)")

        bench = BenchController(slot=1, servo=servo, reader=_Broken(), use_reader=True)  # type: ignore[arg-type]
        with self.assertRaises(ReaderStatusError):
            bench.sync_state(settle_s=0)
        self.assertEqual(servo.writes, [])


class StrictReaderTests(unittest.TestCase):
    def test_strict_presence_raises_when_scard_unavailable(self) -> None:
        r = SmartCardReader(slot=1)
        with patch.object(reader_mod, "list_all_readers", return_value=["Doctolib SR(1)", "Doctolib SR(2)"]), patch.object(
            reader_mod, "_HAS_SCARD", False
        ):
            with self.assertRaises(ReaderStatusError):
                r.is_card_present_strict()

    def test_strict_presence_raises_on_pcsc_error(self) -> None:
        r = SmartCardReader(slot=1)
        with patch.object(reader_mod, "list_all_readers", return_value=["Doctolib SR(1)"]), patch.object(
            reader_mod, "_HAS_SCARD", True
        ), patch.object(reader_mod, "SCardEstablishContext", create=True, return_value=(0, "ctx")), patch.object(
            reader_mod, "SCardGetStatusChange", create=True, return_value=(0x80100003, [])
        ), patch.object(reader_mod, "SCardReleaseContext", create=True):
            with self.assertRaises(ReaderStatusError):
                r.is_card_present_strict()

    def test_strict_presence_reads_present_flag(self) -> None:
        r = SmartCardReader(slot=2)
        state = (("Doctolib SR(2)", reader_mod.SCARD_STATE_PRESENT, [0x3B]),) if reader_mod._HAS_SCARD else None
        if state is None:
            self.skipTest("smartcard.scard indisponible")
        with patch.object(reader_mod, "list_all_readers", return_value=["Doctolib SR(1)", "Doctolib SR(2)"]), patch.object(
            reader_mod, "SCardEstablishContext", return_value=(0, "ctx")
        ), patch.object(reader_mod, "SCardGetStatusChange", return_value=(0, [(state[0][0], state[0][1], state[0][2])])), patch.object(
            reader_mod, "SCardReleaseContext"
        ):
            self.assertTrue(r.is_card_present_strict())

    def test_strict_resolution_has_no_positional_fallback(self) -> None:
        r = SmartCardReader(slot=2)
        # Deux lecteurs sans "(2)" ni index de fin : le repli par position choisirait le 2e, le mode strict doit refuser.
        with patch.dict("os.environ", {}, clear=False), patch.object(
            reader_mod, "list_all_readers", return_value=["Lecteur Alpha", "Lecteur Beta"]
        ):
            with self.assertRaises(ReaderNotFoundError):
                r.resolve(allow_positional_fallback=False)
            self.assertEqual(SmartCardReader(slot=2).resolve(), "Lecteur Beta")  # repli historique inchangé


class SyncCliAndSessionTests(unittest.TestCase):
    def _run_cli(self, argv: list[str], servo: _Servo, rd: _Reader) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with patch("banc_test.bench.ServoDriver", return_value=servo), patch(
            "banc_test.cli.SmartCardReader", return_value=rd
        ), patch("banc_test.bench.time.sleep"), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _json(self, out: str) -> dict:
        return json.loads(out.strip().splitlines()[-1])

    def test_cli_sync_machine_mode_still_reads_pcsc_and_fixes_state(self) -> None:
        servo = _Servo(card="REMOVED")
        rd = _Reader(True)
        code, out, _ = self._run_cli(["sync", "--machine"], servo, rd)
        payload = self._json(out)
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "sync")
        self.assertEqual(payload["real_state"], "INSERTED")
        self.assertEqual(payload["previous_state"], "REMOVED")
        self.assertEqual(payload["theoretical_state"], "INSERTED")
        self.assertTrue(payload["changed"])
        self.assertTrue(rd.resolved_strict)
        self.assertEqual(servo.moves, [])

    def test_cli_sync_text_mode(self) -> None:
        code, out, _ = self._run_cli(["sync", "--no-color"], _Servo(card="REMOVED"), _Reader(True))
        self.assertEqual(code, 0)
        self.assertIn("Resynchronisé", out)
        code2, out2, _ = self._run_cli(["sync", "--no-color"], _Servo(card="INSERTED"), _Reader(True))
        self.assertEqual(code2, 0)
        self.assertIn("Synchronisé", out2)

    def test_cli_sync_check_exits_1_when_out_of_sync(self) -> None:
        servo = _Servo(card="INSERTED")
        code, out, _ = self._run_cli(["sync", "--machine", "--check"], servo, _Reader(False))
        payload = self._json(out)
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["in_sync"])
        self.assertNotIn("error", payload)
        self.assertEqual(servo.writes, [])

    def test_cli_sync_check_exits_0_when_in_sync(self) -> None:
        code, out, _ = self._run_cli(["sync", "--machine", "--check"], _Servo(card="INSERTED"), _Reader(True))
        self.assertEqual(code, 0)
        self.assertTrue(self._json(out)["in_sync"])

    def test_cli_sync_reports_hardware_error_for_old_firmware(self) -> None:
        servo = _Servo(card="REMOVED", fail_set_state=True)
        code, out, _ = self._run_cli(["sync", "--machine"], servo, _Reader(True))
        payload = self._json(out)
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_type"], "ServoError")

    def test_cli_sync_reader_not_found_exits_2_before_opening_servo(self) -> None:
        class _Missing(_Reader):
            def resolve(self, *, allow_positional_fallback: bool = True) -> str:
                raise ReaderNotFoundError("Lecteur PC/SC pour la fente 1 introuvable. Détectés : []")

        servo = _Servo(card="INSERTED")
        code, out, _ = self._run_cli(["sync", "--machine"], servo, _Missing())
        payload = self._json(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["error_type"], "ReaderNotFoundError")
        self.assertEqual(servo.opened, 0)  # aucun reset DTR inutile

    def test_cli_sync_pcsc_failure_exits_2_and_writes_nothing(self) -> None:
        class _Broken(_Reader):
            def is_card_present_strict(self) -> bool:
                raise ReaderStatusError("service PC/SC arrêté")

        servo = _Servo(card="INSERTED")
        code, out, _ = self._run_cli(["sync", "--machine"], servo, _Broken())
        self.assertEqual(code, 2)
        self.assertEqual(self._json(out)["error_type"], "ReaderStatusError")
        self.assertEqual(servo.writes, [])

    def test_session_sync_command(self) -> None:
        servo = _Servo(card="REMOVED")
        requests = (
            '{"id":"a","cmd":"sync","check":true}\n'
            '{"id":"b","cmd":"sync"}\n'
            '{"id":"c","cmd":"sync"}\n'
            '{"cmd":"quit"}\n'
        )
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            cal = Path(tmp) / "calibration.json"
            CalibrationStore(cal).save_slot(
                1,
                SlotCalibration(
                    reader="SMARTCARD READER (1)",
                    insert_angle=94,
                    remove_angle=84,
                    safe_insert_angle=97,
                    safe_remove_angle=63,
                    margin_in=3,
                    margin_out=21,
                    verified=True,
                    verify_cycles=10,
                ),
            )
            with patch("banc_test.bench.SmartCardReader", return_value=_Reader(True)), patch("banc_test.bench.time.sleep"):
                run_session(servo=servo, calibration_path=str(cal), in_stream=io.StringIO(requests), out_stream=out)
        lines = [json.loads(l) for l in out.getvalue().strip().splitlines()]
        by_id = {l.get("id"): l for l in lines if "id" in l}
        self.assertFalse(by_id["a"]["ok"])           # diagnostic : désynchro détectée, rien écrit
        self.assertFalse(by_id["a"]["changed"])
        self.assertTrue(by_id["b"]["ok"])            # correction
        self.assertTrue(by_id["b"]["changed"])
        self.assertEqual(by_id["b"]["theoretical_state"], "INSERTED")
        self.assertTrue(by_id["c"]["in_sync"])       # déjà aligné
        self.assertEqual(servo.writes, ["INSERTED"])


if __name__ == "__main__":
    unittest.main()
