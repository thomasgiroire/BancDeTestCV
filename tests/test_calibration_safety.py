"""Calibration : un échec n'écrase jamais une calibration existante, sauvegarde .bak, contrôle du couplage retrait/insertion."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from banc_test import calibration_runner as cr
from banc_test.calibration_runner import (
    SlotInfo,
    argv_with_slot,
    ask_after_wrong_card,
    ask_slot,
    calibration_save_decision,
    check_coupling,
    detect_moved_card,
)
from banc_test.config import CalibrationStore, SlotCalibration
from banc_test.hardware.reader import CardState


def cal(verified: bool = True, **kw) -> SlotCalibration:
    base = dict(reader="x", insert_angle=101, remove_angle=92, safe_insert_angle=105, safe_remove_angle=71,
                margin_in=4, margin_out=21, verified=verified, verify_cycles=10)
    base.update(kw)
    return SlotCalibration(**base)


EMPTY = cal(verified=False, insert_angle=None, remove_angle=None, safe_insert_angle=None, safe_remove_angle=None)


class SaveDecisionTests(unittest.TestCase):
    def test_a_verified_result_is_always_saved(self) -> None:
        for previous in (None, cal(True), cal(False), EMPTY):
            self.assertEqual(calibration_save_decision(previous, True), (True, ""))

    def test_a_failure_never_replaces_a_verified_calibration(self) -> None:
        save, msg = calibration_save_decision(cal(True), False)
        self.assertFalse(save)
        self.assertIn("NON enregistrée", msg)
        self.assertIn("vérifiée", msg)

    def test_a_failure_never_replaces_a_partial_calibration_either(self) -> None:
        partial = cal(False, insert_angle=None, safe_insert_angle=None)  # retrait trouvé, insertion non
        save, msg = calibration_save_decision(partial, False)
        self.assertFalse(save)
        self.assertIn("existante", msg)

    def test_a_failure_is_saved_only_when_the_slot_has_no_data(self) -> None:
        self.assertEqual(calibration_save_decision(None, False), (True, ""))
        self.assertEqual(calibration_save_decision(EMPTY, False), (True, ""))


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = CalibrationStore(Path(self.tmp.name) / "calibration.json")

    def test_no_backup_on_the_first_save(self) -> None:
        self.store.save_slot(1, cal())
        self.assertFalse(self.store.backup_path.exists())

    def test_the_previous_version_is_kept_before_each_write(self) -> None:
        self.store.save_slot(1, cal(insert_angle=101))
        self.store.save_slot(1, cal(insert_angle=99))
        old = json.loads(self.store.backup_path.read_text(encoding="utf-8"))
        new = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(old["slot_1"]["insert_angle"], 101)
        self.assertEqual(new["slot_1"]["insert_angle"], 99)
        self.assertTrue(self.store.backup_path.name.endswith("calibration.json.bak"))

    def test_other_slots_survive_and_are_in_the_backup(self) -> None:
        self.store.save_slot(1, cal())
        self.store.save_slot(2, cal(insert_angle=88))
        self.assertIn("slot_1", json.loads(self.store.backup_path.read_text(encoding="utf-8")))
        self.assertIn("slot_1", json.loads(self.store.path.read_text(encoding="utf-8")))

    def test_a_backup_failure_never_prevents_saving(self) -> None:
        self.store.save_slot(1, cal(insert_angle=101))
        with patch("banc_test.config.shutil.copy2", side_effect=OSError("disque plein")):
            self.store.save_slot(1, cal(insert_angle=99))
        self.assertEqual(json.loads(self.store.path.read_text(encoding="utf-8"))["slot_1"]["insert_angle"], 99)

    def test_backup_returns_false_when_there_is_nothing_to_back_up(self) -> None:
        self.assertFalse(self.store.backup())


class DetectMovedCardTests(unittest.TestCase):
    def test_the_card_that_left_during_the_retraction_is_found(self) -> None:
        self.assertEqual(detect_moved_card({1: True, 2: True}, {1: False, 2: True}, current_slot=2), 1)

    def test_nothing_moved(self) -> None:
        self.assertIsNone(detect_moved_card({1: True, 2: True}, {1: True, 2: True}, current_slot=2))

    def test_the_current_slot_is_ignored(self) -> None:
        self.assertIsNone(detect_moved_card({1: True, 2: True}, {1: True, 2: False}, current_slot=2))

    def test_unknown_states_are_ignored(self) -> None:
        self.assertIsNone(detect_moved_card({1: None, 2: True}, {1: False, 2: True}, current_slot=2))
        self.assertIsNone(detect_moved_card({1: True, 2: True}, {1: None, 2: True}, current_slot=2))

    def test_a_card_absent_before_is_not_reported(self) -> None:
        self.assertIsNone(detect_moved_card({1: False, 2: True}, {1: False, 2: True}, current_slot=2))


class ArgvTests(unittest.TestCase):
    def test_slot_is_replaced_or_added(self) -> None:
        self.assertEqual(argv_with_slot(["--slot", "2"], 1), ["--slot", "1"])
        self.assertEqual(argv_with_slot(["--slot=2", "--settle", "0.7"], 1), ["--settle", "0.7", "--slot", "1"])
        self.assertEqual(argv_with_slot([], 2), ["--slot", "2"])
        self.assertEqual(argv_with_slot(["--verify-cycles", "5", "--slot", "1", "--step", "2"], 2),
                         ["--verify-cycles", "5", "--step", "2", "--slot", "2"])


class AskAfterWrongCardTests(unittest.TestCase):
    def ask(self, answers, other_slot=1, **kw):
        it = iter(answers)
        out = io.StringIO()
        with redirect_stdout(out):
            res = ask_after_wrong_card(2, other_slot, "Doctolib SR(2)", "Doctolib SR(1)", input_fn=lambda p: next(it), **kw)
        return res, out.getvalue()

    def test_three_choices(self) -> None:
        self.assertEqual(self.ask(["a"])[0], "other")
        self.assertEqual(self.ask(["b"])[0], "retry")
        self.assertEqual(self.ask(["q"])[0], "quit")
        self.assertEqual(self.ask(["  A "])[0], "other")

    def test_invalid_answers_are_repeated(self) -> None:
        res, out = self.ask(["", "9", "x", "b"])
        self.assertEqual(res, "retry")
        self.assertEqual(out.count("Réponse invalide"), 3)

    def test_the_slot_number_is_accepted_too(self) -> None:
        """Capture d'écran : l'utilisateur a tapé « 1 » (la fente) au lieu de « a »."""
        self.assertEqual(self.ask(["1"])[0], "other")  # autre fente = 1
        self.assertEqual(self.ask(["2"])[0], "retry")  # fente courante = 2
        res, out = self.ask(["1", "q"], other_slot=None)  # pas d'autre fente : « 1 » est refusé, puis on quitte
        self.assertEqual(res, "quit")
        self.assertIn("Réponse invalide", out)

    def test_without_another_slot_only_retry_and_quit_exist(self) -> None:
        res, out = self.ask(["a", "q"], other_slot=None)
        self.assertEqual(res, "quit")  # « a » n'existe pas
        self.assertNotIn("a) Calibrer", out)
        self.assertIn("Réponse invalide", out)

    def test_the_moved_card_is_named_only_when_it_was_seen_moving(self) -> None:
        _, moved = self.ask(["q"], moved=True)
        _, not_moved = self.ask(["q"], moved=False)
        self.assertIn("la carte qui a bougé", moved)
        self.assertNotIn("la carte qui a bougé", not_moved)

    def test_eof_means_quit(self) -> None:
        def eof(prompt):
            raise EOFError

        with redirect_stdout(io.StringIO()):
            self.assertEqual(ask_after_wrong_card(2, 1, "B", "A", input_fn=eof), "quit")

    def test_the_slot_menu_warns_when_both_cards_are_inserted(self) -> None:
        both = [SlotInfo(1, "Doctolib SR(1)", True, True, True), SlotInfo(2, "Doctolib SR(2)", True, True, True)]
        out = io.StringIO()
        with redirect_stdout(out):
            ask_slot(both, input_fn=lambda p: "1")
        self.assertIn("Deux cartes sont insérées", out.getvalue())
        self.assertIn("biellette", out.getvalue())


class FakeServo:
    def set_rest_angle(self, angle: int) -> bool:
        return True

    """Servo simulé : mémorise l'angle ; `readable_from` simule la carte entraînée par la biellette."""

    def __init__(self) -> None:
        self.angle = 95
        self.moves: list[int] = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None

    def move(self, angle: int, step_ms: int = 10):
        self.angle = angle
        self.moves.append(angle)
        return angle, 0

    def set_angle(self, angle: int) -> int:
        self.angle = angle
        return angle

    def set_card_state(self, state: str) -> str:
        return state


