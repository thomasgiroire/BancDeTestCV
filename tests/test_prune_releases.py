"""Rétention des archives : seules les N dernières versions gardent leurs binaires (2 par défaut) ;
les pages de release (notes) et les tags Git ne sont jamais supprimés."""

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
        self.assertEqual(pr.select_releases_to_strip(rs), ["v0.3.0"])

    def test_two_or_fewer_releases_delete_nothing(self) -> None:
        self.assertEqual(pr.select_releases_to_strip([]), [])
        self.assertEqual(pr.select_releases_to_strip([rel("v0.4.0")]), [])
        self.assertEqual(pr.select_releases_to_strip([rel("v0.3.0"), rel("v0.4.0")]), [])

    def test_sorted_by_version_not_alphabetically(self) -> None:
        rs = [rel("v0.9.0"), rel("v0.10.0"), rel("v0.2.0"), rel("v0.11.0")]
        # alphabétique : v0.9.0 > v0.11.0 ; par version : 0.11.0 > 0.10.0 > 0.9.0 > 0.2.0
        self.assertEqual(pr.select_releases_to_strip(rs), ["v0.2.0", "v0.9.0"])

    def test_order_of_input_does_not_matter(self) -> None:
        a = [rel("v1.0.0"), rel("v0.4.0"), rel("v0.3.0"), rel("v0.2.0")]
        self.assertEqual(pr.select_releases_to_strip(a), pr.select_releases_to_strip(list(reversed(a))))
        self.assertEqual(pr.select_releases_to_strip(a), ["v0.2.0", "v0.3.0"])

    def test_current_release_is_never_deleted_even_if_old(self) -> None:
        rs = [rel("v0.3.1"), rel("v0.4.0"), rel("v0.5.0"), rel("v0.3.0")]
        # correctif publié sur une ancienne ligne : v0.3.1 est protégée, v0.3.0 part
        self.assertEqual(pr.select_releases_to_strip(rs, current="v0.3.1"), ["v0.3.0"])

    def test_drafts_prereleases_and_non_semver_tags_are_never_touched(self) -> None:
        rs = [
            rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"),
            rel("v0.6.0", draft=True), rel("v0.7.0", pre=True),
            rel("nightly"), rel("v1.0"), rel("v1.0.0-rc1"), rel("release-0.1.0"),
        ]
        self.assertEqual(pr.select_releases_to_strip(rs), ["v0.3.0"])

    def test_keep_parameter_and_guard(self) -> None:
        rs = [rel("v0.1.0"), rel("v0.2.0"), rel("v0.3.0"), rel("v0.4.0")]
        self.assertEqual(pr.select_releases_to_strip(rs, keep=3), ["v0.1.0"])
        with self.assertRaises(ValueError):
            pr.select_releases_to_strip(rs, keep=0)

    def test_duplicates_are_ignored(self) -> None:
        rs = [rel("v0.4.0"), rel("v0.4.0"), rel("v0.3.0"), rel("v0.2.0")]
        self.assertEqual(pr.select_releases_to_strip(rs), ["v0.2.0"])


