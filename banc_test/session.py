"""Session persistante NDJSON (`stdin`/`stdout`) sans reset DTR entre les commandes.

Permet à un automate de test (ex. Cucumber/TypeScript) d'ouvrir l'Arduino UNO R3 une seule
fois en `BeforeAll`, puis d'enchaîner les commandes (`tear`, `insert`, `remove`, `partial`,
`glitch`, `state`, `ensure`, `sync`, `abort`, `reset_state`) avec une latence série < 10 ms.

Retour d'information (champs additifs, jamais de changement du contrat) : `present` /
`present_checked` / `presence_matches` (lecture PC/SC non intrusive APRÈS le mouvement, uniquement sur
demande en session : `"check_presence": true` et `settle_s`, pour ne pas retarder les réponses), `started_ts_ms`, `contact_ts_ms` / `loss_ts_ms` (ESTIMATIONS issues de la calibration).
`wait_presence` (`{"cmd":"wait_presence","state":"INSERTED","timeout_ms":10000}`) BLOQUE la boucle
de session pendant l'attente (plafonnée à 60 000 ms) et ne bouge jamais le servo. `tear` accepte
`after_contact_ms` (délai relatif au dernier contact estimé de la fente, mémorisé par la session).

`sync` (`{"cmd":"sync"}`, option `"check": true` pour un diagnostic sans écriture) aligne l'état
théorique de l'UNO sur la présence réelle de la carte vue par PC/SC, sans mouvement du servo.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any, Optional, TextIO

from banc_test import __version__
from banc_test.bench import (
    MAX_WAIT_PRESENCE_MS,
    ActionResult,
    BenchController,
    feedback_fields,
    resolve_check_presence,
    state_is_consistent,
    wait_for_presence,
    DEFAULT_PRESENCE_SETTLE_S,
)
from banc_test.config import CalibrationStore
from banc_test.hardware.reader import SmartCardReader
from banc_test.hardware.servo import ServoDriver


class NoContactReference(RuntimeError):
    """`tear` avec `after_contact_ms` alors qu'aucun contact (insert/glitch/ensure INSERTED) n'est connu."""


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
    payload.update(feedback_fields(res))
    if req_id is not None:
        payload["id"] = req_id
    return payload


def _ready_presence(slot: int, theoretical: str) -> dict[str, Any]:
    """`real_presence` / `in_sync` de l'événement `ready` (lecture stricte non intrusive, jamais d'exception)."""
    try:
        present = bool(SmartCardReader(slot=slot).is_card_present_strict())
    except Exception as exc:
        return {
            "real_presence": None,
            "in_sync": None,
            "presence_error": f"{exc.__class__.__name__}: {exc}"[:160],
        }
    in_sync = state_is_consistent(present, theoretical)
    out: dict[str, Any] = {"real_presence": present, "in_sync": in_sync}
    if not in_sync:
        out["sync_hint"] = 'envoyez {"cmd":"sync"} (ou lancez `banc-cv sync`)'
    return out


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
    contacts: dict[int, int] = {}  # dernier contact estimé (epoch ms) par fente, pour `tear.after_contact_ms`

    def _track_contact(slot: int, res: ActionResult) -> None:
        """Mémorise/oublie la référence de contact d'une fente selon le résultat de l'action."""
        if res.skipped:
            return
        if res.action in ("insert", "glitch"):
            if res.ok and res.contact_ts_ms is not None:
                contacts[slot] = res.contact_ts_ms
            else:
                contacts.pop(slot, None)
        elif res.action in ("remove", "tear", "partial"):
            contacts.pop(slot, None)

    def _presence_opts(req: dict[str, Any], default: bool) -> dict[str, Any]:
        explicit = req.get("check_presence")
        return {
            "check_presence": resolve_check_presence(None if explicit is None else bool(explicit), default),
            "presence_settle_s": float(req.get("settle_s", DEFAULT_PRESENCE_SETTLE_S)),
        }

    try:
        drv.open()
        init_state = drv.state()
        slots_meta = {k: v.to_dict() for k, v in store.load_all().items()}
        default_cal = slots_meta.get(f"slot_{default_slot}", {})
        cal_ready = store.is_slot_ready(default_slot)
        ready_presence = _ready_presence(default_slot, str(init_state.get("card", "UNKNOWN")))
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
                **ready_presence,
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
                    contacts.pop(slot, None)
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
                    if sres.changed:
                        contacts.pop(slot, None)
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

                if cmd in ("wait_presence", "wait-presence"):
                    want = str(req.get("state", "")).strip().upper()
                    if want not in ("INSERTED", "REMOVED"):
                        raise ValueError("wait_presence : `state` doit valoir INSERTED ou REMOVED.")
                    req_timeout = int(req.get("timeout_ms", 10_000))
                    if req_timeout < 0:
                        raise ValueError("wait_presence : `timeout_ms` doit être positif.")
                    timeout_ms = min(req_timeout, MAX_WAIT_PRESENCE_MS)
                    wreader = SmartCardReader(slot=slot)
                    wreader.resolve(allow_positional_fallback=False)  # fente introuvable : erreur claire
                    wres = wait_for_presence(wreader, want, timeout_ms, int(req.get("poll_ms", 50)))
                    resp = {
                        "ok": wres.reached,
                        "action": "wait_presence",
                        "slot": slot,
                        "state": wres.state,
                        "reached": wres.reached,
                        "real_state": wres.real_state,
                        "waited_ms": wres.waited_ms,
                        "timeout_ms": wres.timeout_ms,
                        "poll_ms": wres.poll_ms,
                        "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                        "ts_ms": _now_ms(),
                    }
                    if req_timeout > MAX_WAIT_PRESENCE_MS:
                        resp["timeout_capped"] = True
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
                    res = bench.observe(
                        lambda: bench.insert_card(
                            max_retry_deg=int(req.get("max_retry_deg", 3)),
                            extra_deg=int(req.get("extra_deg", 0)),
                            settle=float(req.get("settle", 0.35 if not use_reader else 0.6)),
                            rest_settle=float(req.get("rest_settle", 0.2 if not use_reader else 0.35)),
                            return_to_rest=bool(req.get("return_to_rest", True)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "remove":
                    res = bench.observe(
                        lambda: bench.remove_card(
                            max_retry_deg=int(req.get("max_retry_deg", 2)),
                            extra_deg=int(req.get("extra_deg", 0)),
                            settle=float(req.get("settle", 0.25 if not use_reader else 0.45)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "tear":
                    after_contact = req.get("after_contact_ms")
                    delay = int(req.get("delay_ms", 0))
                    contact_ref: Optional[int] = None
                    if after_contact is not None:
                        if "delay_ms" in req:
                            raise ValueError("tear : `after_contact_ms` et `delay_ms` sont mutuellement exclusifs.")
                        after_contact = int(after_contact)
                        if not 0 <= after_contact <= MAX_WAIT_PRESENCE_MS:
                            raise ValueError(
                                f"tear : `after_contact_ms` doit être compris entre 0 et {MAX_WAIT_PRESENCE_MS} ms."
                            )
                        contact_ref = contacts.get(slot)
                        if contact_ref is None:
                            raise NoContactReference(
                                f"tear after_contact_ms : aucun contact connu pour la fente {slot} "
                                "(insert/glitch/ensure INSERTED requis dans cette session, avec timings calibrés)."
                            )
                        delay = max(0, after_contact - (_now_ms() - contact_ref))
                    res = bench.observe(
                        lambda: bench.tear_card(
                            delay_ms=delay,
                            extra_deg=int(req.get("extra_deg", 0)),
                            wait=bool(req.get("wait", True)),
                            settle=float(req.get("settle", 0.0)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    if res.armed:
                        contacts.pop(slot, None)
                    payload = _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id)
                    if after_contact is not None:
                        payload["after_contact_ms"] = after_contact
                        payload["delay_ms"] = delay
                        payload["contact_ref_ts_ms"] = contact_ref
                    _write_ndjson(writer_out, payload)
                    continue

                if cmd == "partial":
                    res = bench.observe(
                        lambda: bench.partial_insert(
                            offset_deg=int(req.get("offset_deg", 3)),
                            settle=float(req.get("settle", 0.2 if not use_reader else 0.35)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "glitch":
                    res = bench.observe(
                        lambda: bench.glitch_card(
                            hold_ms=int(req.get("hold_ms", 250)),
                            extra_deg=int(req.get("extra_deg", 0)),
                            settle=float(req.get("settle", 0.0 if not use_reader else 0.25)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "ensure":
                    res = bench.observe(
                        lambda: bench.ensure_state(
                            str(req.get("state", "INSERTED")),
                            force=bool(req.get("force", False)),
                            extra_deg=int(req.get("extra_deg", 0)),
                        ),
                        **_presence_opts(req, False),
                    )
                    _track_contact(slot, res)
                    _write_ndjson(writer_out, _result_to_payload(res, slot=slot, port=drv.port, req_id=req_id))
                    continue

                if cmd == "rest":
                    res = bench.observe(
                        lambda: bench.rest(settle=float(req.get("settle", 0.2 if not use_reader else 0.35))),
                        **_presence_opts(req, False),
                    )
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