class FakeReader:
    """Lecteur simulé : la carte est lisible quand l'angle >= 60 (biellette sur cette carte), ou toujours (mauvaise carte)."""

    def __init__(self, servo: FakeServo, follows_servo: bool = True, never_readable: bool = False) -> None:
        self.servo, self.follows, self.never = servo, follows_servo, never_readable
        self.name = "Doctolib SR(2)"

    def read_state(self) -> CardState:
        if self.never:
            return CardState(False, "")
        readable = (self.servo.angle >= 60) if self.follows else True
        return CardState(readable, "3B AC" if readable else "")


class HysteresisReader:
    """Carte avec jeu mécanique, comme sur le vrai banc (seuils de la fente 1 : insertion 101°, retrait 89°) :
    lisible dès que l'angle atteint le seuil d'insertion, illisible dès qu'il passe sous le seuil de retrait, et
    entre les deux elle GARDE son état précédent."""

    def __init__(self, servo: FakeServo, insert: int = 101, remove: int = 89, readable: bool = True) -> None:
        self.servo, self.insert, self.remove, self.readable = servo, insert, remove, readable
        self.name = "Doctolib SR(1)"

    def read_state(self) -> CardState:
        if self.servo.angle >= self.insert:
            self.readable = True
        elif self.servo.angle <= self.remove:
            self.readable = False
        return CardState(self.readable, "3B 75" if self.readable else "")


