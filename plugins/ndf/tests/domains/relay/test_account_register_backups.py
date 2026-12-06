"""アカウント固有の `backups/` への退避（壊れた登録の記録と旧形式の設定）の振る舞いを固定する。

`_restore_broken` と `_replace_on_relogin` はどちらも、`backups/` が symlink なら断り、無ければ 0o700 で作ってから
`_move_aside` で移す。まとめる前後で同じ振る舞いであることを確かめる。"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from ndf.domains.relay import account_register
from ndf.domains.relay import account_registry as reg

NAME = "work1"


def _broken_pending(store: Path, body: str = "{broken") -> Path:
    """確定が途中のディレクトリへ移した壊れた `account.json` を置き、そのパスを返す。"""
    pending = reg.pending_dir(store, NAME)
    pending.mkdir(parents=True)
    src = pending / account_register.BROKEN_ACCOUNT_FILE
    src.write_text(body)
    return src


def _final(store: Path, account: str = None) -> Path:
    final = reg.account_dir(store, NAME)
    final.mkdir(parents=True)
    if account is not None:
        (final / reg.ACCOUNT_FILE).write_text(account)
    return final


# --- _restore_broken ---


def test_restore_broken_does_nothing_without_a_set_aside_record(tmp_path):
    final = _final(tmp_path, account="other")
    account_register._restore_broken(tmp_path, NAME)
    assert (final / reg.ACCOUNT_FILE).read_text() == "other"
    assert not (final / reg.BACKUPS_DIR).exists()


def test_restore_broken_does_nothing_when_the_account_dir_is_gone(tmp_path):
    src = _broken_pending(tmp_path)
    account_register._restore_broken(tmp_path, NAME)
    assert src.read_text() == "{broken"
    assert not reg.account_dir(tmp_path, NAME).exists()


def test_restore_broken_does_nothing_when_the_account_dir_is_a_symlink(tmp_path):
    src = _broken_pending(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    reg.account_dir(tmp_path, NAME).symlink_to(elsewhere)
    account_register._restore_broken(tmp_path, NAME)
    assert src.read_text() == "{broken"
    assert list(elsewhere.iterdir()) == []


def test_restore_broken_puts_the_record_back_when_the_place_is_empty(tmp_path):
    src = _broken_pending(tmp_path)
    final = _final(tmp_path)
    account_register._restore_broken(tmp_path, NAME)
    assert not src.exists()
    assert (final / reg.ACCOUNT_FILE).read_text() == "{broken"
    assert not (final / reg.BACKUPS_DIR).exists()


def test_restore_broken_creates_backups_with_0700_and_moves_the_record(tmp_path):
    src = _broken_pending(tmp_path)
    final = _final(tmp_path, account="other")
    account_register._restore_broken(tmp_path, NAME)
    backups = final / reg.BACKUPS_DIR
    assert not src.exists()
    assert (final / reg.ACCOUNT_FILE).read_text() == "other"
    assert backups.is_dir() and not backups.is_symlink()
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700
    assert (backups / f"{reg.ACCOUNT_FILE}.broken").read_text() == "{broken"


def test_restore_broken_reuses_existing_backups_without_overwriting(tmp_path):
    src = _broken_pending(tmp_path, body="now")
    final = _final(tmp_path, account="other")
    backups = final / reg.BACKUPS_DIR
    backups.mkdir(mode=0o755)
    backups.chmod(0o755)
    (backups / f"{reg.ACCOUNT_FILE}.broken").write_text("earlier")
    account_register._restore_broken(tmp_path, NAME)
    assert not src.exists()
    assert (backups / f"{reg.ACCOUNT_FILE}.broken").read_text() == "earlier"
    assert (backups / f"{reg.ACCOUNT_FILE}.broken-1").read_text() == "now"
    assert stat.S_IMODE(backups.stat().st_mode) == 0o755  # 既存のディレクトリの権限は変えない


def test_restore_broken_refuses_a_symlinked_backups(tmp_path):
    src = _broken_pending(tmp_path)
    final = _final(tmp_path, account="other")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    backups = final / reg.BACKUPS_DIR
    backups.symlink_to(elsewhere)
    with pytest.raises(reg.AccountError) as got:
        account_register._restore_broken(tmp_path, NAME)
    assert str(got.value) == f"{backups} が symlink なので壊れた登録の記録を退避できない"
    assert src.read_text() == "{broken"
    assert (final / reg.ACCOUNT_FILE).read_text() == "other"
    assert list(elsewhere.iterdir()) == []


def test_restore_broken_refuses_a_dangling_symlinked_backups(tmp_path):
    src = _broken_pending(tmp_path)
    final = _final(tmp_path, account="other")
    backups = final / reg.BACKUPS_DIR
    backups.symlink_to(tmp_path / "missing")
    with pytest.raises(reg.AccountError, match="壊れた登録の記録を退避できない"):
        account_register._restore_broken(tmp_path, NAME)
    assert src.read_text() == "{broken"
    assert not (tmp_path / "missing").exists()


# --- _replace_on_relogin（旧形式の設定の退避） ---


def _staging(tmp_path: Path) -> Path:
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / reg.CRED_FILE).write_text('{"new": 1}')
    return staging


def test_replace_on_relogin_creates_backups_with_0700_for_a_legacy_config(tmp_path):
    store = tmp_path / "store"
    final = _final(store)
    (final / reg.LEGACY_CONFIG_FILE).write_text("legacy")
    staging = _staging(tmp_path)
    account_register._replace_on_relogin(staging, final, 7.0)
    backups = final / reg.BACKUPS_DIR
    assert not (final / reg.LEGACY_CONFIG_FILE).exists()
    assert stat.S_IMODE(backups.stat().st_mode) == 0o700
    assert (backups / f"{reg.LEGACY_CONFIG_FILE}.7").read_text() == "legacy"
    assert (final / reg.CRED_FILE).read_text() == '{"new": 1}'
    assert not staging.exists()


def test_replace_on_relogin_moves_a_symlinked_legacy_config(tmp_path):
    store = tmp_path / "store"
    final = _final(store)
    (final / reg.LEGACY_CONFIG_FILE).symlink_to(tmp_path / "missing")
    account_register._replace_on_relogin(_staging(tmp_path), final, 7.0)
    moved = final / reg.BACKUPS_DIR / f"{reg.LEGACY_CONFIG_FILE}.7"
    assert moved.is_symlink()
    assert not (final / reg.LEGACY_CONFIG_FILE).is_symlink()


def test_replace_on_relogin_leaves_backups_absent_without_a_legacy_config(tmp_path):
    store = tmp_path / "store"
    final = _final(store)
    account_register._replace_on_relogin(_staging(tmp_path), final, 7.0)
    assert not (final / reg.BACKUPS_DIR).exists()
    assert (final / reg.CRED_FILE).read_text() == '{"new": 1}'


def test_replace_on_relogin_refuses_a_symlinked_backups(tmp_path):
    store = tmp_path / "store"
    final = _final(store)
    (final / reg.LEGACY_CONFIG_FILE).write_text("legacy")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    backups = final / reg.BACKUPS_DIR
    backups.symlink_to(elsewhere)
    staging = _staging(tmp_path)
    with pytest.raises(reg.AccountError) as got:
        account_register._replace_on_relogin(staging, final, 7.0)
    assert str(got.value) == f"{backups} が symlink なので {reg.LEGACY_CONFIG_FILE} を退避できない"
    assert (final / reg.LEGACY_CONFIG_FILE).read_text() == "legacy"
    assert not (final / reg.CRED_FILE).exists()  # 認証のファイルは置き換えずに止まる
    assert staging.is_dir()
    assert list(elsewhere.iterdir()) == []
