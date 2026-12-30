from __future__ import annotations

import json

import pytest

from ndf.testing import declared


def test_load_suites_skips_lint(tmp_path):
    (tmp_path / ".ndf").mkdir()
    suites = [{"runner": "pytest", "command": "pytest ."}, {"runner": "ruff", "kind": "lint", "command": "ruff ."}]
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    assert [s["runner"] for s in declared.load_suites(tmp_path)] == ["pytest"]


def test_composer_scripts_are_read_from_the_given_directory(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "composer.json").write_text(json.dumps({"scripts": {"test": "phpunit"}}))
    read = declared.composer_scripts(tmp_path)
    assert read("api") == {"test": "phpunit"}
    assert read(".") == {}


@pytest.mark.parametrize("text", ["{", "[]", '{"scripts": []}'])
def test_unreadable_composer_json_has_no_scripts(tmp_path, text):
    (tmp_path / "composer.json").write_text(text)
    assert declared.composer_scripts(tmp_path)(".") == {}
