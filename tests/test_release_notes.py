"""Descriptif des releases tiré de CHANGELOG.md, et garde « une section de changelog par version »."""

from __future__ import annotations

import importlib.util
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

import banc_test

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("release_notes", ROOT / "packaging" / "release_notes.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


rn = _load()

SAMPLE = """# Changelog

Intro.

## [Non publié]

### Modifié
- à venir

## [0.5.1] - 2026-11-30

### Corrigé
- le correctif TLS

## [0.5.0] - 2026-11-30

### Ajouté
- la présence
- wait-presence

## [0.3.0] - 2026-11-29

### Ajouté
- première version
"""


class ExtractTests(unittest.TestCase):
    def test_extracts_only_the_requested_section(self) -> None:
        body = rn.extract_section(SAMPLE, "0.5.0")
        self.assertIn("la présence", body)
        self.assertIn("wait-presence", body)
        self.assertNotIn("le correctif TLS", body)
        self.assertNotIn("première version", body)
        self.assertNotIn("## [", body)

    def test_last_section_is_extracted_up_to_the_end(self) -> None:
        self.assertEqual(rn.extract_section(SAMPLE, "0.3.0").splitlines()[-1], "- première version")

    def test_unreleased_section_is_addressable(self) -> None:
        self.assertIn("à venir", rn.extract_section(SAMPLE, "Non publié"))

    def test_missing_or_empty_section_is_none(self) -> None:
        self.assertIsNone(rn.extract_section(SAMPLE, "9.9.9"))
        self.assertIsNone(rn.extract_section("## [1.0.0] - 2026-01-01\n\n## [0.9.0]\n- x\n", "1.0.0"))

    def test_version_prefix_does_not_match_another_version(self) -> None:
        self.assertIsNone(rn.extract_section(SAMPLE, "0.5"))
        self.assertIsNone(rn.extract_section(SAMPLE, "0.5.10"))


class TagTests(unittest.TestCase):
    def test_previous_tag_is_the_highest_lower_version(self) -> None:
        tags = ["v0.3.0", "v0.4.0", "v0.5.0", "v0.5.1", "v0.10.0", "nightly", "v1.0"]
        self.assertEqual(rn.previous_tag(tags, "v0.5.1"), "v0.5.0")
        self.assertEqual(rn.previous_tag(tags, "v0.10.0"), "v0.5.1")  # tri par version, pas alphabétique
        self.assertEqual(rn.previous_tag(tags, "v0.3.0"), None)

    def test_previous_tag_ignores_the_current_and_higher_ones(self) -> None:
        self.assertEqual(rn.previous_tag(["v0.5.0", "v0.6.0"], "v0.5.0"), None)

    def test_normalize_tag(self) -> None:
        self.assertEqual(rn.normalize_tag("0.5.1"), "v0.5.1")
        self.assertEqual(rn.normalize_tag("v0.5.1"), "v0.5.1")
        self.assertEqual(rn.normalize_tag("V0.5.1"), "v0.5.1")
        for bad in ("", "v1.2", "v1.2.3-rc1", "latest"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                rn.normalize_tag(bad)


class BuildTests(unittest.TestCase):
    TAGS = ["v0.3.0", "v0.4.0", "v0.5.0", "v0.5.1"]

    def test_notes_are_the_section_plus_a_compare_link(self) -> None:
        notes, found = rn.build_notes("v0.5.1", SAMPLE, self.TAGS, repo="o/r")
        self.assertTrue(found)
        self.assertIn("le correctif TLS", notes)
        self.assertIn("https://github.com/o/r/compare/v0.5.0...v0.5.1", notes)
        self.assertNotIn("la présence", notes)

    def test_first_release_links_to_the_history(self) -> None:
        notes, found = rn.build_notes("v0.3.0", SAMPLE, ["v0.3.0"], repo="o/r")
        self.assertTrue(found)
        self.assertIn("https://github.com/o/r/commits/v0.3.0", notes)
        self.assertNotIn("compare", notes)

    def test_missing_section_falls_back_to_commit_subjects_without_failing(self) -> None:
        seen = {}

        def subjects(prev, tag):
            seen["range"] = (prev, tag)
            return ["feat: a", "fix: b"]

        notes, found = rn.build_notes("v0.6.0", SAMPLE, self.TAGS + ["v0.6.0"], repo="o/r", commit_subjects=subjects)
        self.assertFalse(found)
        self.assertEqual(seen["range"], ("v0.5.1", "v0.6.0"))
        self.assertIn("- feat: a", notes)
        self.assertIn("- fix: b", notes)
        self.assertIn("compare/v0.5.1...v0.6.0", notes)

    def test_missing_section_and_no_commits_still_produces_a_body(self) -> None:
        notes, found = rn.build_notes("v0.6.0", SAMPLE, self.TAGS, repo="o/r", commit_subjects=lambda p, t: [])
        self.assertFalse(found)
        self.assertIn("Aucun descriptif", notes)


class CliTests(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rn.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cli_prints_the_section(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "CHANGELOG.md"
            f.write_text(SAMPLE, encoding="utf-8")
            code, out, err = self._run(["v0.5.0", "--changelog", str(f), "--repo", "o/r"])
        self.assertEqual(code, 0)
        self.assertIn("la présence", out)
        self.assertEqual(err, "")

    def test_cli_never_blocks_a_release_when_the_section_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "CHANGELOG.md"
            f.write_text(SAMPLE, encoding="utf-8")
            code, out, err = self._run(["v9.9.9", "--changelog", str(f)])
            strict, _, _ = self._run(["v9.9.9", "--changelog", str(f), "--strict"])
        self.assertEqual(code, 0)
        self.assertTrue(out.strip())
        self.assertIn("AVERTISSEMENT", err)
        self.assertEqual(strict, 1)

    def test_cli_unreadable_changelog_still_produces_notes(self) -> None:
        code, out, err = self._run(["v0.5.1", "--changelog", "/nonexistent/CHANGELOG.md"])
        self.assertEqual(code, 0)
        self.assertTrue(out.strip())
        self.assertIn("illisible", err)

    def test_cli_invalid_tag_fails(self) -> None:
        code, _, err = self._run(["nightly"])
        self.assertEqual(code, 1)
        self.assertIn("ERREUR", err)


class RepositoryChangelogGuardTests(unittest.TestCase):
    """Garde : on ne peut pas incrémenter la version sans décrire la nouvelle version dans CHANGELOG.md."""

    def setUp(self) -> None:
        self.text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    def test_current_version_has_a_non_empty_changelog_section(self) -> None:
        self.assertIsNotNone(
            rn.extract_section(self.text, banc_test.__version__),
            f"CHANGELOG.md n'a pas de section `## [{banc_test.__version__}]` : l'ajouter avant d'incrémenter la version.",
        )

    def test_every_released_tag_style_section_has_a_date(self) -> None:
        for m in rn._SECTION_RE.finditer(self.text):
            if m.group("version") != "Non publié":
                self.assertIsNotNone(m.group("date"), f"section [{m.group('version')}] sans date")

    def test_sections_are_in_descending_version_order(self) -> None:
        versions = [m.group("version") for m in rn._SECTION_RE.finditer(self.text) if m.group("version") != "Non publié"]
        keys = [rn._key("v" + v) for v in versions]
        self.assertEqual(keys, sorted(keys, reverse=True))

    def test_unreleased_section_comes_first(self) -> None:
        versions = [m.group("version") for m in rn._SECTION_RE.finditer(self.text)]
        if "Non publié" in versions:
            self.assertEqual(versions[0], "Non publié")


if __name__ == "__main__":
    unittest.main()
