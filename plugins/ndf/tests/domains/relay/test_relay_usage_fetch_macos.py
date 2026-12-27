"""中継のアカウントの使用率の取得とトークンの更新のうち、macOS（資格情報を Keychain に置く）の振る舞い（#5138）。

Keychain は偽の項目（`_Item`）で替え、取得の本体は偽の API と一時ディレクトリの登録簿で確かめる（部品は `relay_usage_world`）。
トークンの値はすべて偽の値で、実のアカウントとネットワークを使わない。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from ndf.adapters import keychain
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_registry as reg
from relay_usage_world import (
    ACCESS,
    LATER,
    NEW_ACCESS,
    NEW_REFRESH,
    NOW,
    REFRESH,
    SCOPES,
    WEEK,
    _Api,
    _Clock,
    _fetch,
    _oauth,
    _set_auth,
    _target,
    _usage_world,
    _usage_body,
    _write_json,
)


@pytest.fixture
def world(tmp_path, monkeypatch) -> dict:
    """共有の設定ディレクトリの下の登録簿に、動いていない登録済みアカウント `work2`（世代 g2）を 1 つ置く（`_usage_world`）。"""
    return _usage_world(tmp_path, monkeypatch)


class _Item:
    """macOS の Keychain の項目 1 つの偽。読み書きを数え、`on_read` で読む直前に中身を替えられる。"""

    def __init__(self, body: dict) -> None:
        self.body = body
        self.reads = 0
        self.writes: list[dict] = []
        self.write_kind = "ok"  # "ok" 以外は書き込みの失敗。`stored` が真なら失敗でも中身は替わる
        self.stored = False
        self.on_read = None

    def read(self, config_dir, environ, seconds):
        self.reads += 1
        if self.on_read:
            self.on_read(self)
        return keychain.Result("ok", value=json.dumps(self.body))

    def write(self, config_dir, environ, payload, seconds):
        self.writes.append(json.loads(payload))
        if self.write_kind == "ok" or self.stored:
            self.body = json.loads(payload)
        return keychain.Result(self.write_kind)


@pytest.fixture
def mac_world(world, monkeypatch):
    """`world` の保存先を Keychain の偽の項目へ替える（認証ファイルは読まれないことを確かめるため中身を消す）。"""
    item = _Item({"claudeAiOauth": _oauth(ACCESS, REFRESH, NOW - 10), "mcpOAuth": {"server": {"kept": True}}})
    world["auth"].unlink()
    os.chmod(world["acc"], 0o700)  # NDF が作るアカウントのディレクトリと同じく本人だけが読める
    monkeypatch.setattr(ad.account_files, "keeps_in_keychain", lambda: True)
    monkeypatch.setattr(ad.account_files.keychain, "read", item.read)
    monkeypatch.setattr(ad.account_files.keychain, "write", item.write)
    world["item"] = item
    return world


def _pending(w: dict) -> Path:
    return w["acc"] / reg.PENDING_FILE


def test_5138_macos_refresh_reads_and_writes_only_the_keychain_item(mac_world):
    item = mac_world["item"]
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.gets == [f"Bearer {NEW_ACCESS}"]
    assert item.body["claudeAiOauth"]["accessToken"] == NEW_ACCESS and item.body["mcpOAuth"] == {"server": {"kept": True}}
    assert not mac_world["auth"].exists() and not _pending(mac_world).exists()


def test_5138_macos_refresh_does_not_write_when_the_pair_changed_before_the_write(mac_world):
    item = mac_world["item"]
    other = _oauth("fake-other-access", "fake-other-refresh", NOW - 10)

    def swap(i: _Item) -> None:
        if api.posts and i.reads == after_post + 1:  # POST の後の 2 回目の読み（書く直前の読み直し）で別の更新が書く
            i.body = {**i.body, "claudeAiOauth": other}

    after_post = 0

    def mark() -> None:
        nonlocal after_post
        after_post = item.reads + 1  # 応答を当てる前の最初の読み直しが次の読み。その次が書く直前

    item.on_read = swap
    api = _Api(on_post=mark)
    _fetch(mac_world, api, _Clock())
    assert item.writes == [] and item.body["claudeAiOauth"] == other
    assert not _pending(mac_world).exists()  # 別の更新が書いたので、保留は書かない


def test_5138_macos_refresh_is_skipped_when_the_item_does_not_fit_one_write_line(mac_world):
    item = mac_world["item"]
    item.body["pad"] = "x" * 5000
    api = _Api()
    _fetch(mac_world, api, _Clock())
    assert api.posts == [] and item.writes == []  # 更新の API を呼ばず、更新は claude 自身に任せる


def test_5138_macos_refresh_whose_write_failed_but_landed_is_ok_without_pending(mac_world):
    item = mac_world["item"]
    item.write_kind, item.stored = "timeout", True  # 打ち切りの応答だが、項目は新しい組になっている
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.body["claudeAiOauth"]["refreshToken"] == NEW_REFRESH
    assert not _pending(mac_world).exists()


def test_5138_macos_refresh_whose_write_failed_keeps_the_new_pair_in_pending(mac_world):
    item = mac_world["item"]
    item.write_kind = "failed"
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.body["claudeAiOauth"]["refreshToken"] == REFRESH
    pending = json.loads(_pending(mac_world).read_text(encoding="utf-8"))
    assert pending["generation"] == "g2" and pending["claudeAiOauth"]["refreshToken"] == NEW_REFRESH


def _pad_to_the_edge(w: dict, body: dict) -> None:
    """`body` の書き込みの 1 行がちょうど上限に収まる長さまで `pad` を伸ばす（応答で伸びる分の余地は無い）。"""
    lo, hi = 0, keychain.LINE_LIMIT
    target = ad.account_files.Target(w["store"], "work2", os.environ)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        body["pad"] = "x" * mid
        lo, hi = (mid, hi) if ad.account_files.write_fits(target, body) else (lo, mid - 1)
    body["pad"] = "x" * lo


def test_5138_macos_refresh_is_skipped_when_a_longer_response_would_not_fit(mac_world):
    item = mac_world["item"]
    _pad_to_the_edge(mac_world, item.body)  # 今の中身は収まるが、応答でトークン・スコープが伸びると収まらない
    api = _Api()
    _fetch(mac_world, api, _Clock())
    assert api.posts == [] and item.writes == []


def _put_pending(w: dict, before: dict, oauth: dict, **extra) -> None:
    """`write_pending` と同じ形の保留を置く（`base` は元の組、`before` は元の全体のハッシュ、`seal` は macOS の中身の HMAC）。"""
    af = ad.account_files
    pending = {"generation": "g2", "base": af.pair_hash(before["accessToken"], before["refreshToken"])}
    pending = {**pending, "before": af.oauth_hash(before), "claudeAiOauth": oauth}
    _write_json(_pending(w), {**pending, "seal": af.pending_seal(before, pending), **extra})
    os.chmod(_pending(w), 0o600)  # `write_pending` と同じく本人だけが読み書きできる


def test_5138_macos_pending_that_does_not_fit_is_kept_without_relogin_or_retry(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)  # 項目の資格情報は有効なまま
    long = {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]}
    _put_pending(mac_world, item.body["claudeAiOauth"], long)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.gets == [f"Bearer {ACCESS}"]  # 項目のトークンが使える間は、保留のトークンを送らない
    assert item.writes == [] and not reg.load(mac_world["store"], "work2").needs_relogin
    assert json.loads(_pending(mac_world).read_text(encoding="utf-8"))["claudeAiOauth"] == long  # 保留は残す
    assert item.reads == 1  # 保留の確かめで読んだ資格情報を取得に使い回す
    assert _fetch(mac_world, api, _Clock(), force=True).error is None
    assert item.reads == 2


def test_5138_macos_unwritable_pending_does_not_refresh_the_same_old_pair_again(mac_world):
    item = mac_world["item"]  # 項目は期限切れの元の組のまま
    _put_pending(mac_world, item.body["claudeAiOauth"], {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]})
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.posts == [] and item.writes == [] and _pending(mac_world).exists()
    assert api.gets == [f"Bearer {NEW_ACCESS}"]  # 項目のトークンは期限切れでも、保留の有効なトークンで取る
    assert item.reads == 1  # 更新を見送るために保留を確かめ直さない


def test_5138_macos_unwritable_pending_without_the_usage_scope_falls_back_to_the_item_token(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": ["x" * 5000]})
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.gets == [f"Bearer {ACCESS}"]  # 保留のトークンは使用率のスコープを持たないので、項目のトークンで取る


def test_5138_macos_refresh_is_not_posted_where_other_users_can_read_the_pending(mac_world):
    item = mac_world["item"]
    item.write_kind = "failed"
    os.chmod(mac_world["acc"], 0o755)  # グループとほかの利用者が読める
    api = _Api()
    _fetch(mac_world, api, _Clock())
    assert api.posts == [] and item.writes == []  # 書けなかった応答の保存先が無いので、元のリフレッシュトークンを使い切らない
    assert not _pending(mac_world).exists()


def test_5138_macos_pending_is_not_written_where_the_shared_check_fails(mac_world, monkeypatch):
    from ndf.domains.relay import procinfo

    item = mac_world["item"]
    item.write_kind = "failed"
    checked = iter([True, False])  # POST の前は通り、保留を書く直前に ACL などが見つかる
    monkeypatch.setattr(procinfo, "owner_only", lambda fd: next(checked))
    assert _fetch(mac_world, _Api(), _Clock()).error == "unsaved"
    assert not _pending(mac_world).exists()


def test_5138_macos_pending_that_fits_is_not_applied_from_a_readable_dir(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    os.chmod(mac_world["acc"], 0o755)  # 他人が保留を書き換えうる
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists()  # 当てずに残す
    assert api.gets == [f"Bearer {ACCESS}"] and api.posts == []  # 今の項目のトークンで取り、同じ元の組で更新しない


def test_5138_macos_unwritable_pending_in_a_readable_dir_is_not_used_for_the_get(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]})
    os.chmod(mac_world["acc"], 0o755)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_token_is_sent_once_after_the_item_token_is_rejected(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]})
    api = _Api(usage=[(401, {}), (200, _usage_body())])
    assert _fetch(mac_world, api, _Clock()).error is None
    assert api.gets == [f"Bearer {ACCESS}", f"Bearer {NEW_ACCESS}"]  # 期限の前に拒まれた項目のトークンの後に、保留のトークンで取る
    assert api.posts == [] and _pending(mac_world).exists()


def test_a_rejected_pending_token_is_not_sent_again(mac_world):
    """現状固定（#7436）。項目のトークンが期限切れで保留のトークンを先に送ったときは、拒まれても同じトークンを送り直さない。"""
    _put_pending(
        mac_world, mac_world["item"].body["claudeAiOauth"], {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]}
    )
    api = _Api(usage=[(401, {}), (200, _usage_body())])
    _fetch(mac_world, api, _Clock())
    assert api.gets == [f"Bearer {NEW_ACCESS}"] and api.posts == []


