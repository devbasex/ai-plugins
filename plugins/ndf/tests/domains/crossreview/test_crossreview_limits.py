"""cross-review の上限（#2468）と、上限を足す前から守る振る舞い。相手役と修正担当は偽物、git は一時の origin で本物を打つ
（`test_crossreview_run` の形）。
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from ndf import contracts
from ndf.adapters import agents
from ndf.core.converge import participants
from ndf.domains.crossreview import criteria_decide, drive, settings, store
from ndf.domains.crossreview import finish_decide as fin

from ._repos import Repos, commit
from .test_crossreview_run import PR, Fake, _push_to_pr, _run, _state


def _declare(main: Path, body: dict) -> None:
    """実行者のメインディレクトリ `main` の `.ndf/review.json` を書く。"""
    (main / ".ndf").mkdir(parents=True, exist_ok=True)
    (main / ".ndf" / "review.json").write_text(json.dumps(body), encoding="utf-8")


# --- 今の振る舞いの退行テスト（受け入れ条件 2・6） -----------------------------------------------


class RequestsChanges(Fake):
    """指摘が 0 件なのに、判定の文字は REQUEST_CHANGES を返す相手役。"""

    def __call__(self, spec: agents.Launch) -> agents.AgentStatus:
        got = super().__call__(spec)
        spec.paths.out.write_text(json.dumps({"verdict": "REQUEST_CHANGES", "findings": []}) + "\n", encoding="utf-8")
        return got


def test_issue_2468_2_a_round_without_findings_converges_whatever_the_reviewers_verdict_says(
    wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """上限に達した最後のラウンドで指摘が 0 件なら、終わり方は max_rounds でなく converged になる。"""
    fake = RequestsChanges(tmp_path / "st", {})
    code, got = _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    assert (code, got["status"], got["metrics"]) == (0, "ok", {"rounds": 1, "findings": 0})
    assert _state(fake.state_dir)["rounds"][-1]["verdict"] == fin.CONVERGED
    assert store.read_object(fake.state_dir / drive.SUMMARY_NAME)["final"] == fin.CONVERGED
    assert sorted(fake.calls) == ["codex", "kiro"]


def test_a_rerun_after_convergence_reviews_the_added_diff(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """収束した後に差分を足して打ち直すと、上限の数が同じでもラウンドを回す。"""
    state_dir = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(state_dir, {}), wt, "--max-rounds", "1")
    commit(repos.other, "doc.md", "# 設計\n\n## セクション C\n\n足した\n", "セクション C")
    _push_to_pr(repos)
    again = Fake(state_dir, {})
    code, got = _run(capsys, monkeypatch, again, wt, "--max-rounds", "1")
    assert (code, got["status"]) == (0, "ok")
    assert sorted(again.calls) == ["codex", "kiro"]
    state = _state(state_dir)
    assert state["pr"] == PR
    assert [r["verdict"] for r in state["rounds"]] == [fin.CONVERGED, fin.CONVERGED]
    assert state["rounds"][0]["head"] != state["rounds"][1]["head"]


# --- 上限の設定（.ndf/review.json の limits） ------------------------------------------------------


def _limits(limits: object) -> criteria_decide.ProjectLimits:
    return criteria_decide.project_limits_of({"version": 1, "focus": [], "limits": limits}, "r")


def test_issue_2468_project_limits_of_reads_the_declared_keys_and_leaves_the_rest_empty() -> None:
    assert _limits({"rounds": 4, "seconds": 1800.5, "usd": 5}) == criteria_decide.ProjectLimits(4, 1800.5, 5.0)
    rounds = _limits({"rounds": 4.0}).rounds
    assert (rounds, type(rounds)) == (4, int)
    assert _limits({"usd": 0.5}) == criteria_decide.ProjectLimits(usd=0.5)
    assert _limits({}) == criteria_decide.ProjectLimits()
    assert criteria_decide.project_limits_of({"version": 1, "focus": []}, "r") == criteria_decide.ProjectLimits()


@pytest.mark.parametrize(
    "limits",
    [
        None,
        [],
        {"round": 3},
        {"rounds": 0},
        {"rounds": 1.5},
        {"rounds": True},
        {"rounds": "3"},
        {"rounds": None},
        {"seconds": 0},
        {"seconds": -1},
        {"seconds": False},
        {"seconds": "3600"},
        {"seconds": float("inf")},
        {"usd": 0},
        {"usd": float("nan")},
        {"usd": 10**400},
    ],
)
def test_issue_2468_project_limits_of_a_wrong_shape_is_invalid(limits: object) -> None:
    with pytest.raises(criteria_decide.ReviewDeclInvalid, match="limits"):
        _limits(limits)


@pytest.mark.parametrize(
    "limits",
    ["dummy-secret", {"dummy-secret": 1}, {"rounds": 1, "token": "dummy-secret"}, {"usd": "dummy-secret"}],
)
def test_issue_2468_project_limits_of_errors_do_not_repeat_the_written_values(limits: object) -> None:
    """例外の文は結果 JSON に出るので、書かれた値と知らないキーの名前を載せない。"""
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits(limits)
    assert "dummy-secret" not in str(got.value)


@pytest.mark.parametrize(
    "body",
    [None, {"version": 1, "focus": []}, {"version": 1, "focus": [], "limits": {}}],
)
def test_issue_2468_6_without_declared_limits_seconds_and_usd_take_the_defaults(tmp_path: Path, body: object) -> None:
    """上限を書かないプロジェクトは秒と費用だけに既定が入り、ラウンドには上限を置かない。"""
    if body is not None:
        _declare(tmp_path / "main", body)
    assert settings.read_settings(tmp_path / "main", tmp_path / "wt").limits == criteria_decide.ProjectLimits(None, 3600, 20)


def test_issue_2468_declared_limits_replace_the_defaults(tmp_path: Path) -> None:
    _declare(tmp_path / "main", {"version": 1, "focus": [], "limits": {"rounds": 2, "usd": 50}})
    got = settings.read_settings(tmp_path / "main", tmp_path / "wt")
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(2, 3600, 50), False)


def _link_settings(main: Path, holder: Path, link: str) -> None:
    """`main` の `.ndf`（`dir`）か `review.json`（`file`）を、`holder` の同じ名前へのシンボリックリンクにする。"""
    if link == "dir":
        main.mkdir(parents=True, exist_ok=True)
        (main / ".ndf").symlink_to(holder / ".ndf")
    else:
        (main / ".ndf").mkdir(parents=True)
        (main / ".ndf" / "review.json").symlink_to(holder / ".ndf" / "review.json")


@pytest.mark.parametrize("link", ["dir", "file"])
@pytest.mark.parametrize("target", ["wt", "outside"])
@pytest.mark.parametrize("limits", [{"rounds": 999, "usd": 999}, {"seconds": -1}, None])
def test_issue_2468_limits_through_a_symlink_are_not_read(tmp_path: Path, link: str, target: str, limits: object) -> None:
    """`.ndf` か `review.json` がシンボリックリンクなら、リンク先によらず `limits` の値もキーの有無も見ずに既定を使い、
    重点は読む（PR が書き換えられるリンク先に `limits` を足しても、上限は変わらずレビューも止まらない）。"""
    main, holder = tmp_path / "main", tmp_path / target
    body: dict = {"version": 1, "focus": ["重点"]}
    if limits is not None:
        body["limits"] = limits
    _declare(holder, body)
    _link_settings(main, holder, link)
    got = settings.read_settings(main, tmp_path / "wt")
    assert (got.focus, got.limits, got.limits_linked) == (("重点",), criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_linked_ndf_without_review_json_is_marked_linked(tmp_path: Path) -> None:
    """`.ndf` がリンクで `review.json` がまだ無い構成も、リンク先へ足した `limits` は読まれないので `limits_linked` を立てる。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _link_settings(main, holder, "dir")
    got = settings.read_settings(main, tmp_path / "wt")
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_switch_right_after_finding_no_review_json_reads_the_new_file(tmp_path: Path, monkeypatch) -> None:
    """リンクの `.ndf` に `review.json` が無いと決めた直後に、通常のディレクトリへ切り替わって `review.json` が現れても、
    判定からやり直して、現れたファイルの `limits` を使う。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _link_settings(main, holder, "dir")
    present = participants.setting_present
    switched: list[bool] = []

    def switch_after(path: Path) -> bool:
        got = present(path)
        if not switched:
            switched.append(True)
            (main / ".ndf").unlink()
            _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
        return got

    monkeypatch.setattr(participants, "setting_present", switch_after)
    got = settings.read_settings(main, tmp_path / "wt")
    assert switched
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 5), False)


def test_issue_2468_a_switch_back_while_checking_presence_reads_the_absent_setting(tmp_path: Path, monkeypatch) -> None:
    """`review.json` が無いリンクの `.ndf` へ切り戻すのと、有無の判定が重なってリンク切れと見えても、判定からやり直し、
    切り戻した後の「設定が無い」状態として読む（`invalid` で止めない）。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
    present = participants.setting_present
    switched: list[bool] = []

    def switch_back_mid_check(path: Path) -> bool:
        if not switched:
            switched.append(True)
            (main / ".ndf" / "review.json").unlink()
            (main / ".ndf").rmdir()
            (main / ".ndf").symlink_to(holder / ".ndf")
            raise participants.SettingUnreadable(f"{path} はリンク切れで、設定を読めない")
        return present(path)

    monkeypatch.setattr(participants, "setting_present", switch_back_mid_check)
    got = settings.read_settings(main, tmp_path / "wt")
    assert switched
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_switch_and_back_inside_the_presence_check_reads_the_absent_setting(tmp_path: Path, monkeypatch) -> None:
    """`review.json` の無いリンクの `.ndf` で、有無の判定の途中に切り替えと切り戻しが挟まり、前後ともリンクのまま
    リンク切れと見えても、判定からやり直し、「設定が無い」状態として読む（`invalid` で止めない）。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _link_settings(main, holder, "dir")
    present = participants.setting_present
    switched: list[bool] = []

    def switch_and_back_mid_check(path: Path) -> bool:
        if switched:
            return present(path)
        switched.append(True)
        (main / ".ndf").unlink()
        _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
        (main / ".ndf" / "review.json").unlink()
        (main / ".ndf").rmdir()
        (main / ".ndf").symlink_to(holder / ".ndf")
        raise participants.SettingUnreadable(f"{path} はリンク切れで、設定を読めない")

    monkeypatch.setattr(participants, "setting_present", switch_and_back_mid_check)
    got = settings.read_settings(main, tmp_path / "wt")
    assert switched
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_switch_back_between_presence_and_read_reads_the_absent_setting(tmp_path: Path, monkeypatch) -> None:
    """有無を確かめた後、読む前に `review.json` の無いリンクの `.ndf` へ切り戻されて読めなくても、判定からやり直し、
    切り戻した後の「設定が無い」状態として読む（`invalid` で止めない）。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
    present = participants.setting_present
    switched: list[bool] = []

    def switch_back_after(path: Path) -> bool:
        got = present(path)
        if not switched:
            switched.append(True)
            (main / ".ndf" / "review.json").unlink()
            (main / ".ndf").rmdir()
            (main / ".ndf").symlink_to(holder / ".ndf")
        return got

    monkeypatch.setattr(participants, "setting_present", switch_back_after)
    got = settings.read_settings(main, tmp_path / "wt")
    assert switched
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_switch_and_back_around_the_presence_check_reads_the_absent_setting(tmp_path: Path, monkeypatch) -> None:
    """`review.json` の無いリンクの `.ndf` から切り替えた直後に有無を確かめてファイルを見つけ、読む前に元のリンクへ
    切り戻されても（前後ともリンク）、読めなかったので確かめ直し、「設定が無い」状態として読む。"""
    main, holder = tmp_path / "main", tmp_path / "outside"
    (holder / ".ndf").mkdir(parents=True)
    _link_settings(main, holder, "dir")
    present = participants.setting_present
    switched: list[bool] = []

    def switch_and_back(path: Path) -> bool:
        if switched:
            return present(path)
        switched.append(True)
        (main / ".ndf").unlink()
        _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
        got = present(path)
        (main / ".ndf" / "review.json").unlink()
        (main / ".ndf").rmdir()
        (main / ".ndf").symlink_to(holder / ".ndf")
        return got

    monkeypatch.setattr(participants, "setting_present", switch_and_back)
    got = settings.read_settings(main, tmp_path / "wt")
    assert switched
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 20), True)


