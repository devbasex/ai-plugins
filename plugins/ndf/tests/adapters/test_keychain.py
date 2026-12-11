"""Keychain の項目の読み書き（`adapters/keychain.py`）のテスト。

詳細設計書（issues/issue-5138-design-detail.md）の「Keychain の読み書き」の「単体テストの観点」を縛る。`security` は
`subprocess.run` を差し替えた偽で受け、実の Keychain と子プロセスを使わない。
"""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters import keychain

ENV = {"USER": "alice"}
CONF = "/Users/alice/.ndf/accounts/work"
SERVICE = "Claude Code-credentials-fc72c893"
SECRET = '{"claudeAiOauth":{"accessToken":"fake-access-value","refreshToken":"fake-refresh-value"}}'


class FakeSecurity:
    """`subprocess.run` の代わり。呼ばれた引数と標準入力を残し、決めた順に結果を返す。"""

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, args: list[str], **kw: Any) -> subprocess.CompletedProcess:
        self.calls.append({"args": list(args), "input": kw.get("input"), "timeout": kw.get("timeout")})
        out = self.outcomes.pop(0) if self.outcomes else 0
        if isinstance(out, BaseException):
            raise out
        code, stdout = out if isinstance(out, tuple) else (out, "")
        return subprocess.CompletedProcess(args, code, stdout, "security: stderr text")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    def install(*outcomes: Any) -> FakeSecurity:
        f = FakeSecurity(*outcomes)
        monkeypatch.setattr(keychain.subprocess, "run", f)
        return f

    keychain.reset_default_keychain_path()
    yield install
    keychain.reset_default_keychain_path()


# --- 項目の名前 ---


def test_service_name_appends_the_first_8_hex_of_the_sha256() -> None:
    assert keychain.service_name(CONF) == SERVICE


def test_service_name_without_config_dir_has_no_hash() -> None:
    assert keychain.service_name(None) == "Claude Code-credentials"


def test_service_name_normalizes_to_nfc() -> None:
    nfc = "/Users/alice/アカウント/が"
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    assert keychain.service_name(nfd) == keychain.service_name(nfc) == "Claude Code-credentials-9fccaabb"


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"USER": "alice.b-c_1"}, "alice.b-c_1"),
        ({"USER": "al ice"}, "claude-code-user"),
        ({"USER": "アリス"}, "claude-code-user"),
    ],
)
def test_account_name(environ: dict[str, str], expected: str) -> None:
    assert keychain.account_name(environ) == expected


@pytest.mark.parametrize("environ", [{"USER": ""}, {}])
@pytest.mark.parametrize(
    ("login", "expected"),
    [("bob", "bob"), (None, "claude-code-user"), ("bo b", "claude-code-user")],
    ids=["login-name", "lookup-failed", "unusable-login-name"],
)
def test_account_name_without_user_uses_the_login_name(
    monkeypatch: pytest.MonkeyPatch, environ: dict[str, str], login: Optional[str], expected: str
) -> None:
    # claude と同じく USER が無いか空なら os.userInfo().username、引けないか使えない名前なら claude-code-user
    monkeypatch.setattr(keychain, "_login_name", lambda: login)
    assert keychain.account_name(environ) == expected


# --- 読む・書く・消す・有無 ---


def test_read_returns_value_without_trailing_newline(fake) -> None:
    f = fake((0, SECRET + "\n"))
    got = keychain.read(CONF, ENV, 10)
    assert (got.kind, got.value, got.code) == ("ok", SECRET, 0)
    assert f.calls[0]["args"] == [
        keychain.SECURITY,
        "find-generic-password",
        "-a",
        "alice",
        "-s",
        SERVICE,
        "-w",
    ]
    assert f.calls[0]["timeout"] == 10


def test_read_decodes_the_hex_that_security_prints_for_unprintable_values(fake) -> None:
    # security は改行や非 ASCII を含む値を、全体の小文字の 16 進で出す（keychain_find.c の do_password_item_printing）
    value = '{\n  "claudeAiOauth": {"accessToken": "fake-access-value", "note": "日本語"}\n}'
    fake((0, value.encode().hex() + "\n"))
    got = keychain.read(CONF, ENV, 10)
    assert (got.kind, got.value) == ("ok", value)


