"""`redact_output` が、トークンの形に当たらない構造化された資格情報も伏せる（#5007、PR 5158 のレビュー r2-2）。"""

from __future__ import annotations

import pytest

from ndf.adapters.run_log import redact_output

PLAIN = "plain-value-0123"


@pytest.mark.parametrize(
    "text",
    [
        f"check --token {PLAIN}",
        f"check --token={PLAIN}",
        f"check --api-key '{PLAIN}' --verbose",
        f'deploy --db-password "{PLAIN}"',
        f'{{"token": "{PLAIN}"}}',
        f"{{'client_secret': '{PLAIN}'}}",
        f'{{"apiKey":"{PLAIN}", "n": 1}}',
        f"GH_TOKEN={PLAIN} run",
    ],
)
def test_credentials_given_as_options_json_or_env_assignments_are_hidden(text):
    assert PLAIN not in redact_output(text)


def test_diagnostics_without_credentials_keep_their_positions():
    text = "plugins/ndf/src/ndf/adapters/secret_lines.py:12:5: E501 line too long\ntests::test_tokens PASSED"
    assert redact_output(text) == text


def test_the_option_name_and_the_rest_of_the_command_stay():
    got = redact_output(f"check --token {PLAIN} --strict")
    assert got.startswith("check --token ") and got.endswith(" --strict")


@pytest.mark.parametrize(
    "text",
    [
        f'deploy --db-password "ab\\"{PLAIN}" --strict',
        f'check --token="ab\\"cd {PLAIN}"',
        f'check --token pre"{PLAIN} more" --strict',
        f"check --token ab\\ {PLAIN} --strict",
        f'GH_TOKEN="ab\\"{PLAIN}" run',
        f"GH_TOKEN=pre'x {PLAIN}' run",
    ],
)
def test_the_whole_shell_word_of_a_quoted_or_escaped_value_is_hidden(text):
    """二重引用符の中のエスケープ・引用符の外のエスケープ・つなげた引用を、シェルと同じく 1 語の値として伏せる（r5-1）。"""
    got = redact_output(text)
    assert PLAIN not in got
    if text.endswith(" --strict"):
        assert got.endswith(" --strict")


@pytest.mark.parametrize(
    "text",
    [
        f'check --token "ab {PLAIN} --strict',
        f"check --token 'ab\n{PLAIN}\nnext line",
        f'GH_TOKEN="ab\\"{PLAIN} run',
        f"check --token ab{PLAIN}\\",
        f'check --token "ab {PLAIN}\\',
        f'GH_TOKEN="ab {PLAIN}\\',
        f"check --token $(printf ab {PLAIN}) --strict",
        f"check --token ${{X:-ab {PLAIN}}} --strict",
        f"check --token `printf ab {PLAIN}` --strict",
    ],
)
def test_a_value_whose_end_cannot_be_found_hides_everything_after_the_option(text):
    """引用符が閉じないか、末尾が単独の `\\` か、展開の途中に空白があり値の終わりを決められないときは、オプションの後ろをすべて伏せる（r5-1・r9-1）。"""
    got = redact_output(text)
    assert PLAIN not in got and "--strict" not in got and "next line" not in got


@pytest.mark.parametrize(
    "text",
    [
        f"X-Access-Token: ab@{PLAIN}",
        f"X-Access-Token: @{PLAIN}",
        f'curl -H "x-access-token:@ab{PLAIN}" https://example.com',
    ],
    ids=["at-inside", "at-first", "in-command"],
)
def test_the_whole_value_of_an_x_access_token_header_is_hidden_even_with_at(text):
    """ヘッダーの値は `@` で打ち切らない（PR 5366 の r7-2）。"""
    assert PLAIN not in redact_output(text)


def test_an_x_access_token_in_a_url_hides_only_the_user_info():
    got = redact_output(f"fatal: https://x-access-token:{PLAIN}@github.com/o/r.git")
    assert PLAIN not in got and got.endswith("@github.com/o/r.git")


def test_an_empty_x_access_token_header_does_not_hide_the_next_line():
    """コロンの後ろの空白は同じ行だけにする（PR 5366 の r7-6）。次の行の失敗結果を残す。"""
    result_line = '{"ok": false, "reason": "lint failed"}'
    assert redact_output(f"X-Access-Token:\n{result_line}").split("\n")[1] == result_line
    assert redact_output(f"X-Access-Token: \t\n{result_line}").split("\n")[1] == result_line


