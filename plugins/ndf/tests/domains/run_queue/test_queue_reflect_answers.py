"""計画が動いていないときの、検証リクエストの回答の反映（#7247）: `ndf ask answer` から Issue が変わるまでと、受け入れテストの一覧から外す行。
Issue の管理先は偽物に差し替え、子プロセスの代わりに同じ引数で `ndf supervisor` を呼ぶ。"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf import contracts, slot_pool
from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import files, reflect, shape
from ndf.domains.queue import acceptance, observe, reflect_answers, runner, start_waits, verifications
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import shape as plan_shape

from .test_queue_verifications import BODY, Issues, World

NAME, ROW = "o/x", "本物の SSO で AWS にログインできることを確かめる"
SCOPE = {"kind": "label", "name": "今期"}


class Outside(World):
    """計画の外の口のうち、反映が使うもの。"""

    def __init__(self, issues: Issues) -> None:
        super().__init__(issues)
        self.scoped: list[int] = []

    def is_sub_repository(self, main: str) -> bool:
        return False

    def scope(self, main: str) -> dict[str, str]:
        return SCOPE

    def put_in_scope(self, main: str, number: int, scope: dict[str, str]) -> None:
        self.scoped.append(number)


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    for name in ("CLAUDECODE", "SLACK_BOT_TOKEN", "NDF_ASK_SCREEN"):
        monkeypatch.delenv(name, raising=False)
    return repo


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Outside:
    """子プロセスの代わりに、同じ引数で `ndf supervisor` をこのプロセスで呼ぶ。"""
    found = Outside(Issues())
    monkeypatch.setattr(reflect_answers, "World", lambda _concurrency: found)

    def run(argv: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = queue_cli.main(argv[argv.index("supervisor") + 1 :])
        return subprocess.CompletedProcess(argv, code, out.getvalue())

    # `subprocess` はほかのモジュールと同じ実体なので、`reflect` が見る名前だけを差し替える
    streams = {name: getattr(subprocess, name) for name in ("DEVNULL", "PIPE", "TimeoutExpired")}
    monkeypatch.setattr(reflect, "subprocess", SimpleNamespace(run=run, **streams))
    return found


def _wait() -> dict[str, Any]:
    """Issue 123 の条件待ち（本文は `BODY`）。"""
    (wait,) = start_waits.refreshed_waits([{"number": 123, "updated_at": "t", "body": BODY}], [])
    return wait


def _entry(read_at: str = "2026-01-01T00:00:00+00:00") -> dict[str, Any]:
    """Issue 123 の受け入れテストを `read_at` に読んだ計画の項目。"""
    kept = {"built": [123], "unarrived": {}, "read_at": read_at}
    return {**plan_shape.new_entry(), "name": NAME, plan_shape.WAITS: [_wait()], plan_shape.ACCEPTANCE: kept}


def _row_id(main: Path) -> str:
    (row,) = acceptance.tests_of(str(main), _entry())
    return str(row["id"])


def _listed(main: Path, entry: Optional[dict[str, Any]] = None) -> list[str]:
    return [r["text"] for r in acceptance.listed_tests(str(main), entry or _entry())]


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    capsys.readouterr()
    ask_cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _open(capsys: pytest.CaptureFixture[str], **changed: Any) -> str:
    given = {
        "kind": "verification",
        "premise": "新しい画面の話",
        "title": "AWS にログインできること",
        "target": {"ref": "#123", "title": "AWS", "version": "0.14.0"},
        "problem": "まだ誰も確かめていない",
        "to_decide": "ログインできるか。済むと閉じられる",
        "why_you": "本人だけがログインできる",
        "cost": "無し",
        "preparation": "無し",
        "steps": [{"open": "会話", "do": "ログインしてと送る", "expect": "アカウント名が出る"}],
        "rollback": "不要",
        "condition": ROW,
        **changed,
    }
    Path("v.json").write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    opened = _run(capsys, "open", "--language", "ja", "--file", "v.json")
    assert opened["status"] == "ok", opened
    return str(opened["items"][0]["id"])


# --- 行の ID ---


def test_行の_ID_を付けたリクエストは_ID_と一緒に読め_待つ間だけ行が一覧から外れる(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    (listed,) = _run(capsys, "list")["items"]
    assert listed["request"]["acceptance_test_id"] == _row_id(main)
    assert contracts.schema_errors(listed, shape.SCHEMA) == []
    assert _listed(main) == []
    _run(capsys, "retract", ident, "--reason", "出し直す")
    assert _listed(main) == [ROW]


def test_行の_ID_の無いリクエストは_行を一覧に残す(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _open(capsys)
    assert _listed(main) == [ROW]


def test_行の_ID_の形でない値は断る(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(AssertionError, match="acceptance_test_id"):
        _open(capsys, acceptance_test_id="#123")


def test_行の_ID_のあるリクエストは_オーガナイザーがいても受け付けに回らず_AI_の回答は断られて待ちのまま残る(
    main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, world: Outside
) -> None:
    monkeypatch.setenv("NDF_ASK_SCREEN", "nd-factory")
    monkeypatch.setenv("CLAUDECODE", "1")
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    assert _run(capsys, "list", "--intake")["items"] == []
    assert _run(capsys, "answer", ident, "--option", "期待どおり")["cause"]["kind"] == "refused"
    assert [(q["id"], q["state"]) for q in _run(capsys, "list")["items"]] == [(ident, "waiting")]
    assert world.issues.bodies[123] == BODY


# --- 計画が動いていないときの反映 ---


def test_計画が動いていなくても_OK_で行にチェックが付き_残りが無ければ_Issue_が閉じて一覧から外れる(
    main: Path, capsys: pytest.CaptureFixture[str], world: Outside
) -> None:
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    answered = _run(capsys, "answer", ident, "--option", "期待どおり", "--by", "大浜")
    assert (answered["items"][0]["issue"]["checked"], answered["items"][0]["issue"]["closed"]) == (True, True)
    assert "- [x] human: 本物の SSO" in world.issues.bodies[123] and world.issues.closed == [123]
    assert _listed(main) == []  # 計画がまだ本文を読み直していない


def test_代えた環境は_Issue_の結果に残る(main: Path, capsys: pytest.CaptureFixture[str], world: Outside) -> None:
    said = "スマートフォンの実機の代わりに、macOS の Chrome で確認した"
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    answered = _run(capsys, "answer", ident, "--option", "期待どおり", "--substitution", said)["items"][0]
    assert answered["answer"]["substitution"] == said and contracts.schema_errors(answered, shape.SCHEMA) == []
    assert world.issues.bodies[123].rstrip().endswith(said)


def test_だめで不具合が起票されて範囲に入り_計画が読み直すまで行が外れる(
    main: Path, capsys: pytest.CaptureFixture[str], world: Outside
) -> None:
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    _run(capsys, "answer", ident, "--option", "期待と違う", "--step", "1", "--note", "エラー")
    assert (len(world.issues.filed), world.scoped, _listed(main)) == (1, [900], [])
    # 読み直した後は、本文のマーカーが指す不具合が閉じたかで決まる
    (wait,) = start_waits.refreshed_waits([{"number": 123, "updated_at": "u", "body": world.issues.bodies[123]}], [])
    read = {**_entry(files.now()), plan_shape.WAITS: [wait]}
    for closed, rows in ((False, []), (True, [ROW])):
        start_waits.mark_reads([wait], {(None, 900): closed}, {}, "t")
        assert _listed(main, read) == rows


def test_後でと回答した行は一覧へ戻る(main: Path, capsys: pytest.CaptureFixture[str], world: Outside) -> None:
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    _run(capsys, "answer", ident, "--option", "できない", "--later")
    assert _listed(main) == [ROW]


def test_同じ回答が_2_回届いても_起票も結果の行も_1_つだけ(main: Path, capsys: pytest.CaptureFixture[str], world: Outside) -> None:
    ident = _open(capsys, acceptance_test_id=_row_id(main))
    said = ("answer", ident, "--option", "期待と違う", "--step", "1", "--note", "エラー")
    assert [_run(capsys, *said)["metrics"]["applied"] for _ in range(2)] == [True, False]
    observe.apply_verifications(world, str(main), plan_shape.new_entry())  # type: ignore[arg-type]
    assert world.issues.bodies[123].count("- 期待と違う:") == 1 and world.scoped == [900]


def test_ほかのプロセスが同じ回答を反映している間は_反映しない(main: Path, capsys: pytest.CaptureFixture[str], world: Outside) -> None:
    folder, ident = places.prepare("ndf-ask", main), _open(capsys)
    held = slot_pool.try_lock(files.question_file(folder, files.APPLYING, ident))
    assert held is not None
    _run(capsys, "answer", ident, "--option", "期待どおり")
    assert world.issues.bodies[123] == BODY and len(verifications.unapplied(str(main))) == 1
    held.release()


def test_Issue_を変えられなくても回答は残り_同じ回答をもう一度渡すとやり直す(
    main: Path, capsys: pytest.CaptureFixture[str], world: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    ident = _open(capsys)
    with monkeypatch.context() as broken:
        broken.setattr(world.issues, "put_in_body", lambda *_: (_ for _ in ()).throw(OSError("届かない")))
        first = _run(capsys, "answer", ident, "--option", "期待どおり")
    assert (first["status"], first["items"][0]["state"], first["items"][0]["issue"]) == ("ok", "answered", None)
    again = _run(capsys, "answer", ident, "--option", "期待どおり")
    assert again["items"][0]["issue"]["closed"] is True


def test_計画が動いていれば_計画の次のサイクルに任せる(
    main: Path, capsys: pytest.CaptureFixture[str], world: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: _entry())
    monkeypatch.setattr(runner, "live_runner", lambda _folder: {"pid": 1})
    answered = _run(capsys, "answer", _open(capsys), "--option", "期待どおり")
    assert (answered["status"], answered["items"][0]["issue"], world.issues.bodies[123]) == ("ok", None, BODY)


def test_計画が渡している運用の_Issue_の回答は_計画が読むまで残す(
    main: Path, capsys: pytest.CaptureFixture[str], world: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    handed = {**_entry(), plan_shape.HANDED: [{"issue": 123}]}
    monkeypatch.setattr(queue_cli, "_planned_entry", lambda _folder, _main: handed)
    _run(capsys, "answer", _open(capsys), "--option", "期待どおり")
    assert [q["request"]["condition"] for q in verifications.unapplied(str(main))] == [ROW]
