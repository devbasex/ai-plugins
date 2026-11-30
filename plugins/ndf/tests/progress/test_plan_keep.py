"""見守りプロセスの判断と、起動し直しの環境（#4304 の決定 2・14、I7・I8）。子のプロセスは起動せず、時間を待たない。"""

from __future__ import annotations

import json
import stat

import pytest

from ndf.progress.plan import keep, keep_decide
from ndf.progress.plan.keep_decide import Policy, Seen, State, Step

POLICY = Policy(seconds=5, max_seconds=30, attempts=5, stable_seconds=600)
OWN, NEW, NEWER = "1.0.0", "1.1.0", "1.2.0"


def _seen(child="running", outcome=None, error=None, installed=OWN, formats=None, uptime=0.0):
    return Seen(child, outcome, error, installed, formats, uptime)


def _decide(state=State(OWN), **seen):
    return keep_decide.decide(POLICY, state, _seen(**seen))


def test_no_child_is_started():
    assert _decide(child="none") == (Step("start"), State(OWN))


@pytest.mark.parametrize("outcome", ["completed", "stopped", "paused", "cancel_failed"])
def test_a_final_outcome_finishes_without_restarting(outcome):
    assert _decide(State(OWN, failures=4), child="exited", outcome=outcome)[0] == Step("finish")


def test_failures_wait_with_a_doubled_interval_capped_and_the_last_attempt_gives_up():
    state, waits = State(OWN), []
    for _ in range(4):
        step, state = _decide(state, child="exited", error="boom")
        waits.append((step.kind, step.seconds))
    assert waits == [("wait", 5), ("wait", 10), ("wait", 20), ("wait", 30)]
    step, state = _decide(state, child="exited", error="boom")
    assert step == Step("give_up", reason="boom")
    assert (state.failures, state.last_error) == (5, "boom")


def test_failures_reset_only_after_the_child_stays_up_for_stable_seconds():
    failed = State(OWN, failures=3)
    assert _decide(failed, uptime=599.0) == (Step("watch"), failed)
    assert _decide(failed, uptime=600.0) == (Step("watch"), State(OWN))


def test_probe_is_needed_only_for_an_installed_version_not_yet_judged():
    assert not keep_decide.needs_probe(State(OWN), OWN)
    assert not keep_decide.needs_probe(State(OWN), None)
    assert keep_decide.needs_probe(State(OWN), NEW)
    assert not keep_decide.needs_probe(State(OWN, checked=NEW), NEW)
    assert keep_decide.needs_probe(State(OWN, checked=NEW), NEWER)


def test_the_same_formats_migrate():
    assert _decide(installed=NEW, formats="same")[0].kind == "migrate"


def test_different_formats_are_told_once_and_remembered():
    step, state = _decide(installed=NEW, formats="different")
    assert step == Step("tell_format", reason=NEW)
    assert state == State(OWN, told_format=True, checked=NEW)
    assert not keep_decide.needs_probe(state, NEW)
    step, state = _decide(state, installed=NEWER, formats="different")
    assert (step.kind, state.checked) == ("watch", NEWER)


def test_missing_formats_watch_and_remember_the_version():
    assert _decide(installed=NEW, formats="missing") == (Step("watch"), State(OWN, checked=NEW))


def test_unreadable_formats_neither_migrate_nor_remember():
    step, state = _decide(installed=NEW, formats=None)
    assert (step.kind, state) == ("watch", State(OWN))
    assert keep_decide.needs_probe(state, NEW)


def test_a_plan_with_secrets_or_a_given_up_keeper_is_not_restartable():
    assert keep_decide.restartable([], False)
    assert not keep_decide.restartable(["ANTHROPIC_API_KEY"], False)
    assert not keep_decide.restartable([], True)


def test_the_keep_limits_come_from_the_settings():
    assert keep.policy() == Policy(seconds=5, max_seconds=300, attempts=5, stable_seconds=600)


FALLBACK = "NDF_SUPERVISE_CLAUDE_FALLBACK"
PLAIN_FALLBACK = "CLAUDE_CODE_USE_BEDROCK=1 AWS_PROFILE=p AWS_REGION=us-east-1"
USERINFO_URL = "http://user:pw-secret@host:8080"
QUERY_URL = "https://gw.example/v1?api_key=pw-secret"
AWS_KEYS = {"AWS_ACCESS_KEY_ID": "i", "AWS_SECRET_ACCESS_KEY": "s", "AWS_SESSION_TOKEN": "t"}
LOGIN = {"ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_OAUTH_TOKEN": "o"}
FOUNDRY_KEYS = {"ANTHROPIC_FOUNDRY_API_KEY": "f", "ANTHROPIC_FOUNDRY_AUTH_TOKEN": "g"}
GATEWAY = {"ANTHROPIC_AUTH_TOKEN": "t", "ANTHROPIC_CUSTOM_HEADERS": "h"}
ALL_SECRETS = {**LOGIN, **AWS_KEYS, "AWS_BEARER_TOKEN_BEDROCK": "b", "ANTHROPIC_AWS_API_KEY": "k", **FOUNDRY_KEYS}


