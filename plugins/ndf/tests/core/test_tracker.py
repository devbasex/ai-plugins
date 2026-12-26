"""Issue の管理先の判定（`ndf.core.tracker`。#5418）の単体テスト。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.core import tracker

CFG: dict[str, Any] = {
    "issues": {
        "primary": "redmine",
        "redmine": {
            "url": "https://redmine.example.com/redmine",
            "project": "ndf",
            "statuses": {"done": 5, "rejected": 6, "reopen": 2},
            "branch_prefix": "feature/",
        },
    }
}
ENV = {"REDMINE_SERVER": "https://redmine.example.com/redmine"}


def _main(tmp_path: Path, doc: Any) -> Path:
    (tmp_path / ".ndf").mkdir(exist_ok=True)
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path


def _with(**redmine: Any) -> dict[str, Any]:
    doc = json.loads(json.dumps(CFG))
    doc["issues"]["redmine"].update(redmine)
    return doc


def test_kind_of_returns_the_declared_value_as_it_is(tmp_path: Path) -> None:
    assert tracker.kind_of(_main(tmp_path, CFG)) == "redmine"
    assert tracker.kind_of(_main(tmp_path, {"issues": {"primary": "github"}})) == "github"


@pytest.mark.parametrize(
    ("doc", "expected"),
    [
        pytest.param({"issues": {"primary": "markdown"}}, "markdown", id="markdown-is-not-rounded-to-github"),
        pytest.param({}, None, id="undeclared"),
        pytest.param({"issues": {"primary": "unknown"}}, None, id="unknown"),
    ],
)
def test_kind_of_does_not_round_other_values(tmp_path: Path, doc: Any, expected: Optional[str]) -> None:
    assert tracker.kind_of(_main(tmp_path, doc)) == expected


def test_kind_of_of_an_unreadable_file_is_undeclared(tmp_path: Path) -> None:
    main = _main(tmp_path, {})
    (main / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert tracker.kind_of(main) is None


def test_redmine_config_keeps_the_public_url_and_the_endpoint_apart(tmp_path: Path) -> None:
    cfg = tracker.redmine_config(
        _main(tmp_path, _with(url="https://redmine.example.com/redmine/")), {"REDMINE_SERVER": "https://key.example.net"}
    )
    assert (cfg.url, cfg.url_public, cfg.endpoint) == ("https://redmine.example.com/redmine", True, "https://key.example.net")
    assert (cfg.project, cfg.statuses, cfg.branch_prefix) == ("ndf", {"done": 5, "rejected": 6, "reopen": 2}, "feature/")


def test_redmine_config_reads_a_setting_without_url(tmp_path: Path) -> None:
    doc = _with()
    del doc["issues"]["redmine"]["url"]
    cfg = tracker.redmine_config(_main(tmp_path, doc), ENV)
    assert (cfg.url, cfg.url_public, cfg.endpoint) == (None, False, ENV["REDMINE_SERVER"])


def test_redmine_config_includes_subprojects_only_when_set(tmp_path: Path) -> None:
    assert tracker.redmine_config(_main(tmp_path, CFG), ENV).include_subprojects is False
    assert tracker.redmine_config(_main(tmp_path, _with(include_subprojects=True)), ENV).include_subprojects is True
    with pytest.raises(tracker.ConfigError, match="issues.redmine.include_subprojects"):
        tracker.redmine_config(_main(tmp_path, _with(include_subprojects="yes")), ENV)


def test_redmine_config_does_not_stop_without_the_endpoint(tmp_path: Path) -> None:
    """`REDMINE_SERVER` が無ければ設定の `url` を接続先の識別に使い、どちらも無ければ None（接続先は redmine-cli が決める。#5574）。"""
    assert tracker.redmine_config(_main(tmp_path, CFG), {}).endpoint == CFG["issues"]["redmine"]["url"]
    doc = _with()
    del doc["issues"]["redmine"]["url"]
    assert tracker.redmine_config(_main(tmp_path, doc), {}).endpoint is None


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        pytest.param({"project": None}, "issues.redmine.project", id="no-project"),
        pytest.param({"statuses": None}, "issues.redmine.statuses", id="no-statuses"),
        pytest.param({"statuses": {"done": "5", "rejected": 6, "reopen": 2}}, "issues.redmine.statuses.done", id="status-not-int"),
        pytest.param({"statuses": {"done": 5, "rejected": 6}}, "issues.redmine.statuses.reopen", id="status-missing"),
        pytest.param({"branch_prefix": None}, "issues.redmine.branch_prefix", id="no-prefix"),
        pytest.param({"branch_prefix": "feat/"}, "issues.redmine.branch_prefix", id="same-as-ndf"),
        pytest.param({"branch_prefix": "feat/x/"}, "issues.redmine.branch_prefix", id="under-ndf"),
        pytest.param({"branch_prefix": "sprint/"}, "issues.redmine.branch_prefix", id="sprint"),
        pytest.param({"branch_prefix": "Feature/"}, "issues.redmine.branch_prefix", id="upper"),
        pytest.param({"branch_prefix": "feature"}, "issues.redmine.branch_prefix", id="no-slash"),
        pytest.param({"url": "http://redmine.example.com"}, "issues.redmine.url", id="url-not-https"),
    ],
)
def test_redmine_config_names_the_broken_field(tmp_path: Path, patch: dict[str, Any], field: str) -> None:
    doc = _with()
    for key, value in patch.items():
        if value is None:
            del doc["issues"]["redmine"][key]
        else:
            doc["issues"]["redmine"][key] = value
    with pytest.raises(tracker.ConfigError) as err:
        tracker.redmine_config(_main(tmp_path, doc), ENV)
    assert field in str(err.value)


