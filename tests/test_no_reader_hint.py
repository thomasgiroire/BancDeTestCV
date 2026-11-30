"""Aucun lecteur détecté : le message demande de vérifier le branchement USB ; la calibration propose de réessayer."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
import sys
import unittest
from unittest.mock import MagicMock, patch

from banc_test import calibration_runner as cr
from banc_test import cli
from banc_test.calibration_runner import SlotInfo
from banc_test.hardware import reader as reader_mod
from banc_test.hardware.reader import NO_READER_HINT, ReaderNotFoundError, SmartCardReader

USB = "branchement USB"


class ResolveMessageTests(unittest.TestCase):
    def test_no_reader_at_all_asks_to_check_the_usb_connection(self) -> None:
        with patch.object(reader_mod, "list_all_readers", return_value=[]):
            for slot in (1, 2):
                with self.assertRaises(ReaderNotFoundError) as cm:
                    SmartCardReader(slot=slot).resolve()
                msg = str(cm.exception)
                self.assertIn(f"Lecteur PC/SC pour la fente {slot}", msg)  # message d'origine conservé
                self.assertIn("Détectés : []", msg)
                self.assertIn(USB, msg)
                self.assertIn("débranchez puis rebranchez", msg)

    def test_other_readers_detected_gets_a_different_hint(self) -> None:
        with patch.object(reader_mod, "list_all_readers", return_value=["Lecteur Alpha", "Lecteur Beta"]):
            with self.assertRaises(ReaderNotFoundError) as cm:
                SmartCardReader(slot=2).resolve(allow_positional_fallback=False)
        msg = str(cm.exception)
        self.assertIn("Lecteur Alpha", msg)
        self.assertIn("BANC_CV_READER_SLOT_2", msg)
        self.assertNotIn("Aucun lecteur n'est détecté", msg)

    def test_found_reader_is_unaffected(self) -> None:
        with patch.object(reader_mod, "list_all_readers", return_value=["Doctolib SR(1)", "Doctolib SR(2)"]):
            self.assertEqual(str(SmartCardReader(slot=2).resolve()), "Doctolib SR(2)")


class CommandsTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(reader_mod, "list_all_readers", return_value=[]), patch.object(
            cli, "list_all_readers", return_value=[]
        ), patch("banc_test.bench.ServoDriver", side_effect=AssertionError("le servo ne doit pas être ouvert")), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_sync_reports_the_usb_hint_and_never_opens_the_servo(self) -> None:
        code, out, _ = self.run_cli(["sync", "--machine"])
        payload = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(code, 2)
        self.assertEqual(payload["error_type"], "ReaderNotFoundError")
        self.assertIn(USB, payload["error"])

    def test_monitor_prints_the_hint_in_text_and_json(self) -> None:
        code, _, err = self.run_cli(["monitor", "--once"])
        self.assertEqual(code, 2)
        self.assertIn("Aucun lecteur PC/SC détecté", err)
        self.assertIn(USB, err)
        code, out, _ = self.run_cli(["monitor", "--once", "--json"])
        self.assertIn(USB, json.loads(out.strip().splitlines()[-1])["error"])


class TtyStdout(io.StringIO):
    def isatty(self) -> bool:
        return True


BOTH = [SlotInfo(1, "Doctolib SR(1)", True, True, True), SlotInfo(2, "Doctolib SR(2)", True, True, True)]
NONE = [SlotInfo(1, None, None, False, False), SlotInfo(2, None, None, False, False)]


class CalibrationUsbLoopTests(unittest.TestCase):
    def run_cal(self, *, interactive: bool, infos_seq, inputs=(), detected=()):
        class StopReader:  # arrête le test dès que le lecteur est demandé (le servo n'est jamais ouvert)
            def __init__(self, slot):
                self.slot = slot

            @property
            def name(self):
                raise ReaderNotFoundError("arrêt du test")

        infos = list(infos_seq)
        out = TtyStdout() if interactive else io.StringIO()
        err = io.StringIO()
        stdin = MagicMock()
        stdin.isatty.return_value = interactive
        reader_cls = MagicMock(side_effect=StopReader)
        fake_input = MagicMock(side_effect=list(inputs))
        with patch.object(cr, "find_arduino_port", return_value="/dev/test"), patch.object(
            cr, "describe_slots", side_effect=lambda store, *a, **k: infos.pop(0) if len(infos) > 1 else infos[0]
        ), patch.object(cr, "list_all_readers", return_value=list(detected)), patch.object(
            cr, "SmartCardReader", reader_cls
        ), patch.object(cr, "ServoDriver", side_effect=AssertionError("servo")), patch.object(
            cr, "ask_slot", return_value=1
        ), patch("builtins.input", fake_input), patch.object(sys, "stdin", stdin), redirect_stdout(out), redirect_stderr(err):
            code = cr.run_calibration_cli(["--slot", "1"])
        return code, err.getvalue(), fake_input, reader_cls

    def test_non_interactive_stops_with_the_usb_hint_without_asking(self) -> None:
        code, err, fake_input, reader_cls = self.run_cal(interactive=False, infos_seq=[NONE])
        self.assertEqual(code, 1)
        self.assertIn("Aucun lecteur PC/SC détecté", err)
        self.assertIn(USB, err)
        fake_input.assert_not_called()
        reader_cls.assert_not_called()

    def test_interactive_asks_to_check_then_retries_and_goes_on(self) -> None:
        code, err, fake_input, reader_cls = self.run_cal(interactive=True, infos_seq=[NONE, BOTH], inputs=[""])
        fake_input.assert_called_once()
        self.assertIn("Vérifiez le branchement USB", fake_input.call_args.args[0])
        self.assertIn(USB, err)
        reader_cls.assert_called_once_with(slot=1)  # le lecteur est apparu : la calibration continue
        self.assertEqual(code, 1)  # arrêt volontaire du test au niveau du lecteur

    def test_the_prompt_repeats_until_a_reader_shows_up(self) -> None:
        # détection initiale : rien -> invite 1 -> toujours rien -> invite 2 -> le lecteur apparaît
        _, err, fake_input, reader_cls = self.run_cal(interactive=True, infos_seq=[NONE, NONE, BOTH], inputs=["", ""])
        self.assertEqual(fake_input.call_count, 2)
        self.assertEqual(err.count("Aucun lecteur PC/SC détecté"), 2)
        reader_cls.assert_called_once()

    def test_q_quits_without_touching_anything(self) -> None:
        for answer in ("q", "Q", "quitter"):
            code, _, _, reader_cls = self.run_cal(interactive=True, infos_seq=[NONE], inputs=[answer])
            self.assertEqual(code, 1)
            reader_cls.assert_not_called()

    def test_eof_quits(self) -> None:
        code, _, _, reader_cls = self.run_cal(interactive=True, infos_seq=[NONE], inputs=[EOFError()])
        self.assertEqual(code, 1)
        reader_cls.assert_not_called()

    def test_readers_detected_but_unmatched_do_not_trigger_the_usb_loop(self) -> None:
        _, err, fake_input, reader_cls = self.run_cal(interactive=True, infos_seq=[NONE], detected=["Lecteur Alpha"])
        fake_input.assert_not_called()
        self.assertNotIn("Aucun lecteur PC/SC détecté", err)
        reader_cls.assert_called_once()


if __name__ == "__main__":
    unittest.main()
