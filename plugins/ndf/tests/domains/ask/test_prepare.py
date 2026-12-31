"""質問を出す前に、対象・資料・根拠を実物で確かめ、確かめた結果を見せる（#7587）。git は一時のリポジトリ、GitHub は差し替える。"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, HEADED_NAMES, OLD_ASKED, OUTPUT, URL_TARGET, issue_answer, serve_github
from ndf import contracts, place_paths
from ndf.adapters import github_pulls
from ndf.core import places
from ndf.domains.ask import cli, files, first_read, intake, shape, wording
from ndf.domains.ask.summary import SUBJECT

API = "/repos/o/r"
TOKEN = "ghp_" + "a1B2" * 9
MASK = "[REDACTED]"
ISSUE = {"kind": "github", "place": "#7", "title": "移行の Issue"}
KINDS = ["question", "verification"]


def _git(cwd: Path, *args: str) -> str:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *ident, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`plan.md` だけを push した（GitHub が持つ）リポジトリ。"""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    _git(main, "remote", "add", "origin", "https://github.com/o/r.git")
    (main / "a.py").write_text("one\n", encoding="utf-8")
    (main / "plan.md").write_text("一\n二\n三\n", encoding="utf-8")
    _git(main, "add", "plan.md")
    _git(main, "commit", "-qm", "plan")
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setattr(github_pulls, "default_repo", lambda cwd, error: "o/r")
    _serve(monkeypatch, main, {})
    return main


def _pushed(main: Path) -> str:
    return _git(main, "rev-list", "-1", "HEAD", "--", "plan.md")


def _serve(monkeypatch: pytest.MonkeyPatch, main: Path, answers: dict[str, Any]) -> None:
    plan = {"type": "file", "sha": _git(main, "rev-parse", "HEAD:plan.md")}
    serve_github(monkeypatch, {f"{API}/contents/plan.md@{_pushed(main)}": plan, **answers})


def _given(kind: str = "question", **changed: Any) -> dict[str, Any]:
    if kind == "verification":
        return {
            "kind": "verification", "title": "ログインできること", "target": {"ref": "#12", "title": "ログイン", "version": "0.1.0"},
            "premise": "新しい画面の話", "problem": "まだ誰も確かめていない", "to_decide": "済むとリリースが進む", "why_you": "本人のログインが必要", "cost": "無し",
            "preparation": "無し", "steps": [{"open": "画面", "do": "押す", "expect": "開く"}], "rollback": "不要", **changed,
        }  # fmt: skip
    return {
        "source": "ndf-ask:cost",
        **ASKED,
        "question": "有料の環境を足すか",
        "findings": ["手元では 3 倍の時間がかかる"],
        "evidence": [OUTPUT],
        "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
        "recommendation": {"option": "足さない", "reason": "急がないため"},
        **changed,
    }


def _without(given: dict[str, Any], name: str) -> dict[str, Any]:
    return {k: v for k, v in given.items() if k != name}


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got


