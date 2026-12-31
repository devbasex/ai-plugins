"""人へ出した質問を、同じ ID のまま直す: 直せる範囲・出すときと同じ検査・直した経緯・回答した人が読んだ版（#7578）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from ask_forms import ASKED, OUTPUT, URL_TARGET, serve_github
from ndf import contracts
from ndf.core import places
from ndf.domains.ask import choose, cli, files, reflect, shape, window

RESULT = "schemas/io/ask.result.schema.json"
KEPT_MATERIAL = {"kind": "url", "place": "https://docs.example.com/cost", "title": "費用の表", "version": "2026-12-29"}
MORE = {"kind": "url", "place": "https://docs.example.com/more", "title": "足した表", "version": "2026-12-29"}
CHOICE: dict[str, Any] = {
    "source": "ndf-ask:cost",
    **ASKED,
    "question": "有料の環境を足すか",
    "findings": ["手元では 3 倍の時間がかかる"],
    "evidence": [OUTPUT],
    "materials": [KEPT_MATERIAL],
    "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
    "recommendation": {"option": "足さない", "reason": "急がないため"},
    "reversible": "いつでも足せる",
}
APPROVAL = {**CHOICE, "asks_for": "approval"}
REQUEST: dict[str, Any] = {
    "kind": "verification",
    "premise": "新しい画面の話",
    "title": "ログインできること",
    "target": {"ref": "#12", "title": "ログイン", "version": "0.1.0"},
    "problem": "まだ誰も確かめていない",
    "to_decide": "済むとリリースが進む",
    "why_you": "本人のログインが必要",
    "cost": "5 分。止まるものは無い",
    "preparation": "無し",
    "steps": [{"open": "画面", "do": "押す", "expect": "開く"}],
    "rollback": "不要",
    "materials": [KEPT_MATERIAL],
    "condition": "ログインできることを確かめる",
    "acceptance_test_id": "0123456789abcdef",
    "operation_steps": [1],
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
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    # Issue への反映は test_queue_verifications.py が確かめる
    monkeypatch.setattr(reflect, "reflect_answer", lambda _folder, question: (question, ""))
    serve_github(monkeypatch, {})
    return main


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got


def _open(capsys: pytest.CaptureFixture[str], given: dict[str, Any]) -> str:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    got = _run(capsys, "open", "--language", "ja", "--file", "q.json")
    assert got["status"] == "ok", got["summary"]
    ident: str = got["items"][0]["id"]
    return ident


def _revise(capsys: pytest.CaptureFixture[str], ident: str, reason: str = "書き誤りを直すため", **fields: Any) -> dict[str, Any]:
    Path("r.json").write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "revise", ident, "--reason", reason, "--language", "ja", "--file", "r.json")


def _keep(repo: Path, **more: Any) -> str:
    """NDF が組んだ質問を置く。"""
    asked = {**CHOICE, "evidence": [{**OUTPUT, "excerpt": "one", "clipped": False, "redacted": False}], **more}
    intake = asked.pop("intake", None)
    ident: str = window.put_question(asked, repo, repo, intake=intake)["id"]
    return ident


def _refused(capsys: pytest.CaptureFixture[str], repo: Path, ident: str, **fields: Any) -> dict[str, Any]:
    """直しが断られ、質問の中身も保存したファイルも変わらない。"""
    folder = places.prepare("ndf-ask", repo)
    saved = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    before = files.question_at(folder, ident)
    got = _revise(capsys, ident, **fields)
    assert got["status"] == "stopped"
    defs = contracts.load_schema(RESULT)["$defs"]
    for row in got.get("items", []):
        jsonschema.validate(row, defs["wording" if "rewrite" in row else "problem"])
    assert files.question_at(folder, ident) == before
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == saved
    return got


def test_短い_ID_で直しても_ID_は変わらず_1_回読むだけで全文と経緯がそろう(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    first = _revise(capsys, ident[:8], "用語の説明が足りないため", premise="負荷の確かめ（同時に使う人数の確かめ）の話")
    options = [{**CHOICE["options"][0], "changes": "月 20 ドル増える"}, CHOICE["options"][1]]
    second = _revise(capsys, ident, "金額の誤りを直すため", options=options)
    got = [(r["items"][0]["id"], r["items"][0]["revision"], r["metrics"]["applied"]) for r in (first, second)]
    assert got == [(ident, 1, True), (ident, 2, True)]
    shown = _run(capsys, "show", ident[:8])
    text = shown["summary"]
    for said in (
        "有料の環境を足すか",
        f"{ident[:8]}（直し 2 回目）",
        "負荷の確かめ（同時に使う人数の確かめ）の話",
        "足す: 月 20 ドル増える",
        "費用の表",
        "区分: ndf-ask:cost",
        "用語の説明が足りないため",
        "premise（前）: 確かめの場所を選ぶ話",
        "premise（後）: 負荷の確かめ（同時に使う人数の確かめ）の話",
        "金額の誤りを直すため",
        "会話 s-1",
    ):
        assert said in text
    assert contracts.schema_errors(shown["items"][0], shape.SCHEMA) == []


def _listed(capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, Any]]:
    """`ndf ask list` が返す質問（ID ごと）。どれもコントラクトの形に合う。"""
    items = _run(capsys, "list")["items"]
    for item in items:
        assert contracts.schema_errors(item, shape.SCHEMA) == []
    return {item["id"]: item for item in items}


@pytest.mark.parametrize("given", [CHOICE, REQUEST], ids=["質問", "検証リクエスト"])
def test_一覧は_直した質問にだけ_時刻と理由と直した項目を古い順に付ける(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any]
) -> None:
    ident, untouched = _open(capsys, given), _open(capsys, APPROVAL)
    before = _listed(capsys)
    _revise(capsys, ident, "用語の説明が足りないため", premise="負荷の確かめの話")
    _revise(capsys, ident, "前提と費用の誤りを直すため", premise="費用の確かめの話", problem="費用が決まっていない")
    after = _listed(capsys)
    records = files.revision_records(places.prepare("ndf-ask", repo), ident)
    assert after[ident]["revisions"] == [
        {"at": records[0]["at"], "reason": "用語の説明が足りないため", "fields": ["premise"]},
        {"at": records[1]["at"], "reason": "前提と費用の誤りを直すため", "fields": ["premise", "problem"]},
    ]
    assert "revisions" not in before[ident]
    assert after[untouched] == before[untouched] and "revisions" not in after[untouched]


def test_短い_ID_が_2_つに当たれば_何も変えずに候補を返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = _open(capsys, CHOICE)
    folder = places.prepare("ndf-ask", repo)
    row = files.kept_row(folder, source)
    twins = ["9f3a1c20" + c * 24 for c in "01"]
    for twin in twins:
        path = files.question_file(folder, files.QUESTION, twin)
        path.parent.mkdir()
        path.write_text(json.dumps({**row, "id": twin}), encoding="utf-8")
    got = _revise(capsys, "9f3a1c20", premise="別の話")
    assert (got["status"], sorted(r["id"] for r in got["items"])) == ("stopped", twins)
    assert [files.question_at(folder, t)["revision"] for t in twins] == [0, 0]  # type: ignore[index]


@pytest.mark.parametrize("given", [CHOICE, APPROVAL], ids=["選択", "承認"])
@pytest.mark.parametrize(
    "fields",
    [
        {"target": {**URL_TARGET, "place": "https://docs.example.com/other"}},
        {"source": "ndf-ask:legal"},
        {"asks_for": "work"},
        {"options": [{"label": "増やす", "changes": "x が増える"}, CHOICE["options"][1]]},
        {"options": CHOICE["options"][:1]},
        {"options": [*CHOICE["options"], {"label": "後で", "changes": "来月に決める"}]},
        {"premise": "直してよい前提", "source": "ndf-ask:legal"},
    ],
    ids=["対象", "区分", "頼んでいること", "選択肢の名前", "選択肢を減らす", "選択肢を足す", "直せる項目と一緒"],
)
def test_対象と区分と選択肢の名前と数は_どの質問でも変えられない(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], fields: dict[str, Any]
) -> None:
    got = _refused(capsys, repo, _open(capsys, given), **fields)
    assert got["items"][0]["name"] in fields


STRICT = {
    "すぐ起きること": {"happens_next": "今夜に消す"},
    "選択肢の説明": {"options": [{**CHOICE["options"][0], "changes": "月 99 ドル増える"}, CHOICE["options"][1]]},
    "戻し方": {"reversible": "戻せない"},
    "推奨": {"recommendation": {"option": "足す", "reason": "急ぐため"}},
    "分かったことを替える": {"findings": ["時間は変わらない"]},
    "根拠を替える": {"evidence": [{**OUTPUT, "command": "cat b.py"}]},
    "資料を替える": {"materials": [MORE]},
    "資料のバージョンを替える": {"materials": [{**KEPT_MATERIAL, "version": "2026-12-30"}]},
}
BUILT = {
    "承認の依頼": {"asks_for": "approval"},
    "決めることの行": {"decide": {"issue": 7, "condition": "decide: 設計の承認（PR #8）"}},
    "行を持たない": {},
}


@pytest.mark.parametrize("fields", STRICT.values(), ids=STRICT)
@pytest.mark.parametrize("more", BUILT.values(), ids=BUILT)
def test_承認の依頼と_NDF_が組んだ質問は_結果を変える直しと_材料を消すか替える直しを断る(
    repo: Path, capsys: pytest.CaptureFixture[str], more: dict[str, Any], fields: dict[str, Any]
) -> None:
    _refused(capsys, repo, _keep(repo, **more), **fields)


@pytest.mark.parametrize("more", BUILT.values(), ids=BUILT)
def test_承認の依頼と_NDF_が組んだ質問でも_前提の直しと材料を足すことは通る(
    repo: Path, capsys: pytest.CaptureFixture[str], more: dict[str, Any]
) -> None:
    ident = _keep(repo, **more)
    got = _revise(capsys, ident, premise="環境の費用の話", materials=[KEPT_MATERIAL, MORE], findings=[*CHOICE["findings"], "足した事実"])
    assert got["status"] == "ok", got["summary"]
    row = files.question_at(places.prepare("ndf-ask", repo), ident)
    assert row is not None
    assert ([m["title"] for m in row["materials"]], row["findings"][-1]) == (["費用の表", "足した表"], "足した事実")


# 種類 → 題を直せる質問かリクエストと、題の項目
TITLED: dict[str, tuple[dict[str, Any], str]] = {
    "選択": (CHOICE, "question"),
    "承認の依頼": (APPROVAL, "question"),
    "検証リクエスト": (REQUEST, "title"),
}


@pytest.mark.parametrize(("given", "name"), TITLED.values(), ids=TITLED)
def test_題を直しても_ID_は変わらず_前の題が経緯に残る(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], name: str
) -> None:
    ident = _open(capsys, given)
    got = _revise(capsys, ident, "題だけでは話が分からないため", **{name: "検索の画面を確かめる環境の題"})
    assert (got["status"], got["items"][0]["id"]) == ("ok", ident), got["summary"]
    shown = _run(capsys, "show", ident)
    head, history = shown["summary"].split("直した経緯")
    assert "検索の画面を確かめる環境の題" in head.splitlines()[0]
    assert "検索の画面を確かめる環境の題" in shown["items"][0]["question"]
    assert given[name] not in head
    assert "題だけでは話が分からないため" in history and f"{name}（前）: {given[name]}" in history
    assert contracts.schema_errors(shown["items"][0], shape.SCHEMA) == []


@pytest.mark.parametrize("more", BUILT.values(), ids=BUILT)
def test_NDF_が組んだ承認の依頼の題も直せる(repo: Path, capsys: pytest.CaptureFixture[str], more: dict[str, Any]) -> None:
    ident = _keep(repo, **more)
    got = _revise(capsys, ident, question="負荷の確かめのために、有料の環境を足してよいか")
    assert (got["status"], got["items"][0]["id"]) == ("ok", ident), got["summary"]


def test_会話が出した選択の質問は_すぐ起きることと推奨と資料も直せる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    got = _revise(capsys, ident, **{k: v for name in ("すぐ起きること", "推奨", "資料を替える") for k, v in STRICT[name].items()})
    assert got["status"] == "ok", got["summary"]


@pytest.mark.parametrize(
    "more",
    [
        {"source": "ndf-ask:guard", "operation": {"kinds": ["外へ送る"], "digest": "0" * 64}},
        {"source": "ndf-ask:irreversible"},
        {"source": "ndf-ask:redline:C4"},
        {"decide": {"issue": 7, "condition": "decide: 取り返しのつかない操作の承認"}},
    ],
    ids=["守りの質問", "取り消せない操作", "レッドライン", "決めることの行"],
)
def test_取り返しのつかない操作の許しは_資料を足すだけでも直せない(
    repo: Path, capsys: pytest.CaptureFixture[str], more: dict[str, Any]
) -> None:
    got = _refused(capsys, repo, _keep(repo, **more), materials=[KEPT_MATERIAL, MORE])
    assert got["cause"]["kind"] == "precondition"


@pytest.mark.parametrize(
    "fields",
    [
        {"target": {**REQUEST["target"], "ref": "#13"}},
        {"condition": "別の条件"},
        {"operation_steps": [2]},
        {"acceptance_test_id": "fedcba9876543210"},
        {"to_decide": "済むと公開する"},
        {"steps": [*REQUEST["steps"], {"open": "画面", "do": "閉じる", "expect": "消える"}]},
        {"materials": [MORE]},
        {"materials": [{**KEPT_MATERIAL, "title": "別の表"}, MORE]},
    ],
    ids=["対象", "条件", "操作の手順", "受け入れテスト", "決めたいこと", "手順の数", "資料を消す", "資料を替える"],
)
def test_検証リクエストの_確かめる中身と手順の数と今ある資料は変えられない(
    repo: Path, capsys: pytest.CaptureFixture[str], fields: dict[str, Any]
) -> None:
    _refused(capsys, repo, _open(capsys, REQUEST), **fields)


def test_検証リクエストの手順の文は直せ_資料は足せる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, REQUEST)
    steps = [{"open": "設定の画面", "do": "押す", "expect": "開く"}]
    assert _revise(capsys, ident, steps=steps, materials=[KEPT_MATERIAL, MORE])["status"] == "ok"
    shown = _run(capsys, "show", ident)
    assert shown["items"][0]["request"]["steps"] == steps
    assert "足した表" in shown["summary"] and "設定の画面" in shown["summary"]
    assert contracts.schema_errors(shown["items"][0], shape.SCHEMA) == []


@pytest.mark.parametrize("given", [CHOICE, REQUEST], ids=["質問", "検証リクエスト"])
@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("unopenable", {"materials": [KEPT_MATERIAL, {"kind": "github", "place": "o/r#404", "title": "無い Issue"}]}),
        ("history", {"premise": "前回の件の続き"}),
        ("language", {"premise": "Only English here"}),
    ],
    ids=["開けない資料", "経緯を指す言い方", "違う言語"],
)
def test_出すときと同じ検査で断り_直す所と書き直し方を返す(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], kind: str, fields: dict[str, Any]
) -> None:
    got = _refused(capsys, repo, _open(capsys, given), **fields)
    row = next(r for r in got["items"] if r["kind"] == kind)
    assert row["name"].split("/")[0] in fields and row["rewrite"]


def test_形の誤りと_変わらない直しと_回答の後の直しと_受け付けの質問は断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    assert _refused(capsys, repo, ident, premise="")["metrics"]["missing"] == ["premise"]
    _refused(capsys, repo, ident, premise=CHOICE["premise"])
    _refused(capsys, repo, ident, recommendation={"option": "無い名前", "reason": "安いため"})
    _run(capsys, "answer", ident, "--option", "足す")
    _refused(capsys, repo, ident, premise="別の話")
    held = _keep(repo, intake={"state": "held", "issue": 7, "gate": False})
    assert "ndf ask forward" in _refused(capsys, repo, held, premise="別の話")["summary"]


def test_オブジェクトでない直しは_最上位の誤りとして断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    Path("r.json").write_text("[]", encoding="utf-8")
    got = _run(capsys, "revise", ident, "--reason", "書き誤りを直すため", "--language", "ja", "--file", "r.json")
    assert (got["status"], _places(got)) == ("stopped", [("invalid", "(最上位)")])


def _places(got: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["kind"], row["name"]) for row in got["items"]]


FIXED_SOURCE = ("unchangeable", "source")
HISTORY = ("history", "premise")


# 現状固定: 誤りの並びの順は、`revise.checked` を分ける前の出力から取った（#7632）
@pytest.mark.parametrize(
    ("given", "more", "expected"),
    [
        (APPROVAL, {}, [FIXED_SOURCE, ("unchangeable", "materials/0"), ("unopenable", "materials/2"), HISTORY]),
        (
            CHOICE,
            {"options": [{"label": "増やす", "changes": "x が増える"}, CHOICE["options"][1]]},
            [FIXED_SOURCE, ("unchangeable", "options"), ("unopenable", "materials/1"), HISTORY],
        ),
        (APPROVAL, {"problem": ""}, [FIXED_SOURCE, ("missing", "problem"), HISTORY]),
    ],
    ids=["今ある資料を替える", "選択肢の名前", "形の誤り"],
)
def test_誤りは_種類が混ざっても決まった順でまとめて返す(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, Any], more: dict[str, Any], expected: list[tuple[str, str]]
) -> None:
    missing = {"kind": "github", "place": "o/r#404", "title": "無い Issue"}
    mixed = {"source": "ndf-ask:legal", "premise": "前回の件の続き", "materials": [MORE, missing], **more}
    assert _places(_refused(capsys, repo, _open(capsys, given), **mixed)) == expected


def test_変わる項目が無い直しは_最上位の誤りとして断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    assert _places(_refused(capsys, repo, ident, premise=CHOICE["premise"])) == [("invalid", "(最上位)")]


def test_回答より後の時刻の直しは_重ねない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, CHOICE)
    _run(capsys, "answer", ident, "--option", "足す")
    folder = places.prepare("ndf-ask", repo)
    late = {
        "at": "2999-01-01T00:00:00+00:00",
        "by": None,
        "reason": "x",
        "language": "ja",
        "fields": {"premise": "後の話"},
        "plain": None,
    }
    files.publish_record(files.revision_file(folder, ident, 1), late)
    row = files.question_at(folder, ident)
    assert row is not None
    assert (row["premise"], row["revision"], row["answer"]["answered_revision"]) == (CHOICE["premise"], 0, 0)


@pytest.mark.parametrize(
    ("times", "passed", "read", "said"),
    [(0, [], 0, ""), (1, [], None, "読んだ版は不明"), (1, ["--revision", "0"], 0, "読んだ版は古い"), (1, ["--revision", "1"], 1, "")],
)
def test_回答した人が読んだ版が残る(
    repo: Path, capsys: pytest.CaptureFixture[str], times: int, passed: list[str], read: int | None, said: str
) -> None:
    ident = _open(capsys, CHOICE)
    for i in range(times):
        _revise(capsys, ident, premise=f"{i} 回目に直した話")
    assert _run(capsys, "answer", ident, "--option", "足す", "--revision", str(times + 1))["cause"]["kind"] == "invalid"
    _run(capsys, "answer", ident, "--option", "足す", *passed)
    for got in (_run(capsys, "show", ident), _run(capsys, "wait", ident)):
        assert got["items"][0]["answer"]["answered_revision"] == read
        assert ("読んだ版は" in got["summary"], said in got["summary"]) == (bool(said), True)


def test_理由を後から選ぶ回答でも_検証リクエストに読んだ版が残る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, REQUEST)
    request = _revise(capsys, ident, cost="10 分。止まるものは無い")["items"][0]
    asked = window.put_question(choose.reason_question(request, "できない", None, 1), repo, repo)
    _run(capsys, "answer", asked["id"], "--option", asked["options"][0]["label"])
    assert _run(capsys, "show", ident)["items"][0]["answer"]["answered_revision"] == 1
