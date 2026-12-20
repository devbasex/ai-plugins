"""`ndf relay account add`: ブラウザを開かない登録・ログインの切れた登録の登録し直し・端末の案内（#5236 #5238）。

子の `claude auth login` は起動しない。`Popen` を偽物にし、ログインの済んだ設定ディレクトリと認可の URL を偽物が置く。
待機中のログインの生死は `_alive` の差し替えで決め、本物のプロセスを止めない。
"""

from __future__ import annotations

import errno
import io
import json
import os
import time
import warnings
from contextlib import contextmanager
from pathlib import Path

import pytest

from ndf.contracts import result
from ndf.domains.relay import (
    account_dir,
    account_files,
    account_lease,
    account_login,
    account_registry,
    account_relogin,
    cli,
    launch_target,
)

URL = "https://claude.ai/oauth/authorize?code=true&client_id=test-client&state=test-state"
# リフレッシュトークンの期限切れで Claude Code がログインを終えた認証ファイルの形（#5238 の「今回」）
ENDED = {"claudeAiOauth": {"accessToken": "", "refreshToken": "", "expiresAt": 0, "loginEnded": "time_limit"}}
# 更新できる認証ファイルの形（値はテストの偽物）
LIVE = {"claudeAiOauth": {"accessToken": "test-access", "refreshToken": "test-refresh", "expiresAt": 0}}
NOW = 1_800_000_000.0


class _Tty(io.StringIO):
    """端末として振る舞う標準入出力。"""

    def isatty(self) -> bool:
        return True


def _registered(store: Path, name: str, cred: dict, **extra) -> Path:
    d = store / name
    d.mkdir(parents=True)
    row = {"name": name, "email": f"{name}@example.com", "needs_relogin": False, "generation": "g1", **extra}
    (d / account_registry.ACCOUNT_FILE).write_text(json.dumps(row), encoding="utf-8")
    (d / account_registry.CRED_FILE).write_text(json.dumps(cred), encoding="utf-8")
    (d / "history.jsonl").write_text('{"display": "前の会話"}\n', encoding="utf-8")
    return d


