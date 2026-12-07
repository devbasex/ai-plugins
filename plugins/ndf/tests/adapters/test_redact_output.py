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
