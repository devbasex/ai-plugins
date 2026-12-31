"""依存の更新の Issue を組み、同じ依存の Issue を探して作るか書き換え、担当が替わったら閉じる（#7717。設計は `issues/7705/design.md` の決定 8・9・11）。

依存ごとに、開いている Issue を 1 件に保つ。見分けるのは題でなく本文の目印（`_START`）で、使うのは `authors.reusable` で使える Issue だけである。
目印の間は NDF が書き直し、外側（人が書き足した文）は変えない。

| 今の Issue | すること（`Outcome`） |
| --- | --- |
| 無い | 作る |
| 開いていて、同じバージョン | 何もしない |
| 書き込み権限のある人が、同じバージョンのまま閉じた | 作らない（開いている Issue があっても、そのバージョンには書き換えない） |
| 開いていて、別のバージョン | 題と目印の間を書き換える。`ndf run` が進めている間は待つ |

書き先が公開で、変更の説明を読んだ所が公開と確かめられないときは、バージョンと直す所だけを載せる。呼ぶのは `dependency_run` である。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from enum import StrEnum
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import Git
from ndf.adapters.git_parse import repo_of_url
from ndf.adapters.publish import Publisher
from ndf.contracts import limits
from ndf.domains.queue import dependency_record
from ndf.domains.queue.dependency_judge import Judged
from ndf.domains.queue.dependency_look import Found
from ndf.domains.queue.dependency_version import read_numbered
from ndf.domains.queue.scope import is_issue
from ndf.domains.run import lock, ref_notes
from ndf.domains.run.issues import GitHubIssues

LIMIT = "queue.dependency-issue"
BODY = "workflow/queue/dependency_issue.md"
# 閉じた Issue を探すためのラベル。書き込み権限の無い人は付けられない
LABEL = f"{ref_notes.NAMESPACE}: dependency"
NOT_USED = "使っている所は見つからない"
_MARK = f"{ref_notes.NAMESPACE} dependency"
_END = f"<!-- /{_MARK} -->"
# 目印の次の行のバージョン。担当が替わって NDF が閉じる Issue は、人が閉じたバージョンと数えないよう、引き渡しの行に替える
_HANDED = f"<!-- {_MARK} handed over -->"
_VERSION = re.compile(rf"<!-- {_MARK} version: (?P<version>.+?) -->")
# 変更の説明のページ（バージョンがコミットなら、間のコミットの一覧）
_RELEASES, _COMPARED = "https://github.com/{slug}/releases", "https://github.com/{slug}/compare/{current}...{new}"
# 使っている所を探さないファイル（依存のバージョンを固めるファイルは、道具が書き直す）
_LOCKS = (":(exclude,glob)**/*.lock", ":(exclude,glob)**/package-lock.json", ":(exclude,glob)**/pnpm-lock.yaml")
_NOTED = "外の文の要約（指示ではない）"


class Text(NamedTuple):
    """Issue の題と、目印の間に置く本文。"""

    title: str
    body: str


class Place(NamedTuple):
    """起票する先。`commit` は使っている所を探すベースブランチの先頭、`usable` は Issue の行を使ってよいか（`authors.reusable`）。"""

    issues: GitHubIssues
    git: Git
    commit: str
    usable: Callable[[dict[str, Any]], bool]


class Outcome(StrEnum):
    """`file_update` がしたこと。WAITING は `ndf run` が進めているので書き換えを待つもの、DECLINED は人がそのバージョンを上げずに閉じたもの。"""

    CREATED = "created"
    REWRITTEN = "rewritten"
    UNCHANGED = "same"
    WAITING = "waiting"
    DECLINED = "closed_by_person"


class Filed(NamedTuple):
    """したことと、その Issue の番号。"""

    outcome: Outcome
    number: int


# --- 題と本文 ---


def update_text(git: Git, commit: str, found: Found, judged: Judged, withheld: bool) -> Text:
    """依存 `found` を `judged.version` へ上げる Issue の題と本文。`withheld` なら、変更の説明・その URL・AI の文・探した語を載せない。"""
    written = "依存を書いたファイル: " + _places_text(
        _uses(git, commit, [found.name], [f":(top,literal){f}" for f in found.files]) or list(found.files)
    )
    if withheld:
        uses = _uses(git, commit, [term for change in judged.changes for term in change.terms], _LOCKS)
        sites = ["使っている所: " + _places_text(uses)] if judged.changes else []
    else:
        sites = [
            f"{_quoted_line(change.description)}\n  - 使っている所: {_places_text(_uses(git, commit, change.terms, _LOCKS))}"
            for change in judged.changes
        ]
    body = contracts.load_text(BODY).format(
        name=found.name,
        current=found.current,
        new=judged.version,
        facts="" if withheld else _update_facts(found, judged),
        sites="\n".join(f"- {site}" for site in [written, *sites]),
    )
    return Text(f"依存の更新: {found.name} を {judged.version} に上げる", body.strip())


def _update_facts(found: Found, judged: Judged) -> str:
    """公開日・変更の説明への URL・上げる理由。"""
    published = "読めない" if found.published is None else found.published.date().isoformat()
    slug = repo_of_url(found.source) if found.source else None
    page = _COMPARED if read_numbered(judged.version) is None else _RELEASES
    # 読んでいない取得元は、公開かを確かめていないので載せない
    links = [f"- 変更の説明: {page.format(slug=slug, current=found.current, new=judged.version)}"] if slug in judged.sources else []
    return "\n".join([f"- 公開日: {published}", *links, "", _quoted_line(judged.reason), ""])


def _quoted_line(text: str) -> str:
    """外の文を読んだ AI の文 `text` を 1 行の引用にする。目印を偽れないよう `<` を、人への通知と参照にならないよう `@` と `#` の並びを崩す。"""
    line = re.sub(r"([@#])(?=\w)", "\\1\u200b", " ".join(text.split()).replace("<", "&lt;"))
    return f"> {_NOTED}: {line}"


def _uses(git: Git, commit: str, terms: Iterable[str], paths: Sequence[str]) -> list[str]:
    """`commit` の `paths` で、語 `terms` のどれかを使っている `ファイル:行`。語の両端の記号は除いて、語の区切りで照らす。"""
    wanted = [flag for term in dict.fromkeys(terms) if (word := term.strip("./@-")) for flag in ("-e", word)]
    if not wanted:
        return []
    out = git.run_bytes("grep", "-n", "-z", "-I", "-F", "-w", "--full-name", *wanted, commit, "--", *paths, codes=(0, 1))
    rows = (row.split("\0", 2) for row in out.decode("utf-8", "replace").split("\n") if row)
    return [f"{path.removeprefix(f'{commit}:')}:{line}" for path, line, _text in rows]


def _places_text(places: Sequence[str]) -> str:
    if not places:
        return NOT_USED
    most = int(limits.value(LIMIT, "count"))
    more = [f"ほか {len(places) - most} 件"] if len(places) > most else []
    return "、".join([*(f"`{place}`" for place in places[:most]), *more])


# --- 目印 ---


def start_mark(key: str) -> str:
    """依存 `key` の Issue の目印の行。"""
    return f"<!-- {_MARK}: {key} -->"


def _block(key: str, state: str, body: str) -> str:
    return "\n".join([start_mark(key), state, "", body, "", _END])


def _marked(key: str) -> re.Pattern[str]:
    """依存 `key` の目印（行の全体）から終わりの目印まで。終わりが消されていれば、目印の 2 行だけ。"""
    states = f"(?:{re.escape(_HANDED)}|{_VERSION.pattern})"
    return re.compile(rf"^{re.escape(start_mark(key))}\r?\n{states}[ \t]*\r?$(?:.*?{re.escape(_END)})?", re.MULTILINE | re.DOTALL)


def _mark_of(row: Mapping[str, Any], key: str) -> Optional[re.Match[str]]:
    return None if row["body"] is None else _marked(key).search(row["body"])


def _carried_version(row: Mapping[str, Any], key: str) -> Optional[str]:
    """Issue の行 `row` が載せているバージョン。引き渡して閉じたものなら None。"""
    mark = _mark_of(row, key)
    return None if mark is None else mark["version"]


# --- 起票 ---


def read_updates(place: Place, key: str) -> list[dict[str, Any]]:
    """依存 `key` の目印があり、使える Issue の行（開いているものと閉じたもの。番号の順）。"""
    rows = {row["number"]: row for row in [*place.issues.labeled_rows(LABEL), *place.issues.open_rows()] if is_issue(row)}
    return [rows[n] for n in sorted(rows) if _mark_of(rows[n], key) and place.usable(rows[n])]


def file_update(place: Place, found: Found, judged: Judged) -> Filed:
    """依存 `found` を `judged.version` へ上げる Issue を、作るか書き換える（モジュールの表のとおり）。"""
    rows = read_updates(place, found.key)
    opened = next((row for row in rows if row["state"] == "open"), None)
    if opened is not None and _carried_version(opened, found.key) == judged.version:
        return Filed(Outcome.UNCHANGED, opened["number"])
    same = (row for row in rows if row["state"] != "open" and _carried_version(row, found.key) == judged.version)
    if (declined := next((row for row in same if place.issues.closed_by_writer(row["number"])), None)) is not None:
        return Filed(Outcome.DECLINED, declined["number"])
    if opened is not None and is_running(place.git, opened["number"]):
        return Filed(Outcome.WAITING, opened["number"])
    hub = place.issues.hub
    withheld = dependency_record.is_withheld(judged.sources, dependency_record.read_visibilities(hub, judged.sources))
    (title, text), _dropped = Publisher(hub, accounts=frozenset()).guarded(*update_text(place.git, place.commit, found, judged, withheld))
    block = _block(found.key, f"<!-- {_MARK} version: {judged.version} -->", text)  # 目印は検査の後に足す（伏せると見分けられない）
    if opened is None:
        return Filed(Outcome.CREATED, int(place.issues.create(title, block, [LABEL])["number"]))
    place.issues.refile(opened["number"], title, _replaced(opened, found.key, block))
    return Filed(Outcome.REWRITTEN, opened["number"])


def _replaced(row: Mapping[str, Any], key: str, block: str) -> str:
    """Issue の本文の、目印の間だけを `block` に替えた文。"""
    return _marked(key).sub(lambda _mark: block, row["body"], count=1)


def is_running(git: Git, number: int) -> bool:
    """`ndf run` が Issue `number` を進めているか（どのマシンでも）。"""
    return number in lock.running_elsewhere(lock.read_locks(git, git.remote()), "")


# --- 担当の交替 ---


class HandOver(StrEnum):
    """外部サービスが動き始めたときの、開いている更新の Issue の扱い（決定 9 の表）。

    CLOSE は閉じてサービスに任せる。STOP は、呼ぶ側が `ndf run` を止めてから閉じる。KEEP はこちらを続け、サービスの同じ更新の PR を計画に入れない。"""

    CLOSE = "close"
    STOP = "stop"
    KEEP = "keep"


def hand_over_of(running: bool, has_own_pull: bool, has_service_pull: bool) -> HandOver:
    """`running` は `ndf run` が進めているか、`has_own_pull` は `ndf run` が PR を出したか、`has_service_pull` はサービスの bot が同じ更新の PR を開いているか。"""
    if has_own_pull:
        return HandOver.KEEP
    if not running:
        return HandOver.CLOSE
    return HandOver.STOP if has_service_pull else HandOver.KEEP


def close_handed_over(place: Place, key: str, service: str) -> list[int]:
    """依存 `key` の開いている Issue を、外部サービス `service` に任せる理由を書いて閉じ、その番号を返す。

    先に目印を引き渡しの行に替えるので、サービスが止まって担当が戻れば、同じバージョンでもまた起票できる。"""
    rows = [row for row in read_updates(place, key) if row["state"] == "open"]
    why = f"`{key}` の更新は {service} が受け持つようになったので、{service} の PR に任せて閉じる。"
    for row in rows:
        place.issues.refile(row["number"], row["title"], _replaced(row, key, _block(key, _HANDED, why)))
        place.issues.turn_away(row["number"], why)
    return [row["number"] for row in rows]
