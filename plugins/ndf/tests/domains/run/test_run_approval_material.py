"""承認の材料（#5996）: 本番へのマージの承認の `--status` に、変わる動作などの項目が、取れなかったものと無いものを分けて出る。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.adapters.ci import Check
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, material
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer

from .test_run import Fake, _with_phase, run_with_mode

KEYS = {"design", "behavior_change", "impact", "verification", "unverified", "rollback", "change_size"}
MERGE_KEYS = {"what", "route", "pulls", "diff", "head", "into", "brief", "deploys_checked", "risks"}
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


def test_本番へのマージの承認の_status_に受け入れ条件_CI_レビューと直しが出て_今の項目も残る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answered = {"summary": "", "pr_title": "", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": TOLD}
    assert contracts.schema_errors(answered, ANSWER_SCHEMA) == []
    outside = Told(repo, TOLD)
    outside.findings = [[MAJOR, MINOR], [MINOR]]
    got = _approval(repo, outside, "機能を足す", monkeypatch, capsys)
    assert set(got) == MERGE_KEYS | KEYS
    assert (got["what"], got["diff"]) == ("『題』: 本番へのマージ", "https://github.com/o/r/pull/70/files")  # 実物の差分
    assert got["design"] == {"state": "known", "summary": "要約", "files": []}  # 文書の一式が無くても、設計の要約は出る
    assert got["behavior_change"] == {"state": "known", **TOLD["behavior"]}  # 仕様の変化の説明
    assert [got["impact"][a]["result"] for a in ("api", "data", "config")] == ["unchanged", "unchecked", "changed"]
    assert got["rollback"] == {"state": "known", **ROLLBACK}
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
    assert (
        _approval(repo, empty, "機能を足す", monkeypatch, capsys)["unverified"]["state"] == "known"
    )  # AI が無いと言っても、NDF が見つけた危険が残る
    lost = Told(repo, None)  # AI が材料を書かず、CI もまだ無い
    lost.checks = []
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, lost), False, "材料が無い")  # 作り直した回の回答で材料が決まる
    got = _approval(repo, lost, "機能を足す", monkeypatch, capsys)
    assert got["what"] == "『題』: 本番へのマージ"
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


def test_仕様の変化の説明は実物から書いた設計の回答を優先し_受け入れ条件の可否は実装の回答を残す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Told(repo, TOLD)
    written = {
        "behavior": {"before": "全件", "after": "名前で絞ると 3 件"},
        "impact": None,
        "criteria": None,
        "unverified": None,
        "rollback": None,
    }
    told = outside.ask
    outside.ask = lambda prompt, *a, **k: (  # type: ignore[method-assign]
        told(prompt, *a, **k)._replace(material=written, summary="決めたこと")
        if "実物を 1 回で読んで承認" in prompt
        else told(prompt, *a, **k)
    )
    got = _approval(repo, outside, "機能を足す", monkeypatch, capsys)
    assert (got["behavior_change"]["after"], got["design"]["summary"]) == ("名前で絞ると 3 件", "決めたこと")
    assert got["verification"]["criteria"]["items"] == TOLD["criteria"] and got["impact"]["state"] == "known"


def test_PR_の本文に仕様の変化の説明として変わる前と後と_設計の回答の判断を載せる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Told(repo, TOLD)
    told = outside.ask
    outside.ask = lambda prompt, *a, **k: (  # type: ignore[method-assign]
        told(prompt, *a, **k)._replace(summary="絞り込みを足すと決めた。全件を出し続ける案は捨てた")
        if "実物を 1 回で読んで承認" in prompt
        else told(prompt, *a, **k)
    )
    _approval(repo, outside, "機能を足す", monkeypatch, capsys)
    body = outside.bodies[0]
    assert "仕様の変化の説明:\n\n- 変わる前: 一覧に全件が出る\n- 変わった後: 絞り込める" in body
    assert "判断（なぜ・決めたこと・捨てた案・前提）:\n\n絞り込みを足すと決めた。全件を出し続ける案は捨てた" in body


def test_仕様の変化の説明が無ければ_PR_の本文に取れなかったと書き_設計を書かないモードは判断を載せない(repo: Path) -> None:
    from .test_run import drive

    outside = Told(repo, None)
    assert drive(repo, outside)["status"] == "done"
    body = outside.bodies[0]
    assert "仕様の変化の説明:\n\n取れなかった（AI の回答に無い）" in body and "判断（なぜ" not in body


def test_8168_手での移行が必要な変更だけ_PR_の本文に移行の手順の章を載せ_後ろの説明を混ぜない(repo: Path) -> None:
    from ndf.domains.release import notes_decide

    from .test_run import drive

    row = {"who": "設定 a を使う人", "what": "a を消す", "command": "ndf setting\n--remove a"}
    outside = Told(repo, {**TOLD, "migration": [row]})
    assert drive(repo, outside)["status"] == "done"
    told = "- だれが: 設定 a を使う人 / 何を: a を消す / どのコマンドで: ndf setting --remove a"
    assert notes_decide.sections(outside.bodies[0]).migration == (told,)
    assert material.migration_note({"approval_material": TOLD}) == material.migration_note({}) == ""
