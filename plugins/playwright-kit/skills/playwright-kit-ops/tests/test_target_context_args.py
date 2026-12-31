"""設定の ``verify_tls``・Basic 認証と、JS エラーの判定がテスト本体に効くことの検証。

手元の HTTP / HTTPS サーバに本物のブラウザでアクセスする。ブラウザが入っていない
環境では skip し、context へ渡す引数の検証だけを行う。
"""

from __future__ import annotations

import base64
import json
import os
import ssl
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from playwright_kit.config import Config
from playwright_kit.fixtures.auth import _origin_of
from playwright_kit.fixtures.evidence import _context_args_from_config

TEMPLATE = Path(__file__).parents[1] / "templates" / "conftest.py.template"
AUTHORIZATION = "Basic " + base64.b64encode(b"stage:secret").decode()


def _config(base_url: str, verify_tls: bool = False) -> dict:
    def role(path: str, requires_basic_auth: bool) -> dict:
        return {
            "label": path,
            "login": {
                "path": path,
                "requires_basic_auth": requires_basic_auth,
                "fields": {"LoginID": "u", "Password": "p"},
                "fail_if_url_contains": "/login",
            },
        }

    return {
        "target": {"base_url": base_url, "basic_auth": {"user": "stage", "password": "secret"}},
        "verify_tls": verify_tls,
        "roles": {"admin": role("/admin/login", True), "user": role("/login", False)},
        "accessibility": {"enabled": False},
        "web_vitals": {"enabled": False},
        "playwright": {"step_delay_ms": 0},
    }


# --- 引数の組み立て (ブラウザ不要) ---------------------------------------


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Example.com:443/app", "https://example.com"),
        ("http://example.com:80", "http://example.com"),
        ("http://example.com:443", "http://example.com:443"),
        ("http://user@[::1]:8080/x", "http://[::1]:8080"),
    ],
)
def test_origin_of_matches_browser_notation(url, origin):
    assert _origin_of(url) == origin


def test_credentials_are_limited_to_role_and_origin():
    config = Config._from_dict(_config("https://example.com/app", verify_tls=True), config_path=Path("x.yaml"))
    assert _context_args_from_config(config, ["page", "pwk_role_admin"]) == {
        "ignore_https_errors": False,
        "http_credentials": {"username": "stage", "password": "secret", "origin": "https://example.com"},
    }
    assert _context_args_from_config(config, ["page", "pwk_role_user"]) == {"ignore_https_errors": False}


# entry-point の読み込み順は環境ごとに変わる。``-p`` で名指しした plugin が先に読み込まれる
@pytest.mark.parametrize("first_plugin", ["playwright-kit", "playwright"])
def test_config_reaches_new_context(pytester, first_plugin):
    """設定と HAR が、利用者の session scope の上書きと一緒に context へ渡り、利用者の値が優先される。"""
    (pytester.path / "scenario.config.yaml").write_text(json.dumps(_config("https://example.com")), encoding="utf-8")
    pytester.makepyfile(
        textwrap.dedent(
            """
            from unittest.mock import MagicMock

            import pytest

            @pytest.fixture(scope="session")
            def playwright():
                return MagicMock()

            @pytest.fixture(scope="session")
            def browser():
                browser = MagicMock()
                browser.new_context.side_effect = lambda **kwargs: MagicMock()
                return browser

            @pytest.fixture(scope="session")
            def browser_context_args(browser_context_args):
                return {**browser_context_args, "locale": "ja-JP"}

            def test_config(context, browser):
                args = browser.new_context.call_args.kwargs
                assert args["ignore_https_errors"] is True
                assert args["locale"] == "ja-JP"
                assert args["record_har_path"].endswith("request.har")

            @pytest.mark.browser_context_args(ignore_https_errors=False)
            def test_user_value(context, browser):
                assert browser.new_context.call_args.kwargs["ignore_https_errors"] is False
            """
        )
    )
    pytester.runpytest_subprocess("-p", first_plugin, "--pwk-out-dir=out").assert_outcomes(passed=2)


# --- 本物のブラウザ ------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    """``/admin/`` 配下 (``protect_all`` なら全体) に Basic 認証を掛けたサイト。"""

    def _respond(self, status: int, body: str = "", **headers: str) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())

    def _authorized(self) -> bool:
        authorization = self.headers.get("Authorization")
        self.server.authorizations.append(authorization)
        if not (self.server.protect_all or self.path.startswith("/admin/")) or authorization == AUTHORIZATION:
            return True
        self._respond(401, "denied", WWW_Authenticate='Basic realm="x"')
        return False

    def do_GET(self) -> None:
        if not self._authorized():
            return
        if self.path.endswith("/login"):
            self._respond(200, '<form method="post"><input name="LoginID"><input name="Password"><button type="submit">go</button></form>')
        elif self.path == "/admin/dashboard":
            self._respond(200, "dashboard" if "sid=1" in self.headers.get("Cookie", "") else "logged out")
        else:
            self._respond(200, "public")

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        if self._authorized():
            self._respond(303, Location="/", Set_Cookie="sid=1; Path=/")

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def serve():
    servers = []

    def _serve(*, protect_all: bool = False, cert: Path | None = None) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.protect_all = protect_all
        server.authorizations = []
        if cert is not None:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert)
            server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        server.url = f"{'https' if cert else 'http'}://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def self_signed_cert(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("cert") / "cert.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1", "-keyout", path, "-out", path],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture(scope="module")
