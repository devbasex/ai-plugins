from __future__ import annotations

import json
import os

import pytest

from ndf import slot_pool

OWNER = {"pid": os.getpid()}


def test_weights_add_up_to_the_capacity(tmp_path):
    first = slot_pool.take(tmp_path, 1024, 512, OWNER)
    second = slot_pool.take(tmp_path, 1024, 512, OWNER)
    assert first is not None and second is not None and first.index != second.index
    assert slot_pool.take(tmp_path, 1024, 1, OWNER) is None
    assert slot_pool.held_mib(tmp_path) == 1024
    first.release()
    third = slot_pool.take(tmp_path, 1024, 512, OWNER)
    assert third is not None and third.index == first.index
    second.release()
    third.release()
    assert slot_pool.held_mib(tmp_path) == 0


def test_an_empty_pool_takes_a_launch_heavier_than_the_capacity(tmp_path):
    taken = slot_pool.take(tmp_path, 1024, 4096, OWNER)
    assert taken is not None
    assert slot_pool.take(tmp_path, 1024, 1, OWNER) is None
    taken.release()


def test_a_test_does_not_wait_for_clis_but_for_other_tests(tmp_path):
    """CLI A・B が並んでも、テストは CLI の重みで待たない（互いの配下のテストを待ち合わない）。ほかのテストの重みでは待つ。"""
    cli = {**OWNER, "kind": slot_pool.CLI_KIND}
    a = slot_pool.take(tmp_path, 1024, 64, cli)
    b = slot_pool.take(tmp_path, 1024, 64, cli)
    assert a is not None and b is not None
    test = slot_pool.take(tmp_path, 1024, 1024, OWNER, uncounted=(slot_pool.CLI_KIND,))
    assert test is not None
    assert slot_pool.take(tmp_path, 1024, 1024, OWNER, uncounted=(slot_pool.CLI_KIND,)) is None  # テストの重みを持つオーナーでは待つ
    for taken in (test, b, a):
        taken.release()


def test_owner_description_keeps_the_weight(tmp_path):
    taken = slot_pool.take(tmp_path, 1024, 256, OWNER)
    taken.describe({"started_at": 1.0})
    assert json.loads(slot_pool.slot_path(tmp_path, taken.index, ".json").read_text()) == {"started_at": 1.0, "weight_mib": 256}
    taken.release()


def test_weights_come_from_the_limits_ndf_settings():
    assert slot_pool.weight_mib("llm-cli") < slot_pool.weight_mib("test")


def test_write_json_writes_one_line_of_unicode(tmp_path):
    # 現状固定: 日本語を逃がさず 1 行で書き、末尾に改行を 1 つ置く。一時ファイルは残らない
    path = tmp_path / "owner.json"
    slot_pool.write_json(path, {"worktree": "作業"})
    assert path.read_bytes() == '{"worktree": "作業"}\n'.encode()
    assert [p.name for p in tmp_path.iterdir()] == ["owner.json"]


def test_a_failed_replace_keeps_the_old_file_and_raises(tmp_path, monkeypatch):
    # 現状固定: 置き換えに失敗すると例外をそのまま送り、元のファイルは書き換えない
    path = tmp_path / "events.jsonl"
    path.write_text("old\n", encoding="utf-8")

    def refuse(src, dst):
        raise OSError("置き換えられない")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(OSError, match="置き換えられない"):
        slot_pool.replace_text(path, "new\n")
    assert path.read_text(encoding="utf-8") == "old\n"
