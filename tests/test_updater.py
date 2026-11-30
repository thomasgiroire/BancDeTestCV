"""Tests de `banc-cv update --check` et du rappel passif de nouvelle version (tout est mocké, aucun réseau)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

from banc_test import cli, updater
from banc_test.updater import UpdateCheckError, check_latest_version, maybe_notify_update

NOW = 1_800_000_000.0


def fake_release(tag: str = "v0.4.0", **extra) -> bytes:
    data = {
        "tag_name": tag,
        "html_url": f"https://github.com/{updater.REPO_SLUG}/releases/tag/{tag}",
        "prerelease": False,
        "draft": False,
    }
    data.update(extra)
    return json.dumps(data).encode()


def fetcher(body: bytes):
    calls: list[tuple[str, float]] = []

    def _fetch(url: str, timeout: float) -> bytes:
        calls.append((url, timeout))
        return body

    _fetch.calls = calls  # type: ignore[attr-defined]
    return _fetch


def failing_fetcher(message: str = "réseau coupé"):
    calls: list[str] = []

    def _fetch(url: str, timeout: float) -> bytes:
        calls.append(url)
        raise UpdateCheckError(message)

    _fetch.calls = calls  # type: ignore[attr-defined]
    return _fetch


class VersionTests(unittest.TestCase):
    def test_ordering(self) -> None:
        chain = ["0.3.0", "0.3.1", "0.4.0", "1.0.0"]
        for older, newer in zip(chain, chain[1:]):
            self.assertTrue(updater.is_newer(newer, older))
            self.assertFalse(updater.is_newer(older, newer))
        self.assertFalse(updater.is_newer("0.3.0", "0.3.0"))
        self.assertTrue(updater.is_newer("0.10.0", "0.9.0"))  # numérique, pas lexicographique

    def test_v_prefix(self) -> None:
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertTrue(updater.is_newer("v0.4.0", "0.3.0"))

    def test_invalid_and_prerelease_rejected(self) -> None:
        for bad in ("", "latest", "1.2", "v1.2.3-rc1", "1.2.3.4", "1.2.x"):
            with self.assertRaises(ValueError):
                updater.parse_version(bad)


class CheckLatestTests(unittest.TestCase):
    def test_update_available(self) -> None:
        st = check_latest_version(current_version="0.3.0", fetch=fetcher(fake_release("v0.4.0")))
        self.assertTrue(st.update_available)
        self.assertEqual(st.latest_version, "0.4.0")
        self.assertIn("/releases/tag/v0.4.0", st.release_url)

    def test_up_to_date_and_ahead(self) -> None:
        self.assertFalse(check_latest_version(current_version="0.3.0", fetch=fetcher(fake_release("v0.3.0"))).update_available)
        self.assertFalse(check_latest_version(current_version="0.5.0", fetch=fetcher(fake_release("v0.4.0"))).update_available)

    def test_prerelease_ignored(self) -> None:
        for body in (fake_release("v0.9.0-rc1"), fake_release("v0.9.0", prerelease=True), fake_release("v0.9.0", draft=True)):
            st = check_latest_version(current_version="0.3.0", fetch=fetcher(body))
            self.assertFalse(st.update_available)

    def test_malformed_responses(self) -> None:
        for body in (b"<html>", b"[]", b"{}", b'{"tag_name": 3}', b'{"tag_name": "nightly"}', b"\xff\xfe"):
            with self.assertRaises(UpdateCheckError, msg=body):
                check_latest_version(current_version="0.3.0", fetch=fetcher(body))

    def test_foreign_release_url_replaced(self) -> None:
        body = fake_release("v0.4.0", html_url="https://evil.example/pwn")
        st = check_latest_version(current_version="0.3.0", fetch=fetcher(body))
        self.assertEqual(st.release_url, updater.RELEASES_PAGE_URL)

    def test_queries_only_api_url(self) -> None:
        f = fetcher(fake_release())
        check_latest_version(current_version="0.3.0", fetch=f)
        self.assertEqual(f.calls[0][0], updater.LATEST_RELEASE_API_URL)  # type: ignore[attr-defined]


class TransportSecurityTests(unittest.TestCase):
    def test_url_allowlist(self) -> None:
        updater.validate_api_url(updater.LATEST_RELEASE_API_URL)
        for bad in (
            "http://api.github.com/repos/x",
            "https://github.com/x",
            "https://api.github.com.evil.example/x",
            "https://user@api.github.com/x",
            "https://api.github.com:8443/x",
            "file:///etc/passwd",
            "ftp://api.github.com/x",
        ):
            with self.assertRaises(UpdateCheckError, msg=bad):
                updater.validate_api_url(bad)

    def test_http_get_refuses_bad_url_without_network(self) -> None:
        with patch.object(urllib.request.OpenerDirector, "open") as opened:
            with self.assertRaises(UpdateCheckError):
                updater.http_get_json_bytes("http://api.github.com/x", 1)
            opened.assert_not_called()

    def test_redirects_refused(self) -> None:
        handler = updater._NoRedirect()
        with self.assertRaises(UpdateCheckError):
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example/")

    def test_response_size_capped(self) -> None:
        class Resp:
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):
                return b"x" * n

        with patch.object(urllib.request.OpenerDirector, "open", return_value=Resp()):
            with self.assertRaises(UpdateCheckError):
                updater.http_get_json_bytes(updater.LATEST_RELEASE_API_URL, 1)

    def test_declared_content_length_capped(self) -> None:
        class Resp:
            headers = {"Content-Length": str(updater.MAX_RESPONSE_BYTES + 1)}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n):  # pragma: no cover - ne doit pas être lu
                raise AssertionError("lecture inutile")

        with patch.object(urllib.request.OpenerDirector, "open", return_value=Resp()):
            with self.assertRaises(UpdateCheckError):
                updater.http_get_json_bytes(updater.LATEST_RELEASE_API_URL, 1)

    def test_network_error_wrapped(self) -> None:
        import urllib.error

        with patch.object(urllib.request.OpenerDirector, "open", side_effect=urllib.error.URLError("dns")):
            with self.assertRaises(UpdateCheckError) as ctx:
                updater.http_get_json_bytes(updater.LATEST_RELEASE_API_URL, 1)
        self.assertIn("Impossible de joindre GitHub", str(ctx.exception))


class CliUpdateTests(unittest.TestCase):
    def run_cli(self, argv, status=None, error=None):
        out, err = io.StringIO(), io.StringIO()
        target = "banc_test.cli.check_latest_version"
        with patch(target, side_effect=error) if error else patch(target, return_value=status) as chk:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue(), chk

    def status(self, available: bool) -> updater.UpdateStatus:
        return updater.UpdateStatus("0.3.0", "0.4.0" if available else "0.3.0", available, updater.RELEASES_PAGE_URL)

    def test_json_available_exit_zero(self) -> None:
        code, out, _, _ = self.run_cli(["update", "--check", "--json"], self.status(True))
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["update_available"], True)
        for key in ("current_version", "latest_version", "release_url"):
            self.assertIn(key, payload)

    def test_json_up_to_date_exit_zero(self) -> None:
        code, out, _, _ = self.run_cli(["update", "--check", "--json"], self.status(False))
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["update_available"])

    def test_text_output(self) -> None:
        code, out, _, _ = self.run_cli(["update", "--check", "--no-color"], self.status(True))
        self.assertEqual(code, 0)
        self.assertIn("0.3.0", out)
        self.assertIn("0.4.0", out)
        self.assertIn(updater.RELEASES_PAGE_URL, out)

    def test_network_error_json(self) -> None:
        code, out, _, _ = self.run_cli(["update", "--check", "--json"], error=UpdateCheckError("réseau coupé"))
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("réseau coupé", payload["error"])

    def test_network_error_text_no_traceback(self) -> None:
        code, out, err, _ = self.run_cli(["update", "--check", "--no-color"], error=UpdateCheckError("réseau coupé"))
        self.assertEqual(code, 1)
        self.assertIn("réseau coupé", err)
        self.assertNotIn("Traceback", err)

    def test_machine_mode_never_hits_network(self) -> None:
        code, out, _, chk = self.run_cli(["update", "--check", "--machine"], self.status(True))
        self.assertEqual(code, 1)
        chk.assert_not_called()
        self.assertFalse(json.loads(out)["ok"])

    def test_machine_env_never_hits_network(self) -> None:
        with patch.dict("os.environ", {"BANC_CV_MACHINE": "1"}):
            code, _, _, chk = self.run_cli(["update", "--check"], self.status(True))
        self.assertEqual(code, 1)
        chk.assert_not_called()

    def test_update_without_check_does_nothing(self) -> None:
        code, _, err, chk = self.run_cli(["update", "--no-color"], self.status(True))
        self.assertEqual(code, 1)
        chk.assert_not_called()
        self.assertIn("--check", err)

    def test_help_lists_update(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["--help"])
        self.assertIn("banc-cv update --check", out.getvalue())


class PassiveNoticeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name) / "banc-cv"
        self.addCleanup(self.tmp.cleanup)
        self.stream = io.StringIO()

    def notify(self, fetch, *, now=NOW, machine=False, as_json=False, tty=True, env=None):
        return maybe_notify_update(
            machine_mode=machine,
            as_json=as_json,
            is_tty=tty,
            env=env if env is not None else {},
            config_dir=self.cfg,
            now=now,
            current_version="0.3.0",
            fetch=fetch,
            stream=self.stream,
        )

    def test_enabled_by_default_on_tty(self) -> None:
        f = fetcher(fake_release("v0.4.0"))
        self.assertTrue(self.notify(f))
        line = self.stream.getvalue()
        self.assertIn("Nouvelle version 0.4.0 disponible (vous avez 0.3.0)", line)
        self.assertIn(updater.RELEASES_PAGE_URL, line)
        self.assertEqual(f.calls[0][1], updater.PASSIVE_TIMEOUT_S)  # type: ignore[attr-defined]

    def test_no_notice_when_up_to_date(self) -> None:
        self.assertFalse(self.notify(fetcher(fake_release("v0.3.0"))))
        self.assertEqual(self.stream.getvalue(), "")

    def test_never_when_disallowed(self) -> None:
        cases = [
            dict(machine=True),
            dict(as_json=True),
            dict(tty=False),
            dict(env={"BANC_CV_MACHINE": "1"}),
            dict(env={"BANC_CV_NO_UPDATE_CHECK": "1"}),
        ]
        for kwargs in cases:
            f = fetcher(fake_release())
            self.assertFalse(self.notify(f, **kwargs), kwargs)
            self.assertEqual(f.calls, [], kwargs)  # type: ignore[attr-defined]
        self.assertFalse((self.cfg / updater.CACHE_FILENAME).exists())
        self.assertEqual(self.stream.getvalue(), "")

    def test_notice_on_every_command_but_network_once_per_24h(self) -> None:
        f = fetcher(fake_release())
        self.assertTrue(self.notify(f, now=NOW))
        self.assertTrue(self.notify(f, now=NOW + 3600))  # rappel depuis le cache, sans réseau
        self.assertTrue(self.notify(f, now=NOW + 24 * 3600 - 1))
        self.assertEqual(len(f.calls), 1)  # type: ignore[attr-defined]
        self.assertTrue(self.notify(f, now=NOW + 24 * 3600 + 1))
        self.assertEqual(len(f.calls), 2)  # type: ignore[attr-defined]
        self.assertEqual(self.stream.getvalue().count("Nouvelle version"), 4)

    def test_cached_notice_includes_upgrade_command_and_stops_after_upgrade(self) -> None:
        f = fetcher(fake_release("v0.4.0"))
        self.notify(f, now=NOW)
        self.stream.truncate(0)
        self.stream.seek(0)
        self.assertTrue(self.notify(f, now=NOW + 60))
        self.assertIn("0.4.0", self.stream.getvalue())
        # Une fois mis à jour (version locale = version connue), plus de rappel.
        out = maybe_notify_update(
            machine_mode=False, as_json=False, is_tty=True, env={}, config_dir=self.cfg,
            now=NOW + 120, current_version="0.4.0", fetch=f, stream=io.StringIO(),
        )
        self.assertFalse(out)

    def test_cached_notice_still_respects_disallowed_modes(self) -> None:
        self.notify(fetcher(fake_release()), now=NOW)
        for kwargs in (dict(machine=True), dict(as_json=True), dict(tty=False), dict(env={"BANC_CV_NO_UPDATE_CHECK": "1"})):
            self.assertFalse(self.notify(failing_fetcher(), now=NOW + 60, **kwargs), kwargs)

    def test_failure_is_silent_and_timestamped(self) -> None:
        f = failing_fetcher()
        self.assertFalse(self.notify(f))
        self.assertEqual(self.stream.getvalue(), "")
        cache = json.loads((self.cfg / updater.CACHE_FILENAME).read_text())
        self.assertEqual(cache["last_check"], NOW)
        self.assertTrue(cache["error"])
        # Pas de nouvelle tentative à la commande suivante, hors-ligne ; une nouvelle tentative après 1 h.
        self.notify(f, now=NOW + 60)
        self.assertEqual(len(f.calls), 1)  # type: ignore[attr-defined]
        self.notify(f, now=NOW + updater.PASSIVE_RETRY_AFTER_ERROR_S + 1)
        self.assertEqual(len(f.calls), 2)  # type: ignore[attr-defined]

    def test_failure_keeps_the_known_newer_version(self) -> None:
        self.notify(fetcher(fake_release()), now=NOW)
        self.stream.truncate(0)
        self.stream.seek(0)
        self.assertTrue(self.notify(failing_fetcher(), now=NOW + 24 * 3600 + 1))  # réseau KO : rappel conservé
        self.assertIn("Nouvelle version", self.stream.getvalue())
        cache = json.loads((self.cfg / updater.CACHE_FILENAME).read_text())
        self.assertTrue(cache["error"])
        self.assertEqual(cache["latest_version"], "0.4.0")

    def test_unexpected_exception_swallowed(self) -> None:
        def boom(url, timeout):
            raise RuntimeError("inattendu")

        self.assertFalse(self.notify(boom))

    def test_unwritable_cache_is_silent(self) -> None:
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x")
        self.cfg = blocker / "sub"  # mkdir impossible
        self.assertTrue(self.notify(fetcher(fake_release())))

    def test_cache_separate_from_calibration(self) -> None:
        self.cfg.mkdir(parents=True)
        cal = self.cfg / "calibration.json"
        cal.write_text('{"slot_1": {}}')
        self.notify(fetcher(fake_release()))
        self.assertEqual(cal.read_text(), '{"slot_1": {}}')
        self.assertTrue((self.cfg / updater.CACHE_FILENAME).exists())

    def test_corrupt_cache_ignored(self) -> None:
        self.cfg.mkdir(parents=True)
        (self.cfg / updater.CACHE_FILENAME).write_text("{not json")
        self.assertTrue(self.notify(fetcher(fake_release())))


class MainHookTests(unittest.TestCase):
    """Le rappel est déclenché APRÈS la commande, et jamais pour les modes/commandes exclus."""

    def run_main(self, argv, env=None):
        calls = []
        order = []
        with patch("banc_test.cli.cmd_status", side_effect=lambda *a, **k: order.append("cmd") or 0), patch(
            "banc_test.cli.maybe_notify_update", side_effect=lambda **k: order.append("notice") or calls.append(k)
        ):
            with patch.dict("os.environ", env or {}):
                code = cli.main(argv)
        return code, calls, order

    def test_notice_after_command(self) -> None:
        code, calls, order = self.run_main(["status", "--no-reader"])
        self.assertEqual(code, 0)
        self.assertEqual(order, ["cmd", "notice"])
        self.assertFalse(calls[0]["machine_mode"])
        self.assertFalse(calls[0]["as_json"])

    def test_json_and_machine_flags_propagated(self) -> None:
        _, calls, _ = self.run_main(["status", "--json"])
        self.assertTrue(calls[0]["as_json"])
        _, calls, _ = self.run_main(["status"], env={"BANC_CV_MACHINE": "1"})
        self.assertTrue(calls[0]["machine_mode"])

    def test_excluded_subcommands(self) -> None:
        with patch("banc_test.cli.maybe_notify_update") as notice, patch(
            "banc_test.cli.check_latest_version", side_effect=UpdateCheckError("x")
        ), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["update", "--check"])
        notice.assert_not_called()


if __name__ == "__main__":
    unittest.main()
