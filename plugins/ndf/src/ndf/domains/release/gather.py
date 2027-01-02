"""承認資料と版上げの材料を、git と GitHub から集める。

- 範囲の起点と終点はリリース方式で決まる（`since_decide`）。`trunk` の `release_pr` と `release_branch` では、バージョンの単位ごとの
  前のリリースの起点（タグ・今のバージョンが保存先に入ったコミット・本番ブランチの最初のコミット）から集める（#3615 の決定 6）
- バージョンの読み書きは保存先のアダプター（`version_store`）のインタフェースだけを呼び、保存先の種類で分岐しない（I2）
- リモート名は引数で受け、名前を書かない（I8）
- 含む PR の題と CI の結論は、GraphQL のエイリアスで 1 回のクエリにまとめて読む（PR ごとに 1 回ずつ呼ばない）。
  CI の結論は各 PR の最後のコミットの `statusCheckRollup` で、手元の検査の状態やレーンの記録を読まない（#2655）
- 出し済みのバージョンは、本番ブランチの HEAD の保存先のバージョンと、リモートのタグのバージョンから読む（ベースブランチの
  バージョンをそのまま出すバージョンにしない。#2554）
- 含む PR は本文も読み、PR ごとにその PR のコミット（スプリント経由ならスプリントブランチの側のコミット）と第 1 親の差分の
  ファイルを読む。`trunk`・`release_branch` で根でないディレクトリの単位があれば、単位の外の PR を集める範囲の起点を、直前の
  リリースを組み立てたときの範囲の終点（直前の終点）から決める（`outside_span`。#4882）
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters import git as git_mod
from ndf.adapters.github import GitHub, text_of
from ndf.adapters.github_pulls import merge_commit_of
from ndf.domains.release import changes_decide, checks_decide, included_decide, materials_decide, names_decide, since_decide, version_decide
from ndf.domains.release import record, record_decide
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.ndf_settings import NdfSettings
from ndf.domains.release.since_decide import SpanKind

# 含む PR から読む項目（題と本文とマージのコミットと、最後のコミットのチェックの結論）
PULL_SELECTION = (
    "number title body mergeCommit { oid } commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { pageInfo { hasNextPage } nodes {"
    " __typename ... on CheckRun { name status conclusion startedAt } ... on StatusContext { context state } } } } } } }"
    " files(first: 100) { pageInfo { hasNextPage } nodes { path } }"
)
# `contexts` の 1 ページで読み切れなかった PR に足すチェックの名前（結論は空で、終わっていないと数える）
UNREAD_CHECKS = "100 件を超えて読めていないチェック"
# first-parent の各コミットを読む形（SHA・親・件名を NUL で区切る）
_LOG_FORMAT = "--format=%H%x00%P%x00%s"
# マージの内側（`<第 1 親>..<第 2 親>`）ごとに読んだ first-parent の行（`included_commits` の `inner`）
Inner = dict[str, list[list[str]]]


class OutsideSpan(NamedTuple):
    """単位の外の PR を集める範囲の起点（`start`）と、除く番号（直前のリリースの含む PR。`excluded`）。"""

    start: str
    excluded: frozenset[int]


class BumpLookup(NamedTuple):
    """直前の版上げの PR を引く設定: 名前の書式・リモート・本番ブランチの名前と、設定の `branch_strategy.merge`、
    組み立てで共有するリモートのタグ（`RemoteTags`。`ls-remote` を読み直さない）。"""

    formats: names_decide.NameFormats
    remote: str
    production: str
    merge: Mapping[str, Any]
    published: RemoteTags


class Scope(NamedTuple):
    """バージョンアップの計画を読む範囲: 保存先と単位と、単位ごとの範囲の起点（`since_by_unit`）と終点（`until`）と、
    日付と時刻の形の設定での版上げの起点のコミットの時刻（`committed`。`bump_time` の値）。"""

    repo_git: git_mod.Git
    store: store_mod.VersionStore
    units: Sequence[store_mod.Unit]
    since_by_unit: Mapping[str, str]
    until: str
    committed: Optional[str] = None


def fetch(repo_git: git_mod.Git, remote: str, name: str) -> None:
    """リモートのブランチを `refs/remotes/<remote>/<name>` へ取得する。取得できなければ `GitError`。"""
    repo_git.fetch_branch_or_raise(remote, name)


class RemoteTags:
    """リモート `remote` にあるタグの名前。初めて要るときに `ls-remote` で 1 回だけ読む（前のリリースの起点と出し済みのバージョンで共有）。"""

    def __init__(self, repo_git: git_mod.Git, remote: str) -> None:
        self._repo_git, self._remote = repo_git, remote
        self._names: Optional[frozenset[str]] = None

    def names(self) -> frozenset[str]:
        if self._names is None:
            refs = self._repo_git.run("ls-remote", "--tags", "--refs", "--", self._remote).splitlines()
            self._names = frozenset(line.partition("\t")[2].removeprefix("refs/tags/") for line in refs)
        return self._names


TAGS_REFSPEC = "refs/tags/*:refs/tags/*"


def fetch_tags(repo_git: git_mod.Git, remote: str) -> None:
    """リモートのタグだけを手元へ取得する（強制しない。手元の同じ名前の別のタグとぶつかれば `GitError`）。

    ブランチの追跡参照は更新しない。手元に残った古い追跡参照（`refs/remotes/<remote>/docs/x`）とリモートの
    ブランチ（`docs`）の名前がぶつかっても、タグの取得は落ちない（#6141）。
    """
    done = repo_git.attempt("fetch", "--quiet", "--", remote, TAGS_REFSPEC)
    if done.returncode != 0:
        raise git_mod.GitError(f"{remote} のタグを取得できない（手元の同じ名前のタグを消すか合わせる）: {done.stderr.strip()}")


def _context(node: dict) -> tuple[str, str, str]:
    """チェックの 1 件を (名前, 結論, 始まった時刻) にする。check run が終わっていなければ結論は空。commit status の時刻は空。

    commit status の状態（`success`・`failure`・`error`・`pending`・`expected`）は、小文字にすればそのまま
    事実の表 `ci-outcomes` の結論の id として読める（待ちの状態も表が `pending` に区分する）。
    """
    if node["__typename"] == "CheckRun":
        done = text_of(node["status"]).lower() == "completed"
        return text_of(node["name"]), text_of(node["conclusion"]).lower() if done else "", text_of(node.get("startedAt"))
    return text_of(node["context"]), text_of(node["state"]).lower(), ""


def _contexts(raw: dict) -> list[tuple[str, str]]:
    """最後のコミットのチェックを (名前, 結論) にする。同じ名前のチェックは最後に始まったものだけを残す。
    続きのページがあれば `UNREAD_CHECKS` を足す（読めていないチェックがある PR を、通ったと数えない）。"""
    commits = raw["commits"]["nodes"] if isinstance(raw.get("commits"), dict) else []
    rollup = commits[-1]["commit"]["statusCheckRollup"] if commits else None
    if not isinstance(rollup, dict):
        return []
    page = rollup["contexts"]
    got = checks_decide.latest_per_name(_context(n) for n in page["nodes"] if isinstance(n, dict) and "__typename" in n)
    if "pageInfo" in page and page["pageInfo"]["hasNextPage"]:
        got.append((UNREAD_CHECKS, ""))
    return got


def _pull_paths(raw: Mapping[str, Any]) -> Optional[tuple[str, ...]]:
    """PR の変えたファイルのパス。項目が無いか、1 ページで読み切れなければ None。"""
    found = raw.get("files")
    if not found or found["pageInfo"]["hasNextPage"]:
        return None
    return tuple(f["path"] for f in found["nodes"])


def pull_facts(hub: GitHub, numbers: Sequence[int]) -> list[materials_decide.PullFact]:
    """含む PR の題・本文・変えたファイルと CI の件数（`github.graphql-batch-checks` 件ごとに 1 回のクエリ）。

    PR でない番号（GraphQL の node が null。squash の件名の `(#N)` が課題を指すものなど）は落とし、失敗にしない。読み取りの失敗は
    `GitHubError` のまま送出する（本文を読めないまま箇条を落とした版上げの PR を作らない。I2）。"""
    if not numbers:
        return []
    got: dict[int, Any] = hub.nodes(numbers, "pullRequest", PULL_SELECTION, batch="github.graphql-batch-checks")
    return [
        materials_decide.PullFact(
            n,
            text_of(raw["title"]),
            checks_decide.tally(_contexts(raw)),
            text_of(raw.get("body")),
            _pull_paths(raw),
            text_of(merge_commit_of(raw)),
        )
        for n, raw in sorted(got.items())
        if raw
    ]


def subjects(repo_git: git_mod.Git, rev: str, *options: str) -> list[str]:
    """`rev`（ref か範囲）のコミットの件名（新しい順）。`options` は件数などの `git log` の option。"""
    return repo_git.log_of(rev, *options, "--format=%s").splitlines()


def _first_parent_rows(repo_git: git_mod.Git, rev: str) -> list[list[str]]:
    """範囲 `rev` の first-parent の各コミットの (SHA, 親, 件名)。"""
    split = (line.split("\0") for line in repo_git.log_of(rev, "--first-parent", _LOG_FORMAT).splitlines() if line)
    return [r for r in split if len(r) == 3]


def included_commits(
    repo_git: git_mod.Git,
    since: str,
    until: str,
    production: str,
    formats: names_decide.NameFormats,
    inner: Optional[Inner] = None,
) -> dict[int, str]:
    """範囲の含む PR の番号から、件名にその番号を読んだコミットの SHA への対応。

    範囲の first-parent の件名の PR と、リリースの単位のマージ（第 1 親..第 2 親）の中の PR を数える（本番ブランチから戻す PR と
    リリースブランチからのマージを除く。#3615 の決定 8）。版上げの PR かまとめの PR を本番ブランチへ入れたマージ（#5119）は、
    それ自体の番号を数えず、中のスプリントの PR の番号を数える（スプリントの PR を 1 本ずつ入れたときと同じ番号の集合）。
    スプリント経由の PR は、スプリントブランチの側の自分のコミットを指す。`inner` を渡すと、マージの内側（第 1 親..第 2 親）の読みを
    親の組ごとに覚え、起点の違う範囲で同じマージに当たっても `git log` を実行し直さない（PR 5197 の r1-19）。"""
    seen = inner if inner is not None else {}
    rows = _first_parent_rows(repo_git, f"{since}..{until}")
    for _sha, parents, subject in list(rows):
        pair = parents.split()
        if len(pair) == 2 and (
            included_decide.is_unit_merge(subject, formats.is_release_branch)
            or included_decide.is_assembled_merge(subject, formats.is_assembled_branch)
        ):
            span = f"{pair[0]}..{pair[1]}"
            if span not in seen:
                seen[span] = _first_parent_rows(repo_git, span)
            rows += seen[span]
    out: dict[int, str] = {}
    for sha, _parents, subject in rows:
        number = included_decide.number_of(subject, (production,), formats.is_assembled_branch)
        if number is not None and number not in out:
            out[number] = sha
    return out


def included(repo_git: git_mod.Git, since: str, until: str, production: str, formats: names_decide.NameFormats) -> list[int]:
    """範囲の含む PR の番号（小さい順。`included_commits` のキー）。"""
    return sorted(included_commits(repo_git, since, until, production, formats))


def _files_of(repo_git: git_mod.Git, sha: str) -> frozenset[str]:
    """コミット `sha` と第 1 親の差分のファイル。第 1 親が無ければそのコミットの全体。"""
    if repo_git.commit_or_none(f"{sha}^1") is not None:
        return frozenset(repo_git.changed_files(f"{sha}^1", sha))
    listed = repo_git.run("show", "--format=", "--name-only", "-z", sha)  # 根のコミットは親の無い差分を出す
    return frozenset(p for p in listed.split("\0") if p)


def changed_by_pull(repo_git: git_mod.Git, commits: Mapping[int, str]) -> dict[int, frozenset[str]]:
    """PR ごとに、そのコミット（`included_commits` の値）と第 1 親の差分のファイル（単位のマージ全体の差分では振り分けない）。"""
    return {number: _files_of(repo_git, sha) for number, sha in commits.items()}


def _named(found: Sequence[tuple[str, str]], units: Sequence[store_mod.Unit]) -> list[tuple[str, str]]:
    """タグから読んだ (単位, バージョン)。書式が単位を持たないタグ（単位が空文字）は、範囲の単位ごとの組にする。"""
    out: set[tuple[str, str]] = set()
    for unit, version in found:
        out |= {(u.name, version) for u in units} if unit == "" else {(unit, version)}
    return sorted(out)


def _newest_release(
    repo_git: git_mod.Git, formats: names_decide.NameFormats, units: Sequence[store_mod.Unit], production_ref: str, published: RemoteTags
) -> Optional[tuple[str, list[tuple[str, str]]]]:
    """本番ブランチの first-parent の履歴で最も新しいリモートの正式タグのコミットと、そのコミットのタグの (単位, バージョン)。
    どの単位のタグも数え、消したプラグインのタグも含む。タグは取得済みであること。無ければ None。"""
    read = {t: formats.unit_of_tag(t) for t in store_mod.tags_at(repo_git, production_ref) if t in published.names()}
    formal = {t: got for t, got in read.items() if got is not None and not version_decide.is_dev(got[1])}
    if not formal:
        return None
    names = sorted(formal)
    by_sha: dict[str, list[tuple[str, str]]] = {}
    for name, sha in zip(names, repo_git.commits_of(*(f"refs/tags/{n}" for n in names)), strict=True):
        by_sha.setdefault(sha, []).append(formal[name])
    for sha in repo_git.run("rev-list", "--first-parent", git_mod.END_OF_OPTIONS, production_ref).split():
        if sha in by_sha:
            return sha, _named(by_sha[sha], units)
    return None


def _assembled(commits: Sequence[Mapping[str, Any]], head: str) -> Optional[tuple[str, list[int]]]:
    """版上げの PR のコミットを古い順に見て、最初に含む PR の行（`Ndf-Included-Pulls`）を持つ組み立てのコミットの第 1 親
    （直前の終点）と、その行の番号。無ければ None。"""
    for commit in reversed(record_decide.first_parent_commits(commits, head)):
        numbers = record_decide.included_from_message(text_of(commit["commit"]["message"]))
        if numbers is not None and commit["parents"]:
            return text_of(commit["parents"][0]["sha"]), numbers
    return None


def reachable_end(repo_git: git_mod.Git, remote: str, number: int, sha: str) -> str:
    """コミット `sha` を手元に置く。無ければ版上げの PR の head（`refs/pull/<番号>/head`。ブランチを消した後も読める）を取得する。"""
    if repo_git.commit_or_none(sha) is not None:
        return sha
    done = repo_git.fetch(remote, f"refs/pull/{number}/head")
    if done.returncode != 0 or repo_git.commit_or_none(sha) is None:
        raise git_mod.GitError(f"直前の終点 {sha} が手元にも {remote} の refs/pull/{number}/head にも無い（{done.stderr.strip()}）")
    return sha


def outside_span(scope: Scope, hub: GitHub, kind: SpanKind, lookup: BumpLookup, representative_since: str) -> OutsideSpan:
    """単位の外の PR を集める範囲の起点と除く番号（設計書の「直前の終点」の表）。

    当たるのは `kind` が `TRUNK`・`UNITS` で、ディレクトリが根でない単位があるときだけで、当たらなければ API を呼ばずに代表の
    単位の範囲の起点 `representative_since` を返す（版数を持つ `merge_base_branch` を含む）。当たるときは次の順に決める。

    1. 本番ブランチの first-parent で最も新しいリモートの正式タグ（`_newest_release`）。無ければ `representative_since`
    2. そのタグのコミットで本番へ入った版上げの PR（`record.bump_pull`。探す途中で読んだ PR のコミットは読み直さない）と、その組み立てのコミット（`_assembled`）。
       どちらかが無ければ（手で上げたタグ）タグのコミットから集め、除く番号は空
    3. 組み立てのコミットの第 1 親（直前の終点。`reachable_end` で手元に置く）と範囲の終点の merge-base から集め、直前の含む PR の番号を除く

    API・git の失敗と `record.ManyBumpPulls` はそのまま送出する（I2）。"""
    kept = OutsideSpan(representative_since, frozenset())
    if kind not in (SpanKind.TRUNK, SpanKind.UNITS) or all(u.dir == "" for u in scope.units):
        return kept
    production_ref = f"{lookup.remote}/{lookup.production}"
    tagged = _newest_release(scope.repo_git, lookup.formats, scope.units, production_ref, lookup.published)
    if tagged is None:
        return kept
    sha, released = tagged
    bump = record.bump_pull(hub, lookup.formats, sha, lookup.production, released, lookup.merge)
    built = _assembled(bump.release_commits(hub), bump.pull.head_sha) if bump is not None else None
    if bump is None or built is None:
        return OutsideSpan(sha, frozenset())
    end = reachable_end(scope.repo_git, lookup.remote, bump.pull.number, built[0])
    return OutsideSpan(scope.repo_git.merge_base(end, scope.until), frozenset(built[1]))


def introduced(repo_git: git_mod.Git, store: store_mod.VersionStore, unit: store_mod.Unit, production_ref: str) -> Optional[str]:
    """本番ブランチの first-parent の履歴で、今のバージョンが保存先に入ったコミット（タグの無いリリースの起点）。保存先がファイルを
    持たない・今のバージョンが無い・履歴が読めない（浅い取得）なら None。

    たどるのはその単位のバージョンを読むパス（`version_paths`）を変えた first-parent のコミットだけである。側枝の版上げの
    コミットを起点にすると、その前に本番へ入れた変更を次のリリースに数え直すため、本番へ入れたマージのコミットを起点にする。"""
    paths = sorted(store.version_paths(unit))
    current = store.read(repo_git, production_ref, unit) if paths else None
    if current is None:
        return None
    try:
        commits = repo_git.run("log", "--first-parent", "--format=%H", git_mod.END_OF_OPTIONS, production_ref, "--", *paths).split()
        last = None
        for sha in commits:
            if store.read(repo_git, sha, unit) != current:
                break
            last = sha
    except (git_mod.GitError, store_mod.StoreError):  # noqa: NDF401 外部コマンド: 浅い取得で git log が読めなければ次の候補（最初のコミット）へ進む
        return None
    return last


def root_commit(repo_git: git_mod.Git, production_ref: str) -> str:
    """本番ブランチの最初のコミット（根が複数あれば最も古いもの）。"""
    roots = repo_git.run("rev-list", "--max-parents=0", git_mod.END_OF_OPTIONS, production_ref).split()
    if not roots:
        raise git_mod.GitError(f"{production_ref} の最初のコミットが無い")
    return roots[-1]


def _published_tags(repo_git: git_mod.Git, production_ref: str, published: RemoteTags) -> list[str]:
    """本番ブランチから届くタグのうち、リモートにもある正式タグ（手元だけのタグを起点にすると、まだリリースしていない変更が範囲から消える）。"""
    return [t for t in store_mod.tags_at(repo_git, production_ref) if t in published.names()]


def _known_prev(
    repo_git: git_mod.Git, store: store_mod.VersionStore, formats: names_decide.NameFormats, unit: store_mod.Unit, ref: str, tags: list[str]
) -> Optional[str]:
    """ユニットの、タグ `tags` か今のバージョンが保存先に入ったコミットから分かる前のリリースの起点。どちらも無ければ None。`ref` は本番ブランチ。

    タグのバージョンが本番の今のバージョンと違えば（タグを作らずにバージョンを上げた）、今のバージョンが入ったコミットを先に使う。
    本番に入ったバージョンは出し済みであり（`shipped`）、古いタグから数えると出し済みの変更をもう一度数える。"""
    top = names_decide.highest_tag(formats, unit.name, tags)
    tagged = repo_git.rev_parse(top[0]) if top is not None else None
    if tagged is not None and top is not None and top[1] == store.read(repo_git, ref, unit):
        return tagged
    return since_decide.prev_release(introduced(repo_git, store, unit, ref), tagged)


def prev_releases(
    repo_git: git_mod.Git,
    store: store_mod.VersionStore,
    formats: names_decide.NameFormats,
    units: Sequence[store_mod.Unit],
    production_ref: str,
    published: RemoteTags,
) -> dict[str, str]:
    """単位ごとの前のリリースの起点（タグ・バージョンの変わり目・最初のコミットの順。#3615 の決定 6）。タグは取得済みであること。"""
    first = root_commit(repo_git, production_ref)
    tags = _published_tags(repo_git, production_ref, published)
    found = {unit.name: _known_prev(repo_git, store, formats, unit, production_ref, tags) for unit in units}
    return {name: first if prev is None else prev for name, prev in found.items()}