@pytest.mark.parametrize(
    "text",
    [
        f"curl -HX-Access-Token:{PLAIN} https://example.com",
        f"curl -HAuthorization:{PLAIN} https://example.com",
        f"curl -H 'X-Auth: Bearer {PLAIN}' https://example.com",
        f'curl -u "my user:{PLAIN}" https://example.com',
        f"curl -u ORG/user:{PLAIN} https://example.com",
        f"curl -su admin:{PLAIN} https://example.com",
        f"curl --oauth2-bearer={PLAIN} https://example.com",
        f"https://example.com/cb?code={PLAIN}&state=xyz",
        f"https://example.com/cb#access%5Ftoken={PLAIN}",
        f"https://bucket.s3.amazonaws.com/k?X-Amz-Date=1&X-Amz-Signature={PLAIN}",
    ],
)
def test_curl_credentials_and_credentials_in_urls_are_hidden(text):
    """設定の一覧の検査と同じ判定（`credential_spans`）で、ログでも値を伏せる（PR 5366 の r8-1〜r8-5）。"""
    assert PLAIN not in redact_output(text)


def test_an_option_u_without_a_password_and_a_url_without_credentials_stay():
    text = 'git push -u origin main\nhttps://example.com/p?page=2&sort=asc\ncurl -H "Content-Type: application/json"'
    assert redact_output(text) == text


@pytest.mark.parametrize(
    "text",
    [
        f"curl --oauth2-bearer=-{PLAIN} https://example.com",
        f"curl -sHX-Access-Token:{PLAIN} https://example.com",
        f"curl -U user:{PLAIN} https://example.com",
        f"curl --proxy-user user:{PLAIN} https://example.com",
        "curl -H 'X-Auth: Basic YTpi' https://example.com",
        f'curl "https://example.com/p?api%2Dkey={PLAIN}\'part;more"',
        f"https://example.com/cb?code={PLAIN}",
    ],
    ids=["oauth2-bearer-dash", "combined-short-header", "proxy-user-short", "proxy-user-long", "short-basic", "quoted-url", "code"],
)
def test_more_curl_and_url_credential_forms_are_hidden_in_full(text):
    """PR 5366 の r9-2〜r9-7。値の後半も残さない。"""
    got = redact_output(text)
    assert PLAIN not in got and "YTpi" not in got and "part" not in got and "more" not in got


def test_an_environment_secret_inside_a_url_parameter_is_hidden_in_full(monkeypatch):
    """原文の上で範囲をまとめてから置き換えるので、URL の値を伏せた後も環境変数の秘密の残りが出ない（r9-1）。"""
    monkeypatch.setenv("EXAMPLE_SECRET", "abcdefghijk;restofvalue")
    got = redact_output("https://example.com/p?sig=abcdefghijk;restofvalue")
    assert "restofvalue" not in got and "abcdefghijk" not in got


@pytest.mark.parametrize(
    "text",
    [
        f"> X-Auth: Bearer {PLAIN}",
        f'{{"bearer": "{PLAIN}"}}',
        f"tool --bearer {PLAIN}",
        f'curl --cookie "sid={PLAIN}" https://example.test',
        f"curl -sb sid={PLAIN} https://example.test",
        f"curl -H 'X-Custom: 'Bearer\\ {PLAIN} https://example.test",
        f"https://example.test/?a=1;sig={PLAIN}",
        f"https://example.test/#/callback?code={PLAIN}&state=abc",
        f"curl 'https://example.test/?sig=abc'\\''{PLAIN}'",
        f"-https://example.test/?sig={PLAIN}",
        f"https://example.test/?r=https://x.test/cb?code={PLAIN}",
    ],
    ids=[
        "curl-verbose-header",
        "json-bearer",
        "bearer-option",
        "cookie-long",
        "cookie-short",
        "concatenated-header",
        "semicolon-signature",
        "fragment-query-code",
        "escaped-apostrophe-in-url",
        "diff-removed-line",
        "nested-url",
    ],
)
def test_round_ten_credential_forms_are_hidden(text):
    """PR 5366 の r10-1〜r10-7。"""
    assert PLAIN not in redact_output(text)


def test_a_cookie_file_and_a_plain_header_stay():
    text = 'curl -b cookies.txt -H "Accept: application/json" https://example.test'
    assert redact_output(text) == text


def test_redact_keeps_non_secret_inputs_that_are_read_back():
    """耐久ワークフローの記録などが読み戻す `redact` は、資格情報でない入力を書き換えない（r10-8）。"""
    from ndf.adapters.run_log import redact

    assert redact("https://example.test/inventory?code=ABC123", []) == "https://example.test/inventory?code=ABC123"


def test_many_nested_urls_are_read_once():
    """URL の候補が続いても、区間を読み直さない（r10-9・r10-10）。時間ではなく結果で確かめる。"""
    text = "https://a.test/?" + "&".join(f"u{i}=https://b.test/p?sig={PLAIN}{i}" for i in range(800))
    assert PLAIN not in redact_output(text)
