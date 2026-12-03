"""本番ブランチへ入ったコミットのバージョンで、タグと GitHub Release のうち足りないものを作る（workflow が本番ブランチへのマージの後に打つ）。

- 設定のリリースの形を確かめる（扱わない形は止まる。I1）。タグの書式（設定の `release.tag`）が `null` なら何も作らない
- 出したバージョンは保存先のアダプターから求める。ファイルを持つ保存先（`paths()` が空でない）は、そのコミットと第 1 親で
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
from ndf.adapters import publish as publish_mod
from ndf.adapters.github import GitHub, GitHubError, text_of
from ndf.contracts import limits
from ndf.core import branch_strategy
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import forms_decide, included_decide, names_decide, notes_decide, record, version_decide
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


def _makes_latest(hub: GitHub, formats: names_decide.NameFormats, unit: str, version: str) -> str:
    """GitHub Release の `make_latest` の値。今の Latest が同じ単位のより新しいバージョンなら `"false"`（古いバージョンを後から公開・
    打ち直しても Latest を逆戻りさせない）。Latest が無い・別の単位のタグ・より古いバージョンなら `"true"`。"""
    latest = _get(hub, f"/repos/{hub.repo}/releases/latest")
    name = text_of(latest.get("tag_name")) if isinstance(latest, dict) else ""
    current = formats.version_of_tag(unit, name) if name else None
    if current is not None and version_decide.parse(current) > version_decide.parse(version):
        return "false"
    return "true"


def _release(hub: GitHub, formats: names_decide.NameFormats, unit: str, version: str, notes: str) -> Made:
    tag = formats.tag_of(unit, version)
    title = f"{unit} v{version}"
    if _get(hub, f"/repos/{hub.repo}/releases/tags/{tag}") is not None:
        return Made(RELEASE, tag, EXISTS)
    latest = _makes_latest(hub, formats, unit, version)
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
    """2 つのコミット（コミットかツリー）の間で版数が変わった単位と新しい版数（単位の順）。版数の変化を判定する規則の唯一の保存先。

    `before`..`after` の差分を 1 回読み、バージョンを持つパス（`version_paths`）が変わった単位だけを `read` で比べる（差分を読めなければ
    全単位）。新しい側で読めない単位は変わったと数えず、古い側に定義の無い単位（新しく足したもの）は新しい側の版数で返す。"""
    diff = repo_git.attempt("diff", "--name-only", "-z", git_mod.END_OF_OPTIONS, before, after)
    changed = set(diff.stdout.split("\0")) if diff.returncode == 0 else None
    out = []
    for unit in found:
        if changed is not None and not changed & store.version_paths(unit):
            continue
        now = store.read(repo_git, after, unit)
        if now is not None and now != store.read(repo_git, before, unit):
            out.append((unit, now))
    return out


def bundle_drift(repo_git: git_mod.Git, repo_name: str, before: str, after: str) -> list[tuple[store_mod.Unit, str]]:
    """まとめの PR（#5119）が版数を変えているか。`after`（コミットかツリー）の設定の保存先が版数をファイルで持たなければ空、
    持てば公開と同じ `versions_changed` で `before` と比べて、版数が変わった単位を返す。保存先の単位と設定は `after` の中身から
    読み、作業場所のファイルを読まない（`Lander._bundle_drift`・キューの検査・組み立てが共有する）。"""
    strategy = branch_strategy.load_at_commit(repo_git, after)
    if not store_mod.reads_files(strategy.version_store["kind"]):
        return []
    store = store_mod.load(repo_git.cwd if repo_git.cwd is not None else Path("."), strategy, repo_name)
    return versions_changed(repo_git, store, store.units_at(repo_git, after), before, after)


def _released_by_files(
    repo_git: git_mod.Git, store: store_mod.VersionStore, found: list[store_mod.Unit], revision: str
) -> list[tuple[store_mod.Unit, str]]:
    """ファイルを持つ保存先で、そのコミットと第 1 親でバージョンが変わった単位（単位の順。`versions_changed`）。"""
    return versions_changed(repo_git, store, found, f"{revision}^1", revision)


def _released(
    repo_git: git_mod.Git, store: store_mod.VersionStore, hub: GitHub, strategy: Strategy, revision: str
) -> Optional[list[tuple[store_mod.Unit, str]]]:
    """そのコミットで出したバージョン（単位の順。接尾辞の付いたバージョンを除く）。タグだけの保存先で、そのコミットで本番へ
    入った PR が 1 つも無ければ None（版上げに見えれば呼び手が読み直す）。"""
    formats = names_decide.formats_of(strategy.section["release"])
    found = store.units()
    formats.require_unit_names(u.name for u in found)
    if store.paths():
        out = _released_by_files(repo_git, store, found, revision)
    else:
        rebased = strategy.merge_commit == "rebase"
        versions = _released_by_branch(hub, formats, revision, strategy.production, rebased)
        if versions is None:
            return None
        out = [(unit, version) for version in versions for unit in found]
    return [(u, v) for u, v in out if not version_decide.is_dev(v)]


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
    subject = repo_git.run("log", "-1", "--format=%s", git_mod.END_OF_OPTIONS, revision).strip()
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


def _publish_at(
    here: Path,
    hub: GitHub,
    strategy: Strategy,
    revision: str,
    released: list[tuple[store_mod.Unit, str]],
    notes: Mapping[str, str],
) -> list[Made]:
    """`revision` の中身を取り出した `here` の保存先で、出したバージョンのタグと GitHub Release（本文は `notes`）を作る。

    単位のバージョンを持つ定義どうしがそろわなければ、1 件も作らずに `StoreError`。"""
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
            out.append(_release(hub, formats, unit.name, ver, notes[unit.name]))
    return out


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
    GitHub Release を作り、1 件ずつの結果を返す。タグの書式が `null` なら空。出すバージョンの無いコミットは中身を取り出さない。
    止まったコミットで `PublishStopped`（`made` は前のコミットで作ったもの）。`sleep` は読み直しの間の待ち。"""
    if not makes_tags(strategy):
        return []
    formats = names_decide.formats_of(strategy.section["release"])
    repo_git = git_mod.Git(root)
    store = store_mod.load(root, strategy, hub.repo)
    head = repo_git.rev_parse("HEAD")
    out: list[Made] = []
    for rev in revisions(repo_git, revision, since):
        try:
            find = partial(_released, repo_git, store, hub, strategy, rev)
            released = _released_or_reread(repo_git, rev, formats, find, sleep)
            if not released:
                continue
            with_release = strategy.section["release"]["github_release"] is True
            notes = _release_notes(hub, repo_git, strategy, rev, released, sleep) if with_release else {}
        except PublishStopped as exc:
            exc.made = out
            raise
        with _checkout(repo_git, root, head, rev) as here:
            out += _publish_at(here, hub, strategy, rev, released, notes)
    return out
