"""Garde-fou : aucun test ne doit déclencher le rappel passif de nouvelle version (réseau, cache utilisateur)."""

import pytest


@pytest.fixture(autouse=True)
def _no_passive_update_check(monkeypatch):
    monkeypatch.setenv("BANC_CV_NO_UPDATE_CHECK", "1")