def prev_bump_merge(repo_git: git_mod.Git, formats: names_decide.NameFormats, ref: str) -> Optional[str]:
    """`ref` から first-parent でたどった、最も新しい版上げの PR のマージ（リリースブランチからのマージか、版上げの題の squash）。
    無ければ None（#6682）。"""
    for sha, _parents, subject in _first_parent_rows(repo_git, ref):
        branch = included_decide.merged_branch(subject)
        if (branch is not None and formats.is_release_branch(branch)) or included_decide.released_version(subject) is not None:
            return sha
    return None


def measured_prev(
    repo_git: git_mod.Git,
    store: store_mod.VersionStore,
    formats: names_decide.NameFormats,
    unit: store_mod.Unit,
    production_ref: str,
    published: RemoteTags,
) -> Optional[str]:
    """負債を比べる前のバージョン（タグ・今のバージョンが入ったコミット・版上げの PR のマージの順）。どれも無ければ None で、
    最初のコミットには落ちない（タグを打たない日付のバージョンで、リポジトリの全体を 1 つのバージョンの増えと数えない。#6682）。"""
    found = _known_prev(repo_git, store, formats, unit, production_ref, _published_tags(repo_git, production_ref, published))
    return found if found is not None else prev_bump_merge(repo_git, formats, production_ref)


