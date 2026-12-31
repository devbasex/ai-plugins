"""使っている依存の新しいバージョンと脆弱性を、AI を呼ばずに探す（#7716。設計は `issues/7705/design.md` の決定 3〜5）。

`next_look` が次に探す時刻を返し、`look_dependencies` が探す。前回までの記録（`Past`）を引数で受け、結果（`Look`）を返り値で返すだけで、記録への
書き込み・起票・計画への追加は、呼ぶ側（`dependency_run`）が行う。

探す先は 3 つに分かれる。

- Renovate の CLI（`dependency_renovate`）: パッケージのレジストリとイメージ
- `gh` の認証と `git ls-remote`（`dependency_upstream`）: CLI が今のバージョンしか返さないもの（Actions・git の参照）と、サブモジュール
- OSV（`dependency_osv`）: 今のバージョンと新しいバージョンの脆弱性

`Look.unread` が空でなければ、そこに載った対象は「更新なし」ではなく「読めなかった」である。
"""

from __future__ import annotations

import math
import posixpath
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple, Optional
from urllib.parse import urlunsplit

from ndf.adapters.git import Git, GitError
from ndf.adapters.git_parse import GITHUB_HOST, nul_paths, repo_of_url
from ndf.adapters.git_untracked import tracked_files
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.http import PostError
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.queue import dependency_osv, dependency_renovate, dependency_upstream
from ndf.domains.queue.dependency_kinds import IMAGE, SUB_REPOSITORY, SUBMODULE, dependency_files, owned_kind
from ndf.domains.queue.dependency_osv import Package, Vulnerability
from ndf.domains.queue.dependency_upstream import Asked, Pin, Release, read_time
from ndf.domains.queue.dependency_version import read_numbered, to_ordered

INTERVAL = "queue.dependency-interval"
WAIT = "queue.dependency-wait"
# `Look.unread` で、依存 1 件でなく探す先の全体を指す名前
RENOVATE, OSV = "renovate", "osv"
# 記録に残す公開日時の数
KEPT_TIMES = 5
_DAY = timedelta(days=1)
# Renovate の `manager` → 依存の種類。無いものは `manager` の名前をそのまま種類にする
_KINDS = {
    "npm": "npm", "bun": "npm", "pep621": "python", "pip_requirements": "python", "pip-compile": "python", "pip_setup": "python",
    "setup-cfg": "python", "poetry": "python", "pipenv": "python",
}  # fmt: skip
# CLI がトークン無しでは新しいバージョンを返せない `datasource`。`_TAGGED` は、今のバージョンがタグの名前
_TAGGED = frozenset({"github-tags", "github-releases", "git-tags"})
_FROM_GIT = _TAGGED | {"github-digest", "git-refs"}
# バージョンを調べる対象でないもの: 動く環境の条件と、サブモジュール（`_submodules` が読む）
_CONDITIONS = frozenset({"requires-python", "engines", "tool-constraint", "packageManager", "volta", "github-runner"})
_SUBMODULE_MANAGER = "git-submodules"
# CLI が飛ばした理由のうち、ここで調べ直すもの。ほか（`disabled`・`ignored` など、人が外したもの）は対象にしない
_LEFT_TO_US = frozenset({None, "github-token-required", "unversioned-reference"})
# 開発だけに使う依存の `depType`（`devDependencies`・`tool.poetry.group.dev.dependencies`・`dependency-groups` など）
_DEVELOPMENT = re.compile(r"(?:^|[.-])dev|^dependency-groups$", re.IGNORECASE)
# CLI が飛ばした理由のうち、人が設定で外したもの
_LEFT_BY_PERSON = frozenset({"disabled", "ignored"})


class Module(NamedTuple):
    """依存 1 件の記録。`published` は見つけた公開日時（新しい順に `KEPT_TIMES` 件）、`first_seen` は公開日時の読めないバージョンと初めて見つけた時刻、
    `files` は依存を書いたファイル。"""

    current: str
    looked_at: datetime
    next_at: datetime
    published: tuple[datetime, ...] = ()
    first_seen: Optional[tuple[str, datetime]] = None
    files: tuple[str, ...] = ()