def test_issue_2468_a_switch_from_a_link_while_reading_does_not_take_the_old_limits(tmp_path: Path, monkeypatch) -> None:
    """読んでいる間に `.ndf` のリンクが通常のディレクトリへ置き換わっても、読んだ前のリンク先の `limits` は使わず、
    判定からやり直して、切り替わった後の通常のファイルの `limits` を使う。"""
    main, holder = tmp_path / "main", tmp_path / "wt"
    _declare(holder, {"version": 1, "focus": [], "limits": {"rounds": 999, "usd": 999}})
    _link_settings(main, holder, "dir")
    read = Path.read_bytes

    def switch_then_read(self: Path) -> bytes:
        got = read(self)
        if (main / ".ndf").is_symlink():
            (main / ".ndf").unlink()
            _declare(main, {"version": 1, "focus": [], "limits": {"usd": 5}})
        return got

    monkeypatch.setattr(Path, "read_bytes", switch_then_read)
    got = settings.read_settings(main, tmp_path / "wt")
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(None, 3600, 5), False)


def test_issue_2468_a_switch_back_and_forth_while_reading_does_not_take_the_link_target_limits(tmp_path: Path, monkeypatch) -> None:
    """読む前と後は通常のディレクトリでも、その間に切り戻しと再切り替えが挟まったときは、途中のリンク先の `limits` を使わない
    （リンクでないと確かめたディレクトリのファイルを読む）。切り替えは `review.json` を開くどの経路（`os.open`・`io.open`）でも
    起こし、実際に起きたことも確かめる。"""
    main, holder = tmp_path / "main", tmp_path / "wt"
    _declare(holder, {"version": 1, "focus": [], "limits": {"rounds": 999, "usd": 999}})
    _declare(main, {"version": 1, "focus": [], "limits": {"rounds": 2}})
    swaps: list[str] = []

    def swapping(real):  # type: ignore[no-untyped-def]
        def opener(name, *args, **kwargs):  # type: ignore[no-untyped-def]
            busy = bool(swaps) and swaps[-1] == "busy"
            if busy or isinstance(name, int) or Path(os.fsdecode(name)).name != "review.json":
                return real(name, *args, **kwargs)
            ndf, kept = main / ".ndf", main / ".ndf.new"
            swaps.append("busy")
            os.replace(ndf, kept)
            ndf.symlink_to(holder / ".ndf")
            try:
                return real(name, *args, **kwargs)
            finally:
                ndf.unlink()
                os.replace(kept, ndf)
                swaps[-1] = "swapped"

        return opener

    monkeypatch.setattr(os, "open", swapping(os.open))
    monkeypatch.setattr(io, "open", swapping(io.open))
    got = settings.read_settings(main, tmp_path / "wt")
    assert swaps and set(swaps) == {"swapped"}
    assert (got.limits, got.limits_linked) == (criteria_decide.ProjectLimits(2, 3600, 20), False)


def test_issue_2468_wrong_limits_stop_the_run_before_any_launch(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    _declare(repos.main, {"version": 1, "focus": [], "limits": {"seconds": -1}})
    fake = Fake(tmp_path / "st", {})
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")
    assert fake.calls == []


@pytest.mark.parametrize(
    ("body", "valid"),
    [
        ({"version": 1, "focus": [], "limits": {"rounds": 4, "seconds": 3600, "usd": 20}}, True),
        ({"version": 1, "focus": [], "limits": {}}, True),
        ({"version": 1, "focus": [], "limits": {"rounds": 0}}, False),
        ({"version": 1, "focus": [], "limits": {"seconds": 0}}, False),
        ({"version": 1, "focus": [], "limits": {"minutes": 1}}, False),
        ({"version": 3, "focus": [], "limits": {"rounds": 4}}, False),
    ],
)
def test_issue_2468_the_settings_schema_takes_limits_only_in_version_1(body: dict, valid: bool) -> None:
    assert (contracts.schema_errors(body, "schemas/ndf-settings/review.schema.json") == []) is valid
