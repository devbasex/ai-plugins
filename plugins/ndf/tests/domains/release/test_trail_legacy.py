"""更新の前（NDF 11.0.52 まで）に提示・回答したリリースの承認を引き継ぐ（#4795 の Task 6。設計の「更新の前に提示・回答したリリース」）。

古い形の提示は 4 行とリポジトリ・PR 番号を持たず、古い形の回答は「回答した提示:」を持たない。古い資料の届き方のセクションが示した
操作と届け先が今の設定と同じで、提示の後にマージ先とその設定が変わっていないと証明できるときだけ引き継ぎ、それ以外は新しい形の
資料で質問し直すことを確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters.github import Authored
from ndf.core import release_approval
from ndf.domains.release import approval_decide, forms_decide, trail

import merge_hub

from ._fakes import HEAD, section
from .test_trail import MATERIAL, _ci_counts, _copies, _present, _presentations, _release_hub, _run

FIXTURES = Path(__file__).parent / "fixtures"
# NDF 11.0.52 の `materials_decide.render` が出した資料そのもの（ai-plugins の形と、tag が null の service の形）
LEGACY_PLUGIN = (FIXTURES / "legacy-11.0.52-package-plugin.md").read_text(encoding="utf-8")
LEGACY_SERVICE = (FIXTURES / "legacy-11.0.52-service.md").read_text(encoding="utf-8")
PLUGIN_DELIVERIES = [
    {
        "target": "ndf プラグイン（Claude Code・Codex）", "kind": "auto", "channel": "production", "versioned": True,
        "trigger": ".github/workflows/release-cd.yml（main へのマージでタグと GitHub Release を作る）",
    },
    {
        "target": "GitHub Pages のインストーラ", "kind": "auto", "trigger": "pages.yml（main へのマージで公開する）", "channel": None,
        "versioned": True,
    },
]  # fmt: skip
# ai-plugins と同じ形（タグにはバージョンの保存先と CD が要る。設定のスキーマの R8・R10）
PLUGIN = {
    "form": "package-plugin", "version_store": {"kind": "plugin"}, "plugin": "ndf", "runtimes": ["claude", "codex"],
    "tag": "{plugin}--v{version}", "github_release": True, "cd": {"workflow": "release-cd.yml"}, "deliveries": PLUGIN_DELIVERIES,
}  # fmt: skip
SERVICE_DELIVERIES = [
    {
        "target": "本番環境",
        "kind": "auto",
        "trigger": "deploy.yml（main へのマージで反映する）",
        "channel": "production",
        "versioned": False,
    }
]
SERVICE = {"form": "service", "tag": None, "github_release": False, "deliveries": SERVICE_DELIVERIES}
# 古い形の提示・回答のコメントの ID と投稿の時刻（タイムラインに載せる）
SHOWN_ID, ANSWER_ID = 101, 102
SHOWN_AT = "2026-11-28T10:00:00Z"


def _project(release: dict[str, Any], **merge: Any) -> str:
    """`web-trunk` の設定のリリースの値（と `merge` の値）を差し替えた `.ndf/project.json` の本文。"""
    got = section("web-trunk")
    got["release"] = {**got["release"], **release}
    got["merge"] = {**got["merge"], **merge}
    return merge_hub.project_text(got)


def _timeline(base_changed: bool = False, config_pulls: tuple = (("main", True, "2026-11-27T00:00:00Z"),)) -> dict[str, Any]:
    """タイムラインの照会の `repository` の値。`base_changed` なら提示の後にマージ先の変更がある。"""
    nodes: list[dict[str, Any]] = [
        {"__typename": "IssueComment", "databaseId": SHOWN_ID, "createdAt": SHOWN_AT},
        {"__typename": "IssueComment", "databaseId": ANSWER_ID, "createdAt": "2026-11-28T10:05:00Z"},
    ]
    if base_changed:
        nodes.append({"__typename": "BaseRefChangedEvent", "createdAt": "2026-11-28T11:00:00Z"})
    linked = [{"baseRefName": b, "merged": m, "mergedAt": t} for b, m, t in config_pulls]
    history = {"nodes": [{"associatedPullRequests": {"nodes": linked}}]}
    return {"pullRequest": {"timelineItems": {"nodes": nodes}}, "ref": {"target": {"history": history}}}


def _legacy_request(material: str) -> str:
    """NDF 11.0.52 の `render_request` が書いた提示（4 行とリポジトリ・PR 番号が無い）。"""
    sha = trail.material_digest(material)
    return f"{release_approval.REQUEST_MARK}\n{approval_decide.HEAD_LINE} `{HEAD}`\n{release_approval.MATERIAL_LINE} `{sha}`\n\n{material.rstrip()}\n"


def _legacy_hub(
    monkeypatch: pytest.MonkeyPatch, release: dict[str, Any], material: str, *answers: str, author_id: int = 1, **hub_args: Any
) -> merge_hub.ReleaseHub:
    """古い形の提示と、「回答した提示:」を持たない利用者の回答（`answers`）を置いた PR。設定は `release` の値を持つ。"""
    files = {"main": (_project(release), "c1")}
    hub = _release_hub(monkeypatch, files=files, timeline=_timeline(), made=200, **hub_args)
    sha = trail.material_digest(material)
    hub.comments_of[7] = [Authored("octocat", "OWNER", _legacy_request(material), author_id=author_id, comment_id=SHOWN_ID)]
    for i, value in enumerate(answers):
        body = release_approval.render_trail(value, HEAD, "user", sha)
        hub.comments_of[7].append(Authored("octocat", "OWNER", body, author_id=author_id, comment_id=ANSWER_ID + i))
    return hub


@pytest.mark.parametrize(("release", "material"), [(PLUGIN, LEGACY_PLUGIN), (SERVICE, LEGACY_SERVICE)])
@pytest.mark.parametrize("value", ["approved", "rejected"])
def test_i2_a_legacy_answer_is_carried_over_when_the_material_and_the_settings_match(
    monkeypatch, capsys, last_result, tmp_path, release, material, value
) -> None:
    """I2（古い形の提示）: NDF 11.0.52 の資料が示した操作と届け先が今の設定と同じで、マージ先とその設定が提示の後に変わって
    いなければ、present は提示し直さずに写しを補うコマンドを返し、その写しを ndf ci merge が数える（条件 8）。照会は 1 回。"""
    hub = _legacy_hub(monkeypatch, release, material, value)
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "ok" and got["outputs"]["state"] == value and hub.calls.count("timeline") == 1
    assert len(_presentations(hub)) == 1 and got["next"]["argv"][got["next"]["argv"].index("--resume") + 1] == str(ANSWER_ID)
    resumed = _run(capsys, last_result, got["next"])
    assert resumed["outputs"]["merge_approval"] == "written"
    (copy,) = _copies(hub)
    assert copy.origin == ANSWER_ID and copy.target.base == "main" and copy.production
    counted = _ci_counts(hub)
    assert (counted is not None and counted.origin == ANSWER_ID) if value == "approved" else counted is None
    # 写しを補った後の present は、引き継いだ回答の状態と次のマージを返し、もう写しを補わない
    again = _present(capsys, last_result, tmp_path)
    assert again["status"] == "ok" and "--resume" not in again.get("next", {}).get("argv", []) and len(_copies(hub)) == 1


@pytest.mark.parametrize(
    "changed",
    [
        {"tag": None},
        {"github_release": False},
        {"deliveries": [PLUGIN_DELIVERIES[0]]},
        {"deliveries": [PLUGIN_DELIVERIES[0], {**PLUGIN_DELIVERIES[1], "trigger": "pages.yml（手で公開する）"}]},
        {"form": "service", "tag": None, "github_release": False},
    ],
    ids=["tag", "github_release", "one_delivery_less", "one_delivery_changed", "form"],
)
def test_i2_a_legacy_answer_is_asked_again_when_the_material_shows_another_reach(
    monkeypatch, capsys, last_result, tmp_path, changed
) -> None:
    """I2（古い形の提示）: tag・github_release・届け先の行のどれか 1 つが古い資料と違えば引き継がず、新しい形の資料で提示し直す。
    照会は打たない（安い確かめで止まる）。"""
    hub = _legacy_hub(monkeypatch, {**PLUGIN, **changed}, LEGACY_PLUGIN, "approved")
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate" and "routes" in got and "timeline" not in hub.calls
    assert [p.fixed is not None for p in _presentations(hub)] == [False, True] and _ci_counts(hub) is None


@pytest.mark.parametrize(
    "timeline",
    [
        _timeline(base_changed=True),
        # 設定を変えたコミットが、提示より前に別のブランチ宛ての PR でマージされ、提示の後にマージ先へ fast-forward された
        _timeline(config_pulls=(("develop", True, "2026-11-27T00:00:00Z"),)),
        # 設定を変えた PR が提示の後にマージ先へマージされた
        _timeline(config_pulls=(("main", True, "2026-11-28T12:00:00Z"),)),
        _timeline(config_pulls=()),
        None,
    ],
    ids=["base_changed", "fast_forwarded", "merged_after", "no_pull", "unreadable"],
)
def test_i2_a_legacy_answer_is_asked_again_when_the_base_or_its_settings_may_have_changed(
    monkeypatch, capsys, last_result, tmp_path, timeline
) -> None:
    """I2（古い形の提示）: 届け先と操作が同じでも、提示の後にマージ先が変わったか、マージ先の設定が変わっていないと証明できない
    （別のブランチ宛ての PR の mergedAt は使わない）か、タイムラインを読めなければ、引き継がずに新しく提示する。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved")
    hub.timeline = timeline
    # 提示の後にマージ先の設定の merge.method だけを変えた（届き方は同じ）
    hub.files = {"main": (_project(PLUGIN, method="strict"), "c1")}
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate" and hub.calls.count("timeline") == 1 and len(_presentations(hub)) == 2


