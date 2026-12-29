"""短い ID と、依頼の 4 項目の見せ方（#7572）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import FOUR, OUTPUT, issue_answer, serve_github
from ndf import contracts
from ndf.core import places
from ndf.domains.ask import cli, files, reflect, shape, store, verify

RESULT = "schemas/io/ask.result.schema.json"
FIRST, SECOND = "9f3a1c20" + "0" * 24, "9f3a1c20" + "1" * 24
MATERIAL = {"kind": "url", "place": "https://docs.example.com/plan?id=1&sig=x", "title": "移行の計画", "version": "2026-12-29"}
BRIEF = {
    "asks_for": "approval",
    "target": MATERIAL,
    "background": "質問の保存先を移す作業の話",
    "happens_next": "今夜 22 時に移行を始める",
    "materials": [{"kind": "github", "place": "o/r#7", "title": "移行の Issue"}],
}
# 4 項目が無かったときに保存した形
OLD: dict[str, Any] = {
    "version": 1,
    "source": "ndf-ask:cost",
    "question": "有料の環境を足すか",
    "blocked": "負荷の確かめを始められない",
    "findings": ["手元では 3 倍の時間がかかる"],
    "evidence": [{"kind": "file", "ref": "a.py:1", "excerpt": "```\none", "clipped": False, "redacted": False}],
    "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
    "recommendation": {"option": "足さない", "reason": "急がないため"},
    "session": "s-old",
    "asked_at": "2026-12-01T00:00:00+00:00",
}
REQUEST: dict[str, Any] = {
    "kind": "verification",
    "background": "新しい画面の話",
    "title": "ログインできること",
    "target": {"ref": "#12", "title": "ログイン", "version": "0.1.0"},
    "purpose": "済むとリリースが進む",
    "why_you": "本人のログインが必要",
    "cost": "5 分。止まるものは無い",
    "preparation": "無し",
    "steps": [{"open": "画面", "do": "押す", "expect": "開く"}],
    "rollback": "不要",
}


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
    # Issue への反映は test_queue_reflect_answers.py が確かめる
    monkeypatch.setattr(reflect, "reflect_answer", lambda _folder, question: (question, ""))
    serve_github(monkeypatch, {"/repos/o/r/issues/7": issue_answer(7, title="移行の作業")})
    return main


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got


def _open(capsys: pytest.CaptureFixture[str], given: dict[str, Any]) -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "q.json")


def _given(**more: Any) -> dict[str, Any]:
    asked = {k: v for k, v in OLD.items() if k not in ("version", "session", "asked_at")}
    return {**asked, "evidence": [OUTPUT], **FOUR, **more}


def _keep(repo: Path, ident: str, **more: Any) -> None:
    """保存した形の質問をそのまま置く。"""
    path = files.question_file(places.prepare("ndf-ask", repo), files.QUESTION, ident)
    path.parent.mkdir()
    path.write_text(json.dumps({**OLD, "id": ident, "repo": str(repo), **more}, ensure_ascii=False), encoding="utf-8")


def _saved(repo: Path) -> dict[str, str]:
    folder = places.prepare("ndf-ask", repo)
    return {str(p.relative_to(folder)): p.read_text(encoding="utf-8") for p in folder.rglob("*") if p.is_file()}


def test_短い_ID_で読んで回答して受け取れ_終わった質問も指せる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _keep(repo, FIRST)
    short = FIRST[:8]
    shown = _run(capsys, "show", short)["items"][0]
    assert (shown["id"], shown["short_id"]) == (FIRST, short)
    assert _run(capsys, "answer", short, "--option", "足す")["metrics"]["applied"] is True
    waited = _run(capsys, "wait", FIRST[:12])
    assert (waited["metrics"]["delivered"], waited["items"][0]["answer"]["option"], waited["items"][0]["short_id"]) == (True, "足す", short)
    assert _run(capsys, "retract", short, "--reason", "x")["items"][0]["short_id"] == short


def test_短い_ID_で取り下げと_人へ出すことができる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _keep(repo, FIRST, intake={"state": "held", "issue": 7, "gate": False})
    assert _run(capsys, "list", "--intake")["items"][0]["short_id"] == FIRST[:8]
    Path("q.json").write_text(json.dumps(_given(**BRIEF), ensure_ascii=False), encoding="utf-8")
    sent = _run(capsys, "forward", FIRST[:8], "--file", "q.json", "--language", "ja")
    assert (sent["metrics"]["applied"], sent["items"][0]["background"]) == (True, BRIEF["background"])
    assert _run(capsys, "retract", FIRST[:8], "--reason", "決めた")["items"][0]["state"] == "retracted"


@pytest.mark.parametrize(
    "argv",
    [
        ("show",),
        ("answer", "--option", "足す"),
        ("retract", "--reason", "x"),
        ("wait",),
        ("forward", "--file", "q.json", "--language", "ja"),
    ],
    ids=lambda argv: argv[0],
)
def test_2_つに当たるなら_何も変えずに候補を返す(repo: Path, capsys: pytest.CaptureFixture[str], argv: tuple[str, ...]) -> None:
    _keep(repo, FIRST)
    _keep(repo, SECOND, question="止めるか", asked_at="2026-12-02T00:00:00+00:00")
    before = _saved(repo)
    got = _run(capsys, argv[0], FIRST[:8], *argv[1:])
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert [(c["id"], c["question"], c["state"]) for c in got["items"]] == [
        (FIRST, "有料の環境を足すか", "waiting"),
        (SECOND, "止めるか", "waiting"),
    ]
    assert _saved(repo) == before
    assert _run(capsys, "show", FIRST[:9])["items"][0]["id"] == FIRST  # もう 1 文字で決まる


@pytest.mark.parametrize("start", [FIRST[:7], "../" + FIRST[:8], FIRST + "0", "********"])
def test_8_文字に足りない_ID_と形の違う_ID_は拒む(repo: Path, capsys: pytest.CaptureFixture[str], start: str) -> None:
    _keep(repo, FIRST)
    got = _run(capsys, "show", start)
    assert (got["status"], got["items"]) == ("stopped", [])


def test_人だけが回答する承認への_AI_の回答は_短い_ID_でも断る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _keep(repo, FIRST, intake={"state": "held", "issue": 7, "gate": True})
    monkeypatch.setenv("CLAUDECODE", "1")
    ident = _open(capsys, REQUEST)["items"][0]["short_id"]
    assert _run(capsys, "answer", FIRST[:8], "--option", "足す")["cause"]["kind"] == "refused"
    assert _run(capsys, "answer", ident, "--option", verify.AS_EXPECTED)["cause"]["kind"] == "refused"
    assert _run(capsys, "show", FIRST[:8])["items"][0]["state"] == store.WAITING


def test_前の会話が出した質問の回答を_次の会話が受け取れる(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    opened = _open(capsys, _given())["items"][0]
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-2")
    _run(capsys, "answer", opened["id"], "--option", "足す")
    got = _run(capsys, "wait", opened["id"])
    assert (got["metrics"]["delivered"], got["items"][0]["answer"]["option"], got["items"][0]["session"]) == (True, "足す", "s-1")


def test_4_項目と資料を_今の項目の決まった順に写し_保存した中身は変えない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opened = _open(capsys, _given(**BRIEF))["items"][0]
    short = opened["short_id"]
    assert opened["findings"] == [
        "頼んでいること: 承認",
        f"対象: 移行の計画（バージョン 2026-12-29） {MATERIAL['place']}",
        "背景: 質問の保存先を移す作業の話",
        "すぐ起きること: 今夜 22 時に移行を始める",
        f"依頼の ID: {short}",
        *OLD["findings"],
        f"開けるかを確かめていない資料: 移行の計画（バージョン 2026-12-29） {MATERIAL['place']}",
    ]
    assert [(row["kind"], row["url"], row["excerpt"]) for row in opened["evidence"][1:]] == [
        ("issue", "https://github.com/o/r/issues/7", "移行の作業\n\n本文")
    ]
    assert [link["url"] for link in opened["links"]] == [MATERIAL["place"], "https://github.com/o/r/issues/7"]
    assert contracts.schema_errors(opened, shape.SCHEMA) == []
    same = ("version", "source", "question", "blocked", "options", "recommendation")
    assert {k: opened[k] for k in same} == {k: OLD[k] for k in same}
    kept = files.kept_row(places.prepare("ndf-ask", repo), opened["id"])
    assert (kept["findings"], "short_id" in kept) == (OLD["findings"], False)
    assert _run(capsys, "list")["items"] == [opened]


def test_検証リクエストの_4_項目を目的の先頭に写し_資料を準備に足す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opened = _open(capsys, {**REQUEST, "background": "新しい画面の話", "materials": [MATERIAL]})["items"][0]
    assert opened["request"]["purpose"].splitlines() == [
        "頼んでいること: 作業",
        "対象: #12「ログイン」、0.1.0",
        "背景: 新しい画面の話",
        "すぐ起きること: 済むとリリースが進む",
        f"依頼の ID: {opened['short_id']}",
    ]
    assert opened["request"]["preparation"].splitlines()[1].startswith("開けるかを確かめていない資料: 移行の計画")
    assert opened["request"]["target"] == REQUEST["target"]
    assert contracts.schema_errors(opened, shape.SCHEMA) == []


def test_show_が_4_項目_資料_理由_状態_回答を_1_回で返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, _given(**BRIEF))["items"][0]["short_id"]
    _run(capsys, "answer", ident, "--option", "足す", "--note", "今月だけ", "--by", "オーナー")
    lines = _run(capsys, "show", ident)["summary"].splitlines()
    assert lines[0] == "# 承認の依頼: 有料の環境を足すか"
    assert [line.split(":")[0] for line in lines[2:7]] == ["- 頼んでいること", "- 対象", "- 背景", "- すぐ起きること", "- 依頼の ID"]
    assert [line for line in lines if line.startswith("## ")] == [
        "## 分かったこと",
        "## 根拠",
        "## 選択肢",
        "## 推奨",
        "## 資料",
        "## 出した理由",
        "## 状態",
    ]
    text = "\n".join(lines)
    for said in (
        "手元では 3 倍",
        "one",
        "月 10 ドル増える",
        "急がないため",
        "移行の Issue（バージョン 2026-12-29T00:00:00Z） https://github.com/o/r/issues/7",
        "負荷の確かめを始められない",
        "足す / 今月だけ",
    ):
        assert said in text


def test_検証リクエストの全文も同じ見出しで始まる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, {**REQUEST, "background": "新しい画面の話"})["items"][0]["short_id"]
    lines = _run(capsys, "show", ident)["summary"].splitlines()
    assert [line.split(":")[0] for line in lines[2:7]] == ["- 頼んでいること", "- 対象", "- 背景", "- すぐ起きること", "- 依頼の ID"]
    assert any("| 1 | 画面 | 押す | 開く |" in line for line in lines)


def test_前の形の質問は_ID_の行だけが足されて読めて回答できる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _keep(repo, FIRST)
    old = {k: v for k, v in OLD.items() if k != "version"}
    shown = _run(capsys, "list")["items"][0]
    assert {k: shown[k] for k in old} == {**old, "findings": [f"依頼の ID: {FIRST[:8]}", *OLD["findings"]]}
    assert contracts.schema_errors(shown, shape.SCHEMA) == []
    text = _run(capsys, "show", FIRST)["summary"]
    assert text.startswith("# 質問: 有料の環境を足すか\n\n- 依頼の ID: 9f3a1c20\n\n## 分かったこと")
    assert "````\n```\none\n````" in text  # 抜粋の中の囲みで、全文の囲みが切れない
    assert _run(capsys, "answer", FIRST, "--option", "足す")["items"][0]["state"] == "answered"


def test_前の形の検証リクエストは_目的を残して_ID_を足し_回答できる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    old = verify.stored({k: v for k, v in REQUEST.items() if k != "background"})
    kept = store.keep_question(places.prepare("ndf-ask", repo), old, repo, None)
    (opened,) = _run(capsys, "list")["items"]
    assert opened["request"] == {**old["request"], "purpose": f"依頼の ID: {opened['short_id']}\n済むとリリースが進む"}
    text = _run(capsys, "show", kept["id"])["summary"]
    assert "- 対象: #12「ログイン」、0.1.0\n- 目的: 済むとリリースが進む\n" in text
    answered = _run(capsys, "answer", opened["short_id"], "--option", verify.AS_EXPECTED)
    assert answered["items"][0]["state"] == "answered"


def test_バージョンの無い外の_URL_は拒む(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _open(capsys, _given(target={k: v for k, v in MATERIAL.items() if k != "version"}))
    assert got["metrics"]["missing"] == ["target/version"]
    assert _run(capsys, "list", "--all")["items"] == []


def test_結果の候補と質問が_結果のスキーマに合う(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _keep(repo, FIRST)
    _keep(repo, SECOND)
    schema = contracts.load_schema(RESULT)["$defs"]["candidate"]
    for row in _run(capsys, "show", FIRST[:8])["items"]:
        assert sorted(row) == sorted(schema["required"])
