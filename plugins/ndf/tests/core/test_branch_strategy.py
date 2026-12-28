"""ブランチ戦略の設定を読む部品（`ndf.core.branch_strategy`。#3672・#3681）の単体テスト。

5 種の設定は `tests/fixtures/branch_strategy/` の 1 か所にあり、10 系のテスト（`plugins/ndf/scripts/tests/strategy_fixture.py`）も
同じファイルを読む。
"""

from __future__ import annotations

import json
from pathlib import Path

import git_sandbox
import pytest
from strategy_fixture import KINDS, section

from ndf import contracts
from ndf.core import branch_strategy as bs

RESULT_SCHEMA = contracts.schema_path("io/branch-strategy.result")


@pytest.fixture
def make_repo(tmp_path, monkeypatch):
    git_sandbox.isolate_git(tmp_path, monkeypatch)

    def make(ndf: dict[str, dict]) -> Path:
        root = tmp_path / "repo"
        (root / ".ndf").mkdir(parents=True)
        git_sandbox.sh(root, "init", "-q", "-b", "main")
        for name, doc in ndf.items():
            (root / ".ndf" / name).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        git_sandbox.sh(root, "add", "-A")
        git_sandbox.sh(root, "commit", "-qm", "init", identity=True)
        return root

    return make


# --- スキーマと組み合わせの規則（テスト設計の 2） -----------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_five_kinds_pass_schema(kind):
    assert bs.validate(section(kind)) == []


@pytest.mark.parametrize(
    "rule,kind,edit",
    [
        ("R1", "web-trunk", lambda s: s["branches"].update(base="develop")),
        ("R1", "web-develop", lambda s: s["branches"].update(base="main")),
        ("R3", "plugin", lambda s: s["merge"].update(admin=True)),
        ("R4", "plugin", lambda s: s["release"].update(version_store={"kind": "none"}, tag=None, github_release=False)),
        ("R5", "web-develop", lambda s: s["approval"].update(target="production_pr")),
        ("R6", "web-trunk", lambda s: s["sprint"].update(integrate="check")),
        ("R7", "docs", lambda s: s["channels"].append({"name": "dev", "ref": "main", "workflow": "d.yml"})),
        ("R8", "web-trunk", lambda s: s["release"].update(tag="v{version}", cd={"workflow": "x.yml"})),
        ("R9", "web-develop", lambda s: s["sprint"].update(start="production")),
        ("R10", "docs", lambda s: s["release"].update(version_store={"kind": "plugin"}, github_release=True)),
    ],
)
def test_each_rule_rejects_its_input(rule, kind, edit):
    s = section(kind)
    edit(s)
    assert rule in [f["rule"] for f in bs.validate(s)]


@pytest.mark.parametrize("kind", ["web-trunk", "docs", "plugin"])
def test_7021_trunk_takes_the_direct_merge(kind):
    s = section(kind)
    s["merge"]["method"] = "direct"
    assert s["release_strategy"] == "trunk" and bs.validate(s) == []


def test_datetime_trunk_without_a_version_file_may_tag_and_ask_on_the_release():
    """版番号のファイルを持たない日付と時刻の trunk は、タグと GitHub Release を持ち、版上げで承認を求められる（R4・R8 の外。#6982）。"""
    s = section("web-trunk")
    s["release"].update(version_form="datetime", tag="v{version}", github_release=True)
    s["approval"].update(target="release_pr")
    s["sprint"].update(integrate="check")
    assert bs.validate(s) == []


@pytest.mark.parametrize("key,value", [("merge", {"actor": "human"}), ("approval", {"via": "review"})])
def test_datetime_trunk_without_a_version_file_rejects_human_merge_and_review(key, value):
    """版上げの PR を作らない形には人のマージも GitHub のレビューも無いので、`merge.actor: human` と `approval.via: review` は R13 に落ちる（#6982）。"""
    s = section("web-trunk")
    s["release"].update(version_form="datetime", tag="v{version}", github_release=True)
    s["approval"].update(target="release_pr")
    s["sprint"].update(integrate="check")
    s[key].update(value)
    assert "R13" in [f["rule"] for f in bs.validate(s)]


