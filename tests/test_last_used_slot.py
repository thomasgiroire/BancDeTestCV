"""Dernière fente utilisée : mémorisée à côté de calibration.json, étoilée dans `state` et `status`."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from banc_test import cli
from banc_test.cli import angle_report
from banc_test.config import CalibrationStore, SlotCalibration


def cal(name: str = "", rest: int = 97) -> SlotCalibration:
    return SlotCalibration(reader="r", insert_angle=104, remove_angle=92, rest_angle=rest, verified=True, name=name)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = CalibrationStore(Path(self.tmp.name) / "calibration.json")

    def test_unknown_by_default_and_round_trip(self) -> None:
        self.assertIsNone(self.store.last_used_slot())
        self.store.mark_last_used(2)
        self.assertEqual(self.store.last_used_slot(), 2)
        self.store.mark_last_used(1)
        self.assertEqual(self.store.last_used_slot(), 1)

    def test_it_never_pollutes_calibration_json(self) -> None:
        self.store.save_slot(1, cal())
        before = self.store.path.read_text(encoding="utf-8")
        self.store.mark_last_used(1)
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), before)
        self.assertEqual(self.store.last_used_path.name, "calibration.json.last_slot")

    def test_corrupt_or_foreign_content_means_unknown(self) -> None:
        for content in ("abc", "7", "", "-1"):
            self.store.last_used_path.write_text(content, encoding="utf-8")
            self.assertIsNone(self.store.last_used_slot(), content)

    def test_write_failure_is_silent(self) -> None:
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x")
        CalibrationStore(blocker / "sub" / "calibration.json").mark_last_used(1)  # ne lève pas

    def test_each_calibration_file_has_its_own_marker(self) -> None:
        other = CalibrationStore(Path(self.tmp.name) / "autre.json")
        self.store.mark_last_used(2)
        self.assertIsNone(other.last_used_slot())


class ReportTests(unittest.TestCase):
    def test_only_the_last_used_slot_is_starred(self) -> None:
        reports = angle_report("INSERTED", 97, {"slot_1": cal(), "slot_2": cal()}, 2)
        self.assertEqual([r["last_used"] for r in reports], [False, True])
        self.assertFalse(any(r["last_used"] for r in angle_report("INSERTED", 97, {"slot_1": cal()})))


class StateDisplayTests(unittest.TestCase):
    def run_state(self, last: int | None, as_json: bool = False) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calibration.json"
            store = CalibrationStore(path)
            store.save_slot(1, cal("CV", 97))
            store.save_slot(2, cal("CPS", 98))
            if last:
                store.mark_last_used(last)
            servo = MagicMock()
            servo.__enter__.return_value = servo
            servo.port = "/dev/fake"
            servo.state.return_value = {"card": "INSERTED", "angle": 97, "pending": False, "attached": False, "rest": 97}
            out = io.StringIO()
            argv = ["state", "--calibration", str(path)] + (["--json"] if as_json else ["--no-color"])
            with patch.object(cli, "ServoDriver", return_value=servo), contextlib.redirect_stdout(out):
                cli.main(argv)
            return out.getvalue()

    def test_state_uses_the_status_layout_with_a_star_on_the_last_used_slot(self) -> None:
        out = self.run_state(1)
        self.assertIn("ÉTAT DE L'UNO R3", out)  # même encadré que status
        lines = [l for l in out.splitlines() if "Calibration slot_" in l]
        self.assertEqual(len(lines), 2, out)
        self.assertTrue(lines[0].startswith("  ★ Calibration slot_1 (CV) :"), lines)
        self.assertTrue(lines[1].startswith("  ● Calibration slot_2 (CPS) :"), lines)
        for l in lines:  # mêmes champs que status pour les deux fentes
            for field in ("Retrait=", "Insertion=", "Repos=", "[vérifié]"):
                self.assertIn(field, l)
        self.assertIn("servo à ce repos", lines[0])
        self.assertNotIn("servo à ce repos", lines[1])
        self.assertIn("★ = dernière fente utilisée", out)

    def test_the_star_follows_the_last_used_slot(self) -> None:
        lines = [l for l in self.run_state(2).splitlines() if "Calibration slot_" in l]
        self.assertTrue(lines[1].startswith("  ★ Calibration slot_2"), lines)
        self.assertTrue(lines[0].startswith("  ● Calibration slot_1"), lines)

    def test_no_star_and_no_legend_when_unknown(self) -> None:
        out = self.run_state(None)
        self.assertNotIn("★", out)

    def test_json_exposes_the_last_used_slot(self) -> None:
        payload = json.loads(self.run_state(2, as_json=True))
        self.assertEqual(payload["last_used_slot"], 2)
        self.assertEqual([r["last_used"] for r in payload["angle_vs_calibration"]], [False, True])


if __name__ == "__main__":
    unittest.main()
