"""Politique de rétention des releases : on ne garde que les N dernières versions (2 par défaut)."""

from __future__ import annotations

import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("prune_releases", ROOT / "packaging" / "prune_releases.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


pr = _load()


def rel(tag: str, draft: bool = False, pre: bool = False) -> dict:
    return {"tagName": tag, "isDraft": draft, "isPrerelease": pre}


class SelectionTests(unittest.TestCase):
    def test_keeps_the_two_highest_versions(self) -> None:
        rs = [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0")]
        self.assertEqual(pr.select_releases_to_delete(rs), ["v0.3.0"])

    def test_two_or_fewer_releases_delete_nothing(self) -> None:
        self.assertEqual(pr.select_releases_to_delete([]), [])
        self.assertEqual(pr.select_releases_to_delete([rel("v0.4.0")]), [])
        self.assertEqual(pr.select_releases_to_delete([rel("v0.3.0"), rel("v0.4.0")]), [])

    def test_sorted_by_version_not_alphabetically(self) -> None:
        rs = [rel("v0.9.0"), rel("v0.10.0"), rel("v0.2.0"), rel("v0.11.0")]
        # alphabétique : v0.9.0 > v0.11.0 ; par version : 0.11.0 > 0.10.0 > 0.9.0 > 0.2.0
        self.assertEqual(pr.select_releases_to_delete(rs), ["v0.2.0", "v0.9.0"])

    def test_order_of_input_does_not_matter(self) -> None:
        a = [rel("v1.0.0"), rel("v0.4.0"), rel("v0.3.0"), rel("v0.2.0")]
        self.assertEqual(pr.select_releases_to_delete(a), pr.select_releases_to_delete(list(reversed(a))))
        self.assertEqual(pr.select_releases_to_delete(a), ["v0.2.0", "v0.3.0"])

    def test_current_release_is_never_deleted_even_if_old(self) -> None:
        rs = [rel("v0.3.1"), rel("v0.4.0"), rel("v0.5.0"), rel("v0.3.0")]
        # correctif publié sur une ancienne ligne : v0.3.1 est protégée, v0.3.0 part
        self.assertEqual(pr.select_releases_to_delete(rs, current="v0.3.1"), ["v0.3.0"])

    def test_drafts_prereleases_and_non_semver_tags_are_never_touched(self) -> None:
        rs = [
            rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"),
            rel("v0.6.0", draft=True), rel("v0.7.0", pre=True),
            rel("nightly"), rel("v1.0"), rel("v1.0.0-rc1"), rel("release-0.1.0"),
        ]
        self.assertEqual(pr.select_releases_to_delete(rs), ["v0.3.0"])

    def test_keep_parameter_and_guard(self) -> None:
        rs = [rel("v0.1.0"), rel("v0.2.0"), rel("v0.3.0"), rel("v0.4.0")]
        self.assertEqual(pr.select_releases_to_delete(rs, keep=3), ["v0.1.0"])
        with self.assertRaises(ValueError):
            pr.select_releases_to_delete(rs, keep=0)

    def test_duplicates_are_ignored(self) -> None:
        rs = [rel("v0.4.0"), rel("v0.4.0"), rel("v0.3.0"), rel("v0.2.0")]
        self.assertEqual(pr.select_releases_to_delete(rs), ["v0.2.0"])


class CliTests(unittest.TestCase):
    def _run(self, argv: list[str], releases: list[dict], fail_delete: set[str] | None = None):
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "release", "list"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(releases), stderr="")
            if cmd[:3] == ["gh", "release", "delete"] and cmd[3] in (fail_delete or set()):
                raise subprocess.CalledProcessError(1, cmd, stderr="HTTP 403")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        out, err = io.StringIO(), io.StringIO()
        with patch.object(pr.subprocess, "run", side_effect=fake_run), redirect_stdout(out), redirect_stderr(err):
            code = pr.main(argv)
        return code, calls, out.getvalue(), err.getvalue()

    def test_dry_run_never_deletes(self) -> None:
        code, calls, out, _ = self._run([], [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0")])
        self.assertEqual(code, 0)
        self.assertEqual([c for c in calls if c[2] == "delete"], [])
        self.assertIn("v0.3.0", out)
        self.assertIn("--apply", out)

    def test_apply_deletes_only_old_releases_and_keeps_git_tags(self) -> None:
        code, calls, out, _ = self._run(
            ["--apply", "--current", "v0.5.0"], [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0")]
        )
        self.assertEqual(code, 0)
        deletes = [c for c in calls if c[:3] == ["gh", "release", "delete"]]
        self.assertEqual(deletes, [["gh", "release", "delete", "v0.3.0", "--yes"]])
        self.assertFalse(any("--cleanup-tag" in c for c in calls), "le tag Git doit être conservé")

    def test_nothing_to_delete(self) -> None:
        code, calls, out, _ = self._run(["--apply"], [rel("v0.3.0"), rel("v0.4.0")])
        self.assertEqual(code, 0)
        self.assertEqual([c for c in calls if c[2] == "delete"], [])
        self.assertIn("Rien à supprimer", out)

    def test_delete_failure_returns_1_and_continues(self) -> None:
        code, calls, _, err = self._run(
            ["--apply"], [rel("v0.1.0"), rel("v0.2.0"), rel("v0.3.0"), rel("v0.4.0")], fail_delete={"v0.1.0"}
        )
        self.assertEqual(code, 1)
        tried = [c[3] for c in calls if c[:3] == ["gh", "release", "delete"]]
        self.assertEqual(tried, ["v0.1.0", "v0.2.0"])
        self.assertIn("v0.1.0", err)

    def test_list_failure_returns_1_and_deletes_nothing(self) -> None:
        def boom(cmd, **kwargs):
            raise subprocess.CalledProcessError(1, cmd, stderr="HTTP 401")

        out, err = io.StringIO(), io.StringIO()
        with patch.object(pr.subprocess, "run", side_effect=boom), redirect_stdout(out), redirect_stderr(err):
            code = pr.main(["--apply"])
        self.assertEqual(code, 1)
        self.assertIn("401", err.getvalue())

    def test_invalid_keep_returns_1(self) -> None:
        code, calls, _, err = self._run(["--keep", "0", "--apply"], [rel("v0.3.0")])
        self.assertEqual(code, 1)
        self.assertEqual([c for c in calls if c[2] == "delete"], [])

    def test_repo_option_is_forwarded_to_gh(self) -> None:
        _, calls, _, _ = self._run(["--repo", "o/r"], [rel("v0.4.0")])
        self.assertTrue(all("--repo" in c and c[c.index("--repo") + 1] == "o/r" for c in calls))


if __name__ == "__main__":
    unittest.main()
