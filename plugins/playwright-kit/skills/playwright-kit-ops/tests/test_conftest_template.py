"""利用者へ配る ``templates/conftest.py.template`` を置いたプロジェクトの振る舞いを検証する (#7373)。

``fake_browser`` を使うテストはブラウザーが無い環境 (CI) でも動き、雛形が context を作る引数と単位を見る。
``chromium`` を使うテストは本物の Chromium で成果物と Cookie を見る。Chromium が無い環境では skip する。
"""

from __future__ import annotations

import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright

_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "conftest.py.template"
_HOME = str(Path.home())

# Cookie と localStorage の名前にロールの ID を入れ、混ざれば名前で見分けられるようにする
_LOGIN_HTML = '<form action="/home"><input name="user"><button type="submit">login</button></form>'
_HOME_HTML = """<script>
const user = new URLSearchParams(location.search).get("user");
if (user) {
  document.cookie = user + "_session=1; path=/";
  localStorage.setItem(user + "_token", "1");
}
</script>"""


class _SiteHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (_LOGIN_HTML if self.path == "/login" else _HOME_HTML).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def site_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SiteHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def chromium(pytester, monkeypatch):
    """本物の Chromium。取得していない環境では skip する。

    ``pytester`` は HOME を一時ディレクトリに変える。ブラウザーの置き場所は HOME から決まるので元に戻す。
    """
    monkeypatch.setenv("HOME", _HOME)
    with sync_playwright() as p:
        try:
            p.chromium.launch().close()
        except Error as exc:
            if "Executable doesn't exist" not in str(exc):
                raise
            pytest.skip("Chromium が無い (playwright install chromium で入る)")
        yield p.chromium


@pytest.fixture
def project(pytester):
    """雛形の conftest.py と設定を置く関数を返す。"""

    def _setup(base_url: str = "https://example.com", browser: str = "{mode: local}") -> None:
        pytester.makeconftest(_TEMPLATE.read_text(encoding="utf-8"))
        roles = "".join(
            f"  {role}:\n    label: {role}\n    login: {{path: /login, fail_if_url_contains: '', fields: {{user: {role}}}}}\n"
            for role in ("admin", "user")
        )
        (pytester.path / "scenario.config.yaml").write_text(
            f"target:\n  base_url: {base_url}\nbrowser: {browser}\nroles:\n{roles}", encoding="utf-8"
        )

    return _setup


@pytest.fixture
def fake_browser(pytester):
    """偽物の ``playwright`` と ``browser_type`` を持つ ``fake_pw`` を置く。内側のテストが import して差し替える。"""
    pytester.makepyfile(
        fake_pw="""
        from unittest.mock import MagicMock
        import pytest

        created = []  # (new_context の引数, context)
        existing = MagicMock(name="existing_context")
        existing.pages = [MagicMock(name="existing_page"), MagicMock(name="other_page")]

        def _new_context(**kwargs):
            created.append((kwargs, MagicMock(name="new_context")))
            return created[-1][1]

        @pytest.fixture(scope="session")
        def playwright():
            return MagicMock()

        @pytest.fixture(scope="session")
        def browser_type():
            bt = MagicMock()
            bt.name = "chromium"
            bt.launch.return_value.new_context.side_effect = _new_context
            bt.connect_over_cdp.return_value.contexts = [existing]
            return bt
        """
    )


# entry-point の読み込み順は環境ごとに変わる。``-p`` で名指しした plugin が先に読み込まれる
@pytest.mark.parametrize("first_plugin", ["playwright-kit", "playwright"])
def test_local_creates_context_per_test_with_evidence_args(pytester, project, fake_browser, first_plugin):
    project()
    pytester.makepyfile(
        """
        import fake_pw
        from fake_pw import browser_type, playwright

        def test_first(page):
            pass

        def test_second(page, context):
            (first_args, first), (second_args, second) = fake_pw.created
            assert context is second and first is not second
            assert first_args["record_har_path"] != second_args["record_har_path"]
            assert first_args["record_video_dir"] and second_args["record_video_dir"]
        """
    )
    pytester.runpytest_subprocess("-p", first_plugin).assert_outcomes(passed=2)


@pytest.mark.parametrize("first_plugin", ["playwright-kit", "playwright"])
@pytest.mark.parametrize("scope", ["session", "function"])
def test_local_accepts_user_browser_context_args(pytester, project, fake_browser, first_plugin, scope):
    """利用者の上書きは scope によらず効き、HAR もテストごとに分かれる。"""
    project()
    pytester.makepyfile(
        f"""
        import fake_pw
        import pytest
        from fake_pw import browser_type, playwright

        @pytest.fixture(scope="{scope}")
        def browser_context_args(browser_context_args):
            return {{**browser_context_args, "locale": "ja-JP"}}

        def test_first(page):
            pass

        def test_second(page):
            (first_args, _), (second_args, _) = fake_pw.created
            assert first_args["locale"] == second_args["locale"] == "ja-JP"
            assert first_args["record_har_path"] != second_args["record_har_path"]
            assert first_args["record_har_mode"] == second_args["record_har_mode"] == "minimal"
        """
    )
    pytester.runpytest_subprocess("-p", first_plugin).assert_outcomes(passed=2)