@pytest.mark.parametrize(
    "ci,release,failed",
    [
        ({"workflow": "ci.yml", "checks": ["leak"]}, {}, False),
        ({"checks": ["leak"]}, {}, False),
        ({}, {}, True),
        ({"checks": []}, {}, True),
        ({"workflows": "ci.yml"}, {}, True),
        ({"workflow": "ci.yml"}, {"version_form": "semver", "tag": None, "github_release": False}, True),
        ({"workflow": "ci.yml"}, {"version_store": {"kind": "json", "path": "package.json", "pointer": "/version"}}, True),
    ],
)
def test_7372_release_ci_is_only_for_the_form_without_a_bump_pull(ci, release, failed):
    """`release.ci` は、版上げの PR を作らない形だけに書け、空と知らないキーは断る。"""
    s = section("web-trunk")
    s["release"].update({"version_form": "datetime", "tag": "v{version}", "github_release": True, "ci": ci, **release})
    s["approval"].update(target="release_pr")
    s["sprint"].update(integrate="check")
    assert bool(bs.validate(s)) == failed


@pytest.mark.parametrize(
    "approval,ok",
    [
        ({"via": "review", "bots": ["github-actions[bot]"]}, True),
        ({"via": "gate", "bots": ["github-actions[bot]"]}, False),
        ({"via": "review", "bots": ["boss"]}, False),
        ({"via": "review", "bots": []}, False),
    ],
)
def test_7047_approval_bots_takes_only_bots_with_review(approval, ok):
    declared = section("web-trunk")
    declared["approval"] |= approval
    assert (bs.validate(declared) == []) is ok


def test_shape_failure_names_the_pointer():
    s = section("docs")
    s["merge"]["method"] = 3
    assert {"rule": "shape", "pointer": "/merge/method"} in bs.validate(s)
    assert {"rule": "shape", "pointer": ""} in bs.validate("not an object")


def test_project_schema_refers_to_the_section_definition():
    schema = contracts.load_json(bs.SCHEMA)
    assert schema["properties"][bs.SECTION]["$ref"] == f"#/$defs/{bs.DEF}"
    assert schema["$defs"][bs.DEF]["properties"]["release_strategy"]["enum"] == ["merge_base_branch", "release_branch", "trunk"]


# --- 読む部品（I1・I3・I4） --------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_load_reads_each_kind(make_repo, kind):
    root = make_repo({"project.json": {"version": 1, "branch_strategy": section(kind)}})
    assert bs.load(root).section == section(kind)


@pytest.mark.parametrize("kind", KINDS)
def test_of_project_reads_the_loaded_settings_without_a_file(make_repo, kind):
    # #3908 の決定 7: 読み込み済みの `.ndf/project.json` の中身から、`load` と同じ検査で `Strategy` を返す
    root = make_repo({"project.json": {"version": 1, "branch_strategy": section(kind)}})
    project = json.loads((root / ".ndf" / "project.json").read_text(encoding="utf-8"))
    assert bs.of_project(project).section == bs.load(root).section


def test_of_project_stops_with_the_same_reason_as_load(make_repo):
    # 検査は `load` と 1 か所のまま: セクションが無い・スキーマに落ちる中身は同じ理由で断る
    with pytest.raises(bs.StrategyError) as without:
        bs.of_project({"version": 1})
    assert "ndf project branch-strategy init" in without.value.reason and without.value.exit_id == bs.PRECONDITION
    bad = section("docs")
    bad["merge"]["admin"] = True
    with pytest.raises(bs.StrategyError) as broken:
        bs.of_project({"version": 1, "branch_strategy": bad})
    assert "R3 `" in broken.value.reason and broken.value.exit_id == bs.VIOLATION


def test_load_stops_without_section(make_repo):
    root = make_repo({"project.json": {"version": 1}})
    with pytest.raises(bs.StrategyError) as e:
        bs.load(root)
    assert "ndf project branch-strategy init" in e.value.reason and e.value.exit_id == bs.PRECONDITION


