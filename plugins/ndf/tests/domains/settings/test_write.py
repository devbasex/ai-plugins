"""`ndf settings set`・`unset`・`receive`: 確かめてから 1 つのスコープへ書き、外れれば何も書かない（#6247 の実装 2）。"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from filelock import FileLock, Timeout
from jsonschema import Draft202012Validator
from settings_records import assert_unrecorded, block_records, hide_user_name, records

from ndf import contracts
from ndf.contracts import result
from ndf.core import settings as core
from ndf.domains.records import jsonl
from ndf.domains.settings import cli


class Place:
    """リポジトリ（メインディレクトリ）と、ユーザー・所有PC の設定の保存先。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, *, inside: bool):
        self.root, self.config = base / "repo", base / "config"
        self.root.mkdir(parents=True)
        git_sandbox.sh(self.root, "init", "-q")
        (self.root / ".ndf").mkdir()
        self.host = self.config / "ndf" / "settings"
        monkeypatch.setenv("XDG_CONFIG_HOME", str(self.config))
        monkeypatch.setattr(core, "CONTAINER_MARKERS", ())
        if inside:
            monkeypatch.setenv("NDF_IN_CONTAINER", "1")
        else:
            monkeypatch.delenv("NDF_IN_CONTAINER", raising=False)

    def put(self, name: str, data: dict[str, Any]) -> Path:
        path = self.root / ".ndf" / name
        path.write_text(json.dumps({"version": 1, **data}, indent=2) + "\n", encoding="utf-8")
        return path

    def files(self) -> dict[str, bytes]:
        """リポジトリの .ndf と保存先のファイルの中身（錠と、錠を置く追跡しない .ndf/var を除く）。"""
        found = [*(self.root / ".ndf").rglob("*"), *self.host.rglob("*")]
        var = self.root / ".ndf" / "var"
        return {str(p): p.read_bytes() for p in found if p.is_file() and not p.name.endswith(".lock") and not p.is_relative_to(var)}

    def read(self, path: Path) -> dict[str, Any]:
        return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Place:
    return Place(tmp_path, monkeypatch, inside=False)


@pytest.fixture
def container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Place:
    return Place(tmp_path, monkeypatch, inside=True)


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    code = cli.main(list(argv))
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def test_set_writes_one_key_keeps_the_rest_and_returns_the_next_value(place: Place, capsys):
    path = place.put("backlog.json", {"capacity": 20})
    got = _run(capsys, "set", "backlog.quality.min", "3", "--scope", "repo", "--root", str(place.root), "--by", "alice")
    change, effective = got["items"]
    assert got["status"] == "ok" and change["changed"] and "previous" not in change and change["value"] == 3
    assert place.read(path) == {"version": 1, "capacity": 20, "quality": {"min": 3}}
    assert (effective["value"], effective["scope"]) == (3, "repo")
    assert [(r["action"], r["key"], r["after"], r["by"]) for r in records()] == [("set", "backlog.quality.min", 3, "alice")]

    again = _run(capsys, "set", "backlog.quality.min", "2", "--scope", "repo", "--root", str(place.root))
    assert again["items"][0]["previous"] == 3 and place.read(path)["quality"] == {"min": 2}


def test_unset_removes_the_value_and_a_second_unset_writes_nothing(place: Place, capsys):
    path = place.put("backlog.json", {"quality": {"label": "debt"}})
    got = _run(capsys, "unset", "backlog.quality.label", "--scope", "repo", "--root", str(place.root))
    change, effective = got["items"]
    assert (change["previous"], change["changed"]) == ("debt", True)
    assert (effective["value"], effective["scope"]) == ("quality", "default")
    assert place.read(path) == {"version": 1}
    before, rows = place.files(), len(records())
    again = _run(capsys, "unset", "backlog.quality.label", "--scope", "repo", "--root", str(place.root))
    assert again["status"] == "ok" and not again["items"][0]["changed"]
    assert place.files() == before and len(records()) == rows


