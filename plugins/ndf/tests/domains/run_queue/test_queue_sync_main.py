"""`ndf supervisor` の周の始めのメインディレクトリの早送り（#6619）: ベースブランチにいて早送りできるときだけ早送りし、マージの後の設定を
読む。未コミットの変更が塞ぐとき・別のブランチにいるときは、メインディレクトリを変えず、周を止めない。git は本物を使う。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import strategy_fixture
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import events, plan, shape, wait
from ndf.domains.queue import world as world_mod
from ndf.domains.run import record

from .test_queue_cli import _last, repo  # noqa: F401 （fixture）
from .test_queue_plan import MAIN, Fake, answer

# コミットの書き手（テストの機械の git の設定に依らない）
IDENT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
SETTINGS = Path(".ndf") / "settings.json"
SESSION = {"about": "試し用のセッション", "reach": "ndf verify session", "parallel": 1}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _write_settings(root: Path, environments: dict) -> None:
    (root / SETTINGS).write_text(json.dumps({"version": 1, "verify": {"environments": environments}}), encoding="utf-8")


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    """メインディレクトリ（ベースブランチ develop）と、環境の設定を足すコミットを develop へ push した別の clone。"""
    origin, main, writer = tmp_path / "origin.git", tmp_path / "main", tmp_path / "writer"
    _git(tmp_path, "init", "-q", "--bare", "-b", "develop", str(origin))
    _git(tmp_path, "init", "-q", "-b", "develop", str(main))
    strategy_fixture.write(main, "web-develop")
    _write_settings(main, {})
    (main / ".gitignore").write_text(".ndf/var/\n", encoding="utf-8")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "init")
    _git(main, "remote", "add", "origin", str(origin))
    _git(main, "push", "-q", "-u", "origin", "develop")
    _git(tmp_path, "clone", "-q", "-b", "develop", str(origin), str(writer))
    _write_settings(writer, {"trial-session": SESSION})
    _git(writer, "commit", "-q", "-am", "環境を足す")
    _git(writer, "push", "-q", "origin", "develop")
    return main, writer


def test_ベースブランチにいて早送りできれば_supervisor_の周はマージの後の環境の設定を読む(repos: tuple[Path, Path]) -> None:
    main, writer = repos
    world = world_mod.World(1)
    assert world.verify_settings(str(main))[1] == {}
    world.sync_main(str(main))
    assert _git(main, "rev-parse", "HEAD") == _git(writer, "rev-parse", "HEAD")
    assert world.verify_settings(str(main))[1] == {"trial-session": SESSION}


def test_未コミットの変更が早送りを塞げば_メインディレクトリを変えず周を止めない(
    repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    main, _writer = repos
    before = _git(main, "rev-parse", "HEAD")
    _write_settings(main, {"local": SESSION})  # 手元で書きかけの設定
    world = world_mod.World(1)
    world.sync_main(str(main))  # 例外を出さない
    assert _git(main, "rev-parse", "HEAD") == before
    assert json.loads((main / SETTINGS).read_text(encoding="utf-8"))["verify"]["environments"] == {"local": SESSION}
    assert "未コミットの変更" in capsys.readouterr().err
    world.sync_main(str(main))
    assert capsys.readouterr().err == ""  # 同じ理由は周ごとに繰り返さない


def test_別のブランチにいれば_メインディレクトリを変えず周を止めない(repos: tuple[Path, Path]) -> None:
    main, _writer = repos
    _git(main, "checkout", "-q", "-b", "topic")
    before = _git(main, "rev-parse", "HEAD")
    world_mod.World(1).sync_main(str(main))
    assert _git(main, "rev-parse", "--abbrev-ref", "HEAD") == "topic" and _git(main, "rev-parse", "HEAD") == before


def test_ブランチ戦略の設定を読めなくても周を止めない(repos: tuple[Path, Path]) -> None:
    main, _writer = repos
    (main / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    before = _git(main, "rev-parse", "HEAD")
    world_mod.World(1).sync_main(str(main))
    assert _git(main, "rev-parse", "HEAD") == before


IGNORE = Path(".ndf") / ".gitignore"
HELD = {"reason": "未コミットの変更がマージを塞いだ", "behind": 142, "files": [".ndf/.gitignore"]}
OURS = "worktree.local.json\nsettings.local.json\n"


def _publish_ignore(repos: tuple[Path, Path], before: str | None) -> None:
    """`.ndf/.gitignore` を `before` の中身（None なら無い）で両方に置いてから、別の clone が 1 行変えて push する。"""
    main, writer = repos
    if before is not None:
        (writer / IGNORE).write_text(before, encoding="utf-8")
        _git(writer, "add", "-A")
        _git(writer, "commit", "-q", "-m", "無視の行を置く")
        _git(writer, "push", "-q", "origin", "develop")
        _git(main, "pull", "-q", "--ff-only", "origin", "develop")
    (writer / IGNORE).write_text(f"new/\n{before or ''}", encoding="utf-8")
    _git(writer, "add", "-A")
    _git(writer, "commit", "-q", "-m", "無視の行を変える")
    _git(writer, "push", "-q", "origin", "develop")


@pytest.mark.parametrize("before", ["loop/\n", "loop/", None])
def test_前のバージョンが足した無視の行だけが塞げば_無視を保ったまま早送りする(repos: tuple[Path, Path], before: str | None) -> None:
    main, writer = repos
    _publish_ignore(repos, before)
    (main / IGNORE).write_text(f"loop/\n{OURS}" if before else OURS, encoding="utf-8")
    (main / ".ndf" / "settings.local.json").write_text("{}", encoding="utf-8")
    assert world_mod.World(1).sync_main(str(main)) is None
    assert _git(main, "rev-parse", "HEAD") == _git(writer, "rev-parse", "HEAD")
    assert (main / IGNORE).read_bytes() == (writer / IGNORE).read_bytes()
    assert (main / ".ndf" / "settings.local.json").is_file() and _git(main, "status", "--porcelain") == ""


@pytest.mark.parametrize(("now", "staged"), [(f"loop/\nmine/\n{OURS}", False), (OURS, False), (f"loop/\n{OURS}", True)])
def test_人が書いた変更があれば_無視の行を触らず早送りしない(repos: tuple[Path, Path], now: str, staged: bool) -> None:
    main, _writer = repos
    _publish_ignore(repos, "loop/\n")
    head = _git(main, "rev-parse", "HEAD")
    (main / IGNORE).write_text(now, encoding="utf-8")
    if staged:
        _git(main, "add", str(IGNORE))
    behind = world_mod.World(1).sync_main(str(main))
    assert behind is not None and behind["files"] == [".ndf/.gitignore"] and behind["behind"] == 1
    assert (main / IGNORE).read_text(encoding="utf-8") == now and _git(main, "rev-parse", "HEAD") == head


def test_人の変更も一緒に塞いでいれば_無視の行も触らない(repos: tuple[Path, Path]) -> None:
    main, writer = repos
    _publish_ignore(repos, "loop/\n")
    _write_settings(writer, {})
    _git(writer, "commit", "-q", "-am", "設定を変える")
    _git(writer, "push", "-q", "origin", "develop")
    (main / IGNORE).write_text(f"loop/\n{OURS}", encoding="utf-8")
    _write_settings(main, {"local": SESSION})
    behind = world_mod.World(1).sync_main(str(main))
    assert behind is not None and behind["files"] == [".ndf/.gitignore", ".ndf/settings.json"]
    assert (main / IGNORE).read_text(encoding="utf-8") == f"loop/\n{OURS}"


def test_遅れの数は_別のブランチにいても数え_読めない周は前の値を保つ(repos: tuple[Path, Path]) -> None:
    main, _writer = repos
    _git(main, "checkout", "-q", "-b", "topic")
    world = world_mod.World(1)
    behind = world.sync_main(str(main))
    assert behind is not None and "topic" in behind["reason"] and (behind["behind"], behind["files"]) == (1, [])
    (main / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert world.sync_main(str(main), behind) == behind
    _git(main, "checkout", "-q", "--", ".ndf/project.json")
    _git(main, "checkout", "-q", "develop")
    assert world.sync_main(str(main), behind) is None


def test_遅れている間は_状態に理由と数とファイルが出て_待ちが戻る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer()])
    world.main_behind = HELD
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    record.stop_dbos()

    seen = wait.wait_events(folder, 0, lambda: True)
    assert seen.why == wait.EVENT
    [item] = [i for i in wait.wait_result("queue", seen)["items"] if i["result"] == "main_dir_behind"]
    assert item["repo"] == str(repo) and "142 コミット" in item["reason"] and ".ndf/.gitignore" in item["reason"]
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)
    assert queue_cli.main(["--status"]) == 0
    [row] = [i for i in _last(capsys)["items"] if i["kind"] == "main_dir"]
    assert (row["result"], row["reason"], row["behind"], row["files"]) == ("main_dir_behind", HELD["reason"], 142, [".ndf/.gitignore"])
    assert world.notices == []


def test_遅れの知らせは_直るまで繰り返さず_直った後にまた遅れたら出す() -> None:
    state = {**shape.initial(), "repos": {MAIN: shape.new_entry()}}

    def told(behind: dict | None) -> bool:
        """この周に、待ちを終える事象が足されたか。"""
        last = events.last_number(state)
        events.note_main_behind(state, MAIN, behind)
        return any(e["seq"] > last and e["kind"] in events.WAKE for e in events.events_of(state))

    later = {**HELD, "behind": 143, "reason": "別の理由"}
    assert [told(b) for b in (None, HELD, HELD, later, None, HELD)] == [False, True, False, False, False, True]
