"""Contexte TLS de `banc-cv update --check` : repli sur le magasin système quand celui du binaire embarqué est vide."""

from __future__ import annotations

import ssl
import unittest
from unittest.mock import patch
import urllib.error

from banc_test import updater
from banc_test.updater import UpdateCheckError, build_ssl_context, http_get_json_bytes


class FakeCtx:
    """Double d'un SSLContext : nombre de CA déjà chargées + journal des fichiers ajoutés."""

    def __init__(self, ca: int = 0) -> None:
        self.ca = ca
        self.loaded: list[str] = []

    def cert_store_stats(self) -> dict:
        return {"x509_ca": self.ca, "x509": self.ca, "crl": 0}

    def load_verify_locations(self, cafile: str | None = None, **kwargs: object) -> None:
        self.loaded.append(str(cafile))


def build(ctx: FakeCtx, platform: str = "darwin", files: tuple[str, ...] = ("/etc/ssl/cert.pem",), env: dict | None = None):
    return build_ssl_context(
        platform=platform,
        create=lambda: ctx,
        isfile=lambda p: p in files,
        environ=env or {},
    )


class SystemFallbackTests(unittest.TestCase):
    def test_empty_store_on_macos_loads_the_system_bundle(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx)
        self.assertEqual(ctx.loaded, ["/etc/ssl/cert.pem"])

    def test_store_already_populated_is_left_alone(self) -> None:
        ctx = FakeCtx(ca=140)
        build(ctx)
        self.assertEqual(ctx.loaded, [])

    def test_other_platforms_have_no_fallback_file(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx, platform="win32")
        build(ctx, platform="linux")
        self.assertEqual(ctx.loaded, [])

    def test_second_candidate_is_used_when_the_first_is_missing(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx, files=("/private/etc/ssl/cert.pem",))
        self.assertEqual(ctx.loaded, ["/private/etc/ssl/cert.pem"])

    def test_no_candidate_file_is_not_an_error(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx, files=())
        self.assertEqual(ctx.loaded, [])

    def test_only_one_fallback_file_is_loaded(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx, files=("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"))
        self.assertEqual(ctx.loaded, ["/etc/ssl/cert.pem"])

    def test_cert_store_stats_failure_counts_as_empty(self) -> None:
        class Broken(FakeCtx):
            def cert_store_stats(self) -> dict:
                raise RuntimeError("indisponible")

        ctx = Broken()
        build(ctx)
        self.assertEqual(ctx.loaded, ["/etc/ssl/cert.pem"])


class CustomBundleTests(unittest.TestCase):
    def test_custom_bundle_is_added_and_replaces_the_fallback(self) -> None:
        ctx = FakeCtx(ca=0)
        build(ctx, files=("/corp/ca.pem", "/etc/ssl/cert.pem"), env={"BANC_CV_CA_BUNDLE": "/corp/ca.pem"})
        self.assertEqual(ctx.loaded, ["/corp/ca.pem"])

    def test_custom_bundle_is_added_even_if_the_store_is_populated(self) -> None:
        ctx = FakeCtx(ca=140)
        build(ctx, files=("/corp/ca.pem",), env={"BANC_CV_CA_BUNDLE": "/corp/ca.pem"})
        self.assertEqual(ctx.loaded, ["/corp/ca.pem"])

    def test_missing_custom_bundle_is_a_clear_error(self) -> None:
        with self.assertRaises(UpdateCheckError) as cm:
            build(FakeCtx(), env={"BANC_CV_CA_BUNDLE": "/nope.pem"})
        self.assertIn("BANC_CV_CA_BUNDLE", str(cm.exception))
        self.assertIn("/nope.pem", str(cm.exception))

    def test_blank_custom_bundle_is_ignored(self) -> None:
        ctx = FakeCtx(ca=140)
        build(ctx, env={"BANC_CV_CA_BUNDLE": "   "})
        self.assertEqual(ctx.loaded, [])


class StrictnessTests(unittest.TestCase):
    def test_real_context_keeps_certificate_and_hostname_verification(self) -> None:
        ctx = build_ssl_context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_fallback_never_weakens_verification(self) -> None:
        ctx = build_ssl_context(platform="darwin", isfile=lambda p: False, environ={})
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)


class ErrorMessageTests(unittest.TestCase):
    URL = updater.LATEST_RELEASE_API_URL

    def _fail_with(self, reason: str) -> str:
        class FakeOpener:
            def open(self, request, timeout=None):
                raise urllib.error.URLError(reason)

        with patch.object(updater.urllib.request, "build_opener", return_value=FakeOpener()):
            with self.assertRaises(UpdateCheckError) as cm:
                http_get_json_bytes(self.URL, 1.0)
        return str(cm.exception)

    def test_certificate_error_suggests_the_bundle_variable(self) -> None:
        msg = self._fail_with("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
        self.assertIn("BANC_CV_CA_BUNDLE", msg)
        self.assertIn("SSL_CERT_FILE", msg)

    def test_other_network_errors_do_not_get_the_certificate_hint(self) -> None:
        msg = self._fail_with("[Errno 8] nodename nor servname provided")
        self.assertNotIn("BANC_CV_CA_BUNDLE", msg)

    def test_request_goes_through_the_built_context(self) -> None:
        seen: dict = {}

        class FakeOpener:
            def open(self, request, timeout=None):
                raise urllib.error.URLError("stop")

        def fake_build_opener(*handlers):
            seen["handlers"] = handlers
            return FakeOpener()

        with patch.object(updater.urllib.request, "build_opener", side_effect=fake_build_opener):
            with self.assertRaises(UpdateCheckError):
                http_get_json_bytes(self.URL, 1.0)
        https = [h for h in seen["handlers"] if isinstance(h, updater.urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1, "le contexte TLS construit doit être passé au gestionnaire HTTPS")


if __name__ == "__main__":
    unittest.main()