def test_load_stops_on_schema_and_broken_json(make_repo):
    bad = section("docs")
    bad["merge"]["admin"] = True
    root = make_repo({"project.json": {"version": 1, "branch_strategy": bad}})
    with pytest.raises(bs.StrategyError) as e:
        bs.load(root)
    assert "がスキーマに落ちる: " in e.value.reason and "R3 `" in e.value.reason and e.value.exit_id == bs.VIOLATION
    (root / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    with pytest.raises(bs.StrategyError) as e:
        bs.load(root)
    assert e.value.exit_id == bs.UNREADABLE


def test_load_at_ref_reads_target_branch(make_repo):
    root = make_repo({"project.json": {"version": 1, "branch_strategy": section("docs")}})
    git_sandbox.sh(root, "checkout", "-qb", "other")
    (root / ".ndf" / "project.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert bs.load_at_ref(root, "main").section == section("docs")
    with pytest.raises(bs.StrategyError) as e:
        bs.load_at_ref(root, "nope")
    assert "`nope`" in e.value.reason


def test_pr_4854_load_at_commit_reads_the_commit_not_the_working_files(make_repo):
    """PR 4854 の r1-1: コミットの中身を読み、作業場所の未コミットの変更は使わない。"""
    root = make_repo({"project.json": {"version": 1, "branch_strategy": section("docs")}})
    (root / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "branch_strategy": section("plugin")}), encoding="utf-8")
    assert bs.load_at_commit(bs.Git(cwd=root), "HEAD").section == section("docs")


@pytest.mark.parametrize(
    "files,where",
    [
        ({"project.json": None}, "セクション `branch_strategy` がありません"),
        ({"project.json": 3}, "セクション `branch_strategy` がありません"),
    ],
)
def test_pr_4854_load_at_commit_checks_shape_of_the_commit(make_repo, files, where):
    """PR 4854 の r1-4: トップレベルが JSON オブジェクトでない設定で止まる。"""
    ndf = {"project.json": {"version": 1, "branch_strategy": section("plugin")}, **files}
    root = make_repo(ndf)
    with pytest.raises(bs.StrategyError) as e:
        bs.load_at_commit(bs.Git(cwd=root), "HEAD")
    assert where in e.value.reason


def test_issue_3881_committed_settings_drop_removed_keys_but_working_files_stop(make_repo):
    """#3881: マージ先のブランチのようにコミット済みの設定は、その場で消す項目（読み手が無い）を除いて読む。項目を消す変更の
    Pull Request がマージ先の設定を読めずに落ちないため。作業場所の設定は従来どおり止まり、移す旧いキーはコミットでも止まる。"""
    project = {"version": 1, "branch_strategy": section("plugin")}
    project["branch_strategy"]["reviews"] = {"impl": {"checks": [], "diff": "none"}}
    root = make_repo({"project.json": project})
    assert bs.load_at_ref(root, "main").section == section("plugin")
    assert bs.load_at_commit(bs.Git(cwd=root), "HEAD").section == section("plugin")
    with pytest.raises(bs.StrategyError) as e:
        bs.load(root)
    assert "/branch_strategy/reviews は消す" in e.value.reason


def test_get_reads_one_value():
    s = bs.Strategy(section("mobile"))
    assert bs.get(s, "/branches/base") == "develop"
    assert bs.get(s, "/verify") is None
    assert bs.get(s, "/channels/0/name") == "stable"
    for missing in ("/nope", "/channels/9", "branches"):
        with pytest.raises(bs.StrategyError):
            bs.get(s, missing)


# --- スナップショット（I13） -------------------------------------------------------------------


def test_snapshot_digest_and_diff():
    s = bs.Strategy(section("plugin"))
    snap = bs.snapshot(s, "start")
    assert snap["source"] == "start" and snap["section"] == section("plugin") and snap["section"] is not s.section
    reordered = bs.Strategy(json.loads(json.dumps(section("plugin"), sort_keys=True)))
    assert bs.snapshot(reordered, "start")["digest"] == snap["digest"]
    assert bs.snapshot_diff(snap, s) == []
    changed = section("plugin")
    changed["merge"]["method"] = "strict"
    del changed["verify"]
    assert bs.snapshot_diff(snap, bs.Strategy(changed)) == ["/merge/method", "/verify"]


# --- マージ先と起点（テスト設計の 22） -------------------------------------------------------------

EXPECT = {
    # 種類: (スプリントの PR のマージ先, スプリントの起点)
    "web-develop": ("develop", "develop"),
    "web-trunk": ("main", "main"),
    "mobile": ("develop", "main"),
    "docs": ("main", "main"),
    "plugin": ("main", "main"),
}


