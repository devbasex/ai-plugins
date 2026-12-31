"""依存の新しいバージョンと脆弱性の検索（`dependency_look` とその部品。#7716）。CLI・GitHub・OSV は、2026-12-30 に実測した形を縮めた偽物にする。"""

from __future__ import annotations

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from git_sandbox import sh
from ndf.adapters import http
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHubError
from ndf.contracts import limits
from ndf.domains.queue import dependency_look, dependency_osv, dependency_renovate
from ndf.domains.queue.dependency_look import Look, Module, Past
from ndf.domains.run import ai

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
DAY = timedelta(days=1)
PLAIN_FILES = {"package.json": "{}"}
RE2 = {"level": 40, "msg": "RE2 not usable, falling back to RegExp", "err": {"code": "MODULE_NOT_FOUND"}}
NO_TOKEN = {"level": 40, "msg": "GitHub token is required for some dependencies", "githubDeps": ["acme/setup"]}
HOST_ERROR = {"level": 40, "msg": "Host error", "hostType": "npm", "packageName": "leaf", "err": {"code": "ECONNREFUSED"}}


def ago(days: float) -> str:
    return (NOW - days * DAY).isoformat()


def npm(name: str, current: str, new: Optional[str] = None, age: float = 30, **more: Any) -> dict[str, Any]:
    """CLI の npm の依存の行。`new` があれば、公開から `age` 日の新しいバージョンを持つ。"""
    updates = [{"newVersion": new, "newValue": new, "releaseTimestamp": ago(age), "updateType": "minor"}] if new else []
    return {
        "depType": "dependencies", "depName": name, "packageName": name, "datasource": "npm", "currentValue": current, "currentVersion": current,
        "registryUrl": "https://registry.npmjs.org", "sourceUrl": f"https://github.com/acme/{name}", "warnings": [], "updates": updates,
    } | more  # fmt: skip


def from_github(name: str, **more: Any) -> dict[str, Any]:
    """トークンが無いので、CLI が今のバージョンだけを返した行。"""
    return {
        "depType": "action", "depName": name, "packageName": name, "datasource": "github-tags", "skipReason": "github-token-required", "updates": []
    } | more  # fmt: skip


def report(*deps: dict[str, Any], manager: str = "npm", problems: tuple[Any, ...] = (), **file: Any) -> dict[str, Any]:
    files = {manager: [{"packageFile": "package.json", "deps": list(deps), **file}]} if deps else {}
    return {"problems": [RE2], "repositories": {"local": {"problems": [NO_TOKEN, *problems], "branches": [], "packageFiles": files}}}


class Hub:
    """GitHub の偽物。`answers` は (リポジトリ, パスの末尾) → 応答。"""

    def __init__(self, answers: dict[tuple[str, str], Any], repo: str = "acme/main", asked: Optional[list[Any]] = None) -> None:
        self.answers, self.repo = answers, repo
        self.asked: list[Any] = [] if asked is None else asked

    def of_repo(self, repo: str) -> Hub:
        return Hub(self.answers, repo, self.asked)

    def rest(self, method: str, path: str, params: Optional[dict[str, Any]] = None) -> Any:
        assert method == "GET"
        self.asked.append((self.repo, path, params))
        key = self.repo, path.removeprefix(f"/repos/{self.repo}/")
        if key not in self.answers:
            raise GitHubError("GitHub が断った（404）", status=404)
        return self.answers[key]

    def compare_contains(self, base: str, head: str) -> bool:
        return self.answers[self.repo, f"compare/{base[:4]}...{head[:4]}"]


