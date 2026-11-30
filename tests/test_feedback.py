"""Retour d'information automate : présence réelle, dates estimées, `ready`, `status`, `wait-presence`, `tear after_contact_ms`."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from banc_test import cli
from banc_test.bench import BenchController, WaitResult, expected_presence, wait_for_presence
from banc_test.bench import ActionResult
from banc_test.config import CalibrationStore, SlotCalibration, TimingMetrics
from banc_test.hardware.reader import ReaderNotFoundError, ReaderStatusError
from banc_test.session import run_session

T0 = 1_700_000_000_000


class _Servo:
    def set_rest_angle(self, angle: int) -> bool:
        return True

    def __init__(self, card: str = "REMOVED") -> None:
        self.port = "/dev/cu.fake"
        self.card = card
        self.opened = 0
        self.angles: list[int] = []
        self.tears: list[tuple] = []
        self.events: list[str] = []

    def open(self):
        self.opened += 1
        self.events.append("open")
        return self

    def close(self) -> None:
        return None

    def __enter__(self):
        return self.open()

    def __exit__(self, *a):
        return None

    def state(self) -> dict:
        return {"card": self.card, "angle": 90, "attached": False, "pending": False, "uptime_ms": 1}

    def status(self) -> dict:
        return self.state()

    def ping(self) -> bool:
        return True

    def set_angle(self, angle: int) -> int:
        self.angles.append(angle)
        self.events.append("move")
        return angle

    def rest(self) -> int:
        return self.set_angle(90)

    def set_card_state(self, state: str, *, strict: bool = False) -> str:
        self.card = state.upper()
        return self.card

    def tear(self, angle: int, delay_ms: int = 0, wait: bool = True) -> dict:
        self.tears.append((angle, delay_ms, wait))
        self.events.append("move")
        armed = delay_ms > 0 and not wait
        if not armed:
            self.card = "REMOVED"
        return {"angle": angle, "delay_ms": delay_ms, "armed": armed, "executed": not armed, "elapsed_ms": delay_ms}

    def glitch(self, **kw) -> dict:
        self.events.append("move")
        return {}

    def abort(self) -> bool:
        return False


class _Reader:
    """Double de SmartCardReader (lecture stricte) ; `presents` = réponses successives, `error` = exception levée."""

    def __init__(self, *presents: bool, error: Exception | None = None, log: list | None = None) -> None:
        self.presents = list(presents) or [True]
        self.error = error
        self.name = "SMARTCARD READER (1)"
        self.log = log
        self.calls = 0

    def resolve(self, *, allow_positional_fallback: bool = True) -> str:
        if isinstance(self.error, ReaderNotFoundError):
            raise self.error
        return self.name

    def is_card_present_strict(self) -> bool:
        self.calls += 1
        if self.log is not None:
            self.log.append("read")
        if self.error is not None:
            raise self.error
        return self.presents.pop(0) if len(self.presents) > 1 else self.presents[0]


def _cal(timings: TimingMetrics | None = None) -> SlotCalibration:
    return SlotCalibration(
        reader="SMARTCARD READER (1)",
        insert_angle=94,
        remove_angle=84,
        safe_insert_angle=97,
        safe_remove_angle=63,
        margin_in=3,
        margin_out=21,
        verified=True,
        verify_cycles=10,
        timings=timings,
    )


TIMINGS = TimingMetrics(remove_normal_ms=300, remove_fast_ms=120, insert_ms=400, samples=5)


class _CalMixin(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cal = Path(self.tmp.name) / "calibration.json"
        CalibrationStore(self.cal).save_slot(1, _cal(TIMINGS))
        self.store = CalibrationStore(self.cal)

    def _bench(self, servo: _Servo) -> BenchController:
        return BenchController(slot=1, servo=servo, store=self.store, use_reader=False)  # type: ignore[arg-type]


class PresenceMatrixTests(_CalMixin):
    def _run(self, action: str, present: bool, **kw):
        servo = _Servo(card=kw.pop("card", "REMOVED"))
        bench = self._bench(servo)
        calls = {
            "insert": bench.insert_card,
            "remove": bench.remove_card,
            "tear": bench.tear_card,
            "partial": bench.partial_insert,
            "glitch": bench.glitch_card,
            "rest": bench.rest,
        }
        with patch("banc_test.bench.SmartCardReader", return_value=_Reader(present)), patch("banc_test.bench.time.sleep"):
            return bench.observe(calls[action], check_presence=True, presence_settle_s=0.3)

    def test_matrix(self) -> None:
        expected = {"insert": True, "glitch": True, "remove": False, "tear": False, "partial": False}
        for action, want in expected.items():
            for present in (True, False):
                with self.subTest(action=action, present=present):
                    res = self._run(action, present)
                    self.assertTrue(res.ok)
                    self.assertTrue(res.present_checked)
                    self.assertEqual(res.present, present)
                    self.assertEqual(res.presence_matches, present == want)

    def test_rest_is_undetermined(self) -> None:
        res = self._run("rest", True)
        self.assertTrue(res.present_checked)
        self.assertIsNone(res.presence_matches)

    def test_ensure_follows_target_state(self) -> None:
        for target, present, ok in [("INSERTED", True, True), ("INSERTED", False, False), ("REMOVED", False, True), ("PARTIAL", True, False)]:
            with self.subTest(target=target, present=present):
                servo = _Servo(card="UNKNOWN")
                bench = self._bench(servo)
                with patch("banc_test.bench.SmartCardReader", return_value=_Reader(present)), patch("banc_test.bench.time.sleep"):
                    res = bench.observe(lambda: bench.ensure_state(target), check_presence=True)
                self.assertEqual(res.presence_matches, ok)

    def test_ensure_skipped_uses_theoretical_state_without_settle(self) -> None:
        servo = _Servo(card="INSERTED")
        bench = self._bench(servo)
        with patch("banc_test.bench.SmartCardReader", return_value=_Reader(True)), patch("banc_test.bench.time.sleep") as sl:
            res = bench.observe(lambda: bench.ensure_state("INSERTED"), check_presence=True)
        self.assertTrue(res.skipped)
        self.assertTrue(res.presence_matches)
        sl.assert_not_called()
        self.assertEqual(servo.angles, [])

    def test_settle_applied_then_read_after_movement(self) -> None:
        servo = _Servo()
        log: list = []
        bench = self._bench(servo)
        servo_events = servo.events
        rd = _Reader(True, log=servo_events)
        with patch("banc_test.bench.SmartCardReader", return_value=rd), patch("banc_test.bench.time.sleep") as sl:
            bench.observe(bench.rest, check_presence=True, presence_settle_s=0.42)
        # le dernier sleep est la stabilisation, la lecture vient après tout mouvement
        self.assertEqual(sl.call_args_list[-1].args, (0.42,))
        self.assertEqual(servo_events, ["move", "read"])

    def test_pcsc_error_gives_null_and_keeps_ok(self) -> None:
        for err in (ReaderStatusError("service arrêté"), ReaderNotFoundError("introuvable")):
            with self.subTest(err=type(err).__name__):
                servo = _Servo()
                bench = self._bench(servo)
                with patch("banc_test.bench.SmartCardReader", return_value=_Reader(error=err)), patch("banc_test.bench.time.sleep"):
                    res = bench.observe(bench.insert_card, check_presence=True)
                self.assertTrue(res.ok)
                self.assertIsNone(res.present)
                self.assertFalse(res.present_checked)
                self.assertIsNone(res.presence_matches)
                self.assertIn(type(err).__name__, res.presence_error)

    def test_disabled_never_touches_reader(self) -> None:
        servo = _Servo()
        bench = self._bench(servo)
        with patch("banc_test.bench.SmartCardReader", side_effect=AssertionError("PC/SC touché")):
            res = bench.observe(bench.insert_card, check_presence=False)
        self.assertFalse(res.present_checked)
        self.assertIsNone(res.present)

    def test_armed_tear_is_not_read(self) -> None:
        servo = _Servo()
        bench = self._bench(servo)
        with patch("banc_test.bench.SmartCardReader", side_effect=AssertionError("PC/SC touché")):
            res = bench.observe(lambda: bench.tear_card(delay_ms=500, wait=False), check_presence=True)
        self.assertTrue(res.armed)
        self.assertFalse(res.present_checked)

    def test_expected_presence_helper(self) -> None:
        base = dict(ok=True, target_angle=0, used_angle=0, extra_deg=0, readable=None)
        self.assertIsNone(expected_presence(ActionResult(action="rest", **base)))


class TimestampTests(_CalMixin):
    def _observe(self, name: str, servo: _Servo | None = None, **kw):
        servo = servo or _Servo()
        bench = self._bench(servo)
        with patch("banc_test.bench._now_ms", return_value=T0):
            return bench.observe(lambda: getattr(bench, name)(**kw))

    def test_insert_contact_from_estimated_cutoff(self) -> None:
        res = self._observe("insert_card")
        self.assertEqual(res.started_ts_ms, T0)
        self.assertEqual(res.contact_ts_ms, T0 + res.estimated_cutoff_ms)
        self.assertEqual(res.contact_ts_ms, T0 + 400)
        self.assertIsNone(res.loss_ts_ms)

    def test_remove_and_tear_loss(self) -> None:
        r = self._observe("remove_card")
        self.assertEqual(r.loss_ts_ms, T0 + r.estimated_cutoff_ms)
        t = self._observe("tear_card", delay_ms=1000)
        self.assertEqual(t.estimated_cutoff_ms, 1120)
        self.assertEqual(t.loss_ts_ms, T0 + 1120)

    def test_glitch_both_dates(self) -> None:
        g = self._observe("glitch_card", hold_ms=250)
        self.assertEqual(g.loss_ts_ms, T0 + 120)
        self.assertEqual(g.contact_ts_ms, T0 + 120 + 250 + 400)

    def test_unknown_timings_give_null(self) -> None:
        CalibrationStore(self.cal).save_slot(1, _cal(None))
        res = self._observe("insert_card")
        self.assertIsNone(res.contact_ts_ms)
        g = self._observe("glitch_card")
        self.assertIsNone(g.contact_ts_ms)
        self.assertIsNone(g.loss_ts_ms)


class CliTests(_CalMixin):
    def _run(self, argv: list[str], servo: _Servo, rd: _Reader, env: dict | None = None):
        out, err = io.StringIO(), io.StringIO()
        with patch("banc_test.bench.ServoDriver", return_value=servo), patch(
            "banc_test.bench.SmartCardReader", return_value=rd
        ), patch("banc_test.cli.SmartCardReader", return_value=rd), patch("banc_test.bench.time.sleep"), patch(
            "banc_test.cli.time.sleep"
        ), patch.dict("os.environ", env or {}), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv + ["--calibration", str(self.cal)])
        return code, out.getvalue()

    def _json(self, out: str) -> dict:
        return json.loads(out.strip().splitlines()[-1])

    def test_insert_machine_has_presence_and_dates(self) -> None:
        code, out = self._run(["insert", "--machine"], _Servo(), _Reader(True))
        p = self._json(out)
        self.assertEqual(code, 0)
        self.assertIs(p["present"], True)
        self.assertIs(p["present_checked"], True)
        self.assertIs(p["presence_matches"], True)
        self.assertEqual(p["contact_ts_ms"], p["started_ts_ms"] + p["estimated_cutoff_ms"])
        self.assertNotIn("loss_ts_ms", p)
        self.assertIsNone(p["readable"])  # champs existants inchangés
        self.assertIs(p["reader_checked"], False)

    def test_presence_mismatch_does_not_change_exit_code(self) -> None:
        code, out = self._run(["remove", "--machine"], _Servo(), _Reader(True))
        p = self._json(out)
        self.assertEqual(code, 0)
        self.assertTrue(p["ok"])
        self.assertIs(p["presence_matches"], False)

    def test_pcsc_error_keeps_exit_code_and_ok(self) -> None:
        code, out = self._run(["insert", "--machine"], _Servo(), _Reader(error=ReaderStatusError("KO")))
        p = self._json(out)
        self.assertEqual(code, 0)
        self.assertTrue(p["ok"])
        self.assertIsNone(p["present"])
        self.assertIs(p["present_checked"], False)
        self.assertIn("ReaderStatusError", p["presence_error"])

    def test_defaults_and_flags(self) -> None:
        for argv, env, checked in [
            (["insert", "--machine"], None, True),
            (["insert", "--machine", "--no-check-presence"], None, False),
            (["insert", "--machine"], {"BANC_CV_CHECK_PRESENCE": "0"}, False),
            (["insert", "--machine", "--check-presence"], {"BANC_CV_CHECK_PRESENCE": "0"}, True),
            (["ensure", "INSERTED", "--force", "--machine"], None, True),
            (["tear", "--machine"], None, False),
            (["tear", "--machine", "--check-presence"], None, True),
            (["partial", "--machine"], None, False),
            (["glitch", "--machine"], None, False),
            (["glitch", "--machine", "--check-presence"], None, True),
            (["rest", "--machine"], None, False),
            (["rest", "--machine", "--check-presence"], None, True),
        ]:
            with self.subTest(argv=argv, env=env):
                code, out = self._run(argv, _Servo(), _Reader(True), env)
                self.assertEqual(code, 0)
                self.assertIs(self._json(out)["present_checked"], checked)

    def test_settle_option_is_used(self) -> None:
        out = io.StringIO()
        with patch("banc_test.bench.ServoDriver", return_value=_Servo()), patch(
            "banc_test.bench.SmartCardReader", return_value=_Reader(True)
        ), patch("banc_test.bench.time.sleep") as sl, redirect_stdout(out):
            cli.main(["remove", "--machine", "--settle", "0.9", "--calibration", str(self.cal)])
        self.assertIn(0.9, [c.args[0] for c in sl.call_args_list])

    def test_glitch_json_has_both_dates(self) -> None:
        _, out = self._run(["glitch", "--machine", "--hold-ms", "100"], _Servo(), _Reader(True))
        p = self._json(out)
        self.assertEqual(p["contact_ts_ms"] - p["loss_ts_ms"], 100 + 400)

    def test_servo_opened_before_any_pcsc_read(self) -> None:
        servo = _Servo()
        rd = _Reader(True, log=servo.events)
        self._run(["insert", "--machine"], servo, rd)
        self.assertEqual(servo.events[0], "open")
        self.assertEqual(servo.events[-1], "read")


class StatusTests(_CalMixin):
    def _status(self, argv, servo: _Servo, rd: _Reader):
        out = io.StringIO()
        with patch("banc_test.cli.ServoDriver", return_value=servo), patch(
            "banc_test.cli.SmartCardReader", side_effect=lambda slot=1, **k: rd
        ), redirect_stdout(out):
            code = cli.main(argv + ["--calibration", str(self.cal)])
        return code, out.getvalue()

    def test_machine_status_has_presence_and_in_sync_per_slot(self) -> None:
        CalibrationStore(self.cal).save_slot(2, _cal(TIMINGS))
        code, out = self._status(["status", "--machine"], _Servo(card="INSERTED"), _Reader(True))
        p = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(code, 0)
        self.assertEqual(p["presence"], {"1": True, "2": True})
        self.assertEqual(p["in_sync"], {"1": True, "2": True})
        self.assertIs(p["reader_checked"], False)
        self.assertEqual(p["readers"], [])

    def test_out_of_sync_and_errors_are_null(self) -> None:
        _, out = self._status(["status", "--machine"], _Servo(card="REMOVED"), _Reader(True))
        p = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(p["in_sync"], {"1": False})
        code, out = self._status(["status", "--machine"], _Servo(), _Reader(error=ReaderStatusError("KO")))
        p = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(code, 0)
        self.assertEqual(p["presence"], {"1": None})
        self.assertEqual(p["in_sync"], {"1": None})
        self.assertIn("1", p["presence_errors"])

    def test_text_line(self) -> None:
        _, out = self._status(["status", "--no-color", "--no-reader"], _Servo(card="REMOVED"), _Reader(True))
        self.assertIn("Présence réelle", out)
        self.assertIn("fente 1 = carte présente", out)
        self.assertIn("DÉSYNCHRONISÉ", out)


class WaitPresenceTests(unittest.TestCase):
    def test_reached_immediately_and_after_polls(self) -> None:
        t = [0.0]

        def clock() -> float:
            return t[0]

        def sleep(s: float) -> None:
            t[0] += s

        res = wait_for_presence(_Reader(False, False, True), "inserted", 1000, 50, clock=clock, sleep=sleep)
        self.assertTrue(res.reached)
        self.assertEqual(res.waited_ms, 100)
        self.assertEqual(res.real_state, "INSERTED")

    def test_timeout(self) -> None:
        t = [0.0]
        res = wait_for_presence(
            _Reader(False), "INSERTED", 200, 50, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s)
        )
        self.assertFalse(res.reached)
        self.assertEqual(res.real_state, "REMOVED")
        self.assertEqual(res.waited_ms, 200)

    def test_cli_exit_codes_and_servo_never_opened(self) -> None:
        servo = _Servo()
        for argv, rd, code, reached in [
            (["wait-presence", "INSERTED", "--machine"], _Reader(True), 0, True),
            (["wait-presence", "INSERTED", "--machine", "--timeout-s", "0"], _Reader(False), 1, False),
            (["wait-presence", "removed", "--machine"], _Reader(error=ReaderStatusError("KO")), 2, False),
            (["wait-presence", "removed", "--machine"], _Reader(error=ReaderNotFoundError("absent")), 2, False),
        ]:
            with self.subTest(argv=argv):
                out = io.StringIO()
                with patch("banc_test.bench.ServoDriver", return_value=servo), patch(
                    "banc_test.cli.ServoDriver", return_value=servo
                ), patch("banc_test.cli.SmartCardReader", return_value=rd), redirect_stdout(out):
                    got = cli.main(argv)
                p = json.loads(out.getvalue().strip().splitlines()[-1])
                self.assertEqual(got, code)
                self.assertEqual(p["exit_code"], code)
                self.assertIs(p["reached"], reached)
                self.assertEqual(p["action"], "wait_presence")
                if code != 2:
                    self.assertIn("waited_ms", p)
                    self.assertIn("real_state", p)
                    self.assertNotIn("error", p)
                else:
                    self.assertIn("error_type", p)
        self.assertEqual(servo.opened, 0)
        self.assertEqual(servo.angles, [])

    def test_cli_text(self) -> None:
        out = io.StringIO()
        with patch("banc_test.cli.SmartCardReader", return_value=_Reader(True)), redirect_stdout(out):
            self.assertEqual(cli.main(["wait-presence", "INSERTED", "--no-color"]), 0)
        self.assertIn("Atteint", out.getvalue())


class SessionTests(_CalMixin):
    def _session(self, lines: list[str], servo: _Servo, rd: _Reader, now=None):
        out = io.StringIO()
        reqs = "\n".join(lines + ['{"cmd":"quit"}']) + "\n"
        patches = [
            patch("banc_test.bench.SmartCardReader", return_value=rd),
            patch("banc_test.session.SmartCardReader", return_value=rd),
            patch("banc_test.bench.time.sleep"),
        ]
        if now is not None:
            bench_now, session_now = now  # horloges simulées : début de l'action (bench) / réception d'une requête (session)
            patches += [patch("banc_test.bench._now_ms", return_value=bench_now), patch("banc_test.session._now_ms", return_value=session_now)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        run_session(servo=servo, calibration_path=str(self.cal), in_stream=io.StringIO(reqs), out_stream=out)
        return [json.loads(l) for l in out.getvalue().strip().splitlines()]

    def test_ready_in_sync_and_out_of_sync(self) -> None:
        ready = self._session([], _Servo(card="INSERTED"), _Reader(True))[0]
        self.assertIs(ready["real_presence"], True)
        self.assertIs(ready["in_sync"], True)
        self.assertNotIn("sync_hint", ready)
        ready = self._session([], _Servo(card="REMOVED"), _Reader(True))[0]
        self.assertIs(ready["in_sync"], False)
        self.assertIn("sync", ready["sync_hint"])
        ready = self._session([], _Servo(card="PARTIAL"), _Reader(False))[0]
        self.assertIs(ready["in_sync"], True)
        ready = self._session([], _Servo(card="UNKNOWN"), _Reader(False))[0]
        self.assertIs(ready["in_sync"], False)

    def test_ready_pcsc_error_is_null_without_exception(self) -> None:
        servo = _Servo(card="INSERTED")
        ready = self._session([], servo, _Reader(error=ReaderStatusError("KO")))[0]
        self.assertTrue(ready["ok"])
        self.assertIsNone(ready["real_presence"])
        self.assertIsNone(ready["in_sync"])
        self.assertNotIn("sync_hint", ready)
        self.assertEqual(servo.card, "INSERTED")  # jamais de correction automatique

    def test_action_presence_and_check_presence_false(self) -> None:
        lines = [
            '{"id":1,"cmd":"insert","check_presence":true}',
            '{"id":2,"cmd":"remove","check_presence":false}',
            '{"id":3,"cmd":"tear","check_presence":true,"settle_s":0.1}',
        ]
        by = {l["id"]: l for l in self._session(lines, _Servo(), _Reader(True)) if "id" in l}
        self.assertIs(by[1]["present"], True)
        self.assertIs(by[1]["presence_matches"], True)
        self.assertIs(by[2]["present_checked"], False)
        self.assertIsNone(by[2]["present"])
        self.assertIs(by[3]["present_checked"], True)
        self.assertIs(by[3]["presence_matches"], False)
        self.assertIn("started_ts_ms", by[1])
        self.assertIn("loss_ts_ms", by[2])

    def test_session_pcsc_error_keeps_ok(self) -> None:
        resp = self._session(
            ['{"id":1,"cmd":"insert","check_presence":true}'], _Servo(), _Reader(error=ReaderStatusError("KO"))
        )
        r = [l for l in resp if l.get("id") == 1][0]
        self.assertTrue(r["ok"])
        self.assertIsNone(r["present"])
        self.assertIn("presence_error", r)

    def test_session_does_not_read_presence_nor_wait_by_default(self) -> None:
        """Non-régression : sans option, la session ne lit pas PC/SC et ne retarde pas sa réponse
        (un automate qui enchaîne `insert` puis `tear` compte sur ce timing)."""
        rd = _Reader(True)
        out = io.StringIO()
        reqs = "\n".join(
            ['{"id":1,"cmd":"insert"}', '{"id":2,"cmd":"remove"}', '{"id":3,"cmd":"ensure","state":"INSERTED"}', '{"cmd":"quit"}']
        ) + "\n"
        with patch("banc_test.bench.SmartCardReader", return_value=rd), patch(
            "banc_test.session.SmartCardReader", return_value=rd
        ), patch("banc_test.bench.time.sleep") as slept:
            run_session(servo=_Servo(), calibration_path=str(self.cal), in_stream=io.StringIO(reqs), out_stream=out)
        by = {json.loads(l).get("id"): json.loads(l) for l in out.getvalue().splitlines() if '"id"' in l}
        for i in (1, 2, 3):
            self.assertIs(by[i]["present_checked"], False, f"requête {i}")
            self.assertIsNone(by[i]["present"], f"requête {i}")
            self.assertNotIn("presence_error", by[i])
        presence_settles = [c for c in slept.call_args_list if c.args and c.args[0] == 0.3]
        self.assertEqual(presence_settles, [], "la session ne doit pas attendre la stabilisation de présence par défaut")

    def test_wait_presence_command_and_cap(self) -> None:
        servo = _Servo()
        lines = [
            '{"id":1,"cmd":"wait_presence","state":"INSERTED","timeout_ms":500}',
            '{"id":2,"cmd":"wait_presence","state":"INSERTED","timeout_ms":999999}',
            '{"id":3,"cmd":"wait_presence","state":"BOGUS"}',
        ]
        with patch("banc_test.session.wait_for_presence") as w:
            w.return_value = WaitResult(True, "INSERTED", "INSERTED", 10, 60000, 50)
            by = {l["id"]: l for l in self._session(lines, servo, _Reader(True)) if "id" in l}
        self.assertTrue(by[1]["reached"])
        self.assertEqual(by[1]["waited_ms"], 10)
        self.assertEqual(w.call_args_list[1].args[2], 60000)
        self.assertTrue(by[2]["timeout_capped"])
        self.assertFalse(by[3]["ok"])
        self.assertEqual(servo.angles, [])

    def test_wait_presence_timeout_and_reader_error(self) -> None:
        by = {
            l["id"]: l
            for l in self._session(['{"id":1,"cmd":"wait_presence","state":"INSERTED","timeout_ms":0}'], _Servo(), _Reader(False))
            if "id" in l
        }
        self.assertFalse(by[1]["ok"])
        self.assertFalse(by[1]["reached"])
        self.assertNotIn("error", by[1])
        by = {
            l["id"]: l
            for l in self._session(
                ['{"id":1,"cmd":"wait_presence","state":"INSERTED"}'], _Servo(), _Reader(error=ReaderNotFoundError("absent"))
            )
            if "id" in l
        }
        self.assertFalse(by[1]["ok"])
        self.assertEqual(by[1]["error_type"], "ReaderNotFoundError")

    def test_tear_after_contact_uses_remaining_time(self) -> None:
        # horloge : insert à T0 (started), contact estimé T0+400 ; tear demandé à T0+1000
        servo = _Servo()
        lines = ['{"id":1,"cmd":"insert"}', '{"id":2,"cmd":"tear","after_contact_ms":1500}']
        by = {l["id"]: l for l in self._session(lines, servo, _Reader(True), now=(T0, T0 + 1000)) if "id" in l}
        self.assertEqual(by[1]["contact_ts_ms"], T0 + 400)
        self.assertEqual(by[2]["after_contact_ms"], 1500)
        self.assertEqual(by[2]["delay_ms"], 1500 - (1000 - 400))
        self.assertEqual(servo.tears[-1][1], 900)

    def test_tear_after_contact_in_the_past_gives_zero_delay(self) -> None:
        servo = _Servo()
        lines = ['{"id":1,"cmd":"insert"}', '{"id":2,"cmd":"tear","after_contact_ms":100}']
        by = {l["id"]: l for l in self._session(lines, servo, _Reader(True), now=(T0, T0 + 5000)) if "id" in l}
        self.assertEqual(by[2]["delay_ms"], 0)
        self.assertEqual(servo.tears[-1][1], 0)

    def test_tear_after_contact_without_reference_is_an_error(self) -> None:
        servo = _Servo()
        lines = [
            '{"id":1,"cmd":"tear","after_contact_ms":100}',
            '{"id":2,"cmd":"insert"}',
            '{"id":3,"cmd":"remove"}',
            '{"id":4,"cmd":"tear","after_contact_ms":100}',
        ]
        by = {l["id"]: l for l in self._session(lines, servo, _Reader(True)) if "id" in l}
        self.assertFalse(by[1]["ok"])
        self.assertEqual(by[1]["error_type"], "NoContactReference")
        self.assertEqual(by[4]["error_type"], "NoContactReference")  # contact périmé après remove
        self.assertEqual(servo.tears, [])  # jamais d'arrachage silencieux

    def test_tear_after_contact_conflicts_with_delay_ms(self) -> None:
        servo = _Servo()
        lines = ['{"id":1,"cmd":"insert"}', '{"id":2,"cmd":"tear","after_contact_ms":100,"delay_ms":50}']
        by = {l["id"]: l for l in self._session(lines, servo, _Reader(True)) if "id" in l}
        self.assertFalse(by[2]["ok"])
        self.assertEqual(by[2]["error_type"], "ValueError")
        self.assertEqual(servo.tears, [])

    def test_glitch_sets_contact_reference(self) -> None:
        servo = _Servo()
        lines = ['{"id":1,"cmd":"glitch","hold_ms":100}', '{"id":2,"cmd":"tear","after_contact_ms":50}']
        by = {l["id"]: l for l in self._session(lines, servo, _Reader(True)) if "id" in l}
        self.assertTrue(by[2]["ok"])
        self.assertEqual(by[2]["contact_ref_ts_ms"], by[1]["contact_ts_ms"])


if __name__ == "__main__":
    unittest.main()
