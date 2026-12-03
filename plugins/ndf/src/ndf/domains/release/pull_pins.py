"""まとめたリリースの組み立てへ入れる、本番ブランチへまだ入っていないスプリントの PR の固定（`assemble` が使う。#5119）。

`--prs <番号>@<SHA>` の PR を 1 回の GraphQL の照会（`github.graphql-batch` 件ごと）で読み、入れてよい PR か（I5）と、HEAD が
渡した SHA のままか（I2）を確かめ、本番ブランチの先頭へ入れる順の単位（`units.Pins`）にする。組んだ HEAD が固定した HEAD を
すべて含むか（I1）は `require_contains` が 1 回の検査で確かめる。

PR の HEAD は、この組み立ての実行だけが使う参照（`refs/ndf-assemble/<実行ごとの値>/pull/<番号>`）へ取得する。利用者の
リモート追跡の参照（`refs/remotes/<remote>/...`）とは重ならず、抜けるときに作った値のままの参照だけを消す（`pull_refs`）。
"""

from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git as git_mod
from ndf.adapters.github import GitHub, Pull
from ndf.adapters.github_pulls import PIN_FIELDS, pin_pull_of
from ndf.domains.release import gather, included_decide, units
from ndf.domains.release.workspace import AssembleError


# 組み立ての実行ごとに PR の HEAD を取得する参照の頭（利用者のブランチ・リモート追跡の参照と重ならない）
REF_PREFIX = "refs/ndf-assemble/"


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


class PullRefs:
    """組み立ての 1 回の実行が PR の HEAD を取得する参照。作った参照と取得した値を `made` に記し、片付けで直接参照のまま値が同じものだけ消す。"""

    def __init__(self, repo_git: git_mod.Git, remote: str) -> None:
        self._repo_git, self._remote = repo_git, remote
        self._prefix = f"{REF_PREFIX}{uuid.uuid4().hex}/pull/"
        self.made: dict[str, str] = {}

    def fetch(self, number: int) -> str:
        """PR `number` の HEAD をこの実行の参照へ取得し、取得した SHA を返す。取得できなければ `GitError`。"""
        ref = f"{self._prefix}{int(number)}"
        done = self._repo_git.fetch(self._remote, f"+refs/pull/{int(number)}/head:{ref}")
        if done.returncode != 0:
            raise git_mod.GitError(f"{self._remote} の #{number} の先頭を取得できない: {git_mod.mask_urls(done.stderr.strip())}")
        sha = self._repo_git.rev_parse(ref)
        self.made[ref] = sha
        return sha

    def clean_up(self) -> list[str]:
        """作った参照のうち、今も直接参照で取得した値のままのものだけを消す。消せずに残した参照とその理由を返す（空なら残りは無い）。

        先に `for-each-ref` の 1 回で今の参照を読み、シンボリック参照に置き換わった参照と値が変わった参照は消さない（別の処理が
        作ったもので、`update-ref -d` はシンボリック参照を辿って参照先のブランチを消すため）。消すのは、取得した値を条件にし、
        参照を辿らない（`no-deref`）削除を並べた `update-ref --stdin` の 1 回である。1 件でも条件に合わなければ git はすべてを
        戻すので、そのときだけ参照ごとに消し直し、消せなかった参照を名指す。"""
        if not self.made:
            return []
        try:
            now = self._current()
        except git_mod.GitError as exc:  # 今の参照を確かめられなければ、どれも消さずに残す
            left = [self._left(ref, sha, str(exc)) for ref, sha in self.made.items()]
            self.made.clear()
            return left
        left, ours = self._sorted_out(now)
        self.made.clear()
        if not ours:
            return left
        lines = "".join(f"option no-deref\ndelete {ref} {sha}\n" for ref, sha in ours.items()).encode("utf-8")
        try:
            self._repo_git.run_bytes("update-ref", "--stdin", stdin=lines)
        except git_mod.GitError:  # まとめた削除が戻されたら、参照ごとに消し直して残りを名指す
            for ref, sha in ours.items():
                done = self._repo_git.attempt("update-ref", "--no-deref", "-d", ref, sha)
                if done.returncode != 0:
                    left.append(self._left(ref, sha, git_mod.mask_urls(done.stderr.strip())))
        return left

    def _sorted_out(self, now: dict[str, Optional[str]]) -> tuple[list[str], dict[str, str]]:
        """作った参照を、残す理由の案内と、消してよい参照（直接参照で取得した値のまま）へ分ける。既に無い参照はどちらにも入れない。"""
        left: list[str] = []
        ours: dict[str, str] = {}
        for ref, sha in self.made.items():
            if ref not in now:
                continue
            if now[ref] is None:
                left.append(f"{ref} は別の処理がシンボリック参照に置き換えたので、参照とその参照先を残した")
            elif now[ref] != sha:
                left.append(self._left(ref, sha, f"値が {now[ref]} に変わった"))
            else:
                ours[ref] = sha
        return left, ours

    def _current(self) -> dict[str, Optional[str]]:
        """この実行の参照の今の値（シンボリック参照なら None）。読めない参照は載せない。"""
        done = self._repo_git.for_each_ref("%(refname)%00%(symref)%00%(objectname)", self._prefix.rstrip("/"))
        if done.returncode != 0:
            raise git_mod.GitError(f"{self._prefix} の参照を読めない: {done.stderr.strip()}")
        now: dict[str, Optional[str]] = {}
        for line in done.stdout.splitlines():
            ref, symref, sha = line.split("\0")
            now[ref] = None if symref else sha
        return now

    @staticmethod
    def _left(ref: str, sha: str, why: str) -> str:
        """消せずに残した参照の案内。消すのは、直接参照で取得した値 `sha` のままのときだけである。"""
        return (
            f"{ref} を消せないので残した（{why}）。取得したときの値は {sha} である。"
            f"`git symbolic-ref -q {ref}` が何も出さず、`git rev-parse {ref}` が同じ値なら `git update-ref --no-deref -d {ref} {sha}` で消す。"
            f"違えば別の処理が作り替えた参照なので、`git show {ref}` で中身を確かめてから扱いを決める"
        )