class World:
    """CLI・OSV・`git ls-remote` の偽物をつないだ検索。`runs` は起動した道具、`sent` は OSV へ送った要求。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.main, self.hub = tmp_path / "main", Hub({})
        self.report: Any = report(npm("leaf", "1.0.0"))
        self.vulnerable: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.runs: list[tuple[list[str], Path, dict[str, str]]] = []
        self.sent: list[dict[str, Any]] = []
        self.tags: dict[str, str] = {}
        self.npm_error: Optional[str] = None
        self.osv_error = False
        monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setattr(dependency_renovate.shutil, "which", lambda name: f"/bin/{name}")
        monkeypatch.setattr(dependency_renovate, "run_tool", self._run_tool)
        monkeypatch.setattr(http, "post_json", self._post)
        real = Git.run
        monkeypatch.setattr(Git, "run", lambda git, *args: self._listed(args) if args[0] == "ls-remote" else real(git, *args))
        self.main.mkdir()
        sh(self.main, "init", "-q", "-b", "main")
        self.commit(PLAIN_FILES)

    def commit(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.main / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        sh(self.main, "add", "-A")
        sh(self.main, "commit", "-q", "-m", "files", identity=True)

    @property
    def cli_root(self) -> Path:
        return dependency_look.places.resolve("dependency-cli", self.main)

    def _run_tool(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        self.runs.append((argv, cwd, dict(env)))
        if argv[0] != "npm":
            target = next(arg for arg in argv if arg.startswith("--report-path=")).partition("=")[2]
            if self.report is None:
                raise dependency_renovate.Unreadable("renovate が終了コード 1 で終わった")
            Path(target).write_text(json.dumps(self.report), encoding="utf-8")
            return
        if self.npm_error:
            raise dependency_renovate.Unreadable(self.npm_error)
        folder = Path(next(arg for arg in argv if arg.startswith("--prefix=")).partition("=")[2])
        command = folder / "node_modules" / ".bin" / "renovate"
        command.parent.mkdir(parents=True)
        command.touch()

    def _post(self, url: str, body: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
        self.sent.append(body)
        if self.osv_error:
            raise http.PostError("HTTP 503", retryable=True)
        if url.endswith("/querybatch"):
            return {"results": [{"vulns": [{"id": "x"}]} if self._rows(query) else {} for query in body["queries"]]}
        return {"vulns": self._rows(body)}

    def _rows(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        return self.vulnerable.get((query["package"]["name"], query["version"]), [])

    def _listed(self, args: tuple[str, ...]) -> str:
        url = next(arg for arg in args if arg.startswith("https://"))
        if url not in self.tags:
            raise GitError(f"{url} を照会できない")
        return self.tags[url]

    def tag(self, repo: str, *names: str) -> None:
        self.tags[f"https://github.com/{repo}"] = "".join(f"{'0' * 40}\trefs/tags/{name}\n" for name in names)

    def look(self, past: Past = Past({}), now: datetime = NOW, subs: tuple[str, ...] = ()) -> Look:
        return dependency_look.look_dependencies(self.main, "HEAD", past, now, self.hub, subs)  # type: ignore[arg-type]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    return World(monkeypatch, tmp_path)


def risk(name: str, fixed: str, code: str = "GHSA-1", *aliases: str) -> dict[str, Any]:
    ranges = [{"type": "GIT", "events": [{"fixed": "f" * 40}]}, {"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": fixed}]}]
    affected = [{"package": {"name": name, "ecosystem": "npm"}, "ranges": ranges}]
    return {"id": code, "aliases": list(aliases), "summary": "作り物の脆弱性", "affected": affected}


# --- 見る間隔 ---


@pytest.mark.parametrize(
    ("ages", "days"),
    [
        ([0, 1, 2, 3], 1),
        ([0, 4, 8, 12], 2),
        ([365], 7),
        ([365, 366, 367], 7),
        ([4], 2),
        ([], 1),
    ],
    ids=["daily", "every-4-days", "a-year-ago", "daily-until-a-year-ago", "only-one", "unknown"],
)
def test_interval_follows_release_pace(ages: list[int], days: int) -> None:
    assert dependency_look.look_interval([NOW - age * DAY for age in ages], NOW) == days * DAY


def test_not_due_until_the_next_time_of_any_module() -> None:
    past = Past({"npm/a": Module("1", NOW, NOW + 2 * DAY), "npm/b": Module("1", NOW, NOW + 7 * DAY)}, NOW + 1.5 * DAY)
    assert not dependency_look.is_due(past, NOW + 1.9 * DAY)
    assert dependency_look.is_due(past, NOW + 2 * DAY)


def test_module_before_its_next_time_is_left_out_and_keeps_its_time(world: World) -> None:
    world.report = report(npm("leaf", "1.0.0", "1.1.0", age=365))
    first = world.look()
    assert first.modules["npm/leaf"].next_at == NOW + 7 * DAY
    past = Past(first.modules, first.vulnerabilities_at)
    second = world.look(past, NOW + DAY)
    assert second.found == ()
    assert second.modules == first.modules
    assert [row.key for row in world.look(past, NOW + 7 * DAY).found] == ["npm/leaf"]


# --- 検索の結果 ---


def test_returns_current_and_new_version_per_dependency(world: World) -> None:
    world.report = report(npm("leaf", "1.0.0", "1.1.0"), npm("calm", "2.0.0"), extractedConstraints={"node": ">=20"})
    got = world.look()
    assert [(row.key, row.current, row.new, row.files) for row in got.found] == [("npm/leaf", "1.0.0", "1.1.0", ("package.json",))]
    assert set(got.modules) == {"npm/leaf", "npm/calm"}
    assert got.environment == {"package.json": "node >=20"}
    assert got.unread == {}


def test_dependency_a_person_turned_off_is_left_out(world: World) -> None:
    world.report = report(npm("leaf", "1.0.0"), npm("held", "1.0.0", skipReason="disabled"))
    assert set(world.look().modules) == {"npm/leaf"}


def test_image_with_only_a_new_content_is_compared_by_its_digest(world: World) -> None:
    old, new = f"sha256:{'a' * 64}", f"sha256:{'b' * 64}"
    digest_only = [{"updateType": "digest", "newDigest": new, "newValue": "3.12", "releaseTimestamp": ago(30)}]
    world.report = report(
        npm("python", "3.12", datasource="docker", currentDigest=old, updates=digest_only),
        npm("redis", "7.0", "7.2", datasource="docker", currentDigest=old),
        manager="dockerfile",
    )
    assert {row.key: (row.current, row.new) for row in world.look().found} == {
        "container-image/python": (old, new),
        "container-image/redis": ("7.0", "7.2"),
    }


def test_action_tag_is_compared_with_tags_of_the_same_shape(world: World) -> None:
    world.report = report(
        from_github("acme/setup", currentValue="v4"), from_github("acme/cache", currentValue="v1.2.3"), manager="github-actions"
    )
    world.tag("acme/setup", "v4", "v5", "v6", "v6.0.1", "v7-beta")
    world.tag("acme/cache", "v1.2.3", "v1.3.0", "v1.4.0", "v2")
    world.hub.answers = {
        ("acme/setup", "releases"): [],
        ("acme/setup", "commits/v5"): {"commit": {"committer": {"date": ago(40)}}},
        ("acme/setup", "commits/v6"): {"commit": {"committer": {"date": ago(20)}}},
        ("acme/cache", "releases"): [
            {"tag_name": "v1.4.0", "published_at": ago(3), "draft": False, "prerelease": False, "body": None},
            {"tag_name": "v1.3.0", "published_at": ago(9), "draft": False, "prerelease": False, "body": None},
        ],
    }
    got = world.look()
    assert {row.key: (row.current, row.new) for row in got.found} == {
        "github-actions/acme/setup": ("v4", "v6"),
        "github-actions/acme/cache": ("v1.2.3", "v1.3.0"),
    }


@pytest.mark.parametrize(("contains", "new"), [(True, "b" * 40), (False, None)], ids=["ahead", "another-branch"])
def test_git_commit_moves_only_to_a_commit_that_contains_it(world: World, contains: bool, new: Optional[str]) -> None:
    world.report = report(from_github("acme/tool", datasource="github-digest", currentDigest="a" * 40))
    world.hub.answers = {
        ("acme/tool", "commits"): [{"sha": "b" * 40, "commit": {"committer": {"date": ago(8)}}}],
        ("acme/tool", "compare/aaaa...bbbb"): contains,
    }
    assert [row.new for row in world.look().found] == ([new] if new else [])
    assert world.hub.asked[0][2]["until"] == ago(7)


@pytest.mark.parametrize(
    ("subs", "key", "until"),
    [((), "submodule/acme/part", ago(7)), (("Acme/Part",), "sub-repository/acme/part", None)],
    ids=["outside", "sub-repository-does-not-wait"],
)
def test_submodule_is_read_from_the_commit(world: World, subs: tuple[str, ...], key: str, until: Optional[str]) -> None:
    (world.main / ".gitmodules").write_text(
        '[submodule "part"]\n\tpath = lib/part\n\turl = ../part.git\n\tbranch = main\n', encoding="utf-8"
    )
    sh(world.main, "add", ".gitmodules")
    sh(world.main, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},lib/part")
    sh(world.main, "commit", "-q", "-m", "submodule", identity=True)
    world.hub.answers = {
        ("acme/part", "commits"): [{"sha": "b" * 40, "commit": {"committer": {"date": ago(8)}}}],
        ("acme/part", "compare/aaaa...bbbb"): True,
    }
    found = world.look(subs=subs).found
    assert [(row.key, row.current, row.new, row.files) for row in found] == [(key, "a" * 40, "b" * 40, ("lib/part",))]
    assert world.hub.asked[0][2].get("until") == until


# --- 待つ日数 ---


@pytest.mark.parametrize(
    ("files", "days"),
    [
        ({}, 7),
        ({"renovate.json": '{"minimumReleaseAge": "3 days"}'}, 3),
        ({".github/dependabot.yml": "updates:\n  - cooldown:\n      default-days: 5\n      semver-major-days: 30\n"}, 30),
        ({"lib/pyproject.toml": '[tool.uv]\nexclude-newer = "2 weeks"\n', ".npmrc": "min-release-age=10\n"}, 14),
        ({"uv.toml": 'exclude-newer = "2020-01-01"\n'}, 7),
    ],
    ids=["no-rule", "renovate", "dependabot", "longest-of-uv-and-npm", "a-date-is-not-days"],
)
def test_wait_follows_the_longest_rule_of_the_repository(world: World, files: dict[str, str], days: int) -> None:
    if files:
        world.commit(files)
    world.report = report(npm("young", "1.0.0", "1.1.0", age=days - 0.1), npm("aged", "1.0.0", "1.1.0", age=days))
    assert [row.name for row in world.look().found] == ["aged"]
    assert json.loads(world.runs[-1][2]["RENOVATE_FORCE"])["minimumReleaseAge"] == f"{days} days"


def test_version_without_a_date_waits_from_when_it_was_first_seen(world: World) -> None:
    def undated(version: str) -> dict[str, Any]:
        return report(npm("leaf", "1.0.0", updates=[{"newVersion": version, "updateType": "minor"}]))

    world.report = undated("1.1.0")
    first = world.look()
    # 待つ間に次のバージョンが出ても、数え直さない
    world.report = undated("1.2.0")
    second = world.look(Past(first.modules), NOW + 6 * DAY)
    third = world.look(Past(second.modules), NOW + 7 * DAY)
    assert (first.found, second.found) == ((), ())
    assert [row.new for row in third.found] == ["1.1.0"]


# --- 脆弱性 ---


@pytest.mark.parametrize(
    ("offered", "age", "new"),
    [(None, 0, "1.0.5"), ("1.1.0", 1, "1.0.5"), ("1.0.4", 30, "1.0.5"), ("1.1.0", 30, "1.1.0")],
    ids=["nothing-offered", "offered-is-young", "offered-does-not-fix", "aged-version-fixes"],
)
def test_version_that_fixes_a_vulnerability_does_not_wait(world: World, offered: Optional[str], age: float, new: str) -> None:
    world.report = report(npm("leaf", "1.0.0", offered, age))
    world.vulnerable["leaf", "1.0.0"] = [risk("leaf", "1.0.5"), risk("leaf", "1.0.5", "PYSEC-1", "GHSA-1"), risk("leaf", "0.9.0", "GHSA-2")]
    (found,) = world.look().found
    assert found.new == new
    assert [(row.id, row.fixed) for row in found.vulnerabilities] == [("GHSA-1", "1.0.5"), ("GHSA-2", None)]


def test_vulnerabilities_are_asked_once_a_day(world: World) -> None:
    first = world.look()
    past = Past(first.modules, first.vulnerabilities_at)
    asked = len(world.sent)
    world.look(past, NOW + 0.9 * DAY)
    assert len(world.sent) == asked
    world.look(past, NOW + DAY)
    assert len(world.sent) == asked + 1


def test_only_public_registry_packages_are_sent(world: World) -> None:
    private = "https://npm.acme.invalid/"
    world.report = report(
        npm("open", "1.0.0"),
        npm("inside", "1.0.0", registryUrl=private),
        npm("mixed", "1.0.0", registryUrls=[private, "https://registry.npmjs.org"]),
        npm("unknown", "1.0.0", registryUrl=None, warnings=[{"message": "Failed to look up npm package unknown: no-result"}]),
        npm("path", "file:../path", skipReason="file"),
        from_github("acme/tool", currentDigest="a" * 40),
    )
    world.look()
    assert world.sent == [{"queries": [{"package": {"name": "open", "ecosystem": "npm"}, "version": "1.0.0"}]}]


def test_packages_of_a_file_with_a_private_index_are_not_sent(world: World) -> None:
    world.report = report(npm("leaf", "1.0.0"), registryUrls=["https://npm.acme.invalid/"])
    world.look()
    assert world.sent == []


# --- 読めなかったとき ---


@pytest.mark.parametrize(
    "broken",
    [report(), report(npm("leaf", "1.0.0"), problems=(HOST_ERROR,)), report(npm("leaf", "1.0.0"), problems=({"level": 50, "msg": "Unknown error"},)), {}, None],
    ids=["empty-list", "host-error", "error-level", "another-shape", "cli-failed"],
)  # fmt: skip
def test_failed_or_empty_lookup_is_unread_and_keeps_the_record(world: World, broken: Any) -> None:
    world.report = broken
    past = Past({"npm/leaf": Module("1.0.0", NOW - DAY, NOW)}, NOW - 2 * DAY)
    got = world.look(past)
    assert dependency_look.RENOVATE in got.unread
    assert (got.found, got.modules, got.vulnerabilities_at) == ((), past.modules, past.vulnerabilities_at)


def test_one_unreadable_dependency_does_not_hide_the_others(world: World) -> None:
    lost = npm("lost", "1.0.0", registryUrl=None, warnings=[{"message": "Failed to look up npm package lost: no-result"}])
    world.report = report(npm("leaf", "1.0.0", "1.1.0"), lost, from_github("acme/gone", currentValue="v1"))
    got = world.look(Past({"npm/lost": Module("1.0.0", NOW - DAY, NOW)}))
    assert set(got.unread) == {"npm/lost", "npm/acme/gone"}
    assert [row.key for row in got.found] == ["npm/leaf"]
    assert got.modules["npm/lost"].looked_at == NOW - DAY


def test_unreadable_vulnerabilities_are_asked_again(world: World) -> None:
    world.osv_error = True
    got = world.look()
    assert dependency_look.OSV in got.unread
    assert got.vulnerabilities_at is None


# --- CLI の保存先と環境 ---


def test_cli_gets_no_token_and_no_place_of_personal_files(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    personal = str(tmp_path / "personal")
    secrets = (
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GITHUB_COM_TOKEN",
        "RENOVATE_TOKEN",
        "NPM_TOKEN",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
    )
    folders = (
        "HOME",
        "XDG_CONFIG_HOME",
        "GH_CONFIG_DIR",
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "npm_config_userconfig",
        "NPM_CONFIG_USERCONFIG",
    )
    for name in (*secrets, *folders):
        monkeypatch.setenv(name, personal)
    world.look()
    assert [Path(argv[0]).name for argv, _, _ in world.runs] == ["npm", "renovate"]
    for _, _, env in world.runs:
        assert personal not in env.values()
        assert not {name for name in env if "TOKEN" in name or "KEY" in name}
        assert {"HOME", "XDG_CONFIG_HOME", "npm_config_userconfig", "npm_config_globalconfig", "npm_config_cache"} <= set(env)
    assert json.loads(world.runs[1][2]["RENOVATE_FORCE"])["hostRules"] == [{"matchHost": "api.github.com", "enabled": False}]


def test_cli_is_installed_without_scripts_from_versions_past_the_wait(world: World) -> None:
    world.look()
    install = world.runs[0][0]
    assert "--ignore-scripts" in install
    assert f"--before={ago(7)}" in install


def test_cli_is_fetched_again_only_after_the_interval_and_the_old_one_is_removed(world: World) -> None:
    every = timedelta(seconds=limits.value("queue.dependency-cli", "interval"))
    world.look()
    (old,) = [path for path in world.cli_root.iterdir() if path.is_dir()]
    world.look(now=NOW + every - timedelta(seconds=1))
    assert [argv[0] for argv, _, _ in world.runs].count("npm") == 1
    world.look(now=NOW + every)
    assert [argv[0] for argv, _, _ in world.runs].count("npm") == 2
    (new,) = [path for path in world.cli_root.iterdir() if path.is_dir()]
    assert new != old


def test_failed_fetch_leaves_nothing_and_the_old_cli_is_used(world: World) -> None:
    world.npm_error = "npm が終了コード 1 で終わった"
    assert dependency_look.RENOVATE in world.look().unread
    assert [path for path in world.cli_root.iterdir() if path.is_dir()] == []
    world.npm_error = None
    world.look()
    world.npm_error = "npm が終了コード 1 で終わった"
    assert world.look(now=NOW + 30 * DAY).unread == {}


@pytest.mark.parametrize("answer", [report(npm("leaf", "1.0.0")), None], ids=["read", "failed"])
def test_copied_files_are_the_commit_and_are_removed(world: World, monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    (world.main / "outside").symlink_to("/etc/hosts")
    world.commit({"lib/package.json": "{}"})
    (world.main / "package.json").write_text("手元の変更", encoding="utf-8")
    seen: dict[str, Any] = {}
    real = dependency_renovate.run_tool

    def look_inside(argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        if argv[0] != "npm":
            seen.update(
                {str(p.relative_to(cwd)): (p.is_symlink(), p.read_text(encoding="utf-8")) for p in cwd.rglob("*") if p.is_file()}, cwd=cwd
            )
        real(argv, cwd, env)

    monkeypatch.setattr(dependency_renovate, "run_tool", look_inside)
    world.report = answer
    world.look()
    cwd = seen.pop("cwd")
    assert seen == {"package.json": (False, "{}"), "lib/package.json": (False, "{}"), "outside": (False, "/etc/hosts")}
    assert not cwd.parent.exists()


# --- 部品であること ---


def test_look_never_calls_ai(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("検索が AI を呼んだ")

    monkeypatch.setattr(ai, "call_without_tools", refuse)
    monkeypatch.setattr(ai, "_call_usable", refuse)
    world.report = report(npm("leaf", "1.0.0", "1.1.0"))
    assert world.look().found


def test_nothing_outside_the_parts_uses_them() -> None:
    """検索と判断は、つなぐ Issue まで、計画の周からもほかの所からも呼ばれない。"""
    source = Path(dependency_look.__file__).parents[2]
    users = [path for path in source.rglob("*.py") if not path.name.startswith("dependency_") and _imports_parts(path)]
    assert users == []


def _imports_parts(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    if "dependency_" not in text:
        return False
    nodes = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Import | ast.ImportFrom)]
    names = [name for node in nodes for name in (getattr(node, "module", None) or "", *(alias.name for alias in node.names))]
    return any(name.rpartition(".")[2].startswith(("dependency_look", "dependency_judge")) for name in names)


def test_osv_answer_of_another_length_is_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http, "post_json", lambda *_args: {"results": []})
    with pytest.raises(http.PostError):
        dependency_osv.find_vulnerabilities([dependency_osv.Package("npm", "leaf", "1.0.0")])