class Past(NamedTuple):
    """前回までの記録。`modules` は依存のキー（`npm/chalk` の形）→ 記録、`vulnerabilities_at` は脆弱性を最後に読めた時刻。"""

    modules: Mapping[str, Module]
    vulnerabilities_at: Optional[datetime] = None


class Scope(NamedTuple):
    """探す範囲。`subs` はサブリポジトリの `<所有者>/<リポジトリ>`（公開から待たない）、`left_files` と `left_kinds` は探さないファイルと種類（外部サービスが
    受け持つか、人が外したもの）。"""

    subs: tuple[str, ...] = ()
    left_files: frozenset[str] = frozenset()
    left_kinds: frozenset[str] = frozenset()


class Found(NamedTuple):
    """更新か脆弱性のある依存 1 件。

    `new` は判断の対象にする新しいバージョン（脆弱性だけがあり、上げるバージョンが分からなければ None）、`published` はその公開日時（読めなければ None）、
    `source` は変更の説明を探すリポジトリの URL、`vulnerabilities` は今のバージョンの、`new_vulnerabilities` は新しいバージョンの脆弱性、
    `is_development` は開発だけに使う依存か。"""

    key: str
    kind: str
    name: str
    files: tuple[str, ...]
    current: str
    new: Optional[str]
    published: Optional[datetime]
    source: Optional[str]
    vulnerabilities: tuple[Vulnerability, ...] = ()
    new_vulnerabilities: tuple[Vulnerability, ...] = ()
    is_development: bool = False


class Look(NamedTuple):
    """1 回の検索の結果。`modules` と `vulnerabilities_at` は次に渡す記録で、読めなかったものは前の値のまま残る。

    `pinned` は、範囲の `subs` のうち、使っているバージョンが読んだファイルに書かれているもの（小文字）。
    `environment` は依存を書いたファイル → 動く環境の条件（`python >=3.11` など）。`unread` は読めなかった対象 → 理由、
    `off` は人が Renovate の設定で外した依存のキー。"""

    found: tuple[Found, ...]
    modules: Mapping[str, Module]
    vulnerabilities_at: Optional[datetime]
    environment: Mapping[str, str]
    unread: Mapping[str, str]
    off: tuple[str, ...] = ()
    pinned: frozenset[str] = frozenset()


class Item(NamedTuple):
    """見る依存 1 件（同じ依存で今のバージョンが違えば分ける）。`offered` は CLI が返した新しいバージョン、`pin` はここで調べるときの今のバージョンの書き方。"""

    key: str
    kind: str
    name: str
    files: tuple[str, ...]
    current: str
    source: Optional[str] = None
    offered: Optional[Release] = None
    latest: Optional[datetime] = None
    pin: Optional[Pin] = None
    package: Optional[Package] = None
    warning: str = ""
    is_development: bool = False


class Picked(NamedTuple):
    """1 件の依存から選んだバージョン（無ければ None）と、次に渡す記録。`is_early` は、次に見る時刻が来ていないか（脆弱性だけを見る）。"""

    item: Item
    release: Optional[Release]
    module: Module
    is_early: bool


# --- 時期 ---


def look_interval(published: Sequence[datetime], now: datetime) -> timedelta:
    """外部モジュールを次に見るまでの間隔。公開の間隔の中央値の半分を、上限の設定の 1 日から 7 日で切る。

    最後の公開から中央値より長くたっていれば、その長さを使う（前はよく出ていて、今は止まったもの）。公開日時が分からなければ最短にする。"""
    least, most = (timedelta(seconds=limits.value(INTERVAL, key)) for key in ("seconds", "interval"))
    if not published:
        return least
    times = sorted(published)
    gaps = [(later - earlier).total_seconds() for earlier, later in zip(times, times[1:], strict=False)]
    pace = max(timedelta(seconds=median(gaps)) if gaps else timedelta(), now - times[-1])
    return min(max(pace / 2, least), most)


