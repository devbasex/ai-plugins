"""`ndf run` の AI の起動ごとのアカウント（#5857）: 起動ごとに登録簿から選び直す・上限で替え先で実行し直す・替え先が無ければ戻る時刻で止まる。

偽の claude は呼ばれたアカウントと設定のディレクトリを記録するスクリプトで、実の claude・アカウントを使わない。値はすべて偽の値。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf.adapters import claude, launch_slot
from ndf.contracts import facts
from ndf.domains.relay import account_budget, account_choice, account_decide, account_effective, accounts, plan_claude
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import account, ai, flow, login
from ndf.domains.run.outside import Failed, Outside
from ndf.domains.run.spend import Spend
from relay_children import put_book, put_usage, put_usages, register

# 偽の claude: 呼ばれたアカウントと設定のディレクトリを `FAKE_OUT` へ足し、`FAKE_LIMITED` のアカウントでは上限で、`FAKE_NO_CREDIT` のキーでは
# 残高切れ、`FAKE_SPEND_LIMIT` のキーでは費用が掛かった後に組織の支出の上限で終える
FAKE = """#!{python}
import json, os, pathlib, sys
if sys.argv[1:] == ["--version"]:
    print("2.1.330 (Claude Code)")
    sys.exit(0)
sys.stdin.read()
out = pathlib.Path(os.environ["FAKE_OUT"])
calls = json.loads(out.read_text()) if out.exists() else []
account = os.environ.get("NDF_CLAUDE_ACCOUNT")
calls.append({{"account": account, "config": os.environ.get("CLAUDE_CONFIG_DIR")}})
out.write_text(json.dumps(calls))
if account in os.environ.get("FAKE_NO_CREDIT", "").split(","):
    print(json.dumps({{"is_error": True, "api_error_status": 400, "result": "Credit balance is too low"}}))
elif account in os.environ.get("FAKE_SPEND_LIMIT", "").split(","):
    text = "API Error: 400 You have reached your specified API usage limits. You will regain access on 2027-01-01 at 00:00 UTC."
    print(json.dumps({{"is_error": True, "api_error_status": 400, "result": text, "total_cost_usd": 0.3}}))
elif account in os.environ.get("FAKE_LIMITED", "").split(","):
    print(json.dumps({{"is_error": True, "api_error_status": 429, "result": "You've hit your limit"}}))
else:
    print(json.dumps({{"result": json.dumps({{"findings": []}}), "total_cost_usd": 0.1}}))