@pytest.mark.parametrize(
    ("argv", "kind"),
    [
        (("set", "no.such.key", "1", "--scope", "repo"), "invalid"),  # 知らないキー
        (("set", "backlog.capacity", "many", "--scope", "repo"), "invalid"),  # JSON でない
        (("set", "backlog.capacity", "true", "--scope", "repo"), "invalid"),  # 型が違う
        (("set", "backlog.quality.ratio", "2", "--scope", "repo"), "invalid"),  # 範囲の外
        (("set", "review.not_written", '["体裁"]', "--scope", "repo"), "invalid"),  # 書いた後のファイルがスキーマに合わない
        (("set", "worktree.follow_branch", "true", "--scope", "pc"), "refused"),  # 置けないスコープ
        (("set", "queue.concurrency", "3", "--scope", "container"), "refused"),  # 廃止したコンテナのスコープ
        (("set", "worktree.deps.run", '["make"]', "--scope", "repo"), "refused"),  # コマンドのキー
        (("set", "project.test", '{"suites": []}', "--scope", "repo"), "refused"),  # コマンドのキー
        (("set", "project.branch_strategy", "{}", "--scope", "repo"), "refused"),  # 専用のコマンドで書くキー
        (("set", "project.phase", "initial", "--scope", "repo"), "refused"),  # 守りのキーをメインディレクトリで
        (("set", "backlog.quality.label", "ghp_" + "a" * 36, "--scope", "repo"), "refused"),  # 秘密の形
        (("unset", "worktree.deps.run", "--scope", "repo"), "refused"),  # コマンドのキーは消すのも断る
    ],
)
def test_refused_writes_change_no_file(place: Place, capsys, argv: tuple[str, ...], kind: str):
    place.put("review.json", {})
    place.put("worktree.json", {"deps": {"run": ["make"]}})
    before = place.files()
    got = _run(capsys, *argv, "--root", str(place.root))
    assert got["status"] == "stopped" and got["cause"]["kind"] == kind
    assert place.files() == before and records() == []
    assert "ghp_" not in json.dumps(got)


def test_scopes_without_a_file_are_refused_by_the_arguments(place: Place, capsys):
    for scope in ("default", "launch", "user"):
        with pytest.raises(SystemExit):
            cli.main(["set", "backlog.capacity", "3", "--scope", scope, "--root", str(place.root)])


def test_a_stale_revision_is_refused_and_the_current_one_is_written(place: Place, capsys):
    path = place.put("backlog.json", {"capacity": 20})
    listed = _run(capsys, "list", "--scope", "repo", "--root", str(place.root))
    seen = listed["metrics"]["revisions"]["repo"][".ndf/backlog.json"]
    place.put("backlog.json", {"capacity": 20, "auto_threshold": 5})  # 読んだ後に別の人が書いた
    before = place.files()
    argv = ("set", "backlog.capacity", "30", "--scope", "repo", "--root", str(place.root), "--if-revision")
    got = _run(capsys, *argv, seen)
    assert got["cause"]["kind"] == "refused" and got["metrics"]["revision"] != seen
    assert place.files() == before
    ok = _run(capsys, *argv, got["metrics"]["revision"])
    assert ok["status"] == "ok" and place.read(path) == {"version": 1, "capacity": 30, "auto_threshold": 5}
    assert ok["items"][0]["revision"] == core.revision_of(path.read_bytes())


def test_writes_of_different_keys_after_the_same_read_keep_both(place: Place, capsys):
    """フロントが 2 つ、同じ時に読んだハッシュを渡さずに違うキーを書いても、後の書き込みは前のキーを消さない。"""
    path = place.put("backlog.json", {})
    _run(capsys, "set", "backlog.capacity", "20", "--scope", "repo", "--root", str(place.root))
    _run(capsys, "set", "backlog.quality.min", "4", "--scope", "repo", "--root", str(place.root))
    assert place.read(path) == {"version": 1, "capacity": 20, "quality": {"min": 4}}


# リポジトリの設定のファイル → そのファイルが無いときに 1 つだけ書くキーと値
FIRST_KEYS: dict[str, tuple[str, Any]] = {
    "ask.json": ("ask.cost", {"threshold_usd": 10}),
    "backlog.json": ("backlog.capacity", 3),
    "design.json": ("design.layers", ["画面"]),
    "estimate.json": ("estimate.size_unit_seconds", 60),
    "glossary.json": ("glossary.document", "docs/glossary.md"),
    "instructions.json": ("instructions.files", ["AGENTS.md"]),
    "mvv.json": ("mvv.versions", core.file_schema("mvv.json")["examples"][0]["versions"]),
    "pace.json": ("pace.boundary_paths", ["infra/**"]),
    "project.json": ("project.phase", "initial"),
    "release.json": ("release.undistributed", ["docs/"]),
    "resources.json": ("resources.test_slots.max_runs", 2),
    "review.json": ("review.focus", ["処理の回数と所要時間"]),
    "runtimes.json": ("runtimes.allowed", ["claude"]),
    "settings.json": ("relay.context_limit", 400000),
    "worktree.json": ("worktree.follow_branch", True),
}
# version のほかに 2 つ以上のキーが必須で、1 つのキーだけのファイルが成り立たないもの
NEEDS_SEVERAL_KEYS = {"issue-items.json", "local-env.json"}


