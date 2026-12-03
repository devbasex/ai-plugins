"""名前の書式（タグ・リリースブランチ）を作り、読み戻す（#3615 の決定 4）。無くした設定の項目が残るときの停止（#4882）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from strategy_fixture import section

from ndf.core import branch_strategy
from ndf.domains.release import cli as release_cli
from ndf.domains.release import names_decide
from ndf.domains.release import ndf_settings as decl_mod

REMOVED_HEADING = "## [{version}] - {date}"


def test_formats_of_reads_the_keys_and_fills_defaults() -> None:
    got = names_decide.formats_of({"tag": "v{version}", "branch": "rel-{version}"})
    assert got == names_decide.NameFormats("v{version}", "rel-{version}")
    assert names_decide.formats_of({"tag": None}) == names_decide.NameFormats(None, names_decide.DEFAULT_BRANCH)


@pytest.mark.parametrize(
    ("fmt", "unit", "version", "want"),
    [
        ("v{version}", "app", "1.2.3", "v1.2.3"),
        ("{plugin}--v{version}", "ndf", "1.2.3", "ndf--v1.2.3"),
        ("v{version}", "app", "1.2.3-dev.1", "v1.2.3"),
    ],
)
def test_tag_names_round_trip(fmt: str, unit: str, version: str, want: str) -> None:
    """受け入れ条件 5・I3: タグの名前を作り、同じ書式で読み戻すと基底のバージョンになる。"""
    names = names_decide.NameFormats(fmt)
    assert names.tag_of(unit, version) == want
    assert names.version_of_tag(unit, want) == want.rsplit("v", 1)[-1]


@pytest.mark.parametrize("name", ["xv1.2.3", "ndf2--v1.2.3", "v1.2", "release-v1.2.3", "v1.2.3 "])
def test_names_that_do_not_fit_the_format_are_not_read(name: str) -> None:
    """I3: 書式の前後に文字が付いた名前・ほかの単位のタグは読まない。"""
    assert names_decide.NameFormats("v{version}").version_of_tag("ndf", name) is None
    assert names_decide.NameFormats("{plugin}--v{version}").version_of_tag("ndf", name) is None


def test_unit_names_with_regex_characters_are_escaped() -> None:
    names = names_decide.NameFormats("{plugin}@{version}")
    assert names.version_of_tag("a.b+c", "a.b+c@1.0.0") == "1.0.0"
    assert names.version_of_tag("a.b+c", "aXb+c@1.0.0") is None


def test_tag_format_null_makes_no_tags() -> None:
    names = names_decide.NameFormats(None)
    assert names.tag_of("app", "1.2.3") is None and names.version_of_tag("app", "v1.2.3") is None
    assert names_decide.highest_tag(names, "app", ["v1.2.3"]) is None


def test_release_branch_names() -> None:
    default = names_decide.NameFormats(None)
    assert default.branch_of("1.2.3") == "release/v1.2.3" and default.version_of_branch("release/v1.2.3") == "1.2.3"
    other = names_decide.NameFormats(None, branch="rel-{version}")
    assert other.branch_of("1.2.3") == "rel-1.2.3" and other.version_of_branch("rel-1.2.3") == "1.2.3"
    assert other.is_release_branch("rel-1.2.3") and not other.is_release_branch("release/v1.2.3")
    assert not default.is_release_branch("sprint/x")
    with pytest.raises(names_decide.FormatMismatch):
        other.version_of_branch("sprint/x")


def test_highest_tag_skips_suffixes_and_other_formats() -> None:
    names = names_decide.NameFormats("v{version}")
    tags = ["v1.2.2", "v1.10.0", "v2.0.0-dev.1", "app-1.0.0", "v9"]
    assert names_decide.highest_tag(names, "app", tags) == ("v1.10.0", "1.10.0")
    assert names_decide.highest_tag(names, "app", ["other"]) is None


def test_several_units_need_a_tag_format_with_the_unit() -> None:
    """バージョンの単位が 2 つ以上なら、タグの書式は `{plugin}` を含む（含まなければ別の単位のタグを読むので止める）。"""
    names_decide.NameFormats("v{version}").require_unit_names(["app"])
    names_decide.NameFormats("{plugin}--v{version}").require_unit_names(["a", "b"])
    names_decide.NameFormats(None).require_unit_names(["a", "b"])
    with pytest.raises(names_decide.FormatMismatch, match=r"\{plugin\}"):
        names_decide.NameFormats("v{version}").require_unit_names(["a", "b"])


@pytest.mark.parametrize(
    ("fmt", "name", "want"),
    [
        ("{plugin}--v{version}", "gone--v0.2.0", ("gone", "0.2.0")),
        ("{plugin}@{version}/{plugin}", "kit@1.2.3/kit", ("kit", "1.2.3")),
        ("{plugin}@{version}/{plugin}", "kit@1.2.3/other", None),
        ("v{version}", "v1.2.3", ("", "1.2.3")),
        ("v{version}", "release-1.2.3", None),
        (None, "v1.2.3", None),
    ],
)
def test_unit_of_tag_reads_the_unit_of_any_tag(fmt: str | None, name: str, want: tuple[str, str] | None) -> None:
    """知らない単位（消したプラグイン）のタグも単位とバージョンを読む。書式が単位を持たなければ単位は空文字（#4882）。"""
    assert names_decide.NameFormats(fmt).unit_of_tag(name) == want