def osv_read_for(due: datetime) -> datetime:
    """次に脆弱性を問い合わせる時刻が `due` になる、前に読んだ時刻。"""
    return due - timedelta(seconds=limits.value(dependency_osv.LIMIT, "interval"))


def next_look(past: Past) -> Optional[datetime]:
    """次に探す時刻（依存ごとの次の時刻と、脆弱性を見る間隔のうち、最も早いもの）。まだ最後まで探せたことが無ければ None。"""
    if past.vulnerabilities_at is None:
        return None
    every = timedelta(seconds=limits.value(dependency_osv.LIMIT, "interval"))
    return min([past.vulnerabilities_at + every, *(module.next_at for module in past.modules.values())])


def _is_osv_due(past: Past, now: datetime) -> bool:
    every = timedelta(seconds=limits.value(dependency_osv.LIMIT, "interval"))
    return past.vulnerabilities_at is None or now - past.vulnerabilities_at >= every


# --- 待つ日数 ---

_UNIT_DAYS = {"h": 1 / 24, "d": 1, "w": 7, "m": 30, "y": 365}
_SPAN = re.compile(r"^P?(\d+)\s*([hdwmy])", re.IGNORECASE)
# ファイルの名前 → 待つ日数を書く行。数だけの値は日数である
_WAIT_RULES: tuple[tuple[re.Pattern[str], re.Pattern[str]], ...] = (
    (
        re.compile(r"^(?:\.github/|\.gitlab/)?(?:renovate\.json5?|\.renovaterc(?:\.json5?)?)$"),
        re.compile(r"minimumReleaseAge[\"']?\s*:\s*[\"']([^\"']+)[\"']"),
    ),
    (re.compile(r"^\.github/dependabot\.ya?ml$"), re.compile(r"^\s*(?:default|semver-(?:major|minor|patch))-days:\s*[\"']?(\d+)", re.MULTILINE)),
    (re.compile(r"(?:^|/)(?:pyproject|uv)\.toml$"), re.compile(r"^\s*exclude-newer\s*=\s*[\"']([^\"']+)[\"']", re.MULTILINE)),
    (re.compile(r"(?:^|/)\.npmrc$"), re.compile(r"^\s*min-release-age\s*=\s*(\d+)", re.MULTILINE)),
)  # fmt: skip


def wait_days(git: Git, commit: str) -> int:
    """外部モジュールの新しいバージョンを、公開から何日待つか。リポジトリの決まりのうち最も長いもので、無ければ上限の設定の 7 日。

    日付で書いた `exclude-newer` は、待つ日数ではないので数えない。"""
    held = [(rule, path) for path in tracked_files(git, commit) for name, rule in _WAIT_RULES if name.search(path)]
    blobs = git.blobs(*(f"{commit}:{path}" for _, path in held))
    texts = [(rule, blob.decode("utf-8", "replace")) for (rule, _), blob in zip(held, blobs, strict=True) if blob]
    days = [found for rule, text in texts for value in rule.findall(text) if (found := _days_of(value)) is not None]
    return max(days) if days else math.ceil(limits.seconds(WAIT) / _DAY.total_seconds())


def _days_of(text: str) -> Optional[int]:
    if text.isdigit():
        return int(text)
    found = _SPAN.match(text.strip())
    return math.ceil(int(found[1]) * _UNIT_DAYS[found[2].lower()]) if found else None


# --- 検索 ---


