"""変更が確かめる環境に届いたかの判定と、届くまで `check:` の行を確かめ始めないこと（#7245）。git は本物、GitHub と環境の URL は偽物を使う。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from filelock import FileLock
from ndf import identity
from ndf.adapters import git, github, http
from ndf.core import settings
from ndf.domains.queue import arrival, arrival_world, deploy_paths, plan, shape, start_waits, status, verify_cycle, verify_plan
from ndf.domains.queue.world import World
from ndf.domains.relay import registry, signals
from ndf.domains.run.issues import GitHubIssues
from git_sandbox import isolate_git, sh
from strategy_fixture import section

from .test_queue_plan import MAIN, _close, _quick_rest, _turn_with_wish  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import RESTART, SCREEN, STATUS, _body
from .test_queue_verify_cycle import Verifying, _entry, _run, _waiting

REPO_ROOT = Path(__file__).resolve().parents[5]
ISSUE, PULL = 101, 7
ROW = {"issue": ISSUE, "text": RESTART}
URL_ENV, URL = "NDF_TEST_STAGING_URL", "https://staging.example.test/health"
HEADER = {"by": "commit_header", "url_env": URL_ENV, "header": "service-version"}


class Hub:
    """PR と公開した Release だけを返す GitHub。"""

    repo = "acme/app"

    def __init__(self, merge: Optional[str]) -> None:
        self.merges, self.published = [] if merge is None else [merge], set()

    @property
    def merge(self) -> Optional[str]:
        return self.merges[0] if self.merges else None

    @merge.setter
    def merge(self, commit: Optional[str]) -> None:
        self.merges = [] if commit is None else [commit]

    def rest(self, method: str, path: str, **_: Any) -> dict[str, Any]:
        tag = path.rsplit("/", 1)[1]
        if tag not in self.published:
            raise github.GitHubError("無い", status=404)
        return {"tag_name": tag}

    def graphql(self, query: str, variables: Mapping[str, str]) -> dict[str, Any]:
        body = f"直した\n\nRefs #{ISSUE}"
        merged = [{"number": PULL, "state": "MERGED", "body": body, "mergeCommit": {"oid": c}} for c in self.merges]
        changes = merged or [{"number": PULL, "state": "OPEN", "body": body, "mergeCommit": None}]
        mention = {"number": 8, "state": "OPEN", "body": f"#{ISSUE} と似ている", "mergeCommit": None}
        found = {name: [*changes, mention] if f"#{ISSUE}" in q else [] for name, q in variables.items()}
        return {name: {"nodes": nodes} for name, nodes in found.items()}

    def pulls(self, numbers: Sequence[int]) -> dict[int, Any]:
        return {n: SimpleNamespace(merged=self.merge is not None, merge_sha=self.merge or "") for n in numbers}


class Place:
    """本物の git のリポジトリと、その `World`。コミットは古い順に `old`・`change`（変更のマージ）・`new`。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        isolate_git(tmp_path, monkeypatch)
        remote, self.main = tmp_path / "remote.git", tmp_path / "main"
        sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
        sh(tmp_path, "clone", "-q", str(remote), str(self.main))
        self.old, self.change, self.new = (self._commit(m) for m in ("old", "change", "new"))
        sh(self.main, "push", "-q", "origin", "HEAD:main")
        self.hub, self.world = Hub(self.change), World(1)
        self.used: dict[str, Optional[str]] = {"入っている NDF": "1.0.0"}
        monkeypatch.setattr(self.world, "_hub", lambda main: self.hub)
        monkeypatch.setattr(self.world, "_issues", lambda main: GitHubIssues.of(self.hub))  # type: ignore[arg-type]
        monkeypatch.setattr(arrival_world, "used_versions", lambda state_dir: self.used)
        monkeypatch.setattr(arrival_world.limits, "value", lambda name, key: 0)  # 毎回 GitHub から読み直す

    def commit_files(self, *files: str) -> str:
        for name in files:
            path = self.main / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name, encoding="utf-8")
            sh(self.main, "add", "--", name)
        return self._commit("files")

    def _commit(self, message: str) -> str:
        sh(self.main, "commit", "-q", "--allow-empty", "-m", message, identity=True)
        return sh(self.main, "rev-parse", "HEAD", strip=True)

    def configure(self, verify: Mapping[str, Any], releases: bool = True) -> None:
        folder = self.main / ".ndf"
        folder.mkdir(exist_ok=True)
        (folder / "settings.json").write_text(json.dumps({"version": 1, "verify": verify}), encoding="utf-8")
        if releases:
            strategy = section("plugin")
            strategy["release"].update({"tag": "{plugin}--v{version}", "github_release": True, "plugin": "ndf"})
            (folder / "project.json").write_text(json.dumps({"version": 1, "branch_strategy": strategy}), encoding="utf-8")

    def release(self, version: str, commit: str) -> None:
        tag = f"ndf--v{version}"
        sh(self.main, "tag", tag, commit)
        self.hub.published.add(tag)

    def wait(self, row: Mapping[str, Any] = ROW) -> Optional[dict[str, str]]:
        return self.world.arrivals(str(self.main), [row]).get(verify_plan.line_key(row))


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Place:
    return Place(tmp_path, monkeypatch)


