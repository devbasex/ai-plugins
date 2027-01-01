"""前提・課題・決めたいことの 3 つの欄を持つ質問と検証リクエストを、「頼んでいること」「対象」の 2 行と 6 つの見出しで見せる（#7795）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OLD_ASKED, OUTPUT, URL_TARGET
from ndf import contracts
from ndf.core import places
from ndf.domains.ask import brief, cli, files, issue_ask, shape, store, verify

SUBJECT = {
    "premise": "予約アプリを公開する前に、人が実機で行う確認の話",
    "problem": "店に出すまで試せない確認が残り、公開の作業が始まらない",
    "to_decide": "残る確認を公開の後に回すか。決まると公開の作業を始められる",
}
NAMES = ["前提", "課題", "決めたいこと", "推す回答と理由", "選ぶとどうなるか", "分かったこと・資料"]
KEPT_OUTPUT = {**OUTPUT, "excerpt": "one", "clipped": False, "redacted": False}
OLD_NAMES = ["頼んでいること", "対象", "背景", "すぐ起きること"]
KEYS = ["asks_for", "target", "premise", "problem", "to_decide", "advice", "effects", "facts"]
_ASKED: dict[str, Any] = {
    "source": "ndf-ask:cost",
    "question": "予約アプリの実機の確認を、公開の後に回してよいか",
    "findings": ["店の外では予約の端末が動かない"],
    "evidence": [OUTPUT],
    "options": [{"label": "回す", "changes": "公開が先に進む"}, {"label": "回さない", "changes": "公開が 1 週間遅れる"}],
    "recommendation": {"option": "回す", "reason": "公開しても客には影響が無いため"},
}
_WORK: dict[str, Any] = {
    "kind": "verification",
    "title": "予約アプリにログインできること",
    "target": {"ref": "#12", "title": "ログイン", "version": "0.1.0"},
    "why_you": "本人のログインが必要",
    "cost": "5 分。止まるものは無い",
    "preparation": "無し",
    "steps": [{"open": "画面", "do": "押す", "expect": "開く"}],
    "rollback": "不要",
}
# 種類 → 3 つの欄を持つ形
NEW: dict[str, dict[str, Any]] = {
    "質問": {**_ASKED, **ASKED, **SUBJECT},
    "承認の依頼": {**_ASKED, **ASKED, **SUBJECT, "asks_for": "approval"},
    "検証リクエスト": {**_WORK, **SUBJECT},
}
# 種類 → 3 つの欄の無い前の形（新しくは出せない）
OLD = {
    "質問": {**_ASKED, **OLD_ASKED},
    "承認の依頼": {**_ASKED, **OLD_ASKED, "asks_for": "approval"},
    "検証リクエスト": {**_WORK, "background": "公開の前の話", "purpose": "済むと公開が進む"},
}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    (main / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    for name in ("SLACK_BOT_TOKEN", "CLAUDECODE", "NDF_BEGINNER_STAGE"):
        monkeypatch.delenv(name, raising=False)
    return main


def _run(capsys: pytest.CaptureFixture[str], *argv: str, given: dict[str, Any] | None = None) -> dict[str, Any]:
    if given is not None:
        Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
        argv = (*argv, "--language", "ja", "--file", "q.json")
    cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got


def _open(capsys: pytest.CaptureFixture[str], given: dict[str, Any]) -> dict[str, Any]:
    got = _run(capsys, "open", given=given)
    assert got["status"] == "ok", got["summary"]
    item: dict[str, Any] = got["items"][0]
    assert contracts.schema_errors(item, shape.SCHEMA) == []
    return item


def _revise(capsys: pytest.CaptureFixture[str], ident: str, given: dict[str, Any]) -> dict[str, Any]:
    return _run(capsys, "revise", ident, "--reason", "話が通じないため", given=given)


def _hold(repo: Path, given: dict[str, Any]) -> str:
    """オーガナイザーの受け付けに置いた質問の ID。"""
    held = {**given, "evidence": [], "intake": {"state": "held", "issue": 7, "gate": False}}
    return str(store.keep_question(places.prepare("ndf-ask", repo), held, repo, None)["id"])


def _put_old(repo: Path, capsys: pytest.CaptureFixture[str], kind: str) -> dict[str, Any]:
    """3 つの欄を必須にする前に出し、保存先に残っている質問。"""
    given = OLD[kind]
    row = verify.stored(given) if kind == "検証リクエスト" else {**given, "evidence": [KEPT_OUTPUT]}
    ident = store.keep_question(places.prepare("ndf-ask", repo), row, repo, "s-1")["id"]
    item: dict[str, Any] = _run(capsys, "show", ident)["items"][0]
    assert contracts.schema_errors(item, shape.SCHEMA) == []
    return item


@pytest.mark.parametrize("kind", NEW)
def test_3_つの欄を持てば_2_行と_6_つの見出しの順で読める(repo: Path, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    opened = _open(capsys, NEW[kind])
    assert [row["key"] for row in opened["brief"]] == KEYS
    assert [row["name"] for row in opened["brief"]] == ["頼んでいること", "対象", *NAMES]
    assert {row["key"]: row["text"] for row in opened["brief"] if row["key"] in SUBJECT} == SUBJECT
    lines = _run(capsys, "show", opened["id"])["summary"].splitlines()
    heads = [line.removeprefix("## ") for line in lines if line.startswith("## ")]
    assert heads[:6] == NAMES
    before = lines[: lines.index("## 前提")]
    assert [line.split(":")[0] for line in before if line.startswith("- ")] == ["- 頼んでいること", "- 対象", "- 依頼の ID"]


def test_質問の中身が見出しごとに入る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = {row["key"]: row["text"] for row in _open(capsys, {**NEW["質問"], "changes_if": "客が使うとき"})["brief"]}
    assert text["asks_for"] == "選択"
    assert URL_TARGET["place"] in text["target"]
    assert text["advice"].splitlines() == ["回す: 公開しても客には影響が無いため", "推奨が変わる条件: 客が使うとき"]
    assert text["effects"].splitlines() == [
        "回す: 公開が先に進む",
        "回さない: 公開が 1 週間遅れる",
        f"すぐ起きること: {ASKED['happens_next']}",
    ]
    assert text["facts"].splitlines()[0] == _ASKED["findings"][0]
    assert "cat a.py" in text["facts"] and "開けるかを確かめていない資料" in text["facts"]


def test_検証リクエストは推す回答が無いことと_回答ごとに起きることを読める(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    opened = _open(capsys, NEW["検証リクエスト"])
    text = {row["key"]: row["text"] for row in opened["brief"]}
    assert text["advice"] == "推す回答は無い。試した結果のとおりに答える"
    assert text["effects"].splitlines() == [f"{o['label']}: {o['changes']}" for o in verify.OPTIONS]
    assert text["facts"] == "資料は無い"
    shown = _run(capsys, "show", opened["id"])["summary"]
    for said in (text["advice"], *text["effects"].splitlines(), text["facts"]):
        assert said in shown
    steps = shown.split("## 手順\n")[1]
    assert all(said in steps for said in ("本人のログインが必要", "| 1 | 画面 | 押す | 開く |", "戻し方: 不要"))


@pytest.mark.parametrize("kind", ["質問", "承認の依頼"])
def test_今の画面の要点は前提_課題_決めたいことで始まり_課題を必須の項目にも写す(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    opened = _open(capsys, NEW[kind])
    assert opened["findings"][:3] == [f"{name}: {text}" for name, text in zip(NAMES, SUBJECT.values(), strict=False)]
    names = [line.split(":")[0] for line in opened["findings"][3:7]]
    assert names == ["頼んでいること", "対象", "すぐ起きること", "依頼の ID"]
    assert opened["findings"][7] == _ASKED["findings"][0]
    assert opened["blocked"] == SUBJECT["problem"]


def test_今の画面の検証リクエストの目的も_前提_課題_決めたいことで始まる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lines = _open(capsys, NEW["検証リクエスト"])["request"]["purpose"].splitlines()
    assert lines[:3] == [f"{name}: {text}" for name, text in zip(NAMES, SUBJECT.values(), strict=False)]
    assert [line.split(":")[0] for line in lines[3:]] == ["頼んでいること", "対象", "依頼の ID"]


def test_写した項目は保存しない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, NEW["質問"])["id"]
    kept = files.kept_row(places.prepare("ndf-ask", repo), ident)
    assert (kept["findings"], "blocked" in kept, "brief" in kept) == (_ASKED["findings"], False, False)


@pytest.mark.parametrize("kind", NEW)
def test_一覧と直しも同じ_8_件を返し_回答できる(repo: Path, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    opened = _open(capsys, NEW[kind])
    assert _run(capsys, "list")["items"] == [opened]
    revised = _revise(capsys, opened["id"], {"premise": "予約アプリを公開する前の話"})
    assert revised["metrics"]["applied"] is True, revised["summary"]
    assert revised["items"][0]["brief"][2]["text"] == "予約アプリを公開する前の話"
    answered = _run(capsys, "answer", opened["id"], "--option", opened["options"][0]["label"])
    assert (answered["items"][0]["state"], len(answered["items"][0]["brief"])) == ("answered", 8)


@pytest.mark.parametrize("kind", OLD)
def test_残っている前の形の質問は_前の_4_行のまま読めて回答でき_8_件を持たない(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    old = _put_old(repo, capsys, kind)
    assert _run(capsys, "list")["items"] == [old]
    front = old["request"]["purpose"].splitlines() if "request" in old else old["findings"]
    assert "brief" not in old
    assert [line.split(":")[0] for line in front[:4]] == OLD_NAMES
    shown = _run(capsys, "show", old["id"])["summary"].splitlines()
    assert [line.removeprefix("- ").split(":")[0] for line in shown[2:6]] == OLD_NAMES
    assert _run(capsys, "answer", old["id"], "--option", old["options"][0]["label"])["metrics"]["applied"] is True
    assert _run(capsys, "wait", old["id"])["metrics"]["delivered"] is True


@pytest.mark.parametrize("name", SUBJECT)
@pytest.mark.parametrize("kind", NEW)
def test_3_つの欄のどれかが無いか空なら_足りない欄と書き方を返して出さない(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str, name: str
) -> None:
    for given in ({k: v for k, v in NEW[kind].items() if k != name}, {**NEW[kind], name: ""}, {**NEW[kind], name: " "}):
        got = _run(capsys, "open", given=given)
        assert (got["status"], got["metrics"]["missing"]) == ("stopped", [name])
        (row,) = got["items"]
        assert row["reason"] == _written_as(name)
    assert _run(capsys, "list")["items"] == []


def _written_as(name: str) -> str:
    """欄 `name` の書き方。"""
    return str(contracts.load_schema(shape.SCHEMA)["$defs"]["input"]["properties"][name]["description"])


@pytest.mark.parametrize(
    ("kind", "old", "new"),
    [
        ("質問", "background", "premise"),
        ("質問", "blocked", "problem"),
        ("承認の依頼", "background", "premise"),
        ("承認の依頼", "blocked", "problem"),
        ("検証リクエスト", "background", "premise"),
        ("検証リクエスト", "purpose", "to_decide"),
    ],
)
def test_前の欄を書くと_3_つの欄がそろっていても断り_代わりの欄と書き方を返す(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str, old: str, new: str
) -> None:
    got = _run(capsys, "open", given={**NEW[kind], old: "前の欄に書いた文"})
    assert (got["status"], got["items"]) == (
        "stopped",
        [{"kind": "invalid", "name": old, "reason": f"`{old}` は `{new}` に書く。{_written_as(new)}"}],
    )
    assert _run(capsys, "list")["items"] == []


def test_前の形のまま出すと_足りない_3_つの欄と前の欄の移し先がまとめて返る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _run(capsys, "open", given=OLD["質問"])
    assert {(row["kind"], row["name"]) for row in got["items"]} == {
        *(("missing", name) for name in SUBJECT),
        ("invalid", "background"),
        ("invalid", "blocked"),
    }


@pytest.mark.parametrize("held", [NEW["質問"], OLD["質問"]], ids=["新しい形", "前の形"])
def test_受け付けから人へ出すときも_3_つの欄が必要で_前の欄は断る(
    repo: Path, capsys: pytest.CaptureFixture[str], held: dict[str, Any]
) -> None:
    ident = _hold(repo, held)
    left_out = _run(capsys, "forward", ident, given={k: v for k, v in NEW["質問"].items() if k != "problem"})
    assert (left_out["status"], left_out["metrics"]["missing"]) == ("stopped", ["problem"])
    replaced = _run(capsys, "forward", ident, given={**NEW["質問"], "background": "前の欄に書いた文"})
    assert (replaced["status"], [row["name"] for row in replaced["items"]]) == ("stopped", ["background"])
    assert _run(capsys, "list")["items"] == []


def test_前の形の質問の選択肢に無い推奨への直しは_断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _put_old(repo, capsys, "質問")["id"]
    refused = _revise(capsys, ident, {"recommendation": {"option": "無い名前", "reason": "安いため"}})
    assert [row["name"] for row in refused["items"]] == ["recommendation/option"]
    revised = _revise(capsys, ident, {"background": "店を開く前の確認の話", "blocked": "公開の準備"})
    assert revised["status"] == "ok", revised["summary"]
    assert "背景: 店を開く前の確認の話" in revised["items"][0]["findings"]


def test_受け付けの前の形の質問を_3_つの欄で人へ出すと_前の欄は見せない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _hold(repo, {**OLD["質問"], "background": "先ほどの件の続き"})
    sent = _run(capsys, "forward", ident, given=NEW["質問"])
    assert sent["status"] == "ok", sent["summary"]
    (item,) = sent["items"]
    assert ([row["key"] for row in item["brief"]], item["blocked"]) == (KEYS, SUBJECT["problem"])
    assert "先ほどの件" not in _run(capsys, "show", ident)["summary"]


def test_前の形の質問へは_3_つの欄をまとめてだけ足せる(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _put_old(repo, capsys, "質問")["id"]
    refused = _revise(capsys, ident, {"premise": SUBJECT["premise"]})
    assert (refused["status"], refused["metrics"]["missing"]) == ("stopped", ["problem", "to_decide"])
    revised = _revise(capsys, ident, SUBJECT)["items"][0]
    assert (revised["id"], [row["key"] for row in revised["brief"]]) == (ident, KEYS)


@pytest.mark.parametrize("kind", ["承認の依頼", "検証リクエスト"])
def test_承認と検証リクエストは_決めたいことを後から足すことも変えることもできない(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    for given, fields in ((None, SUBJECT), (NEW[kind], {"to_decide": "別のこと"}), (NEW[kind], {"background": "見えない文"})):
        opened = _put_old(repo, capsys, kind) if given is None else _open(capsys, given)
        assert _revise(capsys, opened["id"], fields)["status"] == "stopped"
        assert _run(capsys, "show", opened["id"])["items"] == [opened]
        _run(capsys, "retract", opened["id"], "--reason", "次を試すため")


_FACT = "本文を書いた人は、このリポジトリのメンバーではない"
# 3 つの欄を持つ Issue の承認の質問
ISSUE_APPROVAL: dict[str, Any] = {
    **NEW["承認の依頼"],
    "source": issue_ask.SOURCE,
    "findings": [_FACT],
    "evidence": [brief.issue_evidence("https://github.com/o/r/issues/7", "承認する題と本文の全体", "本文")],
    "issue_approval": {"number": 7, "content": f"sha256:{'0' * 64}", "verdict": "ok", "concerns": [], "facts": [_FACT]},
}


def _keep(repo: Path, given: dict[str, Any]) -> str:
    """NDF が組み、人へ出した質問の ID。"""
    return str(store.keep_question(places.prepare("ndf-ask", repo), {"evidence": [], **given}, repo, None)["id"])


def _assert_refused(repo: Path, capsys: pytest.CaptureFixture[str], ident: str, fields: dict[str, Any]) -> None:
    folder = places.prepare("ndf-ask", repo)
    before = files.question_at(folder, ident)
    assert _revise(capsys, ident, fields)["status"] == "stopped", fields
    assert files.question_at(folder, ident) == before


REVISABLE = {**NEW, "Issue の承認": ISSUE_APPROVAL}


@pytest.mark.parametrize("name", ["premise", "problem"])
@pytest.mark.parametrize("kind", REVISABLE)
def test_前提と課題は_検証リクエストと承認の依頼と選ぶ質問で直せる(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str, name: str
) -> None:
    ident = _keep(repo, REVISABLE[kind]) if kind == "Issue の承認" else _open(capsys, REVISABLE[kind])["id"]
    got = _revise(capsys, ident, {name: "店の外で試せない確認の話"})
    assert got["status"] == "ok", got["summary"]
    (item,) = got["items"]
    assert (item["id"], {row["key"]: row["text"] for row in item["brief"]}[name]) == (ident, "店の外で試せない確認の話")


@pytest.mark.parametrize(
    "fields",
    [{"question": "別の題か"}, {"to_decide": "別のこと"}, {"findings": ["替えた事実"]}, {"happens_next": "すぐ始まる"}],
    ids=["題", "決めたいこと", "調べた事実", "すぐ起きること"],
)
def test_Issue_の承認は_題と承認の中身を直せない(repo: Path, capsys: pytest.CaptureFixture[str], fields: dict[str, Any]) -> None:
    _assert_refused(repo, capsys, _keep(repo, ISSUE_APPROVAL), fields)


def test_前の形の_Issue_の承認は_どこも直せない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _keep(repo, {**{k: v for k, v in ISSUE_APPROVAL.items() if k not in SUBJECT}, "background": "x", "blocked": "y"})
    for fields in ({"question": "別の題か"}, {"background": "別の話"}, SUBJECT):
        _assert_refused(repo, capsys, ident, fields)


FROZEN: dict[str, dict[str, Any]] = {
    "取り返しのつかない操作": {"source": "ndf-ask:irreversible"},
    "守りの質問": {"source": "ndf-ask:guard", "operation": {"kinds": ["外へ送る"], "digest": "0" * 64}},
    "学ぶ問い": {"source": files.LEARN},
    "設定の値を選ぶ質問": {"source": files.SETTING},
}


@pytest.mark.parametrize("name", ["question", "premise", "problem"])
@pytest.mark.parametrize("more", FROZEN.values(), ids=FROZEN)
def test_取り返しのつかない操作と学ぶ問いと設定の選択では_題も前提も課題も直せない(
    repo: Path, capsys: pytest.CaptureFixture[str], more: dict[str, Any], name: str
) -> None:
    _assert_refused(repo, capsys, _keep(repo, {**NEW["質問"], **more}), {name: "別の文にしてよいか"})


@pytest.mark.parametrize("kind", ["承認の依頼", "検証リクエスト"])
def test_前の形の承認と検証リクエストは_背景と題を直しても前の形のまま見える(
    repo: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    ident = _put_old(repo, capsys, kind)["id"]
    title = "title" if kind == "検証リクエスト" else "question"
    got = _revise(capsys, ident, {"background": "店を開く前の確認の話", title: "予約アプリの確認を後に回してよいか"})
    assert got["status"] == "ok", got["summary"]
    (item,) = got["items"]
    part = item.get("request", item)
    front = part["purpose"].splitlines() if "request" in item else item["findings"]
    assert "brief" not in item and not set(SUBJECT) & set(part)
    assert [line.split(":")[0] for line in front[:4]] == OLD_NAMES
    assert front[2] == "背景: 店を開く前の確認の話"


def test_フロントの無い会話でも_先頭の行と全文と_8_件がそろう(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN")
    got = _run(capsys, "open", given=NEW["承認の依頼"])
    assert contracts.schema_errors(got["items"][0], f"{shape.SCHEMA}#/$defs/draft") == []
    assert len(got["items"][0]["brief"]) == 8
    asked = got["metrics"]["ask_user_question"]["questions"][0]["question"].splitlines()
    assert [line.split(":")[0] for line in asked[:3]] == NAMES[:3]
    assert "## 前提\n" in got["metrics"]["material_text"]


def test_起票する本文でも_前提_課題_決めたいことが読める(repo: Path) -> None:
    question = {**verify.stored(NEW["検証リクエスト"]), "repo": str(repo)}
    text = verify.request_text(question)
    assert all(f"- {name}: {said}\n" in text for name, said in zip(NAMES, SUBJECT.values(), strict=False))


@pytest.mark.parametrize("edit", [lambda rows: rows[:7], lambda rows: [{"name": "対象", "text": "x"}] * 5], ids=["7 件", "前の形の 5 件"])
def test_承認の行は_8_件の形も受け_欠けた並びは受けない(repo: Path, capsys: pytest.CaptureFixture[str], edit: Any) -> None:
    form = "schemas/approval-material.schema.json#/$defs/brief"
    rows = _open(capsys, NEW["承認の依頼"])["brief"]
    assert contracts.schema_errors(rows, form) == []
    assert contracts.schema_errors(edit(rows), form) != []


def test_子ども向けの言い換えが_3_つの欄にも効く(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = repo.parent / "config" / "ndf" / "settings"
    folder.mkdir(parents=True)
    data = {"version": 1, "features": {"beginner_mode": True}, "beginner": {"stage": "grade2"}}
    (folder / "user.json").write_text(json.dumps(data), encoding="utf-8")
    fields = dict.fromkeys(SUBJECT, "敵を避ける話")
    rows = {row["key"]: row["text"] for row in _open(capsys, {**NEW["質問"], **fields})["brief"]}
    assert all("｜敵《てき》" in rows[name] for name in SUBJECT)


@pytest.mark.parametrize("kind", NEW)
def test_何を決めるかの_1_文は_書いた値のまま渡り_直せて_無くても出せる(repo: Path, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    def told(item: dict[str, Any]) -> dict[str, Any]:
        part: dict[str, Any] = item["request"] if kind == "検証リクエスト" else item
        return {name: part[name] for name in ("headline",) if name in part}

    long = "予約アプリの実機の確認を、公開の後に回してよいか" * 5  # 決まりの長さを超えても断らず、切らない
    assert told(_open(capsys, {**NEW[kind], "headline": long})) == {"headline": long}
    bare = _open(capsys, NEW[kind])
    assert told(bare) == {}
    revised = _revise(capsys, bare["id"], {"headline": "確認を後に回すか"})
    assert revised["metrics"]["applied"] is True, revised["summary"]
    assert told(revised["items"][0]) == {"headline": "確認を後に回すか"}


@pytest.mark.parametrize(("given", "sent"), [({}, "公開を急ぐか"), ({"headline": "確認を後に回すか"}, "確認を後に回すか")])
def test_形を直して人へ出すとき_何を決めるかの_1_文は_書けば入れ替わり_書かなければ残る(
    repo: Path, capsys: pytest.CaptureFixture[str], given: dict[str, str], sent: str
) -> None:
    ident = _hold(repo, {**NEW["質問"], "headline": "公開を急ぐか"})
    got = _run(capsys, "forward", ident, given={**NEW["質問"], **given})
    assert got["status"] == "ok", got["summary"]
    assert got["items"][0]["headline"] == sent
