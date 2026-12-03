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
