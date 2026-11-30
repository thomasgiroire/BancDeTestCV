"""`banc-cv name` : nommer / renommer une fente déjà calibrée sans matériel."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from banc_test import cli
from banc_test.config import CalibrationStore, SlotCalibration


def cal(**kw) -> SlotCalibration:
    return SlotCalibration(reader="Doctolib SR(1)", insert_angle=101, remove_angle=92, rest_angle=98, verified=True, **kw)


class NameCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "calibration.json"
        self.store = CalibrationStore(self.path)
        self.store.save_slot(1, cal())
        self.store.save_slot(2, cal(name="CPS"))

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        # Jamais de matériel : le servo, l'UNO et le lecteur ne doivent même pas être ouverts.
        with patch.object(cli, "ServoDriver", side_effect=AssertionError("servo ouvert")), patch.object(
            cli, "list_all_readers", side_effect=AssertionError("lecteur ouvert")
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["name", *argv, "--calibration", str(self.path)])
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def raw(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_names_a_calibrated_slot_and_touches_nothing_else(self) -> None:
        before = self.raw()["slot_1"]
        code, out, _ = self.run_cli("--slot", "1", "CV")
        self.assertEqual(code, 0)
        self.assertIn("« CV »", out)
        after = self.raw()
        self.assertEqual(after["slot_1"].pop("name"), "CV")
        self.assertEqual(after["slot_1"], before)  # angles, date de calibration : intacts
        self.assertEqual(after["slot_2"]["name"], "CPS")  # l'autre fente ne bouge pas

    def test_rename_reports_the_previous_name_and_keeps_a_backup(self) -> None:
        code, out, _ = self.run_cli("--slot", "2", "Carte pro")
        self.assertEqual(code, 0)
        self.assertIn("ancien nom : « CPS »", out)
        self.assertEqual(self.raw()["slot_2"]["name"], "Carte pro")
        self.assertEqual(json.loads(self.store.backup_path.read_text(encoding="utf-8"))["slot_2"]["name"], "CPS")

    def test_clear_removes_the_name(self) -> None:
        code, out, _ = self.run_cli("--slot", "2", "--clear")
        self.assertEqual(code, 0)
        self.assertNotIn("name", self.raw()["slot_2"])
        self.assertIn("supprimé", out)

    def test_json_output(self) -> None:
        code, out, _ = self.run_cli("--slot", "2", "CV", "--json")
        payload = json.loads(out)
        self.assertEqual((code, payload["ok"], payload["action"], payload["name"], payload["previous_name"]), (0, True, "name", "CV", "CPS"))
        self.assertEqual(payload["exit_code"], 0)

    def test_uncalibrated_slot_is_refused_with_the_calibration_command(self) -> None:
        self.path.write_text(json.dumps({"slot_2": self.raw()["slot_2"]}), encoding="utf-8")
        code, out, _ = self.run_cli("--slot", "1", "CV", "--json")
        payload = json.loads(out)
        self.assertEqual(code, 3)
        self.assertFalse(payload["ok"])
        self.assertIn("banc-cv calibrate --slot 1", payload["calibration_command"])
        self.assertNotIn("slot_1", self.raw())  # aucune fente vide créée

    def test_missing_file_is_refused_and_not_created(self) -> None:
        self.path.unlink()
        code, _, _ = self.run_cli("--slot", "1", "CV")
        self.assertEqual(code, 3)
        self.assertFalse(self.path.exists())

    def test_name_xor_clear(self) -> None:
        for argv in ((), ("CV", "--clear"), ("   ",)):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("--slot", "1", *argv)
                self.assertEqual(code, 2)
                self.assertIn("--clear", err)
        self.assertNotIn("name", self.raw()["slot_1"])

    def test_name_is_cleaned_and_limited(self) -> None:
        self.run_cli("--slot", "1", "  " + "x" * 40 + "  ")
        self.assertEqual(self.raw()["slot_1"]["name"], "x" * 24)

    def test_unknown_fields_of_the_slot_are_preserved(self) -> None:
        raw = self.raw()
        raw["slot_1"]["champ_futur"] = {"a": 1}
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        self.run_cli("--slot", "1", "CV")
        self.assertEqual(self.raw()["slot_1"]["champ_futur"], {"a": 1})


if __name__ == "__main__":
    unittest.main()
