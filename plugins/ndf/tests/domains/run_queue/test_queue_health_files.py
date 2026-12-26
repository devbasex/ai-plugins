"""健全さの見張りの見るもののうち、ファイルを数えるもの（#7203）: コードのファイルの衝突と変更の集まり・リポジトリの大きさ・大きい生成物・
役目の終わったファイルの候補。一時の Git のリポジトリと、一時の記録で測る。AI は呼ばない。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ndf.core import places
from ndf.domains.queue import doc_split_world, health, shape, watch_health
from ndf.domains.run import flow, record

from .test_queue_health import MAIN, Watching, _clone, _observe, _set  # noqa: F401 fixture も持ち込む
from .test_queue_health_runs import _no_ai, _row  # noqa: F401 AI を呼んだら落とす fixture も持ち込む

CONFLICTS, CHANGES, SIZE, LARGE, STALE = "code-conflicts", "code-changes", "repo-size", "large-files", "stale-files"
ALL = (CONFLICTS, CHANGES, SIZE, LARGE, STALE)
CODE, DOC, MADE = "app/session.sh", "docs/app/design.md", "app/made.ts"


def _commit(place: Path, files: dict[str, str], days: float = 0) -> None:
    """`files` を書いて、`days` 日前の日時でコミットする。"""
    for name, text in files.items():
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        (place / name).write_text(text, encoding="utf-8")
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    git_sandbox.sh(place, "add", "-A")
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("GIT_COMMITTER_DATE", at)
        git_sandbox.sh(place, "commit", "-qm", "変更", identity=True)


def _clash(place: Path, monkeypatch: pytest.MonkeyPatch, runs: int, *paths: str) -> dict[int, dict[str, Any]]:
    """`paths` が `runs` 件の Issue で衝突した `ndf run` の記録を置く。"""
    rows = [{"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": list(paths)}]
    records = {n: {**flow.first_record(n), "conflicted": rows} for n in range(1, runs + 1)}
    folder = places.resolve("ndf-run", place)
    folder.mkdir(parents=True, exist_ok=True)
    record.archive(folder, records)
    monkeypatch.setattr(record, "_latest_runs", lambda *_args: {})  # DBOS の実行は無い
    return records


# --- コードのファイルの衝突と変更の集まり ------------------------------------------------


def test_多くの_Issue_で衝突したコードのファイルを数え_文書は断片に分ける仕組みだけが起票する(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit(clone, {CODE: "x\n", "app/a.ts": "x\n", DOC: "# 設計\n\n始め。\n\n終わり。\n"})
    records = _clash(clone, monkeypatch, 8, CODE, DOC, "app/gone.py")
    row = _row(clone, CONFLICTS)
    assert row is not None and (row["value"], row["over"]) == (1, True)
    assert row["parts"] == {f"`{CODE}` で衝突した Issue（件）": 8}  # 文書と、先頭に無いファイルは数えない
    assert CODE in row["evidence"][1] and "8 件" in row["evidence"][1] and "1 本" in row["evidence"][1]
    head = git_sandbox.sh(clone, "rev-parse", "HEAD", strip=True)
    assert [t.path for t in doc_split_world.look_docs(clone, "main", head, records).targets] == [DOC]


def test_境に届かないファイルも内訳に残し_コマンドで作り直すファイルは数えない(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = {"version": 1, "workflow": {"regenerate": [{"paths": [MADE], "command": "make"}]}}
    _commit(clone, {CODE: "x\n", MADE: "x\n", ".ndf/project.json": json.dumps(project)})
    _clash(clone, monkeypatch, 7, CODE, MADE)
    row = _row(clone, CONFLICTS)
    assert row is not None and (row["value"], row["over"]) == (0, False)
    assert row["parts"] == {f"`{CODE}` で衝突した Issue（件）": 7}


def test_直近の期間に多くの_PR_が変えたコードのファイルを数える(clone: Path) -> None:
    _set(clone, {CHANGES: {"least": 2, "threshold": 0}})
    _commit(clone, {"app/old.py": "1\n"}, days=30)
    for n in range(2):
        _commit(clone, {CODE: f"{n}\n", DOC: f"{n}\n"})
    row = _row(clone, CHANGES)
    assert row is not None and (row["value"], row["over"]) == (1, True)
    assert row["parts"] == {f"`{CODE}` を変えた PR（本）": 2}


# --- 大きさ -------------------------------------------------------------------


def test_リポジトリの大きさを_ディレクトリごとの内訳と一緒に測る(clone: Path) -> None:
    _commit(clone, {"app/a.txt": "x" * 2 * 1024 * 1024, "docs/b.txt": "x" * 1024 * 1024})
    row = _row(clone, SIZE)
    assert row is not None and row["value"] == pytest.approx(3, abs=0.01) and not row["over"]
    assert row["parts"]["`app/` の大きさ（MB）"] == 2 and row["parts"]["`docs/` の大きさ（MB）"] == 1


def test_境の大きさ以上のファイルを_名前と大きさを添えて数える(clone: Path) -> None:
    _set(clone, {LARGE: {"threshold": 0}})
    _commit(clone, {"out/api.json": "x" * 1024 * 1024, "out/small.json": "x" * (1024 * 1024 - 1)})
    row = _row(clone, LARGE)
    assert row is not None and (row["value"], row["over"], row["evidence"]) == (1, True, ["`out/api.json`: 1.0 MB"])


def test_根拠に並べる名前は上限までで_残りは数を出す() -> None:
    lines = health.named_lines([str(n) for n in range(health.NAMED + 3)])
    assert len(lines) == health.NAMED + 1 and "3" in lines[-1]


# --- 役目の終わったファイル ----------------------------------------------------------


def test_長く変わらず名前がどこにも出てこないファイルだけを候補に数える(clone: Path) -> None:
    unused = {"mock/login-v1.html": "x", "tests/test_a.py": "x", ".github/form.yml": "x", "LICENSE": "x"}
    _commit(clone, {**unused, "mock/used.html": "x"}, days=100)
    _commit(clone, {"docs/index.md": "画面はused.htmlを見る\n", "mock/new.html": "x"})
    row = _row(clone, STALE)
    assert row is not None and row["value"] == 1 and row["evidence"][1:] == ["`mock/login-v1.html`"]
    _set(clone, {STALE: {"least": 200}})
    row = _row(clone, STALE)
    assert row is not None and row["value"] == 0


# --- 設定・起票 -----------------------------------------------------------------


@pytest.mark.parametrize("name", ALL)
def test_しきい値と境の値は見るものごとに設定で決められる(name: str) -> None:
    asked = health.asked_of(Path("/r"), health.health_items()[name], {"target": 3, "threshold": 9, "least": 7})
    assert asked is not None and (asked.target, asked.threshold, asked.least) == (3, 9, 7)


def _measured(name: str, value: float) -> dict[str, Any]:
    base = {
        "id": name,
        "item": name,
        "label": None,
        "bounds": [1, 5],
        "evidence": [f"`{CODE}`: {value} 件"],
        "broken": None,
        "fixed": None,
        "error": None,
    }
    return {**base, "value": value, "over": value > 5, "parts": {f"`{CODE}`": value}}


@pytest.mark.parametrize("name", ALL)
def test_超えたらファイルの名前と数値を添えて_1_件だけ起票し_開いていれば数値を足す(name: str) -> None:
    world, entry = Watching(_measured(name, 4)), shape.new_entry()
    _observe(world, entry)
    world.row = _measured(name, 8)
    assert len(_observe(world, entry)) == 1
    title, body, labels = world.filed[0]
    assert title == f"{watch_health.TITLE_HEAD}{health.health_items()[name].title}" and labels == []
    assert f"`{CODE}`: 8.0（前の値 4.0）" in body
    world.row = _measured(name, 9)
    assert _observe(world, entry) == [] and len(world.filed) == 1
    assert f"`{CODE}`: 9.0（前の値 8.0）" in world.comments[0][1]


def test_期間を数えるものは_直す前の分が期間から出てから_良くなったかを決める() -> None:
    world, entry = Watching(_measured(CONFLICTS, 8)), shape.new_entry()
    _observe(world, entry)
    world.closed.add(901)
    _observe(world, entry)
    _observe(world, entry)
    assert world.comments == [] and len(world.filed) == 1  # 閉じた直後は、直す前の衝突がまだ期間に入っている
    entry[health.KEY]["items"][CONFLICTS]["closed"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    world.row = _measured(CONFLICTS, 1)
    _observe(world, entry)
    assert "良くなった" in world.comments[0][1]
