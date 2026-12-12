"""見守りプロセスの判断と、起動し直しの環境（#4304 の決定 2・14、I7・I8）。子のプロセスは起動せず、時間を待たない。"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.progress import store
from ndf.progress.plan import keep, keep_decide
from ndf.progress.plan.keep_decide import Policy, Seen, State, Step
from plan_cli_calls import run_cli, write_plan_file
from plan_decls import decl, doc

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


# --- 見守りプロセスの本体（#4304 の受け入れ条件 6・I7・I8。子のプロセスは起動せず、時間を待たない） ----------------------------


def test_the_second_holder_of_the_keep_lock_gets_nothing_and_alive_sees_the_first(tmp_path):
    record = tmp_path / "rec"
    assert not keep.alive(record)
    first = keep.hold_lock(record)
    assert first is not None and keep.alive(record)
    assert keep.hold_lock(record) is None
    first.close()
    assert not keep.alive(record)


def test_a_lock_descriptor_handed_over_by_a_migration_is_used_without_reopening(tmp_path):
    record = tmp_path / "rec"
    held = keep.hold_lock(record)
    fd = os.dup(held.fileno())  # 置き換わった先が持つディスクリプタ（同じ開いたファイルを指す）
    os.set_inheritable(fd, True)
    handed = keep.hold_lock(record, fd)
    # 開き直さずに渡されたディスクリプタを使い、子へ継承しない設定へ戻す。排他は取られたまま
    assert handed is not None and handed.fileno() == fd and not os.get_inheritable(fd)
    held.close()
    assert keep.alive(record) and keep.hold_lock(record) is None
    handed.close()
    assert not keep.alive(record)


def test_a_descriptor_that_does_not_point_to_the_keep_lock_is_ignored(tmp_path):
    other = (tmp_path / "other").open("a+")
    held = keep.hold_lock(tmp_path / "rec", other.fileno())
    assert held is not None and held.fileno() != other.fileno()
    assert keep.hold_lock(tmp_path / "rec", other.fileno()) is None


def test_detach_starts_the_keep_subcommand_with_the_given_environment_and_logs_under_the_record_dir(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    seen = {}

    class _Proc:
        pid = 4343

    real = keep.subprocess.Popen

    def popen(argv, **kw):
        if not hasattr(kw.get("stdout"), "name"):
            return real(argv, **kw)
        seen.update(argv=argv, kw=kw)
        return _Proc()

    monkeypatch.setattr(keep.subprocess, "Popen", popen)
    assert keep.detach("p6", tmp_path, {"A": "1"}) == 4343
    assert seen["argv"][-3:] == ["lanes", "keep", "p6"]
    assert seen["kw"]["env"] == {"A": "1"} and seen["kw"]["cwd"] == str(tmp_path) and seen["kw"]["start_new_session"]
    assert seen["kw"]["stdout"].name == str(tmp_path / ".ndf" / "parallel" / "p6" / "run.log")


def _view(state="running", *requests):
    return SimpleNamespace(state=state, open_requests=lambda: list(requests))


def _ensure(tmp_path, monkeypatch, view, saved=None, alive=False):
    calls = []
    monkeypatch.setattr(keep, "alive", lambda record: alive)
    monkeypatch.setattr(keep, "detach", lambda plan, cwd, env: calls.append((plan, cwd, dict(env))) or 1)
    where = SimpleNamespace(cwd=tmp_path)
    monkeypatch.setattr(keep.plan_run, "record_dir", lambda cwd, plan: tmp_path / "rec")
    if saved is not None:
        record = tmp_path / "rec"
        keep.save_start(record, tmp_path / "started", saved)
    return keep.ensure(where, "p6", view, {"CALLER": "x"}), calls


def test_ensure_restarts_a_missing_keeper_in_the_saved_work_dir(tmp_path, monkeypatch):
    got, calls = _ensure(tmp_path, monkeypatch, _view(), saved={"CLAUDE_CONFIG_DIR": "/c"})
    assert got == ("restarted", None)
    assert calls == [("p6", tmp_path / "started", {"CALLER": "x", "CLAUDE_CONFIG_DIR": "/c"})]


def test_ensure_does_nothing_when_the_keeper_is_alive_or_the_plan_is_not_running(tmp_path, monkeypatch):
    assert _ensure(tmp_path, monkeypatch, _view(), alive=True) == (("up", None), [])
    assert _ensure(tmp_path, monkeypatch, _view("paused")) == (("idle", None), [])


@pytest.mark.parametrize(
    "view, saved",
    [
        (_view(), {"ANTHROPIC_API_KEY": "a"}),
        (_view("running", SimpleNamespace(body={"kind": "run_down", "gave_up": True})), {}),
        (_view(), None),
    ],
    ids=["secrets", "given-up", "no-start-file"],
)
def test_ensure_warns_without_starting_for_a_plan_with_secrets_a_given_up_keeper_or_no_start_file(tmp_path, monkeypatch, view, saved):
    (state, warning), calls = _ensure(tmp_path, monkeypatch, view, saved=saved)
    assert state == "down" and "ndf lanes start --resume p6" in warning and calls == []


def _probe(formats_in_result, code=0):
    out = {"metrics": {} if formats_in_result is None else {"formats": formats_in_result}}
    ran = SimpleNamespace(stdout=f"noise\n{json.dumps(out)}\n", returncode=code)
    return keep.probe(Path("/x/bin/ndf"), "p6", Path("/w"), lambda argv, **kw: ran)


def test_probe_compares_the_installed_formats_with_its_own():
    own = keep.lane.current_formats()
    assert _probe(own) == "same"
    assert _probe({**own, "table_version": store.IN_PLACE_FROM}) == "same"
    assert _probe({**own, "table_version": store.SCHEMA_VERSION + 1}) == "different"
    assert _probe([]) == "different"
    assert _probe({**own, "state_machine": 999}) == "different"
    assert _probe(None) == "missing"
    assert _probe(own, code=1) is None


def test_probe_returns_none_when_the_subcommand_cannot_be_run_or_prints_no_json():
    def broken(argv, **kw):
        raise OSError("no such file")

    assert keep.probe(Path("/x"), "p6", Path("/w"), broken) is None
    ran = SimpleNamespace(stdout="not json", returncode=0)
    assert keep.probe(Path("/x"), "p6", Path("/w"), lambda argv, **kw: ran) is None


class _Child:
    """終わる時を決めた子の偽。`script` の値を 1 回の `poll` ごとに順に返し、終わったら出力（結果 JSON）を書く。"""

    pid = 7

    def __init__(self, polls, output=""):
        self.polls, self.output, self.stopped = list(polls), output, []

    def poll(self):
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]

    def terminate(self):
        self.stopped.append("term")

    def kill(self):
        self.stopped.append("kill")

    def wait(self, timeout=None):
        self.stopped.append(("wait", timeout))
        return 0


def _done(outcome):
    return json.dumps({"summary": "終わり", "metrics": {"outcome": outcome}}) + "\n"


class _Kit:
    """`keep.Ports` の偽。起動する子を順に渡し、睡眠・知らせ・置き換えを記録する。"""

    def __init__(self, tmp_path, children, installed=None, probes=()):
        self.children, self.sleeps, self.downs, self.replaced, self.probed = list(children), [], [], [], []
        self.entry = installed or tmp_path / "own" / "bin" / "ndf"
        self.probes = list(probes)
        self.told = False
        self.clock_now = 0.0

    def ports(self):
        def spawn(argv, cwd, log):
            # 見守りプロセスの子は常に --instructed 付き（指示は start だけが書く）
            assert argv[1:] == ["lanes", "run", "p6", "--instructed"]
            child = self.children.pop(0)
            log.write(child.output.encode())
            return child

        def probe(entry, plan, cwd):
            self.probed.append(entry)
            return self.probes.pop(0)

        return keep.Ports(
            installed=lambda cwd: self.entry,
            own_entry=lambda: Path("/own/bin/ndf"),
            spawn=spawn,
            probe=probe,
            open_run_down=lambda where, plan, body, reason: self.downs.append(body),
            run_down_told=lambda where, plan: self.told,
            replace=lambda entry, argv: self.replaced.append((entry, argv, os.get_inheritable(int(argv[-1])))),
            sleep=self.sleeps.append,
            clock=lambda: self.clock_now,
            poll=lambda: 60.0,
        )


def _installed_new(tmp_path) -> Path:
    """導入済みの新しいバージョン（`NEW`）を置き、そのエントリポイントのパスを返す。"""
    root = tmp_path / "new"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": NEW}), encoding="utf-8")
    return root / "bin" / "ndf"


@pytest.fixture
def kit(tmp_path, monkeypatch):
    monkeypatch.setattr(keep.launch, "OWN_VERSION", OWN)
    monkeypatch.setattr(keep, "policy", lambda: POLICY)
    where = SimpleNamespace(cwd=tmp_path)
    monkeypatch.setattr(keep.plan_run, "record_dir", lambda cwd, plan: tmp_path / "rec")
    return where, lambda children, **kw: _Kit(tmp_path, children, **kw)


def test_the_keeper_finishes_when_the_child_ends_with_a_final_outcome(kit):
    where, make = kit
    fake = make([_Child([0], _done("completed"))])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "completed"}
    assert fake.sleeps == [] and fake.downs == []


def test_the_keeper_restarts_a_child_that_ended_abnormally_after_an_interval_and_gives_up_after_the_limit(kit):
    where, make = kit
    fake = make([_Child([1], "Traceback\n") for _ in range(5)])
    got = keep.run(where, "p6", fake.ports())
    assert got["outcome"] == "gave_up" and fake.sleeps == [5, 10, 20, 30]
    assert [(d["kind"], d["gave_up"]) for d in fake.downs] == [("run_down", True)]


def test_the_keeper_watches_a_running_child_until_it_ends(kit):
    where, make = kit
    fake = make([_Child([None, None, 0], _done("paused"))])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "paused"}
    assert fake.sleeps == [60.0, 60.0]


def test_a_second_keeper_does_nothing_and_a_handed_over_lock_is_used(kit, tmp_path):
    where, make = kit
    held = keep.hold_lock(tmp_path / "rec")
    fake = make([])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "already"} and fake.sleeps == []
    fd = os.dup(held.fileno())
    fake = make([_Child([0], _done("completed"))])
    assert keep.run(where, "p6", fake.ports(), lock_fd=fd) == {"outcome": "completed"}
    held.close()


def test_the_keeper_migrates_to_an_installed_version_of_the_same_formats_keeping_the_lock(kit, tmp_path):
    where, make = kit
    entry = _installed_new(tmp_path)
    child = _Child([None])
    fake = make([child], installed=entry, probes=["same"])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "migrated"}
    used, argv, inheritable = fake.replaced[0]
    assert argv[:5] == [used, "lanes", "keep", "p6", "--lock-fd"] and used == str(entry)
    assert inheritable and child.stopped == ["term", ("wait", 5)]


@pytest.mark.parametrize("old_keeper", [True, False], ids=["from-the-previous-version", "from-this-version"])
def test_a_plan_in_a_version_2_store_is_handed_over_by_the_real_status(kit, tmp_path, no_git, capsys, monkeypatch, old_keeper):
    """バージョン 2 の保存先の計画は、新しいバージョンの実際の `status` の結果で引き継がれる（#5101）。"""
    where, make = kit
    assert run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", doc(decl("a", [[1]]))))[0] == 0
    code, status = run_cli(capsys, "status", "p6")
    if old_keeper:  # 前のバージョンの見守りプロセスは、自分の形の番号（表のバージョン 2）と完全一致で比べる
        own = {**keep.lane.current_formats(), "table_version": 2}
        monkeypatch.setattr(keep.lane, "same_formats", lambda got: got == own)
    entry = _installed_new(tmp_path)
    fake = make([_Child([None])], installed=entry)
    ran = SimpleNamespace(stdout=json.dumps(status), returncode=code)
    ports = replace(fake.ports(), probe=lambda entry, plan, cwd: keep.probe(entry, plan, cwd, lambda argv, **kw: ran))
    assert keep.run(where, "p6", ports) == {"outcome": "migrated"} and fake.downs == []


def test_the_keeper_tells_a_format_difference_once_and_does_not_probe_the_same_version_again(kit, tmp_path):
    where, make = kit
    entry = _installed_new(tmp_path)
    fake = make([_Child([None, None, None, 0], _done("completed"))], installed=entry, probes=["different"])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "completed"}
    assert len(fake.probed) == 1
    assert [(d["kind"], d["gave_up"], d["installed"]) for d in fake.downs] == [("run_down", False, NEW)]


def test_a_format_difference_already_told_is_not_told_again(kit, tmp_path):
    where, make = kit
    entry = _installed_new(tmp_path)
    fake = make([_Child([None, 0], _done("completed"))], installed=entry, probes=["different"])
    fake.told = True
    keep.run(where, "p6", fake.ports())
    assert fake.downs == []
