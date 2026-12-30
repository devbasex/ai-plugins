"""検証リクエストで、別のリポジトリの Issue か PR を対象にする（#7579）。出す前に対象と依頼元の Issue を実物で確かめ、残す形にする。

残す形の `target.ref` は依頼元の Issue の番号のままにし、対象は `target.other` に置く。`target.ref` は出したリポジトリの番号として
読まれ、その Issue が閉じるとリクエストが取り下げられるので、対象の番号を入れると、同じ番号の無関係な Issue でリクエストが消えるためである。

公開範囲の違うリポジトリへ中身を出さないよう、それぞれの側へ中身を書いてよいか（`contents`）もここが決める。出すときと、回答で Issue を
変える直前の 2 回読み、書くかは後の値で決める。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import github, publish
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import PUBLIC, UNKNOWN, same_repo
from ndf.core import places, tracker
from ndf.domains import tickets
from ndf.domains.ask import evidence, materials, verify
from ndf.domains.ask.summary import TARGET
from ndf.domains.tickets import read as ticket_read

EXPOSURE = "exposure"  # 知らせの種類: 対象の Issue に中身を書けない
_REF, _FOR = f"{TARGET}/ref", f"{TARGET}/{verify.FOR}"


class Contents(NamedTuple):
    """リクエストの中身（題・手順・資料・起きたこと・もう一方へのリンク）を書いてよいか。リクエストを出した側と、対象の側。"""

    own: bool
    other: bool


class _Refused(Exception):
    """対象か依頼元の Issue にできない。`rewrite` は直し方。"""

    def __init__(self, reason: str, rewrite: str) -> None:
        super().__init__(reason)
        self.rewrite = rewrite


def resolved(target: Mapping[str, Any], cwd: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """渡す形の、別のリポジトリの対象 `target` を確かめ、残す形の対象と、直す所を返す。直す所があるときの対象は残さない。"""
    main = places.main_dir(cwd)
    readings: tuple[tuple[str, str, Callable[[str, Path], str]], ...] = (
        (_REF, target["ref"], _writable_url),
        (_FOR, target[verify.FOR], _own_title),
    )
    found, problems = {}, []
    for name, ref, read in readings:
        try:
            found[name] = read(ref, main)
        except _Refused as exc:
            problems.append({"kind": materials.KIND, "name": name, "found": ref, "reason": str(exc), "rewrite": exc.rewrite})
    if problems:
        return dict(target), problems
    other = {"ref": target["ref"], "title": target["title"], "url": found[_REF]}
    return {"ref": target[verify.FOR], "title": found[_FOR], "version": target["version"], verify.OTHER: other}, []


def _writable_url(ref: str, main: Path) -> str:
    """対象の Issue か PR の URL。本文に回答を書けることも確かめる。"""
    repo, number = verify.split_ref(ref)
    own = own_repo(main)
    if own is not None and same_repo(repo, own):
        raise _Refused("検証リクエストを出したリポジトリの Issue", f"#{number} とだけ書き、{verify.FOR} を消す")
    hub = github.GitHub(repo, github.client())
    raw = _fetched(hub, f"/repos/{repo}/issues/{number}")
    about = _fetched(hub, f"/repos/{repo}")
    if about["archived"] or "permissions" not in about or not about["permissions"]["push"]:
        raise _Refused(
            f"{repo} に書き込みの権限が無いので、回答を対象の Issue に書けない",
            f"書き込める認証で出し直すか、このリポジトリの Issue を対象にして、{ref} は資料（materials）に入れる",
        )
    return evidence.numbered_url(repo, number, evidence.is_pull(raw))


def _own_title(ref: str, main: Path) -> str:
    """依頼元の Issue の題。"""
    number = int(ref.removeprefix("#"))
    if tracker.kind_of(main) == tracker.REDMINE:
        try:
            return str(ticket_read.ticket(tickets.context_of(main), number).subject)
        except tickets.FAILURES as exc:
            raise _Refused(f"依頼元の Issue のチケットを読めない: {exc}", "番号を直すか、読める認証で出し直す") from None
    own = own_repo(main)
    if own is None:
        raise _Refused("検証リクエストを出したリポジトリを GitHub で決められない", "GitHub のリモートのあるリポジトリから出す")
    return str(_fetched(github.GitHub(own, github.client()), f"/repos/{own}/issues/{number}")["title"])


def _fetched(hub: github.GitHub, path: str) -> dict[str, Any]:
    """GitHub の 1 件。読めなければ、確かめないまま出さずに断る（後で別のリポジトリの本文を変えるため）。"""
    try:
        return dict(hub.rest("GET", path))
    except GitHubError as exc:
        if materials.is_missing(exc):
            raise _Refused("GitHub に無いか、この認証では読めない", "番号を直すか、読める認証で出し直す") from None
        raise _Refused(f"GitHub で確かめられない: {exc}", "もう一度出す") from None


def own_repo(main: Path) -> Optional[str]:
    """リクエストを出した側の Issue がある GitHub のリポジトリ。Issue の管理先が Redmine か、GitHub のリモートが無ければ None。"""
    if tracker.kind_of(main) == tracker.REDMINE:
        return None
    try:
        return Git(main).remote_repo()
    except GitError:  # noqa: NDF401 外部コマンド: リモートを読めない側は、公開範囲を読めないものとして扱う
        return None


def contents(own: Optional[str], other: str) -> Contents:
    """リクエストを出した側 `own` と対象の側 `other` の公開範囲を今読み、それぞれへ中身を書いてよいか。`own` が None なら公開範囲を読めない。"""
    repos = [other] if own is None else [own, other]
    try:
        seen = github.GitHub(other, github.client()).visibilities(repos)
    except GitHubError:  # 読めない公開範囲を公開とみなすと中身が漏れるので、読めないものとして扱う
        seen = {}
    ours, theirs = (seen[repo] if repo in seen else UNKNOWN for repo in (own, other))
    return Contents(own=_is_open_to(ours, theirs), other=_is_open_to(theirs, ours))


def _is_open_to(place: str, counterpart: str) -> bool:
    """公開範囲が `place` の書き先に、`counterpart` の側とまたがる中身を書いてよいか。"""
    return place not in publish.SCRUBBED_VISIBILITIES or counterpart == PUBLIC


def notices(question: Mapping[str, Any], cwd: Path) -> list[dict[str, str]]:
    """出すときに、対象かリクエストを出した側へ中身を書けないと分かれば、その知らせ。リクエストは止めない。"""
    other = verify.other_issue(question)
    if other is None:
        return []
    allowed = contents(own_repo(places.main_dir(cwd)), other[0])
    said = ((allowed.other, "対象の Issue の結果の行"), (allowed.own, "「期待と違う」で作る不具合の Issue"))
    where = "と".join(name for may, name in said if not may)
    if not where:
        return []
    reason = f"もう一方のリポジトリを公開と確かめられないので、今のままなら{where}には、回答の選択肢と短い ID だけを書く"
    rewrite = "そのままでよい。中身は、リクエストを出した側で `ndf ask show <ID>` を打って読む。書くかは、回答で Issue を変える直前の公開範囲で決まる"
    return [{"kind": EXPOSURE, "name": _REF, "found": question[TARGET][verify.OTHER]["ref"], "reason": reason, "rewrite": rewrite}]