@pytest.mark.parametrize(
    "provider, counted",
    [
        (None, set(LOGIN)),
        ("CLAUDE_CODE_USE_BEDROCK", {*AWS_KEYS, "AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY"}),
        ("CLAUDE_CODE_USE_ANTHROPIC_AWS", {*AWS_KEYS, "AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY"}),
        ("CLAUDE_CODE_USE_MANTLE", {*AWS_KEYS, "AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY"}),
        ("CLAUDE_CODE_USE_FOUNDRY", set(FOUNDRY_KEYS)),
        ("CLAUDE_CODE_USE_VERTEX", set()),
        ("CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", set()),
    ],
)
def test_counted_secrets_follow_the_chosen_provider(provider, counted):
    chosen = {provider: "1"} if provider else {}
    assert set(keep.counted_secrets({**ALL_SECRETS, **chosen})) == counted
    assert set(keep.counted_secrets({**ALL_SECRETS, **chosen, **GATEWAY})) == counted | set(GATEWAY)


def test_an_unresolved_provider_choice_counts_both_the_provider_keys_and_the_login_keys():
    counted = keep.counted_secrets({**ALL_SECRETS, "CLAUDE_CODE_USE_BEDROCK": "enabled"})
    assert set(counted) == {*LOGIN, *AWS_KEYS, "AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY"}


def test_keys_of_a_provider_that_is_not_chosen_are_not_counted():
    assert keep.counted_secrets({**AWS_KEYS, **FOUNDRY_KEYS, "CLAUDE_CODE_USE_BEDROCK": "0"}) == []


@pytest.mark.parametrize(
    "value, counted",
    [
        (PLAIN_FALLBACK, []),
        ("", []),
        ("ANTHROPIC_API_KEY=a", [FALLBACK]),
        ("CLAUDE_CODE_USE_BEDROCK=1 GH_TOKEN=x", [FALLBACK]),
        ("CLAUDE_CODE_USE_BEDROCK=1 'AWS_REGION=x", [FALLBACK]),
        ("not-a-pair", [FALLBACK]),
        (f"{PLAIN_FALLBACK} ANTHROPIC_MODEL=m", []),
        # 環境変数の表に無い名前は、秘密でないと言えないので数える
        ("CLAUDE_CODE_USE_BEDROCK=1 GITHUB_TOKEN=x", [FALLBACK]),
        ("CLAUDE_CODE_USE_FOUNDRY=1 AZURE_CLIENT_SECRET=x", [FALLBACK]),
        (f"CLAUDE_CODE_USE_BEDROCK=1 HTTPS_PROXY={USERINFO_URL}", [FALLBACK]),
        (f"CLAUDE_CODE_USE_BEDROCK=1 ANTHROPIC_BEDROCK_BASE_URL={USERINFO_URL}", [FALLBACK]),
        (f"CLAUDE_CODE_USE_BEDROCK=1 ANTHROPIC_BEDROCK_BASE_URL={QUERY_URL}", [FALLBACK]),
    ],
)
def test_a_fallback_declaration_is_counted_when_it_holds_a_secret_or_cannot_be_read(value, counted):
    assert keep.counted_secrets({FALLBACK: value}) == counted


def test_a_secret_variable_defined_as_empty_is_not_counted():
    assert keep.counted_secrets({name: "" for name in (*ALL_SECRETS, *GATEWAY)}) == []


@pytest.mark.parametrize("url", [USERINFO_URL, QUERY_URL])
def test_a_url_with_userinfo_or_a_query_is_counted_and_not_saved(tmp_path, url):
    environ = {"ANTHROPIC_BASE_URL": url, "ANTHROPIC_BEDROCK_BASE_URL": "https://host/path@x"}
    keep.save_start(tmp_path, tmp_path, environ)
    assert "pw-secret" not in (tmp_path / keep.START_FILE).read_text()
    got = keep.read_start(tmp_path)
    assert got["counted"] == ["ANTHROPIC_BASE_URL"]
    assert got["env"] == {"ANTHROPIC_BEDROCK_BASE_URL": "https://host/path@x"}


@pytest.mark.parametrize(
    "declared, keys",
    [
        (PLAIN_FALLBACK, AWS_KEYS),
        ("CLAUDE_CODE_USE_FOUNDRY=1 ANTHROPIC_FOUNDRY_RESOURCE=r", FOUNDRY_KEYS),
    ],
)
def test_keys_of_a_provider_chosen_in_the_fallback_declaration_are_counted(declared, keys):
    # 親の環境は提供元を選んでいないので、提供元を使わない認証も数える
    assert set(keep.counted_secrets({FALLBACK: declared, **keys, **LOGIN})) == set(keys) | set(LOGIN)