@pytest.mark.parametrize("kind", KINDS)
def test_five_kinds_targets(kind):
    s = bs.Strategy(section(kind))
    assert (s.pr_target("sprint"), s.sprint_start_ref()) == EXPECT[kind]
    assert s.pr_target("release") == "main"


def test_doc_target():
    mobile = bs.Strategy(section("mobile"))
    assert mobile.pr_target("doc", "sprint/x") == "sprint/x"
    assert mobile.pr_target("doc", "sprint/x", integrated=True) == "sprint/x"
    docs = bs.Strategy(section("docs"))
    assert docs.pr_target("doc", "sprint/x") == "sprint/x" and docs.pr_target("doc", "sprint/x", integrated=True) == "main"
    assert bs.Strategy(section("web-develop")).pr_target("doc") == "develop"
    with pytest.raises(ValueError):
        mobile.pr_target("doc")
    with pytest.raises(ValueError):
        docs.pr_target("other")


# --- 作成の結果のコントラクト ---------------------------------------------------------------------------


def test_result_schema_takes_each_status():
    ok = {
        "status": "ok",
        "kind": "docs",
        "values": section("docs"),
        "evidence": [{"source": "preset", "ref": "docs", "value": "/"}],
        "questions": [],
        "diff": [{"op": "add", "path": "/branch_strategy", "value": {}}],
        "digest": "0" * 64,
        "failed": [],
        "warnings": [],
    }
    ask = {"status": "ask", "kind": None, "questions": [{"pointer": "/kind", "why": "no_kind", "candidates": list(KINDS), "evidence": []}]}
    stopped = {"status": "stopped", "failed": [{"rule": "R2", "pointer": "/"}]}
    for result in (ok, ask, stopped):
        assert contracts.schema_errors(result, RESULT_SCHEMA) == []
    assert contracts.schema_errors({"status": "done"}, RESULT_SCHEMA)
    assert contracts.schema_errors({**stopped, "extra": 1}, RESULT_SCHEMA)


def test_project_phase_reads_the_declared_value_or_none():
    assert bs.project_phase({}) is None
    assert bs.project_phase({"version": 1, "phase": "early"}) == "early"
    assert bs.project_phase({"version": 1, "phase": "x"}) is None


@pytest.mark.parametrize(
    ("row", "passes"),
    [
        (
            {
                "include_base": True,
                "merge_actor": "ndf",
                "deploy": {"command": "./s {revision}", "env": ["AWS_PROFILE"], "timeout_seconds": 9},
            },
            True,
        ),
        ({"deploy": "deploy-qa.yml"}, True),
        ({"merge_actor": "bot"}, False),
        ({"deploy": {"env": ["AWS_PROFILE"]}}, False),  # command が無い
        ({"deploy": {"command": "./s", "env": ["GH_TOKEN"]}}, False),  # 本番の届け先と同じく予約した名前は渡せない
    ],
)
def test_verify_branch_settings_shape(row, passes):
    strategy = section("web-trunk")
    strategy["branches"]["verify"] = [{"branch": "qa/epsilon", **row}]
    assert (bs.validate(strategy) == []) is passes


def _channels(**release):
    s = section("web-trunk")
    form = {"version_store": {"kind": "none"}, "version_form": "channels", "tag": "{version}", "github_release": True, "cd": None}
    s["release"].update({**form, "stable": {"severe_label": "重い不具合"}, **release})
    s["approval"].update(target="release_pr")
    s["sprint"].update(integrate="check")
    return s


def test_7451_channels_の形は_stable_の設定と一緒に書ける():
    assert bs.validate(_channels(ci={"workflow": "ci.yml"})) == []


@pytest.mark.parametrize("release", [{"version_form": "datetime"}, {"github_release": False}, {"tag": None}])
def test_7451_channels_の形とほかの形を混ぜた設定は_R15_に落ちる(release):
    assert "R15" in [f["rule"] for f in bs.validate(_channels(**release))]


def test_7451_channels_の形は_stable_の設定と人の承認の経路を省けない():
    s = _channels()
    del s["release"]["stable"]
    assert "R15" in [f["rule"] for f in bs.validate(s)]
    s = _channels()
    s["merge"]["actor"] = "human"
    assert "R13" in [f["rule"] for f in bs.validate(s)]