def test_read_keeps_a_printable_value_made_of_hex_digits(fake) -> None:
    # 戻したバイトがすべて印字できるなら security は 16 進で出さないので、そのまま値とする
    fake((0, "7b7d\n"))
    assert keychain.read(CONF, ENV, 10).value == "7b7d"


@pytest.mark.parametrize("out", ["ff\n", "a\x01b\n"])
def test_read_fails_on_output_it_cannot_restore(fake, out: str) -> None:
    fake((0, out))
    got = keychain.read(CONF, ENV, 10)
    assert (got.kind, got.value) == ("failed", "")


def test_result_repr_hides_the_value(fake) -> None:
    fake((0, SECRET))
    got = keychain.read(CONF, ENV, 10)
    assert "fake-access-value" not in repr(got)


class FakeKeychain:
    """`security` を真似る偽。`-i` の add の行で値を持ち、`-w` は Apple と同じ規則（印字できないバイトがあれば
    小文字の 16 進）で出す。"""

    def __init__(self) -> None:
        self.stored: Optional[bytes] = None

    def __call__(self, args: list[str], **kw: Any) -> subprocess.CompletedProcess:
        if args[1:] == ["-i"]:
            hexed = kw["input"].split('-X "', 1)[1].split('"', 1)[0]
            self.stored = bytes.fromhex(hexed)
            return subprocess.CompletedProcess(args, 0, "", "")
        assert self.stored is not None
        raw = self.stored
        out = raw.hex() if any(not 0x20 <= b <= 0x7E for b in raw) else raw.decode()
        return subprocess.CompletedProcess(args, 0, out + "\n", "")


def test_write_then_read_round_trips_a_multiline_json(monkeypatch: pytest.MonkeyPatch) -> None:
    value = '{\n  "claudeAiOauth": {"accessToken": "fake-access-value", "refreshToken": "fake-refresh-value"}\n}'
    monkeypatch.setattr(keychain.subprocess, "run", FakeKeychain())
    assert keychain.write(CONF, ENV, value, 10).kind == "ok"
    assert keychain.read(CONF, ENV, 10).value == value


def test_write_passes_hex_on_stdin_only(fake) -> None:
    f = fake(0)
    got = keychain.write(CONF, ENV, SECRET, 120)
    assert got.kind == "ok"
    call = f.calls[0]
    assert call["args"] == [keychain.SECURITY, "-i"]
    assert all("fake-access-value" not in a and SECRET.encode().hex() not in a for a in call["args"])
    assert call["input"] == f'add-generic-password -U -a "alice" -s "{SERVICE}" -X "{SECRET.encode().hex()}"\n'
    assert call["timeout"] == 120