def _open(capsys: pytest.CaptureFixture[str], given: Any, *argv: str) -> dict[str, Any]:
    Path("q.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, *(argv or ("open",)), "--language", "ja", "--file", "q.json")


def _shown(capsys: pytest.CaptureFixture[str], given: Any) -> dict[str, Any]:
    got = _open(capsys, given)
    assert got["status"] == "ok", got["summary"]
    item: dict[str, Any] = got["items"][0]
    assert contracts.schema_errors(item, shape.SCHEMA) == []
    return item


def _refused(capsys: pytest.CaptureFixture[str], given: Any) -> list[dict[str, str]]:
    """断った理由。質問が残っていないことも確かめる。"""
    got = _open(capsys, given)
    assert got["status"] == "stopped"
    assert _run(capsys, "list", "--all")["items"] == []
    rows: list[dict[str, str]] = got["items"]
    return rows


# 必須の項目


@pytest.mark.parametrize("name", ["asks_for", "target", "happens_next"])
def test_頼んでいることと対象とすぐ起きることのどれかが無いか空なら_名前と書き方を返して出さない(
    repo: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    for asks_for in ("approval", "choice"):
        given = _given(asks_for=asks_for)
        (row,) = _refused(capsys, _without(given, name))
        assert (row["kind"], row["name"]) == ("missing", name) and row["reason"]
        assert all(r["name"].startswith(name) for r in _refused(capsys, {**given, name: {} if name == "target" else " "}))


def test_現状固定_JSON_として読めない質問は_理由を返して出さない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    broken = repo / "broken.json"
    broken.write_text("{", encoding="utf-8")
    got = _run(capsys, "open", "--language", "ja", "--file", str(broken))
    assert got["status"] == "stopped" and "質問の JSON を読めない" in json.dumps(got, ensure_ascii=False)


def test_根拠は_中身を読める対象か資料があれば省け_無ければ断る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve(monkeypatch, repo, {f"{API}/issues/7": issue_answer(7)})
    given = _without(_given(), "evidence")
    assert [row["name"] for row in _refused(capsys, given)] == ["evidence"]
    (row,) = _shown(capsys, {**given, "target": ISSUE})["evidence"]
    assert (row["kind"], row["url"], row["excerpt"]) == ("issue", "https://github.com/o/r/issues/7", "題\n\n本文")
    assert _shown(capsys, {**given, "materials": [{"kind": "inline", "place": "a.py", "title": "手元の計画"}]})["evidence"]


def test_承認の文に挙げたファイルと_URL_は_対象か資料に無ければ断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    given = _given(asks_for="approval", question="plan.md を承認するか", premise="https://docs.example.com/other の話")
    assert [(row["kind"], row["name"], row["found"]) for row in _refused(capsys, given)] == [
        ("unlisted", "question", "plan.md"),
        ("unlisted", "premise", "https://docs.example.com/other"),
    ]
    materials = [{**URL_TARGET, "place": "https://docs.example.com/other"}, {"kind": "github", "place": "plan.md", "title": "計画"}]
    _shown(capsys, {**given, "materials": materials})
    _shown(capsys, {**given, "asks_for": "choice"})


# 開けるか


@pytest.mark.parametrize("place", ["a.py", "plan.md", "local.md"], ids=["未追跡", "未コミット", "未push"])
@pytest.mark.parametrize("name", ["target", "materials/0", "evidence/0/ref"])
def test_push_していないファイルは_対象でも資料でも根拠でも_出し方を返して断る(
    repo: Path, capsys: pytest.CaptureFixture[str], place: str, name: str
) -> None:
    (repo / "plan.md").write_text("変えた\n", encoding="utf-8")
    (repo / "local.md").write_text("一\n", encoding="utf-8")
    _git(repo, "add", "local.md")
    _git(repo, "commit", "-qm", "local")
    material = {"kind": "github", "place": place, "title": "計画"}
    changed = {
        "target": {"target": material},
        "materials/0": {"materials": [material]},
        "evidence/0/ref": {"evidence": [{"kind": "file", "ref": f"{place}:1"}]},
    }[name]
    (row,) = _refused(capsys, _given(**changed))
    assert (row["kind"], row["name"]) == ("unopenable", name)
    assert "push" in row["rewrite"] and "inline" in row["rewrite"]


# 現状固定: 誤りの並びの順は、`prepare.prepared` を分ける前の出力から取った（#7632）
def test_根拠と対象と資料と承認の文の誤りは_決まった順でまとめて返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    unpushed = {"kind": "github", "place": "a.py", "title": "計画"}
    evidence = [{"kind": "file", "ref": "none.py:1"}, OUTPUT, {"kind": "file", "ref": "a.py:1"}]
    given = _given(
        asks_for="approval", question="plan.md を承認するか", target=unpushed, materials=[URL_TARGET, unpushed], evidence=evidence
    )
    assert [(row["kind"], row["name"]) for row in _refused(capsys, given)] == [
        ("invalid", "evidence/0/ref"),
        ("unopenable", "target"),
        ("unopenable", "materials/1"),
        ("unopenable", "evidence/2/ref"),
        ("unlisted", "question"),
    ]


def test_push_済みの根拠の_URL_は_ほかの根拠の間でも同じ場所に付く(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    evidence = [OUTPUT, {"kind": "file", "ref": "plan.md:3"}, OUTPUT, {"kind": "file", "ref": "plan.md:1"}]
    item = _shown(capsys, _given(evidence=evidence))
    base = f"https://github.com/o/r/blob/{_pushed(repo)}/plan.md"
    assert [row["url"] if "url" in row else None for row in item["evidence"]] == [None, f"{base}#L3", None, f"{base}#L1"]


def test_push_済みのファイルは_コミットで固定した_URL_が対象と根拠に残る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    given = _given(target={"kind": "github", "place": "plan.md:1-2", "title": "計画"}, evidence=[{"kind": "file", "ref": "plan.md:3"}])
    item = _shown(capsys, given)
    base = f"https://github.com/o/r/blob/{_pushed(repo)}/plan.md"
    assert [(row["url"], row["excerpt"]) for row in item["evidence"]] == [(f"{base}#L3", "三"), (f"{base}#L1-L2", "一\n二")]
    assert (item["target"]["url"], item["target"]["opened"]) == (f"{base}#L1-L2", "confirmed")
    assert f"対象: 計画（バージョン {_pushed(repo)[:7]}） {base}#L1-L2" in item["findings"]
    assert item["links"] == [{"kind": "doc", "url": f"{base}#L1-L2", "title": "計画"}]


@pytest.mark.parametrize("kind", KINDS)
def test_無い_Issue_は断り_読めないだけなら確かめていないと書いて出す(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    given = _given(kind, materials=[ISSUE])
    (row,) = _refused(capsys, given)
    assert (row["kind"], row["name"], row["found"]) == ("unopenable", "materials/0", "#7")
    _serve(monkeypatch, repo, {f"{API}/issues/7": 500})
    item = _shown(capsys, given)
    seen = item["request"]["preparation"] if kind == "verification" else "\n".join(item["findings"])
    assert "開けるかを確かめていない資料: 移行の Issue https://github.com/o/r/issues/7" in seen


@pytest.mark.parametrize(
    ("place", "note"),
    [("https://docs.example.com/plan?id=1&sig=x", ""), ("http://localhost:3000/x", "（開けるのはこの端末だけ）")],
)
def test_GitHub_の外の_URL_は断らず_確かめていないと書いて_URL_を残す(
    repo: Path, capsys: pytest.CaptureFixture[str], place: str, note: str
) -> None:
    item = _shown(capsys, _given(target={**URL_TARGET, "place": place}))
    assert item["findings"][-1] == f"開けるかを確かめていない資料: 移行の計画（バージョン 2026-12-29） {place}{note}"
    assert (item["target"]["url"], item["target"]["opened"], item["links"][0]["url"]) == (place, "unconfirmed", place)
    assert place in _run(capsys, "show", item["short_id"])["summary"]


def test_根拠の_PR_の_URL_は_pull_の形になる(repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, repo, {f"{API}/issues/7": issue_answer(7, pull=True), f"{API}/issues/8": issue_answer(8)})
    item = _shown(capsys, _given(evidence=[{"kind": "issue", "ref": "#7"}, {"kind": "issue", "ref": "#8"}]))
    assert [row["url"] for row in item["evidence"]] == ["https://github.com/o/r/pull/7", "https://github.com/o/r/issues/8"]


# 全文


def test_手元だけのファイルは_分けた根拠をつなぐと全文に戻り_show_でも全文を読める(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = "\n".join(f"行 {i}" for i in range(100))
    (repo / "memo.md").write_text(text + "\n", encoding="utf-8")
    item = _shown(capsys, _given(evidence=[OUTPUT], materials=[{"kind": "inline", "place": "memo.md", "title": "手元の計画"}]))
    parts = item["evidence"][1:]
    assert "\n".join(row["excerpt"] for row in parts) == text
    assert [row["ref"] for row in parts] == ["memo.md（1/3）", "memo.md（2/3）", "memo.md（3/3）"]
    assert all(len(row["excerpt"].split("\n")) <= 48 and row["command"] == "cat memo.md" and not row["clipped"] for row in parts)
    assert text in _run(capsys, "show", item["id"])["summary"]


def test_4000_字を超える_1_行は_字で分けて続きと書く(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = "あ" * 3999 + "😀" * 3000  # 絵文字はフロントで 2 字に数える
    (repo / "memo.md").write_text(line, encoding="utf-8")
    parts = _shown(capsys, _given(materials=[{"kind": "inline", "place": "memo.md", "title": "手元の計画"}]))["evidence"][1:]
    assert "".join(row["excerpt"] for row in parts) == line
    assert all(len(row["excerpt"].encode("utf-16-le")) // 2 <= 4000 for row in parts)
    assert "続き" not in parts[0]["ref"] and all("前の行の続き" in row["ref"] for row in parts[1:])


@pytest.mark.parametrize(("lines", "opens"), [(48 * 19, True), (48 * 19 + 1, False)], ids=["ちょうど", "1行超え"])
def test_根拠が_20_件を超える量は_切らずに断る(repo: Path, capsys: pytest.CaptureFixture[str], lines: int, opens: bool) -> None:
    (repo / "memo.md").write_text("x\n" * lines, encoding="utf-8")
    given = _given(evidence=[OUTPUT], materials=[{"kind": "inline", "place": "memo.md", "title": "手元の計画"}])
    if opens:
        assert len(_shown(capsys, given)["evidence"]) == 20
        return
    (row,) = _refused(capsys, given)
    assert (row["kind"], row["name"], row["found"]) == ("overflow", "evidence", "21 件")
    assert "行の範囲" in row["rewrite"] and "push" in row["rewrite"]


def test_分かったことが_20_件を超える量は_切らずに断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # 3 つの欄・頼んでいること・対象・すぐ起きること・ID の 7 行と、確かめていない対象の 1 行が足される。確かめていないマーカーの 1 行が付いても切れないよう、通じて付かなくても 1 件を空ける（#7827）
    assert len(_shown(capsys, _given(findings=["分かった"] * 11))["findings"]) == 19
    _run(capsys, "retract", _run(capsys, "list")["items"][0]["id"], "--reason", "x")
    got = _open(capsys, _given(findings=["分かった"] * 12))
    assert [(row["name"], row["found"]) for row in got["items"]] == [("findings", "21 件")]
    assert len(_run(capsys, "list", "--all")["items"]) == 1


def test_検証リクエストの_1_つの文が_2000_字を超える量は_切らずに断る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    given = _given("verification", materials=[{"kind": "inline", "place": "memo.md", "title": "手順"}])
    (repo / "memo.md").write_text("x", encoding="utf-8")
    # 確かめていないマーカーの、一番長い 1 行の分を空ける（#7827）
    mark = len(f"{first_read.not_read_text(first_read.longest_kept())}\n")
    room = 2000 - mark - len(_shown(capsys, given)["request"]["preparation"]) + 1
    _run(capsys, "retract", _run(capsys, "list")["items"][0]["id"], "--reason", "x")
    (repo / "memo.md").write_text("x" * room, encoding="utf-8")
    assert len(_shown(capsys, given)["request"]["preparation"]) == 2000 - mark
    (repo / "memo.md").write_text("x" * (room + 1), encoding="utf-8")
    got = _open(capsys, given)
    assert [(row["kind"], row["name"], row["found"]) for row in got["items"]] == [("overflow", "preparation", "2001 字")]
    assert len(_run(capsys, "list", "--all")["items"]) == 2


def test_検証リクエストの資料は_題と_URL_と全文を準備で読める(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "memo.md").write_text("手元の一\n手元の二\n", encoding="utf-8")
    materials = [
        {"kind": "github", "place": "plan.md", "title": "計画"},
        {"kind": "inline", "place": "memo.md", "title": "手順"},
        URL_TARGET,
    ]
    item = _shown(capsys, _given("verification", materials=materials))
    lines = item["request"]["preparation"].splitlines()
    assert lines[1] == f"資料: 計画（バージョン {_pushed(repo)[:7]}） https://github.com/o/r/blob/{_pushed(repo)}/plan.md"
    assert lines[2].startswith("資料: 手順（バージョン ") and lines[3:5] == ["手元の一", "手元の二"]
    assert lines[5].startswith("開けるかを確かめていない資料: 移行の計画")
    assert "手元の一\n手元の二" in _run(capsys, "show", item["id"])["summary"]


# 伏せるシークレット

URLS = "https://docs.example.com/d?sig=a&token=plain と http://localhost:3000/x と https://github.com/o/r/blob/main/plan.md"


@pytest.mark.parametrize("kind", KINDS)
def test_URL_はどの項目でも替わらず_シークレットは値の所だけが替わる(repo: Path, capsys: pytest.CaptureFixture[str], kind: str) -> None:
    said = f"前 {URLS} と --token plain-value と https://me:pw@example.com/a と {TOKEN} の後"
    seen = f"前 {URLS} と --token plain-value と https://{MASK}@example.com/a と {MASK} の後"
    (repo / "memo.md").write_text(f"{said}\n", encoding="utf-8")
    materials = [{"kind": "inline", "place": "memo.md", "title": "手元"}]
    names = ("premise", "problem", "to_decide", "why_you", "cost", "rollback")
    given = _given(
        kind,
        materials=materials,
        **(
            {**dict.fromkeys(names, said), "steps": [{"open": said, "do": said, "expect": said}]}
            if kind == "verification"
            else {"premise": said, "problem": said, "to_decide": said, "happens_next": said, "findings": [said], "changes_if": said, "reversible": said,
                  "evidence": [{"kind": "output", "ref": "memo.md", "command": f"cat {said}", "note": said}],
                  "options": [{"label": "足す", "changes": said, "sample": said}, {"label": "足さない", "changes": said, "sample": said}],
                  "recommendation": {"option": "足す", "reason": said}}
        ),
    )  # fmt: skip
    item = _shown(capsys, given)
    whole = json.dumps(item, ensure_ascii=False) + _run(capsys, "show", item["id"])["summary"]
    assert whole.count("前 https") == whole.count(seen) > 10
    kept = files.question_file(places.prepare("ndf-ask", repo), files.QUESTION, item["id"]).read_text(encoding="utf-8")
    assert TOKEN not in whole + kept and "me:pw" not in whole + kept


def test_直す所の文と知らせにも_シークレットの値を出さない(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    got = _open(capsys, _given(premise=f"token {TOKEN}"))
    assert got["status"] == "stopped" and TOKEN not in json.dumps(got) and MASK in got["items"][0]["found"]


# 受け付けから人へ出す


def _held(repo: Path, capsys: pytest.CaptureFixture[str], **more: Any) -> str:
    """受け付けに置いた質問の ID。"""
    ident = "9f3a1c20" + "0" * 24
    evidence = [{"kind": "file", "ref": "x.py:1", "excerpt": "one", "clipped": False, "redacted": False}]
    row = {
        **{k: v for k, v in _given(evidence=evidence).items() if k not in ASKED},
        "blocked": OLD_ASKED["blocked"],
        "version": 1,
        "id": ident,
        "repo": str(repo),
        "session": None,
    }
    row |= {"asked_at": files.now(), "intake": {"state": "held", "issue": 7, "gate": False}, **more}
    files.publish_record(_folder(repo, ident), row)
    return ident


def _folder(repo: Path, ident: str) -> Path:
    path = files.question_file(places.prepare("ndf-ask", repo), files.QUESTION, ident)
    path.parent.mkdir()
    return path


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ({"materials": [ISSUE]}, ("unopenable", "materials/0")),
        ({"materials": [{"kind": "github", "place": "a.py", "title": "題"}]}, ("unopenable", "materials/0")),
        ({"evidence": [{"kind": "file", "ref": "a.py:1"}]}, ("unopenable", "evidence/0/ref")),
        ({"findings": ["分かった"] * 15}, ("overflow", "findings")),
    ],
)
def test_人へ出すときも_open_と同じ誤りを返して_受け付けに残す(
    repo: Path, capsys: pytest.CaptureFixture[str], changed: dict[str, Any], expected: tuple[str, str]
) -> None:
    ident = _held(repo, capsys)
    opened = _refused_rows(_open(capsys, _given(**changed)))
    got = _open(capsys, _given(**changed), "forward", ident)
    assert _refused_rows(got) == opened and [(row["kind"], row["name"]) for row in opened] == [expected]
    assert _run(capsys, "list")["items"] == [] and len(_run(capsys, "list", "--intake")["items"]) == 1
    assert _open(capsys, _given(), "forward", ident)["status"] == "ok"


def _refused_rows(got: dict[str, Any]) -> list[dict[str, str]]:
    assert got["status"] == "stopped"
    rows: list[dict[str, str]] = got["items"]
    return rows


def test_人へ出すときに省いた対象と資料は_受け付けの質問のものを確かめ直し_違う対象は断る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _held(repo, capsys, asks_for="approval", target=URL_TARGET, materials=[ISSUE])
    left_out = {k: v for k, v in _given().items() if k not in ("asks_for", "target", "evidence")}
    assert [row["name"] for row in _refused_rows(_open(capsys, left_out, "forward", ident))] == ["materials/0"]
    _serve(monkeypatch, repo, {f"{API}/issues/7": issue_answer(7)})
    for other in ({"asks_for": "choice"}, {"target": {**URL_TARGET, "place": "https://docs.example.com/other"}}):
        assert "変えない" in _open(capsys, {**left_out, **other}, "forward", ident)["summary"]
    item = _open(capsys, left_out, "forward", ident)["items"][0]
    assert "頼んでいること: 承認" in item["findings"]
    assert [row["ref"] for row in item["evidence"]] == ["x.py:1", "#7"]
    assert item["intake"]["state"] == files.SENT_ON and not intake.in_intake(item)


# フロントの無い会話・文書


def test_フロントが無ければ_3_つの欄と対象を質問の文の先頭に置き_全文を返す(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN")
    (repo / "memo.md").write_text("手元の一\n", encoding="utf-8")
    got = _open(capsys, _given(materials=[{"kind": "inline", "place": "memo.md", "title": "手元"}]))
    lines = got["metrics"]["ask_user_question"]["questions"][0]["question"].splitlines()
    assert [line.split(":")[0] for line in lines] == [
        *SUBJECT.values(),
        "頼んでいること",
        "対象",
        "すぐ起きること",
        "有料の環境を足すか",
    ]
    text = got["metrics"]["material_text"]
    assert text.startswith("# 質問: 有料の環境を足すか\n\n- 頼んでいること: 選択\n") and "手元の一" in text


@pytest.mark.parametrize(
    ("document", "form"),
    [
        ("decision-request/SKILL.md", shape.INPUT),
        ("development-workflow/references/verification-request.md", shape.REQUEST),
    ],
)
def test_案内の文書の_JSON_の例は_形と言い方の検査を通る(repo: Path, document: str, form: str) -> None:
    text = (place_paths.CONTRACTS_DIR.parent / "skills" / document).read_text(encoding="utf-8")
    examples = [json.loads(body) for body in re.findall(r"^ndf ask open .*<<'JSON'\n(.*?)^JSON$", text, re.MULTILINE | re.DOTALL)]
    assert examples
    for given in examples:
        assert shape.problems(given, form) == []
        assert wording.check(given, "ja", repo) == ([], [])


GUIDES = [
    ("decision-request/SKILL.md", "input"),
    ("development-workflow/references/asking.md", "input"),
    ("development-workflow/references/approval-request.md", "input"),
    ("development-workflow/references/verification-request.md", "verification_input"),
]


@pytest.mark.parametrize(("document", "form"), GUIDES, ids=[document for document, _ in GUIDES])
def test_案内の文書の表は_見出しの名前と順と欄が_見せる形とスキーマに等しい(document: str, form: str) -> None:
    text = (place_paths.CONTRACTS_DIR.parent / "skills" / document).read_text(encoding="utf-8")
    (table,) = re.findall(r"^\| 見出し \| 必須の欄 \| 任意の欄 .*\n\| ---.*\n((?:\|.*\n)+)", text, re.MULTILINE)
    cells = [[cell.strip() for cell in line.split("|")[1:4]] for line in table.splitlines()]
    assert [name for name, _, _ in cells] == HEADED_NAMES
    required, optional = ({field for row in cells for field in re.findall(r"`(\w+)`", row[i])} for i in (1, 2))
    fields = contracts.load_schema(shape.SCHEMA)["$defs"][form]
    # 題と区分と、検証リクエストの「手順」に出る欄は、6 つの見出しの外にある
    outside = {"question", "source"} if form == "input" else {"kind", "title", "why_you", "cost", "preparation", "steps", "rollback"}
    assert required == set(fields["required"]) - outside
    assert optional <= set(fields["properties"]) - set(fields["required"])
    assert {name: re.findall(r"`(\w+)`", row) for name, row, _ in cells if name in SUBJECT.values()} == {v: [k] for k, v in SUBJECT.items()}
