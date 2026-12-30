"""会話の始めに、待っている `ndf ask` の質問の短い ID と要約を渡す（#7576）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from ndf.core import places
from ndf.domains.ask import cli, files

from ._hooks import advise_text, call_entry, ndf_repo, sample

HEAD = "【ndf-ask】"
# 4 項目が無かったときに保存した形
OLD: dict[str, Any] = {
    "version": 1,
    "source": "ndf-ask:cost",
    "question": "有料の環境を\n足すか",
    "blocked": "負荷の確かめを始められない",
    "findings": ["手元では 3 倍の時間がかかる"],
    "evidence": [{"kind": "file", "ref": "a.py:1", "excerpt": "one", "clipped": False, "redacted": False}],
    "options": [{"label": "足す", "changes": "月 10 ドル増える"}, {"label": "足さない", "changes": "確かめが 3 倍かかる"}],
    "recommendation": {"option": "足さない", "reason": "急がないため"},
}
REQUEST = {
    "kind": "verification",
    "source": "ndf-ask:verify",
    "question": "検証リクエスト: ログイン",
    "request": {"title": "ログインできること"},
}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    ndf_repo(root)
    return Path(os.path.realpath(root))


def _keep(home: Path, number: int = 1, **more: Any) -> str:
    """別の会話が出した質問を保存した形のまま置き、短い ID を返す。`number` は出した順。"""
    ident = f"{number:08x}" + "0" * 24
    row = {**OLD, "id": ident, "repo": str(home), "session": "s-before", "asked_at": f"2026-12-01T00:00:{number:02}+00:00", **more}
    path = files.question_file(places.prepare("ndf-ask", home), files.QUESTION, ident)
    path.parent.mkdir()
    path.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    return ident[:8]


def _notice(cwd: Path, source: str = "startup") -> list[str]:
    """会話の始めに入った文のうち、待っている質問の知らせの行。"""
    text = advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", cwd, source=source))) or ""
    return next((part.splitlines() for part in text.split("\n\n") if part.startswith(HEAD)), [])


@pytest.mark.parametrize("source", ["startup", "clear", "resume"])
def test_別の会話が出した前の形の質問を_ID_から全文まで読める(repo, monkeypatch, capsys, source) -> None:
    short = _keep(repo)
    head, wait, row = _notice(repo, source)
    assert "1 件" in head and "`ndf ask show <ID>`" in head and "`ndf ask wait <ID>`" in wait
    assert row == f"- {short} 質問: 有料の環境を 足すか"
    monkeypatch.chdir(repo)
    cli.main(["show", row.split()[1]])
    assert "手元では 3 倍の時間がかかる" in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["summary"]


def test_待っている質問が無ければ何も出ない(repo, tmp_path) -> None:
    for number, state in enumerate((files.ANSWERED, files.RETRACTED), 1):
        _keep(repo, number)
        done = files.question_file(places.prepare("ndf-ask", repo), files.SETTLED, f"{number:08x}" + "0" * 24)
        done.write_text(json.dumps({state: {}}), encoding="utf-8")
    _keep(repo, 3, source=files.LEARN)
    _keep(repo, 4, repo=str(tmp_path / "other"))
    assert _notice(repo) == []


def test_頼んでいることと_受け付けで待つことを要約の前に書く(repo) -> None:
    _keep(repo, 1, asks_for="approval", question="移行の計画を承認するか")
    _keep(repo, 2, asks_for="choice", question="あ" * 101)
    _keep(repo, 3, **REQUEST, intake={"state": files.HELD, "issue": 7, "gate": False})
    assert _notice(repo)[2:] == [
        "- 00000001 承認: 移行の計画を承認するか",
        f"- 00000002 選択: {'あ' * 99}…",
        "- 00000003 作業（受け付けで捌くのを待つ）: ログインできること",
    ]


@pytest.mark.parametrize(("count", "over"), [(10, 0), (11, 1)])
def test_十件までを出した順に並べ_超えた分は件数と_list_を書く(repo, count, over) -> None:
    shorts = [_keep(repo, number) for number in range(1, count + 1)]
    head, _, *rows = _notice(repo)
    assert f"{count} 件" in head
    assert [row.split()[1] for row in rows[:10]] == shorts[:10]
    assert len(rows) == 10 + over
    assert all(f"ほか {over} 件" in row and "`ndf ask list`" in row for row in rows[10:])


@pytest.mark.parametrize(("name", "value"), [("NDF_AI_CHILD", "1"), ("NDF_RELAY_ROLE", "worker")])
def test_NDF_が起動した_AI_には出ない(repo, monkeypatch, name, value) -> None:
    _keep(repo)
    monkeypatch.setenv(name, value)
    assert _notice(repo) == []


def test_子どもの会話には学ぶ問いを除いた件数だけが出る(repo, monkeypatch) -> None:
    _keep(repo, 1)
    _keep(repo, 2, audience="guardian")
    _keep(repo, 3, source=files.LEARN)
    monkeypatch.setenv("NDF_KIDS_STAGE", "g4")
    assert _notice(repo) == ["【ndf-ask】回答を待っている質問 2 件。"]


def test_設定を読めなければ_子どもの会話と同じく件数だけが出る(repo) -> None:
    _keep(repo)
    (repo / ".ndf").mkdir(exist_ok=True)
    (repo / ".ndf" / "settings.json").write_text("{", encoding="utf-8")
    assert _notice(repo) == ["【ndf-ask】回答を待っている質問 1 件。"]


def test_worktree_の会話にも_メインディレクトリの質問が出る(repo, tmp_path) -> None:
    short = _keep(repo)
    admin = repo / ".git" / "worktrees" / "w"
    admin.mkdir(parents=True)
    (admin / "commondir").write_text("../..\n", encoding="utf-8")
    tree = tmp_path / "w"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
    assert _notice(tree)[2].startswith(f"- {short} ")


def test_7709_入れ替わった会話の始めに知らされた_ID_で_後から届いた回答を受け取れる(repo, monkeypatch, capsys) -> None:
    _keep(repo)  # 前の会話 s-before が出し、待つ `ndf ask wait` は会話と一緒に消えた
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-after")
    ident = _notice(repo)[2].split()[1]
    monkeypatch.chdir(repo)
    assert cli.main(["answer", ident, "--option", "足す"]) == 0
    capsys.readouterr()
    assert cli.main(["wait", ident]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (got["metrics"]["delivered"], got["items"][0]["answer"]["option"]) == (True, "足す")