def shipped(
    repo_git: git_mod.Git,
    published: RemoteTags,
    store: store_mod.VersionStore,
    formats: names_decide.NameFormats,
    units: Sequence[store_mod.Unit],
    production_ref: str,
) -> dict[str, str]:
    """単位ごとの出し済みのバージョン（本番ブランチの保存先のバージョンとリモートのタグのバージョンのうち基底が最も大きいもの。
    無い単位は入れない）。タグはリモートから 1 回で読む（手元に取得したタグに限らない）。"""
    tags = sorted(published.names())
    out = {}
    for unit in units:
        tagged = [v for v in (formats.version_of_tag(unit.name, t) for t in tags) if v is not None]
        at_production = store.read(repo_git, production_ref, unit)
        top = version_decide.highest([*([at_production] if at_production else []), *tagged])
        if top is not None:
            out[unit.name] = top
    return out


def changes(
    paths_by_since: Mapping[str, Sequence[str]], since_by_unit: Mapping[str, str], units: Sequence[store_mod.Unit], decl: NdfSettings
) -> list[changes_decide.Change]:
    """単位ごとに、その単位の範囲の起点から終点までの変化。`paths_by_since` は起点ごとに 1 回だけ読んだ変わったファイル。"""
    paths_by_unit = {u.name: list(paths_by_since[since_by_unit[u.name]]) for u in units}
    return changes_decide.changes(paths_by_unit, {u.name: u.dir for u in units}, decl.undistributed)


