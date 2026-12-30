"""`secret_lines.redact` が、秘密の値の所だけを終わりまで伏せ、前後の文を残す（#7608）。値はどれも作り物。"""

from __future__ import annotations

import pytest

from ndf.adapters.secret_lines import MASK, redact

A = "a1B2c3D4e5" * 4
TOKENS = [
    "AKIA" + "ABCDEFGH01234567",
    "ASIA" + "ABCDEFGH01234567",
    "ghp_" + A,
    "github_pat_" + A,
    "glpat-" + A,
    "gldt-" + A,
    "xoxb-" + A,
    "sk-" + A,
    "sk_live_" + A,
    "AIza" + A,
    "ya29." + A,
    "npm_" + A,
    "pypi-" + A,
    f"eyJ{A}.eyJ{A}.{A}",
]
BEGIN, END = "-----BEGIN RSA PRIVATE KEY-----", "-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize("token", TOKENS)
def test_only_the_token_is_hidden_in_its_line(token):
    assert redact(f"ログに {token} が出たので、直した") == f"ログに {MASK} が出たので、直した"


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("rest", ["/tail+rest==", ".tail-rest", ":tail_rest", ",tailrest"])
def test_the_value_following_a_token_is_hidden_to_its_end(token, rest):
    assert redact(f"前 {token}{rest} 後") == f"前 {MASK} 後"


@pytest.mark.parametrize("name", ["password", "passwd", "secret", "token", "api_key", "api-key", "apikey", "access_key", "TOKEN"])
@pytest.mark.parametrize("sign", ["=", ": "])
def test_only_the_assigned_value_is_hidden(name, sign):
    assert redact(f"設定の {name}{sign}abcdefgh を読む") == f"設定の {name}{sign}{MASK} を読む"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('前 password="abcdefgh の続き \\" も値" 後', f'前 password="{MASK}" 後'),
        ("前 password='abcdefgh\n2 行目の値' 後", f"前 password='{MASK}' 後"),
        ('前 password="abcdefgh の続き\n次の行', f'前 password="{MASK}'),
        ("前 password=abcdefg\\ rest 後", f"前 password={MASK} 後"),
        ('前 password=abcdefgh"in quotes"rest 後', f"前 password={MASK} 後"),
        ('前 "password=abcdefgh" と "後"', f'前 "password={MASK} と "後"'),
        ("password=abcdefgh。次の文", f"password={MASK}。次の文"),
        ("password=ab、cdefghi 後", f"password={MASK} 後"),
        ("token=abcdefgh と secret=ijklmnop の 2 つ", f"token={MASK} と secret={MASK} の 2 つ"),
    ],
)
def test_the_assigned_value_ends_where_its_quoting_ends(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("login", ["user:pass", "user:p@ss", "user:p@s/s", 'user:p"ss'])
def test_only_the_login_is_hidden_in_a_url(login):
    assert redact(f"取得元は https://{login}@example.com/x で、続きがある") == f"取得元は https://{MASK}@example.com/x で、続きがある"


@pytest.mark.parametrize("glue", ["\n", "\\n", "\n+"])
def test_a_key_block_is_hidden_to_its_last_line(glue):
    block = glue.join([BEGIN, "MIIEbody1", "MIIEbody2", END])
    assert redact(f"前の文 {block} 後の文\n次の行") == f"前の文 {MASK} 後の文\n次の行"


def test_a_key_block_without_its_end_is_hidden_to_the_end_of_the_text():
    assert redact(f"前の文\n{BEGIN}\nMIIEbody1\nMIIEbody2") == f"前の文\n{MASK}"


def test_a_mention_of_the_key_marker_hides_only_its_line():
    assert redact("行は `-----BEGIN` で始まる\n次の行") == f"行は `{MASK}\n次の行"


def test_a_value_inside_another_value_is_hidden_once():
    assert redact(f"前 secret: {BEGIN}\nMIIEbody\n{END} 後") == f"前 secret: {MASK} 後"
    assert redact(f"前 token={TOKENS[2]} 後") == f"前 token={MASK} 後"


@pytest.mark.parametrize("text", ["token: 短い", "tokens を数える", "https://example.com/a@b", "sk-short"])
def test_text_without_a_secret_stays(text):
    assert redact(text) == text


PAIR = "wJalr/FAKE+" + A[:29]  # 作り物の AWS のシークレットアクセスキー


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            f"AWS_ACCESS_KEY_ID={TOKENS[0]} AWS_SECRET_ACCESS_KEY={PAIR} aws s3 ls",
            f"AWS_ACCESS_KEY_ID={MASK} AWS_SECRET_ACCESS_KEY={MASK} aws s3 ls",
        ),
        (f"aws_access_key_id={TOKENS[0]} aws_secret_access_key={PAIR} 後", f"aws_access_key_id={MASK} aws_secret_access_key={MASK} 後"),
        (
            f"export AWS_ACCESS_KEY_ID={TOKENS[0]}\nexport AWS_SECRET_ACCESS_KEY='{PAIR}'\naws s3 ls",
            f"export AWS_ACCESS_KEY_ID={MASK}\nexport AWS_SECRET_ACCESS_KEY='{MASK}'\naws s3 ls",
        ),
        (f"DB_PASSWORD=short GH_TOKEN={TOKENS[2]} run", f"DB_PASSWORD={MASK} GH_TOKEN={MASK} run"),
        (
            f'{{"AccessKeyId": "{TOKENS[0]}", "SecretAccessKey": "{PAIR}", "n": 1}}',
            f'{{"AccessKeyId": "{MASK}", "SecretAccessKey": "{MASK}", "n": 1}}',
        ),
        (f"tool --key {TOKENS[0]} --secret-key {PAIR} --strict", f"tool --key {MASK} --secret-key {MASK} --strict"),
        (
            f"aws configure set aws_access_key_id {TOKENS[0]} && aws configure set aws_secret_access_key {PAIR} && ls",
            f"aws configure set aws_access_key_id {MASK} && aws configure set aws_secret_access_key {MASK} && ls",
        ),
        (f"{TOKENS[0]} Authorization: Bearer {PAIR} 後", f"{MASK} Authorization: Bearer {MASK} 後"),
    ],
)
def test_a_named_value_next_to_another_secret_is_hidden_too(text, expected):
    """前は文の全体を伏せて隠れていた、別の秘密に並ぶ値を残さない（AWS のキーの組など）。"""
    assert redact(text) == expected


@pytest.mark.parametrize("text", ["def f(secrets: list[str])", "max_tokens = 1234567890", "--token-file path/to/file"])
def test_a_credential_like_name_alone_does_not_hide_its_value(text):
    assert redact(text) == text
