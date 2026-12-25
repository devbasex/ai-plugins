"""url-login の、許可の URL を作り、貼られた URL を照らしてトークンに替える処理（assets/url_login.py）のテスト。"""

import base64
import hashlib
import importlib.util
import io
import json
import stat
import tempfile
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

ASSETS = Path(__file__).parents[2] / "skills" / "url-login" / "assets"
spec = importlib.util.spec_from_file_location("url_login", ASSETS / "url_login.py")
url_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(url_login)

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
SECRET, CODE, ACCESS, REFRESH = "dummy-client-value", "dummy-code-value", "dummy-access-value", "dummy-refresh-value"

DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"
DEVICE_CODE = "dummy-device-value"
DEVICE_REPLY = {
    "device_code": DEVICE_CODE,
    "user_code": "ABCD-1234",
    "verification_url": "https://www.google.com/device",
    "expires_in": 60,
    "interval": 5,
}


def refused(status, error):
    return urllib.error.HTTPError("https://example.com", status, "", None, io.BytesIO(json.dumps({"error": error}).encode()))


class Login:
    """url_login を同じプロセスで動かす。トークンの窓口だけを偽物にする。"""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.monkeypatch, self.capsys, self.sent, self.printed = monkeypatch, capsys, [], ""
        self.replies, self.now, self.slept = [], 1000.0, []  # replies は reply より先に順に返す
        self.reply = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": SCOPE}
        self.client = tmp_path / "client.json"
        self.client.write_text(json.dumps({"installed": {"client_id": "example-id", "client_secret": SECRET}}))
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(url_login.urllib.request, "urlopen", self.urlopen)
        monkeypatch.setattr(url_login, "time", SimpleNamespace(time=lambda: self.now, sleep=self.sleep))

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def urlopen(self, url, data, timeout):
        self.sent.append((url, {k: v[0] for k, v in parse_qs(data.decode()).items()}))
        reply = self.replies.pop(0) if self.replies else self.reply
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode())

    def run(self, *argv, stdin=""):
        self.monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = url_login.main([str(a) for a in argv])
        out, err = self.capsys.readouterr()
        self.printed += out + err
        return code, out, err

    def start(self):
        code, out, _ = self.run("start", "--client", self.client, "--scope", SCOPE)
        assert code == 0
        lines = dict(line.split(": ", 1) for line in out.splitlines())
        self.directory = Path(lines["ディレクトリ"])
        self.asked = {k: v[0] for k, v in parse_qs(urlsplit(lines["許可の URL"]).query).items()}
        return self.asked

    def device(self, *scopes):
        self.reply = DEVICE_REPLY
        argv = [arg for scope in scopes or (DRIVE_FILE,) for arg in ("--scope", scope)]
        code, out, err = self.run("device", "--client", self.client, *argv)
        if code == 0:
            self.lines = dict(line.split(": ", 1) for line in out.splitlines())
            self.directory = Path(self.lines["ディレクトリ"])
        self.reply = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": DRIVE_FILE}
        return code, out, err

    def wait(self, *replies):
        self.replies = list(replies)
        return self.run("wait", "--dir", self.directory)

    def finish(self, base=None, **params):
        query = {"state": self.asked["state"], "code": CODE, **params}
        url = f"{base or self.asked['redirect_uri']}?{urlencode({k: v for k, v in query.items() if v is not None})}"
        return self.run("finish", "--dir", self.directory, stdin=url + "\n")


@pytest.fixture
def login(tmp_path, monkeypatch, capsys):
    return Login(tmp_path, monkeypatch, capsys)


def test_start_and_finish_leave_only_the_access_token_in_a_private_file(login):
    asked = login.start()
    assert (asked["scope"], asked["access_type"], asked["code_challenge_method"]) == (SCOPE, "online", "S256")
    pending = login.directory / "pending.json"
    assert stat.S_IMODE(pending.stat().st_mode) == 0o600
    code, out, _ = login.finish()
    assert code == 0 and SCOPE in out
    url, form = login.sent[0]
    assert url == "https://oauth2.googleapis.com/token"
    assert (form["code"], form["redirect_uri"]) == (CODE, asked["redirect_uri"])
    challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert challenge == asked["code_challenge"]
    token = login.directory / "token"
    assert list(login.directory.iterdir()) == [token]
    assert token.read_text() == ACCESS and stat.S_IMODE(token.stat().st_mode) == 0o600
    assert not [value for value in (SECRET, CODE, ACCESS, REFRESH, form["code_verifier"]) if value in login.printed]


@pytest.mark.parametrize(
    "change",
    [
        {"state": "other"},
        {"state": None},
        {"base": "http://127.0.0.1:1/"},
        {"base": "http://example.com/"},
        {"base": "http://127.0.0.1:bad/"},
        {"code": None},
    ],
)
def test_wrong_return_url_stops_without_sending_the_code_and_can_be_pasted_again(login, change):
    login.start()
    code, out, err = login.finish(**change)
    assert (code, out, login.sent) == (1, "", []) and err
    assert login.finish()[0] == 0


def test_denied_permission_stops_and_discards_the_request(login):
    login.start()
    code, _, err = login.finish(code=None, error="access_denied")
    assert code == 1 and "access_denied" in err
    assert login.sent == [] and not login.directory.exists()


@pytest.mark.parametrize(
    ("status", "body", "shown"),
    [(400, b'{"error": "invalid_grant"}', "期限切れ"), (401, b'{"error": "invalid_client"}', "invalid_client"), (502, b"<html>", "502")],
)
def test_expired_code_or_refused_exchange_stops_and_discards_the_request(login, status, body, shown):
    login.start()
    login.reply = urllib.error.HTTPError("https://example.com", status, "", None, io.BytesIO(body))
    code, _, err = login.finish()
    assert code == 1 and shown in err
    assert not login.directory.exists()
    assert not [value for value in (SECRET, CODE) if value in login.printed]