def test_i2_a_legacy_answer_is_not_carried_over_when_the_pr_changes_the_release_settings(
    monkeypatch, capsys, last_result, tmp_path
) -> None:
    """I2（古い形の提示）: PR の HEAD のリリースの設定がマージ先と違えば、古い資料がマージ先の設定と一致しても引き継がない。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved")
    hub.head_files[HEAD] = (_project({**PLUGIN, "github_release": False}), "h1")
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate" and len(_presentations(hub)) == 2 and "timeline" not in hub.calls


def test_a_legacy_answer_recorded_by_another_account_is_asked_again(monkeypatch, capsys, last_result, tmp_path) -> None:
    """古い形の承認の書き手: 古い形の承認を token と別のアカウントが記録した PR では、写しを補うコマンドを返さずに、今のアカウントで
    新しく提示する（ndf ci merge は別のアカウントの回答から作った写しを数えない）。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved", author_id=2)
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate" and "next" not in got
    assert [p.author_id for p in _presentations(hub)] == [2, 1] and _ci_counts(hub) is None


def test_reask_does_not_carry_over_a_legacy_answer(monkeypatch, capsys, last_result, tmp_path) -> None:
    """古い形の提示には回答できないので、--reask では引き継がずに新しい形の資料で質問し直す。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved")
    got = _present(capsys, last_result, tmp_path, MATERIAL, "--reask")
    assert got["status"] == "gate" and len(_presentations(hub)) == 2 and "timeline" not in hub.calls


def test_resume_refuses_a_legacy_answer_that_can_no_longer_be_carried_over(monkeypatch, capsys, last_result, tmp_path) -> None:
    """写しを補う --resume も present と同じ古い形の分岐で確かめ、提示の後にマージ先が変わっていれば写しを書かない。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved")
    command = _present(capsys, last_result, tmp_path)["next"]
    hub.timeline = _timeline(base_changed=True)
    refused = _run(capsys, last_result, command)
    assert refused["status"] == "stopped" and "present を打ち直して" in refused["cause"]["detail"] and _copies(hub) == []