def test_本文で_Issue_を指すマージ済みの_PR_があれば_作りが済んでいる(place: Place) -> None:
    assert place.world.built_issues(str(place.main), [ISSUE, 102]) == {ISSUE}
    place.hub.merge = None  # まだマージしていない
    assert place.world.built_issues(str(place.main), [ISSUE]) == set()


def test_まだ作っていないと覚えた_Issue_も_読み直しを求めればマージの直後に作りが済んだと分かる(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arrival_world.limits, "value", lambda name, key: 3600)
    place.hub.merge = None
    assert place.world.built_issues(str(place.main), [ISSUE]) == set()
    place.hub.merge = place.change
    assert place.world.built_issues(str(place.main), [ISSUE]) == set()  # 読み直す時期までは覚えた値を使う
    assert place.world.built_issues(str(place.main), [ISSUE], fresh=[ISSUE]) == {ISSUE}


# --- NDF のプラグイン ---


def test_変更を含む_Release_が無ければリリースを待つ(place: Place) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    place.release("1.0.0", place.old)
    got = place.wait()
    assert got is not None and got["waiting_for"] == "release"
    assert "1.0.0" in got["note"]


@pytest.mark.parametrize("used, reached", [("1.0.0", False), ("1.1.0", True), ("1.2.0", True)])
def test_使っている_NDF_が変更を含む最初の_Release_以上なら届いた(place: Place, used: str, reached: bool) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    for version, commit in (("1.0.0", place.old), ("1.1.0", place.change), ("1.2.0", place.new)):
        place.release(version, commit)
    place.used = {"入っている NDF": used}
    got = place.wait()
    assert (got is None) is reached
    if got is not None:
        assert got["waiting_for"] == "arrival" and "1.1.0" in got["note"] and used in got["note"]


@pytest.mark.parametrize("conversation", ["1.0.0", None])
def test_入っている_NDF_が新しくても会話の_NDF_が古いか分からなければ届いていない(place: Place, conversation: Optional[str]) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    place.release("1.1.0", place.change)
    place.used = {"入っている NDF": "1.1.0", "会話 butler": conversation}
    got = place.wait()
    assert got is not None and got["waiting_for"] == "arrival" and "会話 butler" in got["note"]
    place.used["会話 butler"] = "1.1.0"
    assert place.wait() is None


def test_タグだけで公開していない_Release_は出ていないとする(place: Place) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    place.release("1.1.0", place.change)
    place.hub.published.clear()
    got = place.wait()
    assert got is not None and got["waiting_for"] == "release"