class _Login:
    """偽の `claude auth login`。起動を記録し、認可の URL を出力へ書き、設定ディレクトリへログインの済んだ認証ファイルを置く。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.envs: list[dict] = []
        self.alive = True
        self.readers: list[int] = []
        login = self

        class Proc:
            pid = 4_000_000

            def __init__(self, argv, env, stdin, stdout, stderr, start_new_session):
                login.envs.append(dict(env))
                os.write(stdout, (URL + "\n").encode())
                cfg = Path(env["CLAUDE_CONFIG_DIR"])
                (cfg / account_registry.CRED_FILE).write_text(json.dumps(LIVE), encoding="utf-8")
                fifo = cfg.parent / account_login.PENDING_FIFO
                login.readers.append(os.open(fifo, os.O_RDONLY | os.O_NONBLOCK))  # 認可コードを待つ子の読み手

            def poll(self):
                return None if login.alive else 0

        monkeypatch.setattr(account_login.subprocess, "Popen", Proc)
        monkeypatch.setattr(account_login, "_claude", lambda: "/nonexistent/claude")
        monkeypatch.setattr(account_login, "require_claude", lambda claude, env: None)
        monkeypatch.setattr(account_login, "_alive", lambda pending: login.alive)
        who = account_registry.Identity("main@example.com", "", "")
        monkeypatch.setattr(account_login, "_identity", lambda claude, config_dir, environ: who)

    def close(self) -> None:
        for fd in self.readers:
            os.close(fd)


@pytest.fixture
def login(monkeypatch):
    got = _Login(monkeypatch)
    yield got
    got.close()


# ---------------------------------------------------------------- #5236: ブラウザを開かない


def test_5236_1_the_login_child_gets_a_browser_that_does_nothing(tmp_path, login):
    """環境に `BROWSER` があっても、子の `claude auth login` には何もしないコマンドを渡す。結果に認可の URL が載る。"""
    environ = {"PATH": "/bin", "BROWSER": "/vscode/bin/helpers/browser.sh"}
    got = account_login.add(tmp_path, "gmail", None, environ, now=NOW)
    assert got.needs_code and got.url == URL
    assert login.envs[0]["BROWSER"] == account_login.NO_BROWSER
    assert os.path.basename(account_login.NO_BROWSER) == "true"


def test_5236_3_a_login_that_ended_before_the_code_says_why_and_how_to_retry(tmp_path, login):
    """待機中のログインが認可コードを受ける前に終わっていたら、理由とやり直しの手順を出す。"""
    account_login.add(tmp_path, "gmail", None, {"PATH": "/bin"}, now=NOW)
    login.close()
    login.readers.clear()
    login.alive = False
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "gmail", "test-code", {"PATH": "/bin"}, now=NOW)
    text = str(got.value)
    assert got.value.kind == "refused"
    assert "ブラウザ" in text and "ndf relay account add gmail" in text and "--code" in text
    assert not account_registry.pending_dir(tmp_path, "gmail").exists()


# ---------------------------------------------------------------- #6586: ログインの期限の前の登録し直し


def _expiring(days: float, **more) -> dict:
    """ログインの期限が `NOW` の `days` 日後の資格情報（MCP サーバーの認証つき）。"""
    oauth = {**LIVE["claudeAiOauth"], "accessToken": "test-old-access", "refreshTokenExpiresAt": int((NOW + days * 86400) * 1000)}
    return {"claudeAiOauth": oauth, "mcpOAuth": {"server": {"accessToken": "test-mcp"}}, **more}


def _talking(store: Path, name: str) -> str:
    """`name` で動いている会話の使用の届けを置く（オーナーはこのプロセス）。"""
    with account_registry.locked(store, name):
        return account_lease.new_lease(store, name, "g1")


def test_6586_registering_again_before_the_expiry_keeps_the_running_conversation(tmp_path, login):
    """使用中でも登録し直せる。届け・世代・設定ファイル・MCP の認証が残り、会話が起動する `claude -p` も断られない。"""
    d = _registered(tmp_path, "main", _expiring(2))
    _config(d, "main@example.com")
    before = {f: (d / f).read_bytes() for f in (account_registry.ACCOUNT_FILE, account_registry.CONFIG_FILE)}
    lease = _talking(tmp_path, "main")
    got = _code_after_login(tmp_path, "main", login)
    assert not got.needs_code and got.email == "main@example.com"
    cred = json.loads((d / account_registry.CRED_FILE).read_text())
    assert cred == {**LIVE, "mcpOAuth": {"server": {"accessToken": "test-mcp"}}}
    assert {f: (d / f).read_bytes() for f in before} == before
    assert (account_registry.lease_dir(tmp_path, "main") / f"{lease}.json").is_file()
    assert account_lease.acquire(tmp_path, "main", d, "g1")  # 動いている会話の世代のまま起動できる
    assert not account_registry.pending_dir(tmp_path, "main").exists()


def test_6586_tokens_refreshed_while_waiting_do_not_stop_registering_again(tmp_path, login):
    """認可を待つ間に、動いている claude がトークンを更新しても、新しいログインで置き換える。"""
    d = _registered(tmp_path, "main", _expiring(2))
    _talking(tmp_path, "main")
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    refreshed = _expiring(2)
    refreshed["claudeAiOauth"]["accessToken"] = "test-refreshed-access"
    (d / account_registry.CRED_FILE).write_text(json.dumps(refreshed), encoding="utf-8")
    login.alive = False
    account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert json.loads((d / account_registry.CRED_FILE).read_text())["claudeAiOauth"] == LIVE["claudeAiOauth"]


def test_6586_another_person_does_not_replace_a_login_before_the_expiry(tmp_path, login):
    d = _registered(tmp_path, "work", _expiring(2))
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "work", login)
    assert got.value.kind == "refused" and json.loads((d / account_registry.CRED_FILE).read_text()) == _expiring(2)


@pytest.mark.parametrize("days", [3.1, -0.1])
def test_6586_an_account_in_use_is_still_refused_outside_the_notice_days(tmp_path, login, days):
    """期限まで 3 日より長いか、期限を過ぎた登録は、今までどおり使用中なら止める。"""
    _registered(tmp_path, "main", _expiring(days))
    _talking(tmp_path, "main")
    with pytest.raises(account_registry.AccountInUse):
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert login.envs == []


# ---------------------------------------------------------------- #5238: ログインの切れた登録の登録し直し


def test_5238_1_an_ended_login_can_be_added_again_and_gets_the_url(tmp_path, login):
    _registered(tmp_path, "main", ENDED)
    got = account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert got.needs_code and got.url == URL


def test_5238_2_the_code_registers_again_and_keeps_the_other_items(tmp_path, login):
    d = _registered(tmp_path, "main", ENDED)
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    login.alive = False  # 認可コードを受けたログインが終わる
    got = account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert not got.needs_code and got.email == "main@example.com"
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == LIVE
    assert (d / "history.jsonl").read_text(encoding="utf-8") == '{"display": "前の会話"}\n'
    assert account_registry.load(tmp_path, "main").needs_relogin is False


def test_5238_3_a_live_login_still_stops_and_says_remove_deletes_the_directory(tmp_path, login):
    _registered(tmp_path, "main", LIVE)
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert got.value.kind == "refused"
    assert "ndf relay account remove main" in str(got.value) and "ディレクトリ" in str(got.value)
    assert login.envs == []


def test_5238_an_ended_login_reached_through_a_symlink_is_not_read(tmp_path, login):
    """認証ファイルが別のアカウントの切れた認証ファイルへの symlink なら、読まずに登録済みとして止める。"""
    other = _registered(tmp_path, "other", ENDED)
    d = _registered(tmp_path, "main", LIVE)
    (d / account_registry.CRED_FILE).unlink()
    (d / account_registry.CRED_FILE).symlink_to(other / account_registry.CRED_FILE)
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert got.value.kind == "refused" and login.envs == []


def test_5238_a_pending_refresh_that_cannot_be_applied_keeps_the_registration(tmp_path, login, monkeypatch):
    """同じ登録の保留の更新を当てられない（`kept`）なら、古い認証ファイルだけで登録し直しを始めない。"""
    _registered(tmp_path, "main", ENDED)
    monkeypatch.setattr(account_dir, "apply_pending_read", lambda generation, local, target: account_files.Applied("kept"))
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert got.value.kind == "refused" and login.envs == []


def test_5238_another_person_does_not_replace_the_registration(tmp_path, login):
    """登録し直しで別のメールアドレスの本人を認可したら、認証を置き換えずに止める。"""
    d = _registered(tmp_path, "work", ENDED)
    account_login.add(tmp_path, "work", None, {"PATH": "/bin"}, now=NOW)
    login.alive = False
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "work", "test-code", {"PATH": "/bin"}, now=NOW)
    assert got.value.kind == "refused" and "ndf relay account remove work" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED
    assert account_registry.load(tmp_path, "work").email == "work@example.com"


def test_5238_registering_again_keeps_the_capacity(tmp_path, login):
    """同じ本人の登録し直しは、`account capacity` で設定したスロットの大きさを残す。"""
    _registered(tmp_path, "main", ENDED, capacity={"five_hour": 40.0, "seven_day": 300.0})
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    login.alive = False
    account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert account_registry.load(tmp_path, "main").declared == {"five_hour": 40.0, "seven_day": 300.0}


def test_5238_a_pending_refresh_that_can_never_be_checked_does_not_block_registering_again(tmp_path, login, monkeypatch):
    """中身を確かめられずに残った保留（`stuck`）は待っても当てられないので、登録し直しを通す（保留は backups/ へ移る）。"""
    _registered(tmp_path, "main", LIVE)
    monkeypatch.setattr(account_dir, "apply_pending_read", lambda generation, local, target: account_files.Applied("stuck"))
    assert account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW).needs_code


def test_5238_an_account_in_use_is_refused_before_the_pending_refresh_is_applied(tmp_path, login, monkeypatch):
    """使用中の登録への add は、保留の更新を当てる（認証ファイルへ書く）前に止める。"""
    _registered(tmp_path, "main", ENDED)
    applied: list = []
    monkeypatch.setattr(
        account_dir, "apply_pending_read", lambda generation, local, target: applied.append(generation) or account_files.Applied("none")
    )

    def in_use(store, name):
        raise account_registry.AccountInUse("使用中")

    monkeypatch.setattr(account_registry, "refuse_in_use", in_use)
    with pytest.raises(account_registry.AccountInUse):
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert applied == [] and login.envs == []


def test_5238_the_pending_refresh_is_checked_with_the_generation_read_under_the_lock(tmp_path, login, monkeypatch):
    """保留の確かめに渡す世代は、登録の排他の中で読んだ今の登録の世代。"""
    _registered(tmp_path, "main", ENDED)
    seen: list = []
    monkeypatch.setattr(
        account_dir, "apply_pending_read", lambda generation, local, target: seen.append(generation) or account_files.Applied("none")
    )
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert seen == ["g1"]


def _config(d: Path, email: str, org: str = "") -> None:
    who = {"emailAddress": email, **({"organizationUuid": org} if org else {})}
    (d / account_registry.CONFIG_FILE).write_text(json.dumps({"oauthAccount": who}), encoding="utf-8")


def _code_after_login(store: Path, name: str, login: "_Login", org: str = "") -> account_login.Added:
    account_login.add(store, name, None, {"PATH": "/bin"}, now=NOW)
    if org:
        _config(account_login._pending_config(store, name), "main@example.com", org)
    login.alive = False
    return account_login.add(store, name, "test-code", {"PATH": "/bin"}, now=NOW)


def test_5238_an_organisation_that_cannot_be_confirmed_keeps_the_registration(tmp_path, login):
    """登録に組織の ID があり、認可先の組織を確かめられなければ、認証を置き換えずに止める。"""
    d = _registered(tmp_path, "main", ENDED, org_id="org-1", org_name="Org")
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "main", login)
    assert got.value.kind == "refused" and "組織" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_the_organisation_is_taken_from_the_login_settings_when_status_lacks_it(tmp_path, login):
    """`auth status` に組織の ID が無ければ、ログインの済んだ設定ファイルから補い、同じなら登録し直す。"""
    _registered(tmp_path, "main", ENDED, org_id="org-1", org_name="Org")
    assert not _code_after_login(tmp_path, "main", login, org="org-1").needs_code
    assert account_registry.load(tmp_path, "main").org_id == "org-1"


def test_5238_another_organisation_does_not_replace_the_registration(tmp_path, login):
    d = _registered(tmp_path, "main", ENDED, org_id="org-1", org_name="Org")
    with pytest.raises(account_login.LoginError):
        _code_after_login(tmp_path, "main", login, org="org-2")
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_an_old_registration_without_an_email_is_confirmed_from_its_settings(tmp_path, login):
    """メールアドレスを記録する前の登録は、アカウントの設定ファイルの本人と同じなら登録し直せる。"""
    d = _registered(tmp_path, "main", ENDED, email="")
    _config(d, "main@example.com")
    assert not _code_after_login(tmp_path, "main", login).needs_code
    assert (d / "history.jsonl").is_file()


def test_5238_an_old_registration_without_any_record_of_the_person_is_registered_again_with_add(tmp_path, login):
    """登録簿にも設定ファイルにも本人の無い旧い登録は、比べる本人が無いので add で登録し直し、本人を記録して履歴を残す。"""
    d = _registered(tmp_path, "main", ENDED, email="")
    assert not _code_after_login(tmp_path, "main", login).needs_code
    assert account_registry.load(tmp_path, "main").email == "main@example.com"
    assert (d / "history.jsonl").is_file()


def test_5238_an_old_registration_whose_directory_is_not_local_is_not_written(tmp_path, login):
    """旧い登録のディレクトリが保存先の中の実体でない（symlink）なら、そこへ書く案内を出さずに止める。"""
    elsewhere = _registered(tmp_path / "elsewhere", "main", ENDED, email="", needs_relogin=True)
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "main").symlink_to(elsewhere)
    store = tmp_path / "store"
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(store, "main", login)
    assert "CLAUDE_CONFIG_DIR" not in str(got.value) and "ndf relay account list" in str(got.value)
    assert json.loads((elsewhere / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_an_old_registration_keeps_the_organisation_of_the_registry(tmp_path, login):
    """メールアドレスの無い旧い登録でも登録簿の組織の ID を使い、設定ファイルの組織と違えば置き換えない。"""
    d = _registered(tmp_path, "main", ENDED, email="", org_id="org-1")
    _config(d, "main@example.com", "org-2")
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "main", login, org="org-2")
    assert "組織" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_the_organisation_is_filled_before_the_duplicate_check(tmp_path, login):
    """同じメールアドレスで別の組織も登録していても、設定ファイルで組織を補えれば元の名前で登録し直せる。"""
    _registered(tmp_path, "main", ENDED, org_id="org-1")
    _registered(tmp_path, "other", LIVE, email="main@example.com", org_id="org-2")
    assert not _code_after_login(tmp_path, "main", login, org="org-1").needs_code


class _ReadSpy:
    """`os.fdopen` の返すファイルを包み、本文を読んだかを記録する。"""

    def __init__(self, f, reads: list) -> None:
        self._f, self._reads = f, reads

    def __enter__(self) -> "_ReadSpy":
        return self

    def __exit__(self, *exc) -> None:
        self._f.close()

    def fileno(self) -> int:
        return self._f.fileno()

    def read(self, *args) -> bytes:
        self._reads.append(args)
        return self._f.read(*args)


@pytest.mark.parametrize("hardlink", [False, True])
def test_5233_login_org_refuses_a_hardlinked_setting_before_reading_it(tmp_path, monkeypatch, hardlink):
    """別のパスと実体を共有する設定ファイルは、リンク数で断り、本文を読まない（リンク数 1 なら読んで組織を返す）。"""
    _config(tmp_path, "main@example.com", "org-1")
    if hardlink:
        os.link(tmp_path / account_registry.CONFIG_FILE, tmp_path / "other.json")
    reads: list = []
    real = os.fdopen
    monkeypatch.setattr(os, "fdopen", lambda *a, **k: _ReadSpy(real(*a, **k), reads))
    org = account_relogin.login_org(tmp_path, "main@example.com")
    assert (org, len(reads)) == (("", 0) if hardlink else ("org-1", 1))


NEW_OAUTH = {"accessToken": "fake-new-access-5238", "refreshToken": "fake-new-refresh-5238", "expiresAt": 4_102_444_800_000}


def _orphaned(store: Path, generation: str) -> Path:
    """ログインの切れた登録に、更新の途中で終わったプロセスの残骸（保留の更新とオーナーのいない更新の排他）を置く。"""
    d = _registered(store, "main", ENDED)
    local = account_dir.check_local(store, d, account_dir.shared_config_file({"PATH": "/bin"}))
    assert account_dir.write_pending(local, generation, {"accessToken": "", "refreshToken": ""}, NEW_OAUTH)
    (d / account_dir.REFRESH_LOCK).mkdir()
    return d


def test_5238_a_refresh_lock_of_unknown_owner_is_left_and_explained(tmp_path, login, monkeypatch, capsys, last_result):
    """CLI のエントリポイントから: 自分の持つ取得の排他を更新の証拠にせず、オーナーを確かめられない更新の排他は消さずに、消し方を案内する。"""
    store = tmp_path / "store"
    monkeypatch.setenv("NDF_ACCOUNTS_DIR", str(store))
    d = _orphaned(store, "g1")
    cli.main(["account", "add", "main"])
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "refused" and "更新の途中" not in got["cause"]["detail"]
    assert f"rmdir {d.resolve() / account_dir.REFRESH_LOCK}" in got["cause"]["detail"]
    assert "NDF" in got["cause"]["detail"] and "すべて止めてから" in got["cause"]["detail"]
    assert (d / account_dir.REFRESH_LOCK).is_dir() and json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED
    assert login.envs == []


def test_5238_a_leftover_refresh_lock_is_reported_before_registering_again_without_a_pending_refresh(tmp_path, login):
    """保留が無く `needs_relogin` が立った登録でも、残った更新の排他は登録し直しの前に知らせる（残すと次の更新が止まる）。"""
    d = _registered(tmp_path, "main", ENDED, needs_relogin=True)
    (d / account_dir.REFRESH_LOCK).mkdir()
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert "rmdir" in str(got.value) and login.envs == []


def test_5238_a_live_refresh_lock_still_says_to_wait(tmp_path, login, monkeypatch):
    """更新の排他にオーナーがいる（NDF の更新のマーカーの錠が持たれている）なら、片付けずに待つよう案内する。"""
    d = _orphaned(tmp_path, "g1")
    monkeypatch.setattr(account_dir.account_files, "_held_by_other", lambda path: True)
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert "更新の途中" in str(got.value) and (d / account_dir.REFRESH_LOCK).is_dir()


def test_5238_the_shared_refresh_lock_is_held_only_while_replacing(tmp_path, login, monkeypatch):
    """Claude Code と共用の更新の排他は、置き換えの間だけ持つ（ログインの終わりの待ちの間は持たない）。"""
    d = _registered(tmp_path, "main", ENDED, needs_relogin=True)
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    seen: dict = {}
    real_register = account_login.account_register.register_held

    def waiting(p):
        seen["waiting"] = (d / account_dir.REFRESH_LOCK).is_dir()
        return True

    def registering(*args, **kwargs):
        seen["replacing"] = (d / account_dir.REFRESH_LOCK).is_dir()
        return real_register(*args, **kwargs)

    monkeypatch.setattr(account_login, "_wait_exit", waiting)
    monkeypatch.setattr(account_login.account_register, "register_held", registering)
    login.alive = False
    assert not account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW).needs_code
    assert seen == {"waiting": False, "replacing": True} and not (d / account_dir.REFRESH_LOCK).exists()


def test_5238_a_login_recovered_while_waiting_is_not_replaced(tmp_path, login, monkeypatch):
    """ログインの終わりを待つ間に同じ設定ディレクトリの Claude Code がログインを戻したら、排他の中で確かめ直して置き換えない。"""
    d = _registered(tmp_path, "main", ENDED)
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)

    def recovered(p):
        tmp = d / "recovered.tmp"
        tmp.write_text(json.dumps(LIVE), encoding="utf-8")
        os.replace(tmp, d / account_registry.CRED_FILE)  # Claude Code の更新と同じく置き換えで書く
        return True

    monkeypatch.setattr(account_login, "_wait_exit", recovered)
    login.alive = False
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert "戻った" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == LIVE


def _stuck_without_credentials(store: Path, base: dict) -> Path:
    """保留を残したまま認証ファイルが無い登録（`_admit` は保留を確かめられない `stuck` として登録し直しを通す）。"""
    d = _registered(store, "main", ENDED)
    local = account_dir.check_local(store, d, account_dir.shared_config_file({"PATH": "/bin"}))
    assert account_dir.write_pending(local, "g1", base, NEW_OAUTH)
    (d / account_registry.CRED_FILE).unlink()
    return d


@pytest.mark.parametrize(
    "restored",
    [
        LIVE["claudeAiOauth"],  # Claude Code が使えるログインを戻した
        ENDED["claudeAiOauth"],  # 戻った認証ファイルで保留を確かめられ、当てられる
    ],
)
def test_5238_credentials_restored_while_waiting_are_not_replaced(tmp_path, login, monkeypatch, restored):
    """`stuck` で通した登録し直しでも、排他の中で認証ファイルと保留を確かめ直し、ログインが戻った・保留を当てられるなら置き換えない。"""
    d = _stuck_without_credentials(tmp_path, {"accessToken": "", "refreshToken": ""})
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)

    def restore(p):
        tmp = d / "restored.tmp"
        tmp.write_text(json.dumps({"claudeAiOauth": restored}), encoding="utf-8")
        os.replace(tmp, d / account_registry.CRED_FILE)
        return True

    monkeypatch.setattr(account_login, "_wait_exit", restore)
    login.alive = False
    with pytest.raises(account_login.LoginError):
        account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == {"claudeAiOauth": restored}
    assert (d / account_registry.PENDING_FILE).is_file()


def test_5238_an_unverifiable_pending_with_unchanged_credentials_completes_registering_again(tmp_path, login):
    """確かめられない保留（`stuck`）で通した登録し直しは、認証ファイルが認可の前のままなら、同じトークンを回復とみなさずに完了し、
    保留を backups/ へ退避する。"""
    d = _registered(tmp_path, "main", LIVE)
    (d / account_registry.PENDING_FILE).write_text(json.dumps({"generation": "../g1"}), encoding="utf-8")
    assert not _code_after_login(tmp_path, "main", login).needs_code
    assert account_registry.load(tmp_path, "main").generation != "g1"  # 登録し直した（新しい世代）
    assert not (d / account_registry.PENDING_FILE).exists()
    assert any(p.name.startswith(account_registry.PENDING_FILE) for p in (d / account_registry.BACKUPS_DIR).iterdir())


def test_5238_a_matching_pending_that_cannot_refresh_does_not_stop_registering_again(tmp_path, login, monkeypatch):
    """待つ間に戻った認証ファイルで保留を確かめられても、保留のリフレッシュトークンが期限切れなら、登録し直しを止めない。"""
    d = _registered(tmp_path, "main", ENDED)
    local = account_dir.check_local(tmp_path, d, account_dir.shared_config_file({"PATH": "/bin"}))
    dead = {**NEW_OAUTH, "refreshTokenExpiresAt": 1_000}
    assert account_dir.write_pending(local, "g1", {"accessToken": "", "refreshToken": ""}, dead)
    (d / account_registry.CRED_FILE).unlink()
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)

    def restore(p):
        tmp = d / "restored.tmp"
        tmp.write_text(json.dumps(ENDED), encoding="utf-8")
        os.replace(tmp, d / account_registry.CRED_FILE)
        return True

    monkeypatch.setattr(account_login, "_wait_exit", restore)
    login.alive = False
    assert not account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW).needs_code
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == LIVE


def test_5238_credentials_replaced_and_unreadable_while_checking_stop_registering_again(tmp_path, login, monkeypatch):
    """認可の後に認証ファイルが差し替わり、確かめ直しでも読めない（さらに差し替わった）なら、置き換えずに止める。"""
    d = _registered(tmp_path, "main", ENDED)
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)

    def replaced(p):
        tmp = d / "replaced.tmp"
        tmp.write_text(json.dumps(ENDED), encoding="utf-8")
        os.replace(tmp, d / account_registry.CRED_FILE)
        monkeypatch.setattr(account_login.account_dir, "read_auth", lambda local, target: account_dir.NOT_LOCAL)
        return True

    monkeypatch.setattr(account_login, "_wait_exit", replaced)
    login.alive = False
    with pytest.raises(account_login.LoginError):
        account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_a_refresh_that_does_not_end_keeps_the_credentials(tmp_path, login, monkeypatch):
    """共用の更新の排他を待ち切れなければ、認証ファイルを置き換えずに止め、やり直しを案内する。"""
    d = _registered(tmp_path, "main", ENDED, needs_relogin=True)
    monkeypatch.setattr(account_login.account_files, "_take_lock_at", lambda fd, wait: account_login.account_files.BUSY)
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "main", login)
    assert "終わらず" in str(got.value) and "ndf relay account add main" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_a_refresh_lock_that_cannot_be_made_says_the_cause(tmp_path, login, monkeypatch):
    """更新の排他を作れない（権限・容量など）ときは、更新の途中とせず、原因を伝える。"""
    _registered(tmp_path, "main", ENDED, needs_relogin=True)
    real_mkdir = os.mkdir

    def denied(path, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_mkdir(path, mode)

    monkeypatch.setattr(account_login.account_files.os, "mkdir", denied)
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "main", login)
    assert got.value.kind == "precondition" and "Permission denied" in str(got.value) and "権限" in str(got.value)


def test_5238_a_new_registration_through_a_symlink_leaves_the_link_target_alone(tmp_path, login):
    """新しく置く登録先が別の設定ディレクトリへの symlink なら、リンク先に更新の排他を作らずに、実体のディレクトリで置き換える。"""
    target = tmp_path / "claude-home"
    target.mkdir()
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "main").symlink_to(target)
    assert not _code_after_login(tmp_path / "store", "main", login).needs_code
    assert not (target / account_dir.REFRESH_LOCK).exists() and not (tmp_path / "store" / "main").is_symlink()


def test_5238_a_registration_needing_relogin_whose_files_are_not_local_is_refused_before_the_browser(tmp_path, login):
    """`needs_relogin` の登録でも、ディレクトリの実体を確かめられなければ（設定ファイルが symlink など）認可の前に止める。"""
    d = _registered(tmp_path, "main", ENDED, needs_relogin=True)
    (tmp_path / "elsewhere.json").write_text("{}", encoding="utf-8")
    (d / account_registry.LEGACY_CONFIG_FILE).symlink_to(tmp_path / "elsewhere.json")
    (d / account_dir.REFRESH_LOCK).mkdir()
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert "実体でない" in str(got.value) and login.envs == []


def test_5238_an_old_registration_with_a_old_config_is_checked_against_it(tmp_path, login):
    """メールアドレスの無い旧い登録は、旧形式の `.config.json` の本人と比べ、違えば置き換えない。"""
    d = _registered(tmp_path, "main", ENDED, email="")
    (d / account_registry.LEGACY_CONFIG_FILE).write_text(
        json.dumps({"oauthAccount": {"emailAddress": "other@example.com"}}), encoding="utf-8"
    )
    with pytest.raises(account_login.LoginError):
        _code_after_login(tmp_path, "main", login)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_an_old_registration_with_an_unreadable_config_is_not_replaced(tmp_path, login):
    d = _registered(tmp_path, "main", ENDED, email="")
    (d / account_registry.CONFIG_FILE).write_text("not json", encoding="utf-8")
    with pytest.raises(account_login.LoginError) as got:
        _code_after_login(tmp_path, "main", login)
    assert "読めず" in str(got.value)
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_an_old_registration_keeps_the_organisation_of_its_settings_without_an_email(tmp_path, login):
    """設定ファイルにメールアドレスが無くても、残っている組織の ID を認可先と比べる。"""
    d = _registered(tmp_path, "main", ENDED, email="")
    (d / account_registry.CONFIG_FILE).write_text(json.dumps({"oauthAccount": {"organizationUuid": "org-1"}}), encoding="utf-8")
    with pytest.raises(account_login.LoginError):
        _code_after_login(tmp_path, "main", login, org="org-2")
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_an_unreadable_old_registration_is_refused_before_the_browser(tmp_path, login):
    """旧い登録の設定ファイルが読めないことは、ブラウザの認可の前（--code なし）に知らせる。"""
    d = _registered(tmp_path, "main", ENDED, email="")
    (d / account_registry.CONFIG_FILE).write_text("not json", encoding="utf-8")
    with pytest.raises(account_login.LoginError) as got:
        account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert "読めず" in str(got.value) and login.envs == []


def test_5238_an_old_registration_with_only_an_organisation_is_checked_against_it(tmp_path, login):
    """メールアドレスが無くても登録簿に組織の ID があれば、認可先の組織と比べる。"""
    d = _registered(tmp_path, "main", ENDED, email="", org_id="org-1")
    with pytest.raises(account_login.LoginError):
        _code_after_login(tmp_path, "main", login, org="org-2")
    assert json.loads((d / account_registry.CRED_FILE).read_text()) == ENDED


def test_5238_each_step_of_add_takes_the_registration_lock_once(tmp_path, login, monkeypatch):
    """認可の URL の発行と認可コードの受け渡しは、どちらも登録の排他を 1 回だけ取る（使用中と登録の状態を同じ排他で確かめる）。"""
    real = account_registry.locked
    taken: list = []

    @contextmanager
    def counted(store, name, wait=None):
        taken.append(name)
        with real(store, name, wait):
            yield

    monkeypatch.setattr(account_registry, "locked", counted)
    _registered(tmp_path, "main", ENDED, needs_relogin=True)
    account_login.add(tmp_path, "main", None, {"PATH": "/bin"}, now=NOW)
    assert taken == ["main"]
    login.alive = False
    account_login.add(tmp_path, "main", "test-code", {"PATH": "/bin"}, now=NOW)
    assert taken == ["main", "main"]


def test_5238_the_owner_check_needs_the_organisation_when_the_registration_has_one():
    old = account_registry.Identity("main@example.com", "org-1", "Org")
    assert account_relogin.same_owner(old, account_registry.Identity("MAIN@example.com", "org-1", ""))
    assert not account_relogin.same_owner(old, account_registry.Identity("main@example.com", "", ""))
    assert account_relogin.same_owner(
        account_registry.Identity("main@example.com", "", ""), account_registry.Identity("main@example.com", "o", "")
    )


# ---------------------------------------------------------------- #5236 の事象 2: 端末の案内


@pytest.fixture
def jst(monkeypatch):
    """利用者の時刻帯を日本時間にする（本物の時計は使わない）。"""
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    yield
    monkeypatch.delenv("TZ")
    time.tzset()


@pytest.fixture
def started(tmp_path, monkeypatch):
    """`account_login.add` を、認可コードを求める結果か、受けた認可コードを記録して登録した結果を返す偽物にする。"""
    monkeypatch.setenv("NDF_ACCOUNTS_DIR", str(tmp_path / "store"))
    codes: list = []

    def fake_add(store, name, code, environ, settle=None):
        codes.append(code)
        if code is None:
            return account_login.Added(name, needs_code=True, url=URL, expires_at="2026-12-05T03:10:00+00:00")
        return account_login.Added(name, needs_code=False, email=f"{name}@example.com")

    monkeypatch.setattr(account_login, "add", fake_add)
    return codes


def test_5236_4_the_terminal_shows_the_url_alone_once_and_the_local_time(started, jst, monkeypatch):
    out = _Tty()
    monkeypatch.setattr("sys.stdout", out)
    assert cli.main(["account", "add", "gmail"]) == result.code_for(result.stopped("x", "input_missing", "x"))
    lines = out.getvalue().splitlines()
    assert [line.strip() for line in lines].count(URL) == 1
    assert sum(URL in line for line in lines) == 1
    assert "12-05 12:10" in out.getvalue()
    assert "input_missing" not in out.getvalue() and "printf" not in out.getvalue()
    assert any(line.strip() == "ndf relay account add gmail --code -" for line in lines)


def test_5236_5_a_code_from_the_terminal_is_read_without_echo(started, monkeypatch, capsys):
    asked: list = []
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(cli.cli_account.getpass, "getpass", lambda prompt, stream=None: asked.append(stream) or "test-code\n")
    assert cli.main(["account", "add", "gmail", "--code", "-"]) == 0
    assert started == ["test-code\n"] and asked == [cli.cli_account.sys.stderr]


def test_5236_a_terminal_that_cannot_hide_the_code_stops_before_reading(started, monkeypatch, capsys, last_result):
    """端末の表示を止められない（`GetPassWarning`）なら、認可コードを読まずに止め、打ち直しの手順を出す。"""
    read: list = []

    def echoing(prompt, stream=None):
        warnings.warn("echo", cli.cli_account.getpass.GetPassWarning, stacklevel=2)
        read.append(prompt)
        return "test-code\n"

    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(cli.cli_account.getpass, "getpass", echoing)
    cli.main(["account", "add", "gmail", "--code", "-"])
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "precondition" and "ndf relay account add gmail" in got["cause"]["detail"]
    assert read == [] and started == []


def test_5236_closing_the_code_input_says_how_to_enter_it_again(started, monkeypatch, capsys, last_result):
    """認可コードの入力を Ctrl+D で閉じたら、内部の誤りでなく、待機中のログインへ打ち直す手順で止める。"""

    def closed(prompt, stream=None):
        raise EOFError

    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(cli.cli_account.getpass, "getpass", closed)
    cli.main(["account", "add", "gmail", "--code", "-"])
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "input_missing" and "ndf relay account add gmail を --code なしで" in got["cause"]["detail"]
    assert started == []


def test_5236_closing_the_code_input_while_the_login_waits_says_to_paste_again(started, monkeypatch, capsys, last_result):
    """待機中のログインが期限内なら、その期限と `--code -` の打ち直しを案内する。"""

    def closed(prompt, stream=None):
        raise EOFError

    monkeypatch.setattr(account_login, "waiting_until", lambda store, name, now: "2026-12-05T03:10:00+00:00")
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(cli.cli_account.getpass, "getpass", closed)
    cli.main(["account", "add", "gmail", "--code", "-"])
    got = last_result(capsys.readouterr().out)
    assert "ndf relay account add gmail --code -" in got["cause"]["detail"]


def test_5236_a_name_that_fails_the_check_is_not_put_in_the_retry_command(started, monkeypatch, capsys, last_result):
    """名前の検査に通らない入力は、認可コードを読む前に止め、打ち直しの案内へ入れない。"""
    asked: list = []
    monkeypatch.setattr("sys.stdin", _Tty())
    monkeypatch.setattr(cli.cli_account.getpass, "getpass", lambda prompt, stream=None: asked.append(prompt) or "")
    cli.main(["account", "add", "a;touch x", "--code", "-"])
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "invalid" and "touch" not in json.dumps(got, ensure_ascii=False)
    assert asked == [] and started == []


def test_5236_6_the_json_keeps_the_url_and_the_expiry_in_the_items(started, capsys, last_result):
    cli.main(["account", "add", "gmail"])
    got = last_result(capsys.readouterr().out)
    assert got["cause"]["kind"] == "input_missing"
    assert got["items"] == [{"name": "gmail", "kind": "oauth", "url": URL, "expires_at": "2026-12-05T03:10:00+00:00"}]


# ---------------------------------------------------------------- 「再登録が要る」の値は 1 か所から


def test_the_relogin_line_and_the_skip_reason_carry_the_state_value():
    assert account_registry.RELOGIN_STATE in launch_target.RELOGIN_LINE.format(name="main")
    assert launch_target.SKIP_WHY["unusable"].startswith(account_registry.RELOGIN_STATE)