def test_i1_a_legacy_rejection_to_one_base_does_not_revoke_the_approval_to_the_new_base(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I1（古い形の却下）: 古い形の提示へのマージ先 develop 宛ての却下の後に、マージ先を main へ変えて提示し直して承認すると、
    ndf ci merge と CD の判定は main への承認を数える。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "rejected")
    hub.timeline = _timeline(base_changed=True)
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate"
    _run(capsys, last_result, got["routes"]["approved"])
    counted = _ci_counts(hub)
    assert counted is not None and counted.answer == "approved" and trail.read(hub, 7).judgment.state == "approved"


def test_i1_a_legacy_rejection_revokes_earlier_approvals_when_the_timeline_cannot_be_read(
    monkeypatch, capsys, last_result, tmp_path
) -> None:
    """I1（古い形の却下）: タイムラインを読めずマージ先を特定できないときは、却下より前の同じ HEAD への承認を数えず、新しい形で
    質問し直す。"""
    hub = _legacy_hub(monkeypatch, PLUGIN, LEGACY_PLUGIN, "approved", "rejected")
    hub.timeline = None
    got = _present(capsys, last_result, tmp_path)
    assert got["status"] == "gate" and _ci_counts(hub) is None and trail.read(hub, 7).judgment.state != "approved"