def test_the_start_file_holds_only_kept_values_and_secret_names(tmp_path):
    record = tmp_path / "record"
    environ = {
        "CLAUDE_CONFIG_DIR": "/c",
        "CLAUDE_CODE_PLUGIN_CACHE_DIR": "/p",
        "AWS_REGION": "r",
        "ANTHROPIC_API_KEY": "sk-secret",
        "GH_TOKEN": "gh-secret",
        "GITHUB_TOKEN": "github-secret",
        "HOME": "/h",
        FALLBACK: PLAIN_FALLBACK,
    }
    keep.save_start(record, tmp_path, environ)
    path = record / keep.START_FILE
    assert json.loads(path.read_text()) == {
        "cwd": str(tmp_path),
        "env": {"CLAUDE_CONFIG_DIR": "/c", "CLAUDE_CODE_PLUGIN_CACHE_DIR": "/p", "AWS_REGION": "r", FALLBACK: PLAIN_FALLBACK},
        "counted": ["ANTHROPIC_API_KEY"],
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert keep.read_start(record) == json.loads(path.read_text())
    assert [p.name for p in record.iterdir()] == [keep.START_FILE]


@pytest.mark.parametrize("value", ["ANTHROPIC_API_KEY=sk-secret", "sk-secret"])
def test_a_secret_or_unreadable_fallback_leaves_only_its_name(tmp_path, value):
    keep.save_start(tmp_path, tmp_path, {FALLBACK: value})
    assert "sk-secret" not in (tmp_path / keep.START_FILE).read_text()
    assert keep.read_start(tmp_path)["counted"] == [FALLBACK]


def test_no_secret_variable_is_ever_saved(tmp_path):
    keep.save_start(tmp_path, tmp_path, {**ALL_SECRETS, **GATEWAY})
    assert keep.read_start(tmp_path)["env"] == {}


@pytest.mark.parametrize("body", [None, "{", "[]", '{"cwd": 1, "env": {}, "counted": []}', '{"cwd": "/w", "env": {"A": 1}}'])
def test_a_missing_or_broken_start_file_reads_as_none(tmp_path, body):
    if body is not None:
        (tmp_path / keep.START_FILE).write_text(body)
    assert keep.read_start(tmp_path) is None


def _saved(**env):
    return {"cwd": "/w", "env": env, "counted": []}


def test_restart_env_replaces_a_lane_account_with_the_values_at_start():
    caller = {
        "CLAUDE_CONFIG_DIR": "/lane",
        "NDF_SHARED_CONFIG_DIR": "",
        "NDF_CLAUDE_ACCOUNT": "lane",
        "NDF_ACCOUNT_GENERATION": "g",
        "NDF_CLAUDE_API_KEY_NAME": "n",
        "ANTHROPIC_API_KEY": "sk",
        "ANTHROPIC_BASE_URL": "u",
        "ANTHROPIC_MODEL": "lane-model",
        "CLAUDE_CODE_USE_VERTEX": "1",
        "CLAUDE_CODE_PLUGIN_CACHE_DIR": "/lane/plugins",
        "NDF_RELAY_PLAN": "p",
        "NDF_RELAY_SESSION": "s",
        "NDF_ORGANIZER_DIR": "/o",
        "NDF_PLAN_RUN_ID": "r",
        "CLAUDECODE": "1",
        FALLBACK: PLAIN_FALLBACK,
        "PATH": "/bin",
        "GH_TOKEN": "gh",
    }
    got = keep.restart_env(caller, _saved(CLAUDE_CODE_PLUGIN_CACHE_DIR="/start/plugins", CODEX_HOME="/codex"))
    assert got == {"PATH": "/bin", "GH_TOKEN": "gh", "CLAUDE_CODE_PLUGIN_CACHE_DIR": "/start/plugins", "CODEX_HOME": "/codex"}


def test_restart_env_takes_the_model_from_the_start():
    assert keep.restart_env({"ANTHROPIC_MODEL": "lane"}, _saved(ANTHROPIC_MODEL="start")) == {"ANTHROPIC_MODEL": "start"}


def test_restart_env_keeps_the_fallback_saved_at_start():
    got = keep.restart_env({FALLBACK: "ANTHROPIC_API_KEY=sk"}, _saved(**{FALLBACK: PLAIN_FALLBACK}))
    assert got == {FALLBACK: PLAIN_FALLBACK}


def test_restart_env_keeps_aws_keys_only_when_neither_side_chooses_an_aws_provider():
    assert keep.restart_env(dict(AWS_KEYS), _saved()) == AWS_KEYS
    assert keep.restart_env({**AWS_KEYS, "CLAUDE_CODE_USE_BEDROCK": "1"}, _saved()) == {}
    assert keep.restart_env(dict(AWS_KEYS), _saved(CLAUDE_CODE_USE_MANTLE="1")) == {"CLAUDE_CODE_USE_MANTLE": "1"}


def test_restart_env_drops_aws_keys_when_a_fallback_declaration_chooses_an_aws_provider():
    assert keep.restart_env(dict(AWS_KEYS), _saved(**{FALLBACK: PLAIN_FALLBACK})) == {FALLBACK: PLAIN_FALLBACK}
    assert keep.restart_env({**AWS_KEYS, FALLBACK: PLAIN_FALLBACK}, _saved()) == {}