def look_dependencies(main: Path, commit: str, past: Past, now: datetime, hub: GitHub, scope: Scope = Scope()) -> Look:
    """コミット `commit` の依存の、新しいバージョンと脆弱性。

    次に見る時刻の来ていない依存は、脆弱性があるときだけ `found` に載せる。範囲の外のものは、CLI にも取得元にも尋ねない。"""
    git, unread = Git(main), {}
    subs = frozenset(repo.lower() for repo in scope.subs)
    days = wait_days(git, commit)
    kinds = {file.kind for file in dependency_files(tracked_files(git, commit)) if file.path not in scope.left_files}
    listed = _renovate_rows(git, commit, days, now, scope.left_files, unread) if kinds - {SUBMODULE} else []
    rows = [row for row in listed if owned_kind(_dependency_kind(row), [row["packageFile"]]) not in scope.left_kinds]
    submodules = _submodules(git, commit, hub.repo, subs) if SUBMODULE in kinds else []
    items = [*_grouped_items(rows, subs), *submodules]
    asked = Asked(timedelta(days=days), now)
    picked = [one for item in items if (one := _pick_release(item, past.modules.get(item.key), asked, git, hub, unread))]
    risks, risks_at = _read_risks(picked, past, now, unread)
    found = [row for one in picked if (row := _found_of(one, risks))]
    return Look(
        found=tuple(found),
        modules=_modules(items, picked, past, RENOVATE not in unread),
        vulnerabilities_at=risks_at,
        environment=_environment(rows),
        unread=unread,
        pinned=_pinned_subs(subs, listed, submodules),
        off=_off_keys(rows),
    )


def _renovate_rows(
    git: Git, commit: str, days: int, now: datetime, left_files: Collection[str], unread: dict[str, str]
) -> list[dict[str, Any]]:
    """CLI の一覧の行。`left_files` は探さないファイル。読めなければ理由を `unread` に残し、空とする。"""
    try:
        return dependency_renovate.lookup(git, commit, days, places.resolve("dependency-cli", git.workdir()), now, left_files)
    except dependency_renovate.Unreadable as exc:
        unread[RENOVATE] = str(exc)
        return []


def _modules(items: Iterable[Item], picked: Iterable[Picked], past: Past, is_listed: bool) -> dict[str, Module]:
    """次に渡す記録。読めなかった依存は前の値のまま残す。一覧を読めた（`is_listed`）回は、一覧に無い依存を、使わなくなったので外す。"""
    kept = {item.key: past.modules[item.key] for item in items if item.key in past.modules} if is_listed else past.modules
    return {**kept, **{one.item.key: one.module for one in picked}}


def _off_keys(rows: Iterable[Mapping[str, Any]]) -> tuple[str, ...]:
    """人が Renovate の設定で外した依存のキー。"""
    return tuple(sorted({f"{_dependency_kind(row)}/{row['packageName']}" for row in rows if _is_off(row)}))


