"""Tests unitaires de `BenchController`, `CalibrationStore`, de la CLI JSON et de la portabilité macOS/Windows."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from banc_test.bench import BenchController
from banc_test.calibration_runner import compute_timing_metrics
from banc_test import cli
from banc_test.config import CalibrationStore, SlotCalibration, TimingMetrics, resolve_calibration_path
from banc_test.firmware_manager import export_firmware_sketch, get_bundled_firmware_path
from banc_test.hardware.reader import CardState
from banc_test.hardware.servo import REST_ANGLE, ServoDriver, ServoError, find_arduino_port
from banc_test.session import run_session


class FakeServo:
    def set_rest_angle(self, angle: int) -> bool:
        return True

    """Double de test du servomoteur SG90 enregistrant la séquence d'angles."""

    def __init__(self, port: str = "COM3") -> None:
        self.angles: list[int] = []
        self.opened = False
        self.port = port

    def open(self) -> "FakeServo":
        self.opened = True
        return self

    def close(self) -> None:
        self.opened = False

    def set_angle(self, angle: int) -> int:
        self.angles.append(angle)
        return angle

    def rest(self) -> int:
        return self.set_angle(REST_ANGLE)


class ScriptedReader:
    """Double de test PC/SC renvoyant une séquence programmée d'états."""

    def __init__(self, states: list[CardState], name: str = "SMARTCARD READER (1)") -> None:
        self._states = list(states)
        self.name = name

    def read_state(self) -> CardState:
        if len(self._states) > 1:
            return self._states.pop(0)
        return self._states[0]


class BenchControllerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cal_path = Path(self.tmp.name) / "calibration.json"
        self.store = CalibrationStore(self.cal_path)
        self.store.save_slot(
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

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_calibration_store_roundtrip_and_reset(self) -> None:
        cal = self.store.load_slot(1)
        self.assertEqual(cal.effective_insert_angle, 97)
        self.assertEqual(cal.effective_remove_angle, 63)
        self.assertTrue(cal.verified)
        self.assertTrue(self.store.reset())
        self.assertFalse(self.store.exists())

    def test_insert_nominal_first_try_returns_to_rest(self) -> None:
        servo = FakeServo()
        reader = ScriptedReader(
            [
                CardState(False),              # état initial
                CardState(True, "3B AC 00"),   # poussée à 97°
                CardState(True, "3B AC 00"),   # maintien au repos 90°
            ]
        )
        bench = BenchController(slot=1, servo=servo, reader=reader, store=self.store)  # type: ignore[arg-type]
        res = bench.insert_card(settle=0, rest_settle=0)

        self.assertTrue(res.ok)
        self.assertEqual(res.used_angle, 97)
        self.assertEqual(res.extra_deg, 0)
        self.assertEqual(res.attempts, 1)
        self.assertEqual(servo.angles, [97, 90])

    def test_insert_dynamic_retry_plus_2_degrees(self) -> None:
        servo = FakeServo()
        reader = ScriptedReader(
            [
                CardState(False),              # initial
                CardState(False),              # 97° KO
                CardState(False),              # 98° (+1°) KO
                CardState(True, "3B AC 00"),   # 99° (+2°) OK à la poussée
                CardState(True, "3B AC 00"),   # 90° OK au repos
            ]
        )
        retries: list[tuple[int, int]] = []
        bench = BenchController(slot=1, servo=servo, reader=reader, store=self.store)  # type: ignore[arg-type]
        res = bench.insert_card(
            max_retry_deg=3,
            settle=0,
            rest_settle=0,
            on_retry=lambda step, ang: retries.append((step, ang)),
        )

        self.assertTrue(res.ok)
        self.assertEqual(res.used_angle, 99)
        self.assertEqual(res.extra_deg, 2)
        self.assertEqual(res.attempts, 3)
        self.assertEqual(retries, [(1, 98), (2, 99)])
        self.assertEqual(servo.angles, [97, 98, 99, 90])

    def test_insert_retries_when_contact_lost_on_return_to_rest(self) -> None:
        servo = FakeServo()
        reader = ScriptedReader(
            [
                CardState(False),              # initial
                CardState(True, "3B AC 00"),   # 97° OK à la poussée...
                CardState(False),              # ...mais décroche au retour à 90° !
                CardState(True, "3B AC 00"),   # retry 98° (+1°) OK à la poussée
                CardState(True, "3B AC 00"),   # et tient bien à 90° !
            ]
        )
        bench = BenchController(slot=1, servo=servo, reader=reader, store=self.store)  # type: ignore[arg-type]
        res = bench.insert_card(max_retry_deg=3, settle=0, rest_settle=0)

        self.assertTrue(res.ok)
        self.assertEqual(res.used_angle, 98)
        self.assertEqual(res.extra_deg, 1)
        self.assertEqual(servo.angles, [97, 90, 98, 90])

    def test_insert_fails_cleanly_after_max_retry_and_parks_at_rest(self) -> None:
        servo = FakeServo()
        reader = ScriptedReader([CardState(False)])
        bench = BenchController(slot=1, servo=servo, reader=reader, store=self.store)  # type: ignore[arg-type]
        res = bench.insert_card(max_retry_deg=3, settle=0, rest_settle=0)

        self.assertFalse(res.ok)
        self.assertEqual(res.used_angle, 100)
        self.assertEqual(res.extra_deg, 3)
        self.assertEqual(res.attempts, 4)
        self.assertEqual(servo.angles, [97, 98, 99, 100, 90])

    def test_remove_retries_when_still_readable(self) -> None:
        servo = FakeServo()
        reader = ScriptedReader(
            [
                CardState(True, "3B AC 00"),   # initial
                CardState(True, "3B AC 00"),   # 63° encore lisible
                CardState(False),              # 62° (-1°) bien retirée !
            ]
        )
        bench = BenchController(slot=1, servo=servo, reader=reader, store=self.store)  # type: ignore[arg-type]
        res = bench.remove_card(max_retry_deg=2, settle=0)

        self.assertTrue(res.ok)
        self.assertEqual(res.used_angle, 62)
        self.assertEqual(res.extra_deg, 1)
        self.assertEqual(servo.angles, [63, 62])


class PackagingAndCliIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resolve_calibration_path_priority_and_os_defaults(self) -> None:
        explicit = resolve_calibration_path("/custom/cal.json", env={"BANC_CV_CALIBRATION": "/env/cal.json"})
        self.assertEqual(explicit, Path("/custom/cal.json"))

        from_env = resolve_calibration_path(None, env={"BANC_CV_CALIBRATION": "/env/cal.json"})
        self.assertEqual(from_env, Path("/env/cal.json"))

        # Mode binaire PyInstaller sous Windows (%APPDATA%)
        win_path = resolve_calibration_path(
            None,
            platform_name="win32",
            env={"APPDATA": "/fake/AppData/Roaming"},
            frozen=True,
            executable=self.tmp_dir / "bin" / "banc-cv.exe",
        )
        self.assertEqual(win_path, Path("/fake/AppData/Roaming/banc-cv/calibration.json"))

        # Mode binaire PyInstaller sous macOS (~/.config/banc-cv/calibration.json)
        mac_path = resolve_calibration_path(
            None,
            platform_name="darwin",
            env={"XDG_CONFIG_HOME": "/Users/bench/.config"},
            frozen=True,
            executable=self.tmp_dir / "bin" / "banc-cv",
        )
        self.assertEqual(mac_path, Path("/Users/bench/.config/banc-cv/calibration.json"))

        # Mode portable à côté de l'exécutable frozen
        exe_dir = self.tmp_dir / "portable"
        exe_dir.mkdir(parents=True)
        portable_cal = exe_dir / "calibration.json"
        portable_cal.write_text("{}", encoding="utf-8")
        resolved_portable = resolve_calibration_path(
            None,
            platform_name="win32",
            env={},
            frozen=True,
            executable=exe_dir / "banc-cv.exe",
        )
        self.assertEqual(resolved_portable, portable_cal.resolve())

    def test_find_arduino_port_windows_com_and_env_override(self) -> None:
        with patch.dict(os.environ, {"BANC_CV_PORT": "COM9"}, clear=False):
            self.assertEqual(find_arduino_port(), "COM9")

        fake_ports = [
            SimpleNamespace(device="COM1", vid=None, description="Communications Port", manufacturer="", product="", hwid=""),
            SimpleNamespace(device="COM4", vid=0x1A86, description="USB-SERIAL CH340 (COM4)", manufacturer="wch.cn", product="", hwid=""),
        ]
        with patch.dict(os.environ, {"BANC_CV_PORT": ""}, clear=False):
            with patch("banc_test.hardware.servo.list_ports.comports", return_value=fake_ports):
                self.assertEqual(find_arduino_port(), "COM4")

    def test_smartcard_reader_auto_resolution_and_overrides(self) -> None:
        from banc_test.hardware.reader import SmartCardReader

        # 1. Auto-détection par suffixe (1) / (2) sans aucun préfixe propriétaire codé en dur
        with (
            patch.dict(os.environ, {"BANC_CV_READER_SLOT_2": "", "BANC_CV_READER_PREFIX": ""}, clear=False),
            patch("banc_test.hardware.reader.list_all_readers", return_value=["Generic Dual Reader (1)", "Generic Dual Reader (2)"]),
        ):
            self.assertEqual(SmartCardReader(slot=2).name, "Generic Dual Reader (2)")

        # 2. Auto-détection Windows index base 0 ("... 0" / "... 1")
        with (
            patch.dict(os.environ, {"BANC_CV_READER_SLOT_2": "", "BANC_CV_READER_PREFIX": ""}, clear=False),
            patch("banc_test.hardware.reader.list_all_readers", return_value=["USB SmartCard 0", "USB SmartCard 1"]),
        ):
            self.assertEqual(SmartCardReader(slot=2).name, "USB SmartCard 1")

        # 3. Surcharge explicite par variable d'environnement BANC_CV_READER_SLOT_1
        with (
            patch.dict(os.environ, {"BANC_CV_READER_SLOT_1": "Custom Reader A"}, clear=False),
            patch("banc_test.hardware.reader.list_all_readers", return_value=["Other Reader", "Custom Reader A"]),
        ):
            self.assertEqual(SmartCardReader(slot=1).name, "Custom Reader A")

    def test_bundled_firmware_exists_and_exports(self) -> None:
        fw = get_bundled_firmware_path()
        self.assertTrue(fw.exists())
        exported = export_firmware_sketch(self.tmp_dir / "out")
        self.assertTrue(exported.exists())
        self.assertIn("Servo", exported.read_text(encoding="utf-8"))

    def test_cli_json_insert_success_and_exit_codes(self) -> None:
        cal_file = self.tmp_dir / "calibration.json"
        store = CalibrationStore(cal_file)
        store.save_slot(
            1,
            SlotCalibration(
                reader="SMARTCARD READER (1)",
                insert_angle=94,
                remove_angle=84,
                safe_insert_angle=97,
                safe_remove_angle=63,
                verified=True,
            ),
        )

        # 1. Succès insert --json -> code 0
        def fake_bench_ok(slot: int = 1, port=None, calibration_path=None, use_reader: bool = True):
            return BenchController(
                slot=slot,
                servo=FakeServo(port="COM3"),  # type: ignore[arg-type]
                reader=ScriptedReader([CardState(False), CardState(True, "3B AC 00"), CardState(True, "3B AC 00")]),  # type: ignore[arg-type]
                store=CalibrationStore(calibration_path),
                use_reader=use_reader,
            )

        buf = io.StringIO()
        with patch("banc_test.cli.BenchController", side_effect=fake_bench_ok), patch("time.sleep", return_value=None):
            with redirect_stdout(buf):
                code = cli.main(["insert", "--slot", "1", "--calibration", str(cal_file), "--json"])
        self.assertEqual(code, cli.EXIT_OK)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "insert")
        self.assertEqual(payload["atr"], "3B AC 00")
        self.assertEqual(payload["exit_code"], 0)

        # 2. Calibration manquante -> code 3 + JSON valide
        buf_cal = io.StringIO()
        missing = self.tmp_dir / "absent.json"
        with patch("banc_test.cli.BenchController", side_effect=fake_bench_ok):
            with redirect_stdout(buf_cal):
                code_cal = cli.main(["insert", "--slot", "1", "--calibration", str(missing), "--json"])
        self.assertEqual(code_cal, cli.EXIT_CALIBRATION_ERROR)
        err_cal = json.loads(buf_cal.getvalue())
        self.assertFalse(err_cal["ok"])
        self.assertEqual(err_cal["error_type"], "CalibrationError")
        self.assertEqual(err_cal["exit_code"], 3)

        # 3. Erreur matérielle Arduino -> code 2 + JSON valide
        def fake_bench_hw_err(*_args, **_kwargs):
            raise ServoError("Port COM3 débranché")

        buf_hw = io.StringIO()
        with patch("banc_test.cli.BenchController", side_effect=fake_bench_hw_err):
            with redirect_stdout(buf_hw):
                code_hw = cli.main(["remove", "--slot", "1", "--calibration", str(cal_file), "--json"])
        self.assertEqual(code_hw, cli.EXIT_HARDWARE_ERROR)
        err_hw = json.loads(buf_hw.getvalue())
        self.assertFalse(err_hw["ok"])
        self.assertEqual(err_hw["error_type"], "ServoError")
        self.assertEqual(err_hw["exit_code"], 2)

    def test_no_reader_mode_never_touches_pcsc_and_supports_extra_deg(self) -> None:
        cal_file = self.tmp_dir / "calibration.json"
        store = CalibrationStore(cal_file)
        store.save_slot(
            2,
            SlotCalibration(
                reader="SMARTCARD READER (2)",
                insert_angle=92,
                remove_angle=72,
                safe_insert_angle=96,
                safe_remove_angle=51,
                verified=True,
            ),
        )
        fake_servo = FakeServo(port="/dev/cu.usbmodem2101")

        # Si PC/SC était appelé, SmartCardReader ou list_all_readers lèverait une AssertionError
        with (
            patch("banc_test.bench.SmartCardReader", side_effect=AssertionError("PC/SC ne doit pas être appelé !")),
            patch("banc_test.cli.list_all_readers", side_effect=AssertionError("PC/SC ne doit pas être appelé !")),
            patch("banc_test.bench.ServoDriver", return_value=fake_servo),
            patch("time.sleep", return_value=None),
        ):
            buf_ins = io.StringIO()
            with redirect_stdout(buf_ins):
                code = cli.main(
                    ["insert", "--slot", "2", "--calibration", str(cal_file), "--no-reader", "--extra-deg", "2", "--json"]
                )
            self.assertEqual(code, cli.EXIT_OK)
            payload_ins = json.loads(buf_ins.getvalue())
            self.assertTrue(payload_ins["ok"])
            self.assertFalse(payload_ins["reader_checked"])
            self.assertIsNone(payload_ins["readable"])
            self.assertIsNone(payload_ins["reader"])
            self.assertEqual(payload_ins["used_angle"], 98)  # 96 + 2
            self.assertEqual(payload_ins["extra_deg"], 2)
            self.assertEqual(fake_servo.angles, [98, 90])

            buf_rem = io.StringIO()
            with redirect_stdout(buf_rem):
                code_rem = cli.main(
                    ["remove", "--slot", "2", "--calibration", str(cal_file), "--no-reader", "--extra-deg", "1", "--json"]
                )
            self.assertEqual(code_rem, cli.EXIT_OK)
            payload_rem = json.loads(buf_rem.getvalue())
            self.assertTrue(payload_rem["ok"])
            self.assertFalse(payload_rem["reader_checked"])
            self.assertEqual(payload_rem["used_angle"], 50)  # 51 - 1