class CliTests(unittest.TestCase):
    ASSETS = {"v0.3.0": [], "v0.4.0": ["banc-cv-0.4.0-macos-arm64.zip", "banc-cv-macos-arm64.zip"]}

    def _run(self, argv: list[str], releases: list[dict], assets: dict | None = None, fail_delete: set[str] | None = None):
        calls: list[list[str]] = []
        assets = self.ASSETS if assets is None else assets

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "release", "list"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(releases), stderr="")
            if cmd[:3] == ["gh", "release", "view"]:
                body = {"assets": [{"name": n} for n in assets.get(cmd[3], [])]}
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
            if cmd[:3] == ["gh", "release", "delete-asset"] and cmd[4] in (fail_delete or set()):
                raise subprocess.CalledProcessError(1, cmd, stderr="HTTP 403")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        out, err = io.StringIO(), io.StringIO()
        with patch.object(pr.subprocess, "run", side_effect=fake_run), redirect_stdout(out), redirect_stderr(err):
            code = pr.main(argv)
        return code, calls, out.getvalue(), err.getvalue()

    @staticmethod
    def _removals(calls: list[list[str]]) -> list[tuple[str, str]]:
        return [(c[3], c[4]) for c in calls if c[:3] == ["gh", "release", "delete-asset"]]

    def test_dry_run_removes_nothing_and_lists_the_archives(self) -> None:
        code, calls, out, _ = self._run([], [rel("v0.4.0"), rel("v0.5.0"), rel("v0.5.1")], {"v0.4.0": ["a.zip", "b.zip"]})
        self.assertEqual(code, 0)
        self.assertEqual(self._removals(calls), [])
        self.assertIn("v0.4.0", out)
        self.assertIn("a.zip", out)
        self.assertIn("--apply", out)

    def test_apply_removes_only_archives_of_old_versions(self) -> None:
        code, calls, out, _ = self._run(
            ["--apply", "--current", "v0.5.1"],
            [rel("v0.4.0"), rel("v0.5.0"), rel("v0.5.1")],
            {"v0.4.0": ["a.zip", "b.zip"], "v0.5.0": ["c.zip"], "v0.5.1": ["d.zip"]},
        )
        self.assertEqual(code, 0)
        self.assertEqual(self._removals(calls), [("v0.4.0", "a.zip"), ("v0.4.0", "b.zip")])

    def test_never_deletes_a_release_page_nor_a_tag(self) -> None:
        """Invariant central : la page de release (notes) et le tag Git survivent toujours."""
        _, calls, _, _ = self._run(["--apply"], [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"), rel("v0.5.1")],
                                   {"v0.3.0": ["x.zip"], "v0.4.0": ["y.zip"]})
        self.assertFalse(any(c[:3] == ["gh", "release", "delete"] for c in calls), "gh release delete interdit")
        self.assertFalse(any("--cleanup-tag" in c for c in calls))
        self.assertFalse(any(c[:3] == ["gh", "release", "edit"] for c in calls))

    def test_versions_already_without_archives_are_a_noop(self) -> None:
        code, calls, out, _ = self._run(["--apply"], [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"), rel("v0.5.1")],
                                        {"v0.3.0": [], "v0.4.0": []})
        self.assertEqual(code, 0)
        self.assertEqual(self._removals(calls), [])
        self.assertIn("Rien à retirer", out)

    def test_nothing_to_do_with_two_releases(self) -> None:
        code, calls, out, _ = self._run(["--apply"], [rel("v0.5.0"), rel("v0.5.1")])
        self.assertEqual(code, 0)
        self.assertEqual(self._removals(calls), [])

    def test_removal_failure_returns_1_and_continues(self) -> None:
        code, calls, _, err = self._run(
            ["--apply"],
            [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0"), rel("v0.5.1")],
            {"v0.3.0": ["a.zip", "b.zip"], "v0.4.0": ["c.zip"]},
            fail_delete={"a.zip"},
        )
        self.assertEqual(code, 1)
        self.assertEqual(self._removals(calls), [("v0.3.0", "a.zip"), ("v0.3.0", "b.zip"), ("v0.4.0", "c.zip")])
        self.assertIn("a.zip", err)

    def test_list_failure_returns_1_and_removes_nothing(self) -> None:
        def boom(cmd, **kwargs):
            raise subprocess.CalledProcessError(1, cmd, stderr="HTTP 401")

        out, err = io.StringIO(), io.StringIO()
        with patch.object(pr.subprocess, "run", side_effect=boom), redirect_stdout(out), redirect_stderr(err):
            code = pr.main(["--apply"])
        self.assertEqual(code, 1)
        self.assertIn("401", err.getvalue())

    def test_invalid_keep_returns_1(self) -> None:
        code, calls, _, _ = self._run(["--keep", "0", "--apply"], [rel("v0.3.0")])
        self.assertEqual(code, 1)
        self.assertEqual(self._removals(calls), [])

    def test_repo_option_is_forwarded_to_gh(self) -> None:
        _, calls, _, _ = self._run(["--repo", "o/r"], [rel("v0.3.0"), rel("v0.4.0"), rel("v0.5.0")], {"v0.3.0": ["a.zip"]})
        self.assertTrue(calls and all("--repo" in c and c[c.index("--repo") + 1] == "o/r" for c in calls))


if __name__ == "__main__":
    unittest.main()
