"""保存先のファイルから読むバージョン（`version_file`・`version_in`）の振る舞いを種類ごとに固定する（I-013 の前）。"""

from __future__ import annotations

import json
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.domains.release import names_decide
from ndf.domains.release import version_store as store_mod

from ._fakes import commit_files, configure, init_repo

UNIT = store_mod.Unit("app", "")


def _tag(tmp_path: Path) -> store_mod.TagStore:
    return store_mod.TagStore("app", names_decide.NameFormats("v{version}"))


def _none(tmp_path: Path) -> store_mod.NoneStore:
    return store_mod.NoneStore("app")


def test_plugin_file_is_the_first_manifest_under_the_unit_dir(tmp_path: Path) -> None:
    plugin = store_mod.PluginStore(tmp_path)
    assert store_mod.version_file(plugin, store_mod.Unit("app", "plugins/app")) == "plugins/app/.claude-plugin/plugin.json"
    assert store_mod.version_file(plugin, store_mod.Unit("app", "")) == ".claude-plugin/plugin.json"


def test_json_and_pubspec_file_is_the_configured_path_whatever_the_unit(tmp_path: Path) -> None:
    json_store = store_mod.JsonStore(tmp_path, "app", "web/package.json", "/version")
    pubspec = store_mod.PubspecStore(tmp_path, "app", "mobile/pubspec.yaml")
    other = store_mod.Unit("other", "x")
    assert store_mod.version_file(json_store, UNIT) == store_mod.version_file(json_store, other) == "web/package.json"
    assert store_mod.version_file(pubspec, UNIT) == store_mod.version_file(pubspec, other) == "mobile/pubspec.yaml"


@pytest.mark.parametrize("make", [_tag, _none])
def test_tag_and_none_have_no_file(tmp_path: Path, make) -> None:
    assert store_mod.version_file(make(tmp_path), UNIT) is None


def test_published_tag_store_has_no_file(tmp_path: Path) -> None:
    store = store_mod.only_published(_tag(tmp_path), lambda: {"v1.0.0"})
    assert store_mod.version_file(store, UNIT) is None


def test_issue_7097_tag_store_reads_the_datetime_version_as_written(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "init")
    git_sandbox.sh(repo, "tag", "v2026.10.05-1230")
    assert _tag(tmp_path).read(git_mod.Git(repo), "HEAD", UNIT) == "2026.10.05-1230"


@pytest.mark.parametrize(
    "make",
    [
        lambda p: store_mod.PluginStore(p),
        lambda p: store_mod.JsonStore(p, "app", "package.json", "/version"),
        lambda p: store_mod.PubspecStore(p, "app", "pubspec.yaml"),
        _tag,
        _none,
    ],
)
def test_missing_file_gives_none_for_every_kind(tmp_path: Path, make) -> None:
    """ファイルが無い（None）なら、種類を問わず None（ファイルから読まない種類でも例外にしない）。"""
    assert store_mod.version_in(make(tmp_path), None) is None


@pytest.mark.parametrize("make", [_tag, _none])
def test_tag_and_none_refuse_to_read_a_text(tmp_path: Path, make) -> None:
    store = make(tmp_path)
    with pytest.raises(store_mod.StoreError, match=f"保存先の種類 {store.kind} はファイルからバージョンを読まない"):
        store_mod.version_in(store, "version: 1.0.0\n")


def test_plugin_text_values(tmp_path: Path) -> None:
    plugin = store_mod.PluginStore(tmp_path)
    assert store_mod.version_in(plugin, json.dumps({"name": "app", "version": "1.2.3-dev.1"})) == "1.2.3-dev.1"
    assert store_mod.version_in(plugin, json.dumps({"version": 3})) is None
    assert store_mod.version_in(plugin, json.dumps({"version": None})) is None


@pytest.mark.parametrize("text", ["", "{", "[1]", "not json", '"s"'])
def test_plugin_unreadable_text_is_a_store_error(tmp_path: Path, text: str) -> None:
    with pytest.raises(store_mod.StoreError, match="プラグインの定義 を読めない"):
        store_mod.version_in(store_mod.PluginStore(tmp_path), text)


def test_json_text_follows_the_pointer(tmp_path: Path) -> None:
    store = store_mod.JsonStore(tmp_path, "app", "package.json", "/meta/version")
    assert store_mod.version_in(store, json.dumps({"version": "9.9.9", "meta": {"version": "1.0.0"}})) == "1.0.0"


@pytest.mark.parametrize(
    "doc, message",
    [
        ("{", "package.json を JSON として読めない"),
        (json.dumps({"version": 1}), "package.json の /version がバージョンの文字列でない: 1"),
        (json.dumps({"version": ""}), "package.json の /version がバージョンの文字列でない: ''"),
    ],
)
def test_json_bad_text_is_a_store_error(tmp_path: Path, doc: str, message: str) -> None:
    store = store_mod.JsonStore(tmp_path, "app", "package.json", "/version")
    with pytest.raises(store_mod.StoreError, match=message):
        store_mod.version_in(store, doc)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("name: app\nversion: 3.1.0+7\n", "3.1.0"),
        ("name: app\nversion: '2.0.0'\n", "2.0.0"),
        ("name: app\r\nversion: 1.0.0 # c\r\n", "1.0.0"),
        ("name: app\n  version: 1.0.0\n", None),
        ("name: app\n", None),
    ],
)
def test_pubspec_text_values(tmp_path: Path, text: str, expected) -> None:
    assert store_mod.version_in(store_mod.PubspecStore(tmp_path, "app", "pubspec.yaml"), text) == expected


def test_file_read_matches_read_for_each_kind(tmp_path: Path) -> None:
    """`version_file` の中身を `version_in` に通した値は、各種類の `read` と同じ。"""
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main")
    configure(tmp_path)
    files = {
        "package.json": json.dumps({"version": "2.0.0"}) + "\n",
        "pubspec.yaml": "name: app\nversion: 3.1.0+7\n",
        "plugins/app/.claude-plugin/plugin.json": json.dumps({"name": "app", "version": "1.2.3"}) + "\n",
    }
    commit_files(tmp_path, files, "init")
    repo_git = git_mod.Git(tmp_path)
    cases = [
        (store_mod.PluginStore(tmp_path), store_mod.Unit("app", "plugins/app")),
        (store_mod.JsonStore(tmp_path, "app", "package.json", "/version"), UNIT),
        (store_mod.PubspecStore(tmp_path, "app", "pubspec.yaml"), UNIT),
    ]
    for store, unit in cases:
        path = store_mod.version_file(store, unit)
        assert path is not None
        assert store_mod.version_in(store, files[path]) == store.read(repo_git, "HEAD", unit)
