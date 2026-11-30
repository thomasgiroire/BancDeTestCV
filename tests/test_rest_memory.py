"""Repos mémorisé : le servo repart au repos de la dernière fente active après un reset de l'UNO."""

from __future__ import annotations

from pathlib import Path
import re
import unittest
from unittest.mock import MagicMock

from banc_test.bench import BenchController
from banc_test.hardware.servo import ServoDriver, ServoError

INO = (Path(__file__).resolve().parent.parent / "banc_test" / "firmware" / "banc_test_servo" / "banc_test_servo.ino").read_text(encoding="utf-8")


def driver(reply: str) -> ServoDriver:
    d = ServoDriver.__new__(ServoDriver)
    d.send_raw = MagicMock(return_value=reply)  # type: ignore[method-assign]
    return d


class SetRestAngleTests(unittest.TestCase):
    def test_sends_the_clamped_angle(self) -> None:
        d = driver("OK:SET_REST:98")
        self.assertTrue(d.set_rest_angle(98))
        d.send_raw.assert_called_once_with("SET_REST:98")  # type: ignore[attr-defined]
        driver("OK:SET_REST:170").send_raw  # noqa: B018
        d2 = driver("OK:SET_REST:170")
        d2.set_rest_angle(400)
        d2.send_raw.assert_called_once_with("SET_REST:170")  # type: ignore[attr-defined]

    def test_old_firmware_returns_false(self) -> None:
        self.assertFalse(driver("ERR:COMMANDE_INCONNUE").set_rest_angle(98))

    def test_other_firmware_error_raises(self) -> None:
        with self.assertRaises(ServoError):
            driver("ERR:ANGLE_INVALIDE").set_rest_angle(98)

    def test_status_parser_reads_rest(self) -> None:
        st = ServoDriver._parse_status_payload("ANGLE=98,ATTACHED=0,CARD=INSERTED,PENDING=0,UPTIME_MS=5,REST=98")
        self.assertEqual(st["rest"], 98)
        self.assertNotIn("rest", ServoDriver._parse_status_payload("ANGLE=90,ATTACHED=0,CARD=INSERTED,PENDING=0,UPTIME_MS=5"))


class BenchRestTests(unittest.TestCase):
    def make(self, set_rest_side_effect=None):
        bench = BenchController.__new__(BenchController)
        bench.servo = MagicMock()
        bench.servo.set_rest_angle.side_effect = set_rest_side_effect
        bench.servo.set_angle.return_value = 98
        bench.slot = 2
        bench.store = MagicMock()
        return bench

    def test_moving_to_rest_memorises_it_in_the_uno(self) -> None:
        bench = self.make()
        bench._move_to_rest(98)
        bench.servo.set_rest_angle.assert_called_once_with(98)
        bench.servo.set_angle.assert_called_once_with(98)

    def test_moving_to_rest_marks_the_slot_as_last_used(self) -> None:
        bench = self.make()
        bench._move_to_rest(98)
        bench.store.mark_last_used.assert_called_once_with(2)

    def test_memorisation_failure_never_blocks_the_movement(self) -> None:
        bench = self.make(ServoError("boom"))
        self.assertEqual(bench._move_to_rest(98), 98)
        bench.servo.set_angle.assert_called_once_with(98)


class FirmwareSourceTests(unittest.TestCase):
    def test_boot_goes_to_the_stored_rest_not_the_constant(self) -> None:
        setup = INO[INO.index("void setup()"): INO.index("void loop()")]
        self.assertIn("chargerRestEeprom();", setup)
        self.assertIn("servoTest.write(restAngle);", setup)
        self.assertNotIn("servoTest.write(REST_ANGLE)", setup)

    def test_set_rest_is_validated_and_persisted(self) -> None:
        self.assertRegex(INO, r'strncmp\(cmd, "SET_REST:", 9\)')
        block = INO[INO.index('"SET_REST:"'): INO.index('"ANGLE:"')]
        self.assertIn("MIN_SAFE_ANGLE", block)
        self.assertIn("MAX_SAFE_ANGLE", block)
        self.assertIn("enregistrerRest(", block)
        self.assertRegex(INO, r"EEPROM\.update\(EEPROM_ADDR_REST,")

    def test_rest_command_and_status_use_the_stored_rest(self) -> None:
        self.assertIn("deplacerDoucement(restAngle);", INO)
        self.assertRegex(INO, r'F\(",REST="\)')
        self.assertTrue(re.search(r"SET_REST", INO.split("Commandes:")[1].split(")")[0]))

    def test_eeprom_addresses_do_not_collide(self) -> None:
        addrs = dict(re.findall(r"const int\s+(EEPROM_ADDR_\w+)\s*=\s*(\d+);", INO))
        self.assertEqual(len(set(addrs.values())), len(addrs), addrs)


if __name__ == "__main__":
    unittest.main()
