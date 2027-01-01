"""`ndf supervisor` の検証リクエストの後処理: 3 つの回答で対象の Issue を変え、1 回だけ行い、状態に回答の仕方を出す（#6389）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.ask import files, first_read, materials, revise, store, verify
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import observe, shape, verifications

BODY = """本文

## 着手の条件

- human: 本物の SSO で AWS にログインできることを確かめる
- [x] human: 設定の画面を作る
"""


class Issues:
    """Issue の管理先の偽物。番号 123 の本文と、起票と閉じた記録を持つ。"""

    def __init__(self, body: str = BODY) -> None:
        self.bodies = {123: body}
        self.filed: list[tuple[str, str]] = []
        self.closed: list[int] = []

    def link(self, number: int) -> str:
        return f"https://github.com/o/r/issues/{number}"

    def body(self, number: int) -> str:
        return self.bodies[number]

    def file(self, title: str, text: str, after: str) -> str:
        if title not in [t for t, _ in self.filed]:
            self.filed.append((title, text))
        return f"https://github.com/o/r/issues/{900 + [t for t, _ in self.filed].index(title)}"

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        from ndf.domains.run.start_conditions import put_section

        self.bodies[number] = put_section(self.bodies[number], section, heading)

    def put_steps(self, number: int, section: str) -> None:
        self.put_in_body(number, "## 手順", section)

    def is_closed(self, number: int) -> bool:
        return number in self.closed

    def close(self, number: int, note: str) -> None:
        self.closed.append(number)


class World:
    def __init__(self, issues: Issues) -> None:
        self.issues = issues

    def apply_verification(self, main: str, question: dict[str, Any]) -> dict[str, Any]:
        return verifications.change_issue(question, self.issues)


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    return repo


def _answered(main: Path, option: str, note: Optional[str] = None, step: Optional[int] = None, **more: Any) -> dict[str, Any]:
    given = {
        "kind": "verification",
        "title": "AWS にログインできること",
        "target": {"ref": "#123", "title": "AWS", "version": "0.14.0"},
        "purpose": "p",
        "why_you": "w",
        "cost": "無し",
        "preparation": "無し",
        "steps": [{"open": "会話", "do": "ログインしてと送る", "expect": "アカウント名が出る"}],
        "rollback": "不要",
        "condition": "本物の SSO で AWS にログインできることを確かめる",
        **more,
    }
    folder = places.prepare("ndf-ask", main)
    kept = store.keep_question(folder, verify.stored(given), main, None)
    return store.settle(folder, kept["id"], store.ANSWERED, {"option": option, "note": note, "by": "オーナー", "step": step}).question


def test_期待どおりは条件にチェックと回答した人を書き_残りが無ければ閉じる(main: Path) -> None:
    question, issues = _answered(main, "期待どおり"), Issues()
    got = verifications.change_issue(question, issues)
    assert (got["checked"], got["closed"], got["filed"], issues.closed) == (True, True, None, [123])
    line = issues.bodies[123].split("## 着手の条件")[1].splitlines()[2]
    assert line.startswith("- [x] human: 本物の SSO") and "期待どおり: オーナー・" in line
    assert "## 検証リクエストの結果\n\n- 期待どおり: AWS にログインできること（オーナー・" in issues.bodies[123]


def test_期待どおりでも残りの条件があれば閉じない(main: Path) -> None:
    issues = Issues(BODY.replace("- [x] human: 設定", "- human: 設定"))
    got = verifications.change_issue(_answered(main, "期待どおり"), issues)
    assert (got["checked"], got["closed"], issues.closed) == (True, False, [])


def test_期待どおりをやり直しても_チェックと結果の行を重ねず_閉じ直さない(main: Path) -> None:
    question, issues = _answered(main, "期待どおり"), Issues()
    verifications.change_issue(question, issues)
    before = issues.bodies[123]
    got = verifications.change_issue(question, issues)
    assert (got["checked"], got["closed"], issues.closed, issues.bodies[123]) == (True, False, [123], before)


@pytest.mark.parametrize(
    ("condition", "body"),
    [("本文に無い条件", BODY), ("本物の SSO で AWS にログインできることを確かめる", "着手の条件の章が無い本文\n")],
)
def test_期待どおりでも_本文に条件の行が無ければ結果の行だけを書き_閉じない(main: Path, condition: str, body: str) -> None:
    issues = Issues(body)
    got = verifications.change_issue(_answered(main, "期待どおり", condition=condition), issues)
    assert (got["checked"], got["closed"], issues.closed) == (False, False, [])
    assert issues.bodies[123].startswith(body.rstrip()) and issues.bodies[123].count("- 期待どおり: AWS") == 1


def test_手順の番号が無い回答でも_理由を添えて不具合を起票する(main: Path) -> None:
    """選ぶだけで回答する利用者は、手順が 2 つ以上なら違った手順の番号を渡さない（#6701）。"""
    issues = Issues()
    verifications.change_issue(_answered(main, "期待と違う", "見た目", None), issues)
    ((_, text),) = issues.filed
    assert "どの手順かは回答に無い" in text and "- 起きたこと: 見た目" in text


