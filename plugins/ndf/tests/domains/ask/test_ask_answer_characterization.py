"""`ndf ask answer` の今の振る舞い（#6762 の現状固定テスト。回答の受け付けを分ける前の出力を記録する）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import FOUR, OUTPUT
from ndf.core import places
from ndf.domains.ask import cli, permit


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    return main


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _asked(capsys: pytest.CaptureFixture[str]) -> str:
    given = {
        "source": "ndf-ask:cost",
        "question": "有料の環境を足すか",
        "blocked": "負荷の確かめを始められない",
        "findings": ["手元では 3 倍の時間がかかる"],
        "evidence": [OUTPUT],
        **FOUR,
        "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
        "recommendation": {"option": "足さない", "reason": "急がないため"},
    }
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")["items"][0]["id"]


@pytest.mark.parametrize("extra", [("--step", "1"), ("--later",), ("--substitution", "実機の代わりに PC")])
def test_step_and_later_are_refused_for_a_question_that_is_not_a_verification_request(
    repo: Path, capsys: pytest.CaptureFixture[str], extra: tuple[str, ...]
) -> None:
    ident = _asked(capsys)
    got = _run(capsys, "answer", ident, "--option", "足す", *extra)
    assert (got["cause"]["kind"], got["summary"]) == ("invalid", "--step・--later・--substitution は検証リクエストにだけ渡す")
    assert _run(capsys, "show", ident)["items"][0]["state"] == "waiting"


def test_an_unknown_option_names_the_choices(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _run(capsys, "answer", _asked(capsys), "--option", "無い")
    assert got["summary"] == "選択肢に無い名前: 無い（選択肢: 足す・足さない）"


def test_the_screen_organizer_answers_a_plain_question_under_the_given_name(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _asked(capsys)
    monkeypatch.setenv("CLAUDECODE", "1")
    got = _run(capsys, "answer", ident, "--option", "足す", "--by", "オーナー")
    answer = got["items"][0]["answer"]
    assert (answer["option"], answer["note"], answer["by"]) == ("足す", None, "オーナー")


def test_a_guard_question_is_refused_inside_an_ai(repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    folder = places.prepare("ndf-ask", Path.cwd())
    ident = permit.open_permit_question(folder, permit.Operation(("push",), "git push", "d1"), repo, None)["id"]
    monkeypatch.setenv("CLAUDECODE", "1")
    got = _run(capsys, "answer", ident, "--option", "許す")
    assert (got["cause"]["kind"], got["summary"]) == ("refused", permit.HUMAN_ONLY)