def test_バージョンの確認の_Issue_の行は末尾の_PR_の変更で決め_指す_PR_の無い_Issue_は待たせない(place: Place) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    assert place.wait({"issue": 300, "text": f"{RESTART}（#{ISSUE}・PR #{PULL}）"}) is not None
    assert place.wait({"issue": 300, "text": RESTART}) is None


def test_PR_がまだマージされていなければ届いていない(place: Place) -> None:
    place.configure({"arrival": {"by": "session_ndf"}})
    place.release("1.1.0", place.new)
    place.hub.merge = None
    assert place.wait() is not None


def test_このリポジトリの設定は_Release_のタグと会話の_NDF_のバージョンを比べる(place: Place) -> None:
    folder = place.main / ".ndf"
    folder.mkdir()
    for name in ("settings.json", "project.json"):
        (folder / name).write_bytes((REPO_ROOT / ".ndf" / name).read_bytes())
    place.release("1.1.0", place.change)
    got = place.wait()
    assert got is not None and got["waiting_for"] == "arrival"  # Release は出たが、使っている NDF が 1.0.0
    place.used = {"入っている NDF": "1.1.0"}
    assert place.wait() is None


# --- 環境で動いているコミット ---


@pytest.mark.parametrize("running, reached", [("old", False), ("change", True), ("new", True)])
def test_応答のヘッダーのコミットが変更のマージのコミットを含めば届いた(
    place: Place, monkeypatch: pytest.MonkeyPatch, running: str, reached: bool
) -> None:
    place.configure({"arrival": HEADER})
    monkeypatch.setenv(URL_ENV, URL)
    monkeypatch.setattr(http, "read_header", lambda url, name, timeout: f"0.4.2+g{getattr(place, running)[:12]}")
    got = place.wait()
    assert (got is None) is reached
    assert got is None or got["waiting_for"] == "arrival"