def test_local_prefers_user_har_args(pytester, project, fake_browser):
    """利用者が fixture・marker・``new_context`` の引数で決めた HAR の設定は上書きしない。"""
    project()
    pytester.makepyfile(
        """
        import fake_pw
        import pytest
        from fake_pw import browser_type, playwright

        @pytest.fixture(scope="session")
        def browser_context_args(browser_context_args):
            return {**browser_context_args, "record_har_path": "fixture.har"}

        @pytest.mark.browser_context_args(record_har_mode="full")
        def test_fixture_and_marker(page):
            args, _ = fake_pw.created[-1]
            assert (args["record_har_path"], args["record_har_mode"]) == ("fixture.har", "full")

        def test_argument(new_context):
            new_context(record_har_mode="full")
            args, _ = fake_pw.created[-1]
            assert (args["record_har_path"], args["record_har_mode"]) == ("fixture.har", "full")
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=2)


@pytest.mark.parametrize("option", ["--pwk-no-evidence", "--pwk-har-mode=none"])
def test_local_does_not_record_har_when_disabled(pytester, project, fake_browser, option):
    project()
    pytester.makepyfile(
        """
        import fake_pw
        from fake_pw import browser_type, playwright

        def test_no_har(page):
            args, _ = fake_pw.created[-1]
            assert not [k for k in args if k.startswith("record_har")]
        """
    )
    pytester.runpytest_subprocess(option).assert_outcomes(passed=1)


def test_runtime_gitignore_excludes_evidence(pytester):
    """HAR (reports/) と動画 (test-results/) は、ログイン後の画面を含みうるので commit の対象にしない。"""
    (pytester.path / ".gitignore").write_text((_TEMPLATE.parent / "runtime-gitignore").read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=pytester.path, check=True)
    evidence = ["reports/run/case/request.har", "test-results/case/video.webm"]
    res = subprocess.run(["git", "check-ignore", *evidence], cwd=pytester.path, capture_output=True, text=True, check=False)
    assert res.stdout.splitlines() == evidence


def test_cdp_remote_reuses_existing_context_and_first_page(pytester, project, fake_browser):
    project(browser='{mode: cdp-remote, cdp_endpoint: "http://127.0.0.1:9222"}')
    pytester.makepyfile(
        """
        import fake_pw
        from fake_pw import browser_type, playwright

        def test_first(page, context):
            assert context is fake_pw.existing and page is context.pages[0]

        def test_second(page, context):
            assert context is fake_pw.existing and page is context.pages[0]
            assert not fake_pw.created
            context.close.assert_not_called()
            page.close.assert_not_called()
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=2)


def test_local_keeps_har_and_video_per_test(pytester, project, chromium, site_url):
    project(site_url)
    pytester.makepyfile(
        """
        def test_first(page, pwk_config):
            page.goto(pwk_config.base_url)

        def test_second(page, pwk_config):
            page.goto(pwk_config.base_url)
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=2)
    assert len(list(pytester.path.glob("reports/*/*/request.har"))) == 2
    videos = list(pytester.path.glob("test-results/*/video.webm"))
    assert len(videos) == 2
    assert all(v.stat().st_size > 0 for v in videos)


def test_local_does_not_mix_roles(pytester, project, chromium, site_url):
    project(site_url)
    pytester.makepyfile(
        """
        def _state(page, base_url):
            page.goto(base_url)
            cookies = {c["name"] for c in page.context.cookies()}
            return cookies, set(page.evaluate("Object.keys(localStorage)"))

        def test_admin(pwk_role_admin, page, pwk_config):
            assert _state(page, pwk_config.base_url) == ({"admin_session"}, {"admin_token"})

        def test_user(pwk_role_user, page, pwk_config):
            assert _state(page, pwk_config.base_url) == ({"user_session"}, {"user_token"})
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=2)


@pytest.mark.parametrize("change", ["add_cookies([EXTRA])", "clear_cookies()"])
def test_local_does_not_leak_cookie_changes(pytester, project, chromium, site_url, change):
    project(site_url)
    pytester.makepyfile(
        f"""
        EXTRA = {{"name": "extra", "value": "1", "url": "{site_url}"}}

        def _names(context):
            return {{c["name"] for c in context.cookies()}}

        def test_first(pwk_role_admin, context):
            context.{change}
            assert _names(context) != {{"admin_session"}}

        def test_second(context):
            assert _names(context) == set()

        def test_third(pwk_role_admin, context):
            assert _names(context) == {{"admin_session"}}
        """
    )
    pytester.runpytest_subprocess().assert_outcomes(passed=3)


def test_cdp_remote_leaves_real_context_and_page_open(pytester, project, chromium, site_url, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # 永続 context は Chrome の既定の context なので、CDP でつないだ側の browser.contexts[0] になる
    existing = chromium.launch_persistent_context(tmp_path / "profile", args=[f"--remote-debugging-port={port}"])
    try:
        existing.pages[0].goto(f"{site_url}/home?user=existing")
        project(site_url, browser=f'{{mode: cdp-remote, cdp_endpoint: "http://127.0.0.1:{port}"}}')
        pytester.makepyfile(
            """
            import pytest

            @pytest.mark.parametrize("n", [1, 2])
            def test_existing(page, context, browser, n):
                assert context is browser.contexts[0] and page is context.pages[0]
                assert page.url.endswith("/home?user=existing")
                assert [c["name"] for c in context.cookies()] == ["existing_session"]
            """
        )
        pytester.runpytest_subprocess().assert_outcomes(passed=2)
        assert len(existing.pages) == 1
        assert existing.pages[0].evaluate("localStorage.getItem('existing_token')") == "1"
    finally:
        existing.close()