class RichFakeServo(FakeServo):
    """Double de test avancé simulant le firmware v2 (TEAR, GLITCH, ABORT, STATE, EEPROM)."""

    def __init__(self, port: str = "/dev/cu.usbmodem2101", initial_state: str = "UNKNOWN") -> None:
        super().__init__(port=port)
        self.open_count = 0
        self.card_state = initial_state
        self.pending_tear = False
        self.last_angle = REST_ANGLE
        self.events: list[tuple] = []

    def open(self) -> "RichFakeServo":
        self.open_count += 1
        return super().open()

    def __enter__(self) -> "RichFakeServo":
        return self.open()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def set_angle(self, angle: int) -> int:
        self.last_angle = angle
        return super().set_angle(angle)

    def move(self, angle: int, step_ms: int = 10) -> tuple[int, int]:
        self.last_angle = angle
        self.angles.append(angle)
        self.events.append(("move", angle, step_ms))
        return angle, 0 if step_ms == 0 else 100

    def tear(self, angle: int, delay_ms: int = 0, wait: bool = True) -> dict:
        self.events.append(("tear", angle, delay_ms, wait))
        if delay_ms > 0 and not wait:
            self.pending_tear = True
            return {"angle": angle, "delay_ms": delay_ms, "armed": True, "executed": False, "elapsed_ms": 0}
        self.pending_tear = False
        self.last_angle = angle
        self.angles.append(angle)
        self.card_state = "REMOVED"
        return {"angle": angle, "delay_ms": delay_ms, "armed": False, "executed": True, "elapsed_ms": delay_ms + 5}

    def abort(self) -> bool:
        was_pending = self.pending_tear
        self.pending_tear = False
        self.events.append(("abort", was_pending))
        return was_pending

    def glitch(self, out_angle: int, hold_ms: int, in_angle: int, rest_angle: int = REST_ANGLE) -> dict:
        self.events.append(("glitch", out_angle, hold_ms, in_angle, rest_angle))
        self.angles.extend([out_angle, in_angle, rest_angle])
        self.last_angle = rest_angle
        self.card_state = "INSERTED"
        return {
            "out_angle": out_angle,
            "in_angle": in_angle,
            "rest_angle": rest_angle,
            "hold_ms": hold_ms,
            "elapsed_ms": hold_ms + 200,
        }

    def set_card_state(self, state: str, *, strict: bool = False) -> str:
        self.card_state = state.upper()
        self.events.append(("set_state", self.card_state))
        return self.card_state

    def reset_card_state(self) -> str:
        self.pending_tear = False
        self.card_state = "UNKNOWN"
        self.events.append(("reset_state",))
        return "UNKNOWN"

    def ping(self) -> bool:
        return True

    def status(self) -> dict:
        return {
            "angle": self.last_angle,
            "attached": False,
            "card": self.card_state,
            "pending": self.pending_tear,
            "uptime_ms": 12345,
        }

    def state(self) -> dict:
        return self.status()


class CardTearingAndSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cal_path = Path(self.tmp.name) / "calibration.json"
        self.store = CalibrationStore(self.cal_path)
        self.store.save_slot(
            1,
            SlotCalibration(
                reader="SMARTCARD READER (1)",
                insert_angle=96,
                remove_angle=72,
                safe_insert_angle=102,
                safe_remove_angle=51,
                margin_in=6,
                margin_out=21,
                verified=True,
                verify_cycles=10,
                timings=TimingMetrics(
                    remove_normal_ms=340,
                    remove_fast_ms=55,
                    insert_ms=420,
                    remove_fast_jitter_ms=8,
                    samples=10,
                ),
            ),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_timing_metrics_roundtrip_and_computation(self) -> None:
        cal = self.store.load_slot(1)
        self.assertIsNotNone(cal.timings)
        assert cal.timings is not None
        self.assertEqual(cal.timings.remove_fast_ms, 55)
        self.assertEqual(cal.timings.remove_normal_ms, 340)
        self.assertEqual(cal.timings.insert_ms, 420)
        self.assertEqual(cal.timings.remove_fast_jitter_ms, 8)

        computed = compute_timing_metrics([330, 350, 340], [50, 60, 56], [400, 420, 440])
        self.assertIsNotNone(computed)
        assert computed is not None
        self.assertEqual(computed.remove_normal_ms, 340)
        self.assertEqual(computed.remove_fast_ms, 56)
        self.assertEqual(computed.insert_ms, 420)
        self.assertEqual(computed.remove_fast_jitter_ms, 5)

    def test_parse_enriched_firmware_status(self) -> None:
        parsed = ServoDriver._parse_status_payload("ANGLE=90,ATTACHED=0,CARD=INSERTED,PENDING=1,UPTIME_MS=9876")
        self.assertEqual(parsed["angle"], 90)
        self.assertFalse(parsed["attached"])
        self.assertEqual(parsed["card"], "INSERTED")
        self.assertTrue(parsed["pending"])
        self.assertEqual(parsed["uptime_ms"], 9876)

    def test_tear_partial_glitch_ensure_and_reset_state(self) -> None:
        servo = RichFakeServo(initial_state="INSERTED")
        bench = BenchController(slot=1, servo=servo, store=self.store, use_reader=False)  # type: ignore[arg-type]

        # Ensure INSERTED est un no-op rapide car déjà INSERTED
        ens_noop = bench.ensure_state("INSERTED")
        self.assertTrue(ens_noop.ok)
        self.assertTrue(ens_noop.skipped)
        self.assertEqual(servo.angles, [])

        # Tear différé non-bloquant + abort
        armed = bench.tear_card(delay_ms=200, wait=False)
        self.assertTrue(armed.ok)
        self.assertTrue(armed.armed)
        self.assertEqual(armed.estimated_cutoff_ms, 255)  # 200 + 55
        self.assertTrue(bench.abort())
        self.assertFalse(bench.abort())

        # Tear immédiat
        torn = bench.tear_card(delay_ms=0, extra_deg=2)
        self.assertTrue(torn.ok)
        self.assertEqual(torn.used_angle, 49)  # 51 - 2
        self.assertEqual(torn.theoretical_state, "REMOVED")
        self.assertEqual(torn.estimated_cutoff_ms, 55)

        # Insertion partielle
        part = bench.partial_insert(offset_deg=4, settle=0)
        self.assertTrue(part.ok)
        self.assertEqual(part.used_angle, 92)  # 96 - 4
        self.assertEqual(part.theoretical_state, "PARTIAL")

        # Glitch (useless box / micro-coupure)
        gl = bench.glitch_card(hold_ms=150, settle=0)
        self.assertTrue(gl.ok)
        self.assertEqual(gl.hold_ms, 150)
        self.assertEqual(gl.theoretical_state, "INSERTED")

        # Reset état théorique (ex: lecteur utilisé ailleurs)
        self.assertEqual(bench.reset_theoretical_state(), "UNKNOWN")
        self.assertEqual(bench.get_theoretical_state()["card"], "UNKNOWN")

    def test_persistent_ndjson_session_zero_dtr_reopen(self) -> None:
        servo = RichFakeServo(initial_state="INSERTED")
        requests = "\n".join(
            [
                json.dumps({"id": "1", "cmd": "state"}),
                json.dumps({"id": "2", "cmd": "tear", "slot": 1, "delay_ms": 100, "wait": False}),
                json.dumps({"id": "3", "cmd": "abort"}),
                json.dumps({"id": "4", "cmd": "tear", "slot": 1}),
                json.dumps({"id": "5", "cmd": "ensure", "slot": 1, "state": "REMOVED"}),
                json.dumps({"id": "6", "cmd": "reset_state"}),
                json.dumps({"id": "7", "cmd": "quit"}),
            ]
        ) + "\n"
        in_buf = io.StringIO(requests)
        out_buf = io.StringIO()

        code = run_session(
            default_slot=1,
            calibration_path=str(self.cal_path),
            use_reader=False,
            servo=servo,  # type: ignore[arg-type]
            in_stream=in_buf,
            out_stream=out_buf,
        )
        self.assertEqual(code, 0)
        # Le port série n'a été ouvert qu'UNE seule fois pour les 7 commandes !
        self.assertEqual(servo.open_count, 1)

        lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(lines[0]["event"], "ready")
        self.assertEqual(lines[0]["timings"]["remove_fast_ms"], 55)
        self.assertEqual(lines[1]["id"], "1")
        self.assertEqual(lines[1]["theoretical_state"], "INSERTED")
        self.assertEqual(lines[2]["id"], "2")
        self.assertTrue(lines[2]["armed"])
        self.assertEqual(lines[3]["id"], "3")
        self.assertTrue(lines[3]["cancelled"])
        self.assertEqual(lines[4]["id"], "4")
        self.assertEqual(lines[4]["theoretical_state"], "REMOVED")
        self.assertEqual(lines[5]["id"], "5")
        self.assertTrue(lines[5]["skipped"])
        self.assertEqual(lines[6]["id"], "6")
        self.assertEqual(lines[6]["theoretical_state"], "UNKNOWN")
        self.assertEqual(lines[7]["action"], "quit")

    def test_cli_machine_mode_tear_and_reset_state(self) -> None:
        servo = RichFakeServo(initial_state="INSERTED")
        with (
            patch("banc_test.bench.SmartCardReader", side_effect=AssertionError("PC/SC interdit en --machine !")),
            patch("banc_test.bench.ServoDriver", return_value=servo),
            patch("banc_test.cli.ServoDriver", return_value=servo),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(["tear", "--slot", "1", "--calibration", str(self.cal_path), "--machine"])
            self.assertEqual(code, cli.EXIT_OK)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["action"], "tear")
            self.assertFalse(payload["reader_checked"])
            self.assertEqual(payload["theoretical_state"], "REMOVED")
            self.assertEqual(payload["estimated_cutoff_ms"], 55)

            buf_rst = io.StringIO()
            with redirect_stdout(buf_rst):
                code_rst = cli.main(["reset-state", "--machine"])
            self.assertEqual(code_rst, cli.EXIT_OK)
            payload_rst = json.loads(buf_rst.getvalue())
            self.assertEqual(payload_rst["theoretical_state"], "UNKNOWN")


class CalibrationPhase3SafetyTests(unittest.TestCase):
    def test_aborts_early_on_repeated_rest_loss_to_protect_biellette(self) -> None:
        from banc_test.calibration_runner import find_reliable_insert_angle

        class _Servo:
            def __init__(self) -> None:
                self.angle = 90
                self.history: list[int] = []

            def set_angle(self, angle: int) -> int:
                self.angle = angle
                self.history.append(angle)
                return angle

        class _Reader:
            def __init__(self, servo: _Servo) -> None:
                self.servo = servo

            def read_state(self) -> CardState:
                # Lisible uniquement pendant la poussée >= 105°, mais perdue au retour 90°
                readable = self.servo.angle >= 105
                return CardState(readable=readable, atr="3B" if readable else "")

        servo = _Servo()
        reader = _Reader(servo)
        buf = io.StringIO()
        with redirect_stdout(buf):
            safe_insert, safe_remove, cal_rest, aborted = find_reliable_insert_angle(
                servo,
                reader,
                insert_angle=105,
                safe_remove=55,
                rest_angle=90,
                min_angle=10,
                max_angle=170,
                margin_in=2,
                max_margin_in=25,
                settle=0.0,
                max_rest_loss=4,
                max_rest_offset=8,
            )

        self.assertTrue(aborted)
        self.assertIsNone(safe_insert)
        self.assertEqual(safe_remove, 55)
        self.assertEqual(cal_rest, 90)
        # Doit s'arrêter à 110° en poussée et ne jamais dépasser 98° au repos (plage courte)
        self.assertEqual(max(servo.history), 110)
        self.assertIn("Arrêt sécurité anti-torsion", buf.getvalue())

    def test_finds_adjusted_rest_angle_in_short_window(self) -> None:
        from banc_test.calibration_runner import find_reliable_insert_angle

        class _Servo:
            def __init__(self) -> None:
                self.angle = 90
                self.history: list[int] = []

            def set_angle(self, angle: int) -> int:
                self.angle = angle
                self.history.append(angle)
                return angle

        class _Reader:
            def __init__(self, servo: _Servo) -> None:
                self.servo = servo

            def read_state(self) -> CardState:
                # Lisible dès 93° au repos, mais perdue à 90°..92°
                readable = self.servo.angle >= 93
                return CardState(readable=readable, atr="3B" if readable else "")

        servo = _Servo()
        reader = _Reader(servo)
        buf = io.StringIO()
        with redirect_stdout(buf):
            safe_insert, safe_remove, cal_rest, aborted = find_reliable_insert_angle(
                servo,
                reader,
                insert_angle=101,
                safe_remove=55,
                rest_angle=90,
                min_angle=10,
                max_angle=170,
                margin_in=2,
                max_margin_in=25,
                settle=0.0,
                max_rest_loss=4,
                max_rest_offset=8,
            )

        self.assertFalse(aborted)
        self.assertEqual(cal_rest, 93)
        self.assertEqual(safe_insert, 104)  # first_push_ok_angle (103°) + 1°
        self.assertEqual(safe_remove, 55)
        self.assertIn("Repos ajusté trouvé à", buf.getvalue())

    def test_bench_uses_calibrated_rest_angle_for_insert_and_rest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cal_path = Path(tmp) / "calibration.json"
            store = CalibrationStore(cal_path)
            store.save_slot(
                1,
                SlotCalibration(
                    reader="SMARTCARD READER (1)",
                    insert_angle=101,
                    remove_angle=82,
                    safe_insert_angle=104,
                    safe_remove_angle=61,
                    rest_angle=93,
                    margin_in=3,
                    margin_out=21,
                    verified=True,
                    verify_cycles=10,
                ),
            )
            loaded = store.load_slot(1)
            self.assertEqual(loaded.rest_angle, 93)
            self.assertEqual(loaded.effective_rest_angle, 93)

            servo = FakeServo()
            reader = ScriptedReader([CardState(False), CardState(True, "3B"), CardState(True, "3B"), CardState(True, "3B")])
            bench = BenchController(slot=1, servo=servo, reader=reader, store=store)
            res_in = bench.insert_card(settle=0.0, rest_settle=0.0)
            self.assertTrue(res_in.ok)
            # Poussée à 104° puis retour repos calibré à 93° (pas 90°)
            self.assertEqual(servo.angles[-2:], [104, 93])

            res_rest = bench.rest(settle=0.0)
            self.assertEqual(res_rest.used_angle, 93)
            self.assertEqual(servo.angles[-1], 93)

    def test_succeeds_if_rest_holds_before_max_rest_loss(self) -> None:
        from banc_test.calibration_runner import find_reliable_insert_angle

        class _Servo:
            def __init__(self) -> None:
                self.angle = 90
                self.max_pushed = 0

            def set_angle(self, angle: int) -> int:
                self.angle = angle
                if angle <= 60:
                    self.max_pushed = 0
                elif angle > self.max_pushed:
                    self.max_pushed = angle
                return angle

        class _Reader:
            def __init__(self, servo: _Servo) -> None:
                self.servo = servo

            def read_state(self) -> CardState:
                if self.servo.angle <= 60:
                    return CardState(readable=False, atr="")
                if self.servo.angle == 90:
                    # Tient au repos dès qu'on a poussé jusqu'à 109° (soit après 2 pertes à 107° et 108°)
                    ok = self.servo.max_pushed >= 109
                    return CardState(readable=ok, atr="3B" if ok else "")
                return CardState(readable=True, atr="3B")

        servo = _Servo()
        reader = _Reader(servo)
        buf = io.StringIO()
        with redirect_stdout(buf):
            safe_insert, safe_remove, cal_rest, aborted = find_reliable_insert_angle(
                servo,
                reader,
                insert_angle=105,
                safe_remove=55,
                rest_angle=90,
                min_angle=10,
                max_angle=170,
                margin_in=2,
                max_margin_in=25,
                settle=0.0,
                max_rest_loss=4,
            )

        self.assertFalse(aborted)
        self.assertEqual(cal_rest, 90)
        self.assertEqual(safe_insert, 110)  # 109° + 1° de sécurité
        self.assertEqual(safe_remove, 55)

    def test_ensure_readable_start_angle_pre_inserts_when_card_pulled_back(self) -> None:
        from banc_test.calibration_runner import ensure_readable_start_angle

        class _Servo:
            def __init__(self) -> None:
                self.angle = 90

            def set_angle(self, angle: int) -> int:
                self.angle = angle
                return angle

        class _Reader:
            def __init__(self, servo: _Servo) -> None:
                self.servo = servo

            def read_state(self) -> CardState:
                ok = self.servo.angle >= 94
                return CardState(readable=ok, atr="3B" if ok else "")

        servo = _Servo()
        reader = _Reader(servo)
        buf = io.StringIO()
        with redirect_stdout(buf):
            res = ensure_readable_start_angle(
                servo, reader, start_angle=90, max_angle=170, max_probe_offset=25, settle=0.0
            )
        self.assertEqual(res, 94)
        self.assertIn("Contact retrouvé à", buf.getvalue())

    def test_ensure_readable_start_angle_returns_none_if_unreachable(self) -> None:
        from banc_test.calibration_runner import ensure_readable_start_angle

        servo = FakeServo()
        reader = ScriptedReader([CardState(False)])
        buf = io.StringIO()
        with redirect_stdout(buf):
            res = ensure_readable_start_angle(
                servo, reader, start_angle=90, max_angle=170, max_probe_offset=5, settle=0.0
            )
        self.assertIsNone(res)
        self.assertEqual(servo.angles, [91, 92, 93, 94, 95])

    def test_jog_rest_angle_with_arrow_keys(self) -> None:
        from banc_test.calibration_runner import jog_rest_angle

        servo = FakeServo()
        reader = ScriptedReader([CardState(False), CardState(False), CardState(True, "3B")])
        keys = iter(["LEFT", "RIGHT", "UP", "DOWN", "RIGHT", "ENTER"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            final_angle = jog_rest_angle(
                servo,
                reader,
                initial_angle=90,
                min_angle=10,
                max_angle=170,
                settle=0.0,
                key_fn=lambda: next(keys),
            )
        # 90 -> -1 (89) -> +1 (90) -> +5 (95) -> -5 (90) -> +1 (91) -> ENTER
        self.assertEqual(final_angle, 91)
        self.assertEqual(servo.angles, [90, 89, 90, 95, 90, 91])


if __name__ == "__main__":
    unittest.main()
