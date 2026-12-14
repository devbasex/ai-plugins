"""API キーの付与の予算（#5935）: 残りの計算・付与と残高切れの期限・管理用のサインインと登録簿・一覧の表示。

組織の API は `httpx` の転送の差し替え、`ant` は PATH に置く偽のスクリプトで、実の API・資格情報を使わない。値はすべて偽の値。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
import pytest
from ndf.domains.relay import account_budget as budget
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import cli
from ndf.domains.relay.account_metered import MeteredError
from relay_children import KEY_MAIN, put_book, register

NOW = 1_800_000_000.0  # 正時
DAY = 86400.0
KEY_ID = "apikey_fake_1"
# 偽の ant: サインインは認可の URL を出してコードを標準入力から読み、プロファイルを保存する。トークンはサインインの後だけ出す
FAKE_ANT = """#!{python}
import os, pathlib, sys
args = sys.argv[1:]
home = pathlib.Path(os.environ["ANTHROPIC_CONFIG_DIR"])
profile = home / args[args.index("--profile") + 1]
if args[:2] == ["auth", "login"]:
    assert "--no-browser" in args and "--admin" in args
    print("https://platform.claude.com/oauth/authorize?fake=1", file=sys.stderr, flush=True)
    if os.read(0, 100).strip() != b"fake-code":
        sys.exit(1)
    home.mkdir(parents=True, exist_ok=True)
    profile.write_text("signed-in")
elif args[:2] == ["auth", "print-credentials"]:
    if not profile.exists():
        sys.exit(1)
    print("fake-admin-token")