def test_redmine_config_reports_the_first_broken_field_in_a_fixed_order(tmp_path: Path) -> None:
    """現状固定: 今の実装の文と、複数が壊れているときに言う順を期待値にした（#7309）。"""
    doc = _with(url=1, project=2, statuses={"done": True, "rejected": 6, "reopen": 2}, branch_prefix="release/x/", include_subprojects=1)
    said = []
    for key in ("url", "project", "statuses", "branch_prefix", "include_subprojects"):
        with pytest.raises(tracker.ConfigError) as err:
            tracker.redmine_config(_main(tmp_path, doc), ENV)
        said.append(str(err.value))
        doc["issues"]["redmine"][key] = {**CFG["issues"]["redmine"], "include_subprojects": True}[key]
    assert said == [
        "issues.redmine.url は https:// で始まる URL で書く: 1",
        "issues.redmine.project は文字列で書く",
        "issues.redmine.statuses.done は整数で書く: True",
        "issues.redmine.branch_prefix 'release/x/' は NDF の接頭辞 'release/' と重なる",
        "issues.redmine.include_subprojects は true か false で書く: 1",
    ]
    assert tracker.redmine_config(_main(tmp_path, doc), ENV).include_subprojects is True


def test_redmine_config_takes_redmine_server_as_the_cli_reads_it(tmp_path: Path) -> None:
    """`REDMINE_SERVER` は redmine-cli が読む値なので、NDF は形を縛らず末尾の `/` だけを除いて識別に使う。"""
    assert tracker.redmine_config(_main(tmp_path, CFG), {"REDMINE_SERVER": "http://x.example.com/"}).endpoint == "http://x.example.com"


def test_redmine_config_without_the_section_names_it(tmp_path: Path) -> None:
    with pytest.raises(tracker.ConfigError, match="issues.redmine"):
        tracker.redmine_config(_main(tmp_path, {"issues": {"primary": "redmine"}}), ENV)


def test_endpoint_of_is_a_short_stable_digest() -> None:
    got = tracker.endpoint_of("https://redmine.example.com")
    assert len(got) == 16 and got == tracker.endpoint_of("https://redmine.example.com")
    assert got != tracker.endpoint_of("https://redmine.example.org")


@pytest.fixture
def cfg(tmp_path: Path) -> tracker.RedmineConfig:
    return tracker.redmine_config(_main(tmp_path, CFG), ENV)


@pytest.mark.parametrize(
    "text",
    [
        "#R123",
        "redmine#123",
        "R#123",
        "#123",
        "123",
        "https://redmine.example.com/redmine/issues/123",
        "https://REDMINE.example.com/redmine/issues/123/",
        "https://redmine.example.com:443/redmine/issues/123",
        "https://redmine.example.com/redmine/issues/123.json",
    ],
)
def test_parse_ref_accepts_every_form(cfg: tracker.RedmineConfig, text: str) -> None:
    assert tracker.parse_ref(text, cfg) == 123


@pytest.mark.parametrize(
    "text",
    [
        "https://github.com/o/r/issues/123",
        "https://other.example.com/redmine/issues/123",
        "https://redmine.example.com/issues/123",
        "https://redmine.example.com:8443/redmine/issues/123",
        "abc",
        "redmine#x",
        "",
    ],
)
def test_parse_ref_rejects_other_targets(cfg: tracker.RedmineConfig, text: str) -> None:
    with pytest.raises(tracker.RefError):
        tracker.parse_ref(text, cfg)


