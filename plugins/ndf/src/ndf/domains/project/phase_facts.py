"""リポジトリの段階（`phase`）を決める材料になる事実を、git と GitHub から集める（#7714。設計は issues/7714/design.md）。

読むだけで、追跡参照も設定も変えない（リモートのコミットは、参照を作らずに取得する）。読めなかった事実は 0 と書かずに、
理由（`why`）を持つ事実として返す。判定は `phase_judge` が、ここの返す事実だけから行う。
しきい値・拡張子・ファイルの名前の表は `contracts/data/phase-setup.json` が持つ。

設定の調べ（`ndf.domains.settings.survey`。#7909）が使う事実（`collect_setting_facts`）も、同じ材料から集める。段階の判定には渡さない。
段階の判定は数と期間を使うので一覧を読み切り、設定の調べは有無だけを使うので、跡が見つかった所で読むのをやめる（#8132）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git_remote, git_untracked
from ndf.adapters.git import Git, GitError
from ndf.adapters.git_parse import HEADS, SURROGATE, mask_urls, nul_paths
from ndf.core import settings, upgrades
from ndf.core.setting_decisions import PHASE_SETUP_TRAILER
from ndf.domains.project import check
from ndf.domains.project.measure_ci import Gh, GhUnavailable

RULES = "data/phase-setup.json"
# 事実を集める秒数の上限。設定の調べも、同じ材料を同じ読み方で集めるので同じ上限を使う
PHASE_LIMIT = "project.phase-facts"
# 段階を自動で書いたコミットの、末尾の行
AUTO_TRAILER = PHASE_SETUP_TRAILER
PACKAGES_SCOPE = "read:packages"
# 事実の ID。設定・git・GitHub の順
PHASE, DECLINED, AUTO_WRITTEN = "phase", "phase_declined", "auto_written"
COMMITS, AUTHORS, FILES, PROGRAM_FILES = "commits", "authors", "files", "program_files"
DEPLOY_FILES, PACKAGE_FILES, ANY_PACKAGE_FILES = "deploy_files", "package_files", "any_package_files"
REPOSITORY, FORK, ARCHIVED, CAN_PUSH = "github_repo", "fork", "archived", "can_push"
RELEASES, TAGS, DEPLOYMENTS, ENVIRONMENTS, PAGES, PACKAGES = "releases", "tags", "deployments", "deploy_environments", "pages", "packages"
OUTSIDE_USERS = "outside_users"
FROM_GIT = (COMMITS, AUTHORS, FILES, PROGRAM_FILES, DEPLOY_FILES, PACKAGE_FILES, ANY_PACKAGE_FILES)
# 公開の跡（GitHub で読める、公開した記録）
TRACES = (RELEASES, TAGS, DEPLOYMENTS, ENVIRONMENTS, PAGES, PACKAGES)
FROM_GITHUB = (REPOSITORY, FORK, ARCHIVED, CAN_PUSH, *TRACES, OUTSIDE_USERS)
# 設定の調べだけが使う事実。値は、見つけた種類 → 見つけた始めのファイル
LANGUAGES, LOCK_FILES, CI_FILES, TEST_FILES = "program_languages", "lock_files", "ci_files", "test_files"
TEST_WORKFLOWS, DOC_PLACES, RELEASE_FILES = "test_workflows", "doc_places", "release_files"
FOR_SETTINGS = (LANGUAGES, LOCK_FILES, CI_FILES, TEST_FILES, TEST_WORKFLOWS, DOC_PLACES, RELEASE_FILES)

# 一覧の 1 ページの件数（GitHub の上限）
_PER_PAGE = 100
# 権限の不足だけを示す応答。回数の制限や SSO の 403 は、HTTP の行の文が違う
_NO_PACKAGES_SCOPE = re.compile(rf"(?m)^.*\b{PACKAGES_SCOPE}\b.*\(HTTP 403\)")

# GitHub の API のパスから応答を返す。読めなければ `GhUnavailable`
Read = Callable[[str], Any]
# 一覧のここまでの行で、残りのページを読まずに決まるか
Enough = Callable[[list[dict[str, Any]]], object]


class Fact(NamedTuple):
    """1 つの事実。`why` があれば読めなかった（`value` は None）。`first`・`last` は記録の最初と最後の時刻、`more` は一覧を途中まで
    読んだこと（`value` は下限）、`scope` は足りなかった権限。"""

    value: Any = None
    why: Optional[str] = None
    first: Optional[str] = None
    last: Optional[str] = None
    more: bool = False
    scope: Optional[str] = None

    @property
    def read(self) -> bool:
        return self.why is None

    def row(self, name: str) -> dict[str, Any]:
        """結果 JSON の 1 行。"""
        extra = {"why": self.why, "first": self.first, "last": self.last, "more": True if self.more else None, "missing_scope": self.scope}
        return {"id": name, "value": self.value, "read": self.read, **{k: v for k, v in extra.items() if v is not None}}


Facts = Mapping[str, Fact]


def phase_rules() -> dict[str, Any]:
    return contracts.load_json(RULES)


class Tips(NamedTuple):
    """手元とリモートの全ブランチの先頭（手元の今の所・既定のブランチ・ほか、の順。重ならない）と、既定のブランチの先頭と、
    リモートの全ブランチの先頭。"""

    shas: tuple[str, ...]
    default: Optional[str]
    remote: tuple[str, ...] = ()


class _Tree(NamedTuple):
    """1 つの木のファイル（パス → blob の id。手元だけの中身は None）と、パスから中身を読む関数。"""

    files: Mapping[str, Optional[str]]
    content: Callable[[str], Optional[bytes]]


def collect_facts(root: Path, deadline: float, read: Optional[Read] = None, repo: Optional[str] = None) -> dict[str, Fact]:
    """`root` のリポジトリの事実の全部。`read` は GitHub の読み方（省けば `gh api`）、`repo` は `<所有者>/<リポジトリ>`（省けばリモートの URL から）。

    git の外なら `check.CheckError`、設定のファイルが壊れていれば `jsonfile.JsonFileError` か `upgrades.UpgradeError`。"""
    main = check.repo_dirs(root).main
    git = Git(main, deadline=deadline)
    tips, why = Tips((), None), None
    try:
        tips = read_tips(git)
    except GitError as exc:
        why = str(exc)
    published, template = _github_facts(git, read if read is not None else Gh(main, "", deadline).get, repo)
    return {**_setting_facts(git, main, tips), **_git_facts(git, tips, template, why), **published}


def not_asked(path: str) -> Any:
    """GitHub を読まずに手元と git の事実だけを集めるときの、`collect_facts` の `read`。"""
    raise GhUnavailable("GitHub をまだ読んでいない")


def published_facts(main: Path, deadline: float, read: Optional[Read] = None, repo: Optional[str] = None) -> dict[str, Fact]:
    """メインディレクトリ `main` のリポジトリの、GitHub の事実だけ（引数は `collect_facts` と同じ）。"""
    return _github_facts(Git(main, deadline=deadline), read if read is not None else Gh(main, "", deadline).get, repo)[0]


def collect_setting_facts(
    main: Path, commit: Optional[str], deadline: float, read: Read, repo: Optional[str], premises: Iterable[Collection[str]]
) -> dict[str, Fact]:
    """設定の調べが使う事実: GitHub の事実の有無と、コミット `commit`（設定を読むブランチの先頭。None なら読まない）の木にあるファイルの種類。

    `premises` は、どれか 1 つに跡があれば「ある」と決まる事実の組。跡が見つかった事実の値は True で、読まずに済んだ事実は入れない。
    ほかの引数は `collect_facts` と同じ。"""
    git = Git(main, deadline=deadline)
    try:
        kinds = {} if commit is None else _file_kinds(git, commit)
    except GitError as exc:
        kinds = dict.fromkeys(FOR_SETTINGS, Fact(why=str(exc)))
    return {**_presence_facts(_repository(git, read, repo), premises), **kinds}


def _decoded(git: Git, *args: str) -> str:
    """git の標準出力。UTF-8 でないファイルの名前も読む。"""
    return git.run_bytes(*args).decode("utf-8", SURROGATE)


def _nul_items(git: Git, *args: str) -> list[str]:
    """NUL で区切った git の標準出力の並び。"""
    return nul_paths(_decoded(git, *args))


# --- ブランチの先頭 ---


def read_tips(git: Git) -> Tips:
    """全ブランチの先頭。リモートのコミットは、追跡参照を変えずに取得する。履歴の全部を読めなければ `GitError`。"""
    if git.run("rev-parse", "--is-shallow-repository").strip() == "true":
        raise GitError("浅い clone なので、履歴の全部を読めない")
    head = git.commit_or_none("HEAD")
    listed_here = git.ref_rows("%(objectname)", HEADS)
    if listed_here.returncode != 0:
        raise GitError(f"手元のブランチを読めない: {listed_here.stderr.strip()}")
    local = listed_here.stdout.split()
    if not git.run("remote").split():
        return Tips(_distinct(head, *local), head)
    remote = git.remote()
    listed = git_remote.remote_refs(git, remote, "HEAD", f"{HEADS}*")
    default = listed["HEAD"] if "HEAD" in listed else None
    there = [sha for name, sha in listed.items() if name.startswith(HEADS)]
    missing = git.missing_objects(there)
    if missing:
        done = git.fetch_commits(remote, sorted(missing), probe=True)
        if done.returncode != 0:
            raise GitError(f"リモートのブランチを取得できない: {mask_urls(done.stderr.strip())}")
    return Tips(_distinct(head, default, *local, *there), default, _distinct(*there))


def _distinct(*shas: Optional[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(sha for sha in shas if sha is not None))


# --- 設定 ---


def _setting_facts(git: Git, main: Path, tips: Tips) -> dict[str, Fact]:
    """手元か既定のブランチにある段階・段階を決めないと残した記録・段階を自動で書いたことのあるコミット。"""
    check.load(main)  # 手元の設定が壊れていれば、ここで上げる
    try:
        places = [upgrades.folder_repo(main), *([_committed(git, tips.default)] if tips.default is not None else [])]
        phase = next((p["phase"] for p in (place.project() for place in places) if "phase" in p), None)
        rows = [upgrades.decided_rows(place) for place in places]
        written = None if phase is not None else _auto_written(git, tips)
    except GitError as exc:
        return dict.fromkeys((PHASE, DECLINED, AUTO_WRITTEN), Fact(why=str(exc)))
    declined = any("phase" in found and found["phase"]["state"] == upgrades.DECLINED for found in rows)
    return {PHASE: Fact(phase), DECLINED: Fact(declined), AUTO_WRITTEN: Fact(written)}


def _committed(git: Git, sha: str) -> upgrades.Repo:
    """コミット `sha` の設定の読み口。"""

    def read(name: str) -> Optional[dict[str, Any]]:
        (raw,) = git.blobs(f"{sha}:{settings.SETTINGS_DIR}/{name}")
        return None if raw is None else upgrades.parsed_settings(name, raw.decode("utf-8", "replace"))

    return upgrades.Repo(read, lambda patterns: False)


def _auto_written(git: Git, tips: Tips) -> Optional[str]:
    """手元の今の所か既定のブランチの履歴にある、段階を自動で書いた最後のコミット。無ければ None。"""
    from_here = _distinct(*tips.shas[:1], tips.default)
    found = git.run("rev-list", "-1", f"--grep=^{AUTO_TRAILER}$", *from_here).split() if from_here else []
    return found[0] if found else None


# --- git ---


def _git_facts(git: Git, tips: Tips, template: Mapping[str, str], why: Optional[str]) -> dict[str, Fact]:
    """履歴とファイルの事実。`why` は全ブランチの先頭を読めなかった理由。"""
    if why is None:
        try:
            history = _history_facts(git, tips)
            return {**history, **_file_facts(git, tips, template, history[COMMITS].value > phase_rules()["almost_empty"][COMMITS])}
        except (GitError, OSError, UnicodeDecodeError) as exc:
            why = str(exc)
    return dict.fromkeys(FROM_GIT, Fact(why=why))


def _history_facts(git: Git, tips: Tips) -> dict[str, Fact]:
    """コミットの数・期間・書いた人の数。数の最も多いブランチを使い、「ほとんど空」の線を超えたブランチがあれば、残りは数えない。"""
    top, most = 0, None
    for sha in tips.shas:  # noqa: NDF201 上限: ブランチの数まで。線を超えたブランチでやめる
        count = int(git.run("rev-list", "--count", sha))
        if count > top:
            top, most = count, sha
        if top > phase_rules()["almost_empty"][COMMITS]:
            break
    if most is None:
        return {COMMITS: Fact(0), AUTHORS: Fact(0)}
    rows = _signed(git, most)
    return {COMMITS: Fact(top, first=rows[-1][0], last=rows[0][0]), AUTHORS: Fact(len({email for _, email in rows}))}


def _signed(git: Git, *revs: str) -> list[tuple[str, str]]:
    """コミットの時刻と、書いた人のメールアドレス（新しい順）。"""
    rows = (line.partition("\t") for line in _decoded(git, "log", "--format=%cI%x09%aE", *revs).splitlines())
    return [(time, email) for time, _, email in rows]


def _file_facts(git: Git, tips: Tips, template: Mapping[str, str], has_content: bool) -> dict[str, Fact]:
    """手元と全ブランチの木のファイルの事実。数は木ごとに数えた最も多いもの、設定と定義はどれかの木にあるもの。

    ひな型 `template` と同じファイルは、`ANY_PACKAGE_FILES` のほかでは数えない。`has_content`（コミットの数だけで中身があると決まる）なら、
    パッケージの定義が見つかった所で、残りのブランチを見ない。"""
    rules = phase_rules()
    files = programs = 0
    deploy: set[str] = set()
    packages: set[str] = set()
    defined: set[str] = set()
    for tree in _file_trees(git, tips, template):
        made = _made_here(tree.files, rules)
        own = _own_files(tree, template)
        mine = own.intersection(made)
        files = max(files, len(own))
        programs = max(programs, sum(Path(p).suffix.lower() in rules["program_extensions"] for p in mine))
        deploy |= {p for p in mine if _matches_name(p, rules["deploy_files"])}
        found = {p for p in made if _matches_name(p, rules["package_files"])}
        defined |= found
        packages |= {p for p in found & own if not _never_published(p, tree)}
        if has_content and defined:
            break
    names = {DEPLOY_FILES: deploy, PACKAGE_FILES: packages, ANY_PACKAGE_FILES: defined}
    listed = {name: Fact(sorted(found)[: rules["max_names"]], more=len(found) > rules["max_names"]) for name, found in names.items()}
    return {FILES: Fact(files), PROGRAM_FILES: Fact(programs), **listed}


def _made_here(paths: Iterable[str], rules: Mapping[str, Any]) -> list[str]:
    """外から持ってきた物のディレクトリの下を除いたパス。"""
    return [p for p in paths if not set(p.split("/")[:-1]) & set(rules["vendored"])]


def _own_files(tree: _Tree, template: Mapping[str, str]) -> set[str]:
    """ひな型 `template` と同じ中身のものを除いた、木のファイル。"""
    return {p for p, blob in tree.files.items() if blob is None or p not in template or template[p] != blob}


def _file_trees(git: Git, tips: Tips, template: Mapping[str, str]) -> Iterator[_Tree]:
    """手元の作業中の木（追跡していないファイルを含む）と、全ブランチの先頭の木。"""
    at = git.workdir()
    yield _Tree(_work_files(git, at, template), lambda path: (at / path).read_bytes() if (at / path).is_file() else None)
    for sha in tips.shas:
        files = _commit_files(git, sha)
        yield _Tree(files, lambda path, sha=sha: git.blobs(f"{sha}:{path}")[0])  # type: ignore[misc]


def _commit_files(git: Git, sha: str) -> dict[str, Optional[str]]:
    """コミット `sha` の木のファイル。"""
    return _tree_rows(_nul_items(git, "ls-tree", "-r", "-z", "--full-tree", sha), 2)


def _tree_rows(rows: Iterable[str], at: int) -> dict[str, Optional[str]]:
    """`<空白で区切った欄><タブ><パス>` の行の、パス → `at` 番目の欄（blob の id）。"""
    return {path: meta.split()[at] for meta, _, path in (row.partition("\t") for row in rows)}


def _work_files(git: Git, at: Path, template: Mapping[str, str]) -> dict[str, Optional[str]]:
    """作業中の木に実在するファイル。中身を変えたものと追跡していないものは、ひな型と比べる必要があるときだけ blob の id を求める。"""
    gone = set(_nul_items(git, "diff-files", "--name-only", "--diff-filter=D", "-z"))
    loose = {*_nul_items(git, "diff-files", "--name-only", "-z"), *git_untracked.untracked_files(git)} - gone
    compared = sorted(p for p in loose if p in template and (at / p).is_file())
    hashed = dict(zip(compared, git.hash_files(*compared), strict=True))
    tracked = {p: blob for p, blob in _tree_rows(_nul_items(git, "ls-files", "-s", "-z"), 1).items() if p not in gone}
    return {**tracked, **dict.fromkeys(loose), **hashed}


def _matches_name(path: str, patterns: Iterable[str]) -> bool:
    """`/` のある型は根からのパスに、無い型はファイルの名前に当てる。"""
    name = path.rsplit("/", 1)[-1]
    return any(fnmatchcase(path if "/" in pattern else name, pattern) for pattern in patterns)


def _file_kinds(git: Git, commit: str) -> dict[str, Fact]:
    """コミット `commit` の木にある、言語・依存の lock・CI・テスト・文書・リリースの設定の種類。"""
    rules = phase_rules()
    kinds: dict[str, dict[str, list[str]]] = rules["setting_files"]
    paths = sorted(_made_here(_commit_files(git, commit), rules))
    ci = [pattern for patterns in kinds[CI_FILES].values() for pattern in patterns]
    deploy = {"deploy": [pattern for pattern in rules["deploy_files"] if pattern not in ci]}
    looked = {**kinds, RELEASE_FILES: {**kinds[RELEASE_FILES], **deploy}}
    found = {name: _first_of_kinds(paths, by_kind) for name, by_kind in looked.items()}
    testing = _first_of_kinds(
        _testing_files(git, commit, [p for p in paths if _matches_name(p, ci)], rules["test_commands"]), kinds[CI_FILES]
    )
    return {name: Fact(value) for name, value in {**found, TEST_WORKFLOWS: testing}.items()}


def _first_of_kinds(paths: Iterable[str], kinds: Mapping[str, Iterable[str]]) -> dict[str, str]:
    """`paths` にある種類 → その種類の型に当たる始めのパス。"""
    listed = list(paths)
    first = {kind: next((p for p in listed if _matches_name(p, patterns)), None) for kind, patterns in kinds.items()}
    return {kind: path for kind, path in first.items() if path is not None}


def _testing_files(git: Git, commit: str, paths: list[str], commands: Iterable[str]) -> list[str]:
    """CI のファイル `paths` のうち、テストのコマンドを流すもの。"""
    calls = re.compile("|".join(commands))
    texts = zip(paths, git.blobs(*(f"{commit}:{path}" for path in paths)), strict=True) if paths else ()
    return [path for path, raw in texts if raw is not None and calls.search(raw.decode("utf-8", "replace"))]


def _never_published(path: str, tree: _Tree) -> bool:
    """公開しないと書いた（`"private": true` の）JSON の定義か。読めなければ、公開しうるものとして扱う。"""
    if not path.endswith(".json") or (raw := tree.content(path)) is None:
        return False
    try:
        data = json.loads(raw)
    except ValueError:  # noqa: NDF401 ファイル: 形の壊れた定義は、公開しないと確かめられない
        return False
    return isinstance(data, dict) and "private" in data and data["private"] is True


# --- GitHub ---


class _Repository(NamedTuple):
    """GitHub のリポジトリ。`known` は一覧を読まずに分かる事実、`lists` は一覧を読む事実 → 読み方（引数が真なら、跡が見つかった所で
    やめる）、`row` はリポジトリの応答。"""

    known: dict[str, Fact]
    lists: Mapping[str, Callable[[bool], Fact]] = {}
    row: Mapping[str, Any] = {}


def _repository(git: Git, read: Read, repo: Optional[str]) -> _Repository:
    """リポジトリの応答を読む。リモートが 1 つも無ければ、公開の跡は無いと決まる。"""
    try:
        if not git.run("remote").split():
            about = {REPOSITORY: Fact(), FORK: Fact(False), ARCHIVED: Fact(False), CAN_PUSH: Fact(True), PAGES: Fact(False)}
            return _Repository({**dict.fromkeys(FROM_GITHUB, Fact(0)), **about})
        repo = repo if repo is not None else git.remote_repo()
        row = _as_object(read(f"repos/{repo}"))
        full = str(_need(row, "full_name"))
        owner = _as_object(_need(row, "owner"))
        base = f"{'orgs' if _need(owner, 'type') == 'Organization' else 'users'}/{_need(owner, 'login')}"
    except (GitError, GhUnavailable) as exc:
        return _Repository(dict.fromkeys(FROM_GITHUB, Fact(why=str(exc))))
    at, paths = f"repos/{full}", phase_rules()["github"]["paths"]
    known = {
        REPOSITORY: Fact(full),
        FORK: _fact_or_why(lambda: Fact(bool(_need(row, "fork")))),
        ARCHIVED: _fact_or_why(lambda: Fact(bool(_need(row, "archived")))),
        CAN_PUSH: _fact_or_why(lambda: Fact(bool(_need(_as_object(_need(row, "permissions")), "push")))),
        PAGES: _fact_or_why(lambda: Fact(bool(_need(row, "has_pages")))),
    }
    lists: dict[str, Callable[[bool], Fact]] = {
        RELEASES: lambda once: _with_period(*_trace_rows(read, at + paths[RELEASES], once), "published_at"),
        TAGS: lambda once: _tags(git, *_trace_rows(read, at + paths[TAGS], once)),
        DEPLOYMENTS: lambda once: _with_period(*_trace_rows(read, at + paths[DEPLOYMENTS], once)),
        ENVIRONMENTS: lambda once: _with_period(*_trace_rows(read, at + paths[ENVIRONMENTS], once)),
        PACKAGES: lambda once: _packages(read, base, full, once),
        OUTSIDE_USERS: lambda once: _outside_users(read, at, once),
    }
    return _Repository(known, lists, row)


def _github_facts(git: Git, read: Read, repo: Optional[str]) -> tuple[dict[str, Fact], dict[str, str]]:
    """GitHub の事実（数と期間）と、ひな型の今のファイル（パス → blob の id）。"""
    found = _repository(git, read, repo)
    counted = {name: _fact_or_why(partial(measure, False)) for name, measure in found.lists.items()}
    return {**found.known, **counted}, _template_files(read, found.row)


def _presence_facts(found: _Repository, premises: Iterable[Collection[str]]) -> dict[str, Fact]:
    """GitHub の事実の有無。組 `premises` のどれか 1 つに跡があれば、その組の残りの一覧を読まない。"""
    facts = dict(found.known)
    for names in premises:
        known = any(facts[name].value for name in names if name in facts)
        for name in () if known else [name for name in names if name in found.lists]:
            fact = _fact_or_why(partial(found.lists[name], True))
            facts[name] = Fact(True) if fact.value else fact  # 途中まで読んだ数を、全体の数として返さない
            if fact.value:
                break
    return facts


def _fact_or_why(measure: Callable[[], Fact]) -> Fact:
    """1 つの事実。読めなければ理由を持つ事実（ほかの事実は続けて読む）。"""
    try:
        return measure()
    except GhUnavailable as exc:
        return Fact(why=str(exc))


def _as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GhUnavailable("GitHub の応答の形が違う")
    return value


def _need(row: Mapping[str, Any], key: str) -> Any:
    if key not in row or row[key] is None:
        raise GhUnavailable(f"GitHub の応答に {key} が無い")
    return row[key]


def _response_rows(got: Any) -> list[Any]:
    """一覧の応答の行。環境の一覧のように、1 つの配列と件数を持つ object で返るものもある。"""
    found = got if isinstance(got, list) else next((v for v in _as_object(got).values() if isinstance(v, list)), None)
    if found is None:
        raise GhUnavailable("GitHub の応答の形が違う")
    return found


def _paged(read: Read, path: str, enough: Optional[Enough] = None) -> tuple[list[dict[str, Any]], bool]:
    """一覧の行と、ページの上限か `enough` で途中までになったか。"""
    rows: list[dict[str, Any]] = []
    for page in range(1, phase_rules()["github"]["max_pages"] + 1):
        got = _response_rows(read(f"{path}{'&' if '?' in path else '?'}per_page={_PER_PAGE}&page={page}"))
        rows += [_as_object(row) for row in got]
        if len(got) < _PER_PAGE:
            return rows, False
        if enough is not None and enough(rows):
            break
    return rows, True


def _trace_rows(read: Read, path: str, once: bool) -> tuple[list[dict[str, Any]], bool]:
    """行の 1 つ 1 つが跡になる一覧。返すものは `_paged` と同じ。"""
    return _paged(read, path, bool if once else None)


def _dated(value: Any, more: bool, times: Iterable[str]) -> Fact:
    known = sorted(times)
    return Fact(value, first=known[0] if known else None, last=known[-1] if known else None, more=more)


def _with_period(rows: list[dict[str, Any]], more: bool, key: str = "created_at") -> Fact:
    """記録の数と期間。`key` の時刻が無い行（公開前のリリースなど）は `created_at` を使う。"""
    return _dated(len(rows), more, (str(row[key] if key in row and row[key] else _need(row, "created_at")) for row in rows))


def _tags(git: Git, rows: list[dict[str, Any]], more: bool) -> Fact:
    """タグの数。タグの応答は時刻を持たないので、手元にあるコミットの時刻を期間にする。"""
    shas = [str(_need(_as_object(_need(row, "commit")), "sha")) for row in rows]
    try:
        here = set(shas) - git.missing_objects(shas)
        times = [time for time, _ in _signed(git, "--no-walk", *here)] if here else []
    except GitError:  # 時刻が分からなくても、タグがあることは変わらない
        times = []
    return _dated(len(rows), more, times)


def _packages(read: Read, owner: str, repo: str, once: bool) -> Fact:
    """このリポジトリに結び付いた GitHub Packages。一覧の権限が無いだけなら、足りない権限の名前を持つ読めなかった事実。"""

    def ours(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [row for row in rows if _belongs(row, repo)]

    found: list[dict[str, Any]] = []
    for kind in phase_rules()["github"]["package_types"]:
        try:
            rows, more = _paged(read, f"{owner}/packages?package_type={kind}", ours if once else None)
        except GhUnavailable as exc:
            if _NO_PACKAGES_SCOPE.search(exc.said):
                return Fact(why=f"{PACKAGES_SCOPE} の権限が無い", scope=PACKAGES_SCOPE)
            raise
        found += ours(rows)
        if once and found:
            break
        if more:
            raise GhUnavailable(f"{owner} のパッケージ（{kind}）が多く、一覧の全部を読めない")
    times = (str(row[key]) for row in found for key in ("created_at", "updated_at") if key in row)
    return _dated(len(found), False, times)


def _belongs(package: Mapping[str, Any], repo: str) -> bool:
    """パッケージの中の、リポジトリを表す項目（`full_name` を持つ object）が `repo` か。"""
    return any("full_name" in part and part["full_name"] == repo for part in package.values() if isinstance(part, dict))


def _outside_users(read: Read, at: str, once: bool) -> Fact:
    """Issue か PR を書いた人のうち、書き込みの権限を持たず、bot でもない人の数。"""
    writing, cut = _paged(read, f"{at}/collaborators?permission=push")
    if cut:
        raise GhUnavailable("書き込みの権限を持つ人が多く、一覧の全部を読めない")
    writers = {str(_need(row, "login")) for row in writing}

    def outsiders(rows: list[dict[str, Any]]) -> set[str]:
        users = [_as_object(row["user"]) for row in rows if "user" in row and row["user"]]
        return {str(_need(user, "login")) for user in users if _need(user, "type") != "Bot"} - writers

    rows, more = _paged(read, f"{at}/issues?state=all", outsiders if once else None)
    return Fact(len(outsiders(rows)), more=more)


def _template_files(read: Read, row: Mapping[str, Any]) -> dict[str, str]:
    """ひな型の今のファイル。ひな型から作っていないか、ひな型を読めなければ空（どのファイルも数える）。"""
    if "template_repository" not in row or not row["template_repository"]:
        return {}
    try:
        path = f"repos/{_need(_as_object(row['template_repository']), 'full_name')}/git/trees/HEAD?recursive=1"
        entries = [_as_object(entry) for entry in _need(_as_object(read(path)), "tree")]
        return {str(_need(e, "path")): str(_need(e, "sha")) for e in entries if _need(e, "type") == "blob"}
    except GhUnavailable:  # ひな型を読めなければ、ひな型から来たファイルも数える
        return {}