class CouplingWithMechanicalPlayTests(unittest.TestCase):
    """Défaut constaté en 0.6.2 : revenir à l'angle de départ (97°) après le retrait ne rend pas la carte lisible
    (elle est dans la zone de jeu 89°-101°) : le contrôle signalait à tort un échec de l'insertion."""

    def setUp(self) -> None:
        p = patch.object(cr.time, "sleep")
        p.start()
        self.addCleanup(p.stop)
        # `ensure_readable_start_angle` affiche des symboles (↪, ✔) : sans capture, un stdout en cp1252 (CI Windows,
        # sortie redirigée) lève UnicodeEncodeError. On capture donc la sortie, comme les autres tests.
        out = patch.object(sys, "stdout", io.StringIO())
        out.start()
        self.addCleanup(out.stop)

    def test_the_old_behaviour_was_a_false_failure(self) -> None:
        servo = FakeServo()
        servo.angle = 97
        reader = HysteresisReader(servo)
        res = check_coupling(servo, reader, start_angle=97, min_angle=10, settle=0.0, sleep=lambda s: None)  # sans restore
        self.assertFalse(res.ok)
        self.assertEqual(res.stage, "insertion")  # faux échec : la carte était bien couplée

    def test_pushing_gently_restores_the_contact_and_passes(self) -> None:
        servo = FakeServo()
        servo.angle = 97
        reader = HysteresisReader(servo)
        restore = lambda: cr.ensure_readable_start_angle(servo, reader, start_angle=97, max_angle=170, max_probe_offset=25, settle=0.0)
        res = check_coupling(servo, reader, start_angle=97, min_angle=10, settle=0.0, restore=restore, sleep=lambda s: None)
        self.assertTrue(res.ok)
        self.assertEqual(res.restored_angle, 101)  # le contact revient au seuil d'insertion
        self.assertGreaterEqual(servo.angle, 101)  # le servo est laissé là, carte lisible

    def test_a_card_that_never_comes_back_fails_at_the_insertion(self) -> None:
        servo = FakeServo()
        servo.angle = 97
        reader = HysteresisReader(servo, insert=300)  # seuil inatteignable : jamais lisible
        restore = lambda: cr.ensure_readable_start_angle(servo, reader, start_angle=97, max_angle=170, max_probe_offset=25, settle=0.0)
        res = check_coupling(servo, reader, start_angle=97, min_angle=10, settle=0.0, restore=restore, sleep=lambda s: None)
        self.assertFalse(res.ok)
        self.assertEqual(res.stage, "insertion")

    def test_a_wrong_card_is_still_detected_with_the_restore(self) -> None:
        servo = FakeServo()
        servo.angle = 97
        always_readable = FakeReader(servo, follows_servo=False)  # la carte surveillée ne suit pas la biellette
        restore = MagicMock(return_value=97)
        res = check_coupling(servo, always_readable, start_angle=97, min_angle=10, settle=0.0, restore=restore, sleep=lambda s: None)
        self.assertEqual((res.ok, res.stage), (False, "retrait"))
        restore.assert_not_called()  # pas d'insertion à restaurer : le retrait n'a même pas fonctionné


