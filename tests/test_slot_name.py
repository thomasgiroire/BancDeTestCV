"""Nom donné à une fente à la fin de la calibration (ex : CV, CPS)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from banc_test.calibration_runner import (
    SlotInfo,
    choose_slot_name,
    clean_slot_name,
    describe_slots,
    format_slot_line,
)
from banc_test.cli import angle_report
from banc_test.config import CalibrationStore, SlotCalibration


def cal(name: str = "") -> SlotCalibration:
    return SlotCalibration(reader="Doctolib SR(1)", insert_angle=101, remove_angle=89, rest_angle=95, verified=True, name=name)


class CleanNameTests(unittest.TestCase):
    def test_trims_collapses_and_limits(self) -> None:
        self.assertEqual(clean_slot_name("  Carte   Vitale "), "Carte Vitale")
        self.assertEqual(clean_slot_name("CP\x00S\n"), "CPS")
        self.assertEqual(len(clean_slot_name("x" * 100)), 24)
        self.assertEqual(clean_slot_name(None), "")


class ChooseNameTests(unittest.TestCase):
    def test_explicit_option_wins_without_asking(self) -> None:
        def boom(_: str) -> str:
            raise AssertionError("ne doit pas poser la question")

        self.assertEqual(choose_slot_name("CPS", "CV", interactive=True, input_fn=boom), "CPS")

    def test_non_interactive_keeps_the_previous_name(self) -> None:
        self.assertEqual(choose_slot_name(None, "CV", interactive=False), "CV")
        self.assertEqual(choose_slot_name(None, "", interactive=False), "")

    def test_interactive_answer_and_enter(self) -> None:
        self.assertEqual(choose_slot_name(None, "", interactive=True, input_fn=lambda _: " CPS "), "CPS")
        self.assertEqual(choose_slot_name(None, "CV", interactive=True, input_fn=lambda _: ""), "CV")
        self.assertEqual(choose_slot_name(None, "", interactive=True, input_fn=lambda _: ""), "")

    def test_ctrl_d_keeps_the_previous_name(self) -> None:
        def eof(_: str) -> str:
            raise EOFError

        self.assertEqual(choose_slot_name(None, "CV", interactive=True, input_fn=eof), "CV")

    def test_prompt_shows_the_current_name(self) -> None:
        seen: list[str] = []
        choose_slot_name(None, "CV", interactive=True, input_fn=lambda p: seen.append(p) or "")
        self.assertIn("[CV]", seen[0])


class PersistenceTests(unittest.TestCase):
    def test_name_round_trips_and_is_omitted_when_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = CalibrationStore(Path(tmp) / "calibration.json")
            store.save_slot(1, cal("CV"))
            store.save_slot(2, cal(""))
            raw = json.loads(store.path.read_text(encoding="utf-8"))
            self.assertEqual(raw["slot_1"]["name"], "CV")
            self.assertNotIn("name", raw["slot_2"])
            loaded = store.load_all()
            self.assertEqual((loaded["slot_1"].name, loaded["slot_2"].name), ("CV", ""))

    def test_old_files_without_name_still_load(self) -> None:
        self.assertEqual(SlotCalibration.from_dict({"reader": "r", "insert_angle": 1, "remove_angle": 2}).name, "")


class DisplayTests(unittest.TestCase):
    def test_slot_line_shows_the_name(self) -> None:
        line = format_slot_line(SlotInfo(1, "Doctolib SR(1)", True, True, True, "CV"))
        self.assertIn("« CV »", line)
        self.assertNotIn("«", format_slot_line(SlotInfo(1, "Doctolib SR(1)", True, True, True)))

    def test_describe_slots_carries_the_name(self) -> None:
        class R:
            def __init__(self, slot: int) -> None:
                self.slot = slot

            def resolve(self, allow_positional_fallback: bool = True) -> str:
                return f"R{self.slot}"

            def is_card_present_strict(self) -> bool:
                return True

        with tempfile.TemporaryDirectory() as tmp:
            store = CalibrationStore(Path(tmp) / "calibration.json")
            store.save_slot(1, cal("CPS"))
            infos = describe_slots(store, reader_factory=R)
            self.assertEqual([i.label for i in infos], ["CPS", ""])

    def test_angle_report_carries_the_name(self) -> None:
        [r] = angle_report("INSERTED", 95, {"slot_1": cal("CV")})
        self.assertEqual(r["name"], "CV")


class WiringTests(unittest.TestCase):
    """La calibration enregistre bien le nom choisi (le parcours complet exige le banc : contrôle du câblage)."""

    SRC = (Path(__file__).resolve().parent.parent / "banc_test" / "calibration_runner.py").read_text(encoding="utf-8")

    def test_name_is_chosen_after_the_save_decision_and_stored(self) -> None:
        decision = self.SRC.index("calibration_save_decision(previous, verified)")
        choose = self.SRC.index("choose_slot_name(args.name")
        save = self.SRC.index("store.save_slot(")
        self.assertLess(decision, choose)  # on ne demande pas de nom si rien n'est enregistré
        self.assertLess(choose, save)
        self.assertIn("name=slot_name,", self.SRC[save:save + 300])

    def test_name_option_is_documented_in_the_help(self) -> None:
        import contextlib
        import io

        from banc_test import cli

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["calibrate", "--help"])
        self.assertIn("--name", out.getvalue())


if __name__ == "__main__":
    unittest.main()
