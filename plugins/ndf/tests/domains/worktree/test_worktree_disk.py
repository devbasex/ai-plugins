"""worktree の作成の前のディスクの空きの確認と、作成の後の依存物の共有（#5008）を、一時の git のリポジトリで確かめる。"""

from __future__ import annotations

import json
from collections import namedtuple
from pathlib import Path

import pytest

from ndf import cli as ndf_cli
from ndf.contracts import result
from ndf.core import disk_space, uv_share
from ndf.domains.worktree import create

GIB = 2**30
Usage = namedtuple("Usage", "total used free")


def _free(monkeypatch, free_gib: float) -> None:
    monkeypatch.setattr(disk_space, "disk_usage", lambda path: Usage(290 * GIB, 0, int(free_gib * GIB)))


def _floor(main: Path, body: object) -> None:
    path = main / ".ndf" / "worktree.json"
    current = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"version": 1}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**current, "disk": body}), encoding="utf-8")


def test_create_stops_without_making_anything_when_the_disk_is_low(main_repo: Path, monkeypatch) -> None:
    """空きが下限を下回れば worktree を作らずに `infra_wait` で止まり、空き・下限・ディレクトリを返す（受け入れ条件 10）。"""
    _free(monkeypatch, 4.2)
    with pytest.raises(create.CreateError) as caught:
        create.create(main_repo, "feat/low")
    assert caught.value.kind == "infra_wait"
    assert "4.2 GiB" in str(caught.value) and "下限 20.0 GiB" in str(caught.value)
    assert caught.value.items[0]["result"] == "low" and caught.value.items[0]["name"] == str(main_repo / ".worktrees" / "feat")
    assert not (main_repo / ".worktrees" / "feat" / "low").exists()


def test_create_proceeds_after_the_disk_recovers(main_repo: Path, monkeypatch) -> None:
    """止めた後に空きが戻れば、同じ操作で作れる（受け入れ条件 13・14）。結果に確かめた空きと共有の結果が載る。"""
    _free(monkeypatch, 1)
    with pytest.raises(create.CreateError):
        create.create(main_repo, "feat/again")
    _free(monkeypatch, 100)
    got = create.create(main_repo, "feat/again")
    assert got.path.is_dir() and got.warnings == []
    assert [d["result"] for d in got.disks] == ["ok"]
    assert got.shared is not None and got.shared["result"] == uv_share.SKIPPED


def test_create_stops_on_an_invalid_floor(main_repo: Path) -> None:
    """下限の設定が正しくなければ既定の値で進めずに `invalid` で止まる（受け入れ条件 17）。"""
    _floor(main_repo, {"free_floor_gib": -1})
    with pytest.raises(create.CreateError) as caught:
        create.create(main_repo, "feat/bad")
    assert caught.value.kind == "invalid" and "free_floor_gib" in str(caught.value)


def test_create_warns_but_succeeds_when_sharing_fails(main_repo: Path, monkeypatch) -> None:
    """依存物の共有の失敗は警告にして作成を成功で返す。"""
    failed = uv_share.Shared(Path("x"), uv_share.FAILED, "uv sync が 1 で終わった")
    monkeypatch.setattr(uv_share, "sync_venv", lambda target: failed)
    got = create.create(main_repo, "feat/share")
    assert got.path.is_dir() and got.shared == failed.item() and got.warnings == [failed.warning()]


def test_cli_result_carries_the_disk_items(main_repo: Path, monkeypatch, capsys, last_result) -> None:
    """止めた結果と成功の結果が、結果のスキーマに合い `kind: disk`・`kind: uv_share` を載せる。"""
    _free(monkeypatch, 1)
    code = ndf_cli.main(["worktree", "--cwd", str(main_repo), "create", "feat/cli"])
    out = last_result(capsys.readouterr().out)
    assert result.errors(out) == [] and code != 0
    assert out["cause"]["kind"] == "infra_wait" and out["items"][0]["kind"] == "disk"
    _free(monkeypatch, 100)
    code = ndf_cli.main(["worktree", "--cwd", str(main_repo), "create", "feat/cli"])
    out = last_result(capsys.readouterr().out)
    assert result.errors(out) == [] and code == 0
    assert [i.get("kind") for i in out["items"]] == [None, "disk", "uv_share"]
