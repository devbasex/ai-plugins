"""対象のチケットの抽出条件を決める走査（`ndf tickets scan`。#7179）。作り物の Redmine の一覧と PR で確かめる。"""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest
from tickets_world import World, project

from ndf import identity
from ndf.adapters import github, redmine
from ndf.domains.ask import store
from ndf.domains.tickets import cli, clues, read

REPO = "example/web-front"
LATER = "2026-12-20T00:00:00Z"


class Scan:
    """走査を打つリポジトリ。`pulls` は GitHub の PR。"""

    def __init__(self, world: World, capsys: pytest.CaptureFixture[str]) -> None:
        self.world, self.capsys = world, capsys
        self.pulls: list[dict[str, Any]] = []

    def handled(self, *numbers: int) -> None:
        """チケット `numbers` を扱った PR を足す。"""
        self.pulls += [{"number": 9000 + n, "title": "直す", "body": f"Refs #R{n}", "head": {"ref": f"feature/{n}-fix"}} for n in numbers]

    def raw(self) -> dict[str, Any]:
        return json.loads((self.world.main / ".ndf" / "project.json").read_text(encoding="utf-8"))["issues"]["redmine"]

    def __call__(self, *argv: str) -> dict[str, Any]:
        read.reset_cache()
        self.capsys.readouterr()
        cli.main(["scan", *argv])
        out = json.loads(self.capsys.readouterr().out.splitlines()[-1])
        assert self.world.fake.count("POST", ".*") + self.world.fake.count("PUT", ".*") == 0  # チケットは変えない
        return out


