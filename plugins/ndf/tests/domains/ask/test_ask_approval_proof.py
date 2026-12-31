"""ミッションのセッション（証拠の保存先に `mode` がある所）の `ndf ask answer`: 設計の承認と取り返しのつかない操作の質問は、
本人の回答の証拠があるときだけ回答を受ける（#7162）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OUTPUT
from approval_evidence import Proofs, mission_sessions
from ndf.domains.ask import cli, intake, shape, verify, window

GIVEN = {
    "source": "ndf-ask:irreversible",
    "question": "本番のデータを消すか",
    "findings": ["古い表は読まれていない"],
    "evidence": [OUTPUT],
    **ASKED,
    "options": [{"label": "消す", "changes": "戻せない"}, {"label": "残す", "changes": "費用が残る"}],
    "recommendation": {"option": "残す", "reason": "急がないため"},
}

REQUEST = {
    "kind": "verification",
    "premise": "新しい画面の話",
    "title": "ログインできること",
    "target": {"ref": "#123", "title": "ログインを足す", "version": "0.14.0"},
    "problem": "まだ誰も確かめていない",
    "to_decide": "済むと #123 を閉じられる",
    "why_you": "あなたのアカウントが必要",
    "cost": "約 5 分",
    "preparation": "無し",
    "steps": [{"open": "設定", "do": "保存する", "expect": "1 行増える"}],
    "rollback": "行を消す",
}


@pytest.fixture
def proofs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Proofs:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    found = Proofs(tmp_path / "approvals", monkeypatch)
    found.demand()
    return found


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _asked(capsys: pytest.CaptureFixture[str], **more: str) -> str:
    Path("q.json").write_text(json.dumps(GIVEN | more, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")["items"][0]["id"]


def _of_question(ident: str, **changed: Any) -> dict[str, Any]:
    return {"request_id": ident, "kind": "irreversible", "issue": None, "answer": "消す"} | changed


@mission_sessions
@pytest.mark.parametrize(
    "changed",
    [
        None,
        {"request_id": "e" * 32},
        {"answer": "残す"},
        {"answer": None},
        {"kind": "other"},
        {"version": 2},
    ],
    ids=["証拠が無い", "別の質問", "別の選択肢", "文だけの回答", "別の種類", "知らないバージョン"],
)
def test_本人の回答の証拠が無い回答は受けない(
    proofs: Proofs, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, changed: dict[str, Any] | None, mission: str
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    ident = _asked(capsys)
    if changed is not None:
        proofs.put(**_of_question(ident, **changed))
    for given in (["--option", "消す"], ["--note", "消す"]):  # 選択肢の名前の文は、選択肢として読む
        assert _run(capsys, "answer", ident, *given)["cause"]["kind"] == "refused"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


@pytest.mark.parametrize("kind", ["design", "requirement", "irreversible"])
def test_本人の回答の証拠と合う回答は受ける(proofs: Proofs, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    ident = _asked(capsys)
    proofs.put(**_of_question(ident, kind=kind))
    assert _run(capsys, "answer", ident, "--option", "消す")["items"][0]["answer"]["option"] == "消す"


def test_設計とリリースの承認をまとめても_取り返しのつかない操作の承認は別に求める(
    proofs: Proofs, capsys: pytest.CaptureFixture[str]
) -> None:
    Path(".ndf").mkdir()
    Path(".ndf/settings.json").write_text(json.dumps({"version": 1, "features": {"design_first": True}}), encoding="utf-8")
    ident = _asked(capsys)
    proofs.put(**_of_question(ident, kind="release"))  # 本番へ入れる前の承認は、操作の承認に数えない
    assert _run(capsys, "answer", ident, "--option", "消す")["cause"]["kind"] == "refused"
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


def test_戻し方のある質問と検証リクエストへの回答は_証拠が無くても受ける(proofs: Proofs, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(capsys, "answer", _asked(capsys, reversible="いつでも戻せる"), "--option", "消す")["status"] == "ok"
    Path("v.json").write_text(json.dumps(REQUEST, ensure_ascii=False), encoding="utf-8")
    ident = _run(capsys, "open", "--language", "ja", "--file", "v.json")["items"][0]["id"]
    assert _run(capsys, "answer", ident, "--option", verify.AS_EXPECTED)["status"] == "ok"


@pytest.mark.parametrize(
    ("more", "held", "status"),
    [
        ({"source": "ndf-ask:redline:C4"}, None, "stopped"),
        ({"source": "ndf-ask:cost"}, None, "ok"),
        ({"source": "ndf-ask:decision", "decide": {"issue": 7, "condition": "decide: 設計の承認: #9"}}, None, "stopped"),
        ({"source": "ndf-ask:decision", "decide": {"issue": 7, "condition": "decide: 要求の承認"}}, None, "stopped"),
        ({"source": "ndf-ask:decision", "decide": {"issue": 7, "condition": "decide: 色を選ぶ"}}, None, "ok"),
        ({"source": "ndf-ask:guard", "operation": {"kinds": ["公開", "取り返しのつかない操作"], "digest": "a" * 64}}, None, "stopped"),
        ({"source": "ndf-ask:guard", "operation": {"kinds": ["公開"], "digest": "a" * 64}}, None, "ok"),
        ({"source": "ndf-ask:guard"}, None, "ok"),
        ({"source": "ndf-ask:decision"}, True, "stopped"),
        ({"source": "ndf-ask:decision"}, False, "ok"),
    ],
    ids=[
        "レッドライン",
        "費用",
        "設計の承認",
        "要求の承認",
        "ほかの決めること",
        "戻せない操作の守り",
        "ほかの守り",
        "操作の無い守り",
        "受け付けの承認",
        "受け付けのほか",
    ],
)
def test_証拠を求めるのは_戻し方の無い質問のうち設計の承認と要求の承認と取り返しのつかない操作だけ(
    proofs: Proofs, capsys: pytest.CaptureFixture[str], more: dict[str, Any], held: bool | None, status: str
) -> None:
    entry = None if held is None else {"state": intake.HELD, "issue": 7, "gate": held}
    question, _ = shape.with_excerpts(GIVEN, Path.cwd())
    ident = window.put_question(question | more, Path.cwd(), Path.cwd(), intake=entry)["id"]
    assert _run(capsys, "answer", ident, "--option", "消す")["status"] == status


def test_mode_が無い所では証拠を見ない(proofs: Proofs, capsys: pytest.CaptureFixture[str]) -> None:
    (proofs.place / "mode").unlink()
    assert _run(capsys, "answer", _asked(capsys), "--option", "消す")["status"] == "ok"


def test_人へ出すときに戻し方を足して_証拠の無い回答を受ける質問に変えられない(proofs: Proofs, capsys: pytest.CaptureFixture[str]) -> None:
    held = {"state": intake.HELD, "issue": 7, "gate": True}
    ident = window.put_question(GIVEN, Path.cwd(), Path.cwd(), intake=held)["id"]
    Path("q.json").write_text(json.dumps(GIVEN | {"reversible": "戻せる"}, ensure_ascii=False), encoding="utf-8")
    assert _run(capsys, "forward", ident, "--file", "q.json", "--language", "ja")["status"] == "stopped"
    Path("q.json").write_text(json.dumps(GIVEN, ensure_ascii=False), encoding="utf-8")
    assert _run(capsys, "forward", ident, "--file", "q.json", "--language", "ja")["status"] == "ok"