def test_ヘッダーかコミットを読めなければ届いていないとし_URL_を説明に出さない(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    place.configure({"arrival": HEADER})
    monkeypatch.delenv(URL_ENV, raising=False)
    got = place.wait()
    assert got is not None and got["waiting_for"] == "arrival" and URL_ENV in got["note"]  # 環境変数が無い
    monkeypatch.setenv(URL_ENV, URL)

    def fail(url: str, name: str, timeout: float) -> str:
        raise http.FetchError("接続できない")

    for read in (fail, lambda url, name, timeout: "不明", lambda url, name, timeout: "f" * 40):
        monkeypatch.setattr(http, "read_header", read)
        got = place.wait()
        assert got is not None and got["waiting_for"] == "arrival" and URL not in got["note"]


@pytest.mark.parametrize(
    "setting",
    [
        {"by": "commit_header", "url": URL, "header": "v"},
        {"by": "commit_header", "url_env": URL, "header": "v"},
        {"by": "commit_header", "header": "v"},
        {"by": "session_ndf", "url_env": URL_ENV},
    ],
)
def test_URL_を直に書いた設定と形の合わない設定は誤りとして断る(place: Place, setting: dict[str, str]) -> None:
    place.configure({"arrival": setting})
    with pytest.raises(settings.SettingsError) as failed:
        place.wait()
    assert URL not in str(failed.value)


# --- 反映が必要なパス（deploy_paths） ---


def _deploying(place: Place, monkeypatch: pytest.MonkeyPatch, *merges: Sequence[str]) -> list[str]:
    """`apps/**` だけが反映が必要なパスの設定にし、`merges` のファイルを変えたマージを変更にする。検証環境では、変更より前のコミットが
    動いている。返す並びには、読んだ URL が入る。"""
    place.configure({"arrival": {**HEADER, "deploy_paths": ["apps/**"]}})
    place.hub.merges = [place.commit_files(*files) for files in merges]
    read: list[str] = []

    def running(url: str, name: str, timeout: float) -> str:
        read.append(url)
        return place.new

    monkeypatch.setenv(URL_ENV, URL)
    monkeypatch.setattr(http, "read_header", running)
    return read


def test_変えたファイルが_deploy_paths_のどれにも当たらなければ_URL_を読まずに届いた(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    read = _deploying(place, monkeypatch, ["docs/a.md", "tests/日本語.py"])
    assert place.wait() is None
    assert read == []


def test_変えたファイルが_1_つでも_deploy_paths_に当たれば応答のヘッダーのコミットで決める(
    place: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deploying(place, monkeypatch, ["docs/a.md", "apps/web/a.ts"])
    got = place.wait()
    assert got is not None and got["waiting_for"] == "arrival" and place.new[:10] in got["note"]
    monkeypatch.setattr(http, "read_header", lambda url, name, timeout: place.hub.merges[0])
    assert place.wait() is None


def test_deploy_paths_の外へ移したファイルは_元のパスで当たる(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    place.commit_files("apps/web/a.ts")
    _deploying(place, monkeypatch, [])
    sh(place.main, "mv", "apps/web/a.ts", "a.ts")
    place.hub.merges = [place.commit_files()]
    assert place.wait() is not None


@pytest.mark.parametrize("second, reached", [("docs/b.md", True), ("apps/web/a.ts", False)])
def test_PR_が複数なら全部のマージで変えたファイルを合わせて決める(
    place: Place, monkeypatch: pytest.MonkeyPatch, second: str, reached: bool
) -> None:
    _deploying(place, monkeypatch, ["docs/a.md"], [second])
    assert (place.wait() is None) is reached


@pytest.mark.parametrize("unread", ["f" * 40, "root"])
def test_変えたファイルを読めなければ応答のヘッダーのコミットで決める(place: Place, monkeypatch: pytest.MonkeyPatch, unread: str) -> None:
    read = _deploying(place, monkeypatch, ["docs/a.md"])
    # 手元にもリモートにも無いコミットと、差を取る親の無いコミット
    place.hub.merges.append(place.old if unread == "root" else unread)
    monkeypatch.setattr(http, "read_header", lambda url, name, timeout: read.append(url) or "不明")
    got = place.wait()
    assert got is not None and got["waiting_for"] == "arrival"
    assert read == [URL]


@pytest.mark.parametrize("globs", [[], [""], "apps/**", ["docs/**", "{apps,web"], ["{a,{b,c}}"], ["[a"]])
def test_deploy_paths_の形が違う設定は誤りとして断る(place: Place, globs: Any) -> None:
    place.hub.merge = place.commit_files("docs/a.md")
    place.configure({"arrival": {**HEADER, "deploy_paths": globs}})
    with pytest.raises(settings.SettingsError):
        place.wait()


@pytest.mark.parametrize(
    "glob, hits, misses",
    [
        ("{apps,packages}/*/*", ["apps/web/package.json", "packages/ui/a.ts"], ["apps/web/src/a.ts", "apps/a.ts", "docs/web/a.md"]),
        ("{apps,packages}/**", ["apps/a.ts", "packages/ui/src/a.ts"], ["docs/apps/a.ts", "apps"]),
        ("*", ["package.json", ".npmrc"], ["apps/package.json"]),
        ("*.{ts,tsx}", ["a.ts", "a.tsx"], ["a.js", "src/a.ts"]),
        ("**.js", ["a.js", "src/x/a.js"], ["a.jsx"]),
        ("common/**/*.js", ["common/x/y/a.js", "common/a.js"], ["common/a.ts"]),
        ("**/Dockerfile", ["Dockerfile", "apps/web/Dockerfile"], ["apps/xDockerfile"]),
        ("a?[b-d][!x-z]", ["a1ba"], ["a1ea", "a1bx", "a/ba", "a1b/"]),
        ("[-a]+(1).js", ["-+(1).js"], ["b+(1).js"]),
        (r"\{a,b\}\*", ["{a,b}*"], ["a*", "{a,b}c"]),
        ("apps", ["apps"], ["apps/a.ts"]),
    ],
)
def test_deploy_paths_の_glob_は_CodePipeline_の始まりの条件と同じ意味で読む(glob: str, hits: list[str], misses: list[str]) -> None:
    assert [p for p in [*hits, *misses] if deploy_paths.any_deployed([p], [glob])] == hits


# --- 調べ方の設定の無いリポジトリ ---


def test_設定が無く_GitHub_Release_を作るリポジトリは_変更を含む_Release_の公開で届いた(place: Place) -> None:
    place.configure({})
    place.release("1.0.0", place.old)
    got = place.wait()
    assert got is not None and got["waiting_for"] == "release"
    place.release("1.1.0", place.change)
    assert place.wait() is None  # 使っている NDF のバージョンは見ない


def test_7451_チャンネルを持つリポジトリは_dev_の番号の_Release_を_出た_Release_と数えない(place: Place) -> None:
    place.configure({})
    project = place.main / ".ndf/project.json"
    config = json.loads(project.read_text(encoding="utf-8"))
    config["branch_strategy"] = section("web-trunk")
    config["branch_strategy"]["approval"]["target"] = "release_pr"
    config["branch_strategy"]["sprint"]["integrate"] = "check"
    config["branch_strategy"]["release"] |= {
        "version_store": {"kind": "none"},
        "version_form": "channels",
        "stable": {"severe_label": "重い不具合"},
        "tag": "ndf--v{version}",
        "github_release": True,
        "cd": None,
    }
    project.write_text(json.dumps(config), encoding="utf-8")
    place.release("1.1.0-dev.1", place.change)
    got = place.wait()
    assert got is not None and got["waiting_for"] == "release" and "dev" not in got["note"]
    place.release("1.1.0", place.new)
    assert place.wait() is None


def test_設定が無く_GitHub_Release_を作らないリポジトリは_マージで届いた(place: Place) -> None:
    place.configure({}, releases=False)
    assert place.wait() is None


def test_検証環境で確かめたら済みとするリポジトリは_GitHub_Release_を作っていてもマージで届いた(place: Place) -> None:
    place.configure({"settled_at": "staging"})
    assert place.wait() is None
    place.configure({"settled_at": "staging", "arrival": {"by": "session_ndf"}})
    assert place.wait() is not None  # 調べ方の設定があれば、それで決める


# --- 会話が使う NDF のバージョン ---


def test_動いている会話のバージョンは_会話の_hook_が書いた値で_書いていない会話は分からないとする(tmp_path: Path) -> None:
    launches = {"session": "a" * 32, "butler": "b" * 32, "stopped": "c" * 32}
    folders = {name: registry.wrappers_dir(tmp_path) / name for name in launches}
    for name, launch in launches.items():
        folders[name].mkdir(parents=True)
        signals.set_launch(folders[name], launch)
    signals.write_busy(folders["session"], launches["session"], "s1", 0, "session")
    with FileLock(folders["session"] / registry.LOCK_FILE), FileLock(folders["butler"] / registry.LOCK_FILE):
        found = registry.conversation_versions(tmp_path)
    assert found == {"session": identity.version_of(identity.ROOT), "butler": None}  # 動いていないラッパーは見ない


# --- ndf supervisor の確かめのサイクル ---


class Arriving(Verifying):
    """`late` の Issue の変更が、まだ届いていない外の口。"""

    late: frozenset[int] = frozenset()

    def arrivals(self, main: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
        wait = arrival.held_until(arrival.ARRIVAL, "変更を含む 1.1.0 は出ている。今のバージョン: 1.0.0")
        return {verify_plan.line_key(r): wait for r in rows if r["issue"] in self.late}


def test_届くまで仕分けも確かめも始めず_状態から待っているものと説明を読め_届いた周で流す(tmp_path: Path) -> None:
    world = Arriving()
    world.late = frozenset({101})
    _waiting(world, {101: _body(RESTART)})
    state = plan.turn(tmp_path, world, [MAIN])
    assert (world.sorted_calls, world.of("file_verify"), world.of("verify")) == (0, [], [])
    (item,) = [i for i in status._repo_items(MAIN, state["repos"][MAIN], []) if i["name"] == "#101"]
    (wait,) = item["arrivals"]
    assert wait["text"] == RESTART and wait["waiting_for"] == "arrival"
    assert "1.1.0" in wait["note"] and "1.0.0" in wait["note"] and wait["note"] in item["reason"]
    world.late = frozenset()
    plan.turn(tmp_path, world, [MAIN])
    assert world.of("verify") == [("verify", 201)]


def _observed(world: Arriving, runs: list[dict[str, Any]]) -> dict[str, Any]:
    """確かめの Issue `runs` を持つ計画で、周ごとの読み取りを 1 回行った後の計画。"""
    bodies = {101: _body(RESTART), 102: _body(STATUS), 103: _body(SCREEN)}
    waits = start_waits.refreshed_waits([{"number": n, "updated_at": "t1", "body": b} for n, b in bodies.items()], [])
    entry = {**_entry(runs), shape.WAITS: waits}
    world.filed = 300  # 起票する番号を、`runs` の番号と重ねない
    verify_cycle.observe_verify(world, MAIN, entry)  # type: ignore[arg-type]
    return entry


def _filed(number: int, environment: str, rows: Mapping[int, str], state: str = verify_cycle.QUEUED) -> dict[str, Any]:
    named = [{"issue": n, "text": t, "environment": environment, "what": t} for n, t in rows.items()]
    return {**_run(number, environment, state), "rows": named}


def test_前のバージョンへ戻すと_始めていない確かめは待つ形に戻り_始めた確かめは続ける() -> None:
    world = Arriving()
    world.late = frozenset({101, 103})
    world.active = {202}
    started = _filed(202, "staging-screen", {103: SCREEN}, verify_cycle.RUNNING)
    entry = _observed(world, [_filed(201, "trial-session", {101: RESTART, 102: STATUS}), started])
    runs = {r["issue"]: [row["issue"] for row in r["rows"]] for r in entry[shape.VERIFY]["runs"]}
    assert runs == {201: [102], 202: [103]}  # 届いていない行だけを、始めていない確かめの Issue から外す
    assert ("extend_verify", 201, (102,)) in world.calls
    assert not verify_cycle.verify_blocked(entry, 201)
    assert set(verify_cycle.arrivals_by_issue(entry)) == {101}


def test_全部の行が届いていない確かめの_Issue_は_キューに残したまま始めず_待つ理由を出す() -> None:
    world = Arriving()
    world.late = frozenset({101})
    entry = _observed(world, [_filed(201, "trial-session", {101: RESTART})])
    assert verify_cycle.verify_blocked(entry, 201)
    (item,) = [i for i in status._repo_items(MAIN, entry, []) if i["name"] == "#201"]
    assert {"kind": "arrival"} in item["waits"] and item["arrivals"][0]["waiting_for"] == "arrival"
    world.late = frozenset()
    verify_cycle.observe_verify(world, MAIN, entry)  # type: ignore[arg-type]
    assert not verify_cycle.verify_blocked(entry, 201)


def test_届いたかを読めなければ_どの行も始めずに待たせる(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Arriving()

    def fail(main: str, rows: Any) -> dict[str, Any]:
        raise git.GitError("タグを取得できない")

    monkeypatch.setattr(world, "arrivals", fail)
    entry = _observed(world, [])
    assert world.of("file_verify") == []
    assert set(verify_cycle.arrivals_by_issue(entry)) == {101, 102, 103}
