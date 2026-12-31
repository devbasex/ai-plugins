"""ACL の判定の表（acl_seen）への出し入れの振る舞い（I-005: `_file_acl_free` と `_acl_free` の共通化の前に固定する）。"""

from __future__ import annotations

import os

import pytest

from ndf.domains.entry import place as places
from self_support import advance_ctime

ACL = places.ACL_XATTR


@pytest.fixture
def mac(monkeypatch):
    """macOS の経路（listxattr が無い）にして、2 つの `ls` の判定の呼び出しを数える。"""
    monkeypatch.delattr(os, "listxattr", raising=False)
    calls = {"acl": [], "file": []}
    answer = {"acl": True, "file": True}
    monkeypatch.setattr(places, "mac_acl_free", lambda real: calls["acl"].append(real) or answer["acl"])
    monkeypatch.setattr(places, "mac_file_acl_free", lambda path: calls["file"].append(path) or answer["file"])
    return calls, answer


def _rc(tmp_path):
    rc = tmp_path / "ndf.sh"
    rc.write_text("x\n")
    return rc


def test_file_judgment_runs_ls_once_while_the_file_is_unchanged(tmp_path, mac):
    calls, _ = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    assert places._file_acl_free(rc, seen) and places._file_acl_free(rc, seen)
    assert calls["file"] == [str(rc)] and calls["acl"] == []


def test_file_judgment_reruns_when_the_file_ctime_changes(tmp_path, mac, monkeypatch):
    calls, answer = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    assert places._file_acl_free(rc, seen)
    answer["file"] = False
    advance_ctime(monkeypatch, rc)
    assert places._file_acl_free(rc, seen) is False
    assert len(calls["file"]) == 2


def test_file_judgment_ignores_changes_of_the_parent(tmp_path, mac, monkeypatch):
    # ファイル自体だけを見る判定なので、親ディレクトリの ctime が変わっても `ls` を起動し直さない
    calls, _ = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    places._file_acl_free(rc, seen)
    advance_ctime(monkeypatch, tmp_path)
    places._file_acl_free(rc, seen)
    assert len(calls["file"]) == 1


def test_parent_judgment_reruns_when_the_parent_changes(tmp_path, mac, monkeypatch):
    calls, _ = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    places._acl_free(rc, seen)
    places._acl_free(rc, seen)
    assert len(calls["acl"]) == 1
    advance_ctime(monkeypatch, tmp_path)
    places._acl_free(rc, seen)
    assert len(calls["acl"]) == 2 and calls["file"] == []


@pytest.mark.parametrize("got, want", [(True, True), (False, False), (None, False)])
def test_file_judgment_treats_unknown_as_not_free(tmp_path, mac, got, want):
    # `mac_file_acl_free` が確かめられない（None）ときは ACL ありと同じに扱う
    _, answer = mac
    answer["file"] = got
    assert places._file_acl_free(_rc(tmp_path), {}) is want


def test_both_judgments_share_one_table_without_mixing(tmp_path, mac):
    # 同じパスの 2 つの判定を 1 つの表に入れても、互いの結果を使い回さない
    calls, answer = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    answer["acl"] = False
    answer["file"] = True
    assert places._acl_free(rc, seen) is False
    assert places._file_acl_free(rc, seen) is True
    assert places._acl_free(rc, seen) is False and places._file_acl_free(rc, seen) is True
    assert len(calls["acl"]) == 1 and len(calls["file"]) == 1
    assert len(seen) == 2


def test_file_judgment_after_parent_judgment_still_runs_its_own_ls(tmp_path, mac):
    calls, _ = mac
    rc = _rc(tmp_path)
    seen: dict = {}
    places._acl_free(rc, seen)
    places._file_acl_free(rc, seen)
    assert len(calls["acl"]) == 1 and len(calls["file"]) == 1


@pytest.mark.parametrize("judge", ["_acl_free", "_file_acl_free"])
@pytest.mark.parametrize("attrs, want", [([], True), (["user.x"], True), ([ACL], False)])
def test_linux_reads_the_xattr_and_leaves_the_table_empty(tmp_path, monkeypatch, judge, attrs, want):
    monkeypatch.setattr(os, "listxattr", lambda path: list(attrs), raising=False)
    monkeypatch.setattr(places, "mac_acl_free", lambda real: pytest.fail("Linux で ls を起動した"))
    monkeypatch.setattr(places, "mac_file_acl_free", lambda path: pytest.fail("Linux で ls を起動した"))
    seen: dict = {}
    assert getattr(places, judge)(_rc(tmp_path), seen) is want
    assert seen == {}
