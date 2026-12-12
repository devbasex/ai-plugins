"""MVV 判定へ未公開環境の定義と当たる範囲を渡し、当たらない判定（`exempted`）を受けて記録する（#5037 の条件 4・9・13・14）。

偽の GitHub・LLM のスタブ・設計のブランチの作業場所は `test_mvv_gate` のものを使う。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf import contracts
from ndf.adapters import github
from ndf.domains.records import environments_decide as ed
from ndf.domains.records import jsonl, mvv, mvv_gate
from ndf.progress import model

from . import test_mvv_gate as base
from .test_mvv_gate import DOCS, FOLLOW, TIP, Ask, Hub, _inputs, start_answer

repo = base.repo
no_git = base.no_git
notes = base.notes

# 未公開のホスト名を環境の名前と対象に持つ定義（架空の値）
SECRET_HOST = "db.unreleased.example.test"
DEFINED = json.dumps(
    {
        "version": 1,
        "unreleased": [
            {
                "name": f"dev {SECRET_HOST}",
                "stage": "development",
                "targets": ["compose.yml", f"{SECRET_HOST} の DB"],
                "private": [SECRET_HOST],
            }
        ],
    }
)
RAW = {
    "item": "C4",
    "environment": f"dev {SECRET_HOST}",
    "target": 1,
    "operation": "delete",
    "matched_by": "host",
    "restore": "regenerate",
}
KEPT = {**RAW, "environment": 0, "matched": True}
CONDITION = "影響が、プロジェクトが定めた未公開環境の中だけに残る"


def _gate(root: Path, start: Any, answer: dict[str, Any] = FOLLOW, hub: Optional[Hub] = None) -> tuple[dict[str, Any], Ask]:
    ask, held = Ask(answer), hub or Hub(5, {**DOCS, "start": start})
    return mvv_gate.gate(root, "design", _inputs(), lambda r, remote=None, repo=None: held, ask), ask


def test_the_material_carries_the_scope_and_the_definition_right_after_the_redlines(no_git: Path) -> None:
    out, ask = _gate(no_git, start_answer(DEFINED))
    ((_, material, _),) = ask.calls
    assert material.index("- P1:") < material.index("環境 0: ") < material.index("対象 1: ") < material.index("## NDF の共通原則")
    # 条件は 1 度だけ載り、「すべて当たる」の文と並ばない。コミットは載せない（判定の再利用のキーが変わるため）
    assert material.count(CONDITION) == 1 and ed.ALL_APPLY not in material and TIP not in material
    assert out["environments"] == {"state": "defined", "commit": TIP, "repo": "o/r"}


@pytest.mark.parametrize(
    ("start", "state", "commit", "told"),
    [
        (start_answer(), "absent", TIP, "定義が無い"),
        (start_answer("{壊れた"), "unreadable", TIP, "定義を読めない"),
        (start_answer(DEFINED, project="{壊れた"), "unreadable", TIP, "定義を読めない"),
        (None, "unreadable", "", "定義を読めない"),
    ],
    ids=["absent", "broken-definition", "broken-settings", "no-answer"],
)
def test_without_a_readable_definition_everything_applies(no_git: Path, start: Any, state: str, commit: str, told: str) -> None:
    out, ask = _gate(no_git, start, {**FOLLOW, "exempted": [RAW]})
    ((_, material, _),) = ask.calls
    assert told in material and ed.ALL_APPLY in material and CONDITION not in material
    assert out["environments"] == {"state": state, "commit": commit, "repo": "o/r"}
    # 定義が無ければ、当たらない判定はどれも合わず、省かない
    assert (out["skip"], out["why"]) == (False, ["当たらない判定が定義に合わない: 1 件（C4）"])
    assert out["verdict"]["exempted"] == [{"item": "C4", "matched": False}]


def test_a_matched_exemption_is_recorded_and_noted_by_number_only(repo: Path, notes: list[tuple[int, str]]) -> None:
    """条件 14: 記録の行・出力・PR のコメントに残す形で写り、環境の名前と定義の値が出ない。再利用した判定でも同じ。"""
    leaking = {**FOLLOW, "reasons": [f"{SECRET_HOST} は未公開"], "basis": [SECRET_HOST], "exempted": [RAW]}
    out, _ = _gate(repo, start_answer(DEFINED), leaking)
    assert out["skip"] is True and (out["verdict"]["exempted"], out["verdict"]["exempted_commit"]) == ([KEPT], TIP)
    again, ask = _gate(repo, start_answer(DEFINED), leaking)
    assert ask.calls == [] and again["verdict"] == out["verdict"] and again["skip"] is True
    rows, broken = jsonl.read_rows(mvv.record_path("mvv-validation"), kind="mvv-validation")
    assert broken == [] and [(r["exempted"], r["exempted_commit"]) for r in rows] == [([KEPT], TIP)] * 2
    text = notes[0][1]
    assert model.exempt_text(KEPT) in text and f"https://github.com/o/r/blob/{TIP}/.ndf/environments.json" in text
    assert SECRET_HOST not in json.dumps([out, rows], ensure_ascii=False) + "".join(t for _, t in notes)
    assert contracts.schema_errors({"mvv_gate": out}, model.CONTEXT) == []


def test_an_exemption_outside_the_definition_is_dropped_and_keeps_the_gate(no_git: Path, notes: list[tuple[int, str]]) -> None:
    bad = {**RAW, "environment": "prod.secret.example.test"}
    out, _ = _gate(no_git, start_answer(DEFINED), {**FOLLOW, "exempted": [RAW, bad]})
    assert (out["skip"], out["why"]) == (False, ["当たらない判定が定義に合わない: 1 件（C4）"])
    assert out["verdict"]["exempted"] == [KEPT, {"item": "C4", "matched": False}]
    assert "prod.secret" not in json.dumps(out, ensure_ascii=False) + notes[0][1]


def test_a_redline_keeps_the_gate_even_with_a_matched_exemption(no_git: Path) -> None:
    out, _ = _gate(no_git, start_answer(DEFINED), {**FOLLOW, "exempted": [RAW], "boundary": ["C2: 認可を変える"]})
    assert (out["skip"], out["why"]) == (False, ["レッドラインに当たる: C2: 認可を変える"])


def test_the_definition_is_read_from_the_development_start_branch(no_git: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """起点が既定ブランチと違えば、起点の定義を読む（照会が 1 回増える）。その照会の失敗は定義だけを読めないとし、承認の対象は保つ。"""
    project = json.dumps({"branch_strategy": {"branches": {"base": "develop", "production": "main"}}})
    tip = "e" * 40
    hub = Hub(5, {**DOCS, "start": start_answer(project=project)})
    asked: list[dict[str, str]] = []

    def aliased(selections: dict[str, str]) -> dict[str, Any]:
        asked.append(selections)
        return {"base": {"target": {"oid": tip, "file": {"oid": "o", "object": {"text": DEFINED}}}}}

    monkeypatch.setattr(hub, "aliased", aliased, raising=False)
    out, _ = _gate(no_git, None, hub=hub)
    assert out["environments"]["commit"] == tip and len(asked) == 1 and "refs/heads/develop" in asked[0]["base"]

    def fail(selections: dict[str, str]) -> dict[str, Any]:
        raise github.GitHubError("届かない")

    hub = Hub(5, {**DOCS, "start": start_answer(project=project)})
    monkeypatch.setattr(hub, "aliased", fail, raising=False)
    out, _ = _gate(no_git, None, hub=hub)
    assert (out["environments"]["state"], out["skip"], "target" in out) == ("unreadable", True, True)


def test_a_github_failure_still_judges_without_a_definition(no_git: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub(5, DOCS)

    def fail(*args: Any) -> Any:
        raise github.GitHubError("届かない")

    monkeypatch.setattr(hub, "branch_file_with", fail)
    out, ask = _gate(no_git, None, hub=hub)
    assert len(ask.calls) == 1 and ed.ALL_APPLY in ask.calls[0][1] and out["environments"]["state"] == "unreadable"
    assert out["skip"] is False and "target" not in out and out["why"][0].startswith("マージ先の設定を読めない")


def test_the_verdict_schema_takes_only_the_six_fields() -> None:
    def errors(rows: Any) -> list[str]:
        return contracts.schema_errors({**FOLLOW, "exempted": rows}, contracts.schema_path(mvv_gate.VERDICT_SCHEMA))

    assert errors([]) == [] and errors([RAW]) == []
    for bad in ("C4", [{**RAW, "reason": "文"}], [{**RAW, "target": -1}], [{k: v for k, v in RAW.items() if k != "restore"}]):
        assert errors(bad)
    assert contracts.schema_errors({k: v for k, v in FOLLOW.items() if k != "exempted"}, contracts.schema_path(mvv_gate.VERDICT_SCHEMA))


def _defined(name: str, private: list[str], ended: Optional[dict[str, str]] = None) -> str:
    env: dict[str, Any] = {"name": name, "stage": "development", "targets": ["compose.yml", "検証用の DB"], "private": private}
    return json.dumps({"version": 1, "unreleased": [{**env, **({"ended": ended} if ended else {})}]})


def test_an_environment_name_quoted_in_free_text_is_masked_without_private(repo: Path, notes: list[tuple[int, str]]) -> None:
    """`private` が空の定義でも、判定役が理由・レッドライン・根拠に写した環境の名前は記録・出力・コメントに出ない。"""
    hidden = "qa-hidden-zz01"
    raw = {**RAW, "environment": hidden}
    answer = {**FOLLOW, "reasons": [f"{hidden} の中だけ"], "basis": [hidden], "exempted": [raw]}
    out, _ = _gate(repo, start_answer(_defined(hidden, [])), answer)
    assert out["skip"] is True and out["verdict"]["exempted"] == [{**raw, "environment": 0, "matched": True}]
    rows, _ = jsonl.read_rows(mvv.record_path("mvv-validation"), kind="mvv-validation")
    assert hidden not in json.dumps([out, rows], ensure_ascii=False) + "".join(t for _, t in notes)


def test_a_reused_verdict_is_masked_by_the_current_definition(repo: Path, notes: list[tuple[int, str]]) -> None:
    """`private` だけを足した定義では判定を再利用し、前の判定の自由記述にも今の伏せ方を当てる。"""
    leaked = "late.example.test"
    answer = {**FOLLOW, "reasons": [f"{leaked} は検証用"], "exempted": []}
    first, _ = _gate(repo, start_answer(_defined("dev", [])), answer)
    assert leaked in json.dumps(first, ensure_ascii=False)
    again, ask = _gate(repo, start_answer(_defined("dev", [leaked])), answer)
    assert ask.calls == []
    rows, _ = jsonl.read_rows(mvv.record_path("mvv-validation"), kind="mvv-validation")
    assert leaked not in json.dumps([again, rows[-1]], ensure_ascii=False) + notes[-1][1]


def test_a_failed_answer_leaves_only_the_kind_in_the_diagnosis(no_git: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """形に合わなかった回答の先頭と検証の誤り（`got.cause`）は、診断の記録へ渡さない。"""
    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(mvv_gate.mvv, "record_failure", lambda row: recorded.append(dict(row)) or f"id{len(recorded)}")
    held = Hub(5, {**DOCS, "start": start_answer(DEFINED)})
    out = mvv_gate.gate(no_git, "design", _inputs(), lambda r, remote=None, repo=None: held, Ask(None, ok=False))
    assert out["skip"] is False
    (row,) = [r for r in recorded if r["kind"] == "llm_no_answer"]
    assert "形が合わない" not in row["cause"] and "needs_human" in row["cause"]


def test_an_environment_ended_while_judging_keeps_the_gate(repo: Path) -> None:
    """判定の後、省く前に起点の定義を読み直し、当たらない判定の環境が終わっていれば省かない。"""
    ended = start_answer(_defined(f"dev {SECRET_HOST}", [SECRET_HOST], {"on": "2026-12-12", "reason": "published"}))
    hub = Hub(5, {**DOCS, "start": start_answer(DEFINED), "restart": ended})
    out, _ = _gate(repo, None, {**FOLLOW, "exempted": [RAW]}, hub=hub)
    assert (out["skip"], out["why"][-1], "target" in out) == (False, mvv_gate.DEFINITION_MOVED, False)
    kept = Hub(5, {**DOCS, "start": start_answer(DEFINED)})
    out, _ = _gate(repo, None, {**FOLLOW, "exempted": [RAW]}, hub=kept)
    assert out["skip"] is True and kept.requests == 2


def test_a_kept_verdict_reads_no_more_than_the_first_request(no_git: Path) -> None:
    """省かない判定は、判定の前の 1 回の要求のほかに設定・設計文書・定義を読まない。"""
    hub = Hub(5, {**DOCS, "start": start_answer(DEFINED)})
    out, _ = _gate(no_git, None, {**FOLLOW, "exempted": [RAW], "boundary": ["C2: 認可を変える"]}, hub=hub)
    assert out["skip"] is False and hub.requests == 1


def test_a_value_withheld_while_judging_is_masked_before_the_record(repo: Path, notes: list[tuple[int, str]]) -> None:
    """判定を待つ間に `private` へ足された値も、読み直した定義で伏せてから記録・出力・コメントに載せる。"""
    late = "late.example.test"
    before, after = _defined("qa-zz01", []), _defined("qa-zz01", [late])
    hub = Hub(5, {**DOCS, "start": start_answer(before), "restart": start_answer(after)})
    answer = {**FOLLOW, "reasons": [f"{late} は検証用"], "exempted": [{**RAW, "environment": "qa-zz01"}]}
    out, _ = _gate(repo, None, answer, hub=hub)
    rows, _ = jsonl.read_rows(mvv.record_path("mvv-validation"), kind="mvv-validation")
    assert out["skip"] is True and len(rows) == 1
    assert late not in json.dumps([out, rows], ensure_ascii=False) + notes[0][1]


def test_posted_notes_with_a_newly_withheld_value_are_replaced(
    repo: Path, notes: list[tuple[int, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`private` に値を足して判定し直すと、値の残る判定のコメントを、前の head のものも含めて伏せた本文へ置き換える。"""
    leaked = "late.example.test"
    answer = {**FOLLOW, "reasons": [f"{leaked} は検証用"]}
    start = start_answer(_defined("qa-zz01", []))
    _gate(repo, None, answer, hub=Hub(5, {**DOCS, "start": start, "head": "i" * 40}))
    _gate(repo, None, answer, hub=Hub(5, {**DOCS, "start": start}))
    posted = [c._replace(comment_id=i) for i, c in enumerate(base._as_posted(notes), 1)]
    quoted = posted[0]._replace(comment_id=3, body=f"{posted[0].body}\n{leaked} の引用")
    assert all(leaked in c.body for c in posted)

    def rejudge(comments: list[github.Authored]) -> tuple[dict[str, Any], list[int]]:
        deleted: list[int] = []
        hub = Hub(5, {**DOCS, "start": start_answer(_defined("qa-zz01", [leaked])), "comments": comments})
        monkeypatch.setattr(hub, "delete_comment", deleted.append, raising=False)
        return _gate(repo, None, answer, hub=hub)[0], deleted

    out, deleted = rejudge([*posted, quoted])
    assert deleted == [1, 2] and len(notes) == 4 and out["noted"] is True
    assert all(leaked not in text and ed.MASKED in text for _, text in notes[2:])
    assert out["note_url"].endswith("issuecomment-4")
    # 置き換えた後の再実行は、伏せたコメントをそのまま使い、投稿も削除もしない
    again, deleted = rejudge(base._as_posted(notes)[2:])
    assert deleted == [] and len(notes) == 4 and again["noted"] is True
