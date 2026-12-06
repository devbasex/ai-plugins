"""まとめたリリースの組み立てへ入れる、本番ブランチへまだ入っていないスプリントの PR の固定（`assemble` が使う。#5119）。

`--prs <番号>@<SHA>` の PR を 1 回の GraphQL の照会（`github.graphql-batch` 件ごと）で読み、入れてよい PR か（I5）と、HEAD が
渡した SHA のままか（I2）を確かめ、本番ブランチの先頭へ入れる順のユニット（`units.Pins`）にする。組んだ HEAD が固定した HEAD を
すべて含むか（I1）は `require_contains` が 1 回の検査で確かめる。

PR の HEAD は参照を作らずに取得する（`fetch_pull`）。利用者の参照を変えず、抜けるときに消す参照も無い。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git as git_mod
from ndf.adapters.github import GitHub, Pull
from ndf.adapters.github_pulls import PIN_FIELDS, pin_pull_of
from ndf.domains.release import gather, included_decide, units
from ndf.domains.release.workspace import AssembleError


class PullPin(NamedTuple):
    """まとめるスプリントの PR の番号と、入れる HEAD（レーンがリクエストを書いた時点の HEAD。`--prs <番号>@<SHA>`）。"""

    number: int
    head: str


class Target(Protocol):
    """固定に使う組み立ての指定（`assemble.Target` が満たす。import の輪を作らないための形）。"""

    @property
    def remote(self) -> str: ...
    @property
    def production(self) -> str: ...
    @property
    def prs(self) -> tuple[PullPin, ...]: ...

    def ref(self, name: str) -> str: ...


class HeadsMoved(AssembleError):
    """渡したスプリントの PR の HEAD が、PR の今の HEAD と違う（I2）。`moved` は違う PR の並び（`{pr, expected, actual}`。
    `expected` は渡した SHA、`actual` は照会か取得で読んだ SHA で、取得できなければ空）。"""

    def __init__(self, moved: list[dict[str, Any]]) -> None:
        super().__init__("スプリントの PR の HEAD が渡した値と違う: " + ", ".join(f"#{m['pr']}" for m in moved))
        self.moved = moved


def _queried(number: int, raw: dict) -> Pull:
    """`PIN_FIELDS` の応答の 1 件。PR でない・無い番号（空の応答）は `AssembleError`。"""
    if not raw:
        raise AssembleError(f"#{number} は PR でない（照会で見つからない）")
    return pin_pull_of(raw)


# `git fetch --porcelain` を知らない Git（2.41 未満）が未知のオプションで返す終了コード（parse-options の使い方の誤り）
_USAGE_ERROR = 129
# `--porcelain` の取得に必要な Git のバージョン
_PORCELAIN_GIT = "2.41"


class FetchUnsupported(AssembleError):
    """この Git では PR の HEAD を参照を作らずに取得できない（`fetch --porcelain` が無く、代わりの経路でも取得できない）。
    PR の HEAD が動いたことを示すものではないので、`HeadsMoved` にしない（PR 5177 の r7-2）。"""


def fetch_pull(repo_git: git_mod.Git, remote: str, number: int) -> str:
    """PR `number` の HEAD を取得し、取得した SHA を返す。参照を作らないので、利用者の参照を変えず、片付けも必要ない。

    取得先を持たない refspec（`refs/pull/<番号>/head`）を 1 回取得し（`Git.fetch_reported`）、出力の `FETCH_HEAD` の行から SHA を読む
    （`FETCH_HEAD` のファイルは読まない。ほかの取得と取り合わない。#3317）。参照を作ると、抜けるときに消す処理が必要になり、取得の後に
    別の処理がシンボリック参照へ置き換えると、Git は種類と値の確かめを削除と同じ処理にまとめられない（PR 5177 の r3-1・r4-1・r5-1）。
    取得したコミットは、組み立てのマージのコミットが参照するまで参照を持たないが、`gc` が消すのは猶予（既定 2 週間）を過ぎたものだけである。

    `--porcelain` を知らない Git（2.41 未満）では、`ls-remote` で読んだ SHA をそのまま取得する（`_fetch_pull_by_sha`。PR 5177 の r7-2）。
    取得できない・SHA を読めなければ `GitError`、代わりの経路でも取得できなければ Git の要件を書いた `FetchUnsupported`。"""
    done = repo_git.fetch_reported(remote, f"refs/pull/{int(number)}/head")
    if done.returncode == _USAGE_ERROR and "porcelain" in done.stderr:
        return _fetch_pull_by_sha(repo_git, remote, number)
    if done.returncode != 0:
        raise git_mod.GitError(f"{remote} の #{number} の先頭を取得できない: {git_mod.mask_urls(done.stderr.strip())}")
    fetched = fetched_shas(done.stdout)
    if not fetched:
        raise git_mod.GitError(f"{remote} の #{number} の先頭を取得したが、取得した SHA を読めない")
    return fetched[0]


def fetched_shas(porcelain: str) -> list[str]:
    """`git fetch --porcelain` の出力から、`FETCH_HEAD` の行の SHA を refspec の順に返す（`Git.fetch_reported` の出力）。"""
    return [parts[2] for parts in (line.split(" ") for line in porcelain.splitlines()) if len(parts) == 4 and parts[3] == "FETCH_HEAD"]


def _pull_head_ref(number: int) -> str:
    """PR `number` の HEAD の参照名 `refs/pull/<番号>/head`。番号は `int` で正規化する。"""
    return f"refs/pull/{int(number)}/head"


def _fetch_pull_by_sha(repo_git: git_mod.Git, remote: str, number: int) -> str:
    """`fetch --porcelain` の無い Git での `fetch_pull`。`refs/pull/<番号>/head` の SHA を `ls-remote` で読み、その SHA を取得する
    （参照を作らない）。PR が無ければ `GitError`。SHA の取得をリモートが受けなければ、Git の要件を書いた `FetchUnsupported`。"""
    ref = _pull_head_ref(number)
    listed = repo_git.attempt("ls-remote", git_mod.END_OF_OPTIONS, remote, ref)
    if listed.returncode != 0:
        raise git_mod.GitError(f"{remote} の #{number} の先頭を照会できない: {git_mod.mask_urls(listed.stderr.strip())}")
    sha = next((s for s, _, name in (line.partition("\t") for line in listed.stdout.splitlines()) if name == ref), None)
    if sha is None:
        raise git_mod.GitError(f"{remote} に #{number} の先頭（{ref}）が無い")
    got = repo_git.fetch_commits(remote, [sha])
    if got.returncode != 0:
        raise FetchUnsupported(
            f"この Git は fetch --porcelain を持たず（{_PORCELAIN_GIT} 未満）、{remote} から #{number} の先頭 {sha[:12]} を SHA で取得する"
            f"代わりの経路も失敗した。Git を {_PORCELAIN_GIT} 以降へ更新して実行し直す: {git_mod.mask_urls(got.stderr.strip())}"
        )
    return sha


def _require_mergeable(got: Pull, production: str) -> None:
    """マージされていない PR が入れてよいものでなければ `AssembleError`（閉じた・マージ先が本番ブランチでない（I5）・フォーク）。"""
    if got.state != "open":
        raise AssembleError(f"#{got.number} はマージされずに閉じた")
    if got.base_ref != production:
        raise AssembleError(f"#{got.number} は {production} 宛てでない（{got.base_ref}）")
    if got.cross_repository:
        raise AssembleError(f"#{got.number} の head はフォークにあり、入れない")


def _production_and_landed(repo_git: git_mod.Git, target: Target, queried: Sequence[Pull]) -> tuple[str, frozenset[str]]:
    """本番ブランチを取得した先頭と、マージ済みの PR のマージコミットのうち、その先頭から辿れるもの。

    照会の前に取得した先頭から辿れないマージコミットがあれば、照会までの間に本番へ入った PR とみなし、本番ブランチを 1 回だけ
    取得し直す。祖先の判定と組み立ては、ここで返す同じ先頭を使う。"""
    production = repo_git.rev_parse(target.ref(target.production))
    merges = [q.merge_sha for q in queried if q.merged]
    landed = repo_git.contained(merges, production)
    if merges and len(landed) < len(set(merges)):
        gather.fetch(repo_git, target.remote, target.production)
        production = repo_git.rev_parse(target.ref(target.production))
        landed = repo_git.contained(merges, production)
    return production, landed


def pin_pulls(hub: GitHub, repo_git: git_mod.Git, target: Target) -> units.Pins:
    """`target.prs` の PR を照会して固定する（I2・I5）。本番ブランチと PR の HEAD を取得し、入れる順の件名付きのユニットにして返す。

    - 先に本番ブランチへマージされた PR（マージのコミットが本番ブランチの先頭から辿れる）は並びから外す。HEAD は照らさない
      （本番ブランチに入った変更は、範囲の PR として承認資料に載る）。外した結果が空なら、本番ブランチの先頭だけで組む
    - マージ済みでも本番ブランチの先頭から辿れない PR と、入れてはならない PR（`_require_mergeable`）は `AssembleError`
    - HEAD が渡した SHA でない（照会の値、取得した値のどちらでも）PR があれば、すべてを照らしてから `HeadsMoved`（I2）
    - 件名は GitHub のマージコミットと同じ形（`included_decide.PULL_MERGE_SUBJECT`）にする。含む PR の数え方を 1 つに保つため"""
    gather.fetch(repo_git, target.remote, target.production)
    raw = hub.nodes([p.number for p in target.prs], "pullRequest", PIN_FIELDS)
    queried = {p.number: _queried(p.number, raw[p.number]) for p in target.prs}
    production, landed = _production_and_landed(repo_git, target, list(queried.values()))
    owner = hub.repo.split("/", 1)[0]
    kept: list[tuple[str, str, Optional[str]]] = []
    moved: list[dict[str, Any]] = []
    for want in target.prs:
        got = queried[want.number]
        if got.merged:
            if got.merge_sha not in landed:
                raise AssembleError(f"#{got.number} は {target.production} 以外へマージ済みで、{target.production} の先頭から辿れない")
            continue
        _require_mergeable(got, target.production)
        actual = got.head_sha if got.head_sha != want.head else _fetched_head(repo_git, target.remote, want.number)
        if actual != want.head:
            moved.append({"pr": want.number, "expected": want.head, "actual": actual})
            continue
        subject = included_decide.PULL_MERGE_SUBJECT.format(number=want.number, owner=owner, branch=got.head_ref)
        kept.append((f"#{want.number}", want.head, subject))
    if moved:
        raise HeadsMoved(moved)
    return units.Pins(production, tuple(kept))


def unit_number(name: str) -> int:
    """`pin_pulls` がユニットに付けた名前（`#<番号>`）から PR の番号を戻す。"""
    return int(name.lstrip("#"))


def _fetched_head(repo_git: git_mod.Git, remote: str, number: int) -> str:
    """取得した PR の HEAD（照会と取得の間の動きを見つける）。取得できなければ空。Git の要件で取得できない
    `FetchUnsupported` は HEAD の動きでないので、空にせず呼び手へ上げる（`GitError` でないので捕まえない）。"""
    try:
        return fetch_pull(repo_git, remote, number)
    except git_mod.GitError:  # noqa: NDF401 外部コマンド: 取得できなければ HEAD を読めず、動いたものとして `HeadsMoved` にする
        return ""


def require_contains(repo_git: git_mod.Git, head: str, pins: units.Pins) -> None:
    """組んだ HEAD `head` が、固定した HEAD をすべて祖先に持つことを確かめる（I1）。持たなければ `AssembleError`。

    件数によらず git の起動は `Git.contained` の 2 回までで、含まれない PR を名指す。"""
    held = repo_git.contained((sha for _, sha, _ in pins.units), head)
    lacking = [name for name, sha, _ in pins.units if sha not in held]
    if lacking:
        raise AssembleError(f"組んだ HEAD に {', '.join(lacking)} の HEAD が含まれない（承認の対象の PR を作らない）")