def _payload_for(line_bytes: int) -> str:
    """改行を除いた `write` の 1 行がちょうど `line_bytes` バイトになる、ASCII の資格情報。"""
    head = len(f'add-generic-password -U -a "alice" -s "{SERVICE}" -X ""'.encode())
    hex_len = line_bytes - head
    assert hex_len % 2 == 0
    return "x" * (hex_len // 2)


def test_line_at_the_limit_is_passed(fake) -> None:
    payload = _payload_for(keychain.LINE_LIMIT)
    assert keychain.line_fits(CONF, ENV, payload)
    f = fake(0)
    assert keychain.write(CONF, ENV, payload, 10).kind == "ok"
    assert len(f.calls[0]["input"].rstrip("\n").encode()) == keychain.LINE_LIMIT


def test_line_over_the_limit_is_too_long_without_security(fake) -> None:
    # 16 進は 2 文字ずつ増えるので、上限を 1 バイト越える行はアカウント名を 1 文字長くして作る
    payload = _payload_for(keychain.LINE_LIMIT)
    longer = {"USER": "alicex"}
    assert not keychain.line_fits(CONF, longer, payload)
    f = fake(0)
    assert keychain.write(CONF, longer, payload, 10).kind == "too_long"
    assert f.calls == []


def test_line_fits_does_not_start_security(fake) -> None:
    f = fake(0)
    assert keychain.line_fits(CONF, ENV, SECRET)
    assert f.calls == []


DELETE = [keychain.SECURITY, "delete-generic-password", "-a", "alice", "-s", SERVICE]


def test_delete_removes_the_primary_key_item(fake) -> None:
    f = fake(0)
    assert keychain.delete(CONF, ENV, 120).kind == "ok"
    assert [c["args"] for c in f.calls] == [DELETE]


def test_delete_treats_a_missing_item_as_deleted_without_retrying_by_service(fake) -> None:
    # サービス名だけで実行し直すと、ハッシュが一致した別の設定ディレクトリの項目まで消しうる（決定 4・9）
    f = fake(44)
    got = keychain.delete(CONF, ENV, 120)
    assert (got.kind, got.code) == ("ok", 44)
    assert [c["args"] for c in f.calls] == [DELETE]
    assert f.calls[0]["timeout"] == 120


@pytest.mark.parametrize(
    "call",
    [
        lambda e: keychain.read(CONF, e, 10),
        lambda e: keychain.write(CONF, e, SECRET, 10),
        lambda e: keychain.delete(CONF, e, 10),
    ],
    ids=["read", "write", "delete"],
)
@pytest.mark.parametrize("environ", [{"USER": "al ice"}, {"USER": 'a"b'}, {}])
def test_an_unusable_user_names_the_fallback_account(fake, monkeypatch: pytest.MonkeyPatch, call: Any, environ: dict[str, str]) -> None:
    monkeypatch.setattr(keychain, "_login_name", lambda: None)
    f = fake((0, "v\n"))
    assert call(environ).kind == "ok"
    sent = f.calls[0]["input"] or ""
    assert "claude-code-user" in [*f.calls[0]["args"], *sent.split('"')]


def test_delete_returns_other_failures(fake) -> None:
    f = fake(36)
    assert keychain.delete(CONF, ENV, 120).kind == "locked"
    assert len(f.calls) == 1


def test_no_time_left_does_not_start_security(fake) -> None:
    f = fake(0)
    got = keychain.delete(CONF, ENV, 0)
    assert (got.kind, got.code) == ("timeout", None)
    assert f.calls == []


@pytest.mark.parametrize(("code", "kind"), [(0, "ok"), (44, "not_found"), (36, "locked")])
def test_exists_looks_up_by_service_only(fake, code: int, kind: str) -> None:
    f = fake(code)
    assert keychain.exists(CONF, ENV, 120).kind == kind
    assert f.calls[0]["args"] == [keychain.SECURITY, "find-generic-password", "-s", SERVICE]


MARK = "ab" * 16


@pytest.mark.parametrize(("code", "kind"), [(0, "ok"), (44, "ok"), (36, "locked")])
def test_delete_with_a_mark_selects_the_item_by_service_and_identifier_in_one_call(fake, code: int, kind: str) -> None:
    # security は -a と -s がそろうと -G を検索の条件から外す（Apple の keychain_find.c）。-a を渡さず識別子で選ぶ
    f = fake(code)
    assert keychain.delete(CONF, ENV, 120, mark=MARK).kind == kind
    assert [c["args"] for c in f.calls] == [[keychain.SECURITY, "delete-generic-password", "-s", SERVICE, "-G", MARK]]


@pytest.mark.parametrize(("code", "found"), [(0, True), (44, False)])
def test_deleted_tells_a_found_and_deleted_item_from_a_missing_one(fake, code: int, found: bool) -> None:
    fake(code)
    assert keychain.deleted(keychain.delete(CONF, ENV, 120, mark=MARK)) is found


@pytest.mark.parametrize(("code", "kind"), [(0, "ok"), (44, "not_found"), (36, "locked")])
def test_present_looks_up_the_primary_key_item_without_the_value(fake, code: int, kind: str) -> None:
    f = fake((code, "attributes"))
    got = keychain.present(CONF, ENV, 120)
    assert (got.kind, got.value) == (kind, "")
    assert f.calls[0]["args"] == [keychain.SECURITY, "find-generic-password", "-a", "alice", "-s", SERVICE]


def test_exists_with_a_mark_selects_the_item_by_service_and_identifier(fake) -> None:
    f = fake(44)
    assert keychain.exists(CONF, ENV, 120, mark=MARK).kind == "not_found"
    assert f.calls[0]["args"] == [keychain.SECURITY, "find-generic-password", "-s", SERVICE, "-G", MARK]


# --- 結果の種類（決定 8 の表） ---


@pytest.mark.parametrize(
    ("outcome", "kind", "code"),
    [
        (36, "locked", 36),
        (128, "denied", 128),
        (51, "denied", 51),
        (44, "not_found", 44),
        (1, "failed", 1),
        (OSError("no such file"), "unavailable", None),
    ],
)
def test_outcomes_map_to_kinds(fake, outcome: Any, kind: str, code: Optional[int]) -> None:
    fake(outcome)
    got = keychain.read(CONF, ENV, 10)
    assert (got.kind, got.code, got.value) == (kind, code, "")


def test_timeout_reports_the_limit(fake) -> None:
    fake(subprocess.TimeoutExpired(cmd="security", timeout=10))
    got = keychain.read(CONF, ENV, 10)
    assert (got.kind, got.code, got.seconds) == ("timeout", None, 10)


def test_stderr_is_not_kept(fake) -> None:
    fake(1)
    got = keychain.write(CONF, ENV, SECRET, 10)
    assert "stderr" not in repr(got) and got.value == ""


# --- 既定の Keychain のパス ---


def test_default_keychain_path_strips_quotes_and_is_kept(fake) -> None:
    f = fake((0, '    "/Users/alice/Library/Keychains/login.keychain-db"\n'))
    first = keychain.default_keychain_path(10, 60)
    second = keychain.default_keychain_path(10, 60)
    assert str(first) == str(second) == "/Users/alice/Library/Keychains/login.keychain-db"
    assert [c["args"] for c in f.calls] == [[keychain.SECURITY, "default-keychain", "-d", "user"]]


def test_default_keychain_path_waits_before_retrying(fake, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(keychain.time, "monotonic", lambda: now[0])
    f = fake(36, (0, ""), (0, '"/k.keychain-db"'))
    assert keychain.default_keychain_path(10, 60) is None
    now[0] += 59
    assert keychain.default_keychain_path(10, 60) is None
    assert len(f.calls) == 1
    now[0] += 2
    assert keychain.default_keychain_path(10, 60) is None  # 出力が空でも引けない
    assert len(f.calls) == 2
    now[0] += 61
    assert str(keychain.default_keychain_path(10, 60)) == "/k.keychain-db"
    assert len(f.calls) == 3


# --- Keychain のロックの確かめ（#5331 の決定 3） ---


@pytest.mark.parametrize(
    ("outcome", "kind", "code"),
    [
        (0, "ok", 0),
        (36, "locked", 36),
        (51, "denied", 51),
        (7, "failed", 7),
        (OSError("no such file"), "unavailable", None),
        (subprocess.TimeoutExpired(cmd="security", timeout=4), "timeout", None),
    ],
)
def test_keychain_info_maps_the_exit_code_to_a_kind_without_a_value(fake, outcome: Any, kind: str, code: Optional[int]) -> None:
    """`show-keychain-info <パス>` を残りの秒の上限で打ち、終了コードを `_KINDS` の種類にする（値は持たない）。"""
    f = fake((outcome, "info text") if isinstance(outcome, int) else outcome)
    got = keychain.keychain_info(Path("/k dir/login.keychain-db"), 4)
    assert (got.kind, got.code, got.value) == (kind, code, "")
    assert f.calls[0]["args"] == [keychain.SECURITY, "show-keychain-info", "/k dir/login.keychain-db"]
    assert f.calls[0]["timeout"] == 4