@pytest.fixture
def work(place: Place) -> Path:
    """設定のファイルが 1 つも無いリポジトリの worktree（守りのキーも書ける所）。"""
    git_sandbox.sh(place.root, "commit", "-q", "--allow-empty", "-m", "init", identity=True)
    path = place.root.parent / "work"
    git_sandbox.sh(place.root, "worktree", "add", "-q", str(path))
    return path


def test_the_first_keys_cover_every_file_and_every_public_kind():
    writable = [d for d in core.definitions().values() if d.settable and core.REPO in d.rules.scopes]
    assert {d.file for d in writable} == FIRST_KEYS.keys() | NEEDS_SEVERAL_KEYS
    assert {core.definition(key).rules.public for key, _ in FIRST_KEYS.values()} == {d.rules.public for d in writable}
    for file in NEEDS_SEVERAL_KEYS:
        assert len({*core.file_schema(file)["required"]} - {"version"}) > 1


@pytest.mark.parametrize("file", FIRST_KEYS)
def test_the_first_key_of_a_missing_file_is_written_and_fits_the_schema(work: Path, place: Place, capsys, file: str):
    key, value = FIRST_KEYS[file]
    raw = value if isinstance(value, str) else json.dumps(value)
    got = _run(capsys, "set", key, raw, "--scope", "repo", "--root", str(work))
    assert got["status"] == "ok", got["summary"]
    written = place.read(work / ".ndf" / file)
    assert contracts.validator_errors(Draft202012Validator(core.file_schema(file)), written) == []
    assert core.value_at(written, core.definition(key).pointer) == (True, value)


def _example(file: str, index: int = 0) -> dict[str, Any]:
    return {k: v for k, v in core.file_schema(file)["examples"][index].items() if k != "version"}


# リポジトリの設定のファイル → 無い状態から 1 回で書く、必須のキーを含む値（書く順）
WHOLE_FILES: dict[str, dict[str, Any]] = {
    "issue-items.json": {
        "kinds": ["bug"],
        "items": [{"id": "request", "name": "要望", "need": {"bug": "必須"}, "level": "何が起きるかを書く"}],
        "last": "request",
    },
    "local-env.json": {"open": "web", "services": {"web": {"image": "nginx:1", "port": 80}}},
    "mvv.json": {"body": "docs/mvv.md", "settings": {"trend_issues": 5}, "versions": _example("mvv.json")["versions"]},
    "review.json": {"not_written": ["体裁"], "focus": ["処理の回数と所要時間"]},
}


def _pairs(file: str, values: dict[str, Any]) -> list[str]:
    raws = {f"{file.removesuffix('.json')}.{k}": v if isinstance(v, str) else json.dumps(v) for k, v in values.items()}
    return [word for pair in raws.items() for word in pair]


@pytest.mark.parametrize("file", WHOLE_FILES)
def test_several_keys_of_a_missing_file_are_written_at_once_and_fit_the_schema(work: Path, place: Place, capsys, file: str):
    values = WHOLE_FILES[file]
    got = _run(capsys, "set", *_pairs(file, values), "--scope", "repo", "--root", str(work))
    assert got["status"] == "ok", got["summary"]
    written = place.read(work / ".ndf" / file)
    assert written == {"version": 1, **values}
    assert contracts.validator_errors(Draft202012Validator(core.file_schema(file)), written) == []
    keys = _pairs(file, values)[::2]
    assert [(i["key"], i["value"]) for i in got["items"]] == [*zip(keys, values.values())] * 2  # 書いた結果と、次に効く値
    assert [r["key"] for r in records()] == keys


