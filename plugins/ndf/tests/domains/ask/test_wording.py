"""質問を出す前の検査（#7586）: 指す先の分からない言い方・説明の無い番号・利用者の言語でない文を、止めるか知らせる。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OUTPUT, issue_answer, serve_github
from ndf.adapters import github_pulls
from ndf.domains.ask import cli, wording

ISSUE = "https://github.com/o/r/issues/12"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/o/r.git"], cwd=main, check=True)
    (main / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.setattr(github_pulls, "default_repo", lambda cwd, error: "o/r")
    serve_github(monkeypatch, {f"/repos/{name}/issues/12": issue_answer(12) for name in ("o/r", "O/R")})
    return main


ENGLISH_ONLY = ["question", "findings/0", "happens_next", "premise", "problem", "to_decide"]


def _given(**changed: Any) -> dict[str, Any]:
    return {
        "source": "ndf-ask:cost",
        "question": "有料の環境を足すか",
        "findings": ["手元では 3 倍の時間がかかる"],
        "evidence": [OUTPUT],
        **ASKED,
        "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "3 倍かかる"}],
        "recommendation": {"option": "足さない", "reason": "急がないため"},
        **changed,
    }


def _request(**changed: Any) -> dict[str, Any]:
    return {
        "kind": "verification",
        "premise": "新しい画面の話",
        "title": "ログインできること",
        "target": {"ref": "#12", "title": "Fix login", "version": "0.14.0"},
        "problem": "まだ誰も確かめていない",
        "to_decide": "済むとリリースできる",
        "why_you": "本人のログインが必要",
        "cost": "無し",
        "preparation": "無し",
        "steps": [{"open": "https://example.com/", "do": "ログインする", "expect": "名前が出る"}],
        "rollback": "不要",
        **changed,
    }


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _open(capsys: pytest.CaptureFixture[str], given: Any, language: str = "ja") -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", language, "--file", "q.json")


def _places(rows: list[dict[str, str]]) -> list[tuple[str, str, str]]:
    return [(row["kind"], row["name"], row["found"]) for row in rows]


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (_given(question="この案で進めてよいか"), ("vague", "question", "この案")),
        (_given(question="上記の方針で進めてよいか"), ("vague", "question", "上記の方針")),
        (_given(question="本件を進めてよいか"), ("vague", "question", "本件")),
        (_given(question="前回の件を進めてよいか"), ("history", "question", "前回の件")),
        (_given(premise="先ほど話した件の続き"), ("history", "premise", "先ほど話した件")),
        (_given(findings=["例の案は安い"]), ("history", "findings/0", "例の案")),
        (_given(question="#12 を進めてよいか"), ("number", "question", "#12")),
        (_given(question="PR#12を進めてよいか"), ("number", "question", "#12")),
        (_given(question="進めてよいか（Issue #12 を見る）"), ("number", "question", "#12")),
        (
            _given(question="other/x#12 を進めてよいか", target={"kind": "github", "place": "#12", "title": "題"}),
            ("number", "question", "other/x#12"),
        ),
        (_request(title="前回の件が直ったこと"), ("history", "title", "前回の件")),
        (_request(title="#34 が直ったこと"), ("number", "title", "#34")),
    ],
)
def test_指す先の無い言い方と説明の無い番号は_場所と書き直し方を返して止める(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], expected: tuple[str, str, str]
) -> None:
    got = _open(capsys, given)
    assert got["status"] == "stopped" and _places(got["items"]) == [expected]
    assert got["items"][0]["reason"] and got["items"][0]["rewrite"] in got["summary"]
    assert _run(capsys, "list", "--all")["items"] == []


def test_形の誤りと言い方の誤りを_1_回でまとめて返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    given = {k: v for k, v in _given(question="この案で進めてよいか").items() if k != "problem"}
    assert [(row["kind"], row["name"]) for row in _open(capsys, given)["items"]] == [("missing", "problem"), ("vague", "question")]


def test_質問の文の外の言い方と番号は_止めずに知らせる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    options = [{"label": "前回の案", "changes": "この案は安い"}, {"label": "足す", "changes": "月 10 ドル増える"}]
    given = _given(options=options, findings=["#12 で分かった"], recommendation={"option": "足す", "reason": "早い"})
    got = _open(capsys, given)
    assert got["status"] == "ok" and "止めていない" in got["summary"]
    assert sorted(_places(got["metrics"]["notices"])) == [
        ("history", "options/0/label", "前回の案"),
        ("number", "findings/0", "#12"),
        ("vague", "options/0/changes", "この案"),
    ]
    assert len(_run(capsys, "list")["items"]) == 1


@pytest.mark.parametrize(
    "question",
    [
        "「この案」という見出しと `前回の件` という名前を残すか",
        "日本案内の件数と、この案内の文と、事例の内容を直すか",
        "#12「画面を直す」を進めるか。#12 は今週終わる",
        "#12（画面の直し）を進めるか",
        "#12: 画面の直しを進めるか",
        "画面の直し（#12・PR #13）を進めるか",
        "「画面を直す」#12 を進めるか",
        "https://github.com/o/r/issues/9#12 を開くか",
    ],
)
def test_引用と説明のある番号は_知らせも付けずに出す(repo: Path, capsys: pytest.CaptureFixture[str], question: str) -> None:
    got = _open(capsys, _given(question=question))
    assert got["status"] == "ok", got["summary"]
    assert "notices" not in got["metrics"]


@pytest.mark.parametrize("place", ["#12", "o/r#12", ISSUE, "https://github.com/O/R/pull/12"])
@pytest.mark.parametrize("name", ["target", "materials", "evidence"])
def test_根拠と対象と資料のどれかに挙げた番号は_知らせも付けずに出す(
    repo: Path, capsys: pytest.CaptureFixture[str], name: str, place: str
) -> None:
    material = {"kind": "github", "place": place, "title": "画面を直す"}
    listed = {"target": material, "materials": [material], "evidence": [{"kind": "issue", "ref": place}]}[name]
    got = _open(capsys, _given(question="#12 と o/r#12 を進めてよいか", findings=["#12 は開いている"], **{name: listed}))
    assert got["status"] == "ok", got["summary"]
    assert "notices" not in got["metrics"]


@pytest.mark.parametrize(
    ("given", "language", "names"),
    [
        (_given(question="Add the paid plan?"), "ja", ["question"]),
        (_given(findings=["It takes 3 hours", "`make test` は 3 時間"]), "ja-JP", ["findings/0"]),
        (_request(title="Login works"), "ja", ["title"]),
        (_given(), "en", [*ENGLISH_ONLY, "options/0/changes", "options/1/changes", "recommendation/reason"]),
        (_given(), " ", ["--language"]),
    ],
)
def test_利用者の言語で書いていない文があれば_書き直す文を返して止める(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], language: str, names: list[str]
) -> None:
    got = _open(capsys, given, language)
    assert got["status"] == "stopped" and {row["kind"] for row in got["items"]} == {"language"}
    assert [row["name"] for row in got["items"]] == names
    assert _run(capsys, "list", "--all")["items"] == []


def test_言い方の表に無い言語では_言語だけを見る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    options = [{"label": "Yes", "changes": "Costs $10"}, {"label": "No", "changes": "Takes 3 hours"}]
    given = _given(
        premise="We test the load",
        happens_next="Tests start",
        question="Close #12?",
        problem="Tests wait",
        to_decide="Where to test",
        findings=["Slow"],
        options=options,
        recommendation={"option": "No", "reason": "Cheap"},
    )
    got = _open(capsys, given, "en")
    assert got["status"] == "ok" and "notices" not in got["metrics"]


# NOTE: 現状固定（#7607）。並び順は `check` を分ける前の出力をそのまま記録した
def test_止める所と知らせる所は_言語_言い方_番号の順に並ぶ(repo: Path) -> None:
    given = {
        "question": "この案と前回の件と #34 を進めてよいか",
        "title": "Login works",
        "premise": "この案と先ほどの話を #35 で決めた",
        "findings": ["Slow"],
        "options": [{"label": "前回の案", "changes": "この案は安い"}],
        "materials": [{"place": "#36", "title": "#36 と #37"}],
    }
    found = wording.check(given, "JA_jp", repo)
    assert _places(found.stops) == [
        ("language", "title", "Login works"),
        ("language", "findings/0", "Slow"),
        ("history", "question", "前回の件"),
        ("vague", "question", "この案"),
        ("history", "premise", "先ほどの話"),
        ("number", "question", "#34"),
    ]
    assert _places(found.notices) == [
        ("vague", "premise", "この案"),
        ("history", "options/0/label", "前回の案"),
        ("vague", "options/0/changes", "この案"),
        ("number", "premise", "#35"),
        ("number", "materials/0/title", "#37"),
    ]


def test_language_を付けない_open_は_質問を出さずに_必要と返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    Path("q.json").write_text(json.dumps(_given(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        cli.main(["open", "--file", "q.json"])
    assert stopped.value.code != 0 and "--language" in capsys.readouterr().err
    assert _run(capsys, "list", "--all")["items"] == []
