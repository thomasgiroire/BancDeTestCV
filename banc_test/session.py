"""Session persistante NDJSON (`stdin`/`stdout`) sans reset DTR entre les commandes.

Permet à un automate de test (ex. Cucumber/TypeScript) d'ouvrir l'Arduino UNO R3 une seule
fois en `BeforeAll`, puis d'enchaîner les commandes (`tear`, `insert`, `remove`, `partial`,
`glitch`, `state`, `ensure`, `sync`, `abort`, `reset_state`) avec une latence série < 10 ms.

`sync` (`{"cmd":"sync"}`, option `"check": true` pour un diagnostic sans écriture) aligne l'état
théorique de l'UNO sur la présence réelle de la carte vue par PC/SC, sans mouvement du servo.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any, Optional, TextIO

from banc_test import __version__
from banc_test.bench import ActionResult, BenchController
from banc_test.config import CalibrationStore
from banc_test.hardware.servo import ServoDriver


def _now_ms() -> int:
    return int(time.time() * 1000)


def _write_ndjson(out_stream: TextIO, payload: dict[str, Any]) -> None:
    out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    out_stream.flush()


def _result_to_payload(
    res: ActionResult,
    *,
    slot: int,
    port: Optional[str],
    req_id: Any = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": res.ok,
        "action": res.action,
        "slot": slot,
        "port": port,
        "reader_checked": res.reader_checked,
        "readable": res.readable,
        "atr": res.atr,
        "target_angle": res.target_angle,
        "used_angle": res.used_angle,
        "extra_deg": res.extra_deg,
        "attempts": res.attempts,
        "duration_ms": res.duration_ms,
        "theoretical_state": res.theoretical_state,
        "ts_ms": _now_ms(),
    }
    if res.estimated_cutoff_ms is not None:
        payload["estimated_cutoff_ms"] = res.estimated_cutoff_ms
    if res.armed:
        payload["armed"] = True
    if res.delay_ms:
        payload["delay_ms"] = res.delay_ms
    if res.hold_ms:
        payload["hold_ms"] = res.hold_ms
    if res.skipped:
        payload["skipped"] = True
    if req_id is not None:
        payload["id"] = req_id
    return payload


def _parse_request(raw_line: str) -> dict[str, Any]:
    stripped = raw_line.strip()
    if not stripped:
        return {}
    if stripped.startswith("{"):
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError("La requête NDJSON doit être un objet JSON.")
        return parsed
    # Mode raccourci texte (pratique en test interactif) : ex. "tear", "state", "quit"
    parts = stripped.split()
    return {"cmd": parts[0].lower()}


def run_session(
    *,
    default_slot: int = 1,
    port: Optional[str] = None,
    calibration_path: Optional[str] = None,
    use_reader: bool = False,
    servo: Optional[ServoDriver] = None,
    in_stream: Optional[TextIO] = None,
    out_stream: Optional[TextIO] = None,
) -> int:
    """Boucle principale de la session persistante NDJSON."""
    reader_in = in_stream if in_stream is not None else sys.stdin
    writer_out = out_stream if out_stream is not None else sys.stdout
    store = CalibrationStore(calibration_path)
    owns_servo = servo is None
    drv = servo or ServoDriver(port=port)

    try:
        drv.open()
        init_state = drv.state()
        slots_meta = {k: v.to_dict() for k, v in store.load_all().items()}
        default_cal = slots_meta.get(f"slot_{default_slot}", {})
        cal_ready = store.is_slot_ready(default_slot)
        _write_ndjson(
            writer_out,
            {
                "ok": True,
                "event": "ready",
                "version": __version__,
                "port": drv.port,
                "slot": default_slot,
                "reader_checked": use_reader,
                "theoretical_state": init_state.get("card", "UNKNOWN"),
                "angle": init_state.get("angle"),
                "timings": default_cal.get("timings"),
                "calibration_exists": store.exists(),
                "calibration_required": not cal_ready,
                "calibration_path": str(store.path),
                "ts_ms": _now_ms(),
            },
        )

        for raw_line in reader_in:
            if not raw_line.strip():
                continue
            req_id: Any = None
            t0 = time.monotonic()
            try:
                req = _parse_request(raw_line)
                if not req:
                    continue
                req_id = req.get("id")
                cmd = str(req.get("cmd") or req.get("action") or "").strip().lower()
                slot = int(req.get("slot", default_slot))
                bench = BenchController(
                    slot=slot,
                    servo=drv,
                    store=store,
                    use_reader=use_reader,
                )

                if cmd in ("quit", "exit", "close"):
                    resp: dict[str, Any] = {
                        "ok": True,
                        "action": "quit",
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    break

                if cmd == "ping":
                    pong = drv.ping()
                    resp = {
                        "ok": pong,
                        "action": "ping",
                        "pong": pong,
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd == "state":
                    st = bench.get_theoretical_state()
                    resp = {
                        "ok": True,
                        "action": "state",
                        "port": drv.port,
                        "theoretical_state": st.get("card", "UNKNOWN"),
                        "angle": st.get("angle"),
                        "attached": st.get("attached"),
                        "pending": st.get("pending", False),
                        "uptime_ms": st.get("uptime_ms"),
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd in ("reset_state", "reset-state"):
                    new_st = bench.reset_theoretical_state()
                    resp = {
                        "ok": True,
                        "action": "reset_state",
                        "port": drv.port,
                        "theoretical_state": new_st,
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd == "sync":
                    sres = bench.sync_state(check_only=bool(req.get("check", False)))
                    resp = {
                        "ok": sres.ok,
                        "action": "sync",
                        "slot": slot,
                        "port": drv.port,
                        "real_state": sres.real_state,
                        "previous_state": sres.previous_state,
                        "theoretical_state": sres.theoretical_state,
                        "in_sync": sres.in_sync,
                        "changed": sres.changed,
                        "check_only": sres.check_only,
                        "duration_ms": sres.duration_ms,
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd == "abort":
                    cancelled = bench.abort()
                    resp = {
                        "ok": True,
                        "action": "abort",
                        "cancelled": cancelled,
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd == "status":
                    st = drv.status()
                    slots = {k: v.to_dict() for k, v in store.load_all().items()}
                    resp = {
                        "ok": True,
                        "action": "status",
                        "version": __version__,
                        "port": drv.port,
                        "arduino": st,
                        "theoretical_state": st.get("card", "UNKNOWN"),
                        "calibration": slots,
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_id is not None:
                        resp["id"] = req_id
                    _write_ndjson(writer_out, resp)
                    continue

                if cmd == "insert":
                    res = bench.insert_card(
                        max_retry_deg=int(req.get("max_retry_deg", 3)),
                        extra_deg=int(req.get("extra_deg", 0)),
                        settle=float(req.get("settle", 0.35 if not use_reader else 0.6)),
                        rest_settle=float(req.get("rest_settle", 0.2 if not use_reader else 0.35)),
                        return_to_rest=bool(req.get("return_to_rest", True)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "remove":
                    res = bench.remove_card(
                        max_retry_deg=int(req.get("max_retry_deg", 2)),
                        extra_deg=int(req.get("extra_deg", 0)),
                        settle=float(req.get("settle", 0.25 if not use_reader else 0.45)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "tear":
                    res = bench.tear_card(
                        delay_ms=int(req.get("delay_ms", 0)),
                        extra_deg=int(req.get("extra_deg", 0)),
                        wait=bool(req.get("wait", True)),
                        settle=float(req.get("settle", 0.0)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "partial":
                    res = bench.partial_insert(
                        offset_deg=int(req.get("offset_deg", 3)),
                        settle=float(req.get("settle", 0.2 if not use_reader else 0.35)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "glitch":
                    res = bench.glitch_card(
                        hold_ms=int(req.get("hold_ms", 250)),
                        extra_deg=int(req.get("extra_deg", 0)),
                        settle=float(req.get("settle", 0.0 if not use_reader else 0.25)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "ensure":
                    res = bench.ensure_state(
                        str(req.get("state", "INSERTED")),
                        force=bool(req.get("force", False)),
                        extra_deg=int(req.get("extra_deg", 0)),
                    )
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "rest":
                    res = bench.rest(settle=float(req.get("settle", 0.2 if not use_reader else 0.35)))
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                raise ValueError(f"Commande session inconnue : '{cmd}'")
            except Exception as exc:
                is_cal_err = isinstance(exc, (FileNotFoundError, KeyError)) or (
                    isinstance(exc, ValueError) and "calibration" in str(exc).lower()
                )
                err_resp: dict[str, Any] = {
                    "ok": False,
                    "error": str(exc),
                    "error_type": "CalibrationError" if is_cal_err else exc.__class__.__name__,
                    "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                    "ts_ms": _now_ms(),
                }
                if is_cal_err:
                    err_resp["calibration_required"] = True
                    err_resp["calibration_path"] = str(store.path)
                    err_resp["exit_code"] = 3
                if req_id is not None:
                    err_resp["id"] = req_id
                _write_ndjson(writer_out, err_resp)
        return 0
    except Exception as exc:
        _write_ndjson(
            writer_out,
            {
                "ok": False,
                "event": "error",
                "error": str(exc),
                "error_type": exc.__class__.__name__,
                "ts_ms": _now_ms(),
            },
        )
        return 2
    finally:
        if owns_servo:
            drv.close()
