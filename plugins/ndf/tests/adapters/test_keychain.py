"""Keychain の項目の読み書き（`adapters/keychain.py`）のテスト。

詳細設計書（issues/issue-5138-design-detail.md）の「Keychain の読み書き」の「単体テストの観点」を縛る。`security` は
`subprocess.run` を差し替えた偽で受け、実の Keychain と子プロセスを使わない。
"""

from __future__ import annotations

import subprocess
import unicodedata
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
        ({"USER": ""}, "claude-code-user"),
        ({}, "claude-code-user"),
    ],
)
def test_account_name(environ: dict[str, str], expected: str) -> None:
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


def test_create_then_read_round_trips_a_multiline_json(monkeypatch: pytest.MonkeyPatch) -> None:
    value = '{\n  "claudeAiOauth": {"accessToken": "fake-access-value", "refreshToken": "fake-refresh-value"}\n}'
    monkeypatch.setattr(keychain.subprocess, "run", FakeKeychain())
    assert keychain.create(CONF, ENV, value, 10).kind == "ok"
    assert keychain.read(CONF, ENV, 10).value == value


def test_create_passes_hex_on_stdin_only_and_does_not_update(fake) -> None:
    f = fake(0)
    got = keychain.create(CONF, ENV, SECRET, 120)
    assert got.kind == "ok"
    call = f.calls[0]
    assert call["args"] == [keychain.SECURITY, "-i"]
    assert all("fake-access-value" not in a and SECRET.encode().hex() not in a for a in call["args"])
    assert call["input"] == f'add-generic-password -a "alice" -s "{SERVICE}" -X "{SECRET.encode().hex()}"\n'
    assert call["timeout"] == 120


def test_create_fails_when_the_item_already_exists(fake) -> None:
    fake(45)
    assert keychain.create(CONF, ENV, SECRET, 120).kind == "failed"


KEYCHAIN_FILE = "/Users/alice/Library/Keychains/other.keychain-db"
ATTRS = f'keychain: "{KEYCHAIN_FILE}"\nversion: 512\nclass: "genp"\n'


def test_update_names_the_keychain_that_holds_the_item(fake) -> None:
    f = fake((0, ATTRS), 0)
    got = keychain.update(CONF, ENV, SECRET, 120)
    assert got.kind == "ok"
    assert f.calls[0]["args"] == [keychain.SECURITY, "find-generic-password", "-a", "alice", "-s", SERVICE]
    assert f.calls[1]["args"] == [keychain.SECURITY, "-i"]
    assert f.calls[1]["input"] == (f'add-generic-password -U -a "alice" -s "{SERVICE}" -X "{SECRET.encode().hex()}" "{KEYCHAIN_FILE}"\n')


def test_update_reads_a_hex_keychain_path(fake) -> None:
    path = "/Users/アリス/Library/Keychains/login.keychain-db"
    f = fake((0, f'keychain: 0x{path.encode().hex().upper()}  "/Users/\\343..."\n'), 0)
    assert keychain.update(CONF, ENV, SECRET, 120).kind == "ok"
    assert f.calls[1]["input"].endswith(f' "{path}"\n')


def test_update_does_not_create_when_the_item_is_missing(fake) -> None:
    f = fake(44)
    assert keychain.update(CONF, ENV, SECRET, 120).kind == "not_found"
    assert len(f.calls) == 1


@pytest.mark.parametrize("attrs", ["version: 512\n", 'keychain: "/a\\042b"\n'])
def test_update_fails_without_a_usable_keychain_path(fake, attrs: str) -> None:
    f = fake((0, attrs))
    assert keychain.update(CONF, ENV, SECRET, 120).kind == "failed"
    assert len(f.calls) == 1


def test_update_reports_the_failure_of_the_write(fake) -> None:
    # 更新に失敗すると security は同じ Keychain へ作ろうとして重複（45）で終わる。ok にしない
    fake((0, ATTRS), 45)
    assert keychain.update(CONF, ENV, SECRET, 120).kind == "failed"


