"""見守りプロセスの判断と、起動し直しの環境（#4304 の決定 2・14、I7・I8）。子のプロセスは起動せず、時間を待たない。"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.progress.plan import keep, keep_decide
from ndf.progress.plan.keep_decide import Policy, Seen, State, Step

POLICY = Policy(seconds=5, max_seconds=30, attempts=5, stable_seconds=600)
OWN, NEW, NEWER = "1.0.0", "1.1.0", "1.2.0"


def _seen(child="running", outcome=None, error=None, installed=OWN, formats=None, uptime=0.0, kind=None):
    return Seen(child, outcome, error, installed, formats, uptime, kind=kind)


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
        self.reasons = []
        self.entry = installed or tmp_path / "own" / "bin" / "ndf"
        self.probes = list(probes)
        self.told = False
        # 実行記録で状態が `ERROR` の実行の ID（`Ports.failed_among` が絞って返す）。None なら記録を読めない
        self.failed = [keep.plan_run.workflow_id("p6")]
        # 読むたびに先頭から使う `failed` の値（空なら `failed` を使う）。読み直しで読めるようになる記録を作る
        self.reads = []
        # 開き直した知らせ（閉じたキー・本文・理由）。`still_open` が偽なら `start` が閉じた後として開き直さない
        self.replaced_downs, self.still_open = [], True
        # 知らせ直しの書き込みのうち、計画の DB の混雑（`StoreBusy`）で断る回数と、実行記録を照会した回数
        self.busy_writes, self.queries = 0, 0
        # この回数だけ照会した後に `start` が知らせを閉じる（None なら閉じない）
        self.close_after_queries = None
        self.clock_now = 0.0

    def _failed_among(self, where, plan, ids):
        self.queries += 1
        if self.queries == self.close_after_queries:
            self.still_open = False
        failed = self.reads.pop(0) if self.reads else self.failed
        return None if failed is None else [i for i in ids if i in failed]

    def _open(self, where, plan, body, reason):
        self.downs.append(body)
        self.reasons.append(reason)
        return f"r{len(self.downs)}"

    def _replace(self, where, plan, key, body, reason):
        if self.busy_writes:
            self.busy_writes -= 1
            raise keep.store.StoreBusy("混雑")
        if self.still_open:
            self.replaced_downs.append((key, body, reason))
        return self.still_open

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
            open_run_down=self._open,
            replace_run_down=self._replace,
            run_down_open=lambda where, plan, key: self.still_open,
            run_down_told=lambda where, plan: self.told,
            failed_among=self._failed_among,
            replace=lambda entry, argv: self.replaced.append((entry, argv, os.get_inheritable(int(argv[-1])))),
            sleep=self.sleeps.append,
            clock=lambda: self.clock_now,
            poll=lambda: 60.0,
        )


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
    root = tmp_path / "new"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": NEW}), encoding="utf-8")
    child = _Child([None])
    fake = make([child], installed=root / "bin" / "ndf", probes=["same"])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "migrated"}
    entry, argv, inheritable = fake.replaced[0]
    assert argv[:5] == [entry, "lanes", "keep", "p6", "--lock-fd"] and entry == str(root / "bin" / "ndf")
    assert inheritable and child.stopped == ["term", ("wait", 5)]


def test_the_keeper_tells_a_format_difference_once_and_does_not_probe_the_same_version_again(kit, tmp_path):
    where, make = kit
    root = tmp_path / "new"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": NEW}), encoding="utf-8")
    fake = make([_Child([None, None, None, 0], _done("completed"))], installed=root / "bin" / "ndf", probes=["different"])
    assert keep.run(where, "p6", fake.ports()) == {"outcome": "completed"}
    assert len(fake.probed) == 1
    assert [(d["kind"], d["gave_up"], d["installed"]) for d in fake.downs] == [("run_down", False, NEW)]


def test_a_format_difference_already_told_is_not_told_again(kit, tmp_path):
    where, make = kit
    root = tmp_path / "new"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": NEW}), encoding="utf-8")
    fake = make([_Child([None, 0], _done("completed"))], installed=root / "bin" / "ndf", probes=["different"])
    fake.told = True
    keep.run(where, "p6", fake.ports())
    assert fake.downs == []


# --- 知らせの原因と続けるコマンド（#5550 の受け入れ条件 10・11） -------------------------------------------------

# 作り物の資格情報。英数字と `_` だけから成るものは、文字の形の検査を通るので、既知の値への解決でしか落とせない
FAKE_SECRETS = ("ghp_" + "Q" * 36, "https://user:" + "pw" * 6 + "@example.com/x", "Alnum_" + "Z9" * 10)
PLAN = "p6"
WORKFLOW = keep.plan_run.workflow_id(PLAN, 2)
KNOWN = keep_decide.Known(steps=frozenset({"deliver", "launch_lane"}), errors=frozenset({"AttributeError"}), runs=frozenset({WORKFLOW}))
# 計画に保存したリクエストとそのレーン
OWNERS = {"req-1": "a", "req-2": "b"}


def _notice(cause, code, failure, known):
    return keep_decide.notice_of(PLAN, cause, code, failure, known)


def _failure(step="launch_lane", error_type="AttributeError", workflow=WORKFLOW, rerun=False, **extra):
    return {
        "workflow": workflow,
        "step": step,
        "error": {"type": error_type, "summary": keep_decide.causes.row("store_busy").meaning},
        "rerun": rerun,
        **extra,
    }


def test_5550_a_workflow_failed_child_gives_up_at_once_without_counting():
    step, state = _decide(child="exited", error="終了コード 1", kind="workflow_failed")
    assert step.kind == "give_up" and state.failures == 0


@pytest.mark.parametrize(
    ("kind", "cause"),
    [("store_busy", "store_busy"), ("workflow_failed", "workflow_failed"), ("invalid", "other"), (None, "other")],
)
def test_5550_notice_cause_folds_the_stop_kind_into_three_causes(kind, cause):
    assert keep_decide.notice_cause(kind) == cause


def test_5550_a_store_busy_notice_names_the_congestion_and_carries_no_failure_items():
    reason, items = _notice("store_busy", 75, None, KNOWN)
    assert reason == f"終了コード 75（{keep_decide.causes.row('store_busy').meaning}）" and items == {}


def test_5550_another_stop_is_a_fixed_sentence():
    reason, items = _notice("other", 1, None, KNOWN)
    assert reason == "終了コード 1（見守りプロセスの子が異常に終わった）" and items == {}


def test_5550_a_workflow_failed_notice_carries_the_step_the_error_and_the_command_to_resume():
    reason, items = _notice("workflow_failed", 1, _failure(), KNOWN)
    assert items == {
        "workflow": WORKFLOW,
        "step": "launch_lane",
        "error": {"type": "AttributeError", "summary": keep_decide.causes.row("store_busy").meaning},
        "command": f"ndf lanes start --resume {PLAN}",
    }
    assert "launch_lane" in reason and "AttributeError" in reason and "--rerun" not in reason


def test_5550_a_failure_that_needs_rerun_puts_rerun_with_the_workflow_into_the_command_and_asks_to_check_first():
    reason, items = _notice("workflow_failed", 1, _failure(rerun=True), KNOWN)
    assert items["command"] == f"ndf lanes start --resume {PLAN} --rerun {WORKFLOW}"
    assert keep_decide.CHECK_OUTSIDE in reason


def test_5550_a_deliver_failure_carries_the_requests_and_unreadable_requests_ask_to_read_the_status():
    requests = [{"request": "req-1", "lane": "a"}]
    reason, items = _notice("workflow_failed", 1, _failure("deliver", requests=requests), KNOWN)
    assert items["requests"] == requests and f"ndf lanes status {PLAN}" not in reason
    reason, items = _notice("workflow_failed", 1, _failure("deliver", requests=None), KNOWN)
    assert items["requests"] is None and f"ndf lanes status {PLAN}" in reason


def test_5550_unknown_step_and_error_type_are_not_carried():
    reason, items = _notice("workflow_failed", 1, _failure("nope", "NoSuchError"), KNOWN)
    assert "step" not in items and items["error"]["type"] == "unknown" and "nope" not in reason


@pytest.mark.parametrize(
    "workflow",
    ["other-run", keep.plan_run.workflow_id(PLAN), keep.plan_run.workflow_id(PLAN, 3), keep.plan_run.workflow_id(PLAN) + "-123456789"],
)
def test_5550_a_workflow_that_is_not_a_failed_run_of_the_record_turns_the_cause_into_other(workflow):
    # この計画の ID の形をしていても、実行記録で失敗した実行でなければ載せない（数字だけの資格情報が紛れても漏らさない）
    reason, items = _notice("workflow_failed", 1, _failure(workflow=workflow), KNOWN)
    assert items == {} and reason == "終了コード 1（見守りプロセスの子が異常に終わった）"


@pytest.mark.parametrize("secret", FAKE_SECRETS)
@pytest.mark.parametrize("field", ["step", "error.type", "workflow", "requests", "summary"])
def test_5550_secrets_in_the_identifiers_of_a_failure_never_reach_the_notice(secret, field):
    failure = _failure("deliver", requests=[{"request": "req-1", "lane": "a"}])
    if field == "error.type":
        failure["error"]["type"] = secret
    elif field == "requests":
        failure["requests"] = [{"request": secret, "lane": secret}]
    elif field == "summary":
        failure["error"]["summary"] = secret
    else:
        failure[field] = secret
    reason, items = _notice("workflow_failed", 1, failure, KNOWN)
    kept = keep_decide.requests_in(items.get("requests"), OWNERS)
    assert secret not in json.dumps([reason, {**items, "requests": kept}], ensure_ascii=False)


@pytest.mark.parametrize("value", [["launch_lane"], {"a": 1}])
def test_5550_identifiers_that_are_not_strings_are_not_resolved(value):
    failure = _failure("deliver", requests=[{"request": value, "lane": value}])
    failure["step"], failure["error"]["type"], failure["error"]["summary"] = value, value, value
    reason, items = _notice("workflow_failed", 1, failure, KNOWN)
    assert "step" not in items and items["error"] == {"type": "unknown", "summary": keep_decide.NO_SUMMARY}
    assert "requests" not in items and keep_decide.requests_in(failure["requests"], OWNERS) is None


def test_5550_requests_are_kept_only_when_every_pair_matches_the_stored_lane():
    both = [{"request": "req-1", "lane": "a"}, {"request": "req-2", "lane": "b"}]
    assert keep_decide.requests_in(both, OWNERS) == both
    assert keep_decide.requests_in([], OWNERS) == []
    # 実在するリクエストに別の実在するレーンを組んだ一覧・計画に無いリクエストを含む一覧からは、受け取りを判断できない
    for bad in ([{"request": "req-1", "lane": "b"}], [*both, {"request": "req-9", "lane": "a"}], [*both, "bad"]):
        assert keep_decide.requests_in(bad, OWNERS) is None
    assert keep_decide.requests_in(None, OWNERS) is None


def test_5550_requests_that_do_not_match_ask_to_read_the_pending_deliveries_again():
    body = {"reason": "理由", "requests": [{"request": "req-1", "lane": "b"}]}
    got, note = keep_decide.checked_requests(PLAN, body, OWNERS)
    assert got["requests"] is None and note == keep_decide.CHECK_REQUESTS.format(plan=PLAN) and note in got["reason"]
    assert keep_decide.checked_requests(PLAN, {"requests": None}, OWNERS) == ({"requests": None}, None)


def _stopped(kind, failure=None, summary="止まった"):
    metrics = {"failure": failure} if failure is not None else {}
    return json.dumps({"summary": summary, "cause": {"kind": kind}, "metrics": metrics}) + "\n"


def test_5550_the_keeper_gives_up_on_a_workflow_failed_child_at_once_and_tells_the_cause_and_command(kit):
    where, make = kit
    failure = _failure(workflow=keep.plan_run.workflow_id(PLAN), summary=FAKE_SECRETS[0])
    fake = make([_Child([1], _stopped("workflow_failed", failure, summary=FAKE_SECRETS[2]))])
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up" and fake.sleeps == []
    (down,) = fake.downs
    assert down["cause"] == "workflow_failed" and down["step"] == "launch_lane"
    assert down["command"] == f"ndf lanes start --resume {PLAN}" and down["error"]["type"] == "AttributeError"
    text = json.dumps([down, fake.reasons, got], ensure_ascii=False)
    assert all(s not in text for s in FAKE_SECRETS)


def test_5550_the_keeper_tells_other_when_the_workflow_is_not_a_failed_run_of_the_record(kit):
    where, make = kit
    fake = make([_Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(PLAN, 2))))])
    keep.run(where, PLAN, fake.ports())
    (down,) = fake.downs
    assert down["cause"] == "other" and "workflow" not in down and "command" not in down


def test_5550_an_unreadable_record_tells_other_without_the_child_values_and_says_how_to_resume(kit):
    where, make = kit
    failure = _failure(workflow=keep.plan_run.workflow_id(PLAN))
    fake = make([_Child([1], _stopped("workflow_failed", failure))])
    fake.failed = None
    keep.run(where, PLAN, fake.ports())
    (down,) = fake.downs
    assert down["cause"] == "other" and "workflow" not in down and "command" not in down
    assert keep_decide.UNVERIFIED.format(plan=PLAN) in down["reason"]
    assert failure["workflow"] not in json.dumps([down, fake.reasons], ensure_ascii=False)
    # 知らせた後に上限の回数まで読み直し、読めなければ知らせを開き直さない
    assert fake.sleeps == [5, 10, 20, 30, 30] and fake.replaced_downs == []


def test_5550_the_keeper_rereads_an_unreadable_record_and_reopens_the_notice_with_the_command(kit):
    where, make = kit
    fake = make([_Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(PLAN))))])
    fake.reads = [None, None, [keep.plan_run.workflow_id(PLAN)]]
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up"
    # 停止は先に知らせ、読めた時点で同じ知らせを閉じて続けるコマンドを載せて開き直す
    (first,) = fake.downs
    assert first["cause"] == "other"
    ((key, down, _),) = fake.replaced_downs
    assert key == "r1" and fake.sleeps == [5, 10]
    assert down["cause"] == "workflow_failed" and down["command"] == f"ndf lanes start --resume {PLAN}"
    assert keep_decide.UNVERIFIED.format(plan=PLAN) not in down["reason"]


def test_5550_the_keeper_stops_rereading_when_start_closed_the_notice(kit):
    where, make = kit
    fake = make([_Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(PLAN))))])
    # 読み直しの 1 回目の照会の後に `start` が知らせを閉じ、記録はまだ読めない。次の照会の前に閉じたことに気づいてやめる
    fake.reads, fake.close_after_queries = [None, None, [keep.plan_run.workflow_id(PLAN)]], 2
    keep.run(where, PLAN, fake.ports())
    # 照会は `give_up` の 1 回と読み直しの 1 回だけ
    assert fake.replaced_downs == [] and fake.sleeps == [5, 10] and fake.queries == 2


def test_5550_the_keeper_retries_only_the_notice_write_when_the_plan_db_is_busy(kit):
    where, make = kit
    fake = make([_Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(PLAN))))])
    fake.reads, fake.busy_writes = [None, [keep.plan_run.workflow_id(PLAN)]], 2
    keep.run(where, PLAN, fake.ports())
    # 記録を読めた結果を保ち、混雑で書けなかった知らせ直しだけをやり直す（記録の照会は増えない）
    ((key, down, _),) = fake.replaced_downs
    assert key == "r1" and down["cause"] == "workflow_failed" and fake.queries == 2 and fake.sleeps == [5, 10, 20]


def test_5550_the_keeper_logs_that_it_ended_rereading_when_the_plan_db_stays_busy(kit, tmp_path):
    where, make = kit
    fake = make([_Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(PLAN))))])
    fake.reads, fake.busy_writes = [None, [keep.plan_run.workflow_id(PLAN)]], 99
    keep.run(where, PLAN, fake.ports())
    assert fake.replaced_downs == [] and fake.queries == 2
    # 元の知らせの理由が、打ち切りの記録を見たら再開すると書く
    assert keep_decide.REVERIFY_ENDED in fake.downs[0]["reason"]
    log = (tmp_path / "rec" / keep.plan_run.RUN_LOG).read_text(encoding="utf-8")
    # 打ち切りの行は知らせのキーを持ち、前の停止の打ち切りの行と見分けられる
    assert any("r1" in ln and keep_decide.REVERIFY_ENDED in ln for ln in log.splitlines())


def test_5550_the_keeper_restarts_a_store_busy_child_and_tells_the_congestion(kit):
    where, make = kit
    fake = make([_Child([75], _stopped("store_busy", summary=FAKE_SECRETS[1])) for _ in range(5)])
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up" and fake.sleeps == [5, 10, 20, 30]
    (down,) = fake.downs
    assert down["cause"] == "store_busy" and "command" not in down
    assert keep_decide.causes.row("store_busy").meaning in down["reason"]
    assert FAKE_SECRETS[1] not in json.dumps([down, fake.reasons, got], ensure_ascii=False)


def test_5550_an_old_child_summary_never_reaches_the_notice_or_the_run_log(kit, tmp_path):
    where, make = kit
    fake = make([_Child([1], json.dumps({"summary": FAKE_SECRETS[0]}) + "\n") for _ in range(5)])
    keep.run(where, PLAN, fake.ports())
    (down,) = fake.downs
    assert down["cause"] == "other"
    text = json.dumps([down, fake.reasons], ensure_ascii=False)
    log = (tmp_path / "rec" / keep.plan_run.RUN_LOG).read_text(encoding="utf-8")
    notes = [ln for ln in log.splitlines() if ln.startswith(keep.NOTE_PREFIX)]
    assert FAKE_SECRETS[0] not in text and FAKE_SECRETS[0] not in "\n".join(notes)


def test_5550_the_notice_keeps_requests_only_when_they_match_the_stored_pairs(root, tmp_path):
    from ndf.progress import lane, store
    from ndf.progress import plan as table
    from plan_decls import REPO
    from plan_decls import decl as _decl
    from plan_decls import doc as _doc

    url = store.default_url(root)
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        pid = table.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        key = table.open_request(conn, pid, {"lane": "a", "kind": table.QUESTION_KIND}, "質問", "workflow")
    where = keep.plan_run.Where(root, url, REPO, tmp_path)
    plan_name = _doc(_decl("a", [[1]]))["name"]
    asked = [{"request": key, "lane": "a"}, {"request": FAKE_SECRETS[2], "lane": "a"}, {"request": key, "lane": "zz"}]
    for requests in ([{"request": key, "lane": "a"}], asked):
        body = {"kind": keep_decide.RUN_DOWN, "gave_up": True, "cause": "workflow_failed", "requests": requests}
        keep._open_run_down(where, plan_name, body, "理由")
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
    matched, unmatched = [r for r in view.requests.values() if r.body.get("kind") == keep_decide.RUN_DOWN]
    assert matched.body["requests"] == [{"request": key, "lane": "a"}]
    assert unmatched.body["requests"] is None and f"ndf lanes status {plan_name}" in unmatched.body["reason"]
    assert FAKE_SECRETS[2] not in json.dumps(unmatched.body, ensure_ascii=False)


def test_5550_the_keeper_opens_and_closes_only_open_run_down_notices(root, tmp_path):
    from ndf.progress import model, store
    from ndf.progress import plan as table
    from plan_decls import REPO
    from plan_decls import decl as _decl
    from plan_decls import doc as _doc

    url = store.default_url(root)
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        pid = table.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        asked = table.open_request(conn, pid, {"lane": "a", "kind": table.QUESTION_KIND}, "質問", "workflow")
    where = keep.plan_run.Where(root, url, REPO, tmp_path)
    plan_name = _doc(_decl("a", [[1]]))["name"]
    body = {"kind": keep_decide.RUN_DOWN, "gave_up": True, "cause": "other"}
    down = keep._open_run_down(where, plan_name, body, "理由")
    # 見守りプロセスは、オーガナイザーやワークフローが閉じる質問を閉じられず、停止の知らせ以外も開けない
    for drafts in (
        [model.EventDraft("request_closed", keep.ACTOR, asked, reason="閉じる")],
        [model.EventDraft("request_opened", keep.ACTOR, "x", reason="開く", payload={"lane": "a", "body": {"kind": table.QUESTION_KIND}})],
        # 既にあるキーへ停止の知らせを開いて、質問を上書きすることもできない
        [model.EventDraft("request_opened", keep.ACTOR, asked, reason="開く", payload={"lane": "a", "body": body})],
    ):
        with pytest.raises(model.Refused), store.open_store(url, root) as st, store.transaction(st) as conn:
            store.append_latest(conn, pid, drafts)
    assert keep._replace_run_down(where, plan_name, down, body, "理由")
    # 閉じた停止の知らせは、もう閉じられない
    with pytest.raises(model.Refused), store.open_store(url, root) as st, store.transaction(st) as conn:
        store.append_latest(conn, pid, [model.EventDraft("request_closed", keep.ACTOR, down, reason="閉じる")])


def test_5550_a_lane_named_like_the_first_request_key_does_not_block_the_run_down_notice(root, tmp_path):
    from ndf.progress import store
    from ndf.progress import plan as table
    from plan_decls import REPO
    from plan_decls import decl as _decl
    from plan_decls import doc as _doc

    # 計画ではレーン名も行のキーなので、最初のリクエストのキーと同じ名前のレーンがあっても、知らせを開き直して閉じられる
    lane_name = f"{table.REQUEST_PREFIX}1"
    url = store.default_url(root)
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        table.create_plan(conn, REPO, _doc(_decl(lane_name, [[1]])), True)
    where = keep.plan_run.Where(root, url, REPO, tmp_path)
    plan_name = _doc(_decl(lane_name, [[1]]))["name"]
    body = {"kind": keep_decide.RUN_DOWN, "gave_up": True, "cause": "other"}
    down = keep._open_run_down(where, plan_name, body, "理由")
    assert down == lane_name and keep._replace_run_down(where, plan_name, down, body, "理由")


def test_5550_an_unreadable_record_logs_no_child_value_given_to_the_query(tmp_path, monkeypatch, caplog):
    # DB の例外の本文はバインド値（突き合わせる前の子の値）を含みうるので、ログには例外のクラスの名前だけを残す
    from ndf.core import durable
    from ndf.progress import store
    from ndf.progress.plan import run_failed

    key = keep.plan_run.durable_key(PLAN)
    record = store.sqlite_path(durable.run_url(tmp_path, key))
    record.parent.mkdir(parents=True, exist_ok=True)
    record.touch()

    def broken(url, run_key=None, ids=None):
        raise RuntimeError(f"(sqlite3.OperationalError) [parameters: {ids!r}]")

    monkeypatch.setattr(durable, "workflows", broken)
    with caplog.at_level("WARNING"):
        assert run_failed.failed_among(tmp_path, key, [FAKE_SECRETS[0]]) is None
    assert caplog.records and FAKE_SECRETS[0] not in caplog.text
    assert all(r.exc_info is None and r.error_type == "RuntimeError" for r in caplog.records)
