"""承認の材料（#5996）: 設計の承認・本番へのマージの承認の `--status` に、変わる動作などの項目が、取れなかったものと無いものを分けて出る。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.adapters.ci import Check
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer

from .test_run import Fake, _with_phase, run_with_mode

KEYS = {"behavior_change", "impact", "verification", "unverified", "rollback", "change_size"}
DESIGN_KEYS = {"what", "summary", "diff", "design_review"}
MERGE_KEYS = {"what", "pulls", "head", "into", "deploys_checked", "risks"}
ROLLBACK = {"steps": "前のバージョンを入れ直す", "minutes": 10, "data_change": False}
AREAS = [
    {"area": "api", "result": "unchanged", "detail": "引数の表を比べた"},
    {"area": "data", "result": "unchecked", "detail": "移行を試していない"},
    {"area": "config", "result": "changed", "detail": "項目が 1 つ増える"},
]
TOLD: dict[str, Any] = {
    "behavior": {"before": "一覧に全件が出る", "after": "絞り込める"},
    "impact": {"changed": ["一覧の画面"], "areas": AREAS},
    "criteria": [{"criterion": "絞り込める", "met": True, "test": "test_filter"}],
    "unverified": [{"what": "1 万件の速さ", "impact": "一覧が遅くなる"}],
    "rollback": ROLLBACK,
}
MAJOR = {"severity": "major", "aspect": "public_contract", "path": "a.txt", "line": 1, "body": "引数の形が変わる"}
MINOR = {**MAJOR, "severity": "minor", "body": "気になる"}


class Told(Fake):
    """`material` を添えて回答する AI。"""

    def __init__(self, main: Path, material: Optional[dict[str, Any]]):
        super().__init__(main)
        self.material, self.checks = material, [Check("test", "done", "success", 1), Check("lint", "running", "", 2)]

    def ask(self, *args: Any, **kw: Any) -> Answer:
        return super().ask(*args, **kw)._replace(material=self.material)

    def ci_checks(self, commit: str) -> list[Check]:
        return self.checks


def _approval(main: Path, outside: Fake, title: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """承認で止めて、`--status` の `approval` を返す。出力は fixture `_checked_emit` がコントラクトのスキーマと照らす。"""
    if not (main / ".ndf/run").exists():
        _with_phase(main, "early")
    outside.issue_text = {"title": title, "body": "本文"}
    assert run_with_mode(main, outside)["status"] == flow.WAITING
    monkeypatch.chdir(main)
    capsys.readouterr()
    assert run_cli.main(["--status"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got["items"][0]["approval"]


def _merge_approval(main: Path, outside: Told, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """standard の設計を承認し、本番へのマージの承認で止めて `approval` を返す。"""
    _approval(main, Told(main, None), "機能を足す", monkeypatch, capsys)
    flow.answer(flow.Job.open(7, main / ".ndf/run", main, outside), True)
    return _approval(main, outside, "機能を足す", monkeypatch, capsys)


def test_設計の承認の_status_に変わる動作から変更の量までが出て_今の項目も残る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        contracts.schema_errors(
            {"summary": "", "pr_title": "", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": TOLD}, ANSWER_SCHEMA
        )
        == []
    )
    got = _approval(repo, Told(repo, {**TOLD, "criteria": None}), "機能を足す", monkeypatch, capsys)
    assert set(got) == DESIGN_KEYS | KEYS
    assert (got["what"], got["summary"], list(got["design_review"])) == ("設計", "要約", ["skipped"]) and "+1" in got["diff"]
    assert got["behavior_change"] == {"state": "known", **TOLD["behavior"]}
    assert got["impact"]["changed"] == ["一覧の画面"]
    assert [got["impact"][a]["result"] for a in ("api", "data", "config")] == ["unchanged", "unchecked", "changed"]
    assert [got["verification"][k]["state"] for k in ("criteria", "ci", "review")] == ["unavailable", "unavailable", "none"]
    assert got["unverified"] == {"state": "known", "items": TOLD["unverified"]}
    assert got["rollback"] == {"state": "known", **ROLLBACK}
    assert got["change_size"] == {"state": "known", "files": 1, "additions": 1, "deletions": 1}


def test_本番へのマージの承認の_status_に受け入れ条件_CI_レビューと直しが出て_今の項目も残る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Told(repo, TOLD)
    outside.findings = [[MAJOR, MINOR], [MINOR]]
    got = _merge_approval(repo, outside, monkeypatch, capsys)
    assert set(got) == MERGE_KEYS | KEYS
    assert got["verification"]["criteria"] == {"state": "known", "items": TOLD["criteria"]}
    checks = {"result": "running", "head": got["head"], "passed": 1, "failed": [], "running": ["lint"]}
    assert got["verification"]["ci"] == {"state": "known", **checks}
    review = got["verification"]["review"]
    assert (review["rounds"], review["fixes"]) == (2, 1)
    assert [(f["round"], f["severity"], f["handed_to_fix"]) for f in review["findings"]] == [
        (1, "major", True),
        (1, "minor", False),
        (2, "minor", False),
    ]
    assert [u["what"] for u in got["unverified"]["items"]] == ["1 万件の速さ", *got["risks"]]  # NDF が見つけた危険も未確認に数える
    assert got["change_size"]["files"] == 1


def test_取れなかった項目は理由を持ち_無いと確かめた項目と見分けられる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = Told(repo, {**TOLD, "unverified": []})
    assert _approval(repo, empty, "機能を足す", monkeypatch, capsys)["unverified"] == {
        "state": "none",
        "detail": "確かめていないことは無い",
    }
    lost = Told(repo, None)  # AI が材料を書かず、CI もまだ無い
    lost.checks = []
    got = _merge_approval(repo, lost, monkeypatch, capsys)
    assert got["what"] == "本番へのマージ"
    for item in (got["behavior_change"], got["impact"], got["unverified"], got["rollback"], got["verification"]["criteria"]):
        assert (item["state"], item["reason"]) == ("unavailable", "AI の回答に無い")
    assert got["verification"]["ci"]["state"] == "unavailable" and got["verification"]["ci"]["reason"]
    assert [u["what"] for u in got["unverified"]["items"]] == got["risks"]


def test_CI_を読めなくても承認を求め_取れなかったと出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(commit: str) -> list[Check]:
        raise RuntimeError("届かない")

    outside = Told(repo, {**TOLD, "criteria": []})
    outside.ci_checks = broken  # type: ignore[method-assign]
    got = _approval(repo, outside, "文言を直す", monkeypatch, capsys)["verification"]
    assert got["ci"] == {"state": "unavailable", "reason": "RuntimeError: 届かない"}
    assert got["criteria"] == {"state": "none", "detail": "Issue に受け入れ条件が無い"}


def test_strict_の設計の承認には設計のレビューの指摘と直しへ渡したかが出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from .test_run import _strict

    outside = Told(repo, TOLD)
    _strict(outside)
    outside.findings = [[MAJOR, MINOR]]
    got = _approval(repo, outside, "承認の経路を変える", monkeypatch, capsys)
    review = got["verification"]["review"]
    assert (review["rounds"], review["fixes"], [f["handed_to_fix"] for f in review["findings"]]) == (1, 1, [True, False])
    assert got["design_review"] == {"rounds": 1, "findings": [MAJOR, MINOR]}  # 今の項目の形は変わらない
