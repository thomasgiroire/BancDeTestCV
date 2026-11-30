"""`state` / `status` : l'angle du servo est comparé à la calibration (repos, seuils)."""

from __future__ import annotations

import unittest

from banc_test.cli import angle_report, firmware_rest_note
from banc_test.config import SlotCalibration


def cal(insert=101, remove=89, rest=95) -> SlotCalibration:
    return SlotCalibration(reader="r", insert_angle=insert, remove_angle=remove, rest_angle=rest, verified=True)


class AngleReportTests(unittest.TestCase):
    def test_reports_the_calibrated_rest_and_whether_the_servo_is_there(self) -> None:
        [r] = angle_report("INSERTED", 90, {"slot_1": cal()})
        self.assertEqual((r["slot"], r["rest_angle"], r["at_rest"], r["warning"]), ("slot_1", 95, False, None))
        [r] = angle_report("INSERTED", 95, {"slot_1": cal()})
        self.assertTrue(r["at_rest"])

    def test_inserted_below_the_remove_threshold_warns(self) -> None:
        [r] = angle_report("INSERTED", 89, {"slot_1": cal()})
        self.assertIn("probablement sortie", r["warning"])
        [r] = angle_report("INSERTED", 60, {"slot_1": cal()})
        self.assertIn("probablement sortie", r["warning"])

    def test_removed_above_the_insert_threshold_warns(self) -> None:
        [r] = angle_report("REMOVED", 101, {"slot_1": cal()})
        self.assertIn("probablement insérée", r["warning"])

    def test_hysteresis_zone_never_warns(self) -> None:
        for card in ("INSERTED", "REMOVED"):
            for angle in (90, 95, 100):
                [r] = angle_report(card, angle, {"slot_1": cal()})
                self.assertIsNone(r["warning"], (card, angle))

    def test_uncalibrated_slot_does_not_crash_or_warn(self) -> None:
        [r] = angle_report("INSERTED", 50, {"slot_2": SlotCalibration(reader="r", insert_angle=None, remove_angle=None, verified=False)})
        self.assertIsNone(r["warning"])
        self.assertEqual(r["rest_angle"], 90)

    def test_unknown_angle_or_no_calibration(self) -> None:
        self.assertEqual(angle_report("INSERTED", None, {"slot_1": cal()})[0]["warning"], None)
        self.assertEqual(angle_report("INSERTED", 90, {}), [])


    def test_firmware_rest_note(self) -> None:
        self.assertIn("repos mémorisé : 98°", firmware_rest_note(98))
        self.assertIn("flash-firmware", firmware_rest_note(None))  # firmware ancien : pas de champ REST


    def test_a_warning_that_contradicts_only_some_slots_is_conditional(self) -> None:
        # Le servo ne pilote qu'une fente : l'angle 98° contredit REMOVED pour la fente dont l'insertion commence à 96°
        # mais pas pour celle qui commence à 101°.
        reports = angle_report("REMOVED", 98, {"slot_1": cal(insert=101), "slot_2": cal(insert=96)})
        self.assertEqual([bool(r["warning"]) for r in reports], [False, True])
        self.assertTrue(reports[1]["conditional"])
        both = angle_report("REMOVED", 98, {"slot_1": cal(insert=97), "slot_2": cal(insert=96)})
        self.assertFalse(any(r["conditional"] for r in both))  # toutes contredites : certain


if __name__ == "__main__":
    unittest.main()