# --- 無くした設定の項目が残るとき（#4882。受け入れ条件 14）----------------------------------


def _write_settings(root: Path, name: str, data: dict) -> None:
    (root / ".ndf").mkdir(parents=True, exist_ok=True)
    (root / ".ndf" / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _project_with_heading(heading: bool) -> dict:
    got = section("plugin")
    if heading:
        got["release"]["changelog_heading"] = REMOVED_HEADING
    return {"version": 1, "branch_strategy": got}


def test_release_settings_with_the_changelog_key_stop_with_the_migration(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _write_settings(tmp_path, "release", {"version": 1, "changelog": "CHANGELOG.md"})
    with pytest.raises(decl_mod.NdfSettingsError) as caught:
        decl_mod.load(tmp_path)
    text = str(caught.value)
    assert "/changelog は消す" in text and f"ndf settings migrate --root {tmp_path}" in text
    _write_settings(tmp_path, "release", {"version": 1})
    assert decl_mod.load(tmp_path) == decl_mod.NdfSettings()


def test_branch_strategy_with_the_changelog_heading_stops_with_the_migration(tmp_path: Path) -> None:
    _write_settings(tmp_path, "project", _project_with_heading(True))
    for read in (lambda: branch_strategy.load(tmp_path), lambda: branch_strategy.of_project(_project_with_heading(True))):
        with pytest.raises(branch_strategy.StrategyError) as caught:
            read()
        assert caught.value.exit_id == branch_strategy.PRECONDITION
        assert "/branch_strategy/release/changelog_heading は消す" in caught.value.reason
        assert "ndf settings migrate --root" in caught.value.reason
    _write_settings(tmp_path, "project", _project_with_heading(False))
    assert branch_strategy.load(tmp_path).section == section("plugin")


@pytest.mark.parametrize(
    "argv",
    [
        ["assemble", "--channel", "production", "--base", "main", "--production", "main"],
        ["publish", "--revision", "HEAD"],
    ],
)
def test_assemble_and_publish_stop_on_the_changelog_heading(tmp_path: Path, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    _write_settings(tmp_path, "project", _project_with_heading(True))
    code = release_cli.main([argv[0], "--root", str(tmp_path), "--repo", "o/r", *argv[1:]])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code != 0 and out["status"] == "stopped" and out["cause"]["kind"] == "precondition"
    assert "changelog_heading" in out["summary"] and "ndf settings migrate" in out["summary"]


def test_issue_5119_bundle_branch_round_trips_in_ascending_order() -> None:
    """#5119: まとめの PR のブランチ名は、番号を小さい順につなぎ、同じ番号の並びへ読み戻せる。"""
    assert names_decide.bundle_branch([34, 12]) == "release/bundle-12-34"
    assert names_decide.bundle_branch([7]) == "release/bundle-7"
    assert names_decide.bundle_numbers("release/bundle-12-34") == (12, 34)
    assert names_decide.bundle_numbers(names_decide.bundle_branch([9, 3, 5])) == (3, 5, 9)


@pytest.mark.parametrize(
    "name", ["", "release/v1.2.3", "release/bundle-", "release/bundle-a", "release/bundle-0", "release/bundle-1-", "x/release/bundle-1"]
)
def test_issue_5119_bundle_numbers_reads_only_the_bundle_form(name: str) -> None:
    assert names_decide.bundle_numbers(name) is None


def test_issue_5119_bundle_branch_needs_a_number() -> None:
    with pytest.raises(ValueError):
        names_decide.bundle_branch([])


def test_issue_5119_assembled_branch_is_a_release_branch_or_a_bundle_branch() -> None:
    names = names_decide.NameFormats("v{version}")
    assert names.is_assembled_branch("release/v1.2.3") and names.is_assembled_branch("release/bundle-4-5")
    assert not names.is_assembled_branch("feat/12") and not names.is_assembled_branch("main")
    assert not names.is_release_branch("release/bundle-4-5")
