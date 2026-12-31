"""別のリポジトリの Issue を対象にした検証リクエストを出す（#7579）: 残す形・見せる形・断る場合・公開範囲の知らせ。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import fake_redmine
import pytest
from ask_forms import issue_answer, serve_github
from ndf import contracts
from ndf.adapters import redmine
from ndf.core import places
from ndf.domains import tickets
from ndf.domains.ask import cli, files, shape
from ndf.domains.tickets import context_of, read

OTHER = "x/front"
TARGET = {"ref": f"{OTHER}#12", "title": "一覧の画面を直す", "version": "0.14.0", "for": "#7"}
KEPT = {"ref": f"{OTHER}#12", "title": "一覧の画面を直す", "url": f"https://github.com/{OTHER}/issues/12"}
ABOUT = {"archived": False, "permissions": {"push": True}}
WRITABLE = {
    f"/repos/{OTHER}": ABOUT,
    f"/repos/{OTHER}/issues/12": issue_answer(12),
    "/repos/o/r/issues/7": issue_answer(7, title="一覧を開けるようにする"),
    # 対象と同じ番号の、無関係な閉じた Issue
    "/repos/o/r/issues/12": {**issue_answer(12, title="無関係"), "state": "closed"},
}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/o/r.git"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    for name in ("NDF_ASK_SCREEN", "SLACK_BOT_TOKEN", "CLAUDECODE"):
        monkeypatch.delenv(name, raising=False)
    return main


def _serve(monkeypatch: pytest.MonkeyPatch, own: str = "PUBLIC", other: str = "PUBLIC", **answers: Any) -> None:
    """公開範囲は、出す側・対象の順に尋ねられる。"""
    seen = {"/graphql": {"data": {"a0": {"visibility": own}, "a1": {"visibility": other}}}}
    serve_github(monkeypatch, {**WRITABLE, **seen, **answers})


def _open(capsys: pytest.CaptureFixture[str], **changed: Any) -> dict[str, Any]:
    given = {
        "kind": "verification", "title": "一覧の画面が開くこと", "target": TARGET, "premise": "一覧の画面の話",
        "problem": "まだ誰も確かめていない", "to_decide": "済むと作業が進む", "why_you": "本人のログインが必要", "cost": "無し", "preparation": "無し",
        "steps": [{"open": "画面", "do": "押す", "expect": "開く"}], "rollback": "不要", **changed,
    }  # fmt: skip
    Path("v.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    return _run(capsys, "open", "--language", "ja", "--file", "v.json")


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    got: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return got


def _kept_target(main: Path, ident: str) -> Any:
    question = files.question_at(places.resolve("ndf-ask", main), ident)
    assert question is not None and contracts.schema_errors(question, shape.SCHEMA) == []
    return question["request"]["target"]


def test_出した側の番号と題を_ref_に_対象を_other_に残し_対象から先に見せる(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _serve(monkeypatch)
    got = _open(capsys)
    assert got["status"] == "ok" and "notices" not in got["metrics"]
    item = got["items"][0]
    assert _kept_target(repo, item["id"]) == {"ref": "#7", "title": "一覧を開けるようにする", "version": "0.14.0", "other": KEPT}
    assert contracts.schema_errors(item, shape.SCHEMA) == []
    assert item["request"]["target"]["title"] == f"{OTHER}#12「一覧の画面を直す」（依頼元の Issue: 一覧を開けるようにする）"
    line = f"- 対象: {OTHER}#12「一覧の画面を直す」（依頼元の Issue: #7「一覧を開けるようにする」）、0.14.0"
    assert line in _run(capsys, "show", item["id"])["summary"]


def test_出した後に_手順の文を直せる(repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch)
    ident = _open(capsys)["items"][0]["id"]
    Path("r.json").write_text(json.dumps({"premise": "直した話"}, ensure_ascii=False), encoding="utf-8")
    got = _run(capsys, "revise", ident, "--reason", "文を直すため", "--language", "ja", "--file", "r.json")
    assert got["status"] == "ok" and got["items"][0]["request"]["target"]["other"] == KEPT


@pytest.mark.parametrize(
    ("answers", "name"),
    [
        ({f"/repos/{OTHER}/issues/12": 404}, "target/ref"),
        ({f"/repos/{OTHER}": {"archived": False, "permissions": {"push": False}}}, "target/ref"),
        ({f"/repos/{OTHER}": {"archived": False}}, "target/ref"),
        ({f"/repos/{OTHER}": {**ABOUT, "archived": True}}, "target/ref"),
        ({f"/repos/{OTHER}/issues/12": 500}, "target/ref"),
        ({"/repos/o/r/issues/7": 404}, "target/for"),
    ],
)
def test_対象か出した側の_Issue_が無いか_対象に書けなければ_出さない(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any], name: str
) -> None:
    _serve(monkeypatch, **answers)
    got = _open(capsys)
    assert (got["status"], [row["name"] for row in got["items"]]) == ("stopped", [name]) and got["items"][0]["rewrite"]
    assert _run(capsys, "list", "--all")["items"] == []


@pytest.mark.parametrize(
    ("changed", "name"),
    [
        ({"target": {k: v for k, v in TARGET.items() if k != "for"}}, "target/for"),
        ({"target": {**TARGET, "ref": "#12"}}, "target/for"),
        ({"target": {**TARGET, "ref": "O/R#12"}}, "target/ref"),  # 出したリポジトリ自身
        ({"operation_steps": [1]}, "operation_steps"),
    ],
)
def test_for_の書き方の誤りと_運用の手順は断る(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, changed: dict[str, Any], name: str
) -> None:
    _serve(monkeypatch)
    got = _open(capsys, **changed)
    assert (got["status"], [row["name"] for row in got["items"]]) == ("stopped", [name])


@pytest.mark.parametrize(
    ("own", "other", "said"),
    [("PUBLIC", "PRIVATE", "不具合の Issue"), ("PRIVATE", "PUBLIC", "結果の行")],
)
def test_中身を書けない側があれば_止めずに知らせる(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, own: str, other: str, said: str
) -> None:
    _serve(monkeypatch, own, other)
    got = _open(capsys)
    (notice,) = got["metrics"]["notices"]
    assert (got["status"], notice["kind"]) == ("ok", "exposure") and said in notice["reason"]


def test_管理先が_Redmine_なら_出した側の題をチケットから読み_公開と確かめられない側として扱う(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = {"project": "web", "branch_prefix": "ticket/", "statuses": {"done": 5, "rejected": 6, "reopen": 2}}
    (repo / ".ndf").mkdir()
    (repo / ".ndf/project.json").write_text(json.dumps({"issues": {"primary": "redmine", "redmine": settings}}), encoding="utf-8")
    fake = fake_redmine.FakeRedmine()
    fake.add(7, subject="チケットの題", description="本文")
    monkeypatch.setattr(redmine, "available", lambda: True)
    read.reset_cache()
    env = {"HOME": str(tmp_path / "home")}
    monkeypatch.setattr(tickets, "context_of", lambda main: context_of(main, env=env, state=tmp_path / "tickets", runner=fake))
    _serve(monkeypatch)
    got = _open(capsys)
    assert _kept_target(repo, got["items"][0]["id"])["title"] == "チケットの題"
    assert "結果の行" in got["metrics"]["notices"][0]["reason"]
