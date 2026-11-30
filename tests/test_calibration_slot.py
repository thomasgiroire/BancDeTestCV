"""Calibration : choix de la fente (évident ou demandé) et indice quand la carte est dans une autre fente."""

from __future__ import annotations

import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from banc_test import calibration_runner as cr
from banc_test.calibration_runner import (
    SlotInfo,
    ask_slot,
    describe_slots,
    format_slot_line,
    other_slot_with_card_hint,
    resolve_slot_choice,
)
from banc_test.config import CalibrationStore, SlotCalibration
from banc_test.hardware.reader import ReaderNotFoundError, ReaderStatusError

SR1_CARD_VERIFIED = SlotInfo(1, "Doctolib SR(1)", True, True, True)
SR2_EMPTY_UNCAL = SlotInfo(2, "Doctolib SR(2)", False, False, False)  # le cas rencontré : fente 2 vide, carte dans la fente 1


def _cal(verified: bool = True) -> SlotCalibration:
    return SlotCalibration(
        reader="x", insert_angle=101, remove_angle=92, safe_insert_angle=105, safe_remove_angle=71,
        margin_in=4, margin_out=21, verified=verified, verify_cycles=10,
    )


class FakeReader:
    def __init__(self, slot: int, name: str | None, present: bool | Exception) -> None:
        self.slot, self._name, self._present = slot, name, present

    def resolve(self, *, allow_positional_fallback: bool = True) -> str:
        if self._name is None:
            raise ReaderNotFoundError(f"fente {self.slot} introuvable")
        return self._name

    def is_card_present_strict(self) -> bool:
        if isinstance(self._present, Exception):
            raise self._present
        return bool(self._present)


class DescribeSlotsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = CalibrationStore(Path(self.tmp.name) / "calibration.json")

    def factory(self, spec: dict):
        return lambda slot: FakeReader(slot, *spec[slot])

    def test_reports_reader_card_and_calibration_state(self) -> None:
        self.store.save_slot(1, _cal(verified=True))
        infos = describe_slots(self.store, reader_factory=self.factory({1: ("Doctolib SR(1)", True), 2: ("Doctolib SR(2)", False)}))
        self.assertEqual(infos[0], SlotInfo(1, "Doctolib SR(1)", True, True, True))
        self.assertEqual(infos[1], SlotInfo(2, "Doctolib SR(2)", False, False, False))

    def test_calibrated_but_not_verified(self) -> None:
        self.store.save_slot(2, _cal(verified=False))
        infos = describe_slots(self.store, reader_factory=self.factory({1: ("A", False), 2: ("B", True)}))
        self.assertEqual((infos[1].calibrated, infos[1].verified), (True, False))

    def test_missing_slot_and_pcsc_failure_do_not_raise(self) -> None:
        infos = describe_slots(
            self.store, reader_factory=self.factory({1: (None, False), 2: ("Doctolib SR(2)", ReaderStatusError("PC/SC arrêté"))})
        )
        self.assertIsNone(infos[0].reader)
        self.assertEqual(infos[1].reader, "Doctolib SR(2)")
        self.assertIsNone(infos[1].present)  # présence inconnue, sans bloquer le choix

    def test_no_calibration_file(self) -> None:
        infos = describe_slots(self.store, reader_factory=self.factory({1: ("A", False), 2: ("B", False)}))
        self.assertFalse(any(i.calibrated or i.verified for i in infos))