def test_期待と違うは不具合を起票して元の_Issue_とつなぎ_条件にはチェックを付けない(main: Path) -> None:
    issues = Issues()
    got = verifications.change_issue(_answered(main, "期待と違う", "エラーが出た", 1), issues)
    ((title, text),) = issues.filed
    assert (title, got["filed"], got["checked"], issues.closed) == (
        "検証で期待と違った: AWS にログインできること",
        "https://github.com/o/r/issues/900",
        False,
        [],
    )
    assert "- 元の Issue: https://github.com/o/r/issues/123" in text and "- 起きたこと: エラーが出た" in text
    assert "エラーが出た 不具合: https://github.com/o/r/issues/900" in issues.bodies[123]
    assert "- human: 本物の SSO" in issues.bodies[123]


def test_起票する本文に_inline_の資料の題とバージョンは載り_全文は載らない(main: Path) -> None:
    (main / "memo.md").write_text("外に出さない中身\n", encoding="utf-8")
    given = [
        ("materials/0", {"kind": "inline", "place": "memo.md", "title": "手元の手順"}),
        ("materials/1", {"kind": "url", "place": "https://docs.example.com/plan", "title": "計画", "version": "12 月 29 日の内容"}),
    ]
    kept = materials.checked(given, main).materials
    issues = Issues()
    question = _answered(main, "期待と違う", "エラーが出た", 1, background="新しい画面の話", materials=kept)
    verifications.change_issue(question, issues)
    ((_, text),) = issues.filed
    assert f"- 手元の手順（バージョン {kept[0]['version']}）\n" in text
    assert "- 計画（バージョン 12 月 29 日の内容） https://docs.example.com/plan" in text
    assert "外に出さない中身" in json.dumps(question, ensure_ascii=False) and "外に出さない中身" not in text + issues.bodies[123]


def _revised(main: Path, option: str, read: Optional[int]) -> dict[str, Any]:
    """1 回直した後に回答した検証リクエスト。`read` は回答した人が読んだと渡した直しの番号。"""
    folder = places.prepare("ndf-ask", main)
    request = {"title": "AWS にログインできること", "target": {"ref": "#123", "title": "AWS", "version": "0.14.0"}}
    texts = {name: "無し" for name in ("purpose", "why_you", "cost", "preparation", "rollback")}
    steps = [{"open": "会話", "do": "送る", "expect": "名前が出る"}]
    kept = store.keep_question(folder, verify.stored({"kind": "verification", **request, **texts, "steps": steps}), main, None)
    fields = {"steps": [{**steps[0], "do": "ログインしてと送る"}]}
    assert revise.append(folder, kept, fields, revise.Why("文を直すため", "ja"), first_read.kept_result(first_read.UNDERSTOOD, None), {})
    said = {"option": option, "note": "出ない", "by": "オーナー", "step": 1 if option == verify.DIFFERENT else None}
    value = said if read is None else {**said, files.REVISION: read}
    return store.settle(folder, kept["id"], store.ANSWERED, value).question