def _environment(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    conditions = {row["packageFile"]: row["extractedConstraints"] for row in rows if row["extractedConstraints"]}
    return {file: "、".join(f"{name} {value}" for name, value in sorted(found.items())) for file, found in conditions.items()}


def _versioned_items(rows: Iterable[Mapping[str, Any]], subs: Collection[str]) -> list[Item]:
    """CLI の行のうち、使っているバージョンの書かれた依存。人が外したものも含む。"""
    return [
        item for row in rows if (_is_target(row) or _is_off(row)) and (item := _dependency_item({"updates": [], **row}, subs)) is not None
    ]


def _pinned_subs(subs: Collection[str], listed: Iterable[Mapping[str, Any]], submodules: Iterable[Item]) -> frozenset[str]:
    """サブリポジトリ `subs`（小文字）のうち、使っているバージョンが CLI の一覧 `listed` か git サブモジュールに書かれているもの。"""
    items = [*_versioned_items(listed, subs), *submodules]
    return frozenset(sub for sub in subs if any(_is_from(item, sub) for item in items))


def _is_from(item: Item, sub: str) -> bool:
    """依存がサブリポジトリ `sub`（小文字）のものか。取得元を読めないパッケージは、リポジトリと同じ名前なら、そのものとみなす。"""
    slug = repo_of_url(item.source) if item.source else None
    return slug.lower() == sub if slug else item.name.lower().rpartition("/")[2] == sub.rpartition("/")[2]


# --- 依存の一覧 ---


def _grouped_items(rows: Iterable[Mapping[str, Any]], subs: Collection[str]) -> list[Item]:
    """CLI の行を、依存と今のバージョンごとにまとめる。人が外したものと、今のバージョンの無いものは入れない。"""
    found: dict[tuple[str, str], Item] = {}
    for row in rows:
        item = _dependency_item(row, subs) if _is_target(row) else None
        if item is None:
            continue
        same = found.get((item.key, item.current))
        files = dict.fromkeys((*same.files, *item.files)) if same else item.files
        is_development = item.is_development and (same is None or same.is_development)
        found[item.key, item.current] = (same or item)._replace(files=tuple(files), is_development=is_development)
    return list(found.values())


def _is_target(row: Mapping[str, Any]) -> bool:
    is_module = row["manager"] != _SUBMODULE_MANAGER and row.get("depType") not in _CONDITIONS
    return is_module and row.get("skipReason") in _LEFT_TO_US and bool(row.get("packageName"))


def _is_off(row: Mapping[str, Any]) -> bool:
    """人が Renovate の設定で外した依存の行か。"""
    return row.get("skipReason") in _LEFT_BY_PERSON and row.get("depType") not in _CONDITIONS and bool(row.get("packageName"))


def _dependency_item(row: Mapping[str, Any], subs: Collection[str]) -> Optional[Item]:
    version = row.get("lockedVersion") or row.get("currentVersion") or row.get("currentValue")
    warnings = "、".join(str(warning["message"]) for warning in row.get("warnings") or ())  # noqa: NDF501 外部コマンド: Renovate は無い項目を省く
    base = Item("", "", row["packageName"], (row["packageFile"],), "", row.get("sourceUrl"), warning=warnings)
    base = base._replace(is_development=_DEVELOPMENT.search(str(row.get("depType"))) is not None)
    if row.get("datasource") in _FROM_GIT and not row["updates"]:
        return _git_item(base, row, subs)
    offered = _offered_release(row["updates"])
    digest = row.get("currentDigest") if offered and offered.version == row["updates"][0].get("newDigest") else None
    current = digest or version
    if not current:
        return None
    kind = _dependency_kind(row)
    latest = row.get("mostRecentTimestamp") or (None if offered else row.get("currentVersionTimestamp"))
    return base._replace(
        key=f"{kind}/{base.name}", kind=kind, current=current, offered=offered,
        latest=read_time(latest) if latest else offered and offered.published, package=dependency_osv.public_package(row, current),
    )  # fmt: skip


def _dependency_kind(row: Mapping[str, Any]) -> str:
    if row.get("datasource") == "docker":
        return IMAGE
    return _KINDS[row["manager"]] if row["manager"] in _KINDS else row["manager"]


def _offered_release(updates: Sequence[Mapping[str, Any]]) -> Optional[Release]:
    """CLI が選んだ新しいバージョン。バージョンの変わらない更新（イメージの中身だけ）は、中身の識別値をバージョンとする。"""
    if not updates:
        return None
    update = updates[0]
    version = update.get("newDigest") if update.get("updateType") == "digest" else update.get("newVersion") or update.get("newValue")
    published = update.get("releaseTimestamp")
    return Release(version, read_time(published) if published else None) if version else None


def _git_item(base: Item, row: Mapping[str, Any], subs: Collection[str]) -> Optional[Item]:
    value, commit = row.get("currentValue"), row.get("currentDigest")
    is_tag = bool(value) and row["datasource"] in _TAGGED and read_numbered(value) is not None
    url = base.name if "://" in base.name or base.name.startswith("git@") else _github_url(base.name)
    pin = Pin(url, value if is_tag else None, commit, value if row["datasource"] == "github-digest" else None)
    # `uses-with` は CI が使う言語のバージョン（`node-version` など）で、使っている依存ではない
    if row.get("depType") == "uses-with" or not (is_tag or commit):
        return None
    kind = _dependency_kind(row)
    # CLI の警告は、トークンが無くて読めなかったことなので使わない
    return _upstream_item(base._replace(kind=kind, current=value if is_tag else commit, warning=""), pin, subs)


def _upstream_item(item: Item, pin: Pin, subs: Collection[str]) -> Item:
    """ここで調べる依存。取得元がサブリポジトリなら、書き方にかかわらず種類をサブリポジトリにする。"""
    slug = repo_of_url(pin.url)
    kind = SUB_REPOSITORY if slug and slug.lower() in subs else item.kind
    name = slug or item.name
    return item._replace(key=f"{kind}/{name}", kind=kind, name=name, pin=pin, source=pin.url)


def _submodules(git: Git, commit: str, repo: str, subs: Collection[str]) -> list[Item]:
    """コミットのサブモジュール。CLI は既定では読まないので、ツリーと `.gitmodules` から読む。"""
    commits = {}
    for row in nul_paths(git.run("ls-tree", "-r", "-z", commit)):
        head, path = row.split("\t", 1)
        if head.split()[1] == "commit":
            commits[path] = head.split()[2]
    if not commits:
        return []
    settings: dict[str, dict[str, str]] = {}
    listed = git.attempt("config", "--blob", f"{commit}:.gitmodules", "-z", "--get-regexp", r"^submodule\..*\.(path|url|branch)$")
    for entry in nul_paths(listed.stdout):
        name, _, value = entry.partition("\n")
        settings.setdefault(name.rpartition(".")[0], {})[name.rpartition(".")[2]] = value
    return [
        _upstream_item(
            Item("", "submodule", row["url"], (row["path"],), commits[row["path"]]),
            Pin(_submodule_url(row["url"], repo), None, commits[row["path"]], None if row.get("branch") == "." else row.get("branch")),
            subs,
        )
        for row in settings.values()
        if "url" in row and row.get("path") in commits
    ]


def _github_url(repo: str) -> str:
    return urlunsplit(("https", GITHUB_HOST, repo, "", ""))


def _submodule_url(url: str, repo: str) -> str:
    """`.gitmodules` の相対の URL（`../other.git`）を、メインリポジトリ `repo` の場所から読む。"""
    return _github_url(posixpath.normpath(posixpath.join(repo, url))) if url.startswith(("./", "../")) else url


# --- バージョンの選び方 ---


def _pick_release(item: Item, prior: Optional[Module], asked: Asked, git: Git, hub: GitHub, unread: dict[str, str]) -> Optional[Picked]:
    """依存 1 件の、判断の対象にするバージョンと次の記録。読めなければ理由を `unread` に足して None。"""
    is_sub = item.kind == SUB_REPOSITORY
    is_early = _is_early(item, prior, asked.now)
    if item.pin and prior and is_early:
        return Picked(item, None, prior._replace(files=item.files), is_early)
    terms = asked._replace(wait=timedelta()) if is_sub else asked
    try:
        release, latest = dependency_upstream.find_newer_release(item.pin, terms, git, hub) if item.pin else (item.offered, item.latest)
    except (GitError, GitHubError) as exc:
        unread[item.key] = str(exc)
        return None
    if item.warning and release is None:
        unread[item.key] = item.warning
        return None
    release, first_seen = _aged(release, prior, terms)
    if prior and is_early:
        return Picked(item, release, prior._replace(files=item.files), is_early)
    times = sorted({*(prior.published if prior else ()), *((latest,) if latest else ())}, reverse=True)[:KEPT_TIMES]
    after = timedelta() if is_sub else look_interval(times, asked.now)
    return Picked(item, release, Module(item.current, asked.now, asked.now + after, tuple(times), first_seen, item.files), is_early)


def _is_early(item: Item, prior: Optional[Module], now: datetime) -> bool:
    """次に見る時刻の来ていない依存か。今のバージョンが替わっていれば、時刻を待たずに見る。"""
    return prior is not None and prior.current == item.current and prior.next_at > now


def _aged(release: Optional[Release], prior: Optional[Module], asked: Asked) -> tuple[Optional[Release], Optional[tuple[str, datetime]]]:
    """公開から待つ時間を過ぎていればそのバージョンと、公開日時の読めないバージョンを初めて見つけた時刻の記録。

    公開日時の読めないバージョンは、初めて見つけた時刻から数える。待っている間により新しいバージョンが出ても、先に見つけたバージョンを待ち続ける
    （毎日変わるものが、いつまでも対象にならないのを防ぐ）。"""
    if release is None:
        return None, None
    if release.published:
        return (release if asked.now - release.published >= asked.wait else None), None
    held = (release.version, asked.now)
    if prior and prior.first_seen:
        version, at = prior.first_seen
        was_waiting = prior.looked_at - at < asked.wait
        held = prior.first_seen if was_waiting or version == release.version else held
    return (Release(held[0], None) if asked.now - held[1] >= asked.wait else None), held


# --- 脆弱性 ---


def _read_risks(
    picked: Iterable[Picked], past: Past, now: datetime, unread: dict[str, str]
) -> tuple[dict[Package, tuple[Vulnerability, ...]], Optional[datetime]]:
    """公開のレジストリの依存の、今のバージョンと選んだバージョンの脆弱性と、次の記録に残す、脆弱性を見た時刻。

    見る時刻の来ていない回と読めなかった回は空と前の時刻を返し、読めなければ理由を `unread` に足す。"""
    # CLI の一覧を読めなかった回は、問い合わせる依存が分からないので、脆弱性も見なかったことにする
    if RENOVATE in unread or not _is_osv_due(past, now):
        return {}, past.vulnerabilities_at
    known = [(one.item.package, one.release) for one in picked if one.item.package]
    asked = {package for package, _ in known} | {package._replace(version=release.version) for package, release in known if release}
    try:
        return dependency_osv.find_vulnerabilities(asked), now
    except PostError as exc:
        unread[OSV] = f"OSV に脆弱性を問い合わせられない: {exc}"
        return {}, past.vulnerabilities_at


def _found_of(one: Picked, risks: Mapping[Package, tuple[Vulnerability, ...]]) -> Optional[Found]:
    """返す 1 件。上げるバージョンも脆弱性も無いか、見る時期の来ていない外部モジュールで脆弱性も無ければ None。"""
    item, package = one.item, one.item.package
    now_risks = _risks_of(risks, package, item.current)
    release = _fixing(one.release, dependency_osv.fixed_version(now_risks))
    if not now_risks and (release is None or one.is_early):
        return None
    return Found(
        item.key, item.kind, item.name, item.files, item.current,
        release.version if release else None, release.published if release else None, item.source,
        now_risks, _risks_of(risks, package, release.version) if release else (), item.is_development,
    )  # fmt: skip


def _risks_of(risks: Mapping[Package, tuple[Vulnerability, ...]], package: Optional[Package], version: str) -> tuple[Vulnerability, ...]:
    if package is None:
        return ()
    return risks.get(package._replace(version=version), ())  # noqa: NDF502 ネットワーク: OSV は脆弱性のある依存だけを返す


def _fixing(release: Optional[Release], fix: Optional[str]) -> Optional[Release]:
    """今のバージョンの脆弱性を直すバージョン。待つ時間を過ぎたバージョン `release` で直らなければ、公開から待たずに、直ったバージョン `fix` を選ぶ。"""
    if fix is None:
        return release
    chosen, needed = to_ordered(release.version) if release else None, to_ordered(fix)
    return release if chosen and needed and chosen >= needed else Release(fix, None)