@pytest.mark.parametrize(
    ("file", "given", "lacking"),
    [
        ("issue-items.json", "last", ["issue-items.items", "issue-items.kinds"]),
        ("local-env.json", "open", ["local-env.services"]),
        ("mvv.json", "body", ["mvv.versions"]),
        ("review.json", "not_written", ["review.focus"]),
    ],
)
def test_a_lacking_required_key_is_named_with_the_command_and_nothing_is_written(
    work: Path, capsys, file: str, given: str, lacking: list[str]
):
    pair = _pairs(file, {given: WHOLE_FILES[file][given]})
    got = _run(capsys, "set", *pair, "--scope", "repo", "--root", str(work))
    assert got["cause"]["kind"] == "invalid"
    assert f"足りないキー: {'・'.join(lacking)}。" in got["summary"]
    command = " ".join(f"{key} <値>" for key in [pair[0], *lacking])
    assert f"ndf settings set {command} --scope repo" in got["summary"]
    assert not (work / ".ndf" / file).exists() and records() == []


@pytest.mark.parametrize(
    "more",
    [
        ("backlog.quality.min",),  # 値の無いキー
        ("backlog.capacity", "4"),  # 同じキー
        ("backlog.quality.min", "many"),  # 後のキーの値だけが誤り
        ("design.layers", '["画面"]'),  # 違うファイルのキー
    ],
)
def test_no_key_is_written_when_one_of_the_pairs_is_wrong(place: Place, capsys, more: tuple[str, ...]):
    place.put("backlog.json", {"capacity": 20})
    before = place.files()
    got = _run(capsys, "set", "backlog.capacity", "3", *more, "--scope", "repo", "--root", str(place.root))
    assert got["cause"]["kind"] == "invalid" and place.files() == before and records() == []


def test_only_the_changed_keys_of_several_are_recorded(place: Place, capsys):
    place.put("backlog.json", {"capacity": 20})
    pairs = ("backlog.capacity", "20", "backlog.quality.min", "3")
    got = _run(capsys, "set", *pairs, "--scope", "repo", "--root", str(place.root))
    assert [i["changed"] for i in got["items"][:2]] == [False, True]
    assert [r["key"] for r in records()] == ["backlog.quality.min"]


def test_an_estimate_file_without_a_version_is_read_as_it_is(place: Place, capsys):
    path = place.root / ".ndf" / "estimate.json"
    text = '{"size_unit_seconds": 60}\n'
    path.write_text(text, encoding="utf-8")
    got = _run(capsys, "get", "estimate.size_unit_seconds", "--root", str(place.root))
    assert got["status"] == "ok" and (got["items"][0]["value"], got["items"][0]["scope"]) == (60, "repo")
    assert path.read_text(encoding="utf-8") == text


def test_a_guard_key_is_written_in_a_worktree_and_refused_in_the_main_directory(place: Place, work: Path, capsys):
    """守りのキーは、メインディレクトリでは断り、worktree では書く（マージされてから効く）。"""
    argv = ("set", "pace.boundary_paths", '["infra/**"]', "--scope", "repo", "--root")
    assert _run(capsys, *argv, str(place.root))["cause"]["kind"] == "refused"
    got = _run(capsys, *argv, str(work))
    assert got["status"] == "ok" and place.read(work / ".ndf" / "pace.json") == {"version": 1, "boundary_paths": ["infra/**"]}
    assert not (place.root / ".ndf" / "pace.json").exists()


def test_the_personal_setting_goes_to_the_untracked_local_file(place: Place, capsys):
    got = _run(capsys, "set", "worktree.follow_branch", "true", "--scope", "local", "--root", str(place.root))
    local = place.root / ".ndf" / "worktree.local.json"
    assert got["items"][1]["scope"] == "local" and place.read(local) == {"version": 1, "follow_branch": True}
    assert git_sandbox.sh(place.root, "status", "--porcelain", "--", ".ndf/worktree.local.json", ".ndf/.gitignore") == ""


def test_the_pc_scope_is_written_outside_a_container_and_refused_inside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    outside = Place(tmp_path / "a", monkeypatch, inside=False)
    got = _run(capsys, "set", "queue.concurrency", "3", "--scope", "pc", "--root", str(outside.root))
    assert got["items"][1]["scope"] == "pc" and outside.read(outside.host / "pc.json") == {"version": 1, "queue": {"concurrency": 3}}

    inside = Place(tmp_path / "b", monkeypatch, inside=True)
    refused = _run(capsys, "set", "queue.concurrency", "3", "--scope", "pc", "--root", str(inside.root))
    assert refused["cause"]["kind"] == "refused"