def committed_at(repo_git: git_mod.Git, commit: str) -> str:
    """コミットの時刻（ISO 8601）。"""
    return repo_git.run("show", "-s", "--format=%cI", commit).strip()


def bump_time(repo_git: git_mod.Git, version_form: str, tip: str) -> Optional[str]:
    """`version_decide.next_version` へ渡す、版上げの起点のコミット `tip`（版上げの元になるブランチの先頭）の時刻。
    バージョンの形 `version_form` が日付と時刻でなければ None。作業場所で PR やスプリントを集めた先頭は、組むたびに時刻が
    変わるので渡さない（#7099）。"""
    return committed_at(repo_git, tip) if version_form == version_decide.DATETIME else None


def plan_bumps(
    scope: Scope, change_list: Sequence[changes_decide.Change], decl: NdfSettings, level: str, channel: str
) -> list[version_decide.Planned]:
    """バージョンを上げる単位と次のバージョンと範囲の起点（単位の順）。範囲の終点の保存先にバージョンが無い単位は `INITIAL` から上げる。"""
    wanted = {c.plugin for c in change_list if changes_decide.needs_bump(c, decl.bump_undistributed)}
    out = []
    for unit in scope.units:
        if unit.name in wanted:
            current = scope.store.read(scope.repo_git, scope.until, unit) or store_mod.INITIAL
            since = scope.repo_git.rev_parse(scope.since_by_unit[unit.name])
            following = version_decide.next_version(current, level, channel, scope.committed)
            out.append(version_decide.Planned(unit.name, current, following, since))
    return out


def clear_shipped(
    planned: Sequence[version_decide.Planned], released: Mapping[str, str], level: str, channel: str
) -> list[version_decide.Planned]:
    """次のバージョンを、出し済みのバージョン `released`（単位の名前 → バージョン）より大きくなるよう繰り上げる（#2554）。"""
    return [p._replace(next=version_decide.clear_of(p.next, released.get(p.plugin), level, channel)) for p in planned]