class CheckCouplingTests(unittest.TestCase):
    def run_check(self, **reader_kw):
        servo = FakeServo()
        reader = FakeReader(servo, **reader_kw)
        retracted = MagicMock()
        res = check_coupling(servo, reader, start_angle=95, min_angle=10, settle=0.0,
                             on_retracted=retracted, sleep=lambda s: None)
        return res, servo, retracted

    def test_a_coupled_card_passes(self) -> None:
        res, servo, retracted = self.run_check()
        self.assertTrue(res.ok)
        self.assertEqual(res.stage, "ok")
        self.assertEqual(servo.moves, [10, 95])  # retrait franc puis retour à la position de départ
        retracted.assert_called_once()

    def test_a_card_that_stays_readable_when_retracted_is_the_wrong_card(self) -> None:
        res, servo, retracted = self.run_check(follows_servo=False)
        self.assertFalse(res.ok)
        self.assertEqual(res.stage, "retrait")
        self.assertEqual(servo.moves, [10, 95])  # le servo est ramené à sa position de départ
        retracted.assert_called_once()

    def test_a_card_that_does_not_come_back_readable_fails_at_the_insertion(self) -> None:
        servo = FakeServo()

        class StuckReader:
            name = "x"

            def read_state(self) -> CardState:
                return CardState(False, "")  # non lisible partout : retrait OK mais jamais de retour à lisible

        res = check_coupling(servo, StuckReader(), start_angle=95, min_angle=10, settle=0.0, sleep=lambda s: None)
        self.assertFalse(res.ok)
        self.assertEqual(res.stage, "insertion")

    def test_the_snapshot_is_taken_while_retracted(self) -> None:
        servo = FakeServo()
        seen: list[int] = []
        check_coupling(servo, FakeReader(servo), start_angle=95, min_angle=10, settle=0.0,
                       on_retracted=lambda: seen.append(servo.angle), sleep=lambda s: None)
        self.assertEqual(seen, [10])  # l'angle au moment de l'instantané : retrait franc


class TtyStdout(io.StringIO):
    def isatty(self) -> bool:
        return True