def _plugin_facts(**changed: Any) -> forms_decide.ApprovalFacts:
    project = json.loads(_project({**PLUGIN, **changed}))
    return forms_decide.facts_of(project["branch_strategy"], "main")


def test_legacy_reach_matches_reads_what_the_old_material_showed() -> None:
    """`legacy_reach_matches`: NDF 11.0.52 の資料の写しと同じ設定で真、届け先の順を入れ替えても真。`tag`・`github_release`・
    届け先の 1 行のどれかを変えるか、本番でないマージ先・表に無い文・本番でない資料なら偽。"""
    lines = forms_decide.legacy_reach_lines(LEGACY_PLUGIN)
    assert lines is not None and forms_decide.legacy_reach_matches(lines, _plugin_facts())
    assert forms_decide.legacy_reach_matches((lines[0], lines[2], lines[1]), _plugin_facts())
    assert not forms_decide.legacy_reach_matches(lines, _plugin_facts(tag=None))
    assert not forms_decide.legacy_reach_matches(lines, _plugin_facts(github_release=False))
    assert not forms_decide.legacy_reach_matches(lines, _plugin_facts(deliveries=PLUGIN_DELIVERIES[:1]))
    assert not forms_decide.legacy_reach_matches(lines, _plugin_facts()._replace(base="develop"))
    assert not forms_decide.legacy_reach_matches((lines[0] + "。", *lines[1:]), _plugin_facts())
    assert forms_decide.legacy_reach_lines(LEGACY_PLUGIN.replace("（production）", "（dev）", 1)) is None
    # 新しい形の届き方の行を組み直して比べる実装は、リリースの設定が同じ標準の古い資料を引き継げない
    assert forms_decide.reach_line(_plugin_facts()) != lines[0]


def test_legacy_presentation_of_links_the_nearest_earlier_presentation() -> None:
    """`legacy_presentation_of`: 前で最も新しい提示に結び付き、提示より前の回答と SHA-256 が違う回答は結び付けない。"""
    first, second = (release_approval.Presentation(o, HEAD, "m" * 64, True, comment_id=o) for o in (1, 3))
    answer = release_approval.Trail(4, "octocat", "approved", HEAD, "user", "m" * 64)
    assert release_approval.legacy_presentation_of(answer, [first, second]) == second
    assert release_approval.legacy_presentation_of(answer._replace(order=2), [first, second]) == first
    assert release_approval.legacy_presentation_of(answer._replace(order=0), [first, second]) is None
    assert release_approval.legacy_presentation_of(answer._replace(material="n" * 64), [first, second]) is None
    assert release_approval.legacy_presentation_of(answer._replace(presentation=3), [first, second]) is None