@contextmanager
def pull_refs(repo_git: git_mod.Git, remote: str) -> Iterator[PullRefs]:
    """この実行の PR の取得先。抜けるときは成功でも失敗でも作った参照を片付け、残したものは標準エラーへ出す。元の例外は隠さない。"""
    refs = PullRefs(repo_git, remote)
    try:
        yield refs
    finally:
        for line in refs.clean_up():
            print(line, file=sys.stderr)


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


def pin_pulls(hub: GitHub, repo_git: git_mod.Git, target: Target, refs: PullRefs) -> units.Pins:
    """`target.prs` の PR を照会して固定する（I2・I5）。本番ブランチと PR の HEAD を取得し、入れる順の件名付きの単位にして返す。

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
        actual = got.head_sha if got.head_sha != want.head else _fetched_head(refs, want.number)
        if actual != want.head:
            moved.append({"pr": want.number, "expected": want.head, "actual": actual})
            continue
        subject = included_decide.PULL_MERGE_SUBJECT.format(number=want.number, owner=owner, branch=got.head_ref)
        kept.append((f"#{want.number}", want.head, subject))
    if moved:
        raise HeadsMoved(moved)
    return units.Pins(production, tuple(kept))


def _fetched_head(refs: PullRefs, number: int) -> str:
    """取得した PR の HEAD（照会と取得の間の動きを見つける）。取得できなければ空。"""
    try:
        return refs.fetch(number)
    except git_mod.GitError:  # noqa: NDF401 外部コマンド: 取得できなければ HEAD を読めず、動いたものとして `HeadsMoved` にする
        return ""


def require_contains(repo_git: git_mod.Git, head: str, pins: units.Pins) -> None:
    """組んだ HEAD `head` が、固定した HEAD をすべて祖先に持つことを確かめる（I1）。持たなければ `AssembleError`。

    件数によらず git の起動は `Git.contained` の 2 回までで、含まれない PR を名指す。"""
    held = repo_git.contained((sha for _, sha, _ in pins.units), head)
    lacking = [name for name, sha, _ in pins.units if sha not in held]
    if lacking:
        raise AssembleError(f"組んだ HEAD に {', '.join(lacking)} の HEAD が含まれない（承認の対象の PR を作らない）")