def browsers_path() -> Path:
    """ブラウザの置き場。起動できない環境では skip する。pytester が HOME を差し替える前に決める。"""
    code = "from playwright.sync_api import sync_playwright as s\nwith s() as p: p.chromium.launch().close()"
    # 本体のプロセスで起動するとイベントループが残るため、子で試す
    probe = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"chromium を起動できない (playwright install chromium): {probe.stderr[-500:]}")
    return Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path.home() / ".cache" / "ms-playwright")


@pytest.fixture(params=["template", "no-conftest"])
def run(browsers_path, request, pytester, monkeypatch):
    """雛形の conftest をそのまま置いたプロジェクトと、置かないプロジェクトで実行する。"""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(browsers_path))

    def _run(config: dict, body: str, *options: str):
        if request.param == "template":
            pytester.makeconftest(TEMPLATE.read_text(encoding="utf-8"))
        # JSON は YAML としても読める
        (pytester.path / "scenario.config.yaml").write_text(json.dumps(config), encoding="utf-8")
        pytester.makepyfile(textwrap.dedent(body))
        return pytester.runpytest_subprocess("-p", "no:cacheprovider", "--pwk-out-dir=out", "--pwk-no-video", *options)

    return _run


OPEN_DASHBOARD = """
    def test_admin(page, pwk_role_admin, pwk_config):
        response = page.goto(pwk_config.base_url + "/admin/dashboard")
        assert response.status == 200
        assert page.inner_text("body") == "dashboard"
"""


@pytest.mark.parametrize("options", [(), ("--pwk-no-evidence",), ("--pwk-har-mode=none",)], ids=["default", "no-evidence", "har-none"])
def test_basic_auth_reaches_test_body(run, serve, pytester, options):
    run(_config(serve().url), OPEN_DASHBOARD, *options).assert_outcomes(passed=1)
    assert len(list((pytester.path / "out").glob("*/request.har"))) == (0 if options else 1)


def test_har_is_written_per_test(run, serve, pytester):
    body = """
    def test_one(page, pwk_config):
        page.goto(pwk_config.base_url)

    def test_two(page, pwk_config):
        page.goto(pwk_config.base_url)
    """
    run(_config(serve().url), body).assert_outcomes(passed=2)
    assert len(list((pytester.path / "out").glob("*/request.har"))) == 2


# 401 の応答は Chromium が console.error に出す。わざと 401 を開くテストは許容パターンに登録する
TOLERATE_401 = {"tolerated_console_errors": ["status of 401"]}


def test_credentials_are_not_sent_to_other_origin(run, serve):
    other = serve(protect_all=True)
    body = f"""
    def test_admin(page, pwk_role_admin):
        assert page.goto("{other.url}/").status == 401
    """
    run(_config(serve().url) | TOLERATE_401, body).assert_outcomes(passed=1)
    assert other.authorizations and set(other.authorizations) == {None}


def test_credentials_do_not_leak_to_later_tests(run, serve):
    body = (
        OPEN_DASHBOARD
        + """
    def test_other_role(page, pwk_role_user, pwk_config):
        assert page.goto(pwk_config.base_url + "/admin/dashboard").status == 401

    def test_no_role(page, pwk_config):
        assert page.goto(pwk_config.base_url + "/admin/dashboard").status == 401
    """
    )
    run(_config(serve().url) | TOLERATE_401, body).assert_outcomes(passed=3)


@pytest.mark.parametrize("options", [(), ("--pwk-no-evidence",), ("--pwk-har-mode=none",)], ids=["default", "no-evidence", "har-none"])
def test_verify_tls_false_opens_self_signed_site(run, serve, self_signed_cert, options):
    body = (
        OPEN_DASHBOARD
        + """
    def test_no_role(page, pwk_config):
        assert page.goto(pwk_config.base_url).status == 200
    """
    )
    run(_config(serve(cert=self_signed_cert).url), body, *options).assert_outcomes(passed=2)


def test_verify_tls_true_rejects_self_signed_site(run, serve, self_signed_cert):
    body = """
    import pytest

    def test_no_role(page, pwk_config):
        with pytest.raises(Exception, match="ERR_CERT"):
            page.goto(pwk_config.base_url)
    """
    run(_config(serve(cert=self_signed_cert).url, verify_tls=True), body).assert_outcomes(passed=1)


# --- pageerror / console.error の判定 (#7675) ------------------------------


@pytest.mark.parametrize(
    ("script", "count", "message"),
    [
        ("throw new Error('boom')", "pageerror 1 件", "boom"),
        ("console.error('broken widget')", "console.error 1 件", "broken widget"),
    ],
    ids=["pageerror", "console.error"],
)
def test_runtime_error_fails_test_and_keeps_evidence(run, pytester, script, count, message):
    body = f"""
    def test_broken(page):
        page.goto("data:text/html,<script>{script}</script>")
    """
    result = run(_config("http://127.0.0.1"), body)

    result.assert_outcomes(passed=1, errors=1)
    assert result.ret != 0
    result.stdout.fnmatch_lines([f"*{count}*", f"*{message}*"])
    out = pytester.path / "out"
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "— FAIL" in report
    assert message in report
    assert len(list(out.glob("*/trace.zip"))) == 1
    assert len(list(out.glob("*/request.har"))) == 1
