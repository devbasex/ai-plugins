"""依存の更新の外部サービス（Renovate・Dependabot）の表と、稼働の記録・設定の読み方（#7705 の決定 1・2）。

稼働は設定のファイルの有無でなく、動いた記録で見る。数えるのは次のものだけで、リポジトリに書き込めない人がまねできるもの（ほかの人が
作った似た題の Issue と PR・bot の Issue へのコメント）は数えない。

| サービス | 数える記録 |
| --- | --- |
| Dependabot | 種類とディレクトリの名前を持つ更新の実行で、成功したもの。特定の依存の PR の作り直し（`for <依存>`）は数えない |
| Renovate | Renovate を呼ぶワークフローの成功した実行と、bot が PR と依存の一覧の Issue を作った時刻・本文を書き換えた時刻。導入の提案の PR は数えない |

サービスを足すときは、`SERVICES` に行を足す。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Optional

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from ndf.adapters.github import GitHub
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import CREATED_AT, head_in_repo, text_of
from ndf.contracts import limits
from ndf.domains.project.items import seq
from ndf.domains.queue.base_rerun import SCHEDULE
from ndf.domains.queue.base_span import Base
from ndf.domains.queue.dependency_kinds import SUBMODULE, File, dependency_files, dependency_kind
from ndf.domains.queue.scope import is_issue
from ndf.domains.release.record_decide import glob_matches

POLICY = "queue.dependency-owner"
RENOVATE, DEPENDABOT = "Renovate", "Dependabot"
_DEPENDABOT_PATHS = (".github/dependabot.yml", ".github/dependabot.yaml")
_RENOVATE_PATHS = (
    *("renovate.json", "renovate.json5", ".github/renovate.json", ".github/renovate.json5"),
    *(".renovaterc", ".renovaterc.json", ".renovaterc.json5"),
)
_WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
# 読むファイル（設定と、Renovate を呼ぶか確かめるワークフロー）
_READ = frozenset({*_DEPENDABOT_PATHS, *_RENOVATE_PATHS})
# Renovate を動かす手順（設定の検査 `renovate-config-validator` には当てない）
_RUNS_RENOVATE = re.compile(
    r"^(?!\s*#).*(?:renovatebot/github-action@|\brenovate(?:bot)?/renovate[:@\s]|\bnpx\s+(?:-\S+\s+)*renovate(?:@\S+)?(?:\s|$))",
    re.MULTILINE,
)
_DEPENDABOT_WORKFLOW = "dynamic/dependabot/dependabot-updates"
# Dependabot の実行の名前（`github_actions in /. - Update #1`・`npm_and_yarn in /web for lodash - Update #2`）
_RUN_NAME = re.compile(r"^(?P<name>[a-z0-9_-]+) in (?P<directory>/\S*?)\.?(?P<only> for .+)? - Update\b")
# 依存の一覧の Issue の、マネージャーごとの見出しと、更新の行
_DASHBOARD = "## Detected Dependencies"
_MANAGER = re.compile(r"<details><summary>([\w.-]+)(?: \(\d+\))?</summary>\s*<blockquote>")
_UPDATE_ROW = re.compile(r"^.*(?:\[Updates: |- \[[ x]\] ).*$", re.MULTILINE)
_EDITS = f"{CREATED_AT} body userContentEdits(first: 20) {{ nodes {{ editedAt editor {{ __typename login }} }} }}"
# Renovate を呼ぶワークフローの実行のうち数えるイベント。PR のイベントは、書き込めない人も起動できるので数えない
_OWN_EVENTS = {SCHEDULE, "push", "workflow_dispatch", "repository_dispatch"}
_PULL_FACTS = f"{_EDITS} headRefName author {{ login }} files(first: 100) {{ nodes {{ path }} }}"
_RENOVATE_BOTS, _RENOVATE_BRANCH, _ONBOARDING = frozenset({"renovate[bot]"}), "renovate/", "renovate/configure"
# JSON5 のコメント。文字列の中の `//` は残す
_JSON5 = re.compile(r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')|//[^\n]*|/\*.*?\*/", re.DOTALL)
# 種類のすべてを外す規則が持ってよい項目（ほかの項目があれば、一部の依存だけの規則）
_WIDE_KEYS = {"enabled", "description", "matchManagers", "matchDatasources", "matchPackageNames", "matchPackagePatterns"}
_ANY_NAME = (["*"], ["**"], [".*"], ["/.*/"])


class Plan(NamedTuple):
    """サービスの設定 1 つ。`takes` は受け持つ種類、`off` は人がわざと外した種類 → 外した書き方、`dropped` は外したファイルのパス。
    `path` は設定のファイル（無ければ None）、`unread` は設定を読めない理由。"""

    path: Optional[str] = None
    takes: frozenset[str] = frozenset()
    off: Mapping[str, str] = {}
    dropped: frozenset[str] = frozenset()
    unread: Optional[str] = None


class Activity(NamedTuple):
    """サービス 1 つの稼働の記録。`beats` は種類 → 動いた時刻、`directories` は種類 → ディレクトリごとの最後に動いた時刻（ディレクトリを
    分けないサービスは空）、`offered` は開いている PR と依存の一覧の、更新の文。"""

    service: str
    plan: Plan = Plan()
    beats: Mapping[str, tuple[datetime, ...]] = {}
    directories: Mapping[str, Mapping[str, datetime]] = {}
    offered: str = ""


class Repository(NamedTuple):
    """ベースブランチの先頭の、依存を書いたファイルと、設定とワークフローの文（パス → 文）。"""

    files: tuple[File, ...]
    texts: Mapping[str, str]


class Service(NamedTuple):
    """外部サービス 1 つ。`bots` は PR を出す bot の名前、`branch` は PR のブランチの頭。"""

    name: str
    bots: frozenset[str]
    branch: str
    read: Callable[[GitHub, Repository, Sequence[Mapping[str, Any]]], Activity]


def wanted_texts(paths: Iterable[str]) -> list[str]:
    """`Repository.texts` に必要なファイルのパス。"""
    return [p for p in paths if p in _READ or _WORKFLOW.match(p)]


def _beat_time(text: str) -> datetime:
    return datetime.fromisoformat(text)


# --- 設定 ---


def _json5(text: str) -> Any:
    """Renovate の設定（JSON か JSON5）。読めなければ `ValueError`。"""
    plain = _JSON5.sub(lambda m: m.group(1) or " ", text)
    try:
        return json.loads(plain)
    except json.JSONDecodeError:
        return _yaml(plain.replace("\t", " "))  # 引用符の無いキーと末尾のカンマは、YAML のフローの形として読める


def _yaml(text: str) -> Any:
    try:
        return YAML(typ="safe", pure=True).load(text)
    except YAMLError as exc:
        raise ValueError(str(exc)) from exc


def read_plans(repo: Repository) -> tuple[Plan, ...]:
    """サービスごとの設定。"""
    return _service_plan(_DEPENDABOT_PATHS, repo, _yaml, _dependabot_plan), _service_plan(_RENOVATE_PATHS, repo, _json5, _renovate_plan)


def dependabot_updates(repo: Repository) -> list[Mapping[str, Any]]:
    """Dependabot の設定の `updates` の行。設定が無いか読めなければ空。"""
    path = next((p for p in _DEPENDABOT_PATHS if p in repo.texts), None)
    if path is None or read_plans(repo)[0].unread is not None:
        return []
    return list(_yaml(repo.texts[path])["updates"])


def _service_plan(
    paths: Sequence[str], repo: Repository, parse: Callable[[str], Any], build: Callable[[str, Mapping[str, Any], Any], Plan]
) -> Plan:
    """`paths` のうち最初にある設定を読む。"""
    for path in (p for p in paths if p in repo.texts):
        try:
            found = parse(repo.texts[path])
            if not isinstance(found, dict):
                raise ValueError("設定がオブジェクトでない")
            return build(path, found, repo.files)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            return Plan(path, unread=f"{path} を読めない: {type(exc).__name__}")
    return Plan()


def _after_drops(files: Iterable[File], dropped: Mapping[str, str]) -> tuple[frozenset[str], dict[str, str]]:
    """外したファイル `dropped`（パス → 書き方）から、残る種類と、すべてのファイルが外れた種類 → 書き方。"""
    left = frozenset(f.kind for f in files if f.path not in dropped)
    return left, {f.kind: dropped[f.path] for f in files if f.kind not in left}


def _dependabot_plan(path: str, found: Mapping[str, Any], files: Sequence[File]) -> Plan:
    dropped, takes = {}, set[str]()
    for row in found["updates"]:
        kind = dependency_kind(str(row["package-ecosystem"]))
        takes.add(kind)
        why = _dependabot_off(row)
        folders = [str(d) for d in (row["directories"] if "directories" in row else [row["directory"]])]
        if why is not None:
            dropped.update({f.path: why for f in files if f.kind == kind and any(same_folder(d, f.directory) for d in folders)})
    left, off = _after_drops(files, dropped)
    return Plan(path, frozenset(takes - off.keys()), off, frozenset(dropped))


def same_folder(written: str, directory: str) -> bool:
    """設定に書いたディレクトリ `written`（`*` を使える）が、依存を書いたディレクトリ `directory` に当たるか。"""
    return glob_matches(written.strip("/") or "/", directory.strip("/") or "/")


def _dependabot_off(row: Mapping[str, Any]) -> Optional[str]:
    """種類のすべてを外す書き方。バージョンか更新の幅を絞った `ignore` は、一部だけなので数えない。"""
    if row.get("open-pull-requests-limit") == 0:
        return "open-pull-requests-limit: 0"
    if any(rule == {"dependency-name": "*"} for rule in seq(row.get("ignore"))):
        return "ignore"
    return None


def _wide_names(rule: Mapping[str, Any]) -> Optional[list[str]]:
    """`packageRules` の規則が種類のすべてに当たるなら、その名前（すべての種類なら空）。一部の依存だけの規則なら None。"""
    narrowed = any(rule[k] not in _ANY_NAME for k in ("matchPackageNames", "matchPackagePatterns") if k in rule)
    given = [rule[k] for k in ("matchManagers", "matchDatasources") if k in rule]
    if not _WIDE_KEYS.issuperset(rule) or narrowed or len(given) > 1:
        return None
    return [str(n).removeprefix("custom.") for n in given[0]] if given else []


def _off_in_rules(rules: Iterable[Mapping[str, Any]], files: Sequence[File]) -> dict[str, str]:
    """`packageRules` が種類ごと外したファイル。同じファイルに当たる規則は、後のものが勝つ。"""
    dropped: dict[str, str] = {}
    for rule in rules:
        names = _wide_names(rule) if "enabled" in rule else None
        if names is None:
            continue
        for path in {f.path for f in files if not names or f.names & set(names)}:
            if rule["enabled"] is False:
                dropped[path] = "packageRules の enabled: false"
            else:
                dropped.pop(path, None)
    return dropped


def _is_on(found: Mapping[str, Any], name: str) -> Optional[bool]:
    """マネージャー `name` の `enabled`。書いていなければ None。"""
    part = found.get(name)
    return part.get("enabled") if isinstance(part, dict) else None


def _renovate_off(found: Mapping[str, Any], names: set[str], file: File) -> Optional[str]:
    """ファイル `file` をマネージャーかパスで外す書き方。外していなければ None。`names` は `enabledManagers` の名前。"""
    if found.get("enabledManagers") is not None and not file.names & names:
        return "enabledManagers に無い"
    if off := next((n for n in sorted(file.names) if _is_on(found, n) is False), None):
        return f"{off} の enabled: false"
    if any(str(p) in file.path or glob_matches(str(p), file.path) for p in seq(found.get("ignorePaths"))):
        return "ignorePaths"
    return None


def _renovate_plan(path: str, found: Mapping[str, Any], files: Sequence[File]) -> Plan:
    names = {str(n).removeprefix("custom.") for n in seq(found.get("enabledManagers"))}
    dropped = _off_in_rules(seq(found.get("packageRules")), files)
    dropped.update({f.path: why for f in files if (why := _renovate_off(found, names, f)) is not None})
    if found.get("enabled") is False:
        dropped = dict.fromkeys((f.path for f in files), "enabled: false")
    left, off_kinds = _after_drops(files, dropped)
    if "git-submodules" not in names and _is_on(found, "git-submodules") is not True:
        left -= {SUBMODULE}  # Renovate は、有効にしなければサブモジュールを見ない
    unlisted = {dependency_kind(n) for n in names} - {f.kind for f in files}
    return Plan(path, left | unlisted, off_kinds, frozenset(dropped))


# --- 稼働の記録 ---


def _workflows(hub: GitHub) -> dict[str, int]:
    """登録されているワークフローのパス → 番号。"""
    body = hub.rest("GET", f"/repos/{hub.repo}/actions/workflows", params={"per_page": 100})
    return {str(row["path"]): int(row["id"]) for row in body["workflows"]}


def _good_runs(hub: GitHub, workflow: int) -> list[dict[str, Any]]:
    """成功した実行（新しい順）。飛ばされた実行と失敗した実行は入らない。"""
    path = f"/repos/{hub.repo}/actions/workflows/{workflow}/runs"
    return list(hub.rest("GET", path, params={"status": "success", "per_page": 100})["workflow_runs"])


def _recent(times: Iterable[datetime]) -> tuple[datetime, ...]:
    """期限を数えるのに使う、新しい方から決めた件数の時刻。1 回の稼働で PR が何本も出るので、同じ日の記録は最後の 1 件にまとめる。"""
    last_of_day = {at.date(): at for at in sorted(times)}
    return tuple(sorted(last_of_day.values(), reverse=True)[: int(limits.value(POLICY, "count"))])


def _offered_text(pulls: Iterable[Mapping[str, Any]], rows: Iterable[str] = ()) -> str:
    """開いている PR `pulls` の題と本文と、依存の一覧の更新の行 `rows` をつないだ文。"""
    return "\n".join([*(text_of(p[key]) for p in pulls for key in ("title", "body")), *rows])


def _is_pull_of(service: Service, row: Mapping[str, Any], repo: str) -> bool:
    """`row`（REST の PR）が、このリポジトリのブランチからサービスの bot が出したものか。書き込み権限の無い人は、このリポジトリに
    ブランチを作れないので、自分の App で動かす Renovate はブランチの頭で見分けてよい。"""
    user = row["user"]
    if user is None or user["type"] != "Bot" or not head_in_repo(row["head"], repo):
        return False
    return user["login"] in service.bots or str(row["head"]["ref"]).startswith(service.branch)


def service_of(row: Mapping[str, Any], repo: str) -> Optional[Service]:
    """開いている PR を出した外部サービス。ほかの PR なら None。"""
    return next((s for s in SERVICES if _is_pull_of(s, row, repo)), None)


def _read_dependabot(hub: GitHub, repo: Repository, pulls: Sequence[Mapping[str, Any]]) -> Activity:
    plan = _service_plan(_DEPENDABOT_PATHS, repo, _yaml, _dependabot_plan)
    workflow = _workflows(hub).get(_DEPENDABOT_WORKFLOW)
    beats: dict[str, list[datetime]] = {}
    directories: dict[str, dict[str, datetime]] = {}
    for run in [] if workflow is None else _good_runs(hub, workflow):
        named = _RUN_NAME.match(str(run["name"]))
        if named is None:
            plan = plan._replace(unread=f"Dependabot の実行の名前を読めない: {str(run['name'])[:80]}")
        elif named["only"] is None:
            kind, at = dependency_kind(named["name"]), _beat_time(run["created_at"])
            beats.setdefault(kind, []).append(at)
            folders = directories.setdefault(kind, {})
            folders.setdefault(named["directory"], at)  # 新しい順に並ぶので、最初の 1 件が最後に動いた時刻
    return Activity(DEPENDABOT, plan, {k: _recent(v) for k, v in beats.items()}, directories, _offered_text(pulls))


def _bot_times(node: Mapping[str, Any], bots: frozenset[str]) -> list[datetime]:
    """bot が作った Issue か PR の、作った時刻と、bot が本文を書き換えた時刻。"""
    logins = {b.removesuffix("[bot]") for b in bots}  # GraphQL の名前には `[bot]` が付かない
    edits = [e for e in node["userContentEdits"]["nodes"] if e["editor"] and e["editor"]["__typename"] == "Bot"]
    return [
        _beat_time(node[CREATED_AT]),
        *(_beat_time(e["editedAt"]) for e in edits if e["editor"]["login"].removesuffix("[bot]") in logins),
    ]


def _made_by(hub: GitHub, bots: Iterable[str], state: str) -> list[dict[str, Any]]:
    """bot が作った Issue と PR（新しい順に 100 件まで）。作成者は GitHub が絞る。"""
    path = f"/repos/{hub.repo}/issues"
    found = [hub.rest("GET", path, params={"creator": bot, "state": state, "per_page": 100}) for bot in sorted(bots)]
    return [row for rows in found for row in rows]


def _is_renovate_update(node: Mapping[str, Any]) -> bool:
    """bot の PR が Renovate の更新か。ほかの仕事もする bot（`github-actions` など）で動かすときは、ブランチの頭で見分ける。"""
    branch, author = str(node["headRefName"]), node["author"]
    own = author is not None and f"{author['login'].removesuffix('[bot]')}[bot]" in _RENOVATE_BOTS
    return not branch.startswith(_ONBOARDING) and (own or branch.startswith(_RENOVATE_BRANCH))


def _renovate_run_times(hub: GitHub, repo: Repository) -> list[datetime]:
    """Renovate を呼ぶワークフローの、成功した実行の時刻。"""
    ids = _workflows(hub)
    called = [ids[p] for p, text in repo.texts.items() if p in ids and _RUNS_RENOVATE.search(text)]
    return [_beat_time(r["created_at"]) for w in called for r in _good_runs(hub, w) if r["event"] in _OWN_EVENTS]


def _renovate_updates(hub: GitHub, bots: Iterable[str]) -> list[Mapping[str, Any]]:
    """bot が出した更新の PR（新しい順に、期限を数えるのに使う件数まで）。"""
    numbers = [r["number"] for r in _made_by(hub, bots, "all") if not is_issue(r)][: int(limits.value(POLICY, "count"))]
    made = hub.nodes(numbers, "pullRequest", _PULL_FACTS) if numbers else {}
    return [n for n in made.values() if n and _is_renovate_update(n)]


def _renovate_boards(hub: GitHub, bots: Iterable[str]) -> list[Mapping[str, Any]]:
    """bot が作った、開いている依存の一覧の Issue。"""
    numbers = [r["number"] for r in _made_by(hub, bots, "open") if is_issue(r) and _DASHBOARD in text_of(r["body"])]
    made = hub.nodes(numbers, "issue", _EDITS) if numbers else {}
    return [n for n in made.values() if n]


def _kinds_without_board(plan: Plan, repo: Repository, updates: Iterable[Mapping[str, Any]]) -> set[str]:
    """依存の一覧が無いときの、Renovate が受け持つ種類。設定の受け持ちと更新の PR から決め、設定が無ければサブモジュールのほかのすべてとする。"""
    kinds = plan.takes | {f.kind for node in updates for f in dependency_files(p["path"] for p in node["files"]["nodes"])}
    return kinds | {f.kind for f in repo.files if plan.path is None and f.kind != SUBMODULE}


def _read_renovate(hub: GitHub, repo: Repository, pulls: Sequence[Mapping[str, Any]]) -> Activity:
    plan = _service_plan(_RENOVATE_PATHS, repo, _json5, _renovate_plan)
    bots = _RENOVATE_BOTS | {p["user"]["login"] for p in pulls}
    times = _renovate_run_times(hub, repo)
    updates, boards = _renovate_updates(hub, bots), _renovate_boards(hub, bots)
    times += [at for node in (*updates, *boards) for at in _bot_times(node, bots)]
    listed = {dependency_kind(name) for node in boards for name in _MANAGER.findall(node["body"])}
    kinds = listed if boards else _kinds_without_board(plan, repo, updates)
    offered = _offered_text(pulls, (row for node in boards for row in _UPDATE_ROW.findall(node["body"])))
    return Activity(RENOVATE, plan, {k: _recent(times) for k in kinds} if times else {}, {}, offered)


SERVICES = (
    Service(DEPENDABOT, frozenset({"dependabot[bot]"}), "dependabot/", _read_dependabot),
    Service(RENOVATE, _RENOVATE_BOTS, _RENOVATE_BRANCH, _read_renovate),
)


def read_activities(hub: GitHub, repo: Repository, pulls: Sequence[Mapping[str, Any]]) -> tuple[Activity, ...]:
    """サービスごとの稼働の記録。`pulls` は開いている PR（REST）。GitHub を読めなければ `GitHubError`。"""
    return tuple(s.read(hub, repo, [p for p in pulls if _is_pull_of(s, p, hub.repo)]) for s in SERVICES)


# --- 1 回の読み取り ---


def read_repository(base: Base) -> Repository:
    """ベースブランチの先頭の、依存を書いたファイルと、設定の文。"""
    listed = base.git.run("ls-tree", "-r", "-z", "--name-only", "--full-tree", base.head).split("\0")
    paths = wanted_texts(listed)
    found = zip(paths, base.git.blobs(*(f"{base.head}:{p}" for p in paths)) if paths else [])
    return Repository(dependency_files(listed), {p: raw.decode("utf-8", "replace") for p, raw in found if raw is not None})


def read_outside(hub: GitHub, repo: Repository) -> tuple[tuple[Activity, ...], Sequence[Mapping[str, Any]]]:
    """外部サービスの稼働の記録と、開いている PR。GitHub を読めなければ、読めない理由だけを持つ記録にする（前の担当のままにする）。"""
    try:
        pulls = hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})
        return read_activities(hub, repo, pulls), pulls
    except GitHubError as exc:
        return (Activity("GitHub", Plan(unread=f"GitHub を読めない: {exc}")),), []
