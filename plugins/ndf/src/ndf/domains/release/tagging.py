"""本番ブランチへ入ったコミットのバージョンで、タグと GitHub Release のうち足りないものを作る（workflow が本番ブランチへのマージの後に打つ）。

- 設定のリリースの形を確かめる（扱わない形は止まる。I1）。タグの書式（設定の `release.tag`）が `null` なら何も作らない。
  公開するか・タグの書式・GitHub Release の有無・保存先とユニットは、各コミットをそのコミットの設定で決める
- 出したバージョンは保存先のアダプターから求める。ファイルを持つ保存先（種類が `plugin`・`json`・`pubspec`）は、そのコミットと第 1 親で
  バージョンが変わった単位（第 1 親との差分でバージョンを持つパスが変わった単位だけを読む）。ファイルを持たない保存先（`tag`）は、
  そのコミットをマージのコミットとして本番ブランチへ入ったマージ済みの PR か、`strict` の squash で閉じて入れた PR（正規の squash。
  `record.landed_squash` と共有）の head の名前をリリースブランチの書式で読む。`merge.commit` が `rebase` なら、積み直した
  途中のコミット（本番へマージ済みの PR があり、マージのコミットだけが違う）では出さず、PR の最後のコミットで出す。
  接尾辞の付いたバージョン（開発版）は出さない
- 1 回の push で本番へ入ったコミット（`since` から first-parent で古い順）を 1 回の起動で順に公開する。出すバージョンがある
  コミットだけ、そのコミットの中身（保存先）を読む。作業場所の HEAD と違うコミットは一時の作業場所へ取り出して読み、
  抜けるときに外す。単位のバージョンを持つ定義どうしがそろわなければ（Claude Code と Codex の定義の食い違い）タグを作らず止まる
- タグ（設定の書式の名前）が無ければ、そのコミットを指す参照として作る。あれば、コミットまでたどった指す先を比べ、同じなら作らず、
  別のコミットなら動かさずに `TagMoved` で止まる（I7。#3615 の決定 12）
- GitHub Release は設定の `release.github_release` が真のときだけ作る（偽なら PR を読まない）。既にある Release は変えない。
  今の Latest が同じ単位のより新しいバージョンなら Latest にしない
- Release の本文は、そのコミットで本番へ入った版上げの PR の本文の、その単位の変更点のブロックから作る（`_release_notes`。
  #4882）。PR のコミットに単位の `Ndf-Notes` の行が無い（手でバージョンを上げた PR）か、版上げに見えないコミットで PR が
  無ければ `<単位の名前> v<バージョン>` の 1 行
- 版上げに見えるコミット（`looks_like_bump`）で PR が見つからなければ `github.commit-pulls-retry` の回数だけ読み直す。
  見つからない・GitHub を読めない・ブロックがコミットの値と違う・伏せる値があるときは、そのコミットのタグも Release も
  作らずに `PublishStopped` で止まる。それより前のコミットで作ったものは残り、打ち直すと残りを作る
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

from ndf.adapters import git as git_mod
from ndf.adapters import github_queue
from ndf.adapters import publish as publish_mod
from ndf.adapters.github import GitHub, GitHubError, text_of
from ndf.contracts import limits
from ndf import identity
from ndf.core import branch_strategy, production_merge
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import forms_decide, gather, included_decide, names_decide, notes_decide, record, version_decide
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod

# GET で対象が無いときの状態
NOT_FOUND = HTTPStatus.NOT_FOUND
# 結果の語と種類の語（`Made.result`・`Made.kind`）
CREATED, EXISTS = "created", "exists"
TAG, RELEASE = "tag", "release"
# 注釈付きタグの ref の `object.type`
ANNOTATED = "tag"
# 作業場所の HEAD と違うコミットを取り出す一時の作業場所の接頭辞
SCRATCH_PREFIX = "ndf-release-publish-"
# 版上げの PR を見つけられないときの読み直しの方針
RETRY = "github.commit-pulls-retry"
# 版上げの PR の題の、単位とバージョンより前（squash と rebase の版上げのコミットの件名の先頭）
RELEASE_PREFIX = included_decide.RELEASE_TITLE.partition("{")[0]
T = TypeVar("T")


class TagMoved(Exception):
    """同じ名前のタグが、出したコミットと別のコミットを指している（動かさない）。"""


class PublishStopped(Exception):
    """公開がコミット `revision` で止まった（そのコミットのタグも Release も作っていない）。

    `kind` は停止の種類（`github`・`precondition`）、`hits` は伏せ字の検査に当たった所の (単位, 行番号, 種類) で、値は持たない。
    `made` は止まる前に作ったか確かめた結果（`publish` が入れる）。"""

    def __init__(self, kind: str, revision: str, reason: str, hits: Sequence[tuple[str, int, str]] = ()) -> None:
        self.kind = kind
        self.revision = revision
        self.hits = tuple(hits)
        self.made: list[Made] = []
        super().__init__(reason)


class Made(NamedTuple):
    """1 件の結果（`kind` は `tag`・`release`、`result` は `created`・`exists`）。"""

    kind: str
    name: str
    result: str

    def item(self) -> dict:
        return {"kind": self.kind, "name": self.name, "result": self.result}


def _get(hub: GitHub, path: str) -> Optional[Any]:
    """GET の結果。404 なら None。"""
    try:
        return hub.rest("GET", path)
    except GitHubError as exc:
        if exc.status != NOT_FOUND:
            raise
        return None


def _target_commit(hub: GitHub, ref: Any) -> str:
    """タグの ref が指すコミット（注釈付きタグはタグオブジェクトをたどる）。"""
    obj = ref["object"] if isinstance(ref, dict) and isinstance(ref.get("object"), dict) else {}
    sha = text_of(obj.get("sha"))
    if obj.get("type") == ANNOTATED:
        tag_obj = hub.rest("GET", f"/repos/{hub.repo}/git/tags/{sha}")
        sha = text_of(tag_obj["object"]["sha"]) if isinstance(tag_obj, dict) else sha
    return sha


def _tag(hub: GitHub, tag: str, revision: str) -> Made:
    found = _get(hub, f"/repos/{hub.repo}/git/ref/tags/{tag}")
    if found is None:
        hub.rest("POST", f"/repos/{hub.repo}/git/refs", {"ref": f"refs/tags/{tag}", "sha": revision})
        return Made(TAG, tag, CREATED)
    pointed = _target_commit(hub, found)
    if pointed != revision:
        raise TagMoved(
            f"タグ {tag} は {pointed} を指していて、出したコミット {revision} と違う（タグを動かさない。人が直してから打ち直す）"
        )
    return Made(TAG, tag, EXISTS)


def _makes_latest(hub: GitHub, formats: Sequence[names_decide.NameFormats], unit: str, version: str) -> str:
    """GitHub Release の `make_latest` の値。今の Latest が同じ単位のより新しいバージョンなら `"false"`（古いバージョンを後から公開・
    実行し直しても Latest を逆戻りさせない）。Latest が無い・別のユニットのタグ・より古いバージョンなら `"true"`。

    Latest のタグは `formats`（公開するコミットの書式と、作業場所の HEAD の今の書式）の順に読み、最初に読めた版数で比べる。
    公開するコミットの書式だけで読むと、タグの書式を変えた後に古いバージョンを公開し直したとき、新しい書式の Latest を同じユニットと
    識別できずに Latest を古いバージョンへ戻す（PR 5197 の r3-6）。どの書式でも読めなければ、タグが指すコミットの設定の書式で読む
    （`_tagged_version`）。失敗した古い実行を再実行すると、HEAD も古い書式のままで、新しい書式の Latest を読めないため（PR 5197 の
    r4-3）。人が編集できる Release の名前は根拠にしない（PR 5197 の r5-6）。"""
    latest = _get(hub, f"/repos/{hub.repo}/releases/latest")
    name = text_of(latest.get("tag_name")) if isinstance(latest, dict) else ""
    found = [f.version_of_tag(unit, name) for f in formats] if name else []
    current = next((v for v in found if v is not None), None) or (_tagged_version(hub, unit, name) if name else None)
    if current is not None and version_decide.parse(current) > version_decide.parse(version):
        return "false"
    return "true"


def _tagged_version(hub: GitHub, unit: str, tag: str) -> Optional[str]:
    """タグ `tag` が指すコミットの `.ndf/project.json` の `release.tag` の書式で、`tag` を読んだ `unit` のバージョン（Release の名前の
    元になる SSOT はタグとそのコミットの設定である。PR 5197 の r5-6）。設定のファイルか書式が無い・書式に合わなければ None。

    既知の書式で読めないときだけ、GitHub の内容の API を 1 回打つ。"""
    text = github_queue.contents_text(hub, hub.repo, production_merge.PROJECT_FILE, f"refs/tags/{tag}")
    if text is None:
        return None
    project = json.loads(text)
    section = project.get(identity.BRANCH_STRATEGY_SECTION) if isinstance(project, dict) else None
    release = section.get("release") if isinstance(section, dict) else None
    if not isinstance(release, dict) or not isinstance(release.get("tag"), str):
        return None
    return names_decide.formats_of(release).version_of_tag(unit, tag)


def _release(
    hub: GitHub, formats: names_decide.NameFormats, unit: str, version: str, notes: str, current: names_decide.NameFormats
) -> Made:
    """`unit` の `version` の GitHub Release を作る（あれば作らない）。`current` は作業場所の HEAD の今のタグの書式（`_makes_latest`）。"""
    tag = formats.tag_of(unit, version)
    title = f"{unit} v{version}"
    if _get(hub, f"/repos/{hub.repo}/releases/tags/{tag}") is not None:
        return Made(RELEASE, tag, EXISTS)
    latest = _makes_latest(hub, (formats, current), unit, version)
    hub.rest("POST", f"/repos/{hub.repo}/releases", {"tag_name": tag, "name": title, "body": notes, "make_latest": latest})
    return Made(RELEASE, tag, CREATED)


def _released_by_branch(
    hub: GitHub, formats: names_decide.NameFormats, revision: str, production: str, rebased: bool
) -> Optional[list[str]]:
    """そのコミットで本番ブランチへ入ったマージ済みの PR（無ければ、そのコミットで `strict` の squash で閉じて入れた PR）の head の
    名前を、リリースブランチの書式で読んだバージョン（0 か 1 件）。そのコミットで本番へ入った PR が 1 つも無ければ None。

    コミットを含むだけの PR（別のブランチへマージした PR・前に入った PR）のバージョンでは作らない。`rebased`（`merge.commit`
    が `rebase`）で、本番へマージ済みの PR があってマージのコミットだけが違えば、積み直した途中のコミットなので空
    （PR の最後のコミットで出す）。"""
    rows = record.commit_pull_rows(hub, revision)
    merged = [row for row in rows if record.merged_at_commit(row, production, revision)]
    for row in merged:
        name = text_of(row["head"]["ref"]) if isinstance(row.get("head"), dict) else ""
        version = formats.branch_version(name)
        if version is not None:
            return [version]
    # マージで入ったコミットは squash の早送りでない（コミットを読み足さない）
    if merged or (rebased and any(record.merged_into(row, production) for row in rows)):
        return []
    landed = record.landed_squash(hub, production, revision)  # strict の squash は PR を閉じる（マージ済みにならない）
    if landed is None:
        return None
    version = formats.branch_version(landed.head_ref)
    return [version] if version is not None else []


def versions_changed(
    repo_git: git_mod.Git, store: store_mod.VersionStore, found: list[store_mod.Unit], before: str, after: str
) -> list[tuple[store_mod.Unit, str]]:
    """2 つのコミット（コミットかツリー）の間で版数が変わったユニットと新しい版数（ユニットの順）。版数の変化を判定する規則の唯一の保存先。

    `before`..`after` の差分を 1 回読み、バージョンを持つパス（`version_paths`）が変わったユニットだけを `read` で比べる（差分を読めなければ
    全ユニット）。新しい側で読めないユニットは変わったと数えず、古い側に定義の無いユニット（新しく足したもの）は新しい側の版数で返す。"""
    return _Reads(repo_git).changed_units(store, found, before, after, _paths_between(repo_git, before, after))


def _paths_between(repo_git: git_mod.Git, before: str, after: str) -> Optional[set[str]]:
    """`before`..`after` で変わったパス（読めなければ None）。改名を検出しない（`--no-renames`）ので、移したファイルは移動元の削除と
    移動先の追加の両方で返る。`diff.renames` の設定で結果が変わらない（PR 5197 の r2-1）。"""
    diff = repo_git.attempt("diff", "--name-only", "--no-renames", "-z", git_mod.END_OF_OPTIONS, before, after)
    return set(diff.stdout.split("\0")) - {""} if diff.returncode == 0 else None


# 保存先 `store` のコミット `rev` のユニット `unit` の版数を読む関数（`_Reads.read` か `store.read` を包んだもの）
_Read = Callable[[store_mod.VersionStore, str, store_mod.Unit], Optional[str]]


class _Reads:
    """版数の読み取りを、同じコミット・同じ版数のパス・同じ読み方なら 1 回にまとめる（PR 5197 の r3-9）。読み方は保存先の種類と
    JSON の位置で、プラグインは定義の名前と場所も含める（`PluginStore.read` がユニットごとに読む）。"""

    def __init__(self, repo_git: git_mod.Git) -> None:
        self.repo_git = repo_git
        self.got: dict[tuple[object, ...], Optional[str]] = {}

    def read(self, store: store_mod.VersionStore, rev: str, unit: store_mod.Unit) -> Optional[str]:
        own = unit if isinstance(store, store_mod.PluginStore) else None
        key = (rev, store.kind, getattr(store, "pointer", None), tuple(sorted(store.version_paths(unit))), own)
        if key not in self.got:
            self.got[key] = store.read(self.repo_git, rev, unit)
        return self.got[key]

    def versions(self, store: Optional[store_mod.VersionStore], rev: str) -> dict[str, Optional[str]]:
        """保存先 `store` で読んだ `rev` の版数（ユニットの名前 → 版数）。版数をファイルで持たない保存先（None）なら空。"""
        return {u.name: self.read(store, rev, u) for u in store.units_at(self.repo_git, rev)} if store is not None else {}

    def changed_units(
        self, store: store_mod.VersionStore, found: list[store_mod.Unit], before: str, after: str, changed: Optional[set[str]]
    ) -> list[tuple[store_mod.Unit, str]]:
        """`versions_changed` の本体（変わったパス `changed` を読み済みのとき）。読み取りは `read` で共有する。"""
        out = []
        for unit in found:
            if changed is not None and not changed & store.version_paths(unit):
                continue
            now = self.read(store, after, unit)
            if now is not None and now != self.read(store, before, unit):
                out.append((unit, now))
        return out


def _tags_of(strategy: Strategy) -> bool:
    """設定 `strategy` で公開がタグを作るか（タグの書式 `release.tag` が `null` でない）。形を確かめない（`makes_tags` と違い止まらない）。"""
    return names_decide.formats_of(strategy.section["release"]).tag is not None


# まとめの PR の確かめで、新しい側に版数が無いユニットの表示（版数のファイルか値を消した）
NO_VERSION = "版数が無い"


def _files_store(repo_git: git_mod.Git, repo_name: str, strategy: Strategy) -> Optional[store_mod.VersionStore]:
    """設定 `strategy` の保存先。版数をファイルで持たない保存先（`tag`・`none`）なら None。作業場所のファイルを読まない。"""
    if not store_mod.reads_files(strategy.version_store["kind"]):
        return None
    return store_mod.load(repo_git.cwd if repo_git.cwd is not None else Path("."), strategy, repo_name)


def bundle_drift(
    repo_git: git_mod.Git, repo_name: str, before: str, after: str, before_strategy: Optional[Strategy] = None
) -> list[tuple[store_mod.Unit, str]]:
    """まとめの PR（#5119）が、利用者に見える版数を `before` から `after`（コミットかツリー）で変えているか。変えたユニットと新しい版数
    （無くなったら `NO_VERSION`）をユニットの順に返す。組み立て・承認資料が共有する。`before_strategy` は呼び手が読み済みの
    `before` の設定（設定のファイルが変わっていなければ `after` の設定にも使い、読み直さない。PR 5197 の r2-12）。

    公開の `versions_changed` と違い、版数のファイルや値を消したユニットも変化として数える（公開はタグを作らないが、まとめの PR は版数を
    保つ PR なので、消すことも許さない）。両側の設定（`.ndf/`）とマーケットプレイスの登録が同じなら、差分の 1 回で版数のパスが
    変わったユニットだけを読む。どちらかが変わっていれば（差分を読めなければも）、両側をそれぞれの設定と登録で読んでユニットの名前ごとに
    比べる（設定か登録だけを切り替えて版数を変えたものを見落とさない。PR 5197 の r1-8）。登録から外したユニットは数えない。さらに、
    公開が両側を変更後の保存先で読んで出す候補（`versions_changed`）も数える（版数を別のファイルへ移し、移動先の値を元の版数へ
    上げたものは、両側の版数が同じでも公開がタグを作る。PR 5197 の r2-2）。この候補は公開と同じ条件で絞り、変更後の設定がタグを
    作らないときと接尾辞の付いた版数（開発版）は数えない（PR 5197 の r3-7）。同じコミット・版数のパス・読み方の読み取りは 1 回に
    まとめる（`_Reads`。PR 5197 の r3-9）。"""
    changed = _paths_between(repo_git, before, after)
    settled = _settings_kept(changed)
    now_strategy = before_strategy if settled and before_strategy is not None else branch_strategy.load_at_commit(repo_git, after)
    store = _files_store(repo_git, repo_name, now_strategy)
    registry = plugins_mod.MARKETPLACE.as_posix()
    if settled and changed is not None and registry not in changed:
        if store is None:
            return []
        found = [u for u in store.units_at(repo_git, after) if changed & store.version_paths(u)]
        old = {u.name: store.read(repo_git, before, u) for u in found}
        published: dict[store_mod.Unit, str] = {}
        read: _Read = lambda st, rev, unit: st.read(repo_git, rev, unit)  # noqa: E731
    else:
        reads = _Reads(repo_git)
        was_strategy = before_strategy or (now_strategy if settled else branch_strategy.load_at_commit(repo_git, before))
        old = reads.versions(_files_store(repo_git, repo_name, was_strategy), before)
        if store is None:  # 版数をファイルで持たない保存先へ切り替えた
            return _all_removed(old)
        found = store.units_at(repo_git, after)
        candidates = reads.changed_units(store, found, before, after, changed) if _tags_of(now_strategy) else []
        published = _released_only(candidates)
        read = reads.read
    return _drifted([(unit, read(store, after, unit)) for unit in found], old, published)


def _all_removed(old: Mapping[str, Optional[str]]) -> list[tuple[store_mod.Unit, str]]:
    """版数を持っていたユニットすべてを、版数が無くなった（`NO_VERSION`）とする。"""
    return [(store_mod.Unit(name, ""), NO_VERSION) for name, version in old.items() if version is not None]


def _released_only(candidates: Sequence[tuple[store_mod.Unit, str]]) -> dict[store_mod.Unit, str]:
    """公開の候補のうち、接尾辞の付いた版数（開発版）でないもの。公開と同じ条件（`_released`）。"""
    return {u: v for u, v in candidates if not version_decide.is_dev(v)}


def _settings_kept(changed: Optional[set[str]]) -> bool:
    """変わったパス（`changed`）が読めて、その中に設定（`.ndf/`）のファイルが無いか。"""
    return changed is not None and not any(p.startswith(f"{branch_strategy.DECL_DIR}/") for p in changed)


def _drifted(
    now: Sequence[tuple[store_mod.Unit, Optional[str]]], old: Mapping[str, Optional[str]], published: Mapping[store_mod.Unit, str]
) -> list[tuple[store_mod.Unit, str]]:
    """ユニットごとの新しい版数（`now`）が前の版数（`old`。名前 → 版数）と違うか、公開がタグを作る候補（`published`）にあるもの。"""
    out = []
    for unit, version in now:
        if version != old.get(unit.name):
            out.append((unit, version if version is not None else NO_VERSION))
        elif unit in published:
            out.append((unit, published[unit]))
    return out


def drift_text(drift: Sequence[tuple[store_mod.Unit, str]]) -> str:
    """`bundle_drift` の結果の表示（`<ユニット>: <新しい版数>` を `, ` でつなぐ）。"""
    return ", ".join(f"{unit.name}: {version}" for unit, version in drift)


def _released_by_files(
    repo_git: git_mod.Git, store: store_mod.VersionStore, found: list[store_mod.Unit], revision: str
) -> list[tuple[store_mod.Unit, str]]:
    """ファイルを持つ保存先で、そのコミットと第 1 親でバージョンが変わったユニット（ユニットの順。`versions_changed`）。"""
    return versions_changed(repo_git, store, found, f"{revision}^1", revision)


def _released(repo_git: git_mod.Git, held: AtCommit, hub: GitHub, revision: str) -> Optional[list[tuple[store_mod.Unit, str]]]:
    """そのコミットで出したバージョン（単位の順。接尾辞の付いたバージョンを除く）。タグだけの保存先で、そのコミットで本番へ
    入った PR が 1 つも無ければ None（版上げに見えれば呼び手が読み直す）。`held` はそのコミットの設定・保存先・ユニット（`_Settings`）。"""
    strategy, store, found = held
    formats = names_decide.formats_of(strategy.section["release"])
    formats.require_unit_names(u.name for u in found)
    # ファイルを持つかは種類で決める（`PluginStore.paths` は作業場所の登録を読み、HEAD で登録を外すと過去のコミットも止まる。PR 5197 の r3-5）
    if store_mod.reads_files(store.kind):
        out = _released_by_files(repo_git, store, found, revision)
    else:
        rebased = strategy.merge_commit == "rebase"
        versions = _released_by_branch(hub, formats, revision, strategy.production, rebased)
        if versions is None:
            return None
        out = [(unit, version) for version in versions for unit in found]
    return [(u, v) for u, v in out if not version_decide.is_dev(v)]


class AtCommit(NamedTuple):
    """1 つのコミットを公開するときに使う、そのコミットの設定・保存先・登録のユニット（選択から公開まで同じものを使う。PR 5197 の r2-6）。"""

    strategy: Strategy
    store: store_mod.VersionStore
    units: list[store_mod.Unit]


@contextmanager
def _stop_unreadable(revision: str) -> Iterator[None]:
    """コミット `revision` の設定か登録を読めない失敗を `PublishStopped`（`precondition`）にする。"""
    try:
        yield
    except (
        git_mod.GitError,
        branch_strategy.StrategyError,
        store_mod.StoreError,
        plugins_mod.PluginsError,
        UnicodeDecodeError,
    ) as exc:
        raise PublishStopped("precondition", revision, f"コミットの設定か登録を読めない: {exc}") from None


class _Settings:
    """1 回の push のコミットごとの設定と登録。HEAD より前のコミットの設定と登録のファイルは git の 1 回の起動でまとめて読み、
    同じ中身の設定・登録は作り直さない（PR 5197 の r2-10）。各コミットの判定は、そのコミットの設定と登録で行う（PR 5197 の r1-9）。
    設定のファイルをコミットしていないコミットは、渡された設定 `given`（設定と保存先）で読む（登録はそのコミットから読む）。

    設定（`strategy_at`）と登録（`at`）は分けて読む。呼び手は設定で公開するかを決めてから登録を読むので、公開しないコミット
    （タグを作らない設定や、対象外の作業場所の HEAD）の登録が壊れていても止まらない（PR 5197 の r3-5）。作業場所の HEAD の登録は
    初めて必要になったときに 1 回だけ読む。"""

    def __init__(
        self,
        repo_git: git_mod.Git,
        root: Path,
        repo_name: str,
        given: tuple[Strategy, store_mod.VersionStore],
        others: Sequence[str],
    ) -> None:
        self.repo_git, self.root, self.repo_name, self.given = repo_git, root, repo_name, given
        self.given_units: Optional[list[store_mod.Unit]] = None
        self.width = len(branch_strategy.config_paths(""))
        self.registry = plugins_mod.MARKETPLACE.as_posix()
        names = [p for rev in others for p in (*branch_strategy.config_paths(rev), f"{rev}:{self.registry}")]
        try:
            got = repo_git.blobs(*names) if names else []
        except git_mod.GitError as exc:
            raise PublishStopped("precondition", others[0], f"コミットの設定か登録を読めない: {exc}") from None
        self.blobs = {rev: got[i * (self.width + 1) : (i + 1) * (self.width + 1)] for i, rev in enumerate(others)}
        self.configs: dict[tuple[Optional[bytes], ...], tuple[Strategy, store_mod.VersionStore]] = {}
        self.registries: dict[tuple[int, Optional[bytes]], list[store_mod.Unit]] = {}

    def strategy_at(self, revision: str) -> Strategy:
        """`revision` の設定（HEAD は渡された `given`）。登録は読まない。読めなければ `PublishStopped`。"""
        if revision not in self.blobs:
            return self.given[0]
        *config, _ = self.blobs[revision]
        with _stop_unreadable(revision):
            return self._config(revision, tuple(config))[0]

    def at(self, revision: str) -> AtCommit:
        """`revision` の設定・保存先・ユニット（HEAD は渡された `given` と作業場所の登録）。読めなければ `PublishStopped`。"""
        if revision not in self.blobs:
            if self.given_units is None:
                self.given_units = self.given[1].units()
            return AtCommit(*self.given, self.given_units)
        *config, registry = self.blobs[revision]
        with _stop_unreadable(revision):
            strategy, store = self._config(revision, tuple(config))
            return AtCommit(strategy, store, self._units(revision, store, registry))

    def _config(self, revision: str, config: tuple[Optional[bytes], ...]) -> tuple[Strategy, store_mod.VersionStore]:
        if config not in self.configs:
            try:
                strategy = branch_strategy.load_from_blobs(list(config), revision, self.repo_git.cwd)
                self.configs[config] = (strategy, store_mod.load(self.root, strategy, self.repo_name))
            except branch_strategy.StrategyError:
                if config[branch_strategy.config_paths("").index(f":{branch_strategy.PROJECT}")] is not None:
                    raise
                self.configs[config] = self.given
        return self.configs[config]

    def _units(self, revision: str, store: store_mod.VersionStore, registry: Optional[bytes]) -> list[store_mod.Unit]:
        if not isinstance(store, store_mod.PluginStore):
            return store.units_at(self.repo_git, revision)  # ユニットが設定だけで決まる（git を起動しない）
        key = (id(store), registry)
        if key not in self.registries:
            text = registry.decode("utf-8") if registry is not None else None
            self.registries[key] = store.units_of(revision, text)
        return self.registries[key]


def makes_tags(strategy: Strategy) -> bool:
    """設定のリリースの形を確かめ（扱わない形は止まる。I1）、タグの書式（`release.tag`）が `null` でなければ真。"""
    release = strategy.section["release"]
    forms_decide.form_of(release["form"])
    return names_decide.formats_of(release).tag is not None


def revisions(repo_git: git_mod.Git, revision: str, since: Optional[str]) -> list[str]:
    """公開するコミット（古い順）。`since` が `revision` の祖先なら `since..revision` の first-parent のすべて、そうでなければ
    （省いた・新しいブランチ・履歴の書き換えで前の先頭が読めない）`revision` だけ。"""
    if since and repo_git.attempt("merge-base", "--is-ancestor", since, revision).returncode == 0:
        return repo_git.run("rev-list", "--first-parent", "--reverse", git_mod.END_OF_OPTIONS, f"{since}..{revision}").split()
    return [revision]


@contextmanager
def _checkout(repo_git: git_mod.Git, root: Path, head: str, revision: str) -> Iterator[Path]:
    """`revision` の中身を読む根。作業場所の HEAD `head` が `revision` ならその場所、違えば一時の作業場所（抜けるときに外す）。"""
    if revision == head:
        yield root
        return
    parent = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX))
    path = parent / "work"
    repo_git.run("worktree", "add", "--quiet", "--detach", "--", str(path), revision)
    try:
        yield path
    finally:
        if repo_git.attempt("worktree", "remove", "--force", "--", str(path)).returncode != 0:
            repo_git.attempt("worktree", "prune")
        shutil.rmtree(parent, ignore_errors=True)


def looks_like_bump(repo_git: git_mod.Git, revision: str, formats: names_decide.NameFormats) -> bool:
    """コミットが版上げに見えるか（見えるコミットで PR が無いのは、一覧がまだ返らないだけと扱う）。次のどれかで真。

    - そのコミットか、それが持ち込んだコミット（`<コミット>^1..<コミット>`）に `Ndf-Notes` の行がある
    - 件名が `Release: ` で始まる
    - 件名がリリースブランチからのマージ（`Merge pull request #N from …` か `Land #N from …`）である"""
    subject = "".join(gather.subjects(repo_git, revision, "-1")).strip()
    branch = included_decide.merged_branch(subject)
    if subject.startswith(RELEASE_PREFIX) or (branch is not None and formats.is_release_branch(branch)):
        return True
    brought = repo_git.attempt("log", "--format=%B", git_mod.END_OF_OPTIONS, f"{revision}^1..{revision}")
    messages = brought.stdout if brought.returncode == 0 else repo_git.run("log", "-1", "--format=%B", git_mod.END_OF_OPTIONS, revision)
    return bool(notes_decide.notes_of_message(messages))


def _await_bump_pull(find: Callable[[], Optional[T]], sleep: Callable[[float], None], revision: str) -> T:
    """版上げの PR が見つかるまで `find` を読み直す。上限まで無ければ `PublishStopped`（`github`）。"""
    for _ in range(int(limits.value(RETRY, "attempts"))):
        sleep(limits.value(RETRY, "interval"))
        got = find()
        if got is not None:
            return got
    raise PublishStopped("github", revision, "版上げに見えるコミットだが、本番へ入った版上げの PR が見つからない")


def _released_or_reread(
    repo_git: git_mod.Git,
    revision: str,
    formats: names_decide.NameFormats,
    find: Callable[[], Optional[list[tuple[store_mod.Unit, str]]]],
    sleep: Callable[[float], None],
) -> list[tuple[store_mod.Unit, str]]:
    """`find`（`_released`）の結果。タグだけの保存先で版上げに見えるコミットの PR が無ければ読み直す。"""
    try:
        got = find()
        if got is None:
            got = _await_bump_pull(find, sleep, revision) if looks_like_bump(repo_git, revision, formats) else []
    except GitHubError as exc:
        raise PublishStopped("github", revision, str(exc)) from exc
    return got


def _bump_bodies(
    hub: GitHub,
    repo_git: git_mod.Git,
    strategy: Strategy,
    revision: str,
    released: Sequence[tuple[str, str]],
    sleep: Callable[[float], None],
) -> dict[str, str]:
    """単位ごとの Release の本文（伏せ字の検査の前）。版上げの PR のブロックか、`<単位> v<バージョン>` の 1 行。"""
    formats = names_decide.formats_of(strategy.section["release"])
    bump = looks_like_bump(repo_git, revision, formats)

    def find() -> Optional[record.BumpPull]:
        by_name = released if bump else ()  # 版上げに見えないコミットは名前では引かない
        return record.bump_pull(hub, formats, revision, strategy.production, by_name, strategy.section["merge"])

    found = find()
    if found is None and bump:
        found = _await_bump_pull(find, sleep, revision)
    out = {unit: f"{unit} v{version}" for unit, version in released}
    if found is None:
        return out
    values = notes_decide.recorded(found.release_commits(hub), found.pull.head_sha)
    if values is None:  # 手でバージョンを上げた PR
        return out
    noted = {key: values[key] for key in released if key in values}
    differs = notes_decide.mismatched(found.pull.body, noted)
    if differs:
        raise PublishStopped(
            "precondition",
            revision,
            f"#{found.pull.number} の本文の変更点がコミットの値と違う: {'、'.join(differs)}。本文の編集履歴からブロックを戻して再実行する",
        )
    blocks = {(b.unit, b.version): b.text for b in notes_decide.blocks(found.pull.body)}
    return out | {unit: notes_decide.release_body(blocks[(unit, version)]) for unit, version in noted}


def _require_unredacted(hub: GitHub, revision: str, notes: Mapping[str, str]) -> None:
    """全単位の本文を伏せ字の検査に通し、変わる本文があれば、全単位の当たりを集めて 1 度に止まる。"""
    publisher = publish_mod.Publisher(hub)
    hits: list[tuple[str, int, str]] = []
    changed: list[str] = []
    for unit, body in notes.items():
        try:
            (safe,), _ = publisher.guarded(body, steady=publish_mod.whole)
        except publish_mod.SteadySecret:
            safe = None
        if safe != body:
            changed.append(unit)
            hits += [(unit, line, rule) for line, rule in publisher.locate(body)]
    if changed:
        listed = "、".join(f"{unit} の {line} 行目（{rule}）" for unit, line, rule in hits)
        reason = f"Release の本文が伏せ字の検査で変わる（{'、'.join(changed)}）: {listed}"
        raise PublishStopped("precondition", revision, reason, hits)


def _release_notes(
    hub: GitHub,
    repo_git: git_mod.Git,
    strategy: Strategy,
    revision: str,
    released: Sequence[tuple[store_mod.Unit, str]],
    sleep: Callable[[float], None],
) -> dict[str, str]:
    """単位の名前 → Release の本文。タグを作る前に全単位分を決め、決められなければ `PublishStopped`。"""
    try:
        out = _bump_bodies(hub, repo_git, strategy, revision, [(u.name, v) for u, v in released], sleep)
        _require_unredacted(hub, revision, out)
    except record.ManyBumpPulls as exc:
        raise PublishStopped("precondition", revision, str(exc)) from exc
    except (GitHubError, record.RecordError) as exc:
        raise PublishStopped("github", revision, str(exc)) from exc
    return out


def _publish_at(here: Path, hub: GitHub, plan: _RevPlan, revision: str, current: names_decide.NameFormats) -> list[Made]:
    """`revision` の中身を取り出した `here` の保存先で、`plan` の出したバージョンのタグと GitHub Release（本文は `plan.notes`）を作る。
    `current` は作業場所の HEAD の今のタグの書式（Latest の比較に使う）。

    単位のバージョンを持つ定義どうしがそろわなければ、1 件も作らずに `StoreError`。"""
    strategy, released, notes = plan.held.strategy, plan.released, plan.notes
    release = strategy.section["release"]
    formats = names_decide.formats_of(release)
    store = store_mod.load(here, strategy, hub.repo)
    for unit, _ in released:
        store.require_consistent(unit)
    out: list[Made] = []
    for unit, ver in released:
        tag = formats.tag_of(unit.name, ver)
        if tag is None:
            continue
        out.append(_tag(hub, tag, revision))
        if release["github_release"] is True:
            out.append(_release(hub, formats, unit.name, ver, notes[unit.name], current))
    return out


class _RevPlan(NamedTuple):
    held: AtCommit
    released: list[tuple[store_mod.Unit, str]]
    notes: dict[str, str]


def _plan_at(repo_git: git_mod.Git, hub: GitHub, settings: _Settings, rev: str, sleep: Callable[[float], None]) -> Optional[_RevPlan]:
    """`rev` のコミットの設定で、出すバージョンとリリースノートを決める。出すものが無ければ `None`。

    公開するか（`makes_tags`）を設定だけで決め、公開するときだけ登録を読む（PR 5197 の r3-5）。"""
    try:
        if not makes_tags(settings.strategy_at(rev)):
            return None
    except forms_decide.FormUnsupported as exc:
        raise PublishStopped("precondition", rev, str(exc)) from None
    held = settings.at(rev)
    formats = names_decide.formats_of(held.strategy.section["release"])
    find = partial(_released, repo_git, held, hub, rev)
    released = _released_or_reread(repo_git, rev, formats, find, sleep)
    if not released:
        return None
    with_release = held.strategy.section["release"]["github_release"] is True
    notes = _release_notes(hub, repo_git, held.strategy, rev, released, sleep) if with_release else {}
    return _RevPlan(held, released, notes)


def publish(
    root: Path,
    hub: GitHub,
    revision: str,
    strategy: Strategy,
    since: Optional[str] = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Made]:
    """`revision`（`since` を渡せば `since` から `revision` までの first-parent のコミットを古い順に）で足りないタグと
    GitHub Release を作り、1 件ずつの結果を返す。出すバージョンの無いコミットは中身を取り出さない。
    止まったコミットで `PublishStopped`（`made` は前のコミットで作ったもの）。`sleep` は読み直しの間の待ち。

    公開するか（タグの書式が `null` でないか）・タグの書式・GitHub Release の有無・保存先とユニット・公開前の整合性の検査は、どれも
    そのコミットの設定で決める（1 回の push に設定の切り替えが含まれても、前のコミットへ後の設定を当てない。PR 5197 の r2-6）。
    作業場所の HEAD のコミットには渡された設定 `strategy` を使う。登録は公開すると決めたコミットだけ読む（PR 5197 の r3-5）。
    GitHub Release の Latest の比較には、作業場所の HEAD の今のタグの書式も使う（PR 5197 の r3-6）。"""
    if since is None and not makes_tags(strategy):
        return []
    repo_git = git_mod.Git(root)
    head = repo_git.rev_parse("HEAD")
    current = names_decide.formats_of(strategy.section["release"])
    revs = revisions(repo_git, revision, since)
    settings = _Settings(repo_git, root, hub.repo, (strategy, store_mod.load(root, strategy, hub.repo)), [r for r in revs if r != head])
    out: list[Made] = []
    for rev in revs:
        try:
            plan = _plan_at(repo_git, hub, settings, rev, sleep)
        except PublishStopped as exc:
            exc.made = out
            raise
        if plan is None:
            continue
        with _checkout(repo_git, root, head, rev) as here:
            out += _publish_at(here, hub, plan, rev, current)
    return out