"""


class Org:
    """偽の組織の API。`cents` は期間ごとの消費（セント）、`refreshed` は `data_refreshed_at`、`status` は応答の HTTP の状態。"""

    def __init__(self, cents: float = 0.0, refreshed: float | None = NOW, status: int = 200) -> None:
        self.cents, self.refreshed, self.status = cents, refreshed, status
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.path == "/v1/messages":  # 登録の前のキーの確かめ
            return httpx.Response(200, json={})
        if request.url.path.endswith("/api_keys"):
            hints = {"apikey_other": "sk-ant-api03-zzz...zzzz", KEY_ID: f"{KEY_MAIN[:16]}...{KEY_MAIN[-4:]}"}
            return httpx.Response(
                self.status, json={"data": [{"id": i, "partial_key_hint": h} for i, h in hints.items()], "has_more": False}
            )
        at = None if self.refreshed is None else reg.iso_utc(self.refreshed)
        rows = [{"cost": {"amount": str(self.cents), "currency": "USD"}}]
        return httpx.Response(self.status, json={"data": rows, "data_refreshed_at": at, "has_more": False, "next_page": None})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def _linked(tmp_path: Path, *grants: budget.Grant) -> Path:
    """付与と Admin API キーを結び付けたキー `key-main` の登録簿。"""
    store = tmp_path / "store"
    put_book(store)
    book = reg.read_book(store)
    book["orgs"] = {"acme": {"admin_key": "fake-admin-key"}}
    book["keys"]["key-main"].update(org="acme", api_key_id=KEY_ID, grants=[g.row() for g in grants])
    reg.write(reg.book_path(store), book)
    return store


GRANT = budget.Grant(100.0, NOW - 2 * DAY, NOW + 5 * DAY)


def _one(store: Path, org: Org, now: float = NOW) -> budget.Budget:
    (got,) = budget.budgets(store, {}, now, org.transport)
    return got


def test_残りは付与からAnalytics_APIの消費とそれより後のNDFの記録を引いた額(tmp_path: Path) -> None:
    store = _linked(tmp_path, GRANT)
    budget.spend(store, "key-main", 9.0, NOW - 3 * 3600)  # Analytics API の値に入っている分
    budget.spend(store, "key-main", 2.5, NOW - 1800)
    org = Org(cents=4000.0, refreshed=NOW - 3600)

    got = _one(store, org)

    assert (got.state, got.left, got.room, got.fits) == (budget.READY, 57.5, 47.5, True)  # 付与の 1 割は使わない
    asked = org.seen[0]
    assert asked.headers["x-api-key"] == "fake-admin-key" and asked.url.params["api_key_ids[]"] == KEY_ID


def test_見込みの費用が余裕と同時に動く呼び出しを引いた残りに入らなければ選ばない(tmp_path: Path) -> None:
    store = _linked(tmp_path, GRANT)
    org = Org(cents=8200.0)  # 残り 18 − 余裕 10 = 8 ドル。1 回の見込みは 5 ドル

    assert _one(store, org).fits
    with budget.holding_key(store, "key-main"):
        assert not _one(store, org).fits
    assert _one(store, org).fits


def test_31日を超える期間は分けて読み_まだ集計の無い期間で止める(tmp_path: Path) -> None:
    long = budget.Grant(100.0, NOW - 40 * DAY, NOW + DAY)
    org = Org(cents=1000.0, refreshed=NOW)
    assert _one(_linked(tmp_path, long), org).left == 80.0 and len(org.seen) == 2

    unread = Org(refreshed=None)
    store = _linked(tmp_path / "fresh", GRANT)
    budget.spend(store, "key-main", 3.0, NOW - DAY)
    assert _one(store, unread).left == 97.0  # 集計がまだ無ければ NDF の記録だけで数える


def test_残高切れのキーは有効期限まで外れ_次の付与で戻る(tmp_path: Path) -> None:
    store = _linked(tmp_path, GRANT)

    budget.mark_spent(store, "key-main", NOW)

    row = reg.read_book(store)["keys"]["key-main"]
    assert budget.is_spent(row, NOW) and budget.is_spent(row, GRANT.end - 1) and not budget.is_spent(row, GRANT.end)
    assert _one(store, Org()).state == budget.SPENT
    budget.add_grant(store, "key-main", budget.Grant(50.0, NOW - 1, NOW + 9 * DAY))
    assert _one(store, Org()).state == budget.READY


def test_期限を過ぎて次の付与が無ければ外れ_登録を促す(tmp_path: Path) -> None:
    store = _linked(tmp_path, GRANT)
    got = _one(store, Org(), GRANT.end)

    assert got.state == budget.EXPIRED and not got.fits
    (line,) = budget.notes([got])
    assert "次の付与" in line and budget.local_notes(store, GRANT.end) == [line]


def test_管理用の資格情報が切れたキーは並びから外れ_サインインし直しを促す(tmp_path: Path) -> None:
    store = _linked(tmp_path, GRANT)
    got = _one(store, Org(status=401))

    assert got.state == budget.NO_ADMIN and not got.fits
    assert "api-key-admin key-main" in budget.notes([got])[0] and budget.local_notes(store, NOW) == budget.notes([got])
    assert _one(store, Org(status=500)).state == budget.UNREAD  # 一時的な失敗は促さない
    assert _one(store, Org()).state == budget.READY


@pytest.mark.parametrize("given", [("100", None, None), ("x", "2027-01-01", "2027-02-01"), ("100", "2027-02-01", "2027-01-01")])
def test_付与の欠けと形の誤りは断る(given: tuple) -> None:
    with pytest.raises(MeteredError):
        budget.parse_grant(*given)


# ---------------------------------------------------------------- CLI: 登録 → 管理用のサインイン → 登録簿 → 一覧


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """アカウント `work1` の登録簿・偽の ant を先頭に置いた PATH・キーのファイル（`<tmp>/key`）。登録簿のパスを返す。"""
    store = register(tmp_path, "work1")
    for name in ("NDF_ACCOUNTS_DIR", "NDF_SHARED_CONFIG_DIR", "NDF_SUPERVISE_CLAUDE_FALLBACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    (tmp_path / "key").write_text(KEY_MAIN + "\n")
    return store


def _put_ant(tmp_path: Path) -> None:
    exe = tmp_path / "bin" / "ant"
    exe.parent.mkdir()
    exe.write_text(FAKE_ANT.format(python=sys.executable))
    exe.chmod(0o755)


def _serve(monkeypatch: pytest.MonkeyPatch, org: Org) -> None:
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: (request.read(), org(request))[1])


def _add_key(tmp_path: Path, code: bytes = b"fake-code\n") -> int:
    """付与つきで登録する。標準入力は、認可のコードを書いたパイプにする。"""
    read, write = os.pipe()
    os.write(write, code)
    os.close(write)
    kept = os.dup(0)
    os.dup2(read, 0)
    try:
        return cli.main(
            ["account", "add-api-key", "key-main", "--account", "work1", "--key-file", str(tmp_path / "key"), "--org", "acme"]
            + ["--grant", "100", "--granted-at", "2026-01-01T00:00:00Z", "--expires-at", "2099-01-01T00:00:00Z"]
        )
    finally:
        os.dup2(kept, 0)
        os.close(kept)
        os.close(read)


def test_登録の後に管理用のサインインが続き_登録簿にapi_key_idと組織のプロファイルが書かれる(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture
) -> None:
    _put_ant(tmp_path)
    org = Org()
    _serve(monkeypatch, org)

    assert _add_key(tmp_path) == 0

    out, err = capfd.readouterr()
    book = reg.read_book(home)
    row = book["keys"]["key-main"]
    assert "https://platform.claude.com/oauth/authorize" in err
    assert (row["org"], row["api_key_id"], book["orgs"]) == ("acme", KEY_ID, {"acme": {"profile": "ndf-admin-acme"}})
    assert row["grants"][0]["usd"] == 100.0 and book["use"] == "near-limit"
    assert org.seen[-1].headers["authorization"] == "Bearer fake-admin-token"
    assert KEY_MAIN not in out + err and "fake-admin-token" not in out + err
    assert _add_key(tmp_path, b"") == 0  # 同じ組織はサインインを使い回す（コードを聞かない）


def test_サインインできなければキーは登録したまま続きの手順を案内する(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture
) -> None:
    _put_ant(tmp_path)
    _serve(monkeypatch, Org())

    assert _add_key(tmp_path, b"wrong\n") == 0

    assert "api-key-admin key-main" in capfd.readouterr().out and "org" not in reg.read_book(home)["keys"]["key-main"]


def test_antが無ければ導入の手順と出典を示し_同意が無ければ入れない(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr("shutil.which", lambda name, *a, **k: None)

    assert _add_key(tmp_path) != 0

    out = capfd.readouterr().out
    assert "--install-ant" in out and "platform.claude.com/docs" in out and not reg.book_path(home).exists()


def test_一覧に残りと期限と_サインインし直しの表示が出る(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture
) -> None:
    _put_ant(tmp_path)
    org = Org(cents=2500.0, refreshed=None)
    _serve(monkeypatch, org)
    _add_key(tmp_path)
    capfd.readouterr()

    def listed() -> tuple[dict, dict]:
        cli.main(["account", "list"])
        got = json.loads(capfd.readouterr().out.strip().splitlines()[-1])
        return next(r for r in got["items"] if r["name"] == "key-main"), got

    row, _ = listed()
    assert (row["grant_usd"], row["left_usd"], row["grant_expires_at"]) == (100.0, 75.0, "2099-01-01T00:00:00Z")

    (home / budget.COSTS_DIR / "key-main.json").unlink()
    (home / ".ant" / "ndf-admin-acme").unlink()  # サインインが切れた
    row, got = listed()
    assert row["state"] == "サインインし直しが必要" and any("api-key-admin key-main" in w for w in got["warnings"])