class RunCalibrationDoesNotDestroyDataTests(unittest.TestCase):
    """Rejoue l'incident : une fente déjà vérifiée, un essai qui échoue : le fichier doit rester intact."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "calibration.json"
        CalibrationStore(self.path).save_slot(2, cal(verified=True, insert_angle=102, remove_angle=90))
        self.before = self.path.read_text(encoding="utf-8")

    def run_cli(self, *, interactive: bool, follows_servo: bool, infos_sequence, ask_result=None, sweep_result=(None, 10, "")):
        servo = FakeServo()
        infos = list(infos_sequence)

        def describe(store, *a, **k):
            return infos.pop(0) if len(infos) > 1 else infos[0]

        original = cr.run_calibration_cli
        recursion = MagicMock(return_value=0)
        stdin = MagicMock()
        stdin.isatty.return_value = interactive
        out = TtyStdout() if interactive else io.StringIO()
        err = io.StringIO()
        with patch.object(cr, "find_arduino_port", return_value="/dev/test"), patch.object(
            cr, "ServoDriver", return_value=servo
        ), patch.object(cr, "SmartCardReader", side_effect=lambda slot: FakeReader(servo, follows_servo)), patch.object(
            cr, "describe_slots", side_effect=describe
        ), patch.object(cr, "wait_for_space_or_enter"), patch.object(cr, "print_mechanical_guide"), patch.object(
            cr, "jog_rest_angle", return_value=95
        ), patch.object(cr, "ensure_readable_start_angle", return_value=95), patch.object(
            cr, "find_threshold_coarse_fine", return_value=sweep_result
        ) as sweep, patch.object(cr, "ask_after_wrong_card", return_value=ask_result) as ask, patch.object(
            cr.time, "sleep"
        ), patch.object(sys, "stdin", stdin), patch.object(cr, "run_calibration_cli", recursion), redirect_stdout(out), redirect_stderr(err):
            code = original(["--slot", "2", "--calibration", str(self.path)])
        return code, out.getvalue(), sweep, ask, recursion

    @staticmethod
    def infos(card1_present: bool, card2_present: bool = True) -> list[SlotInfo]:
        return [SlotInfo(1, "Doctolib SR(1)", card1_present, True, True), SlotInfo(2, "Doctolib SR(2)", card2_present, True, True)]

    def test_wrong_card_non_interactive_nothing_is_overwritten(self) -> None:
        # la biellette est sur la carte 1 : à son retrait la carte surveillée (2) reste lisible, la carte 1 sort
        seq = [self.infos(True), self.infos(True), self.infos(False)]
        code, out, sweep, ask, _ = self.run_cli(interactive=False, follows_servo=False, infos_sequence=seq)
        self.assertEqual(code, 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before, "la calibration vérifiée a été écrasée")
        self.assertFalse(CalibrationStore(self.path).backup_path.exists())
        self.assertIn("reste LISIBLE", out)
        self.assertIn("la biellette est probablement fixée sur la carte de Doctolib SR(1)", out)
        self.assertIn("NON enregistrée", out)
        sweep.assert_not_called()  # pas de long balayage quand le couplage n'est pas établi
        ask.assert_not_called()  # pas de question hors terminal interactif

    def test_wrong_card_interactive_offers_the_other_slot(self) -> None:
        seq = [self.infos(True), self.infos(True), self.infos(False), self.infos(True)]
        code, out, sweep, ask, recursion = self.run_cli(interactive=True, follows_servo=False, infos_sequence=seq, ask_result="other")
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[:2], (2, 1))  # fente courante 2, autre fente 1
        self.assertTrue(ask.call_args.kwargs["moved"])
        recursion.assert_called_once_with(["--calibration", str(self.path), "--slot", "1"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)

    def test_wrong_card_interactive_quit_changes_nothing(self) -> None:
        seq = [self.infos(True), self.infos(True), self.infos(False), self.infos(True)]
        code, out, _, _, recursion = self.run_cli(interactive=True, follows_servo=False, infos_sequence=seq, ask_result="quit")
        self.assertEqual(code, 1)
        recursion.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)
        self.assertIn("rien n'est enregistré", out)

    def test_retry_relaunches_on_the_same_slot(self) -> None:
        seq = [self.infos(True), self.infos(True), self.infos(False), self.infos(True)]
        _, _, _, _, recursion = self.run_cli(interactive=True, follows_servo=False, infos_sequence=seq, ask_result="retry")
        recursion.assert_called_once_with(["--calibration", str(self.path), "--slot", "2"])

    def test_failed_sweep_after_a_good_coupling_still_keeps_the_verified_calibration(self) -> None:
        # couplage OK (la carte suit le servo) mais le seuil de retrait n'est pas trouvé : échec, rien d'écrasé
        seq = [self.infos(True), self.infos(True), self.infos(True)]
        code, out, sweep, _, _ = self.run_cli(interactive=False, follows_servo=True, infos_sequence=seq)
        sweep.assert_called_once()
        self.assertIn("la carte surveillée suit bien la biellette", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)
        self.assertIn("NON enregistrée", out)

    def test_a_fresh_slot_without_data_still_records_the_partial_result(self) -> None:
        path = Path(self.tmp.name) / "vide.json"
        self.path = path  # aucun slot_2 enregistré
        seq = [self.infos(True), self.infos(True), self.infos(True)]
        self.run_cli(interactive=False, follows_servo=True, infos_sequence=seq)
        saved = json.loads(path.read_text(encoding="utf-8"))["slot_2"]
        self.assertFalse(saved["verified"])  # résultat partiel enregistré (comportement inchangé pour une fente vierge)


class RunCalibrationCorrectCouplingTests(unittest.TestCase):
    """Rejoue la capture d'écran : biellette sur la bonne carte, carte avec jeu mécanique (101° / 89°).

    En 0.6.2 le contrôle revenait à 97° (zone de jeu) et déclarait à tort « ne redevient pas LISIBLE »."""

    def test_good_coupling_with_mechanical_play_is_not_reported_as_a_failure(self) -> None:
        servo = FakeServo()
        out, err = io.StringIO(), io.StringIO()
        sweep = MagicMock(return_value=(None, 10, ""))  # le balayage échoue : on ne teste que le contrôle
        infos = [SlotInfo(1, "Doctolib SR(1)", True, True, True), SlotInfo(2, "Doctolib SR(2)", True, False, False)]
        stdin = MagicMock()
        stdin.isatty.return_value = False
        with tempfile.TemporaryDirectory() as tmp, patch.object(cr, "find_arduino_port", return_value="/dev/test"), patch.object(
            cr, "ServoDriver", return_value=servo
        ), patch.object(cr, "SmartCardReader", side_effect=lambda slot: HysteresisReader(servo)), patch.object(
            cr, "describe_slots", return_value=infos
        ), patch.object(cr, "wait_for_space_or_enter"), patch.object(cr, "print_mechanical_guide"), patch.object(
            cr, "jog_rest_angle", return_value=97
        ), patch.object(cr, "find_threshold_coarse_fine", sweep), patch.object(cr.time, "sleep"), patch.object(
            sys, "stdin", stdin
        ), redirect_stdout(out), redirect_stderr(err):
            servo.angle = 97
            code = cr.run_calibration_cli(["--slot", "1", "--calibration", str(Path(tmp) / "calibration.json")])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("la carte surveillée suit bien la biellette", text)
        self.assertNotIn("ne redevient pas LISIBLE", text)
        sweep.assert_called_once()  # le balayage de la phase 1 a bien démarré
        self.assertEqual(sweep.call_args.args[3], 101, "la phase 1 doit repartir de l'angle où le contact est retrouvé")


if __name__ == "__main__":
    unittest.main()