def test_5138_macos_refresh_kept_in_pending_sends_the_new_token_after_the_item_token_is_rejected(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, NOW + 1)  # 期限間近だが、まだ期限内
    item.write_kind = "failed"
    api = _Api(usage=[(401, {}), (200, _usage_body())])
    assert _fetch(mac_world, api, _Clock()).error is None
    assert len(api.posts) == 1 and api.gets == [f"Bearer {ACCESS}", f"Bearer {NEW_ACCESS}"]


def test_5138_macos_seal_of_long_tokens_cannot_be_forged_from_the_base(mac_world):
    import hashlib
    import hmac

    af = ad.account_files
    item = mac_world["item"]
    long_old = _oauth("fake-access-" + "a" * 80, "fake-refresh-" + "r" * 80, LATER)  # 組が 64 バイトを超える
    item.body["claudeAiOauth"] = long_old
    _put_pending(mac_world, long_old, _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    body = json.loads(_pending(mac_world).read_text(encoding="utf-8"))
    body["claudeAiOauth"]["refreshToken"] = "fake-other-refresh"  # 権限が緩い間に別の利用者が書き換え、
    body["seal"] = hmac.new(bytes.fromhex(body["base"]), af.seal_body(body), hashlib.sha256).hexdigest()  # `base` をキーに作り直した
    _write_json(_pending(mac_world), body)
    os.chmod(_pending(mac_world), 0o600)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {long_old['accessToken']}"]


def test_5138_macos_pending_whose_before_was_removed_is_not_applied(mac_world):
    item = mac_world["item"]
    old = _oauth(ACCESS, REFRESH, NOW - 10)
    item.body["claudeAiOauth"] = {**old, "scopes": [*SCOPES, "user:later"]}  # 保留の後に本人がスコープを更新した
    _put_pending(mac_world, old, _oauth(ACCESS, REFRESH, LATER))
    body = json.loads(_pending(mac_world).read_text(encoding="utf-8"))
    del body["before"]  # 消すと旧版の保留の判定へ進み、古いスコープで当てうる
    _write_json(_pending(mac_world), body)
    os.chmod(_pending(mac_world), 0o600)
    _fetch(mac_world, _Api(), _Clock())
    assert item.writes == [] and _pending(mac_world).exists()


@pytest.mark.parametrize("seal", ["ß" * 64, 12, "z" * 64])
def test_5138_macos_pending_with_a_malformed_seal_does_not_stop_the_fetch(mac_world, seal):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER), seal=seal)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_that_an_acl_denies_reading_does_not_stop_the_fetch(mac_world, monkeypatch):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    real_open = os.open

    def denied(path, flags, mode=0o777, *, dir_fd=None):
        if path == reg.PENDING_FILE and dir_fd is not None:
            raise PermissionError(13, "denied by ACL")  # オーナーもモードも合うが、拡張 ACL が読むことを拒む
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(ad.account_files.os, "open", denied)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_with_strings_that_utf8_cannot_hold_does_not_stop_the_fetch(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    text = _pending(mac_world).read_text(encoding="utf-8").replace(NEW_REFRESH, "\\ud800")  # 対になっていないサロゲート
    _pending(mac_world).write_text(text, encoding="utf-8")
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).read_text(encoding="utf-8") == text and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_refresh_kept_in_pending_sends_the_item_token_while_it_is_usable(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, NOW + 1)  # 期限間近だが、まだ期限内
    item.write_kind = "failed"
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert len(api.posts) == 1 and api.gets == [f"Bearer {ACCESS}"]  # 保留に残した新しいトークンは送らない
    assert json.loads(_pending(mac_world).read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"] == NEW_ACCESS


def test_5138_macos_tampered_pending_is_not_applied_after_the_permissions_are_tightened(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    body = json.loads(_pending(mac_world).read_text(encoding="utf-8"))
    body["claudeAiOauth"]["refreshToken"] = "fake-other-refresh"  # 権限が緩い間に別の利用者が書き換えた
    _write_json(_pending(mac_world), body)
    os.chmod(_pending(mac_world), 0o600)  # 起動の前の用意が権限を締め直した
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_of_another_owner_does_not_stop_the_fetch(mac_world, monkeypatch):
    from ndf.domains.relay import procinfo

    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    monkeypatch.setattr(procinfo, "owner_only", lambda fd: True)  # 設定ディレクトリは本人だけの場所
    other = os.getuid() + 1
    monkeypatch.setattr(ad.account_files.os, "getuid", lambda: other)  # 保留はバックアップから別のオーナーのまま戻った
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_untrusted_pending_at_launch_does_not_read_the_item(mac_world):
    item = mac_world["item"]
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    os.chmod(mac_world["acc"], 0o755)
    local = ad.check_local(mac_world["store"], mac_world["acc"], mac_world["shared"] / ".claude.json")
    assert ad.apply_pending("g2", local, _target(mac_world)) == "untrusted"
    assert item.reads == 0 and _pending(mac_world).exists()  # 起動の前の用意は項目を読み直すので、ここでは読まない


def test_5138_macos_pending_in_an_untrusted_dir_is_not_read_or_removed(mac_world):
    _pending(mac_world).write_text("{broken", encoding="utf-8")  # 壊れた保留でも、保存先を信じられなければ消さない
    os.chmod(mac_world["acc"], 0o755)
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert _pending(mac_world).read_text(encoding="utf-8") == "{broken" and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_file_that_others_could_change_is_not_used(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    _put_pending(mac_world, item.body["claudeAiOauth"], _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    os.chmod(_pending(mac_world), 0o666)  # ディレクトリは本人だけでも、ファイルはほかの利用者が書き換えうる
    api = _Api()
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.writes == [] and _pending(mac_world).exists() and api.gets == [f"Bearer {ACCESS}"]


def test_5138_macos_pending_with_the_same_access_token_is_not_retried_after_401(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    same = {**_oauth(ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "x" * 5000]}  # リフレッシュトークンだけが変わった
    _put_pending(mac_world, item.body["claudeAiOauth"], same)
    api = _Api(usage=[(401, {})])
    _fetch(mac_world, api, _Clock())
    assert api.gets == [f"Bearer {ACCESS}"]  # 同じ認証ヘッダーで実行し直さない


def test_5138_a_previous_version_pending_with_other_changes_is_kept_without_rolling_back(world):
    current = _oauth(ACCESS, REFRESH, LATER)
    _set_auth(world, current)
    shorter = {**_oauth(ACCESS, REFRESH, NOW + 200), "scopes": [*SCOPES, "user:extra"], "refreshTokenExpiresAt": int(WEEK * 1000)}
    base = ad.account_files.pair_hash(ACCESS, REFRESH)  # 旧版の保留。期限は短いが、スコープなどが変わっている
    _write_json(world["acc"] / reg.PENDING_FILE, {"generation": "g2", "base": base, "claudeAiOauth": shorter})
    assert _fetch(world, _Api(), _Clock()).error is None
    assert json.loads(world["auth"].read_text(encoding="utf-8"))["claudeAiOauth"] == current  # 期限を巻き戻さない
    assert json.loads((world["acc"] / reg.PENDING_FILE).read_text(encoding="utf-8"))["claudeAiOauth"] == shorter  # 消さない


def test_5138_a_pending_of_the_previous_version_does_not_roll_back_the_expiry(world):
    current = _oauth(ACCESS, REFRESH, LATER)
    _set_auth(world, current)
    base = ad.account_files.pair_hash(ACCESS, REFRESH)  # 旧版の保留。組は同じで、期限が今より前
    _write_json(world["acc"] / reg.PENDING_FILE, {"generation": "g2", "base": base, "claudeAiOauth": _oauth(ACCESS, REFRESH, NOW + 200)})
    assert _fetch(world, _Api(), _Clock()).error is None
    assert json.loads(world["auth"].read_text(encoding="utf-8"))["claudeAiOauth"] == current
    assert not (world["acc"] / reg.PENDING_FILE).exists()


def test_5138_macos_unwritable_pending_is_applied_once_the_other_fields_shrink(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)
    item.body["mcpOAuth"] = {"server": "x" * 1200}
    pending = {**_oauth(NEW_ACCESS, NEW_REFRESH, LATER), "scopes": [*SCOPES, "y" * 1200]}
    _put_pending(mac_world, item.body["claudeAiOauth"], pending)
    _fetch(mac_world, _Api(), _Clock())
    assert item.writes == [] and _pending(mac_world).exists()  # ほかの欄が長く、1 行に収まらない
    item.body["mcpOAuth"] = {"server": "short"}
    _fetch(mac_world, _Api(), _Clock(), force=True)
    assert item.body["claudeAiOauth"] == pending and not _pending(mac_world).exists()


def test_5138_macos_pending_of_the_same_pair_does_not_overwrite_a_later_expiry(mac_world):
    item = mac_world["item"]
    later = _oauth(ACCESS, REFRESH, LATER)
    item.body["claudeAiOauth"] = later  # 保留を書いた後に、同じ組のまま期限が更新された
    _put_pending(mac_world, _oauth(ACCESS, REFRESH, NOW - 10), _oauth(ACCESS, REFRESH, NOW + 200))
    _fetch(mac_world, _Api(), _Clock())
    assert item.writes == [] and item.body["claudeAiOauth"] == later
    assert not _pending(mac_world).exists()


def test_5138_macos_pending_of_a_new_pair_survives_a_later_expiry_of_the_old_pair(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(ACCESS, REFRESH, LATER)  # 元の組のまま期限だけが後から変わった
    new = _oauth(NEW_ACCESS, NEW_REFRESH, LATER)
    _put_pending(mac_world, _oauth(ACCESS, REFRESH, NOW - 10), new)
    _fetch(mac_world, _Api(), _Clock())
    assert item.body["claudeAiOauth"] == new and not _pending(mac_world).exists()


def test_5138_macos_pending_whose_new_pair_is_already_saved_is_cleaned_up(mac_world):
    item = mac_world["item"]
    item.body["claudeAiOauth"] = _oauth(NEW_ACCESS, NEW_REFRESH, LATER)  # claude か後の更新が新しい組を書いた
    _put_pending(mac_world, _oauth(ACCESS, REFRESH, NOW - 10), _oauth(NEW_ACCESS, NEW_REFRESH, LATER))
    _fetch(mac_world, _Api(), _Clock())
    assert item.writes == [] and not _pending(mac_world).exists() and item.reads == 1


def test_5138_a_pending_saved_by_the_previous_version_is_still_applied(world):
    old = _oauth(ACCESS, REFRESH, NOW - 10)
    _set_auth(world, old)
    new = _oauth(NEW_ACCESS, NEW_REFRESH, LATER)
    base = ad.account_files.pair_hash(ACCESS, REFRESH)  # 旧版は `before` を書かず、`base` に組のハッシュを書いた
    _write_json(world["acc"] / reg.PENDING_FILE, {"generation": "g2", "base": base, "claudeAiOauth": new})
    assert _fetch(world, _Api(), _Clock()).error is None
    assert json.loads(world["auth"].read_text(encoding="utf-8"))["claudeAiOauth"] == new
    assert not (world["acc"] / reg.PENDING_FILE).exists()


def test_5138_macos_same_pair_refresh_keeps_an_expiry_written_during_the_post(mac_world):
    item = mac_world["item"]
    extended = _oauth(ACCESS, REFRESH, LATER + 600)

    def extend() -> None:
        item.body = {**item.body, "claudeAiOauth": extended}  # POST の間に claude が同じ組のまま期限を延ばした

    api = _Api(token=[(200, {"access_token": ACCESS, "expires_in": 60, "refresh_token": REFRESH})], on_post=extend)
    _fetch(mac_world, api, _Clock())
    assert item.writes == [] and item.body["claudeAiOauth"] == extended and not _pending(mac_world).exists()


def test_5138_macos_refresh_with_the_same_pair_keeps_pending_when_the_write_failed(mac_world):
    item = mac_world["item"]
    item.write_kind = "failed"
    api = _Api(token=[(200, {"access_token": ACCESS, "expires_in": 3600, "refresh_token": REFRESH})])
    assert _fetch(mac_world, api, _Clock()).error is None
    assert item.body["claudeAiOauth"]["expiresAt"] == int((NOW - 10) * 1000)  # 項目は古い期限のまま
    pending = json.loads(_pending(mac_world).read_text(encoding="utf-8"))
    assert pending["claudeAiOauth"]["expiresAt"] > int(NOW * 1000)  # 新しい期限を保留に残す