def test_update_passes_only_the_time_left(fake, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(keychain.time, "monotonic", lambda: now[0])
    f = fake((0, ATTRS), 0)
    real = f.__call__

    def slow(args: list[str], **kw: Any) -> subprocess.CompletedProcess:
        done = real(args, **kw)
        now[0] += 30
        return done

    monkeypatch.setattr(keychain.subprocess, "run", slow)
    keychain.update(CONF, ENV, SECRET, 120)
    assert [c["timeout"] for c in f.calls] == [120, 90]


def test_update_stops_without_security_when_no_time_is_left(fake, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(keychain.time, "monotonic", lambda: now[0])
    f = fake((0, ATTRS), 0)
    real = f.__call__

    def slow(args: list[str], **kw: Any) -> subprocess.CompletedProcess:
        done = real(args, **kw)
        now[0] += 120
        return done

    monkeypatch.setattr(keychain.subprocess, "run", slow)
    assert keychain.update(CONF, ENV, SECRET, 120).kind == "timeout"
    assert len(f.calls) == 1


# `-X ""` までの頭のバイト数が奇数になるよう 6 文字のアカウント名を使う（16 進は 2 文字ずつ増えるため）
LIMIT_ENV = {"USER": "alicex"}


def _payload_for(line_bytes: int) -> str:
    """改行を除いた `create` の 1 行（アカウント名は `LIMIT_ENV`）がちょうど `line_bytes` バイトになる、ASCII の資格情報。"""
    head = len(f'add-generic-password -a "{LIMIT_ENV["USER"]}" -s "{SERVICE}" -X ""'.encode())
    hex_len = line_bytes - head
    assert hex_len % 2 == 0
    return "x" * (hex_len // 2)


def test_line_at_the_limit_is_passed(fake) -> None:
    payload = _payload_for(keychain.LINE_LIMIT)
    assert keychain.line_fits(CONF, LIMIT_ENV, payload)
    f = fake(0)
    assert keychain.create(CONF, LIMIT_ENV, payload, 10).kind == "ok"
    assert len(f.calls[0]["input"].rstrip("\n").encode()) == keychain.LINE_LIMIT


def test_line_over_the_limit_is_too_long_without_security(fake) -> None:
    # 16 進は 2 文字ずつ増えるので、上限を 1 バイト越える行はアカウント名を 1 文字長くして作る
    payload = _payload_for(keychain.LINE_LIMIT)
    longer = {"USER": LIMIT_ENV["USER"] + "y"}
    assert not keychain.line_fits(CONF, longer, payload)
    f = fake(0)
    assert keychain.create(CONF, longer, payload, 10).kind == "too_long"
    assert f.calls == []


def test_update_line_over_the_limit_is_too_long(fake) -> None:
    # create で上限ちょうどの値は、update が足す `-U` と Keychain のファイルの分だけ上限を越える
    f = fake((0, ATTRS))
    assert keychain.update(CONF, LIMIT_ENV, _payload_for(keychain.LINE_LIMIT), 10).kind == "too_long"
    assert len(f.calls) == 1


def test_line_fits_does_not_start_security(fake) -> None:
    f = fake(0)
    assert keychain.line_fits(CONF, ENV, SECRET)
    assert f.calls == []


def test_delete_names_the_item_by_account_and_service(fake) -> None:
    f = fake(0)
    assert keychain.delete(CONF, ENV, 120).kind == "ok"
    assert [c["args"] for c in f.calls] == [
        [keychain.SECURITY, "delete-generic-password", "-a", "alice", "-s", SERVICE],
    ]


def test_delete_never_falls_back_to_the_service_only(fake) -> None:
    # サービス名だけではオーナーを確かめられないので、別のアカウント名の項目は残す。打ち直しも同じ項目だけを指す
    f = fake(44, 44)
    assert keychain.delete(CONF, ENV, 120).kind == "ok"
    assert keychain.delete(CONF, ENV, 120).kind == "ok"
    assert [c["args"] for c in f.calls] == [
        [keychain.SECURITY, "delete-generic-password", "-a", "alice", "-s", SERVICE],
    ] * 2


def test_delete_returns_other_failures(fake) -> None:
    f = fake(36)
    assert keychain.delete(CONF, ENV, 120).kind == "locked"
    assert len(f.calls) == 1


@pytest.mark.parametrize(("code", "kind"), [(0, "ok"), (44, "not_found"), (36, "locked")])
def test_exists_looks_up_by_service_only(fake, code: int, kind: str) -> None:
    f = fake(code)
    assert keychain.exists(CONF, ENV, 120).kind == kind
    assert f.calls[0]["args"] == [keychain.SECURITY, "find-generic-password", "-s", SERVICE]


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
    got = keychain.create(CONF, ENV, SECRET, 10)
    assert "stderr" not in repr(got) and got.value == ""


# --- 既定の Keychain のパス ---


def test_default_keychain_path_strips_quotes_and_is_kept(fake) -> None:
    f = fake((0, '    "/Users/alice/Library/Keychains/login.keychain-db"\n'))
    first = keychain.default_keychain_path(10, 60)
    second = keychain.default_keychain_path(10, 60)
    assert str(first) == str(second) == "/Users/alice/Library/Keychains/login.keychain-db"
    assert [c["args"] for c in f.calls] == [[keychain.SECURITY, "default-keychain", "-d", "user"]]


def test_default_keychain_path_follows_a_change_after_retry_after(fake, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(keychain.time, "monotonic", lambda: now[0])
    f = fake((0, '"/old.keychain-db"'), (0, '"/new.keychain-db"'))
    assert str(keychain.default_keychain_path(10, 60)) == "/old.keychain-db"
    now[0] += 59
    assert str(keychain.default_keychain_path(10, 60)) == "/old.keychain-db"
    assert len(f.calls) == 1
    now[0] += 2
    assert str(keychain.default_keychain_path(10, 60)) == "/new.keychain-db"
    assert len(f.calls) == 2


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