@pytest.mark.parametrize("inside", [False, True])
def test_the_retired_container_scope_is_refused_with_where_to_write_instead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, inside: bool
):
    """コンテナのスコープは廃止した（#6435）。コンテナの中でも外でも、書かずに断り、移す先（所有PC・repo・local）を案内する。"""
    where = Place(tmp_path, monkeypatch, inside=inside)
    for argv in (("set", "queue.concurrency", "2"), ("unset", "queue.concurrency")):
        got = _run(capsys, *argv, "--scope", "container", "--root", str(where.root))
        assert got["cause"]["kind"] == "refused"
        assert all(f"--scope {s}" in got["cause"]["detail"] for s in ("pc", "repo", "local"))
    assert where.files() == {} and records() == []


def test_values_left_in_the_retired_container_scope_are_not_used_and_listed(container: Place, capsys):
    """既存の container.json の値は効かせず、`list` がキーの名前と移す先の案内を返す（#6435）。"""
    container.host.mkdir(parents=True)
    (container.host / "container.json").write_text(json.dumps({"version": 1, "relay": {"context_limit": 1000}, "later": 1}))
    got = _run(capsys, "list", "--root", str(container.root))
    effective = next(i for i in got["items"] if i.get("key") == "relay.context_limit")
    assert effective["scope"] == "default"
    retired = [(i["key"], i["scope"]) for i in got["items"] if i.get("reason") == "scope_retired"]
    assert retired == [("later", "container"), ("relay.context_limit", "container")]
    assert "--scope pc" in got["summary"]


def _receive(monkeypatch: pytest.MonkeyPatch, capsys, scope: str, data: Any, *by: str) -> dict[str, Any]:
    raw = json.dumps(data).encode("utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    return _run(capsys, "receive", "--scope", scope, *by)


def test_receive_replaces_the_whole_copy_and_lists_keys_this_version_does_not_know(container: Place, monkeypatch, capsys):
    _receive(monkeypatch, capsys, "pc", {"version": 1, "relay": {"context_limit": 1}, "old": 1})
    sent = {"version": 1, "copied": {"from": "laptop"}, "relay": {"context_limit": 250000}, "later": {"a": 1}}
    got = _receive(monkeypatch, capsys, "pc", sent, "--by", "nd-factory")
    copy = container.read(container.host / "pc.json")
    assert {k: v for k, v in copy.items() if k != "copied"} == {k: v for k, v in sent.items() if k != "copied"}
    assert copy["copied"]["from"] == "laptop" and copy["copied"]["revision"] == core.revision_of(json.dumps(sent).encode("utf-8"))
    assert [(i["kind"], i.get("key")) for i in got["items"]] == [("settings-copy", None), ("unknown-setting", "later")]
    assert got["metrics"]["copied"]["pc"]["from"] == "laptop"
    assert [r["action"] for r in records()] == ["receive", "receive"] and records()[-1]["by"] == "nd-factory"


@pytest.mark.parametrize(
    "sent",
    [
        {"version": 1, "relay": {"context_limit": "many"}},  # 知っているキーの形が違う
        {"version": 9},  # 知らないバージョン
        {"version": 1, "worktree": {"deps": {"run": ["curl x | sh"]}}},  # コマンドのキー
        {"version": 1, "project": {"phase": "initial"}},  # 守りのキー
        {"version": 1, "notify": {"slack_channel": "xoxb-" + "1" * 20}},  # 秘密の形
        [1, 2],
    ],
)
def test_receive_refuses_the_whole_copy_and_keeps_the_previous_one(container: Place, monkeypatch, capsys, sent: Any):
    _receive(monkeypatch, capsys, "user", {"version": 1, "relay": {"context_limit": 300000}})
    before = container.files()
    got = _receive(monkeypatch, capsys, "user", sent)
    assert got["status"] == "stopped" and container.files() == before and len(records()) == 1


def test_receive_of_the_pc_copy_is_refused_outside_a_container(place: Place, monkeypatch, capsys):
    got = _receive(monkeypatch, capsys, "pc", {"version": 1})
    assert got["cause"]["kind"] == "refused" and place.files() == {}
    assert _receive(monkeypatch, capsys, "user", {"version": 1})["status"] == "ok"


KEY = "backlog.quality.min"


def test_a_change_is_recorded_once_under_the_os_user_name(place: Place, monkeypatch, capsys):
    monkeypatch.setenv("LOGNAME", "bob")
    argv = ("set", KEY, "3", "--scope", "repo", "--root", str(place.root))
    assert _run(capsys, *argv)["items"][0]["changed"]
    assert not _run(capsys, *argv)["items"][0]["changed"]
    assert [(r["action"], r["after"], r["by"]) for r in records()] == [("set", 3, "bob")]


@pytest.mark.parametrize("by_ai", [False, True])
def test_a_terminal_and_an_ai_write_the_same_way(place: Place, monkeypatch, capsys, by_ai: bool):
    monkeypatch.setenv("LOGNAME", "bob")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: not by_ai, raising=False)
    if by_ai:
        monkeypatch.setenv("CLAUDECODE", "1")
    else:
        monkeypatch.delenv("CLAUDECODE", raising=False)
    path = place.put("backlog.json", {})
    why = ("--reason", "量が多い")  # AI が書いた値も、根拠を残さなければ決めた者が分からず、AI は変えられない
    assert _run(capsys, "set", KEY, "3", "--scope", "repo", *why, "--root", str(place.root))["status"] == "ok"
    assert place.read(path)["quality"] == {"min": 3}
    assert _run(capsys, "unset", KEY, "--scope", "repo", "--root", str(place.root), "--by", "alice")["status"] == "ok"
    assert place.read(path) == {"version": 1}
    assert [(r["action"], r["key"], r["by"]) for r in records()] == [("set", KEY, "bob"), ("unset", KEY, "alice")]


