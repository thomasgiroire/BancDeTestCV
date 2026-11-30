"""L'aide (`-h`) et les erreurs d'argparse ne contiennent aucune couleur, même quand le terminal la force."""

from __future__ import annotations

import argparse
import io
from contextlib import redirect_stderr, redirect_stdout
import os
import sys
import unittest
from unittest.mock import patch

from banc_test import cli, ui

ANSI = "\x1b["
SUBCOMMANDS = ["insert", "remove", "rest", "tear", "partial", "glitch", "ensure", "wait-presence", "sync",
               "session", "state", "reset-state", "abort", "endurance", "status", "monitor", "calibrate",
               "flash-firmware", "update", "uninstall"]


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = 0
    # FORCE_COLOR=1 : Python >= 3.14 colorerait l'aide même dans un flux capturé (comme dans un vrai terminal).
    with patch.dict(os.environ, {"FORCE_COLOR": "1"}), redirect_stdout(out), redirect_stderr(err):
        os.environ.pop("NO_COLOR", None)
        try:
            cli.main(argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


class PlainHelpTests(unittest.TestCase):
    def test_main_help_has_no_color(self) -> None:
        code, out, err = run(["-h"])
        self.assertEqual(code, 0)
        self.assertIn("usage: banc-cv", out)
        self.assertNotIn(ANSI, out + err)

    def test_every_subcommand_help_has_no_color(self) -> None:
        for sub in SUBCOMMANDS:
            with self.subTest(sub=sub):
                code, out, err = run([sub, "-h"])
                self.assertEqual(code, 0, f"{sub} -h : {err[:200]}")
                self.assertIn("usage:", out)
                self.assertNotIn(ANSI, out + err, f"couleur dans l'aide de `{sub}`")

    def test_argparse_errors_have_no_color(self) -> None:
        for argv in (["glitc"], ["insert", "--slot", "9"], ["sync", "--nope"]):
            with self.subTest(argv=argv):
                code, out, err = run(argv)
                self.assertEqual(code, 2)
                self.assertIn("error", err)
                self.assertNotIn(ANSI, out + err)

    def test_help_text_is_still_complete(self) -> None:
        _, out, _ = run(["-h"])
        for word in ("insert", "sync", "wait-presence", "update", "Exemples d'utilisation"):
            self.assertIn(word, out)


class PlainParserClassTests(unittest.TestCase):
    def _kwargs_seen(self, version: tuple, **kwargs) -> dict:
        seen: dict = {}

        def fake_init(self, *a, **kw):  # remplace argparse.ArgumentParser.__init__ : on observe seulement les kwargs
            seen.update(kw)

        with patch.object(argparse.ArgumentParser, "__init__", fake_init), patch.object(sys, "version_info", version):
            ui.PlainArgumentParser(prog="x", **kwargs)
        return seen

    def test_color_is_disabled_on_python_3_14_and_later(self) -> None:
        self.assertIs(self._kwargs_seen((3, 14, 0, "final", 0)).get("color"), False)
        self.assertIs(self._kwargs_seen((3, 15, 2, "final", 0)).get("color"), False)

    def test_color_argument_is_not_passed_on_older_pythons(self) -> None:
        self.assertNotIn("color", self._kwargs_seen((3, 12, 0, "final", 0)))
        self.assertNotIn("color", self._kwargs_seen((3, 9, 0, "final", 0)))

    def test_an_explicit_color_choice_is_respected(self) -> None:
        self.assertIs(self._kwargs_seen((3, 15, 0, "final", 0), color=True).get("color"), True)

    def test_subparsers_inherit_the_plain_class(self) -> None:
        parser = ui.PlainArgumentParser(prog="x")
        sub = parser.add_subparsers(dest="c")
        child = sub.add_parser("child")
        self.assertIsInstance(child, ui.PlainArgumentParser)


if __name__ == "__main__":
    unittest.main()