def test_client_that_is_not_a_desktop_app_stops(login):
    login.client.write_text(json.dumps({"web": {"client_id": "example-id", "client_secret": SECRET}}))
    code, _, err = login.run("start", "--client", login.client, "--scope", SCOPE)
    assert code == 1 and SECRET not in err


# gwscli は state を付けて 127.0.0.1 へ、gws は state なしで、戻り先を符号化せずに localhost へ戻す
WAITING = (
    "Open:\n\nhttps://accounts.google.com/auth?redirect_uri=http%3A%2F%2F127.0.0.1%3A41000%2F&state=a%3D\n\nWaiting on localhost:41000...\n"
)
STATELESS = "Open:\n\n  https://accounts.google.com/auth?scope=a%20b&redirect_uri=http://localhost:41000&response_type=code\n"


@pytest.mark.parametrize(
    ("output", "returned", "expected"),
    [
        (WAITING, "http://127.0.0.1:41000/?state=a%3D&code=c", 0),
        (WAITING, "http://127.0.0.1:41000/?state=b&code=c", 1),
        (WAITING, "http://127.0.0.1:41001/?state=a%3D&code=c", 1),
        (WAITING, "http://127.0.0.1:41000/?state=a%3D&error=access_denied", 1),
        (STATELESS, "http://localhost:41000/?code=c", 0),
        (STATELESS, "http://localhost:41001/?code=c", 1),
        (WAITING.replace("127.0.0.1", "example.com"), "http://example.com:41000/?state=a%3D&code=c", 1),
        ("no url", "http://localhost:41000/?code=c", 1),
    ],
)
def test_check_compares_the_return_url_with_the_waiting_command(login, tmp_path, output, returned, expected):
    log = tmp_path / "login.txt"
    log.write_text(output)
    assert login.run("check", "--output", log, stdin=returned)[0] == expected


def test_device_shows_the_code_and_wait_leaves_only_the_access_token_in_a_private_file(login):
    assert login.device()[0] == 0
    assert (login.lines["開く URL"], login.lines["入れるコード"]) == ("https://www.google.com/device", "ABCD-1234")
    assert (login.lines["渡る権限"], login.lines["期限"]) == (DRIVE_FILE, "1 分")
    assert login.sent == [("https://oauth2.googleapis.com/device/code", {"client_id": "example-id", "scope": DRIVE_FILE})]
    assert [stat.S_IMODE(path.stat().st_mode) for path in login.directory.iterdir()] == [0o600]
    code, out, _ = login.wait()
    assert code == 0 and DRIVE_FILE in out and "欠けた権限" not in out
    url, form = login.sent[1]
    assert url == "https://oauth2.googleapis.com/token"
    assert form == {
        "client_id": "example-id",
        "client_secret": SECRET,
        "device_code": DEVICE_CODE,
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }
    token = login.directory / "token"
    assert list(login.directory.iterdir()) == [token]
    assert token.read_text() == ACCESS and stat.S_IMODE(token.stat().st_mode) == 0o600
    assert not [value for value in (SECRET, DEVICE_CODE, ACCESS, REFRESH) if value in login.printed]


def test_wait_keeps_the_interval_and_slows_down_when_told(login):
    login.device()
    pending = "authorization_pending"
    assert login.wait(refused(428, pending), refused(403, "slow_down"), refused(428, pending))[0] == 0
    assert login.slept == [5, 5, 10, 10]


@pytest.mark.parametrize(
    ("status", "error", "shown"),
    [
        (403, "access_denied", "access_denied"),
        (400, "expired_token", "期限"),
        (400, "invalid_grant", "期限"),
        (401, "invalid_client", "invalid_client"),
    ],
)
def test_wait_stops_with_the_reason_and_discards_the_request(login, status, error, shown):
    login.device()
    code, _, err = login.wait(refused(status, error))
    assert code == 1 and shown in err
    assert not login.directory.exists()
    assert not [value for value in (SECRET, DEVICE_CODE) if value in login.printed]


def test_wait_stops_when_the_code_expires_without_an_answer(login):
    login.device()
    code, _, err = login.wait(*(refused(428, "authorization_pending") for _ in range(20)))
    assert code == 1 and "期限" in err
    assert sum(login.slept) == DEVICE_REPLY["expires_in"]


@pytest.mark.parametrize("failure", [refused(503, "backend"), urllib.error.URLError("down")])
def test_wait_can_be_run_again_after_a_connection_failure(login, failure):
    login.device()
    assert login.wait(failure)[0] == 1
    assert login.wait()[0] == 0


def test_device_switches_to_the_loopback_when_the_client_type_is_refused(login):
    login.replies = [refused(401, "invalid_client")]
    code, _, err = login.device()
    assert code == 3 and "127.0.0.1" in err and "invalid_client" in err
    assert SECRET not in login.printed


def test_device_switches_to_the_loopback_for_an_unsupported_scope_without_asking(login):
    code, _, err = login.device(DRIVE_FILE, SCOPE)
    assert code == 3 and "127.0.0.1" in err and SCOPE in err and DRIVE_FILE not in err
    assert login.sent == []


def test_missing_scope_is_shown(login):
    login.device(DRIVE_FILE, "email", "openid")
    login.reply["scope"] = "https://www.googleapis.com/auth/userinfo.email openid"
    code, out, _ = login.wait()
    assert code == 0 and f"欠けた権限: {DRIVE_FILE}\n" in out