@pytest.mark.parametrize(("read", "said"), [(None, "読んだ版は不明"), (0, "読んだ版は古い"), (1, None)])
def test_直した検証リクエストで読んだ版が不明か古ければ_結果の行と不具合の本文に書く(
    main: Path, read: Optional[int], said: Optional[str]
) -> None:
    issues = Issues()
    verifications.change_issue(_revised(main, "期待と違う", read), issues)
    line = issues.bodies[123].split("## 検証リクエストの結果")[1].strip()
    assert "\n" not in line
    for text in (line, issues.filed[0][1]):
        assert ("読んだ版" in text) == (said is not None) and (said or "") in text


def test_期待どおりの結果の行にも_読んだ版が不明なことを書く(main: Path) -> None:
    issues = Issues()
    verifications.change_issue(_revised(main, "期待どおり", None), issues)
    assert "読んだ版は不明" in issues.bodies[123]


def test_できないは理由を残し_条件にはチェックを付けない(main: Path) -> None:
    issues = Issues()
    got = verifications.change_issue(_answered(main, "できない", "後で"), issues)
    assert (got["checked"], got["closed"], issues.filed) == (False, False, [])
    assert "- できない: AWS にログインできること（オーナー・" in issues.bodies[123] and issues.bodies[123].rstrip().endswith("後で")


def test_サイクルは回答を_1_回だけ_Issue_へ写し_同じ回答で変え直さない(main: Path) -> None:
    question, issues = _answered(main, "期待と違う", "エラー", 1), Issues()
    verifications.change_issue(question, issues)  # 前のサイクルが Issue を変えた後、結果を残す前に止まった
    entry = shape.new_entry()
    observe.apply_verifications(World(issues), str(main), entry)  # type: ignore[arg-type]
    observe.apply_verifications(World(issues), str(main), entry)  # type: ignore[arg-type]
    assert len(issues.filed) == 1 and issues.bodies[123].count("- 期待と違う:") == 1
    assert verifications.unapplied(str(main)) == []


def test_状態に回答を待つ検証リクエストと回答の仕方が出る(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = places.prepare("ndf-ask", main)
    given = {**_answered(main, "期待どおり")["request"], "kind": "verification"}
    waiting = store.keep_question(folder, verify.stored(given), main, None)
    assert queue_cli.main(["--status"]) == 0
    items = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"]
    assert [(i["kind"], i["name"], i["result"], i["title"], i["asks"]) for i in items] == [
        ("verification", waiting["id"], "asking", "AWS にログインできること", [waiting["id"]])
    ]
    assert f"ndf ask answer {waiting['id']} --option 期待どおり" in items[0]["reason"]


def test_状態は回答待ちの一覧を_1_回だけ読み_検証リクエストの項目と受け付けの数を作る(
    main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = places.prepare("ndf-ask", main)
    given = {**_answered(main, "期待どおり")["request"], "kind": "verification"}
    waiting = store.keep_question(folder, verify.stored(given), main, None)
    held = {"source": "ndf-ask:cost", "question": "足すか", "intake": {"state": files.HELD, "issue": 7, "gate": False}}
    store.keep_question(folder, held, main, None)
    scans: list[bool] = []
    questions = store.questions

    def counted(place: Path, every: bool) -> list[dict[str, Any]]:
        scans.append(every)
        return questions(place, every)

    monkeypatch.setattr(store, "questions", counted)
    assert queue_cli.main(["--status"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert ([i["name"] for i in got["items"]], got["metrics"]["intake"]) == ([waiting["id"]], 1)
    assert scans.count(False) == 1