def test_parse_ref_falls_back_to_the_endpoint_without_a_public_url(tmp_path: Path) -> None:
    doc = _with()
    del doc["issues"]["redmine"]["url"]
    cfg = tracker.redmine_config(_main(tmp_path, doc), ENV)
    assert tracker.parse_ref("https://redmine.example.com/redmine/issues/7", cfg) == 7


def test_bare_refs_return_only_bare_and_closing_forms() -> None:
    text = "Fixes #123\nsee #123 and redmine#123 and #9\nCloses: #124"
    assert tracker.bare_refs(text, {123}) == ("Fixes #123", "#123")
    assert tracker.bare_refs("redmine#123 only", {123}) == ()
    assert tracker.bare_refs("resolved #124 #9", {123, 124}) == ("resolved #124",)


def test_work_branch_name_builds_prefix_number_summary(cfg: tracker.RedmineConfig) -> None:
    assert tracker.work_branch_name(cfg, 123, "add-x") == "feature/123-add-x"
    assert tracker.work_branch_name(cfg, 1, "x") == "feature/1-x"


@pytest.mark.parametrize("summary", ["Add-x", "add x", "add--x", "-x", "x-", ""])
def test_work_branch_name_rejects_a_bad_summary(cfg: tracker.RedmineConfig, summary: str) -> None:
    with pytest.raises(tracker.RefError):
        tracker.work_branch_name(cfg, 1, summary)


@pytest.mark.parametrize(
    ("branch", "expected"),
    [
        ("sprint/foo", True),
        ("sprint/5418-x", True),
        ("feature/123-add-x", True),
        ("feature/add-x", False),
        ("feature/123", False),
        ("feat/issue-1-x", False),
        ("design/5418", False),
        ("release/v1", False),
        ("main", False),
    ],
)
def test_is_work_branch_on_redmine(tmp_path: Path, branch: str, expected: bool) -> None:
    assert tracker.is_work_branch(branch, _main(tmp_path, CFG)) is expected


@pytest.mark.parametrize("doc", [{"issues": {"primary": "github"}}, {"issues": {"primary": "markdown"}}, {}])
def test_is_work_branch_keeps_todays_answer_off_redmine(tmp_path: Path, doc: Any) -> None:
    main = _main(tmp_path, doc)
    assert tracker.is_work_branch("sprint/foo", main) is True
    assert tracker.is_work_branch("feature/1-x", main) is False
    assert tracker.is_work_branch("feat/1-x", main) is False


def test_is_work_branch_does_not_raise_on_a_broken_redmine_setting(tmp_path: Path) -> None:
    main = _main(tmp_path, {"issues": {"primary": "redmine"}})
    assert tracker.is_work_branch("sprint/x", main) is True
    assert tracker.is_work_branch("feature/1-x", main) is False


@pytest.mark.parametrize("text", ["12", "#12", "#R12", "redmine#12", "R#12"])
def test_issue_number_reads_every_form(text: str) -> None:
    assert tracker.issue_number(text) == 12


@pytest.mark.parametrize("text", ["", "R12", "#r12", "o/r#12", "#R12a"])
def test_issue_number_rejects_other_forms(text: str) -> None:
    with pytest.raises(ValueError, match="Issue の番号として読めない"):
        tracker.issue_number(text)


def test_the_written_number_follows_the_tracker(tmp_path: Path) -> None:
    main = _main(tmp_path, CFG)
    assert tracker.shown_ref(main, 12) == "#R12"
    assert tracker.ticket_link(main, 12, ENV) == ("#R12", "https://redmine.example.com/redmine/issues/12")
    main = _main(tmp_path, {"issues": {"primary": "redmine"}})  # 壊れた設定でも名前は出し、リンクだけを省く
    assert tracker.ticket_link(main, 12, ENV) == ("#R12", None)
    main = _main(tmp_path, {"issues": {"primary": "github"}})
    assert (tracker.shown_ref(main, 12), tracker.ticket_link(main, 12, ENV)) == ("#12", None)


def test_the_writing_rule_is_given_only_on_redmine(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    assert "`#R番号`" in tracker.writing_rule(_main(tmp_path, CFG))
    assert tracker.writing_rule(_main(tmp_path, {"issues": {"primary": "github"}})) == ""
