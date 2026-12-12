"""`redact_output` が、トークンの形に当たらない構造化された資格情報も伏せる（#5007、PR 5158 のレビュー r2-2）。"""

from __future__ import annotations

import pytest

from ndf.adapters import run_log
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
    "secret",
    [
        "dummy-prefix X_TOKEN=dummy-suffix",
        "dummy-prefix\n-----BEGIN PRIVATE KEY-----\ndummy-body\n-----END PRIVATE KEY-----\ndummy-suffix",
    ],
)
def test_a_known_secret_holding_another_credential_is_hidden_whole(monkeypatch, secret):
    """既知の秘密が資格情報の代入や秘密鍵のブロックを含んでも、前後の部分を残さない（#5304 の r6-1）。"""
    monkeypatch.setattr(run_log, "_extra_secrets", [secret])
    got = redact_output(f"E1 {secret}\nnext line")
    assert "dummy" not in got and got.startswith("E1 ") and got.endswith("\nnext line")


def test_a_private_key_block_is_hidden_line_by_line():
    got = redact_output("a\n-----BEGIN PRIVATE KEY-----\n\nbody\n-----END PRIVATE KEY-----\nb")
    assert got.split("\n") == ["a", *[run_log.secret_lines.MASK] * 4, "b"]
