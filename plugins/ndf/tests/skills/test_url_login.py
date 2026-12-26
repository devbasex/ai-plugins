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
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

ASSETS = Path(__file__).parents[2] / "skills" / "url-login" / "assets"
spec = importlib.util.spec_from_file_location("url_login", ASSETS / "url_login.py")
url_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(url_login)

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
SECRET, CODE, ACCESS, REFRESH = "dummy-client-value", "dummy-code-value", "dummy-access-value", "dummy-refresh-value"


class Login:
    """url_login を同じプロセスで動かす。トークンの窓口だけを偽物にする。"""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.monkeypatch, self.capsys, self.sent, self.printed = monkeypatch, capsys, [], ""
        self.reply = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": SCOPE}
        self.client = tmp_path / "client.json"
        self.client.write_text(json.dumps({"installed": {"client_id": "example-id", "client_secret": SECRET}}))
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(url_login.urllib.request, "urlopen", self.urlopen)

    def urlopen(self, url, data, timeout):
        self.sent.append((url, {k: v[0] for k, v in parse_qs(data.decode()).items()}))
        if isinstance(self.reply, Exception):
            raise self.reply
        return io.BytesIO(json.dumps(self.reply).encode())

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
# claude mcp login は、端末のリンクの制御文字で、同じ URL を 2 回つなげて出す
SLACK_URL = (
    "https://slack.com/oauth/v2_user/authorize?response_type=code&client_id=1.2"
    "&redirect_uri=http%3A%2F%2Flocalhost%3A3118%2Fcallback&state=s-1&scope=search%3Aread.public&resource=https%3A%2F%2Fmcp.slack.com%2F"
)
LINKED = (
    f"Visit this URL to authorize:\r\n  \x1b]8;;{SLACK_URL}\x07\x1b[94m{SLACK_URL}\x1b[39m\x1b]8;;\x07\r\n\r\n"
    "\x1b[1G\x1b[0JOr paste the redirect URL here: \x1b[33G"
)


@pytest.mark.parametrize(
    ("output", "url"),
    [(LINKED, SLACK_URL), (LINKED.replace("\x07", "\x1b\\"), SLACK_URL), (STATELESS, STATELESS.split()[1])],
)
def test_url_prints_only_the_authorization_url_without_terminal_controls(login, tmp_path, output, url):
    log = tmp_path / "login.txt"
    log.write_text(output)
    assert login.run("url", "--output", log) == (0, url + "\n", "")


def test_url_stops_when_the_command_has_not_printed_one(login, tmp_path):
    log = tmp_path / "login.txt"
    log.write_text("Starting authentication\n")
    code, out, err = login.run("url", "--output", log)
    assert (code, out) == (1, "") and err


@pytest.mark.parametrize(
    ("output", "returned", "expected"),
    [
        (LINKED, "http://localhost:3118/callback?code=c&state=s-1", 0),
        (LINKED, "http://localhost:3118/callback?code=c&state=s-2", 1),
        (LINKED, "http://localhost:3119/callback?code=c&state=s-1", 1),
        (LINKED, "http://localhost:3118/?code=c&state=s-1", 1),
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