class ResolveSlotChoiceTests(unittest.TestCase):
    BOTH = [SR1_CARD_VERIFIED, SR2_EMPTY_UNCAL]

    def never_ask(self, infos):
        raise AssertionError("ne doit pas poser la question")

    def test_explicit_slot_is_used_without_asking(self) -> None:
        for explicit in (1, 2):
            self.assertEqual(resolve_slot_choice(explicit, self.BOTH, interactive=True, ask=self.never_ask), (explicit, ""))

    def test_single_slot_is_obvious(self) -> None:
        only2 = [SlotInfo(1, None, None, False, False), SR2_EMPTY_UNCAL]
        slot, msg = resolve_slot_choice(None, only2, interactive=True, ask=self.never_ask)
        self.assertEqual(slot, 2)
        self.assertIn("Une seule fente", msg)

    def test_two_slots_interactive_asks_the_user(self) -> None:
        asked = MagicMock(return_value=1)
        slot, msg = resolve_slot_choice(None, self.BOTH, interactive=True, ask=asked)
        self.assertEqual((slot, msg), (1, ""))
        asked.assert_called_once_with(self.BOTH)

    def test_user_can_give_up(self) -> None:
        slot, _ = resolve_slot_choice(None, self.BOTH, interactive=True, ask=lambda infos: None)
        self.assertIsNone(slot)

    def test_non_interactive_keeps_the_legacy_default_with_a_warning(self) -> None:
        slot, msg = resolve_slot_choice(None, self.BOTH, interactive=False, ask=self.never_ask)
        self.assertEqual(slot, 2)
        self.assertTrue(msg.startswith("AVERTISSEMENT"))
        self.assertIn("--slot", msg)

    def test_no_reader_at_all_still_asks_or_falls_back(self) -> None:
        none = [SlotInfo(1, None, None, False, False), SlotInfo(2, None, None, False, False)]
        self.assertEqual(resolve_slot_choice(None, none, interactive=False, ask=self.never_ask)[0], 2)


class AskSlotTests(unittest.TestCase):
    def ask(self, answers: list[str], infos=None):
        it = iter(answers)
        out = io.StringIO()
        with redirect_stdout(out):
            result = ask_slot(infos or [SR1_CARD_VERIFIED, SR2_EMPTY_UNCAL], input_fn=lambda prompt: next(it))
        return result, out.getvalue()

    def test_valid_answers(self) -> None:
        self.assertEqual(self.ask(["1"])[0], 1)
        self.assertEqual(self.ask(["2"])[0], 2)
        self.assertEqual(self.ask(["  2  "])[0], 2)

    def test_invalid_answers_are_repeated_until_valid(self) -> None:
        result, out = self.ask(["", "3", "abc", "0", "1"])
        self.assertEqual(result, 1)
        self.assertEqual(out.count("Réponse invalide"), 4)

    def test_quit_and_eof_give_up(self) -> None:
        for answer in ("q", "Q", "quitter"):
            self.assertIsNone(self.ask([answer])[0])

        def eof(prompt):
            raise EOFError

        with redirect_stdout(io.StringIO()):
            self.assertIsNone(ask_slot([SR1_CARD_VERIFIED, SR2_EMPTY_UNCAL], input_fn=eof))

    def test_only_existing_slots_are_accepted(self) -> None:
        infos = [SlotInfo(1, "Doctolib SR(1)", True, True, True), SlotInfo(2, None, None, False, False)]
        result, out = self.ask(["2", "1"], infos)
        self.assertEqual(result, 1)
        self.assertIn("Réponse invalide", out)

    def test_the_menu_shows_card_and_calibration_state_of_each_slot(self) -> None:
        _, out = self.ask(["1"])
        self.assertIn("Doctolib SR(1) : carte présente, déjà calibrée et vérifiée", out)
        self.assertIn("Doctolib SR(2) : fente vide, non calibrée", out)
        self.assertIn("la calibration serait remplacée", out)


class HintTests(unittest.TestCase):
    def test_empty_target_with_a_card_in_the_other_slot_points_to_it(self) -> None:
        """Le cas rencontré : calibrate visait SR(2) (vide) alors que la carte est dans SR(1)."""
        hint = other_slot_with_card_hint(2, [SR1_CARD_VERIFIED, SR2_EMPTY_UNCAL])
        self.assertIn("Aucune carte dans Doctolib SR(2)", hint)
        self.assertIn("carte est détectée dans Doctolib SR(1)", hint)
        self.assertIn("banc-cv calibrate --slot 1", hint)
        self.assertIn("Ctrl+C", hint)

    def test_no_hint_when_the_target_has_its_card(self) -> None:
        self.assertIsNone(other_slot_with_card_hint(1, [SR1_CARD_VERIFIED, SlotInfo(2, "B", True, False, False)]))

    def test_no_hint_when_no_slot_has_a_card(self) -> None:
        self.assertIsNone(other_slot_with_card_hint(2, [SlotInfo(1, "A", False, False, False), SR2_EMPTY_UNCAL]))

    def test_no_hint_when_presence_is_unknown(self) -> None:
        self.assertIsNone(other_slot_with_card_hint(2, [SlotInfo(1, "A", None, False, False), SlotInfo(2, "B", None, False, False)]))

    def test_unknown_slot(self) -> None:
        self.assertIsNone(other_slot_with_card_hint(3, [SR1_CARD_VERIFIED]))

    def test_format_slot_line_variants(self) -> None:
        self.assertIn("calibrée, non vérifiée", format_slot_line(SlotInfo(1, "A", True, True, False)))
        self.assertIn("présence inconnue", format_slot_line(SlotInfo(1, "A", None, False, False)))
        self.assertIn("fente 2 introuvable", format_slot_line(SlotInfo(2, None, None, False, False)))