"""
SCHEMA = "workflow/run/review.schema.json"
# 止めた AI（起動したが結果を読めずに終わった）
KILLED = claude.ClaudeReply.failed("", "claude が終了コード -15 で終えた")._replace(launched=True)


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """偽の claude を PATH の先頭に置き、起動の口（学習の設定・スロット・CLI のバージョン）を通す。呼ばれた記録のパスを返す。"""

    @contextlib.contextmanager
    def gate(agent, *, cwd=None, env=None, wait=None, ensure=True):
        yield {}

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    monkeypatch.setattr(claude, "relay_checks", plan_claude)  # エントリポイントが差し込む中継の確かめ
    monkeypatch.setattr(launch_slot, "gate", gate)
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")
    # 管理の設定は一時ディレクトリから読ませる（動かすマシンの /etc に管理の設定があると、API キーが候補から外れる）
    monkeypatch.setattr(account_effective, "MANAGED_FILES", (tmp_path / "etc" / "managed-settings.json",))
    monkeypatch.setattr(account_effective, "MANAGED_DIR", tmp_path / "etc" / "managed-settings.d")
    for name in (*facts.ids("env", child="account-drop"), "NDF_ACCOUNTS_DIR", "NDF_CLAUDE_ACCOUNT", "NDF_RELAY_SESSION", "NDF_RELAY_PIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", f"{bin_dir}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("FAKE_OUT", str(tmp_path / "calls.json"))
    (tmp_path / "work").mkdir()
    return tmp_path / "calls.json"


def _calls(out: Path) -> list[dict]:
    return json.loads(out.read_text()) if out.exists() else []


def _review(tmp_path: Path, outside: Outside):
    return outside.review("p", tmp_path / "work", {"seconds": 30}, SCHEMA)


def test_中継の外では登録簿から選ばず_起動したときの環境で起動する(tmp_path: Path, fake: Path) -> None:
    got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert got.account is None and [c["account"] for c in _calls(fake)] == [None]
    assert _calls(fake)[0]["config"] == str(tmp_path / "claude")
    assert (got.spent.usd, got.spent.metered_usd) == (0.1, 0.0)  # ログインで起動した呼び出しは、従量で払った額に数えない（#6351）


def test_途中で中継がアカウントを切り替えると_次の起動から新しいアカウントを使う(tmp_path: Path, fake: Path) -> None:
    register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 10)
    put_usage(tmp_path, "work2", 50)
    outside = Outside(tmp_path, "o/r", "Read")

    first = _review(tmp_path, outside)
    put_usage(tmp_path, "work1", 100)  # 中継が work1 を上限として外し、work2 へ替えた
    second = _review(tmp_path, outside)

    assert (first.account, second.account) == ("work1", "work2")
    store = reg.store_dir({"CLAUDE_CONFIG_DIR": str(tmp_path / "claude")})
    assert [c["config"] for c in _calls(fake)] == [str((store / "work1").absolute()), str((store / "work2").absolute())]


def test_呼び出しごとに_7日のリセットの早いアカウントから使い切る(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "early", "late")
    now = time.time()
    put_usages(store, [account_decide.Usage("early", 90.0, 0.0, 90.0, None, False)])  # 7 日 90%
    put_usages(store, [account_decide.Usage("late", 10.0, 0.0, 10.0, None, False)])  # 7 日 10%
    _reset_in(store, "early", now + 3 * 3600)  # 3 時間後にリセット
    _reset_in(store, "late", now + 5 * 86400)  # 5 日後にリセット

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read")).account == "early"


def _reset_in(store: Path, name: str, at: float) -> None:
    """取得の記録の 7 日の窓のリセットの時刻を `at` に書き換える。"""
    path = accounts.fetch_path(store, name, "g1")
    rec = json.loads(path.read_text())
    rec["windows"]["seven_day"]["resets_at"] = at
    path.write_text(json.dumps(rec))


def test_明示の名前のアカウントで起動する(tmp_path: Path, fake: Path) -> None:
    register(tmp_path, "work1", "work2")

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read", account="work2")).account == "work2"


def test_明示の名前でも_上限とみなす値に達したアカウントは選ばず_ほかのアカウントで起動する(tmp_path: Path, fake: Path) -> None:
    # #6653: ndf run --account で名指ししても、上限とみなす値（98%）に達したアカウントでは起動しない
    register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 10)
    put_usage(tmp_path, "work2", 98)

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read", account="work2")).account == "work1"
    assert [c["account"] for c in _calls(fake)] == ["work1"]


def test_明示の名前で起動できなければ_見ている設定のディレクトリを添えて止まる(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "work1")

    with pytest.raises(Failed) as stop:
        _review(tmp_path, Outside(tmp_path, "o/r", "Read", account="nobody"))

    assert str((store / "nobody").absolute()) in stop.value.reason and _calls(fake) == []


def test_利用上限の失敗で_替え先で実行し直して進む(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 10)
    put_usage(tmp_path, "work2", 50)
    monkeypatch.setenv("FAKE_LIMITED", "work1")
    outside = Outside(tmp_path, "o/r", "Read")

    got = _review(tmp_path, outside)

    assert got.account == "work2" and [c["account"] for c in _calls(fake)] == ["work1", "work2"]


def test_替え先が無ければ_上限が戻る時刻を添えて止まる(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    register(tmp_path, "work1")
    put_usage(tmp_path, "work1", 10)
    monkeypatch.setenv("FAKE_LIMITED", "work1")

    with pytest.raises(Failed) as stop:
        _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert "work1 が利用上限に当たり" in stop.value.reason and "上限が戻るのは" in stop.value.reason


def test_使ったアカウントを工程と一緒に記録に残す(tmp_path: Path) -> None:
    job = flow.Job(1, tmp_path, tmp_path, Outside(tmp_path, "o/r", "Read"), {**flow.first_record(1), "step": "implement"})

    job.charge(Spend(0.5), "work2")
    job.charge(Spend(0.25))

    assert job.data["accounts"] == [{"step": "implement", "account": "work2"}] and job.data["usd"] == 0.75


def test_どのアカウントも上限なら起動せず_最も早く戻る時刻を添えて止まる(tmp_path: Path, fake: Path) -> None:
    register(tmp_path, "work1")
    put_usage(tmp_path, "work1", 100)  # 1 時間後に解ける 5 時間の窓が上限

    with pytest.raises(Failed) as stop:
        _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert "work1 が利用上限に当たり" in stop.value.reason and "分からない" not in stop.value.reason and _calls(fake) == []


def test_上限でないアカウントが起動の前の確かめで外れたら_上限でなく外れた名前と理由で止まる(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 100)
    put_usage(tmp_path, "work2", 10)
    (store / "work2" / "projects").mkdir()  # 共有の projects でない実体で、起動の前の確かめに外れる

    with pytest.raises(Failed) as stop:
        _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    reason = stop.value.reason
    assert "利用上限" not in reason and "work2（" in reason and "projects" in reason and _calls(fake) == []


def test_projects_がリンク切れのアカウントは_起動の前に共有の_projects_へ付け替えて使う(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "work1")
    (store / "work1" / "projects").symlink_to(tmp_path / "gone" / "projects")  # 無い場所を指す（#6383）

    got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    projects = store / "work1" / "projects"
    assert got.account == "work1" and [c["account"] for c in _calls(fake)] == ["work1"]
    assert projects.resolve() == (tmp_path / "claude" / "projects").resolve() and os.access(projects, os.W_OK)


@pytest.mark.skipif(os.geteuid() == 0, reason="root は書けない権限のディレクトリにも symlink を張れる")
def test_projects_を直せないアカウントは使わず_名前と理由を出して別のアカウントで起動する(
    tmp_path: Path, fake: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 10)
    put_usage(tmp_path, "work2", 50)
    broken = store / "work1"
    (broken / "projects").symlink_to(tmp_path / "gone" / "projects")
    broken.chmod(0o500)  # 付け替えられない
    try:
        got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))
    finally:
        broken.chmod(0o700)

    assert got.account == "work2" and [c["account"] for c in _calls(fake)] == ["work2"]
    told = capsys.readouterr().err
    assert "work1 を使わない" in told and "設定ディレクトリへ書けない" in told


@pytest.mark.skipif(os.geteuid() == 0, reason="root は書けない権限のディレクトリにも symlink を張れる")
def test_projects_を直せないアカウントしか無ければ_起動せず名前と理由で止まる(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "work1")
    broken = store / "work1"
    (broken / "projects").symlink_to(tmp_path / "gone" / "projects")
    broken.chmod(0o500)
    try:
        with pytest.raises(Failed) as stop:
            _review(tmp_path, Outside(tmp_path, "o/r", "Read"))
    finally:
        broken.chmod(0o700)

    assert "work1（" in stop.value.reason and "設定ディレクトリへ書けない" in stop.value.reason and _calls(fake) == []


# NOTE: 現状固定（#6414 のリファクタリングの前の出力）。この呼び出しで使えなかった起動先（skip）と明示の名前の組み合わせ。
@pytest.mark.parametrize(
    ("wanted", "skip", "expected"),
    [
        (None, set(), "work1"),
        (None, {"work1"}, "work2"),
        (None, {"work1", "work2"}, None),
        ("work2", {"work1"}, "work2"),
        ("work1", {"work1"}, "Unusable"),
    ],
)
def test_現状固定_使えなかった起動先を外し_明示の名前と合わせて選ぶ(tmp_path: Path, fake: Path, wanted, skip, expected) -> None:
    register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 10)
    put_usage(tmp_path, "work2", 50)

    got = account.pick_account(dict(os.environ), tmp_path / "work", [], wanted, frozenset(skip))

    shown = type(got).__name__ if isinstance(got, account.Unusable) else getattr(got, "name", got)
    assert shown == expected


def test_CLAUDE_CONFIG_DIR_がアカウントのディレクトリを指し共有の変数が無くても_共有の登録簿から選ぶ(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 100)
    put_usage(tmp_path, "work2", 0)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(store / "work1"))  # #5903 の避け方で常駐サービスに渡した値

    got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert got.account == "work2" and [c["config"] for c in _calls(fake)] == [str((store / "work2").absolute())]


# `--detached` の始める前のログインの確かめ（#5903）: 登録簿があれば AI の起動で使うつもりのアカウントで確かめる


def _service_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """常駐サービスと同じ環境: `CLAUDE_CONFIG_DIR` が無く、`~/.claude`（`<tmp>/claude` を指す）を見る。`~/.claude` を返す。"""
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "claude").mkdir(exist_ok=True)
    (home / ".claude").symlink_to(tmp_path / "claude")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home / ".claude"


def _auth_status(seen: list, logged_in: Path) -> object:
    """偽の `claude auth status`: 見た設定のディレクトリを `seen` へ足し、`logged_in` の下のディレクトリだけログイン済みと回答する。"""

    def run(cmd, env, **kw):
        config = Path(env.get("CLAUDE_CONFIG_DIR") or Path(env["HOME"]) / ".claude")
        seen.append(config)
        ok = config.resolve().is_relative_to(logged_in.resolve())
        return SimpleNamespace(stdout=json.dumps({"loggedIn": ok, "configDirectory": str(config)}), returncode=0)

    return run


def test_detached_のログインの確かめは_登録簿のアカウントで行い_既定のログインが無くても始める(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = register(tmp_path, "work1")
    _service_home(tmp_path, monkeypatch)
    seen: list = []

    got = login.account_login_problem(dict(os.environ), tmp_path / "work", None, _auth_status(seen, store))

    assert got is None and [p.resolve() for p in seen] == [(store / "work1").resolve()]


def test_detached_のログインの確かめは_登録簿のどのアカウントも使えなければ理由を返して止まる(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = register(tmp_path, "work1")
    (store / "work1" / reg.ACCOUNT_FILE).write_text(
        json.dumps({"name": "work1", "email": "work1@example.com", "needs_relogin": True, "generation": "g1"})
    )
    _service_home(tmp_path, monkeypatch)

    got = login.account_login_problem(dict(os.environ), tmp_path / "work", None, _auth_status([], store))

    assert got is not None and login.NO_ACCOUNT in got and "ログインしていない" in got


def test_detached_のログインの確かめは_選んだアカウントがログインしていなければ名前を添えて止まる(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(tmp_path, "work1")
    _service_home(tmp_path, monkeypatch)

    got = login.account_login_problem(dict(os.environ), tmp_path / "work", None, _auth_status([], tmp_path / "nowhere"))

    assert got is not None and "work1" in got and "ログインしていない" in got


def test_detached_のログインの確かめは_登録簿が無ければ起動したときの環境で行う(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_claude = _service_home(tmp_path, monkeypatch)
    seen: list = []

    assert login.account_login_problem(dict(os.environ), tmp_path / "work", None, _auth_status(seen, home_claude)) is None
    assert seen == [home_claude]
    stopped = login.account_login_problem(dict(os.environ), tmp_path / "work", None, _auth_status([], tmp_path / "nowhere"))
    assert stopped == login.login_problem(dict(os.environ), _auth_status([], tmp_path / "nowhere"))


# ---------------------------------------------------------------- 登録簿の API キー（#5935）


def _put_key(store: Path, left: float, days: float = 1.0) -> account_budget.Grant:
    """付与 100 ドルのうち `left` ドルが残り、`days` 日後に期限が切れる API キー `key-main`。消費は読み終えたキャッシュで渡す。"""
    now = time.time()
    grant = account_budget.Grant(100.0, float(int(now - 86400)), float(int(now + days * 86400)))
    put_book(store)
    book = reg.read_book(store)
    book["orgs"] = {"acme": {"admin_key": "fake-admin-key"}}
    book["keys"]["key-main"].update(org="acme", api_key_id="apikey_fake", grants=[grant.row()])
    reg.write(reg.book_path(store), book)
    saved = {"key": ["apikey_fake", grant.start], "at": now, "usd": 100.0 - left, "until": now}
    path = store / account_budget.COSTS_DIR / "key-main.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(saved))
    return grant


def _with_key(tmp_path: Path, left: float, days: float = 1.0) -> Path:
    """7 日のリセットが 5 日後のアカウント `work1` と、API キー `key-main`。"""
    store = register(tmp_path, "work1")
    put_usages(store, [account_decide.Usage("work1", 10.0, 0.0, time.time() + 5 * 86400, None, False)])
    put_usage(tmp_path, "work1", 10, 10)
    _reset_in(store, "work1", time.time() + 5 * 86400)
    _put_key(store, left, days)
    return store


def test_有効期限の近いAPIキーを_7日のリセットの遅いアカウントより先に使い_費用を記録する(tmp_path: Path, fake: Path) -> None:
    store = _with_key(tmp_path, left=90.0)

    got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert got.account == "key:key-main" and [c["account"] for c in _calls(fake)] == ["key:key-main"]
    assert json.loads((store / account_budget.COSTS_DIR / "key-main.jsonl").read_text())["usd"] == 0.1


@pytest.mark.parametrize(("left", "days"), [(12.0, 1.0), (90.0, 6.0)])  # 残り 12 − 余裕 10 に見込み 5 が入らない・期限が遅い
def test_残りに入らないか期限の遅いAPIキーより_アカウントを先に使う(tmp_path: Path, fake: Path, left: float, days: float) -> None:
    _with_key(tmp_path, left, days)

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read")).account == "work1"


def test_残高切れのエラーでキーを有効期限まで外し_アカウントで実行し直す(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _with_key(tmp_path, left=90.0)
    monkeypatch.setenv("FAKE_NO_CREDIT", "key:key-main")
    outside = Outside(tmp_path, "o/r", "Read")

    assert [_review(tmp_path, outside).account for _ in range(2)] == ["work1", "work1"]
    assert [c["account"] for c in _calls(fake)] == ["key:key-main", "work1", "work1"]
    row = reg.read_book(store)["keys"]["key-main"]
    assert row["spent_until"] == row["grants"][0]["expires_at"]


def test_費用が掛かった後に組織の支出の上限に当たったキーの呼び出しは_アカウントで実行し直す(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _with_key(tmp_path, left=90.0)
    monkeypatch.setenv("FAKE_SPEND_LIMIT", "key:key-main")

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read")).account == "work1"
    assert [c["account"] for c in _calls(fake)] == ["key:key-main", "work1"]
    assert json.loads((store / account_budget.COSTS_DIR / "key-main.jsonl").read_text())["usd"] == 0.3


@pytest.mark.parametrize("limited", [False, True])
def test_現状固定_使えなかったキーの費用を_替え先の回答にも停止にも足す(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, limited: bool
) -> None:
    """キーの次にアカウント `work1` を選ぶ。`work1` も上限なら、替え先が無くて止まる。`skip` は選び直しに渡した起動先。"""
    tried: list[set[str]] = []
    targets = [ai.account.Chosen("key:key-main", {}), ai.account.Chosen("work1", {}), None]

    def pick(_environ, _cwd, _argv, _wanted, skip):
        tried.append(set(skip))
        return targets[len(tried) - 1]

    def launch(_call, _prompt, _seconds, _cwd, _launch, picked):
        if picked.key or limited:
            failed = claude.ClaudeReply.failed("", "上限", failure=claude.Failure.USAGE_LIMIT)
            return failed._replace(launched=True, cost=0.3 if picked.key else 0.0, account=picked.name)
        return claude.ClaudeReply(True, {"findings": []}, "", 0.1, launched=True, account=picked.name)

    monkeypatch.setattr(ai.account, "pick_account", pick)
    monkeypatch.setattr(ai.account, "settle_key", lambda *_args: True)
    monkeypatch.setattr(ai.account, "limited", lambda _environ, name: ai.account.Unusable(f"{name} が上限", {}))
    monkeypatch.setattr(ai, "_launch", launch)
    outside = Outside(tmp_path, "o/r", "Read")

    if limited:
        with pytest.raises(Failed, match="work1 が上限") as stop:
            _review(tmp_path, outside)
        spent = stop.value.spent
    else:
        spent = _review(tmp_path, outside).spent

    assert (round(spent.usd, 6), spent.metered_usd) == (0.3 if limited else 0.4, 0.3)
    assert tried == [set(), {"key:key-main"}, *([{"key:key-main", "work1"}] if limited else [])]


def test_アカウントが上限に当たり替え先が無ければ_APIキーで続ける(tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _with_key(tmp_path, left=90.0, days=6.0)
    monkeypatch.setenv("FAKE_LIMITED", "work1")

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read")).account == "key:key-main"


def test_どのアカウントも上限なら_残りを数えられない_APIキーで起動する(tmp_path: Path, fake: Path) -> None:
    store = register(tmp_path, "work1")
    put_usage(tmp_path, "work1", 100)
    put_book(store)  # 付与の無いキー。残りを数えられないので復帰先にだけ使う

    assert _review(tmp_path, Outside(tmp_path, "o/r", "Read")).account == "key:key-main"


@pytest.mark.parametrize(
    ("reply", "detail", "spent"),
    [
        (claude.ClaudeReply(False, None, "", 0.2, error="落ちた"), "AI の呼び出しに失敗した: 落ちた", (0.2, 0.0, None)),
        (claude.ClaudeReply(True, {"x": 1}, "x", 0.2), "AI の回答が決まった形でない: x", (0.2, 0.0, None)),
        # 止めて結果を読めなかった呼び出しは、方針の 1 回の見込みの額で数え、トークンは読めなかった呼び出しに数える
        (KILLED, "AI の呼び出しに失敗した: claude が終了コード -15 で終えた", (5.0, 5.0, None)),
    ],
)
def test_AI_の失敗と形の違う回答は_費用を添えて止まる(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, reply: claude.ClaudeReply, detail: str, spent: tuple
) -> None:
    monkeypatch.setattr(ai, "_launch", lambda *_args: reply)
    with pytest.raises(Failed) as caught:
        _review(tmp_path, Outside(tmp_path, "o/r", "Read"))
    failed = caught.value
    assert (str(failed), (failed.spent.usd, failed.spent.estimated_usd, failed.account)) == (detail, spent)
    assert failed.spent.unread == (reply is KILLED)


@pytest.mark.parametrize(("name", "paid"), [("key:key-main", 0.2), (reg.METERED, 0.2), ("work1", 0.0)])
def test_API_キーか_Bedrock_で流した分だけ_従量で払った額としてドルを残す(
    tmp_path: Path, fake: Path, monkeypatch: pytest.MonkeyPatch, name: str, paid: float
) -> None:
    """API キー（`key:<名前>`）と従量の接続（Bedrock の `metered`）の呼び出しは、払った額をドルで残す。サブスクリプションのアカウントは 0（#6351）。"""
    reply = claude.ClaudeReply(True, {"findings": []}, "", 0.2, launched=True, account=name)
    monkeypatch.setattr(ai.account, "pick_account", lambda *_args: ai.account.Chosen(name, {}))
    monkeypatch.setattr(ai.account, "settle_key", lambda *_args: False)
    monkeypatch.setattr(ai, "_launch", lambda *_args: reply)

    got = _review(tmp_path, Outside(tmp_path, "o/r", "Read"))

    assert (got.spent.usd, got.spent.metered_usd) == (0.2, paid)