@pytest.fixture
def scan(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Scan:
    subprocess.run(["git", "init", "-q", str(world.main)], check=True)
    subprocess.run(["git", "-C", str(world.main), "remote", "add", "origin", f"https://github.com/{REPO}.git"], check=True)
    (world.main / "README.md").write_text("# 申込画面 web-front\n", encoding="utf-8")
    made = Scan(world, capsys)
    monkeypatch.setattr(clues, "pull_rows", lambda repo: made.pulls)
    monkeypatch.setattr(cli, "open_context", world.context)
    monkeypatch.delenv(identity.env_name("ask-screen"), raising=False)
    return made


def _mixed(scan: Scan, own: dict[str, Any], other: dict[str, Any]) -> None:
    """扱った閉じたチケット 1〜8 と、別のリポジトリの閉じたチケット 21〜28、開いたチケット 11（扱う側）・31（別）。"""
    for n in range(1, 9):
        scan.world.fake.add(n, f"申込画面を直す {n}", status=5, **own)
        scan.world.fake.add(20 + n, f"集計を直す {n}", status=5, **other)
    scan.world.fake.add(11, "これから扱う", **own)
    scan.world.fake.add(31, "別の開いたもの", **other)
    scan.handled(*range(1, 9))


def test_フィールドで分かれれば_語を使わずに_割合と件数と例と理由を出す(scan: Scan) -> None:
    _mixed(scan, {"custom_fields": {7: "front"}, "tracker_id": 1}, {"custom_fields": {7: "batch"}, "tracker_id": 1})
    got = scan()["metrics"]["scan"]
    chosen = got["chosen"]
    assert chosen["filter"]["custom_fields"] == [{"id": 7, "name": "c7", "include": [{"value": "front"}]}]
    assert "words" not in chosen["filter"]
    assert (chosen["samples_matched"], chosen["sample_rate"], chosen["others_matched"], chosen["open_matched"]) == (8, 1.0, 0, 1)
    assert chosen["matching"] == [{"number": 11, "subject": "これから扱う"}]
    assert chosen["missing"][0] == {"number": 31, "subject": "別の開いたもの"}
    assert "8 件のうち 8 件" in got["reason"] and got["weak"] is False
    assert (got["difference"]["added"], got["difference"]["removed"]) == (0, 1)
    assert "filter" not in scan.raw()  # --write が無ければ書かない


def test_プロジェクトで分かれれば_フィールドも語も使わない(scan: Scan) -> None:
    _mixed(scan, {"tracker_id": 1}, {"tracker_id": 2, "project_id": 50})
    assert set(scan()["metrics"]["scan"]["chosen"]["filter"]) == {"projects"}


def test_2_つのフィールドを合わせて分ける(scan: Scan) -> None:
    fake = scan.world.fake
    for n, (tracker, category, mine) in enumerate([(1, 1, True), (1, 2, False), (2, 1, False)] * 8, start=1):
        fake.add(n, status=5, tracker_id=tracker, category_id=category)
        if mine:
            scan.handled(n)
    assert {"trackers", "categories"} <= set(scan()["metrics"]["scan"]["chosen"]["filter"])


def test_フィールドで分かれなければ_リポジトリの語で絞る(scan: Scan) -> None:
    _mixed(scan, {"tracker_id": 1}, {"tracker_id": 1})
    assert scan()["metrics"]["scan"]["chosen"]["filter"]["words"] == {"include": ["申込画面"]}


def test_書いた条件は_計画の対象の一覧にそのまま効き_走査し直すと違いが出る(scan: Scan) -> None:
    _mixed(scan, {"category_id": 3}, {"category_id": 4})
    assert scan("--write")["metrics"]["scan"]["written"] is True
    assert [int(t.number) for t in read.open_targets(scan.world.context())] == [11]
    assert scan("--write")["metrics"]["scan"]["written"] is False  # 同じ条件は書き直さない
    for n in (12, 13):
        scan.world.fake.add(n, status=5, category_id=5)
        scan.handled(n)
    scan.world.fake.add(14, "増えた", category_id=5)
    got = scan("--write")["metrics"]["scan"]
    assert got["difference"]["added_examples"] == [{"number": 14, "subject": "増えた"}] and got["difference"]["removed"] == 0
    assert got["written"] is True
    assert [v["id"] for v in scan.raw()["filter"]["categories"]["include"]] == [3, 5]


@pytest.mark.parametrize("touched", [False, True], ids=["人が書いた", "走査の後に人が直した"])
def test_人が書いた条件は_求めが無ければ書き換えない(scan: Scan, touched: bool) -> None:
    _mixed(scan, {"category_id": 3}, {"category_id": 4})
    hand: dict[str, Any] = {"categories": {"include": [{"id": 4}]}}
    if touched:
        scan("--write")
        hand = {**scan.raw()["filter"], **hand}
    project(scan.world.main, filter=hand)
    got = scan("--write")["metrics"]["scan"]
    assert got["written"] is False and scan.raw()["filter"] == hand
    assert (got["difference"]["added"], got["difference"]["removed"]) == (1, 1)
    assert scan("--replace")["metrics"]["scan"]["written"] is True
    assert scan.raw()["filter"]["categories"]["include"][0]["id"] == 3


def test_読むチケットの数は上限を超えない(scan: Scan) -> None:
    for n in range(1, 2001):
        scan.world.fake.add(n, status=5 if n % 2 else 1, category_id=3 if n % 4 < 2 else 4, project_id=9 if n % 3 else 50 + n % 5)
    scan.handled(*range(1, 2001, 4))
    before = scan.world.fake.count("GET", r"/issues\.json")
    got = scan()["metrics"]["scan"]
    pages = clues.limits.value(clues.LIMIT, "pages")
    assert got["complete"] is False and got["pages"] <= pages and got["tickets"] <= pages * 100
    assert scan.world.fake.count("GET", r"/issues\.json") - before <= pages


def test_チケットの題と本文と人の名前は設定に書かない(scan: Scan) -> None:
    secret = {
        "custom_fields": {7: "山田太郎", 8: "極秘の本文"},
        "description": "極秘の本文",
        "category_id": 3,
        "category_name": "山田 太郎の担当",
    }
    _mixed(scan, {**secret, "assigned_to_id": 5, "assigned_to_name": "山田 太郎"}, {"custom_fields": {7: "x", 8: "y"}, "category_id": 4})
    assert scan("--write")["metrics"]["scan"]["written"] is True
    text = json.dumps(scan.raw(), ensure_ascii=False)
    assert scan.raw()["filter"]["categories"] == {"include": [{"id": 3}]}
    assert not any(word in text for word in ("山田", "極秘", "申込画面を直す", "これから扱う"))


def _split(scan: Scan) -> None:
    """見本はどちらの条件でも分かれるが、当たる開いたチケットが違う。"""
    _mixed(scan, {"tracker_id": 1, "category_id": 3}, {"tracker_id": 2, "category_id": 4})
    scan.world.fake.add(41, "どちらか分からない", tracker_id=1, category_id=4)


def test_候補が割れたら書かずに質問を返し_選んだ候補を書く(scan: Scan) -> None:
    _split(scan)
    out = scan("--write")
    asked = out["metrics"]["ask_user_question"]["questions"][0]["options"]
    assert out["metrics"]["scan"]["chosen"] is None and len(asked) == 3 and "filter" not in scan.raw()
    name = out["metrics"]["scan"]["options"][1]["name"]
    assert scan("--write", "--pick", name)["metrics"]["scan"]["written"] is True
    assert "categories" in scan.raw()["filter"]


def test_フロントへの質問は_1_回だけ出し_回答を次の走査が使う(scan: Scan, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.core import places
    from ndf.domains.ask import window

    monkeypatch.setattr(window, "of", lambda env, cwd: window.Screen({}, cwd))
    _split(scan)
    first = scan("--write")
    ident = first["metrics"]["question"]
    assert first["next"]["argv"][-1] == ident
    assert scan("--write")["metrics"]["question"] == ident
    folder = places.resolve("ndf-ask", scan.world.main)
    assert len(store.questions(folder, True)) == 1
    name = first["metrics"]["scan"]["options"][0]["name"]
    store.settle(folder, ident, store.ANSWERED, {"option": name, "note": None, "by": None})
    assert scan("--write")["metrics"]["scan"]["written"] is True


@pytest.mark.parametrize(
    ("fields", "expected"), [({"category_name": "Web Front"}, "categories"), ({}, "words")], ids=["値の名前", "題と説明の語"]
)
def test_見本が無ければ名前と_README_だけで選び_根拠が弱いと書く(scan: Scan, fields: dict[str, str], expected: str) -> None:
    scan.world.fake.add(1, "web-front の画面", category_id=3, **fields)
    scan.world.fake.add(2, "集計", category_id=4, category_name="batch")
    got = scan("--write")["metrics"]["scan"]
    assert got["samples"] == 0 and got["weak"] is True and "根拠が弱い" in got["reason"]
    assert expected in got["chosen"]["filter"] and got["chosen"]["open_matched"] == 1
    assert "根拠が弱い" in scan.raw()["filter"]["decided"]["reason"]


def test_読めるチケットが無ければ_理由を出して止まる(scan: Scan) -> None:
    out = scan("--write")
    assert out["status"] == "stopped" and out["metrics"]["error"] == "config" and "filter" not in scan.raw()


def test_見本の番号は_PR_コミット_ブランチから拾い_GitHub_の_PR_の番号と混ぜない(scan: Scan, monkeypatch: pytest.MonkeyPatch) -> None:
    main = scan.world.main
    who = ["-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]
    message = "Merge pull request #77 from example/feature/12-x\n\nrefs #13\nfixes #9001\nhttps://redmine.example.test/issues/14"
    subprocess.run(["git", "-C", str(main), *who, "commit", "-q", "--allow-empty", "-m", message], check=True)
    subprocess.run(["git", "-C", str(main), "branch", "feature/15-y"], check=True)
    scan.handled(1)
    assert set(clues.collect_clues(main, scan.world.ctx.cfg).numbers) == {1, 12, 13, 14, 15}

    def refuse(repo: str) -> list[dict[str, Any]]:
        raise github.GitHubError("読めない")

    monkeypatch.setattr(clues, "pull_rows", refuse)
    found = clues.collect_clues(main, scan.world.ctx.cfg)
    assert set(found.numbers) == {12, 13, 14, 15, 9001} and "読めない" in found.unread[0]


def test_redmine_cli_が無ければ案内して止まる(scan: Scan, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redmine, "available", lambda: False)
    assert scan()["metrics"]["error"] == "no_cli"