class TtyStdout(io.StringIO):
    def isatty(self) -> bool:
        return True


class RunCalibrationCliSlotTests(unittest.TestCase):
    """Le début de `run_calibration_cli` : choix de la fente avant de créer le lecteur (rien n'est actionné)."""

    BOTH = [SR1_CARD_VERIFIED, SR2_EMPTY_UNCAL]

    def run_cli(self, argv, *, interactive: bool, ask_result=1):
        class StopReader:  # comme un vrai lecteur : l'exception survient à la lecture du nom
            def __init__(self, slot: int) -> None:
                self.slot = slot

            @property
            def name(self) -> str:
                raise ReaderNotFoundError("arrêt du test avant la calibration")

        reader_cls = MagicMock(side_effect=StopReader)
        ask = MagicMock(return_value=ask_result)
        out, err = (TtyStdout() if interactive else io.StringIO()), io.StringIO()
        stdin = MagicMock()
        stdin.isatty.return_value = interactive
        with patch.object(cr, "find_arduino_port", return_value="/dev/test"), patch.object(
            cr, "describe_slots", return_value=self.BOTH
        ), patch.object(cr, "ask_slot", ask), patch.object(cr, "SmartCardReader", reader_cls), patch.object(
            cr, "ServoDriver", side_effect=AssertionError("le servo ne doit pas être ouvert")
        ), patch.object(sys, "stdin", stdin), redirect_stdout(out), redirect_stderr(err):
            code = cr.run_calibration_cli(argv)
        return code, reader_cls, ask, out.getvalue(), err.getvalue()

    def test_without_slot_in_a_terminal_the_user_is_asked_and_the_answer_is_used(self) -> None:
        code, reader_cls, ask, _, _ = self.run_cli([], interactive=True, ask_result=1)
        ask.assert_called_once()
        reader_cls.assert_called_once_with(slot=1)
        self.assertEqual(code, 1)  # arrêt volontaire du test au niveau du lecteur

    def test_the_other_answer_is_used_too(self) -> None:
        _, reader_cls, _, _, _ = self.run_cli([], interactive=True, ask_result=2)
        reader_cls.assert_called_once_with(slot=2)

    def test_giving_up_stops_before_touching_anything(self) -> None:
        code, reader_cls, _, out, _ = self.run_cli([], interactive=True, ask_result=None)
        self.assertEqual(code, 1)
        reader_cls.assert_not_called()
        self.assertIn("Calibration annulée", out)

    def test_explicit_slot_never_asks(self) -> None:
        for slot in ("1", "2"):
            _, reader_cls, ask, _, _ = self.run_cli(["--slot", slot], interactive=True)
            ask.assert_not_called()
            reader_cls.assert_called_once_with(slot=int(slot))

    def test_non_interactive_without_slot_keeps_slot_2_and_warns(self) -> None:
        _, reader_cls, ask, _, err = self.run_cli([], interactive=False)
        ask.assert_not_called()
        reader_cls.assert_called_once_with(slot=2)
        self.assertIn("AVERTISSEMENT", err)
        self.assertIn("--slot", err)

    def test_help_documents_the_automatic_choice(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            cr.run_calibration_cli(["-h"])
        text = " ".join(out.getvalue().split())  # l'aide est repliée sur plusieurs lignes
        self.assertIn("Fente du lecteur à calibrer (1 ou 2)", text)
        self.assertIn("sinon demandée", text)
        self.assertNotIn("(1 ou 2, défaut: 2)", text)  # l'ancien défaut en dur


if __name__ == "__main__":
    unittest.main()