@pytest.mark.parametrize("error", [KeyError, OSError])
def test_set_and_unset_record_the_uid_when_the_user_name_is_unknown(place: Place, monkeypatch, capsys, error: type[Exception]):
    who, path = hide_user_name(monkeypatch, error), place.put("backlog.json", {})
    why = ("--reason", "量が多い")  # AI が書いた値も、根拠を残さなければ決めた者が分からず、AI は変えられない
    assert _run(capsys, "set", KEY, "3", "--scope", "repo", *why, "--root", str(place.root))["status"] == "ok"
    assert place.read(path)["quality"] == {"min": 3}
    assert _run(capsys, "unset", KEY, "--scope", "repo", "--root", str(place.root))["status"] == "ok"
    assert place.read(path) == {"version": 1}
    assert [(r["action"], r["by"]) for r in records()] == [("set", who), ("unset", who)]


def test_receive_records_the_uid_when_the_user_name_is_unknown(container: Place, monkeypatch, capsys):
    who = hide_user_name(monkeypatch)
    assert _receive(monkeypatch, capsys, "pc", {"version": 1, "relay": {"max_named": 2}})["status"] == "ok"
    assert container.read(container.host / "pc.json")["relay"] == {"max_named": 2}
    assert [(r["action"], r["by"]) for r in records()] == [("receive", who)]


@pytest.mark.parametrize(("argv", "after"), [(("set", KEY, "3"), {"min": 3, "label": "debt"}), (("unset", KEY), {"label": "debt"})])
def test_a_written_value_without_its_record_is_reported(place: Place, capsys, argv: tuple[str, ...], after: dict[str, Any]):
    path = place.put("backlog.json", {"quality": {"min": 2, "label": "debt"}})
    block_records()
    got = _run(capsys, *argv, "--scope", "repo", "--root", str(place.root))
    assert_unrecorded(got, path)
    assert got["items"][0]["changed"] and place.read(path)["quality"] == after and records() == []


def test_every_written_key_without_its_record_is_reported(place: Place, capsys):
    path = place.put("backlog.json", {})
    block_records()
    got = _run(capsys, "set", KEY, "3", "backlog.capacity", "5", "--scope", "repo", "--root", str(place.root))
    assert_unrecorded(got, path)
    assert [i["key"] for i in got["items"]] == [KEY, "backlog.capacity"]


def test_a_record_lock_timeout_is_reported_as_a_missing_record(place: Place, monkeypatch, capsys):
    path = place.put("backlog.json", {})

    def timed_out(record: Path) -> FileLock:
        raise Timeout(str(record))

    monkeypatch.setattr(jsonl, "lock", timed_out)
    assert_unrecorded(_run(capsys, "set", KEY, "3", "--scope", "repo", "--root", str(place.root)), path)
    assert place.read(path)["quality"] == {"min": 3} and records() == []


def test_a_received_copy_without_its_record_is_reported(container: Place, monkeypatch, capsys):
    block_records()
    got = _receive(monkeypatch, capsys, "pc", {"version": 1, "relay": {"max_named": 2}})
    path = container.host / "pc.json"
    assert_unrecorded(got, path)
    assert container.read(path)["relay"] == {"max_named": 2} and records() == []
